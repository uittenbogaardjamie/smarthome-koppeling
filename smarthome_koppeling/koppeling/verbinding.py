"""De uitgaande verbinding naar het portaal: koppelen, hallo, verzoeken uitvoeren, opnieuw verbinden.

Logt alleen soort, duur en ok/fout; nooit inhoud, sleutel of token.
"""
from __future__ import annotations

import asyncio
import base64
import importlib
import json
import logging
import random
import re
import threading
import time
import uuid
from pathlib import Path

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from . import PROTOCOL, VERSIE, administratie_paneel, ai_doorgever, grens, hafouten, huisapps, kaart, minimum, scherm, thuis, voorstel
from .ha import Ha, HaFout
from .instellingen import Instellingen
from .opslag import Opslag
from .facturen_adm import ADM_RE
from .rechten import Rechten, ha_gebruikers_lijst

log = logging.getLogger("koppeling")

MAX_BERICHT = 32 * 1024 * 1024
SCHRIJF_SOORTEN = {"bedien", "register", "schakelaar", "pas_voorstel_toe", "draai_terug", "thuis_indeling", "tegel"}
WACHT_MIN, WACHT_MAX = 2, 300
GOED_NA = 60  # een verbinding die langer open was, telt als "weer even goed"
SLEUTEL_ELKE = 12 * 3600  # kaartsleutel (besluit 170): zolang de verbinding openstaat elke 12 uur vernieuwen
MAX_OPEN_VRAGEN = 2  # chat: tegelijk lopende vragen per kastje
WACHT_VRAAG = 150  # chat: max. wachten op het portaal (s)
MAX_OPEN_APP = 4  # webapp (ontwerp §14): tegelijk lopende verzoeken naar het portaal
WACHT_APP = 170  # webapp: max. wachten (een vraag aan de assistent kan lang duren)
FACTUREN_OPNIEUW_SEC = 60  # Facturen: na een mislukte lading pas zo lang later opnieuw proberen
# Facturen op de website (0.4.25): de bestanden van het scherm die het portaal mag ophalen (niets geheims).
FACTUREN_BESTANDEN = {"index.html": "text/html; charset=utf-8", "app.js": "text/javascript; charset=utf-8",
                      "app.css": "text/css; charset=utf-8", "icoon.svg": "image/svg+xml"}


def wacht_na_verbinding(duur: float | None, wacht: float, kort: int) -> tuple[float, int]:
    """Nieuwe (wacht, kort) na een sessie. duur = hoe lang de verbinding open was na 'welkom' (None: geen welkom,
    dan loopt de wachttijd gewoon verder op).

    Een verbinding die echt werkte, begint de wachttijd opnieuw bij 2 s, ook als hij kort was (bijv. het portaal
    herstartte na een update). Zo blijft een oude, hoge wachttijd van vóór die verbinding niet hangen. Maar een rij
    korte verbindingen achter elkaar (twee kastjes met dezelfde sleutel, of een portaal dat steeds sluit) loopt wél op:
    2, 4, 8 … s, zodat de add-on het portaal niet blijft bestoken. Na een lange verbinding (> 60 s) telt dat opnieuw."""
    if duur is None:
        return wacht, kort
    if duur > GOED_NA:
        return WACHT_MIN, 0
    kort += 1
    return min(WACHT_MIN * 2 ** (kort - 1), WACHT_MAX), kort


class Koppeling:
    def __init__(self, inst: Instellingen):
        self.inst = inst
        self.ha = Ha(inst)
        self.opslag = Opslag(inst.data)
        self.taken: set[asyncio.Task] = set()
        self.werk = asyncio.Semaphore(8)
        self.ws_nu = None  # de huidige verbinding (None als er geen is)
        self.welkom_op: float | None = None  # wanneer de huidige sessie 'welkom' kreeg
        self.vragen: dict[str, asyncio.Future] = {}  # chat (ontwerp §12): vraag-id -> antwoord van het portaal
        self.rechten = Rechten(self.opslag, inst)  # ontwerp §14: alleen hier, alleen in HA te wijzigen
        self.apps: dict[str, asyncio.Future] = {}  # webapp (ontwerp §14): verzoek-id -> antwoord van het portaal
        self.scherm = scherm.Scherm(self.opslag)  # 0.4.19: alleen ondertekende schermcode in het menu-item
        self._scherm_gemeld: set[tuple[str, object]] = set()
        self._facturen = None  # de module (facturen.api.Facturen), lui geladen; gedeeld door chat.py en het portaal
        self._facturen_niet_voor = 0.0  # na een mislukte lading: niet eerder opnieuw proberen
        self._facturen_slot = threading.Lock()
        self._facturen_adm = None  # facturen_adm.Administraties (0.4.58: meer administraties per huis)
        self.ha_fouten = hafouten.HaFouten()  # 0.4.34: fouten uit HA, gefilterd in het huis, hooguit 1x per 10 min

    # ---------------- rechten (ontwerp §14)
    async def stuur_rechten(self) -> None:
        """Na een wijziging op het Rechten-scherm: meteen doorgeven aan het portaal (als er verbinding is)."""
        ws = self.ws_nu
        if ws is None:
            return
        try:
            await ws.send(json.dumps({"type": "rechten", "rechten": self.rechten.voor_portaal()}, ensure_ascii=False))
        except ConnectionClosed:
            pass

    # ---------------- schermcode van het portaal (scherm.py)
    def scherm_waarschuw(self, soort: str, nummer=None) -> None:
        """Eén waarschuwing per soort fout en nummer (niet bij elk verzoek); nooit inhoud."""
        sleutel = (soort, nummer if type(nummer) is int else None)
        if sleutel in self._scherm_gemeld:
            return
        if len(self._scherm_gemeld) > 200:  # een portaal dat steeds andere nummers stuurt: het log niet laten vollopen
            self._scherm_gemeld.clear()
        self._scherm_gemeld.add(sleutel)
        log.warning("scherm: %s (uitgave %s); het menu-item toont alleen Rechten tot er een geldige uitgave is",
                    soort, sleutel[1] if sleutel[1] is not None else "?")

    def neem_scherm(self, m) -> bool:
        """Manifest van het portaal aanbieden (uit 'welkom' of bij een schermbestand). Fout: loggen, niets aannemen."""
        try:
            self.scherm.neem(m)
            return True
        except (grens.Ongeldig, grens.Geweigerd) as e:
            self.scherm_waarschuw(f"manifest niet aangenomen: {e}", m.get("nummer") if isinstance(m, dict) else None)
        except OSError as e:  # scherm.json niet te schrijven: dan ook niet aannemen (anders kan het nummer terug)
            log.warning("scherm: hoogste nummer niet bewaard (%s)", type(e).__name__)
        return False

    # ---------------- Facturen (0.4.23): slot open of dicht; alleen het portaal zet het, het kastje onthoudt het
    def facturen_open(self) -> bool:
        try:
            return self.opslag.facturen_open()
        except Exception:  # noqa: BLE001 - nooit de koppeling breken; niet te lezen = dicht
            return False

    def facturen_adm(self):
        """De administraties van dit huis (facturen_adm.py): de hoofdadministratie (map facturen, wachtwoord uit de
        optie) en eventuele extra administraties."""
        if self._facturen_adm is None:
            from . import facturen_adm
            self._facturen_adm = facturen_adm.Administraties(
                Path(self.inst.data), lambda: getattr(self.inst, "facturen_mail_wachtwoord", "") or "", __package__,
                lambda: getattr(self.inst, "facturen_extra_wachtwoorden", None) or {})
        return self._facturen_adm

    def facturen_module(self, adm: str = ""):
        """In een werkthread: de module van deze administratie ("" = de hoofdadministratie), of None als hij (nu) niet
        te laden is (dan pas na 60 s opnieuw proberen) of niet bestaat. Elke fout hier betekent alleen: Facturen weg;
        de rest van de koppeling werkt door."""
        if not adm and self._facturen is not None:
            return self._facturen
        with self._facturen_slot:
            if not adm and self._facturen is not None:
                return self._facturen
            if time.monotonic() < self._facturen_niet_voor:
                return None
            try:
                mod = self.facturen_adm().module(adm)
            except Exception as e:  # noqa: BLE001 - ook ImportError/SyntaxError
                self._facturen_niet_voor = time.monotonic() + FACTUREN_OPNIEUW_SEC
                log.warning("facturen: niet beschikbaar (%s)", type(e).__name__)
                return None
            if not adm:
                self._facturen = mod
                log.info("facturen: module geladen")
            return mod

    def _facturen_verzoek(self, soort: str, data: dict):
        """Facturen via het portaal (0.4.25, de website): het portaal laat alleen het hoofdaccount van dit huis door
        (wie in HA mag, bepaalt chat.py). Hier: slot open, vaste vorm, en dezelfde module als in HA. Het antwoord gaat
        alleen terug naar het portaal en wordt hier niet bewaard (geen schrijfsoort) en niet gelogd."""
        if not self.facturen_open():
            raise grens.Geweigerd("Facturen staat voor dit huis niet open.")
        # 0.4.58: meer administraties. Het portaal stuurt `administratie` en `door` ({email, hoofd}) alleen mee als
        # het om een extra administratie of om api/administraties gaat; zonder blijft alles zoals het was.
        data = dict(data)
        adm, door = data.pop("administratie", ""), data.pop("door", None)
        if not isinstance(adm, str) or (adm and not ADM_RE.match(adm)):
            raise grens.Ongeldig("ongeldige administratie")
        if door is not None and (not isinstance(door, dict) or not set(door) <= {"email", "hoofd"}
                                 or not isinstance(door.get("email", ""), str) or type(door.get("hoofd", False)) is not bool):
            raise grens.Ongeldig("ongeldig verzoek")
        email = (door or {}).get("email") or None
        hoofd = door.get("hoofd", False) if door is not None else True  # zonder `door`: het hoofdaccount, zoals altijd
        pad = data.get("pad")
        if soort == "facturen" and isinstance(pad, str) and (pad == "api/administraties"
                                                            or pad.startswith("api/administraties/")):
            body = data.get("body")
            if (not set(data) <= {"methode", "pad", "query", "body"} or len(pad) > 200
                    or (body is not None and not isinstance(body, dict))):
                raise grens.Ongeldig("ongeldig facturenverzoek")
            status, inhoud = self.facturen_adm().beheer_verzoek(data.get("methode"), pad, body, email=email,
                                                                hoofd=hoofd, mag_hoofd=hoofd)
            return {"status": status, "inhoud": inhoud}
        if soort != "facturen_bestand" and not self.facturen_adm().mag(adm, email=email, hoofd=hoofd):
            raise grens.Geweigerd("Bij deze administratie mag je niet.")
        if soort == "facturen_bestand":
            naam = data.get("naam")
            if set(data) != {"naam"} or naam not in FACTUREN_BESTANDEN:
                raise grens.Ongeldig("onbekend bestand")
            b = (Path(__file__).parent / "static" / "facturen" / naam).read_bytes()
            return {"soort": FACTUREN_BESTANDEN[naam], "inhoud": base64.b64encode(b).decode("ascii")}
        mod = self.facturen_module(adm)
        if mod is None:
            raise grens.Geweigerd("Deze administratie bestaat niet." if adm else "Facturen is nu niet beschikbaar.")
        if soort == "facturen_pdf":
            fid, concept = data.get("id"), data.get("concept")  # concept (0.4.44): voorbeeld van "Klopt dit?"
            oid = data.get("offerte")  # 0.4.56: offerte (Administratie)
            if set(data) == {"offerte"}:
                if type(oid) is not int or not 0 < oid < 10 ** 12:
                    raise grens.Ongeldig("offerte moet een getal zijn")
            elif set(data) == {"concept"}:
                if not isinstance(concept, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", concept):
                    raise grens.Ongeldig("ongeldig concept")
            elif set(data) != {"id"} or type(fid) is not int or not 0 < fid < 10 ** 12:
                raise grens.Ongeldig("id moet een getal zijn")
            try:
                inhoud, naam = (mod.offerte_pdf(oid) if oid is not None else
                                mod.concept_pdf(concept) if concept is not None else mod.pdf_voor(fid))
            except Exception as e:  # noqa: BLE001 - api.Fout heeft een nette zin en status
                status, zin = getattr(e, "status", None), getattr(e, "zin", None)
                if type(status) is int and isinstance(zin, str):
                    return {"status": status, "fout": zin}
                raise
            return {"status": 200, "naam": re.sub(r"[^0-9A-Za-z._-]", "", naam)[:40] or "factuur.pdf",
                    "inhoud": base64.b64encode(inhoud).decode("ascii")}
        methode, pad, query, body = data.get("methode"), data.get("pad"), data.get("query", ""), data.get("body")
        if (not set(data) <= {"methode", "pad", "query", "body"} or methode not in ("GET", "POST", "PUT", "DELETE")
                or not isinstance(pad, str) or not pad.startswith("api/") or len(pad) > 200 or pad == "api/stand"
                or not isinstance(query, str) or len(query) > 400 or (body is not None and not isinstance(body, dict))):
            raise grens.Ongeldig("ongeldig facturenverzoek")
        status, inhoud = mod.verwerk(methode, pad, query, body)
        return {"status": status, "inhoud": inhoud}

    def neem_facturen(self, waarde) -> None:
        """Stand van het portaal (uit 'welkom' of het antwoord op GET /). Alleen true/false telt; ontbreekt het veld of
        is het iets anders, dan verandert er niets. Bewaard in facturen_slot.json, dus ook na een herstart en als het
        portaal even weg is."""
        if type(waarde) is not bool:
            return
        try:
            if self.opslag.facturen_open() == waarde:
                return
            self.opslag.bewaar_facturen_open(waarde)
            log.info("facturen: %s (stand van het portaal)", "open" if waarde else "dicht")
            if self.ws_nu is not None:  # 0.4.58: het item in de zijbalk volgt de stand (bij welkom gebeurt dat daar)
                try:
                    asyncio.get_running_loop().create_task(self._administratie_paneel())
                except RuntimeError:
                    pass
        except Exception as e:  # noqa: BLE001 - nooit de koppeling breken
            log.warning("facturen: stand niet bewaard (%s)", type(e).__name__)

    # ---------------- Administratie op het web (14-12, Jamie: "moet aan elkaar vast")
    def administratie_extern(self) -> bool:
        """Toont het scherm Administratie de web-Administratie van dit huis (via het portaal) in plaats van de eigen
        gegevens op het kastje? Alleen het portaal zet dit (welkom of GET /); de eigen gegevens blijven gewoon staan."""
        try:
            return self.opslag.administratie_extern()
        except Exception:  # noqa: BLE001 - niet te lezen: gewoon lokaal
            return False

    def neem_administratie_extern(self, waarde) -> None:
        if type(waarde) is not bool:
            return
        try:
            if self.opslag.administratie_extern() != waarde:
                self.opslag.bewaar_administratie_extern(waarde)
                log.info("administratie: %s (stand van het portaal)", "op het web" if waarde else "op het kastje")
        except Exception as e:  # noqa: BLE001 - nooit de koppeling breken
            log.warning("administratie: stand niet bewaard (%s)", type(e).__name__)

    async def administratie(self, data: dict) -> dict:
        """Eén verzoek naar de web-Administratie via het portaal. -> {status, inhoud} of {status, pdf, naam}."""
        ws = self.ws_nu
        if ws is None:
            return {"status": 503, "inhoud": {"fout": "Het kastje heeft nu geen verbinding met het portaal. Probeer het zo nog eens."}}
        if len(self.apps) >= MAX_OPEN_APP * 2:
            return {"status": 429, "inhoud": {"fout": "Even geduld: er lopen al een paar verzoeken."}}
        vid = uuid.uuid4().hex
        f = asyncio.get_running_loop().create_future()
        self.apps[vid] = f
        try:
            await ws.send(json.dumps({"type": "administratie", "id": vid, **data}, ensure_ascii=False))
            b = await asyncio.wait_for(f, WACHT_APP)
        except ConnectionClosed:
            return {"status": 503, "inhoud": {"fout": "De verbinding met het portaal viel weg. Probeer het nog eens."}}
        except asyncio.TimeoutError:
            return {"status": 504, "inhoud": {"fout": "Het portaal gaf geen antwoord op tijd. Probeer het nog eens."}}
        finally:
            self.apps.pop(vid, None)
        status = b.get("status") if isinstance(b.get("status"), int) else 502
        return {"status": status, "inhoud": b.get("inhoud"), "pdf": b.get("pdf"), "naam": b.get("naam")}

    # ---------------- webapp: een verzoek van het scherm in HA naar het portaal (ontwerp §14)
    async def app(self, data: dict) -> dict:
        ws = self.ws_nu
        if ws is None:
            return {"status": 503, "soort": "application/json",
                    "inhoud": json.dumps({"detail": "Het kastje heeft nu geen verbinding met het portaal."})}
        if len(self.apps) >= MAX_OPEN_APP:
            return {"status": 429, "soort": "application/json",
                    "inhoud": json.dumps({"detail": "Even geduld: er lopen al een paar verzoeken."})}
        vid = uuid.uuid4().hex
        f = asyncio.get_running_loop().create_future()
        self.apps[vid] = f
        try:
            await ws.send(json.dumps({"type": "app", "id": vid, **data}, ensure_ascii=False))
            b = await asyncio.wait_for(f, WACHT_APP)
        except ConnectionClosed:
            return {"status": 503, "soort": "application/json",
                    "inhoud": json.dumps({"detail": "De verbinding met het portaal viel weg."})}
        except asyncio.TimeoutError:
            return {"status": 504, "soort": "application/json",
                    "inhoud": json.dumps({"detail": "Het portaal gaf geen antwoord op tijd."})}
        finally:
            self.apps.pop(vid, None)
        status = b.get("status") if isinstance(b.get("status"), int) else 502
        return {"status": status, "soort": str(b.get("soort") or "application/octet-stream")[:100],
                "inhoud": b.get("inhoud") if isinstance(b.get("inhoud"), str) else "", "scherm": b.get("scherm"),
                "facturen": b.get("facturen")}

    # ---------------- AI voor de apps-add-on (0.4.73, ai_doorgever.py): via het portaal, de sleutel staat daar
    async def ai(self, data: dict) -> dict:
        """Eén Claude-verzoek van de apps naar het portaal. -> {status, body (base64)}; fouten in Anthropic-vorm."""
        ws = self.ws_nu
        if ws is None:
            return ai_doorgever.fout(503, "api_error", "Het kastje heeft nu geen verbinding met het portaal.")
        if len(self.apps) >= MAX_OPEN_APP * 2:
            return ai_doorgever.fout(429, "rate_limit_error", "Even geduld: er lopen al een paar verzoeken.")
        vid = uuid.uuid4().hex
        f = asyncio.get_running_loop().create_future()
        self.apps[vid] = f
        try:
            await ws.send(json.dumps({"type": "ai", "id": vid, **data}, ensure_ascii=False))
            b = await asyncio.wait_for(f, ai_doorgever.WACHT)
        except ConnectionClosed:
            return ai_doorgever.fout(503, "api_error", "De verbinding met het portaal viel weg.")
        except asyncio.TimeoutError:
            return ai_doorgever.fout(504, "api_error", "Het portaal gaf geen antwoord op tijd.")
        finally:
            self.apps.pop(vid, None)
        status = b.get("status") if isinstance(b.get("status"), int) else 502
        body = b.get("body") if isinstance(b.get("body"), str) else ""
        return {"status": status, "body": body}

    # ---------------- chat: vraag van een bewoner naar het portaal (ontwerp §12)
    async def vraag(self, data: dict) -> dict:
        """Stuurt een vraag uit het menu-item Assistent naar het portaal en wacht op het antwoord."""
        ws = self.ws_nu
        if ws is None:
            return {"ok": False, "code": "offline",
                    "melding": "Het kastje heeft nu geen verbinding met het portaal. Probeer het zo nog eens."}
        if len(self.vragen) >= MAX_OPEN_VRAGEN:
            return {"ok": False, "code": "druk", "melding": "Er loopt al een vraag. Wacht even op het antwoord."}
        vid = uuid.uuid4().hex
        f = asyncio.get_running_loop().create_future()
        self.vragen[vid] = f
        try:
            await ws.send(json.dumps({"type": "vraag", "id": vid, **data}, ensure_ascii=False))
            b = await asyncio.wait_for(f, WACHT_VRAAG)
        except ConnectionClosed:
            return {"ok": False, "code": "offline", "melding": "De verbinding met het portaal viel weg. Probeer het opnieuw."}
        except asyncio.TimeoutError:
            return {"ok": False, "code": "timeout", "melding": "Het portaal gaf geen antwoord op tijd. Probeer het opnieuw."}
        finally:
            self.vragen.pop(vid, None)
        if not b.get("ok"):
            return {"ok": False, "code": str(b.get("code") or "fout")[:30],
                    "melding": str(b.get("melding") or "Er ging iets mis in het portaal.")[:500]}
        uit = {"ok": True, "antwoord": str(b.get("antwoord") or "")[:20000], "status": str(b.get("status") or "")[:20],
               "gesprek": b.get("gesprek") if isinstance(b.get("gesprek"), int) else None}
        v = b.get("voorstel")
        if isinstance(v, dict) and isinstance(v.get("id"), int):
            uit["voorstel"] = {"id": v["id"], "titel": str(v.get("titel") or "")[:200],
                               "uitleg": str(v.get("uitleg") or "")[:1000], "risico": str(v.get("risico") or "")[:20],
                               "status": str(v.get("status") or "")[:20], "link": f"/#voorstel-{v['id']}"}
        return uit

    def _vragen_weg(self) -> None:
        for f in list(self.vragen.values()) + list(self.apps.values()):
            if not f.done():
                f.set_exception(ConnectionClosed(None, None))

    # ---------------- uitvoeren
    def _voer_uit(self, soort: str, data: dict):
        h, i, o = self.ha, self.inst, self.opslag
        if soort == "lees_rest":
            return grens.lees_rest(h, data)
        if soort == "lees_ws":
            return grens.lees_ws(h, data)
        if soort == "bedien":
            return grens.bedien(h, i, o, data)
        if soort == "register":
            return grens.register(h, i, o, data)
        if soort == "schakelaar":
            return grens.schakelaar(h, i, o, data)
        if soort == "pas_voorstel_toe":
            return voorstel.pas_toe(h, i, o, data)
        if soort == "draai_terug":
            return voorstel.draai_terug(h, i, o, data)
        if soort == "kaart":
            return kaart.installeer(h, i, data)
        if soort == "thuis_indeling":
            return thuis.indeling(h, i, o, data)
        if soort == "tegel":
            return thuis.tegel(h, i, o, data)
        if soort == "thuis_stand":  # lezen: het oordeel van nu (na een rechtenwijziging in HA), 0.4.18
            if data:
                raise grens.Ongeldig("thuis_stand heeft geen data")
            return thuis.stand_vol(o)
        # Lezen voor het detailvenster van de app (0.4.22): alleen wat op een aanvaarde tegel staat (thuis.py).
        # Geen schrijfsoort; de log hieronder noemt alleen soort, duur en ok/fout, nooit afspraken of plaatjes.
        if soort == "thuis_plaatje":
            return thuis.plaatje(h, o, data)
        if soort == "thuis_agenda":
            return thuis.agenda(h, o, data)
        if soort == "ha_fouten":  # lezen (0.4.34, fix-lus stap I): alleen wat hafouten.py doorlaat, nooit ruw
            if data:
                raise grens.Ongeldig("ha_fouten heeft geen data")
            return self.ha_fouten.lees(h)
        if soort == "huisapps":  # 0.4.71: de apps van dit kastje van buitenaf (huisapps.py); niets bewaard of gelogd
            return huisapps.verzoek(data)
        if soort in ("facturen", "facturen_pdf", "facturen_bestand"):  # 0.4.25: Facturen op de website
            return self._facturen_verzoek(soort, data)
        if soort == "status":
            return {"versie": VERSIE, "protocol": PROTOCOL, "grenzen": i.grenzen(), "rechten": self.rechten.voor_portaal(),
                    "kaart": self._kaart_stand(), "thuis": thuis.stand(o), "scherm": self.scherm.stand(),
                    **voorstel.status(o)}
        raise grens.Ongeldig(f"onbekende soort: {soort}")

    def _kaart_stand(self) -> dict | None:
        """Voor 'hallo'/'status': None = deze add-on kan geen kaart neerzetten; anders de versie die er staat."""
        return None if self.inst.ha_config is None else {"versie": kaart.geinstalleerd(self.inst)}

    def antwoord(self, vid: str, soort: str, data) -> dict:
        start = time.monotonic()
        if soort in SCHRIJF_SOORTEN:
            eerder = self.opslag.eerder_antwoord(vid)
            if eerder:
                log.info("verzoek %s %s: herhaald id, eerder antwoord teruggestuurd", soort, vid[:8])
                return {**eerder, "herhaald": True}
        try:
            if not isinstance(data, dict):
                raise grens.Ongeldig("data moet een object zijn")
            uit = {"type": "antwoord", "id": vid, "ok": True, "resultaat": self._voer_uit(soort, data)}
        except (grens.Geweigerd, grens.Ongeldig, HaFout) as e:
            uit = {"type": "antwoord", "id": vid, "ok": False, "fout": {"code": e.code, "melding": str(e)[:500]}}
        except Exception as e:  # programmeerfout: niets lekken, wel melden
            log.exception("verzoek %s: onverwachte fout", soort)
            uit = {"type": "antwoord", "id": vid, "ok": False, "fout": {"code": "onbekend", "melding": type(e).__name__}}
        duur = int((time.monotonic() - start) * 1000)
        log.info("verzoek %-16s %s ms %s", soort, duur, "ok" if uit["ok"] else f"fout ({uit['fout']['code']})")
        if soort in SCHRIJF_SOORTEN:
            self.opslag.bewaar_antwoord(vid, uit)
        return uit

    async def _behandel(self, ws, bericht: dict) -> None:
        vid, soort = str(bericht.get("id") or ""), str(bericht.get("soort") or "")
        if not vid or len(vid) > 64:
            return
        async with self.werk:
            uit = await asyncio.to_thread(self.antwoord, vid, soort, bericht.get("data"))
        try:
            await ws.send(json.dumps(uit, ensure_ascii=False))
            return
        except ConnectionClosed:
            pass
        if soort not in SCHRIJF_SOORTEN:
            return
        # Verbinding viel weg tijdens het uitvoeren: via de nieuwe verbinding melden, of bewaren tot die er is.
        u = {"type": "uitkomst", "id": vid, "soort": soort, "antwoord": uit}
        if self.ws_nu is not None and self.ws_nu is not ws:
            try:
                await self.ws_nu.send(json.dumps(u, ensure_ascii=False))
                log.info("verzoek %s %s: uitkomst via de nieuwe verbinding nagestuurd", soort, vid[:8])
                return
            except ConnectionClosed:
                pass
        self.opslag.voeg_uitkomst_toe(u)
        log.info("verzoek %s %s: verbinding weg, uitkomst bewaard voor later", soort, vid[:8])

    # ---------------- verbinding
    def _verbind(self):
        return connect(self.inst.portaal_url, open_timeout=15, ping_interval=30, ping_timeout=20,
                       max_size=MAX_BERICHT, close_timeout=5)

    def _ha_versie(self) -> str | None:
        try:
            (cfg,) = self.ha.ws([{"type": "get_config"}])
            return (cfg or {}).get("version")
        except HaFout:
            return None

    async def koppel(self) -> bool:
        code = self.inst.koppelcode
        log.info("koppelen met de koppelcode uit de opties…")
        async with self._verbind() as ws:
            await ws.send(json.dumps({"type": "koppel", "code": code, "protocol": PROTOCOL, "versie": VERSIE,
                                      "ha_versie": await asyncio.to_thread(self._ha_versie)}))
            antw = json.loads(await asyncio.wait_for(ws.recv(), 15))
        if antw.get("type") == "gekoppeld" and antw.get("huis") and antw.get("sleutel"):
            self.opslag.bewaar_koppeling(str(antw["huis"]), str(antw["sleutel"]), code)
            log.info("gekoppeld als huis %s", antw["huis"])
            return True
        self.opslag.code_mislukt(code, zet=True)
        log.warning("koppelcode geweigerd door het portaal: %s. Vul een nieuwe code in en start de add-on opnieuw.",
                    str(antw.get("reden") or "onbekend")[:100])
        return False

    def moet_koppelen(self) -> bool:
        code = self.inst.koppelcode
        if not code:
            return False
        return not self.opslag.code_gebruikt(code) and not self.opslag.code_mislukt(code)

    async def sessie(self, k: dict) -> str:
        """Eén verbinding. Geeft 'geweigerd' terug als het portaal de sleutel niet (meer) kent."""
        async with self._verbind() as ws:
            await ws.send(json.dumps({"type": "hallo", "huis": k["huis"], "sleutel": k["sleutel"], "protocol": PROTOCOL,
                                      "versie": VERSIE, "ha_versie": await asyncio.to_thread(self._ha_versie),
                                      "grenzen": self.inst.grenzen(), "rechten": self.rechten.voor_portaal(),
                                      "kaart": await asyncio.to_thread(self._kaart_stand),
                                      "thuis": thuis.stand(self.opslag), "scherm": self.scherm.stand()}))
            antw = json.loads(await asyncio.wait_for(ws.recv(), 15))
            if antw.get("type") != "welkom":
                log.warning("portaal weigert deze koppeling (%s); een nieuwe koppelcode is nodig",
                            str(antw.get("reden") or "onbekend")[:100])
                return "geweigerd"
            log.info("verbonden met het portaal als huis %s", k["huis"])
            if antw.get("scherm") is not None:  # een oud portaal stuurt het niet: dan blijft wat er geldt
                self.neem_scherm(antw["scherm"])
            if "facturen" in antw:  # ontbreekt het (oud portaal): de bewaarde stand blijft
                self.neem_facturen(antw["facturen"])
            if "administratie_extern" in antw:  # 14-12
                self.neem_administratie_extern(antw["administratie_extern"])
            asyncio.create_task(self._administratie_paneel())
            self.welkom_op = time.monotonic()
            self.ws_nu = ws
            dagen = antw.get("kaart_sleutel_dagen")
            sleutel = asyncio.create_task(self._sleutel_lus(dagen)) if isinstance(dagen, int) else None
            try:
                await self._lus(ws)
            finally:
                self.ws_nu = None
                self._vragen_weg()
                if sleutel is not None:
                    sleutel.cancel()
            return "dicht"

    async def _administratie_paneel(self) -> None:
        """Item "Jouw slimme administratie" in de zijbalk van HA, volgens de stand van Facturen (0.4.58)."""
        try:
            open_ = self.opslag.facturen_open()
            uit = await asyncio.to_thread(administratie_paneel.zorg, self.ha, self.inst, open_)
            log.info("administratie in de zijbalk: %s", uit)
        except Exception as e:  # noqa: BLE001 - nooit de koppeling breken
            log.warning("administratie in de zijbalk: niet gelukt (%s)", type(e).__name__)

    async def _sleutel_lus(self, dagen: int) -> None:
        """Kaartsleutel vernieuwen: meteen en daarna elke 12 uur, zolang deze verbinding openstaat."""
        while True:
            try:
                tot = await asyncio.to_thread(kaart.zet_sleutel, self.inst, dagen)
                if tot:
                    log.info("kaartsleutel vernieuwd (geldig tot %s)", tot)
            except OSError as e:
                log.warning("kaartsleutel niet geschreven: %s", type(e).__name__)
            await asyncio.sleep(SLEUTEL_ELKE)

    async def _lus(self, ws) -> None:
        for u in self.opslag.open_uitkomsten():
            await ws.send(json.dumps(u, ensure_ascii=False))
            self.opslag.wis_uitkomst(u["id"])
            log.info("uitkomst van een eerder verzoek (%s) nagestuurd", u.get("soort"))
        async for ruw in ws:
            try:
                bericht = json.loads(ruw)
            except ValueError:
                continue
            if not isinstance(bericht, dict):
                continue
            if bericht.get("type") == "verzoek":
                t = asyncio.create_task(self._behandel(ws, bericht))
                self.taken.add(t)
                t.add_done_callback(self.taken.discard)
            elif bericht.get("type") == "vraag_antwoord":
                f = self.vragen.get(str(bericht.get("id") or ""))
                if f is not None and not f.done():
                    f.set_result(bericht)
            elif bericht.get("type") in ("app_antwoord", "administratie_antwoord", "ai_antwoord"):
                f = self.apps.get(str(bericht.get("id") or ""))
                if f is not None and not f.done():
                    f.set_result(bericht)

    async def _minimum_lus(self) -> None:
        """Minimumbewaker (minimum.py): elke 30 s, ook zonder portaal. Een fout stopt de lus nooit."""
        b = minimum.Bewaker(self.ha, self.inst, self.opslag)
        while True:
            await asyncio.sleep(minimum.ELKE)
            try:
                await asyncio.to_thread(b.ronde)
            except HaFout as e:
                log.debug("minimum: ronde overgeslagen: %s", e)
            except Exception:  # noqa: BLE001 - de bewaker mag de koppeling nooit laten vallen
                log.exception("minimum: onverwachte fout")

    async def draai(self) -> None:
        log.info("Smarthome-koppeling %s (protocol %s) start; grenzen: %s", VERSIE, PROTOCOL, self.inst.grenzen())
        try:  # eenmalig: rechten.json maken (oude helpers overnemen als ze er zijn, anders alles uit)
            (states,) = await asyncio.to_thread(self.ha.ws, [{"type": "get_states"}])
            if self.rechten.migreer({s["entity_id"]: s for s in states or []}):
                log.info("rechten.json aangemaakt: %s", self.rechten.stand()["huis"])
        except HaFout:
            # HA (nog) niet bereikbaar: geen rechten.json maken; tot de volgende start geldt "alles uit" (veilig).
            log.warning("rechten: HA niet bereikbaar bij de start; overname van de oude helpers volgt bij de volgende start")
        try:  # technische accounts (MQTT e.d.) meteen herkennen, zodat ze vanaf de start geen toegang hebben
            (users,) = await asyncio.to_thread(self.ha.ws, [{"type": "config/auth/list"}])
            self.rechten.zet_technisch(ha_gebruikers_lijst(users))
        except HaFout:
            pass
        try:  # Thuis-scherm gekeurd met oudere regels (vóór 0.4.22)? Dan nu opnieuw, vóór hallo (thuis.bij_regels)
            await asyncio.to_thread(thuis.bij_regels, self.ha, self.inst, self.opslag)
        except HaFout:
            log.warning("thuis: opnieuw keuren met de nieuwe regels lukt nu niet (HA niet bereikbaar); volgt bij de eerste tik")
        except Exception:  # noqa: BLE001 - mag de start nooit tegenhouden
            log.exception("thuis: opnieuw keuren met de nieuwe regels mislukt")
        herstel = await asyncio.to_thread(voorstel.herstel_onderbroken, self.ha, self.inst, self.opslag)
        bewaker = asyncio.create_task(self._minimum_lus())  # draait los van de verbinding met het portaal
        self.taken.add(bewaker)
        for r in herstel:
            log.warning("voorstel %s was onderbroken: %s", r.get("voorstel_id"), r.get("status"))
            self.opslag.voeg_uitkomst_toe({"type": "uitkomst", "id": f"herstel-{r.get('voorstel_id')}",
                                           "soort": "herstel", "antwoord": {"ok": True, "resultaat": r}})
        wacht, kort = WACHT_MIN, 0
        while True:
            reden = ""
            self.welkom_op = None
            try:
                if self.moet_koppelen():
                    if await self.koppel():
                        wacht = WACHT_MIN
                        continue
                    reden, wacht = "koppelcode geweigerd", 3600
                elif not self.opslag.koppeling():
                    reden, wacht = "nog niet gekoppeld: vul een koppelcode in bij de opties", 3600
                else:
                    uitkomst = await self.sessie(self.opslag.koppeling())
                    if uitkomst == "geweigerd":
                        reden, wacht = "koppeling geweigerd", 3600
                    else:
                        reden = "verbinding gesloten door het portaal"
            except ConnectionClosed as e:
                code = e.rcvd.code if e.rcvd else None
                if code == 4002:
                    log.warning("het portaal kreeg een nieuwere verbinding met dezelfde sleutel. Draait er een tweede "
                                "kastje met deze koppeling (bijv. een teruggezette backup)? Zet er één uit.")
                reden = f"verbinding verbroken (code {code})"
            except (OSError, InvalidHandshake, InvalidURI, asyncio.TimeoutError, ValueError) as e:
                reden = f"portaal niet bereikbaar ({type(e).__name__})"
            if self.welkom_op is not None:  # de verbinding werkte: wachttijd opnieuw (zie wacht_na_verbinding)
                wacht, kort = wacht_na_verbinding(time.monotonic() - self.welkom_op, wacht, kort)
            pauze = wacht * random.uniform(0.8, 1.2)
            log.info("%s; opnieuw over %.0f s", reden, pauze)
            await asyncio.sleep(pauze)
            if wacht < 3600:
                wacht = min(wacht * 2, WACHT_MAX)
