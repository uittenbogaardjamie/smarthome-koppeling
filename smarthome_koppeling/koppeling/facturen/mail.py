"""Mail versturen. Het versturen zelf zit in een losse 'verzender', zodat de tests
een namaakverzender kunnen gebruiken.

Het wachtwoord komt alleen uit de add-on-optie `facturen_mail_wachtwoord` (instellingen.py); api.Facturen geeft
hier de bron door met zet_wachtwoord_bron. Het staat nooit in de database, nooit in een antwoord aan de browser en
nooit in de log. Foutmeldingen zijn vaste Nederlandse zinnen; we geven nooit de tekst van de mailserver door.
"""
from __future__ import annotations

import logging
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from . import geld
from .pdf import datum_tekst, pdf_bestandsnaam

log = logging.getLogger("koppeling.facturen.mail")


class MailFout(Exception):
    def __init__(self, zin: str):
        super().__init__(zin)
        self.zin = zin


def _geen_wachtwoord() -> str:
    return ""


_wachtwoord_bron = _geen_wachtwoord


def zet_wachtwoord_bron(bron) -> None:
    """bron: functie zonder argumenten die het wachtwoord geeft (elke keer opnieuw gevraagd, nooit bewaard)."""
    global _wachtwoord_bron
    _wachtwoord_bron = bron if callable(bron) else _geen_wachtwoord


def wachtwoord() -> str:
    try:
        w = _wachtwoord_bron()
    except Exception:  # noqa: BLE001 - een kapotte bron betekent: geen wachtwoord
        return ""
    return w if isinstance(w, str) else ""


def nog_niet_ingesteld(inst: dict) -> str:
    """Lege tekst als mail klaar is, anders de reden (een zin zonder punt)."""
    if inst.get("mail_via") == "outlook":  # Administratie 12-12: gekoppelde Outlook, geen server of wachtwoord nodig
        return "" if inst.get("mail_afzender") and inst.get("mail_eigen_adres") else "Outlook is niet goed gekoppeld"
    if not (inst.get("mail_server") and inst.get("mail_afzender") and inst.get("mail_eigen_adres")):
        return "de mail is nog niet ingesteld (zie Instellingen)"
    if inst.get("mail_gebruiker") and not wachtwoord():
        return "het wachtwoord voor de mail is nog niet ingevuld in de add-on"
    return ""


class SmtpVerzender:
    """Echte verzender via smtplib. Poort 465: versleuteld vanaf het begin;
    andere poorten: STARTTLS als de server dat kan (verplicht als er een wachtwoord is)."""

    def verstuur(self, bericht: EmailMessage, ontvangers: list[str], inst: dict) -> None:
        server = inst["mail_server"]
        poort = int(inst.get("mail_poort") or 587)
        context = ssl.create_default_context()
        gebruiker = inst.get("mail_gebruiker", "")
        try:
            if poort == 465:
                verbinding = smtplib.SMTP_SSL(server, poort, timeout=20, context=context)
            else:
                verbinding = smtplib.SMTP(server, poort, timeout=20)
            with verbinding as s:
                if poort != 465:
                    s.ehlo()
                    if s.has_extn("starttls"):
                        s.starttls(context=context)
                        s.ehlo()
                    elif gebruiker:
                        raise MailFout("de mailserver kan geen beveiligde verbinding maken")
                if gebruiker:
                    s.login(gebruiker, wachtwoord())
                s.send_message(bericht, to_addrs=ontvangers)
        except MailFout:
            raise
        except smtplib.SMTPAuthenticationError:
            raise MailFout("de mailserver accepteert de gebruikersnaam of het wachtwoord niet") from None
        except smtplib.SMTPRecipientsRefused:
            raise MailFout("de mailserver weigert het mailadres van de ontvanger") from None
        except smtplib.SMTPSenderRefused:
            raise MailFout("de mailserver weigert het afzenderadres") from None
        except (socket.gaierror, ConnectionError, TimeoutError, socket.timeout):
            raise MailFout("de mailserver is niet bereikbaar (is er internet?)") from None
        except ssl.SSLError:
            raise MailFout("de beveiligde verbinding met de mailserver lukt niet") from None
        except (smtplib.SMTPException, OSError):
            raise MailFout("de mailserver gaf een fout") from None


def maak_factuurmail(inst: dict, f: dict, pdf: bytes, ook_naar_klant: bool, link: str = ""):
    g = f["gegevens"]
    afz = g["afzender"]
    klant = g["klant"]
    totaal = geld.totalen(g["regels"], g["regeling"] in ("kor", "verlegd"))["totaal"]
    credit = bool(g.get("credit_bij"))
    offerte = bool(g.get("offerte"))  # Administratie 0.4.57
    soort = "Offerte" if offerte else ("Creditfactuur" if credit else "Factuur")
    bedrijf = afz.get("bedrijfsnaam", "")

    bericht = EmailMessage()
    betreft = " ".join(str(g.get("betreft") or "").split())  # 13-12-2026
    bericht["Subject"] = (f"{soort} {f['nummer']} van {bedrijf}".strip() + (f" ({betreft})" if betreft else ""))
    bericht["From"] = formataddr((bedrijf, inst["mail_afzender"]))
    bericht["Message-ID"] = make_msgid(domain=inst["mail_afzender"].rsplit("@", 1)[-1])
    eigen = inst["mail_eigen_adres"]
    if ook_naar_klant and klant.get("email"):
        bericht["To"] = formataddr((klant.get("naam", ""), klant["email"]))
        bericht["Bcc"] = eigen
        bericht["Reply-To"] = afz.get("email") or inst["mail_afzender"]
        ontvangers = [klant["email"], eigen]
        if offerte:
            midden = (f"In de bijlage vindt u onze offerte {f['nummer']} voor een bedrag van {geld.euro(totaal)}. "
                      f"De offerte is geldig tot {datum_tekst(f['vervaldatum'])}.\n\n"
                      + (f"Gaat u akkoord? Dat kan met één klik op deze link:\n{link}\n\n"
                         "Via dezelfde link kunt u de offerte ook afwijzen." if link else
                         "Gaat u akkoord? Dan hoor ik het graag; een antwoord op deze mail is genoeg."))
        elif credit:
            midden = (f"In de bijlage vindt u creditfactuur {f['nummer']} bij factuur "
                      f"{g['credit_bij']}, voor een bedrag van {geld.euro(totaal)}.")
        else:
            midden = (f"In de bijlage vindt u factuur {f['nummer']} van "
                      f"{datum_tekst(f['datum'])}, voor een bedrag van {geld.euro(totaal)}.\n\n"
                      f"Wilt u dit bedrag uiterlijk {datum_tekst(f['vervaldatum'])} overmaken op "
                      f"IBAN {afz.get('iban', '')} onder vermelding van {f['nummer']}?")
        tekst = (f"Beste {klant.get('naam', '')},\n\n{midden}\n\n"
                 f"Met vriendelijke groet,\n\n{afz.get('tnv') or bedrijf}\n{bedrijf}\n")
    else:
        bericht["To"] = eigen
        ontvangers = [eigen]
        tekst = (f"{soort} {f['nummer']} voor {klant.get('naam', '')}, "
                 f"{geld.euro(totaal)}, datum {datum_tekst(f['datum'])}.\n\n"
                 "Deze mail is je eigen kopie. De klant heeft hem niet gekregen.\n")
    bericht.set_content(tekst)
    bericht.add_attachment(pdf, maintype="application", subtype="pdf",
                           filename=pdf_bestandsnaam(f["nummer"]))
    return bericht, ontvangers


def maak_herinneringmail(inst: dict, f: dict, pdf: bytes, keer: int = 1):
    """Administratie: vriendelijke betalingsherinnering naar de klant, Bcc naar het eigen adres."""
    g = f["gegevens"]
    afz = g["afzender"]
    klant = g["klant"]
    totaal = geld.totalen(g["regels"], g["regeling"] in ("kor", "verlegd"))["totaal"]
    bedrijf = afz.get("bedrijfsnaam", "")
    bericht = EmailMessage()
    bericht["Subject"] = (f"{'Tweede herinnering' if keer == 2 else 'Herinnering'}: factuur {f['nummer']} "
                          f"van {bedrijf}").strip()
    bericht["From"] = formataddr((bedrijf, inst["mail_afzender"]))
    bericht["Message-ID"] = make_msgid(domain=inst["mail_afzender"].rsplit("@", 1)[-1])
    bericht["To"] = formataddr((klant.get("naam", ""), klant["email"]))
    bericht["Bcc"] = inst["mail_eigen_adres"]
    bericht["Reply-To"] = afz.get("email") or inst["mail_afzender"]
    tekst = (f"Beste {klant.get('naam', '')},\n\n"
             f"Volgens mijn administratie staat factuur {f['nummer']} van {datum_tekst(f['datum'])} "
             f"nog open. Het bedrag is {geld.euro(totaal)}; de betaaldatum was {datum_tekst(f['vervaldatum'])}.\n\n"
             f"Wilt u het bedrag overmaken op IBAN {afz.get('iban', '')} onder vermelding van {f['nummer']}? "
             "De factuur zit als bijlage bij deze mail.\n\n"
             "Heeft u al betaald? Dan kunt u deze mail vergeten, en excuses voor de herinnering.\n\n"
             f"Met vriendelijke groet,\n\n{afz.get('tnv') or bedrijf}\n{bedrijf}\n")
    bericht.set_content(tekst)
    bericht.add_attachment(pdf, maintype="application", subtype="pdf", filename=pdf_bestandsnaam(f["nummer"]))
    return bericht, [klant["email"], inst["mail_eigen_adres"]]


def maak_antwoordmail(inst: dict, o: dict, status: str, naam: str):
    """Administratie 0.4.57: de klant heeft via de link geantwoord; bericht naar het eigen adres."""
    g = o["gegevens"]
    klant = g["klant"].get("naam", "")
    woord = "GEACCEPTEERD" if status == "geaccepteerd" else "afgewezen"
    bericht = EmailMessage()
    bericht["Subject"] = f"Offerte {o['nummer']} {woord} door {klant}".strip()
    bericht["From"] = inst["mail_afzender"]
    bericht["To"] = inst["mail_eigen_adres"]
    totaal = geld.totalen(g["regels"], g["regeling"] in ("kor", "verlegd"))["totaal"]
    tekst = (f"{klant} heeft offerte {o['nummer']} ({geld.euro(totaal)}) via de link {woord.lower()}"
             + (f", ondertekend als: {naam}" if naam else "") + ".\n\n")
    tekst += ("Je ziet hem bij Offertes. Met 'Maak factuur' zet je hem om zodra het werk klaar is.\n"
              if status == "geaccepteerd" else "Je ziet hem bij Offertes.\n")
    bericht.set_content(tekst)
    return bericht, [inst["mail_eigen_adres"]]


def maak_boekhoudermail(inst: dict, jaar: int, kw: int, csv: str, pdfs: list[tuple[str, bytes]]):
    """Het kwartaal naar de boekhouder (14-12): het overzicht (csv) en de pdf van elke factuur, met een kopie aan jezelf.
    Alleen als de ondernemer zelf op de knop tikt."""
    bedrijf = inst.get("bedrijfsnaam", "")
    naam = inst.get("boekhouder_naam", "")
    bericht = EmailMessage()
    bericht["Subject"] = f"Administratie K{kw} {jaar}" + (f" van {bedrijf}" if bedrijf else "")
    bericht["From"] = formataddr((bedrijf, inst["mail_afzender"]))
    bericht["To"] = formataddr((naam, inst["boekhouder_email"]))
    eigen = inst["mail_eigen_adres"]
    bericht["Bcc"] = eigen
    bericht["Reply-To"] = inst.get("email") or inst["mail_afzender"]
    bericht["Message-ID"] = make_msgid(domain=inst["mail_afzender"].rsplit("@", 1)[-1])
    aantal = len(pdfs)
    bericht.set_content(
        f"Beste {naam or 'boekhouder'},\n\n"
        f"Hierbij de administratie van het {kw}e kwartaal van {jaar}: het overzicht (csv, opent in Excel) met omzet, "
        f"kosten, btw en de banktransacties, en {'geen facturen' if not aantal else ('de factuur' if aantal == 1 else f'de {aantal} facturen')}"
        f" van dit kwartaal als pdf.\n\nMet vriendelijke groet,\n\n{inst.get('tnv') or bedrijf}\n{bedrijf}\n")
    bericht.add_attachment(csv.encode("utf-8"), maintype="text", subtype="csv", filename=f"administratie-{jaar}-K{kw}.csv")
    for bestand, inhoud in pdfs:
        bericht.add_attachment(inhoud, maintype="application", subtype="pdf", filename=bestand)
    return bericht, [inst["boekhouder_email"], eigen]


def maak_factuur_boekhoudermail(inst: dict, f: dict, pdf: bytes):
    """Eén factuur naar de boekhouder (30-12), als eigen mail: de klant ziet er niets van. Geen kopie aan jezelf,
    want de factuur is net al naar het eigen adres gegaan."""
    g = f["gegevens"]
    totaal = geld.totalen(g["regels"], g["regeling"] in ("kor", "verlegd"))["totaal"]
    credit = g.get("credit_bij")
    soort = "Creditfactuur" if credit else "Factuur"
    bedrijf = g["afzender"].get("bedrijfsnaam", "") or inst.get("bedrijfsnaam", "")
    naam = inst.get("boekhouder_naam", "")
    klant = g["klant"].get("naam", "")
    bericht = EmailMessage()
    bericht["Subject"] = " ".join(f"{soort} {f['nummer']} van {bedrijf} voor {klant}".split())
    bericht["From"] = formataddr((bedrijf, inst["mail_afzender"]))
    bericht["To"] = formataddr((naam, inst["boekhouder_email"]))
    bericht["Reply-To"] = inst.get("email") or inst["mail_afzender"]
    bericht["Message-ID"] = make_msgid(domain=inst["mail_afzender"].rsplit("@", 1)[-1])
    bericht.set_content(
        f"Beste {naam or 'boekhouder'},\n\n"
        f"In de bijlage zit {soort.lower()} {f['nummer']} van {datum_tekst(f['datum'])} voor {klant}"
        + (f", bij factuur {credit}" if credit else "") + f". Het bedrag is {geld.euro(totaal)}.\n\n"
        f"Met vriendelijke groet,\n\n{inst.get('tnv') or bedrijf}\n{bedrijf}\n")
    bericht.add_attachment(pdf, maintype="application", subtype="pdf", filename=pdf_bestandsnaam(f["nummer"]))
    return bericht, [inst["boekhouder_email"]]


def maak_testmail(inst: dict):
    bericht = EmailMessage()
    bericht["Subject"] = "Testmail van de factuur-app"
    bericht["From"] = inst["mail_afzender"]
    bericht["To"] = inst["mail_eigen_adres"]
    bericht.set_content("Het mailen werkt. Facturen komen voortaan ook op dit adres binnen.\n")
    return bericht, [inst["mail_eigen_adres"]]


def verstuur(verzender, inst: dict, bericht: EmailMessage, ontvangers: list[str]) -> None:
    reden = nog_niet_ingesteld(inst)
    if reden:
        raise MailFout(reden)
    try:
        verzender.verstuur(bericht, ontvangers, inst)
    except MailFout as e:
        log.warning("Mail niet verstuurd: %s", e.zin)
        raise
    except Exception as e:  # namaak- of andere verzender: nooit de ruwe tekst doorgeven
        log.warning("Mail niet verstuurd (%s)", type(e).__name__)
        raise MailFout("het versturen lukte niet") from None
