// Facturen in de add-on (0.4.23, werkdagboek 0.4.24, ook op de website 0.4.25). Eenvoudige eigen code, geen framework.
// Praat alleen met het kastje, over de websocket van de add-on (../../ws, dezelfde herkomst). De pdf is een gewone
// GET op pdf/<id>. Alle adressen zijn relatief (geen pad dat met een schuine streep begint), zodat het achter de
// ingress van Home Assistant werkt. Gegevens altijd met textContent op het scherm, nooit als losse html.
'use strict';

// Twee manieren (0.4.25): in Home Assistant levert de add-on deze pagina (…/lokaal/facturen/) en praten we over de
// websocket van de add-on. Op de website levert het portaal hem (…/facturen/) en gaat elk verzoek als POST naar het
// portaal (../api/facturen), dat het via de huisverbinding aan het kastje doorgeeft.
const VIA_PORTAAL = !location.pathname.includes('lokaal/facturen/');

// In het portaalscherm (iframe in een pagina van dezelfde herkomst): doorzichtige achtergrond. Los geopend
// (noodpagina, of direct in Home Assistant): eigen achtergrond en een kop met een weg terug.
(function () {
  let inFrame = false;
  if (VIA_PORTAAL) { const t = document.getElementById('terug'); if (t) t.setAttribute('href', '../'); }
  try {
    const basis = location.href.split(VIA_PORTAAL ? 'facturen/' : 'lokaal/facturen/')[0];
    inFrame = window.parent !== window.self && window.parent.location.href.startsWith(basis);
  } catch (e) { inFrame = false; }
  if (inFrame) document.documentElement.classList.add('in-frame');
  // Administratie op het web: rustig zakelijk thema. In Home Assistant en via het portaal: de kleuren van het huis.
  if (location.pathname.includes('administratie/app')) document.documentElement.classList.add('zakelijk');
})();

const $ = (id) => document.getElementById(id);
const staat = {
  status: null,
  weggezet: [],           // dagboekregels die je van de nieuwe factuur haalde (0.4.49)
  inst: null,
  klanten: [],
  klantBewerk: null,      // id of 'nieuw'
  laatste: null,          // laatst gemaakte factuur
  aanvraag: null,         // voorkomt dubbele factuur bij dubbel drukken
  klaarNa: null,          // na een creditfactuur: toon het klaar-scherm
  bezig: false,
  adm: '',                // 0.4.58: gekozen administratie ('' = de hoofdadministratie)
  adms: null,             // de administraties waar je bij mag (null: dit kastje of deze app kent ze niet)
  admBeheer: false,       // jij mag administraties maken en beheren
};
const ADM_SLEUTEL = 'facturen-administratie';
try { staat.adm = localStorage.getItem(ADM_SLEUTEL) || ''; } catch (e) { staat.adm = ''; }

// ---------- verbinding met het kastje ----------
const GEEN_VERBINDING = 'Geen verbinding met het kastje. Probeer het zo nog eens.';
const WACHT_MS = 90000;  // mailen kan even duren
const sok = { ws: null, open: null, nr: 0, wacht: new Map() };

function verbind() {
  if (sok.ws && sok.ws.readyState === WebSocket.OPEN) return Promise.resolve(sok.ws);
  if (sok.open) return sok.open;
  sok.open = new Promise((ok, mis) => {
    const url = new URL('../../ws', location.href);
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    let ws;
    try { ws = new WebSocket(url.href); } catch (e) { sok.open = null; mis(new Error(GEEN_VERBINDING)); return; }
    let geopend = false;
    ws.onopen = () => { geopend = true; sok.ws = ws; sok.open = null; ok(ws); };
    ws.onclose = () => {
      if (sok.ws === ws) sok.ws = null;
      sok.open = null;
      for (const w of sok.wacht.values()) w.mis(new Error(GEEN_VERBINDING));
      sok.wacht.clear();
      if (!geopend) mis(new Error(GEEN_VERBINDING));
    };
    ws.onerror = () => {};
    ws.onmessage = (e) => {
      let b;
      try { b = JSON.parse(e.data); } catch (er) { return; }
      if (b && b.type === 'welkom' && b.versie) {  // 12-12: na een update van de add-on de nieuwe app laden (als het kan)
        if (staat.versie && staat.versie !== b.versie) staat.nieuweVersie = true;
        staat.versie = b.versie;
        return;
      }
      if (!b || b.type !== 'facturen_antwoord') return;  // welkom e.d. negeren
      const w = sok.wacht.get(b.nr);
      if (w) { sok.wacht.delete(b.nr); w.ok(b); }
    };
  });
  return sok.open;
}

// Eén verzoek aan de module: api('GET', 'api/klanten'), api('POST', 'api/klanten', {...}).
async function apiViaPortaal(methode, pad, body) {
  const [p, q] = pad.split('?');
  const verzoek = { methode, pad: p, query: q || '' };
  if (methode !== 'GET') verzoek.body = body || {};
  if (staat.adm) verzoek.administratie = staat.adm;
  const ctrl = new AbortController();
  const klok = setTimeout(() => ctrl.abort(), WACHT_MS);
  let r;
  let b = {};
  try {
    r = await fetch('../api/facturen', {
      method: 'POST', credentials: 'same-origin', signal: ctrl.signal,
      headers: { 'Content-Type': 'application/json', 'X-Portaal': '1' }, body: JSON.stringify(verzoek),
    });
    try { b = await r.json(); } catch (e) { b = {}; }
  } catch (e) {
    throw new Error(e && e.name === 'AbortError' ? 'Het kastje gaf geen antwoord op tijd. Probeer het nog eens.' : GEEN_VERBINDING);
  } finally { clearTimeout(klok); }
  if (!r.ok) throw new Error(b.detail || b.fout || GEEN_VERBINDING);  // het portaal zelf (niet ingelogd, kastje weg)
  if (b.status >= 200 && b.status < 300) return b.inhoud;
  throw new Error((b.inhoud && b.inhoud.fout) || 'Er ging iets mis. Probeer het nog eens.');
}

async function api(methode, pad, body) {
  if (VIA_PORTAAL) return apiViaPortaal(methode, pad, body);
  const ws = await verbind();
  const nr = ++sok.nr;
  const [p, q] = pad.split('?');
  const b = await new Promise((ok, mis) => {
    const klok = setTimeout(() => { sok.wacht.delete(nr); mis(new Error('Het kastje gaf geen antwoord op tijd. Probeer het nog eens.')); }, WACHT_MS);
    sok.wacht.set(nr, {
      ok: (x) => { clearTimeout(klok); ok(x); },
      mis: (x) => { clearTimeout(klok); mis(x); },
    });
    const bericht = { type: 'facturen', nr, methode, pad: p, query: q || '' };
    if (methode !== 'GET') bericht.body = body || {};
    if (staat.adm) bericht.adm = staat.adm;
    try { ws.send(JSON.stringify(bericht)); } catch (e) { sok.wacht.delete(nr); clearTimeout(klok); mis(new Error(GEEN_VERBINDING)); }
  });
  if (b.status >= 200 && b.status < 300) return b.inhoud;
  throw new Error((b.inhoud && b.inhoud.fout) || 'Er ging iets mis. Probeer het nog eens.');
}

// ---------- hulpjes ----------
function el(tag, klasse, tekst) {
  const e = document.createElement(tag);
  if (klasse) e.className = klasse;
  if (tekst !== undefined && tekst !== null) e.textContent = String(tekst);
  return e;
}

function leeg(e) { while (e.firstChild) e.removeChild(e.firstChild); }

let meldingTimer = null;
function meld(tekst, soort) {
  const m = $('melding');
  m.textContent = tekst;
  m.className = 'melding' + (soort ? ' ' + soort : '');
  m.hidden = false;
  clearTimeout(meldingTimer);
  meldingTimer = setTimeout(() => { m.hidden = true; }, soort === 'fout' ? 9000 : 5000);
}

const MAANDEN = ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus',
  'september', 'oktober', 'november', 'december'];
function datumTekst(iso) {
  if (!iso) return '';
  const [j, m, d] = iso.split('-').map(Number);
  return d + ' ' + MAANDEN[m - 1] + ' ' + j;
}

function nieuweAanvraag() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return 'a' + Date.now().toString(36) + Math.random().toString(36).slice(2, 12);
}

// Een eenvoudige vraag in een venstertje. Geeft {ja, vink} terug.
function vraag({ titel, tekst, ja, vink, vink2, vink2Aan }) {
  return new Promise((klaar) => {
    const d = $('vraag');
    $('vraag-titel').textContent = titel;
    $('vraag-tekst').textContent = tekst || '';
    $('vraag-ja').textContent = ja || 'Ja';
    $('vraag-vink-label').hidden = !vink;
    $('vraag-vink').checked = false;
    if (vink) $('vraag-vink-tekst').textContent = vink;
    $('vraag-vink2-label').hidden = !vink2;
    $('vraag-vink2').checked = !!(vink2 && vink2Aan);
    if (vink2) $('vraag-vink2-tekst').textContent = vink2;
    const sluit = (antwoord) => {
      $('vraag-ja').onclick = null;
      $('vraag-nee').onclick = null;
      d.close();
      klaar({ ja: antwoord, vink: $('vraag-vink').checked, vink2: $('vraag-vink2').checked });
    };
    $('vraag-ja').onclick = () => sluit(true);
    $('vraag-nee').onclick = () => sluit(false);
    d.oncancel = (e) => { e.preventDefault(); sluit(false); };
    if (d.showModal) d.showModal(); else klaar({ ja: window.confirm(titel), vink: false, vink2: false });
  });
}

// ---------- navigatie ----------
const TITELS = { dagboek: 'Dagboek', nieuw: 'Nieuwe factuur', nieuweofferte: 'Nieuwe offerte', offertes: 'Offertes', facturen: 'Facturen', bank: 'Bank', betalen: 'Te betalen', overzicht: 'Overzicht', klanten: 'Klanten', instellingen: 'Instellingen', prijslijst: 'Prijslijst' };

// Zonder adres: het Overzicht met "Te doen" (zoals elk boekhoudpakket begint met je startscherm).
// In het huis (Home Assistant, portaal) begint wie het dagboek gebruikt daar, zoals altijd (pa).
const OP_WEB = document.documentElement.classList.contains('zakelijk');

function huidige() {
  const h = (location.hash || '').replace('#', '');
  if (TITELS[h] && (OP_WEB || h !== 'betalen')) return h;
  return !OP_WEB && staat.status && staat.status.dagboek ? 'dagboek' : 'overzicht';
}

// Dagboek in gebruik: Dagboek in de balk onderin (op de plek van Bank), Bank onder Meer. Te betalen alleen op het web.
function zetBalk() {
  const dagboek = !!(staat.status && staat.status.dagboek);
  const a = document.querySelector('.onderbalk a[data-plek="4"]');
  if (a) {
    const naar = dagboek ? 'dagboek' : 'bank';
    a.href = '#' + naar;
    a.dataset.naar = naar;
    a.lastChild.textContent = dagboek ? 'Dagboek' : 'Bank';
    a.querySelector('svg path').setAttribute('d', dagboek
      ? 'M5 3h11a3 3 0 0 1 3 3v15H8a3 3 0 0 1-3-3zM5 18a3 3 0 0 1 3-3h11M9 7h6'
      : 'M3 10l9-6 9 6M5 10v8M10 10v8M14 10v8M19 10v8M3 21h18');
  }
  BLAD.meer.links = [OP_WEB && ['betalen', 'Te betalen'], ['offertes', 'Offertes'], dagboek ? ['bank', 'Bank'] : ['dagboek', 'Dagboek'],
    ['prijslijst', 'Prijslijst'], ['klanten', 'Klanten'], ['instellingen', 'Instellingen']].filter(Boolean);
  const tb = document.querySelector('.onderdelen a[data-naar="betalen"]');
  if (tb) tb.hidden = !OP_WEB;
  const acc = document.getElementById('r-account');
  if (acc && OP_WEB) acc.setAttribute('href', '../');  // de accountpagina van Administratie (alleen op het web)
}

// A: telefoon-balk onderin. Nieuw en Meer openen een blad met de andere onderdelen.
const BLAD = {
  nieuw: { titel: 'Wat wil je maken?', links: [['nieuw', 'Nieuwe factuur'], ['nieuweofferte', 'Nieuwe offerte'], ['dagboek', 'Werk opschrijven (dagboek)']] },
  meer: { titel: 'Meer', links: [['betalen', 'Te betalen'], ['offertes', 'Offertes'], ['dagboek', 'Dagboek'], ['klanten', 'Klanten'], ['instellingen', 'Instellingen']] },
};

// Al op Nieuwe factuur en net een factuur gemaakt: "Nieuwe factuur" begint een nieuwe (zelfde #nieuw geeft geen hashchange)
function nogEenAlsKlaar(e) {
  if (huidige() !== 'nieuw' || staat.soort === 'offerte' || $('n-klaar').hidden) return;
  e.preventDefault();
  startNieuw();
}

function openBlad(groep) {
  const b = BLAD[groep];
  $('blad-titel').textContent = b.titel;
  const doos = $('blad-links');
  leeg(doos);
  for (const [naar, tekst] of b.links) {
    const a = el('a', 'knop zacht blad-link', tekst);
    a.href = '#' + naar;
    a.addEventListener('click', (e) => { $('blad').close(); if (naar === 'nieuw') nogEenAlsKlaar(e); });
    doos.appendChild(a);
  }
  if (groep === 'meer') {
    const terug = $('terug');
    if (terug && terug.getAttribute('href')) {
      const a = el('a', 'knop zacht blad-link', terug.textContent.replace(/^\s*←\s*/, '') || 'Terug');
      a.href = terug.getAttribute('href');
      doos.appendChild(a);
    }
  }
  $('blad').showModal();
}

// ---------- altijd live (14-12): stil verversen bij terugkomen en elke minuut, nooit midden in je invoer ----------
const VERVERS_MS = 60000;
const VERVERSBAAR = {
  dagboek: () => toonDagboek(), overzicht: () => toonOverzicht(), facturen: () => toonFacturen(),
  offertes: () => toonOffertes(), betalen: () => toonBetalen(), prijslijst: () => toonPrijslijst(),
};

function bezigMetInvoer() {
  if (staat.bezig || staat.verversBezig || document.hidden) return true;
  if (document.querySelector('dialog[open]')) return true;
  const f = document.activeElement;
  if (f && f !== document.body && f.matches('input, textarea, select, [contenteditable]')) return true;
  if (Object.keys(staat.tellers || {}).length || Object.keys(staat.maat || {}).length || staat.vrij || staat.dagKorting) return true;  // dagboek half ingevuld
  if (($('d-notitie') && $('d-notitie').value) || ($('d-particulier') && $('d-particulier').value)) return true;
  if ($('ws-bewerk') && !$('ws-bewerk').hidden) return true;  // prijslijst: iets aan het toevoegen of wijzigen
  return false;
}

async function stilVerversen() {
  if (bezigMetInvoer()) return;
  if (staat.nieuweVersie) { location.reload(); return; }
  const naar = VERVERSBAAR[huidige()];
  if (!naar) return;
  staat.verversBezig = true;
  const y = window.scrollY;
  try { await naar(); window.scrollTo(0, y); } catch (e) { /* stil: bij de volgende keer weer */ } finally { staat.verversBezig = false; }
}

function altijdLive() {
  document.addEventListener('visibilitychange', () => { if (!document.hidden) stilVerversen(); });
  window.addEventListener('focus', stilVerversen);
  window.addEventListener('pageshow', (e) => { if (e.persisted) stilVerversen(); });
  setInterval(stilVerversen, VERVERS_MS);
  if (!VIA_PORTAAL) verbind().catch(() => {});  // haalt de versie op (welkom)
}

async function toon() {
  zetBalk();
  const naam = huidige();
  const sectie = naam === 'nieuweofferte' ? 'nieuw' : naam;  // 0.4.57: offerte maken = hetzelfde scherm
  for (const s of document.querySelectorAll('.weergave')) s.hidden = s.id !== 'v-' + sectie;
  for (const a of document.querySelectorAll('.onderdelen a, .onderbalk a')) {
    if (a.dataset.naar === (naam === 'nieuweofferte' ? 'offertes' : naam)) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  const inBalk = [...document.querySelectorAll('.onderbalk a')].some((a) => a.dataset.naar === naam);
  const groep = naam === 'nieuw' || naam === 'nieuweofferte' ? 'nieuw' : !inBalk && naam !== 'overzicht' ? 'meer' : '';
  for (const k of document.querySelectorAll('.onderbalk button')) {
    if (k.dataset.groep === groep) k.setAttribute('aria-current', 'page'); else k.removeAttribute('aria-current');
  }
  document.title = TITELS[naam] + ' – Administratie';
  window.scrollTo(0, 0);
  try {
    if (naam === 'dagboek') await toonDagboek();
    if (naam === 'nieuw' || naam === 'nieuweofferte') {
      const soort = naam === 'nieuweofferte' ? 'offerte' : 'factuur';
      if (staat.soort !== soort) { staat.soort = soort; if (soort === 'offerte') staat.vanOfferte = null; leeg($('n-regels')); }
      zetSoort();
      await toonNieuw();
    }
    if (naam === 'offertes') await toonOffertes();
    if (naam === 'facturen') await toonFacturen();
    if (naam === 'bank') await toonBank();
    if (naam === 'betalen') await toonBetalen();
    if (naam === 'overzicht') await toonOverzicht();
    if (naam === 'klanten') await toonKlanten();
    if (naam === 'prijslijst') await toonPrijslijst();
    if (naam === 'instellingen') await toonInstellingen();
  } catch (e) {
    meld(e.message, 'fout');
  }
}

// ---------- nieuwe factuur ----------
async function laadKlanten() {
  staat.klanten = await api('GET', 'api/klanten');
}

// Klanten in een keuzelijst: bedrijven, en particulieren in een eigen groep (0.4.54)
function klantOpties(select, klanten, vorige) {
  const part = klanten.filter((k) => k.particulier);
  const bedr = klanten.filter((k) => !k.particulier);
  const optie = (k) => { const o = el('option', null, k.naam + (k.plaats ? ' (' + k.plaats + ')' : '')); o.value = String(k.id); return o; };
  if (!part.length) { for (const k of bedr) select.appendChild(optie(k)); return; }
  for (const [label, lijst] of [['Bedrijven', bedr], ['Particulieren', part]]) {
    if (!lijst.length) continue;
    const g = el('optgroup');
    g.label = label;
    for (const k of lijst) g.appendChild(optie(k));
    select.appendChild(g);
  }
}
const klantIsParticulier = (id) => !!(staat.klanten || []).find((k) => String(k.id) === String(id) && k.particulier);

function vulKlantKeuze(kiesId) {
  const s = $('n-klant');
  const vorige = kiesId !== undefined ? String(kiesId) : s.value;
  leeg(s);
  const o0 = el('option', null, 'Kies een klant');
  o0.value = '';
  s.appendChild(o0);
  klantOpties(s, staat.klanten.filter((k) => !k.verborgen || String(k.id) === vorige), vorige);
  const on = el('option', null, '+ Nieuwe klant');
  on.value = 'nieuw';
  s.appendChild(on);
  s.value = [...s.options].some((o) => o.value === vorige) ? vorige : '';
  klantGekozen();
}

function gekozenKlant() {
  const id = $('n-klant').value;
  return staat.klanten.find((k) => String(k.id) === id) || null;
}

function klantGekozen() {
  // kwam je uit het dagboek, dan volgt het dagboek de gekozen klant (tot je zelf "Los van het dagboek" kiest)
  if (staat.dagboekVolgen && (!staat.dagboek || String(staat.dagboek.klant_id) !== $('n-klant').value)) dagboekVanAndereKlant();
  const nieuw = $('n-klant').value === 'nieuw';
  $('n-nieuwe-klant').hidden = !nieuw;
  if (nieuw) {
    for (const v of ['naam', 'adres', 'postcode', 'plaats', 'email']) $('nk-' + v).value = '';
    $('nk-naam').focus();
  }
  const k = gekozenKlant();
  const vink = $('n-klantmail');
  const mailKlaar = staat.status && staat.status.mail_klaar;
  if (k && k.email && mailKlaar) {
    if (vink.disabled) vink.checked = herinner(KLANTMAIL) === '1';  // 14-12: blijft zoals je hem de vorige keer zette
    vink.disabled = false;
    $('n-klantmail-tekst').textContent = 'Ook naar de klant mailen (' + k.email + ')';
  } else {
    vink.checked = false;
    vink.disabled = true;
    $('n-klantmail-tekst').textContent = !mailKlaar
      ? 'Mailen staat nog niet aan (zie Instellingen)'
      : (k ? 'Deze klant heeft geen e-mailadres' : 'Ook naar de klant mailen');
  }
}

// 30-12: "Ook naar de boekhouder mailen", onder de klant. De keuze staat op het kastje: gelijk op elk apparaat.
function boekhouderMail() { return (staat.status && staat.status.mail_klaar && staat.status.boekhouder) || ''; }

function zetBoekmail() {
  const adres = boekhouderMail();
  const vink = $('n-boekmail');
  $('n-boekmail-label').hidden = staat.soort === 'offerte' || !(staat.status && staat.status.mail_klaar);
  vink.disabled = !adres;
  vink.checked = !!adres && !!staat.status.boekhouder_aan;
  $('n-boekmail-tekst').textContent = adres ? 'Ook naar de boekhouder mailen (' + adres + ')'
    : 'Ook naar de boekhouder mailen: vul eerst het mailadres in bij Instellingen';
}

async function bewaarNieuweKlant() {
  const data = {};
  for (const v of ['naam', 'adres', 'postcode', 'plaats', 'email', 'btw_id']) data[v] = $('nk-' + v).value;
  try {
    const k = await api('POST', 'api/klanten', data);
    await laadKlanten();
    vulKlantKeuze(k.id);
    meld('Klant bewaard.');
  } catch (e) { meld(e.message, 'fout'); }
}

// Kleineondernemersregeling en btw verlegd: geen btw op de factuur (0.4.27)
function zonderBtw(regeling) { return regeling === 'kor' || regeling === 'verlegd'; }
// Wat er achter een bedrag staat: met of zonder btw (prijzen incl. btw voor particulieren, 12-12)
function btwZin() { return staat.inst && staat.inst.btw_regeling === 'btw_incl' ? ' (met btw)' : ' (zonder btw)'; }

function regelErbij(waarden) {
  const t = $('t-regel').content.firstElementChild.cloneNode(true);
  const kor = staat.inst && zonderBtw(staat.inst.btw_regeling);
  t.querySelector('.r-tarief-veld').hidden = kor;
  t.querySelector('.r-tarief').value = String(staat.inst ? staat.inst.standaard_tarief : 21);
  t.querySelector('.r-korting').value = '';
  if (waarden) {
    t.querySelector('.r-omschrijving').value = waarden.omschrijving || '';
    t.querySelector('.r-aantal').value = waarden.aantal || '1';
    t.querySelector('.r-prijs').value = waarden.prijs || '';
    if (waarden.tarief !== null && waarden.tarief !== undefined) t.querySelector('.r-tarief').value = String(waarden.tarief);
    if (waarden.korting) t.querySelector('.r-korting').value = waarden.korting;
    if (waarden.dagboek_ids && waarden.dagboek_ids.length) t.dataset.dagboek = JSON.stringify(waarden.dagboek_ids);
    zetOpmaak(t, waarden);
  }
  // telefoon: bij cijfers geen %-toets, dus een knop die % erachter zet of weghaalt (0.4.52)
  t.querySelector('.r-korting-pct').addEventListener('click', (e) => {
    e.preventDefault();
    const k = t.querySelector('.r-korting');
    k.value = /%\s*$/.test(k.value) ? k.value.replace(/%\s*$/, '') : (k.value.trim() ? k.value.trim() + '%' : '');
    if (!k.value) k.focus();
    k.dispatchEvent(new Event('input', { bubbles: true }));
  });
  t.querySelector('.r-weg').addEventListener('click', () => {
    // Een regel uit het dagboek gaat naar "Nu niet op deze factuur" (0.4.49): hij blijft open in het dagboek
    // en je kunt hem terugzetten.
    const ids = rijDagboek(t);
    if (ids.length && staat.dagboek) {
      staat.weggezet.push({ ...rijOpmaak(t), omschrijving: t.querySelector('.r-omschrijving').value, aantal: t.querySelector('.r-aantal').value,
        prijs: t.querySelector('.r-prijs').value, tarief: t.querySelector('.r-tarief').value,
        korting: t.querySelector('.r-korting').value, dagboek_ids: ids });
    }
    if ($('n-regels').children.length > 1) t.remove();
    else {
      for (const i of t.querySelectorAll('input')) i.value = i.classList.contains('r-aantal') ? '1' : '';
      delete t.dataset.dagboek;
      zetOpmaak(t, {});
    }
    toonWeggezet();
    herbereken();
  });
  // Volgorde: de regels staan op de factuur zoals op het scherm
  t.querySelector('.r-op').addEventListener('click', () => {
    if (t.previousElementSibling) t.parentNode.insertBefore(t, t.previousElementSibling);
    herbereken();
    t.querySelector(t.previousElementSibling ? '.r-op' : '.r-neer').focus();
  });
  t.querySelector('.r-neer').addEventListener('click', () => {
    if (t.nextElementSibling) t.parentNode.insertBefore(t.nextElementSibling, t);
    herbereken();
    t.querySelector(t.nextElementSibling ? '.r-neer' : '.r-op').focus();
  });
  $('n-regels').appendChild(t);
  if ($('n-regels').children.length >= 50) $('n-regel-erbij').disabled = true;
  pijlenBijwerken();
  return t;
}

// Korting op de factuur (0.4.46): een regel met een min-bedrag. "10%" rekent over de regels die er nu staan.
function kortingVak() {
  $('n-korting-vak').hidden = !$('n-korting-vak').hidden;
  if (!$('n-korting-vak').hidden) $('n-korting-invoer').focus();
}

function kortingErbij(procent) {
  let t = $('n-korting-invoer').value.trim();
  if (procent === true && t && !t.endsWith('%')) t += '%';
  if (procent === false) t = t.replace(/%\s*$/, '');
  if (!t) { $('n-korting-invoer').focus(); return; }
  let centen;
  let oms = 'Korting';
  if (t.endsWith('%')) {
    const pct = Number(t.slice(0, -1).replace(',', '.').trim());
    if (!(pct > 0 && pct <= 100)) { meld('Dat percentage kan niet.', 'fout'); return; }
    let sub = 0;
    for (const r of regelsUitScherm()) {
      const p = prijsCenten(r.prijs);
      const a = Number(String(r.aantal || '1').replace(/\./g, '').replace(',', '.'));
      if (p > 0 && a > 0 && !/^\s*(korting|afkoop)/i.test(r.omschrijving)) sub += Math.round(a * p);
    }
    if (!sub) { meld('Zet eerst de regels erin, dan reken ik het percentage uit.', 'fout'); return; }
    centen = Math.round(sub * pct / 100);
    oms = 'Korting ' + String(pct).replace('.', ',') + '%';
  } else {
    centen = Math.abs(prijsCenten(t));
    if (!(centen > 0)) { meld('Dat bedrag kan niet.', 'fout'); return; }
  }
  $('n-korting-invoer').value = '';
  $('n-korting-vak').hidden = true;
  const r = regelErbij({ omschrijving: oms, aantal: '1', prijs: '-' + euroTekst(centen).slice(2) });
  r.querySelector('.r-omschrijving').focus();
  herbereken();
}

function pijlenBijwerken() {
  const rijen = [...$('n-regels').children];
  rijen.forEach((r, i) => {
    r.querySelector('.r-op').disabled = i === 0;
    r.querySelector('.r-neer').disabled = i === rijen.length - 1;
  });
}

// Korting per regel (0.4.47): het vakje Korting (bedrag of %) wordt op de factuur een min-regel direct eronder,
// met hetzelfde btw-tarief. Zo blijven de bedragen en de btw kloppen zonder dat de factuur anders opgeslagen wordt.
function regelKorting(r) {
  const t = r.querySelector('.r-korting').value.trim();
  if (!t) return { centen: 0 };
  const aantal = Number(String(r.querySelector('.r-aantal').value || '1').replace(/\./g, '').replace(',', '.'));
  const bruto = Math.round((aantal > 0 ? aantal : 0) * prijsCenten(r.querySelector('.r-prijs').value));
  let centen;
  let oms = 'Korting';
  if (t.endsWith('%')) {
    const pct = Number(t.slice(0, -1).replace(',', '.').trim());
    if (!(pct > 0 && pct <= 100)) return { fout: 'Die korting kan niet: 1% tot 100%.' };
    centen = Math.round(bruto * pct / 100);
    oms = 'Korting ' + String(pct).replace('.', ',') + '%';
  } else {
    centen = Math.abs(prijsCenten(t));
    if (!(centen > 0)) return { fout: 'Die korting kan niet.' };
  }
  if (bruto > 0 && centen > bruto) return { fout: 'De korting is meer dan de regel.' };
  return { centen, oms };
}

function regelsMetRij() {
  const kor = staat.inst && zonderBtw(staat.inst.btw_regeling);
  const uit = [];
  [...$('n-regels').children].forEach((r, i) => {
    const opmaak = rijOpmaak(r);
    const regel = {
      omschrijving: r.querySelector('.r-omschrijving').value,
      aantal: r.querySelector('.r-aantal').value,
      prijs: r.querySelector('.r-prijs').value,
      tarief: kor ? null : Number(r.querySelector('.r-tarief').value),
      ...opmaak,
    };
    uit.push({ regel, rij: i });
    const k = regelKorting(r);
    if (k.centen > 0) {
      uit.push({ rij: i, korting: k.centen, regel: { omschrijving: k.oms, aantal: '1',
        prijs: '-' + euroTekst(k.centen).slice(2), tarief: regel.tarief, ...(opmaak.dag ? { dag: opmaak.dag, in: true } : {}) } });
    }
  });
  return uit;
}

// prijsCenten kent geen min; hier wel ('-25,00', '€ -25,00')
function centenMetTeken(tekst) {
  const t = String(tekst || '').replace(/[€\s]/g, '');
  return t.startsWith('-') ? -prijsCenten(t.slice(1)) : prijsCenten(t);
}

function regelsUitScherm() { return regelsMetRij().map((x) => x.regel); }

// Een kortingsregel uit het dagboek (min-bedrag) komt in het vakje Korting van de regel erboven,
// als dat past (zelfde btw, niet meer dan die regel); anders blijft hij een eigen regel.
function regelsNaarScherm(regels) {
  let vorige = null;
  for (const w of regels) {
    const bedrag = Math.round(Number(String(w.aantal || '1').replace(/\./g, '').replace(',', '.')) * centenMetTeken(w.prijs));
    const isKorting = /(^|:\s*)korting\b/i.test(String(w.omschrijving || '')) && bedrag < 0;
    if (isKorting && vorige && !vorige.querySelector('.r-korting').value
        && String(vorige.querySelector('.r-tarief').value) === String(w.tarief ?? vorige.querySelector('.r-tarief').value)) {
      const brutoVorige = Math.round(Number(String(vorige.querySelector('.r-aantal').value || '1').replace(/\./g, '').replace(',', '.'))
        * prijsCenten(vorige.querySelector('.r-prijs').value));
      if (-bedrag <= brutoVorige) {
        vorige.querySelector('.r-korting').value = euroTekst(-bedrag).slice(2);
        if (w.dagboek_ids) vorige.dataset.dagboek = JSON.stringify(rijDagboek(vorige).concat(w.dagboek_ids));
        continue;
      }
    }
    vorige = regelErbij(w);
  }
}

let rekenTimer = null;
function herbereken() {
  clearTimeout(rekenTimer);
  rekenTimer = setTimeout(rekenNu, 250);
  $('n-regel-erbij').disabled = $('n-regels').children.length >= 50;
  pijlenBijwerken();
}

async function rekenNu() {
  let uit;
  try {
    uit = await api('POST', 'api/berekenen', { regels: regelsUitScherm() });
  } catch (e) { return; }
  const rijen = [...$('n-regels').children];
  const kaart = regelsMetRij();
  for (const r of rijen) { r.querySelector('.r-bedrag').textContent = ''; r.querySelector('.r-fout').textContent = ''; }
  uit.regels.forEach((u, i) => {
    const x = kaart[i];
    const r = x && rijen[x.rij];
    if (!r) return;
    if (x.korting) {
      const bruto = centenMetTeken(r.querySelector('.r-bedrag').textContent);
      if (r.querySelector('.r-bedrag').textContent) {
        r.querySelector('.r-bedrag').textContent = euroTekst(bruto - x.korting) + ' (na ' + euroTekst(x.korting) + ' korting)';
      }
      return;
    }
    r.querySelector('.r-bedrag').textContent = u.bedrag_tekst || '';
    r.querySelector('.r-fout').textContent = u.fout || '';
  });
  rijen.forEach((r) => { const k = regelKorting(r); if (k.fout) r.querySelector('.r-fout').textContent = k.fout; });
  toonTotalen($('n-totalen'), uit.totalen, uit.regeling);
}

function toonTotalen(doos, t, regeling) {
  leeg(doos);
  const rij = (label, bedrag, klasse) => {
    const r = el('div', 'totaalrij' + (klasse ? ' ' + klasse : ''));
    r.appendChild(el('span', null, label));
    r.appendChild(el('span', 'bedrag', bedrag));
    doos.appendChild(r);
  };
  if (regeling !== 'kor') {
    rij('Subtotaal', t.subtotaal_tekst);
    for (const b of t.btw) rij('Btw ' + b.tarief + '% over ' + b.grondslag_tekst, b.btw_tekst);
    if (regeling === 'verlegd') rij('Btw', 'verlegd');
  }
  rij('Totaal', t.totaal_tekst, 'eind');
  if (regeling === 'kor') doos.appendChild(el('p', 'klein', 'Zonder btw (kleineondernemersregeling).'));
  if (regeling === 'verlegd') doos.appendChild(el('p', 'klein', 'Btw verlegd: je opdrachtgever draagt de btw af.'));
}

function factuurVerzoek() {
  const k = $('n-klant').value;
  const v = {
    klant_id: k && k !== 'nieuw' ? Number(k) : 0,
    datum: $('n-datum').value,
    regels: regelsUitScherm().filter((r) => r.omschrijving.trim() || r.prijs.trim()),
    ook_naar_klant: $('n-klantmail').checked && !$('n-klantmail').disabled,
    betreft: $('n-betreft').value.trim(),
  };
  if (staat.soort === 'offerte') {
    v.offerte = true;
    const g = Number($('n-geldig').value);
    if (g >= 1 && g <= 365) v.geldig_dagen = Math.round(g);
    return v;
  }
  if ($('n-boekmail').checked && !$('n-boekmail').disabled) v.ook_naar_boekhouder = true;
  if (staat.vanOfferte && String(staat.vanOfferte.klant_id) === k) v.offerte_id = staat.vanOfferte.id;
  // alleen de dagregels die nog op de factuur staan worden gefactureerd (0.4.49)
  if (staat.dagboek && String(staat.dagboek.klant_id) === k) {
    v.dagboek = [...$('n-regels').children].flatMap(rijDagboek);
    if (!v.dagboek.length) delete v.dagboek;
  }
  return v;
}

// Factuur uit het dagboek: de dagen staan als regels klaar; na "Maak factuur" staan die dagen op deze factuur.
function toonDagboekBand() {
  const d = staat.dagboek;
  staat.weggezet = [];
  toonWeggezet();
  $('n-uit-dagboek').hidden = !d;
  if (!d) return;
  const n = d.ids.length;
  $('n-uit-dagboek-tekst').textContent = (d.onkosten ? 'Onkostenfactuur' : 'Uit je dagboek') + (d.project ? ', ' + d.project : '') + ': ' + n + (n === 1 ? ' regel' : ' regels') +
    (d.bonnen ? ', ' + d.bonnen + (d.bonnen === 1 ? ' bon komt' : ' bonnen komen') + ' als bijlage achter de factuur' : '') + ' (' +
    datumTekst(d.van) + (d.van === d.tot ? '' : ' t/m ' + datumTekst(d.tot)) + '). Je kunt de regels nog aanpassen. ';
  $('n-meerwerk-samen-veld').hidden = !(d.meerwerk >= 2);
  $('n-meerwerk-samen').checked = meerwerkSamen();
}

// Meerwerk per dag op één regel aan/uit (0.4.53): de regels opnieuw uit het dagboek, met de keuze onthouden
async function meerwerkSamenWissel() {
  onthoud(MEERWERK_SAMEN, $('n-meerwerk-samen').checked ? '1' : '');
  if (!staat.dagboek || !staat.voorstelVraag) return;
  try {
    const v = await api('POST', 'api/dagboek/voorstel', { ...staat.voorstelVraag, meerwerk_samen: meerwerkSamen() });
    leeg($('n-regels'));
    regelsNaarScherm(v.regels);
    toonDagboekBand();
    herbereken();
  } catch (e) { meld(e.message, 'fout'); }
}

// Opmaak uit het dagboek (15-12, voorbeeld C): dag = kopje op de factuur, sub = klein eronder, in = ingesprongen
function zetOpmaak(rij, w) {
  const o = {};
  if (w.dag) o.dag = w.dag;
  if (w.sub) o.sub = w.sub;
  if (w.in) o.in = true;
  if (Object.keys(o).length) rij.dataset.opmaak = JSON.stringify(o); else delete rij.dataset.opmaak;
  let info = rij.querySelector('.r-opmaak');
  const tekst = [o.dag, o.sub].filter(Boolean).join(' \u00b7 ');
  if (!tekst) { if (info) info.remove(); return; }
  if (!info) {
    info = el('p', 'r-opmaak klein');
    const oms = rij.querySelector('.r-omschrijving');
    (oms.closest('.veld') || oms.parentNode).appendChild(info);
  }
  info.textContent = (o.in ? '\u21b3 ' : '') + tekst;
}
function rijOpmaak(rij) {
  try { return JSON.parse(rij.dataset.opmaak || '{}'); } catch (e) { return {}; }
}

function rijDagboek(rij) {
  try { return JSON.parse(rij.dataset.dagboek || '[]'); } catch (e) { return []; }
}

// Dagboekregels die je van deze factuur haalde (0.4.49): onder de regels, met Terug en Uit dagboek.
function toonWeggezet() {
  const doos = $('n-weggezet');
  leeg(doos);
  doos.hidden = !(staat.dagboek && staat.weggezet.length);
  if (doos.hidden) return;
  doos.appendChild(el('h3', null, 'Nu niet op deze factuur'));
  doos.appendChild(el('p', 'klein', 'Deze blijven in je dagboek staan als nog niet gefactureerd. Je kunt ze later factureren of hier terugzetten.'));
  const ul = el('ul', 'weggezet-lijst');
  staat.weggezet.forEach((w, i) => {
    const li = el('li', 'dag');
    const bedrag = Math.round(Number(String(w.aantal || '1').replace(/\./g, '').replace(',', '.')) * centenMetTeken(w.prijs));
    li.appendChild(el('span', 'dag-tekst', w.omschrijving + (w.korting ? ' (korting ' + w.korting + ')' : '')));
    li.appendChild(el('span', 'dag-bedrag', Number.isFinite(bedrag) ? euroTekst(bedrag) : ''));
    const terug = el('button', 'knop zacht klein-knop', 'Terug');
    terug.type = 'button';
    terug.addEventListener('click', () => {
      staat.weggezet.splice(i, 1);
      const rijen = [...$('n-regels').children];
      const leegRij = rijen.length === 1 && !rijen[0].querySelector('.r-omschrijving').value.trim()
        && !rijen[0].querySelector('.r-prijs').value.trim();
      if (leegRij) rijen[0].remove();
      regelErbij(w);
      toonWeggezet();
      herbereken();
    });
    li.appendChild(terug);
    li.appendChild(zekerKnop('Uit dagboek', async () => {
      try {
        for (const id of w.dagboek_ids) await api('DELETE', 'api/dagboek/' + id);
        staat.weggezet.splice(staat.weggezet.indexOf(w), 1);
        toonWeggezet();
        meld('Uit je dagboek gehaald.');
      } catch (e) { meld(e.message, 'fout'); }
    }));
    ul.appendChild(li);
  });
  doos.appendChild(ul);
}

// Andere klant gekozen terwijl de regels uit het dagboek komen (0.4.41): de regels van de vorige klant gaan eruit
// en de open dagen van de nieuwe klant komen erin; staat daar niets open, dan begin je met een lege regel.
async function dagboekVanAndereKlant() {
  const id = $('n-klant').value;
  const hadDagboek = !!staat.dagboek;
  // zelf getypte regels (niet uit het dagboek) blijven staan
  const zelfGetypt = !hadDagboek && regelsUitScherm().some((r) => r.omschrijving.trim() || r.prijs.trim());
  staat.dagboek = null;
  toonDagboekBand();
  if (hadDagboek) { leeg($('n-regels')); regelErbij(); herbereken(); }
  if (!id || id === 'nieuw' || zelfGetypt) return;
  try {
    staat.voorstelVraag = { klant_id: Number(id) };
    const v = await api('POST', 'api/dagboek/voorstel', { ...staat.voorstelVraag, meerwerk_samen: meerwerkSamen() });
    if ($('n-klant').value !== id) return;  // intussen weer een andere klant gekozen
    staat.dagboek = { klant_id: v.klant_id, ids: v.dagboek, van: v.van, tot: v.tot, project: v.project,
      meerwerk: v.meerwerk_regels || 0 };
    leeg($('n-regels'));
    regelsNaarScherm(v.regels);
    meld('De open dagen van deze klant staan erin.');
  } catch (e) {
    if ($('n-klant').value !== id) return;
    if (hadDagboek) meld('Voor deze klant staat niets open in het dagboek. Vul de regels zelf in.');
  }
  toonDagboekBand();
  herbereken();
}

function losVanDagboek() {
  staat.dagboekVolgen = false;
  staat.dagboek = null;
  toonDagboekBand();
}

function stapNieuw(stap) {
  $('n-invullen').hidden = stap !== 'invullen';
  $('n-controle').hidden = stap !== 'controle';
  $('n-klaar').hidden = stap !== 'klaar';
  window.scrollTo(0, 0);
}

function regelTabel(regels, regeling) {
  const kor = zonderBtw(regeling);
  const tabel = el('table', 'regels');
  const kop = el('tr');
  for (const k of ['Omschrijving', 'Aantal', 'Prijs'].concat(kor ? [] : ['Btw']).concat(['Bedrag'])) {
    kop.appendChild(el('th', k === 'Omschrijving' ? '' : 'getal', k));
  }
  const thead = el('thead');
  thead.appendChild(kop);
  tabel.appendChild(thead);
  const tbody = el('tbody');
  const metDagen = regels.some((r) => r.dag);
  if (metDagen) tabel.classList.add('met-dagen');
  let vorigeDag = null;
  for (const r of regels) {
    if (r.dag && r.dag !== vorigeDag) {
      const kopRij = el('tr', 'dag-kop');
      const td = el('td', null, r.dag);
      td.colSpan = kor ? 4 : 5;
      kopRij.appendChild(td);
      tbody.appendChild(kopRij);
    }
    vorigeDag = r.dag || null;
    const tr = el('tr', r.in ? 'ingesprongen' : null);
    const oms = el('td', 'oms');
    oms.appendChild(el(metDagen && !r.in ? 'strong' : 'span', null, r.omschrijving));
    if (r.sub) oms.appendChild(el('span', 'oms-sub', r.sub));
    tr.appendChild(oms);
    tr.appendChild(el('td', 'getal', r.aantal_tekst));
    tr.appendChild(el('td', 'getal', r.prijs_tekst));
    if (!kor) tr.appendChild(el('td', 'getal', r.tarief + '%'));
    tr.appendChild(el('td', 'getal', r.bedrag_tekst));
    tbody.appendChild(tr);
  }
  tabel.appendChild(tbody);
  const wrap = el('div', 'tabelwrap');
  wrap.appendChild(tabel);
  return wrap;
}

async function naarControle() {
  const v = factuurVerzoek();
  if ($('n-klant').value === 'nieuw') { meld('Bewaar eerst de nieuwe klant.', 'fout'); return; }
  if (!v.klant_id) { meld('Kies eerst een klant.', 'fout'); return; }
  if (!v.regels.length) { meld('Zet minstens één regel op de ' + (v.offerte ? 'offerte.' : 'factuur.'), 'fout'); return; }
  let c;
  try {
    c = await api('POST', 'api/facturen/controle', v);
  } catch (e) { meld(e.message, 'fout'); return; }
  const doos = $('c-inhoud');
  leeg(doos);
  const blok = el('div', 'controle-kop');
  const links = el('div');
  links.appendChild(el('div', 'klein', 'Aan'));
  links.appendChild(el('strong', null, c.klant.naam));
  for (const r of [c.klant.adres, (c.klant.postcode + '  ' + c.klant.plaats).trim()]) {
    if (r) links.appendChild(el('div', null, r));
  }
  const rechts = el('div');
  rechts.appendChild(el('div', null, (v.offerte ? 'Datum: ' : 'Factuurdatum: ') + datumTekst(c.datum)));
  rechts.appendChild(el('div', null, (v.offerte ? 'Geldig tot: ' : 'Betalen voor: ') + datumTekst(c.vervaldatum)));
  rechts.appendChild(el('div', 'klein', 'Wordt waarschijnlijk nummer ' + c.verwacht_nummer));
  blok.appendChild(links);
  blok.appendChild(rechts);
  doos.appendChild(blok);
  if (c.betreft) doos.appendChild(el('p', 'betreft', 'Betreft: ' + c.betreft));
  doos.appendChild(regelTabel(c.regels, c.regeling));
  const tot = el('div', 'totalen');
  toonTotalen(tot, c.totalen, c.regeling);
  doos.appendChild(tot);
  const ookNaar = [v.ook_naar_klant ? (gekozenKlant() || {}).email : '', v.ook_naar_boekhouder ? 'de boekhouder (' + boekhouderMail() + ')' : ''].filter(Boolean);
  doos.appendChild(el('p', 'klein', ookNaar.length
    ? 'Hij wordt gemaild naar jou' + (ookNaar.length > 1 ? ', ' : ' en naar ') + ookNaar.join(' en ') + '.'
    : 'Hij wordt alleen naar jouw eigen mailadres gestuurd.'));
  if (c.dagboek_aantal) {
    doos.appendChild(el('p', 'klein', c.dagboek_aantal + (c.dagboek_aantal === 1 ? ' regel' : ' regels') +
      ' uit je dagboek komen op deze factuur en staan daarna niet meer open.'));
  }
  // 0.4.44: voorbeeld van de factuur, met CONCEPT erover; 0.4.50: in de pagina zelf (kijker), ook op de iPad.
  staat.concept = c.concept || null;
  $('c-concept').hidden = !c.concept;
  if (!staat.aanvraag) staat.aanvraag = nieuweAanvraag();
  stapNieuw('controle');
}

async function maakFactuur() {
  if (staat.bezig) return;
  staat.bezig = true;
  const knop = $('c-maak');
  knop.disabled = true;
  knop.textContent = 'Even geduld…';
  try {
    const v = factuurVerzoek();
    v.aanvraag = staat.aanvraag;
    if (v.offerte) {
      const uo = await api('POST', 'api/offertes', v);
      staat.aanvraag = null;
      toonKlaarOfferte(uo.offerte, uo.mail);
      return;
    }
    const uit = await api('POST', 'api/facturen', v);
    staat.aanvraag = null;
    staat.vanOfferte = null;
    staat.dagboek = null;
    toonDagboekBand();
    toonKlaar(uit.factuur, uit.mail);
  } catch (e) {
    meld(e.message, 'fout');
  } finally {
    staat.bezig = false;
    knop.disabled = false;
    knop.textContent = staat.soort === 'offerte' ? 'Maak offerte' : 'Maak factuur';
  }
}

// ---------- offertes (0.4.57) ----------
function zetSoort() {
  const off = staat.soort === 'offerte';
  $('n-geldig-veld').hidden = !off;
  $('c-maak').textContent = off ? 'Maak offerte' : 'Maak factuur';
  $('k-nog-een').textContent = off ? 'Nog een offerte' : 'Nog een factuur';
  $('c-uitleg').textContent = off
    ? 'Na "Maak offerte" krijgt hij een nummer (OF-…) en gaat hij naar je mail. Veranderen kan daarna niet; maak dan een nieuwe.'
    : 'Na "Maak factuur" ligt de factuur vast en krijgt hij zijn nummer. Je kunt hem daarna niet meer veranderen. Met "Preview PDF" zie je hem eerst, met CONCEPT erover; dan wordt er nog niets vastgelegd.';
  const band = $('n-offerte-band');
  band.hidden = !(off || staat.vanOfferte);
  band.textContent = off ? 'Je maakt een offerte. Klant en regels vul je net zo in als bij een factuur.'
    : (staat.vanOfferte ? 'Factuur van offerte ' + staat.vanOfferte.nummer + '. Pas aan wat anders ging dan gepland.' : '');
  document.querySelector('#v-nieuw').classList.toggle('is-offerte', off);
}

function toonKlaarOfferte(o, mailUit) {
  staat.laatsteOfferte = o;
  staat.laatste = null;
  $('k-titel').textContent = 'Offerte ' + o.nummer + ' is gemaakt.';
  $('k-mail').textContent = mailUit.melding;
  $('k-mail').className = mailUit.gelukt ? 'goed' : 'waarschuwing';
  $('k-mail-opnieuw').hidden = true;
  $('k-deel').hidden = true;
  stapNieuw('klaar');
}

const OF_STATUS = { open: ['open', 'waarschuwing'], geaccepteerd: ['geaccepteerd', 'goed'], afgewezen: ['afgewezen', ''] };

async function toonOffertes() {
  const lijst = await api('GET', 'api/offertes');
  const ul = $('of-lijst');
  leeg(ul);
  $('of-leeg').hidden = lijst.length > 0;
  for (const o of lijst) ul.appendChild(offerteItem(o));
}

function offerteItem(o) {
  const li = el('li', 'kaart factuur');
  const boven = el('div', 'f-boven');
  const nr = el('div', 'f-nummer');
  nr.appendChild(el('strong', null, o.nummer));
  const [w, k] = o.verlopen ? ['verlopen', ''] : OF_STATUS[o.status];
  nr.appendChild(el('span', 'label ' + k, w));
  if (o.factuur) nr.appendChild(el('span', 'label goed', 'factuur ' + o.factuur.nummer));
  boven.appendChild(nr);
  boven.appendChild(el('div', 'f-totaal', o.totalen.totaal_tekst));
  li.appendChild(boven);
  const midden = el('div', 'f-midden');
  midden.appendChild(el('span', 'f-klant', o.klant.naam));
  midden.appendChild(el('span', 'klein', datumTekst(o.datum) + ', geldig tot ' + datumTekst(o.geldig_tot)));
  if (o.antwoord_op) midden.appendChild(el('span', 'klein', 'klant antwoordde via de link'));
  if (!o.gemaild) midden.appendChild(el('span', 'label waarschuwing', 'niet gemaild'));
  li.appendChild(midden);
  const onder = el('div', 'knoppen');
  const knop = (tekst, doe, soort) => {
    const b = el('button', 'knop ' + (soort || 'zacht') + ' klein-knop', tekst);
    b.type = 'button';
    b.addEventListener('click', doe);
    onder.appendChild(b);
  };
  knop('Pdf', () => bekijk({ titel: 'Offerte ' + o.nummer, beeld: `api/offertes/${o.id}/beeld`, pdf: `${pdfVoor()}offerte/${o.id}`, naam: o.nummer + '.pdf' }));
  if (!o.factuur && o.status !== 'afgewezen') knop('Maak factuur', () => factuurVanOfferte(o), ' ');
  if (o.status === 'open') {
    if (o.klant_heeft_email) knop('Naar klant mailen', () => offerteMailen(o));
    knop('Geaccepteerd', () => offerteStatus(o, 'geaccepteerd'));
    knop('Afgewezen', () => offerteStatus(o, 'afgewezen'));
  } else if (!o.factuur) {
    knop('Terug naar open', () => offerteStatus(o, 'open'));
  }
  li.appendChild(onder);
  return li;
}

async function offerteStatus(o, status) {
  try { await api('PUT', `api/offertes/${o.id}/status`, { status }); await toonOffertes(); } catch (e) { meld(e.message, 'fout'); }
}

async function offerteMailen(o) {
  const a = await vraag({ titel: 'Offerte ' + o.nummer + ' naar ' + o.klant.email + ' mailen?',
    tekst: 'De klant krijgt de pdf en een link om met één klik te accepteren of af te wijzen. Jij krijgt een kopie.', ja: 'Mailen' });
  if (!a.ja) return;
  try { const uit = await api('POST', `api/offertes/${o.id}/mail`, { ook_naar_klant: true }); meld(uit.mail.melding, uit.mail.gelukt ? '' : 'fout'); await toonOffertes(); }
  catch (e) { meld(e.message, 'fout'); }
}

async function factuurVanOfferte(o) {
  try {
    const v = await api('GET', `api/offertes/${o.id}/voorstel`);
    staat.vanOfferte = { id: o.id, nummer: o.nummer, klant_id: o.klant_id };
    staat.soort = 'factuur';
    staat.voorstel = { klant_id: v.klant_id, regels: v.regels, vanOfferte: true };
    if (huidige() === 'nieuw') await toon(); else location.hash = '#nieuw';
  } catch (e) { meld(e.message, 'fout'); }
}

// 0.4.58: de pdf van een extra administratie staat op pdf/a/<administratie>/...
function pdfVoor() { return staat.adm ? `pdf/a/${encodeURIComponent(staat.adm)}/` : 'pdf/'; }
function pdfAdres(f) { return `${pdfVoor()}${f.id}`; }

// ---------- kijker (0.4.50) ----------
// In de HA-app (iPad, ook via Nabu Casa) opent een nieuw venster buiten de sessie: daar alleen Delen, geen link.
const IN_HA_APP = /Home ?Assistant\//i.test(navigator.userAgent);

async function bekijk({ titel, beeld, pdf, naam }) {
  const k = $('kijker');
  const paginas = $('kijker-paginas');
  leeg(paginas);
  paginas.appendChild(el('p', 'laden', 'Even laden…'));
  $('kijker-titel').textContent = titel;
  const link = $('kijker-pdf');
  link.href = pdf;
  link.hidden = IN_HA_APP;
  $('kijker-deel').hidden = !kanDelen();
  $('kijker-deel').onclick = () => deelPdf(pdf, naam, titel);
  k.hidden = false;
  document.body.classList.add('kijker-open');
  $('kijker-sluit').focus();
  let uit;
  try {
    uit = await api('GET', beeld);
  } catch (e) {
    leeg(paginas);
    paginas.appendChild(el('p', 'laden', e.message));
    return;
  }
  leeg(paginas);
  (uit.paginas || []).forEach((svg, i, alle) => {
    const img = el('img');
    img.alt = alle.length > 1 ? `${titel}, pagina ${i + 1} van ${alle.length}` : titel;
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
    paginas.appendChild(img);
  });
}

function sluitKijker() {
  $('kijker').hidden = true;
  document.body.classList.remove('kijker-open');
  leeg($('kijker-paginas'));
}

function bekijkFactuur(f) {
  const titel = (f.credit_bij ? 'Creditfactuur ' : 'Factuur ') + f.nummer;
  return bekijk({ titel, beeld: `api/facturen/${f.id}/beeld`, pdf: pdfAdres(f), naam: f.nummer + '.pdf' });
}

function bekijkConcept() {
  if (!staat.concept) return;
  const s = encodeURIComponent(staat.concept);
  return bekijk({ titel: 'Voorbeeld (concept)', beeld: `api/concept/${s}/beeld`, pdf: `${pdfVoor()}concept/${s}`,
    naam: 'concept-factuur.pdf' });
}

function toonKlaar(f, mailUit) {
  staat.laatste = f;
  $('k-titel').textContent = (f.credit_bij ? 'Creditfactuur ' : 'Factuur ') + f.nummer + ' is gemaakt.';
  $('k-mail').textContent = mailUit.melding;
  $('k-mail').className = mailUit.gelukt ? 'goed' : 'waarschuwing';
  $('k-mail-opnieuw').hidden = mailUit.gelukt;
  $('k-deel').hidden = !kanDelen();
  stapNieuw('klaar');
}

function kanDelen() {
  if (!navigator.share || !navigator.canShare || typeof File === 'undefined') return false;
  try {
    return navigator.canShare({ files: [new File([''], 'x.pdf', { type: 'application/pdf' })] });
  } catch (e) { return false; }
}

async function deel(f) { return deelPdf(pdfAdres(f), f.nummer + '.pdf', 'Factuur ' + f.nummer); }

async function deelPdf(adres, naam, titel) {
  try {
    const antwoord = await fetch(adres);
    if (!antwoord.ok) throw new Error();
    const blob = await antwoord.blob();
    const bestand = new File([blob], naam, { type: 'application/pdf' });
    await navigator.share({ files: [bestand], title: titel });
  } catch (e) {
    if (e && e.name === 'AbortError') return;
    if (IN_HA_APP) meld('Delen lukte niet. Probeer het nog eens.', 'fout');
    else window.open(adres, '_blank', 'noopener');
  }
}

async function mailOpnieuw(f) {
  const body = { ook_naar_klant: false };
  const boek = boekhouderMail();
  if (f.klant_heeft_email || boek) {
    const a = await vraag({
      titel: 'Factuur ' + f.nummer + ' opnieuw mailen?',
      tekst: 'Hij gaat in elk geval naar je eigen mailadres.',
      ja: 'Mailen', vink: f.klant_heeft_email ? 'Ook naar de klant (' + f.klant.email + ')' : null,
      vink2: boek ? 'Ook naar de boekhouder (' + boek + ')' : null,
    });
    if (!a.ja) return null;
    body.ook_naar_klant = a.vink;
    if (a.vink2) body.ook_naar_boekhouder = true;
  }
  try {
    const uit = await api('POST', `api/facturen/${f.id}/mail`, body);
    meld(uit.mail.melding, uit.mail.gelukt ? '' : 'fout');
    return uit;
  } catch (e) { meld(e.message, 'fout'); return null; }
}

async function stuurHerinnering(f) {
  if (!f.klant_heeft_email) {
    meld('Deze klant heeft geen e-mailadres op de factuur. Stuur de pdf zelf, of bel even.', 'fout');
    return null;
  }
  if (!(staat.status && staat.status.mail_klaar)) {
    meld('Mailen staat nog niet aan. Zet het aan bij Instellingen.', 'fout');
    return null;
  }
  const a = await vraag({
    titel: 'Herinnering voor ' + f.nummer + '?',
    tekst: 'Een vriendelijke mail naar ' + f.klant.email + ' met de factuur erbij: het bedrag van ' + f.totalen.totaal_tekst
      + ' staat nog open. Jij krijgt een kopie.',
    ja: 'Stuur herinnering',
  });
  if (!a.ja) return null;
  try {
    const uit = await api('POST', `api/facturen/${f.id}/herinnering`, {});
    meld(uit.mail.melding, uit.mail.gelukt ? '' : 'fout');
    return uit;
  } catch (e) { meld(e.message, 'fout'); return null; }
}

async function startNieuw(voorstel) {
  staat.aanvraag = null;
  if (!(voorstel && voorstel.vanOfferte)) staat.vanOfferte = null;  // 0.4.57
  if (voorstel && !voorstel.dagboek) voorstel = { ...voorstel, geenDagboek: true };
  staat.dagboek = voorstel && !voorstel.geenDagboek ? { klant_id: voorstel.klant_id, ids: voorstel.dagboek, van: voorstel.van, tot: voorstel.tot,
    project: voorstel.project, onkosten: !!voorstel.onkosten, bonnen: voorstel.bonnen || 0,
    meerwerk: voorstel.meerwerk_regels || 0 } : null;
  staat.dagboekVolgen = !!staat.dagboek;
  leeg($('n-regels'));
  if (voorstel) regelsNaarScherm(voorstel.regels);
  else regelErbij();
  $('n-datum').value = staat.status ? staat.status.vandaag : '';
  // 15-12 (Jamie): één project staat één keer bij Betreft, de regels zelf noemen het dan niet meer
  $('n-betreft').value = voorstel && voorstel.van && !voorstel.geenDagboek
    ? ((voorstel.project && !voorstel.onkosten ? voorstel.project + ', ' : '') + betreftVoorstel(voorstel.van, voorstel.tot)).slice(0, 120) : '';
  $('n-klant').value = voorstel ? String(voorstel.klant_id) : '';
  klantGekozen();
  toonDagboekBand();
  herbereken();
  zetSoort();
  stapNieuw('invullen');
}

async function toonNieuw() {
  staat.status = await api('GET', 'api/status');
  staat.inst = await api('GET', 'api/instellingen');
  if (!staat.status.ingesteld) { location.hash = '#instellingen'; return; }
  $('n-niet-ingesteld').hidden = true;
  await laadKlanten();
  vulKlantKeuze();
  zetBoekmail();
  const kor = zonderBtw(staat.inst.btw_regeling);
  for (const v of document.querySelectorAll('#n-regels .r-tarief-veld')) v.hidden = kor;
  if (staat.voorstel) {
    const v = staat.voorstel;
    staat.voorstel = null;
    await startNieuw(v);
  } else if (!$('n-regels').children.length) await startNieuw();
  else herbereken();
  toonDagboekBand();
  if (staat.klaarNa) {
    const k = staat.klaarNa;
    staat.klaarNa = null;
    toonKlaar(k.f, k.mail);
  }
}

// ---------- werkdagboek (0.4.24) ----------
// Elke dag opschrijven wat er gedaan is (soort werk + aantal); aan het eind van de week "Factuur maken" per klant.
// Weghalen gaat met twee tikken (de knop vraagt "Zeker?"), zonder venster: dat werkt ook in de HA-app op de iPad.
const LAATSTE_KLANT = 'facturen.dagboek.klant';
const KLANTMAIL = 'facturen.klantmail';

const MEERWERK_SAMEN = 'facturen.meerwerk.samen';
const meerwerkSamen = () => herinner(MEERWERK_SAMEN) === '1';

function onthoud(sleutel, waarde) { try { localStorage.setItem(sleutel, waarde); } catch (e) { /* mag */ } }
function herinner(sleutel) { try { return localStorage.getItem(sleutel); } catch (e) { return null; } }

function zekerKnop(tekst, doe) {
  const k = el('button', 'knop zacht klein-knop', tekst);
  k.type = 'button';
  let klok = null;
  k.addEventListener('click', () => {
    if (k.dataset.zeker) { clearTimeout(klok); doe(); return; }
    k.dataset.zeker = '1';
    k.textContent = 'Zeker?';
    k.classList.add('gevaar');
    klok = setTimeout(() => { delete k.dataset.zeker; k.textContent = tekst; k.classList.remove('gevaar'); }, 4000);
  });
  return k;
}

async function toonDagboek() {
  staat.status = await api('GET', 'api/status');
  staat.inst = await api('GET', 'api/instellingen');
  $('d-niet-ingesteld').hidden = staat.status.ingesteld;
  const [soorten, boek, projecten] = await Promise.all([api('GET', 'api/werksoorten'), api('GET', 'api/dagboek'),
    api('GET', 'api/projecten'), laadKlanten()]);
  staat.soorten = soorten;
  staat.projecten = projecten;
  const zichtbaar = soorten.filter((w) => !w.verborgen);
  const klanten = staat.klanten.filter((k) => !k.verborgen);
  $('d-welkom').hidden = zichtbaar.length > 0;
  $('d-geen-klant').hidden = zichtbaar.length === 0 || klanten.length > 0;
  $('d-invullen').hidden = zichtbaar.length === 0 || klanten.length === 0;

  toonTegels();
  $('d-vrij-tarief-veld').hidden = zonderBtw(staat.inst.btw_regeling);
  $('d-vrij-prijs').previousElementSibling.textContent = staat.inst.btw_regeling === 'btw_incl' ? 'Prijs, met btw' : 'Prijs, zonder btw';

  // voor wie: alleen laten kiezen als er meer dan één klant is
  const ks = $('d-klant');
  const vorige = ks.value || herinner(LAATSTE_KLANT) || '';
  leeg(ks);
  klantOpties(ks, klanten, vorige);
  if ([...ks.options].some((o) => o.value === vorige)) ks.value = vorige;
  $('d-klant-veld').hidden = false;  // altijd zichtbaar, ook bij één klant: dan zie je voor wie het is (Jamie 9-12)
  vulProjectKeuze();
  if (!staat.datumZelf || !$('d-datum').value) $('d-datum').value = boek.vandaag;  // blijft de iPad dagen open: vandaag
  dagBedrag();

  toonOpen(boek.open);
  toonOud(boek.gefactureerd);
  toonSoortenLijst();
}

// ----- projecten (0.4.24): per klant. Sinds 0.4.37 begint de lijst op "Kies een project…" en moet je kiezen
// (ook "Geen project" is een keuze) voor je kunt opschrijven; het vorige project wordt niet meer onthouden (dat ging
// te vaak mis). Andere klant = weer kiezen; de lijst licht op en klapt open waar de browser dat toestaat.
const GEEN_PROJECT = 'geen';
// Particulier (0.4.38): vaste keuze; bij opschrijven het project "Particulier" van die klant (wordt vanzelf gemaakt)
const PARTICULIER = 'particulier';
const PARTICULIER_NAAM = 'Particulier';
const isParticulier = (p) => p.naam.trim().toLowerCase() === PARTICULIER_NAAM.toLowerCase();
function vulProjectKeuze(kies) {
  const klant = $('d-klant').value;
  const ps = $('d-project');
  const vorige = kies !== undefined ? kies : (ps.dataset.klant === klant && ps.value !== 'nieuw' ? ps.value : '');
  leeg(ps);
  const kiesOptie = el('option', null, 'Kies een project…');
  kiesOptie.value = '';
  kiesOptie.disabled = true;
  ps.appendChild(kiesOptie);
  // eerst de vaste keuzes, daarna de projecten van deze klant
  for (const [waarde, tekst] of [[GEEN_PROJECT, 'Geen project'], ['nieuw', '+ Nieuw project…'], [PARTICULIER, PARTICULIER_NAAM]]) {
    const o = el('option', null, tekst);
    o.value = waarde;
    ps.appendChild(o);
  }
  const eigen = (staat.projecten || []).filter((x) => String(x.klant_id) === klant && !x.klaar && !isParticulier(x));
  if (eigen.length) {
    const groep = el('optgroup');
    groep.label = 'Projecten';
    for (const p of eigen) {
      const o = el('option', null, p.naam + (p.aannemer ? ' (' + p.aannemer + ')' : ''));
      o.value = String(p.id);
      groep.appendChild(o);
    }
    ps.appendChild(groep);
  }
  ps.value = [...ps.options].some((o) => o.value === vorige) ? vorige : '';
  ps.dataset.klant = klant;
  // een particuliere klant (0.4.54): geen project nodig, de factuur gaat naar die persoon zelf
  const part = klantIsParticulier(klant) || (dagKlanten().find((k) => String(k.id) === klant) || {}).particulier;
  $('d-project-veld').hidden = !!part;
  if (part) ps.value = GEEN_PROJECT;
  projectGekozen(false);
}

function projectGekozen(focus) {
  const ps = $('d-project');
  const nieuw = ps.value === 'nieuw';
  ps.classList.toggle('nog-kiezen', ps.value === '');
  $('d-project-nieuw-rij').hidden = !nieuw;
  $('d-particulier-rij').hidden = ps.value !== PARTICULIER;  // naam of adres bij een particulier (0.4.39)
  if (staat.soorten) { toonTegels(); dagBedrag(); }  // prijzen kunnen per project anders zijn (0.4.42)
  if (nieuw && focus) $('d-project-nieuw').focus();
  if (ps.value === PARTICULIER && focus) $('d-particulier').focus();
}

function wijsProjectAan() {
  const ps = $('d-project');
  ps.classList.remove('let-op');
  void ps.offsetWidth;  // animatie opnieuw starten
  ps.classList.add('let-op');
  ps.focus();
  try { if (ps.showPicker) ps.showPicker(); } catch (e) { /* niet overal toegestaan: dan alleen oplichten */ }
}

function dagKlantGekozen() {  // eigen naam: klantGekozen is van Nieuwe factuur (0.4.37 overschreef hem per ongeluk)
  vulProjectKeuze('');
  if (!$('d-project-veld').hidden) wijsProjectAan();
}
function dagKlanten() { return staat.dagKlanten || []; }

// ----- projecten beheren: onder Klanten, bij de klant zelf (0.4.30)
async function laadProjectenVanKlant() {
  staat.projecten = await api('GET', 'api/projecten');
  toonProjectenLijst();
}

function toonProjectenLijst() {
  const klant = staat.klantBewerk;
  const lijst = (staat.projecten || []).filter((p) => p.klant_id === klant);
  const ul = $('pr-lijst');
  leeg(ul);
  $('pr-leeg').hidden = lijst.length > 0;
  for (const p of lijst) {
    const li = el('li', 'kaart klant');
    const k = el('button', 'klantknop');
    k.type = 'button';
    k.appendChild(el('strong', null, p.naam));
    if (p.aannemer) k.appendChild(el('span', 'klein', 'Aannemer: ' + p.aannemer));
    if (p.adres) k.appendChild(el('span', 'klein', p.adres));
    if (p.open) k.appendChild(el('span', 'klein', p.open + (p.open === 1 ? ' dag' : ' dagen') + ' nog niet gefactureerd'));
    if (p.klaar) k.appendChild(el('span', 'label', 'klaar'));
    k.addEventListener('click', () => bewerkProject(p));
    li.appendChild(k);
    ul.appendChild(li);
  }
  $('pr-bewerk').hidden = true;
  $('pr-nieuw').hidden = false;
}

async function bewerkProject(p) {
  staat.projectBewerk = p || null;
  // eigen prijzen (0.4.42): per soort werk een vakje; leeg = de gewone prijs
  try { staat.soorten = await api('GET', 'api/werksoorten'); } catch (e) { staat.soorten = staat.soorten || []; }
  const lijst = $('pr-prijzen-lijst');
  leeg(lijst);
  for (const w of staat.soorten.filter((x) => !x.verborgen && (x.project_id === null || x.project_id === undefined))) {
    const l = el('label', 'veld');
    l.appendChild(el('span', null, w.naam + ' (gewoon ' + w.prijs_tekst + ' ' + perTekst(w) + ')'));
    const inp = el('input');
    inp.inputMode = 'decimal';
    inp.maxLength = 30;
    inp.autocomplete = 'off';
    inp.placeholder = 'gewoon';
    inp.dataset.soort = String(w.id);
    inp.value = (p && p.prijzen[String(w.id)]) || '';
    l.appendChild(inp);
    lijst.appendChild(l);
  }
  if (!lijst.children.length) {
    // Nog geen soorten werk met een prijs: dan valt er niets anders te prijzen. Zeg waar je ze maakt.
    lijst.appendChild(el('p', 'uitleg nadruk', 'Je hebt nog geen soorten werk met een prijs. Maak ze eerst; daarna kun je hier per soort een andere prijs voor dit project invullen.'));
    const naar = el('a', 'knop zacht', '+ Soort werk erbij');
    naar.href = '#prijslijst';
    naar.addEventListener('click', () => { staat.soortNieuw = true; });
    lijst.appendChild(naar);
  }
  $('pr-eigen').checked = !!(p && p.eigen_prijzen);
  $('pr-prijzen').hidden = !$('pr-eigen').checked;
  $('pr-titel').textContent = p ? 'Project wijzigen' : 'Nieuw project';
  $('pr-naam').value = p ? p.naam : '';
  $('pr-aannemer').value = p ? p.aannemer : '';
  $('pr-adres').value = p ? (p.adres || '') : '';
  $('pr-klaar').checked = !!(p && p.klaar);
  $('pr-klaar-veld').hidden = !p;
  // weg kan zolang niets van dit project op een factuur staat; open dagen blijven staan, zonder project
  $('pr-weg').hidden = !p || p.gebruikt > p.open;
  $('pr-bewerk').hidden = false;
  $('pr-nieuw').hidden = true;
  $('pr-naam').focus();
}

async function bewaarProject() {
  const p = staat.projectBewerk;
  try {
    const aannemer = $('pr-aannemer').value;
    const adres = $('pr-adres').value;
    const eigen = $('pr-eigen').checked;
    const prijzen = {};
    for (const inp of $('pr-prijzen-lijst').querySelectorAll('input')) prijzen[inp.dataset.soort] = inp.value.trim();
    const pid = p ? p.id
      : (await api('POST', 'api/projecten', { klant_id: staat.klantBewerk, naam: $('pr-naam').value, aannemer, adres })).id;
    if (p || eigen) {
      await api('PUT', 'api/projecten/' + pid, { naam: $('pr-naam').value, klaar: $('pr-klaar').checked, aannemer, adres,
        eigen_prijzen: eigen, ...(eigen ? { prijzen } : {}) });
    }
    meld('Project bewaard.');
    await laadProjectenVanKlant();
  } catch (e) { meld(e.message, 'fout'); }
}

async function verwijderProject() {
  const p = staat.projectBewerk;
  if (!p) return;
  const tekst = p.open ? 'De ' + (p.open === 1 ? 'dag' : p.open + ' dagen') + ' in je dagboek ' +
    (p.open === 1 ? 'blijft' : 'blijven') + ' gewoon staan, alleen zonder project.' : 'Het project gaat helemaal weg.';
  const a = await vraag({ titel: 'Project ' + p.naam + ' weghalen?', tekst, ja: 'Weghalen' });
  if (!a.ja) return;
  try {
    await api('DELETE', 'api/projecten/' + p.id);
    meld('Project weggehaald.');
    await laadProjectenVanKlant();
  } catch (e) { meld(e.message, 'fout'); }
}

// ----- tegels (0.4.42): tik = één meer, met − en + op de tegel; meer dingen op een dag tegelijk.
// staat.tellers: werksoort_id -> aantal. "Iets anders" (staat.vrij) is een losse regel die je zelf invult.
const APART = 'facturen.dagboek.apart';

function projectPrijs(w) {
  const pid = $('d-project').value;
  const p = (staat.projecten || []).find((x) => String(x.id) === pid);
  const eigen = p && p.eigen_prijzen && p.prijzen[String(w.id)];
  return eigen ? { kaal: eigen, tekst: euroTekst(prijsCenten(eigen)), eigen: true }
    : { kaal: w.prijs_kaal, tekst: w.prijs_tekst, eigen: false };
}

// eenheid (0.4.45): '12,5 m Blad', '3 uur Montage', '2 × Kast', 'Kast'
const EENHEID_KORT = { stuk: '', m: 'm', m2: 'm²', uur: 'uur' };
function metEenheid(n, naam, eenheid) {
  const kort = EENHEID_KORT[eenheid || 'stuk'];
  if (kort) return aantalTekst(n) + ' ' + kort + ' ' + naam;
  return n === 1 ? naam : aantalTekst(n) + ' × ' + naam;
}
const perTekst = (w) => w.per || 'per stuk';
// 15-12 (Jamie): aantal en omschrijving als twee kolommen, zodat lange tekst onder de tekst doorloopt en niet onder de 1
function regelVak(r, erachter) {
  const kort = EENHEID_KORT[r.eenheid || 'stuk'];
  const vak = el('span', 'dag-regel');
  vak.appendChild(el('span', 'dag-aantal', r.aantal_tekst + (kort ? ' ' + kort : ' \u00d7')));
  vak.appendChild(el('span', 'dag-oms', r.omschrijving + (erachter || '')));
  return vak;
}
// dagregel op het scherm: '12,5 m Blad' of, zoals altijd, '1 × Kast'
function regelTekst(r) {
  const kort = EENHEID_KORT[r.eenheid || 'stuk'];
  return r.aantal_tekst + (kort ? ' ' + kort + ' ' : ' × ') + r.omschrijving;
}

function leesAantal(tekst) {
  const t = String(tekst || '').replace(/\s/g, '').replace(',', '.');
  return /^\d+(\.\d+)?$/.test(t) ? Number(t) : NaN;
}

// 17-12 (pa): meters, m² en uren typ je in plaats van ze aan te tikken. Bij meter mag het ook in cm of mm
// ("480 cm", "4800 mm", "4m80"), en optellen mag ("2,4 + 2,4"). in = waar een kaal getal in staat (m, cm of mm).
// Uit: het aantal in de eenheid van het werk (meter, m², uur), op de mm af, of NaN als het niet te lezen is.
const MAAT_DEEL = { m: 1, cm: 0.01, mm: 0.001 };
function leesMaat(tekst, eenheid, inn) {
  const t = String(tekst || '').toLowerCase().replace(/\s+/g, '').replace(/meter|mtr|m1/g, 'm');
  if (!t) return NaN;
  let som = 0;
  for (const deel of t.split('+')) {
    const getal = (x) => Number(x.replace(',', '.'));
    let m;
    if (eenheid === 'm' && (m = /^(\d+)m(\d{2,3})$/.exec(deel))) som += getal(m[1] + '.' + m[2]);          // 4m80
    else if (eenheid === 'm' && (m = /^(\d+(?:[.,]\d+)?)(mm|cm|m)?$/.exec(deel))) som += getal(m[1]) * MAAT_DEEL[m[2] || inn || 'm'];
    else if (eenheid === 'uur' && (m = /^(\d+)[:u](\d{2})$/.exec(deel))) som += Number(m[1]) + Number(m[2]) / 60;  // 1:30
    else if (eenheid === 'uur' && (m = /^(\d+(?:[.,]\d+)?)(min|u|uur)?$/.exec(deel))) som += getal(m[1]) / (m[2] === 'min' ? 60 : 1);
    else if (eenheid === 'm2' && (m = /^(\d+(?:[.,]\d+)?)(m2|m²)?$/.exec(deel))) som += getal(m[1]);
    else if ((m = /^(\d+(?:[.,]\d+)?)$/.exec(deel))) som += getal(m[1]);
    else return NaN;
  }
  som = Math.round(som * 1000) / 1000;
  return som > 0 ? som : NaN;
}
const MAAT_EENHEDEN = ['m', 'm2', 'uur'];
const isMaat = (w) => MAAT_EENHEDEN.includes(w.eenheid);
const MAAT_VRAAG = { m: 'Hoeveel meter?', m2: 'Hoeveel m²?', uur: 'Hoeveel uur?', stuk: 'Hoeveel?' };
const MAAT_IN = 'facturen.dagboek.maat';  // m, cm of mm: wat je de vorige keer koos (per apparaat)
function maatIn() {
  try { const v = localStorage.getItem(MAAT_IN); return MAAT_DEEL[v] ? v : 'm'; } catch (e) { return 'm'; }
}
const aantalTekst = (n) => String(n).replace('.', ',');

// onkosten en een losse korting gaan niet samen met aangetikt werk; meerwerk en iets anders wel (15-12)
function vrijLos() {
  return !!staat.vrij && (!!staat.onkosten || /^\s*(korting|afkoop)/i.test($('d-vrij-naam').value));
}
const heeftTellers = () => Object.values(staat.tellers || {}).some((n) => n > 0);

function zetTeller(id, n) {
  if (n > 0) staat.tellers[id] = Math.round(n * 1000) / 1000; else delete staat.tellers[id];
  if (vrijLos()) { staat.vrij = false; staat.onkosten = false; $('d-vrij').hidden = true; $('d-vrij-naam').value = ''; }
  toonTegels();
  dagBedrag();
}

// Het invulvak op een tegel per meter, m² of uur (17-12): typen, bij meter kiezen in m, cm of mm, met wat het wordt
function maatVak(w) {
  const m = staat.maat[w.id];
  const vak = el('div', 'd-maat');
  const rij = el('div', 'd-maat-rij');
  const inp = el('input');
  inp.id = 'd-maat-' + w.id;
  inp.inputMode = 'decimal';
  inp.maxLength = 30;
  inp.autocomplete = 'off';
  inp.enterKeyHint = 'done';
  inp.value = m.tekst;
  inp.placeholder = w.eenheid === 'uur' ? 'bijv. 1,5' : (m.in === 'cm' ? 'bijv. 480' : m.in === 'mm' ? 'bijv. 4800' : 'bijv. 4,8');
  inp.setAttribute('aria-label', MAAT_VRAAG[w.eenheid] + ' ' + w.naam);
  const eenheidTekst = el('span', 'd-maat-eenheid', w.eenheid === 'm' ? m.in : EENHEID_KORT[w.eenheid]);
  const weg = el('button', 'knop zacht d-maat-weg', '\u00d7');
  weg.type = 'button';
  weg.setAttribute('aria-label', w.naam + ' weghalen');
  weg.addEventListener('click', () => { delete staat.maat[w.id]; delete staat.tellers[w.id]; toonTegels(); dagBedrag(); });
  rij.append(inp, eenheidTekst, weg);
  vak.appendChild(el('span', 'd-maat-vraag', MAAT_VRAAG[w.eenheid]));
  vak.appendChild(rij);
  if (w.eenheid === 'm') {
    const keus = el('div', 'd-maat-in');
    keus.setAttribute('role', 'group');
    keus.setAttribute('aria-label', 'Getal in');
    for (const x of ['m', 'cm', 'mm']) {
      const k = el('button', 'knop' + (m.in === x ? '' : ' zacht'), x);
      k.type = 'button';
      k.setAttribute('aria-pressed', m.in === x ? 'true' : 'false');
      k.addEventListener('click', () => {
        m.in = x;
        try { localStorage.setItem(MAAT_IN, x); } catch (e) { /* geen opslag: dan alleen nu */ }
        lees();
        toonTegels();
        dagBedrag();
        const v = $('d-maat-' + w.id);
        if (v) v.focus();
      });
      keus.appendChild(k);
    }
    vak.appendChild(keus);
  }
  const uit = el('span', 'd-maat-uit');
  uit.setAttribute('aria-live', 'polite');
  vak.appendChild(uit);
  // wat er staat, meteen in de teller (zonder de tegels opnieuw te tekenen, dan blijft het toetsenbord open)
  function lees() {
    m.tekst = inp.value;
    const n = leesMaat(inp.value, w.eenheid, m.in);
    if (n > 0) staat.tellers[w.id] = n; else delete staat.tellers[w.id];
    const kort = EENHEID_KORT[w.eenheid];
    const getypt = inp.value.trim();
    m.fout = !!getypt && !(n > 0);
    uit.className = 'd-maat-uit' + (m.fout ? ' fout' : '');
    // laat zien wat het wordt als dat anders is dan wat je typte (cm, mm, optellen, 4m80)
    uit.textContent = m.fout ? 'Typ een getal, bijvoorbeeld ' + (w.eenheid === 'uur' ? '1,5 of 1:30' : '4,8')
      : n > 0 && aantalTekst(n) !== getypt.replace('.', ',') ? '= ' + aantalTekst(n) + ' ' + kort : '';
  }
  lees();
  inp.addEventListener('input', () => { lees(); dagBedrag(); });
  inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); inp.blur(); } });
  return vak;
}

// gewone soorten werk plus die van het gekozen project (0.4.43); die van het project achteraan
function zichtbareSoorten() {
  const pid = $('d-project').value;
  const alle = (staat.soorten || []).filter((w) => !w.verborgen);
  return alle.filter((w) => w.project_id === null || w.project_id === undefined)
    .concat(alle.filter((w) => w.project_id !== null && w.project_id !== undefined && String(w.project_id) === pid));
}

function toonTegels() {
  staat.tellers = staat.tellers || {};
  // Dienst of product (0.4.50): eerst het werk, dan wat je levert; met een kopje als er producten zijn
  const alleZichtbaar = zichtbareSoorten();
  const zichtbaar = alleZichtbaar.filter((w) => w.soort !== 'product').concat(alleZichtbaar.filter((w) => w.soort === 'product'));
  const metKopjes = zichtbaar.some((w) => w.soort === 'product');
  staat.maat = staat.maat || {};
  for (const id of Object.keys(staat.tellers)) if (!zichtbaar.some((w) => String(w.id) === id)) delete staat.tellers[id];
  for (const id of Object.keys(staat.maat)) if (!zichtbaar.some((w) => String(w.id) === id)) delete staat.maat[id];
  const s = $('d-soorten');
  leeg(s);
  let vorigeSoort = null;
  for (const w of zichtbaar) {
    const soort = w.soort === 'product' ? 'product' : 'dienst';
    if (metKopjes && soort !== vorigeSoort) s.appendChild(el('h3', 'd-soorten-kop', soort === 'product' ? 'Producten' : 'Werk'));
    vorigeSoort = soort;
    const n = staat.tellers[w.id] || 0;
    const pr = projectPrijs(w);
    const maat = isMaat(w);
    const tegel = el('div', 'd-soort' + (n > 0 || (maat && staat.maat[w.id]) ? ' gekozen' : ''));
    const b = el('button', 'd-soort-knop');
    b.type = 'button';
    b.setAttribute('aria-label', w.naam + ', ' + pr.tekst + ' ' + perTekst(w) + (n > 0 ? ', ' + aantalTekst(n) + ' gekozen' : '') +
      (maat ? '. Tik om in te vullen ' + MAAT_VRAAG[w.eenheid].toLowerCase() : '. Tik voor één meer.'));
    b.appendChild(el('strong', null, w.naam));
    b.appendChild(el('span', null, pr.tekst + ' ' + perTekst(w) + (pr.eigen ? ' (dit project)' : '') +
      (w.project_id !== null && w.project_id !== undefined ? ' · alleen dit project' : '')));
    if (maat) {
      // 17-12 (pa): tikken vraagt hoeveel; er komt niet vanzelf 1 bij
      b.addEventListener('click', () => {
        if (!staat.maat[w.id]) { staat.maat[w.id] = { tekst: '', in: maatIn() }; toonTegels(); dagBedrag(); }
        const v = $('d-maat-' + w.id);
        if (v) v.focus();
      });
      tegel.appendChild(b);
      if (staat.maat[w.id]) tegel.appendChild(maatVak(w));
      s.appendChild(tegel);
      continue;
    }
    b.addEventListener('click', () => zetTeller(w.id, (staat.tellers[w.id] || 0) + 1));
    tegel.appendChild(b);
    if (n > 0) {
      const rij = el('div', 'teller d-soort-teller');
      const min = el('button', 'knop zacht', '−');
      min.type = 'button';
      min.setAttribute('aria-label', 'Eén minder ' + w.naam);
      min.addEventListener('click', () => zetTeller(w.id, (staat.tellers[w.id] || 0) - 1));
      const inp = el('input');
      inp.inputMode = 'decimal';
      inp.maxLength = 30;
      inp.autocomplete = 'off';
      inp.value = aantalTekst(n);
      inp.setAttribute('aria-label', 'Hoeveel ' + w.naam);
      inp.addEventListener('change', () => { const v = leesAantal(inp.value); zetTeller(w.id, v > 0 ? v : 0); });
      const plus = el('button', 'knop zacht', '+');
      plus.type = 'button';
      plus.setAttribute('aria-label', 'Eén meer ' + w.naam);
      plus.addEventListener('click', () => zetTeller(w.id, (staat.tellers[w.id] || 0) + 1));
      rij.append(min, inp, plus);
      tegel.appendChild(rij);
    }
    s.appendChild(tegel);
  }
  if (metKopjes) s.appendChild(el('h3', 'd-soorten-kop', 'Iets anders'));
  const isMeerwerk = !!staat.vrij && !staat.onkosten && /^\s*meerwerk/i.test($('d-vrij-naam').value);
  const vrijAan = !!staat.vrij && !staat.onkosten && !isMeerwerk && !/^\s*(korting|afkoop)/i.test($('d-vrij-naam').value);
  const vrij = el('button', 'd-soort d-soort-vrij' + (vrijAan ? ' gekozen' : ''));
  vrij.type = 'button';
  vrij.setAttribute('aria-pressed', vrijAan ? 'true' : 'false');
  vrij.appendChild(el('strong', null, 'Iets anders'));
  vrij.appendChild(el('span', null, 'zelf invullen'));
  vrij.addEventListener('click', () => {
    staat.vrij = !vrijAan;  // 15-12: kan samen met wat je aantikte (komt er als losse regel bij)
    staat.onkosten = false;
    $('d-vrij-naam').value = $('d-vrij-naam').value.replace(/^(Meerwerk|Korting):\s*/i, '');
    if (!staat.vrij) $('d-vrij-naam').value = '';
    toonTegels();
    dagBedrag();
    if (staat.vrij) $('d-vrij-naam').focus();
  });
  s.appendChild(vrij);
  // Meerwerk (0.4.45): iets anders met 'Meerwerk: ' ervoor, zodat het op de factuur herkenbaar is
  // 15-12 (pa): meerwerk kan samen met wat je aantikte, bijvoorbeeld 2 keukens plus meerwerk op dezelfde dag
  const meer = el('button', 'd-soort d-soort-vrij' + (isMeerwerk ? ' gekozen' : ''));
  meer.type = 'button';
  meer.setAttribute('aria-pressed', isMeerwerk ? 'true' : 'false');
  meer.appendChild(el('strong', null, 'Meerwerk'));
  meer.appendChild(el('span', null, Object.values(staat.tellers).some((n) => n > 0) ? 'erbij, zelf invullen' : 'zelf invullen'));
  meer.addEventListener('click', () => {
    const n = $('d-vrij-naam');
    if (isMeerwerk) {  // nog een keer tikken: meerwerk weg
      staat.vrij = false;
      n.value = '';
      toonTegels();
      dagBedrag();
      return;
    }
    staat.vrij = true;
    staat.onkosten = false;
    n.value = 'Meerwerk: ' + n.value.replace(/^(Meerwerk|Korting):\s*/i, '');
    toonTegels();
    dagBedrag();
    n.focus();
    n.setSelectionRange(n.value.length, n.value.length);
  });
  s.appendChild(meer);
  // Korting (0.4.46): iets anders met 'Korting: ' ervoor; het kastje maakt er altijd een min-bedrag van
  const metTellers = heeftTellers();
  if (!metTellers) staat.dagKorting = false;
  const kort = el('button', 'd-soort d-soort-vrij' + (staat.dagKorting ? ' gekozen' : ''));
  kort.type = 'button';
  kort.appendChild(el('strong', null, 'Korting'));
  kort.appendChild(el('span', null, metTellers ? 'op wat je aantikte' : 'bedrag eraf'));
  kort.addEventListener('click', () => {
    // 12-12: is er al iets aangetikt, dan korting daarop (samen opschrijven); anders een losse kortingsregel
    if (Object.values(staat.tellers || {}).some((n) => n > 0)) {
      staat.dagKorting = !staat.dagKorting;
      toonTegels();
      dagBedrag();
      if (staat.dagKorting) $('d-korting-invoer').focus();
      return;
    }
    staat.dagKorting = false;
    staat.vrij = true;
    staat.onkosten = false;
    staat.tellers = {}; staat.maat = {};
    toonTegels();
    const n = $('d-vrij-naam');
    n.value = 'Korting: ' + n.value.replace(/^(Meerwerk|Korting):\s*/i, '');
    $('d-vrij-eenheid').value = 'stuk';
    dagBedrag();
    n.focus();
    n.setSelectionRange(n.value.length, n.value.length);
  });
  s.appendChild(kort);
  // Onkosten (0.4.51), bijvoorbeeld parkeren: komen op een eigen factuur, met de foto van de bon erachter
  const onk = el('button', 'd-soort d-soort-vrij' + (staat.vrij && staat.onkosten ? ' gekozen' : ''));
  onk.type = 'button';
  onk.appendChild(el('strong', null, 'Onkosten'));
  onk.appendChild(el('span', null, 'parkeren, met bon'));
  onk.addEventListener('click', () => {
    staat.vrij = true;
    staat.onkosten = true;
    staat.tellers = {}; staat.maat = {};
    toonTegels();
    const n = $('d-vrij-naam');
    n.value = n.value.replace(/^(Meerwerk|Korting):\s*/i, '') || 'Parkeren';
    $('d-vrij-eenheid').value = 'stuk';
    dagBedrag();
    $('d-vrij-prijs').focus();
  });
  s.appendChild(onk);
  $('d-vrij').hidden = !staat.vrij;
  if (vrijLos()) staat.dagKorting = false;
  $('d-korting-vak').hidden = !staat.dagKorting;
  const pv = $('d-project').value;
  $('d-vrij-bewaar-veld').hidden = !pv || pv === GEEN_PROJECT || !!staat.onkosten;  // bij Nieuw project en Particulier kan het ook
  $('d-bon-veld').hidden = !(staat.vrij && staat.onkosten);
  $('d-vrij-prijs').previousElementSibling.textContent = staat.vrij && staat.onkosten ? 'Bedrag op de bon (met btw)'
    : (staat.inst && staat.inst.btw_regeling === 'btw_incl' ? 'Prijs, met btw' : 'Prijs, zonder btw');
  $('d-vrij-eenheid').closest('.veld').hidden = !!(staat.vrij && staat.onkosten);
}

// prijs zoals hij getypt wordt, in centen (alleen voor de som onder het formulier; het kastje leest hem zelf na)
function prijsCenten(tekst) {
  let t = String(tekst || '').replace(/[€\s]/g, '');
  if (t.includes(',')) t = t.replace(/\./g, '').replace(',', '.');
  else if (!/^\d+\.\d{1,2}$/.test(t)) t = t.replace(/\./g, '');
  return /^\d+(\.\d+)?$/.test(t) ? Math.round(Number(t) * 100) : NaN;
}

// werk over meer dagen (0.4.40): tweede datum "t/m"; standaard één dag
function zetMeerDagen(aan) {
  $('d-tot-veld').hidden = !aan;
  $('d-meer-dagen').textContent = aan ? 'Toch één dag' : '+ Meer dagen';
  if (aan) {
    const d = new Date(($('d-datum').value || new Date().toISOString().slice(0, 10)) + 'T12:00:00Z');
    d.setUTCDate(d.getUTCDate() + 1);
    if (!$('d-tot').value || $('d-tot').value <= $('d-datum').value) $('d-tot').value = d.toISOString().slice(0, 10);
  } else {
    $('d-tot').value = '';
  }
}

function dagAantal() { return leesMaat($('d-aantal').value, $('d-vrij-eenheid').value, 'm'); }
// wat naar het kastje gaat: het gelezen getal (480 cm wordt 4,8), anders wat er staat (dan legt het kastje uit wat er mis is)
function dagAantalTekst() { const n = dagAantal(); return n > 0 ? aantalTekst(n) : $('d-aantal').value; }
// de vraag boven het aantal past bij de eenheid (17-12): Hoeveel meter? / Hoeveel uur?
function zetAantalVraag() { $('d-aantal-label').textContent = MAAT_VRAAG[$('d-vrij-eenheid').value] || 'Hoeveel?'; }

function dagBedrag() {
  zetAantalVraag();
  const uit = $('d-bedrag');
  const tellers = staat.tellers || {};
  $('d-apart-veld').hidden = Object.keys(tellers).length < 2;
  if (staat.vrij && (vrijLos() || !heeftTellers())) {
    const n = dagAantal();
    const isKorting = /^\s*(korting|afkoop)/i.test($('d-vrij-naam').value);
    $('d-vrij-bewaar-veld').hidden = isKorting || $('d-vrij-bewaar-veld').hidden;
    const prijs = Math.abs(prijsCenten($('d-vrij-prijs').value));
    if (isKorting) {
      const woord = /^\s*afkoop/i.test($('d-vrij-naam').value) ? 'Afkoop: ' : 'Korting: ';
      uit.textContent = prijs > 0 ? woord + euroTekst(-Math.round(Math.max(n, 1) * prijs)) + btwZin() : '';
      return;
    }
    if (staat.onkosten) {
      const kor = staat.inst && staat.inst.btw_regeling === 'kor';
      const t = $('d-vrij-tarief').value === '' ? 21 : Number($('d-vrij-tarief').value);
      const zonder = kor ? prijs : Math.round(prijs * 100 / (100 + t));
      uit.textContent = prijs > 0 ? 'Onkosten: ' + euroTekst(Math.round(Math.max(n, 1) * zonder)) + (kor ? '' : ' zonder btw')
        + '. Komt op een eigen onkostenfactuur.' : '';
      return;
    }
    uit.textContent = prijs > 0 && n > 0
      ? aantalTekst(n) + (EENHEID_KORT[$('d-vrij-eenheid').value] ? ' ' + EENHEID_KORT[$('d-vrij-eenheid').value] : '') + ' × ' + euroTekst(prijs) + ' = ' + euroTekst(Math.round(n * prijs)) + btwZin() : '';
    return;
  }
  const { totaal, delen } = dagTotaal();
  const k = dagKorting(totaal);
  if (k && k.centen) delen.push('korting ' + euroTekst(k.centen));
  let erbij = 0;  // meerwerk of iets anders erbij (15-12)
  if (staat.vrij) {
    const n = dagAantal();
    const prijs = Math.abs(prijsCenten($('d-vrij-prijs').value));
    if (prijs > 0 && n > 0) {
      erbij = Math.round(n * prijs);
      const naam = $('d-vrij-naam').value.trim() || 'iets anders';
      delen.push((n !== 1 ? aantalTekst(n) + ' × ' : '') + naam + ' ' + euroTekst(erbij));
    }
  }
  const btw = staat.inst && staat.inst.btw_regeling === 'btw_incl' ? ' met btw' : ' zonder btw';
  uit.textContent = delen.length ? 'Totaal: ' + euroTekst(totaal - (k && k.centen || 0) + erbij) + btw + ' (' + delen.join(', ') + ')'
    + (k && k.fout ? '. ' + k.fout : '') : '';
}

function dagTotaal() {
  let totaal = 0;
  const delen = [];
  for (const w of zichtbareSoorten()) {
    const n = (staat.tellers || {})[w.id];
    if (!n) continue;
    totaal += Math.round(n * prijsCenten(projectPrijs(w).kaal));
    delen.push(metEenheid(n, w.naam, w.eenheid));
  }
  return { totaal, delen };
}

// Korting op wat je aantikte (12-12): null = geen korting, anders {centen, oms} of {fout}
function dagKorting(totaal) {
  if (!staat.dagKorting || vrijLos() || !heeftTellers()) return null;
  const t = $('d-korting-invoer').value.trim().replace(/%\s*$/, '');
  if (!t) return null;
  if (staat.dagKortingEuro) {
    const centen = Math.abs(prijsCenten(t));
    if (!(centen > 0)) return { fout: 'Dat bedrag kan niet.' };
    if (centen > totaal) return { fout: 'De korting is meer dan het totaal.' };
    return { centen, oms: 'Korting' };
  }
  const pct = Number(t.replace(',', '.'));
  if (!(pct > 0 && pct <= 100)) return { fout: 'Die korting kan niet: 1% tot 100%.' };
  return { centen: Math.round(totaal * pct / 100), oms: 'Korting ' + String(pct).replace('.', ',') + '%' };
}

function zetKortingSoort(euro) {
  staat.dagKortingEuro = euro;
  $('d-korting-pct').className = 'knop' + (euro ? ' zacht' : '');
  $('d-korting-euro').className = 'knop' + (euro ? '' : ' zacht');
  $('d-korting-pct').setAttribute('aria-pressed', euro ? 'false' : 'true');
  $('d-korting-euro').setAttribute('aria-pressed', euro ? 'true' : 'false');
  dagBedrag();
}

function euroTekst(centen) {
  const e = Math.floor(Math.abs(centen) / 100);
  const c = Math.abs(centen) % 100;
  return '€ ' + (centen < 0 ? '-' : '') + String(e).replace(/\B(?=(\d{3})+(?!\d))/g, '.') + ',' + String(c).padStart(2, '0');
}

function telAantal(stap) {
  const n = dagAantal();
  const nieuw = Math.max(1, Math.round(((n > 0 ? n : 0) + stap) * 1000) / 1000);
  $('d-aantal').value = aantalTekst(nieuw);
  dagBedrag();
}

async function dagBewaren() {
  if (staat.bezig) return;
  const klant = $('d-klant').value;
  const vrij = !!staat.vrij;
  const items = Object.entries(staat.tellers || {}).map(([id, n]) => ({ werksoort_id: Number(id), aantal: aantalTekst(n) }));
  // 17-12: een tegel per meter of uur die open staat maar niet goed is ingevuld
  const maatFout = Object.entries(staat.maat || {}).find(([id, m]) => m.fout || (!m.tekst.trim() && !staat.tellers[id]));
  if (maatFout) {
    const w = (staat.soorten || []).find((x) => String(x.id) === maatFout[0]);
    meld(maatFout[1].fout ? (w ? w.naam + ': ' : '') + 'dat getal snap ik niet. Typ bijvoorbeeld 4,8.'
      : (w ? w.naam + ': ' : '') + MAAT_VRAAG[w ? w.eenheid : 'stuk'].toLowerCase().replace(/\?$/, '') + '? Vul het in of tik op \u00d7.', 'fout');
    const v = $('d-maat-' + maatFout[0]);
    if (v) v.focus();
    return;
  }
  if (!vrij && !items.length) { meld('Tik aan wat je gedaan hebt.', 'fout'); return; }
  const korting = items.length ? dagKorting(dagTotaal().totaal) : null;
  if (korting && korting.fout) { meld(korting.fout, 'fout'); $('d-korting-invoer').focus(); return; }
  if (vrij && !$('d-vrij-naam').value.trim()) { meld('Vul in wat je gedaan hebt.', 'fout'); $('d-vrij-naam').focus(); return; }
  if (vrij && !$('d-vrij-prijs').value.trim()) { meld('Vul de prijs in.', 'fout'); $('d-vrij-prijs').focus(); return; }
  if (!klant) { meld('Kies voor wie.', 'fout'); return; }
  let project = $('d-project').value;
  if (!project) { meld('Kies een project (of Geen project).', 'fout'); wijsProjectAan(); return; }
  const tot = !$('d-tot-veld').hidden && $('d-tot').value ? $('d-tot').value : null;
  if (tot && tot < $('d-datum').value) { meld('De laatste dag ligt voor de eerste dag.', 'fout'); $('d-tot').focus(); return; }
  // bij Particulier komt naam of adres vooraan in "wat erbij" (op de factuur: Particulier, naam/adres, wat erbij)
  const notitie = [project === PARTICULIER ? $('d-particulier').value.trim() : '', $('d-notitie').value.trim()]
    .filter(Boolean).join(', ');
  if (notitie.length > 100) { meld('Naam/adres en "wat erbij" samen zijn te lang (hooguit 100 tekens).', 'fout'); return; }
  const nieuweNaam = $('d-project-nieuw').value.trim();
  if (project === 'nieuw' && !nieuweNaam) { meld('Vul de naam van het nieuwe project in.', 'fout'); $('d-project-nieuw').focus(); return; }
  staat.bezig = true;
  const knop = $('d-bewaar');
  knop.disabled = true;
  try {
    if (project === PARTICULIER) {
      // het project Particulier van deze klant; bestaat hij al, dan geeft het kastje die terug
      const p = await api('POST', 'api/projecten', { klant_id: Number(klant), naam: PARTICULIER_NAAM });
      staat.projecten = (staat.projecten || []).filter((x) => x.id !== p.id).concat([p]);
      project = String(p.id);
    } else if (project === 'nieuw') {
      // eerst het project; bestaat de naam al bij deze klant, dan krijg je dat project terug
      const p = await api('POST', 'api/projecten', { klant_id: Number(klant), naam: nieuweNaam,
        aannemer: $('d-project-aannemer').value, adres: $('d-project-adres').value });
      project = String(p.id);
      staat.projecten = (staat.projecten || []).filter((x) => x.id !== p.id).concat([p]);
      vulProjectKeuze(project);
      $('d-project-nieuw').value = '';
      $('d-project-aannemer').value = '';
      $('d-project-adres').value = '';
    }
    const onkosten = vrij && !!staat.onkosten;
    const bon = onkosten && $('d-bon').files[0] ? await bonNaarJpeg($('d-bon').files[0]) : null;
    let vrijSoort = null;
    if (vrij && !onkosten && $('d-vrij-bewaar').checked && project !== GEEN_PROJECT && !/^\s*(korting|afkoop)/i.test($('d-vrij-naam').value)) {
      // eerst de nieuwe knop bij dit project, dan de dag met die knop
      vrijSoort = await api('POST', 'api/werksoorten', { naam: $('d-vrij-naam').value, prijs: $('d-vrij-prijs').value,
        tarief: $('d-vrij-tarief').value === '' ? null : Number($('d-vrij-tarief').value), project_id: Number(project),
        eenheid: $('d-vrij-eenheid').value });
    }
    const bouwnr = $('d-bouwnr').value.trim();
    const basis = { datum: $('d-datum').value, klant_id: Number(klant), werksoort_id: null, notitie, bouwnr, tot,
      project_id: project !== GEEN_PROJECT ? Number(project) : null };
    const vrijRegel = () => api('POST', 'api/dagboek', { ...basis,
      ...(vrijSoort ? { aantal: dagAantalTekst(), werksoort_id: vrijSoort.id } : { aantal: dagAantalTekst(),
        omschrijving: $('d-vrij-naam').value, prijs: $('d-vrij-prijs').value, eenheid: $('d-vrij-eenheid').value,
        tarief: $('d-vrij-tarief').value === '' ? null : Number($('d-vrij-tarief').value),
        ...(onkosten ? { onkosten: true, bon, met_btw: true } : {}) }) });
    // 15-12: eerst wat je aantikte, dan meerwerk of iets anders als eigen regel op dezelfde dag
    const r = items.length ? await api('POST', 'api/dagboek', { ...basis, aantal: '1', items, apart: $('d-apart').checked })
      : await vrijRegel();
    let rVrij = items.length ? null : (vrij ? r : null);
    let vrijFout = '';
    let kortingFout = '';
    if (korting && korting.centen) {
      try {
        await api('POST', 'api/dagboek', { datum: $('d-datum').value, klant_id: Number(klant), werksoort_id: null, notitie, bouwnr, tot,
          project_id: project !== GEEN_PROJECT ? Number(project) : null, aantal: '1', omschrijving: korting.oms,
          prijs: euroTekst(korting.centen).slice(2), eenheid: 'stuk', tarief: null });
      } catch (e) {
        kortingFout = e.message;
      }
    }
    if (items.length && vrij) {
      try { rVrij = await vrijRegel(); } catch (e) { vrijFout = e.message; }
    }
    onthoud(LAATSTE_KLANT, klant);
    if (items.length) onthoud(APART, $('d-apart').checked ? '1' : '');
    const wat = (items.length ? (r.totaal_tekst || r.bedrag_tekst) : '') +
      (korting && korting.centen ? ', met ' + euroTekst(korting.centen) + ' korting' : '') +
      (rVrij ? (items.length ? ', plus ' + regelTekst(rVrij) + ' (' + rVrij.bedrag_tekst + ')' : regelTekst(rVrij)) : '');
    if (vrijFout) meld('Opgeschreven, maar ' + ($('d-vrij-naam').value.trim() || 'het meerwerk') + ' niet: ' + vrijFout +
      ' Het staat nog ingevuld: tik nog een keer op Opschrijven.', 'fout');
    else if (kortingFout) meld('Opgeschreven, maar de korting niet: ' + kortingFout + ' Zet hem er los bij met Korting.', 'fout');
    else meld('Opgeschreven: ' + r.dag_tekst + ', ' + wat + (r.project_tekst ? ' op ' + r.project_tekst : '') + '.');
    staat.tellers = {}; staat.maat = {};
    staat.dagKorting = false;
    $('d-korting-invoer').value = '';
    if (vrijFout) {  // alleen het meerwerk blijft staan, zodat je het nog een keer kunt opschrijven
      if (vrijSoort) $('d-vrij-bewaar').checked = false;  // de knop bestaat al
      toonTegels();
      dagBedrag();
      await toonDagboek();
      return;
    }
    staat.vrij = false;
    staat.onkosten = false;
    $('d-bon').value = '';
    $('d-vrij-bewaar').checked = false;
    if (vrijSoort) meld('Opgeschreven, en ' + vrijSoort.naam + ' staat nu als knop bij dit project.');
    $('d-aantal').value = '1';
    $('d-notitie').value = '';
    $('d-bouwnr').value = '';
    $('d-particulier').value = '';
    zetMeerDagen(false);
    $('d-vrij-naam').value = '';
    $('d-vrij-eenheid').value = 'stuk';
    $('d-vrij-prijs').value = '';
    $('d-vrij-tarief').value = '';
    $('d-project').value = '';  // volgende keer weer Geen project
    await toonDagboek();
  } catch (e) {
    meld(e.message, 'fout');
  } finally {
    staat.bezig = false;
    knop.disabled = false;
  }
}

// Wat nog niet op een factuur staat, per klant, met onderaan de knop om er een factuur van te maken.
// 15-12 (Jamie): op datum, met een pijltje om oudste/nieuwste eerst te kiezen (onthouden)
const OPEN_NIEUWSTE = 'facturen.dagboek.nieuwste';
function toonOpen(open) {
  staat.openRijen = open;
  const doos = $('d-open');
  leeg(doos);
  const nieuwste = herinner(OPEN_NIEUWSTE) === '1';
  const richting = nieuwste ? -1 : 1;
  // binnen een dag de volgorde van het kastje: eerst wat je met de pijltjes zette, anders het aangetikte werk, dan iets
  // anders, meerwerk en korting (Jamie 15-12). Sorteren is stabiel, dus alleen de datum draait om.
  open = [...open].sort((a, b) => richting * String(a.datum).localeCompare(String(b.datum)));
  if (open.length > 1) {
    const balk = el('div', 'd-volgorde');
    const knop = el('button', 'knop zacht klein-knop', nieuwste ? 'Datum \u2193 nieuwste eerst' : 'Datum \u2191 oudste eerst');
    knop.type = 'button';
    knop.setAttribute('aria-label', 'Volgorde: ' + (nieuwste ? 'nieuwste' : 'oudste') + ' eerst. Tik om om te draaien.');
    knop.addEventListener('click', () => { onthoud(OPEN_NIEUWSTE, nieuwste ? '' : '1'); toonOpen(staat.openRijen); });
    balk.appendChild(knop);
    doos.appendChild(balk);
  }
  const perKlant = new Map();
  for (const r of open) {
    if (!perKlant.has(r.klant_id)) perKlant.set(r.klant_id, []);
    perKlant.get(r.klant_id).push(r);
  }
  for (const [klantId, alleRijen] of perKlant) {
    const kaart = el('div', 'kaart');
    kaart.appendChild(el('h2', null, 'Nog niet gefactureerd: ' + alleRijen[0].klant_naam));
    const rijen = alleRijen.filter((r) => !r.onkosten);
    const onkosten = alleRijen.filter((r) => r.onkosten);
    if (!rijen.length) { kaart.appendChild(onkostenBlok(klantId, onkosten)); doos.appendChild(kaart); continue; }
    // per project een blokje (op datum van het eerste werk, zonder project als laatste); zonder projecten één lijst
    const perProject = new Map();
    for (const r of rijen) {
      const sleutel = r.project_id || 0;
      if (!perProject.has(sleutel)) perProject.set(sleutel, []);
      perProject.get(sleutel).push(r);
    }
    const groepen = [...perProject.entries()].sort((a, b) => (a[0] === 0) - (b[0] === 0));
    const metKoppen = groepen.some(([pid]) => pid !== 0);
    // pijltjes (15-12): alleen als er ergens op één dag meer regels staan; dan in de hele kaart een vaste kolom
    const dagSleutel = (r) => (r.project_id || 0) + '|' + r.datum;
    const perDag = new Map();
    for (const r of rijen) {
      if (!perDag.has(dagSleutel(r))) perDag.set(dagSleutel(r), []);
      perDag.get(dagSleutel(r)).push(r);
    }
    const metPijlen = [...perDag.values()].some((d) => d.length > 1);
    let totaal = 0;
    for (const [pid, groep] of groepen) {
      let sub = 0;
      if (metKoppen) kaart.appendChild(el('h3', 'd-project-kop', pid ? groep[0].project_tekst : 'Zonder project'));
      const ul = el('ul', 'lijst dagen');
      let vorigeDag = null;
      for (const r of groep) {
        sub += r.bedrag;
        const zelfdeDag = r.dag_tekst === vorigeDag;  // dezelfde dag: de datum maar één keer zichtbaar
        vorigeDag = r.dag_tekst;
        const li = el('li', 'dag' + (zelfdeDag ? ' dag-zelfde' : ''));
        const links = el('div', 'dag-tekst');
        links.appendChild(el('strong', zelfdeDag ? 'dag-datum-stil' : null, r.dag_tekst));
        const extra = [r.bouwnr ? 'nr ' + r.bouwnr : '', r.notitie].filter(Boolean).join(' · ');
        links.appendChild(regelVak(r, extra ? ' (' + extra + ')' : ''));
        li.appendChild(links);
        li.appendChild(el('span', 'dag-bedrag', r.bedrag_tekst));
        if (metPijlen) li.appendChild(pijlen(perDag.get(dagSleutel(r)), r));
        li.appendChild(zekerKnop('Weg', async () => {
          try { await api('DELETE', 'api/dagboek/' + r.id); meld('Weggehaald.'); await toonDagboek(); } catch (e) { meld(e.message, 'fout'); }
        }));
        ul.appendChild(li);
      }
      kaart.appendChild(ul);
      totaal += sub;
      if (metKoppen && groepen.length > 1) {
        const rij = el('div', 'totaalrij d-project-sub');
        rij.appendChild(el('span', null, 'Totaal ' + (pid ? groep[0].project_tekst : 'zonder project')));
        rij.appendChild(el('span', 'bedrag', euroTekst(sub)));
        if (pid) {
          const alleen = el('button', 'knop zacht klein-knop', 'Factuur van dit project');
          alleen.type = 'button';
          alleen.addEventListener('click', () => factuurUitDagboek(klantId, pid));
          rij.appendChild(alleen);
        }
        kaart.appendChild(rij);
      }
    }
    const tot = el('div', 'totaalrij eind');
    tot.appendChild(el('span', null, 'Totaal nog te factureren' + btwZin()));
    tot.appendChild(el('span', 'bedrag', euroTekst(totaal)));
    kaart.appendChild(tot);
    const knoppen = el('div', 'knoppen');
    const maak = el('button', 'knop groot', groepen.length > 1 && metKoppen ? 'Factuur van alles' : 'Factuur maken');
    maak.type = 'button';
    maak.addEventListener('click', () => factuurUitDagboek(klantId, groepen.length === 1 && metKoppen ? groepen[0][0] : null));
    knoppen.appendChild(maak);
    // staan er dagen uit meer weken open, dan per week een knop (veel opdrachtgevers willen één factuur per week)
    const weken = weekenVan(rijen);
    if (weken.length > 1) {
      maak.textContent = 'Factuur van alles';
      for (const w of weken) {
        const b = el('button', 'knop zacht', 'Factuur week ' + w.nr);
        b.type = 'button';
        b.title = w.tekst;
        b.addEventListener('click', () => factuurUitDagboek(klantId, null, w));
        knoppen.appendChild(b);
      }
    }
    kaart.appendChild(knoppen);
    if (onkosten.length) kaart.appendChild(onkostenBlok(klantId, onkosten));
    doos.appendChild(kaart);
  }
}

// Pijltjes (15-12, Jamie): een regel binnen zijn dag een plek omhoog of omlaag; zo komt hij ook op de factuur
function pijlen(dag, r) {
  const vak = el('div', 'dag-pijlen');
  const i = dag.indexOf(r);
  const knop = (tekst, naar, label) => {
    const b = el('button', 'knop zacht dag-pijl', tekst);
    b.type = 'button';
    b.setAttribute('aria-label', label + ': ' + regelTekst(r));
    const j = i + naar;
    if (dag.length < 2 || j < 0 || j >= dag.length) { b.disabled = true; b.classList.add('stil'); return b; }
    b.addEventListener('click', async () => {
      const ids = dag.map((x) => x.id);
      [ids[i], ids[j]] = [ids[j], ids[i]];
      try { await api('POST', 'api/dagboek/volgorde', { ids }); await toonDagboek(); } catch (e) { meld(e.message, 'fout'); }
    });
    return b;
  };
  vak.append(knop('\u2191', -1, 'Omhoog'), knop('\u2193', 1, 'Omlaag'));
  return vak;
}

// Onkosten (0.4.51): apart, met de bon te bekijken en een eigen factuur
function onkostenBlok(klantId, rijen) {
  const blok = el('div', 'd-onkosten');
  blok.appendChild(el('h3', 'd-project-kop', 'Onkosten (eigen factuur)'));
  const ul = el('ul', 'lijst dagen');
  let som = 0;
  for (const r of rijen) {
    som += r.bedrag;
    const li = el('li', 'dag');
    const links = el('div', 'dag-tekst');
    links.appendChild(el('strong', null, r.dag_tekst));
    links.appendChild(regelVak(r, (r.notitie ? ' (' + r.notitie + ')' : '') + (r.bon ? '' : ' · geen bon')));
    li.appendChild(links);
    li.appendChild(el('span', 'dag-bedrag', r.bedrag_tekst));
    if (r.bon) {
      const b = el('button', 'knop zacht klein-knop', 'Bon');
      b.type = 'button';
      b.addEventListener('click', async () => {
        const al = li.nextElementSibling && li.nextElementSibling.classList.contains('d-bon-beeld') ? li.nextElementSibling : null;
        if (al) { al.remove(); return; }
        try {
          const data = (await api('GET', `api/dagboek/${r.id}/bon`)).data;
          const vak = el('li', 'd-bon-beeld');
          const img = el('img');
          img.alt = 'Bon bij ' + regelTekst(r);
          img.src = 'data:image/jpeg;base64,' + data;
          vak.appendChild(img);
          li.after(vak);
        } catch (e) { meld(e.message, 'fout'); }
      });
      li.appendChild(b);
    }
    li.appendChild(zekerKnop('Weg', async () => {
      try { await api('DELETE', 'api/dagboek/' + r.id); meld('Weggehaald.'); await toonDagboek(); } catch (e) { meld(e.message, 'fout'); }
    }));
    ul.appendChild(li);
  }
  blok.appendChild(ul);
  const rij = el('div', 'totaalrij d-project-sub');
  rij.appendChild(el('span', null, 'Totaal onkosten'));
  rij.appendChild(el('span', 'bedrag', euroTekst(som)));
  const maak = el('button', 'knop zacht klein-knop', 'Onkostenfactuur maken');
  maak.type = 'button';
  maak.addEventListener('click', () => factuurUitDagboek(klantId, null, null, true));
  rij.appendChild(maak);
  blok.appendChild(rij);
  return blok;
}

// Foto van een bon: kleiner en in grijs, zodat hij in één bericht past (net als het logo) en leesbaar blijft
function bonNaarJpeg(bestand) {
  return new Promise((klaar, mis) => {
    if (bestand.size > 25 * 1024 * 1024) { mis(new Error('Deze foto is te groot.')); return; }
    const beeld = new Image();
    beeld.onload = () => {
      let schaal = Math.min(1, 1600 / Math.max(beeld.naturalWidth, beeld.naturalHeight));
      for (let poging = 0; poging < 8; poging++) {
        const c = document.createElement('canvas');
        c.width = Math.max(1, Math.round(beeld.naturalWidth * schaal));
        c.height = Math.max(1, Math.round(beeld.naturalHeight * schaal));
        const ctx = c.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, c.width, c.height);
        ctx.drawImage(beeld, 0, 0, c.width, c.height);
        const px = ctx.getImageData(0, 0, c.width, c.height);
        for (let i = 0; i < px.data.length; i += 4) {
          const g = Math.round(0.299 * px.data[i] + 0.587 * px.data[i + 1] + 0.114 * px.data[i + 2]);
          px.data[i] = px.data[i + 1] = px.data[i + 2] = g;
        }
        ctx.putImageData(px, 0, 0);
        const tekst = c.toDataURL('image/jpeg', poging < 3 ? 0.75 - poging * 0.1 : 0.5).split(',')[1];
        if (tekst.length * 3 / 4 <= 66000) { klaar(tekst); return; }
        if (poging >= 2) schaal *= 0.82;
      }
      mis(new Error('De foto van de bon is te groot. Probeer een andere foto.'));
    };
    beeld.onerror = () => mis(new Error('Deze foto kon niet gelezen worden. Kies een jpg of png.'));
    const lezer = new FileReader();
    lezer.onload = () => { beeld.src = lezer.result; };
    lezer.onerror = () => mis(new Error('Deze foto kon niet gelezen worden.'));
    lezer.readAsDataURL(bestand);
  });
}

const MAANDEN_KORT = ['jan', 'feb', 'mrt', 'apr', 'mei', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'];

// ISO-week (maandag t/m zondag) van een datum 'jjjj-mm-dd'; geeft de weken van de rijen, oudste eerst
// Betreft-regel bij een factuur uit het dagboek (13-12-2026): "Werk week 50 (7 t/m 12 dec)", over meer weken "Werk 30 nov t/m 12 dec"
function betreftVoorstel(van, tot) {
  tot = tot || van;
  const kort = (iso) => { const d = new Date(iso + 'T12:00:00Z'); return d.getUTCDate() + ' ' + MAANDEN_KORT[d.getUTCMonth()]; };
  const zelfdeMaand = van.slice(0, 7) === tot.slice(0, 7);
  const span = van === tot ? kort(van) : (zelfdeMaand ? String(Number(van.slice(8, 10))) : kort(van)) + ' t/m ' + kort(tot);
  const a = isoWeek(van);
  return a.sleutel === isoWeek(tot).sleutel ? 'Werk week ' + a.nr + ' (' + span + ')' : 'Werk ' + span;
}

function isoWeek(iso) {
  const d = new Date(iso + 'T12:00:00Z');
  const dag = (d.getUTCDay() + 6) % 7;  // maandag = 0
  const maandag = new Date(d); maandag.setUTCDate(d.getUTCDate() - dag);
  const zondag = new Date(maandag); zondag.setUTCDate(maandag.getUTCDate() + 6);
  const donderdag = new Date(maandag); donderdag.setUTCDate(maandag.getUTCDate() + 3);
  const jan1 = new Date(Date.UTC(donderdag.getUTCFullYear(), 0, 1));
  const nr = Math.floor((donderdag - jan1) / 86400000 / 7) + 1;
  const kort = (x) => x.getUTCDate() + ' ' + MAANDEN_KORT[x.getUTCMonth()];
  return { sleutel: donderdag.getUTCFullYear() + '-' + nr, nr, van: maandag.toISOString().slice(0, 10),
    tot: zondag.toISOString().slice(0, 10), tekst: kort(maandag) + ' t/m ' + kort(zondag) };
}

function weekenVan(rijen) {
  const weken = new Map();
  for (const r of rijen) { const w = isoWeek(r.datum); if (!weken.has(w.sleutel)) weken.set(w.sleutel, w); }
  return [...weken.values()].sort((a, b) => a.van.localeCompare(b.van));
}

function toonOud(rijen) {
  // 13-12-2026 (Jamie): blok "Al op een factuur" onder het dagboek niet meer tonen.
  $('d-oud').hidden = true;
  return;
  const ul = $('d-oud-lijst');
  leeg(ul);
  for (const r of rijen) {
    const li = el('li', 'dag');
    const links = el('div', 'dag-tekst');
    links.appendChild(el('strong', null, r.dag_tekst));
    links.appendChild(el('span', null, regelTekst(r) + ' · ' + (r.project_tekst || r.klant_naam)));
    li.appendChild(links);
    li.appendChild(el('span', 'label', r.factuur_nummer));
    ul.appendChild(li);
  }
}

async function factuurUitDagboek(klantId, projectId, week, onkosten) {
  if (!staat.status.ingesteld) { location.hash = '#instellingen'; return; }
  try {
    staat.voorstelVraag = { klant_id: klantId, project_id: projectId || null,
      ...(week ? { van: week.van, tot: week.tot } : {}), ...(onkosten ? { onkosten: true } : {}) };
    staat.voorstel = await api('POST', 'api/dagboek/voorstel', { ...staat.voorstelVraag, meerwerk_samen: meerwerkSamen() });
  } catch (e) { meld(e.message, 'fout'); return; }
  if (huidige() === 'nieuw') await toon(); else location.hash = '#nieuw';
}

// ----- prijslijst (12-12): soorten werk en producten op één eigen pagina
async function toonPrijslijst() {
  staat.status = await api('GET', 'api/status');
  staat.inst = await api('GET', 'api/instellingen');
  const [soorten, projecten] = await Promise.all([api('GET', 'api/werksoorten'), api('GET', 'api/projecten'), laadKlanten()]);
  staat.soorten = soorten;
  staat.projecten = projecten;
  $('ws-tarief-veld').hidden = zonderBtw(staat.inst.btw_regeling);
  $('ws-prijs').previousElementSibling.textContent = staat.inst.btw_regeling === 'btw_incl' ? 'Prijs, met btw'
    : (zonderBtw(staat.inst.btw_regeling) ? 'Prijs' : 'Prijs, zonder btw');
  toonSoortenLijst();
  if (staat.soortNieuw || !soorten.length) { staat.soortNieuw = false; bewerkSoort(null); }
}

function toonSoortenLijst() {
  const ul = $('ws-lijst');
  leeg(ul);
  const soort = (w) => (w.verborgen ? 2 : w.soort === 'product' ? 1 : 0);
  const lijst = (staat.soorten || []).slice().sort((a, b) => soort(a) - soort(b));
  let vorige = null;
  for (const w of lijst) {
    if (soort(w) !== vorige) {
      vorige = soort(w);
      ul.appendChild(el('li', 'ws-kop', ['Werk', 'Producten', 'Verborgen'][vorige]));
    }
    const li = el('li', 'kaart klant');
    const k = el('button', 'klantknop');
    k.type = 'button';
    k.appendChild(el('strong', null, w.naam));
    k.appendChild(el('span', 'klein', (w.soort === 'product' ? 'Product · ' : '') + w.prijs_tekst + ' ' + perTekst(w) + (w.tarief !== null && !zonderBtw(staat.inst.btw_regeling) ? ', btw ' + w.tarief + '%' : '')));
    if (w.project_id !== null && w.project_id !== undefined) {
      const pr = (staat.projecten || []).find((x) => x.id === w.project_id);
      k.appendChild(el('span', 'label', 'alleen ' + (pr ? pr.naam : 'één project')));
    }
    if (w.verborgen) k.appendChild(el('span', 'label', 'verborgen'));
    k.addEventListener('click', () => bewerkSoort(w));
    li.appendChild(k);
    ul.appendChild(li);
  }
  $('ws-bewerk').hidden = true;
  $('ws-knoppen').hidden = false;
}

function bewerkSoort(w) {
  staat.soortBewerk = w ? w.id : 'nieuw';
  $('ws-titel').textContent = w ? 'Wijzigen in je prijslijst' : 'Erbij in je prijslijst';
  $('ws-naam').value = w ? w.naam : '';
  $('ws-prijs').value = w ? w.prijs_kaal : '';
  $('ws-eenheid').value = w ? (w.eenheid || 'stuk') : 'stuk';
  $('ws-soort').value = w ? (w.soort || 'dienst') : 'dienst';
  $('ws-tarief').value = w && w.tarief !== null ? String(w.tarief) : '';
  $('ws-verborgen').checked = !!(w && w.verborgen);
  // bij welk project (0.4.43): alle projecten, of één open project (met de klant erbij)
  const ps = $('ws-project');
  leeg(ps);
  const alle = el('option', null, 'Alle projecten (gewone knop)');
  alle.value = '';
  ps.appendChild(alle);
  const klantNaam = (id) => ((staat.klanten || []).find((k) => k.id === id) || {}).naam || '';
  for (const p of (staat.projecten || []).filter((x) => !x.klaar || (w && w.project_id === x.id))) {
    const o = el('option', null, 'Alleen ' + p.naam + (p.aannemer ? ' (' + p.aannemer + ')' : '') + ' – ' + klantNaam(p.klant_id));
    o.value = String(p.id);
    ps.appendChild(o);
  }
  ps.value = w && w.project_id !== null && w.project_id !== undefined ? String(w.project_id) : '';
  $('ws-verborgen-label').hidden = !w;
  $('ws-weg').hidden = !w || w.gebruikt > 0;
  $('ws-bewerk').hidden = false;
  $('ws-knoppen').hidden = true;
  $('ws-naam').focus();
}

async function bewaarSoort() {
  const t = $('ws-tarief').value;
  const data = { naam: $('ws-naam').value, prijs: $('ws-prijs').value, eenheid: $('ws-eenheid').value, soort: $('ws-soort').value, tarief: t === '' ? null : Number(t),
    verborgen: $('ws-verborgen').checked, project_id: $('ws-project').value ? Number($('ws-project').value) : null };
  try {
    const w = staat.soortBewerk === 'nieuw'
      ? await api('POST', 'api/werksoorten', data)
      : await api('PUT', 'api/werksoorten/' + staat.soortBewerk, data);
    meld('Bewaard.');
    await toon();
  } catch (e) { meld(e.message, 'fout'); }
}

async function verwijderSoort() {
  try {
    await api('DELETE', 'api/werksoorten/' + staat.soortBewerk);
    meld('Verwijderd.');
    await toon();
  } catch (e) { meld(e.message, 'fout'); }
}

// ---------- facturen ----------
// Zelfde regel als 'Nog niet betaald' in het overzicht (overzicht.py).
function nietBetaald(f) {
  return !f.betaald && !f.credit_nummer && (f.credit_van === null || f.credit_van === undefined) && f.totalen.totaal > 0;
}

function teLaat(f) {
  return nietBetaald(f) && !!f.vervaldatum && f.vervaldatum < vandaagIso();
}

function vandaagIso() {
  if (staat.status && staat.status.vandaag) return staat.status.vandaag;
  const d = new Date();  // lokale datum, niet UTC
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

const F_STATUS = {
  '': [() => true, 'Er zijn nog geen facturen.'],
  open: [nietBetaald, 'Alles is betaald.'],
  laat: [teLaat, 'Geen facturen te laat.'],
  betaald: [(f) => f.betaald, 'Nog geen betaalde facturen.'],
};

async function toonFacturen() {
  staat.fAlle = await api('GET', 'api/facturen');
  // Uit een tegel van het overzicht: 'open' wordt de knop Open, het jaar blijft als balk staan.
  if (staat.fFilter && staat.fFilter.open) { staat.fStatus = 'open'; staat.fFilter = { jaar: staat.fFilter.jaar, open: false }; }
  tekenFacturen();
}

function tekenFacturen() {
  const alle = staat.fAlle || [];
  const fl = staat.fFilter;
  const st = staat.fStatus || '';
  const zoek = ($('f-zoek').value || '').trim().toLowerCase();
  const inJaar = fl ? alle.filter((f) => f.datum.startsWith(fl.jaar)) : alle;
  for (const k of document.querySelectorAll('#f-chips button')) {
    const n = inJaar.filter(F_STATUS[k.dataset.status][0]).length;
    k.textContent = k.dataset.naam || (k.dataset.naam = k.textContent);
    if (k.dataset.status) k.appendChild(el('span', 'f-tel', String(n)));
    k.setAttribute('aria-pressed', String(k.dataset.status === st));
    k.classList.toggle('rood', k.dataset.status === 'laat' && n > 0);
  }
  const zoekCenten = /^[\d.,\s€]+$/.test(zoek) ? zoek.replace(/[€\s.]/g, '').replace(',', '.') : null;
  const lijst = inJaar.filter(F_STATUS[st][0]).filter((f) => !zoek
    || f.nummer.toLowerCase().includes(zoek)
    || (f.klant.naam || '').toLowerCase().includes(zoek)
    || (zoekCenten && f.totalen.totaal_tekst.replace(/[€\s.]/g, '').replace(',', '.').includes(zoekCenten)));
  $('f-filter').hidden = !fl;
  if (fl) $('f-filter-tekst').textContent = 'Facturen van ' + fl.jaar;
  const ul = $('f-lijst');
  leeg(ul);
  $('f-leeg').hidden = lijst.length > 0;
  $('f-leeg').textContent = zoek ? 'Niets gevonden voor "' + zoek + '".' : F_STATUS[st][1];
  for (const f of lijst) ul.appendChild(factuurItem(f));
}

function factuurStatus(f) {
  if (f.credit_bij || f.credit_nummer) return null;
  if (f.betaald) return ['betaald', 'goed'];
  if (!(f.totalen.totaal > 0)) return null;
  const vandaag = vandaagIso();
  if (f.vervaldatum && f.vervaldatum < vandaag) {
    const dagen = Math.round((Date.parse(vandaag) - Date.parse(f.vervaldatum)) / 864e5);
    return [dagen === 1 ? '1 dag te laat' : dagen + ' dagen te laat', 'fout'];
  }
  if (!f.vervaldatum) return ['open', 'waarschuwing'];
  const [, m, d] = f.vervaldatum.split('-').map(Number);
  return ['open, uiterlijk ' + d + ' ' + MAANDEN[m - 1].slice(0, 3), 'waarschuwing'];
}

function factuurItem(f) {
  const li = el('li', 'kaart factuur');
  const boven = el('div', 'f-boven');
  const nr = el('div', 'f-nummer');
  nr.appendChild(el('strong', null, f.nummer));
  if (f.credit_bij) nr.appendChild(el('span', 'label', 'credit bij ' + f.credit_bij));
  if (f.credit_nummer) nr.appendChild(el('span', 'label', 'gecrediteerd: ' + f.credit_nummer));
  boven.appendChild(nr);
  boven.appendChild(el('div', 'f-totaal', f.totalen.totaal_tekst));
  li.appendChild(boven);

  const midden = el('div', 'f-midden');
  midden.appendChild(el('span', 'f-klant', f.klant.naam));
  midden.appendChild(el('span', 'klein', datumTekst(f.datum)));
  // Status zoals bij elk boekhoudpakket: betaald, open (met betaaldatum) of te laat.
  const st = factuurStatus(f);
  if (st) midden.appendChild(el('span', 'label ' + st[1], st[0]));
  if (f.herinnerd_op && st && st[1] === 'fout') {
    const [, hm, hd] = f.herinnerd_op.slice(0, 10).split('-').map(Number);
    midden.appendChild(el('span', 'label', (f.herinneringen > 1 ? f.herinneringen + 'e herinnering ' : 'herinnerd ') + hd + ' ' + MAANDEN[hm - 1].slice(0, 3)));
  }
  if (!f.gemaild) {
    const mailLabel = el('span', 'label', 'niet gemaild');
    if (f.mail_fout) mailLabel.title = f.mail_fout;
    midden.appendChild(mailLabel);
  }
  li.appendChild(midden);

  const onder = el('div', 'knoppen');
  const betaald = el('label', 'vink compact');
  const vink = el('input');
  vink.type = 'checkbox';
  vink.checked = f.betaald;
  vink.addEventListener('change', async () => {
    try {
      await api('PUT', `api/facturen/${f.id}/betaald`, { betaald: vink.checked });
    } catch (e) { vink.checked = !vink.checked; meld(e.message, 'fout'); }
  });
  betaald.appendChild(vink);
  betaald.appendChild(el('span', null, 'Betaald'));
  onder.appendChild(betaald);

  const pdf = el('button', 'knop zacht', 'Pdf');
  pdf.type = 'button';
  pdf.addEventListener('click', () => bekijkFactuur(f));
  onder.appendChild(pdf);
  if (kanDelen()) {
    const d = el('button', 'knop zacht', 'Delen');
    d.type = 'button';
    d.addEventListener('click', () => deel(f));
    onder.appendChild(d);
  }
  if (st && st[1] === 'fout') {
    const h = el('button', 'knop', 'Stuur herinnering');
    h.type = 'button';
    h.addEventListener('click', async () => { if (await stuurHerinnering(f)) toonFacturen(); });
    onder.appendChild(h);
  } else {
    const m = el('button', 'knop zacht', 'Mail opnieuw');
    m.type = 'button';
    m.addEventListener('click', async () => { if (await mailOpnieuw(f)) toonFacturen(); });
    onder.appendChild(m);
  }
  if (!f.credit_bij && !f.credit_nummer) {
    const c = el('button', 'knop zacht f-credit', 'Creditfactuur maken');
    c.type = 'button';
    c.addEventListener('click', () => maakCredit(f));
    onder.appendChild(c);
  }
  li.appendChild(onder);
  return li;
}

async function maakCredit(f) {
  const boek = boekhouderMail();
  const a = await vraag({
    titel: 'Creditfactuur maken voor ' + f.nummer + '?',
    tekst: 'Er komt een nieuwe factuur met een eigen nummer en dezelfde regels, maar met min-bedragen (' +
      f.totalen.totaal_tekst + ' terug). Daarmee streep je factuur ' + f.nummer + ' weg. Dit kan niet ongedaan.',
    ja: 'Creditfactuur maken',
    vink: f.klant_heeft_email ? 'Ook naar de klant mailen (' + f.klant.email + ')' : null,
    vink2: boek ? 'Ook naar de boekhouder mailen (' + boek + ')' : null, vink2Aan: !!staat.status.boekhouder_aan,
  });
  if (!a.ja) return;
  try {
    const uit = await api('POST', `api/facturen/${f.id}/credit`, { ook_naar_klant: a.vink, ...(a.vink2 ? { ook_naar_boekhouder: true } : {}) });
    staat.klaarNa = { f: uit.factuur, mail: uit.mail };
    if (huidige() === 'nieuw') await toon(); else location.hash = '#nieuw';
  } catch (e) { meld(e.message, 'fout'); }
}

// ---------- bank (0.4.58) ----------
// Het bestand gaat ingepakt (gzip, base64) naar het kastje: een xml-afschrift krimpt zo'n tien keer.
async function bestandNaarBody(bestand) {
  const ruw = new Uint8Array(await bestand.arrayBuffer());
  if (window.CompressionStream) {
    const stroom = new Blob([ruw]).stream().pipeThrough(new CompressionStream('gzip'));
    const ingepakt = new Uint8Array(await new Response(stroom).arrayBuffer());
    let bin = '';
    for (let i = 0; i < ingepakt.length; i += 0x8000) bin += String.fromCharCode.apply(null, ingepakt.subarray(i, i + 0x8000));
    return { naam: bestand.name.slice(0, 120), gz: btoa(bin) };
  }
  let tekst;
  try { tekst = new TextDecoder('utf-8', { fatal: true }).decode(ruw); } catch (e) { tekst = new TextDecoder('windows-1252').decode(ruw); }
  return { naam: bestand.name.slice(0, 120), tekst };
}

async function bankInlezen() {
  const invoer = $('b-bestand');
  const bestand = invoer.files && invoer.files[0];
  if (!bestand) return;
  if (bestand.size > 8000000) { meld('Dit bestand is te groot. Kies een kortere periode.', 'fout'); invoer.value = ''; return; }
  $('b-stand').textContent = 'Bezig met inlezen…';
  try {
    const body = await bestandNaarBody(bestand);
    const grens = 1900000;  // portaal en add-on (0.4.56) nemen allebei 2 MB
    if ((body.gz || body.tekst || '').length > grens) throw new Error('Dit bestand is te groot. Kies een kortere periode.');
    const uit = await api('POST', 'api/bank/inlezen', body);
    let zin = uit.aantal + ' transacties gelezen, ' + uit.nieuw + ' nieuw';
    if (uit.al_bekend) zin += ', ' + uit.al_bekend + ' had je al';
    zin += '.';
    if (uit.gekoppeld.length) zin += ' Vanzelf op betaald: ' + uit.gekoppeld.join(', ') + '.';
    if (uit.ingedeeld) zin += ' ' + uit.ingedeeld + ' afschrijvingen vanzelf ingedeeld.';
    meld(zin);
    staat.bankSoort = 'bij';
    toonBankLijst(uit);
  } catch (e) { meld(e.message, 'fout'); toonBankStand(null); }
  invoer.value = '';
}

function toonBankStand(b) {
  const t = b && b.tellingen;
  if (!t || !t.alle) { $('b-stand').textContent = ''; return; }
  let zin = t.alle + ' transacties, t/m ' + datumTekst(t.laatste) + '.';
  if (t.open_bij) zin += ' ' + t.open_bij + (t.open_bij === 1 ? ' bijschrijving hoort' : ' bijschrijvingen horen') + ' nog nergens bij.';
  $('b-stand').textContent = zin;
}

async function toonBank() {
  staat.bankSoort = staat.bankSoort || 'bij';
  toonBankLijst(await api('GET', 'api/bank?soort=' + staat.bankSoort));
}

async function bankActie(methode, pad, body) {
  try { toonBankLijst(await api(methode, pad + '?soort=' + staat.bankSoort, body)); } catch (e) { meld(e.message, 'fout'); }
}

function kostenKeuze(t) {
  const onder = el('div', 'knoppen');
  const kies = el('select', 'b-kies');
  kies.setAttribute('aria-label', 'Soort kosten');
  kies.appendChild(el('option', null, 'Soort kosten kiezen…')).value = '';
  const groepK = el('optgroup'); groepK.label = 'Kosten';
  const groepN = el('optgroup'); groepN.label = 'Geen kosten';
  for (const c of staat.bankSoorten || []) (c.kosten ? groepK : groepN).appendChild(el('option', null, c.naam)).value = c.categorie;
  kies.appendChild(groepK); kies.appendChild(groepN);
  kies.value = t.categorie || '';
  const tarief = el('select', 'b-kies b-tarief');
  tarief.setAttribute('aria-label', 'Btw in dit bedrag');
  for (const [w, n] of [['21', '21% btw'], ['9', '9% btw'], ['0', 'geen btw']]) tarief.appendChild(el('option', null, n)).value = w;
  const soort = (staat.bankSoorten || []).find((c) => c.categorie === t.categorie);
  tarief.hidden = !(soort && soort.kosten);
  if (t.tarief !== null && t.tarief !== undefined) tarief.value = String(t.tarief);
  const bewaar = async (metTarief) => {
    const body = { categorie: kies.value };
    if (metTarief) body.tarief = Number(tarief.value);
    try {
      const uit = await api('PUT', `api/bank/${t.id}/soort?soort=${staat.bankSoort}`, body);
      if (uit.ingedeeld > 1) meld(uit.ingedeeld + ' afschrijvingen ingedeeld (ook de andere van ' + (t.naam || 'deze rekening') + '). Dit onthoud ik.');
      toonBankLijst(uit);
    } catch (e) { meld(e.message, 'fout'); }
  };
  kies.addEventListener('change', () => bewaar(false));
  tarief.addEventListener('change', () => bewaar(true));
  onder.appendChild(kies);
  onder.appendChild(tarief);
  if (!t.categorie) onder.appendChild(el('span', 'label waarschuwing', 'nog indelen'));
  return onder;
}

function toonBankLijst(b) {
  staat.bankSoort = b.soort;
  if (b.categorieen) staat.bankSoorten = b.categorieen;
  for (const k of document.querySelectorAll('.b-soorten button')) {
    if (k.dataset.soort === b.soort) k.setAttribute('aria-pressed', 'true'); else k.removeAttribute('aria-pressed');
  }
  toonBankStand(b);
  const ul = $('b-lijst');
  leeg(ul);
  $('b-leeg').hidden = b.transacties.length > 0;
  for (const t of b.transacties) ul.appendChild(bankItem(t, b.open_facturen));
}

// Banken sturen namen vaak in HOOFDLETTERS: dan netjes maken (BV, VOF e.d. blijven groot).
function netteNaam(n) {
  if (!n || n !== n.toUpperCase() || !/[A-Z]{3}/.test(n)) return n;
  const groot = new Set(['BV', 'B.V.', 'NV', 'N.V.', 'VOF', 'V.O.F.', 'CV', 'ING', 'ABN', 'AMRO', 'KPN', 'NS', 'BTW', 'NL']);
  return n.toLowerCase().replace(/[^\s&\-]+/g, (w) => groot.has(w.toUpperCase()) ? w.toUpperCase() : w.charAt(0).toUpperCase() + w.slice(1));
}

function bankItem(t, open) {
  const li = el('li', 'kaart factuur');
  const boven = el('div', 'f-boven');
  const wie = el('div', 'f-nummer');
  wie.appendChild(el('strong', null, netteNaam(t.naam) || t.tegenrekening || 'Onbekend'));
  boven.appendChild(wie);
  boven.appendChild(el('div', 'f-totaal' + (t.bedrag < 0 ? ' b-af' : ''), t.bedrag_tekst));
  li.appendChild(boven);
  const midden = el('div', 'f-midden');
  midden.appendChild(el('span', 'klein', datumTekst(t.datum)));
  if (t.omschrijving) midden.appendChild(el('span', 'klein b-oms', t.omschrijving));
  li.appendChild(midden);
  if (t.bedrag < 0) { li.appendChild(kostenKeuze(t)); return li; }
  if (t.bedrag === 0) return li;

  const onder = el('div', 'knoppen');
  if (t.factuur) {
    onder.appendChild(el('span', 'label goed', 'betaalt ' + t.factuur.nummer + (t.hoe.startsWith('vanzelf') ? ' (vanzelf)' : '')));
    onder.appendChild(zekerKnop('Loskoppelen', () => bankActie('DELETE', `api/bank/${t.id}/koppel`)));
  } else if (t.genegeerd) {
    onder.appendChild(el('span', 'label', 'genegeerd'));
    const k = el('button', 'knop zacht klein-knop', 'Toch meetellen');
    k.type = 'button';
    k.addEventListener('click', () => bankActie('PUT', `api/bank/${t.id}/negeer`, { genegeerd: false }));
    onder.appendChild(k);
  } else {
    if (t.voorstel) {
      onder.appendChild(el('span', 'label waarschuwing', 'Hoort bij ' + t.voorstel.nummer + '? (' + t.voorstel.reden + ')'));
      const ja = el('button', 'knop klein-knop', 'Ja, koppelen');
      ja.type = 'button';
      ja.addEventListener('click', () => bankActie('PUT', `api/bank/${t.id}/koppel`, { factuur_id: t.voorstel.factuur_id }));
      onder.appendChild(ja);
    }
    if (open.length) {
      const kies = el('select', 'b-kies');
      kies.appendChild(el('option', null, t.voorstel ? 'Andere factuur…' : 'Kies de factuur…')).value = '';
      for (const f of open) kies.appendChild(el('option', null, f.nummer + ' · ' + f.klant + ' · ' + f.totaal_tekst)).value = String(f.id);
      kies.setAttribute('aria-label', 'Factuur bij deze betaling');
      kies.addEventListener('change', () => {
        if (kies.value) bankActie('PUT', `api/bank/${t.id}/koppel`, { factuur_id: Number(kies.value) });
      });
      onder.appendChild(kies);
    }
    const neg = el('button', 'knop zacht klein-knop', 'Negeren');
    neg.type = 'button';
    neg.addEventListener('click', () => bankActie('PUT', `api/bank/${t.id}/negeer`, { genegeerd: true }));
    onder.appendChild(neg);
  }
  li.appendChild(onder);
  return li;
}

// ---------- overzicht (0.4.56) ----------
// "Te doen" bovenaan het overzicht: wat jij nu moet doen, elk met één tik naar de plek waar het kan.
async function toonTeDoen(o) {
  const [facturen, offertes] = await Promise.all([api('GET', 'api/facturen'), api('GET', 'api/offertes').catch(() => [])]);
  const taken = [];
  const taak = (tekst, extra, hash, klik, soort) => taken.push({ tekst, extra, hash, klik, soort });
  if (staat.status && !staat.status.ingesteld) taak('Vul je bedrijfsgegevens in', 'nodig voor je eerste factuur', '#instellingen');
  const laat = facturen.filter(teLaat);
  if (laat.length) {
    const som = laat.reduce((t, f) => t + f.totalen.totaal, 0);
    taak(laat.length === 1 ? '1 factuur te laat' : laat.length + ' facturen te laat', euroTekst(som) + ' staat nog open, stuur een herinnering',
      '#facturen', () => { staat.fFilter = null; staat.fStatus = 'laat'; $('f-zoek').value = ''; }, 'fout');
  }
  if (o.niet_ingedeeld.aantal) {
    taak(o.niet_ingedeeld.aantal + (o.niet_ingedeeld.aantal === 1 ? ' afschrijving indelen' : ' afschrijvingen indelen'),
      o.niet_ingedeeld.bedrag_tekst + ' telt nog niet mee als kosten', '#bank', () => { staat.bankSoort = 'af'; });
  }
  const akkoord = offertes.filter((x) => x.status === 'geaccepteerd' && !x.factuur);
  if (akkoord.length) {
    taak(akkoord.length === 1 ? '1 offerte is geaccepteerd' : akkoord.length + ' offertes zijn geaccepteerd', 'maak er een factuur van', '#offertes');
  }
  if (!facturen.length && staat.status && staat.status.ingesteld) taak('Maak je eerste factuur', '', '#nieuw');
  const rek = await rekeningenOphalen();  // Te betalen (12-12)
  const teBetalen = rek.filter((r) => r.status === 'open');
  if (teBetalen.length) {
    const som = teBetalen.reduce((t, r) => t + (r.bedrag || 0), 0);
    const laatR = teBetalen.filter((r) => r.vervaldatum && r.vervaldatum < vandaagIso()).length;
    taak(teBetalen.length === 1 ? '1 rekening te betalen' : teBetalen.length + ' rekeningen te betalen',
      euroTekst(som) + (laatR ? ', waarvan ' + laatR + ' te laat' : ''), '#betalen', () => { staat.rFilter = 'open'; }, laatR ? 'fout' : '');
  }
  const ul = $('o-tedoen-lijst');
  leeg(ul);
  $('o-tedoen').hidden = false;
  if (!taken.length) {
    ul.appendChild(el('li', 'o-tedoen-klaar', 'Niets te doen. Alles is bij.'));
    return;
  }
  for (const t of taken) {
    const li = el('li');
    const a = el('a', 'o-taak' + (t.soort ? ' ' + t.soort : ''));
    a.href = t.hash;
    if (t.klik) a.addEventListener('click', t.klik);
    a.appendChild(el('strong', null, t.tekst));
    if (t.extra) a.appendChild(el('span', 'klein', t.extra));
    li.appendChild(a);
    ul.appendChild(li);
  }
}

async function toonOverzicht() {
  const jaar = staat.overzichtJaar;
  const o = await api('GET', 'api/overzicht' + (jaar ? '?jaar=' + jaar : ''));
  staat.overzichtJaar = o.jaar;
  zetKwartaalKeuze();
  const kies = $('o-jaar');
  leeg(kies);
  for (const j of o.jaren.length ? o.jaren : [o.jaar]) kies.appendChild(el('option', null, j)).value = String(j);
  kies.value = String(o.jaar);
  await toonTeDoen(o);
  const t = o.totaal;
  const tegels = $('o-tegels');
  leeg(tegels);
  // Tegels met een doel zijn een link (Nog niet betaald -> onbetaalde facturen van dat jaar).
  const tegel = (naam, waarde, extra, soort, naar) => {
    const d = el(naar ? 'a' : 'div', 'kaart o-tegel' + (soort ? ' ' + soort : '') + (naar ? ' o-link' : ''));
    if (naar) { d.href = naar.hash; d.addEventListener('click', naar.klik); }
    d.appendChild(el('span', 'klein', naam));
    d.appendChild(el('strong', null, waarde));
    if (extra) d.appendChild(el('span', 'klein', extra));
    tegels.appendChild(d);
  };
  const jaarFilter = (open) => ({ hash: '#facturen', klik: () => { staat.fFilter = { jaar: String(o.jaar), open }; } });
  tegel('Omzet ' + o.jaar, t.omzet_tekst, 'zonder btw', '', jaarFilter(false));
  tegel('Kosten', t.kosten_tekst, o.kor ? 'met btw (KOR)' : 'zonder btw', '', { hash: '#bank', klik: () => { staat.bankSoort = 'af'; } });
  tegel(t.winst >= 0 ? 'Winst' : 'Verlies', t.winst_tekst, 'omzet min kosten', t.winst >= 0 ? 'goed' : 'min');
  tegel('Btw te betalen', t.btw_saldo_tekst, t.btw_af_tekst + ' min ' + t.btw_voor_tekst + ' terug');
  if (o.prive) {
    const naarBank = { hash: '#bank', klik: () => { staat.bankSoort = 'af'; } };
    tegel('Privé / loon', o.prive.bedrag_tekst, o.prive.bedrag ? 'naar jezelf, geen kosten' : 'deel bij Bank in als Privé / loon', '', naarBank);
    tegel('Blijft in de zaak', o.prive.in_zaak_tekst, 'winst min privé', o.prive.in_zaak >= 0 ? '' : 'let-op');
  }
  if (o.open.aantal) {
    tegel('Nog niet betaald', o.open.bedrag_tekst, o.open.aantal + (o.open.aantal === 1 ? ' factuur' : ' facturen')
      + (o.open.te_laat ? ', ' + o.open.te_laat + ' te laat' : ''), o.open.te_laat ? 'let-op' : '', jaarFilter(true));
  }

  const tab = $('o-kwartalen');
  leeg(tab);
  const kop = el('tr', 'o-kop-rij');
  for (const h of ['', 'Omzet', 'Kosten', 'Winst', 'Btw']) kop.appendChild(el('th', null, h));
  tab.appendChild(kop);
  for (const q of o.kwartalen.concat([Object.assign({}, t, { kwartaal: 'jaar' })])) {
    const tr = el('tr', q.kwartaal === 'jaar' ? 'o-som' : '');
    tr.appendChild(el('th', null, q.kwartaal === 'jaar' ? 'Jaar' : 'K' + q.kwartaal));
    for (const k of ['omzet_tekst', 'kosten_tekst', 'winst_tekst', 'btw_saldo_tekst']) tr.appendChild(el('td', null, q[k]));
    tab.appendChild(tr);
  }
  const soorten = $('o-soorten');
  leeg(soorten);
  $('o-geen-kosten').hidden = o.per_categorie.length > 0;
  const grootste = Math.max(1, ...o.per_categorie.map((c) => c.bedrag));
  for (const c of o.per_categorie) {
    const tr = el('tr');
    tr.appendChild(el('th', null, c.naam));
    const balk = el('td', 'o-balk-cel');
    const b = el('span', 'o-balk');
    b.style.width = Math.max(1, Math.round(c.bedrag / grootste * 100)) + '%';
    balk.appendChild(b);
    tr.appendChild(balk);
    tr.appendChild(el('td', null, c.bedrag_tekst));
    soorten.appendChild(tr);
  }
  const mt = $('o-maanden');
  leeg(mt);
  const mk = el('tr', 'o-kop-rij');
  for (const h of ['', 'Omzet', 'Kosten', 'Winst', 'Btw']) mk.appendChild(el('th', null, h));
  mt.appendChild(mk);
  for (const m of o.maanden) {
    const tr = el('tr');
    tr.appendChild(el('th', null, m.naam.charAt(0).toUpperCase() + m.naam.slice(1)));
    for (const k of ['omzet_tekst', 'kosten_tekst', 'winst_tekst', 'btw_saldo_tekst']) tr.appendChild(el('td', null, m[k]));
    mt.appendChild(tr);
  }
  tekenMaanden($('o-grafiek'), o.maanden);
}

// Staafgrafiek omzet en kosten per maand (één as, zonder btw). Zelf getekend in SVG, niets van derden.
function tekenMaanden(doos, maanden) {
  leeg(doos);
  const NS = 'http://www.w3.org/2000/svg';
  // zo breed als het vak (tussen 320 en 720), zodat de letters op een telefoon niet piepklein worden
  const W = Math.round(Math.max(320, Math.min(720, doos.clientWidth || 720))), H = W < 500 ? 200 : 240, L = 52, R = 4, T = 10, B = 26;
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'Omzet en kosten per maand. De tabel per maand staat eronder.');
  const maak = (naam, attr, ouder) => {
    const n = document.createElementNS(NS, naam);
    for (const [k, v] of Object.entries(attr)) n.setAttribute(k, v);
    (ouder || svg).appendChild(n);
    return n;
  };
  const hoogste = Math.max(1, ...maanden.map((m) => Math.max(m.omzet, m.kosten)));
  // nette stap voor de lijnen: 1, 2 of 5 x 10^n euro
  const ruw = hoogste / 100 / 4;
  const macht = Math.pow(10, Math.floor(Math.log10(Math.max(ruw, 1))));
  const stap = [1, 2, 5, 10].map((f) => f * macht).find((s) => s >= ruw) * 100;
  const top = Math.ceil(hoogste / stap) * stap;
  const y = (c) => T + (H - T - B) * (1 - c / top);
  for (let v = 0; v <= top; v += stap) {
    maak('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: v === 0 ? 'o-as' : 'o-lijn' });
    const t = maak('text', { x: L - 8, y: y(v) + 4, 'text-anchor': 'end', class: 'o-as-tekst' });
    t.textContent = '€ ' + Math.round(v / 100).toLocaleString('nl-NL');
  }
  const kol = (W - L - R) / 12;
  const bw = Math.min(18, (kol - 6) / 2);
  const staaf = (x, c, soort) => {
    if (c <= 0) return;
    const h = Math.max(2, y(0) - y(c)), r = Math.min(4, h, bw / 2), yt = y(0) - h;
    maak('path', { class: 'o-staaf ' + soort,
      d: `M${x},${y(0)}V${yt + r}Q${x},${yt} ${x + r},${yt}H${x + bw - r}Q${x + bw},${yt} ${x + bw},${yt + r}V${y(0)}Z` });
  };
  const tip = el('div', 'o-tip');
  tip.hidden = true;
  maanden.forEach((m, i) => {
    const mid = L + kol * i + kol / 2;
    staaf(mid - bw - 1, m.omzet, 'omzet');
    staaf(mid + 1, m.kosten, 'kosten');
    const t = maak('text', { x: mid, y: H - 8, 'text-anchor': 'middle', class: 'o-as-tekst' });
    t.textContent = W < 500 ? m.naam.charAt(0).toUpperCase() : m.naam.slice(0, 3);
    const vak = maak('rect', { x: L + kol * i, y: T, width: kol, height: H - T - B, class: 'o-vak' });
    const toon = () => {
      leeg(tip);
      tip.appendChild(el('strong', null, m.naam.charAt(0).toUpperCase() + m.naam.slice(1)));
      for (const [naam, k, soort] of [['Omzet', 'omzet_tekst', 'omzet'], ['Kosten', 'kosten_tekst', 'kosten'], ['Winst', 'winst_tekst', '']]) {
        const r = el('span', 'o-tip-rij');
        const n = el('span');
        if (soort) n.appendChild(el('i', 'o-kleur ' + soort));
        n.appendChild(document.createTextNode(naam));
        r.appendChild(n);
        r.appendChild(el('b', null, m[k]));
        tip.appendChild(r);
      }
      tip.hidden = false;
      // naast de maand, niet eroverheen: links van het midden rechts ervan, anders links ervan
      const schaal = doos.clientWidth / W, rechts = i < 6;
      const x = (rechts ? L + kol * (i + 1) + 6 : L + kol * i - 6) * schaal;
      tip.style.left = Math.max(0, rechts ? x : x - tip.offsetWidth) + 'px';
      svg.querySelectorAll('.o-vak').forEach((v) => v.classList.toggle('aan', v === vak));
    };
    vak.addEventListener('mouseenter', toon);
    vak.addEventListener('click', toon);
  });
  svg.addEventListener('mouseleave', () => { tip.hidden = true; svg.querySelectorAll('.o-vak').forEach((v) => v.classList.remove('aan')); });
  doos.appendChild(svg);
  doos.appendChild(tip);
}

// Kwartaal naar de boekhouder (14-12): alleen als je zelf tikt, met een vraag ervoor
function zetKwartaalKeuze() {
  if (staat.kwJaar === staat.overzichtJaar) return;  // je eigen keuze blijft staan (ook bij stil verversen)
  staat.kwJaar = staat.overzichtJaar;
  const nu = new Date();
  let kw = 4;  // een vorig jaar: het laatste kwartaal
  if (staat.overzichtJaar >= nu.getFullYear()) {
    kw = Math.floor(nu.getMonth() / 3) + 1;
    if (nu.getMonth() % 3 === 0 && kw > 1) kw -= 1;  // eerste maand van een kwartaal: het vorige is net klaar
  }
  $('o-kw').value = String(kw);
}

async function naarBoekhouder() {
  try {
    const inst = await api('GET', 'api/instellingen');
    if (!inst.boekhouder_email) {
      meld('Vul eerst je boekhouder in bij Instellingen.', 'fout');
      location.hash = '#instellingen';
      setTimeout(() => { const v = $('i-boekhouder_email'); if (v) { v.scrollIntoView({ block: 'center' }); v.focus(); } }, 400);
      return;
    }
    const jaar = staat.overzichtJaar;
    const kw = Number($('o-kw').value);
    const wie = inst.boekhouder_naam || inst.boekhouder_email;
    const a = await vraag({ titel: `K${kw} ${jaar} naar ${wie} sturen?`,
      tekst: `Het overzicht (csv) en de pdf van elke factuur van dit kwartaal gaan naar ${inst.boekhouder_email}. Jij krijgt een kopie.`,
      ja: 'Versturen' });
    if (!a.ja) return;
    $('o-boekhouder').disabled = true;
    meld('Bezig met versturen…');
    const r = await api('POST', 'api/overzicht/boekhouder', { jaar, kwartaal: kw });
    meld(r.melding);
  } catch (e) { meld(e.message, 'fout'); } finally { $('o-boekhouder').disabled = false; }
}

async function overzichtExport() {
  try {
    const uit = await api('GET', 'api/overzicht/export?jaar=' + staat.overzichtJaar);
    const url = URL.createObjectURL(new Blob([uit.tekst], { type: 'text/csv;charset=utf-8' }));
    const a = el('a');
    a.href = url;
    a.download = uit.naam;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (e) { meld(e.message, 'fout'); }
}

// ---------- klanten ----------
async function toonKlanten() {
  await laadKlanten();
  $('kl-overzicht').hidden = false;
  $('kl-bewerk').hidden = true;
  $('kl-projecten').hidden = true;
  const toonVerborgen = $('kl-toon-verborgen').checked;
  const ul = $('kl-lijst');
  leeg(ul);
  const zichtbaar = staat.klanten.filter((k) => toonVerborgen || !k.verborgen);
  $('kl-leeg').hidden = zichtbaar.length > 0;
  const part = zichtbaar.filter((k) => k.particulier);
  const lijst = zichtbaar.filter((k) => !k.particulier);
  if (part.length) {
    // particulieren in een eigen mapje (0.4.54), dicht tot je erop tikt
    const li = el('li', 'kl-map');
    const map = el('details');
    if (staat.klMapOpen) map.open = true;
    map.addEventListener('toggle', () => { staat.klMapOpen = map.open; });
    map.appendChild(el('summary', 'kaart klantknop', 'Particulieren (' + part.length + ')'));
    const binnen = el('ul', 'lijst');
    for (const k of part) binnen.appendChild(klantRij(k));
    map.appendChild(binnen);
    li.appendChild(map);
    ul.appendChild(li);
  }
  for (const k of lijst) ul.appendChild(klantRij(k));
}

function klantRij(k) {
  {
    const li = el('li', 'kaart klant');
    const knop = el('button', 'klantknop');
    knop.type = 'button';
    knop.appendChild(el('strong', null, k.naam));
    const adres = [k.adres, (k.postcode + ' ' + k.plaats).trim()].filter(Boolean).join(', ');
    if (adres) knop.appendChild(el('span', 'klein', adres));
    if (k.email) knop.appendChild(el('span', 'klein', k.email));
    if (k.verborgen) knop.appendChild(el('span', 'label', 'verborgen'));
    knop.addEventListener('click', () => bewerkKlant(k));
    li.appendChild(knop);
    return li;
  }
}

function bewerkKlant(k) {
  staat.klantBewerk = k ? k.id : 'nieuw';
  $('kl-titel').textContent = k ? 'Klant wijzigen' : 'Nieuwe klant';
  for (const v of ['naam', 'adres', 'postcode', 'plaats', 'email', 'btw_id']) $('kl-' + v).value = k ? (k[v] || '') : '';
  $('kl-verborgen').checked = !!(k && k.verborgen);
  $('kl-particulier').checked = !!(k && k.particulier);
  $('kl-weg').hidden = !k || k.facturen > 0;
  $('kl-overzicht').hidden = true;
  $('kl-bewerk').hidden = false;
  window.scrollTo(0, 0);
  $('kl-projecten').hidden = !k;
  if (k) laadProjectenVanKlant().catch((e) => meld(e.message, 'fout'));
  if (k && k.facturen > 0) {
    meld('Let op: oude facturen veranderen niet mee. Alleen nieuwe facturen krijgen de nieuwe gegevens.');
  }
}

async function bewaarKlant() {
  const data = { verborgen: $('kl-verborgen').checked, particulier: $('kl-particulier').checked };
  for (const v of ['naam', 'adres', 'postcode', 'plaats', 'email', 'btw_id']) data[v] = $('kl-' + v).value;
  try {
    if (staat.klantBewerk === 'nieuw') await api('POST', 'api/klanten', data);
    else await api('PUT', 'api/klanten/' + staat.klantBewerk, data);
    meld('Klant bewaard.');
    await toonKlanten();
  } catch (e) { meld(e.message, 'fout'); }
}

async function verwijderKlant() {
  const a = await vraag({ titel: 'Klant verwijderen?', tekst: 'Deze klant heeft nog geen facturen en gaat helemaal weg.', ja: 'Verwijderen' });
  if (!a.ja) return;
  try {
    await api('DELETE', 'api/klanten/' + staat.klantBewerk);
    meld('Klant verwijderd.');
    await toonKlanten();
  } catch (e) { meld(e.message, 'fout'); }
}

// ---------- instellingen ----------
const INST_VELDEN = ['bedrijfsnaam', 'adres', 'postcode', 'plaats', 'email', 'telefoon', 'kvk', 'btw_id',
  'iban', 'tnv', 'betaaltermijn', 'standaard_tarief', 'kor_zin', 'mail_eigen_adres', 'mail_afzender',
  'mail_gebruiker', 'mail_server', 'mail_poort', 'boekhouder_naam', 'boekhouder_email'];

function ibanKlopt(iban) {
  const s = iban.replace(/\s+/g, '').toUpperCase();
  if (!/^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$/.test(s)) return false;
  const omgezet = (s.slice(4) + s.slice(0, 4)).split('').map((c) => {
    const n = c.charCodeAt(0);
    return n >= 65 ? String(n - 55) : c;
  }).join('');
  let rest = 0;
  for (let i = 0; i < omgezet.length; i += 7) rest = Number(String(rest) + omgezet.slice(i, i + 7)) % 97;
  return rest === 1;
}

function regelingGekozen() {
  const kor = $('i-kor').checked;
  $('i-tarief-veld').hidden = kor || $('i-verlegd').checked;
  $('i-kor-veld').hidden = !kor;
  $('i-verlegd-uitleg').hidden = !$('i-verlegd').checked;
  $('i-incl-uitleg').hidden = !$('i-btw-incl').checked;
}

// ----- uiterlijk van de factuur (0.4.27): stijl en logo
function toonStijlen(inst) {
  const doos = $('i-stijlen');
  leeg(doos);
  for (const st of inst.stijlen || []) {
    const b = el('button', 'stijl-keus');
    b.type = 'button';
    b.setAttribute('role', 'radio');
    b.setAttribute('aria-checked', st.id === staat.stijl ? 'true' : 'false');
    b.dataset.stijl = st.id;
    const staal = el('span', 'stijl-staal');
    const h = el('span', 'stijl-hoofd');
    const a = el('span', 'stijl-accent');
    h.style.background = st.hoofd;
    a.style.background = st.accent;
    staal.appendChild(h);
    staal.appendChild(a);
    b.appendChild(staal);
    b.appendChild(el('span', null, st.naam));
    b.addEventListener('click', () => {
      staat.stijl = st.id;
      for (const x of doos.children) x.setAttribute('aria-checked', x === b ? 'true' : 'false');
    });
    doos.appendChild(b);
  }
}

async function toonLogo() {
  const img = $('i-logo-beeld');
  let data = null;
  try { data = (await api('GET', 'api/logo')).logo; } catch (e) { /* geen logo te zien */ }
  img.hidden = !data;
  $('i-logo-leeg').hidden = !!data;
  $('i-logo-weg').hidden = !data;
  if (data) img.src = 'data:image/jpeg;base64,' + data;
  else img.removeAttribute('src');
}

// Het plaatje wordt hier verkleind en als jpeg op wit gezet (een factuur is wit), zodat het in één bericht past.
function logoNaarJpeg(bestand) {
  return new Promise((klaar, mis) => {
    if (bestand.size > 15 * 1024 * 1024) { mis(new Error('Dit plaatje is te groot.')); return; }
    const beeld = new Image();
    beeld.onload = () => {
      let schaal = Math.min(1, 900 / beeld.naturalWidth, 300 / beeld.naturalHeight);
      for (let poging = 0; poging < 6; poging++) {
        const c = document.createElement('canvas');
        c.width = Math.max(1, Math.round(beeld.naturalWidth * schaal));
        c.height = Math.max(1, Math.round(beeld.naturalHeight * schaal));
        const ctx = c.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, c.width, c.height);
        ctx.drawImage(beeld, 0, 0, c.width, c.height);
        const tekst = c.toDataURL('image/jpeg', poging < 3 ? 0.9 - poging * 0.1 : 0.7).split(',')[1];
        if (tekst.length * 3 / 4 <= 66000) { klaar(tekst); return; }
        if (poging >= 2) schaal *= 0.8;
      }
      mis(new Error('Dit logo is te groot. Kies een kleiner plaatje.'));
    };
    beeld.onerror = () => mis(new Error('Dit plaatje kon niet gelezen worden. Kies een jpg of png.'));
    // als data-adres: de beveiliging van het scherm staat alleen 'self' en data: toe voor plaatjes
    const lezer = new FileReader();
    lezer.onload = () => { beeld.src = lezer.result; };
    lezer.onerror = () => mis(new Error('Dit plaatje kon niet gelezen worden.'));
    lezer.readAsDataURL(bestand);
  });
}

async function logoGekozen() {
  const bestand = $('i-logo-bestand').files[0];
  $('i-logo-bestand').value = '';
  if (!bestand) return;
  try {
    const data = await logoNaarJpeg(bestand);
    await api('PUT', 'api/logo', { data });
    meld('Logo bewaard. Het staat op elke nieuwe factuur.');
    await toonLogo();
  } catch (e) { meld(e.message, 'fout'); }
}

async function logoWeg() {
  const a = await vraag({ titel: 'Logo weghalen?', ja: 'Weghalen',
    tekst: 'Nieuwe facturen krijgen dan geen logo meer. Oude facturen houden hun logo.' });
  if (!a.ja) return;
  try {
    await api('DELETE', 'api/logo');
    meld('Logo weggehaald. Oude facturen houden hun logo.');
    await toonLogo();
  } catch (e) { meld(e.message, 'fout'); }
}

async function toonInstellingen() {
  const inst = await api('GET', 'api/instellingen');
  staat.inst = inst;
  $('i-welkom').hidden = inst.ingesteld;
  for (const v of INST_VELDEN) $('i-' + v).value = inst[v] === null || inst[v] === undefined ? '' : String(inst[v]);
  $('i-btw').checked = inst.btw_regeling === 'btw';
  $('i-btw-incl').checked = inst.btw_regeling === 'btw_incl';
  $('i-kor').checked = inst.btw_regeling === 'kor';
  $('i-verlegd').checked = inst.btw_regeling === 'verlegd';
  regelingGekozen();
  staat.stijl = inst.stijl;
  toonStijlen(inst);
  toonLogo();
  $('i-iban-let-op').hidden = !inst.iban || ibanKlopt(inst.iban);
  // Het wachtwoord zelf staat nooit in deze app: alleen uitleg waar het hoort.
  toonAdministraties();
  if (staat.adm) {  // extra administratie (0.4.58): het wachtwoord staat ook in de add-on, in een eigen regel
    $('i-wachtwoord').textContent = inst.wachtwoord_aanwezig
      ? 'Het mailwachtwoord van deze administratie is ingevuld in de add-on. Het staat niet in deze app.'
      : 'Het mailwachtwoord van deze administratie staat niet in deze app. Een beheerder vult het in bij Instellingen → Add-ons → ' +
        'Smarthome-koppeling → Configuratie (facturen_extra_wachtwoorden: administratie ' + staat.adm +
        ') en start de add-on daarna opnieuw.' + (inst.mail_gebruiker ? ' Het ontbreekt nu nog, dus mailen lukt nog niet.' : '');
    await toonNummer();
    return;
  }
  $('i-wachtwoord').textContent = inst.wachtwoord_aanwezig
    ? 'Het wachtwoord van de mail is ingevuld in de add-on. Het staat niet in deze app.'
    : 'Het wachtwoord van de mail staat niet in deze app. Een beheerder vult het in bij Instellingen → Add-ons → ' +
      'Smarthome-koppeling → Configuratie (facturen_mail_wachtwoord) en start de add-on daarna opnieuw.' +
      (inst.mail_gebruiker ? ' Het ontbreekt nu nog, dus mailen lukt nog niet.' : '');
  // Administratie 12-12: met een gekoppelde Outlook zijn mailserver en wachtwoord niet nodig.
  const viaOutlook = inst.mail_via === 'outlook';
  $('i-outlook').hidden = !viaOutlook;
  $('i-outlook').textContent = viaOutlook ? 'Je mail gaat via Outlook (' + (inst.outlook_adres || '') +
    '). Laat Mijn eigen adres leeg om dat adres te gebruiken. Ontkoppelen kan bij Account.' : '';
  document.querySelectorAll('#i-mail_afzender, #i-mail_gebruiker, #i-mail_server, #i-mail_poort')
    .forEach((el) => { el.closest('label').hidden = viaOutlook; });
  $('i-wachtwoord').hidden = viaOutlook;
  await toonNummer();
}

async function toonNummer() {
  const n = await api('GET', 'api/startnummer');
  const nummer = n.jaar + '-' + String(n.volgnr).padStart(4, '0');
  $('i-nummer-tekst').textContent = 'De volgende factuur krijgt nummer ' + nummer + '.';
  $('i-nummer-aanpassen').hidden = !n.aan_te_passen;
  $('i-volgnr').value = String(n.volgnr);
  staat.nummerJaar = n.jaar;
}

async function bewaarNummer() {
  try {
    await api('PUT', 'api/startnummer', { jaar: staat.nummerJaar, volgnr: Number($('i-volgnr').value) });
    meld('Nummer bewaard.');
    await toonNummer();
  } catch (e) { meld(e.message, 'fout'); }
}

async function bewaarInstellingen() {
  const data = {};
  for (const v of INST_VELDEN) data[v] = $('i-' + v).value;
  data.betaaltermijn = Number(data.betaaltermijn || 0);
  data.standaard_tarief = Number(data.standaard_tarief);
  data.mail_poort = Number(data.mail_poort || 587);
  data.btw_regeling = $('i-kor').checked ? 'kor' : ($('i-verlegd').checked ? 'verlegd' : ($('i-btw-incl').checked ? 'btw_incl' : 'btw'));
  data.stijl = staat.stijl || 'blauw';
  try {
    const vorig = staat.inst || {};
    const was = vorig.ingesteld;
    const inst = await api('PUT', 'api/instellingen', data);
    staat.inst = inst;
    staat.status = await api('GET', 'api/status');  // mail klaar en de boekhouder kunnen net veranderd zijn
    $('i-iban-let-op').hidden = !inst.iban || ibanKlopt(inst.iban);
    if (vorig.btw_regeling !== inst.btw_regeling || vorig.standaard_tarief !== inst.standaard_tarief) {
      leeg($('n-regels'));  // andere btw-instelling: begin de nieuwe factuur opnieuw
    }
    if (!was && inst.ingesteld) {
      meld('Bewaard. Je kunt nu een factuur maken.');
      location.hash = '#nieuw';
    } else {
      meld(inst.ingesteld ? 'Instellingen bewaard.' : 'Bewaard. Vul ook bedrijfsnaam, adres, plaats en IBAN in.');
      await toonInstellingen();
    }
  } catch (e) { meld(e.message, 'fout'); }
}

async function testmail() {
  try {
    const uit = await api('POST', 'api/mail/test');
    meld(uit.melding, uit.gelukt ? '' : 'fout');
  } catch (e) { meld(e.message, 'fout'); }
}

// ---------- administraties (0.4.58) ----------
async function laadAdministraties() {
  let l;
  try { l = await api('GET', 'api/administraties'); } catch (e) { l = null; }  // oud kastje of andere app: geen
  if (!l || !Array.isArray(l.administraties)) { staat.adms = null; staat.admBeheer = false; zetAdm(''); return; }
  staat.adms = l.administraties;
  staat.admBeheer = !!l.beheer;
  const ids = staat.adms.map((a) => a.id);
  if (!ids.includes(staat.adm)) zetAdm(ids.length ? ids[0] : '');
  const kies = $('adm-kies');
  leeg(kies);
  for (const a of staat.adms) {
    const o = el('option', null, a.naam);
    o.value = a.id;
    kies.appendChild(o);
  }
  kies.value = staat.adm;
  $('adm-balk').hidden = staat.adms.length < 2;
}

function zetAdm(id) {
  staat.adm = id || '';
  try { if (staat.adm) localStorage.setItem(ADM_SLEUTEL, staat.adm); else localStorage.removeItem(ADM_SLEUTEL); } catch (e) { /* privé-venster */ }
}

function toonAdministraties() {
  $('i-adm').hidden = !(staat.adms && staat.admBeheer);
  if ($('i-adm').hidden) return;
  const lijst = $('i-adm-lijst');
  leeg(lijst);
  for (const a of staat.adms) {
    const li = el('li');
    li.appendChild(el('span', 'adm-naam', a.naam + (a.id ? ' (' + a.id + ')' : ' (hoofd)')));
    if (a.id) {
      const veld = el('label', 'veld');
      veld.appendChild(el('span', null, 'Mijn Slimme-accounts die erbij mogen op de website (e-mail, gescheiden door komma\'s)'));
      const inv = el('input');
      inv.type = 'text';
      inv.autocomplete = 'off';
      inv.autocapitalize = 'none';
      inv.value = (a.emails || []).join(', ');
      veld.appendChild(inv);
      li.appendChild(veld);
      const knop = el('button', 'knop zacht', 'Bewaren');
      knop.type = 'button';
      knop.addEventListener('click', async () => {
        const emails = inv.value.split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean);
        try {
          await api('PUT', `api/administraties/${encodeURIComponent(a.id)}`, { emails });
          meld('Bewaard.');
          await laadAdministraties();
          toonAdministraties();
        } catch (e) { meld(e.message, 'fout'); }
      });
      li.appendChild(knop);
    }
    lijst.appendChild(li);
  }
}

async function nieuweAdministratie() {
  const naam = $('i-adm-naam').value.trim();
  if (!naam) { meld('Geef de administratie een naam.', 'fout'); return; }
  try {
    const r = await api('POST', 'api/administraties', { naam });
    $('i-adm-naam').value = '';
    zetAdm(r.id);
    meld('Administratie ' + naam + ' gemaakt. Vul nu de gegevens van dat bedrijf in.');
    await laadAdministraties();
    await toonInstellingen();
  } catch (e) { meld(e.message, 'fout'); }
}

// ---------- start ----------
function koppel() {
  window.addEventListener('hashchange', toon);
  altijdLive();
  // Via het menu naar Facturen = altijd de hele lijst (het filter komt alleen uit een tegel van het overzicht).
  const alleFacturen = () => { staat.fFilter = null; staat.fStatus = ''; $('f-zoek').value = ''; if (huidige() === 'facturen') toonFacturen(); };
  for (const a of document.querySelectorAll('.onderdelen a[data-naar="facturen"], .onderbalk a[data-naar="facturen"]')) a.addEventListener('click', alleFacturen);
  for (const k of document.querySelectorAll('#f-chips button')) {
    k.addEventListener('click', () => { staat.fStatus = k.dataset.status; tekenFacturen(); });
  }
  $('f-zoek').addEventListener('input', tekenFacturen);
  $('ob-nieuw').addEventListener('click', () => openBlad('nieuw'));
  $('ob-meer').addEventListener('click', () => openBlad('meer'));
  $('blad-sluit').addEventListener('click', () => $('blad').close());
  $('blad').addEventListener('click', (e) => { if (e.target === $('blad')) $('blad').close(); });
  $('f-filter-uit').addEventListener('click', alleFacturen);
  $('d-min').addEventListener('click', () => telAantal(-1));
  $('d-plus').addEventListener('click', () => telAantal(1));
  $('d-aantal').addEventListener('input', dagBedrag);
  $('d-vrij-prijs').addEventListener('input', dagBedrag);
  $('d-vrij-naam').addEventListener('input', dagBedrag);
  $('d-vrij-eenheid').addEventListener('change', dagBedrag);
  $('d-datum').addEventListener('change', () => { staat.datumZelf = true; });
  $('d-meer-dagen').addEventListener('click', () => zetMeerDagen($('d-tot-veld').hidden));
  $('d-bewaar').addEventListener('click', dagBewaren);
  $('d-apart').checked = herinner(APART) === '1';
  $('pr-eigen').addEventListener('change', () => { $('pr-prijzen').hidden = !$('pr-eigen').checked; });
  $('d-klant').addEventListener('change', dagKlantGekozen);
  $('d-project').addEventListener('change', () => projectGekozen(true));
  $('pr-bewaar').addEventListener('click', bewaarProject);
  $('pr-annuleer').addEventListener('click', toonProjectenLijst);
  $('pr-nieuw').addEventListener('click', () => bewerkProject(null));
  $('pr-weg').addEventListener('click', verwijderProject);
  $('ws-nieuw').addEventListener('click', () => bewerkSoort(null));
  $('ws-bewaar').addEventListener('click', bewaarSoort);
  $('ws-annuleer').addEventListener('click', toonSoortenLijst);
  $('ws-weg').addEventListener('click', verwijderSoort);
  $('n-los-dagboek').addEventListener('click', losVanDagboek);
  $('n-klant').addEventListener('change', klantGekozen);
  $('nk-bewaar').addEventListener('click', bewaarNieuweKlant);
  $('nk-annuleer').addEventListener('click', () => { $('n-klant').value = ''; klantGekozen(); });
  $('n-regel-erbij').addEventListener('click', () => {
    const r = regelErbij();
    r.querySelector('.r-omschrijving').focus();
    herbereken();
  });
  $('n-korting').addEventListener('click', kortingVak);
  $('d-korting-invoer').addEventListener('input', dagBedrag);
  $('d-korting-pct').addEventListener('click', () => zetKortingSoort(false));
  $('d-korting-euro').addEventListener('click', () => zetKortingSoort(true));
  $('d-korting-weg').addEventListener('click', () => { staat.dagKorting = false; $('d-korting-invoer').value = ''; toonTegels(); dagBedrag(); });
  $('n-korting-ok').addEventListener('click', () => kortingErbij(false));
  $('n-korting-pct').addEventListener('click', () => kortingErbij(true));
  $('n-meerwerk-samen').addEventListener('change', meerwerkSamenWissel);
  $('n-korting-invoer').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); kortingErbij(); } });
  $('n-regels').addEventListener('input', herbereken);
  $('n-regels').addEventListener('change', herbereken);
  $('n-verder').addEventListener('click', naarControle);
  $('c-terug').addEventListener('click', () => stapNieuw('invullen'));
  $('c-maak').addEventListener('click', maakFactuur);
  $('k-nog-een').addEventListener('click', () => startNieuw());
  // 13-12-2026: "Nieuwe factuur" aantikken terwijl je al op Nieuwe factuur staat (bv. na Factuur gemaakt) deed niks
  // (zelfde #nieuw, dus geen hashchange); nu begint hij dan een nieuwe.
  for (const a of document.querySelectorAll('.onderdelen a[data-naar="nieuw"], .onderbalk a[data-naar="nieuw"]')) {
    a.addEventListener('click', nogEenAlsKlaar);
  }
  $('k-deel').addEventListener('click', () => staat.laatste && deel(staat.laatste));
  $('k-pdf').addEventListener('click', () => {
    if (staat.laatste) return bekijkFactuur(staat.laatste);
    const o = staat.laatsteOfferte;
    if (o) bekijk({ titel: 'Offerte ' + o.nummer, beeld: `api/offertes/${o.id}/beeld`, pdf: `${pdfVoor()}offerte/${o.id}`, naam: o.nummer + '.pdf' });
  });
  $('c-concept').addEventListener('click', bekijkConcept);
  $('kijker-sluit').addEventListener('click', sluitKijker);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('kijker').hidden) sluitKijker(); });
  $('k-mail-opnieuw').addEventListener('click', async () => {
    if (!staat.laatste) return;
    const uit = await mailOpnieuw(staat.laatste);
    if (uit) toonKlaar(uit.factuur, uit.mail);
  });
  $('b-bestand').addEventListener('change', bankInlezen);
  $('o-jaar').addEventListener('change', async () => {
    staat.overzichtJaar = Number($('o-jaar').value);
    try { await toonOverzicht(); } catch (e) { meld(e.message, 'fout'); }
  });
  $('o-export').addEventListener('click', overzichtExport);
  $('o-boekhouder').addEventListener('click', naarBoekhouder);
  $('n-boekmail').addEventListener('change', async () => {
    const aan = $('n-boekmail').checked;
    staat.status.boekhouder_aan = aan;
    try { await api('PUT', 'api/boekhouder/vinkje', { aan }); } catch (e) { meld('Je keuze geldt nu wel, maar is niet onthouden: ' + e.message, 'fout'); }
  });
  $('n-klantmail').addEventListener('change', () => { if (!$('n-klantmail').disabled) onthoud(KLANTMAIL, $('n-klantmail').checked ? '1' : ''); });
  for (const k of document.querySelectorAll('.b-soorten button')) {
    k.addEventListener('click', async () => {
      staat.bankSoort = k.dataset.soort;
      try { await toonBank(); } catch (e) { meld(e.message, 'fout'); }
    });
  }
  $('kl-nieuw').addEventListener('click', () => bewerkKlant(null));
  $('kl-toon-verborgen').addEventListener('change', toonKlanten);
  $('kl-bewaar').addEventListener('click', bewaarKlant);
  $('kl-annuleer').addEventListener('click', toonKlanten);
  $('kl-weg').addEventListener('click', verwijderKlant);
  $('i-btw').addEventListener('change', regelingGekozen);
  $('i-btw-incl').addEventListener('change', regelingGekozen);
  $('i-kor').addEventListener('change', regelingGekozen);
  $('i-verlegd').addEventListener('change', regelingGekozen);
  $('i-logo-bestand').addEventListener('change', logoGekozen);
  $('i-logo-weg').addEventListener('click', logoWeg);
  $('i-iban').addEventListener('blur', () => {
    const v = $('i-iban').value;
    $('i-iban-let-op').hidden = !v || ibanKlopt(v);
  });
  $('i-volgnr-bewaar').addEventListener('click', bewaarNummer);
  $('i-bewaar').addEventListener('click', bewaarInstellingen);
  $('i-testmail').addEventListener('click', testmail);
  $('i-adm-nieuw').addEventListener('click', nieuweAdministratie);
  $('adm-kies').addEventListener('change', () => { zetAdm($('adm-kies').value); location.reload(); });
}

function toonSlot(zin) {
  $('laden').hidden = true;
  $('onderdelen').hidden = true;
  $('onderbalk').hidden = true;
  for (const s of document.querySelectorAll('.weergave')) s.hidden = true;
  $('slot-zin').textContent = zin;
  $('slot').hidden = false;
}

// Eerst vragen of Facturen hier open is en of jij het mag. Zo niet: één rustige kaart, verder niets.
async function start() {
  let st;
  try {
    st = await api('GET', 'api/stand');
  } catch (e) {
    toonSlot(e.message || GEEN_VERBINDING);
    return;
  }
  if (!st || st.stand !== 'open' || !st.mag) {
    toonSlot((st && st.zin) || 'Facturen is hier niet beschikbaar.');
    return;
  }
  await laadAdministraties();
  if (staat.adms && !staat.adms.length) {
    toonSlot('Bij geen enkele administratie in dit huis mag jij. Vraag het hoofdaccount van dit huis.');
    return;
  }
  try { staat.status = await api('GET', 'api/status'); } catch (e) { /* toon() meldt het */ }
  $('laden').hidden = true;
  $('slot').hidden = true;
  $('onderdelen').hidden = false;
  $('onderbalk').hidden = false;
  document.body.classList.add('met-balk');
  koppel();
  toon();
}

document.addEventListener('DOMContentLoaded', start);


// ---------- te betalen (12-12): rekeningen uit Outlook, privé en zakelijk ----------

async function rekeningenOphalen() {
  try {
    const r = await api('GET', 'api/rekeningen');
    staat.rek = r;
    zetRekeningTeller(r.rekeningen);
    return r.rekeningen;
  } catch (e) { return []; }
}

function zetRekeningTeller(lijst) {
  const n = lijst.filter((r) => r.status === 'open').length;
  const t = $('r-teller');
  if (t) { t.textContent = String(n); t.hidden = !n; }
}

async function toonBetalen() {
  await rekeningenOphalen();
  tekenBetalen();
}

function tekenBetalen() {
  const r = staat.rek || { rekeningen: [], outlook: null, stand: {} };
  const filter = staat.rFilter || 'open';
  $('r-niet-gekoppeld').hidden = !!r.outlook;
  $('r-ophalen').hidden = !r.outlook;
  const st = r.stand || {};
  $('r-stand').textContent = !r.outlook ? '' : st.opgehaald
    ? 'Laatst gekeken: ' + st.opgehaald + (st.mappen ? '' : '. Geen mappen gevonden: maak in Outlook "Rekeningen zakelijk" en "Rekeningen privé".')
    : 'Nog niet opgehaald. Dat gebeurt elk kwartier, of nu met de knop.';
  for (const k of document.querySelectorAll('#r-filter button')) {
    if (k.dataset.filter === filter) k.setAttribute('aria-pressed', 'true'); else k.removeAttribute('aria-pressed');
  }
  const passend = r.rekeningen.filter((x) => filter === 'open' ? x.status === 'open'
    : filter === 'klaar' ? x.status !== 'open' : x.map === filter);
  const ul = $('r-lijst');
  leeg(ul);
  $('r-leeg').hidden = passend.length > 0;
  $('r-leeg').textContent = filter === 'open' ? 'Niets te betalen.' : 'Hier staat niets.';
  passend.forEach((x, i) => ul.appendChild(rekeningItem(x, filter === 'open' && i === 0)));
}

function kopieerRij(label, waarde, tonen) {
  const rij = el('div', 'r-kopie');
  rij.appendChild(el('span', 'klein', label));
  rij.appendChild(el('strong', null, tonen || waarde));
  const k = el('button', 'knop zacht klein-knop', 'Kopieer');
  k.type = 'button';
  k.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(waarde); k.textContent = 'Gekopieerd'; }
    catch (e) { k.textContent = 'Lukt niet'; }
    setTimeout(() => { k.textContent = 'Kopieer'; }, 1800);
  });
  rij.appendChild(k);
  return rij;
}

function rekeningItem(x, open) {
  const li = el('li', 'kaart factuur r-item');
  const boven = el('div', 'f-boven');
  const wie = el('div', 'f-nummer');
  wie.appendChild(el('strong', null, x.leverancier || x.afzender || 'Onbekend'));
  wie.appendChild(el('span', 'label' + (x.map === 'prive' ? ' waarschuwing' : ''), x.map === 'prive' ? 'privé' : 'zakelijk'));
  boven.appendChild(wie);
  boven.appendChild(el('div', 'f-totaal', x.bedrag ? euroTekst(x.bedrag) : 'bedrag?'));
  li.appendChild(boven);
  const midden = el('div', 'f-midden');
  if (x.status === 'open') {
    const laat = x.vervaldatum && x.vervaldatum < vandaagIso();
    midden.appendChild(el('span', 'label' + (laat ? ' fout' : ''), x.vervaldatum ? (laat ? 'te laat, was ' : 'uiterlijk ') + datumTekst(x.vervaldatum) : 'geen datum'));
  } else {
    midden.appendChild(el('span', 'label goed', x.status === 'betaald' ? 'betaald' + (x.hoe === 'bank' ? ' (gezien in Bank)' : '') : x.status === 'incasso' ? 'wordt afgeschreven' : 'geen rekening'));
  }
  if (x.omschrijving) midden.appendChild(el('span', 'klein b-oms', x.omschrijving));
  li.appendChild(midden);

  if (x.status === 'open') {
    const d = el('details', 'r-betaal');
    d.open = open;
    d.appendChild(el('summary', null, 'Betalen'));
    if (x.epc) {
      const qr = el('div', 'r-qr');
      const img = el('img');
      img.alt = 'Betaal-QR';
      img.loading = 'lazy';
      img.src = `rekening/${x.id}/qr.svg`;
      qr.appendChild(img);
      qr.appendChild(el('p', 'klein', 'Scan met de app van ING, bunq, Knab, ASN, SNS of RegioBank. Rabobank of ABN AMRO? Gebruik de kopieerknoppen.'));
      d.appendChild(qr);
    } else {
      d.appendChild(el('p', 'klein', 'Geen IBAN of bedrag gevonden. Vul het aan met Aanpassen, of kijk in de rekening.'));
    }
    if (x.tnv || x.leverancier) d.appendChild(kopieerRij('Naam', x.tnv || x.leverancier));
    if (x.iban) d.appendChild(kopieerRij('IBAN', x.iban, x.iban.replace(/(.{4})/g, '$1 ').trim()));
    if (x.bedrag) d.appendChild(kopieerRij('Bedrag', (x.bedrag / 100).toFixed(2).replace('.', ','), euroTekst(x.bedrag)));
    if (x.kenmerk) d.appendChild(kopieerRij('Kenmerk', x.kenmerk.replace(/\s+/g, ''), x.kenmerk));
    else if (x.factuurnummer) d.appendChild(kopieerRij('Omschrijving', x.factuurnummer));
    li.appendChild(d);
  }

  const onder = el('div', 'knoppen');
  const knop = (tekst, klasse, doe) => { const k = el('button', klasse, tekst); k.type = 'button'; k.addEventListener('click', doe); onder.appendChild(k); return k; };
  if (x.status === 'open') {
    knop('Ik heb betaald', 'knop klein-knop', () => rekeningZet(x.id, { status: 'betaald' }, 'Op betaald gezet.'));
    knop('Wordt afgeschreven', 'knop zacht klein-knop', () => rekeningZet(x.id, { status: 'incasso' }, 'Staat op: wordt afgeschreven.'));
  } else {
    knop('Toch nog betalen', 'knop zacht klein-knop', () => rekeningZet(x.id, { status: 'open' }, 'Staat weer bij Te betalen.'));
  }
  if (x.heeft_bijlage) {
    const a = el('a', 'knop zacht klein-knop', 'Bekijk rekening');
    a.href = `rekening/${x.id}/bijlage`;
    a.target = '_blank';
    a.rel = 'noopener';
    onder.appendChild(a);
  }
  knop('Aanpassen', 'knop zacht klein-knop', () => { form.hidden = !form.hidden; });
  li.appendChild(onder);

  const form = el('div', 'r-aanpassen');
  form.hidden = true;
  const veld = (label, naam, waarde, type) => {
    const l = el('label', 'veld');
    l.appendChild(el('span', null, label));
    const i = el('input');
    i.name = naam; i.value = waarde || ''; if (type) i.type = type;
    i.autocomplete = 'off';
    l.appendChild(i);
    form.appendChild(l);
    return i;
  };
  const v = {
    leverancier: veld('Van wie', 'leverancier', x.leverancier),
    bedrag: veld('Bedrag (euro)', 'bedrag', x.bedrag ? (x.bedrag / 100).toFixed(2).replace('.', ',') : ''),
    iban: veld('IBAN', 'iban', x.iban),
    tnv: veld('Ten name van', 'tnv', x.tnv),
    kenmerk: veld('Kenmerk', 'kenmerk', x.kenmerk),
    vervaldatum: veld('Uiterlijk', 'vervaldatum', x.vervaldatum, 'date'),
  };
  const ml = el('label', 'veld');
  ml.appendChild(el('span', null, 'Soort'));
  const sel = el('select');
  for (const [w, t] of [['prive', 'Privé'], ['zakelijk', 'Zakelijk']]) { const o = el('option', null, t); o.value = w; o.selected = x.map === w; sel.appendChild(o); }
  ml.appendChild(sel);
  form.appendChild(ml);
  const rij = el('div', 'knoppen');
  const bewaar = el('button', 'knop klein-knop', 'Bewaren');
  bewaar.type = 'button';
  bewaar.addEventListener('click', () => {
    const b = { map: sel.value };
    for (const [k, i] of Object.entries(v)) b[k] = k === 'bedrag' ? i.value.trim().replace(/\./g, '').replace(',', '.') : i.value.trim();
    rekeningZet(x.id, b, 'Bewaard.');
  });
  rij.appendChild(bewaar);
  const geen = el('button', 'knop zacht klein-knop', 'Dit is geen rekening');
  geen.type = 'button';
  geen.addEventListener('click', () => rekeningZet(x.id, { status: 'geen' }, 'Weggehaald.'));
  rij.appendChild(geen);
  form.appendChild(rij);
  li.appendChild(form);
  return li;
}

async function rekeningZet(id, body, zin) {
  try {
    await api('PUT', 'api/rekeningen/' + id, body);
    meld(zin);
    await toonBetalen();
  } catch (e) { meld(e.message, 'fout'); }
}

document.querySelectorAll('#r-filter button').forEach((k) => k.addEventListener('click', () => { staat.rFilter = k.dataset.filter; tekenBetalen(); }));
$('r-ophalen').addEventListener('click', async () => {
  const k = $('r-ophalen');
  k.disabled = true;
  k.textContent = 'Bezig met lezen…';
  try {
    const r = await api('POST', 'api/rekeningen/ophalen');
    staat.rek = { ...(staat.rek || {}), rekeningen: r.rekeningen, stand: r.stand };
    zetRekeningTeller(r.rekeningen);
    tekenBetalen();
    meld(r.melding + (r.afgevinkt ? ' ' + r.afgevinkt + ' vanzelf op betaald (gezien in Bank).' : ''));
  } catch (e) { meld(e.message, 'fout'); }
  k.disabled = false;
  k.textContent = 'Nu ophalen uit Outlook';
});
