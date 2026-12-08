"""Fouten uit HA zelf, gefilterd IN het huis (0.4.34, fix-lus stap I). Alleen lezen.

Het portaal vraagt met de berichtsoort `ha_fouten` (geen data) om de reparatielijst (`repairs/list_issues`) en het
systeemlog (`system_log/list`) van HA. Die twee leesopdrachten staan op de vaste lijst van ha.py (WS_ALLE), maar NIET op
de leeslijst voor het portaal (grens.WS_LEZEN): het portaal krijgt ze nooit ruw. Deze module haalt eruit wat het
portaal mag zien en gooit de rest weg vóór het versturen. Twijfel = weglaten.

Reparatielijst (alleen wat niet weggeklikt is): domein, soort (translation_key, of anders issue_id, alleen als die
een kale naam zonder cijfers of punten is), ernst, is_fixable en de datum (geen tijd). Nooit translation_placeholders,
learn_more_url, issue_domain of data: daar kunnen namen, adressen en id's van de bewoner in staan.

Systeemlog: alleen ERROR en CRITICAL. Per regel de logger (ingekort tot integratieniveau: van
homeassistant.components.automation.<naam van de bewoner> blijft homeassistant.components.automation), het domein,
aantal, eerste en laatste keer (afgerond op de minuut), en een geschoonde foutklasse: de naam van de exceptie
(TimeoutError), of anders de eerste 80 tekens van de boodschap NA het weghalen van alles tussen aanhalingstekens,
URL's, e-mailadressen, IP- en MAC-adressen, paden, entiteit-id's, woorden met cijfers of een liggend streepje, getallen
en elk woord met een hoofdletter (namen; behalve vaste beginwoorden van HA zoals Error en Unable, BEGIN_WOORDEN). Blijft er iets
verdachts over, dan "onbekend". Nooit `source` (pad in het huis), `exception` (traceback) of de boodschap zelf.
Hooguit 30 regels per soort. Wat overblijft: een naam van de bewoner zonder hoofdletter kan erdoor; daarom gaat de
tekst alleen naar Beheer (niet naar ntfy) en nooit in een signatuur (het portaal maakt daar een vaste code van).

Rem: HA wordt hooguit één keer per 10 minuten gelezen; daartussen krijgt het portaal het vorige antwoord terug.
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timezone

from .ha import Ha

ELKE_SEC = 600         # hooguit één keer per 10 minuten HA lezen
MAX_REGELS = 30        # per soort (reparaties, systeemlog)
MAX_TEKST = 80
NIVEAUS = ("ERROR", "CRITICAL")
ERNST = ("critical", "error", "warning")

_NAAM = re.compile(r"^[a-z0-9_]{1,40}$")
_KAAL = re.compile(r"^[a-z_]{2,64}$")                    # soort van een reparatie: geen cijfers, punten of id's
_EXCEPTIE = re.compile(r"^[A-Z][A-Za-z0-9]{2,60}$")      # TimeoutError, ConnectionRefusedError, HomeAssistantError
_EXC_REGEL = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*)(?::|$)")

# Volgorde telt: eerst wat een ander patroon zou breken (URL voor pad, e-mail voor entiteit).
_SCHOON = [
    re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`|‘[^’]*’|“[^”]*”|«[^»]*»"),  # alles tussen aanhalingstekens
    re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.I),                    # URL's (ook ws://, mqtt://)
    re.compile(r"\bwww\.\S+", re.I),
    re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"),                         # e-mailadressen
    re.compile(r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.I),        # MAC-adressen
    re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"),               # IPv4 (met poort)
    re.compile(r"\b(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}\b", re.I),     # IPv6
    re.compile(r"(?:[A-Za-z]:)?[\\/][^\s,;)]*"),                       # paden (/config/..., C:\...)
    re.compile(r"\b[a-z_]+\.[a-z0-9_]+\b"),                            # entiteit-id's en andere domein.naam
    re.compile(r"\b\w*\d\w*\b"),                                       # woorden met cijfers (id's, tijden, getallen)
    re.compile(r"[<>\[\]{}()=#&%$*+|~^]"),                             # leestekens die op data wijzen
]
BEGIN_WOORDEN = frozenset({
    "Error", "Errors", "Unable", "Failed", "Failure", "Cannot", "Can't", "Could", "Couldn't", "Timeout", "Timed",
    "Invalid", "Unexpected", "Unknown", "Unhandled", "Exception", "Template", "Setup", "Setting", "Update", "Updating",
    "Connection", "Connect", "Connecting", "Login", "Authentication", "Task", "Platform", "Entity", "Integration",
    "Config", "Configuration", "Device", "Service", "Received", "Request", "Response", "Websocket", "Detected", "While",
    "Got", "No", "Not", "Missing", "Lost", "Retrying", "Disconnected", "Reconnecting", "The", "A", "An", "This",
    "Fetching", "Loading", "Saving", "Calling", "Executing", "Parsing", "Decoding", "Unsupported", "Deprecated",
    "Already", "Too", "Maximum", "Fatal", "Critical", "Warning", "Process", "Database", "Recorder", "Script",
    "Automation", "Blueprint", "Value", "Key", "Index", "Attribute", "Type", "Name", "Permission", "Access", "Action",
})
_VERDACHT = re.compile(r"[@/\\:.]{2,}|@|://|\d")


def _domein_van(naam: str) -> str | None:
    """homeassistant.components.zha.core → zha; custom_components.kia_uvo → kia_uvo; homeassistant.core → homeassistant;
    andere pakketten (zigpy.application) → het eerste deel."""
    d = naam.split(".")
    if len(d) >= 3 and d[0] == "homeassistant" and d[1] == "components":
        return d[2]
    if len(d) >= 2 and d[0] == "custom_components":
        return d[1]
    return d[0] or None


def logger(naam) -> str | None:
    """De logger ingekort tot integratieniveau, of None als er iets in staat wat geen kale naam is."""
    if not isinstance(naam, str) or not 1 <= len(naam) <= 200:
        return None
    d = naam.split(".")
    if len(d) >= 3 and d[0] == "homeassistant" and d[1] == "components":
        d = d[:3]   # ...automation.<naam van de bewoner> → ...automation
    elif d[0] == "custom_components":
        d = d[:2]
    else:
        d = d[:2]
    return ".".join(d) if all(_NAAM.match(x) for x in d) else None


def schoon_tekst(t) -> str | None:
    """Eerste 80 tekens van een boodschap zonder iets van de bewoner, of None (twijfel = weglaten)."""
    if not isinstance(t, str):
        return None
    t = t.split("\n", 1)[0][:500]
    for p in _SCHOON:
        t = p.sub(" ", t)
    # Namen: elk woord met een hoofdletter, behalve de vaste woorden waarmee HA-boodschappen beginnen ("Error",
    # "Unable", ...). Ook vooraan: een automatisering logt als "<naam van de bewoner>: Error executing script".
    # Woorden met een liggend streepje (keuken_lamp, ook call_service) zijn meestal een naam van iets in het huis: weg.
    woorden = [w for w in t.split() if "_" not in w and (not w[:1].isupper() or w.strip(",;:.!?") in BEGIN_WOORDEN)]
    t = re.sub(r"\s+([,;:!?])", r"\1", " ".join(woorden)).strip(" ,;:-")
    t = re.sub(r"[,;:]{2,}", ",", t)
    if len(t) < 4 or _VERDACHT.search(t) or not re.fullmatch(r"[A-Za-zÀ-ÿ ,;:'!?.-]+", t):
        return None
    return t[:MAX_TEKST].rstrip()


def foutklasse(e: dict) -> str:
    """De naam van de exceptie (laatste regel van de traceback), anders de geschoonde boodschap, anders "onbekend"."""
    exc = e.get("exception")
    if isinstance(exc, str) and exc.strip():
        laatste = exc.strip().splitlines()[-1].strip()
        m = _EXC_REGEL.match(laatste)
        if m:
            kort = m.group(1).rsplit(".", 1)[-1]
            if _EXCEPTIE.match(kort):
                return kort
    msg = e.get("message")
    eerste = msg[0] if isinstance(msg, list) and msg else msg
    if isinstance(eerste, str):
        m = _EXC_REGEL.match(eerste.strip())
        if m and ":" in eerste[:80]:  # "TimeoutError: ..." in de boodschap zelf
            kort = m.group(1).rsplit(".", 1)[-1]
            if _EXCEPTIE.match(kort) and kort.endswith(("Error", "Exception", "Timeout")):
                return kort
    return schoon_tekst(eerste) or "onbekend"


def _minuut(t) -> int | None:
    if isinstance(t, bool) or not isinstance(t, (int, float)) or t <= 0:
        return None
    return int(t // 60 * 60)


def _datum(t) -> str | None:
    if not isinstance(t, str):
        return None
    try:
        return datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(timezone.utc).date().isoformat()
    except ValueError:
        return None


def filter_reparaties(uit) -> list[dict]:
    issues = uit.get("issues") if isinstance(uit, dict) else None
    lijst = []
    for i in issues if isinstance(issues, list) else []:
        if not isinstance(i, dict) or i.get("ignored") or i.get("dismissed_version"):
            continue
        dom = i.get("domain")
        if not isinstance(dom, str) or not _NAAM.match(dom):
            continue
        tk, iid = i.get("translation_key"), i.get("issue_id")
        soort = tk if isinstance(tk, str) and _NAAM.match(tk) else iid if isinstance(iid, str) and _KAAL.match(iid) else "onbekend"
        ernst = i.get("severity") if i.get("severity") in ERNST else "onbekend"
        lijst.append({"domein": dom, "soort": soort, "ernst": ernst, "is_fixable": i.get("is_fixable") is True,
                      "datum": _datum(i.get("created"))})
    lijst.sort(key=lambda x: (ERNST.index(x["ernst"]) if x["ernst"] in ERNST else 9, x["domein"], x["soort"]))
    return lijst[:MAX_REGELS]


def filter_log(uit) -> list[dict]:
    lijst = []
    for e in uit if isinstance(uit, list) else []:
        if not isinstance(e, dict) or e.get("level") not in NIVEAUS:
            continue
        lg = logger(e.get("name"))
        if not lg:
            continue
        aantal = e.get("count")
        lijst.append({"niveau": e["level"], "logger": lg, "domein": _domein_van(lg), "foutklasse": foutklasse(e),
                      "aantal": aantal if isinstance(aantal, int) and not isinstance(aantal, bool) and aantal > 0 else 1,
                      "eerste": _minuut(e.get("first_occurred")), "laatste": _minuut(e.get("timestamp"))})
    lijst.sort(key=lambda x: (-x["aantal"], -(x["laatste"] or 0)))
    return lijst[:MAX_REGELS]


class HaFouten:
    """Eén per kastje: leest HA hooguit één keer per ELKE_SEC; daartussen het vorige (gefilterde) antwoord."""

    def __init__(self, klok=time.monotonic):
        self._klok = klok
        self._slot = threading.Lock()
        self._laatst: float | None = None
        self._uit: dict | None = None

    def lees(self, ha: Ha) -> dict:
        with self._slot:
            nu = self._klok()
            if self._uit is not None and self._laatst is not None and nu - self._laatst < ELKE_SEC:
                return {**self._uit, "uit_geheugen": True}
            rep, log = ha.ws([{"type": "repairs/list_issues"}, {"type": "system_log/list"}])
            uit = {"reparaties": filter_reparaties(rep) if not (isinstance(rep, dict) and "_fout" in rep) else [],
                   "systeemlog": filter_log(log) if not (isinstance(log, dict) and "_fout" in log) else [],
                   "gelezen": {"reparaties": not (isinstance(rep, dict) and "_fout" in rep),
                               "systeemlog": not (isinstance(log, dict) and "_fout" in log)},
                   "tijd": int(time.time())}
            self._laatst, self._uit = nu, uit
            return {**uit, "uit_geheugen": False}
