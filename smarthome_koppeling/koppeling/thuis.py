"""Thuis-scherm (0.4.16, ontwerp §16): het dashboard in de eigen app, bediend via het kastje.

Twee verzoeken:
- `thuis_indeling` {"tegels": [...]}: het kastje keurt elke tegel zelf (zoals een glas-tegel op een dashboard, maar
  zonder de uitzondering "stond er al": het portaal kan hier de actie zelf starten, dus elke actie krijgt de volle
  risicobeoordeling). Wat hij aanvaardt, bewaart hij in /data/thuis.json. Vraagt het recht "bouwen".
- `tegel` {"domain", "service", "service_data"}: één tik. Alleen als precies deze aanroep op een aanvaarde tegel staat
  (tegelacties.toegestaan). Lamp, stekker en thermostaat gaan daarna door dezelfde controles als `bedien`; de rest
  (muziek, robot, sfeer, knop, hulpschakelaar) vraagt het recht bedienen, een bestaand en bereikbaar apparaat en loopt
  langs de harde lijst in ha.py. Geen wachttijd en geen nameting: een dashboard moet snel zijn.

Eigen scripts van de bewoner (0.4.18): een knop die zo'n script start is "hoog" (een script kan een slot openen), tenzij
een beheerder het script in HA heeft toegestaan (rechten.json `thuis_scripts`). Dan is het "midden". Weigert het kastje
een tegel alleen om zulke scripts, dan zegt het geweigerd-item welke (`scripts`), zodat het Rechten-scherm ze kan tonen.
Na een wijziging daar keurt het kastje de bewaarde lijst opnieuw (`herkeur`); de tik kijkt bovendien zelf of het
script nu nog toegestaan is (intrekken werkt meteen). Lezen: `thuis_stand` (verbinding.py).

Wat een gehackt portaal hiermee kan: alleen aanvaarde tegels laten doen wat ze doen. Een nieuwe lijst gaat door dezelfde
keuring, vraagt het recht bouwen, en niets boven max_risico (en nooit "hoog") komt erdoor. Een eigen script starten kan
alleen als een beheerder dat in huis toestond; zetten kan het portaal dat niet.
"""
from __future__ import annotations

import json
import time

from . import tegelacties, voorstel
from .grens import (MAX_DOELEN, SCHRIJF_SLOT, Geweigerd, Huis, Ongeldig, controleer_bedien_doelen,
                    controleer_bedien_velden, eis_recht, eis_schrijven, is_garage)
from .ha import Ha, HaFout, nooit_via_tegel
from .instellingen import Instellingen
from .opslag import Opslag
from .rechten import Rechten

MAX_TEGELS = 400
MAX_TEGEL_TEKST = 10000  # tekens JSON per tegel; een echte tegel is een paar honderd
BEDIEN_DOMEINEN = ("light", "switch", "climate")  # gaan door dezelfde controles als grens.bedien
BREED = ("area_id", "device_id", "floor_id", "label_id")


# ---------------------------------------------------------------- lamp, stekker, thermostaat (zelfde regels bij keuren en tikken)
def _bedien_doelen(sd: dict) -> tuple[list[str], dict]:
    """entity_id als tekst of lijst van 1 tot MAX_DOELEN teksten; nooit een ruimte, apparaat, verdieping of label."""
    if any(k in sd for k in BREED):
        raise Geweigerd("alleen losse apparaten (entity_id) als doel; geen ruimtes, apparaten of labels")
    e = sd.get("entity_id")
    ids = [e] if isinstance(e, str) else e
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_DOELEN or not all(isinstance(i, str) for i in ids):
        raise Geweigerd(f"geef 1 tot {MAX_DOELEN} apparaten (entity_id) als doel")
    return list(dict.fromkeys(ids)), {k: v for k, v in sd.items() if k != "entity_id"}


def _bedien_vast(inst: Instellingen, opslag: Opslag, huis: Huis, dom: str, dienst: str, sd: dict,
                 nu: bool) -> tuple[list[str], dict, dict]:
    """De vaste controles van bedien (met het uiterlijk van een lamp erbij, grens.LICHT_UITERLIJK). Bij het keuren
    (nu=False) zonder wat van het moment afhangt; de rechten controleert alleen de tik. Geeft (ids, rest, oude stand)."""
    ids, rest = _bedien_doelen(sd)
    if dienst == "toggle":
        if dom not in ("light", "switch"):
            raise Geweigerd(f"dienst niet toegestaan: {dom}.{dienst}")
        for d in ("turn_on", "turn_off"):  # toggle wordt per apparaat aan of uit: beide moeten kunnen
            controleer_bedien_velden(inst, opslag, dom, d, rest, uiterlijk=True)
    else:
        controleer_bedien_velden(inst, opslag, dom, dienst, rest, uiterlijk=True)
    return ids, rest, controleer_bedien_doelen(huis, dom, ids, rest, nu=nu)


# ---------------------------------------------------------------- keuren
class _AlleScripts:
    """Voor de proefkeuring: doet alsof elk script toegestaan is."""
    def __contains__(self, x) -> bool:
        return True


def _script_ids(k) -> list[str]:
    """De scripts die deze tegel kan starten (zelfde hulp als bij keuren en tikken: voorstel.script_doelen)."""
    uit = set()
    for d, n, data in tegelacties.acties(k) if isinstance(k, dict) else []:
        uit.update(voorstel.script_doelen(d, n, data) or [])
    return sorted(uit)


def _keur(ctx: voorstel.Context, k, n: int) -> tuple[str | None, list[str] | None]:
    """(None, None) = aanvaard; anders (reden, scripts). scripts: de eigen scripts die een beheerder zou moeten toestaan
    om deze tegel aanvaard te krijgen; None als toestaan niet genoeg is (of er geen in zitten)."""
    reden = _keur_een(ctx, k, n)
    if reden is None:
        return None, None
    nodig = [i for i in _script_ids(k) if not ctx.eigen(i) and i not in ctx.thuis_scripts]
    if not nodig:
        return reden, None
    oud = ctx.thuis_scripts
    ctx.thuis_scripts = _AlleScripts()  # proef: zonder bijwerkingen (Risico is per keuring nieuw)
    try:
        proef = _keur_een(ctx, k, n)
    finally:
        ctx.thuis_scripts = oud
    return reden, (nodig if proef is None else None)


def _keur_lijst(ctx: voorstel.Context, tegels: list) -> tuple[list, list]:
    ctx.thuis_scripts = Rechten(ctx.opslag, ctx.inst).thuis_scripts()
    aanvaard, geweigerd = [], []
    for n, k in enumerate(tegels):
        reden, scripts = _keur(ctx, k, n + 1)
        if reden is None:
            aanvaard.append(k)
        else:
            geweigerd.append({"n": n, "soort": k.get("soort") if isinstance(k, dict) else None, "wat": _wat(k),
                              "reden": reden, **({"scripts": scripts} if scripts else {})})
    return aanvaard, geweigerd


def _keur_een(ctx: voorstel.Context, k, n: int) -> str | None:
    """None = aanvaard, anders de reden waarom niet."""
    w = f"tegel {n}"
    risico = voorstel.Risico()
    ctx.al_diensten, ctx.al_ids = frozenset(), frozenset()  # geen "stond er al": elke actie de volle beoordeling
    try:
        if not isinstance(k, dict):
            raise Ongeldig(f"{w}: een tegel is een object")
        if "type" in k:
            raise Ongeldig(f"{w}: zonder het veld type (alleen de instellingen van de glas-tegel)")
        if len(json.dumps(k, ensure_ascii=False)) > MAX_TEGEL_TEKST:
            raise Ongeldig(f"{w}: te groot")
        voorstel._glas_tegel(ctx, k, risico, w)
        if tegelacties._instellingen(k) is None:
            raise Ongeldig(f"{w}: deze tegel kan de kaart niet tonen")
        # Zoals een nieuwe tegel op een dashboard: geen code of links, apparaten moeten bestaan.
        for tekst in voorstel._teksten(k):
            if "[[[" in tekst:
                risico.zet("hoog", f"{w}: programmacode in een tegel")
            if voorstel.LINK.search(tekst):
                risico.zet("hoog", f"{w}: link ({tekst[:60]})")
        for i in voorstel._kaart_entities({**k, "type": "custom:glas-tegel"}):
            if not ctx.bestaat(i):
                raise Ongeldig(f"{w}: apparaat '{i}' bestaat niet")
            d = i.split(".", 1)[0]
            if d in ("lock", "alarm_control_panel", "camera") or (d == "cover" and is_garage(ctx.huis, i)):
                risico.zet("midden", f"{w}: tegel met {voorstel.NOOIT_TEKST.get(d, 'een garagedeur')} erop")
        # Elke aanroep die de tegel kan doen: harde lijst en de volle risicobeoordeling.
        for d, n_, data in tegelacties.acties(k):
            reden = nooit_via_tegel(d, n_, data)
            if reden:
                risico.zet("hoog", f"{w}: {reden}")
                continue
            if d in BEDIEN_DOMEINEN:  # dezelfde vaste controles als bij de tik: geen tegel die altijd geweigerd wordt
                try:
                    _bedien_vast(ctx.inst, ctx.opslag, ctx.huis, d, n_, data, nu=False)
                except (Geweigerd, Ongeldig) as e:
                    raise type(e)(f"{w}: {e}") from None
            voorstel._dienst(f"{d}.{n_}", {"data": data}, ctx, risico, w)
    except (Ongeldig, Geweigerd) as e:
        return str(e)[:300]
    if risico.niveau == "hoog" or voorstel.ORDE[risico.niveau] > voorstel.ORDE[ctx.inst.max_risico]:
        extra = "" if risico.niveau == "hoog" else f" (deze add-on staat maximaal '{ctx.inst.max_risico}' toe)"
        return ("; ".join(r for r in risico.redenen if r.startswith(risico.niveau)) + extra)[:300]
    return None


def _wat(k) -> str | None:
    if not isinstance(k, dict):
        return None
    for veld in ("entity", "name", "actie", "modus", "label"):
        if isinstance(k.get(veld), str) and k[veld]:
            return k[veld][:80]
    return None


def indeling(ha: Ha, inst: Instellingen, opslag: Opslag, data: dict) -> dict:
    eis_schrijven(inst)
    tegels = data.get("tegels")
    if set(data) - {"tegels"} or not isinstance(tegels, list):
        raise Ongeldig("data is {\"tegels\": [...]}")
    if len(tegels) > MAX_TEGELS:
        raise Ongeldig(f"hooguit {MAX_TEGELS} tegels")
    eis_recht(inst, opslag, "bouwen")
    vinger = tegelacties.vingerafdruk(tegels)
    with SCHRIJF_SLOT:
        oud = opslag.thuis()
        oud_kort = {"vingerafdruk": oud.get("vingerafdruk"), "aanvaard": len(oud["aanvaard"]),
                    "geweigerd": len(oud.get("geweigerd") or [])} if oud else None
        if not tegels:
            opslag.bewaar_thuis(None)
            opslag.journaal("thuis_indeling", "thuis", oud_kort, None, True)
            uit = {"vingerafdruk": None, "aanvaard": 0, "geweigerd": []}
        else:
            aanvaard, geweigerd = _keur_lijst(voorstel.Context(ha, inst, opslag), tegels)
            # tegels: de hele lijst zoals ontvangen, zodat herkeur() na een rechtenwijziging opnieuw kan keuren.
            opslag.bewaar_thuis({"vingerafdruk": vinger, "tegels": tegels, "aanvaard": aanvaard,
                                 "geweigerd": geweigerd, "tijd": time.time()})
            opslag.journaal("thuis_indeling", "thuis", oud_kort,
                            {"vingerafdruk": vinger, "aanvaard": len(aanvaard), "geweigerd": len(geweigerd)}, True)
            uit = {"vingerafdruk": vinger, "aanvaard": len(aanvaard), "geweigerd": geweigerd}
    ha.logboek(f"Thuis-scherm bijgewerkt: {uit['aanvaard']} tegels, {len(uit['geweigerd'])} geweigerd (via het portaal)")
    return uit


def _vinger(t: dict) -> str | None:
    """Zonder bewaarde lijst (thuis.json van 0.4.16/0.4.17) kan het kastje niet opnieuw keuren: None, dan stuurt het
    portaal de lijst bij het eerstvolgende verbinden opnieuw. De al aanvaarde tegels blijven intussen werken."""
    return t.get("vingerafdruk") if isinstance(t.get("tegels"), list) else None


def stand(opslag: Opslag) -> dict:
    """Voor hallo en status: heeft het kastje dezelfde lijst als het portaal?"""
    t = opslag.thuis()
    if not t:
        return {"vingerafdruk": None, "aanvaard": 0, "geweigerd": 0}
    return {"vingerafdruk": _vinger(t), "aanvaard": len(t["aanvaard"]), "geweigerd": len(t.get("geweigerd") or [])}


def stand_vol(opslag: Opslag) -> dict:
    """Leesverzoek thuis_stand: het oordeel van nu, met de geweigerde tegels helemaal (ook `scripts`)."""
    t = opslag.thuis()
    if not t:
        return {"vingerafdruk": None, "aanvaard": 0, "geweigerd": []}
    return {"vingerafdruk": _vinger(t), "aanvaard": len(t["aanvaard"]), "geweigerd": t.get("geweigerd") or []}


def herkeur(ha: Ha, inst: Instellingen, opslag: Opslag) -> dict | None:
    """Na een wijziging op het Rechten-scherm: de bewaarde lijst opnieuw keuren met de rechten van nu. Geen recht
    bouwen en geen eis_schrijven: er komt geen nieuwe lijst, het kastje past alleen zijn eigen oordeel aan.
    None als er geen bewaarde lijst is."""
    with SCHRIJF_SLOT:
        t = opslag.thuis()
        if not t or not isinstance(t.get("tegels"), list) or not t["tegels"]:
            return None
        aanvaard, geweigerd = _keur_lijst(voorstel.Context(ha, inst, opslag), t["tegels"])
        oud_g = t.get("geweigerd") or []
        anders = aanvaard != t["aanvaard"] or geweigerd != oud_g
        if anders:
            opslag.bewaar_thuis({**t, "aanvaard": aanvaard, "geweigerd": geweigerd, "tijd": time.time()})
            opslag.journaal("thuis_herkeur", "thuis", {"aanvaard": len(t["aanvaard"]), "geweigerd": len(oud_g)},
                            {"aanvaard": len(aanvaard), "geweigerd": len(geweigerd)}, True, wie="kastje")
    if anders:
        ha.logboek(f"Thuis-scherm opnieuw gekeurd na een wijziging in Rechten: {len(aanvaard)} tegels, "
                   f"{len(geweigerd)} geweigerd")
    return {"vingerafdruk": t.get("vingerafdruk"), "aanvaard": len(aanvaard), "geweigerd": geweigerd}


def _naam(k) -> str:
    """Naam van een tegel voor het Rechten-scherm."""
    for veld in ("name", "label", "modus", "actie", "entity"):
        if isinstance(k, dict) and isinstance(k.get(veld), str) and k[veld].strip():
            return k[veld].strip()[:60]
    return "tegel"


def scripts_overzicht(opslag: Opslag, toegestaan: frozenset) -> list[dict]:
    """Voor het Rechten-scherm: elk eigen script dat een geweigerde tegel nodig heeft, en elk al toegestaan script,
    met de namen van de tegels die het (zouden) starten. [{"id", "tegels": [...], "aan"}] (naam vult chat.py in)."""
    t = opslag.thuis() or {"aanvaard": []}
    tegels = t.get("tegels") if isinstance(t.get("tegels"), list) else []
    gebruik: dict[str, list[str]] = {}
    nodig = set()
    bronnen = list(t["aanvaard"])
    for g in t.get("geweigerd") or []:
        s = g.get("scripts") if isinstance(g, dict) else None
        if isinstance(s, list):
            nodig.update(x for x in s if isinstance(x, str))
            if isinstance(g.get("n"), int) and 0 <= g["n"] < len(tegels):
                bronnen.append(tegels[g["n"]])
    for k in bronnen:
        for i in _script_ids(k):
            gebruik.setdefault(i, [])
            if _naam(k) not in gebruik[i]:
                gebruik[i].append(_naam(k))
    return [{"id": i, "tegels": gebruik.get(i, [])[:5], "aan": i in toegestaan} for i in sorted(nodig | set(toegestaan))]


# ---------------------------------------------------------------- één tik
def _apparaten(sd: dict) -> list[str]:
    """De apparaten in een aanroep: entity_id, en een speler die een knop meestuurt (media_player.*)."""
    ids = []
    e = sd.get("entity_id")
    for x in e if isinstance(e, list) else [e]:
        if isinstance(x, str):
            ids.append(x)
    for k, v in sd.items():
        if k != "entity_id" and isinstance(v, str) and v.startswith("media_player."):
            ids.append(v)
    return list(dict.fromkeys(ids))


def tegel(ha: Ha, inst: Instellingen, opslag: Opslag, data: dict) -> dict:
    eis_schrijven(inst)
    if set(data) - {"domain", "service", "service_data"}:
        raise Ongeldig("alleen domain, service en service_data")
    dom, dienst, sd = data.get("domain"), data.get("service"), data.get("service_data")
    sd = {} if sd is None else sd
    if not isinstance(dom, str) or not isinstance(dienst, str) or not isinstance(sd, dict):
        raise Ongeldig("domain en service zijn tekst, service_data een object")
    t = opslag.thuis()
    if tegelacties.toegestaan(t["aanvaard"] if t else [], dom, dienst, sd) is None:
        raise Geweigerd("dat staat niet op het Thuis-scherm van dit huis")
    reden = nooit_via_tegel(dom, dienst, sd)
    if reden:  # tweede grens (zie ha.NOOIT_TEGEL): zou bij het keuren al geweigerd zijn
        raise Geweigerd(reden)
    scripts = voorstel.script_doelen(dom, dienst, sd)
    if scripts:  # tweede grens, los van de bewaarde keuring: intrekken in Rechten werkt meteen (alleen bestanden lezen)
        gemaakt, mag = opslag.gemaakt(), Rechten(opslag, inst).thuis_scripts()
        if not all(voorstel.eigen_script(gemaakt, i) or i in mag for i in scripts):
            raise Geweigerd("dit script is niet (meer) toegestaan; een beheerder kan dat aanzetten in Home Assistant "
                            "(Jouw slimme huis → Rechten)")

    if dom in BEDIEN_DOMEINEN:
        # Lamp, stekker, thermostaat: de controles van bedien (garagedeur, verborgen, geen ruimte, niet bereikbaar,
        # helderheid, temperatuurgrenzen, nooit uit, recht bedienen/temperatuur), plus het uiterlijk van een lamp.
        # toggle: per apparaat naar de stand van nu aan of uit (zoals HA zelf een lijst omzet).
        with SCHRIJF_SLOT:
            huis = Huis(ha)
            ids, rest, oud = _bedien_vast(inst, opslag, huis, dom, dienst, sd, nu=True)
            eis_recht(inst, opslag, "temperatuur" if dom == "climate" else "bedienen")
            if dienst == "toggle":
                groepen = [("turn_off", [i for i in ids if huis.aan(i)]), ("turn_on", [i for i in ids if not huis.aan(i)])]
                groepen = [(d, g) for d, g in groepen if g]
            else:
                groepen = [(dienst, ids)]
            nieuw = {"dienst": f"{dom}.{groepen[0][0]}" if len(groepen) == 1 else f"{dom}.toggle",
                     **({} if len(groepen) == 1 else {d: g for d, g in groepen}), **rest, "tegel": f"{dom}.{dienst}"}
            try:
                ha.ws([{"type": "call_service", "domain": dom, "service": d, "service_data": rest,
                        "target": {"entity_id": g}} for d, g in groepen], streng=True)
            except HaFout:
                opslag.journaal("tegel", ",".join(ids), oud, nieuw, False)
                raise
            opslag.journaal("tegel", ",".join(ids), oud, nieuw, True)
        ha.logboek("; ".join(f"{dom}.{d} op {', '.join(g)}" for d, g in groepen) + " (via Thuis)")
        return {"ok": True}

    # Muziek, robot, sfeer, knop, hulpschakelaar.
    eis_recht(inst, opslag, "bedienen")
    ids = _apparaten(sd)
    with SCHRIJF_SLOT:
        huis = Huis(ha, registers=False)
        for i in ids:
            if i not in huis.states:
                raise Ongeldig(f"{i} bestaat niet")
            if huis.states[i].get("state") == "unavailable":
                raise Geweigerd(f"{i} is niet bereikbaar")
            if i.split(".", 1)[0] in ("cover", "light", "switch") and is_garage(huis, i):
                raise Geweigerd(f"{i} hoort bij een garagedeur of poort")
        oud = {i: {"stand": huis.states[i].get("state"),
                   **{k: huis.attr(i)[k] for k in ("volume_level", "brightness") if huis.attr(i).get(k) is not None}}
               for i in ids}
        nieuw = {"dienst": f"{dom}.{dienst}", **sd}
        try:
            ha.tegel_dienst(dom, dienst, sd)
        except HaFout:
            opslag.journaal("tegel", ",".join(ids) or f"{dom}.{dienst}", oud, nieuw, False)
            raise
        opslag.journaal("tegel", ",".join(ids) or f"{dom}.{dienst}", oud, nieuw, True)
    ha.logboek(f"{dom}.{dienst}" + (f" op {', '.join(ids)}" if ids else "") + " (via Thuis)")
    return {"ok": True}
