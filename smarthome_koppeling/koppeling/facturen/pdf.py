"""Pdf-factuur (A4) in zuiver Python, zonder extra pakketten.

Zelfde factuur als de proef (facturen/app/pdf.py, die fpdf2 gebruikt), maar hier
schrijven we de pdf zelf: in de add-on mogen geen pip-pakketten bij.

Lettertype: Helvetica en Helvetica-Bold, twee van de 14 standaardletters die elke
pdf-lezer zelf heeft. Er gaat dus geen lettertypebestand mee. De tekst staat in
Windows-1252 (WinAnsiEncoding); daarin zitten €, ë, é, ü enzovoort. Tekens die daar
niet in zitten worden zo goed mogelijk vervangen (ł -> l) of anders een vraagteken.
Voor het uitlijnen en afbreken rekenen we met de standaardbreedtes (_helvetica.py).

Dezelfde invoer geeft altijd byte voor byte dezelfde pdf: geen klok, geen willekeurig
id; /CreationDate komt uit de factuurgegevens. Er wordt niets gelezen of geschreven,
maak_pdf geeft alleen bytes terug.

Maten in millimeters, net als in de proef; pas bij het schrijven omgerekend naar punten.
"""
from __future__ import annotations

import unicodedata
import zlib
from datetime import date, datetime

from . import _helvetica
from . import geld

MAANDEN = ("januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus",
           "september", "oktober", "november", "december")
_VERVANG = {"ł": "l", "Ł": "L", "\xf8": "o", "\xd8": "O", "đ": "d", "Đ": "D",
            "ı": "i", "−": "-", "\xa0": " ", " ": " ", "\t": " ", "\r": " "}

# Pagina en marges (mm), gelijk aan de proef
_K = 72 / 25.4            # punten per mm
_HOOGTE = 297.0           # A4 staand
_BREEDTE_PT = "595.28"
_HOOGTE_PT = "841.89"
_LINKS, _BOVEN = 20.0, 18.0
_BREUK = _HOOGTE - 24.0   # onder deze lijn begint een nieuwe pagina
_CMARGE = 1.0             # binnenruimte van een cel links/rechts (zoals fpdf2)

_ZWART = (25, 25, 25)
_GRIJS = (105, 105, 105)
_VOET_GRIJS = (110, 110, 110)
_LIJN = (200, 200, 200)
_VOET_LIJN = (210, 210, 210)

# Tabel
_REGELHOOGTE = 5.6
_PAD_V, _PAD_H = 1.6, 1.2


def schoon(tekst: str) -> str:
    """Maakt tekst geschikt voor Windows-1252 zonder iets kapot te laten gaan.

    Een regelovergang (\\n) blijft staan; die breekt de regel waar tekst mag afbreken.
    """
    uit = []
    for ch in str(tekst):
        ch = _VERVANG.get(ch, ch)
        if ch == "\n":
            uit.append(ch)
            continue
        if ord(ch) < 32 or ord(ch) == 127:
            uit.append(" ")
            continue
        try:
            ch.encode("cp1252")
            uit.append(ch)
            continue
        except UnicodeEncodeError:
            pass
        kaal = "".join(c for c in unicodedata.normalize("NFKD", ch)
                       if not unicodedata.combining(c))
        try:
            kaal.encode("cp1252")
            uit.append(kaal if kaal and all(32 <= ord(c) != 127 for c in kaal) else "?")
        except UnicodeEncodeError:
            uit.append("?")
    return "".join(uit)


def datum_tekst(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {MAANDEN[d.month - 1]} {d.year}"


def pdf_bestandsnaam(nummer: str) -> str:
    return f"{nummer}.pdf"


def betaalzin(f: dict) -> str:
    g = f["gegevens"]
    afz = g["afzender"]
    kor = g["regeling"] == "kor"
    totaal = geld.totalen(g["regels"], kor)["totaal"]
    if g.get("credit_bij"):
        return (f"Het bedrag van {geld.euro(-totaal)} wordt met u verrekend of aan u "
                f"terugbetaald.")
    dagen = g.get("betaaltermijn", 14)
    termijn = f"binnen {dagen} dagen" if dagen else "direct"
    tnv = f" t.n.v. {afz['tnv']}" if afz.get("tnv") else ""
    return (f"Graag {termijn} overmaken op IBAN {afz.get('iban', '')}{tnv} onder vermelding "
            f"van factuurnummer {f['nummer']}.")


# ---------------------------------------------------------------- tekst meten en afbreken

def _bytes(tekst: str) -> bytes:
    """Schone tekst naar WinAnsi-bytes (schoon() is al gedaan; dit faalt dus nooit)."""
    return tekst.replace("\n", " ").encode("cp1252", errors="replace")


def breedte(tekst: str, vet: bool, grootte: float) -> float:
    """Breedte in mm van (schone) tekst in Helvetica of Helvetica-Bold op `grootte` punt."""
    maten = _helvetica.HELVETICA_BOLD if vet else _helvetica.HELVETICA
    return sum(maten[b] for b in _bytes(tekst)) * grootte / 1000 / _K


def _breek(tekst: str, max_mm: float, vet: bool, grootte: float) -> list[str]:
    """Breekt tekst af op woorden binnen max_mm; een te lang woord wordt hard afgebroken."""
    regels: list[str] = []
    for alinea in tekst.split("\n"):
        regel = ""
        for woord in alinea.split(" "):
            kandidaat = f"{regel} {woord}" if regel else woord
            if breedte(kandidaat, vet, grootte) <= max_mm:
                regel = kandidaat
                continue
            if regel:
                regels.append(regel)
                regel = ""
            # woord past niet op een lege regel: in stukken hakken
            while breedte(woord, vet, grootte) > max_mm and len(woord) > 1:
                n = 1
                while n < len(woord) and breedte(woord[:n + 1], vet, grootte) <= max_mm:
                    n += 1
                regels.append(woord[:n])
                woord = woord[n:]
            regel = woord
        regels.append(regel)
    return regels


def _ontsnap(b: bytes) -> bytes:
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _kleur(rgb) -> str:
    return " ".join(f"{c / 255:.4f}" for c in rgb)


# ---------------------------------------------------------------- pagina's opbouwen

class _Doc:
    """Houdt de pagina's bij als lijsten met pdf-opdrachten, plus de huidige hoogte y (mm)."""

    def __init__(self):
        self.paginas: list[list[bytes]] = []
        self.y = _BOVEN
        self.op: int | None = None   # schrijf op deze pagina (index) i.p.v. de laatste

    def nieuwe_pagina(self):
        self.paginas.append([])
        self.y = _BOVEN

    def past(self, h: float) -> bool:
        return self.y + h <= _BREUK + 1e-9

    def tekst(self, x: float, basis: float, tekst: str, vet: bool, grootte: float, kleur):
        b = _ontsnap(_bytes(tekst))
        self.paginas[-1 if self.op is None else self.op].append(
            f"BT /{'F2' if vet else 'F1'} {grootte:.2f} Tf {_kleur(kleur)} rg "
            f"{x * _K:.2f} {(_HOOGTE - basis) * _K:.2f} Td (".encode("ascii") + b + b") Tj ET")

    def cel(self, x: float, w: float, h: float, tekst: str, vet: bool, grootte: float, kleur,
            uitlijn: str = "L", marge: float = _CMARGE, y: float | None = None):
        """Eén regel tekst in een vak (zoals fpdf2 cell): verticaal in het midden."""
        if not tekst:
            return
        y = self.y if y is None else y
        basis = y + h / 2 + 0.3 * grootte / _K
        if uitlijn == "R":
            x = x + w - marge - breedte(tekst, vet, grootte)
        elif uitlijn == "C":
            x = x + (w - breedte(tekst, vet, grootte)) / 2
        else:
            x = x + marge
        self.tekst(x, basis, tekst, vet, grootte, kleur)

    def lijn(self, x1: float, y1: float, x2: float, y2: float, kleur):
        self.paginas[-1 if self.op is None else self.op].append(
            f"{_kleur(kleur)} RG {x1 * _K:.2f} {(_HOOGTE - y1) * _K:.2f} m "
            f"{x2 * _K:.2f} {(_HOOGTE - y2) * _K:.2f} l S".encode("ascii"))

    def alinea(self, x: float, w: float, h: float, tekst: str, vet: bool, grootte: float, kleur):
        """Afgebroken tekst (zoals fpdf2 multi_cell); elke regel h hoog, verder op een nieuwe
        pagina als hij niet meer past."""
        for regel in _breek(tekst, w - 2 * _CMARGE, vet, grootte):
            if not self.past(h):
                self.nieuwe_pagina()
            self.cel(x, w, h, regel, vet, grootte, kleur)
            self.y += h


def _voet(doc: _Doc, voet: str):
    """Voet op elke pagina; pas aan het eind, dan is het aantal pagina's bekend."""
    totaal = len(doc.paginas)
    y = _HOOGTE - 17
    for i in range(totaal):
        doc.op = i
        doc.lijn(20, y - 2, 190, y - 2, _VOET_LIJN)
        doc.cel(_LINKS, 170, 4, voet, False, 8, _VOET_GRIJS, "C", y=y)
        doc.cel(_LINKS, 170, 4, f"Pagina {i + 1} van {totaal}", False, 8, _VOET_GRIJS, "C", y=y + 4)
    doc.op = None


def maak_pdf(f: dict) -> bytes:
    """f: de bewaarde factuur (rij uit de database, met 'gegevens')."""
    g = f["gegevens"]
    afz = g["afzender"]
    klant = g["klant"]
    kor = g["regeling"] == "kor"
    t = geld.totalen(g["regels"], kor)
    credit = bool(g.get("credit_bij"))

    voet = " \xb7 ".join(x for x in (
        f"KvK {afz['kvk']}" if afz.get("kvk") else "",
        f"Btw-id {afz['btw_id']}" if afz.get("btw_id") else "",
        f"IBAN {afz['iban']}" if afz.get("iban") else "",
    ) if x)

    doc = _Doc()
    doc.nieuwe_pagina()

    # Afzender links boven
    doc.alinea(_LINKS, 105, 7, schoon(afz.get("bedrijfsnaam", "")), True, 15, _ZWART)
    for regel in (afz.get("adres", ""),
                  f"{afz.get('postcode', '')}  {afz.get('plaats', '')}".strip(),
                  afz.get("telefoon", ""), afz.get("email", "")):
        if regel:
            doc.cel(_LINKS, 105, 4.8, schoon(regel), False, 9.5, _GRIJS)
            doc.y += 4.8
    y_na_afzender = doc.y

    # Titel rechts boven (altijd op pagina 1)
    doc.op = 0
    doc.cel(110, 80, 10, "Creditfactuur" if credit else "Factuur", True, 22, _ZWART, "R", y=_BOVEN)
    doc.op = None

    # Klant links, gegevens rechts
    y = max(y_na_afzender + 12, 58.0)
    doc.y = y
    doc.cel(_LINKS, 90, 5, "AAN", False, 8.5, _GRIJS)
    doc.y += 5
    doc.alinea(_LINKS, 90, 5.5, schoon(klant.get("naam", "")), True, 11, _ZWART)
    for regel in (klant.get("adres", ""),
                  f"{klant.get('postcode', '')}  {klant.get('plaats', '')}".strip()):
        if regel:
            doc.cel(_LINKS, 90, 5.2, schoon(regel), False, 10.5, _ZWART)
            doc.y += 5.2
    y_na_klant = doc.y
    pagina_klant = len(doc.paginas)

    meta = [("Factuurnummer", f["nummer"]), ("Factuurdatum", datum_tekst(f["datum"]))]
    if not credit:
        meta.append(("Vervaldatum", datum_tekst(f["vervaldatum"])))
    ym = y + 5
    doc.op = 0
    for label, waarde in meta:
        doc.cel(115, 32, 5.5, label, False, 9.5, _GRIJS, y=ym)
        doc.cel(147, 43, 5.5, schoon(waarde), True, 10, _ZWART, "R", y=ym)
        ym += 5.5
    doc.op = None
    doc.y = (y_na_klant if pagina_klant > 1 else max(y_na_klant, ym)) + 10

    if credit:
        doc.alinea(_LINKS, 170, 6, schoon(f"Creditfactuur bij factuur {g['credit_bij']}"),
                   False, 10.5, _ZWART)
        doc.y += 3

    # Tabel met regels
    if kor:
        breedtes = (94, 20, 26, 30)
        kop = ("Omschrijving", "Aantal", "Prijs", "Bedrag")
    else:
        breedtes = (80, 18, 26, 16, 30)
        kop = ("Omschrijving", "Aantal", "Prijs", "Btw", "Bedrag")
    uitlijn = ("L",) + ("R",) * (len(kop) - 1)
    xs = [_LINKS]
    for b in breedtes[:-1]:
        xs.append(xs[-1] + b)
    kophoogte = _REGELHOOGTE + 2 * _PAD_V

    def tabelrij(cellen: list[list[str]], vet: bool, n: int):
        """Tekent n regels hoog; elke cel verticaal in het midden, zoals in de proef."""
        for x, w, regels, al in zip(xs, breedtes, cellen, uitlijn):
            dy = (n - len(regels)) * _REGELHOOGTE / 2
            for i, regel in enumerate(regels):
                doc.cel(x, w, _REGELHOOGTE, regel, vet, 10, _ZWART, al, marge=_PAD_H,
                        y=doc.y + _PAD_V + dy + i * _REGELHOOGTE)
        doc.y += n * _REGELHOOGTE + 2 * _PAD_V

    def tabelkop():
        tabelrij([[k] for k in kop], True, 1)
        doc.lijn(_LINKS, doc.y, _LINKS + sum(breedtes), doc.y, _LIJN)
        return doc.y

    rijen = []
    for r in g["regels"]:
        teksten = [schoon(r["omschrijving"]), geld.aantal_tekst(r["aantal"]),
                   schoon(geld.euro(r["prijs"]))]
        if not kor:
            teksten.append(f"{r['tarief']}%")
        teksten.append(schoon(geld.euro(geld.regel_bedrag(r["aantal"], r["prijs"]))))
        rijen.append([_breek(s, w - 2 * _PAD_H, False, 10) for s, w in zip(teksten, breedtes)])

    eerste_rij = max(len(c) for c in rijen[0]) if rijen else 1
    if not doc.past(kophoogte + eerste_rij * _REGELHOOGTE + 2 * _PAD_V):
        doc.nieuwe_pagina()
    bovenkant = tabelkop()
    for cellen in rijen:
        n = max(len(c) for c in cellen)
        begin = 0
        while begin < n:
            ruimte = int((_BREUK - doc.y - 2 * _PAD_V) / _REGELHOOGTE + 1e-9)
            rest = n - begin
            if rest <= ruimte:
                tabelrij([c[begin:] for c in cellen], False, rest)
                break
            if doc.y > bovenkant + 1e-9 or ruimte < 1:
                # past niet meer: nieuwe pagina met de kop opnieuw
                doc.nieuwe_pagina()
                bovenkant = tabelkop()
                continue
            # rij langer dan een hele pagina: in stukken over meerdere pagina's
            tabelrij([c[begin:begin + ruimte] for c in cellen], False, ruimte)
            begin += ruimte
            doc.nieuwe_pagina()
            bovenkant = tabelkop()

    # Totalen + betaalzin (+ zin over de kleineondernemersregeling) blijven bij elkaar
    doc.y += 3
    zin = schoon(betaalzin(f))
    kor_zin = schoon(g.get("kor_zin") or "") if kor else ""
    hoog = 2 + (7 if kor else 6 + 6 * len(t["btw"]) + 2 + 7)
    hoog += 8 + len(_breek(zin, 170 - 2 * _CMARGE, False, 10.5)) * 5.6
    if kor_zin:
        hoog += 3 + len(_breek(kor_zin, 170 - 2 * _CMARGE, False, 9.5)) * 5
    if not doc.past(hoog):
        doc.nieuwe_pagina()
    doc.lijn(110, doc.y, 190, doc.y, _LIJN)
    doc.y += 2

    def totaalregel(label, bedrag, vet=False, groot=False):
        h, grootte = (7, 12) if groot else (6, 10)
        doc.cel(100, 60, h, schoon(label), vet, grootte, _ZWART, "R")
        doc.cel(160, 30, h, schoon(geld.euro(bedrag)), vet, grootte, _ZWART, "R")
        doc.y += h

    if kor:
        totaalregel("Totaal", t["totaal"], vet=True, groot=True)
    else:
        totaalregel("Subtotaal", t["subtotaal"])
        for b in t["btw"]:
            totaalregel(f"Btw {b['tarief']}% over {geld.euro(b['grondslag'])}", b["btw"])
        doc.lijn(130, doc.y + 1, 190, doc.y + 1, _LIJN)
        doc.y += 2
        totaalregel("Totaal", t["totaal"], vet=True, groot=True)

    doc.y += 8
    doc.alinea(_LINKS, 170, 5.6, zin, False, 10.5, _ZWART)
    if kor_zin:
        doc.y += 3
        doc.alinea(_LINKS, 170, 5, kor_zin, False, 9.5, _GRIJS)

    _voet(doc, schoon(voet))

    titel = schoon(("Creditfactuur " if credit else "Factuur ") + f["nummer"])
    return _schrijf(doc.paginas, titel, schoon(afz.get("bedrijfsnaam", "")),
                    f.get("gemaakt") or g.get("gemaakt") or f.get("datum"))


# ---------------------------------------------------------------- pdf-bestand

def _info_tekst(tekst: str) -> bytes:
    """Tekst voor /Info: gewone ASCII als dat kan, anders UTF-16 (werkt in elke lezer)."""
    if all(32 <= ord(c) < 127 for c in tekst):
        return b"(" + _ontsnap(tekst.encode("ascii")) + b")"
    return b"<FEFF" + tekst.encode("utf-16-be").hex().upper().encode("ascii") + b">"


def _pdf_datum(waarde) -> bytes | None:
    try:
        d = datetime.fromisoformat(str(waarde))
    except (TypeError, ValueError):
        return None
    return d.strftime("(D:%Y%m%d%H%M%S)").encode("ascii")


def _schrijf(paginas: list[list[bytes]], titel: str, auteur: str, gemaakt) -> bytes:
    objecten: list[bytes] = []   # objectnummer = index + 1

    def nieuw(inhoud: bytes) -> int:
        objecten.append(inhoud)
        return len(objecten)

    nieuw(b"<< /Type /Catalog /Pages 2 0 R >>")                       # 1
    nieuw(b"")                                                        # 2: /Pages, zo meteen
    info = b"<< /Title " + _info_tekst(titel)
    if auteur:
        info += b" /Author " + _info_tekst(auteur)
    info += b" /Creator (Facturen)"
    datum = _pdf_datum(gemaakt)
    if datum:
        info += b" /CreationDate " + datum
    nieuw(info + b" >>")                                              # 3
    nieuw(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
          b"/Encoding /WinAnsiEncoding >>")                           # 4: F1
    nieuw(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
          b"/Encoding /WinAnsiEncoding >>")                           # 5: F2

    kinderen = []
    for ops in paginas:
        inhoud = zlib.compress(b"0.57 w 2 J\n" + b"\n".join(ops) + b"\n", 9)
        stroom = nieuw(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(inhoud)
                       + inhoud + b"\nendstream")
        kinderen.append(nieuw(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] "
            % (_BREEDTE_PT.encode(), _HOOGTE_PT.encode())
            + b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> /ProcSet [/PDF /Text] >> "
            + b"/Contents %d 0 R >>" % stroom))
    objecten[1] = (b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kinderen)
                   + b"] /Count %d >>" % len(kinderen))

    uit = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    plekken = []
    for nr, inhoud in enumerate(objecten, start=1):
        plekken.append(len(uit))
        uit += b"%d 0 obj\n" % nr + inhoud + b"\nendobj\n"
    xref = len(uit)
    uit += b"xref\n0 %d\n" % (len(objecten) + 1)
    uit += b"0000000000 65535 f \n"
    for p in plekken:
        uit += b"%010d 00000 n \n" % p
    uit += (b"trailer\n<< /Size %d /Root 1 0 R /Info 3 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objecten) + 1, xref))
    return bytes(uit)
