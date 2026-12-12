# Smarthome-koppeling

Deze add-on verbindt je Home Assistant veilig met het klantportaal. Het huis belt zelf naar buiten: er hoeft geen
poort open, en het portaal krijgt geen wachtwoord of token van je Home Assistant.

## Instellen (door de installateur)

| Optie | Uitleg |
| --- | --- |
| `portaal_url` | Adres van het portaal, bijv. `wss://portaal.voorbeeld.nl/api/huis/ws`. |
| `koppelcode` | Eenmalige code uit het portaal (10 minuten geldig). Na het koppelen mag hij blijven staan; hij wordt dan genegeerd. Een **andere** code = opnieuw koppelen. |
| `alleen_lezen` | Aan: de assistent kan alleen kijken, nooit iets veranderen. |
| `dashboards` | Bestaande dashboards (url-pad) die de assistent mag aanpassen. Leeg = geen. Nieuwe dashboards ("Bouw een dashboard") mag hij altijd maken (max. 50), en die mag hij daarna ook aanpassen. |
| `max_risico` | `laag`: alleen lampen, stekkers, scènes en tegels. `midden`: ook rolluiken (geen garagedeur), thermostaat binnen de grenzen, meldingen naar de telefoon. |
| `temp_min` / `temp_max` | Buitenste grenzen voor de thermostaat (10–25 °C). Uitzetten kan nooit. |
| `schakelaars_aan_vanuit_portaal` | Doet sinds 0.3.0 niets meer (zie Rechten). |
| `facturen_extra_wachtwoorden` | Alleen bij meer administraties in één huis: per regel `administratie` (zoals Facturen hem bij Instellingen → Administraties tussen haakjes toont) en `wachtwoord`. Na wijzigen de add-on opnieuw starten. |
| `facturen_mail_wachtwoord` | Wachtwoord van de mail waarmee **Facturen** verstuurt (bij Gmail of Outlook een apart app-wachtwoord). Mag leeg. Na wijzigen de add-on opnieuw starten. |
| `rechten_uit` | **Tijdelijk** (sinds 0.4.33). Aan: de rechten staan voorlopig uit. Alle schakelaars bij Rechten tellen als aan en iedereen in huis mag alles, behalve accounts op "geen toegang" en koppelingen (MQTT e.d.). De vaste grenzen blijven: nooit sloten, alarm, camera's, garagedeur of poort, de verwarming uit, en een auto alleen laden en voorverwarmen. Een bestaand script starten (knop of automatisering) mag dan als het kastje het script heeft nagekeken en er niets van die grenzen in zit. Wat bij Rechten staat, blijft bewaard en geldt weer zodra je de optie uitzet. Alleen hier in te stellen, niet vanuit het portaal. **Kleine reparaties vanzelf** gaat hier niet mee aan (sinds 0.4.34): dat is jouw keuze, geen recht. |

## Jouw slimme huis (menu in de zijbalk)

Hier staat het hele portaal, zonder inlogcode. In de tab **Rechten** zet een beheerder van Home Assistant:

- wat de assistent in huis mag (bedienen, temperatuur, verplaatsen, hernoemen, ruimtes, huis aanpassen);
- of het portaal een gekoppelde auto mag bedienen (**Auto bedienen**, staat standaard uit). Aan: het laden en
  voorverwarmen aan- en uitzetten, als Apparaten bedienen of Temperatuur regelen ook aan staat. Het slot, de ramen
  en de klep van een auto kan het portaal nooit bedienen. De standen (accu, bereik) zie je altijd;
- de eigen temperatuurgrenzen van de bewoners (binnen de grenzen hierboven). Het **minimum geldt voor het hele huis**:
  staat Temperatuur regelen aan en zet iets anders een verwarmende thermostaat lager (een automatisering, de app,
  de knop), dan zet het kastje hem binnen een minuut terug op het minimum, met een regel in het logboek. Uit of
  koelen blijft zoals het is. Hooguit 3 keer per uur per thermostaat, zodat het nooit eindeloos tegen een
  automatisering in werkt;
- per account wat die mag: vragen, dingen laten doen, aanpassingen vragen, goedkeuren, terugdraaien;
- **Kleine reparaties vanzelf** (sinds 0.4.34, staat standaard uit). Aan: een bekend, klein probleem mag het portaal
  meteen herstellen, zonder het eerst te vragen. Alleen herstellingen die al vaak goed gingen in andere huizen en een
  laag risico hebben; het kastje rekent dat risico zelf opnieuw uit en weigert anders. Eerst een back-up, je ziet het
  in je portaal ("Vanzelf hersteld") en zet het 30 dagen lang met één tik terug. Nooit sloten, alarm, camera's, kranen
  of de verwarming uit. Werkt alleen als **Huis aanpassen** ook aan staat. Alleen een beheerder (geen tablet) zet hem
  hier; het portaal kan het niet, en de optie `rechten_uit` zet hem niet aan.

Markeer het account van een wandtablet als **tablet**. Een tablet kan nooit goedkeuren, terugdraaien of rechten
wijzigen. De rechten staan alleen in deze add-on; het portaal en automatiseringen kunnen ze niet wijzigen.

Het scherm van het portaal in dit menu draait binnen Home Assistant. Daarom toont de add-on het alleen als het door
ons ondertekend is (net als de dashboardkaart), en nooit een oudere uitgave dan hij al had. Kan hij het niet
controleren, dan zie je alleen **Rechten**, met een melding.

## Het Thuis-scherm

Het portaal heeft een eigen Thuis-scherm met tegels, net als je dashboard. Welke tegels daarop staan, bewaart deze
add-on zelf, en hij keurt elke tegel voordat hij erop mag (daarvoor moet "Huis aanpassen" aan staan). Een tik op een
tegel doet alleen wat die tegel doet: een lamp of stekker aan of uit (een lamp ook dimmen of op een kleur, als de
tegel dat doet), de thermostaat binnen jouw grenzen, muziek, een
sfeer, de robotstofzuiger, een knop of een hulpschakelaar zoals de nachtstand ("Apparaten bedienen" moet aan staan).
Wat niet als tegel op het scherm staat, kan het portaal zo niet laten doen. Elke tik komt in het logboek ("via Thuis").

Houd je in de app een tegel vast, dan opent een groter venster. Daarin kan wat meer: een lamp een kleur of wittint
geven, de temperatuur ook op een kleine thermostaattegel, en bij muziek een bron kiezen, vorige/volgende en
zachter/harder. Bij de eenvoudige tegels (ouderenmodus) niet. Het venster laat ook de hoes zien van wat er speelt, en de
afspraken van een agenda op je scherm. Dat leest de add-on alleen voor spelers en agenda's die op een goedgekeurde tegel
staan; van een afspraak gaan alleen de titel en het begin mee. Een camerabeeld gaat nooit via het portaal.

Een knop die een script start dat je zelf in Home Assistant hebt gemaakt (bijv. "Naar bed"), komt er niet zomaar op:
de add-on weet niet wat er in dat script staat. Een beheerder kan zo'n script per stuk toestaan in **Rechten**, onder
"Eigen scripts op het Thuis-scherm". Zet daar alleen aan wat iedereen met de app mag starten. Met zo'n knop kan de app
het script alleen starten, niet uitzetten. Zet je het weer uit, dan werkt de knop meteen niet meer.

## Facturen

Sinds 0.4.56 heet het scherm **Administratie**: naast facturen en het dagboek ook een overzicht met **Te doen**,
offertes, een bankafschrift inlezen (CAMT.053 of CSV) en een herinnering sturen bij een te late factuur. Alles
blijft op het kastje, net als de facturen.

Facturen is een klein onderdeel om facturen te maken: klanten, een factuur met regels en btw (of de
kleineondernemersregeling), een pdf, creditfacturen en mail naar je eigen adres en als je wilt naar de klant. Je vindt
het als kopje in **Jouw slimme huis**. Een gemaakte factuur ligt vast; corrigeren gaat met een creditfactuur.

- **De gegevens blijven op het kastje.** Ze staan in de map van de add-on (`/data/facturen/`: de database en de pdf's
  per jaar) en gaan nooit naar het portaal. Ze zitten in de back-up van Home Assistant zodra die deze add-on meeneemt.
- **Slot.** Facturen staat alleen open als het portaal het voor dit huis aanzet. Het kastje onthoudt de laatste stand,
  dus het werkt ook als het portaal even weg is. Zonder die stand staat het dicht.
- **Wie mag.** Alleen een beheerder van Home Assistant met een eigen account. Een tablet of een account met "geen
  toegang" kan Facturen niet openen, ook niet als het in Home Assistant beheerder is.
- **Zonder portaal.** Is het portaal niet bereikbaar, dan staat op het Rechten-scherm een knop **Facturen**.
- **Mailwachtwoord.** Vul het in bij de optie `facturen_mail_wachtwoord` (Instellingen → Add-ons → Smarthome-koppeling →
  Configuratie). Het staat alleen daar: niet in het scherm, niet in de database en niet in het logboek. De mailserver,
  poort, gebruikersnaam en adressen vul je in Facturen zelf in, bij Instellingen.
- **Werkdagboek** (0.4.24). Zet bij **Dagboek → Soorten werk en prijzen** neer wat je doet en wat je per stuk rekent.
  Daarna schrijf je elke dag op wat je gedaan hebt (soort werk, hoeveel, en als je wilt waar). Met **Factuur maken**
  komen alle open dagen van die klant als regels op een nieuwe factuur, die je nog kunt nakijken. Wat op een factuur
  staat kan niet meer uit het dagboek weg; een creditfactuur maakt die dagen weer vrij. Afwijkend werk? Tik op
  **Iets anders** (0.4.36) en vul zelf in wat je gedaan hebt en de prijs per stuk, alleen voor die ene keer.
  Een project (of Geen project of Particulier) kiezen is verplicht; bij een project kun je ook de **aannemer** zetten (0.4.37),
  die komt achter de projectnaam op de factuur. Staan er dagen uit meer weken open, dan kun je ook per week
  factureren met **Factuur week …** (0.4.38).
  Meer dingen op een dag (0.4.42)? Tik ze allemaal aan, met − en + op de tegel; onder de tegels staat meteen het totaal.
  Standaard komt de dag als één regel met het totaal op de factuur; met het vinkje **Elke handeling apart** krijgt elk
  ding een eigen regel. Rekent een project andere prijzen? Zet bij **Klanten → project → Dit project heeft eigen
  prijzen** de prijzen die anders zijn; leeg = de gewone prijs.
  Werk dat alleen bij één project voorkomt (0.4.43)? Kies bij **Iets anders** het vinkje **Als vaste knop bij dit
  project bewaren**, of kies bij **Soorten werk en prijzen** bij welk project het hoort. Die knop zie je alleen bij dat project.
  Eenheden (0.4.45): een soort werk rekent **per stuk, per meter, per m² of per uur** (kies bij **Per**); 12,5 m kan
  ook. De tegel **Meerwerk** werkt als Iets anders met "Meerwerk:" vooraan.
  Korting (0.4.46): de tegel **Korting** in het dagboek haalt een bedrag eraf; op een nieuwe factuur zet **+ Korting
  op alles** een kortingsregel erbij (bedrag of percentage over de regels die er staan). Elke regel heeft ook een
  vakje **Korting** (0.4.47): op de factuur wordt dat een min-regel direct onder die regel.
  Onkosten (0.4.51): de tegel **Onkosten** (bijv. parkeren, bedrag met btw zoals op de bon, met een foto van de bon)
  komt op een eigen factuur via **Onkostenfactuur maken**; de bonnen staan als bijlage achter in de pdf.
- **Logo en stijl** (0.4.27). Bij **Instellingen → Uiterlijk van de factuur** kies je een logo (jpg of png, wordt
  vanzelf verkleind) en een stijl (kleuren). Een gemaakte factuur houdt zijn eigen logo en stijl.
- **Btw verlegd** (0.4.27). Werk je als onderaannemer, kies dan bij **Btw** voor *Btw verlegd*. De factuur heeft dan
  geen btw, wel "Btw verlegd" en het btw-id van je klant (in te vullen bij **Klanten**).
- **Projecten.** Werk je op verschillende plekken voor dezelfde klant, kies dan bij het opschrijven een project (of
  **+ Nieuw project**). De projectnaam komt mee op de factuur. Je kunt alles van een klant in één keer factureren of
  per project (**Factuur van dit project**). Projecten wijzigen, op klaar zetten, weghalen of
  vooraf aanmaken doe je bij **Klanten**: open de klant, onderaan staan zijn projecten. Weghalen kan zolang er niets van
  dat project op een factuur staat; de dagen in je dagboek blijven dan staan, zonder project.

## Fouten uit Home Assistant (sinds 0.4.34)

Het portaal kijkt elk uur of Home Assistant zelf fouten meldt (de lijst onder Instellingen → Reparaties en de fouten in
het systeemlog), zodat wij een storing zien voordat jij hem merkt. Het kastje leest die lijsten hooguit één keer per
10 minuten en stuurt alleen een kale samenvatting door: welke integratie, wat voor fout (bijvoorbeeld `TimeoutError`),
hoe vaak en sinds wanneer. Namen, adressen, IP-adressen, e-mailadressen, apparaten en paden haalt het kastje eruit
vóór het iets verstuurt; bij twijfel stuurt het niets van de tekst mee. Alleen fouten (geen waarschuwingen), hooguit
30 per keer. Het kastje wist of verandert niets in die lijsten.

## Wat de koppeling nooit doet

Sloten, alarm, camera's, garagedeur of poort, sirenes, kranen, de verwarming uitzetten, Home Assistant herstarten,
add-ons of bestanden (behalve de eigen dashboardkaart in `www/glas-tegel/`, alleen met onze handtekening). Elke wijziging komt in het logboek van Home Assistant ("Smarthome-koppeling") en is terug te
draaien. **Stoppen = de add-on stoppen.**
