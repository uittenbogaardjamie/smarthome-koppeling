# Smarthome-koppeling

Deze add-on verbindt je Home Assistant veilig met het klantportaal. Het huis belt zelf naar buiten: er hoeft geen
poort open, en het portaal krijgt geen wachtwoord of token van je Home Assistant.

## Instellen (door de installateur)

| Optie | Uitleg |
| --- | --- |
| `portaal_url` | Adres van het portaal, bijv. `wss://portaal.voorbeeld.nl/api/huis/ws`. |
| `koppelcode` | Eenmalige code uit het portaal (10 minuten geldig). Na het koppelen mag hij blijven staan; hij wordt dan genegeerd. Een **andere** code = opnieuw koppelen. |
| `alleen_lezen` | Aan: de assistent kan alleen kijken, nooit iets veranderen. |
| `dashboards` | De dashboards (url-pad) die de assistent mag aanpassen. Leeg = geen. |
| `max_risico` | `laag`: alleen lampen, stekkers, scènes en tegels. `midden`: ook rolluiken (geen garagedeur), thermostaat binnen de grenzen, meldingen naar de telefoon. |
| `temp_min` / `temp_max` | Harde grenzen voor de thermostaat. Uitzetten kan nooit. |
| `schakelaars_aan_vanuit_portaal` | Uit (standaard): rechten van de assistent kunnen alleen hier in Home Assistant aan. |

## Wat de koppeling nooit doet

Sloten, alarm, camera's, garagedeur of poort, sirenes, kranen, de verwarming uitzetten, Home Assistant herstarten,
add-ons of bestanden. Elke wijziging komt in het logboek van Home Assistant ("Smarthome-koppeling") en is terug te
draaien. **Stoppen = de add-on stoppen.**
