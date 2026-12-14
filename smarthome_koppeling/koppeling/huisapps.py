"""De apps van dit kastje van buitenaf (0.4.71): verzoeksoort `huisapps`.

Het portaal (/mijn/huisapps/…, alleen een bewoner van dit huis) stuurt één http-verzoek over de huisverbinding; hier
gaat het naar de add-on Mijn Slimme apps op het interne hassio-netwerk, naar haar brug (poort 8097) met de sleutel
van dit kastje. Die sleutel en het adres staan in /share/mijn_slimme_apps/brug.json; de apps-add-on schrijft dat
bestand zelf. Ontwerp: smarthome-extern docs/ontwerp-apps-via-huisverbinding.md.

Wat het portaal stuurt is invoer: methode, pad, koppen en grootte worden hier opnieuw gecontroleerd. Alleen naar die
ene add-on (host eindigt op -mijn-slimme-apps). Niets wordt bewaard en niets gelogd behalve soort, duur en ok/fout
(verbinding.py); nooit pad, query, koppen of inhoud.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from . import grens

BRUG = Path(os.environ.get("KOPPELING_SHARE", "/share")) / "mijn_slimme_apps" / "brug.json"
HOST_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}-mijn-slimme-apps$")
PAD_RE = re.compile(r"^(?:koken|kleding|wijn|mijn/apps)(?:/[A-Za-z0-9._~%@+=,;:!$*'()-]*)*$")
METHODEN = {"GET", "POST", "PUT", "DELETE"}
MAX_IN = 16 * 1024 * 1024  # = portaal api_huisapps.MAX_IN; base64 erin blijft onder MAX_BERICHT (32 MB)
MAX_UIT = 20 * 1024 * 1024
MAX_QUERY = 2000
WACHT = 30
KOPPEN_IN = {"content-type", "accept", "accept-language", "if-none-match", "x-portaal", "sec-fetch-site", "cookie"}
KOPPEN_UIT = {"content-type", "cache-control", "etag", "last-modified", "content-disposition", "location",
              "set-cookie", "content-security-policy"}
KOP_SLEUTEL = "X-Mijn-Slimme-Brug"


class _GeenDoorsturen(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # Location gaat terug naar de browser, hier niet volgen
        return None


_opener = urllib.request.build_opener(_GeenDoorsturen, urllib.request.ProxyHandler({}))


def brug() -> dict | None:
    """{host, poort, sleutel} van de apps-add-on, of None (geen apps op dit kastje of een raar bestand)."""
    try:
        b = json.loads(BRUG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(b, dict) or not isinstance(b.get("host"), str) or not HOST_RE.match(b["host"])
            or type(b.get("poort")) is not int or not 0 < b["poort"] < 65536
            or not isinstance(b.get("sleutel"), str) or not 32 <= len(b["sleutel"]) <= 200):
        return None
    return b


def pad_ok(pad) -> bool:
    return isinstance(pad, str) and len(pad) <= 500 and ".." not in pad and "//" not in pad and bool(PAD_RE.match(pad))


def controleer(data) -> tuple[str, str, str, dict, bytes, str]:
    """-> (methode, pad, query, koppen, body, naam) of grens.Ongeldig."""
    if not isinstance(data, dict) or not set(data) <= {"methode", "pad", "query", "koppen", "body", "naam"}:
        raise grens.Ongeldig("ongeldig appverzoek")
    methode, pad, query = data.get("methode"), data.get("pad"), data.get("query", "")
    koppen, body, naam = data.get("koppen") or {}, data.get("body") or "", data.get("naam") or ""
    if methode not in METHODEN or not pad_ok(pad):
        raise grens.Ongeldig("ongeldig pad")
    if not isinstance(query, str) or len(query) > MAX_QUERY or any(c in query for c in "\r\n#"):
        raise grens.Ongeldig("ongeldige query")
    if not isinstance(koppen, dict) or not all(isinstance(k, str) and isinstance(v, str) and k.lower() in KOPPEN_IN
                                               and len(v) <= 8000 and "\r" not in v and "\n" not in v
                                               for k, v in koppen.items()):
        raise grens.Ongeldig("ongeldige koppen")
    if not isinstance(naam, str) or len(naam) > 80 or any(ord(c) < 32 for c in naam):
        raise grens.Ongeldig("ongeldige naam")
    if not isinstance(body, str) or len(body) > MAX_IN * 4 // 3 + 4:
        raise grens.Ongeldig("te groot")
    try:
        ruw = base64.b64decode(body, validate=True) if body else b""
    except (binascii.Error, ValueError):
        raise grens.Ongeldig("ongeldige inhoud") from None
    if len(ruw) > MAX_IN:
        raise grens.Ongeldig("te groot")
    return methode, pad, query, {k.lower(): v for k, v in koppen.items()}, ruw, naam


def verzoek(data) -> dict:
    """Eén verzoek naar de apps. -> {status, koppen: [[naam, waarde]…], body (base64)}."""
    methode, pad, query, koppen, ruw, naam = controleer(data)
    b = brug()
    if b is None:
        return {"status": 404, "koppen": [["content-type", "text/plain; charset=utf-8"]],
                "body": base64.b64encode("Op dit kastje staan (nog) geen apps.".encode()).decode("ascii")}
    url = f"http://{b['host']}:{b['poort']}/{pad}" + (f"?{query}" if query else "")
    h = dict(koppen)
    h[KOP_SLEUTEL] = b["sleutel"]
    if naam:
        h["X-Remote-User-Display-Name"] = naam.encode("utf-8").decode("latin-1")
    req = urllib.request.Request(url, data=ruw if (ruw or methode in ("POST", "PUT")) else None, method=methode,
                                 headers=h)
    try:
        r = _opener.open(req, timeout=WACHT)
    except urllib.error.HTTPError as e:  # 3xx/4xx/5xx van de app: gewoon doorgeven
        r = e
    except (urllib.error.URLError, OSError) as e:
        # Een app die een te grote foto weigert, sluit de verbinding al vóór het einde van de body (0.4.72): dan is
        # het "te groot", niet "het kastje reageert niet".
        reden = getattr(e, "reason", e)
        if ruw and isinstance(reden, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            return {"status": 413, "koppen": [["content-type", "application/json"]],
                    "body": base64.b64encode(json.dumps({"detail": "Die foto is te groot."}).encode()).decode("ascii")}
        raise grens.Geweigerd("De apps op dit kastje reageren nu niet.") from e
    with r:
        inhoud = r.read(MAX_UIT + 1)
        if len(inhoud) > MAX_UIT:
            raise grens.Ongeldig("antwoord te groot")
        uit = [[k.lower(), v] for k, v in r.headers.items() if k.lower() in KOPPEN_UIT]
        return {"status": int(getattr(r, "status", None) or r.code), "koppen": uit,
                "body": base64.b64encode(inhoud).decode("ascii")}
