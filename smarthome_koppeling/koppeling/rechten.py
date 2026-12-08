"""Rechten van dit huis, alleen in het kastje (ontwerp §14): wat de assistent hier mag en wie in huis wat mag.

Bestand: /data/rechten.json. Alleen te wijzigen door een mens op het Rechten-scherm in het menu-item, en dan alleen
door een HA-beheerder (of eigenaar) die niet als tablet gemarkeerd is. Het portaal kan niets zetten (er is geen
berichtsoort voor), een HA-automatisering ook niet (het scherm neemt alleen de ingress van HA aan).

    huis         {bedienen, temperatuur, verplaatsen, hernoemen, ruimtes, bouwen, voertuig}: wat de assistent in dit
                 huis mag (hernoemen: naam en icoon van een apparaat, sinds 0.3.6; voertuig "Auto bedienen": laden en
                 voorverwarmen van een gekoppelde auto, zie voertuig.py, sinds 0.4.26; ontbreekt in een oud bestand = uit)
                 + reparaties "Kleine reparaties vanzelf" (0.4.34, fix-lus stap G): geen recht maar TOESTEMMING van de
                 bewoner dat het portaal een bewezen, laag-risico herstel zonder vragen toepast (altijd via
                 pas_voorstel_toe, met backup en 30 dagen terugdraaien). Standaard uit; ontbreekt = uit.
    reparaties_sinds  tijd waarop "Kleine reparaties vanzelf" aan ging (None als hij uit staat); gaat naar het portaal
    temp_min/max grenzen van de bewoner, altijd binnen de buitengrenzen uit de add-on-opties
    gebruikers   {ha_id: {naam, soort: hoofd|gezin|tablet|geen, rechten: {vragen, bedienen, voorstellen, goedkeuren,
                 terugdraaien}}}
    thuis_scripts  ["script.x", ...]: eigen scripts van de bewoner die een knop op het Thuis-scherm mag starten
                 (0.4.18, ontwerp §16). Gaat niet naar het portaal; alleen starten, niets anders.
Tablet: goedkeuren en terugdraaien altijd uit (ook als iemand ze probeert aan te zetten), en een tablet kan nooit
rechten wijzigen, ook niet als het HA-account (verkeerd) beheerder is.
Geen toegang: alles uit, altijd. Technische accounts (MQTT, Zigbee2MQTT, Node-RED, ...) staan standaard zo, ook als
ze nog niet in rechten.json staan; een beheerder kan dat op het Rechten-scherm bewust anders zetten.

Rechten voorlopig uit (0.4.33, besluit Jamie 8-12-2026): met de add-on-optie `rechten_uit` tellen alle huisrechten als
aan en elke mens in huis als hoofd (alle rechten), behalve "geen toegang" en technische accounts. Dat is alleen de
effectieve stand (huis_mag, voor_portaal); rechten.json zelf blijft zoals hij is en het Rechten-scherm bewerkt die
bewaarde stand (stand, gebruiker, mag_wijzigen). Optie weer uit = meteen de oude stand. De vaste grenzen (sloten, alarm,
camera's, garagedeur, verwarming uit, auto's) en de temperatuurgrenzen gelden altijd.
Uitzondering (0.4.34): "Kleine reparaties vanzelf" (TOESTEMMING) gaat NIET mee aan met rechten_uit. Het is een keuze
van de bewoner, geen recht; ook met rechten_uit geldt alleen wat er op het Rechten-scherm staat.
"""
from __future__ import annotations

import re
import threading
import time

HUIS_SOORTEN = ("bedienen", "temperatuur", "verplaatsen", "hernoemen", "ruimtes", "bouwen", "voertuig", "reparaties")
HUIS_UITLEG = {"bedienen": "Apparaten bedienen", "temperatuur": "Temperatuur regelen",
               "verplaatsen": "Apparaten verplaatsen", "hernoemen": "Apparaten hernoemen",
               "ruimtes": "Ruimtes beheren", "bouwen": "Huis aanpassen", "voertuig": "Auto bedienen",
               "reparaties": "Kleine reparaties vanzelf"}
# Toestemmingen van de bewoner (geen rechten): rechten_uit zet ze NIET aan; alleen een mens op het Rechten-scherm.
TOESTEMMING = ("reparaties",)
GEBRUIKER_RECHTEN = ("vragen", "bedienen", "voorstellen", "goedkeuren", "terugdraaien")
SOORTEN = ("hoofd", "gezin", "tablet", "geen")
STANDAARD = {
    "hoofd": {"vragen": True, "bedienen": True, "voorstellen": True, "goedkeuren": True, "terugdraaien": True},
    "gezin": {"vragen": True, "bedienen": True, "voorstellen": True, "goedkeuren": False, "terugdraaien": False},
    "tablet": {"vragen": True, "bedienen": True, "voorstellen": True, "goedkeuren": False, "terugdraaien": False},
    "geen": dict.fromkeys(GEBRUIKER_RECHTEN, False),
}
TABLET_NOOIT = ("goedkeuren", "terugdraaien")
# Accounts die geen mens zijn maar een koppeling (MQTT-broker, Zigbee2MQTT, Node-RED, ESPHome, ...): standaard dicht.
TECHNISCH = re.compile(r"mqtt|mosquitto|zigbee|z2m|z-?wave|node-?red|esphome|frigate|broker|bridge|"
                       r"\b(api|bot|service|system|systeem|integratie|koppeling)\b", re.I)


def is_technisch(*namen: str | None) -> bool:
    """Lijkt dit HA-account een koppeling in plaats van een mens? (naam of gebruikersnaam)"""
    return any(TECHNISCH.search(str(n or "")) for n in namen)
TEMP_STANDAARD = (16.0, 22.0)
HA_ID = re.compile(r"^[0-9a-f]{32}$")
OUDE_HELPERS = {
    "bedienen": "input_boolean.assistent_mag_bedienen",
    "temperatuur": "input_boolean.assistent_mag_temperatuur_regelen",
    "verplaatsen": "input_boolean.assistent_mag_verplaatsen",
    "ruimtes": "input_boolean.assistent_mag_ruimtes_beheren",
    "bouwen": "input_boolean.assistent_mag_huis_aanpassen",
}
BESTAND = "rechten.json"
SCRIPT_ID = re.compile(r"^script\.[a-z0-9_]+$")
MAX_THUIS_SCRIPTS = 40


def _thuis_scripts(v) -> list[str]:
    """Opgeschoond uit het bestand: alleen geldige script-id's, uniek, gesorteerd, hooguit MAX_THUIS_SCRIPTS."""
    if not isinstance(v, list):
        return []
    return sorted({s for s in v if isinstance(s, str) and SCRIPT_ID.match(s)})[:MAX_THUIS_SCRIPTS]

_slot = threading.RLock()


def ha_gebruikers_lijst(users) -> list[dict]:
    """Uit config/auth/list: de HA-gebruikers zonder systeemaccounts, met beheerder/actief/technisch."""
    return [{"id": u.get("id"), "naam": u.get("name") or u.get("username") or "",
             "beheerder": bool(u.get("is_owner")) or "system-admin" in (u.get("group_ids") or []),
             "actief": bool(u.get("is_active", True)),
             "technisch": not u.get("is_owner") and is_technisch(u.get("name"), u.get("username"))}
            for u in (users if isinstance(users, list) else [])
            if isinstance(u, dict) and not u.get("system_generated") and HA_ID.match(str(u.get("id") or ""))]


class RechtenFout(Exception):
    code = "geweigerd"


def _klem(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


class Rechten:
    """Leest en schrijft /data/rechten.json. `inst` levert de buitengrenzen (temp_min/temp_max uit de opties)."""

    def __init__(self, opslag, inst):
        self.opslag = opslag
        self.inst = inst
        self.technisch: dict[str, str] = {}  # ha_id -> naam van technische accounts (uit HA, zie zet_technisch)
        self.mensen: dict[str, str] = {}     # ha_id -> naam van de andere (actieve) HA-accounts, voor rechten_uit

    @property
    def uit(self) -> bool:
        """Staan de rechten voorlopig uit (add-on-optie rechten_uit, 0.4.33)?"""
        return getattr(self.inst, "rechten_uit", False) is True

    def zet_technisch(self, ha_gebruikers: list[dict]) -> None:
        """Onthoud welke HA-accounts technisch zijn; die staan op 'geen toegang' zolang er niets voor ze is opgeslagen.
        De andere actieve accounts ook: met rechten_uit tellen die als hoofd, ook als ze nog niet in rechten.json staan."""
        geldig = [u for u in ha_gebruikers or [] if HA_ID.match(str(u.get("id") or "").lower())]
        self.technisch = {str(u["id"]).lower(): str(u.get("naam") or "")[:60] for u in geldig if u.get("technisch")}
        self.mensen = {str(u["id"]).lower(): str(u.get("naam") or "")[:60] for u in geldig
                       if not u.get("technisch") and u.get("actief", True)}

    # ---------------- lezen
    def ruw(self) -> dict | None:
        r = self.opslag._lees(BESTAND, None)
        return r if isinstance(r, dict) and isinstance(r.get("huis"), dict) else None

    def stand(self) -> dict:
        """Altijd een volledig en geldig document (ontbrekend = alles uit)."""
        r = self.ruw() or {}
        huis = {s: bool((r.get("huis") or {}).get(s)) for s in HUIS_SOORTEN}
        lo, hi = float(self.inst.temp_min), float(self.inst.temp_max)
        tmin = _klem(float(r.get("temp_min", TEMP_STANDAARD[0])), lo, hi)
        tmax = _klem(float(r.get("temp_max", TEMP_STANDAARD[1])), lo, hi)
        if tmax - tmin < 1:
            tmin, tmax = lo, hi
        gebr = {}
        for hid, g in (r.get("gebruikers") or {}).items():
            if not HA_ID.match(str(hid)) or not isinstance(g, dict):
                continue
            soort = g.get("soort") if g.get("soort") in SOORTEN else "gezin"
            rr = {k: bool((g.get("rechten") or {}).get(k, STANDAARD[soort][k])) for k in GEBRUIKER_RECHTEN}
            if soort == "tablet":
                rr.update({k: False for k in TABLET_NOOIT})
            if soort == "geen":
                rr = dict(STANDAARD["geen"])
            gebr[hid] = {"naam": str(g.get("naam") or "")[:60], "soort": soort, "rechten": rr}
        for hid, naam in self.technisch.items():  # technisch en nog niet opgeslagen: standaard dicht
            gebr.setdefault(hid, {"naam": naam, "soort": "geen", "rechten": dict(STANDAARD["geen"])})
        sinds = r.get("reparaties_sinds")
        sinds = float(sinds) if huis["reparaties"] and isinstance(sinds, (int, float)) and not isinstance(sinds, bool) else None
        return {"huis": huis, "temp_min": tmin, "temp_max": tmax, "buiten_min": lo, "buiten_max": hi,
                "gebruikers": gebr, "thuis_scripts": _thuis_scripts(r.get("thuis_scripts")),
                "reparaties_sinds": sinds,
                "gewijzigd_door": r.get("gewijzigd_door"), "gewijzigd_op": r.get("gewijzigd_op")}

    def effectief(self) -> dict:
        """De stand die geldt. Zonder rechten_uit gelijk aan stand(). Met rechten_uit: alle huisrechten aan en elke mens
        (bekend uit HA of uit rechten.json) hoofd; 'geen toegang' en technische accounts blijven zoals ze staan (dicht).
        rechten.json zelf verandert niet."""
        s = self.stand()
        if not self.uit:
            return s
        gebr = {hid: {"naam": naam, "soort": "hoofd", "rechten": dict(STANDAARD["hoofd"])}
                for hid, naam in self.mensen.items() if hid not in self.technisch}
        for hid, g in s["gebruikers"].items():
            if g["soort"] == "geen" or hid in self.technisch or is_technisch(g["naam"]):
                gebr[hid] = g
            else:
                gebr[hid] = {"naam": g["naam"] or self.mensen.get(hid, ""), "soort": "hoofd",
                             "rechten": dict(STANDAARD["hoofd"])}
        # Toestemmingen (reparaties) blijven zoals de bewoner ze zette: rechten_uit is geen toestemming.
        huis = {k: (s["huis"][k] if k in TOESTEMMING else True) for k in HUIS_SOORTEN}
        return {**s, "huis": huis, "gebruikers": gebr}

    def huis_mag(self, soort: str) -> bool:
        if self.uit and soort not in TOESTEMMING:  # rechten voorlopig uit: elk huisrecht aan (vaste grenzen los hiervan)
            return soort in HUIS_SOORTEN
        return bool(self.stand()["huis"].get(soort))  # toestemming (reparaties): altijd de bewaarde stand

    def reparaties_aan(self) -> bool:
        """Heeft een mens op het Rechten-scherm "Kleine reparaties vanzelf" aangezet? (los van rechten_uit)"""
        return bool(self.stand()["huis"].get("reparaties"))

    def thuis_scripts(self) -> frozenset:
        """Eigen scripts die een knop op het Thuis-scherm mag starten (alleen in HA te zetten)."""
        return frozenset(_thuis_scripts((self.ruw() or {}).get("thuis_scripts")))

    def gebruiker(self, ha_id: str | None) -> dict:
        """Rechten van één HA-gebruiker. Onbekend = gezinslid zonder goedkeuren/terugdraaien."""
        g = self.stand()["gebruikers"].get(str(ha_id or "").lower())
        return g or {"naam": "", "soort": "gezin", "rechten": dict(STANDAARD["gezin"])}

    def voor_portaal(self) -> dict:
        """Wat het portaal krijgt (in hallo, status en het bericht 'rechten'). Geen geheimen. thuis_scripts niet: het
        portaal ziet in thuis_stand welke tegels het kastje aanvaardt, meer heeft het niet nodig.
        Met rechten_uit de effectieve stand (alles aan), zodat het portaal vanzelf meegaat; rechten_uit zegt dat erbij."""
        s = self.effectief()
        return {**{k: s[k] for k in ("huis", "temp_min", "temp_max", "buiten_min", "buiten_max", "gebruikers",
                                     "gewijzigd_op", "reparaties_sinds")}, "rechten_uit": self.uit}

    # ---------------- wie mag wijzigen
    def mag_wijzigen(self, ha_id: str | None, is_beheerder: bool) -> tuple[bool, str]:
        hid = str(ha_id or "").lower()
        if not HA_ID.match(hid):
            return False, "Onbekende gebruiker: log in Home Assistant in met je eigen account."
        if self.gebruiker(hid)["soort"] == "tablet":
            return False, "Dit account is een tablet. Rechten wijzigen kan alleen met een eigen account."
        if self.gebruiker(hid)["soort"] == "geen":
            return False, "Dit account heeft geen toegang. Rechten wijzigen kan alleen met een eigen account."
        if not is_beheerder:
            return False, "Alleen een beheerder van Home Assistant kan de rechten wijzigen."
        return True, ""

    # ---------------- schrijven (alleen vanuit het Rechten-scherm)
    def zet(self, nieuw: dict, door_id: str, is_beheerder: bool, opslag_journaal=None) -> dict:
        ok, reden = self.mag_wijzigen(door_id, is_beheerder)
        if not ok:
            raise RechtenFout(reden)
        if not isinstance(nieuw, dict):
            raise RechtenFout("ongeldige invoer")
        with _slot:
            oud = self.stand()
            huis = dict(oud["huis"])
            for s, v in (nieuw.get("huis") or {}).items():
                if s in HUIS_SOORTEN and isinstance(v, bool):
                    huis[s] = v
            lo, hi = oud["buiten_min"], oud["buiten_max"]
            tmin = float(nieuw.get("temp_min", oud["temp_min"]))
            tmax = float(nieuw.get("temp_max", oud["temp_max"]))
            if not (lo <= tmin < tmax <= hi) or tmax - tmin < 1:
                raise RechtenFout(f"Temperatuur: kies een minimum en maximum tussen {lo:g} en {hi:g} °C, "
                                  "minstens 1 graad uit elkaar.")
            gebr = {hid: {"naam": g["naam"], "soort": g["soort"], "rechten": dict(g["rechten"])}
                    for hid, g in oud["gebruikers"].items()}
            for hid, g in (nieuw.get("gebruikers") or {}).items():
                hid = str(hid).lower()
                if not HA_ID.match(hid) or not isinstance(g, dict):
                    continue
                if g.get("weg") is True:
                    gebr.pop(hid, None)
                    continue
                cur = gebr.get(hid) or {"naam": "", "soort": "gezin", "rechten": dict(STANDAARD["gezin"])}
                soort = g.get("soort") if g.get("soort") in SOORTEN else cur["soort"]
                if soort != cur["soort"]:
                    cur["rechten"] = dict(STANDAARD[soort])
                for k, v in (g.get("rechten") or {}).items():
                    if k in GEBRUIKER_RECHTEN and isinstance(v, bool):
                        cur["rechten"][k] = v
                if soort == "tablet":
                    cur["rechten"].update({k: False for k in TABLET_NOOIT})
                if soort == "geen":
                    cur["rechten"] = dict(STANDAARD["geen"])
                if hid == door_id and soort == "tablet":
                    raise RechtenFout("Je kunt je eigen account niet als tablet markeren.")
                if hid == door_id and soort == "geen":
                    raise RechtenFout("Je kunt je eigen account niet op geen toegang zetten.")
                cur["soort"] = soort
                if isinstance(g.get("naam"), str):
                    cur["naam"] = g["naam"][:60]
                gebr[hid] = cur
            scripts = oud["thuis_scripts"]
            if "thuis_scripts" in nieuw:
                v = nieuw["thuis_scripts"]
                if not isinstance(v, list) or not all(isinstance(s, str) and SCRIPT_ID.match(s) for s in v):
                    raise RechtenFout("Eigen scripts: dat is geen geldige lijst met scripts.")
                if len(set(v)) > MAX_THUIS_SCRIPTS:
                    raise RechtenFout(f"Eigen scripts: je kunt er hooguit {MAX_THUIS_SCRIPTS} toestaan.")
                scripts = sorted(set(v))
            nu = time.time()
            if not huis["reparaties"]:
                sinds = None
            elif oud["huis"]["reparaties"] and oud["reparaties_sinds"]:
                sinds = oud["reparaties_sinds"]
            else:
                sinds = nu  # net aangezet door een mens op het Rechten-scherm
            doc = {"huis": huis, "temp_min": tmin, "temp_max": tmax, "gebruikers": gebr, "thuis_scripts": scripts,
                   "reparaties_sinds": sinds, "gewijzigd_door": door_id, "gewijzigd_op": nu}
            self.opslag._schrijf(BESTAND, doc)
            if opslag_journaal:
                velden = ("huis", "temp_min", "temp_max", "gebruikers", "thuis_scripts")
                opslag_journaal("rechten", "rechten.json", {k: oud[k] for k in velden}, {k: doc[k] for k in velden}, True)
        return self.stand()

    # ---------------- eenmalige overname
    def migreer(self, states: dict | None) -> bool:
        """Bestaat rechten.json nog niet: maak hem. Stonden de oude helpers in HA, neem dan hun stand over, anders
        alles uit. Geeft True als er iets is aangemaakt."""
        with _slot:
            if self.ruw() is not None:
                return False
            states = states or {}
            huis = {s: (states.get(eid) or {}).get("state") == "on" for s, eid in OUDE_HELPERS.items()}
            if OUDE_HELPERS["bouwen"] not in states:
                # Het recht "Huis aanpassen" stond vroeger alleen in het portaal; zonder helper: uit (veilig).
                huis["bouwen"] = False
            huis["voertuig"] = False  # een auto bedienen kende het oude systeem niet; altijd eerst dicht
            huis["reparaties"] = False  # toestemming van de bewoner: nooit vanzelf aan
            self.opslag._schrijf(BESTAND, {"huis": huis, "temp_min": TEMP_STANDAARD[0], "temp_max": TEMP_STANDAARD[1],
                                           "gebruikers": {}, "gewijzigd_door": "overname", "gewijzigd_op": time.time()})
            return True
