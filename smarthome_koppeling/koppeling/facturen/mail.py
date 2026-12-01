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


def maak_factuurmail(inst: dict, f: dict, pdf: bytes, ook_naar_klant: bool):
    g = f["gegevens"]
    afz = g["afzender"]
    klant = g["klant"]
    totaal = geld.totalen(g["regels"], g["regeling"] in ("kor", "verlegd"))["totaal"]
    credit = bool(g.get("credit_bij"))
    soort = "Creditfactuur" if credit else "Factuur"
    bedrijf = afz.get("bedrijfsnaam", "")

    bericht = EmailMessage()
    bericht["Subject"] = f"{soort} {f['nummer']} van {bedrijf}".strip()
    bericht["From"] = formataddr((bedrijf, inst["mail_afzender"]))
    bericht["Message-ID"] = make_msgid(domain=inst["mail_afzender"].rsplit("@", 1)[-1])
    eigen = inst["mail_eigen_adres"]
    if ook_naar_klant and klant.get("email"):
        bericht["To"] = formataddr((klant.get("naam", ""), klant["email"]))
        bericht["Bcc"] = eigen
        bericht["Reply-To"] = afz.get("email") or inst["mail_afzender"]
        ontvangers = [klant["email"], eigen]
        if credit:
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
