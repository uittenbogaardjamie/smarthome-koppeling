"""De ingang van de module Facturen: verwerk(methode, pad, query, body) -> (status, inhoud).

Vervangt de FastAPI-app van de proef (facturen/app/main.py): dezelfde paden ("api/..."), dezelfde antwoorden en
dezelfde Nederlandse foutzinnen. De controle van de invoer die pydantic deed, staat hier met de hand en is minstens
zo streng: onbekende velden geweigerd, lengtes, stuurtekens, e-mail, hooguit 50 regels, alleen echte getallen en
echte ja/nee-waarden. De pdf gaat niet via verwerk maar via pdf_voor (chat.py: GET lokaal/facturen/pdf/<id>).
Concept (0.4.44): "Klopt dit?" (api/facturen/controle) geeft een sleutel mee; GET pdf/concept/<sleutel> (concept_pdf)
toont de factuur zoals hij wordt, met CONCEPT erover, zonder nummer en zonder iets vast te leggen. De sleutels staan
alleen in het geheugen (hooguit 20, een uur geldig).

Wie dit mag aanroepen, bepaalt chat.py (slot van het portaal + HA-beheerder die geen tablet is). Hier draait alles
synchroon (chat.py roept het aan in asyncio.to_thread). De log noemt nooit klantnamen, bedragen of mailadressen.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
import re
import secrets
import threading
import time
import traceback
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs

from . import geld, mail
from .db import Opslag, OpslagFout
from .pdf import STANDAARD_STIJL, STIJLEN, jpeg_maten, maak_beeld, maak_pdf, pdf_bestandsnaam, zonder_btw

log = logging.getLogger("koppeling.facturen")

KOR_ZIN = ("Factuur vrijgesteld van omzetbelasting op grond van artikel 25 Wet OB "
           "(kleineondernemersregeling).")
EMAIL_RE = re.compile(r"^[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[^@\s<>,;\"]+$")
NUMMER_RE = re.compile(r"^\d{4}-\d{4}$")
AANVRAAG_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
DATUM_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^-?\d{1,18}$")
MAX_GETAL = 2 ** 53  # groter is altijd een fout (en past niet in SQLite)
FOUT_ALGEMEEN = "Er klopt iets niet aan de ingevulde gegevens."
FOUT_ONVERWACHT = "Er ging iets mis. Probeer het nog eens."
FOUT_ADRES = "Dit adres bestaat niet."
FOUT_CONCEPT = "Dit voorbeeld is verlopen. Ga terug en druk nog eens op Verder: controleren."
LOGO_MAX = 68_000  # bytes; als base64 past het dan in één bericht van 100 KB (HA en website)
LOGO_RE = re.compile(r"^[0-9a-f]{20}$")
# Bonnen bij onkosten (0.4.51): een jpeg per dagregel in datamap/bonnen/<hash>.jpg; op de factuur een bijlage-pagina.
BON_RE = re.compile(r"^[0-9a-f]{24}$")
BON_MAX = 1_500_000  # bytes; vanuit HA past er per bericht minder (het scherm maakt hem kleiner), via WhatsApp meer
BON_MAX_TEKST = BON_MAX * 4 // 3 + 8
CONCEPT_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
CONCEPT_MAX = 20       # zoveel concepten tegelijk in het geheugen; het oudste gaat eruit
CONCEPT_SEC = 3600     # zo lang blijft een concept te openen


class Fout(Exception):
    def __init__(self, zin: str, status: int = 422):
        super().__init__(zin)
        self.zin = zin
        self.status = status


# ---------------------------------------------------------------- invoer (in plaats van pydantic)
class _Ongeldig(Exception):
    """Zelfde soorten als pydantic, zodat _foutzin dezelfde zinnen geeft als de proef."""

    def __init__(self, soort: str, loc: tuple, max_length: int | None = None, msg: str = ""):
        super().__init__(soort)
        self.soort, self.loc, self.max_length, self.msg = soort, loc, max_length, msg


VERPLICHT = object()


def _tekst(max_lengte: int = 200, min_lengte: int = 0, email: bool = False, kaal: bool = False):
    """kaal=True: alleen type en lengte (aantal/prijs: geld.py leest die zelf), zonder bijsnijden."""
    def lees(v, loc):
        if not isinstance(v, str):
            raise _Ongeldig("string_type", loc)
        if not kaal:
            v = v.strip()
        if len(v) > max_lengte:
            raise _Ongeldig("string_too_long", loc, max_length=max_lengte)
        if len(v) < min_lengte:
            raise _Ongeldig("string_too_short", loc)
        if not kaal and any(ord(c) < 32 or ord(c) == 127 for c in v):
            raise _Ongeldig("value_error", loc, msg="stuurtekens")
        if email and v and not EMAIL_RE.match(v):
            raise _Ongeldig("value_error", loc, msg="email")
        return v
    return lees


def _geheel(ge: int | None = None, le: int | None = None):
    def lees(v, loc):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise _Ongeldig("int_type", loc)
        if isinstance(v, float):
            if not v.is_integer():
                raise _Ongeldig("int_from_float", loc)
            v = int(v)
        if abs(v) > MAX_GETAL or (ge is not None and v < ge) or (le is not None and v > le):
            raise _Ongeldig("int_range", loc)
        return v
    return lees


def _janee(v, loc):
    if not isinstance(v, bool):
        raise _Ongeldig("bool_type", loc)
    return v


def _keuze(*waarden, of_niets: bool = False):
    def lees(v, loc):
        if v is None and of_niets:
            return None
        if isinstance(v, bool) or not any(type(v) is type(w) and v == w for w in waarden):
            raise _Ongeldig("literal_error", loc)
        return v
    return lees


def _datum(v, loc):
    if not isinstance(v, str) or not DATUM_RE.match(v):
        raise _Ongeldig("date_type", loc)
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise _Ongeldig("date_from_datetime_parsing", loc) from None


def _aanvraag(v, loc):
    if v is None:
        return None
    if not isinstance(v, str) or not AANVRAAG_RE.match(v):
        raise _Ongeldig("string_pattern_mismatch", loc)
    return v


def _ids(max_lengte: int = 1000):
    """Lijst met ids (dagregels), elk hooguit één keer; None of ontbreken = geen."""
    lees_id = _geheel(1)

    def lees(v, loc):
        if v is None:
            return None
        if not isinstance(v, list):
            raise _Ongeldig("list_type", loc)
        if len(v) > max_lengte:
            raise _Ongeldig("too_long", loc)
        uit = [lees_id(x, loc) for x in v]
        if len(set(uit)) != len(uit):
            raise _Ongeldig("value_error", loc, msg="dubbel")
        return uit
    return lees


def _of_niets(lezer):
    """None mag ook (bijv. 'geen project')."""
    def lees(v, loc):
        return None if v is None else lezer(v, loc)
    return lees


def _lijst(model, min_lengte: int = 0, max_lengte: int = 50):
    def lees(v, loc):
        if not isinstance(v, list):
            raise _Ongeldig("list_type", loc)
        if len(v) > max_lengte:
            raise _Ongeldig("too_long", loc)
        if len(v) < min_lengte:
            raise _Ongeldig("too_short", loc)
        return [_lees(model, x, loc + (i,)) for i, x in enumerate(v)]
    return lees


def _lees(model: tuple, data, loc: tuple = ()) -> dict:
    """model: (naam, lezer, standaard) per veld, in de volgorde van de proef. Eerste fout telt (net als _foutzin)."""
    if not isinstance(data, dict):
        raise _Ongeldig("model_type", loc)
    uit = {}
    for naam, lezer, standaard in model:
        if naam not in data:
            if standaard is VERPLICHT:
                raise _Ongeldig("missing", loc + (naam,))
            uit[naam] = list(standaard) if isinstance(standaard, list) else standaard
            continue
        uit[naam] = lezer(data[naam], loc + (naam,))
    namen = {m[0] for m in model}
    for k in data:
        if k not in namen:
            raise _Ongeldig("extra_forbidden", loc + (str(k)[:40],))
    return uit


INSTELLINGEN_IN = (
    ("bedrijfsnaam", _tekst(), ""), ("adres", _tekst(), ""), ("postcode", _tekst(), ""), ("plaats", _tekst(), ""),
    ("kvk", _tekst(), ""), ("btw_id", _tekst(), ""), ("iban", _tekst(), ""), ("tnv", _tekst(), ""),
    ("email", _tekst(email=True), ""), ("telefoon", _tekst(), ""),
    ("btw_regeling", _keuze("btw", "kor", "verlegd"), "btw"), ("standaard_tarief", _keuze(21, 9, 0), 21),
    ("kor_zin", _tekst(300), KOR_ZIN), ("betaaltermijn", _geheel(0, 365), 14),
    ("mail_server", _tekst(), ""), ("mail_poort", _geheel(1, 65535), 587), ("mail_gebruiker", _tekst(), ""),
    ("mail_afzender", _tekst(email=True), ""), ("mail_eigen_adres", _tekst(email=True), ""),
    ("stijl", _keuze(*STIJLEN), STANDAARD_STIJL),
)
STANDAARD_INSTELLINGEN = {naam: standaard for naam, _, standaard in INSTELLINGEN_IN}
KLANT_IN = (("naam", _tekst(min_lengte=1), VERPLICHT), ("adres", _tekst(), ""), ("postcode", _tekst(), ""),
            ("plaats", _tekst(), ""), ("email", _tekst(email=True), ""), ("btw_id", _tekst(30), ""),
            ("verborgen", _janee, False), ("particulier", _janee, False))
REGEL_IN = (("omschrijving", _tekst(), ""), ("aantal", _tekst(30, kaal=True), ""),
            ("prijs", _tekst(30, kaal=True), ""), ("tarief", _keuze(21, 9, 0, of_niets=True), None),
            ("dagboek_ids", _ids(), None))  # uit het voorstel (0.4.49); mag mee, wordt niet gebruikt
BEREKEN_IN = (("regels", _lijst(REGEL_IN, 0, 50), []),)
FACTUUR_IN = (("klant_id", _geheel(), VERPLICHT), ("datum", _datum, VERPLICHT),
              ("regels", _lijst(REGEL_IN, 1, 50), VERPLICHT), ("ook_naar_klant", _janee, False),
              ("aanvraag", _aanvraag, None), ("dagboek", _ids(), None))
# eenheid van een soort werk (0.4.45): de prijs geldt per stuk, per meter, per m² of per uur
EENHEDEN = ("stuk", "m", "m2", "uur")
EENHEID_KORT = {"stuk": "", "m": "m", "m2": "m²", "uur": "uur"}


def _per(eenheid: str | None) -> str:
    """'per stuk', 'per m', 'per m²', 'per uur'."""
    return "per " + (EENHEID_KORT.get(eenheid or "stuk") or "stuk")


def _met_eenheid(aantal: int, naam: str, eenheid: str | None) -> str:
    """Voor een samengevoegde regel: '12,5 m Blad', '3 uur Montage', '2 × Kast', 'Kast' (één stuk)."""
    kort = EENHEID_KORT.get(eenheid or "stuk")
    if kort:
        return f"{geld.aantal_tekst(aantal)} {kort} {naam}"
    return naam if aantal == 1000 else f"{geld.aantal_tekst(aantal)} × {naam}"


WERKSOORT_IN = (("naam", _tekst(100, min_lengte=1), VERPLICHT), ("prijs", _tekst(30, kaal=True), VERPLICHT),
                ("tarief", _keuze(21, 9, 0, of_niets=True), None), ("verborgen", _janee, False),
                ("project_id", _of_niets(_geheel()), None),  # alleen bij dit project (0.4.43); leeg = overal
                ("eenheid", _keuze(*EENHEDEN), "stuk"),  # 0.4.45
                ("soort", _keuze("dienst", "product"), "dienst"))  # 0.4.50: werk of iets dat je levert
def _prijslijst(v, loc):
    """{"<werksoort_id>": "<prijs>"} voor eigen prijzen per project (0.4.42); None = laten staan."""
    if v is None:
        return None
    if not isinstance(v, dict):
        raise _Ongeldig("dict_type", loc)
    if len(v) > 200:
        raise _Ongeldig("too_long", loc)
    uit = {}
    for k, prijs in v.items():
        if not isinstance(k, str) or not ID_RE.match(k):
            raise _Ongeldig("int_parsing", loc + (str(k)[:40],))
        uit[int(k)] = _tekst(30, kaal=True)(prijs, loc + (k,))
    return uit


ITEM_IN = (("werksoort_id", _geheel(), VERPLICHT), ("aantal", _tekst(30, kaal=True), VERPLICHT))
# werksoort_id None = iets anders (0.4.36): dan zelf omschrijving en prijs per stuk (en eventueel btw-tarief)
DAGREGEL_IN = (("datum", _datum, VERPLICHT), ("klant_id", _geheel(), VERPLICHT),
               ("werksoort_id", _of_niets(_geheel()), VERPLICHT), ("aantal", _tekst(30, kaal=True), VERPLICHT),
               ("notitie", _tekst(100), ""), ("project_id", _of_niets(_geheel()), None),
               ("omschrijving", _tekst(100), ""), ("prijs", _tekst(30, kaal=True), ""),
               ("tarief", _keuze(21, 9, 0, of_niets=True), None), ("tot", _of_niets(_datum), None),
               ("items", _of_niets(_lijst(ITEM_IN, 1, 50)), None), ("apart", _janee, False),
               ("eenheid", _keuze(*EENHEDEN), "stuk"),  # bij iets anders (0.4.45)  # meer handelingen op een dag (0.4.42)
               ("onkosten", _janee, False), ("bon", _of_niets(_tekst(BON_MAX_TEKST, kaal=True)), None),  # 0.4.51
               ("met_btw", _janee, False))  # onkosten: het bedrag zoals op de bon, met btw (0.4.51)
# van/tot (0.4.38): alleen de open regels in die periode, bijvoorbeeld één week (maandag t/m zondag)
VOORSTEL_IN = (("klant_id", _geheel(), VERPLICHT), ("project_id", _of_niets(_geheel()), None),
               ("van", _of_niets(_datum), None), ("tot", _of_niets(_datum), None),
               ("onkosten", _janee, False),  # 0.4.51: alleen de onkosten (eigen factuur), anders alles behalve onkosten
               ("meerwerk_samen", _janee, False))  # 0.4.53: meerwerk van één dag op één regel
PROJECT_IN = (("klant_id", _geheel(), VERPLICHT), ("naam", _tekst(100, min_lengte=1), VERPLICHT),
              ("aannemer", _tekst(100), ""))
PROJECT_WIJZIG_IN = (("naam", _tekst(100, min_lengte=1), VERPLICHT), ("klaar", _janee, False),
                     ("aannemer", _of_niets(_tekst(100)), None), ("eigen_prijzen", _of_niets(_janee), None),
                     ("prijzen", _prijslijst, None))
STARTNUMMER_IN = (("jaar", _geheel(2000, 2099), VERPLICHT), ("volgnr", _geheel(1, 9999), VERPLICHT))
BETAALD_IN = (("betaald", _janee, VERPLICHT),)
MAIL_IN = (("ook_naar_klant", _janee, False),)
LOGO_IN = (("data", _tekst(4 * LOGO_MAX, min_lengte=1, kaal=True), VERPLICHT),)  # te groot: nette zin bij het lezen
KLANTVELDEN = ("naam", "adres", "postcode", "plaats", "email", "btw_id")

VELDNAMEN = {
    "bedrijfsnaam": "Bedrijfsnaam", "adres": "Adres", "postcode": "Postcode", "plaats": "Plaats",
    "kvk": "KvK-nummer", "btw_id": "Btw-id", "iban": "IBAN", "tnv": "Ten name van",
    "email": "E-mailadres", "telefoon": "Telefoon", "btw_regeling": "Btw-regeling",
    "standaard_tarief": "Btw-tarief", "kor_zin": "Zin onder de factuur",
    "betaaltermijn": "Betaaltermijn", "mail_server": "Mailserver", "mail_poort": "Poort",
    "mail_gebruiker": "Gebruikersnaam", "mail_afzender": "Afzender",
    "mail_eigen_adres": "Mijn eigen adres", "naam": "Naam", "klant_id": "Klant",
    "datum": "Datum", "regels": "Regels", "omschrijving": "Omschrijving", "aantal": "Aantal",
    "prijs": "Prijs", "tarief": "Btw-tarief", "jaar": "Jaar", "volgnr": "Nummer",
    "werksoort_id": "Soort werk", "notitie": "Notitie", "dagboek": "Werkdagboek",
    "project_id": "Project", "aannemer": "Aannemer", "van": "Van", "tot": "Tot", "items": "Wat je gedaan hebt",
    "eigen_prijzen": "Eigen prijzen", "apart": "Elke handeling apart", "prijzen": "Prijzen", "klaar": "Klaar", "stijl": "Stijl", "data": "Logo",
}
DAGEN = ("ma", "di", "wo", "do", "vr", "za", "zo")
MAANDEN_KORT = ("jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec")


def _foutzin(e: _Ongeldig) -> str:
    """Zelfde zinnen als _foutzin in de proef."""
    loc = list(e.loc)
    soort = e.soort
    if soort == "json_invalid" or not loc:
        return FOUT_ALGEMEEN
    if soort == "extra_forbidden":
        return "Er werd een onbekend veld meegestuurd."
    regel = ""
    if len(loc) >= 2 and loc[0] == "regels" and isinstance(loc[1], int):
        regel = f"Regel {loc[1] + 1}: "
    naam = VELDNAMEN.get(str(loc[-1]), "Een veld")
    if loc == ["regels"] and soort == "too_long":
        return "Een factuur kan hooguit 50 regels hebben."
    if loc == ["regels"] and soort == "too_short":
        return "Zet minstens één regel op de factuur."
    if soort == "string_too_long":
        return f"{regel}{naam} is te lang (hooguit {e.max_length} tekens)."
    if soort == "string_too_short":
        return f"{regel}Vul {naam.lower()} in."
    if soort == "value_error" and e.msg == "email":
        return f"{naam}: dit is geen geldig e-mailadres."
    if soort == "value_error" and e.msg == "stuurtekens":
        return f"{regel}{naam} bevat tekens die niet kunnen."
    if soort == "value_error" and e.msg == "dubbel":
        return "Een dag uit het werkdagboek staat er twee keer in."
    return f"{regel}{naam} klopt niet."


# ---------------------------------------------------------------- hulpjes (uit de proef)
def _regels_lezen(regels: list[dict], kor: bool, standaard_tarief: int, streng: bool):
    """kor: geen btw op de factuur (kleineondernemersregeling of btw verlegd)."""
    """Geeft (goede regels, per regel {bedrag|fout})."""
    goed, uitkomst = [], []
    for i, r in enumerate(regels, start=1):
        leeg = not (r["omschrijving"] or r["prijs"].strip())  # aantal staat standaard op 1
        if leeg and not streng:
            uitkomst.append({})
            continue
        try:
            if not r["omschrijving"]:
                raise geld.GeldFout("Vul een omschrijving in.")
            aantal = geld.lees_aantal(r["aantal"])
            prijs = geld.lees_bedrag(r["prijs"])
        except geld.GeldFout as e:
            if streng:
                raise Fout(f"Regel {i}: {e}") from None
            uitkomst.append({"fout": str(e)})
            continue
        tarief = 0 if kor else (r["tarief"] if r["tarief"] is not None else standaard_tarief)
        regel = {"omschrijving": r["omschrijving"], "aantal": aantal, "prijs": prijs, "tarief": tarief}
        goed.append(regel)
        b = geld.regel_bedrag(aantal, prijs)
        uitkomst.append({"bedrag": b, "bedrag_tekst": geld.euro(b)})
    return goed, uitkomst


def _totalen_tekst(t: dict) -> dict:
    return {
        "subtotaal": t["subtotaal"], "subtotaal_tekst": geld.euro(t["subtotaal"]),
        "btw": [dict(b, btw_tekst=geld.euro(b["btw"]), grondslag_tekst=geld.euro(b["grondslag"]))
                for b in t["btw"]],
        "btw_totaal": t["btw_totaal"],
        "totaal": t["totaal"], "totaal_tekst": geld.euro(t["totaal"]),
    }


def _is_ingesteld(inst: dict) -> bool:
    return all(inst.get(k) for k in ("bedrijfsnaam", "adres", "plaats", "iban"))


def _factuur_naar_buiten(f: dict) -> dict:
    g = f["gegevens"]
    kor = zonder_btw(g["regeling"])
    t = geld.totalen(g["regels"], kor)
    regels = [{"omschrijving": r["omschrijving"], "aantal_tekst": geld.aantal_tekst(r["aantal"]),
               "prijs_tekst": geld.euro(r["prijs"]), "tarief": None if kor else r["tarief"],
               "bedrag_tekst": geld.euro(geld.regel_bedrag(r["aantal"], r["prijs"]))}
              for r in g["regels"]]
    return {
        "id": f["id"], "nummer": f["nummer"], "datum": f["datum"],
        "vervaldatum": f["vervaldatum"], "klant_id": f["klant_id"], "klant": g["klant"],
        "regeling": g["regeling"], "regels": regels, "totalen": _totalen_tekst(t),
        "credit_bij": g.get("credit_bij"), "credit_van": f["credit_van"],
        "credit_nummer": f.get("credit_nummer"),
        "gemaild": f["gemaild"], "gemaild_aan": f["gemaild_aan"], "gemaild_op": f["gemaild_op"],
        "mail_fout": f["mail_fout"], "betaald": f["betaald"],
        "klant_heeft_email": bool(g["klant"].get("email")),
    }


def _dag_kort(iso: str) -> str:
    """'2026-11-30' -> 'ma 30 nov'."""
    d = date.fromisoformat(iso)
    return f"{DAGEN[d.weekday()]} {d.day} {MAANDEN_KORT[d.month - 1]}"


def _dagen_kort(van: str, tot: str | None) -> str:
    """Eén dag of meer (0.4.40): 'ma 7 t/m di 8 dec', over de maand heen 'ma 30 nov t/m di 1 dec'."""
    if not tot or tot == van:
        return _dag_kort(van)
    a, b = date.fromisoformat(van), date.fromisoformat(tot)
    begin = f"{DAGEN[a.weekday()]} {a.day}" if a.month == b.month else _dag_kort(van)
    return f"{begin} t/m {_dag_kort(tot)}"


def _werksoort_naar_buiten(w: dict) -> dict:
    return {"id": w["id"], "naam": w["naam"], "prijs_tekst": geld.euro(w["prijs"]),
            "prijs_kaal": geld.bedrag_kaal(w["prijs"]), "tarief": w["tarief"],
            "verborgen": bool(w["verborgen"]), "gebruikt": w.get("gebruikt", 0), "project_id": w.get("project_id"),
            "eenheid": w.get("eenheid") or "stuk", "per": _per(w.get("eenheid")), "soort": w.get("soort") or "dienst"}


def _dagregel_naar_buiten(r: dict) -> dict:
    b = geld.regel_bedrag(r["aantal"], r["prijs"])
    return {"id": r["id"], "datum": r["datum"], "tot": r.get("tot"), "dag_tekst": _dagen_kort(r["datum"], r.get("tot")),
            "klant_id": r["klant_id"],
            "klant_naam": r["klant_naam"], "werksoort_id": r["werksoort_id"], "omschrijving": r["omschrijving"],
            "aantal_tekst": geld.aantal_tekst(r["aantal"]), "prijs_tekst": geld.euro(r["prijs"]),
            "eenheid": r.get("eenheid") or "stuk", "per": _per(r.get("eenheid")),
            "bedrag": b, "bedrag_tekst": geld.euro(b), "notitie": r["notitie"],
            "project_id": r.get("project_id"), "project_naam": r.get("project_naam") or "",
            "project_aannemer": r.get("project_aannemer") or "", "project_tekst": _project_tekst(r),
            "factuur_nummer": r.get("factuur_nummer"),
            "onkosten": bool(r.get("onkosten")), "bon": bool(r.get("bon"))}


def _project_tekst(r: dict) -> str:
    """Projectnaam met de aannemer erachter, zoals op het scherm: 'Nieuwbouw De Weide (Dura)'."""
    naam, aannemer = r.get("project_naam") or "", r.get("project_aannemer") or ""
    return f"{naam} ({aannemer})" if naam and aannemer else naam


def _project_naar_buiten(p: dict, prijzen: dict[int, int] | None = None) -> dict:
    return {"id": p["id"], "klant_id": p["klant_id"], "klant_naam": p["klant_naam"], "naam": p["naam"],
            "aannemer": p.get("aannemer") or "", "eigen_prijzen": bool(p.get("eigen_prijzen")),
            "prijzen": {str(w): geld.bedrag_kaal(c) for w, c in (prijzen or {}).items()},
            "klaar": bool(p["klaar"]), "gebruikt": p.get("gebruikt", 0), "open": p.get("open", 0)}


def _is_korting(omschrijving: str) -> bool:
    """'Korting', 'Korting: trouwe klant', 'korting 10%' (0.4.46): een min-regel in het dagboek."""
    return str(omschrijving or "").strip().lower().startswith("korting")


def _geen_korting_knop(body) -> None:
    if isinstance(body, dict) and _is_korting(body.get("naam")):
        raise Fout("Korting is geen vaste knop: gebruik de tegel Korting in het dagboek, of + Korting op de factuur.")


def _werksoort_lezen(w: dict) -> dict:
    try:
        prijs = geld.lees_bedrag(w["prijs"])
    except geld.GeldFout as e:
        raise Fout(str(e)) from None
    if prijs <= 0:
        raise Fout("De prijs moet meer dan € 0,00 zijn.")
    return dict(w, prijs=prijs)


def _per_erbij(r: dict) -> str:
    """' per m' achter de omschrijving op de factuur; niets bij per stuk (zoals voor 0.4.45)."""
    return f" {_per(r.get('eenheid'))}" if EENHEID_KORT.get(r.get("eenheid") or "stuk") else ""


MEERWERK_RE = re.compile(r"^\s*meerwerk\b\s*:?\s*", re.I)


def _meerwerk_samen(rijen: list[dict]) -> list[dict]:
    """Meerwerk van dezelfde dag(en), klant/project, notitie en btw op één regel (Jamie 10-12): 'Meerwerk: stopcontact
    verlegd, plint zagen', aantal 1, prijs = de som. Eén los meerwerk blijft zoals het is."""
    groepen: dict[tuple, list[dict]] = {}
    for r in rijen:
        if MEERWERK_RE.match(r["omschrijving"]) and r["prijs"] > 0:
            groepen.setdefault((r["datum"], r.get("tot"), r.get("project_id"), r["notitie"], r["tarief"]), []).append(r)
    samen = {id(g[0]): g for g in groepen.values() if len(g) > 1}
    weg = {id(r) for g in samen.values() for r in g[1:]}
    uit = []
    for r in rijen:
        if id(r) in weg:
            continue
        g = samen.get(id(r))
        if not g:
            uit.append(r)
            continue
        delen = []
        for x in g:
            naam = MEERWERK_RE.sub("", x["omschrijving"]).strip() or x["omschrijving"]
            delen.append(naam if x["aantal"] == 1000 else f"{geld.aantal_tekst(x['aantal'])}x {naam}")
        uit.append({**r, "omschrijving": "Meerwerk: " + ", ".join(delen), "aantal": 1000, "eenheid": "stuk",
                    "prijs": sum(geld.regel_bedrag(x["aantal"], x["prijs"]) for x in g), "_ids": [x["id"] for x in g]})
    return uit


def _voorstel_regels(rijen: list[dict], meerwerk_samen: bool = False) -> list[dict]:
    """Open dagregels -> regels voor een nieuwe factuur. Eén regel per dag ('ma 30 nov: Blokjes plaatsen (Project X)');
    zijn het er meer dan 50, dan één regel per soort werk, project en prijs ('Blokjes plaatsen, Project X (30 nov t/m
    4 dec)')."""
    def regel(oms, aantal, prijs, tarief, ids):
        # dagboek_ids (0.4.49): welke dagregels in deze regel zitten; haal je de regel van de factuur, dan blijven
        # alleen die dagregels open in het dagboek
        return {"omschrijving": oms[:200], "aantal": geld.aantal_tekst(aantal), "prijs": geld.bedrag_kaal(prijs),
                "tarief": tarief, "dagboek_ids": ids}

    def erbij(r):
        # vaste volgorde op de factuur (Jamie 9-12): aannemer, project, extra informatie
        extra = ", ".join(x for x in (r.get("project_aannemer") or "", r.get("project_naam") or "", r["notitie"]) if x)
        return f" ({extra})" if extra else ""
    if meerwerk_samen:
        rijen = _meerwerk_samen(rijen)
    if len(rijen) <= 50:
        return [regel(f"{_dagen_kort(r['datum'], r.get('tot'))}: {r['omschrijving']}{_per_erbij(r)}{erbij(r)}",
                      r["aantal"], r["prijs"], r["tarief"], r.get("_ids") or [r["id"]])
                for r in rijen]
    groepen: dict[tuple, dict] = {}
    for r in rijen:
        oms = ", ".join(x for x in (r["omschrijving"] + _per_erbij(r), r.get("project_aannemer") or "",
                                    r.get("project_naam") or "") if x)
        g = groepen.setdefault((oms, r["prijs"], r["tarief"]),
                               {"aantal": 0, "van": r["datum"], "tot": r["datum"], "ids": []})
        g["aantal"] += r["aantal"]
        g["ids"].extend(r.get("_ids") or [r["id"]])
        g["van"], g["tot"] = min(g["van"], r["datum"]), max(g["tot"], r.get("tot") or r["datum"])
    if len(groepen) > 50:
        raise Fout("Er staan te veel verschillende soorten werk open voor één factuur (hooguit 50).")

    def periode(van, tot):
        a, b = date.fromisoformat(van), date.fromisoformat(tot)
        return f"{a.day} {MAANDEN_KORT[a.month - 1]}" + ("" if a == b else f" t/m {b.day} {MAANDEN_KORT[b.month - 1]}")
    return [regel(f"{oms} ({periode(g['van'], g['tot'])})", g["aantal"], prijs, tarief, g["ids"])
            for (oms, prijs, tarief), g in groepen.items()]


def _afzender(inst: dict) -> dict:
    return {k: inst[k] for k in ("bedrijfsnaam", "adres", "postcode", "plaats", "kvk",
                                 "btw_id", "iban", "tnv", "email", "telefoon")}


def _id(tekst: str, veld: str) -> int:
    """Getal uit het pad; anders dezelfde 422 als FastAPI bij een pad-parameter die geen getal is."""
    if not ID_RE.match(tekst):
        raise _Ongeldig("int_parsing", ("path", veld))
    return int(tekst)


# ---------------------------------------------------------------- de module
class Facturen:
    """Eén per kastje. datamap: <datamap van de add-on>/facturen. wachtwoord: functie die het mailwachtwoord geeft
    (uit de add-on-optie; elke keer opnieuw gevraagd, nooit bewaard). verzender: alleen voor de tests."""

    def __init__(self, datamap: str | Path, verzender=None, wachtwoord=None):
        self.datamap = Path(datamap)
        self.opslag = Opslag(self.datamap)
        self.verzender = verzender or mail.SmtpVerzender()
        mail.zet_wachtwoord_bron(wachtwoord)
        self._concepten: dict[str, tuple[float, dict]] = {}  # sleutel -> (tijd, gelezen invoer); alleen geheugen
        self._concept_slot = threading.Lock()

    # ----- ingang
    def verwerk(self, methode: str, pad: str, query: str = "", body=None) -> tuple[int, object]:
        """methode GET|POST|PUT|PATCH|DELETE, pad 'api/...', query 'jaar=2026', body dict of None.
        Geeft (status, inhoud); inhoud is een dict of (bij de lijsten) een list, altijd JSON-baar."""
        try:
            return 200, self._route(str(methode or "").upper(), str(pad or ""), str(query or ""), body)
        except Fout as e:
            return e.status, {"fout": e.zin}
        except OpslagFout as e:
            return e.status, {"fout": e.zin}
        except _Ongeldig as e:
            return 422, {"fout": _foutzin(e)}
        except Exception as e:  # noqa: BLE001 - nooit een stack trace of inhoud naar buiten
            plek = traceback.extract_tb(e.__traceback__)[-1] if e.__traceback__ else None
            log.error("facturen: onverwachte fout (%s%s)", type(e).__name__,
                      f" in {Path(plek.filename).name}:{plek.lineno}" if plek else "")
            return 500, {"fout": FOUT_ONVERWACHT}

    def pdf_voor(self, factuur_id: int) -> tuple[bytes, str]:
        """(inhoud, bestandsnaam). Gooit Fout (404) als de factuur niet bestaat. Is de pdf weg, dan wordt hij
        opnieuw gemaakt uit de bewaarde gegevens."""
        if isinstance(factuur_id, bool) or not isinstance(factuur_id, int):
            raise Fout("Deze factuur bestaat niet.", 404)
        f = self._haal_factuur(factuur_id)
        return self._zorg_voor_pdf(f).read_bytes(), pdf_bestandsnaam(f["nummer"])

    def concept_pdf(self, sleutel: str) -> tuple[bytes, str]:
        """(inhoud, bestandsnaam) van het concept bij deze sleutel: de factuur zoals hij nu gemaakt zou worden, met
        CONCEPT erover en zonder nummer. Legt niets vast. Gooit Fout (404) als de sleutel onbekend of verlopen is."""
        f = self._concept_factuur(sleutel)
        return (maak_pdf(f, self._logo_bytes(f["gegevens"].get("logo")), bonnen=self._bonnen_van(f)),
                "concept-factuur.pdf")

    def _concept_factuur(self, sleutel) -> dict:
        if not isinstance(sleutel, str) or not CONCEPT_RE.match(sleutel):
            raise Fout(FOUT_CONCEPT, 404)
        with self._concept_slot:
            self._concepten_opruimen()
            gevonden = self._concepten.get(sleutel)
        if gevonden is None:
            raise Fout(FOUT_CONCEPT, 404)
        fi = gevonden[1]
        inst, klant, kor, goed = self._controleer(fi)  # opnieuw: de klant of instellingen kunnen veranderd zijn
        verval = fi["datum"] + timedelta(days=inst["betaaltermijn"])
        f = {"nummer": "Concept", "datum": fi["datum"].isoformat(), "vervaldatum": verval.isoformat(),
             "gegevens": {**self._gegevens(inst, klant, goed), "concept": True, "bonnen": self._bonnen_namen(fi)},
             "gemaakt": None}
        return f

    def _concept_bewaar(self, fi: dict) -> str:
        sleutel = secrets.token_urlsafe(18)
        with self._concept_slot:
            self._concepten_opruimen()
            while len(self._concepten) >= CONCEPT_MAX:
                del self._concepten[min(self._concepten, key=lambda k: self._concepten[k][0])]
            self._concepten[sleutel] = (time.monotonic(), fi)
        return sleutel

    def _concepten_opruimen(self) -> None:
        grens = time.monotonic() - CONCEPT_SEC
        for k in [k for k, (t, _) in self._concepten.items() if t < grens]:
            del self._concepten[k]

    # ----- intern
    def _instellingen(self) -> dict:
        return {**STANDAARD_INSTELLINGEN, **self.opslag.instellingen()}

    def _pdf_pad(self, f: dict) -> Path:
        nummer = f["nummer"]
        if not NUMMER_RE.match(nummer):  # komt uit de database, maar toch
            raise Fout("Deze factuur heeft een vreemd nummer.", 500)
        return self.datamap / nummer[:4] / f"{nummer}.pdf"

    def _zorg_voor_pdf(self, f: dict, opnieuw: bool = False) -> Path:
        pad = self._pdf_pad(f)
        if opnieuw or not pad.exists():
            pad.parent.mkdir(parents=True, exist_ok=True)
            tijdelijk = pad.with_suffix(".pdf.tmp")
            tijdelijk.write_bytes(maak_pdf(f, self._logo_bytes(f["gegevens"].get("logo")), bonnen=self._bonnen_van(f)))
            os.replace(tijdelijk, pad)
        return pad

    def _logo_bytes(self, naam) -> bytes | None:
        """Het logo bij deze naam (hash), of None. Een factuur onthoudt zijn eigen logo, ook na een nieuw logo."""
        if not isinstance(naam, str) or not LOGO_RE.match(naam):
            return None
        pad = self.datamap / "logo" / f"{naam}.jpg"
        try:
            return pad.read_bytes()
        except OSError:
            return None

    def _bewaar_logo(self, tekst: str) -> dict:
        try:
            data = base64.b64decode(tekst, validate=True)
        except (binascii.Error, ValueError):
            raise Fout("Dit logo kon niet gelezen worden.") from None
        if len(data) > LOGO_MAX:
            raise Fout("Dit logo is te groot. Kies een kleiner plaatje.")
        if not jpeg_maten(data):
            raise Fout("Dit logo kon niet gelezen worden. Kies een foto of plaatje (jpg of png).")
        naam = hashlib.sha256(data).hexdigest()[:20]
        map_ = self.datamap / "logo"
        map_.mkdir(parents=True, exist_ok=True)
        pad = map_ / f"{naam}.jpg"
        if not pad.exists():
            tijdelijk = pad.with_suffix(".tmp")
            tijdelijk.write_bytes(data)
            os.replace(tijdelijk, pad)
        self.opslag.bewaar_instellingen({"logo": naam})
        return {"logo": naam}

    def _haal_factuur(self, factuur_id: int) -> dict:
        f = self.opslag.factuur(factuur_id)
        if not f:
            raise Fout("Deze factuur bestaat niet.", 404)
        return f

    def _mail_factuur(self, f: dict, ook_naar_klant: bool) -> dict:
        inst = self._instellingen()
        naar_klant = bool(ook_naar_klant and f["gegevens"]["klant"].get("email"))
        try:
            pdf = self._zorg_voor_pdf(f).read_bytes()
            bericht, ontvangers = mail.maak_factuurmail(inst, f, pdf, naar_klant)
            mail.verstuur(self.verzender, inst, bericht, ontvangers)
        except mail.MailFout as e:
            self.opslag.zet_mailstatus(f["id"], False, "", e.zin)
            return {"gelukt": False,
                    "melding": f"De factuur is gemaakt, maar niet gemaild: {e.zin}."}
        aan = ", ".join(ontvangers)
        self.opslag.zet_mailstatus(f["id"], True, aan, "")
        wie = "naar jou en naar de klant" if naar_klant else "naar je eigen mailadres"
        return {"gelukt": True, "melding": f"De factuur is gemaild {wie}."}

    def _route(self, m: str, pad: str, query: str, body):
        delen = pad.split("/")
        if len(delen) < 2 or delen[0] != "api" or any(not d for d in delen[1:]) or len(pad) > 200:
            raise Fout(FOUT_ADRES, 404)
        d = delen[1:]
        n = len(d)

        # ----- status en instellingen
        if d == ["status"] and m == "GET":
            return self._status()
        if d == ["instellingen"] and m == "GET":
            return self._lees_instellingen()
        if d == ["instellingen"] and m == "PUT":
            return self._bewaar_instellingen(_lees(INSTELLINGEN_IN, body))
        if d == ["startnummer"] and m == "GET":
            return self._lees_startnummer(query)
        if d == ["startnummer"] and m == "PUT":
            s = _lees(STARTNUMMER_IN, body)
            self.opslag.zet_startnummer(s["jaar"], s["volgnr"])
            return self.opslag.volgend_nummer(s["jaar"])
        if d == ["mail", "test"] and m == "POST":
            return self._testmail()
        if d == ["logo"] and m == "GET":
            data = self._logo_bytes(self._instellingen().get("logo"))
            return {"logo": base64.b64encode(data).decode("ascii") if data else None}
        if d == ["logo"] and m == "PUT":
            return self._bewaar_logo(_lees(LOGO_IN, body)["data"])
        if d == ["logo"] and m == "DELETE":
            self.opslag.bewaar_instellingen({"logo": ""})  # het bestand blijft: oude facturen gebruiken het nog
            return {"logo": None}

        # ----- klanten
        if d == ["klanten"] and m == "GET":
            return self.opslag.klanten()
        if d == ["klanten"] and m == "POST":
            k = _lees(KLANT_IN, body)
            if self.opslag.aantal_klanten() >= 5000:
                raise Fout("Er kunnen geen klanten meer bij.")
            return self.opslag.klant(self.opslag.nieuwe_klant(k))
        if n == 2 and d[0] == "klanten" and m == "PUT":
            klant_id = _id(d[1], "klant_id")
            k = _lees(KLANT_IN, body)
            self.opslag.wijzig_klant(klant_id, k)
            return self.opslag.klant(klant_id)
        if n == 2 and d[0] == "klanten" and m == "DELETE":
            self.opslag.verwijder_klant(_id(d[1], "klant_id"))
            return {"ok": True}

        # ----- facturen
        if d == ["berekenen"] and m == "POST":
            return self._berekenen(_lees(BEREKEN_IN, body))
        if d == ["facturen", "controle"] and m == "POST":
            return self._controle(_lees(FACTUUR_IN, body))
        if d == ["facturen"] and m == "POST":
            return self._maak_factuur(_lees(FACTUUR_IN, body))
        if d == ["facturen"] and m == "GET":
            return [_factuur_naar_buiten(f) for f in self.opslag.facturen()]
        if n == 2 and d[0] == "facturen" and m == "GET":
            return _factuur_naar_buiten(self._haal_factuur(_id(d[1], "factuur_id")))
        if n == 2 and d[0] == "facturen" and m in ("PUT", "PATCH", "DELETE"):
            self._haal_factuur(_id(d[1], "factuur_id"))
            raise Fout("Een gemaakte factuur kan niet meer veranderd of weggegooid worden. "
                       "Klopt er iets niet? Maak dan een creditfactuur.", 409)
        # 0.4.50: bekijken in de pagina zelf (svg per pagina), ook op de iPad in de HA-app
        if n == 3 and d[0] == "facturen" and d[2] == "beeld" and m == "GET":
            f = self._haal_factuur(_id(d[1], "factuur_id"))
            return {"paginas": maak_beeld(f, self._logo_bytes(f["gegevens"].get("logo")))}
        if n == 3 and d[0] == "concept" and d[2] == "beeld" and m == "GET":
            f = self._concept_factuur(d[1])
            return {"paginas": maak_beeld(f, self._logo_bytes(f["gegevens"].get("logo")))}
        if n == 3 and d[0] == "facturen" and d[2] == "betaald" and m == "PUT":
            factuur_id = _id(d[1], "factuur_id")
            b = _lees(BETAALD_IN, body)
            self.opslag.zet_betaald(factuur_id, b["betaald"])
            return _factuur_naar_buiten(self._haal_factuur(factuur_id))
        if n == 3 and d[0] == "facturen" and d[2] == "mail" and m == "POST":
            factuur_id = _id(d[1], "factuur_id")
            return self._mail_opnieuw(factuur_id, _lees(MAIL_IN, body))
        if n == 3 and d[0] == "facturen" and d[2] == "credit" and m == "POST":
            factuur_id = _id(d[1], "factuur_id")
            return self._creditfactuur(factuur_id, _lees(MAIL_IN, body))

        # ----- werkdagboek (0.4.24)
        if d == ["werksoorten"] and m == "GET":
            return [_werksoort_naar_buiten(w) for w in self.opslag.werksoorten()]
        if d == ["werksoorten"] and m == "POST":
            _geen_korting_knop(body)
            wid = self.opslag.nieuwe_werksoort(_werksoort_lezen(_lees(WERKSOORT_IN, body)))
            return _werksoort_naar_buiten(self.opslag.werksoort(wid))
        if n == 2 and d[0] == "werksoorten" and m == "PUT":
            wid = _id(d[1], "werksoort_id")
            _geen_korting_knop(body)
            self.opslag.wijzig_werksoort(wid, _werksoort_lezen(_lees(WERKSOORT_IN, body)))
            return _werksoort_naar_buiten(self.opslag.werksoort(wid))
        if n == 2 and d[0] == "werksoorten" and m == "DELETE":
            self.opslag.verwijder_werksoort(_id(d[1], "werksoort_id"))
            return {"ok": True}
        if d == ["dagboek"] and m == "GET":
            return {"open": [_dagregel_naar_buiten(r) for r in self.opslag.dagregels(True)],
                    "gefactureerd": [_dagregel_naar_buiten(r) for r in self.opslag.dagregels(False, max_=30)],
                    "vandaag": date.today().isoformat()}
        if d == ["dagboek"] and m == "POST":
            return self._dagregel_erbij(_lees(DAGREGEL_IN, body))
        if d == ["dagboek", "voorstel"] and m == "POST":
            return self._dagboek_voorstel(_lees(VOORSTEL_IN, body))
        if n == 3 and d[0] == "dagboek" and d[2] == "bon" and m == "GET":
            did = _id(d[1], "dagregel_id")
            rij = next((x for x in self.opslag.dagregels(True, max_=1000) + self.opslag.dagregels(False, max_=1000)
                        if x["id"] == did), None)
            data = self._bon_bytes(rij.get("bon")) if rij else None
            if not data:
                raise Fout("Bij deze regel zit geen bon.", 404)
            return {"data": base64.b64encode(data).decode("ascii")}
        if n == 2 and d[0] == "dagboek" and m == "DELETE":
            did = _id(d[1], "dagregel_id")
            rij = next((x for x in self.opslag.dagregels(True, max_=1000) if x["id"] == did), None)
            self.opslag.verwijder_dagregel(did)
            bon = rij.get("bon") if rij else None
            if bon and BON_RE.match(bon) and not self.opslag.bon_in_gebruik(bon):
                try:
                    (self.datamap / "bonnen" / f"{bon}.jpg").unlink()
                except OSError:
                    pass
            return {"ok": True}

        # ----- projecten (0.4.24)
        if d == ["projecten"] and m == "GET":
            alle = self.opslag.alle_project_prijzen()
            return [_project_naar_buiten(p, alle.get(p["id"])) for p in self.opslag.projecten()]
        if d == ["projecten"] and m == "POST":
            p = _lees(PROJECT_IN, body)
            pid = self.opslag.nieuw_project(p["klant_id"], p["naam"], p["aannemer"])
            return _project_naar_buiten(self.opslag.project(pid), self.opslag.project_prijzen(pid))
        if n == 2 and d[0] == "projecten" and m == "PUT":
            pid = _id(d[1], "project_id")
            p = _lees(PROJECT_WIJZIG_IN, body)
            prijzen = None
            if p["prijzen"] is not None:
                prijzen = {}
                for wid, tekst in p["prijzen"].items():
                    if not tekst.strip():
                        continue  # leeg = standaardprijs
                    prijzen[wid] = _werksoort_lezen({"prijs": tekst})["prijs"]
            self.opslag.wijzig_project(pid, p["naam"], p["klaar"], p["aannemer"])
            if p["eigen_prijzen"] is not None or prijzen is not None:
                aan = p["eigen_prijzen"] if p["eigen_prijzen"] is not None else bool(self.opslag.project(pid)["eigen_prijzen"])
                self.opslag.zet_eigen_prijzen(pid, aan, prijzen)
            return _project_naar_buiten(self.opslag.project(pid), self.opslag.project_prijzen(pid))
        if n == 2 and d[0] == "projecten" and m == "DELETE":
            self.opslag.verwijder_project(_id(d[1], "project_id"))
            return {"ok": True}
        raise Fout(FOUT_ADRES, 404)

    def _project_van_klant(self, project_id: int | None, klant_id: int) -> dict | None:
        if project_id is None:
            return None
        p = self.opslag.project(project_id)
        if not p or p["klant_id"] != klant_id:
            raise Fout("Dit project hoort niet bij deze klant.")
        return p

    def _dagregel_erbij(self, r: dict) -> dict:
        if not 2000 <= r["datum"].year <= 2099:
            raise Fout("Die datum kan niet.")
        if not self.opslag.klant(r["klant_id"]):
            raise Fout("Kies een klant.")
        tot = r["tot"] if r["tot"] and r["tot"] != r["datum"] else None
        if tot and tot < r["datum"]:
            raise Fout("De laatste dag ligt voor de eerste dag.")
        if tot and (tot - r["datum"]).days > 31:
            raise Fout("Hooguit een maand in één keer. Schrijf langer werk in delen op.")
        p = self._project_van_klant(r["project_id"], r["klant_id"])
        eigen = self.opslag.project_prijzen(p["id"]) if p and p["eigen_prijzen"] else {}
        basis = {"datum": r["datum"].isoformat(), "klant_id": r["klant_id"], "notitie": r["notitie"],
                 "project_id": p["id"] if p else None, "tot": tot.isoformat() if tot else None}
        if r["onkosten"]:
            return self._onkosten_erbij(r, basis)
        if r["bon"] is not None:
            raise Fout("Een bon kan alleen bij onkosten.")
        if r["items"]:
            return self._dag_met_handelingen(dict(r, _project=p), basis, eigen)
        if r["werksoort_id"] is not None:
            w = self.opslag.werksoort(r["werksoort_id"])
            if not w:
                raise Fout("Kies wat je gedaan hebt.")
            self._soort_past(w, p)
            if w["id"] in eigen:
                w = dict(w, prijs=eigen[w["id"]])  # prijs van dit project
        else:  # iets anders: zelf ingevuld, alleen voor deze ene regel
            if not r["omschrijving"]:
                raise Fout("Vul in wat je gedaan hebt.")
            if not r["prijs"].strip():
                raise Fout("Vul de prijs in.")
            if _is_korting(r["omschrijving"]):  # korting (0.4.46): altijd een min-bedrag, wat er ook getypt is
                try:
                    korting = abs(geld.lees_bedrag(r["prijs"]))
                except geld.GeldFout as e:
                    raise Fout(str(e)) from None
                if not korting:
                    raise Fout("Vul het bedrag van de korting in.")
                naam = r["omschrijving"].strip().rstrip(":").strip() or "Korting"  # "Korting: " zonder reden
                w = {"id": None, "naam": naam, "prijs": -korting, "tarief": r["tarief"], "eenheid": "stuk"}
            else:
                w = _werksoort_lezen({"id": None, "naam": r["omschrijving"], "prijs": r["prijs"], "tarief": r["tarief"],
                                      "eenheid": r["eenheid"]})
        try:
            aantal = geld.lees_aantal(r["aantal"])
        except geld.GeldFout as e:
            raise Fout(str(e)) from None
        if aantal < 0:
            raise Fout("Het aantal moet meer dan 0 zijn.")
        did = self.opslag.nieuwe_dagregel(dict(basis, werksoort_id=w["id"], omschrijving=w["naam"], aantal=aantal,
                                               prijs=w["prijs"], tarief=w["tarief"], eenheid=w.get("eenheid")))
        rij = next((x for x in self.opslag.dagregels(True, r["klant_id"], max_=1000) if x["id"] == did), None)
        return _dagregel_naar_buiten(rij)

    def _onkosten_erbij(self, r: dict, basis: dict) -> dict:
        """Onkosten (0.4.51), bijvoorbeeld parkeren: zelf omschrijving en bedrag, eventueel met een foto van de bon.
        Komen nooit op de gewone factuur, alleen op een onkostenfactuur."""
        if r["werksoort_id"] is not None or r["items"]:
            raise Fout("Onkosten schrijf je los op, niet met de knoppen.")
        if not r["omschrijving"]:
            raise Fout("Vul in wat het was, bijvoorbeeld Parkeren.")
        if not r["prijs"].strip():
            raise Fout("Vul het bedrag in.")
        w = _werksoort_lezen({"naam": r["omschrijving"], "prijs": r["prijs"]})
        if r["met_btw"]:
            # Op de bon staat het bedrag met btw. Op de factuur komt het zonder; de btw komt er weer bij (bij de
            # kleineondernemersregeling niet: dan blijft het bedrag zoals het is).
            if self._instellingen()["btw_regeling"] != "kor":
                t = r["tarief"] if r["tarief"] is not None else 21
                w["prijs"] = round(w["prijs"] * 100 / (100 + t))
        try:
            aantal = geld.lees_aantal(r["aantal"] or "1")
        except geld.GeldFout as e:
            raise Fout(str(e)) from None
        if aantal < 0:
            raise Fout("Het aantal moet meer dan 0 zijn.")
        bon = self._bewaar_bon(r["bon"]) if r["bon"] else None
        did = self.opslag.nieuwe_dagregel(dict(basis, werksoort_id=None, omschrijving=r["omschrijving"], aantal=aantal,
                                               prijs=w["prijs"], tarief=r["tarief"], eenheid="stuk", onkosten=True,
                                               bon=bon))
        rij = next((x for x in self.opslag.dagregels(True, r["klant_id"], max_=1000) if x["id"] == did), None)
        return _dagregel_naar_buiten(rij)

    def _bewaar_bon(self, tekst: str) -> str:
        try:
            data = base64.b64decode(tekst, validate=True)
        except (binascii.Error, ValueError):
            raise Fout("De bon kon niet gelezen worden.") from None
        if len(data) > BON_MAX:
            raise Fout("De foto van de bon is te groot.")
        if not jpeg_maten(data):
            raise Fout("De bon kon niet gelezen worden. Stuur een foto (jpg).")
        naam = hashlib.sha256(data).hexdigest()[:24]
        map_ = self.datamap / "bonnen"
        map_.mkdir(parents=True, exist_ok=True)
        pad = map_ / f"{naam}.jpg"
        if not pad.exists():
            tijdelijk = pad.with_suffix(".tmp")
            tijdelijk.write_bytes(data)
            os.replace(tijdelijk, pad)
        return naam

    def _bon_bytes(self, naam) -> bytes | None:
        if not isinstance(naam, str) or not BON_RE.match(naam):
            return None
        try:
            return (self.datamap / "bonnen" / f"{naam}.jpg").read_bytes()
        except OSError:
            return None

    def _bonnen_van(self, f: dict) -> list[bytes]:
        uit = []
        for naam in (f.get("gegevens") or {}).get("bonnen") or []:
            b = self._bon_bytes(naam)
            if b:
                uit.append(b)
        return uit

    @staticmethod
    def _soort_past(w: dict, p: dict | None) -> None:
        if w.get("project_id") is not None and (not p or p["id"] != w["project_id"]):
            raise Fout(f"{w['naam']} hoort bij een ander project.")

    def _dag_met_handelingen(self, r: dict, basis: dict, eigen: dict[int, int]) -> dict:
        """Meer handelingen op een dag (0.4.42): één dagregel ('Keuken plaatsen, 3 × Extra kast') met het totaal als
        prijs; bij verschillende btw-tarieven één regel per tarief. Eén handeling: gewoon een gewone dagregel.
        apart: elke handeling een eigen regel (vinkje 'Elke handeling apart op de factuur')."""
        if r["werksoort_id"] is not None or r["omschrijving"] or r["prijs"]:
            raise Fout("Kies of de knoppen, of Iets anders.")
        groepen: dict = {}
        gezien = set()
        for it in r["items"]:
            w = self.opslag.werksoort(it["werksoort_id"])
            if not w:
                raise Fout("Kies wat je gedaan hebt.")
            self._soort_past(w, r["_project"])
            if w["id"] in gezien:
                raise Fout("Een soort werk staat er twee keer in.")
            gezien.add(w["id"])
            try:
                aantal = geld.lees_aantal(it["aantal"])
            except geld.GeldFout as e:
                raise Fout(str(e)) from None
            if aantal < 0:
                raise Fout("Het aantal moet meer dan 0 zijn.")
            groepen.setdefault(w["tarief"], []).append((w, aantal, eigen.get(w["id"], w["prijs"])))
        rijen = []
        for tarief, lijst in groepen.items():
            if len(lijst) == 1 or r["apart"]:
                for w, aantal, prijs in lijst:
                    rijen.append(dict(basis, werksoort_id=w["id"], omschrijving=w["naam"], aantal=aantal, prijs=prijs,
                                      tarief=tarief, eenheid=w.get("eenheid")))
                continue
            oms = ", ".join(_met_eenheid(aantal, w["naam"], w.get("eenheid")) for w, aantal, _ in lijst)
            if len(oms) > 180:
                raise Fout("Te veel verschillende dingen voor één regel. Schrijf het in twee keer op.")
            totaal = sum(geld.regel_bedrag(aantal, prijs) for _, aantal, prijs in lijst)
            rijen.append(dict(basis, werksoort_id=None, omschrijving=oms, aantal=1000, prijs=totaal, tarief=tarief))
        ids = self.opslag.nieuwe_dagregels(rijen)
        open_ = {x["id"]: x for x in self.opslag.dagregels(True, r["klant_id"], max_=1000)}
        uit = _dagregel_naar_buiten(open_[ids[0]])
        totaal = sum(geld.regel_bedrag(x["aantal"], x["prijs"]) for x in rijen)
        uit.update(regels=len(ids), totaal_tekst=geld.euro(totaal))
        return uit

    def _dagboek_voorstel(self, v: dict) -> dict:
        klant = self.opslag.klant(v["klant_id"])
        if not klant:
            raise Fout("Kies een klant.")
        p = self._project_van_klant(v["project_id"], klant["id"])
        rijen = self.opslag.dagregels(True, klant["id"], max_=1000, project_id=p["id"] if p else None)
        rijen = [r for r in rijen if bool(r.get("onkosten")) == v["onkosten"]]
        if v["onkosten"] and not rijen:
            raise Fout("Voor deze klant staan geen onkosten open.")
        if v["van"] and v["tot"] and v["van"] > v["tot"]:
            raise Fout("De begindatum ligt na de einddatum.")
        if v["van"] or v["tot"]:
            van = v["van"].isoformat() if v["van"] else "0000"
            tot = v["tot"].isoformat() if v["tot"] else "9999"
            rijen = [r for r in rijen if van <= r["datum"] <= tot]
            if not rijen:
                raise Fout("In die periode staat niets open in het dagboek.")
        if not rijen:
            raise Fout("Voor dit project staat niets open in het dagboek." if p
                       else "Voor deze klant staat niets open in het dagboek.")
        project = _project_tekst({"project_naam": p["naam"], "project_aannemer": p["aannemer"]}) if p else ""
        return {"klant_id": klant["id"], "project": project,
                "regels": _voorstel_regels(rijen, v["meerwerk_samen"]), "dagboek": [r["id"] for r in rijen],
                "meerwerk_samen": v["meerwerk_samen"],
                "meerwerk_regels": sum(1 for r in rijen if MEERWERK_RE.match(r["omschrijving"]) and r["prijs"] > 0),
                "van": rijen[0]["datum"], "tot": max(r.get("tot") or r["datum"] for r in rijen),
                "totaal_tekst": geld.euro(sum(geld.regel_bedrag(r["aantal"], r["prijs"]) for r in rijen)),
                "onkosten": v["onkosten"], "bonnen": sum(1 for r in rijen if r.get("bon"))}

    def _status(self) -> dict:
        inst = self._instellingen()
        return {"ingesteld": _is_ingesteld(inst),
                "mail_klaar": not mail.nog_niet_ingesteld(inst),
                "dagboek": any(not w["verborgen"] for w in self.opslag.werksoorten()),
                "vandaag": date.today().isoformat()}

    def _lees_instellingen(self) -> dict:
        inst = self._instellingen()
        return {**inst, "kor_zin_standaard": KOR_ZIN, "logo": inst.get("logo") or "",
                "stijlen": [{"id": k, "naam": v["naam"], "hoofd": "#%02X%02X%02X" % v["hoofd"],
                             "accent": "#%02X%02X%02X" % v["accent"]} for k, v in STIJLEN.items()],
                "wachtwoord_aanwezig": bool(mail.wachtwoord()),
                "mail_reden": mail.nog_niet_ingesteld(inst),
                "ingesteld": _is_ingesteld(inst)}

    def _bewaar_instellingen(self, waarden: dict) -> dict:
        waarden["iban"] = re.sub(r"\s+", "", waarden["iban"]).upper()
        if waarden["iban"] and not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", waarden["iban"]):
            raise Fout("IBAN: dit lijkt geen rekeningnummer. Voorbeeld: NL00BANK0123456789.")
        if not waarden["kor_zin"]:
            waarden["kor_zin"] = KOR_ZIN
        self.opslag.bewaar_instellingen(waarden)
        return self._lees_instellingen()

    def _lees_startnummer(self, query: str) -> dict:
        q = parse_qs(query, keep_blank_values=True) if query else {}
        jaar = None
        if q.get("jaar"):
            tekst = q["jaar"][-1]
            if not re.fullmatch(r"-?\d{1,9}", tekst):
                raise _Ongeldig("int_parsing", ("query", "jaar"))
            jaar = int(tekst)
        jaar = jaar or date.today().year
        if not 2000 <= jaar <= 2099:
            raise Fout("Dat jaar kan niet.")
        return self.opslag.volgend_nummer(jaar)

    def _testmail(self) -> dict:
        inst = self._instellingen()
        reden = mail.nog_niet_ingesteld(inst)
        if reden:
            return {"gelukt": False, "melding": f"De testmail is niet verstuurd: {reden}."}
        try:
            bericht, ontvangers = mail.maak_testmail(inst)
            mail.verstuur(self.verzender, inst, bericht, ontvangers)
        except mail.MailFout as e:
            return {"gelukt": False, "melding": f"De testmail is niet verstuurd: {e.zin}."}
        return {"gelukt": True, "melding": f"Testmail verstuurd naar {inst['mail_eigen_adres']}."}

    def _berekenen(self, b: dict) -> dict:
        inst = self._instellingen()
        kor = zonder_btw(inst["btw_regeling"])
        goed, uitkomst = _regels_lezen(b["regels"], kor, inst["standaard_tarief"], streng=False)
        return {"regels": uitkomst, "totalen": _totalen_tekst(geld.totalen(goed, kor)),
                "regeling": inst["btw_regeling"]}

    def _controleer(self, fi: dict):
        inst = self._instellingen()
        if not _is_ingesteld(inst):
            raise Fout("Vul eerst je eigen gegevens in bij Instellingen.")
        if not 2000 <= fi["datum"].year <= 2099:
            raise Fout("Die datum kan niet.")
        klant = self.opslag.klant(fi["klant_id"])
        if not klant:
            raise Fout("Kies een klant.")
        kor = zonder_btw(inst["btw_regeling"])
        if inst["btw_regeling"] == "verlegd" and not klant.get("btw_id"):
            raise Fout("Bij btw verlegd moet het btw-id van de klant op de factuur. Vul het in bij Klanten.")
        goed, _ = _regels_lezen(fi["regels"], kor, inst["standaard_tarief"], streng=True)
        if fi.get("dagboek"):
            open_ids = {r["id"] for r in self.opslag.dagregels(True, klant["id"], max_=1000)}
            if not set(fi["dagboek"]) <= open_ids:
                raise Fout("Een van de dagen uit het werkdagboek staat al op een factuur of hoort bij een andere "
                           "klant. Ga terug naar het dagboek en probeer het opnieuw.", 409)
        return inst, klant, kor, goed

    def _controle(self, fi: dict) -> dict:
        inst, klant, kor, goed = self._controleer(fi)
        verval = fi["datum"] + timedelta(days=inst["betaaltermijn"])
        nf = self.opslag.volgend_nummer(fi["datum"].year)
        return {"klant": {k: klant.get(k, "") for k in KLANTVELDEN},
                "datum": fi["datum"].isoformat(), "vervaldatum": verval.isoformat(),
                "regeling": inst["btw_regeling"],
                "regels": [{"omschrijving": r["omschrijving"],
                            "aantal_tekst": geld.aantal_tekst(r["aantal"]),
                            "prijs_tekst": geld.euro(r["prijs"]),
                            "tarief": None if kor else r["tarief"],
                            "bedrag_tekst": geld.euro(geld.regel_bedrag(r["aantal"], r["prijs"]))}
                           for r in goed],
                "totalen": _totalen_tekst(geld.totalen(goed, kor)),
                "verwacht_nummer": f"{nf['jaar']}-{nf['volgnr']:04d}",
                "dagboek_aantal": len(fi.get("dagboek") or []),
                "concept": self._concept_bewaar(fi)}

    def _maak_factuur(self, fi: dict) -> dict:
        al = self.opslag.factuur_bij_aanvraag(fi["aanvraag"]) if fi["aanvraag"] else None
        if al is not None:  # dubbel gedrukt: de dagregels staan dan al op deze factuur
            return self._na_maken(al, fi["ook_naar_klant"])
        inst, klant, kor, goed = self._controleer(fi)
        verval = fi["datum"] + timedelta(days=inst["betaaltermijn"])
        gegevens = {**self._gegevens(inst, klant, goed), "bonnen": self._bonnen_namen(fi)}
        totaal = geld.totalen(goed, kor)["totaal"]
        fid = self.opslag.maak_factuur(fi["datum"].year, fi["datum"].isoformat(), verval.isoformat(),
                                       klant["id"], gegevens, totaal, aanvraag=fi["aanvraag"],
                                       dagboek=fi.get("dagboek"))
        return self._na_maken(fid, fi["ook_naar_klant"])

    def _bonnen_namen(self, fi: dict) -> list[str]:
        """De bonnen van de dagregels op deze factuur (0.4.51), in volgorde; ze komen als bijlage achter de factuur."""
        ids = set(fi.get("dagboek") or [])
        if not ids:
            return []
        rijen = self.opslag.dagregels(True, fi["klant_id"], max_=1000)
        return [r["bon"] for r in rijen if r["id"] in ids and r.get("bon")][:20]

    @staticmethod
    def _gegevens(inst: dict, klant: dict, goed: list[dict]) -> dict:
        """Wat een nieuwe factuur van zichzelf bewaart (en wat het concept toont)."""
        return {
            "afzender": _afzender(inst),
            "klant": {k: klant.get(k, "") for k in KLANTVELDEN},
            "regeling": inst["btw_regeling"],
            "kor_zin": inst["kor_zin"] if inst["btw_regeling"] == "kor" else "",
            "verlegd_zin": (f"Btw verlegd naar {klant['naam']} (btw-id {klant.get('btw_id', '')})."
                            if inst["btw_regeling"] == "verlegd" else ""),
            "stijl": inst["stijl"],
            "logo": inst.get("logo") or "",
            "betaaltermijn": inst["betaaltermijn"],
            "regels": goed,
        }

    def _na_maken(self, fid: int, ook_naar_klant: bool) -> dict:
        f = self._haal_factuur(fid)
        if f["gemaild"]:  # dubbel verzoek: al klaar
            return {"factuur": _factuur_naar_buiten(f),
                    "mail": {"gelukt": True, "melding": "De factuur was al gemaakt en gemaild."}}
        try:
            self._zorg_voor_pdf(f)
        except Exception as e:  # noqa: BLE001 - de factuur staat er; de pdf komt bij openen opnieuw
            log.error("facturen: pdf maken mislukt (%s)", type(e).__name__)
        uitkomst = self._mail_factuur(f, ook_naar_klant)
        return {"factuur": _factuur_naar_buiten(self._haal_factuur(fid)), "mail": uitkomst}

    def _mail_opnieuw(self, factuur_id: int, mi: dict) -> dict:
        f = self._haal_factuur(factuur_id)
        uitkomst = self._mail_factuur(f, mi["ook_naar_klant"])
        if not uitkomst["gelukt"]:
            uitkomst["melding"] = uitkomst["melding"].replace(
                "De factuur is gemaakt, maar niet gemaild", "Niet gemaild")
        return {"factuur": _factuur_naar_buiten(self._haal_factuur(factuur_id)), "mail": uitkomst}

    def _creditfactuur(self, factuur_id: int, mi: dict) -> dict:
        orig = self._haal_factuur(factuur_id)
        og = orig["gegevens"]
        if og.get("credit_bij"):
            raise Fout("Dit is al een creditfactuur.", 409)
        inst = self._instellingen()
        vandaag = date.today()
        gegevens = {
            "afzender": _afzender(inst) if _is_ingesteld(inst) else og["afzender"],
            "klant": og["klant"],
            "regeling": og["regeling"],
            "kor_zin": og.get("kor_zin", ""),
            "verlegd_zin": og.get("verlegd_zin", ""),
            "stijl": og.get("stijl", STANDAARD_STIJL),
            "logo": og.get("logo", ""),
            "betaaltermijn": og.get("betaaltermijn", 14),
            "regels": [dict(r, prijs=-r["prijs"]) for r in og["regels"]],
            "credit_bij": orig["nummer"],
        }
        totaal = geld.totalen(gegevens["regels"], zonder_btw(og["regeling"]))["totaal"]
        fid = self.opslag.maak_factuur(vandaag.year, vandaag.isoformat(), vandaag.isoformat(),
                                       orig["klant_id"], gegevens, totaal, credit_van=orig["id"])
        return self._na_maken(fid, mi["ook_naar_klant"])
