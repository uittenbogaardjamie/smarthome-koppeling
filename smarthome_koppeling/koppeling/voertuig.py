"""Is dit een entiteit van een auto, en wat mag het portaal ermee? (add-on 0.4.26)

Dit bestand staat los: alleen de standaardbibliotheek, geen imports uit de add-on. Het portaal krijgt er een letterlijke
kopie van (een test bewaakt dat ze gelijk blijven), dus portaal en kastje delen precies dezelfde lijst en indeling.

Een gekoppelde auto geeft in Home Assistant gewone entiteiten: een `switch` voor laden of voorverwarmen, een `climate`
voor de klimaatregeling, een `cover` per raam, een `lock` voor de deuren. Zonder deze regel telde het portaal die als
stekker, thermostaat en rolluik. Een auto is geen stekker: hij staat buiten, rijdt weg en kost geld als hij leeg is.

Herkennen gaat op het `platform` van de entiteit in het entiteitenregister van HA (de integratie die hem maakte), nooit
op de naam: een naam kan de bewoner of het portaal wijzigen, het platform niet. Een integratie die hier niet in staat,
valt terug op de gewone regels; vul de lijst aan als er een bij komt (maandcontrole).

    soort(platform, entity_id)
        None      geen auto: de gewone regels
        "lezen"   een stand van de auto (accu, bereik, deur open): tonen mag, er valt niets te bedienen
        "recht"   bedienen mag alleen als een beheerder in huis "Auto bedienen" aanzette (huisrecht `voertuig`):
                  laden en voorverwarmen (switch, climate). Daarna gelden ook nog de gewone regels en rechten.
        "nooit"   kan nooit via het portaal, ook niet met het recht: slot, ramen, klep, knoppen, instellingen en al
                  het andere
"""
from __future__ import annotations

# Integraties die een auto in Home Assistant zetten (het veld `platform` in het entiteitenregister). Ruim is hier
# veilig: een naam te veel maakt alleen iets dicht. Laadpalen en thuisaccu's horen er niet in.
PLATFORMS = frozenset({
    "kia_uvo",                                              # Kia en Hyundai (Hyundai / Kia Connect)
    "tesla_fleet", "teslemetry", "tessie", "tesla_custom",  # Tesla
    "bmw_connected_drive", "bmw_cardata",                   # BMW en Mini
    "volkswagencarnet", "volkswagen_we_connect_id",         # Volkswagen
    "audiconnect", "skodaconnect", "myskoda", "seatconnect", "cupra_we_connect",
    "porscheconnect",
    "renault",                                              # Renault en Dacia
    "polestar_api",
    "volvo", "volvooncall", "volvo_cars",
    "mbapi2020",                                            # Mercedes
    "toyota", "nissan_leaf", "mazda", "subaru",
    "fordpass",
    "stellantis_vehicles",                                  # Peugeot, Citroën, Opel, DS, Fiat, Jeep
    "smarthashtag", "jlrincontrol", "rivian",
})
LEZEN = frozenset({"sensor", "binary_sensor", "device_tracker"})
MET_RECHT = frozenset({"switch", "climate"})
RECHT = "voertuig"          # het huisrecht in rechten.json en bij het portaal
RECHT_NAAM = "Auto bedienen"


def is_voertuig(platform) -> bool:
    """Komt een entiteit met dit platform van een auto?"""
    return isinstance(platform, str) and platform in PLATFORMS


def soort(platform, entity_id) -> str | None:
    """None, "lezen", "recht" of "nooit" (zie boven). Rommel als entity_id bij een auto: "nooit"."""
    if not is_voertuig(platform):
        return None
    domein = entity_id.split(".", 1)[0] if isinstance(entity_id, str) else ""
    if domein in LEZEN:
        return "lezen"
    if domein in MET_RECHT:
        return "recht"
    return "nooit"


def dicht(platform, entity_id, mag: bool) -> str | None:
    """Waarom het portaal deze entiteit niet mag bedienen: "nooit", "recht" (het huisrecht staat uit), of None (het
    mag, of het is geen auto). `mag`: staat het huisrecht `voertuig` aan? Een stand ("lezen") valt niet te bedienen;
    wie dat toch probeert, krijgt "nooit"."""
    s = soort(platform, entity_id)
    if s is None:
        return None
    if s == "recht":
        return None if mag is True else "recht"
    return "nooit"
