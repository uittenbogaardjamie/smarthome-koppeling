"""Menu-item "Jouw slimme huis" in HA (ontwerp §14; was "Assistent", §12): een kleine webserver achter de ingress.

- GET /, /portaal.js, /portaal.css: het portaalscherm in HA-modus, opgehaald via de bestaande wss-verbinding
  (bericht `app`). Alleen als de inhoud past bij het ondertekende manifest (scherm.py, 0.4.19); js en css bewaart de
  add-on per sha. Geen verbinding of niet te controleren: de lokale Rechten-pagina met een melding.
- GET /lokaal/rechten.html|.js|.css: het Rechten-scherm (werkt ook zonder portaal).
- WS /ws: `api` (verzoek van het scherm naar het portaal), `rechten_lees`, `rechten_zet` (alleen HA-beheerder, nooit
  tablet), en de oude `vraag`/`status` van de chat.
- Alleen verbindingen van de Supervisor-ingress (172.30.32.2), op de pc alleen 127.0.0.1. Wie het is, zeggen de
  ingress-koppen X-Remote-User-Id / -Name / -Display-Name (HA zet die na het inloggen; een automatisering komt er niet).
- WS alleen met een Origin van dezelfde host (geen andere website die via de sessie van de bewoner iets omzet).
- Logt alleen soort, ok/fout en duur; nooit vragen, antwoorden of rechten-inhoud.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlparse

from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from . import thuis
from .ha import HaFout
from .rechten import RechtenFout, ha_gebruikers_lijst

log = logging.getLogger("koppeling")

STATISCH = Path(__file__).parent / "static"
LOKAAL = {
    "/lokaal/rechten.html": ("rechten.html", "text/html; charset=utf-8"),
    "/lokaal/rechten.js": ("rechten.js", "text/javascript; charset=utf-8"),
    "/lokaal/rechten.css": ("rechten.css", "text/css; charset=utf-8"),
}
# Van het portaal (via de tunnel). Alleen deze; al het andere is 404.
GETUNNELD = {"/": "text/html; charset=utf-8", "/portaal.js": "text/javascript; charset=utf-8",
             "/portaal.css": "text/css; charset=utf-8"}
API_PADEN = re.compile(r"^/api/(ik|gesprek|vraag|huis|huis/tegel|huis/groep|huis/volgorde|voorstellen|voorstel|voorstel/icoon|kastje|instellingen|gezin|"
                       r"gewoonte|iconen|voortgang|verbruik|dashboard/(lijst|indeling|tegelkeus|meldingen|opslaan)|kledingkast(/(persoon|stuk|wijzig|weg|gedragen|beeld|paspop|voorstel|snel|pas))?)$")
# Alleen deze mogen een foto meesturen (kledingkast: kledingstuk of paspop); de rest blijft klein.
FOTO_PADEN = {"/api/kledingkast/stuk", "/api/kledingkast/paspop"}
INGRESS_IP = "172.30.32.2"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; connect-src 'self'; img-src 'self' data:; frame-src 'self'; "
       "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
MAX_VRAAG = 1000
MAX_BODY = 64 * 1024
MAX_FOTO_BODY = 8 * 1024 * 1024  # foto's worden in de browser al verkleind (1600 px), dit is ruim
MAX_WS = MAX_FOTO_BODY + 64 * 1024
HA_ID = re.compile(r"^[0-9a-f]{32}$")
GEBRUIKERS_CACHE_SEC = 60


def portaal_adres(portaal_url: str) -> str:
    """ws(s)://host[:poort]/api/huis/ws  ->  http(s)://host[:poort]  (voor de knop naar een voorstel)."""
    p = urlparse(portaal_url)
    schema = "https" if p.scheme == "wss" else "http"
    return f"{schema}://{p.netloc}"


def _antwoord(status: int, inhoud: bytes, soort: str) -> Response:
    h = Headers([("Content-Type", soort), ("Content-Length", str(len(inhoud))),
                 ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                 ("Content-Security-Policy", CSP), ("Referrer-Policy", "no-referrer")])
    return Response(status, HTTPStatus(status).phrase, h, inhoud)


class ChatServer:
    def __init__(self, koppeling, op_pc: bool, poort: int = 8099):
        self.k = koppeling
        self.op_pc = op_pc
        self.poort = poort
        self.toegestaan = {"127.0.0.1", "::1"} if op_pc else {INGRESS_IP}
        self.cache: dict[str, tuple[str, bytes]] = {}  # pad -> (sha256 uit het manifest, inhoud)
        self._gebruikers: tuple[float, list] = (0.0, [])

    # ---------------- wie is het
    @staticmethod
    def _wie(h: Headers) -> tuple[str, str]:
        hid = (h.get("X-Remote-User-Id") or "").strip().lower()
        hid = hid if HA_ID.match(hid) else ""
        naam = (h.get("X-Remote-User-Display-Name") or h.get("X-Remote-User-Name") or "").strip()[:60]
        return hid, naam

    def _ha_gebruikers(self) -> list[dict]:
        """HA-gebruikers (geen systeemaccounts), 60 s bewaard. Lukt het niet: leeg (dan is niemand beheerder)."""
        t, lijst = self._gebruikers
        if time.monotonic() - t < GEBRUIKERS_CACHE_SEC and lijst:
            return lijst
        try:
            (users,) = self.k.ha.ws([{"type": "config/auth/list"}], streng=True)
        except HaFout:
            return []
        lijst = ha_gebruikers_lijst(users)
        self.k.rechten.zet_technisch(lijst)
        self._gebruikers = (time.monotonic(), lijst)
        return lijst

    def _is_beheerder(self, hid: str) -> bool:
        return any(u["id"] == hid and u["beheerder"] and u["actief"] for u in self._ha_gebruikers())

    # ---------------- HTTP
    def _bron_ok(self, conn: ServerConnection) -> bool:
        ip = (conn.remote_address or ("?",))[0]
        return ip in self.toegestaan

    @staticmethod
    def _origin_ok(h: Headers) -> bool:
        """Websocket: Origin moet dezelfde host zijn als de pagina (geen andere website)."""
        origin = h.get("Origin")
        if not origin:
            return True  # geen browser (test op de pc); de ingress-bron is dan al gecontroleerd
        host = (h.get("X-Forwarded-Host") or h.get("Host") or "").split(",")[0].strip().lower()
        return urlparse(origin).netloc.lower() == host

    async def _verzoek(self, conn: ServerConnection, req: Request):
        if not self._bron_ok(conn):
            return _antwoord(403, b"geweigerd", "text/plain; charset=utf-8")
        pad = req.path.split("?", 1)[0]
        if pad == "/ws" or pad.endswith("/ws"):
            if not self._origin_ok(req.headers):
                return _antwoord(403, b"andere herkomst", "text/plain; charset=utf-8")
            return None  # websocket-handshake gaat door
        if pad == "/index.html":
            pad = "/"
        if pad in LOKAAL:
            naam, soort = LOKAAL[pad]
            return _antwoord(200, (STATISCH / naam).read_bytes(), soort)
        if pad in GETUNNELD:
            return await self._getunneld(pad, req.headers)
        return _antwoord(404, b"niet gevonden", "text/plain; charset=utf-8")

    @staticmethod
    def _rechten_scherm(offline: bytes) -> Response:
        """Het lokale Rechten-scherm op "/" met een melding (1 = geen portaal, 2 = scherm niet te controleren)."""
        return _antwoord(200, (STATISCH / "rechten.html").read_bytes().replace(
            b'data-offline="0"', b'data-offline="' + offline + b'"').replace(b'href="rechten.css"', b'href="lokaal/rechten.css"')
            .replace(b'src="rechten.js"', b'src="lokaal/rechten.js"'), "text/html; charset=utf-8")

    async def _getunneld(self, pad: str, h: Headers) -> Response:
        """Schermcode van het portaal, alleen als hij bij het ondertekende manifest past (scherm.py, 0.4.19).
        js/css komen uit de cache als de sha van het geldende manifest er al in staat; "/" wordt altijd opgehaald,
        zo komt een nieuwer manifest binnen vóór de browser js en css vraagt."""
        soort, sch = GETUNNELD[pad], self.k.scherm
        verwacht = sch.sha_voor(pad)
        hit = self.cache.get(pad)
        if pad != "/" and verwacht and hit and hit[0] == verwacht:
            return _antwoord(200, hit[1], soort)
        hid, naam = self._wie(h)
        a = await self.k.app({"methode": "GET", "pad": pad, "gebruiker_id": hid, "naam": naam})
        if a.get("scherm") is not None:
            self.k.neem_scherm(a["scherm"])
        if a["status"] != 200:
            if pad == "/":  # geen portaal: het Rechten-scherm met een melding, dat werkt altijd
                return self._rechten_scherm(b"1")
            return _antwoord(503, b"portaal niet bereikbaar", "text/plain; charset=utf-8")
        verwacht = sch.sha_voor(pad)
        if not verwacht:
            self.k.scherm_waarschuw("geen geldig ondertekend manifest van het portaal")
        elif not sch.klopt(pad, a["inhoud"]):
            self.k.scherm_waarschuw(f"{pad} past niet bij het manifest", sch.stand()["nummer"])
            verwacht = None
        if not verwacht:
            if pad == "/":
                return self._rechten_scherm(b"2")
            return _antwoord(503, b"scherm niet gecontroleerd", "text/plain; charset=utf-8")
        inhoud = a["inhoud"].encode("utf-8")
        if pad != "/":
            self.cache[pad] = (verwacht, inhoud)
        return _antwoord(200, inhoud, soort)

    # ---------------- websocket
    async def _sessie(self, ws: ServerConnection) -> None:
        h = ws.request.headers if ws.request else Headers()
        hid, naam = self._wie(h)
        await ws.send(json.dumps({"type": "welkom", "naam": naam, "gebruiker": hid or "onbekend",
                                  "portaal": portaal_adres(self.k.inst.portaal_url),
                                  "verbonden": self.k.ws_nu is not None}, ensure_ascii=False))
        # API-verzoeken tegelijk afhandelen (max. 4 per scherm): anders wacht bijv. de wachttekst (/api/voortgang)
        # tot de vraag zelf klaar is. Elk antwoord draagt zijn eigen nr; volgorde doet er niet toe.
        tegelijk = asyncio.Semaphore(4)
        taken: set[asyncio.Task] = set()

        async def api_taak(b: dict, nr) -> None:
            async with tegelijk:
                uit = await self._api(b, hid, naam)
            try:
                await ws.send(json.dumps({"type": "api_antwoord", "nr": nr, **uit}, ensure_ascii=False))
            except ConnectionClosed:
                pass

        try:
            async for ruw in ws:
                try:
                    b = json.loads(ruw)
                except ValueError:
                    continue
                if not isinstance(b, dict):
                    continue
                t, nr = b.get("type"), b.get("nr")
                if t == "status":
                    await ws.send(json.dumps({"type": "status", "verbonden": self.k.ws_nu is not None}))
                elif t == "api":
                    if len(taken) >= 16:  # een scherm dat blijft sturen: niet eindeloos taken opstapelen
                        await ws.send(json.dumps({"type": "api_antwoord", "nr": nr, "status": 429,
                                                  "inhoud": json.dumps({"detail": "Even geduld: er lopen al veel verzoeken."})}))
                        continue
                    taak = asyncio.create_task(api_taak(b, nr))
                    taken.add(taak)
                    taak.add_done_callback(taken.discard)
                elif t == "rechten_lees":
                    await ws.send(json.dumps({"type": "rechten", "nr": nr, **await self._rechten_lees(hid, naam)},
                                             ensure_ascii=False))
                elif t == "rechten_zet":
                    await ws.send(json.dumps({"type": "rechten", "nr": nr, **await self._rechten_zet(b, hid, naam)},
                                             ensure_ascii=False))
                elif t == "vraag":
                    await self._vraag(ws, b, hid, naam)
        except ConnectionClosed:
            pass
        finally:
            for taak in taken:
                taak.cancel()

    async def _api(self, b: dict, hid: str, naam: str) -> dict:
        methode = "POST" if b.get("methode") == "POST" else "GET"
        pad = str(b.get("pad") or "")
        pad_zonder, _, query = pad.partition("?")
        if not API_PADEN.match(pad_zonder) or len(pad) > 500:
            return {"status": 404, "inhoud": json.dumps({"detail": "niet beschikbaar in Home Assistant"})}
        body = b.get("body")
        if methode == "POST":
            tekst = json.dumps(body if isinstance(body, dict) else {}, ensure_ascii=False)
            if len(tekst) > (MAX_FOTO_BODY if pad_zonder in FOTO_PADEN else MAX_BODY):
                return {"status": 413, "inhoud": json.dumps({"detail": "te groot"})}
        start = time.monotonic()
        a = await self.k.app({"methode": methode, "pad": pad_zonder, "query": query[:400],
                              "body": body if methode == "POST" and isinstance(body, dict) else None,
                              "gebruiker_id": hid, "naam": naam})
        log.info("app: %s %s -> %s in %s ms", methode, pad_zonder, a["status"], int((time.monotonic() - start) * 1000))
        return {"status": a["status"], "inhoud": a["inhoud"]}

    async def _rechten_lees(self, hid: str, naam: str) -> dict:
        beh = await asyncio.to_thread(self._is_beheerder, hid) if hid else False
        mag, reden = self.k.rechten.mag_wijzigen(hid, beh)
        gebruikers = await asyncio.to_thread(self._ha_gebruikers) if mag else []
        ik_soort = self.k.rechten.gebruiker(hid)["soort"] if hid else None
        waarschuwing = None
        stand = self.k.rechten.stand()
        tablets_admin = [u["naam"] for u in (gebruikers or []) if u["beheerder"]
                         and stand["gebruikers"].get(u["id"], {}).get("soort") == "tablet"]
        if tablets_admin:
            waarschuwing = ("Let op: " + ", ".join(tablets_admin) + " is als tablet gemarkeerd maar is beheerder in "
                            "Home Assistant. Maak dat account een gewone gebruiker (Instellingen → Personen).")
        scripts = await asyncio.to_thread(self._thuis_scripts) if mag else []
        return {"ok": True, "stand": stand, "ik": {"id": hid, "naam": naam, "beheerder": beh, "soort": ik_soort},
                "mag_wijzigen": mag, "reden": reden, "ha_gebruikers": gebruikers, "waarschuwing": waarschuwing,
                "thuis_scripts": scripts, "verbonden": self.k.ws_nu is not None}

    def _thuis_scripts(self) -> list[dict]:
        """Eigen scripts voor het Thuis-scherm (0.4.18): wat een geweigerde tegel nodig heeft en wat al toegestaan is,
        met de naam uit HA (lukt dat niet: het id)."""
        lijst = thuis.scripts_overzicht(self.k.opslag, self.k.rechten.thuis_scripts())
        namen = {}
        if lijst:
            try:
                (st,) = self.k.ha.ws([{"type": "get_states"}], streng=True)
                namen = {s.get("entity_id"): (s.get("attributes") or {}).get("friendly_name")
                         for s in st if isinstance(s, dict)} if isinstance(st, list) else {}
            except HaFout:
                pass
        return [{**s, "naam": str(namen.get(s["id"]) or s["id"])[:80]} for s in lijst]

    async def _rechten_zet(self, b: dict, hid: str, naam: str) -> dict:
        beh = await asyncio.to_thread(self._is_beheerder, hid) if hid else False
        voor = self.k.rechten.thuis_scripts()
        try:
            stand = await asyncio.to_thread(self.k.rechten.zet, b.get("nieuw"), hid, beh, self.k.opslag.journaal)
        except RechtenFout as e:
            log.info("rechten: wijziging geweigerd")
            return {"ok": False, "melding": str(e)}
        except (TypeError, ValueError):
            return {"ok": False, "melding": "Ongeldige invoer."}
        log.info("rechten: gewijzigd door een beheerder")
        await asyncio.to_thread(self.k.ha.logboek, f"rechten gewijzigd door {naam or 'een beheerder'} (Jouw slimme huis → Rechten)")
        if self.k.rechten.thuis_scripts() != voor:
            try:  # het Thuis-scherm opnieuw keuren; mislukt dat, dan vangt de tik het intrekken op (thuis.tegel)
                await asyncio.to_thread(thuis.herkeur, self.k.ha, self.k.inst, self.k.opslag)
            except Exception as e:  # noqa: BLE001 - de wijziging zelf is gelukt
                log.warning("rechten: Thuis-scherm opnieuw keuren mislukt (%s)", type(e).__name__)
        await self.k.stuur_rechten()
        uit = await self._rechten_lees(hid, naam)
        uit["opgeslagen"] = True
        return uit

    async def _vraag(self, ws: ServerConnection, b: dict, hid: str, naam: str) -> None:
        """Oude chat (ontwerp §12): blijft werken voor een open oude pagina."""
        tekst = str(b.get("vraag") or "").strip()
        nr = b.get("nr")
        if not tekst:
            return
        if len(tekst) > MAX_VRAAG:
            await ws.send(json.dumps({"type": "antwoord", "nr": nr, "ok": False,
                                      "melding": f"Je vraag is te lang (max. {MAX_VRAAG} tekens)."}))
            return
        gesprek = b.get("gesprek") if isinstance(b.get("gesprek"), int) else None
        start = time.monotonic()
        uit = await self.k.vraag({"vraag": tekst, "gesprek": gesprek, "gebruiker": naam, "gebruiker_id": hid})
        log.info("chat: vraag %s in %s ms", "ok" if uit.get("ok") else f"fout ({uit.get('code')})",
                 int((time.monotonic() - start) * 1000))
        await ws.send(json.dumps({"type": "antwoord", "nr": nr, **uit}, ensure_ascii=False))

    async def draai(self) -> None:
        host = "127.0.0.1" if self.op_pc else "0.0.0.0"
        async with serve(self._sessie, host, self.poort, process_request=self._verzoek,
                         max_size=MAX_WS, ping_interval=30, ping_timeout=20):
            log.info("menu-item Jouw slimme huis luistert op poort %s", self.poort)
            await asyncio.Future()
