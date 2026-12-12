"""Rekenen met geld, altijd in hele centen (int), nooit met floats.

Afspraken (staan ook in de README):
- Bedragen lezen: "12,50", "12.50", "1.250,00", "1250", "€ 12,50" en "-5" kunnen allemaal.
  Een punt met precies drie cijfers erachter ("1.250") is een duizendtal: 1250.
  Hooguit 2 cijfers achter de komma bij geld, hooguit 3 bij een aantal.
- Aantal wordt bewaard in duizendsten (2,5 uur = 2500).
- Regelbedrag = aantal x prijs, afgerond op hele centen.
- Btw per tarief = tarief x (som van de regelbedragen met dat tarief), afgerond op hele centen.
- Afronden: een halve cent gaat naar boven (van nul af). Bij min-bedragen gaat hij dus
  naar beneden, zodat een creditfactuur precies het spiegelbeeld van de factuur is.
"""
from __future__ import annotations

import re

BTW_TARIEVEN = (21, 9, 0)
MAX_PRIJS = 100_000_000  # € 1.000.000,00 in centen
MAX_AANTAL = 100_000_000  # 100.000 stuks, in duizendsten


class GeldFout(ValueError):
    """Een bedrag of aantal dat we niet kunnen lezen. De tekst is een Nederlandse zin."""


def _lees_getal(tekst, decimalen: int, wat: str) -> int:
    if tekst is None or isinstance(tekst, bool):
        raise GeldFout(f"Vul {wat} in.")
    s = str(tekst)
    if len(s) > 30:
        raise GeldFout(f"{wat.capitalize()} is te lang.")
    s = s.replace("€", "").replace(" ", "").replace(" ", "").strip()
    negatief = False
    if s.startswith("-"):
        negatief, s = True, s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if not s:
        raise GeldFout(f"Vul {wat} in.")
    if not re.fullmatch(r"[0-9.,]+", s):
        raise GeldFout(f"{wat.capitalize()} is geen getal. Gebruik alleen cijfers en een komma.")

    def groepen_kloppen(groepen):
        return (1 <= len(groepen[0]) <= 3 and groepen[0].isdigit()
                and all(len(g) == 3 and g.isdigit() for g in groepen[1:]))

    fout = GeldFout(f"{wat.capitalize()} snappen we niet. Schrijf het zo: 1250,50")
    komma, punt = s.count(","), s.count(".")
    if komma and punt:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        scheiding = "." if dec == "," else ","
        if s.count(dec) > 1:
            raise fout
        heel, frac = s.split(dec)
        groepen = heel.split(scheiding)
        if not groepen_kloppen(groepen):
            raise fout
        heel = "".join(groepen)
    elif komma:
        if komma > 1:
            raise fout
        heel, frac = s.split(",")
    elif punt:
        delen = s.split(".")
        duizendtal = punt > 1 or (len(delen[1]) == 3 and delen[0] not in ("", "0"))
        if duizendtal:
            if not groepen_kloppen(delen):
                raise fout
            heel, frac = "".join(delen), ""
        else:
            heel, frac = delen
    else:
        heel, frac = s, ""
    if not heel and not frac:
        raise fout
    if len(frac) > decimalen:
        raise GeldFout(f"{wat.capitalize()}: hooguit {decimalen} cijfers achter de komma.")
    waarde = int(heel or "0") * 10 ** decimalen + int(frac.ljust(decimalen, "0") or "0")
    return -waarde if negatief else waarde


def lees_bedrag(tekst) -> int:
    """Tekst naar hele centen. Gooit GeldFout met een Nederlandse zin."""
    c = _lees_getal(tekst, 2, "de prijs")
    if abs(c) > MAX_PRIJS:
        raise GeldFout("De prijs is te hoog (hooguit € 1.000.000,00).")
    return c


def lees_aantal(tekst) -> int:
    """Tekst naar duizendsten (2,5 -> 2500)."""
    a = _lees_getal(tekst, 3, "het aantal")
    if a == 0:
        raise GeldFout("Het aantal mag niet 0 zijn.")
    if abs(a) > MAX_AANTAL:
        raise GeldFout("Het aantal is te groot (hooguit 100.000).")
    return a


def afronden(teller: int, noemer: int) -> int:
    """teller / noemer afgerond op een heel getal; een half gaat van nul af."""
    if noemer <= 0:
        raise ValueError("noemer moet positief zijn")
    q, r = divmod(abs(teller), noemer)
    if 2 * r >= noemer:
        q += 1
    return -q if teller < 0 else q


def regel_bedrag(aantal_milli: int, prijs_centen: int) -> int:
    return afronden(aantal_milli * prijs_centen, 1000)


def totalen(regels, kor: bool) -> dict:
    """regels: lijst met dicts {aantal, prijs, tarief, incl?}. Geeft subtotaal (zonder btw), btw per tarief en totaal.
    incl (12-12, voor particulieren): de prijs is met btw; de btw rekenen we er per tarief uit (200 met 21% = 165,29
    + 34,71), zodat het totaal precies het bedrag is dat de klant kende."""
    per_tarief: dict[int, int] = {}
    per_tarief_incl: dict[int, int] = {}
    subtotaal = 0
    for r in regels:
        b = regel_bedrag(r["aantal"], r["prijs"])
        if kor:
            subtotaal += b
        elif r.get("incl"):
            per_tarief_incl[r["tarief"]] = per_tarief_incl.get(r["tarief"], 0) + b
        else:
            subtotaal += b
            per_tarief[r["tarief"]] = per_tarief.get(r["tarief"], 0) + b
    btw = []
    for tarief in sorted(set(per_tarief) | set(per_tarief_incl), reverse=True):
        incl = per_tarief_incl.get(tarief, 0)
        btw_incl = afronden(incl * tarief, 100 + tarief)
        grondslag = per_tarief.get(tarief, 0) + incl - btw_incl
        subtotaal += incl - btw_incl
        btw.append({"tarief": tarief, "grondslag": grondslag,
                    "btw": afronden(per_tarief.get(tarief, 0) * tarief, 100) + btw_incl})
    btw_totaal = sum(b["btw"] for b in btw)
    return {"subtotaal": subtotaal, "btw": btw, "btw_totaal": btw_totaal,
            "totaal": subtotaal + btw_totaal}


def _groepeer(getal: int) -> str:
    s = str(getal)
    delen = []
    while len(s) > 3:
        delen.insert(0, s[-3:])
        s = s[:-3]
    delen.insert(0, s)
    return ".".join(delen)


def euro(centen: int) -> str:
    """1234567 -> '€ 12.345,67'; -1250 -> '€ -12,50'."""
    teken = "-" if centen < 0 else ""
    e, c = divmod(abs(centen), 100)
    return f"€ {teken}{_groepeer(e)},{c:02d}"


def bedrag_kaal(centen: int) -> str:
    """Zonder €-teken: '12.345,67' (voor invulvelden)."""
    return euro(centen)[2:]


def aantal_tekst(milli: int) -> str:
    """2500 -> '2,5'; 1000 -> '1'; 1250000 -> '1.250'."""
    teken = "-" if milli < 0 else ""
    heel, frac = divmod(abs(milli), 1000)
    f = f"{frac:03d}".rstrip("0")
    return f"{teken}{_groepeer(heel)}" + (f",{f}" if f else "")
