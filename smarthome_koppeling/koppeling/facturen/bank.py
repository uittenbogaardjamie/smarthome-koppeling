"""Bankafschriften inlezen en betalingen aan facturen koppelen (0.4.55).

Lezen: CAMT.053 (xml; elke Nederlandse bank kan het) en de CSV/TXT van ING, Rabobank, ABN AMRO, bunq, Knab, ASN/SNS
en Triodos. Bij CSV herkennen we de kolommen aan de kop (namen per bank verschillen), zonder kop alleen het
TXT-formaat van ABN AMRO (tab, 8 kolommen). Bedragen altijd in hele centen, nooit met kommagetallen.

Koppelen (voorstel): een bijschrijving met het factuurnummer erin en precies het bedrag is zeker; het bedrag van
precies één open factuur met de naam van de klant ook. De rest is een voorstel dat je zelf bevestigt.

Puur rekenwerk, geen opslag en geen log met inhoud: de log noemt nooit namen, rekeningen of bedragen.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

MAX_TRANSACTIES = 5000   # per bestand
MAX_TEKST = 300          # omschrijving; naam en rekening korter


class BankFout(Exception):
    def __init__(self, zin: str):
        super().__init__(zin)
        self.zin = zin


ZIN_ONBEKEND = ("Dit bestand herken ik niet als bankafschrift. Download in je bank-app of internetbankieren de "
                "transacties als CAMT.053 (xml) of als CSV, en kies dat bestand.")


# ---------------------------------------------------------------- hulp
def _schoon(v, max_: int = MAX_TEKST) -> str:
    v = re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or ""))
    return re.sub(r"\s+", " ", v).strip()[:max_]


def iban_kaal(v) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(v or "")).upper()[:34]


def lees_bedrag(tekst) -> int:
    """'1.234,56', '-12,34', '+12.34', '€ 5', '1,234.56' -> centen. Gooit BankFout."""
    t = str(tekst or "").replace("€", "").replace("EUR", "").replace("\xa0", "").replace(" ", "").strip()
    teken = 1
    if t.startswith(("-", "−")):
        teken, t = -1, t[1:]
    elif t.startswith("+"):
        t = t[1:]
    if t.endswith("-"):  # sommige banken zetten het min achteraan
        teken, t = -1, t[:-1]
    if not t or not re.fullmatch(r"[0-9.,]+", t):
        raise BankFout("Een bedrag in het bestand kan ik niet lezen.")
    if "," in t and "." in t:
        dec = "," if t.rfind(",") > t.rfind(".") else "."
        dui = "." if dec == "," else ","
        t = t.replace(dui, "").replace(dec, ".")
    elif "," in t:
        delen = t.split(",")
        t = t.replace(",", ".") if len(delen) == 2 and len(delen[1]) != 3 else t.replace(",", "")
    elif "." in t:
        delen = t.split(".")
        if not (len(delen) == 2 and len(delen[1]) != 3):
            t = t.replace(".", "")
    try:
        d = Decimal(t)
    except InvalidOperation:
        raise BankFout("Een bedrag in het bestand kan ik niet lezen.") from None
    centen = d * 100
    if centen != centen.to_integral_value():
        raise BankFout("Een bedrag in het bestand kan ik niet lezen.")
    if abs(centen) >= 10 ** 13:
        raise BankFout("Een bedrag in het bestand is te groot.")
    return teken * int(centen)


DATUM_VORMEN = ("%Y-%m-%d", "%Y%m%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y", "%d-%m-%y")


def lees_datum(tekst) -> str:
    t = str(tekst or "").strip()[:25]
    t = t.split("T")[0].split(" ")[0]
    for vorm in DATUM_VORMEN:
        try:
            d = datetime.strptime(t, vorm).date()
        except ValueError:
            continue
        if 2000 <= d.year <= 2099:
            return d.isoformat()
    raise BankFout("Een datum in het bestand kan ik niet lezen.")


def _tx(datum, bedrag, naam="", tegenrekening="", omschrijving="", rekening="") -> dict:
    return {"datum": datum, "bedrag": bedrag, "naam": _schoon(naam, 120),
            "tegenrekening": iban_kaal(tegenrekening), "omschrijving": _schoon(omschrijving),
            "rekening": iban_kaal(rekening)}


# ---------------------------------------------------------------- CAMT.053
def _lokaal(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _kind(e, *pad):
    """Eerste kind langs de lokale namen (namespace maakt niet uit)."""
    for naam in pad:
        if e is None:
            return None
        e = next((k for k in e if _lokaal(k.tag) == naam), None)
    return e


def _tekst(e, *pad) -> str:
    k = _kind(e, *pad) if pad else e
    return (k.text or "").strip() if k is not None else ""


def _overal(e, naam):
    return [k for k in e.iter() if _lokaal(k.tag) == naam]


def _partij(tx, rol: str) -> tuple[str, str]:
    """rol Dbtr of Cdtr -> (naam, iban). Werkt voor camt.053.001.02 t/m .08 (daar staat de naam onder Pty)."""
    rp = _kind(tx, "RltdPties")
    if rp is None:
        return "", ""
    p = _kind(rp, rol)
    naam = ""
    if p is not None:
        nm = _overal(p, "Nm")
        naam = (nm[0].text or "") if nm else ""
    acct = _kind(rp, rol + "Acct")
    iban = ""
    if acct is not None:
        ib = _overal(acct, "IBAN")
        iban = (ib[0].text or "") if ib else (_overal(acct, "Id")[-1].text or "" if _overal(acct, "Id") else "")
    return naam.strip(), iban.strip()


def _omschrijving(tx, ntry) -> str:
    delen = []
    if tx is not None:
        ri = _kind(tx, "RmtInf")
        if ri is not None:
            delen += [(u.text or "").strip() for u in _overal(ri, "Ustrd")]
            delen += [(r.text or "").strip() for r in _overal(ri, "Ref")]
        ex = _tekst(tx, "Refs", "EndToEndId")
        if ex and ex.upper() != "NOTPROVIDED":
            delen.append(ex)
        extra = _tekst(tx, "AddtlTxInf")
        if extra:
            delen.append(extra)
    if not [d for d in delen if d]:
        delen.append(_tekst(ntry, "AddtlNtryInf"))
    return " ".join(d for d in delen if d)


def lees_camt(data: bytes) -> list[dict]:
    if b"<!DOCTYPE" in data[:2000].upper() or b"<!ENTITY" in data.upper():
        raise BankFout(ZIN_ONBEKEND)  # geen DTD's of entiteiten: een bankbestand heeft ze nooit
    try:
        wortel = ET.fromstring(data)
    except ET.ParseError:
        raise BankFout(ZIN_ONBEKEND) from None
    stmts = _overal(wortel, "Stmt") or _overal(wortel, "Rpt")
    if not stmts:
        raise BankFout(ZIN_ONBEKEND)
    uit = []
    for st in stmts:
        rekening = _tekst(st, "Acct", "Id", "IBAN")
        for ntry in [k for k in st if _lokaal(k.tag) == "Ntry"]:
            if _tekst(ntry, "Sts", "Cd") in ("PDNG", "INFO") or _tekst(ntry, "Sts") in ("PDNG", "INFO"):
                continue  # nog niet geboekt
            teken = -1 if _tekst(ntry, "CdtDbtInd") == "DBIT" else 1
            datum = lees_datum(_tekst(ntry, "BookgDt", "Dt") or _tekst(ntry, "BookgDt", "DtTm")
                               or _tekst(ntry, "ValDt", "Dt"))
            txs = []
            for nd in [k for k in ntry if _lokaal(k.tag) == "NtryDtls"]:
                txs += [k for k in nd if _lokaal(k.tag) == "TxDtls"]
            totaal = lees_bedrag(_tekst(ntry, "Amt"))
            losse = []
            if len(txs) > 1:  # verzamelboeking: per transactie een eigen bedrag als dat er is
                for tx in txs:
                    b = _tekst(tx, "AmtDtls", "TxAmt", "Amt") or _tekst(tx, "Amt")
                    if not b:
                        losse = []
                        break
                    losse.append((tx, lees_bedrag(b)))
            if not losse:
                losse = [(txs[0] if txs else None, totaal)]
            for tx, bedrag in losse:
                eigen_teken = teken
                if tx is not None and _tekst(tx, "CdtDbtInd") in ("DBIT", "CRDT"):
                    eigen_teken = -1 if _tekst(tx, "CdtDbtInd") == "DBIT" else 1
                naam, iban = ("", "")
                if tx is not None:
                    naam, iban = _partij(tx, "Dbtr" if eigen_teken > 0 else "Cdtr")
                uit.append(_tx(datum, eigen_teken * abs(bedrag), naam, iban, _omschrijving(tx, ntry), rekening))
                if len(uit) > MAX_TRANSACTIES:
                    raise BankFout(f"Dit bestand heeft meer dan {MAX_TRANSACTIES} transacties. Kies een kortere periode.")
    return uit


# ---------------------------------------------------------------- CSV / TXT
KOP = {  # lokale naam -> mogelijke kopteksten (kleine letters), in volgorde van voorkeur
    "datum": ("datum", "transactiedatum", "boekdatum", "boekingsdatum", "date", "transaction date", "valutadatum",
              "rentedatum", "interest date"),
    "bedrag": ("bedrag (eur)", "bedrag", "amount", "transactiebedrag", "bedrag in euro", "amount (eur)"),
    "afbij": ("af bij", "af/bij", "creditdebet", "credit/debet", "debet/credit", "d/c", "bij/af"),
    "naam": ("naam tegenpartij", "naam / omschrijving", "tegenrekeninghouder", "naam tegenrekening", "name",
             "naam begunstigde", "naam", "counterparty name", "omschrijving tegenrekening"),
    "tegenrekening": ("tegenrekening iban/bban", "tegenrekening", "tegenrekeningnummer", "counterparty",
                      "tegenrekening iban", "iban tegenrekening", "rekening tegenpartij"),
    "rekening": ("iban/bban", "rekening", "rekeningnummer", "account", "eigen rekening", "iban"),
}
OMSCHRIJVING = ("mededelingen", "omschrijving", "omschrijving-1", "omschrijving-2", "omschrijving-3", "description",
                "betalingskenmerk", "referentie", "kenmerk", "notification")
AF = ("af", "d", "debet", "debit", "dbit")


def _decodeer(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _scheiding(eerste: str) -> str:
    tellen = {s: eerste.count(s) for s in (";", ",", "\t")}
    return max(tellen, key=tellen.get)


def _abn_txt(rijen: list[list[str]]) -> list[dict]:
    uit = []
    for r in rijen:
        if not r or not "".join(r).strip():
            continue
        if len(r) < 8 or r[1].strip().upper() != "EUR":
            raise BankFout(ZIN_ONBEKEND)
        oms = " ".join(r[7:])
        naam = re.search(r"/NAME/([^/]*)/", oms) or re.search(r"Naam:\s*(.+?)(?:\s{2,}|\s+\w+:|$)", oms)
        iban = re.search(r"/IBAN/([^/]*)/", oms) or re.search(r"IBAN:\s*([A-Z]{2}\d{2}[A-Z0-9]{4,30})", oms)
        remi = re.search(r"/REMI/(.*?)(?:/EREF/|/ORDP/|/CSID/|/MARF/|$)", oms)
        oms_kort = remi.group(1) if remi else (re.search(r"Omschrijving:\s*(.+?)(?:\s{2,}|\s+\w+:|$)", oms) or
                                               [None, oms])[1] if not remi else ""
        uit.append(_tx(lees_datum(r[2]), lees_bedrag(r[6]), naam.group(1) if naam else "",
                       iban.group(1) if iban else "", remi.group(1) if remi else (oms_kort or oms), r[0]))
    return uit


def lees_csv(data: bytes) -> list[dict]:
    tekst = _decodeer(data)
    regels = tekst.splitlines()
    if not regels:
        raise BankFout(ZIN_ONBEKEND)
    rijen = list(csv.reader(io.StringIO(tekst), delimiter=_scheiding(regels[0])))
    if len(rijen) > MAX_TRANSACTIES + 1:
        raise BankFout(f"Dit bestand heeft meer dan {MAX_TRANSACTIES} transacties. Kies een kortere periode.")
    kop = [c.strip().strip('"').lower() for c in rijen[0]]
    plek = {}
    for veld, namen in KOP.items():
        for n in namen:
            if n in kop and kop.index(n) not in plek.values():
                plek[veld] = kop.index(n)
                break
    if "datum" not in plek or "bedrag" not in plek:
        if rijen and len(rijen[0]) >= 8:
            return _abn_txt(rijen)
        raise BankFout(ZIN_ONBEKEND)
    oms_plekken = [i for i, k in enumerate(kop) if k in OMSCHRIJVING and i not in plek.values()]
    uit = []
    for r in rijen[1:]:
        if not r or not "".join(r).strip():
            continue
        if len(r) < len(kop):
            r = r + [""] * (len(kop) - len(r))
        bedrag = lees_bedrag(r[plek["bedrag"]])
        if "afbij" in plek:
            ab = r[plek["afbij"]].strip().lower()
            bedrag = -abs(bedrag) if ab in AF else abs(bedrag)
        naam = r[plek["naam"]] if "naam" in plek else ""
        oms = " ".join(r[i].strip() for i in oms_plekken if r[i].strip())
        uit.append(_tx(lees_datum(r[plek["datum"]]), bedrag, naam,
                       r[plek["tegenrekening"]] if "tegenrekening" in plek else "", oms,
                       r[plek["rekening"]] if "rekening" in plek else ""))
    return uit


def lees_bestand(data: bytes) -> tuple[str, list[dict]]:
    """-> (soort, transacties). soort 'camt' of 'csv'."""
    begin = data[:600].lstrip(b"\xef\xbb\xbf \r\n\t")
    if begin.startswith(b"<"):
        return "camt", lees_camt(data)
    if begin.startswith((b":20:", b"{1:")) or b"\n:61:" in data[:4000]:
        raise BankFout("Dit is een MT940-bestand. Kies in je bank-app liever CAMT.053 (xml) of CSV.")
    return "csv", lees_csv(data)


def met_sleutels(txs: list[dict]) -> list[dict]:
    """Een vaste sleutel per transactie, zodat hetzelfde afschrift (of een overlappende periode) niets dubbel zet.
    Twee gelijke transacties op één dag in één bestand krijgen een volgnummer."""
    gezien: dict[str, int] = {}
    for t in txs:
        wie = t["tegenrekening"] or re.sub(r"\W+", "", t["naam"].lower())[:30]
        basis = f"{t['rekening']}|{t['datum']}|{t['bedrag']}|{wie}"
        k = gezien.get(basis, 0)
        gezien[basis] = k + 1
        t["sleutel"] = hashlib.sha256(f"{basis}|{k}".encode("utf-8")).hexdigest()[:32]
    return txs


# ---------------------------------------------------------------- koppelen
NUMMER_IN_TEKST = re.compile(r"(?<!\d)(20\d{2})\s?[-/.]?\s?(\d{4})(?!\d)")
STOPWOORDEN = {"bv", "b", "v", "vof", "en", "de", "het", "van", "der", "den", "fam", "familie", "dhr", "mevr", "mw",
               "heer", "mevrouw", "holding", "beheer", "the", "eo", "cv", "nv"}


def _woorden(naam: str) -> set[str]:
    return {w for w in re.split(r"[^0-9a-zà-ÿ]+", (naam or "").lower()) if len(w) >= 3 and w not in STOPWOORDEN}


def naam_lijkt(bank_naam: str, klant_naam: str) -> bool:
    k = _woorden(klant_naam)
    return bool(k) and bool(k & _woorden(bank_naam))


def nummers_in(tekst: str) -> list[str]:
    return [f"{j}-{n}" for j, n in NUMMER_IN_TEKST.findall(tekst or "")]


def voorstel(tx: dict, open_: list[dict]) -> dict | None:
    """tx: bijschrijving. open_: [{id, nummer, totaal, datum, klant}] (nog niet betaald, niet gekoppeld).
    -> {factuur_id, nummer, zeker, reden} of None."""
    if tx["bedrag"] <= 0 or not open_:
        return None
    vroegst = lambda f: (f["datum"], f["nummer"])  # noqa: E731
    op_nummer = {f["nummer"]: f for f in open_}
    tekst = " ".join((tx.get("omschrijving") or "", tx.get("naam") or ""))
    try:
        laatst = (date.fromisoformat(tx["datum"]) + timedelta(days=7)).isoformat()
    except ValueError:
        laatst = "9999"
    for nr in nummers_in(tekst):
        f = op_nummer.get(nr)
        if f:
            if f["totaal"] == tx["bedrag"] and f["datum"] <= laatst:
                return {"factuur_id": f["id"], "nummer": f["nummer"], "zeker": True, "reden": "nummer en bedrag"}
            return {"factuur_id": f["id"], "nummer": f["nummer"], "zeker": False,
                    "reden": "nummer klopt, bedrag niet" if f["totaal"] != tx["bedrag"] else "nummer"}
    zelfde = sorted((f for f in open_ if f["totaal"] == tx["bedrag"] and f["datum"] <= laatst), key=vroegst)
    if not zelfde:
        return None
    met_naam = [f for f in zelfde if naam_lijkt(tx.get("naam") or "", f["klant"])]
    if len(met_naam) == 1:
        f = met_naam[0]
        return {"factuur_id": f["id"], "nummer": f["nummer"], "zeker": True, "reden": "bedrag en naam"}
    f = (met_naam or zelfde)[0]
    return {"factuur_id": f["id"], "nummer": f["nummer"], "zeker": False,
            "reden": "bedrag en naam" if met_naam else "bedrag"}
