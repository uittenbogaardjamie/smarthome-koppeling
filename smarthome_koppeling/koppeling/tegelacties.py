"""Welke aanroep mag een tegel van het Thuis-scherm doen? (add-on 0.4.16, ontwerp §16)

Dit bestand staat los: alleen de standaardbibliotheek, geen imports uit de add-on. Het portaal krijgt er een letterlijke
kopie van (een test bewaakt dat ze gelijk blijven), dus het draait aan beide kanten precies hetzelfde.

De regels komen uit de dashboardkaart zelf (glas-tegel/glas-tegel.js, kaart 0.6.1): elke plek waar de kaart
`_dienst(`, `callService(` aanroept. Precies en dicht: wat de kaart niet stuurt, mag niet. Geen extra velden in data,
geen andere entiteit dan die van de tegel, getallen binnen hun bereik, waarden van het juiste type (een bool is geen
getal). Kan de kaart een tegel niet laden (setConfig gooit een fout), dan doet die tegel hier ook niets.

| soort   | wat mag (domein.dienst {velden in data})                                    | waar in de kaart (0.6.1)            |
| ------- | --------------------------------------------------------------------------- | ----------------------------------- |
| licht   | <domein>.toggle {entity_id} als het domein light/switch/input_boolean/fan/   | _schakel (r. 971-979), SCHAKELBAAR  |
|         | automation is, anders homeassistant.toggle {entity_id}                      | (r. 39)                             |
|         | light.turn_on {entity_id, brightness_pct 1-100} en light.turn_off           | _helderheid (r. 981-986), alleen    |
|         | {entity_id}: alleen bij light.* en niet eenvoudig (vegen)                   | via vegen: _kanVegen (r. 830-837)   |
| klimaat | climate.set_temperature {entity_id, temperature: getal}; niet bij plat      | _stap (r. 1044-1061); knoppen niet  |
|         | (geen plus/min). Grenzen van de bewoner controleert het kastje zelf.        | bij plat (_toon_klimaat r. 686)     |
| media   | op entity of een van spelers: media_player.media_play, media_pause,         | _mediaTik (r. 919-928),             |
|         | media_play_pause, turn_on {entity_id};                                      | _media (r. 930-953)                 |
|         | media_previous_track/media_next_track {entity_id}: niet plat, niet          | knoppen: _toon_media (r. 597-606)   |
|         | eenvoudig; volume_up/volume_down {entity_id}: niet plat;                    |                                     |
|         | volume_set {entity_id, volume_level 0-1}: niet (plat én eenvoudig)          | _volume (r. 955-961), vegen         |
|         | uitklappen stuurt niets extra's (alleen een grotere hoes).                  | _toon_media (r. 612-618)            |
| robot   | vacuum.start, vacuum.pause, vacuum.return_to_base {entity_id}               | _robot (r. 1022-1037)               |
| sfeer   | actie: scene|script.turn_on {entity_id: actie};                             | _sfeer (r. 988-999)                 |
|         | input_select.select_option {entity_id: entity (standaard                    | setConfig (r. 293-302)              |
|         | input_select.huismodus), option: modus} (strenger: alleen op input_select.*);|                                     |
|         | acties: precies die (domein.dienst, data)-paren, data = data of {}          |                                     |
| knop    | actie: domein.dienst met precies data; met spelers: één veld (speler_veld,  | _knop (r. 1010-1020), _knopSpeler   |
|         | standaard "speler") = een van spelers (zonder entity). navigatie: niets.    | (r. 1002-1008), setConfig (r. 303)  |
| overig  | sensor, net, kop, welkom, camera, agenda: niets (agenda leest alleen via    | _tik (r. 908-917), _laadAgenda      |
|         | callApi GET; vasthouden opent het venster van HA, geen dienst)              | (r. 771-787), _meerInfo (r. 1063)   |

Strenger dan de kaart: een tegel met `variables` doet hier niets (de kaart haalt daar instellingen uit; het kastje keurt
zulke tegels ook niet), en entity_id moet een tekst zijn (de kaart stuurt nooit een lijst).
"""
from __future__ import annotations

import hashlib
import json
import math
import re

# Gelijk aan de kaart (glas-tegel.js, kaart 0.6.1).
SOORTEN = ("licht", "sfeer", "klimaat", "sensor", "net", "media", "kop", "welkom", "knop", "robot", "camera", "agenda")
MOET_ENTITY = ("licht", "klimaat", "sensor", "net", "media", "robot", "camera")
VELDEN = frozenset({
    "type", "soort", "entity", "name", "icon", "plat", "eenvoudig", "label",
    "modus", "actie", "eenheid", "decimalen", "uitleg", "nachtstand", "iemand_thuis", "variables", "accent", "vorm",
    "spelers", "extra", "extra_decimalen", "extra_eenheid",
    "navigatie", "data", "acties", "speler_veld", "agendas", "dagen", "uitklappen",
    "view_layout", "layout_options", "grid_options", "visibility",
})
SCHAKELBAAR = ("light", "switch", "input_boolean", "fan", "automation")
ACCENTEN = ("amber", "koraal", "mint", "ijs", "lavendel")
VORMEN = ("rond", "strak")
ENTITY = re.compile(r"[a-z_]+\.[a-z0-9_]+")
DIENST = re.compile(r"[a-z_]+\.[a-z0-9_]+")
PAD = re.compile(r"/[a-z0-9_\-/]*", re.I)
SPELER = re.compile(r"media_player\.[a-z0-9_]+")
SPELER_VELD = re.compile(r"[a-z_]+")
SFEER_ACTIE = re.compile(r"(scene|script)\.[a-z0-9_]+")
CODE = re.compile(r"\[\[\[|\{\{|\{%")
MAX_SPELERS_KNOP = 50  # alleen om acties() begrensd te houden; de kaart zelf kent geen maximum


# ---------------------------------------------------------------- hulp
def _waar(v) -> bool:
    """Waar volgens JavaScript (een lege lijst of object is daar waar, 0, "" en null niet)."""
    if v is None or v is False:
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v != 0 and not (isinstance(v, float) and math.isnan(v))
    if isinstance(v, str):
        return v != ""
    return True


def _vaste_data(d) -> bool:
    """Gelijk aan vasteData in de kaart: niets, of een object met vaste waarden (geen sjabloon of code)."""
    if d is None:
        return True
    if not isinstance(d, dict):
        return False
    try:
        return not CODE.search(json.dumps(d, ensure_ascii=False))
    except (TypeError, ValueError):
        return False


def _gelijk(a, b) -> bool:
    """Gelijk in waarde én soort: een bool is geen getal, 1 is geen "1". JSON kent één soort getal (1 == 1.0)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_gelijk(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_gelijk(x, y) for x, y in zip(a, b))
    if type(a) is not type(b):
        return False
    return a == b


def _getal(v, laag=None, hoog=None) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return False
    return (laag is None or v >= laag) and (hoog is None or v <= hoog)


# Een regel: (domein, dienst, {veld: controle}). Controle: ("is", waarde) | ("een_van", (waarden…)) | ("getal", lo, hi).
def _regel(domein: str, dienst: str, **velden) -> tuple:
    return (domein, dienst, velden)


def _instellingen(t) -> dict | None:
    """De instellingen zoals de kaart ze na setConfig heeft, of None als de kaart deze tegel niet laadt."""
    if not isinstance(t, dict) or "variables" in t:
        return None
    if any(not isinstance(k, str) or k not in VELDEN for k in t):
        return None
    c = dict(t)
    soort = c.get("soort")
    if soort not in SOORTEN:
        return None
    if soort in MOET_ENTITY and not _waar(c.get("entity")):
        return None
    if soort == "sfeer":
        if not _waar(c.get("modus")) or (not _waar(c.get("actie")) and not _waar(c.get("acties"))):
            return None
        if _waar(c.get("actie")) and not (isinstance(c["actie"], str) and SFEER_ACTIE.fullmatch(c["actie"])):
            return None
        if c.get("acties") is not None:
            a = c["acties"]
            if not isinstance(a, list) or not 1 <= len(a) <= 8:
                return None
            for x in a:
                if not isinstance(x, dict) or not set(x) <= {"actie", "data"} or not isinstance(x.get("actie"), str) \
                        or not DIENST.fullmatch(x["actie"]) or not _vaste_data(x.get("data")):
                    return None
        c["entity"] = c.get("entity") if _waar(c.get("entity")) else "input_select.huismodus"
    if soort == "knop":
        if not _waar(c.get("name")):
            return None
        if _waar(c.get("navigatie")) == _waar(c.get("actie")):
            return None
        if _waar(c.get("navigatie")) and not (isinstance(c["navigatie"], str) and PAD.fullmatch(c["navigatie"])):
            return None
        if _waar(c.get("actie")) and not (isinstance(c["actie"], str) and DIENST.fullmatch(c["actie"])):
            return None
        if not _vaste_data(c.get("data")):
            return None
        if c.get("speler_veld") is not None and (not _waar(c.get("spelers")) or not (
                isinstance(c["speler_veld"], str) and SPELER_VELD.fullmatch(c["speler_veld"]))):
            return None
    if soort == "robot" and not (isinstance(c.get("entity"), str) and c["entity"].startswith("vacuum.")):
        return None
    if soort == "camera" and not (isinstance(c.get("entity"), str) and c["entity"].startswith("camera.")):
        return None
    if _waar(c.get("entity")) and not (isinstance(c["entity"], str) and ENTITY.fullmatch(c["entity"])):
        return None
    if soort in ("media", "knop"):
        if soort == "media" and not c["entity"].startswith("media_player."):
            return None
        sp = c.get("spelers")
        if sp is not None and (not isinstance(sp, list) or not all(isinstance(s, str) and SPELER.fullmatch(s) for s in sp)):
            return None
        c["spelers"] = list(dict.fromkeys(s for s in (sp or []) if s != c.get("entity")))
    elif c.get("spelers") is not None:
        return None
    if c.get("uitklappen") is not None and (soort != "media" or not isinstance(c["uitklappen"], bool)):
        return None
    if c.get("accent") is not None and c["accent"] not in ACCENTEN:
        return None
    if c.get("vorm") is not None and c["vorm"] not in VORMEN:
        return None
    return c


def _regels(t) -> list[tuple]:
    """Alle aanroepen die de kaart voor deze tegel kan doen."""
    c = _instellingen(t)
    if c is None:
        return []
    soort, e = c["soort"], c.get("entity")
    plat, eenvoudig = _waar(c.get("plat")), _waar(c.get("eenvoudig"))
    uit = []
    if soort == "licht":
        d = e.split(".", 1)[0]
        uit.append(_regel(d if d in SCHAKELBAAR else "homeassistant", "toggle", entity_id=("is", e)))
        if d == "light" and not eenvoudig:  # vegen = dimmen, alleen bij een lamp en niet in de ouderenmodus
            uit.append(_regel("light", "turn_on", entity_id=("is", e), brightness_pct=("getal", 1, 100)))
            uit.append(_regel("light", "turn_off", entity_id=("is", e)))
    elif soort == "klimaat":
        if not plat:  # plus en min staan niet op een platte tegel
            uit.append(_regel("climate", "set_temperature", entity_id=("is", e), temperature=("getal", None, None)))
    elif soort == "media":
        ids = ("een_van", tuple([e] + c["spelers"]))
        diensten = ["media_play", "media_pause", "media_play_pause", "turn_on"]
        if not plat and not eenvoudig:
            diensten += ["media_previous_track", "media_next_track"]
        if not plat:
            diensten += ["volume_up", "volume_down"]
        uit += [_regel("media_player", n, entity_id=ids) for n in diensten]
        if not (plat and eenvoudig):  # vegen (niet eenvoudig) of zachter/harder (niet plat)
            uit.append(_regel("media_player", "volume_set", entity_id=ids, volume_level=("getal", 0, 1)))
    elif soort == "robot":
        uit += [_regel("vacuum", n, entity_id=("is", e)) for n in ("start", "pause", "return_to_base")]
    elif soort == "sfeer":
        if _waar(c.get("actie")):
            uit.append(_regel(c["actie"].split(".", 1)[0], "turn_on", entity_id=("is", c["actie"])))
        if isinstance(c["entity"], str) and c["entity"].startswith("input_select."):
            uit.append(_regel("input_select", "select_option", entity_id=("is", c["entity"]), option=("is", c["modus"])))
        for a in c.get("acties") or []:
            d, n = a["actie"].split(".", 1)
            uit.append(_regel(d, n, **{k: ("is", v) for k, v in (a.get("data") or {}).items()}))
    elif soort == "knop" and _waar(c.get("actie")):
        d, n = c["actie"].split(".", 1)
        velden = {k: ("is", v) for k, v in (c.get("data") or {}).items()}
        if c["spelers"]:
            velden[c.get("speler_veld") or "speler"] = ("een_van", tuple(c["spelers"]))
        uit.append(_regel(d, n, **velden))
    return uit


def _past(regel: tuple, domein: str, dienst: str, data: dict) -> bool:
    d, n, velden = regel
    if d != domein or n != dienst or set(data) != set(velden):
        return False
    for k, (soort, *arg) in velden.items():
        v = data[k]
        if soort == "is" and not _gelijk(v, arg[0]):
            return False
        if soort == "een_van" and not any(_gelijk(v, x) for x in arg[0]):
            return False
        if soort == "getal" and not _getal(v, *arg):
            return False
    return True


# ---------------------------------------------------------------- de vaste interface
def toegestaan(tegels: list[dict], domein: str, dienst: str, data: dict) -> dict | None:
    """De tegel die precies deze aanroep doet, of None."""
    try:
        if not isinstance(tegels, list) or not isinstance(domein, str) or not isinstance(dienst, str) \
                or not isinstance(data, dict):
            return None
        for t in tegels:
            if any(_past(r, domein, dienst, data) for r in _regels(t)):
                return t
        return None
    except Exception:  # rommel als invoer: nooit een fout, gewoon niet toegestaan
        return None


def vingerafdruk(tegels: list[dict]) -> str:
    """sha256 (hex) over de lijst, onafhankelijk van sleutelvolgorde (json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False))."""
    tekst = json.dumps(tegels, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(tekst.encode("utf-8")).hexdigest()


def acties(tegel: dict) -> list[tuple[str, str, dict]]:
    """Elke aanroep die deze tegel kan doen, voor de risicokeuring: (domein, dienst, data). Velden met een vrij getal
    (helderheid, volume, temperatuur) staan er niet in; bij een keuze (spelers) staat elke keuze er apart in."""
    try:
        uit = []
        for d, n, velden in _regels(tegel):
            reeks = [{}]
            for k, (soort, *arg) in velden.items():
                if soort == "is":
                    reeks = [{**x, k: arg[0]} for x in reeks]
                elif soort == "een_van":
                    reeks = [{**x, k: v} for x in reeks for v in arg[0][:MAX_SPELERS_KNOP]]
            uit += [(d, n, x) for x in reeks]
        return uit
    except Exception:
        return []
