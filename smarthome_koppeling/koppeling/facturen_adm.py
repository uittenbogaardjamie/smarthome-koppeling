"""Meer administraties per huis (0.4.58, Jamie 12-12-2026: "een huishouden met meerdere zzp'ers").

Elk huis heeft de **hoofdadministratie** (id "", de map <data>/facturen, mailwachtwoord uit de add-on-optie): precies
zoals het altijd was, dus een huis met één administratie merkt niets. Daarnaast kan het hoofdaccount extra
administraties maken: elk een eigen bedrijf met eigen nummers, klanten, mail en bank, in een eigen map
<data>/facturen-adm/<id>/facturen. Het mailwachtwoord staat, net als dat van de hoofdadministratie, alleen in de
add-on-optie (facturen_extra_wachtwoorden): nooit in het scherm, de database, de log of bij het portaal.

Wie mag erbij:
- Hoofdadministratie: zoals altijd (HA: beheerder die geen tablet is; website: het hoofdaccount van het huis).
- Extra administratie: in HA dezelfde controle, plus: staat er bij `ha` een lijst HA-gebruikers, dan alleen zij. Op de
  website: het hoofdaccount, en wie in `emails` staat (eigen Mijn Slimme-account, bijv. een gezinslid met een eigen
  bedrijf). Het portaal geeft het e-mailadres en de rol mee; het kastje beslist.

De kern (facturen/) is ongewijzigd. Die zet het mailwachtwoord met één functie voor het hele proces
(mail.zet_wachtwoord_bron); daarom krijgt elke administratie dezelfde bron die per werkthread leest welk wachtwoord
nu geldt, en zet Adm dat vlak voor elke aanroep in dezelfde thread (zoals facturen-web/kern.py).
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

ADM_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,29}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,100}@[^@\s]{1,100}$")
HA_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_EXTRA = 10
REGISTER = "facturen-administraties.json"
_lokaal = threading.local()


def _bron() -> str:
    return getattr(_lokaal, "wachtwoord", "") or ""


class Fout(Exception):
    def __init__(self, zin: str, status: int = 422):
        super().__init__(zin)
        self.zin = zin
        self.status = status


class Adm:
    """Eén administratie: dezelfde ingangen als facturen.api.Facturen (verwerk, pdf_voor, concept_pdf), met het
    juiste mailwachtwoord in deze thread."""

    def __init__(self, mod, wachtwoord):
        self.mod = mod
        self._wachtwoord = wachtwoord

    def __getattr__(self, naam):  # opslag, datamap e.d. van de kern (tests, export)
        return getattr(self.mod, naam)

    @property
    def verzender(self):
        return self.mod.verzender

    @verzender.setter
    def verzender(self, v):  # alleen de tests
        self.mod.verzender = v

    def _met(self, fn, *args):
        _lokaal.wachtwoord = self._wachtwoord() or ""
        try:
            return fn(*args)
        finally:
            _lokaal.wachtwoord = ""

    def verwerk(self, methode, pad, query="", body=None):
        return self._met(self.mod.verwerk, methode, pad, query, body)

    def pdf_voor(self, fid):
        return self._met(self.mod.pdf_voor, fid)

    def concept_pdf(self, sleutel):
        return self._met(self.mod.concept_pdf, sleutel)


class Administraties:
    def __init__(self, data: str | Path, hoofd_wachtwoord, pakket: str, extra_wachtwoorden=dict):
        self.data = Path(data)
        self._hoofd_wachtwoord = hoofd_wachtwoord
        self._extra_wachtwoorden = extra_wachtwoorden
        self._pakket = pakket
        self._adms: dict[str, Adm] = {}
        self._slot = threading.RLock()
        self._api = None

    # ---------------- register
    def _lees(self) -> dict:
        try:
            r = json.loads((self.data / REGISTER).read_text(encoding="utf-8"))
            return r if isinstance(r, dict) else {}
        except (OSError, ValueError):
            return {}

    def _schrijf(self, r: dict) -> None:
        self.data.mkdir(parents=True, exist_ok=True)
        pad = self.data / REGISTER
        tijdelijk = pad.with_suffix(".nieuw")
        fd = os.open(tijdelijk, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        os.replace(tijdelijk, pad)

    def extra(self) -> dict:
        return {k: v for k, v in (self._lees().get("extra") or {}).items() if ADM_RE.match(k) and isinstance(v, dict)}

    def _map(self, aid: str) -> Path:
        return self.data / "facturen-adm" / aid

    # ---------------- modules
    def module(self, aid: str = "") -> Adm | None:
        """De administratie, of None als hij niet bestaat. Gooit door als de kern niet te laden is (verbinding.py
        vangt dat)."""
        aid = aid or ""
        with self._slot:
            if aid in self._adms:
                return self._adms[aid]
            if aid and aid not in self.extra():
                return None
            if self._api is None:
                self._api = importlib.import_module(".facturen.api", self._pakket)
            if aid:
                mp = self._map(aid)
                (mp / "facturen").mkdir(parents=True, exist_ok=True)
                mod = self._api.Facturen(mp / "facturen", wachtwoord=_bron)
                adm = Adm(mod, lambda: self.mailwachtwoord(aid))
            else:
                mod = self._api.Facturen(self.data / "facturen", wachtwoord=_bron)
                adm = Adm(mod, self._hoofd_wachtwoord)
            self._adms[aid] = adm
            return adm

    # ---------------- wie mag
    def mag(self, aid: str, ha_id: str | None = None, email: str | None = None, hoofd: bool = False) -> bool:
        """Na de gewone controle (HA-beheerder / hoofdaccount op de website): mag deze persoon bij deze administratie?
        hoofd=True: het hoofdaccount van het huis op de website (mag overal bij)."""
        if not aid:
            return hoofd or ha_id is not None
        a = self.extra().get(aid)
        if a is None:
            return False
        if ha_id is not None:
            lijst = [h for h in a.get("ha") or [] if isinstance(h, str)]
            return not lijst or str(ha_id).lower() in lijst
        return hoofd or (bool(email) and str(email).lower() in (a.get("emails") or []))

    def lijst(self, ha_id: str | None = None, email: str | None = None, hoofd: bool = False,
              details: bool = False) -> list[dict]:
        """De administraties waar deze persoon bij mag; de hoofdadministratie eerst. details: met wie erbij mag
        (alleen voor wie administraties beheert)."""
        r = self._lees()
        uit = []
        if self.mag("", ha_id, email, hoofd):
            uit.append({"id": "", "naam": r.get("hoofd_naam") or "Hoofdadministratie"})
        for aid, a in sorted(self.extra().items(), key=lambda x: (str(x[1].get("naam") or x[0]).lower(), x[0])):
            if self.mag(aid, ha_id, email, hoofd):
                item = {"id": aid, "naam": a.get("naam") or aid,
                        "mailwachtwoord": bool(self.mailwachtwoord(aid))}
                if details:
                    item.update(ha=list(a.get("ha") or []), emails=list(a.get("emails") or []))
                uit.append(item)
        return uit

    # ---------------- beheren (alleen wie bij de hoofdadministratie mag)
    def nieuw(self, naam: str) -> str:
        naam = _naam(naam)
        with self._slot:
            r = self._lees()
            extra = r.setdefault("extra", {})
            if len(extra) >= MAX_EXTRA:
                raise Fout(f"Meer dan {MAX_EXTRA} extra administraties kan niet.")
            basis = re.sub(r"[^a-z0-9]+", "-", naam.lower()).strip("-")[:24] or "bedrijf"
            if len(basis) < 2:
                basis = "bedrijf"
            aid, n = basis, 2
            while aid in extra:
                aid, n = f"{basis}-{n}", n + 1
            extra[aid] = {"naam": naam, "gemaakt": int(time.time()), "ha": [], "emails": []}
            self._schrijf(r)
        log.info("facturen: extra administratie gemaakt")
        return aid

    def wijzig(self, aid: str, body: dict) -> None:
        """{naam?, ha?: [ha-id], emails?: [e-mail]}; voor de hoofdadministratie alleen de naam."""
        if not isinstance(body, dict) or not set(body) <= {"naam", "ha", "emails"}:
            raise Fout("Er klopt iets niet aan de ingevulde gegevens.")
        with self._slot:
            r = self._lees()
            if not aid:
                if set(body) - {"naam"}:
                    raise Fout("Bij de hoofdadministratie kun je alleen de naam wijzigen.")
                if "naam" in body:
                    r["hoofd_naam"] = _naam(body["naam"])
                self._schrijf(r)
                return
            a = (r.get("extra") or {}).get(aid)
            if a is None:
                raise Fout("Deze administratie bestaat niet.", 404)
            if "naam" in body:
                a["naam"] = _naam(body["naam"])
            if "ha" in body:
                lijst = body["ha"]
                if not isinstance(lijst, list) or len(lijst) > 20 or not all(isinstance(h, str) and HA_RE.match(h.lower()) for h in lijst):
                    raise Fout("Er klopt iets niet aan de gekozen gebruikers.")
                a["ha"] = sorted({h.lower() for h in lijst})
            if "emails" in body:
                lijst = body["emails"]
                if not isinstance(lijst, list) or len(lijst) > 20 or not all(isinstance(e, str) and EMAIL_RE.match(e.strip()) for e in lijst):
                    raise Fout("Er klopt iets niet aan de e-mailadressen.")
                a["emails"] = sorted({e.strip().lower() for e in lijst})
            self._schrijf(r)

    def mailwachtwoord(self, aid: str) -> str:
        """Het mailwachtwoord van een extra administratie: uit de add-on-optie facturen_extra_wachtwoorden."""
        if not aid or not ADM_RE.match(aid):
            return ""
        try:
            w = (self._extra_wachtwoorden() or {}).get(aid, "")
        except Exception:  # noqa: BLE001 - kapotte bron = geen wachtwoord
            return ""
        return w if isinstance(w, str) else ""

    # ---------------- de api-paden van het scherm (naast die van de kern)
    def beheer_verzoek(self, methode: str, pad: str, body, ha_id=None, email=None, hoofd=False,
                       mag_hoofd: bool = False) -> tuple[int, object] | None:
        """api/administraties[...]: (status, inhoud), of None als het geen pad van hier is. mag_hoofd: deze persoon
        mag bij de hoofdadministratie (alleen die mag administraties maken en wie erbij mag kiezen)."""
        if pad != "api/administraties" and not pad.startswith("api/administraties/"):
            return None
        try:
            if methode == "GET" and pad == "api/administraties":
                return 200, {"administraties": self.lijst(ha_id, email, hoofd, details=mag_hoofd), "beheer": mag_hoofd}
            delen = pad.split("/")
            if not mag_hoofd:
                return 403, {"fout": "Alleen het hoofdaccount van dit huis kan administraties beheren."}
            if methode == "POST" and pad == "api/administraties":
                naam = (body or {}).get("naam") if isinstance(body, dict) else None
                return 200, {"id": self.nieuw(naam)}
            if len(delen) == 3 and methode == "PUT":
                aid = "" if delen[2] == "hoofd" else delen[2]
                self.wijzig(aid, body or {})
                return 200, {"ok": True}
            return 404, {"fout": "Dit adres bestaat niet."}
        except Fout as e:
            return e.status, {"fout": e.zin}


def _naam(naam) -> str:
    if not isinstance(naam, str) or not naam.strip() or len(naam.strip()) > 60 or any(ord(c) < 32 for c in naam):
        raise Fout("Geef de administratie een naam (hooguit 60 tekens).")
    return naam.strip()
