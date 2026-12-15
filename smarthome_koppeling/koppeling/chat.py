"""Menu-item "Jouw slimme huis" in HA (ontwerp §14; was "Assistent", §12): een kleine webserver achter de ingress.

- GET /, /portaal.js, /portaal.css: het portaalscherm in HA-modus, opgehaald via de bestaande wss-verbinding
  (bericht `app`). Alleen als de inhoud past bij het ondertekende manifest (scherm.py, 0.4.19); js en css bewaart de
  add-on per sha. Geen verbinding of niet te controleren: de lokale Rechten-pagina met een melding.
- GET /lokaal/rechten.html|.js|.css: het Rechten-scherm (werkt ook zonder portaal).
- GET /fonts/<letter>.woff2 en /lokaal/fonts/…: de letters van het scherm en van Facturen (0.4.31, geen Google Fonts).
- WS /ws: `api` (verzoek van het scherm naar het portaal), `rechten_lees`, `rechten_zet` (alleen HA-beheerder, nooit
  tablet), en de oude `vraag`/`status` van de chat.
- Alleen verbindingen van de Supervisor-ingress (172.30.32.2), op de pc alleen 127.0.0.1. Wie het is, zeggen de
  ingress-koppen X-Remote-User-Id / -Name / -Display-Name (HA zet die na het inloggen; een automatisering komt er niet).
- WS alleen met een Origin van dezelfde host (geen andere website die via de sessie van de bewoner iets omzet).
- Logt alleen soort, ok/fout en duur; nooit vragen, antwoorden of rechten-inhoud.
- Facturen (0.4.23): GET /lokaal/facturen/… (de statische bestanden, altijd), GET /lokaal/facturen/pdf/<id> en het
  ws-bericht `facturen`. Alleen als het slot open is (het portaal zegt het, facturen_slot.json) én de vrager een
  HA-beheerder is die geen tablet is (zelfde controle als rechten_zet). De module (koppeling/facturen/) wordt lui
  geladen; lukt dat niet, dan is alleen Facturen "niet beschikbaar". De gegevens blijven op het kastje.
"""
from __future__ import annotations

import asyncio
import base64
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

from . import VERSIE, thuis
from .facturen_adm import ADM_RE
from .ha import HaFout
from .rechten import RechtenFout, ha_gebruikers_lijst

log = logging.getLogger("koppeling")

STATISCH = Path(__file__).parent / "static"
LOKAAL = {
    "/lokaal/rechten.html": ("rechten.html", "text/html; charset=utf-8"),
    "/lokaal/rechten.js": ("rechten.js", "text/javascript; charset=utf-8"),
    "/lokaal/rechten.css": ("rechten.css", "text/css; charset=utf-8"),
    # 15-12: het portaalscherm toont linksboven apps/icoon.svg (Mijn Slimme); in HA komt dat hier, anders kapot plaatje
    "/apps/icoon.svg": ("icoon-apps.svg", "image/svg+xml"),
}
# Letters (0.4.31): zelf meegeleverd i.p.v. Google Fonts. /fonts/ voor portaal.css (ingress-pad), /lokaal/fonts/ voor Facturen.
LETTERS_MAP = STATISCH / "fonts"
LETTERS = {"bricolage-latin.woff2", "bricolage-latin-ext.woff2", "figtree-latin.woff2", "figtree-latin-ext.woff2"}
LETTERS_VOOR = ("/fonts/", "/lokaal/fonts/")
# Van het portaal (via de tunnel). Alleen deze; al het andere is 404.
GETUNNELD = {"/": "text/html; charset=utf-8", "/portaal.js": "text/javascript; charset=utf-8",
             "/portaal.css": "text/css; charset=utf-8"}
API_PADEN = re.compile(r"^/api/(ik|gesprek|vraag|huis|huis/tegel|huis/groep|huis/volgorde|voorstellen|voorstel|voorstel/icoon|kastje|instellingen|gezin|"
                       r"gewoonte|iconen|voortgang|verbruik|dashboard/(lijst|indeling|tegelkeus|meldingen|opslaan)|kledingkast(/(persoon|stuk|wijzig|weg|gedragen|beeld|paspop|voorstel|snel|pas))?)$")
# Alleen deze mogen een foto meesturen (kledingkast: kledingstuk of paspop); de rest blijft klein.
FOTO_PADEN = {"/api/kledingkast/stuk", "/api/kledingkast/paspop"}
INGRESS_IP = "172.30.32.2"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "font-src 'self'; connect-src 'self'; img-src 'self' data:; frame-src 'self'; "
       "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
MAX_VRAAG = 1000
MAX_BODY = 64 * 1024
MAX_FOTO_BODY = 8 * 1024 * 1024  # foto's worden in de browser al verkleind (1600 px), dit is ruim
MAX_WS = MAX_FOTO_BODY + 64 * 1024
HA_ID = re.compile(r"^[0-9a-f]{32}$")
GEBRUIKERS_CACHE_SEC = 60
# Facturen (0.4.23). Statische bestanden: alleen deze (er staat niets geheims in). De pdf alleen met slot open + recht.
FACTUREN_MAP = STATISCH / "facturen"
FACTUREN_VOOR = "/lokaal/facturen/"
FACTUREN_LOKAAL = {"index.html": "text/html; charset=utf-8", "app.js": "text/javascript; charset=utf-8",
                   "app.css": "text/css; charset=utf-8", "icoon.svg": "image/svg+xml", "icoon-180.png": "image/png",
                   "icoon-192.png": "image/png", "icoon-512.png": "image/png",
                   "manifest.webmanifest": "application/manifest+json"}
# 0.4.58: met a/<administratie>/ ervoor een extra administratie (facturen_adm.py); zonder: de hoofdadministratie.
FACTUREN_PDF = re.compile(r"^/lokaal/facturen/pdf/(?:a/([a-z0-9][a-z0-9-]{1,29})/)?(\d{1,12})$")
FACTUREN_CONCEPT = re.compile(  # 0.4.44: voorbeeld-pdf
    r"^/lokaal/facturen/pdf/(?:a/([a-z0-9][a-z0-9-]{1,29})/)?concept/([A-Za-z0-9_-]{16,64})$")
FACTUREN_OFFERTE = re.compile(r"^/lokaal/facturen/pdf/(?:a/([a-z0-9][a-z0-9-]{1,29})/)?offerte/(\d{1,12})$")  # 0.4.56: Administratie, offertes
FACTUREN_METHODEN = ("GET", "POST", "PUT", "DELETE")
MAX_FACTUREN = 2 * 1024 * 1024  # per ws-bericht van dit type (0.4.56: een bankafschrift, ingepakt, past erin)
FACTUREN_TEGELIJK = 3  # per scherm; mail versturen kan ~20 s duren, de andere berichten wachten daar niet op
ZIN_FACTUREN_SLOT = "Facturen staat niet aan voor dit huis."
ZIN_FACTUREN_STUK = "Facturen is nu niet beschikbaar. De rest van Jouw slimme huis werkt gewoon."
ZIN_FACTUREN_ONBEKEND = "Onbekende gebruiker: log in Home Assistant in met je eigen account."
ZIN_FACTUREN_TABLET = "Dit account is een tablet. Facturen kan alleen met een eigen account van een beheerder."
ZIN_FACTUREN_GEEN = "Dit account heeft geen toegang. Facturen kan alleen met een eigen account van een beheerder."
ZIN_FACTUREN_BEHEERDER = "Alleen een beheerder van Home Assistant kan Facturen gebruiken."
# Op de lokale noodpagina (Rechten op "/", als het portaal weg is): een link naar Facturen, alleen als het mag.
FACTUREN_LINK = (b'<section class="kaart facturen-kaart"><h2>Facturen</h2><p class="sub">Facturen maken en bekijken kan '
                 b'ook nu het portaal even weg is. De gegevens staan op dit kastje.</p>'
                 b'<p><a class="knop" href="lokaal/facturen/index.html">Facturen</a></p></section>')


def portaal_adres(portaal_url: str) -> str:
    """ws(s)://host[:poort]/api/huis/ws  ->  http(s)://host[:poort]  (voor de knop naar een voorstel)."""
    p = urlparse(portaal_url)
    schema = "https" if p.scheme == "wss" else "http"
    return f"{schema}://{p.netloc}"


def _antwoord(status: int, inhoud: bytes, soort: str, extra: list[tuple[str, str]] | None = None) -> Response:
    h = Headers([("Content-Type", soort), ("Content-Length", str(len(inhoud))),
                 ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                 ("Content-Security-Policy", CSP), ("Referrer-Policy", "no-referrer")] + (extra or []))
    return Response(status, HTTPStatus(status).phrase, h, inhoud)


def _tekst(status: int, zin: str) -> Response:
    return _antwoord(status, zin.encode("utf-8"), "text/plain; charset=utf-8")


class ChatServer:
    def __init__(self, koppeling, op_pc: bool, poort: int = 8099):
        self.k = koppeling
        self.op_pc = op_pc
        self.poort = poort
        self.toegestaan = {"127.0.0.1", "::1"} if op_pc else {INGRESS_IP}
        self.cache: dict[str, tuple[str, bytes]] = {}  # pad -> (sha256 uit het manifest, inhoud)
        self._gebruikers: tuple[float, list] = (0.0, [])
        self._facturen = None  # de module (facturen.api.Facturen), via self.k.facturen_module()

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
        if pad.startswith(LETTERS_VOOR):
            naam = pad.rsplit("/", 1)[-1]
            if naam in LETTERS and pad in (v + naam for v in LETTERS_VOOR):
                inhoud = (LETTERS_MAP / naam).read_bytes()
                r = _antwoord(200, inhoud, "font/woff2")
                del r.headers["Cache-Control"]
                r.headers["Cache-Control"] = "max-age=604800"  # letters veranderen niet; een week bewaren mag
                return r
            return _antwoord(404, b"niet gevonden", "text/plain; charset=utf-8")
        if pad.startswith(FACTUREN_VOOR):
            return await self._facturen_http(pad, req.headers)
        if pad in GETUNNELD:
            return await self._getunneld(pad, req.headers)
        return _antwoord(404, b"niet gevonden", "text/plain; charset=utf-8")

    @staticmethod
    def _rechten_scherm(offline: bytes, facturen: bool = False) -> Response:
        """Het lokale Rechten-scherm op "/" met een melding (1 = geen portaal, 2 = scherm niet te controleren).
        facturen=True: met een link naar Facturen (slot open en de vrager mag; zie _facturen_toegang)."""
        html = (STATISCH / "rechten.html").read_bytes().replace(
            b'data-offline="0"', b'data-offline="' + offline + b'"').replace(b'href="rechten.css"', b'href="lokaal/rechten.css"')
        html = html.replace(b'src="rechten.js"', b'src="lokaal/rechten.js"')
        if facturen:
            html = html.replace(b"<!--facturen-->", FACTUREN_LINK, 1)
        return _antwoord(200, html, "text/html; charset=utf-8")

    async def _noodpagina(self, offline: bytes, hid: str) -> Response:
        try:
            stand, mag, _ = await self._facturen_toegang(hid)
        except Exception:  # noqa: BLE001 - de noodpagina moet er altijd komen
            stand, mag = False, False
        return self._rechten_scherm(offline, facturen=stand and mag)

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
        if pad == "/" and a.get("facturen") is not None:  # slot van Facturen (0.4.23); ontbreekt het: niets veranderen
            self.k.neem_facturen(a["facturen"])
        if pad == "/" and a.get("administratie_extern") is not None:  # 14-12: web-Administratie
            self.k.neem_administratie_extern(a["administratie_extern"])
        if a["status"] != 200:
            if pad == "/":  # geen portaal: het Rechten-scherm met een melding, dat werkt altijd
                return await self._noodpagina(b"1", hid)
            return _antwoord(503, b"portaal niet bereikbaar", "text/plain; charset=utf-8")
        verwacht = sch.sha_voor(pad)
        if not verwacht:
            self.k.scherm_waarschuw("geen geldig ondertekend manifest van het portaal")
        elif not sch.klopt(pad, a["inhoud"]):
            self.k.scherm_waarschuw(f"{pad} past niet bij het manifest", sch.stand()["nummer"])
            verwacht = None
        if not verwacht:
            if pad == "/":
                return await self._noodpagina(b"2", hid)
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
                                  "verbonden": self.k.ws_nu is not None, "versie": VERSIE}, ensure_ascii=False))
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

        facturen_tegelijk = asyncio.Semaphore(FACTUREN_TEGELIJK)

        async def facturen_taak(b: dict, nr) -> None:
            async with facturen_tegelijk:
                try:
                    status, inhoud = await self._facturen_ws(b, hid)
                except Exception as e:  # noqa: BLE001 - Facturen mag de koppeling nooit breken
                    log.warning("facturen: fout in de afhandeling (%s)", type(e).__name__)
                    status, inhoud = 500, {"fout": "Er ging iets mis. Probeer het nog eens."}
            try:
                await ws.send(json.dumps({"type": "facturen_antwoord", "nr": nr, "status": status, "inhoud": inhoud},
                                         ensure_ascii=False))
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
                elif t == "facturen":  # 0.4.23: eigen taak, zodat een mail van ~20 s de rest niet ophoudt
                    groot = len(ruw if isinstance(ruw, bytes) else ruw.encode("utf-8")) > MAX_FACTUREN
                    if groot or len(taken) >= 16:
                        await ws.send(json.dumps({"type": "facturen_antwoord", "nr": nr, "status": 413 if groot else 429,
                                                  "inhoud": {"fout": "Dit is te veel in één keer. Maak de factuur kleiner."
                                                             if groot else "Even geduld: er lopen al veel verzoeken."}},
                                                 ensure_ascii=False))
                        continue
                    taak = asyncio.create_task(facturen_taak(b, nr))
                    taken.add(taak)
                    taak.add_done_callback(taken.discard)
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
                "thuis_scripts": scripts, "verbonden": self.k.ws_nu is not None,
                "rechten_uit": self.k.rechten.uit}  # 0.4.33: optie rechten_uit, het scherm zegt het bovenaan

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

    # ---------------- Facturen (0.4.23)
    async def _facturen_toegang(self, hid: str) -> tuple[bool, bool, str]:
        """(slot open, vrager mag, zin). Mag: HA-beheerder die geen tablet (of 'geen toegang') is, precies de
        controle van rechten_zet (rechten.mag_wijzigen). De zin is leeg als het open is en mag."""
        if not self.k.facturen_open():
            return False, False, ZIN_FACTUREN_SLOT
        beh = await asyncio.to_thread(self._is_beheerder, hid) if hid else False
        mag, _ = self.k.rechten.mag_wijzigen(hid, beh)
        if mag:
            return True, True, ""
        soort = self.k.rechten.gebruiker(hid)["soort"] if HA_ID.match(hid or "") else None
        zin = (ZIN_FACTUREN_ONBEKEND if soort is None else ZIN_FACTUREN_TABLET if soort == "tablet"
               else ZIN_FACTUREN_GEEN if soort == "geen" else ZIN_FACTUREN_BEHEERDER)
        return True, False, zin

    async def _facturen_module(self, adm: str = ""):
        """De module, of None als hij (nu) niet te laden is of niet bestaat. Sinds 0.4.25 laadt de koppeling hem
        (verbinding.py), zodat het scherm in HA en de website via het portaal dezelfde database delen. adm (0.4.58):
        een extra administratie; de aanroeper controleert eerst of de vrager erbij mag (_adm_mag)."""
        if adm:
            return await asyncio.to_thread(self.k.facturen_module, adm)
        if self._facturen is None:
            self._facturen = await asyncio.to_thread(self.k.facturen_module)
        return self._facturen

    def _adm_mag(self, adm: str, hid: str) -> bool:
        try:
            return self.k.facturen_adm().mag(adm, ha_id=hid or "")
        except Exception:  # noqa: BLE001 - register niet te lezen: niet bij een extra administratie
            return not adm

    async def _facturen_stand(self, hid: str) -> dict:
        stand, mag, zin = await self._facturen_toegang(hid)
        uit = {"stand": "open" if stand else "slot", "mag": mag, "zin": zin}
        if stand and mag and await self._facturen_module() is None:
            uit.update(mag=False, zin=ZIN_FACTUREN_STUK, beschikbaar=False)
        return uit

    async def _facturen_ws(self, b: dict, hid: str) -> tuple[int, object]:
        """Eén ws-bericht {type: facturen, methode, pad, query, body} -> (status, inhoud). Logt soort, status, duur."""
        methode, pad, query, body = b.get("methode"), b.get("pad"), b.get("query"), b.get("body")
        if methode not in FACTUREN_METHODEN or not isinstance(pad, str) or not pad.startswith("api/") or len(pad) > 200:
            return 404, {"fout": "Dit adres bestaat niet."}
        if query is None:
            query = ""
        if not isinstance(query, str) or len(query) > 400 or (body is not None and not isinstance(body, dict)):
            return 422, {"fout": "Er klopt iets niet aan de ingevulde gegevens."}
        adm = b.get("adm", "")
        if not isinstance(adm, str) or (adm and not ADM_RE.match(adm)):
            return 422, {"fout": "Er klopt iets niet aan de ingevulde gegevens."}
        soort = re.sub(r"\d+", "n", pad)[:60]  # ids weg uit de log
        if methode == "GET" and pad == "api/stand":
            return 200, await self._facturen_stand(hid)
        stand, mag, zin = await self._facturen_toegang(hid)
        if not (stand and mag):
            log.info("facturen: %s %s geweigerd (%s)", methode, soort, "slot" if not stand else "geen recht")
            return 403, {"fout": zin}
        if pad == "api/administraties" or pad.startswith("api/administraties/"):  # 0.4.58: kiezen en beheren
            uit = await asyncio.to_thread(self.k.facturen_adm().beheer_verzoek, methode, pad, body, hid, None, False,
                                          self._adm_mag("", hid))
            log.info("facturen: %s administraties -> %s", methode, uit[0])
            return uit
        if not self._adm_mag(adm, hid):
            log.info("facturen: %s %s geweigerd (administratie)", methode, soort)
            return 403, {"fout": "Bij deze administratie mag je niet."}
        if not adm and self.k.administratie_extern():  # 14-12: de web-Administratie, via het portaal
            start = time.monotonic()
            uit = await self.k.administratie({"wat": "api", "methode": methode, "pad": pad, "query": query, "body": body})
            log.info("facturen: %s %s -> %s via het web in %s ms", methode, soort, uit["status"],
                     int((time.monotonic() - start) * 1000))
            return uit["status"], uit["inhoud"]
        mod = await self._facturen_module(adm)
        if mod is None:
            return (404, {"fout": "Deze administratie bestaat niet (meer)."}) if adm else (503, {"fout": ZIN_FACTUREN_STUK})
        start = time.monotonic()
        status, inhoud = await asyncio.to_thread(mod.verwerk, methode, pad, query, body)
        log.info("facturen: %s %s -> %s in %s ms", methode, soort, status, int((time.monotonic() - start) * 1000))
        return status, inhoud

    async def _facturen_http(self, pad: str, h: Headers) -> Response:
        """GET /lokaal/facturen/<bestand> (altijd) en /lokaal/facturen/pdf/<id> (slot open + recht)."""
        naam = pad[len(FACTUREN_VOOR):] or "index.html"
        if naam in FACTUREN_LOKAAL:
            try:
                return _antwoord(200, (FACTUREN_MAP / naam).read_bytes(), FACTUREN_LOKAAL[naam])
            except OSError:
                return _tekst(404, "niet gevonden")
        m = FACTUREN_PDF.match(pad)
        mc = None if m else FACTUREN_CONCEPT.match(pad)
        mo = None if (m or mc) else FACTUREN_OFFERTE.match(pad)
        if not (m or mc or mo):
            return _tekst(404, "niet gevonden")
        hid, _ = self._wie(h)
        try:
            stand, mag, zin = await self._facturen_toegang(hid)
            if not (stand and mag):
                log.info("facturen: pdf geweigerd (%s)", "slot" if not stand else "geen recht")
                return _tekst(403, zin)
            adm = (m or mc or mo).group(1) or ""
            if not self._adm_mag(adm, hid):
                return _tekst(403, "Bij deze administratie mag je niet.")
            if not adm and self.k.administratie_extern():  # 14-12: de pdf uit de web-Administratie
                uit = await self.k.administratie({"wat": "pdf", "soort": "factuur" if m else "offerte" if mo else "concept",
                                                  "id_pdf": (m or mc or mo).group(2)})
                if uit["status"] != 200 or not isinstance(uit.get("pdf"), str):
                    zin = (uit.get("inhoud") or {}).get("fout") if isinstance(uit.get("inhoud"), dict) else None
                    return _tekst(uit["status"] if 400 <= uit["status"] < 600 else 502, zin or ZIN_FACTUREN_STUK)
                bestandsnaam = re.sub(r"[^0-9A-Za-z._-]", "", str(uit.get("naam") or ""))[:40] or "factuur.pdf"
                return _antwoord(200, base64.b64decode(uit["pdf"]), "application/pdf",
                                 [("Content-Disposition", f'inline; filename="{bestandsnaam}"')])
            mod = await self._facturen_module(adm)
            if mod is None:
                return _tekst(404 if adm else 503, "Deze administratie bestaat niet (meer)." if adm else ZIN_FACTUREN_STUK)
            start = time.monotonic()
            try:
                if m:
                    inhoud, bestandsnaam = await asyncio.to_thread(mod.pdf_voor, int(m.group(2)))
                elif mo:
                    inhoud, bestandsnaam = await asyncio.to_thread(mod.offerte_pdf, int(mo.group(2)))
                else:
                    inhoud, bestandsnaam = await asyncio.to_thread(mod.concept_pdf, mc.group(2))
            except Exception as e:  # noqa: BLE001
                status, zin = getattr(e, "status", None), getattr(e, "zin", None)
                if type(status) is int and 400 <= status < 600 and isinstance(zin, str):  # api.Fout: nette zin
                    log.info("facturen: pdf -> %s", status)
                    return _tekst(status, zin)
                log.warning("facturen: pdf mislukt (%s)", type(e).__name__)
                return _tekst(500, "Er ging iets mis. Probeer het nog eens.")
            log.info("facturen: pdf -> 200 in %s ms", int((time.monotonic() - start) * 1000))
            bestandsnaam = re.sub(r"[^0-9A-Za-z._-]", "", bestandsnaam)[:40] or "factuur.pdf"
            return _antwoord(200, inhoud, "application/pdf",
                             [("Content-Disposition", f'inline; filename="{bestandsnaam}"')])
        except Exception as e:  # noqa: BLE001 - Facturen mag de koppeling nooit breken
            log.warning("facturen: pdf-verzoek mislukt (%s)", type(e).__name__)
            return _tekst(503, ZIN_FACTUREN_STUK)

    async def draai(self) -> None:
        host = "127.0.0.1" if self.op_pc else "0.0.0.0"
        async with serve(self._sessie, host, self.poort, process_request=self._verzoek,
                         max_size=MAX_WS, ping_interval=30, ping_timeout=20):
            log.info("menu-item Jouw slimme huis luistert op poort %s", self.poort)
            await asyncio.Future()
