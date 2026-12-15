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

import base64
import math
from xml.sax.saxutils import escape as _xml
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
_WIT = (255, 255, 255)
_STREEP = (244, 245, 247)   # elke tweede tabelregel
LOGO_MAX_BYTES = 120_000

# Stijlen (Instellingen -> Stijl): hoofdkleur (kop van de tabel, totaal, titel) en accent (lijnen, kopjes).
STIJLEN = {
    "blauw": {"naam": "Blauw en koper", "hoofd": (30, 58, 95), "accent": (196, 118, 52)},
    "luxe": {"naam": "Zwart en goud", "hoofd": (28, 28, 28), "accent": (184, 151, 90)},
    "groen": {"naam": "Groen en goud", "hoofd": (38, 77, 66), "accent": (184, 151, 90)},
    "bordeaux": {"naam": "Bordeaux", "hoofd": (107, 31, 42), "accent": (184, 151, 90)},
    "grijs": {"naam": "Antraciet en hout", "hoofd": (52, 58, 66), "accent": (176, 122, 71)},
    "petrol": {"naam": "Blauw en petrol", "hoofd": (29, 78, 137), "accent": (15, 150, 150)},
    "rood": {"naam": "Zwart en rood", "hoofd": (22, 22, 22), "accent": (220, 59, 46)},
}
STANDAARD_STIJL = "blauw"


def stijl(naam) -> dict:
    return STIJLEN.get(naam if isinstance(naam, str) else "", STIJLEN[STANDAARD_STIJL])


def _meng(rgb, deel: float):
    """deel van de kleur, de rest wit (lichte tint voor vlakken)."""
    return tuple(round(255 - (255 - c) * deel) for c in rgb)


def jpeg_maten(data: bytes) -> tuple[int, int, int] | None:
    """(breedte, hoogte, kleurkanalen) van een gewone jpeg (1 of 3 kanalen), anders None."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        soort = data[i + 1]
        if soort in (0xD8, 0x01) or 0xD0 <= soort <= 0xD7:
            i += 2
            continue
        lengte = int.from_bytes(data[i + 2:i + 4], "big")
        if lengte < 2:
            return None
        if soort in (0xC0, 0xC1, 0xC2):  # baseline / progressive
            if i + 10 > len(data):
                return None
            h = int.from_bytes(data[i + 5:i + 7], "big")
            w = int.from_bytes(data[i + 7:i + 9], "big")
            n = data[i + 9]
            return (w, h, n) if w > 0 and h > 0 and n in (1, 3) else None
        if soort == 0xDA:  # begin van de beelddata zonder maten: geen goede jpeg
            return None
        i += 2 + lengte
    return None

# Tabel
_REGELHOOGTE = 5.6
_SUBHOOGTE = 4.4  # 15-12: kleine grijze regel onder het werk (voorbeeld C)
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


def zonder_btw(regeling) -> bool:
    """Kleineondernemersregeling en btw verlegd: geen btw op de factuur."""
    return regeling in ("kor", "verlegd")


def betaalzin(f: dict) -> str:
    g = f["gegevens"]
    afz = g["afzender"]
    totaal = geld.totalen(g["regels"], zonder_btw(g["regeling"]))["totaal"]
    if g.get("offerte"):  # Administratie 0.4.57
        return (f"Deze offerte is geldig tot {datum_tekst(f['vervaldatum'])}. Gaat u akkoord? Laat het ons weten, "
                f"dan plannen we het werk in. Na afloop ontvangt u een factuur.")
    if g.get("credit_bij"):
        return (f"Het bedrag van {geld.euro(-totaal)} wordt met u verrekend of aan u "
                f"terugbetaald.")
    dagen = g.get("betaaltermijn", 14)
    termijn = f"binnen {dagen} dagen" if dagen else "direct"
    tnv = f" t.n.v. {afz['tnv']}" if afz.get("tnv") else ""
    if g.get("concept"):  # voorbeeld: nog geen nummer
        return f"Graag {termijn} overmaken op IBAN {afz.get('iban', '')}{tnv} onder vermelding van het factuurnummer."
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


def _svg_kleur(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(c) for c in rgb)


def _kleur(rgb) -> str:
    return " ".join(f"{c / 255:.4f}" for c in rgb)


# ---------------------------------------------------------------- pagina's opbouwen

class _Doc:
    """Houdt de pagina's bij als lijsten met pdf-opdrachten, plus de huidige hoogte y (mm)."""

    def __init__(self):
        self.paginas: list[list[bytes]] = []
        self.beeld: list[list[str]] = []  # dezelfde pagina's als svg (0.4.50: bekijken in de pagina zelf)
        self.y = _BOVEN
        self.op: int | None = None   # schrijf op deze pagina (index) i.p.v. de laatste

    def nieuwe_pagina(self):
        self.paginas.append([])
        self.beeld.append([])
        self.y = _BOVEN

    def _svg(self, el: str):
        self.beeld[-1 if self.op is None else self.op].append(el)

    def past(self, h: float) -> bool:
        return self.y + h <= _BREUK + 1e-9

    def tekst(self, x: float, basis: float, tekst: str, vet: bool, grootte: float, kleur, spatie: float = 0.0):
        """spatie: extra ruimte tussen de letters in punten (voor kopjes in hoofdletters)."""
        b = _ontsnap(_bytes(tekst))
        # Tc hoort bij de grafische toestand: met q/Q eromheen geldt hij alleen voor deze tekst
        voor, na = (f"q BT {spatie:.2f} Tc ", b" ET Q") if spatie else ("BT ", b" ET")
        self.paginas[-1 if self.op is None else self.op].append(
            f"{voor}/{'F2' if vet else 'F1'} {grootte:.2f} Tf {_kleur(kleur)} rg "
            f"{x * _K:.2f} {(_HOOGTE - basis) * _K:.2f} Td (".encode("ascii") + b + b") Tj" + na)
        ls = f' letter-spacing="{spatie / _K:.3f}"' if spatie else ""
        dik = ' font-weight="bold"' if vet else ""
        inhoud = _xml(tekst.replace("\n", " "))
        self._svg(f'<text x="{x:.2f}" y="{basis:.2f}" font-size="{grootte / _K:.3f}"{dik}{ls} '
                  f'fill="{_svg_kleur(kleur)}">{inhoud}</text>')

    def cel(self, x: float, w: float, h: float, tekst: str, vet: bool, grootte: float, kleur,
            uitlijn: str = "L", marge: float = _CMARGE, y: float | None = None, spatie: float = 0.0):
        """Eén regel tekst in een vak (zoals fpdf2 cell): verticaal in het midden."""
        if not tekst:
            return
        y = self.y if y is None else y
        basis = y + h / 2 + 0.3 * grootte / _K
        bw = breedte(tekst, vet, grootte) + (spatie * (len(tekst) - 1) / _K if spatie else 0)
        if uitlijn == "R":
            x = x + w - marge - bw
        elif uitlijn == "C":
            x = x + (w - bw) / 2
        else:
            x = x + marge
        self.tekst(x, basis, tekst, vet, grootte, kleur, spatie)

    def lijn(self, x1: float, y1: float, x2: float, y2: float, kleur):
        self.paginas[-1 if self.op is None else self.op].append(
            f"{_kleur(kleur)} RG {x1 * _K:.2f} {(_HOOGTE - y1) * _K:.2f} m "
            f"{x2 * _K:.2f} {(_HOOGTE - y2) * _K:.2f} l S".encode("ascii"))
        self._svg(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{_svg_kleur(kleur)}" '
                  f'stroke-width="{0.57 / _K:.3f}" stroke-linecap="square"/>')

    def vlak(self, x: float, y: float, w: float, h: float, kleur, r: float = 0.0):
        """Gevuld vlak (mm), met r > 0 afgeronde hoeken."""
        rm = min(r, w / 2, h / 2) if r > 0 else 0
        rx = f' rx="{rm:.2f}"' if rm > 0 else ""
        self._svg(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}"{rx} fill="{_svg_kleur(kleur)}"/>')
        x0, y0, x1, y1 = x * _K, (_HOOGTE - y - h) * _K, (x + w) * _K, (_HOOGTE - y) * _K
        r = min(r * _K, (x1 - x0) / 2, (y1 - y0) / 2)
        if r <= 0:
            pad = f"{x0:.2f} {y0:.2f} {x1 - x0:.2f} {y1 - y0:.2f} re"
        else:
            c = r * 0.4477  # afstand van het controlepunt tot de hoek (1 - 0,5523)
            pad = (f"{x0 + r:.2f} {y0:.2f} m {x1 - r:.2f} {y0:.2f} l "
                   f"{x1 - c:.2f} {y0:.2f} {x1:.2f} {y0 + c:.2f} {x1:.2f} {y0 + r:.2f} c "
                   f"{x1:.2f} {y1 - r:.2f} l {x1:.2f} {y1 - c:.2f} {x1 - c:.2f} {y1:.2f} {x1 - r:.2f} {y1:.2f} c "
                   f"{x0 + r:.2f} {y1:.2f} l {x0 + c:.2f} {y1:.2f} {x0:.2f} {y1 - c:.2f} {x0:.2f} {y1 - r:.2f} c "
                   f"{x0:.2f} {y0 + r:.2f} l {x0:.2f} {y0 + c:.2f} {x0 + c:.2f} {y0:.2f} {x0 + r:.2f} {y0:.2f} c h")
        self.paginas[-1 if self.op is None else self.op].append(f"{_kleur(kleur)} rg {pad} f".encode("ascii"))

    def afbeelding(self, x: float, y: float, w: float, h: float):
        """Het logo (/Im1) in een vak van w x h mm, linksboven op (x, y)."""
        self.paginas[-1 if self.op is None else self.op].append(
            f"q {w * _K:.2f} 0 0 {h * _K:.2f} {x * _K:.2f} {(_HOOGTE - y - h) * _K:.2f} cm /Im1 Do Q".encode("ascii"))
        self._svg(f'<image x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" preserveAspectRatio="none" '
                  f'href="__LOGO__"/>')

    def alinea(self, x: float, w: float, h: float, tekst: str, vet: bool, grootte: float, kleur):
        """Afgebroken tekst (zoals fpdf2 multi_cell); elke regel h hoog, verder op een nieuwe
        pagina als hij niet meer past."""
        for regel in _breek(tekst, w - 2 * _CMARGE, vet, grootte):
            if not self.past(h):
                self.nieuwe_pagina()
            self.cel(x, w, h, regel, vet, grootte, kleur)
            self.y += h


def _voet(doc: _Doc, voet: str, hoofd, accent):
    """Kleurband boven en voet op elke pagina; pas aan het eind, dan is het aantal pagina's bekend."""
    totaal = len(doc.paginas)
    y = _HOOGTE - 17
    for i in range(totaal):
        doc.op = i
        doc.vlak(0, 0, 210, 3.2, hoofd)
        doc.vlak(0, 3.2, 210, 0.9, accent)
        doc.vlak(_LINKS, y - 2.6, 170, 0.4, accent)
        doc.cel(_LINKS, 170, 4, voet, False, 8, _VOET_GRIJS, "C", y=y)
        doc.cel(_LINKS, 170, 4, f"Pagina {i + 1} van {totaal}", False, 8, _VOET_GRIJS, "C", y=y + 4)
    doc.op = None


_CONCEPT_KLEUR = (200, 30, 30)  # rood, doorzichtig (GS1) over de inhoud heen


def _concept_stempel(doc: _Doc):
    """Voorbeeld (0.4.44): groot schuin, doorzichtig CONCEPT over de inhoud op elke pagina."""
    grootte = 100.0
    w = breedte("CONCEPT", True, grootte) * _K  # in punten
    hoek = math.atan2(_HOOGTE, 210.0)
    c, s = math.cos(hoek), math.sin(hoek)
    mx, my = 210.0 / 2 * _K, _HOOGTE / 2 * _K
    # tekst gecentreerd op het midden: beginpunt een halve breedte terug langs de schuine lijn, en iets omlaag
    hoogte = 0.7 * grootte
    x0 = mx - c * w / 2 + s * hoogte / 2
    y0 = my - s * w / 2 - c * hoogte / 2
    op = (f"q /GS1 gs BT /F2 {grootte:.2f} Tf {_kleur(_CONCEPT_KLEUR)} rg {c:.4f} {s:.4f} {-s:.4f} {c:.4f} "
          f"{x0:.2f} {y0:.2f} Tm (CONCEPT) Tj ET Q").encode("ascii")
    for pagina in doc.paginas:
        pagina.append(op)
    graden = math.degrees(hoek)
    for pagina in doc.beeld:
        pagina.append(f'<text x="105" y="{_HOOGTE / 2 + hoogte / _K / 2:.2f}" text-anchor="middle" font-weight="bold" '
                      f'font-size="{grootte / _K:.2f}" fill="{_svg_kleur(_CONCEPT_KLEUR)}" fill-opacity="0.16" '
                      f'transform="rotate({-graden:.2f} 105 {_HOOGTE / 2:.2f})">CONCEPT</text>')


def maak_pdf(f: dict, logo: bytes | None = None, bonnen: list[bytes] | None = None) -> bytes:
    """f: de bewaarde factuur (rij uit de database, met 'gegevens'). logo: de jpeg die bij deze factuur hoort
    (gegevens['logo']), of None. Een logo dat geen goede jpeg is, wordt overgeslagen.
    bonnen (0.4.51): jpegs die als bijlage achter de factuur komen, één per pagina."""
    doc, titel, auteur, gemaakt, logo, maten, concept = _bouw(f, logo)
    bijlagen = [(b, m) for b in (bonnen or [])[:20] for m in [jpeg_maten(b)] if m]
    return _schrijf(doc.paginas, titel, auteur, gemaakt, logo, maten, doorzichtig=concept, bijlagen=bijlagen)


def maak_beeld(f: dict, logo: bytes | None = None) -> list[str]:
    """Dezelfde factuur als losse svg-pagina's (0.4.50), om in de pagina zelf te bekijken: een pdf in een nieuw
    venster opent in de HA-app op de iPad buiten de sessie (401), en in een iframe toont de iPad alleen pagina 1."""
    doc, _, _, _, logo, maten, _ = _bouw(f, logo)
    href = ("data:image/jpeg;base64," + base64.b64encode(logo).decode("ascii")) if logo and maten else ""
    uit = []
    for pagina in doc.beeld:
        inhoud = "".join(pagina).replace("__LOGO__", href)
        uit.append('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 210 297" width="210mm" height="297mm" '
                   'font-family="Helvetica, Arial, sans-serif" xml:space="preserve"><rect width="210" height="297" fill="#ffffff"/>'
                   + inhoud + "</svg>")
    return uit


def _bouw(f: dict, logo: bytes | None):
    g = f["gegevens"]
    afz = g["afzender"]
    klant = g["klant"]
    regeling = g["regeling"]
    zonder = zonder_btw(regeling)
    verlegd = regeling == "verlegd"
    t = geld.totalen(g["regels"], zonder)
    credit = bool(g.get("credit_bij"))
    offerte = bool(g.get("offerte"))
    st = stijl(g.get("stijl"))
    hoofd, accent = st["hoofd"], st["accent"]
    maten = jpeg_maten(logo) if logo and len(logo) <= LOGO_MAX_BYTES else None
    if not maten:
        logo = None

    voet = " \xb7 ".join(x for x in (
        f"KvK {afz['kvk']}" if afz.get("kvk") else "",
        f"Btw-id {afz['btw_id']}" if afz.get("btw_id") else "",
        f"IBAN {afz['iban']}" if afz.get("iban") else "",
    ) if x)

    doc = _Doc()
    doc.nieuwe_pagina()
    boven = 15.0

    # Links boven: het logo, of anders de bedrijfsnaam groot in de hoofdkleur
    if maten:
        w_px, h_px, _ = maten
        schaal = min(82 / w_px, 26 / h_px)
        lw, lh = w_px * schaal, h_px * schaal
        doc.afbeelding(_LINKS, boven, lw, lh)
        links_onder = boven + lh
    else:
        doc.y = boven
        doc.alinea(_LINKS, 100, 8.5, schoon(afz.get("bedrijfsnaam", "")), True, 19, hoofd)
        links_onder = doc.y

    # Rechts boven: titel en de eigen gegevens
    doc.cel(100, 90, 10, "OFFERTE" if offerte else ("CREDITFACTUUR" if credit else "FACTUUR"), True, 21, hoofd, "R", marge=0,
            y=boven - 1, spatie=2.2)
    yr = boven + 12
    for tekst, vet in ((afz.get("bedrijfsnaam", ""), True), (afz.get("adres", ""), False),
                       (f"{afz.get('postcode', '')}  {afz.get('plaats', '')}".strip(), False),
                       (afz.get("telefoon", ""), False), (afz.get("email", ""), False)):
        if tekst:
            doc.cel(100, 90, 4.4, schoon(tekst), vet, 9.5 if vet else 9, _ZWART if vet else _GRIJS, "R",
                    marge=0, y=yr)
            yr += 4.4

    # Klant links, factuurgegevens rechts in een licht vlak
    y = max(links_onder, yr, 50.0) + 10
    doc.y = y
    doc.cel(_LINKS, 90, 5, "OFFERTE VOOR" if offerte else "FACTUUR AAN", True, 8, accent, spatie=1.2)
    doc.y += 6
    doc.alinea(_LINKS, 90, 5.6, schoon(klant.get("naam", "")), True, 11.5, _ZWART)
    for regel in (klant.get("adres", ""), f"{klant.get('postcode', '')}  {klant.get('plaats', '')}".strip(),
                  f"Btw-id {klant['btw_id']}" if verlegd and klant.get("btw_id") else ""):
        if regel:
            doc.cel(_LINKS, 90, 5.2, schoon(regel), False, 10.5, _ZWART)
            doc.y += 5.2
    y_na_klant = doc.y
    pagina_klant = len(doc.paginas)

    meta = [("Factuurnummer", f["nummer"]), ("Factuurdatum", datum_tekst(f["datum"]))]
    if not credit:
        meta.append(("Vervaldatum", datum_tekst(f["vervaldatum"])))
    if offerte:
        meta = [("Offertenummer", f["nummer"]), ("Datum", datum_tekst(f["datum"])),
                ("Geldig tot", datum_tekst(f["vervaldatum"]))]
    hoog_meta = 6 + 6 * len(meta)
    doc.op = 0
    doc.vlak(112, y, 78, hoog_meta, _meng(accent, 0.13))
    doc.vlak(112, y, 1.3, hoog_meta, accent)
    ym = y + 3
    for label, waarde in meta:
        doc.cel(116, 32, 6, label, False, 9.5, _GRIJS, y=ym)
        doc.cel(146, 42, 6, schoon(waarde), True, 10, _ZWART, "R", y=ym)
        ym += 6
    doc.op = None
    doc.y = (y_na_klant if pagina_klant > 1 else max(y_na_klant, y + hoog_meta)) + 10

    if credit:
        doc.alinea(_LINKS, 170, 6, schoon(f"Creditfactuur bij factuur {g['credit_bij']}"),
                   False, 10.5, _ZWART)
        doc.y += 3
    if g.get("betreft"):  # 13-12-2026: één regel boven de tabel, bijv. "Werk week 49"
        doc.alinea(_LINKS, 170, 6, schoon(f"Betreft: {g['betreft']}"), True, 11, _ZWART)
        doc.y += 3

    # Tabel met regels: kop in de hoofdkleur, elke tweede regel licht
    if zonder:
        breedtes = (108, 16, 22, 24)  # 13-12-2026: omschrijving breder (project, huisnummers, notitie)
        kop = ("Omschrijving", "Aantal", "Prijs", "Bedrag")
    elif any(r.get("incl") for r in g["regels"]):  # prijzen met btw (particulieren, 12-12)
        breedtes = (72, 16, 30, 14, 38)
        kop = ("Omschrijving", "Aantal", "Prijs incl.", "Btw", "Bedrag incl.")
    else:
        breedtes = (92, 16, 22, 14, 26)  # 13-12-2026: omschrijving breder
        kop = ("Omschrijving", "Aantal", "Prijs", "Btw", "Bedrag")
    uitlijn = ("L",) + ("R",) * (len(kop) - 1)
    xs = [_LINKS]
    for b in breedtes[:-1]:
        xs.append(xs[-1] + b)
    kophoogte = _REGELHOOGTE + 2 * _PAD_V
    tel = [0]

    # 15-12 (Jamie, voorbeeld C): regels uit het dagboek met een dag krijgen per dag een kopje, het werk vet met
    # project/extra klein en grijs eronder, meerwerk ingesprongen; dan geen streepjes maar een lijntje per regel
    met_dagen = any(r.get("dag") for r in g["regels"])

    def tabelrij(cellen: list[list], vet: bool, n: int, kleur=_ZWART, vlak=None):
        """Tekent n regels hoog; elke cel verticaal in het midden (met dagen: bovenaan). Een regel in een cel is
        tekst, of (tekst, vet, grootte, kleur, inspringen)."""
        if vlak:
            doc.vlak(_LINKS, doc.y, sum(breedtes), n * _REGELHOOGTE + 2 * _PAD_V, vlak)
        hoogte = n * _REGELHOOGTE
        if met_dagen:  # kleine grijze regels (project/extra) staan dichter op elkaar
            hoogte = max([sum(_SUBHOOGTE if isinstance(r, tuple) and r[2] < 10 else _REGELHOOGTE for r in c)
                          for c in cellen] + [_REGELHOOGTE])
        for x, w, regels, al in zip(xs, breedtes, cellen, uitlijn):
            dy = 0 if met_dagen else (n - len(regels)) * _REGELHOOGTE / 2
            for regel in regels:
                t, v, gr, k, ins = regel if isinstance(regel, tuple) else (regel, vet, 10, kleur, 0.0)
                h = _SUBHOOGTE if gr < 10 else _REGELHOOGTE
                doc.cel(x + ins, w - ins, h, t, v, gr, k, al, marge=_PAD_H, y=doc.y + _PAD_V + dy)
                dy += h
        doc.y += hoogte + 2 * _PAD_V

    def tabelkop():
        tabelrij([[k] for k in kop], True, 1, kleur=_WIT, vlak=hoofd)
        return doc.y

    def gewone_rij(cellen, n):
        if met_dagen:
            tabelrij(cellen, False, n)
            doc.lijn(_LINKS, doc.y, _LINKS + sum(breedtes), doc.y, _meng(_LIJN, 0.5))
        else:
            tabelrij(cellen, False, n, vlak=_STREEP if tel[0] % 2 else None)

    rijen = []  # (kopje of None, cellen)
    vorige_dag = None
    for r in g["regels"]:
        teksten = [geld.aantal_tekst(r["aantal"]), schoon(geld.euro(r["prijs"]))]
        if not zonder:
            teksten.append(f"{r['tarief']}%")
        teksten.append(schoon(geld.euro(geld.regel_bedrag(r["aantal"], r["prijs"]))))
        ins = 5.0 if r.get("in") else 0.0
        w0 = breedtes[0] - 2 * _PAD_H - ins
        vet = met_dagen and not r.get("in")
        oms = [(s, vet, 10, _ZWART, ins) for s in _breek(schoon(r["omschrijving"]), w0, vet, 10)]
        if r.get("sub"):
            oms += [(s, False, 8.5, _GRIJS, ins) for s in _breek(schoon(r["sub"]), w0, False, 8.5)]
        kopje = schoon(r["dag"]) if r.get("dag") and r["dag"] != vorige_dag else None
        vorige_dag = r.get("dag")
        rijen.append((kopje, [oms] + [_breek(s, w - 2 * _PAD_H, False, 10) for s, w in zip(teksten, breedtes[1:])]))
    daghoogte = _REGELHOOGTE + 2 * _PAD_V

    eerste_rij = max(len(c) for c in rijen[0][1]) if rijen else 1
    if not doc.past(kophoogte + (daghoogte if rijen and rijen[0][0] else 0) + eerste_rij * _REGELHOOGTE + 2 * _PAD_V):
        doc.nieuwe_pagina()
    bovenkant = tabelkop()
    for kopje, cellen in rijen:
        n = max(len(c) for c in cellen)
        if kopje:
            # het kopje blijft bij (het begin van) zijn eerste regel
            if not doc.past(daghoogte + min(n, 2) * _REGELHOOGTE + 2 * _PAD_V):
                doc.nieuwe_pagina()
                bovenkant = tabelkop()
            doc.cel(_LINKS, sum(breedtes), _REGELHOOGTE, kopje, True, 10.5, hoofd, "L", marge=_PAD_H,
                    y=doc.y + _PAD_V + 1.5)
            doc.y += daghoogte
            doc.lijn(_LINKS, doc.y, _LINKS + sum(breedtes), doc.y, _meng(accent, 0.6))
        begin = 0
        while begin < n:
            ruimte = int((_BREUK - doc.y - 2 * _PAD_V) / _REGELHOOGTE + 1e-9)
            rest = n - begin
            if rest <= ruimte:
                gewone_rij([c[begin:] for c in cellen], rest)
                break
            if doc.y > bovenkant + 1e-9 or ruimte < 1:
                # past niet meer: nieuwe pagina met de kop opnieuw
                doc.nieuwe_pagina()
                bovenkant = tabelkop()
                continue
            # rij langer dan een hele pagina: in stukken over meerdere pagina's
            gewone_rij([c[begin:begin + ruimte] for c in cellen], ruimte)
            begin += ruimte
            doc.nieuwe_pagina()
            bovenkant = tabelkop()
        tel[0] += 1
    doc.lijn(_LINKS, doc.y, _LINKS + sum(breedtes), doc.y, _LIJN)

    # Totalen + betaling (+ zin over kor of btw verlegd) blijven bij elkaar
    doc.y += 4
    zin = schoon(betaalzin(f))
    if regeling == "kor":
        extra = schoon(g.get("kor_zin") or "")
    elif verlegd:
        extra = schoon(g.get("verlegd_zin") or "Btw verlegd.")
    else:
        extra = ""
    regels_tot = 0 if regeling == "kor" else (2 if verlegd else 1 + len(t["btw"]))
    hoog = 6 * regels_tot + 2 + 11 + 9 + 6 + len(_breek(zin, 170 - 2 * _CMARGE, False, 10.5)) * 5.6
    if extra:
        hoog += 3 + len(_breek(extra, 170 - 2 * _CMARGE, False, 9.5)) * 5
    if not doc.past(hoog):
        doc.nieuwe_pagina()

    def totaalregel(label, waarde):
        doc.cel(100, 60, 6, schoon(label), False, 10, _GRIJS, "R")
        doc.cel(160, 30, 6, schoon(waarde), False, 10, _ZWART, "R")
        doc.y += 6

    if regeling in ("btw", "btw_incl"):
        totaalregel("Totaal zonder btw" if any(r.get("incl") for r in g["regels"]) else "Subtotaal",
                    geld.euro(t["subtotaal"]))
        for b in t["btw"]:
            totaalregel(f"Btw {b['tarief']}% over {geld.euro(b['grondslag'])}", geld.euro(b["btw"]))
    elif verlegd:
        totaalregel("Subtotaal", geld.euro(t["subtotaal"]))
        totaalregel("Btw", "verlegd")
    doc.y += 2
    doc.vlak(104, doc.y, 88, 11, hoofd, r=1.6)
    doc.cel(104, 50, 11, "Totaal", True, 12, _WIT, "L", marge=4)
    doc.cel(150, 39, 11, schoon(geld.euro(t["totaal"])), True, 13, _WIT, "R", marge=0)
    doc.y += 11 + 9

    doc.cel(_LINKS, 90, 5, "AKKOORD" if offerte else "BETALING", True, 8, accent, spatie=1.2)
    doc.y += 6
    doc.alinea(_LINKS, 170, 5.6, zin, False, 10.5, _ZWART)
    if extra:
        doc.y += 3
        doc.alinea(_LINKS, 170, 5, extra, False, 9.5, _GRIJS)

    _voet(doc, schoon(voet), hoofd, accent)
    if g.get("concept"):
        _concept_stempel(doc)

    titel = schoon(("Offerte " if offerte else "Creditfactuur " if credit else "Factuur ") + f["nummer"])
    return (doc, titel, schoon(afz.get("bedrijfsnaam", "")), f.get("gemaakt") or g.get("gemaakt") or f.get("datum"),
            logo, maten, bool(g.get("concept")))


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


def _schrijf(paginas: list[list[bytes]], titel: str, auteur: str, gemaakt, logo: bytes | None = None,
            maten=None, doorzichtig: bool = False, bijlagen=None) -> bytes:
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
    beeld = b""
    if logo and maten:
        w, h, n = maten
        im = nieuw(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /%s "
                   b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n"
                   % (w, h, b"DeviceRGB" if n == 3 else b"DeviceGray", len(logo)) + logo + b"\nendstream")
        beeld = b"/XObject << /Im1 %d 0 R >> " % im

    kinderen = []
    for ops in paginas:
        inhoud = zlib.compress(b"0.57 w 2 J\n" + b"\n".join(ops) + b"\n", 9)
        stroom = nieuw(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(inhoud)
                       + inhoud + b"\nendstream")
        kinderen.append(nieuw(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] "
            % (_BREEDTE_PT.encode(), _HOOGTE_PT.encode())
            + b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> " + beeld
            + (b"/ExtGState << /GS1 << /Type /ExtGState /ca 0.16 >> >> " if doorzichtig else b"")
            + (b"/ProcSet [/PDF /Text /ImageB /ImageC] >> " if beeld else b"/ProcSet [/PDF /Text] >> ")
            + b"/Contents %d 0 R >>" % stroom))
    # Bijlagen (0.4.51): elke bon op een eigen pagina, zo groot als past, met een kopje erboven
    breedte, hoogte = float(_BREEDTE_PT), float(_HOOGTE_PT)
    for i, (data, (w, h, n)) in enumerate(bijlagen or [], start=1):
        im = nieuw(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /%s "
                   b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n"
                   % (w, h, b"DeviceRGB" if n == 3 else b"DeviceGray", len(data)) + data + b"\nendstream")
        rand, kop = 42.0, 40.0
        schaal = min((breedte - 2 * rand) / w, (hoogte - 2 * rand - kop) / h)
        bw, bh = w * schaal, h * schaal
        x, y = (breedte - bw) / 2, hoogte - rand - kop - bh
        ops = (b"BT /F2 13 Tf %.2f %.2f Td (Bijlage %d: bon) Tj ET\n" % (rand, hoogte - rand - 14, i)
               + b"q %.2f 0 0 %.2f %.2f %.2f cm /Bon Do Q\n" % (bw, bh, x, y))
        inhoud = zlib.compress(ops, 9)
        stroom = nieuw(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(inhoud) + inhoud + b"\nendstream")
        kinderen.append(nieuw(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] "
            % (_BREEDTE_PT.encode(), _HOOGTE_PT.encode())
            + b"/Resources << /Font << /F2 5 0 R >> /XObject << /Bon %d 0 R >> " % im
            + b"/ProcSet [/PDF /Text /ImageB /ImageC] >> /Contents %d 0 R >>" % stroom))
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
