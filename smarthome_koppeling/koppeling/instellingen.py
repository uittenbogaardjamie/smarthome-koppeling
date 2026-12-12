"""Instellingen van de add-on.

In HA (Docker): de opties uit /data/options.json (ingevuld in de add-on-UI) en het Supervisor-token uit de omgeving.
Op de pc (zonder Docker, om te testen): KOPPELING_OPTIES wijst naar een opties.json met dezelfde opties plus
`ha_url`, `token_bestand` en `data_map`. Het token zelf staat nooit in een optiebestand, alleen het pad ernaartoe.
"""
from __future__ import annotations

import ipaddress
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

STANDAARD = {
    "portaal_url": "",
    "koppelcode": "",
    "alleen_lezen": False,
    "dashboards": [],
    "max_risico": "midden",
    "temp_min": 10.0,
    "temp_max": 25.0,
    "schakelaars_aan_vanuit_portaal": False,
    # Facturen (0.4.23): wachtwoord van de mail. Alleen voor facturen/mail.py; nooit loggen, nooit naar het portaal,
    # nooit in een antwoord of in de database. Staat niet in grenzen().
    "facturen_mail_wachtwoord": "",
    # 0.4.55: mailwachtwoorden van extra administraties (facturen_adm.py): [{administratie, wachtwoord}]. Zelfde
    # regels als hierboven: alleen voor de mail, nooit in een log, antwoord, database of naar het portaal.
    "facturen_extra_wachtwoorden": [],
    # Tijdelijke schakelaar (besluit Jamie 8-12-2026): rechten voorlopig uit, per huis in HA aan te zetten. Alleen het
    # kastje beslist dit; het portaal kan het niet zetten. Zie rechten.py (effectief) en voorstel.keur_bestaand_script.
    "rechten_uit": False,
}


class OptieFout(Exception):
    pass


@dataclass
class Instellingen:
    portaal_url: str
    koppelcode: str
    alleen_lezen: bool
    dashboards: list[str]
    max_risico: str
    temp_min: float
    temp_max: float
    schakelaars_aan_vanuit_portaal: bool
    data: Path
    ha_basis: str          # http://supervisor/core  of  http://127.0.0.1:8123
    ha_ws: str             # ws://supervisor/core/websocket  of  ws://127.0.0.1:8123/api/websocket
    op_pc: bool
    token_bestand: Path | None = None
    extra: dict = field(default_factory=dict)
    # De HA-configmap (in HA: /homeassistant via `map: homeassistant_config`). Alleen kaart.py schrijft erin, en alleen
    # in www/glas-tegel/. Op de pc optioneel (`ha_config_map`); zonder map levert het portaal geen kaart.
    ha_config: Path | None = None
    # Facturen (0.4.23): optie facturen_mail_wachtwoord. repr=False: komt nooit in een print of log van dit object.
    facturen_mail_wachtwoord: str = field(default="", repr=False)
    # 0.4.55: {administratie-id: wachtwoord} uit de optie facturen_extra_wachtwoorden. Ook repr=False.
    facturen_extra_wachtwoorden: dict = field(default_factory=dict, repr=False)
    # Rechten voorlopig uit (0.4.33): alle huisrechten aan, elke mens in huis telt als hoofd; vaste grenzen blijven.
    rechten_uit: bool = False

    def token(self) -> str:
        """Elke keer opnieuw gelezen; nooit loggen of doorgeven aan het portaal."""
        if not self.op_pc:
            tok = os.environ.get("SUPERVISOR_TOKEN", "")
        else:
            try:
                tok = self.token_bestand.read_text(encoding="utf-8").strip() if self.token_bestand else ""
            except OSError:
                tok = ""
        if not tok:
            raise OptieFout("geen toegang tot Home Assistant (token ontbreekt)")
        return tok

    def grenzen(self) -> dict:
        """Wat het huis toestaat; gaat mee in 'hallo' zodat het portaal het weet (geen geheimen)."""
        return {
            "alleen_lezen": self.alleen_lezen,
            "dashboards": list(self.dashboards),
            "max_risico": self.max_risico,
            "temp_min": self.temp_min,
            "temp_max": self.temp_max,
            "schakelaars_aan_vanuit_portaal": self.schakelaars_aan_vanuit_portaal,
        }


def _lokaal_adres(host: str) -> bool:
    if host in ("localhost",) or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def _controleer(o: dict) -> None:
    url = str(o.get("portaal_url") or "")
    p = urlparse(url)
    if p.scheme not in ("wss", "ws") or not p.hostname:
        raise OptieFout("portaal_url moet beginnen met wss://")
    if p.scheme == "ws" and not _lokaal_adres(p.hostname):
        raise OptieFout("onversleuteld (ws://) mag alleen naar een adres in het eigen netwerk; gebruik wss://")
    if o["max_risico"] not in ("laag", "midden"):
        raise OptieFout("max_risico moet 'laag' of 'midden' zijn")
    lo, hi = float(o["temp_min"]), float(o["temp_max"])
    if not (5 <= lo < hi <= 30):
        raise OptieFout("temp_min en temp_max moeten tussen 5 en 30 liggen, min onder max")
    if not isinstance(o["dashboards"], list) or not all(isinstance(d, str) and d for d in o["dashboards"]):
        raise OptieFout("dashboards moet een lijst met url-paden zijn")


def laad() -> Instellingen:
    pc_pad = os.environ.get("KOPPELING_OPTIES")
    if pc_pad:
        ruw = json.loads(Path(pc_pad).read_text(encoding="utf-8"))
        op_pc = True
    else:
        ruw = json.loads(Path("/data/options.json").read_text(encoding="utf-8"))
        op_pc = False
    o = {**STANDAARD, **{k: v for k, v in ruw.items() if k in STANDAARD and v is not None}}
    _controleer(o)
    if op_pc:
        ha_url = str(ruw.get("ha_url") or "http://127.0.0.1:8123").rstrip("/")
        data = Path(ruw.get("data_map") or (Path(pc_pad).parent / "data"))
        basis, ws = ha_url, "ws" + ha_url[4:] + "/api/websocket"
        token_bestand = Path(ruw["token_bestand"]) if ruw.get("token_bestand") else None
        ha_config = Path(ruw["ha_config_map"]) if ruw.get("ha_config_map") else None
    else:
        data = Path("/data")
        basis, ws = "http://supervisor/core", "ws://supervisor/core/websocket"
        token_bestand = None
        ha_config = Path("/homeassistant")
    data.mkdir(parents=True, exist_ok=True)
    return Instellingen(
        portaal_url=str(o["portaal_url"]).rstrip("/"),
        koppelcode="".join(str(o["koppelcode"] or "").split()).upper(),
        alleen_lezen=bool(o["alleen_lezen"]),
        dashboards=[str(d) for d in o["dashboards"]],
        max_risico=o["max_risico"],
        temp_min=float(o["temp_min"]),
        temp_max=float(o["temp_max"]),
        schakelaars_aan_vanuit_portaal=bool(o["schakelaars_aan_vanuit_portaal"]),
        data=data, ha_basis=basis, ha_ws=ws, op_pc=op_pc, token_bestand=token_bestand,
        ha_config=ha_config,
        facturen_mail_wachtwoord=o["facturen_mail_wachtwoord"] if isinstance(o["facturen_mail_wachtwoord"], str) else "",
        rechten_uit=o["rechten_uit"] is True,
        facturen_extra_wachtwoorden=_extra_wachtwoorden(o["facturen_extra_wachtwoorden"]),
    )


def _extra_wachtwoorden(lijst) -> dict:
    """[{administratie, wachtwoord}] -> {id: wachtwoord}. Een rare regel telt niet mee (nooit de add-on laten vallen
    om een wachtwoord; de fout zie je bij het mailen)."""
    uit = {}
    for r in lijst if isinstance(lijst, list) else []:
        if isinstance(r, dict) and isinstance(r.get("administratie"), str) and isinstance(r.get("wachtwoord"), str):
            uit[r["administratie"].strip().lower()] = r["wachtwoord"]
    return uit
