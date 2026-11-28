"""De dashboardkaart van de dienst (glas-tegel) in het huis zetten en bijwerken (besluit 166/167).

Het portaal stuurt de kaart; deze module zet hem neer, maar alleen als:
- de handtekening klopt met de vaste publieke sleutel hieronder (het portaal heeft de geheime sleutel niet, dus ook een
  gehackt portaal kan geen eigen JavaScript in het huis zetten);
- de versie hoger is dan wat er al staat (geen oude versie terugzetten).

Schrijft alleen in <HA-config>/www/glas-tegel/ en meldt alleen de bron /local/glas-tegel/… aan. Bij opzeggen halen wij
de kaart met de hand weg (checklist 12, besluit 169); de add-on zelf haalt nooit iets weg (ook niet bij een storing).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .grens import Geweigerd, Ongeldig

PUBLIEK = "N+fekmcddH1DxSLNrrkKJHf51NypJEwgQqhvU0IvKe4="  # glas-tegel/uitgeven.py; nieuwe sleutel = nieuwe add-on-versie
MAP = ("www", "glas-tegel")
BESTAND = "glas-tegel.js"
URL = "/local/glas-tegel/glas-tegel.js"
MAX_GROOTTE = 1024 * 1024
VERSIE_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")


def _v(versie: str) -> tuple[int, ...]:
    return tuple(int(x) for x in versie.split("."))


def _map(inst):
    if inst.ha_config is None:
        raise Geweigerd("deze add-on kan geen kaart neerzetten (geen HA-configmap)")
    return inst.ha_config.joinpath(*MAP)


def geinstalleerd(inst) -> str | None:
    """Versie die nu in het huis staat (None = geen kaart of geen map). Gaat mee in 'hallo'."""
    if inst.ha_config is None:
        return None
    try:
        v = json.loads(inst.ha_config.joinpath(*MAP, "versie.json").read_text(encoding="utf-8")).get("versie")
        return v if isinstance(v, str) and VERSIE_RE.match(v) else None
    except (OSError, ValueError):
        return None


def controleer(data: dict) -> tuple[str, str]:
    """Geeft (versie, inhoud) als alles klopt; anders Ongeldig/Geweigerd."""
    versie, inhoud = data.get("versie"), data.get("inhoud")
    sha, handtekening = data.get("sha256"), data.get("handtekening")
    if not (isinstance(versie, str) and VERSIE_RE.match(versie)):
        raise Ongeldig("ongeldige versie")
    if not isinstance(inhoud, str) or not inhoud or len(inhoud.encode("utf-8")) > MAX_GROOTTE:
        raise Ongeldig("ongeldige of te grote kaart")
    if not (isinstance(sha, str) and isinstance(handtekening, str)):
        raise Ongeldig("sha256 en handtekening ontbreken")
    if hashlib.sha256(inhoud.encode("utf-8")).hexdigest() != sha:
        raise Geweigerd("kaart klopt niet met de sha256")
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIEK)).verify(
            base64.b64decode(handtekening, validate=True), b"glas-tegel\n" + versie.encode() + b"\n" + sha.encode())
    except (InvalidSignature, ValueError):
        raise Geweigerd("handtekening van de kaart klopt niet") from None
    return versie, inhoud


def _schrijf(pad, tekst: str) -> None:
    tmp = pad.with_name(pad.name + ".nieuw")
    tmp.write_text(tekst, encoding="utf-8", newline="")
    os.replace(tmp, pad)


def _bron(ha, versie: str) -> str:
    """Zorgt dat precies één dashboardbron naar onze kaart wijst, met ?v=<versie> (zodat browsers de nieuwe laden)."""
    url = f"{URL}?v={versie}"
    (bronnen,) = ha.ws([{"type": "lovelace/resources"}], streng=True)
    eigen = [b for b in bronnen or [] if str(b.get("url", "")).split("?")[0] == URL]
    if not eigen:
        ha.ws([{"type": "lovelace/resources/create", "res_type": "module", "url": url}], streng=True)
        return "aangemeld"
    b = eigen[0]
    if b.get("url") != url or b.get("type") != "module":
        ha.ws([{"type": "lovelace/resources/update", "resource_id": b["id"], "res_type": "module", "url": url}],
              streng=True)
        return "bijgewerkt"
    return "ongewijzigd"


def zet_sleutel(inst, dagen: int) -> str | None:
    """Sleutel voor de kaart (besluit 170): geldig tot nu + dagen. Alleen na 'welkom' van het portaal (dus alleen zolang
    het huis gekoppeld is); zonder nieuwe sleutel gaat de kaart na die dagen op slot. Geeft geldig_tot, of None."""
    if inst.ha_config is None or not isinstance(dagen, int) or not 1 <= dagen <= 60:
        return None
    nu = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    tot = (nu + dt.timedelta(days=dagen)).isoformat()
    m = _map(inst)
    m.mkdir(parents=True, exist_ok=True)
    _schrijf(m / "sleutel.json", json.dumps({"geldig_tot": tot, "gezet": nu.isoformat(), "dagen": dagen}) + chr(10))
    return tot


def installeer(ha, inst, data: dict) -> dict:
    versie, inhoud = controleer(data)
    nu = geinstalleerd(inst)
    if nu and _v(versie) < _v(nu):
        raise Geweigerd(f"versie {versie} is ouder dan wat er staat ({nu})")
    m = _map(inst)
    if nu != versie or not (m / BESTAND).exists():
        m.mkdir(parents=True, exist_ok=True)
        _schrijf(m / BESTAND, inhoud)
        _schrijf(m / "versie.json", json.dumps({"versie": versie, "sha256": data["sha256"]}) + "\n")
        geschreven = True
    else:
        geschreven = False
    bron = _bron(ha, versie)
    if geschreven:
        ha.logboek(f"Dashboardkaart bijgewerkt naar versie {versie}")
    return {"versie": versie, "was": nu, "geschreven": geschreven, "bron": bron}
