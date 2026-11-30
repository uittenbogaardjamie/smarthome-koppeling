"""De schermcode van het portaal in het menu-item (ontwerp §14): alleen ondertekend (0.4.19).

`/`, `/portaal.js` en `/portaal.css` komen via de tunnel van het portaal en draaien in de browser van de bewoner op de
herkomst van Home Assistant zelf (dezelfde als het Rechten-scherm en de websocket). Daarom serveert chat.py ze alleen
als hun sha256 in een manifest staat dat ondertekend is met de vaste sleutel van de dienst (dezelfde als de kaart,
`kaart.PUBLIEK`). Het portaal heeft de geheime sleutel niet; een gehackt portaal kan dus geen eigen code leveren.

Manifest: {"nummer": int, "bestanden": {"/": sha256, "/portaal.js": …, "/portaal.css": …}, "handtekening": base64}.
Getekend: "portaal-scherm\\n<nummer>\\n" + per pad in vaste volgorde "<pad> <sha256>\\n" (platform/app/scherm.py).
Het nummer loopt alleen op: het hoogste dat het kastje ooit aannam staat in /data/scherm.json, lager wordt geweigerd.
Er is bewust geen optie of omgevingsvariabele om de sleutel of de controle te veranderen.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import threading

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .grens import Geweigerd, Ongeldig
from .kaart import PUBLIEK

PADEN = ("/", "/portaal.js", "/portaal.css")  # vaste volgorde: zo wordt er getekend
SHA = re.compile(r"[0-9a-f]{64}")
MAX_NUMMER = 2 ** 53


def sha(inhoud: str) -> str:
    return hashlib.sha256(inhoud.encode("utf-8")).hexdigest()


def bericht(nummer: int, bestanden: dict) -> bytes:
    return ("portaal-scherm\n" + str(nummer) + "\n" + "".join(f"{p} {bestanden[p]}\n" for p in PADEN)).encode()


def _verifieer(handtekening: bytes, data: bytes) -> None:
    """Gooit InvalidSignature als de handtekening niet van de dienst is."""
    Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIEK)).verify(handtekening, data)


def controleer(m) -> tuple[int, dict]:
    """Geeft (nummer, bestanden) als het manifest klopt en ondertekend is; anders Ongeldig/Geweigerd."""
    if not isinstance(m, dict):
        raise Ongeldig("manifest moet een object zijn")
    nummer, bestanden, handtekening = m.get("nummer"), m.get("bestanden"), m.get("handtekening")
    if type(nummer) is not int or not 0 < nummer < MAX_NUMMER:  # type(): ook geen bool
        raise Ongeldig("ongeldig nummer")
    if not (isinstance(bestanden, dict) and len(bestanden) == len(PADEN) and set(bestanden) == set(PADEN)
            and all(isinstance(v, str) and SHA.fullmatch(v) for v in bestanden.values())):
        raise Ongeldig("ongeldige bestandenlijst")
    if not isinstance(handtekening, str) or len(handtekening) > 200:
        raise Ongeldig("ongeldige handtekening")
    try:
        ruw = base64.b64decode(handtekening, validate=True)
    except ValueError:
        raise Ongeldig("handtekening is geen base64") from None
    try:
        _verifieer(ruw, bericht(nummer, bestanden))
    except (InvalidSignature, ValueError):
        raise Geweigerd("handtekening van het scherm klopt niet") from None
    return nummer, {p: bestanden[p] for p in PADEN}


class Scherm:
    """Het geldende manifest (alleen in het geheugen; komt na een herstart met 'welkom' of het eerste antwoord) en het
    hoogste nummer ooit (in /data). neem() loopt in de asyncio-lus, stand() ook vanuit een werkthread (status)."""

    def __init__(self, opslag):
        self._opslag = opslag
        self._slot = threading.Lock()
        self._hoogste = opslag.scherm_hoogste()
        self._geldig: tuple[int, dict] | None = None

    def neem(self, m) -> int:
        """Controleert en neemt het manifest aan (gelijk of hoger dan het hoogste ooit). Fout: niets verandert."""
        nummer, bestanden = controleer(m)
        with self._slot:
            if nummer < self._hoogste:
                raise Geweigerd("scherm-uitgave is ouder dan wat het kastje al aannam")
            if nummer > self._hoogste:
                self._opslag.bewaar_scherm_hoogste(nummer)
                self._hoogste = nummer
            self._geldig = (nummer, bestanden)
        return nummer

    def sha_voor(self, pad: str) -> str | None:
        with self._slot:
            return self._geldig[1].get(pad) if self._geldig else None

    def klopt(self, pad: str, inhoud) -> bool:
        verwacht = self.sha_voor(pad)
        return bool(verwacht) and isinstance(inhoud, str) and hmac.compare_digest(sha(inhoud), verwacht)

    def stand(self) -> dict:
        """Voor 'hallo' en 'status': wat het kastje nu aanneemt en het hoogste ooit (None = nog nooit)."""
        with self._slot:
            return {"nummer": self._geldig[0] if self._geldig else None, "hoogste": self._hoogste or None}
