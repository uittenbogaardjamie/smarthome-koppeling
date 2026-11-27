"use strict";
// Rechten-scherm in HA (ontwerp §14). Praat alleen met de add-on zelf over de websocket "ws" (dezelfde herkomst).
// Wijzigen kan alleen een HA-beheerder die niet als tablet gemarkeerd is; de add-on controleert dat zelf opnieuw.

const $ = (s) => document.querySelector(s);
const HUIS = [["bedienen", "Apparaten bedienen", "Lampen en stekkers aan, uit en dimmen. Nooit sloten, alarm of camera's."],
  ["temperatuur", "Temperatuur regelen", "De verwarming hoger of lager, binnen de grenzen hieronder."],
  ["verplaatsen", "Apparaten verplaatsen", "Een apparaat naar een andere ruimte zetten."],
  ["ruimtes", "Ruimtes beheren", "Ruimtes aanmaken en weghalen."],
  ["bouwen", "Huis aanpassen", "Voorstellen voor knoppen, automatiseringen en standen; pas na goedkeuren."]];
const RECHTEN = [["vragen", "vragen"], ["bedienen", "bedienen"], ["voorstellen", "aanpassingen vragen"],
  ["goedkeuren", "goedkeuren"], ["terugdraaien", "terugdraaien"]];
const SOORT = { hoofd: "Hoofdaccount", gezin: "Gezinslid", tablet: "Tablet" };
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
  $("#status").textContent = mag
    ? `Je bent ingelogd als ${d.ik.naam || "beheerder"} (beheerder): je kunt de rechten wijzigen.`
    : (d.reden || "Je kunt de rechten bekijken, maar niet wijzigen.");
  $("#waarschuwing").hidden = !d.waarschuwing;
  $("#waarschuwing").textContent = d.waarschuwing || "";
  $("#huis").innerHTML = HUIS.map(([k, t, uitleg]) => `<div class="rij"><div><b>${esc(t)}</b><small>${esc(uitleg)}</small></div>
    <label><input type="checkbox" data-huis="${k}" ${s.huis[k] ? "checked" : ""} ${mag ? "" : "disabled"}> ${s.huis[k] ? "aan" : "uit"}</label></div>`).join("");
  $("#tmin").value = s.temp_min; $("#tmax").value = s.temp_max;
  $("#tmin").disabled = $("#tmax").disabled = !mag;
  $("#tmin").min = $("#tmax").min = s.buiten_min; $("#tmin").max = $("#tmax").max = s.buiten_max;
  $("#buiten").textContent = `Kiezen tussen ${s.buiten_min} en ${s.buiten_max} °C (de buitengrenzen van dit kastje).`;
  const bekend = new Map(Object.entries(s.gebruikers));
  const lijst = (d.ha_gebruikers && d.ha_gebruikers.length ? d.ha_gebruikers : [...bekend.keys()].map((id) => ({ id, naam: bekend.get(id).naam })));
  $("#gebruikers").innerHTML = lijst.length ? lijst.map((u) => {
    const g = bekend.get(u.id) || { soort: "gezin", rechten: { vragen: true, bedienen: true, voorstellen: true, goedkeuren: false, terugdraaien: false }, naam: u.naam };
    const tablet = g.soort === "tablet";
    const kies = mag ? `<select data-soort="${esc(u.id)}">${Object.entries(SOORT).map(([k, t]) => `<option value="${k}" ${g.soort === k ? "selected" : ""}>${t}</option>`).join("")}</select>`
      : `<span class="slot">${SOORT[g.soort]}</span>`;
    const vinkjes = RECHTEN.map(([k, t]) => {
      const opslot = tablet && (k === "goedkeuren" || k === "terugdraaien");
      return `<label title="${opslot ? "Nooit voor een tablet" : ""}"><input type="checkbox" data-gebruiker="${esc(u.id)}" data-recht="${k}" ${g.rechten[k] ? "checked" : ""} ${!mag || opslot ? "disabled" : ""}> ${t}${opslot ? " 🔒" : ""}</label>`;
    }).join("");
    return `<div class="rij"><div><b>${esc(u.naam || g.naam || "Onbekend")}</b>${u.beheerder ? "<small>beheerder in Home Assistant</small>" : ""}
      <div class="vinkjes">${vinkjes}</div></div>${kies}</div>`;
  }).join("") : `<p class="sub">${mag ? "Geen accounts gevonden." : "Alleen een beheerder ziet de accounts."}</p>`;
  $("#opslaan").hidden = !mag;
}

function verzamel() {
  const nieuw = { huis: {}, gebruikers: {}, temp_min: Number($("#tmin").value), temp_max: Number($("#tmax").value) };
  document.querySelectorAll("[data-huis]").forEach((c) => { nieuw.huis[c.dataset.huis] = c.checked; });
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
  if (e.target.matches("[data-soort]") && e.target.value === "tablet") {
    document.querySelectorAll(`[data-gebruiker="${CSS.escape(e.target.dataset.soort)}"][data-recht="goedkeuren"],[data-gebruiker="${CSS.escape(e.target.dataset.soort)}"][data-recht="terugdraaien"]`)
      .forEach((c) => { c.checked = false; c.disabled = true; });
  }
});

$("#opslaan").addEventListener("click", async () => {
  $("#opslaan").disabled = true; $("#melding").textContent = "Opslaan…";
  try {
    const d = await vraag({ type: "rechten_zet", nieuw: verzamel() });
    if (d.ok === false) { $("#melding").textContent = d.melding || "Dat lukte niet."; return; }
    toon(d); $("#melding").textContent = "Opgeslagen. Het portaal weet het meteen.";
  } finally { $("#opslaan").disabled = false; }
});

(async () => {
  try { toon(await vraag({ type: "rechten_lees" })); }
  catch (e) { $("#status").textContent = "Het kastje is even niet bereikbaar. Probeer het zo opnieuw."; }
})();
