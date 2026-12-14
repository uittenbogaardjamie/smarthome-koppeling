"""Jaar- en kwartaaloverzicht (Administratie 0.4.56): omzet, kosten, winst en btw.

- Omzet volgens het factuurstelsel: telt op de factuurdatum, zonder btw. Creditfacturen tellen negatief mee.
- Kosten: afschrijvingen van de bank die je als kosten hebt ingedeeld (op de boekdatum). Het bedrag van de bank is met
  btw; de btw rekenen we terug met het tarief dat erbij staat (voorbelasting). Bij de kleineondernemersregeling (KOR)
  krijg je geen btw terug: dan telt het hele bedrag als kosten.
- Privé, belasting en naar je eigen rekening zijn geen kosten en tellen niet mee.
- Privé / loon (12-12): wat je jezelf betaalt. Geen kosten, maar we tonen het apart: winst min privé = wat er in de
  zaak blijft.
Alles in hele centen. Geen vervanging van een boekhouder: een hulp om te zien waar je staat.
"""
from __future__ import annotations

from datetime import date

from . import geld

# sleutel -> (naam, standaard btw-tarief)
KOSTEN = {
    "materiaal": ("Materiaal en inkoop", 21),
    "gereedschap": ("Gereedschap en machines", 21),
    "auto": ("Auto, brandstof en vervoer", 21),
    "telefoon": ("Telefoon en internet", 21),
    "kantoor": ("Kantoor en software", 21),
    "kleding": ("Werkkleding", 21),
    "verzekering": ("Verzekeringen", 0),
    "bankkosten": ("Bankkosten", 0),
    "overig": ("Overige kosten", 21),
}
GEEN_KOSTEN = {
    "prive": "Privé / loon (geld naar jezelf)",
    "belasting": "Belasting (btw, inkomstenbelasting)",
    "eigen": "Naar eigen rekening",
}
CATEGORIEEN = tuple(KOSTEN) + tuple(GEEN_KOSTEN)


MAANDEN = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober",
           "november", "december"]


def categorie_naam(c: str) -> str:
    return KOSTEN[c][0] if c in KOSTEN else GEEN_KOSTEN.get(c, "")


def btw_uit(bedrag_incl: int, tarief: int | None) -> int:
    """Btw die in een bedrag met btw zit: bedrag × t / (100 + t), afgerond op hele centen."""
    if not tarief:
        return 0
    return geld.afronden(bedrag_incl * tarief, 100 + tarief)


def kwartaal(iso: str) -> int:
    return (int(iso[5:7]) - 1) // 3 + 1


def _leeg() -> dict:
    return {"omzet": 0, "btw_af": 0, "kosten": 0, "btw_voor": 0}


def bereken(facturen: list[dict], bank: list[dict], kor: bool, jaar: int) -> dict:
    """facturen: zoals Opslag.facturen() (met gegevens); bank: Opslag.bank_van_jaar(jaar)."""
    kw = {q: _leeg() for q in (1, 2, 3, 4)}
    mnd = {m: _leeg() for m in range(1, 13)}
    per_cat: dict[str, int] = {}
    open_aantal = open_bedrag = laat_aantal = laat_bedrag = 0
    vandaag = date.today().isoformat()
    for f in facturen:
        if not f["datum"].startswith(str(jaar)):
            continue
        g = f["gegevens"]
        t = geld.totalen(g["regels"], g["regeling"] in ("kor", "verlegd"))
        for q in (kw[kwartaal(f["datum"])], mnd[int(f["datum"][5:7])]):
            q["omzet"] += t["subtotaal"]
            q["btw_af"] += t["btw_totaal"]
        if not f["betaald"] and f["totaal"] > 0 and not f.get("credit_nummer") and f.get("credit_van") is None:
            open_aantal += 1
            open_bedrag += f["totaal"]
            if f["vervaldatum"] < vandaag:
                laat_aantal += 1
                laat_bedrag += f["totaal"]
    niet_aantal = niet_bedrag = prive = 0
    for b in bank:
        if b["bedrag"] >= 0:
            continue
        uit = -b["bedrag"]
        c = b.get("categorie") or ""
        if not c:
            niet_aantal += 1
            niet_bedrag += uit
            continue
        if c == "prive":
            prive += uit
        if c not in KOSTEN:
            continue
        btw = 0 if kor else btw_uit(uit, b.get("tarief"))
        for q in (kw[kwartaal(b["datum"])], mnd[int(b["datum"][5:7])]):
            q["kosten"] += uit - btw
            q["btw_voor"] += btw
        per_cat[c] = per_cat.get(c, 0) + uit - btw
    jaar_tot = _leeg()
    for q in kw.values():
        for k in jaar_tot:
            jaar_tot[k] += q[k]

    def tekst(d: dict) -> dict:
        winst = d["omzet"] - d["kosten"]
        saldo = d["btw_af"] - d["btw_voor"]
        return {**d, "winst": winst, "btw_saldo": saldo,
                **{k + "_tekst": geld.euro(v) for k, v in {**d, "winst": winst, "btw_saldo": saldo}.items()}}

    return {
        "jaar": jaar,
        "kwartalen": [{"kwartaal": q, **tekst(kw[q])} for q in (1, 2, 3, 4)],
        "maanden": [{"maand": m, "naam": MAANDEN[m - 1], **tekst(mnd[m])} for m in range(1, 13)],
        "totaal": tekst(jaar_tot),
        "per_categorie": [{"categorie": c, "naam": KOSTEN[c][0], "bedrag": v, "bedrag_tekst": geld.euro(v)}
                          for c, v in sorted(per_cat.items(), key=lambda x: -x[1])],
        "prive": {"bedrag": prive, "bedrag_tekst": geld.euro(prive),
                  "in_zaak": jaar_tot["omzet"] - jaar_tot["kosten"] - prive,
                  "in_zaak_tekst": geld.euro(jaar_tot["omzet"] - jaar_tot["kosten"] - prive)},
        "niet_ingedeeld": {"aantal": niet_aantal, "bedrag_tekst": geld.euro(niet_bedrag)},
        "open": {"aantal": open_aantal, "bedrag_tekst": geld.euro(open_bedrag),
                 "te_laat": laat_aantal, "te_laat_tekst": geld.euro(laat_bedrag)},
        "kor": kor,
    }


def _cel(v) -> str:
    v = str(v)
    if v[:1] in ("=", "+", "-", "@") and not v.lstrip("-").replace(",", "").replace(".", "").isdigit():
        v = "'" + v  # geen formules in Excel
    return '"' + v.replace('"', '""') + '"'


def _bedrag(c: int) -> str:
    return geld.bedrag_kaal(c) if c >= 0 else "-" + geld.bedrag_kaal(-c)


def export_csv(o: dict, facturen: list[dict], bank: list[dict], kor: bool, kw: int | None = None) -> str:
    """Eén CSV (puntkomma, Excel) met het overzicht, alle facturen en alle banktransacties van het jaar.
    kw (14-12): alleen de facturen en de bank van dat kwartaal (het overzicht bovenaan blijft het hele jaar)."""
    j = o["jaar"]
    if kw:
        facturen = [f for f in facturen if f["datum"].startswith(str(j)) and kwartaal(f["datum"]) == kw]
        bank = [b for b in bank if kwartaal(b["datum"]) == kw]
    r = [["Overzicht " + str(j)], ["", "Omzet (zonder btw)", "Kosten (zonder btw)", "Winst", "Btw op facturen",
                                   "Btw terug (voorbelasting)", "Btw te betalen"]]
    for q in o["kwartalen"] + [dict(o["totaal"], kwartaal="Jaar")]:
        r.append([f"K{q['kwartaal']}" if q["kwartaal"] != "Jaar" else "Jaar", _bedrag(q["omzet"]),
                  _bedrag(q["kosten"]), _bedrag(q["winst"]), _bedrag(q["btw_af"]), _bedrag(q["btw_voor"]),
                  _bedrag(q["btw_saldo"])])
    if "prive" in o:
        r += [[], ["Privé / loon (geen kosten)", _bedrag(o["prive"]["bedrag"])],
              ["Winst min privé (blijft in de zaak)", _bedrag(o["prive"]["in_zaak"])]]
    r += [[], ["Kosten per soort"]] + [[c["naam"], _bedrag(c["bedrag"])] for c in o["per_categorie"]]
    r += [[], ["Facturen"], ["Nummer", "Datum", "Klant", "Zonder btw", "Btw", "Totaal", "Betaald"]]
    for f in sorted(facturen, key=lambda x: (x["datum"], x["nummer"])):
        if not f["datum"].startswith(str(j)):
            continue
        g = f["gegevens"]
        t = geld.totalen(g["regels"], g["regeling"] in ("kor", "verlegd"))
        r.append([f["nummer"], f["datum"], (g.get("klant") or {}).get("naam", ""), _bedrag(t["subtotaal"]),
                  _bedrag(t["btw_totaal"]), _bedrag(t["totaal"]), "ja" if f["betaald"] else "nee"])
    r += [[], ["Bank"], ["Datum", "Bedrag", "Naam", "Tegenrekening", "Omschrijving", "Soort", "Btw-tarief",
                         "Btw erin", "Factuur"]]
    for b in bank:
        c = b.get("categorie") or ""
        btw = btw_uit(-b["bedrag"], b.get("tarief")) if (b["bedrag"] < 0 and c in KOSTEN and not kor) else 0
        r.append([b["datum"], _bedrag(b["bedrag"]), b["naam"], b["tegenrekening"], b["omschrijving"],
                  categorie_naam(c) if b["bedrag"] < 0 else ("factuur" if b.get("factuur_id") else ""),
                  "" if b.get("tarief") is None or b["bedrag"] >= 0 else f"{b['tarief']}%",
                  _bedrag(btw) if btw else "", b.get("factuur_nummer") or ""])
    return "﻿" + "\r\n".join(";".join(_cel(v) for v in rij) for rij in r) + "\r\n"
