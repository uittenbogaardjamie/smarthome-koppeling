# Smarthome-koppeling (Home Assistant add-on)

Veilige koppeling tussen een Home Assistant-installatie en het klantportaal van onze smarthome-dienst.

- **Het huis belt zelf naar buiten** (versleutelde websocket). Er hoeft geen poort open en er staat geen
  toegangssleutel van het huis op de server.
- **De add-on bewaakt in het huis wat mag:** lezen, beperkt bedienen (nooit sloten, alarm, camera's of de verwarming
  uit) en voorstellen alleen na goedkeuring, met backup en terugdraaien. Ook als de server gehackt zou zijn.
- **Menu-item "Assistent"** in de zijbalk van Home Assistant, om in gewone taal met de assistent te praten.

## Installeren

1. Home Assistant → Instellingen → Add-ons → Add-on-winkel → ⋮ → Repositories → voeg de URL van deze repository toe.
2. Installeer **Smarthome-koppeling**.
3. Vul bij Configuratie het portaaladres en de koppelcode in die je van ons krijgt, en start de add-on.

Werkt alleen met Home Assistant OS of Supervised (amd64 of aarch64), niet met Home Assistant Container.

## Veiligheid

- Automatisch bijwerken staat standaard uit: een update installeer je zelf.
- Noodknop: stop de add-on, of zet `alleen_lezen` aan.
- Gevonden fout of zwakke plek? Meld het ons liever eerst rechtstreeks dan in een openbaar issue.
