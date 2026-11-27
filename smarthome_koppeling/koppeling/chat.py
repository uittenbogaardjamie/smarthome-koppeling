"""Menu-item "Assistent" in HA (ontwerp §12): een kleine webserver achter de ingress van HA.

- GET /, /chat.js, /chat.css: de chatpagina (vaste bestanden uit ./static).
- WS /ws: de browser stuurt {"type": "vraag", "vraag", "gesprek"}; de add-on stuurt die over de bestaande verbinding
  naar het portaal (Koppeling.vraag) en geeft het antwoord terug.
- Alleen verbindingen van de Supervisor-ingress (172.30.32.2), op de pc alleen 127.0.0.1. Wie het is, zeggen de
  ingress-koppen X-Remote-User-Id / -Display-Name (HA zet die na het inloggen).
- Logt alleen ok/fout en duur; nooit de vraag of het antwoord.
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

log = logging.getLogger("koppeling")

STATISCH = Path(__file__).parent / "static"
BESTANDEN = {
    "/": ("chat.html", "text/html; charset=utf-8"),
    "/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
    "/chat.css": ("chat.css", "text/css; charset=utf-8"),
}
INGRESS_IP = "172.30.32.2"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
       "base-uri 'none'; form-action 'none'")
MAX_VRAAG = 1000
HA_ID = re.compile(r"^[0-9a-f]{32}$")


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

    def _bron_ok(self, conn: ServerConnection) -> bool:
        ip = (conn.remote_address or ("?",))[0]
        return ip in self.toegestaan

    async def _verzoek(self, conn: ServerConnection, req: Request):
        if not self._bron_ok(conn):
            return _antwoord(403, b"geweigerd", "text/plain; charset=utf-8")
        pad = req.path.split("?", 1)[0]
        if pad == "/ws" or pad.endswith("/ws"):
            return None  # websocket-handshake gaat door
        if pad.rstrip("/") == "" or pad == "/index.html":
            pad = "/"
        b = BESTANDEN.get(pad)
        if not b:
            return _antwoord(404, b"niet gevonden", "text/plain; charset=utf-8")
        return _antwoord(200, (STATISCH / b[0]).read_bytes(), b[1])

    async def _sessie(self, ws: ServerConnection) -> None:
        h = ws.request.headers if ws.request else Headers()
        hid = (h.get("X-Remote-User-Id") or "").strip().lower()
        hid = hid if HA_ID.match(hid) else ""
        naam = (h.get("X-Remote-User-Display-Name") or h.get("X-Remote-User-Name") or "").strip()[:60]
        await ws.send(json.dumps({"type": "welkom", "naam": naam, "gebruiker": hid or "onbekend",
                                  "portaal": portaal_adres(self.k.inst.portaal_url),
                                  "verbonden": self.k.ws_nu is not None}, ensure_ascii=False))
        try:
            async for ruw in ws:
                try:
                    b = json.loads(ruw)
                except ValueError:
                    continue
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "status":
                    await ws.send(json.dumps({"type": "status", "verbonden": self.k.ws_nu is not None}))
                    continue
                if b.get("type") != "vraag":
                    continue
                tekst = str(b.get("vraag") or "").strip()
                nr = b.get("nr")
                if not tekst:
                    continue
                if len(tekst) > MAX_VRAAG:
                    await ws.send(json.dumps({"type": "antwoord", "nr": nr, "ok": False,
                                              "melding": f"Je vraag is te lang (max. {MAX_VRAAG} tekens)."}))
                    continue
                gesprek = b.get("gesprek") if isinstance(b.get("gesprek"), int) else None
                start = time.monotonic()
                uit = await self.k.vraag({"vraag": tekst, "gesprek": gesprek, "gebruiker": naam, "gebruiker_id": hid})
                log.info("chat: vraag %s in %s ms", "ok" if uit.get("ok") else f"fout ({uit.get('code')})",
                         int((time.monotonic() - start) * 1000))
                await ws.send(json.dumps({"type": "antwoord", "nr": nr, **uit}, ensure_ascii=False))
        except ConnectionClosed:
            pass

    async def draai(self) -> None:
        host = "127.0.0.1" if self.op_pc else "0.0.0.0"
        async with serve(self._sessie, host, self.poort, process_request=self._verzoek,
                         max_size=64 * 1024, ping_interval=30, ping_timeout=20):
            log.info("chat (menu-item Assistent) luistert op poort %s", self.poort)
            await asyncio.Future()
