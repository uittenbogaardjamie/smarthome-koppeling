// Chat van het menu-item "Assistent" (add-on Smarthome-koppeling, ontwerp §12).
// Praat via een websocket met de add-on; die stuurt de vraag naar het portaal. Antwoorden worden als TEKST in de
// pagina gezet (alleen textContent, nooit als HTML): alleen **vet** en opsommingen worden zelf opgebouwd.
"use strict";

const $ = (id) => document.getElementById(id);
const STIL_MIN = 30;        // na 30 minuten niets vragen: nieuw gesprek
const MAX_BEURTEN = 20;
const PING_MS = 4000;       // zo lang wachten op antwoord op een status-ping; anders is de lijn dood
const ANTWOORD_MS = 170000; // iets langer dan de add-on op het portaal wacht (150 s)
const WELKOM_MS = 12000;    // na opnieuw verbinden: zo lang wachten op welkom voor een vraag in de wacht
let ws = null, wacht = 1000, gebruiker = "onbekend", portaal = "", bezig = false, teller = 0;
let klaar = false;          // welkom ontvangen op de huidige verbinding
let herTimer = null, pingTimer = null, pingKlaar = null;
const open = new Map();     // nr -> {tekst, verstuurd, timer}

// ---------- opslag per HA-gebruiker (in deze browser) ----------
const sleutel = () => "assistent-" + gebruiker;
function lees() {
  try { return JSON.parse(localStorage.getItem(sleutel()) || "null") || { gesprek: null, beurten: [], laatst: 0 }; }
  catch (e) { return { gesprek: null, beurten: [], laatst: 0 }; }
}
function schrijf(s) { try { localStorage.setItem(sleutel(), JSON.stringify(s)); } catch (e) { /* privé-venster */ } }

// ---------- tekst met eenvoudige opmaak, veilig ----------
function inline(ouder, tekst) {
  const delen = tekst.split(/(\*\*[^*]+\*\*)/g);
  for (const d of delen) {
    if (/^\*\*[^*]+\*\*$/.test(d)) { const b = document.createElement("b"); b.textContent = d.slice(2, -2); ouder.appendChild(b); }
    else if (d) ouder.appendChild(document.createTextNode(d));
  }
}
function opmaak(ouder, tekst) {
  let lijst = null;
  for (const regel of String(tekst || "").split("\n")) {
    const m = regel.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (m) {
      if (!lijst) { lijst = document.createElement("ul"); ouder.appendChild(lijst); }
      const li = document.createElement("li"); inline(li, m[1]); lijst.appendChild(li);
    } else {
      lijst = null;
      if (!regel.trim()) continue;
      const p = document.createElement("p"); inline(p, regel); ouder.appendChild(p);
    }
  }
}

// ---------- weergave ----------
function voorstelKaart(v) {
  const k = document.createElement("div"); k.className = "voorstel";
  const t = document.createElement("b"); t.textContent = "Voorstel: " + (v.titel || "wijziging"); k.appendChild(t);
  if (v.uitleg) { const u = document.createElement("div"); u.textContent = v.uitleg; k.appendChild(u); }
  const r = document.createElement("div"); r.className = "risico";
  r.textContent = "Risico: " + (v.risico || "?") + " · status: " + (v.status || "open"); k.appendChild(r);
  if (portaal && /^https?:\/\/[^/\s]+$/.test(portaal) && /^\/#voorstel-\d+$/.test(v.link || "")) {
    const a = document.createElement("a"); a.href = portaal + v.link; a.target = "_blank"; a.rel = "noopener noreferrer";
    a.textContent = "Bekijk en keur goed in het portaal"; k.appendChild(a);
  }
  return k;
}
function beurtBlok(b) {
  const w = document.createElement("div"); w.className = "beurt";
  const v = document.createElement("div"); v.className = "vraag"; v.textContent = b.vraag; w.appendChild(v);
  const a = document.createElement("div"); a.className = "antw" + (b.fout ? " fout" : "") + (b.denkt ? " denkt" : "");
  if (b.denkt) a.textContent = "Even denken…";
  else opmaak(a, b.antwoord);
  if (b.fout && b.opnieuw) {
    const k = document.createElement("button"); k.type = "button"; k.className = "opnieuw"; k.textContent = "Probeer opnieuw";
    k.addEventListener("click", () => vraag(b.vraag)); a.appendChild(k);
  }
  w.appendChild(a);
  if (b.voorstel) w.appendChild(voorstelKaart(b.voorstel));
  return w;
}
function teken() {
  const s = lees(), g = $("gesprek"); g.textContent = "";
  for (const o of [...open.values()].reverse()) g.appendChild(beurtBlok({ vraag: o.tekst, denkt: true }));
  for (const b of s.beurten.slice().reverse()) g.appendChild(beurtBlok(b));
}
function stip(staat, tekst) { const s = $("stip"); s.className = "stip " + staat; s.textContent = tekst; }

// ---------- verbinding met de add-on ----------
// Op iPhone/iPad (HA-app, Safari) valt een websocket stil weg als de app even op de achtergrond staat; readyState blijft
// dan soms OPEN. Daarom: vóór een vraag eerst een status-ping, en zonder antwoord opnieuw verbinden.
function verbind() {
  clearTimeout(herTimer); herTimer = null;
  const url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + location.pathname.replace(/[^/]*$/, "") + "ws";
  const deze = new WebSocket(url);
  ws = deze; klaar = false;
  deze.onopen = () => { if (deze === ws) wacht = 1000; };
  deze.onmessage = (e) => {
    if (deze !== ws) return;
    if (pingKlaar) { const k = pingKlaar; pingKlaar = null; clearTimeout(pingTimer); k(true); }
    let b; try { b = JSON.parse(e.data); } catch (x) { return; }
    if (b.type === "welkom") {
      klaar = true;
      gebruiker = b.gebruiker || "onbekend"; portaal = b.portaal || "";
      $("wie").textContent = b.naam ? "Je vraagt als " + b.naam : "";
      stip(b.verbonden ? "aan" : "uit", b.verbonden ? "verbonden" : "portaal niet bereikbaar");
      const s = lees();
      if (s.laatst && Date.now() - s.laatst > STIL_MIN * 60000) { s.gesprek = null; schrijf(s); }
      teken();
      verstuurWachtende();
    } else if (b.type === "status") {
      stip(b.verbonden ? "aan" : "uit", b.verbonden ? "verbonden" : "portaal niet bereikbaar");
    } else if (b.type === "antwoord") {
      const o = open.get(b.nr);
      if (!o) return;       // al afgehandeld (bijv. te lang geduurd)
      clearTimeout(o.timer); open.delete(b.nr);
      const s = lees();
      const beurt = { vraag: o ? o.tekst : "", tijd: Date.now() };
      if (b.ok) {
        beurt.antwoord = b.antwoord || "(geen antwoord)";
        if (b.voorstel) beurt.voorstel = b.voorstel;
        if (Number.isInteger(b.gesprek)) s.gesprek = b.gesprek;
        stip("aan", "verbonden");
      } else {
        beurt.antwoord = b.melding || "Er ging iets mis."; beurt.fout = true; beurt.opnieuw = true;
        if (b.code === "offline") stip("uit", "portaal niet bereikbaar");
      }
      s.beurten.push(beurt); s.beurten = s.beurten.slice(-MAX_BEURTEN); s.laatst = Date.now();
      schrijf(s); bezig = open.size > 0; $("stuur").disabled = bezig; teken();
    }
  };
  deze.onclose = () => { if (deze === ws) verbroken(false); };
}

// De huidige verbinding is weg (of dood verklaard). Verstuurde vragen zijn verloren; vragen in de wacht blijven staan
// en gaan mee met de volgende verbinding.
function verbroken(meteen) {
  const oud = ws; ws = null; klaar = false;
  if (oud) { oud.onopen = oud.onmessage = oud.onclose = null; try { oud.close(); } catch (e) { /* al dicht */ } }
  if (pingKlaar) { const k = pingKlaar; pingKlaar = null; clearTimeout(pingTimer); k(false); }
  stip("", "opnieuw verbinden…");
  for (const [nr, o] of open) if (o.verstuurd) mislukt(nr, "De verbinding viel weg. Probeer het opnieuw.");
  if (meteen && herTimer) { clearTimeout(herTimer); herTimer = null; }
  if (!herTimer) {
    herTimer = setTimeout(verbind, meteen ? 0 : wacht);
    if (!meteen) wacht = Math.min(wacht * 2, 30000);
  }
}

function mislukt(nr, melding) {
  const o = open.get(nr); if (!o) return;
  clearTimeout(o.timer); open.delete(nr);
  const s = lees();
  s.beurten.push({ vraag: o.tekst, antwoord: melding, fout: true, opnieuw: true, tijd: Date.now() });
  s.beurten = s.beurten.slice(-MAX_BEURTEN); schrijf(s);
  bezig = open.size > 0; $("stuur").disabled = bezig; teken();
}

// Leeft de lijn nog? Stuurt een status-ping en wacht kort op een bericht terug.
let pingBezig = null;        // lopende controle; tegelijke aanroepen (focus + pageshow + vraag) delen die
function controleer() {
  if (pingBezig) return pingBezig;
  pingBezig = new Promise((klaarMet) => {
    if (!ws || ws.readyState !== WebSocket.OPEN || !klaar) return klaarMet(false);
    pingKlaar = klaarMet;
    pingTimer = setTimeout(() => { if (pingKlaar === klaarMet) { pingKlaar = null; klaarMet(false); } }, PING_MS);
    try { ws.send(JSON.stringify({ type: "status" })); } catch (e) { pingKlaar = null; clearTimeout(pingTimer); klaarMet(false); }
  }).finally(() => { pingBezig = null; });
  return pingBezig;
}

function verstuur(nr) {
  const o = open.get(nr); if (!o || o.verstuurd) return;
  const s = lees();
  if (s.laatst && Date.now() - s.laatst > STIL_MIN * 60000) { s.gesprek = null; schrijf(s); }
  o.verstuurd = true; clearTimeout(o.timer);
  o.timer = setTimeout(() => mislukt(nr, "Het antwoord bleef uit. Probeer het opnieuw."), ANTWOORD_MS);
  ws.send(JSON.stringify({ type: "vraag", nr, vraag: o.tekst, gesprek: s.gesprek }));
}

function verstuurWachtende() {
  for (const [nr, o] of open) if (!o.verstuurd) verstuur(nr);
}

async function vraag(tekst) {
  tekst = String(tekst || "").trim();
  if (!tekst || bezig) return;
  const nr = ++teller;
  open.set(nr, { tekst, verstuurd: false, timer: null });
  bezig = true; $("stuur").disabled = true; $("tekst").value = "";
  teken();
  if (await controleer()) { verstuur(nr); return; }
  // Lijn dood of nog niet klaar: opnieuw verbinden; na welkom gaat de vraag alsnog weg.
  const o = open.get(nr);
  if (o) o.timer = setTimeout(() => mislukt(nr, "Geen verbinding met de assistent. Probeer het opnieuw."), WELKOM_MS);
  if (!ws || ws.readyState !== WebSocket.CONNECTING) { wacht = 1000; verbroken(true); }
}

document.addEventListener("DOMContentLoaded", () => {
  $("invoer").addEventListener("submit", (e) => { e.preventDefault(); vraag($("tekst").value); });
  $("tekst").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); vraag($("tekst").value); }
  });
  $("voorbeelden").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) vraag(b.textContent); });
  $("nieuw").addEventListener("click", () => { schrijf({ gesprek: null, beurten: [], laatst: 0 }); teken(); $("tekst").focus(); });
  // Terug in beeld (app weer open): lijn controleren, anders meteen opnieuw verbinden. Niet tijdens een lopende vraag:
  // dan antwoordt de add-on pas na het antwoord.
  const terug = async () => {
    if (document.hidden || [...open.values()].some((o) => o.verstuurd)) return;
    if (ws && ws.readyState === WebSocket.CONNECTING) return;
    if (!(await controleer())) { wacht = 1000; verbroken(true); }
  };
  document.addEventListener("visibilitychange", terug);
  window.addEventListener("pageshow", terug);
  window.addEventListener("focus", terug);
  verbind();
});
