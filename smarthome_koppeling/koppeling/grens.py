"""De grens in het huis voor lezen en direct schrijven (bedienen, ruimtes, schakelaars).

Even streng of strenger dan platform/app/ha.py en schrijf.py. Wat het portaal stuurt, is invoer: alles wordt hier
opnieuw gecontroleerd tegen de stand van het huis en de lokale opties (die het portaal niet kan wijzigen).
Voorstellen (automatiseringen, scènes, scripts, dashboards) staan in voorstel.py.

Auto (0.4.26, voertuig.py): een entiteit van een gekoppelde auto herkent het kastje aan het platform in het
entiteitenregister. Laden en voorverwarmen (switch, climate) alleen met het huisrecht "Auto bedienen" (en daarna de gewone
regels); slot, ramen, klep en knoppen nooit. Zonder geladen registers valt dat niet te zien: dan weigert Huis (dicht).
"""
from __future__ import annotations

import math
import re
import threading
import time

from . import voertuig
from .ha import Ha, HaFout
from .instellingen import Instellingen
from .opslag import Opslag


class Geweigerd(Exception):
    code = "geweigerd"


class Ongeldig(Exception):
    code = "ongeldig"


# Eén schrijfactie tegelijk in dit huis (ook voorstellen).
SCHRIJF_SLOT = threading.Lock()

# ---------------------------------------------------------------- lezen
REST_LEZEN = ("/api/states", "/api/config", "/api/logbook/", "/api/history/period/")
WS_LEZEN = frozenset({
    "get_states", "get_config", "get_services", "validate_config", "search/related",
    "config/area_registry/list", "config/device_registry/list", "config/entity_registry/list",
    "lovelace/config", "lovelace/dashboards/list", "automation/config", "config/auth/list",
})
GEVOELIG = ("token", "picture", "latitude", "longitude", "gps", "password", "api_key", "access", "secret")
MAX_WS_OPDRACHTEN = 10


def _schoon(obj, diepte: int = 0):
    """Gevoelige attributen weghalen uit elke state (ook in geschiedenis-lijsten)."""
    if diepte > 6:
        return obj
    if isinstance(obj, list):
        return [_schoon(x, diepte + 1) for x in obj]
    if isinstance(obj, dict):
        if isinstance(obj.get("attributes"), dict):
            obj = {**obj, "attributes": {k: v for k, v in obj["attributes"].items()
                                         if not any(g in k.lower() for g in GEVOELIG)}}
        if "a" in obj and isinstance(obj.get("a"), dict):  # compacte geschiedenis
            obj = {**obj, "a": {k: v for k, v in obj["a"].items() if not any(g in k.lower() for g in GEVOELIG)}}
        return {k: _schoon(v, diepte + 1) if isinstance(v, (list, dict)) else v for k, v in obj.items()}
    return obj


def lees_rest(ha: Ha, data: dict):
    pad = str(data.get("pad") or "")
    if not pad.startswith(REST_LEZEN) or "camera_proxy" in pad or ".." in pad:
        raise Geweigerd(f"lezen van {pad or '(leeg)'} is niet toegestaan")
    params = data.get("params") or None
    if params is not None and (not isinstance(params, dict) or
                               not all(isinstance(k, str) and isinstance(v, (str, int, float, type(None))) for k, v in params.items())):
        raise Ongeldig("params moet een object met eenvoudige waarden zijn")
    return _schoon(ha.rest("GET", pad, params=params))


def lees_ws(ha: Ha, data: dict):
    opdrachten = data.get("opdrachten")
    if not isinstance(opdrachten, list) or not 1 <= len(opdrachten) <= MAX_WS_OPDRACHTEN:
        raise Ongeldig(f"opdrachten moet 1 tot {MAX_WS_OPDRACHTEN} opdrachten bevatten")
    for o in opdrachten:
        if not isinstance(o, dict) or o.get("type") not in WS_LEZEN:
            raise Geweigerd(f"opdracht niet toegestaan: {o.get('type') if isinstance(o, dict) else o}")
        if "id" in o:
            raise Ongeldig("geef geen eigen id mee")
    return _schoon(ha.ws(opdrachten))


# ---------------------------------------------------------------- huisstand
# Wat de assistent in dit huis mag, staat sinds ontwerp §14 in /data/rechten.json (rechten.py), niet meer in helpers.
from .rechten import HUIS_UITLEG as UITLEG, Rechten  # noqa: E402


class Huis:
    def __init__(self, ha: Ha, registers: bool = True):
        opdr = [{"type": "get_states"}]
        if registers:
            opdr += [{"type": "config/area_registry/list"}, {"type": "config/device_registry/list"},
                     {"type": "config/entity_registry/list"}]
        uit = ha.ws(opdr, streng=True)
        self.registers = registers  # zonder registers geen platform: een auto valt dan niet te herkennen
        self.states = {s["entity_id"]: s for s in uit[0]}
        self.areas = {a["area_id"]: a for a in (uit[1] if registers else [])}
        self.devices = {d["id"]: d for d in (uit[2] if registers else [])}
        self.entities = {e["entity_id"]: e for e in (uit[3] if registers else [])}

    def platform(self, eid) -> str | None:
        """De integratie die deze entiteit maakte (entiteitenregister). Zonder geladen registers: Geweigerd, nooit
        None, want None betekent "geen auto" en dat zou een auto openzetten."""
        if not self.registers:
            raise Geweigerd("het kastje kon niet nagaan of dit bij een auto hoort (register niet gelezen)")
        p = (self.entities.get(eid) or {}).get("platform") if isinstance(eid, str) else None
        return p if isinstance(p, str) else None

    def voertuig_dicht(self, eid, mag: bool) -> str | None:
        """Een zin voor de bewoner als het portaal deze entiteit niet mag bedienen omdat hij bij een auto hoort, anders
        None. mag: staat het huisrecht "Auto bedienen" aan (voertuig_mag)?"""
        reden = voertuig.dicht(self.platform(eid), eid, mag)
        if reden == "recht":
            return (f"{eid} hoort bij een auto; '{voertuig.RECHT_NAAM}' staat uit in dit huis; een beheerder kan dat "
                    "aanzetten in Home Assistant (Jouw slimme huis → Rechten)")
        if reden:
            return f"{eid} hoort bij een auto; het slot, de ramen en de knoppen van een auto kunnen nooit via het portaal"
        return None

    def voertuig_apparaat(self, device_id) -> bool:
        """Heeft dit apparaat een entiteit van een auto? (een actie op apparaatniveau: niet te zien welke entiteit)"""
        if not self.registers:
            raise Geweigerd("het kastje kon niet nagaan of dit apparaat een auto is (register niet gelezen)")
        return isinstance(device_id, str) and any(
            e.get("device_id") == device_id and voertuig.is_voertuig(e.get("platform")) for e in self.entities.values())

    def ruimte(self, eid: str) -> str | None:
        e = self.entities.get(eid) or {}
        return e.get("area_id") or (self.devices.get(e.get("device_id")) or {}).get("area_id")

    def verborgen(self, eid: str) -> bool:
        e = self.entities.get(eid) or {}
        return bool(e.get("hidden_by") or e.get("entity_category") or e.get("disabled_by"))

    def aan(self, eid: str) -> bool:
        return (self.states.get(eid) or {}).get("state") == "on"

    def attr(self, eid: str) -> dict:
        return (self.states.get(eid) or {}).get("attributes", {})


def is_garage(huis: Huis, eid: str) -> bool:
    a = huis.attr(eid)
    tekst = f"{eid} {a.get('friendly_name', '')}".lower()
    return a.get("device_class") in ("garage", "gate") or any(w in tekst for w in ("garage", "poort", "gate"))


def eis_recht(inst: Instellingen, opslag: Opslag, soort: str) -> None:
    """Het huisrecht moet aan staan in /data/rechten.json (alleen te wijzigen in HA, door een beheerder)."""
    if not Rechten(opslag, inst).huis_mag(soort):
        raise Geweigerd(f"'{UITLEG[soort]}' staat uit in dit huis; een beheerder kan dat aanzetten in Home Assistant "
                        "(Jouw slimme huis → Rechten)")


def voertuig_mag(inst: Instellingen, opslag: Opslag) -> bool:
    """Staat het huisrecht "Auto bedienen" aan? (ontbreekt in rechten.json = uit)"""
    return Rechten(opslag, inst).huis_mag(voertuig.RECHT)


def eis_schrijven(inst: Instellingen) -> None:
    if inst.alleen_lezen:
        raise Geweigerd("deze koppeling staat op alleen lezen (optie in de add-on)")


# ---------------------------------------------------------------- bedienen (zoals schrijf.py)
# Een switch of climate van een auto valt hier ook onder, maar alleen met het huisrecht "Auto bedienen" (zie
# controleer_bedien_doelen); zonder dat recht is laden of voorverwarmen geen stekker of thermostaat.
BEDIEN_DIENSTEN = frozenset({
    ("light", "turn_on"), ("light", "turn_off"),
    ("switch", "turn_on"), ("switch", "turn_off"),
    ("climate", "turn_on"), ("climate", "set_temperature"), ("climate", "set_hvac_mode"),  # nooit turn_off
})
MAX_DOELEN = 20


def _ids(target) -> list[str]:
    if not isinstance(target, dict) or set(target) - {"entity_id"}:
        raise Geweigerd("alleen losse apparaten (entity_id) als doel; geen ruimtes, apparaten of labels")
    ids = target.get("entity_id")
    ids = [ids] if isinstance(ids, str) else ids
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_DOELEN or not all(isinstance(i, str) for i in ids):
        raise Ongeldig(f"geef 1 tot {MAX_DOELEN} entity_id's")
    return list(dict.fromkeys(ids))


# Alleen voor een lamp via een tegel van het Thuis-scherm (thuis.py), niet voor bedien: hoe een lamp eruitziet
# (kleur, wittint, overgang). Dat is geen nieuw soort risico. Elk veld met een controle op soort en bereik.
def _getal(v, laag: float, hoog: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and laag <= v <= hoog


def _kleur(v) -> bool:
    return isinstance(v, list) and 2 <= len(v) <= 5 and all(_getal(x, 0, 65535) for x in v)


def _korte_tekst(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= 40


LICHT_UITERLIJK = {
    "brightness_pct": (lambda v: _getal(v, 1, 100), "helderheid moet tussen 1 en 100 procent liggen"),
    "brightness": (lambda v: _getal(v, 0, 255), "brightness moet tussen 0 en 255 liggen"),
    "color_temp": (lambda v: _getal(v, 1, 100000), "color_temp moet een getal zijn"),
    "color_temp_kelvin": (lambda v: _getal(v, 1, 100000), "color_temp_kelvin moet een getal zijn"),
    "kelvin": (lambda v: _getal(v, 1, 100000), "kelvin moet een getal zijn"),
    "rgb_color": (_kleur, "rgb_color moet een lijst van 2 tot 5 getallen zijn"),
    "rgbw_color": (_kleur, "rgbw_color moet een lijst van 2 tot 5 getallen zijn"),
    "rgbww_color": (_kleur, "rgbww_color moet een lijst van 2 tot 5 getallen zijn"),
    "hs_color": (_kleur, "hs_color moet een lijst van 2 tot 5 getallen zijn"),
    "xy_color": (_kleur, "xy_color moet een lijst van 2 tot 5 getallen zijn"),
    "color_name": (_korte_tekst, "color_name moet een korte tekst zijn"),
    "effect": (_korte_tekst, "effect moet een korte tekst zijn"),
    "transition": (lambda v: _getal(v, 0, 300), "transition moet tussen 0 en 300 seconden liggen"),
    "white": (lambda v: v is True or _getal(v, 0, 255), "white moet een getal of true zijn"),
}


def controleer_bedien_velden(inst: Instellingen, opslag: Opslag, dom, dienst, sd, uiterlijk: bool = False) -> None:
    """Welke dienst en welke instellingen (zonder het huis te lezen en zonder rechten). Gedeeld door bedien en de
    Thuis-tegels (thuis.py). uiterlijk=True (alleen het tegelpad): een lamp mag ook kleur, wittint en overgang."""
    if (dom, dienst) not in BEDIEN_DIENSTEN:
        raise Geweigerd(f"dienst niet toegestaan: {dom}.{dienst}")
    if not isinstance(sd, dict):
        raise Ongeldig("service_data moet een object zijn")
    if dom == "light" and dienst == "turn_on" and uiterlijk:
        for k, v in sd.items():
            if k not in LICHT_UITERLIJK:
                raise Geweigerd(f"bij een lamp alleen helderheid, kleur, wittint, effect en overgang (niet '{k}')")
            if not LICHT_UITERLIJK[k][0](v):
                raise Geweigerd(LICHT_UITERLIJK[k][1])
    elif dom == "light" and dienst == "turn_off" and uiterlijk:
        if set(sd) - {"transition"}:
            raise Geweigerd("bij een lamp uitzetten alleen een overgang (transition)")
        if "transition" in sd and not LICHT_UITERLIJK["transition"][0](sd["transition"]):
            raise Geweigerd(LICHT_UITERLIJK["transition"][1])
    elif dom == "light" and dienst == "turn_on":
        if set(sd) - {"brightness_pct"}:
            raise Geweigerd("bij een lamp alleen helderheid (brightness_pct)")
        if "brightness_pct" in sd and not (isinstance(sd["brightness_pct"], (int, float)) and 1 <= sd["brightness_pct"] <= 100):
            raise Geweigerd("helderheid moet tussen 1 en 100 procent liggen")
    elif dom == "climate":
        if set(sd) - {"temperature", "hvac_mode"}:
            raise Geweigerd("onbekende instelling voor de thermostaat")
        if sd.get("hvac_mode") == "off" or (dienst == "set_hvac_mode" and not sd.get("hvac_mode")):
            raise Geweigerd("de verwarming uitzetten mag niet")
        if "temperature" in sd:
            t = sd["temperature"]
            r = Rechten(opslag, inst).stand()  # grenzen van de bewoner, altijd binnen de buitengrenzen uit de opties
            if not isinstance(t, (int, float)) or not r["temp_min"] <= float(t) <= r["temp_max"]:
                raise Geweigerd(f"temperatuur buiten de grenzen van dit huis ({r['temp_min']:g}–{r['temp_max']:g} °C)")
    elif sd:
        raise Geweigerd("deze dienst heeft geen extra instellingen")


def controleer_bedien_opdracht(inst: Instellingen, opslag: Opslag, dom, dienst, sd, uiterlijk: bool = False) -> None:
    """controleer_bedien_velden plus het recht bedienen of temperatuur."""
    controleer_bedien_velden(inst, opslag, dom, dienst, sd, uiterlijk)
    eis_recht(inst, opslag, "temperatuur" if dom == "climate" else "bedienen")


def controleer_bedien_doelen(huis: Huis, dom: str, ids: list[str], sd: dict, nu: bool = True,
                             auto: bool = False) -> dict:
    """Elk doel tegen de stand van het huis (gedeeld door bedien en de Thuis-tegels). Geeft de oude stand terug.
    nu=False (keuren van een Thuis-tegel): zonder wat alleen van het moment afhangt (niet bereikbaar).
    auto: staat "Auto bedienen" aan (voertuig_mag)? Standaard niet: wie het vergeet mee te geven, houdt de auto dicht."""
    for i in ids:
        if i.split(".", 1)[0] != dom:
            raise Geweigerd(f"{i} is geen {dom}")
        if i not in huis.states:
            raise Ongeldig(f"{i} bestaat niet")
        reden = huis.voertuig_dicht(i, auto)
        if reden:
            raise Geweigerd(reden)
        if huis.verborgen(i) or not huis.ruimte(i):
            raise Geweigerd(f"{i} is geen apparaat van de bewoner (systeemonderdeel of niet in een ruimte)")
        if dom in ("light", "switch") and is_garage(huis, i):
            raise Geweigerd(f"{i} hoort bij een garagedeur of poort")
        if nu and huis.states[i].get("state") == "unavailable":
            raise Geweigerd(f"{i} is niet bereikbaar")
        if dom == "climate" and sd.get("hvac_mode") and sd["hvac_mode"] not in (huis.attr(i).get("hvac_modes") or []):
            raise Ongeldig(f"stand '{sd['hvac_mode']}' kan niet bij {i}")
    return {i: {"stand": huis.states[i].get("state"),
                **{k: huis.attr(i)[k] for k in ("brightness", "temperature", "hvac_mode") if huis.attr(i).get(k) is not None}}
            for i in ids}


def bedien(ha: Ha, inst: Instellingen, opslag: Opslag, data: dict) -> dict:
    eis_schrijven(inst)
    dom, dienst = data.get("domain"), data.get("service")
    if (dom, dienst) not in BEDIEN_DIENSTEN:
        raise Geweigerd(f"dienst niet toegestaan: {dom}.{dienst}")
    sd = data.get("service_data") or {}
    if not isinstance(sd, dict):
        raise Ongeldig("service_data moet een object zijn")
    ids = _ids(data.get("target"))
    controleer_bedien_opdracht(inst, opslag, dom, dienst, sd)
    with SCHRIJF_SLOT:
        huis = Huis(ha)
        oud = controleer_bedien_doelen(huis, dom, ids, sd, auto=voertuig_mag(inst, opslag))
        try:
            ha.ws([{"type": "call_service", "domain": dom, "service": dienst, "service_data": sd,
                    "target": {"entity_id": ids}}], streng=True)
        except HaFout:
            opslag.journaal("bedien", ",".join(ids), oud, {"dienst": f"{dom}.{dienst}", **sd}, False)
            raise
        opslag.journaal("bedien", ",".join(ids), oud, {"dienst": f"{dom}.{dienst}", **sd}, True)
        time.sleep(0.6)
        na = Huis(ha, registers=False)
    ha.logboek(f"{dom}.{dienst} op {', '.join(ids)} (via het portaal)")
    return {"oud": oud, "nu": {i: na.states.get(i, {}).get("state") for i in ids}}


# ---------------------------------------------------------------- register (verplaatsen, hernoemen, ruimtes)
ICOON = re.compile(r"^mdi:[a-z0-9]+(-[a-z0-9]+)*$")


def _controleer_hernoem(o: dict) -> dict:
    """Naam: 1 tot 50 tekens (of None = terug naar de naam van de fabrikant). Icoon: mdi:… (of None = standaard)."""
    o = dict(o)
    for veld in ("name", "name_by_user"):
        if veld in o and o[veld] is not None:
            naam = " ".join(str(o[veld]).split())
            if not 1 <= len(naam) <= 50:
                raise Ongeldig("naam: 1 tot 50 tekens")
            o[veld] = naam
    if "icon" in o and o["icon"] is not None and not (isinstance(o["icon"], str) and ICOON.match(o["icon"]) and len(o["icon"]) <= 64):
        raise Ongeldig("icoon moet een mdi-icoon zijn, bijvoorbeeld mdi:lamp")
    return o


def register(ha: Ha, inst: Instellingen, opslag: Opslag, data: dict) -> dict:
    eis_schrijven(inst)
    o = data.get("opdracht")
    if not isinstance(o, dict):
        raise Ongeldig("opdracht ontbreekt")
    t = o.get("type")
    # Per opdracht de toegestane veldensets: verplaatsen (area_id) óf hernoemen (naam en/of icoon), nooit gemengd.
    sleutels = {
        "config/entity_registry/update": [{"type", "entity_id", "area_id"}, {"type", "entity_id", "name"},
                                          {"type", "entity_id", "icon"}, {"type", "entity_id", "name", "icon"}],
        "config/device_registry/update": [{"type", "device_id", "area_id"}, {"type", "device_id", "name_by_user"}],
        "config/area_registry/create": [{"type", "name"}],
        "config/area_registry/delete": [{"type", "area_id"}],
    }
    if t not in sleutels:
        raise Geweigerd(f"registeropdracht niet toegestaan: {t}")
    if set(o) not in sleutels[t]:
        raise Geweigerd(f"bij {t} alleen de velden " + " of ".join(", ".join(sorted(s - {"type"})) for s in sleutels[t]))
    hernoem = t in ("config/entity_registry/update", "config/device_registry/update") and "area_id" not in o
    if hernoem:
        o = _controleer_hernoem(o)
    with SCHRIJF_SLOT:
        huis = Huis(ha)
        if hernoem:
            eis_recht(inst, opslag, "hernoemen")
            if t == "config/entity_registry/update":
                e = huis.entities.get(o["entity_id"])
                if not e:
                    raise Ongeldig("entiteit staat niet in het register")
                if huis.verborgen(o["entity_id"]):
                    raise Geweigerd("dit is een systeemonderdeel; dat hernoem je in Home Assistant zelf")
                doel, oud = o["entity_id"], {k: e.get(k) for k in ("name", "icon") if k in o}
            else:
                d = huis.devices.get(o["device_id"])
                if not d:
                    raise Ongeldig("apparaat bestaat niet")
                doel, oud = o["device_id"], {"name_by_user": d.get("name_by_user")}
        elif t in ("config/entity_registry/update", "config/device_registry/update"):
            eis_recht(inst, opslag, "verplaatsen")
            if o["area_id"] is not None and o["area_id"] not in huis.areas:
                raise Ongeldig("die ruimte bestaat niet")
            if t == "config/entity_registry/update":
                e = huis.entities.get(o["entity_id"])
                if not e:
                    raise Ongeldig("entiteit staat niet in het register")
                doel, oud = o["entity_id"], {"area_id": e.get("area_id")}
            else:
                d = huis.devices.get(o["device_id"])
                if not d:
                    raise Ongeldig("apparaat bestaat niet")
                doel, oud = o["device_id"], {"area_id": d.get("area_id")}
        elif t == "config/area_registry/create":
            eis_recht(inst, opslag, "ruimtes")
            naam = " ".join(str(o["name"] or "").split())
            if not 1 <= len(naam) <= 50:
                raise Ongeldig("naam van de ruimte: 1 tot 50 tekens")
            if any(a["name"].strip().lower() == naam.lower() for a in huis.areas.values()):
                raise Ongeldig("die ruimte bestaat al")
            o = {**o, "name": naam}
            doel, oud = naam, None
        else:
            eis_recht(inst, opslag, "ruimtes")
            a = huis.areas.get(o["area_id"])
            if not a:
                raise Ongeldig("die ruimte bestaat niet")
            doel = o["area_id"]
            oud = {"ruimte": a,
                   "apparaten": [d for d, x in huis.devices.items() if x.get("area_id") == doel],
                   "entiteiten": [e for e, x in huis.entities.items() if x.get("area_id") == doel]}
        try:
            (res,) = ha.ws([o], streng=True)
        except HaFout:
            opslag.journaal(t, doel, oud, o, False)
            raise
        opslag.journaal(t, doel, oud, o, True)
    ha.logboek(f"{t.split('/')[1].replace('_registry', '')} {t.rsplit('/', 1)[1]}: {doel} (via het portaal)")
    return {"oud": oud, "resultaat": res}


# ---------------------------------------------------------------- schakelaars (vervallen, ontwerp §14)
def schakelaar(ha: Ha, inst: Instellingen, opslag: Opslag, data: dict) -> dict:
    """Het portaal kan rechten niet meer zetten: die staan in het kastje en zijn alleen in HA te wijzigen."""
    raise Geweigerd("rechten wijzigen kan alleen in Home Assistant (Jouw slimme huis → Rechten), niet vanuit het portaal")


def veilig_id(v) -> str:
    v = str(v or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", v):
        raise Ongeldig("voorstel_id: 1 tot 40 tekens (letters, cijfers, - en _)")
    return v
