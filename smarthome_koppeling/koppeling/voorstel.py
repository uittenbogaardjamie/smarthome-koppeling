"""Voorstellen toepassen in het huis: eigen controle, backup vooraf, controle achteraf, terugzetten.

Het portaal (bouw.py) heeft het voorstel al gecontroleerd en een mens heeft het goedgekeurd (of, met "vanzelf": de
bewoner gaf de toestemming "Kleine reparaties vanzelf", 0.4.34; dan eist deze module die toestemming en risico laag
zelf, los van wat het portaal zegt). Hier rekent de add-on
het risico **opnieuw en zelf** uit, strenger dan bouw.py, tegen de stand van het huis en de lokale opties. Een gehackt
portaal kan daardoor niets doen wat deze module weigert, wat er ook in het bericht staat.

Strenger dan bouw.py:
- bestaande scripts/automatiseringen starten of aan/uit zetten die de add-on niet zelf maakte: geweigerd
  (een bestaand script kan een slot openen); scènes alleen als alle apparaten erin veilig zijn. Uitzondering (0.4.33,
  add-on-optie rechten_uit): een bestaand script gewoon starten mag als keur_bestaand_script de inhoud veilig vindt;
- button/number/select en elk onbekend domein: geweigerd; input_*-helpers: midden (kunnen andere automatiseringen starten);
- temperatuur alleen als vast getal binnen de lokale grenzen;
- geen nieuwe links (://, www.) in automatiseringen, scènes, scripts of tegels, en geen nieuwe JavaScript in tegels;
  een media-id (spotify://, media-source://) telt in automatiseringen, scènes en scripts niet als link (0.4.35);
- dashboards: een bestaand dashboard alleen als het in de opties staat of als de add-on het zelf maakte, en dan
  mogen alleen tegels veranderen; een dashboard dat nog niet bestaat mag nieuw ("Bouw een dashboard", max.
  MAX_EIGEN_DASHBOARDS; eenvoudige opbouw; code in tegels alleen als die al op een toegestaan dashboard staat of
  uit de huisstijl komt), en bij terugdraaien haalt de add-on alleen een dashboard weg dat hij zelf maakte;
- terugdraaien met de eigen backup in het huis; het portaal kan geen inhoud meesturen;
- lampgroep (29-11-2026): alleen een nieuwe groep van 2 tot 10 bestaande, zichtbare lampen of stekkers; een stekker
  gaat eerst als lamp tellen (helper switch_as_x). Alles wat de add-on daarvoor aanmaakt, staat meteen in gemaakt.json;
  terugdraaien haalt alleen dat weer weg.
- lampgroep wijzigen (0.4.13, slepen in Mijn huis): alleen een lampgroep-helper (platform group, met config-entry; geen
  Hue-groep of YAML-groep), weer 2 tot 10 lampen of stekkers. Opheffen (geen leden) alleen bij een groep die de add-on
  zelf maakte. Backup = de oude leden (en naam); terugzetten zet die terug en haalt alleen weg wat deze stap maakte.
- auto (0.4.26, voertuig.py): alles wat een entiteit of apparaat van een gekoppelde auto bedient, is "hoog"; alleen laden
  en voorverwarmen (switch, climate) krijgen het gewone risico, en dan alleen met het huisrecht "Auto bedienen". Een
  lampgroep en een actie op apparaatniveau met een auto blijven altijd "hoog". Een stand van de auto tonen mag.
"""
from __future__ import annotations

import copy
import json
import os
import re
import time
import unicodedata

from . import voertuig
from .grens import SCHRIJF_SLOT, Geweigerd, Huis, Ongeldig, eis_schrijven, is_garage, veilig_id, voertuig_mag
from .ha import Ha, HaFout
from .instellingen import Instellingen
from .opslag import Opslag, hash_van

SOORTEN = ("lampgroep", "scene", "script", "automatisering", "dashboard")  # ook de volgorde van toepassen
REST_SOORT = {"automatisering": "automation", "scene": "scene", "script": "script"}
MAX_STAPPEN = 3
MAX_CONFIG = 20000
MAX_EIGEN_DASHBOARDS = 50  # nieuwe dashboards via "Bouw een dashboard"; ruim genoeg voor een huishouden
TERUGDRAAI_DAGEN = 30
ORDE = {"laag": 0, "midden": 1, "hoog": 2}

AUTO_SLEUTELS = {"alias", "description", "triggers", "conditions", "actions", "mode", "max", "id"}
SCRIPT_SLEUTELS = {"alias", "description", "sequence", "mode", "max", "icon"}
SCENE_SLEUTELS = {"name", "entities", "icon", "id"}
MODES = {"single", "restart", "queued", "parallel"}
LAMPGROEP_SLEUTELS = {"naam", "leden"}
LAMPGROEP_WIJZIG_SLEUTELS = {"groep", "leden"}
LAMPGROEP_LEDEN = (2, 10)

LAAG = {"light", "switch", "fan", "persistent_notification", "counter", "timer", "media_player"}
HELPERS = {"input_boolean", "input_number", "input_select", "input_text", "input_datetime", "input_button"}
MIDDEN = {"cover", "climate", "notify", "tts", "vacuum", "lawn_mower"}
VRIJ_DOEL = {"notify", "tts", "persistent_notification"}
NOOIT_TEKST = {"lock": "sloten", "alarm_control_panel": "het alarm", "camera": "camera's", "siren": "sirenes",
               "valve": "kranen en kleppen", "homeassistant": "het hele systeem", "hassio": "het systeem zelf",
               "shell_command": "opdrachten op het systeem", "rest_command": "verbindingen naar buiten",
               "button": "knoppen (kunnen van alles doen)", "number": "instellingen van apparaten",
               "select": "instellingen van apparaten"}
# Auto's staan niet hier maar in voertuig.py: daar gaat het om het platform, niet om het domein (zie _voertuig).
SCENE_VEILIG = {"light", "switch", "fan", "media_player"}
KAART_SOORTEN = {"tile", "button", "entity", "entities", "glance", "light", "thermostat", "heading", "markdown",
                 "sensor", "gauge", "history-graph", "weather-forecast", "horizontal-stack", "vertical-stack",
                 "grid", "custom:button-card", "area", "media-control", "custom:glas-tegel"}
# Onze eigen kaart (glas-tegel, besluit 171): vaste velden en soorten; geen code mogelijk.
GLAS_VELDEN = {"type", "soort", "entity", "name", "icon", "plat", "eenvoudig", "label", "modus", "actie", "eenheid",
               "decimalen", "uitleg", "nachtstand", "iemand_thuis", "accent", "vorm", "spelers", "view_layout",
               "grid_options", "extra", "extra_decimalen", "extra_eenheid",
               "navigatie", "data", "acties", "speler_veld", "agendas", "dagen", "uitklappen",  # kaart 0.6.0
               "weer", "negeer", "drempel"}  # kaart 0.7.0 (meldingen)
GLAS_SOORTEN = {"licht", "sfeer", "klimaat", "sensor", "net", "media", "kop", "welkom", "knop", "robot", "camera", "agenda",
                "meldingen"}
DIENST_NAAM = re.compile(r"[a-z_]+\.[a-z0-9_]+")
KLIK_VELDEN = ("tap_action", "hold_action", "double_tap_action", "icon_tap_action")
LINK = re.compile(r"://|www\.", re.I)
# Media-id's zijn geen links (0.4.35, besluit Jamie 8-12-2026): een Spotify-afspeellijst of een eigen mediabestand opent
# geen webpagina. Alleen deze vaste soorten, als hele tekst zonder spaties, en nooit met http of www erin.
MEDIA_ID = re.compile(r"(spotify|media-source)://[^\s]+", re.I)


def _is_link(t: str) -> bool:
    """Een nieuwe link in een automatisering, scène of script? Media-id's (MEDIA_ID) tellen niet."""
    if not LINK.search(t):
        return False
    laag = t.lower()
    return not (MEDIA_ID.fullmatch(t) and "http" not in laag and "www." not in laag)

# Testhaak (alleen op de pc): stop het proces hard na deze stap, om "kastje valt uit tijdens schrijven" te testen.
_TEST_STOP_NA_STAP = os.environ.get("KOPPELING_TEST_STOP_NA_STAP")


# ---------------------------------------------------------------- hulp
def slug(tekst: str) -> str:
    """Zoals HA een entity_id maakt van een naam (voor wat een eerdere stap in hetzelfde voorstel maakt)."""
    t = unicodedata.normalize("NFKD", str(tekst)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_") or "zonder_naam"


def _lijst(v) -> list:
    return [] if v is None else v if isinstance(v, list) else [v]


def _sjabloon(v) -> bool:
    if isinstance(v, str):
        return "{{" in v or "{%" in v
    if isinstance(v, dict):
        return any(_sjabloon(x) for x in v.values())
    if isinstance(v, list):
        return any(_sjabloon(x) for x in v)
    return False


def _teksten(v, uit: set | None = None) -> set:
    uit = set() if uit is None else uit
    if isinstance(v, str):
        uit.add(v)
    elif isinstance(v, dict):
        for k, x in v.items():
            _teksten(k, uit)
            _teksten(x, uit)
    elif isinstance(v, list):
        for x in v:
            _teksten(x, uit)
    return uit


class Risico:
    def __init__(self):
        self.niveau = "laag"
        self.redenen: list[str] = []

    def zet(self, niveau: str, reden: str) -> None:
        if ORDE[niveau] > ORDE[self.niveau]:
            self.niveau = niveau
        r = f"{niveau}: {reden}"
        if r not in self.redenen:
            self.redenen.append(r)


SCRIPT_ID = re.compile(r"script\.[a-z0-9_]+")


def eigen_script(gemaakt, eid: str) -> bool:
    """Heeft de add-on dit script zelf gemaakt? gemaakt = opslag.gemaakt() (zonder HA-verkeer, ook voor de tik)."""
    return eid.startswith("script.") and ("script", eid.split(".", 1)[1]) in gemaakt


def script_doelen(dom, dienst, data, target=None) -> list[str] | None:
    """De scripts die deze aanroep start, als het een gewone start is: script.turn_on {entity_id} of script.<naam>
    zonder meer. Anders None: uitzetten, omzetten, herladen, variabelen meegeven, sjablonen, ruimtes, of geen doel.
    Eén plek voor keuren (_dienst), de proefkeuring en de tik (thuis.py), zodat die niet uiteen kunnen lopen."""
    if dom != "script" or not isinstance(dienst, str) or dienst in ("turn_off", "toggle", "reload"):
        return None
    if not isinstance(data, dict) or set(data) - {"entity_id"}:
        return None  # variabelen: wat het script daarmee doet, weet niemand; niet via deze weg
    if target is not None and (not isinstance(target, dict) or set(target) - {"entity_id"}):
        return None
    ids = []
    for bron in (data.get("entity_id"), (target or {}).get("entity_id")):
        for x in (bron if isinstance(bron, list) else [] if bron is None else [bron]):
            if not isinstance(x, str) or not SCRIPT_ID.fullmatch(x):
                return None
            ids.append(x)
    if dienst != "turn_on":  # script.<naam>: alles in data is daar een variabele, dus niets meesturen
        if ids or not SCRIPT_ID.fullmatch(f"script.{dienst}"):
            return None
        ids.append(f"script.{dienst}")
    return sorted(set(ids)) or None


class Context:
    def __init__(self, ha: Ha, inst: Instellingen, opslag: Opslag):
        self.ha, self.inst, self.opslag = ha, inst, opslag
        self.huis = Huis(ha)
        (self.diensten,) = ha.ws([{"type": "get_services"}])
        if not isinstance(self.diensten, dict):
            self.diensten = {}
        self.gemaakt = opslag.gemaakt()
        self.voertuig_mag = voertuig_mag(inst, opslag)  # huisrecht "Auto bedienen" (rechten.json), van nu
        self.nieuw: set[str] = set()  # entity_id's die een eerdere stap maakt
        # Diensten en apparaten die al in een tegel op het (toegestane) dashboard staan; zie _al_in_huis.
        self.al_diensten: frozenset = frozenset()
        self.al_ids: frozenset = frozenset()
        # Eigen scripts van de bewoner die een beheerder in HA voor het Thuis-scherm toestond (rechten.json,
        # 0.4.18). Alleen thuis.py zet dit; voor voorstellen en dashboards blijft het leeg.
        self.thuis_scripts: frozenset = frozenset()
        # Rechten voorlopig uit (0.4.33): een bestaand script starten mag als de inhoud veilig is (keur_bestaand_script).
        self.rechten_uit = getattr(inst, "rechten_uit", False) is True
        self.script_stapel: list[str] = []   # scripts die nu nagekeken worden (genest), zie keur_bestaand_script
        self.script_configs: dict = {}       # entity_id -> config uit HA (of None), één keer per keuring gelezen

    def bestaat(self, eid: str) -> bool:
        return eid in self.huis.states or eid in self.nieuw

    def eigen(self, eid: str) -> bool:
        """Is deze automatisering/script/scène door de add-on zelf gemaakt?"""
        dom, rest = eid.split(".", 1)
        if eid in self.nieuw:
            return True
        if dom == "script":
            return eigen_script(self.gemaakt, eid)
        cid = str(self.huis.attr(eid).get("id") or "")
        return ({"automation": "automatisering", "scene": "scene"}.get(dom), cid) in self.gemaakt


# ---------------------------------------------------------------- risico van diensten en acties
def _doelen(a: dict) -> tuple[list[str], bool]:
    t = a.get("target") or {}
    d = a.get("data") or {}
    if not isinstance(t, dict) or not isinstance(d, dict):
        raise Ongeldig("target en data moeten objecten zijn")
    ids = []
    for bron in (t.get("entity_id"), d.get("entity_id"), a.get("entity_id")):
        for x in _lijst(bron):
            if isinstance(x, str):
                ids += [y.strip() for y in x.split(",") if y.strip()]
    breed = any(t.get(k) or d.get(k) for k in ("area_id", "device_id", "floor_id", "label_id"))
    return ids, breed


# ---------------------------------------------------------------- auto (voertuig.py)
def _voertuig(ctx: Context, eid, risico: Risico, waar: str, met_recht: bool = True) -> None:
    """Op elke plek waar iets bediend wordt: hoort het doel bij een auto en mag dat niet, dan "hoog". met_recht=False
    (alleen de lampgroep): ook met "Auto bedienen" aan altijd dicht, want daarna is laden een lamp en geldt het recht niet.
    Wat een eerdere stap in hetzelfde voorstel maakt, is geen auto."""
    if not isinstance(eid, str) or eid in ctx.nieuw:
        return
    if not met_recht:
        if voertuig.is_voertuig(ctx.huis.platform(eid)):
            risico.zet("hoog", f"{waar}: {eid} hoort bij een auto; een auto kan nooit in een lampgroep")
        return
    reden = ctx.huis.voertuig_dicht(eid, ctx.voertuig_mag)
    if reden:
        risico.zet("hoog", f"{waar}: {reden}")


def _voertuig_apparaten(ctx: Context, ids, risico: Risico, waar: str) -> None:
    """device_id als doel: welke entiteit van het apparaat het wordt, is niet te zien; een auto dus altijd "hoog"."""
    for d in _lijst(ids):
        if isinstance(d, str) and ctx.huis.voertuig_apparaat(d):
            risico.zet("hoog", f"{waar}: een actie op een auto als geheel (apparaat); dat kan nooit via het portaal")


def voertuig_tegel(ctx: Context, eid, risico: Risico, waar: str) -> None:
    """Een nieuwe of gewijzigde tegel (dashboard of Thuis-scherm) met een auto-entiteit: een stand tonen mag, al het
    andere is "hoog", tenzij het laden of voorverwarmen is en "Auto bedienen" aan staat."""
    if not isinstance(eid, str) or eid in ctx.nieuw or voertuig.soort(ctx.huis.platform(eid), eid) in (None, "lezen"):
        return
    _voertuig(ctx, eid, risico, waar)


def _scene_veilig(ctx: Context, eid: str, risico: Risico, waar: str) -> None:
    """Een bestaande scène aanzetten: wat zit erin? (een scène kan ook een slot openen)"""
    ents = ctx.huis.attr(eid).get("entity_id") or []
    if eid in ctx.nieuw:
        return  # wordt in dit voorstel zelf gemaakt en apart gecontroleerd
    for i in ents:
        _voertuig(ctx, i, risico, f"{waar}: scène {eid}")
        d = str(i).split(".", 1)[0]
        if d in SCENE_VEILIG or d in HELPERS:
            continue
        if d in ("climate", "cover") and not is_garage(ctx.huis, i):
            risico.zet("midden", f"{waar}: scène {eid} regelt ook {d}")
            continue
        risico.zet("hoog", f"{waar}: scène {eid} bevat {NOOIT_TEKST.get(d, d)}")


MAX_SCRIPT_DIEPTE = 3  # een script dat een script start dat een script start; dieper = "hoog"


def _script_config(ctx: Context, eid: str) -> dict | None:
    """De config van een bestaand script uit HA (websocket script/config, werkt ook voor scripts uit YAML zolang HA ze
    kent). None als HA hem niet geeft. Eén keer per keuring gelezen."""
    if eid not in ctx.script_configs:
        cfg = None
        try:
            (r,) = ctx.ha.ws([{"type": "script/config", "entity_id": eid}])
            if isinstance(r, dict) and isinstance(r.get("config"), dict):
                cfg = r["config"]
        except HaFout:
            cfg = None
        ctx.script_configs[eid] = cfg
    return ctx.script_configs[eid]


def keur_bestaand_script(ctx: Context, eid: str, risico: Risico, waar: str) -> None:
    """Rechten voorlopig uit (0.4.33): mag dit bestaande script (niet door de add-on gemaakt) gestart worden? De acties
    gaan door dezelfde risicoregels als een voorstel (_acties); een script dat een ander script start, wordt ook
    nagekeken, tot MAX_SCRIPT_DIEPTE diep. Dieper, onleesbaar (YAML die HA niet geeft, blauwdruk), een sjabloon als doel
    of iets wat niet na te kijken is: "hoog". Zit er niets "hoog" in, dan "midden" (een bestaand script blijft iets wat
    de bewoner zelf maakte)."""
    naam = str(ctx.huis.attr(eid).get("friendly_name") or eid)[:60]
    w = f"script '{naam}'"
    sub = Risico()
    if eid in ctx.script_stapel:
        sub.zet("hoog", f"{w} start zichzelf (opnieuw)")
    elif len(ctx.script_stapel) >= MAX_SCRIPT_DIEPTE:
        sub.zet("hoog", f"{w} zit te diep in andere scripts (meer dan {MAX_SCRIPT_DIEPTE} scripts in elkaar)")
    else:
        cfg = _script_config(ctx, eid)
        seq = cfg.get("sequence") if isinstance(cfg, dict) and "use_blueprint" not in cfg else None
        if not seq or not isinstance(seq, (list, dict)):
            sub.zet("hoog", f"{w} is niet te lezen (bijvoorbeeld uit YAML of een blauwdruk)")
        else:
            ctx.script_stapel.append(eid)
            try:
                _acties(seq, ctx, sub, w)
            except (Ongeldig, Geweigerd) as e:
                sub.zet("hoog", f"{str(e)[:200]} (niet na te kijken)")
            finally:
                ctx.script_stapel.pop()
    if sub.niveau == "hoog":
        kern = next(r for r in sub.redenen if r.startswith("hoog: "))[len("hoog: "):]
        slot = "" if ctx.script_stapel else "; dat doen wij met de hand"  # alleen bij het buitenste script
        risico.zet("hoog", f"{waar}: {kern}{slot}")
    else:
        risico.zet("midden", f"{waar}: het bestaande {w} starten (nagekeken, niets wat wij met de hand doen)")


def _temperaturen(data: dict, ctx: Context, risico: Risico, waar: str) -> None:
    from .rechten import Rechten  # grenzen van de bewoner (ontwerp §14), binnen de buitengrenzen uit de opties
    r = Rechten(ctx.opslag, ctx.inst).stand()
    for k in ("temperature", "target_temp_low", "target_temp_high"):
        if k in data:
            t = data[k]
            if not isinstance(t, (int, float)) or not r["temp_min"] <= float(t) <= r["temp_max"]:
                risico.zet("hoog", f"{waar}: temperatuur {t} buiten de grenzen van dit huis "
                                   f"({r['temp_min']:g}–{r['temp_max']:g} °C)")


def _dienst(dienst, a: dict, ctx: Context, risico: Risico, waar: str) -> None:
    if not isinstance(dienst, str) or _sjabloon(dienst) or "." not in dienst:
        risico.zet("hoog", f"{waar}: een actie waarvan de naam pas later wordt berekend")
        return
    dom, naam = dienst.split(".", 1)
    data = a.get("data") or {}
    ids, breed = _doelen(a)
    if _sjabloon(a.get("target")) or any(_sjabloon(i) for i in ids):
        # In een bestaand script dat wij nakijken (rechten_uit) altijd "hoog": wat het doel wordt, weet niemand vooraf.
        risico.zet("hoog" if dom != "light" or ctx.script_stapel else "midden",
                   f"{waar}: welk apparaat het is, wordt pas later berekend")
    elif _sjabloon(data):
        risico.zet("midden", f"{waar}: waarden worden pas later berekend")
    if any(i == "all" for i in ids):
        risico.zet("hoog", f"{waar}: alle apparaten tegelijk")
    if breed:
        risico.zet("midden" if dom in ("light", "fan", "media_player") else "hoog",
                   f"{waar}: een hele ruimte/apparaat/label als doel")

    if dom == "climate":
        if naam == "turn_off" or data.get("hvac_mode") == "off":
            risico.zet("hoog", f"{waar}: de verwarming uitzetten")
        else:
            _temperaturen(data, ctx, risico, waar)
            risico.zet("midden", f"{waar}: de verwarming regelen")
    elif dom == "cover":
        if not ids or any(is_garage(ctx.huis, i) for i in ids):
            risico.zet("hoog", f"{waar}: garagedeur of poort (of niet duidelijk welke)")
        else:
            risico.zet("midden", f"{waar}: rolluiken of gordijnen")
    elif dom in ("script", "automation"):
        doel = ids + ([f"script.{naam}"] if dom == "script" and naam not in ("turn_on", "turn_off", "toggle", "reload") else [])
        if not doel or not all(ctx.eigen(i) for i in doel if i.startswith(dom + ".")):
            # Thuis-scherm (0.4.18): een eigen script van de bewoner starten mag als een beheerder het in HA toestond.
            starten = script_doelen(dom, naam, data, a.get("target")) if "entity_id" not in a else None
            vreemd = [i for i in starten or [] if not ctx.eigen(i)]
            if vreemd and all(i in ctx.thuis_scripts for i in vreemd):
                for i in vreemd:
                    if not ctx.bestaat(i):
                        raise Ongeldig(f"{waar}: script '{i}' bestaat niet")
                risico.zet("midden", f"{waar}: een eigen script starten (toegestaan in Rechten)")
            elif vreemd and ctx.rechten_uit:
                # Rechten voorlopig uit (0.4.33): een bestaand script starten mag als wat erin staat veilig is.
                for i in vreemd:
                    if not ctx.bestaat(i):
                        raise Ongeldig(f"{waar}: script '{i}' bestaat niet")
                    if i in ctx.thuis_scripts:
                        risico.zet("midden", f"{waar}: een eigen script starten (toegestaan in Rechten)")
                    else:
                        keur_bestaand_script(ctx, i, risico, waar)
            else:
                risico.zet("hoog", f"{waar}: een bestaand(e) {dom} starten of aan/uit zetten die niet door het portaal gemaakt is")
        if naam == "reload":
            risico.zet("hoog", f"{waar}: alles herladen")
    elif dom == "scene":
        if naam != "turn_on":
            risico.zet("hoog", f"{waar}: scènes maken of wijzigen tijdens het draaien ({dienst})")
        for i in ids:
            _scene_veilig(ctx, i, risico, waar)
    elif dom in HELPERS:
        if any(i.startswith("input_boolean.assistent_") for i in ids):
            risico.zet("hoog", f"{waar}: de schakelaars van de assistent zelf")
        else:
            risico.zet("midden", f"{waar}: een hulpschakelaar (kan andere automatiseringen starten)")
    elif dom in MIDDEN:
        risico.zet("midden", f"{waar}: {dom}")
    elif dom not in LAAG:
        risico.zet("hoog", f"{waar}: {NOOIT_TEKST.get(dom, f'dit soort actie ({dom})')}")

    for i in ids:
        if i == "all" or _sjabloon(i):
            continue
        if not ctx.bestaat(i):
            raise Ongeldig(f"{waar}: apparaat '{i}' bestaat niet")
        edom = i.split(".", 1)[0]
        if edom != dom and dom not in VRIJ_DOEL:
            raise Ongeldig(f"{waar}: {dienst} past niet bij '{i}'")
        if edom in ("switch", "light") and is_garage(ctx.huis, i):
            risico.zet("hoog", f"{waar}: schakelaar van een garagedeur of poort")
        _voertuig(ctx, i, risico, waar)  # ook bij notify/tts en homeassistant.*: de controle staat op het doel
    t = a.get("target") if isinstance(a.get("target"), dict) else {}
    for bron in (t.get("device_id"), data.get("device_id") if isinstance(data, dict) else None):
        _voertuig_apparaten(ctx, bron, risico, waar)
    if dom not in ("script",) and ctx.diensten and naam not in (ctx.diensten.get(dom) or {}):
        raise Ongeldig(f"{waar}: de actie {dienst} bestaat niet in dit huis")


def _voorwaarden(lijst, ctx: Context, waar: str) -> None:
    for c in _lijst(lijst):
        if isinstance(c, str):
            continue
        if not isinstance(c, dict) or not c.get("condition"):
            raise Ongeldig(f"{waar}: elke voorwaarde moet een 'condition' hebben")
        for i in _lijst(c.get("entity_id")):
            if isinstance(i, str) and not _sjabloon(i) and not ctx.bestaat(i):
                raise Ongeldig(f"{waar}: apparaat '{i}' in een voorwaarde bestaat niet")
        _voorwaarden(c.get("conditions"), ctx, waar)


def _triggers(lijst, ctx: Context, risico: Risico, waar: str) -> None:
    for t in _lijst(lijst):
        if not isinstance(t, dict) or not (t.get("trigger") or t.get("platform")):
            raise Ongeldig(f"{waar}: elke trigger moet een soort hebben")
        soort = t.get("trigger") or t.get("platform")
        if soort == "webhook":
            risico.zet("hoog", f"{waar}: starten vanaf internet (webhook)")
        elif soort == "device":
            risico.zet("midden", f"{waar}: trigger op apparaatniveau")
        for i in _lijst(t.get("entity_id")):
            if isinstance(i, str) and not _sjabloon(i) and not ctx.bestaat(i):
                raise Ongeldig(f"{waar}: apparaat '{i}' in de trigger bestaat niet")


def _acties(lijst, ctx: Context, risico: Risico, waar: str, diepte: int = 0) -> None:
    lijst = _lijst(lijst)
    if len(lijst) > 40 or diepte > 6:
        raise Ongeldig(f"{waar}: te veel of te diep geneste acties")
    for n, a in enumerate(lijst, 1):
        w = f"{waar} actie {n}"
        if not isinstance(a, dict):
            raise Ongeldig(f"{w}: elke actie moet een object zijn")
        if "action" in a or "service" in a:
            _dienst(a.get("action") or a.get("service"), a, ctx, risico, w)
        elif "choose" in a:
            for o in _lijst(a["choose"]):
                if not isinstance(o, dict):
                    raise Ongeldig(f"{w}: ongeldige keuze")
                _voorwaarden(o.get("conditions"), ctx, w)
                _acties(o.get("sequence"), ctx, risico, w, diepte + 1)
            _acties(a.get("default"), ctx, risico, w, diepte + 1)
        elif "if" in a:
            _voorwaarden(a["if"], ctx, w)
            _acties(a.get("then"), ctx, risico, w, diepte + 1)
            _acties(a.get("else"), ctx, risico, w, diepte + 1)
        elif "repeat" in a:
            r = a["repeat"] if isinstance(a["repeat"], dict) else {}
            for k in ("while", "until"):
                _voorwaarden(r.get(k), ctx, w)
            _acties(r.get("sequence"), ctx, risico, w, diepte + 1)
        elif "parallel" in a:
            for x in _lijst(a["parallel"]):
                _acties(x.get("sequence") if isinstance(x, dict) and "sequence" in x else x, ctx, risico, w, diepte + 1)
        elif "sequence" in a:
            _acties(a["sequence"], ctx, risico, w, diepte + 1)
        elif "wait_for_trigger" in a:
            _triggers(a["wait_for_trigger"], ctx, risico, w)
        elif "condition" in a:
            _voorwaarden([a], ctx, w)
        elif "scene" in a:
            i = a["scene"]
            if not isinstance(i, str) or not i.startswith("scene.") or not ctx.bestaat(i):
                raise Ongeldig(f"{w}: scène '{i}' bestaat niet")
            _scene_veilig(ctx, i, risico, w)
        elif "event" in a:
            risico.zet("midden", f"{w}: stuurt een gebeurtenis (kan andere automatiseringen starten)")
        elif "device_id" in a and "domain" in a:
            _voertuig_apparaten(ctx, a.get("device_id"), risico, w)
            if a.get("domain") in ("light", "switch", "fan"):
                risico.zet("midden", f"{w}: actie op apparaatniveau ({a.get('domain')})")
            else:
                risico.zet("hoog", f"{w}: actie op apparaatniveau voor {a.get('domain')}")
        elif any(k in a for k in ("delay", "wait_template", "stop", "variables")):
            continue
        else:
            raise Ongeldig(f"{w}: onbekende soort actie ({', '.join(list(a)[:4])})")


def _nieuwe_links(cfg, basis, risico: Risico, waar: str) -> None:
    oud = {t for t in _teksten(basis) if _is_link(t)} if basis else set()
    nieuw = sorted(t for t in _teksten(cfg) if _is_link(t) and t not in oud)
    if nieuw:
        risico.zet("hoog", f"{waar}: nieuwe link ({nieuw[0][:60]})")


def _valideer(ctx: Context, waar: str, **delen) -> None:
    (res,) = ctx.ha.ws([{"type": "validate_config", **delen}])
    if not isinstance(res, dict) or "_fout" in res:
        return
    for deel, uitslag in res.items():
        if isinstance(uitslag, dict) and not uitslag.get("valid", True):
            raise Ongeldig(f"{waar}: Home Assistant keurt de {deel} af: {str(uitslag.get('error'))[:300]}")


# ---------------------------------------------------------------- stappen controleren
def _config_stap(ctx: Context, s: dict, risico: Risico, n: int) -> dict:
    soort, doel, cfg = s["soort"], s["doel"], s.get("config")
    dom = REST_SOORT[soort]
    waar = f"stap {n} ({soort})"
    if not isinstance(doel, str) or not re.fullmatch(r"[a-z0-9_]{1,64}", doel):
        raise Ongeldig(f"{waar}: doel moet een config-id zijn (a-z, 0-9, _)")
    if not isinstance(cfg, dict) or len(json.dumps(cfg)) > MAX_CONFIG:
        raise Ongeldig(f"{waar}: config ontbreekt of is te groot")
    cfg = copy.deepcopy(cfg)
    toegestaan = {"automatisering": AUTO_SLEUTELS, "script": SCRIPT_SLEUTELS, "scene": SCENE_SLEUTELS}[soort]
    if set(cfg) - toegestaan:
        raise Ongeldig(f"{waar}: onbekende onderdelen {', '.join(sorted(set(cfg) - toegestaan))}")
    if "id" in cfg and str(cfg["id"]) != doel:
        raise Ongeldig(f"{waar}: id in de config hoort bij iets anders")
    naam = cfg.get("name" if soort == "scene" else "alias")
    if not isinstance(naam, str) or not naam.strip() or len(naam) > 100:
        raise Ongeldig(f"{waar}: naam ontbreekt")
    if "mode" in cfg and cfg["mode"] not in MODES:
        raise Ongeldig(f"{waar}: ongeldige mode")

    basis = ctx.ha.rest("GET", f"/api/config/{dom}/config/{doel}")
    if basis is not None:
        if "use_blueprint" in basis:
            raise Geweigerd(f"{waar}: komt uit een blauwdruk; dat passen wij met de hand aan")
        if (soort, doel) not in ctx.gemaakt:
            risico.zet("midden", f"{waar}: wijzigt iets wat niet door het portaal gemaakt is")

    if soort == "automatisering":
        trig, cond, act = (_lijst(cfg.get("triggers", cfg.get("trigger"))), _lijst(cfg.get("conditions", cfg.get("condition"))),
                           _lijst(cfg.get("actions", cfg.get("action"))))
        if not trig or not act:
            raise Ongeldig(f"{waar}: minstens één trigger en één actie")
        _triggers(trig, ctx, risico, waar)
        _voorwaarden(cond, ctx, waar)
        if _sjabloon(trig) or _sjabloon(cond):
            risico.zet("midden", f"{waar}: berekende trigger of voorwaarde")
        _acties(act, ctx, risico, waar)
        _valideer(ctx, waar, triggers=trig, conditions=cond, actions=act)
        if basis is None:
            ctx.nieuw.add(f"automation.{slug(naam)}")
    elif soort == "script":
        seq = _lijst(cfg.get("sequence"))
        if not seq:
            raise Ongeldig(f"{waar}: een script heeft minstens één actie nodig")
        _acties(seq, ctx, risico, waar)
        _valideer(ctx, waar, actions=seq)
        ctx.nieuw.add(f"script.{doel}")
    else:
        ents = cfg.get("entities")
        if not isinstance(ents, dict) or not 1 <= len(ents) <= 40:
            raise Ongeldig(f"{waar}: entities moet 1 tot 40 apparaten bevatten")
        for i, st in ents.items():
            if not ctx.bestaat(i):
                raise Ongeldig(f"{waar}: apparaat '{i}' bestaat niet")
            if _sjabloon(st):
                risico.zet("hoog", f"{waar}: berekende stand in een scène")
            _voertuig(ctx, i, risico, waar)
            d = i.split(".", 1)[0]
            stand = st if isinstance(st, str) else str((st or {}).get("state", "")) if isinstance(st, dict) else ""
            if d == "climate":
                if stand == "off" or (isinstance(st, dict) and st.get("hvac_mode") == "off"):
                    risico.zet("hoog", f"{waar}: de verwarming uitzetten")
                else:
                    _temperaturen(st if isinstance(st, dict) else {}, ctx, risico, waar)
                    risico.zet("midden", f"{waar}: de verwarming regelen")
            elif d == "cover":
                risico.zet("hoog" if is_garage(ctx.huis, i) else "midden", f"{waar}: {i}")
            elif d in ("switch", "light") and is_garage(ctx.huis, i):
                risico.zet("hoog", f"{waar}: schakelaar van een garagedeur of poort")
            elif d in HELPERS:
                if i.startswith("input_boolean.assistent_"):
                    risico.zet("hoog", f"{waar}: de schakelaars van de assistent zelf")
                else:
                    risico.zet("midden", f"{waar}: hulpschakelaar in een scène")
            elif d not in SCENE_VEILIG:
                risico.zet("hoog", f"{waar}: {NOOIT_TEKST.get(d, d)} in een scène")
        if basis is None:
            ctx.nieuw.add(f"scene.{slug(naam)}")
    _nieuwe_links(cfg, basis, risico, waar)
    return {"soort": soort, "doel": doel, "config": cfg, "basis": basis}


def _lampgroep_leden(ctx: Context, leden, risico: Risico, waar: str, al_lid: frozenset = frozenset()) -> None:
    """al_lid: wat al in de groep zat; dat mag verborgen zijn (HA verbergt leden als je dat bij de groep aanzet)."""
    if not isinstance(leden, list) or not all(isinstance(i, str) for i in leden) or len(set(leden)) != len(leden) \
            or not LAMPGROEP_LEDEN[0] <= len(leden) <= LAMPGROEP_LEDEN[1]:
        raise Ongeldig(f"{waar}: {LAMPGROEP_LEDEN[0]} tot {LAMPGROEP_LEDEN[1]} verschillende lampen of stekkers")
    for i in leden:
        d = i.split(".", 1)[0]
        if d not in ("light", "switch"):
            raise Geweigerd(f"{waar}: in een lampgroep kunnen alleen lampen en stekkers ({i})")
        if i not in ctx.huis.states:
            raise Ongeldig(f"{waar}: apparaat '{i}' bestaat niet")
        if i in al_lid:
            continue
        if ctx.huis.verborgen(i):
            raise Ongeldig(f"{waar}: '{i}' is een systeemonderdeel of telt al als lamp; gebruik de lamp")
        if is_garage(ctx.huis, i):
            risico.zet("hoog", f"{waar}: schakelaar van een garagedeur of poort")
        # Een auto als lid: daarna is laden een lamp, en geldt "Auto bedienen" niet meer. Dus ook met het recht dicht.
        _voertuig(ctx, i, risico, waar, met_recht=False)
        if d == "switch":
            risico.zet("midden", f"{waar}: {i} gaat als lamp tellen")


def _groep_entry(ctx: Context, groep: str) -> str | None:
    """Config-entry van een lampgroep-helper (Instellingen -> Helpers -> Groep), anders None."""
    e = ctx.huis.entities.get(groep) or {}
    entry = e.get("config_entry_id")
    return str(entry) if e.get("platform") == "group" and entry else None


def _lampgroep_stap(ctx: Context, s: dict, risico: Risico, n: int) -> dict:
    """Een nieuwe lampgroep (zoals Plantenspots): een lamp light.<doel> die de leden samen schakelt en dimt. Of een
    bestaande lampgroep-helper met andere leden (config {"groep", "leden"}); leden [] = opheffen (alleen een eigen groep)."""
    waar = f"stap {n} (lampgroep)"
    doel, cfg = s["doel"], s.get("config")
    if not isinstance(doel, str) or not re.fullmatch(r"[a-z0-9_]{1,60}", doel):
        raise Ongeldig(f"{waar}: doel moet een naam in kleine letters zijn (a-z, 0-9, _)")
    if isinstance(cfg, dict) and set(cfg) == LAMPGROEP_WIJZIG_SLEUTELS:
        groep, leden = cfg["groep"], cfg["leden"]
        if groep != f"light.{doel}" or groep not in ctx.huis.states:
            raise Ongeldig(f"{waar}: lampgroep {groep} bestaat niet")
        entry = _groep_entry(ctx, groep)
        if not entry:
            raise Geweigerd(f"{waar}: deze groep komt van een bridge (zoals Hue) of uit YAML; die kan hier niet veranderen")
        oud = sorted(ctx.huis.attr(groep).get("entity_id") or [])
        naam = str(ctx.huis.attr(groep).get("friendly_name") or doel)
        reg = ctx.huis.entities.get(groep) or {}
        kamer = reg.get("area_id")
        # Opheffen (leden []) mag sinds 0.4.16 ook bij een groep-helper die de bewoner zelf in HA maakte, en sinds
        # 0.4.21 ook als zijn id niet bij zijn naam past (hernoemd): terugzetten geeft hem hetzelfde id, dezelfde naam,
        # hetzelfde icoon en dezelfde kamer terug (_herstel_lampgroep), zodat dashboards en automatiseringen blijven kloppen.
        if leden != []:
            if isinstance(leden, list) and groep in leden:
                raise Ongeldig(f"{waar}: een groep kan niet in zichzelf")
            _lampgroep_leden(ctx, leden, risico, waar, frozenset(oud))
            if sorted(leden) == oud:
                raise Ongeldig(f"{waar}: er verandert niets aan deze groep")
        return {"soort": "lampgroep", "doel": doel, "config": copy.deepcopy(cfg), "entry": entry,
                "basis": {"naam": str(reg.get("original_name") or naam)[:60], "leden": oud, "kamer": kamer,
                          "reg_naam": reg.get("name") if isinstance(reg.get("name"), str) else None,
                          "icoon": reg.get("icon") if isinstance(reg.get("icon"), str) else None, "register": True}}
    if not isinstance(cfg, dict) or set(cfg) != LAMPGROEP_SLEUTELS:
        raise Ongeldig(f"{waar}: alleen naam en leden")
    naam, leden = cfg["naam"], cfg["leden"]
    if not isinstance(naam, str) or not 1 <= len(naam.strip()) <= 60 or slug(naam) != doel:
        raise Ongeldig(f"{waar}: naam ontbreekt of past niet bij het doel")
    _lampgroep_leden(ctx, leden, risico, waar)
    if ctx.bestaat(f"light.{doel}"):
        raise Ongeldig(f"{waar}: er is al een lamp light.{doel}")
    ctx.nieuw.add(f"light.{doel}")
    return {"soort": "lampgroep", "doel": doel, "config": copy.deepcopy(cfg), "basis": None}


def _zonder_tegels(cfg: dict) -> dict:
    c = copy.deepcopy(cfg)
    for v in c.get("views") or []:
        if isinstance(v, dict):
            v.pop("cards", None)
            for s in v.get("sections") or []:
                if isinstance(s, dict):
                    s.pop("cards", None)
    return c


def _alle_tegels(cfg: dict) -> list[dict]:
    uit = []

    def loop(k, diepte=0):
        if not isinstance(k, dict) or diepte > 6:
            return
        uit.append(k)
        for b in _lijst(k.get("cards")) + ([k["card"]] if isinstance(k.get("card"), dict) else []):
            loop(b, diepte + 1)

    for v in cfg.get("views") or []:
        if not isinstance(v, dict):
            continue
        for k in _lijst(v.get("cards")):
            loop(k)
        for s in v.get("sections") or []:
            for k in _lijst((s or {}).get("cards")):
                loop(k)
    return uit


def _kaart_entities(k: dict) -> list[str]:
    uit = [k["entity"]] if isinstance(k.get("entity"), str) else []
    for e in _lijst(k.get("entities")):
        if isinstance(e, str):
            uit.append(e)
        elif isinstance(e, dict) and isinstance(e.get("entity"), str):
            uit.append(e["entity"])
    var = k.get("variables")
    if isinstance(var, dict) and isinstance(var.get("extra"), str) and var["extra"]:
        uit.append(var["extra"])  # tweede waarde op een metertegel (glas_sensor, 0.4.10)
    if k.get("type") == "custom:glas-tegel" and isinstance(k.get("extra"), str) and k["extra"]:
        uit.append(k["extra"])  # tweede waarde op een glas-tegel-sensor (0.4.12)
    return uit


NIEUW_DASH_SLEUTELS = {"title", "views", "button_card_templates"}
VIEW_SLEUTELS = {"title", "path", "icon", "cards", "sections", "type", "max_columns", "badges", "background"}
_HUISSTIJL_PAD = os.path.join(os.path.dirname(__file__), "huisstijl.json")


def _huisstijl() -> dict:
    """De officiële tegelsjablonen die met de add-on meekomen (sjablonen/dashboard/huisstijl.json)."""
    try:
        with open(_HUISSTIJL_PAD, encoding="utf-8") as f:
            return json.load(f).get("button_card_templates") or {}
    except (OSError, ValueError):
        return {}


def _zonder_kleur(o) -> str:
    """Voor vergelijken met de huisstijl: kleurcodes en hoekronding mogen per klant anders zijn, de rest niet."""
    t = json.dumps(o, sort_keys=True, ensure_ascii=False)
    t = re.sub(r"#[0-9a-fA-F]{3,8}\b", "#", t)
    return re.sub(r'("border-radius": ")\d{1,2}px', r"\1px", t)


def _stijlen_bijwerken(oud, nieuw, waar: str) -> None:
    """Tegelstijlen van een bestaand dashboard: gelijk laten, of bijwerken naar de officiële huisstijl van deze add-on
    (op kleuren en hoekronding na). Zo komt een verbetering (bijv. vaste decimalen, 0.4.9) ook in een bestaand dashboard."""
    if nieuw == oud:
        return
    huis = _huisstijl()
    if not isinstance(oud, dict) or not isinstance(nieuw, dict) or set(oud) != set(nieuw):
        raise Geweigerd(f"{waar}: alleen tegels mogen veranderen (tegelstijlen komen er niet bij en gaan er niet af)")
    for naam, t in nieuw.items():
        if t != oud[naam] and not (naam in huis and _zonder_kleur(t) == _zonder_kleur(huis[naam])):
            raise Geweigerd(f"{waar}: tegelstijl '{naam}' mag alleen veranderen naar de huisstijl van deze add-on")


def _nieuw_dashboard(ctx: Context, pad: str, cfg: dict, lijst: list, risico: Risico, waar: str) -> list[dict]:
    """Een dashboard uit de lijst in de opties dat nog niet bestaat: nieuw aanmaken mag, met een eenvoudige opbouw.
    Geeft de configs van de bestaande toegestane dashboards terug: code en tegelsoorten die daar al staan, gelden
    als 'al in huis' (een kopie van een tegel die de bewoner al heeft)."""
    if "-" not in pad or not re.fullmatch(r"[a-z0-9-]{3,40}", pad):
        raise Ongeldig(f"{waar}: ongeldig url-pad voor een nieuw dashboard")
    if set(cfg) - NIEUW_DASH_SLEUTELS or not isinstance(cfg.get("views"), list) or not 1 <= len(cfg["views"]) <= 5:
        raise Geweigerd(f"{waar}: een nieuw dashboard heeft alleen een titel en 1 tot 5 tabbladen")
    titel = cfg.get("title", pad)
    if not isinstance(titel, str) or not titel.strip() or len(titel) > 60:
        raise Ongeldig(f"{waar}: titel ontbreekt of is te lang")
    for v in cfg["views"]:
        if not isinstance(v, dict) or set(v) - VIEW_SLEUTELS:
            raise Geweigerd(f"{waar}: tabbladen hebben alleen titel, pad, icoon en tegels")
    _nieuwe_links({k: v for k, v in _zonder_tegels(cfg).items() if k != "button_card_templates"}, None, risico, waar)
    bekend = {d.get("url_path") for d in lijst if d.get("mode") == "storage"}
    anderen = [p for p in ctx.inst.dashboards if p != pad and p in bekend]
    uit = ctx.ha.ws([{"type": "lovelace/config", "url_path": p} for p in anderen]) if anderen else []
    uit = [c for c in uit if isinstance(c, dict) and "_fout" not in c]
    # Tegelstijlen (button-card) bevatten code: alleen letterlijke kopieën van stijlen die al op een toegestaan dashboard
    # staan, of de officiële huisstijl die met de add-on meekomt (daarvan mogen alleen kleuren en hoekronding afwijken).
    tpl = cfg.get("button_card_templates")
    if tpl is not None:
        if not isinstance(tpl, dict):
            raise Ongeldig(f"{waar}: button_card_templates moet een object zijn")
        huis = _huisstijl()
        for naam, t in tpl.items():
            if any((c.get("button_card_templates") or {}).get(naam) == t for c in uit):
                continue
            if naam in huis and _zonder_kleur(t) == _zonder_kleur(huis[naam]):
                continue
            raise Geweigerd(f"{waar}: tegelstijl '{naam}' is niet de huisstijl en staat nog niet op een toegestaan dashboard")
        # Code in de huisstijl is vertrouwd: geldt voor de tegelcontrole als 'al in huis'.
        uit = uit + [{"button_card_templates": {n: huis[n] for n in tpl if n in huis}}]
    return uit


def _al_in_huis(cfgs: list) -> tuple[frozenset, frozenset]:
    """(diensten, apparaten) die al in een tegel staan. Een glas-knop of sfeertegel met dezelfde dienst, of een
    camerategel voor dezelfde camera, is dan niets nieuws: de bewoner had die knop al (zelfde principe als code die al
    op een toegestaan dashboard staat). Zo kan een oud dashboard ter plekke naar glas-tegels (kaart 0.6.0)."""
    diensten, ids = set(), set()

    def loop(o):
        if isinstance(o, dict):
            for veld in KLIK_VELDEN:
                act = o.get(veld)
                if isinstance(act, dict):
                    for a in [act] + [x for x in act.get("actions") or [] if isinstance(x, dict)]:
                        d = a.get("perform_action") or a.get("service")
                        if isinstance(d, str) and DIENST_NAAM.fullmatch(d):
                            diensten.add(d)
            if o.get("type") == "custom:glas-tegel":
                for a in [o] + [x for x in o.get("acties") or [] if isinstance(x, dict)]:
                    if isinstance(a.get("actie"), str) and DIENST_NAAM.fullmatch(a["actie"]):
                        diensten.add(a["actie"])
            for veld in ("entity", "entities"):
                v = o.get(veld)
                for e in v if isinstance(v, list) else [v]:
                    if isinstance(e, str):
                        ids.add(e)
            for v in o.values():
                if isinstance(v, (dict, list)):
                    loop(v)
        elif isinstance(o, list):
            for x in o:
                loop(x)
    for c in cfgs:
        loop(c)
    return frozenset(diensten), frozenset(ids)


def _vaste_data(d) -> bool:
    return isinstance(d, dict) and not _sjabloon(d) and "[[[" not in json.dumps(d)


def _glas_dienst(ctx: Context, dienst: str, data: dict, risico: Risico, w: str) -> None:
    if dienst in ctx.al_diensten:
        ids, _ = _doelen({"data": data})
        for i in ids:
            if not _sjabloon(i) and i != "all" and not ctx.bestaat(i):
                raise Ongeldig(f"{w}: apparaat '{i}' bestaat niet")
            if not _sjabloon(i):
                _voertuig(ctx, i, risico, w)  # "stond er al" maakt een autoknop niet veilig: de dienst wel, het doel niet
        _voertuig_apparaten(ctx, data.get("device_id"), risico, w)
        return
    _dienst(dienst, {"data": data}, ctx, risico, w)


def _glas_tegel(ctx: Context, k: dict, risico: Risico, w: str) -> None:
    """Een glas-tegel: alleen bekende velden; een sfeertegel start een scène of script (zelfde controle als een dienst)."""
    over = set(k) - GLAS_VELDEN
    if over:
        raise Ongeldig(f"{w}: glas-tegel kent {', '.join(sorted(over))} niet")
    soort = k.get("soort")
    if soort not in GLAS_SOORTEN:
        raise Ongeldig(f"{w}: onbekende soort glas-tegel")
    if any(v in k for v in ("extra", "extra_decimalen", "extra_eenheid")):
        if soort != "sensor" or not (isinstance(k.get("extra"), str) and re.fullmatch(r"(sensor|number|input_number)\.[a-z0-9_]+", k["extra"])):
            raise Ongeldig(f"{w}: extra (tweede waarde) is een sensor, alleen bij soort sensor")
        d = k.get("extra_decimalen", 0)
        if not (isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 4):
            raise Ongeldig(f"{w}: extra_decimalen moet 0 tot 4 zijn")
        if "extra_eenheid" in k and not (isinstance(k["extra_eenheid"], str) and len(k["extra_eenheid"]) <= 12):
            raise Ongeldig(f"{w}: extra_eenheid moet korte tekst zijn")
    for veld in ("nachtstand", "iemand_thuis"):
        if veld in k and not (isinstance(k[veld], str) and ctx.bestaat(k[veld])):
            raise Ongeldig(f"{w}: {veld} bestaat niet")
    if soort == "media" and not (isinstance(k.get("entity"), str) and k["entity"].startswith("media_player.")):
        raise Ongeldig(f"{w}: mediategel zonder media_player.*")
    for s_, dom in (("robot", "vacuum"), ("camera", "camera")):
        if soort == s_ and not (isinstance(k.get("entity"), str) and k["entity"].startswith(dom + ".") and ctx.bestaat(k["entity"])):
            raise Ongeldig(f"{w}: {soort}tegel zonder bestaande {dom}.*")
    if "uitklappen" in k and (soort != "media" or not isinstance(k["uitklappen"], bool)):
        raise Ongeldig(f"{w}: uitklappen hoort bij soort media")
    if soort == "knop":
        nav, actie = k.get("navigatie"), k.get("actie")
        if not isinstance(k.get("name"), str) or not k["name"].strip() or _sjabloon(k["name"]) or "[[[" in k["name"]:
            raise Ongeldig(f"{w}: knop zonder gewone naam")
        if bool(nav) == bool(actie):
            raise Ongeldig(f"{w}: knop met navigatie of actie, niet allebei")
        if nav and not (isinstance(nav, str) and re.fullmatch(r"/[A-Za-z0-9_\-/]*", nav)):
            raise Ongeldig(f"{w}: navigatie moet een pad binnen Home Assistant zijn")
        if actie:
            if not (isinstance(actie, str) and DIENST_NAAM.fullmatch(actie)) or ("data" in k and not _vaste_data(k["data"])):
                raise Ongeldig(f"{w}: knop met actie domein.dienst en data met vaste waarden")
            _glas_dienst(ctx, actie, k.get("data") or {}, risico, w)
        elif "data" in k:
            raise Ongeldig(f"{w}: data hoort bij een knop met actie")
        if "speler_veld" in k and not (isinstance(k["speler_veld"], str) and re.fullmatch(r"[a-z_]+", k["speler_veld"])
                                       and k.get("spelers") and actie):
            raise Ongeldig(f"{w}: speler_veld hoort bij een knop met actie en spelers")
    elif any(v in k for v in ("navigatie", "data", "speler_veld")):
        raise Ongeldig(f"{w}: navigatie, data en speler_veld horen bij soort knop")
    if soort == "agenda" or "agendas" in k or "dagen" in k:
        ag = k.get("agendas") or ([k["entity"]] if isinstance(k.get("entity"), str) else [])
        if soort != "agenda" or not isinstance(ag, list) or not 1 <= len(ag) <= 6 or not all(
                isinstance(a, str) and re.fullmatch(r"calendar\.[a-z0-9_]+", a) and ctx.bestaat(a) for a in ag):
            raise Ongeldig(f"{w}: agendategel met agendas: [bestaande calendar.*] (1 tot 6)")
        d = k.get("dagen", 7)
        if not (isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= 31):
            raise Ongeldig(f"{w}: dagen is 1 tot 31")
    if soort == "meldingen" or any(v in k for v in ("weer", "negeer", "drempel")):
        # Meldingenstrook (kaart 0.7.0): leest alleen, doet geen aanroep. Alleen een weer-/neerslagbron, een lijst om
        # over te slaan en de batterijdrempel.
        if soort != "meldingen":
            raise Ongeldig(f"{w}: weer, negeer en drempel horen bij soort meldingen")
        if "weer" in k and not (isinstance(k["weer"], str) and re.fullmatch(r"(weather|sensor)\.[a-z0-9_]+", k["weer"])
                                and ctx.bestaat(k["weer"])):
            raise Ongeldig(f"{w}: weer is een bestaande weather.* of sensor.*")
        ng = k.get("negeer", [])
        if not isinstance(ng, list) or len(ng) > 30 or not all(isinstance(e, str) and DIENST_NAAM.fullmatch(e) for e in ng):
            raise Ongeldig(f"{w}: negeer is een lijst met hooguit 30 entiteiten")
        d = k.get("drempel", 20)
        if not (isinstance(d, int) and not isinstance(d, bool) and 5 <= d <= 50):
            raise Ongeldig(f"{w}: drempel is 5 tot 50")
        if "entity" in k:
            raise Ongeldig(f"{w}: een meldingenstrook heeft geen entity")
    if "spelers" in k:  # mediategel die de speler volgt die speelt (kaart 0.5.0); knop: speel op die speler (0.6.0)
        sp = k["spelers"]
        if soort not in ("media", "knop") or not isinstance(sp, list) or len(sp) > 8 or not all(
                isinstance(e, str) and re.fullmatch(r"media_player\.[a-z0-9_]+", e) and ctx.bestaat(e) for e in sp):
            raise Ongeldig(f"{w}: spelers moet een lijst met bestaande media_player.* zijn")
    if soort == "sfeer":
        actie, acties = k.get("actie"), k.get("acties")
        if actie is None and acties is None:
            raise Ongeldig(f"{w}: sfeertegel zonder actie of acties")
        if actie is not None:
            if not isinstance(actie, str) or not re.fullmatch(r"(scene|script)\.[a-z0-9_]+", actie) or not ctx.bestaat(actie):
                raise Ongeldig(f"{w}: sfeertegel zonder bestaande scene.* of script.*")
            _dienst(actie.split(".", 1)[0] + ".turn_on", {"data": {"entity_id": actie}}, ctx, risico, w)
        if acties is not None:  # een rijtje diensten, zoals de oude multi-actions-knoppen (kaart 0.6.0)
            if not isinstance(acties, list) or not 1 <= len(acties) <= 8:
                raise Ongeldig(f"{w}: acties is een lijst van 1 tot 8")
            for n, a in enumerate(acties, 1):
                if not isinstance(a, dict) or set(a) - {"actie", "data"} or not isinstance(a.get("actie"), str) \
                        or not DIENST_NAAM.fullmatch(a["actie"]) or ("data" in a and not _vaste_data(a["data"])):
                    raise Ongeldig(f"{w} actie {n}: actie domein.dienst met data met vaste waarden")
                _glas_dienst(ctx, a["actie"], a.get("data") or {}, risico, f"{w} actie {n}")
    elif "acties" in k:
        raise Ongeldig(f"{w}: acties horen bij een sfeertegel")
    if soort == "licht" and isinstance(k.get("entity"), str):
        d = k["entity"].split(".", 1)[0]
        if d not in ("light", "switch", "input_boolean", "fan"):
            risico.zet("hoog", f"{w}: met één tik {NOOIT_TEKST.get(d, d)} bedienen")


def _dashboard_stap(ctx: Context, s: dict, risico: Risico, n: int) -> dict:
    waar = f"stap {n} (dashboard)"
    pad, cfg = s["doel"], s.get("config")
    if not isinstance(pad, str) or not isinstance(cfg, dict) or len(json.dumps(cfg)) > 2_000_000:
        raise Ongeldig(f"{waar}: config ontbreekt of is te groot")
    lijst, basis = ctx.ha.ws([{"type": "lovelace/dashboards/list"},
                              {"type": "lovelace/config", "url_path": pad}])
    lijst = lijst if isinstance(lijst, list) else []
    info = next((d for d in lijst if d.get("url_path") == pad), None)
    eigen = ("dashboard", pad) in ctx.gemaakt
    if info is not None and pad not in ctx.inst.dashboards and not eigen:
        raise Geweigerd(f"{waar}: het dashboard '{pad}' staat niet in de lijst van deze add-on")
    if info is None and pad not in ctx.inst.dashboards and not eigen \
            and sum(1 for soort, _ in ctx.gemaakt if soort == "dashboard") >= MAX_EIGEN_DASHBOARDS:
        raise Geweigerd(f"{waar}: er zijn al {MAX_EIGEN_DASHBOARDS} dashboards door de assistent gemaakt")
    if info is None:
        # Nieuw dashboard. Niets ervan is 'ongewijzigd': elke tegel wordt gecontroleerd.
        anderen = _nieuw_dashboard(ctx, pad, cfg, lijst, risico, waar)
        basis = None
        oud_tegels: set[str] = set()
        oud_teksten = set().union(*[_teksten(c) for c in anderen]) if anderen else set()
        oud_soorten = {k.get("type") for c in anderen for k in _alle_tegels(c)}
        ctx.al_diensten, ctx.al_ids = frozenset(), frozenset()
    else:
        if info.get("mode") != "storage" or not isinstance(basis, dict) or "_fout" in basis or "strategy" in basis:
            raise Geweigerd(f"{waar}: dit dashboard bestaat niet of wordt niet in de interface beheerd")
        zonder = lambda c: {k: v for k, v in _zonder_tegels(c).items() if k != "button_card_templates"}  # noqa: E731
        if zonder(cfg) != zonder(basis):
            raise Geweigerd(f"{waar}: alleen tegels mogen veranderen (tabbladen, stijlen en titels blijven gelijk)")
        _stijlen_bijwerken(basis.get("button_card_templates"), cfg.get("button_card_templates"), waar)
        oud_tegels = {hash_van(k) for k in _alle_tegels(basis)}
        oud_teksten = _teksten(basis)
        oud_soorten = {k.get("type") for k in _alle_tegels(basis)}
        ctx.al_diensten, ctx.al_ids = _al_in_huis([basis])
    for m, k in enumerate(_alle_tegels(cfg), 1):
        if hash_van(k) in oud_tegels:
            continue  # ongewijzigde tegel
        w = f"{waar} tegel {m}"
        t = k.get("type")
        if not isinstance(t, str) or (t not in KAART_SOORTEN and t not in oud_soorten):
            risico.zet("hoog", f"{w}: tegelsoort '{t}'")
        if t == "custom:glas-tegel":
            _glas_tegel(ctx, k, risico, w)
        for tekst in _teksten(k) - oud_teksten:
            if "[[[" in tekst:
                risico.zet("hoog", f"{w}: nieuwe programmacode in een tegel")
            if LINK.search(tekst):
                risico.zet("hoog", f"{w}: nieuwe link ({tekst[:60]})")
        for i in _kaart_entities(k):
            if not ctx.bestaat(i):
                raise Ongeldig(f"{w}: apparaat '{i}' bestaat niet")
            d = i.split(".", 1)[0]
            if d == "camera" and i in ctx.al_ids:
                continue  # die camera stond al op dit dashboard
            if d in ("lock", "alarm_control_panel", "camera") or (d == "cover" and is_garage(ctx.huis, i)):
                risico.zet("midden", f"{w}: tegel met {NOOIT_TEKST.get(d, 'een garagedeur')} erop")
            voertuig_tegel(ctx, i, risico, w)  # een stand van de auto tonen mag; een tegel die hem bedient niet zomaar
        for veld in KLIK_VELDEN:
            act = k.get(veld)
            if act is None:
                continue
            if not isinstance(act, dict):
                raise Ongeldig(f"{w}: {veld} moet een object zijn")
            a = act.get("action")
            if a in (None, "none", "more-info", "assist", "navigate"):
                if a == "navigate" and not str(act.get("navigation_path", "")).startswith("/"):
                    raise Ongeldig(f"{w}: navigation_path moet met / beginnen")
                continue
            if a == "toggle":
                for i in _kaart_entities(k):
                    d = i.split(".", 1)[0]
                    if d in NOOIT_TEKST or d in ("climate", "cover") or is_garage(ctx.huis, i):
                        risico.zet("hoog", f"{w}: met één tik {NOOIT_TEKST.get(d, d)} bedienen")
            elif a in ("perform-action", "call-service"):
                dienst = act.get("perform_action") or act.get("service")
                if isinstance(dienst, str) and "[[[" in dienst:
                    # Bestaande code van de bewoner (nieuwe code is hierboven al hoog): alleen voor lampen/stekkers.
                    doms = {i.split(".", 1)[0] for i in _kaart_entities(k)}
                    if not doms or not doms <= {"light", "switch", "fan"} or any(is_garage(ctx.huis, i) for i in _kaart_entities(k)):
                        risico.zet("hoog", f"{w}: berekende actie op iets anders dan een lamp of stekker")
                    continue
                _dienst(dienst, {**act, "data": act.get("data") or act.get("service_data") or {}}, ctx, risico, w)
            else:
                risico.zet("hoog", f"{w}: klik-actie '{a}'")
    return {"soort": "dashboard", "doel": pad, "config": cfg, "basis": basis}


def controleer(ctx: Context, stappen) -> tuple[list[dict], Risico]:
    if not isinstance(stappen, list) or not 1 <= len(stappen) <= MAX_STAPPEN:
        raise Ongeldig(f"stappen: 1 tot {MAX_STAPPEN}")
    for s in stappen:
        if not isinstance(s, dict) or s.get("soort") not in SOORTEN or set(s) - {"soort", "doel", "config"}:
            raise Ongeldig("elke stap heeft alleen soort, doel en config")
    doelen = [(s["soort"], s.get("doel")) for s in stappen]
    if len(set(doelen)) != len(doelen):
        raise Ongeldig("twee stappen met hetzelfde doel")
    risico = Risico()
    uit = []
    for n, s in enumerate(sorted(stappen, key=lambda x: SOORTEN.index(x["soort"])), 1):
        maak = {"dashboard": _dashboard_stap, "lampgroep": _lampgroep_stap}.get(s["soort"], _config_stap)
        uit.append(maak(ctx, s, risico, n))
    return uit, risico


# ---------------------------------------------------------------- schrijven, controleren, terugzetten
def _pad(stap: dict) -> str:
    return f"/api/config/{REST_SOORT[stap['soort']]}/config/{stap['doel']}"


def _lees_doel(ha: Ha, stap: dict):
    if stap["soort"] == "lampgroep":
        # Alleen de leden: aan/uit en helderheid veranderen steeds en tellen niet als "veranderd".
        (states,) = ha.ws([{"type": "get_states"}])
        s = next((x for x in states if isinstance(states, list) and x.get("entity_id") == f"light.{stap['doel']}"), None)
        return None if s is None else {"leden": sorted(s.get("attributes", {}).get("entity_id") or [])}
    if stap["soort"] == "dashboard":
        (cfg,) = ha.ws([{"type": "lovelace/config", "url_path": stap["doel"]}])
        return None if not isinstance(cfg, dict) or "_fout" in cfg else cfg
    return ha.rest("GET", _pad(stap))


FLOW = "/api/config/config_entries/flow"
OPTIES_FLOW = "/api/config/config_entries/options/flow"


def _wizard(ha: Ha, soort: str, invoer: list[dict]) -> str:
    """Een helper maken met de wizard van HA (group of switch_as_x). Geeft het entry_id; bij een fout stopt de wizard."""
    f = ha.rest("POST", FLOW, {"handler": soort, "show_advanced_options": False})
    try:
        for stap in invoer:
            f = ha.rest("POST", f"{FLOW}/{f['flow_id']}", stap)
            if not isinstance(f, dict) or f.get("type") == "abort" or f.get("errors"):
                raise HaFout(f"Home Assistant maakte de helper niet: {str((f or {}).get('errors') or (f or {}).get('reason'))[:200]}")
        if f.get("type") != "create_entry" or not isinstance(f.get("result"), dict):
            raise HaFout("Home Assistant maakte de helper niet (onverwachte stap)")
        return str(f["result"]["entry_id"])
    except (HaFout, KeyError, TypeError):
        try:
            ha.rest("DELETE", f"{FLOW}/{f['flow_id']}")
        except (HaFout, KeyError, TypeError):
            pass
        raise


def _lamp_van_helper(ha: Ha, entry_id: str, wachten: float = 10.0) -> str:
    eind = time.time() + wachten
    while True:
        (ents,) = ha.ws([{"type": "config/entity_registry/list"}], streng=True)
        eid = next((e["entity_id"] for e in ents if e.get("config_entry_id") == entry_id
                    and str(e.get("entity_id", "")).startswith("light.")), None)
        if eid or time.time() > eind:
            if not eid:
                raise HaFout("de nieuwe lamp is niet verschenen")
            return eid
        time.sleep(0.5)


def _lampgroep_helpers(opslag: Opslag, doel: str) -> list[tuple[str, str]]:
    """Wat de add-on voor deze lampgroep aanmaakte: (soort, entry_id); de groep zelf (g) eerst, dan de omzettingen (x)."""
    uit = []
    for soort, x in opslag.gemaakt():
        if soort == "lampgroep_helper" and x.startswith(doel + "/"):
            _, wat, entry = x.split("/", 2)
            uit.append((wat, entry))
    return sorted(uit, key=lambda w: w[0] != "g")


def _als_lampen(ha: Ha, opslag: Opslag, stap: dict, leden: list[str]) -> list[str]:
    """Stekkers eerst als lamp laten tellen (switch_as_x). Elke nieuwe omzetting staat meteen in gemaakt.json en in de
    stap (x_nieuw), zodat terugzetten van een wijziging alleen weghaalt wat deze stap maakte."""
    uit = []
    for i in leden:
        if i.startswith("switch."):
            entry = _wizard(ha, "switch_as_x", [{"entity_id": i, "invert": False, "target_domain": "light"}])
            opslag.zet_gemaakt("lampgroep_helper", f"{stap['doel']}/x/{entry}", True)  # meteen: dan kan terugzetten het weghalen
            stap.setdefault("x_nieuw", []).append(entry)
            lamp = _lamp_van_helper(ha, entry)
            _zelfde_kamer(ha, i, lamp)
            uit.append(lamp)
        else:
            uit.append(i)
    return uit


def _zelfde_kamer(ha: Ha, stekker: str, lamp: str) -> None:
    """De stekker-als-lamp in dezelfde kamer als de stekker (0.4.15). Staat de kamer bij het apparaat, dan erft de
    nieuwe lamp die vanzelf; staat hij alleen bij de stekker zelf, dan zou de lamp (en de groep) zonder kamer staan."""
    (ents,) = ha.ws([{"type": "config/entity_registry/list"}], streng=True)
    per = {e.get("entity_id"): e for e in ents if isinstance(e, dict)}
    kamer = (per.get(stekker) or {}).get("area_id")
    if kamer and not (per.get(lamp) or {}).get("area_id"):
        ha.ws([{"type": "config/entity_registry/update", "entity_id": lamp, "area_id": kamer}], streng=True)


def _maak_groep(ha: Ha, opslag: Opslag, stap: dict, naam: str, leden: list[str], opties: dict | None = None,
                zelfde_id: bool = False) -> str:
    """zelfde_id (terugzetten van een opgeheven groep): geeft HA de nieuwe lamp een ander id dan light.<doel> (de groep
    was ooit hernoemd), dan krijgt hij zijn oude id terug."""
    vast = {"hide_members": False, "all": False, **{k: v for k, v in (opties or {}).items()
                                                    if k in ("hide_members", "all") and isinstance(v, bool)}}
    entry = _wizard(ha, "group", [{"next_step_id": "light"}, {"name": naam, "entities": leden, **vast}])
    opslag.zet_gemaakt("lampgroep_helper", f"{stap['doel']}/g/{entry}", True)
    stap["entry"] = entry
    eid = _lamp_van_helper(ha, entry)
    goed = f"light.{stap['doel']}"
    if eid != goed and zelfde_id:
        ha.ws([{"type": "config/entity_registry/update", "entity_id": eid, "new_entity_id": goed}], streng=True)
        eid = goed
    if eid != goed:
        raise HaFout(f"de lampgroep kreeg een andere naam dan verwacht ({eid})")
    return eid


def _groep_opties(ha: Ha, entry: str) -> dict:
    """'Alle lampen' en 'leden verbergen' van een groep-helper, zoals ze nu staan (om ze bij terugzetten terug te geven)."""
    uit = {}
    try:
        f = ha.rest("POST", OPTIES_FLOW, {"handler": entry})
        for veld in (f.get("data_schema") or []) if isinstance(f, dict) else []:
            if isinstance(veld, dict) and veld.get("name") in ("hide_members", "all"):
                oud = (veld.get("description") or {}).get("suggested_value", veld.get("default"))
                if isinstance(oud, bool):
                    uit[veld["name"]] = oud
        ha.rest("DELETE", f"{OPTIES_FLOW}/{f['flow_id']}")
    except (HaFout, KeyError, TypeError):
        pass
    return uit


def _zet_leden(ha: Ha, entry: str, leden: list[str]) -> None:
    """Andere lampen in een bestaande lampgroep-helper, via de opties-wizard van HA (zoals Helpers -> Groep -> Opties).
    'Alle lampen' en 'leden verbergen' blijven zoals ze waren."""
    f = ha.rest("POST", OPTIES_FLOW, {"handler": entry})
    try:
        if not isinstance(f, dict) or f.get("type") != "form" or f.get("step_id") != "light":
            raise HaFout("Home Assistant opende de opties van deze groep niet zoals verwacht")
        vast = {"hide_members": False, "all": False}
        for veld in f.get("data_schema") or []:
            if isinstance(veld, dict) and veld.get("name") in vast:
                oud = (veld.get("description") or {}).get("suggested_value", veld.get("default"))
                if isinstance(oud, bool):
                    vast[veld["name"]] = oud
        f = ha.rest("POST", f"{OPTIES_FLOW}/{f['flow_id']}", {"entities": leden, **vast})
        if not isinstance(f, dict) or f.get("type") != "create_entry":
            raise HaFout(f"Home Assistant paste de groep niet aan: {str((f or {}).get('errors') or (f or {}).get('reason'))[:200]}")
    except (HaFout, KeyError, TypeError):
        try:
            ha.rest("DELETE", f"{OPTIES_FLOW}/{f['flow_id']}")
        except (HaFout, KeyError, TypeError):
            pass
        raise


def _entry_nu(ha: Ha, stap: dict) -> str:
    """Het helper-id van light.<doel> zoals het NU is. Na opheffen en terugzetten heeft de groep een nieuw id; een
    oudere wijziging moet dan dat nieuwe id gebruiken. Alleen een groep-helper (platform group)."""
    (ents,) = ha.ws([{"type": "config/entity_registry/list"}], streng=True)
    e = next((x for x in ents if x.get("entity_id") == f"light.{stap['doel']}"), None)
    if not e or e.get("platform") != "group" or not e.get("config_entry_id"):
        raise HaFout(f"light.{stap['doel']} is (nu) geen lampgroep-helper")
    return str(e["config_entry_id"])


def _weg_helpers(ha: Ha, opslag: Opslag, doel: str, entries: list[tuple[str, str]]) -> None:
    for wat, entry in entries:
        try:
            ha.rest("DELETE", f"/api/config/config_entries/entry/{entry}")
        except HaFout as e:
            if "fout 404" not in str(e):
                raise
        opslag.zet_gemaakt("lampgroep_helper", f"{doel}/{wat}/{entry}", False)


def _schrijf_lampgroep(ha: Ha, opslag: Opslag, stap: dict, cfg) -> None:
    doel = stap["doel"]
    if cfg is None:  # een nieuwe groep weghalen (terugzetten): alles wat de add-on ervoor maakte
        _weg_helpers(ha, opslag, doel, _lampgroep_helpers(opslag, doel))
        return
    if "groep" in cfg:  # bestaande groep: andere leden, of opheffen
        stap["entry"] = _entry_nu(ha, stap)
        if cfg["leden"]:
            leden = _als_lampen(ha, opslag, stap, cfg["leden"])
            _zet_leden(ha, stap["entry"], leden)
            stap["leden_na"] = sorted(leden)
        else:
            stap["opties"] = _groep_opties(ha, stap["entry"])
            _weg_helpers(ha, opslag, doel, [("g", stap["entry"])])
        return
    leden = _als_lampen(ha, opslag, stap, cfg["leden"])
    eid = _maak_groep(ha, opslag, stap, cfg["naam"], leden)
    stap["entity_id"], stap["leden_na"] = eid, sorted(leden)


def _herstel_lampgroep(ha: Ha, opslag: Opslag, stap: dict) -> None:
    """Terugzetten van een gewijzigde of opgeheven groep: de oude leden (of de groep zelf) terug, en weghalen wat
    deze stap aan omzettingen maakte."""
    basis = stap["basis"]
    if _lees_doel(ha, stap) is None:
        eid = _maak_groep(ha, opslag, stap, basis["naam"], basis["leden"], stap.get("opties"), zelfde_id=True)
        # Alles weer zoals het was: de kamer, en (0.4.21) de eigen naam en het icoon die de bewoner hem gaf.
        terug = {"area_id": basis["kamer"]} if basis.get("kamer") else {}
        if basis.get("register"):
            terug.update(name=basis.get("reg_naam"), icon=basis.get("icoon"))
        if terug:
            ha.ws([{"type": "config/entity_registry/update", "entity_id": eid, **terug}], streng=True)
    else:
        _zet_leden(ha, _entry_nu(ha, stap), basis["leden"])
    _weg_helpers(ha, opslag, stap["doel"], [("x", e) for e in stap.get("x_nieuw") or []])


def _schrijf(ha: Ha, inst: Instellingen, opslag: Opslag, stap: dict, cfg) -> None:
    """De enige plek waar voorstellen schrijven. cfg None = weghalen (alleen wat de add-on zelf maakte)."""
    if stap["soort"] == "lampgroep":
        _schrijf_lampgroep(ha, opslag, stap, cfg)
        return
    if stap["soort"] == "dashboard":
        pad = stap["doel"]
        if pad not in inst.dashboards and ("dashboard", pad) not in opslag.gemaakt():
            raise HaFout("buiten de lijst van deze add-on schrijven kan niet")
        (lijst,) = ha.ws([{"type": "lovelace/dashboards/list"}])
        info = next((d for d in (lijst if isinstance(lijst, list) else []) if d.get("url_path") == pad), None)
        if cfg is None:
            # Weghalen: alleen een dashboard dat de add-on zelf nieuw maakte (terugdraaien).
            if ("dashboard", pad) not in opslag.gemaakt() or stap.get("basis") is not None:
                raise HaFout("een dashboard weghalen kan alleen als de add-on het zelf maakte")
            if info:
                ha.ws([{"type": "lovelace/dashboards/delete", "dashboard_id": info["id"]}], streng=True)
            return
        if info is None:
            if stap.get("basis") is not None or ("dashboard", pad) not in opslag.gemaakt():
                raise HaFout("dit dashboard bestaat niet (meer)")
            ha.ws([{"type": "lovelace/dashboards/create", "url_path": pad, "title": str(cfg.get("title") or pad)[:60],
                    "icon": "mdi:view-dashboard-outline", "show_in_sidebar": True, "require_admin": False,
                    "mode": "storage"}], streng=True)
        ha.ws([{"type": "lovelace/config/save", "url_path": pad, "config": cfg}], streng=True)
    elif cfg is None:
        if (stap["soort"], stap["doel"]) not in opslag.gemaakt():
            raise HaFout("weghalen kan alleen bij iets wat de add-on zelf maakte")
        ha.rest("DELETE", _pad(stap))
    else:
        ha.rest("POST", _pad(stap), cfg)


def _gelijk(stap: dict, nu, verwacht) -> bool:
    if stap["soort"] == "lampgroep" and isinstance(verwacht, dict) and "groep" in verwacht and not verwacht["leden"]:
        return nu is None  # opgeheven
    if verwacht is None or nu is None:
        return nu is None and verwacht is None
    if stap["soort"] == "lampgroep":
        return nu.get("leden") == sorted(stap.get("leden_na") or verwacht.get("leden") or [])
    if stap["soort"] == "dashboard":
        return nu == verwacht
    return all(nu.get(k) == v for k, v in verwacht.items())


def _entity_van(ha: Ha, stap: dict) -> dict | None:
    (states,) = ha.ws([{"type": "get_states"}])
    dom = REST_SOORT[stap["soort"]]
    for s in states if isinstance(states, list) else []:
        eid = s.get("entity_id", "")
        if not eid.startswith(dom + "."):
            continue
        if dom == "script" and eid == f"script.{stap['doel']}":
            return s
        if dom != "script" and str(s.get("attributes", {}).get("id")) == stap["doel"]:
            return s
    return None


def _na_controle(ha: Ha, stap: dict, wachten: float = 12.0) -> str | None:
    """None = goed; anders de reden (na de wachttijd)."""
    eind = time.time() + wachten
    while True:
        reden = None
        if not _gelijk(stap, _lees_doel(ha, stap), stap["config"]):
            reden = "de instellingen in Home Assistant zijn niet wat we schreven"
        elif stap["soort"] == "lampgroep" and not stap["config"].get("leden"):
            pass  # opgeheven: er is niets meer om te controleren
        elif stap["soort"] == "lampgroep":
            (states,) = ha.ws([{"type": "get_states"}])
            s = next((x for x in states if x.get("entity_id") == f"light.{stap['doel']}"), None)
            if s is None or s.get("state") in ("unavailable", None):
                reden = "de lampgroep werkt niet (niet beschikbaar)"
        elif stap["soort"] != "dashboard":
            s = _entity_van(ha, stap)
            if s is None:
                reden = "de automatisering/scène/script is (nog) niet verschenen"
            elif s.get("state") in ("unavailable", None):
                reden = f"{s['entity_id']} werkt niet (niet beschikbaar)"
            else:
                stap["entity_id"] = s["entity_id"]
        if reden is None or time.time() > eind:
            return reden
        time.sleep(1)


def _zet_terug(ha: Ha, inst: Instellingen, opslag: Opslag, stappen: list[dict]) -> list[str]:
    fouten = []
    for s in stappen:
        try:
            if s["soort"] == "lampgroep" and s["basis"] is not None:
                # Gewijzigde of opgeheven groep: de oude leden (of de groep) terug.
                _herstel_lampgroep(ha, opslag, s)
                for _ in range(20):
                    if (_lees_doel(ha, s) or {}).get("leden") == sorted(s["basis"]["leden"]):
                        break
                    time.sleep(0.5)
                else:
                    fouten.append(f"lampgroep {s['doel']}: na terugzetten niet zoals het was")
                    continue
                opslag.journaal("terugzetten lampgroep", s["doel"], s["config"], s["basis"], True)
                continue
            if s["soort"] == "lampgroep":
                # Altijd alles weghalen wat de add-on voor deze groep maakte (ook als de groep zelf al weg is).
                _schrijf(ha, inst, opslag, s, None)
                for _ in range(10):
                    if _lees_doel(ha, s) is None:
                        break
                    time.sleep(0.5)
                else:
                    fouten.append(f"lampgroep {s['doel']}: na terugzetten nog aanwezig")
                    continue
                opslag.journaal("terugzetten lampgroep", s["doel"], s["config"], None, True)
                opslag.zet_gemaakt(s["soort"], s["doel"], False)
                continue
            if _gelijk(s, _lees_doel(ha, s), s["basis"]):
                if s["basis"] is None:
                    opslag.zet_gemaakt(s["soort"], s["doel"], False)
                continue
            _schrijf(ha, inst, opslag, s, s["basis"])
            for _ in range(10):
                time.sleep(0.5)
                if _gelijk(s, _lees_doel(ha, s), s["basis"]):
                    break
            else:
                fouten.append(f"{s['soort']} {s['doel']}: na terugzetten niet zoals het was")
                continue
            opslag.journaal(f"terugzetten {s['soort']}", s["doel"], s["config"], s["basis"], True)
            if s["basis"] is None:
                opslag.zet_gemaakt(s["soort"], s["doel"], False)
        except HaFout as e:
            fouten.append(f"{s['soort']} {s['doel']}: {e}")
    return fouten


def _uitkomst(rec: dict) -> dict:
    return {k: rec.get(k) for k in ("voorstel_id", "status", "risico", "redenen", "fout", "na", "toegepast_op",
                                    "teruggedraaid_op", "stappen_kort")}


def pas_toe(ha: Ha, inst: Instellingen, opslag: Opslag, data: dict) -> dict:
    eis_schrijven(inst)
    vid = veilig_id(data.get("voorstel_id"))
    stappen_in = data.get("stappen")
    invoer_hash = hash_van(stappen_in)
    with SCHRIJF_SLOT:
        eerder = opslag.voorstel(vid)
        if eerder:
            if eerder.get("invoer_hash") == invoer_hash:
                return _uitkomst(eerder)  # al eens gedaan: zelfde uitkomst, niet opnieuw
            raise Ongeldig("dit voorstel-id is al gebruikt voor iets anders")
        from .rechten import Rechten  # ontwerp §14: het recht staat in /data/rechten.json
        rechten = Rechten(opslag, inst)
        if not rechten.huis_mag("bouwen"):
            raise Geweigerd("'Huis aanpassen' staat uit in dit huis; een beheerder kan dat aanzetten in Home Assistant "
                            "(Jouw slimme huis → Rechten)")
        # 0.4.34 (fix-lus stap G): een herstel zonder dat iemand erom vroeg ("vanzelf") alleen met de toestemming
        # "Kleine reparaties vanzelf" (bewaarde stand, los van rechten_uit) en alleen bij laag risico volgens het kastje.
        vanzelf = data.get("vanzelf") is True
        if vanzelf and not rechten.reparaties_aan():
            raise Geweigerd("'Kleine reparaties vanzelf' staat uit in dit huis; zonder de bewoner past het kastje dit niet toe")
        ctx = Context(ha, inst, opslag)
        stappen, risico = controleer(ctx, stappen_in)
        kort = [f"{s['soort']} {s['doel']}" for s in stappen]
        if vanzelf and risico.niveau != "laag":
            opslag.journaal("voorstel geweigerd", vid, None, {"stappen": kort, "redenen": risico.redenen, "vanzelf": True},
                            False)
            raise Geweigerd(f"vanzelf herstellen kan alleen bij laag risico; het kastje rekent '{risico.niveau}'")
        if risico.niveau == "hoog" or ORDE[risico.niveau] > ORDE[inst.max_risico]:
            opslag.journaal("voorstel geweigerd", vid, None, {"stappen": kort, "redenen": risico.redenen}, False)
            raise Geweigerd("; ".join(r for r in risico.redenen if r.startswith(("hoog", risico.niveau)))
                            + ("" if risico.niveau == "hoog" else f" (deze add-on staat maximaal '{inst.max_risico}' toe)"))

        rec = {"voorstel_id": vid, "invoer_hash": invoer_hash, "status": "bezig", "risico": risico.niveau,
               "vanzelf": vanzelf, "redenen": risico.redenen, "stappen": stappen, "stappen_kort": kort, "gedaan": 0, "fout": None,
               "gemaakt_op": time.time()}
        opslag.bewaar_voorstel(vid, rec)  # backup staat op schijf vóór de eerste schrijfactie
        gedaan = []
        try:
            for n, s in enumerate(stappen, 1):
                gedaan.append(s)
                rec["gedaan"] = n
                opslag.bewaar_voorstel(vid, rec)
                if s["basis"] is None:
                    opslag.zet_gemaakt(s["soort"], s["doel"], True)  # vóór het schrijven: dan kan terugzetten het weghalen
                _schrijf(ha, inst, opslag, s, s["config"])
                opslag.journaal(s["soort"], s["doel"], s["basis"], s["config"], True)
                if _TEST_STOP_NA_STAP and inst.op_pc and str(n) == _TEST_STOP_NA_STAP:
                    os._exit(3)  # testhaak: kastje valt uit midden in het toepassen
                reden = _na_controle(ha, s)
                if reden:
                    raise HaFout(f"controle na toepassen mislukt: {reden}")
        except (HaFout, Ongeldig) as e:
            fouten = _zet_terug(ha, inst, opslag, list(reversed(gedaan)))
            rec.update(status="mislukt_handwerk" if fouten else "mislukt_teruggezet",
                       fout=str(e) + (" | terugzetten: " + "; ".join(fouten) if fouten else ""))
            opslag.bewaar_voorstel(vid, rec)
            ha.logboek(f"voorstel {vid} niet gelukt, {'NIET alles teruggezet' if fouten else 'alles teruggezet'}")
            return _uitkomst(rec)
        rec.update(status="toegepast", toegepast_op=time.time(), na=[hash_van(_lees_doel(ha, s)) for s in stappen])
        opslag.bewaar_voorstel(vid, rec)
    ha.logboek(f"voorstel {vid} toegepast: {', '.join(kort)}")
    return _uitkomst(rec)


def draai_terug(ha: Ha, inst: Instellingen, opslag: Opslag, data: dict) -> dict:
    vid = veilig_id(data.get("voorstel_id"))
    with SCHRIJF_SLOT:
        rec = opslag.voorstel(vid)
        if not rec:
            raise Geweigerd("dit voorstel is niet door deze add-on toegepast")
        if rec["status"] == "teruggedraaid":
            return _uitkomst(rec)
        if rec["status"] != "toegepast":
            raise Geweigerd(f"alleen een toegepast voorstel kan terug (nu: {rec['status']})")
        if time.time() - (rec.get("toegepast_op") or 0) > TERUGDRAAI_DAGEN * 86400:
            raise Geweigerd(f"langer dan {TERUGDRAAI_DAGEN} dagen geleden; dat doen wij met de hand")
        for s, h in zip(rec["stappen"], rec.get("na") or []):
            if hash_van(_lees_doel(ha, s)) != h:
                raise Geweigerd(f"{s['soort']} {s['doel']} is na dit voorstel nog veranderd; draai eerst het nieuwere terug")
        fouten = _zet_terug(ha, inst, opslag, list(reversed(rec["stappen"])))
        if fouten:
            rec.update(status="mislukt_handwerk", fout="terugdraaien: " + "; ".join(fouten))
        else:
            rec.update(status="teruggedraaid", teruggedraaid_op=time.time())
        opslag.bewaar_voorstel(vid, rec)
    ha.logboek(f"voorstel {vid} teruggedraaid" + (" (NIET helemaal gelukt)" if fouten else ""))
    return _uitkomst(rec)


def herstel_onderbroken(ha: Ha, inst: Instellingen, opslag: Opslag) -> list[dict]:
    """Bij het starten: een voorstel op 'bezig' is onderbroken (add-on of kastje viel uit). Zet het terug met de
    lokale backup. Geeft de uitkomsten terug, voor het portaal."""
    uit = []
    for rec in opslag.voorstellen():
        if rec.get("status") != "bezig":
            continue
        gedaan = rec["stappen"][: max(1, int(rec.get("gedaan") or 0))]
        with SCHRIJF_SLOT:
            try:
                fouten = _zet_terug(ha, inst, opslag, list(reversed(gedaan)))
            except Exception as e:  # HA nog niet klaar e.d.: laten staan, volgende start opnieuw
                return uit + [{"voorstel_id": rec["voorstel_id"], "status": "bezig", "fout": f"herstel later: {e}"}]
            rec.update(status="mislukt_handwerk" if fouten else "mislukt_teruggezet",
                       fout="de add-on stopte tijdens het toepassen; " +
                            ("terugzetten mislukt: " + "; ".join(fouten) if fouten else "alles teruggezet met de backup"))
            opslag.bewaar_voorstel(rec["voorstel_id"], rec)
        ha.logboek(f"voorstel {rec['voorstel_id']} was onderbroken en is teruggezet")
        uit.append(_uitkomst(rec))
    return uit


def status(opslag: Opslag) -> dict:
    vs = opslag.voorstellen()
    return {"voorstellen": [{k: v.get(k) for k in ("voorstel_id", "status", "risico", "bijgewerkt")} for v in vs[-20:]],
            "gemaakt": sorted(list(x) for x in opslag.gemaakt())}
