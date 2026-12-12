"""Jouw slimme administratie als eigen item in de zijbalk van Home Assistant (0.4.58, Jamie 12-12).

Staat Facturen/Administratie voor dit huis open (stand van het portaal), dan zorgt de add-on voor:
- het bestand <HA-config>/www/smarthome-koppeling/administratie.js (uit de add-on zelf, nooit van het portaal);
- de dashboardbron /local/smarthome-koppeling/administratie.js?v=<versie>;
- het dashboard "jouw-administratie" (alleen beheerders, in de zijbalk) met één kaart die de Administratie opent.
Staat hij niet open, dan haalt de add-on alleen dat eigen dashboard weg. Het bestand en de bron blijven (die doen niets
zonder dashboard). Een fout hier breekt de koppeling nooit.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from . import VERSIE

log = logging.getLogger(__name__)

MAP = ("www", "smarthome-koppeling")
BESTAND = "administratie.js"
URL = "/local/smarthome-koppeling/administratie.js"
PAD = "jouw-administratie"
TITEL = "Jouw slimme administratie"
ICOON = "mdi:briefcase-outline"
BRON = Path(__file__).resolve().parent / "paneel" / BESTAND
CONFIG = {"title": TITEL, "views": [{"title": "Administratie", "path": "administratie", "type": "panel",
                                     "cards": [{"type": "custom:smarthome-administratie"}]}]}


def _schrijf(inst) -> None:
    doel = inst.ha_config.joinpath(*MAP)
    doel.mkdir(parents=True, exist_ok=True)
    pad = doel / BESTAND
    tekst = BRON.read_text(encoding="utf-8")
    try:
        if pad.read_text(encoding="utf-8") == tekst:
            return
    except OSError:
        pass
    tmp = pad.with_name(BESTAND + ".nieuw")
    tmp.write_text(tekst, encoding="utf-8", newline="")
    os.replace(tmp, pad)


def _bron(ha) -> None:
    url = f"{URL}?v={VERSIE}"
    (bronnen,) = ha.ws([{"type": "lovelace/resources"}], streng=True)
    eigen = [b for b in bronnen or [] if str(b.get("url", "")).split("?")[0] == URL]
    if not eigen:
        ha.ws([{"type": "lovelace/resources/create", "res_type": "module", "url": url}], streng=True)
    elif eigen[0].get("url") != url or eigen[0].get("type") != "module":
        ha.ws([{"type": "lovelace/resources/update", "resource_id": eigen[0]["id"], "res_type": "module", "url": url}],
              streng=True)


def zorg(ha, inst, open_: bool) -> str:
    """Zet het item neer (open_) of haalt het eigen dashboard weg. -> wat er gebeurde (voor de log)."""
    if inst.ha_config is None:
        return "geen HA-configmap"
    (lijst,) = ha.ws([{"type": "lovelace/dashboards/list"}], streng=True)
    info = next((d for d in (lijst if isinstance(lijst, list) else []) if d.get("url_path") == PAD), None)
    if not open_:
        if info is None:
            return "niet nodig"
        ha.ws([{"type": "lovelace/dashboards/delete", "dashboard_id": info["id"]}], streng=True)
        return "weggehaald"
    _schrijf(inst)
    _bron(ha)
    if info is None:
        ha.ws([{"type": "lovelace/dashboards/create", "url_path": PAD, "title": TITEL, "icon": ICOON,
                "show_in_sidebar": True, "require_admin": True, "mode": "storage"}], streng=True)
        ha.ws([{"type": "lovelace/config/save", "url_path": PAD, "config": CONFIG}], streng=True)
        return "aangemaakt"
    (cfg,) = ha.ws([{"type": "lovelace/config", "url_path": PAD}])
    if cfg != CONFIG:
        ha.ws([{"type": "lovelace/config/save", "url_path": PAD, "config": CONFIG}], streng=True)
        return "bijgewerkt"
    return "in orde"
