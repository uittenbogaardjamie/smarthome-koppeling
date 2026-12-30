# Wijzigingen

## 0.4.84

- De keuze bij **Ook naar de boekhouder mailen** staat nu op het kastje: zet je hem aan op je telefoon, dan staat hij ook op de iPad aan.

## 0.4.83

- Nieuwe factuur: onder "Ook naar de klant mailen" staat nu **Ook naar de boekhouder mailen**. De keuze blijft staan voor de volgende factuur. Het mailadres vul je in bij Instellingen, onder Boekhouder.
- De boekhouder krijgt een eigen mail met de pdf; je klant ziet daar niets van. Lukt die mail niet, dan is de factuur zelf wel gewoon verstuurd en staat dat erbij.
- Ook bij "Mail opnieuw" en bij een creditfactuur kun je de boekhouder aanvinken.

## 0.4.82

- Dagboek: **meters, m² en uren typ je in**. Tik op werk per meter (bijvoorbeeld Keuken monteren) en het vraagt meteen "Hoeveel meter?", met het toetsenbord open. Er komt niet meer vanzelf 1 bij.
- Bij meter kies je onder het vakje **m, cm of mm** (de keuze wordt onthouden). "480" in cm wordt 4,8 m. Typen mag ook als "480 cm", "4800 mm", "4m80" of "2,4 + 2,4". Eronder staat wat het wordt ("= 4,8 m").
- Bij uren mag "1,5" of "1:30". Met × haal je het werk weer weg.
- Werk per stuk blijft zoals het was: tik is er één bij, met − en +.
- Iets anders en Meerwerk: de vraag past bij de eenheid ("Hoeveel meter?") en cm, mm en optellen werken daar ook.

## 0.4.81

- **Afkoop** naast korting: een regel die met "Afkoop" begint (bijvoorbeeld "Afkoop" bij Thuis de showroom) wordt in het dagboek altijd een min-bedrag, net als korting. Op de factuur staat hij als eigen regel ingesprongen onder het werk van die dag en gaat hij van het totaal af. Een afkoop wordt niet in de regel erboven geschoven (een korting wel).

## 0.4.79

- Het logo linksboven bij "Mijn huis" was in Home Assistant een kapot plaatje: de add-on levert het nu zelf mee.

## 0.4.78

- Dagboek: **Bouw- of huisnummer** als eigen vakje. Op de factuur staat het altijd hetzelfde onder het werk: "De Oorden (Dura Vermeer) · nr 387". "#387" of "bouwnr 387" wordt vanzelf "387". Bij meerwerk met hetzelfde nummer staat het nummer er niet nog eens.
- Projecten hebben een **adres** (mag leeg). Is de factuur van één project, dan staat het adres bij Betreft; anders klein onder het werk.
- **Eenheid niet meer in de naam**: "Keuken monteren per m1" wordt bij deze update één keer "Keuken monteren" met eenheid per m (prijzen en het dagboek blijven gelijk). Typ je later "per m1" achter een naam, dan gebeurt hetzelfde.

## 0.4.77

- **Nieuwe opbouw van de factuur uit het dagboek** (voorbeeld C): per dag een kopje met de datum ("Dinsdag 15 december"), daaronder het werk vetgedrukt met project en extra klein en grijs eronder. Meerwerk en korting staan ingesprongen onder het werk van die dag.
- Dezelfde opbouw in het scherm Nieuwe factuur (klein onder de omschrijving) en bij Controleren.
- De factuur zelf heeft hiervoor geen andere getallen: alleen de opmaak is anders. Een factuur met meer dan 50 regels blijft per soort werk samengevat.

## 0.4.76

- Dagboek, Nog niet gefactureerd: **pijltjes** om een regel binnen zijn dag omhoog of omlaag te zetten (alleen als er op die dag meer regels staan). Die volgorde wordt bewaard en geldt ook op de factuur.
- Op de factuur uit het dagboek staat binnen een dag het aangetikte werk voor meerwerk en korting, net als in het dagboek.
- **Vaste opbouw van de factuurregels** uit het dagboek: datum – werk – project (aannemer) – extra. Is alles van één project, dan staat dat project één keer bij Betreft en zijn de regels kort: datum – werk – extra. Geen dubbele eenheid meer ("per m1 per m").

## 0.4.75

- Dagboek, Nog niet gefactureerd: binnen een dag staat het aangetikte werk (bijvoorbeeld de keukens) altijd bovenaan, daaronder iets anders, meerwerk en korting.
- Aantal en omschrijving in twee kolommen: een lange omschrijving loopt door onder de tekst, niet onder het aantal.
- Het opstartlog noemt weer de juiste versie.

## 0.4.74

- Dagboek: **meerwerk samen met wat je aantikte**. Tik bijvoorbeeld 2 keukens aan en daarna Meerwerk: beide komen in één keer in je dagboek (het meerwerk als eigen regel op dezelfde dag en hetzelfde project). Ook "Iets anders" kan er nu bij. Nog een keer op Meerwerk tikken haalt het weer weg. Onkosten en een losse korting blijven apart.
- Dagboek, **Nog niet gefactureerd**: op datum (oudste eerst; met het pijltje zet je de nieuwste bovenaan, dat wordt onthouden). Elke regel ziet er hetzelfde uit: datum links, wat je deed rechts ernaast (op de telefoon eronder). Werk van dezelfde dag staat bij elkaar onder één datum.

## 0.4.73

- Foto's herkennen met AI in je apps (etiket in Wijn, kledingstuk in Kleding) zonder sleutel op het kastje: de add-on Mijn Slimme apps (0.3.0) vraagt het via deze koppeling aan het portaal. Alleen op het interne netwerk, alleen met de sleutel van de apps.

## 0.4.72

- Een te grote foto in je apps (buiten de deur) geeft nu de melding "Die foto is te groot" in plaats van "je kastje is niet bereikbaar".

## 0.4.71

- Je apps (Koken, Kleding, Wijn) van de add-on **Mijn Slimme apps** ook **buiten de deur**, via de website: het portaal geeft je verzoek door aan je kastje, en de koppeling aan de apps-add-on. Alleen jij en je gezin, alleen als het voor je huis aanstaat. Je gegevens blijven op je kastje. Zonder de apps-add-on verandert er niets.

## 0.4.70

- Administratie kan de **web-Administratie** tonen (als het portaal dat voor dit huis aanzet): dan zijn je Administratie in Home Assistant en op het web dezelfde. Je eigen gegevens op het kastje blijven gewoon staan. Staat het niet aan, dan verandert er niets.

## 0.4.69

- **Kwartaal naar je boekhouder** met één knop (Overzicht): het overzicht (csv) en de pdf van elke factuur van dat kwartaal, met een kopie aan jezelf. Je boekhouder vul je in bij Instellingen. Er gaat nooit iets vanzelf.
- Het vinkje "Ook naar de klant mailen" blijft staan zoals je het de vorige keer zette.

## 0.4.68

- **Administratie altijd live**: staat de app open, dan ververst hij vanzelf als je terugkomt en elke minuut (nooit midden in wat je invult). Na een update laadt hij vanzelf de nieuwe versie.
- Dagboek: "… samen" heet nu "Totaal …" (per project, onkosten en onderaan "Totaal nog te factureren").

## 0.4.67

- Eigen prijzen per project: bij elke soort staat nu ook de eenheid, bijvoorbeeld "gewoon € 230,00 per m".

## 0.4.66

- **Betreft** op de factuur: één regel boven de tabel, bijvoorbeeld "Werk week 49". Maak je de factuur uit het dagboek, dan staat de week er vanzelf in ("Werk week 50 (7 t/m 12 dec)"). Je kunt hem aanpassen of leeg laten. Hij staat ook in het onderwerp van de mail.
- Pdf: de kolom Omschrijving is breder, zodat project, huisnummers en notitie vaker op één regel passen. Te lang loopt netjes door op de volgende regel.

## 0.4.65

- Dagboek: het blok "Al op een factuur" onder het dagboek is weg (je ziet je facturen bij Facturen).
- Nieuwe factuur: na "Factuur is gemaakt" begint "Nieuwe factuur" (bovenin of onder Nieuw) weer een nieuwe factuur; dat deed eerst niks.

## 0.4.64

- **Korting in het dagboek** samen met wat je aantikte: tik eerst je producten of werk aan, dan Korting, en vul een percentage of bedrag in. Je product blijft staan; de korting komt als eigen regel erbij. Het totaal zegt nu ook "met btw" als je prijzen inclusief btw zijn.

## 0.4.63

- **Prijslijst** als eigen pagina (onder Meer): je vaste prijzen voor werk en producten op één plek, toevoegen, wijzigen en verbergen. Het dagboek heeft een knop erheen.

## 0.4.62

- Dagboek: de tegels (soorten werk en producten) zijn weer aan te tikken.

## 0.4.61

- Dagboek: het Hoeveel-veld met - en + staat weer netjes naast elkaar (was een rood blok).

## 0.4.60

- **Prijzen inclusief btw** (voor wie aan particulieren verkoopt): kies bij Instellingen → Btw "Mijn prijzen zijn inclusief btw". Je typt de prijs die de klant betaalt; de btw wordt eruit gerekend. Bestaande facturen en andere btw-keuzes blijven precies gelijk.

## 0.4.59

- Jouw slimme administratie in de zijbalk vindt de add-on nu ook in de nieuwste Home Assistant (opende eerst niet).

## 0.4.58

- **Jouw slimme administratie** staat als eigen item in de zijbalk van Home Assistant (alleen voor beheerders, alleen als Administratie voor dit huis open staat). Het opent meteen je administratie. Gaat Administratie dicht, dan verdwijnt het item vanzelf.
- **Facturen, meer administraties in één huis:** werken er in huis meer mensen voor zichzelf, dan maakt het hoofdaccount bij **Instellingen → Administraties** voor iedereen een eigen administratie: eigen nummers, klanten, mail en facturen. Bovenaan kies je welke je ziet. De bestaande administratie blijft de eerste; heb je er maar één, dan verandert er niets.
- Op de website kan een gezinslid met een eigen Mijn Slimme-account bij zijn eigen administratie (het hoofdaccount vult zijn e-mailadres in).
- Het mailwachtwoord van een extra administratie staat, net als dat van de eerste, alleen in de add-on: **Configuratie → facturen_extra_wachtwoorden** (de naam van de administratie en het wachtwoord). Daarna de add-on opnieuw starten.

## 0.4.57

- **Privé / loon** in Administratie: geld dat je jezelf betaalt deel je bij Bank in als Privé / loon. Het telt niet als kosten. In het Overzicht zie je het apart, met de tegel **Blijft in de zaak** (winst min privé).

## 0.4.56

- **Facturen wordt Administratie:** alles van Facturen blijft (dagboek, facturen, klanten, projecten, WhatsApp-werkbon). Er komt bij:
  - **Overzicht** met **Te doen** bovenaan (te late facturen, afschrijvingen indelen, geaccepteerde offertes), omzet, kosten, winst en btw per kwartaal, en een download voor de boekhouder.
  - **Offertes**: maken, mailen, op geaccepteerd of afgewezen zetten, en met één knop een factuur ervan maken.
  - **Bank**: een afschrift van je bank inlezen (CAMT.053 of CSV). Betaalde facturen gaan vanzelf op betaald, kosten deel je in per soort.
  - Bij **Facturen**: per factuur **betaald**, **open** of **te laat**, knoppen Open / Te laat / Betaald, zoeken, en **Stuur herinnering** bij een te late factuur.
  - Op de telefoon een balk onderin. Wie het dagboek gebruikt, begint zoals altijd in het **Dagboek**.
- Je gegevens blijven staan: er komen alleen nieuwe vakjes en lijsten bij. Je kleuren blijven hetzelfde.

## 0.4.54

- **Facturen, particuliere klanten:** bij een klant kun je aanvinken **Dit is een particulier**. Particulieren staan in Klanten in een eigen mapje en in de keuzelijsten onder Particulieren. In het dagboek hoef je voor een particulier geen project te kiezen: de factuur gaat naar die persoon, met diens adres. Werk je voor een bedrijf bij een particulier, dan blijft het project **Particulier** onder die klant gewoon bestaan.

## 0.4.53

- **Facturen, meerwerk per dag op één regel:** maak je een factuur uit het dagboek en staat er op één dag meer meerwerk, dan kun je met een vinkje **Meerwerk per dag op één regel** alles samen op één regel zetten (bijvoorbeeld "Meerwerk: stopcontact verlegd, 2x plint"). Het totaal blijft gelijk. Het vinkje wordt onthouden.

## 0.4.52

- **Facturen, korting op de telefoon:** een telefoon heeft bij cijfers geen %-toets. Bij **Korting op alles** zijn er nu twee knoppen: **% eraf** en **Euro eraf**. Naast het kortingvakje van een regel staat een knop **%**.

## 0.4.51

- **Facturen, onkosten met bon:** het dagboek heeft een nieuwe tegel **Onkosten**, bijvoorbeeld voor parkeren. Vul het bedrag in zoals het op de bon staat (met btw) en kies eventueel een foto van de bon. Het bedrag zonder btw wordt vanzelf uitgerekend. Onkosten komen nooit op de gewone factuur. In het dagboek staan ze apart, met **Bon** om de foto te bekijken en een eigen knop **Onkostenfactuur maken**. De bonnen komen als bijlage-pagina's achter in de pdf, dus ze gaan ook mee met de mail.
- **WhatsApp-werkbon:** stuur je een foto van een parkeerbon, dan leest Claude het bedrag. Na **Klopt** komt het als onkosten met de bon in je dagboek.

## 0.4.50

- **Facturen, dienst of product:** bij **Soorten werk en prijzen** kies je nu per soort **Dienst (werk)** of **Product (geleverd)**. Zo'n product kan bijvoorbeeld een mini-pc zijn. In het dagboek staan de knoppen dan in groepjes: **Werk**, **Producten** en **Iets anders**. Bestaande soorten zijn een dienst.

## 0.4.50

- **Facturen, reparatie:** op de iPad in de Home Assistant-app (ook via Nabu Casa) gaven **Preview PDF** en **Pdf bekijken** een foutmelding (401), omdat de pdf in een nieuw venster buiten Home Assistant opende. Nu zie je de factuur in Facturen zelf, alle pagina's onder elkaar. Met **Delen of bewaren** krijg je de echte pdf (bewaren, printen, mailen).

## 0.4.49

- **Facturen, Nu niet op deze factuur:** haal je op een nieuwe factuur een regel uit het dagboek weg, dan zie je hem onder de regels bij **Nu niet op deze factuur**. Met **Terug** zet je hem weer op de factuur, met **Uit dagboek** haal je hem helemaal weg. Bij **Maak factuur** worden alleen de regels die op de factuur staan als gefactureerd afgevinkt. De weggehaalde regels blijven open in je dagboek. Eerder werden die ook afgevinkt.

## 0.4.48

- **Facturen, regels uit het dagboek weghalen:** haal je op een nieuwe factuur een regel uit het dagboek weg, dan staat er nu bij dat die alleen van de factuur af gaat en in je dagboek blijft staan. Haal je alle regels weg, dan kun je ze daar met **Ook uit het dagboek halen** in één keer uit je dagboek halen. Je drukt dan twee keer, voor de zekerheid.

## 0.4.47

- **Facturen, korting per regel:** elke regel op een nieuwe factuur heeft nu een vakje **Korting**. Typ een bedrag (25) of een percentage (10%). Op de regel zie je meteen wat er overblijft. Op de factuur komt de korting als eigen regel direct onder die regel, met hetzelfde btw-tarief. Een korting uit het dagboek komt vanzelf in het vakje van de regel erboven. De knop voor korting over de hele factuur heet nu **+ Korting op alles**.

## 0.4.46

- **Facturen, korting:** in het dagboek staat een nieuwe tegel **Korting**. Vul het bedrag in, dan gaat het er altijd af (een min-bedrag), ook als je geen min typt. Op een nieuwe factuur zet **+ Korting** er een kortingsregel bij: typ een bedrag (50) of een percentage (10%). Het percentage wordt berekend over de regels die er al staan. Korting kan geen vaste knop zijn.
- **WhatsApp-werkbon:** typ je "10% korting" of "50 euro eraf", dan komt de korting in het voorstel en daarna als min-regel in je dagboek.

## 0.4.45

- **Facturen, eenheden:** een soort werk heeft nu een prijs **per stuk, per meter, per m² of per uur** (kies bij **Soorten werk en prijzen** onder **Per**). Kommagetallen kunnen ook, bijvoorbeeld 12,5 m. Op de tegel, in het totaal en op de factuur staat de eenheid erbij ("12,5 m Blad monteren", "Blad monteren per m"). Oude soorten werk blijven per stuk.
- **Facturen, Meerwerk:** nieuwe tegel **Meerwerk** in het dagboek. Die werkt als Iets anders, met "Meerwerk:" vooraan, zodat het op de factuur herkenbaar is. Ook bij Iets anders kies je nu per stuk, meter, m² of uur.

## 0.4.44

- **Facturen, Klopt dit?:** nieuwe knop **Preview PDF**. Je ziet de factuur zoals hij eruit gaat zien, met groot CONCEPT erover. Er wordt dan nog niets vastgelegd en er gaat geen nummer af; dat gebeurt pas bij **Maak factuur**.

## 0.4.43

- **Facturen, projecten:** een soort werk kan nu bij één project horen. Die knop zie je alleen als je dat project kiest. Je maakt zo'n knop met **Iets anders** en het vinkje **Als vaste knop bij dit project bewaren**, of bij **Soorten werk en prijzen** onder **Bij welk project?**.

## 0.4.42

- **Facturen, dagboek:** tik alles aan wat je op een dag gedaan hebt, met − en + op elke tegel. Onder de tegels zie je meteen het totaal, zodat je niets meer met de hand hoeft uit te rekenen. Standaard komt zo'n dag als één regel met het totaal op de factuur. Met het vinkje **Elke handeling apart** krijgt elk ding een eigen regel.
- **Facturen, projecten:** een project kan **eigen prijzen** hebben (vinkje bij het project onder Klanten). Vul alleen in wat anders is; de rest houdt de gewone prijs.
- Het formulier begint nu met Voor wie en Project, want de prijzen kunnen per project anders zijn.

## 0.4.41

- **Facturen, reparatie:** kwam je vanuit het dagboek bij Nieuwe factuur en koos je daar een andere klant, dan bleven de regels van de vorige klant staan (sinds 0.4.37). Nu komen de open dagen van de nieuw gekozen klant erin. Staat er bij die klant niets open, dan begin je met een lege regel. Na **Los van het dagboek** blijven je regels gewoon staan.

## 0.4.40

- **Facturen, dagboek:** werk dat **meer dagen** duurt (bijvoorbeeld één keuken in twee dagen) schrijf je in één keer op: tik onder Datum op **+ Meer dagen** en kies de laatste dag. Op de factuur staat dan "ma 7 t/m di 8 dec: Keuken plaatsen". Bij factureren per week telt de eerste dag.

## 0.4.39

- **Facturen, dagboek:** kies je bij Project **Particulier**, dan verschijnt ernaast het veld **Naam of adres** (mag leeg), bijvoorbeeld "Fam. Jansen, Dorpsweg 12, Spijkenisse". Op de factuur: "(Particulier, Fam. Jansen, Dorpsweg 12, Spijkenisse)".

## 0.4.38

- **Facturen, dagboek:** in de projectlijst staan nu drie vaste keuzes bovenaan: **Geen project**, **+ Nieuw project** en **Particulier**. Kies je Particulier, dan komt "(Particulier)" achter de regel op de factuur. Daarvoor maakt het kastje per klant vanzelf een project "Particulier" aan.
- **Factuur per week:** staan er bij een klant dagen uit meer weken open, dan komt er per week een knop **Factuur week 50** (maandag t/m zondag) naast **Factuur van alles**. Op die factuur komen alleen de dagen uit die week; de rest blijft open staan.
- Op de factuurregel staat nu altijd eerst de **aannemer**, dan het **project** en dan wat je erbij schreef: "wo 9 dec: Keuken plaatsen (Dura, Zuiderhagen, 12)".

## 0.4.37

- **Facturen, projecten:** bij een project kun je nu ook de **aannemer** invullen (bijvoorbeeld Dura), bij "+ Nieuw project" in het dagboek of later bij Klanten → het project. Die staat dan achter de projectnaam, op het scherm en op de factuurregel: "ma 7 dec: Keuken plaatsen (Nieuwbouw De Weide, Dura)".
- **Project moet je nu kiezen:** de lijst begint op "Kies een project…" (ook na elke keer opschrijven). Opschrijven kan pas als je een project of **Geen project** gekozen hebt. Kies je een andere klant, dan licht de projectlijst op en klapt hij open als de iPad dat toelaat. Het vorige project wordt niet meer onthouden.

## 0.4.36

- **Facturen, werkdagboek:** naast je soorten werk staat nu de knop **Iets anders**. Daar vul je zelf in wat je gedaan hebt en de prijs per stuk, voor die ene keer (handig voor afwijkend werk). Het komt gewoon op de factuur van die klant.
- Bij het opschrijven zie je nu altijd **voor welke klant** het is, ook als je maar één klant hebt. Bij "Nog niet gefactureerd" staat de naam van de klant er altijd bij.

## 0.4.35

- Een automatisering of script mag nu een **Spotify-afspeellijst** of een eigen mediabestand afspelen (`spotify://…`, `media-source://…`). Die telden eerst als "nieuwe link" en werden geweigerd. Gewone webadressen (http, www) blijven geweigerd.

## 0.4.34

- Nieuw bij **Rechten**: **Kleine reparaties vanzelf** (staat standaard uit). Zet je hem aan, dan mag het portaal een bekend, klein probleem meteen herstellen zonder het eerst te vragen. Alleen herstellingen die al vaak goed gingen en weinig risico hebben; het kastje rekent dat zelf na en weigert anders. Eerst een back-up, je ziet het in je portaal als "Vanzelf hersteld" en zet het 30 dagen lang met één tik terug. Nooit sloten, alarm, camera's, kranen of de verwarming uit. Alleen een beheerder zet hem aan, en de optie `rechten_uit` zet hem niet aan.
- Het portaal ziet nu ook **fouten die Home Assistant zelf meldt** (Reparaties en het systeemlog), zodat wij een storing eerder zien. Het kastje stuurt alleen een kale samenvatting (integratie, soort fout, hoe vaak); namen, adressen, apparaten en IP-adressen haalt het eruit. Het kastje leest dit hooguit één keer per 10 minuten en verandert niets.

## 0.4.33

- Nieuwe optie **rechten_uit** (tijdelijk, standaard uit). Aan: de rechten staan voorlopig uit. Iedereen in huis mag alles (behalve accounts op "geen toegang" en koppelingen zoals MQTT), en alle schakelaars bij Rechten tellen als aan. De vaste grenzen blijven: nooit sloten, alarm, camera's, garagedeur of poort, de verwarming uit. Een bestaand script dat je zelf maakte, mag dan ook vanuit een automatisering of een knop starten, als het kastje het script heeft nagekeken en er niets van die grenzen in zit (ook niet in een script dat het weer start). Wat bij Rechten staat, blijft bewaard en geldt weer zodra je de optie uitzet.

## 0.4.32

- Nieuw op je dashboards: een **meldingenstrook** die alleen verschijnt als er iets is. Een raam of deur die al even openstaat, regen op komst, een batterij die bijna leeg is of een apparaat dat al een uur niet bereikbaar is. Tik op een melding en je ziet meteen welk apparaat het is. Het kastje controleert deze strook net als de andere tegels; de strook leest alleen en bedient niets.

## 0.4.31

- De letters van Jouw slimme huis en Facturen zitten nu in de add-on zelf. Er wordt niets meer bij Google opgehaald, dus Google ziet niet meer wie het scherm opent.

## 0.4.30

- Facturen: projecten staan nu bij **Klanten**. Open een klant en je ziet onderaan zijn projecten: wijzigen, op klaar zetten, weghalen of alvast een nieuw project maken.
- Een project weghalen kan nu ook als je er al dagen op hebt opgeschreven. Die dagen blijven in je dagboek staan, alleen zonder project. Staat het project al op een factuur, dan blijft het (zet het dan op klaar).

## 0.4.29

- Facturen: bij een nieuwe factuur zet je regels met de knopjes ↑ en ↓ in de goede volgorde. Zo staan ze ook op de factuur.

## 0.4.28

- Facturen: **Logo weghalen** vraagt eerst of je het zeker weet. Eén verkeerde tik haalde je logo meteen weg.

## 0.4.27

- Facturen ziet er een stuk mooier uit: een kleurband bovenaan, een gekleurde kop boven de regels, het totaal in een blok en de betaalgegevens netjes eronder.
- Zet je eigen logo op je facturen: Instellingen → Uiterlijk van de factuur → Logo kiezen. Een foto of plaatje (jpg of png) wordt vanzelf verkleind. Kies er ook een stijl bij, bijvoorbeeld Zwart en goud of Blauw en koper.
- Een gemaakte factuur houdt zijn eigen logo en stijl. Kies je later een ander logo, dan veranderen je oude facturen niet mee.
- Nieuw bij Btw: **Btw verlegd**, voor wie als onderaannemer werkt (bijvoorbeeld in de bouw). Er komt dan geen btw op de factuur, wel "Btw verlegd" en het btw-id van je klant. Dat btw-id vul je in bij Klanten; zonder btw-id maakt Facturen bij btw verlegd geen factuur.

## 0.4.26

- Een gekoppelde auto telt niet meer als stekker of thermostaat. Het portaal kon het laden en de klimaatregeling van een auto schakelen alsof het een stekker of de verwarming was. Dat staat nu standaard dicht. De standen van de auto (accu, bereik) zie je gewoon.
- Wil je het laden en voorverwarmen wel via het portaal bedienen, dan zet een beheerder bij Rechten **Auto bedienen** aan. Het slot, de ramen en de klep van een auto kan het portaal nooit bedienen, ook niet in een automatisering.
- Stond er op je Thuis-scherm al een tegel voor je auto, dan keurt het kastje je tegels na deze update één keer opnieuw. Je ziet die tegel nog, maar hij werkt pas als Auto bedienen aan staat.
- Het minimum voor de verwarming geldt niet voor de klimaatregeling van een auto: die zet het kastje nooit hoger.

## 0.4.25

- Facturen kan nu ook op de website, in het portaal, en niet alleen in Home Assistant. Dat kan alleen het hoofdaccount van het huis. De beheerder van de dienst, gezinsleden en tablets kunnen het niet openen. Het portaal geeft elk verzoek door aan dit kastje. De facturen blijven hier staan; het portaal bewaart ze niet en schrijft ze niet in het logboek.
- Het scherm in Home Assistant en de website gebruiken dezelfde factuurgegevens op het kastje.

## 0.4.24

- Facturen heeft een werkdagboek. Zet eerst neer wat je doet en wat je per stuk rekent (bijvoorbeeld "Blokjes plaatsen, € 12,50"). Daarna schrijf je elke dag met een paar tikken op wat je gedaan hebt: soort werk, hoeveel, en als je wilt waar. Aan het eind van de week tik je op Factuur maken. Alle dagen staan dan als regels op een nieuwe factuur, die je nog kunt nakijken en aanpassen voordat hij vastligt.
- Wat op een factuur staat, kan niet meer uit het dagboek weg. Maak je een creditfactuur, dan komen die dagen weer vrij, zodat je ze opnieuw kunt factureren.
- Projecten: kies bij het opschrijven op welk project je gewerkt hebt (bijvoorbeeld "2 keukens op Dorpsweg 12"), of maak er meteen een nieuw. De projectnaam komt op de factuur. In het dagboek zie je per project wat er openstaat, en je kunt per project of alles in één keer factureren. Een project dat af is zet je op klaar.
- Een nieuwe prijs geldt alleen voor wat je daarna opschrijft. Wat al in het dagboek staat, houdt de oude prijs.
- Het dagboek staat op het kastje, net als de rest van Facturen. Er gaat niets van naar het portaal.

## 0.4.23

- Nieuw: Facturen. Een klein onderdeel om facturen te maken, met klanten, een pdf per factuur, creditfacturen en mail naar je eigen adres (en als je wilt naar de klant). Alles staat op het kastje zelf, in de map van de add-on, en gaat mee in de back-up van de add-on. Er gaat niets van naar het portaal.
- Facturen staat alleen open als het portaal dat voor dit huis aanzet; het kastje onthoudt dat, ook als het portaal even weg is. Gebruiken kan alleen een beheerder van Home Assistant met een eigen account (geen tablet).
- Is het portaal niet bereikbaar, dan staat er op het Rechten-scherm een knop Facturen, zodat je toch kunt factureren.
- Nieuwe optie `facturen_mail_wachtwoord` voor het wachtwoord van de mail. Het staat alleen in de instellingen van de add-on, nooit in het scherm, de database of het logboek.
- Gaat er in Facturen iets mis, dan is alleen Facturen even niet beschikbaar; de rest van de add-on werkt gewoon door.

## 0.4.22

- Voorbereiding op het detailvenster in de app (lang op een tegel drukken). Voor een tegel die op je Thuis-scherm staat mag de app nu ook: een lamp een kleur of wittint geven, de temperatuur instellen op een kleine (platte) thermostaattegel, en bij muziek een bron kiezen, naar het vorige of volgende nummer gaan en zachter of harder zetten, ook op een kleine tegel. Bij de eenvoudige tegels (ouderenmodus) blijft het zoals het was. Je grenzen voor de temperatuur blijven gelden.
- De app kan de hoes laten zien van wat er op een speler van je Thuis-scherm speelt, en de afspraken van een agenda die op je Thuis-scherm staat. Het kastje controleert zelf dat die speler of agenda op het scherm staat. Van een afspraak gaan alleen de titel en het begin mee, niet de beschrijving, plaats of wie er komt. Camerabeelden gaan nooit via het portaal.
- Stond er op je Thuis-scherm een kleine thermostaattegel, dan keurt het kastje je tegels na deze update één keer opnieuw. Staat de add-on op "maximaal laag risico", dan zie je die tegel nog wel, maar kun je hem in de app niet bedienen (een temperatuur instellen is "midden").
- Het scherm in Home Assistant (Jouw slimme huis) mag de dashboardbouwer van het portaal gebruiken: dashboards bekijken, tegels kiezen en een aanpassing opslaan. Opslaan loopt via de gewone weg: het kastje controleert de aanpassing en maakt een backup.

## 0.4.21

- Een lampgroep opheffen (een lamp naar Ontkoppel slepen, of de laatste lamp eruit) kan nu ook bij een groep die je ooit een andere naam hebt gegeven. Eerder weigerde het kastje dat ("deze groep heeft in Home Assistant een ander id dan zijn naam"). Draai je het terug, dan komt de groep precies zo terug als hij was: hetzelfde id (dus je dashboards en automatiseringen blijven kloppen), dezelfde naam, hetzelfde icoon, dezelfde kamer en dezelfde lampen.

## 0.4.20

- Tegels slepen in Mijn huis werkt nu ook binnen Home Assistant (Jouw slimme huis): de volgorde in een kamer bewaren, een lampgroep maken door een lamp op een andere te slepen, en een lamp uit een groep halen via het vak Ontkoppel. Dat werd binnen Home Assistant nog tegengehouden ("niet beschikbaar in Home Assistant"); in het portaal in de browser werkte het al. De regels blijven gelijk: het kastje controleert elke aanpassing en je account moet het mogen.

## 0.4.19

- Veiliger: het scherm van het portaal in Jouw slimme huis draait binnen Home Assistant. Het kastje toont het nu alleen als het door ons ondertekend is (net als de dashboardkaart), en nooit een oudere uitgave dan het al had. Je merkt er verder niets van. Is het portaal nog niet bijgewerkt, of klopt er iets niet, dan zie je tijdelijk alleen Rechten, met een melding; de rechten kun je dan gewoon bekijken en wijzigen.
- Tekst in Rechten bij "Eigen scripts op het Thuis-scherm" verduidelijkt: met zo'n knop kan de app het script alleen starten.

## 0.4.18

- Een knop op het Thuis-scherm mag nu ook een script starten dat je zelf in Home Assistant hebt gemaakt (bijv. Naar bed), als een beheerder dat per script toestaat in Jouw slimme huis → Rechten, onder "Eigen scripts op het Thuis-scherm". Daar staan de scripts waar een knop om vraagt. Alleen starten, niet uitzetten of wijzigen, en het portaal kan het niet zelf aanzetten. Zet je een script weer uit, dan werkt de knop meteen niet meer.

## 0.4.17

- Je minimumtemperatuur geldt nu voor het hele huis, niet alleen voor de assistent. Zet een automatisering, een script (zoals Naar bed), de app of iemand aan de knop een verwarming lager dan je minimum, dan zet het kastje hem binnen een minuut terug en schrijft het dat in het logboek. Een verwarming die uit staat of koelt blijft zoals hij is. Blijft iets hem steeds weer laag zetten, dan stopt het kastje na 3 keer voor dat uur en meldt het dat. Dit werkt alleen als Temperatuur regelen aan staat in Rechten.

## 0.4.16

- Het nieuwe Thuis-scherm in de app van Jouw slimme huis kan nu ook muziek, sfeerknoppen, de robotstofzuiger, knoppen en hulpschakelaars (zoals de nachtstand) bedienen. Alleen wat als tegel op jouw Thuis-scherm staat, en het kastje controleert dat zelf: elke tegel wordt vooraf gekeurd, en wat niet mag (sloten, alarm, een script dat niet via het portaal gemaakt is) komt er niet op. Een sfeerknop mag lampen ook op een kleur of wittint zetten. Een tegel die het kastje bij het keuren goedkeurt, werkt ook als je erop tikt.
- Een tik op een tegel gaat sneller: het kastje wacht niet meer even om na te meten.
- Een lampgroep opheffen door te slepen kan nu ook bij een groep die je zelf in Home Assistant hebt gemaakt (Helpers → Groep), niet alleen bij groepen uit het portaal. Terugdraaien maakt de groep opnieuw, met dezelfde naam, lampen en kamer.

## 0.4.15

- Gaat een stekker in een lampgroep als lamp tellen, dan komt die lamp nu in dezelfde kamer als de stekker. Zo blijft de groep in de kamer staan.

## 0.4.14

- De glas-tegel (kaart 0.6.0) kent nu ook knoppen (naar een tabblad of één actie, bijv. een playlist of tv-app), een robotstofzuiger, een camera, een agenda, sfeerknoppen met een rijtje acties en een muziektegel die uitklapt met een grote hoes. Het kastje controleert die tegels.
- Een knop of sfeertegel die een actie aanroept die al op het dashboard stond, of een camera die er al op stond, telt niet als iets nieuws. Zo kan een bestaand dashboard ter plekke naar glas-tegels.

## 0.4.13

- Lampgroepen aanpassen door te slepen in het portaal: een lamp erbij of eruit bij een bestaande lampgroep (alleen groepen die als helper in Home Assistant staan, niet die van een Hue-bridge). Een groep die via het portaal gemaakt is, kan ook weer opgeheven worden. Terugdraaien zet de oude lampen terug.

## 0.4.12

- Ook de glas-tegel (kaart 0.5.4) kan bij een meetwaarde een tweede waarde tonen, helemaal rechts op de regel (bijv. de vochtigheid naast de temperatuur). Het kastje controleert die sensor.

## 0.4.11

- De tweede waarde op een meetwaardetegel staat nu rechts naast de hoofdwaarde (kleiner) in plaats van eronder.

## 0.4.10

- Meetwaardetegels kunnen een tweede waarde tonen, bijvoorbeeld de vochtigheid onder de temperatuur. Het kastje controleert dat die sensor bestaat.

## 0.4.9

- Meetwaardetegels tonen een vast aantal decimalen (1,80 in plaats van 1,8).
- Een voorstel mag de tegelstijlen van een bestaand dashboard bijwerken, maar alleen naar de huisstijl die met deze add-on meekomt (op kleuren en hoekronding na). Zo komt zo'n verbetering ook in een dashboard dat er al stond.

## 0.4.8

- Lampgroep: een voorstel kan een paar lampen of stekkers samen laten werken als één lamp (een groep in Home Assistant). Een stekker gaat daarvoor als lamp tellen. Het kastje controleert alles opnieuw, onthoudt wat het aanmaakte en haalt bij terugdraaien precies dat weer weg.
- (De routes daarvoor stonden per ongeluk al in 0.4.7, nog zonder gebruik.)

## 0.4.7

- De add-on meldt zijn echte versie weer aan het portaal (bleef sinds 0.4.3 op 0.4.3 staan).

## 0.4.6

- Dashboardvoorstellen mogen de nieuwe mediategel van de glas-tegel gebruiken (muziek en tv, kaart 0.5.0). Het kastje controleert dat de tegel een bestaande mediaspeler bedient.

## 0.4.5

- Het scherm in Home Assistant handelt verzoeken nu tegelijk af (max. 4). Daardoor verschijnt de wachttekst ook
  terwijl de assistent nog aan een antwoord werkt, in plaats van pas daarna.

## 0.4.4

- In de chat zie je tijdens het wachten wat de assistent doet ("Ik kijk in het logboek…"), en onder het gesprek een
  balk met hoeveel van je assistent-tegoed voor deze maand gebruikt is.

## 0.4.3

- Het tabblad **Rechten** heeft nu dezelfde opmaak als Mijn kastje: glazen vlakken op de achtergrond van Jouw slimme
  huis, en een schakelaar die aan staat wordt crème, net als een tegel die aan staat.

## 0.4.2

- De assistent kan dashboards bouwen met de nieuwe tegels (glas-tegel). De add-on controleert ook die tegels: alleen
  bekende instellingen, en een sfeertegel mag alleen een bestaande scène of een script starten (met dezelfde regels
  als elke andere actie).

## 0.4.1

- **Sleutel voor het dashboard**: zolang het kastje verbinding heeft met Jouw slimme huis, vernieuwt de add-on elke
  12 uur een sleutel voor de dashboardkaart (`www/glas-tegel/sleutel.json`, 10 dagen geldig). Is er 10 dagen geen
  verbinding, of is de dienst gestopt, dan gaan de tegels op slot. Home Assistant zelf en het Thuis-dashboard blijven
  gewoon werken. Vanaf 7 dagen zonder verbinding staat er een waarschuwing op het dashboard.

## 0.4.0

- **Eigen dashboardkaart**: de add-on zet de tegels van Jouw slimme huis (glas-tegel) in Home Assistant en houdt ze
  bij. Alleen een kaart met onze handtekening wordt geaccepteerd, en nooit een oudere versie. De kaart staat in
  `www/glas-tegel/`. Stop je met de dienst, dan halen we hem weg en houd je het standaarddashboard van Home Assistant.
- Daarvoor vraagt de add-on nu toegang tot de configmap van Home Assistant. Hij schrijft daar alleen in
  `www/glas-tegel/` en leest er verder niets.

## 0.3.8

- **Bouw een dashboard**: de assistent mag nu zelf nieuwe dashboards maken (na jouw Goedkeuren), zoveel als je
  wilt (max. 50). Een dashboard dat hij zelf maakte, mag hij daarna ook aanpassen. Bestaande dashboards blijven
  alleen aan te passen als ze in de opties onder `dashboards` staan. Terugdraaien haalt een nieuw dashboard weer weg.

## 0.3.7

- Tegel ingedrukt houden werkt nu ook in de Home Assistant-app (Jouw slimme huis): opslaan van naam en icoon werd
  daar nog tegengehouden.

## 0.3.6

- Nieuw recht **Apparaten hernoemen** (standaard uit). Staat het aan, dan kun je in het portaal onder Mijn huis een
  tegel ingedrukt houden en de naam en het icoon van dat apparaat wijzigen. Het wordt in Home Assistant zelf
  opgeslagen, dus je ziet het ook in de app en je dashboards. De add-on staat alleen naam en icoon toe (geen andere
  velden), alleen voor apparaten van de bewoner, en onthoudt de oude naam zodat het terug kan.

## 0.3.5

- Rechten: de vijf hoofdschakelaars zijn nu grote schakelaars, met de stand ernaast ("Staat aan" / "Staat uit").
  Het oude vinkje met "uit" erachter leek een knop om iets uit te zetten. Je kunt op de hele rij tikken. Staat alles
  uit, dan staat bovenaan een rode melding dat de assistent nu niets mag.

## 0.3.4

- Rechten: duidelijker dat de schakelaars van het huis de hoofdschakelaars zijn. Staat er een uit, dan zie je bij
  "Wie mag wat?" welke vinkjes daardoor niets doen (doorgestreept, met uitleg). "aan/uit" verandert meteen mee, en
  zolang je iets niet hebt opgeslagen blijft onderaan een balk staan met de knop Opslaan.
- Het versienummer in het log klopt weer met de add-on.

## 0.3.3

- Kledingkast: een nieuwe persoon blijft staan, ook als er nog niets in diens kast zit.

## 0.3.2

- De **Kledingkast** werkt nu ook in Jouw slimme huis in Home Assistant: kleding en een foto voor de paspop toevoegen,
  outfitvoorstellen en passen. Alleen deze twee soorten verzoeken mogen een foto meesturen (max. 8 MB); de rest blijft
  klein.

## 0.3.1

- Rechten: nieuwe keuze **Geen toegang** (alles uit). Accounts die een koppeling zijn in plaats van een persoon (zoals
  MQTT, Zigbee2MQTT, Node-RED of ESPHome) staan daar standaard op, ook als ze nog nooit zijn opgeslagen. Een account
  met geen toegang kan ook nooit rechten wijzigen.

## 0.3.0

- Het menu-item heet nu **Jouw slimme huis** en toont het hele portaal (Assistent, Mijn huis, Aanpassingen, Mijn
  kastje), zonder inlogcode: je bent al ingelogd in Home Assistant.
- Nieuwe tab **Rechten**: wat de assistent in huis mag, de temperatuurgrenzen en wie wat mag (per account van Home
  Assistant). Alleen een beheerder van Home Assistant kan dit wijzigen, en nooit vanaf een account dat als tablet
  staat. Een tablet kan nooit goedkeuren of terugdraaien. Het portaal ziet de rechten wel, maar kan ze niet wijzigen.
- Let op: de oude schakelaars (helpers `input_boolean.assistent_mag_...`) tellen niet meer. Bestaan ze nog, dan neemt
  de add-on hun stand één keer over. Anders staat alles uit tot een beheerder het onder Rechten aanzet.
- Temperatuurgrenzen van de add-on: tussen 10 en 25 °C. Daarbinnen kiest de bewoner zijn eigen grenzen (standaard
  16–22 °C).
- Zonder verbinding met het portaal werkt de tab Rechten gewoon; de rest toont een melding.

## 0.2.2

- Eerste versie die je via de updateknop van Home Assistant krijgt (vanaf GitHub).
- Het versienummer in het log klopt weer met de add-on.

## 0.2.1

- De chat herstelt zelf een stil weggevallen verbinding.

## 0.2.0

- Menu-item **Assistent** in de zijbalk van Home Assistant.
