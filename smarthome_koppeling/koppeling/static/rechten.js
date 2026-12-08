"use strict";
// In het menu-item (iframe in het portaal) een doorzichtige achtergrond, zodat het er net zo uitziet als Mijn kastje.
try { if (window.top !== window.self) document.documentElement.classList.add("in-frame"); } catch (_) { document.documentElement.classList.add("in-frame"); }
// Rechten-scherm in HA (ontwerp §14). Praat alleen met de add-on zelf over de websocket "ws" (dezelfde herkomst).
// Wijzigen kan alleen een HA-beheerder die niet als tablet gemarkeerd is; de add-on controleert dat zelf opnieuw.

const $ = (s) => document.querySelector(s);
const HUIS = [["bedienen", "Apparaten bedienen", "Lampen en stekkers aan, uit en dimmen. Nooit sloten, alarm of camera's."],
  ["temperatuur", "Temperatuur regelen", "De verwarming hoger of lager, binnen de grenzen hieronder."],
  ["verplaatsen", "Apparaten verplaatsen", "Een apparaat naar een andere ruimte zetten."],
  ["hernoemen", "Apparaten hernoemen", "De naam en het icoon van een apparaat wijzigen (tegel ingedrukt houden in het portaal)."],
  ["ruimtes", "Ruimtes beheren", "Ruimtes aanmaken en weghalen."],
  ["bouwen", "Huis aanpassen", "Voorstellen voor knoppen, automatiseringen en standen; pas na goedkeuren."],
  ["voertuig", "Auto bedienen", "Laden en voorverwarmen van een gekoppelde auto aan- en uitzetten. Nooit het slot, de ramen of de klep."]];
// 0.4.34 (fix-lus stap G): geen recht maar jouw toestemming; eigen kaart, en rechten_uit zet hem niet aan.
const REPARATIES = ["reparaties", "Kleine reparaties vanzelf", "Werkt alleen als \"Huis aanpassen\" hierboven ook aan staat."];
const RECHTEN = [["vragen", "vragen"], ["bedienen", "bedienen"], ["voorstellen", "aanpassingen vragen"],
  ["goedkeuren", "goedkeuren"], ["terugdraaien", "terugdraaien"]];
const SOORT = { hoofd: "Hoofdaccount", gezin: "Gezinslid", tablet: "Tablet", geen: "Geen toegang" };
const UIT = { vragen: false, bedienen: false, voorstellen: false, goedkeuren: false, terugdraaien: false };
let ws = null, nr = 0, staat = null;
const wacht = new Map();

function esc(t) { return String(t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

function verbind() {
  return new Promise((ok, mis) => {
    // Offline staat dit scherm op "/" (ingress-wortel), in de Rechten-tab op "lokaal/rechten.html": ws staat in de wortel.
    const url = new URL(/\/lokaal\/[^/]*$/.test(location.pathname) ? "../ws" : "ws", location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(url.href);
    ws.onopen = () => ok();
    ws.onerror = () => mis(new Error("geen verbinding met het kastje"));
    ws.onclose = () => { ws = null; for (const f of wacht.values()) f({ ok: false, melding: "Verbinding met het kastje weg." }); wacht.clear(); };
    ws.onmessage = (e) => {
      let b; try { b = JSON.parse(e.data); } catch (er) { return; }
      const f = wacht.get(b.nr);
      if (f) { wacht.delete(b.nr); f(b); }
    };
  });
}
async function vraag(bericht) {
  if (!ws) await verbind();
  const n = ++nr;
  return new Promise((ok) => { wacht.set(n, ok); ws.send(JSON.stringify({ ...bericht, nr: n })); });
}

function toon(d) {
  staat = d;
  const mag = d.mag_wijzigen;
  const s = d.stand;
  $("#offline").hidden = document.body.dataset.offline !== "1" && d.verbonden !== false;
  $("#rechten-uit").hidden = d.rechten_uit !== true;  // 0.4.33: tijdelijke add-on-optie, de stand hieronder is voor later
  $("#status").textContent = mag
    ? `Je bent ingelogd als ${d.ik.naam || "beheerder"} (beheerder): je kunt de rechten wijzigen.`
    : (d.reden || "Je kunt de rechten bekijken, maar niet wijzigen.");
  $("#waarschuwing").hidden = !d.waarschuwing;
  $("#waarschuwing").textContent = d.waarschuwing || "";
  // Grote schakelaar per hoofdrecht; de hele rij is aanklikbaar (label). Het vinkje zelf blijft een checkbox (data-huis).
  const rij = ([k, t, uitleg]) => `<label class="rij schakel${s.huis[k] ? " aan" : ""}${mag ? "" : " vast"}">
    <div><b>${esc(t)}</b><small>${esc(uitleg)}</small></div>
    <span class="schakelaar"><span class="stand">${s.huis[k] ? "Staat aan" : "Staat uit"}</span>
      <input type="checkbox" role="switch" data-huis="${k}" aria-label="${esc(t)}" ${s.huis[k] ? "checked" : ""} ${mag ? "" : "disabled"}>
      <span class="baan" aria-hidden="true"></span></span></label>`;
  $("#huis").innerHTML = HUIS.map(rij).join("");
  $("#reparaties").innerHTML = rij(REPARATIES);
  $("#tmin").value = s.temp_min; $("#tmax").value = s.temp_max;
  $("#tmin").disabled = $("#tmax").disabled = !mag;
  $("#tmin").min = $("#tmax").min = s.buiten_min; $("#tmin").max = $("#tmax").max = s.buiten_max;
  $("#buiten").textContent = `Kiezen tussen ${s.buiten_min} en ${s.buiten_max} °C (de buitengrenzen van dit kastje).`;
  // Eigen scripts voor het Thuis-scherm (0.4.18): alleen een beheerder krijgt deze lijst; leeg = kaart weg.
  const scripts = Array.isArray(d.thuis_scripts) ? d.thuis_scripts : [];
  $("#scripts-kaart").hidden = !scripts.length;
  $("#scripts").innerHTML = scripts.map((x) => {
    const waar = x.tegels && x.tegels.length ? `knop: ${x.tegels.join(", ")}` : "staat niet meer op het Thuis-scherm";
    return `<label class="rij schakel${x.aan ? " aan" : ""}${mag ? "" : " vast"}">
    <div><b>${esc(x.naam || x.id)}</b><small>${esc(waar)}</small></div>
    <span class="schakelaar"><span class="stand">${x.aan ? "Staat aan" : "Staat uit"}</span>
      <input type="checkbox" role="switch" data-script="${esc(x.id)}" aria-label="${esc(x.naam || x.id)}" ${x.aan ? "checked" : ""} ${mag ? "" : "disabled"}>
      <span class="baan" aria-hidden="true"></span></span></label>`;
  }).join("");
  const bekend = new Map(Object.entries(s.gebruikers));
  const lijst = (d.ha_gebruikers && d.ha_gebruikers.length ? d.ha_gebruikers : [...bekend.keys()].map((id) => ({ id, naam: bekend.get(id).naam })));
  $("#gebruikers").innerHTML = lijst.length ? lijst.map((u) => {
    const g = bekend.get(u.id) || (u.technisch ? { soort: "geen", rechten: UIT, naam: u.naam }
      : { soort: "gezin", rechten: { vragen: true, bedienen: true, voorstellen: true, goedkeuren: false, terugdraaien: false }, naam: u.naam });
    const tablet = g.soort === "tablet", dicht = g.soort === "geen";
    const kies = mag ? `<select data-soort="${esc(u.id)}">${Object.entries(SOORT).map(([k, t]) => `<option value="${k}" ${g.soort === k ? "selected" : ""}>${t}</option>`).join("")}</select>`
      : `<span class="slot">${SOORT[g.soort]}</span>`;
    const vinkjes = RECHTEN.map(([k, t]) => {
      const opslot = dicht || (tablet && (k === "goedkeuren" || k === "terugdraaien"));
      return `<label title="${opslot ? (dicht ? "Dit account heeft geen toegang" : "Nooit voor een tablet") : ""}"><input type="checkbox" data-gebruiker="${esc(u.id)}" data-recht="${k}" ${g.rechten[k] ? "checked" : ""} ${!mag || opslot ? "disabled" : ""}> ${t}${opslot && !dicht ? " 🔒" : ""}</label>`;
    }).join("");
    return `<div class="rij"><div><b>${esc(u.naam || g.naam || "Onbekend")}</b>${u.beheerder ? "<small>beheerder in Home Assistant</small>" : ""}${u.technisch && !u.beheerder ? "<small>koppeling, geen persoon</small>" : ""}
      <div class="vinkjes">${vinkjes}</div></div>${kies}</div>`;
  }).join("") : `<p class="sub">${mag ? "Geen accounts gevonden." : "Alleen een beheerder ziet de accounts."}</p>`;
  $("#opslaan").hidden = !mag;
  gewijzigd(false);
  controleer();
}

// Een vinkje bij een naam werkt alleen als de hoofdschakelaar van het huis ook aan staat (portaal: gezin.SOORTEN_PER_RECHT).
const NODIG = { bedienen: ["bedienen", "temperatuur", "verplaatsen", "hernoemen", "ruimtes"], voorstellen: ["bouwen"], goedkeuren: ["bouwen"] };
function controleer() {
  const aan = {};
  document.querySelectorAll("[data-huis]").forEach((c) => {
    aan[c.dataset.huis] = c.checked;
    c.parentElement.querySelector(".stand").textContent = c.checked ? "Staat aan" : "Staat uit";
    c.closest(".rij").classList.toggle("aan", c.checked);
  });
  document.querySelectorAll("[data-script]").forEach((c) => {
    c.parentElement.querySelector(".stand").textContent = c.checked ? "Staat aan" : "Staat uit";
    c.closest(".rij").classList.toggle("aan", c.checked);
  });
  const niets = !HUIS.some(([k]) => aan[k]);  // "Kleine reparaties vanzelf" is geen recht en telt hier niet mee
  $("#alles-uit").hidden = !niets;
  $("#alles-uit").textContent = niets ? ((staat && staat.mag_wijzigen)
    ? "Alles staat uit: de assistent mag nu niets in dit huis. Zet hieronder aan wat hij mag en tik op Opslaan."
    : "Alles staat uit: de assistent mag nu niets in dit huis. Een beheerder kan dit aanzetten.") : "";
  const dood = Object.keys(NODIG).filter((r) => !NODIG[r].some((h) => aan[h]));
  document.querySelectorAll("[data-recht]").forEach((c) => {
    const nutteloos = dood.includes(c.dataset.recht);
    c.parentElement.classList.toggle("dood", nutteloos);
    if (nutteloos && !c.parentElement.title) c.parentElement.dataset.dood = "1";
    if (c.parentElement.dataset.dood) c.parentElement.title = nutteloos ? "Doet nu niets: de hoofdschakelaar hierboven staat uit" : "";
    if (!nutteloos) delete c.parentElement.dataset.dood;
  });
  const zinnen = [];
  if (!aan.bouwen) zinnen.push("\"Huis aanpassen\" staat hierboven uit, dus \"aanpassingen vragen\" en \"goedkeuren\" bij een naam doen nu niets.");
  if (aan.reparaties && !aan.bouwen) zinnen.push("\"Kleine reparaties vanzelf\" doet nu niets, want \"Huis aanpassen\" staat uit.");
  if (dood.includes("bedienen")) zinnen.push("Bedienen, temperatuur, verplaatsen, hernoemen en ruimtes staan hierboven allemaal uit, dus \"bedienen\" bij een naam doet nu niets.");
  $("#hoofd-uit").hidden = !zinnen.length;
  $("#hoofd-uit").textContent = zinnen.join(" ");
}

function gewijzigd(ja) {
  $("#acties").classList.toggle("open", ja);
  if (ja) $("#melding").textContent = "Nog niet opgeslagen: tik op Opslaan.";
}
document.addEventListener("input", (e) => {
  if (!staat || !staat.mag_wijzigen || !e.target.closest("main") || e.target.id === "opslaan") return;
  gewijzigd(true);
  controleer();
});

function verzamel() {
  const nieuw = { huis: {}, gebruikers: {}, temp_min: Number($("#tmin").value), temp_max: Number($("#tmax").value) };
  document.querySelectorAll("[data-huis]").forEach((c) => { nieuw.huis[c.dataset.huis] = c.checked; });
  if (document.querySelector("[data-script]")) {  // alleen meesturen als de lijst er is; anders blijft hij zoals hij was
    nieuw.thuis_scripts = [...document.querySelectorAll("[data-script]")].filter((c) => c.checked).map((c) => c.dataset.script);
  }
  const namen = new Map((staat.ha_gebruikers || []).map((u) => [u.id, u.naam]));
  document.querySelectorAll("[data-soort]").forEach((s) => {
    nieuw.gebruikers[s.dataset.soort] = { soort: s.value, naam: namen.get(s.dataset.soort) || "", rechten: {} };
  });
  document.querySelectorAll("[data-gebruiker]").forEach((c) => {
    const g = nieuw.gebruikers[c.dataset.gebruiker] || (nieuw.gebruikers[c.dataset.gebruiker] = { rechten: {} });
    if (!c.disabled) g.rechten[c.dataset.recht] = c.checked;
  });
  return nieuw;
}

document.addEventListener("change", (e) => {
  if (!e.target.matches("[data-soort]")) return;
  const id = CSS.escape(e.target.dataset.soort), soort = e.target.value;
  const std = { hoofd: [1, 1, 1, 1, 1], gezin: [1, 1, 1, 0, 0], tablet: [1, 1, 1, 0, 0], geen: [0, 0, 0, 0, 0] }[soort];
  RECHTEN.forEach(([k], i) => {
    const c = document.querySelector(`[data-gebruiker="${id}"][data-recht="${k}"]`);
    if (!c) return;
    const opslot = soort === "geen" || (soort === "tablet" && (k === "goedkeuren" || k === "terugdraaien"));
    c.checked = !!std[i]; c.disabled = opslot;
    c.parentElement.title = opslot ? (soort === "geen" ? "Dit account heeft geen toegang" : "Nooit voor een tablet") : "";
  });
});

$("#opslaan").addEventListener("click", async () => {
  $("#opslaan").disabled = true; $("#melding").textContent = "Opslaan…";
  try {
    const d = await vraag({ type: "rechten_zet", nieuw: verzamel() });
    if (d.ok === false) { $("#melding").textContent = d.melding || "Dat lukte niet."; return; }
    toon(d); $("#melding").textContent = "Opgeslagen. Het portaal en de assistent weten het meteen.";
  } finally { $("#opslaan").disabled = false; }
});

(async () => {
  // 0.4.19: de schermcode van het portaal was niet te controleren (chat.py zet dan data-offline="2")
  $("#ongecontroleerd").hidden = document.body.dataset.offline !== "2";
  try { toon(await vraag({ type: "rechten_lees" })); }
  catch (e) { $("#status").textContent = "Het kastje is even niet bereikbaar. Probeer het zo opnieuw."; }
})();
