"""Lokale HA-client van de add-on (REST + websocket, synchroon; draait in een werkthread).

Ook hier een vaste lijst: alleen de routes en websocket-opdrachten die de add-on ooit gebruikt. Wat het portaal mag,
bepaalt grens.py/voorstel.py; deze lijst is de laatste vangrail tegen een fout in die modules. `supervisor/api`,
`auth/*`, herstarten en de rest kunnen hier nooit doorheen.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from websockets.sync.client import connect

from .instellingen import Instellingen, OptieFout

REST_LEZEN = ("/api/states", "/api/config", "/api/logbook/", "/api/history/period/")
REST_CONFIG = re.compile(r"^/api/config/(automation|scene|script)/config/[a-z0-9_]{1,64}$")
# Helpers via de wizard van HA (alleen voor een lampgroep, voorstel._schrijf): starten alleen voor deze twee soorten,
# vervolgstappen alleen in een wizard die deze add-on zelf startte, en een helper weghalen (voorstel.py controleert dat
# het er een is die de add-on zelf maakte).
REST_FLOW = "/api/config/config_entries/flow"
REST_FLOW_STAP = re.compile(r"^/api/config/config_entries/flow/([0-9A-Za-z]{20,40})$")
REST_ENTRY = re.compile(r"^/api/config/config_entries/entry/[0-9A-Za-z]{20,40}$")
FLOW_SOORTEN = frozenset({"group", "switch_as_x"})
# Opties van een bestaande lampgroep wijzigen (andere lampen erin; 0.4.13). Starten mag alleen voor een helper-id;
# voorstel.py controleert vooraf dat het een lampgroep-helper (platform group) is. Vervolgstap alleen in een eigen wizard.
REST_OPTIES = "/api/config/config_entries/options/flow"
REST_OPTIES_STAP = re.compile(r"^/api/config/config_entries/options/flow/([0-9A-Za-z]{20,40})$")
ENTRY_ID = re.compile(r"^[0-9A-Za-z]{20,40}$")

WS_ALLE = frozenset({
    # lezen
    "get_states", "get_config", "get_services", "validate_config", "search/related",
    "config/area_registry/list", "config/device_registry/list", "config/entity_registry/list",
    "lovelace/config", "lovelace/dashboards/list", "automation/config", "config/auth/list",
    # schrijven (alleen via grens.py / voorstel.py)
    "config/area_registry/create", "config/area_registry/delete",
    "config/device_registry/update", "config/entity_registry/update",
    "lovelace/config/save", "call_service",
    "lovelace/dashboards/create", "lovelace/dashboards/delete",  # alleen nieuw/eigen dashboard (voorstel._schrijf)
    "lovelace/resources", "lovelace/resources/create", "lovelace/resources/update",  # alleen de eigen kaart (kaart.py)
})
# Dashboardbronnen: alleen onze eigen kaart aanmelden of bijwerken, nooit een andere bron (dat zou JavaScript zijn).
BRON_EIGEN = "/local/glas-tegel/glas-tegel.js"
# call_service kan alleen deze domeinen raken (de precieze diensten controleert grens.py).
DIENST_DOMEINEN = frozenset({"light", "switch", "climate", "logbook"})  # input_boolean weg: rechten staan in /data (§14)


class HaFout(Exception):
    code = "ha_fout"


class HaOnbereikbaar(HaFout):
    code = "ha_onbereikbaar"


class Ha:
    def __init__(self, inst: Instellingen):
        self.inst = inst
        self._flows: set[str] = set()  # wizards die deze add-on zelf startte

    def _tok(self) -> str:
        try:
            return self.inst.token()
        except OptieFout as e:
            raise HaOnbereikbaar(str(e)) from e

    # ---------------- REST
    def rest(self, methode: str, pad: str, data=None, params: dict | None = None):
        if methode == "GET" and pad.startswith(REST_LEZEN) and "camera_proxy" not in pad:
            pass
        elif methode in ("GET", "POST", "DELETE") and REST_CONFIG.match(pad):
            pass
        elif methode == "POST" and pad == REST_FLOW and isinstance(data, dict) and data.get("handler") in FLOW_SOORTEN:
            pass
        elif methode in ("POST", "DELETE") and REST_FLOW_STAP.match(pad) and REST_FLOW_STAP.match(pad).group(1) in self._flows:
            pass
        elif methode == "DELETE" and REST_ENTRY.match(pad):
            pass
        elif methode == "POST" and pad == REST_OPTIES and isinstance(data, dict) and set(data) == {"handler"}                 and ENTRY_ID.match(str(data["handler"])):
            pass
        elif methode in ("POST", "DELETE") and REST_OPTIES_STAP.match(pad)                 and REST_OPTIES_STAP.match(pad).group(1) in self._flows:
            pass
        else:
            raise HaFout(f"route niet toegestaan in de add-on: {methode} {pad}")
        url = self.inst.ha_basis + urllib.parse.quote(pad, safe="/:+-._")
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        req = urllib.request.Request(
            url, method=methode, data=json.dumps(data).encode("utf-8") if data is not None else None,
            headers={"Authorization": f"Bearer {self._tok()}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read()
                uit = json.loads(body) if body else None
                if pad in (REST_FLOW, REST_OPTIES) and isinstance(uit, dict) and isinstance(uit.get("flow_id"), str):
                    self._flows.add(uit["flow_id"])
                return uit
        except urllib.error.HTTPError as e:
            if e.code == 404 and methode == "GET":
                return None
            if e.code == 401:
                raise HaOnbereikbaar("token geweigerd door Home Assistant") from e
            melding = ""
            try:
                melding = str(json.loads(e.read() or b"{}").get("message", ""))[:300]
            except Exception:
                pass
            raise HaFout(f"Home Assistant gaf fout {e.code}{': ' + melding if melding else ''}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise HaOnbereikbaar("Home Assistant is niet bereikbaar") from e

    # ---------------- websocket
    def ws(self, opdrachten: list[dict], streng: bool = False) -> list:
        """Voert opdrachten uit in één lokale verbinding. Fout van HA: {"_fout", "_melding"} in de uitkomst,
        of (streng=True) een HaFout."""
        for o in opdrachten:
            t = o.get("type")
            if t not in WS_ALLE:
                raise HaFout(f"opdracht niet toegestaan in de add-on: {t}")
            if t == "call_service" and o.get("domain") not in DIENST_DOMEINEN:
                raise HaFout(f"dienst niet toegestaan in de add-on: {o.get('domain')}.{o.get('service')}")
            if t in ("lovelace/resources/create", "lovelace/resources/update") and (
                    str(o.get("url", "")).split("?")[0] != BRON_EIGEN or o.get("res_type") != "module"):
                raise HaFout("alleen de eigen dashboardkaart mag als bron aangemeld worden")
        try:
            with connect(self.inst.ha_ws, open_timeout=10, max_size=64 * 1024 * 1024) as w:
                json.loads(w.recv(timeout=10))  # auth_required
                w.send(json.dumps({"type": "auth", "access_token": self._tok()}))
                if json.loads(w.recv(timeout=10)).get("type") != "auth_ok":
                    raise HaOnbereikbaar("token geweigerd door Home Assistant")
                uit = []
                for i, o in enumerate(opdrachten, 1):
                    w.send(json.dumps({**o, "id": i}))
                    while True:
                        r = json.loads(w.recv(timeout=30))
                        if r.get("id") == i and r.get("type") == "result":
                            break
                    if r.get("success"):
                        uit.append(r.get("result"))
                    else:
                        fout = r.get("error") or {}
                        if streng:
                            raise HaFout(f"Home Assistant weigerde {o['type']} ({fout.get('code')}: {fout.get('message', '')})")
                        uit.append({"_fout": fout.get("code", "onbekend"), "_melding": str(fout.get("message", ""))[:300]})
                return uit
        except HaFout:
            raise
        except Exception as e:
            raise HaOnbereikbaar("Home Assistant is niet bereikbaar") from e

    def logboek(self, tekst: str) -> None:
        """Regel in het HA-logboek, zodat de bewoner ziet wat de koppeling deed. Lukt het niet: geen ramp."""
        try:
            self.ws([{"type": "call_service", "domain": "logbook", "service": "log",
                      "service_data": {"name": "Smarthome-koppeling", "message": tekst[:250]}}])
        except HaFout:
            pass
