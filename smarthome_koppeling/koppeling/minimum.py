"""Minimumbewaker (0.4.17): het minimum van de bewoner geldt voor het hele huis, niet alleen voor de assistent.

Besluit Jamie (29-11-2026): "minimum is minimum". Zet iets anders (een automatisering, een script als Naar bed, de app
van de thermostaat of iemand aan de knop) een thermostaat onder het minimum, dan zet het kastje hem terug op het minimum
en schrijft het dat in het logboek.

Afspraken:
- Alleen als het recht "Temperatuur regelen" aan staat (daar horen de grenzen bij) en de koppeling niet op alleen lezen
  staat. Staat het recht uit, dan raakt het kastje de verwarming niet aan.
- Alleen thermostaten die verwarmen (stand heat, auto of heat_cool). Een thermostaat die uit staat of koelt blijft zo:
  uitzetten is een keuze van de bewoner, en bij koelen gaat het minimum niet over warmte.
- Pas ingrijpen als de stand bij twee rondes achter elkaar (30 s uit elkaar) te laag staat, zodat een script dat even
  iets tussendoor zet niet meteen wordt tegengewerkt.
- Hooguit 3 keer per uur per thermostaat. Zet iets hem daarna steeds weer laag, dan stopt het kastje voor dat uur en
  meldt het dat één keer in het logboek, zodat het nooit eindeloos tegen een automatisering in vecht.
- Alleen omhoog en alleen naar het minimum; het maximum bewaakt het kastje (nog) niet.
- Nooit de klimaatregeling van een auto (0.4.26, voertuig.py), ook niet met "Auto bedienen" aan: het minimum gaat over
  het huis, en voorverwarmen kost accu. Het kastje leest daarvoor het entiteitenregister, maar alleen in een ronde waarin
  iets te laag staat (de ronde draait elke 30 s). Lukt dat lezen niet, dan doet hij in die ronde niets.
"""
from __future__ import annotations

import logging
import time

from . import voertuig
from .grens import SCHRIJF_SLOT
from .ha import Ha, HaFout
from .instellingen import Instellingen
from .opslag import Opslag
from .rechten import Rechten

log = logging.getLogger("koppeling")

ELKE = 30  # seconden tussen twee rondes
MAX_PER_UUR = 3
VERWARMEN = frozenset({"heat", "auto", "heat_cool"})


def _getal(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None  # NaN telt niet


def _naam(s: dict) -> str:
    return str((s.get("attributes") or {}).get("friendly_name") or s.get("entity_id"))[:60]


def te_laag(s: dict, tmin: float) -> tuple[str, float] | None:
    """('temperature' of 'target_temp_low', huidige stand) als deze thermostaat verwarmt en onder het minimum staat."""
    if not str(s.get("entity_id", "")).startswith("climate.") or s.get("state") not in VERWARMEN:
        return None
    a = s.get("attributes") or {}
    eigen_max = _getal(a.get("max_temp"))
    if eigen_max is not None and eigen_max < tmin:
        return None  # kan zelf niet zo hoog; niets aan te doen
    for veld in ("temperature", "target_temp_low"):
        t = _getal(a.get(veld))
        if t is not None:
            return (veld, t) if t < tmin - 0.01 else None
    return None


class Bewaker:
    """Houdt per thermostaat bij wat hij in de vorige ronde zag en hoe vaak hij al ingreep."""

    def __init__(self, ha: Ha, inst: Instellingen, opslag: Opslag, klok=time.monotonic):
        self.ha, self.inst, self.opslag, self.klok = ha, inst, opslag, klok
        self.vorige: set[str] = set()           # te laag in de vorige ronde
        self.ingrepen: dict[str, list[float]] = {}  # entity_id -> tijdstippen van ingrijpen
        self.gestopt: dict[str, float] = {}     # entity_id -> tot wanneer het kastje er niet meer aankomt

    def _autos(self) -> set[str] | None:
        """De entity_id's van auto's (platform in het entiteitenregister), of None als het register niet te lezen is.
        Eén aparte ws-aanroep met alleen het register, alleen als er iets te laag staat."""
        try:
            (ents,) = self.ha.ws([{"type": "config/entity_registry/list"}], streng=True)
        except (HaFout, ValueError, TypeError) as e:
            log.warning("minimum: entiteitenregister niet te lezen, deze ronde niets: %s", e)
            return None
        if not isinstance(ents, list):
            return None
        return {e.get("entity_id") for e in ents if isinstance(e, dict) and voertuig.is_voertuig(e.get("platform"))}

    def ronde(self) -> list[dict]:
        """Eén ronde. Geeft terug wat het kastje deed (voor tests en het log)."""
        if self.inst.alleen_lezen:
            self.vorige = set()
            return []
        r = Rechten(self.opslag, self.inst).stand()
        if not r["huis"].get("temperatuur"):
            self.vorige = set()
            return []
        tmin = float(r["temp_min"])
        (states,) = self.ha.ws([{"type": "get_states"}], streng=True)
        nu = self.klok()
        laag = {}
        for s in states or []:
            x = te_laag(s, tmin)
            if x:
                laag[s["entity_id"]] = (s, *x)
        if laag:
            autos = self._autos()
            if autos is None:  # register niet te lezen: niet weten wat een auto is, dus deze ronde niets (dicht)
                self.vorige = set()
                return []
            laag = {e: v for e, v in laag.items() if e not in autos}
        gedaan = []
        for eid, (s, veld, oud) in laag.items():
            if eid not in self.vorige or self.gestopt.get(eid, 0) > nu:
                continue
            recent = [t for t in self.ingrepen.get(eid, []) if nu - t < 3600]
            if len(recent) >= MAX_PER_UUR:
                self.gestopt[eid] = recent[0] + 3600
                self.ingrepen[eid] = recent
                self.ha.logboek(f"{_naam(s)} wordt steeds weer onder het minimum van {tmin:g} °C gezet, waarschijnlijk "
                                "door een automatisering. Het kastje zet hem dit uur niet meer terug.")
                log.warning("minimum: %s blijft onder %s °C gezet worden; dit uur niet meer terugzetten", eid, tmin)
                continue
            sd = {"temperature": tmin}
            if veld == "target_temp_low":
                hoog = _getal((s.get("attributes") or {}).get("target_temp_high"))
                sd = {"target_temp_low": tmin, "target_temp_high": max(hoog or tmin + 1, tmin + 1)}
            try:
                with SCHRIJF_SLOT:
                    self.ha.ws([{"type": "call_service", "domain": "climate", "service": "set_temperature",
                                 "service_data": sd, "target": {"entity_id": eid}}], streng=True)
            except HaFout as e:
                self.opslag.journaal("minimum", eid, {veld: oud}, sd, False, wie="kastje")
                log.warning("minimum: %s terugzetten lukte niet: %s", eid, e)
                continue
            self.opslag.journaal("minimum", eid, {veld: oud}, sd, True, wie="kastje")
            self.ingrepen[eid] = recent + [nu]
            self.ha.logboek(f"{_naam(s)} stond op {oud:g} °C, onder het minimum van {tmin:g} °C. "
                            f"Het kastje zette hem op {tmin:g} °C.")
            log.info("minimum: %s van %s naar %s °C", eid, oud, tmin)
            gedaan.append({"entity_id": eid, "oud": oud, "nieuw": tmin})
        self.vorige = set(laag)
        return gedaan
