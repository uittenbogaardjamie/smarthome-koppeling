"""AI voor de apps op dit kastje (0.4.73), zonder Anthropic-sleutel op het kastje.

De add-on Mijn Slimme apps praat met Claude zoals op het dienstkastje (Anthropic-SDK), maar haar ANTHROPIC_BASE_URL
wijst naar haar eigen doorgever, en die stuurt het verzoek hierheen: een kleine http-luisteraar op het interne
hassio-netwerk (AI_POORT, 8096; niet in `ports:`). Hier gaat het als bericht `ai` over de huisverbinding naar het
portaal; dat zet de sleutel erbij, roept Claude aan en stuurt het antwoord terug (`ai_antwoord`).

- Alleen vanaf het interne netwerk, alleen POST /v1/messages, en alleen met de brugsleutel van de apps-add-on als
  x-api-key (dezelfde als in /share/mijn_slimme_apps/brug.json, huisapps.py). Anders 403.
- Zodat de apps weten waar dit is: elke minuut meldt deze add-on zich bij de brug van de apps (POST /_koppeling met de
  brugsleutel); de apps nemen het afzenderadres en de poort over.
- Niets bewaard en niets gelogd behalve dat er een verzoek was; nooit inhoud.
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import ipaddress
import json
import logging
import os
import urllib.request

from . import huisapps

log = logging.getLogger("koppeling.ai")

POORT = int(os.environ.get("KOPPELING_AI_POORT") or "8096")
NETWERKEN = tuple(ipaddress.ip_network(n) for n in
                  (os.environ.get("KOPPELING_AI_NETWERK") or "172.30.32.0/23").split(","))
PADEN = {"/v1/messages", "/v1/messages?beta=true"}
KOPPEN = ("anthropic-version", "anthropic-beta")
MAX_IN = 12 * 1024 * 1024
MAX_KOP = 16 * 1024
WACHT = 330          # het portaal wacht 320 s op Claude (prijzen opzoeken kan minuten duren)
MAX_TEGELIJK = 4
AANMELDEN_ELKE = 60


def fout(status: int, soort: str, zin: str) -> dict:
    body = json.dumps({"type": "error", "error": {"type": soort, "message": zin}}).encode()
    return {"status": status, "body": base64.b64encode(body).decode("ascii")}


def _meld(b: dict) -> None:
    req = urllib.request.Request(f"http://{b['host']}:{b['poort']}/_koppeling", method="POST",
                                 data=json.dumps({"poort": POORT}).encode(),
                                 headers={huisapps.KOP_SLEUTEL: b["sleutel"], "content-type": "application/json"})
    with huisapps._opener.open(req, timeout=10) as r:
        r.read(1000)


class AiDoorgever:
    def __init__(self, koppeling):
        self.k = koppeling
        self.bezig = 0
        self._gemeld: bool | None = None

    async def draai(self) -> None:
        server = await asyncio.start_server(self._klant, "0.0.0.0", POORT)
        t = asyncio.create_task(self._aanmelden())
        log.info("AI voor de apps: klaar op poort %s (via het portaal)", POORT)
        try:
            async with server:
                await server.serve_forever()
        finally:
            t.cancel()

    async def _aanmelden(self) -> None:
        while True:
            b = huisapps.brug()
            ok = False
            if b:
                try:
                    await asyncio.to_thread(_meld, b)
                    ok = True
                except Exception as e:  # noqa: BLE001 - geen apps of nog aan het starten: later opnieuw
                    if self._gemeld is not False:
                        log.info("AI voor de apps: apps-add-on nog niet bereikbaar (%s)", type(e).__name__)
            if ok and self._gemeld is not True:
                log.info("AI voor de apps: aangemeld bij de apps-add-on")
            self._gemeld = ok if b else self._gemeld
            await asyncio.sleep(AANMELDEN_ELKE)

    async def _klant(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            status, body = await self._verwerk(r, w)
        except Exception as e:  # noqa: BLE001 - één verzoek mag de luisteraar nooit stoppen
            log.warning("AI voor de apps: fout (%s)", type(e).__name__)
            status, body = 500, base64.b64decode(fout(500, "api_error", "Fout in de koppeling.")["body"])
        try:
            w.write(f"HTTP/1.1 {status} X\r\ncontent-type: application/json\r\ncontent-length: {len(body)}\r\n"
                    "connection: close\r\n\r\n".encode() + body)
            await w.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            w.close()

    async def _verwerk(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> tuple[int, bytes]:
        def f(status, soort, zin):
            return status, base64.b64decode(fout(status, soort, zin)["body"])

        peer = (w.get_extra_info("peername") or ("",))[0]
        try:
            if not any(ipaddress.ip_address(peer) in n for n in NETWERKEN):
                return f(403, "permission_error", "Geen toegang.")
        except ValueError:
            return f(403, "permission_error", "Geen toegang.")
        try:
            kop = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 15)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
            return f(400, "invalid_request_error", "Onleesbaar verzoek.")
        if len(kop) > MAX_KOP:
            return f(400, "invalid_request_error", "Onleesbaar verzoek.")
        regels = kop.decode("latin-1").split("\r\n")
        deel = regels[0].split(" ")
        koppen = {}
        for regel in regels[1:]:
            if ":" in regel:
                k, v = regel.split(":", 1)
                koppen[k.strip().lower()] = v.strip()
        b = huisapps.brug()
        if not b or not hmac.compare_digest(koppen.get("x-api-key", "").encode(), b["sleutel"].encode()):
            return f(403, "permission_error", "Geen toegang.")
        if len(deel) != 3 or deel[0] != "POST" or deel[1] not in PADEN:
            return f(404, "not_found_error", "Dit adres bestaat hier niet.")
        lengte = koppen.get("content-length", "")
        if not lengte.isdigit() or int(lengte) > MAX_IN:
            return f(413, "request_too_large", "Dat is te groot.")
        try:
            body = await asyncio.wait_for(r.readexactly(int(lengte)), 120)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError):
            return f(400, "invalid_request_error", "Onvolledig verzoek.")
        if self.bezig >= MAX_TEGELIJK:
            return f(429, "rate_limit_error", "Even geduld: er lopen al een paar verzoeken.")
        self.bezig += 1
        try:
            uit = await self.k.ai({"pad": deel[1], "koppen": {k: koppen[k] for k in KOPPEN if k in koppen},
                                   "body": base64.b64encode(body).decode("ascii")})
        finally:
            self.bezig -= 1
        try:
            terug = base64.b64decode(uit.get("body") or "", validate=True)
        except ValueError:
            return f(502, "api_error", "Onleesbaar antwoord van het portaal.")
        status = uit.get("status") if isinstance(uit.get("status"), int) and 100 <= uit["status"] < 600 else 502
        return status, terug
