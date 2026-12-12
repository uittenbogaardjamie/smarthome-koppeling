// Jouw slimme administratie: een eigen item in de zijbalk van Home Assistant (add-on 0.4.58, 0.4.59).
// De add-on zet dit bestand zelf neer (uit de eigen add-on, niet van het portaal) en maakt het dashboard
// "jouw-administratie" met één kaart: deze. De kaart opent de Administratie van de add-on (lokaal/facturen/) via
// ingress, net zoals Home Assistant dat doet voor het menu "Jouw slimme huis": een ingress-sessie aanvragen, als
// cookie zetten en elke minuut verlengen. Alleen voor een beheerder van HA (zoals Facturen zelf).
(() => {
  const NAAM = 'smarthome-administratie';
  if (customElements.get(NAAM)) return;
  const PAD = 'lokaal/facturen/index.html';

  class Administratie extends HTMLElement {
    constructor() {
      super();
      this._wortel = this.attachShadow({ mode: 'open' });
      const stijl = document.createElement('style');
      stijl.textContent = ':host{display:block;height:calc(100vh - var(--header-height, 56px));'
        + 'height:calc(100dvh - var(--header-height, 56px) - env(safe-area-inset-top));}'
        + 'iframe{border:0;width:100%;height:100%;display:block;background:transparent}'
        + 'p{font:16px/1.5 system-ui,sans-serif;color:var(--primary-text-color);padding:24px;margin:0}';
      this._wortel.appendChild(stijl);
      this._tekst = document.createElement('p');
      this._tekst.textContent = 'Even geduld, je administratie wordt geopend…';
      this._wortel.appendChild(this._tekst);
    }

    setConfig() {}
    getCardSize() { return 12; }

    set hass(h) {
      this._hass = h;
      if (!this._begonnen) { this._begonnen = true; this._open(); }
    }

    _fout(t) { this._tekst.textContent = t; this._tekst.hidden = false; }

    _cookie(sessie) {
      document.cookie = 'ingress_session=' + sessie + ';path=/api/hassio_ingress/;SameSite=Strict'
        + (location.protocol === 'https:' ? ';Secure' : '');
    }

    async _sessie() {
      const s = await this._hass.callWS({ type: 'supervisor/api', endpoint: '/ingress/session', method: 'post' });
      this._s = s.session;
      this._cookie(this._s);
    }

    async _open() {
      const h = this._hass;
      if (!h.user || !h.user.is_admin) {
        this._fout('Alleen een beheerder van Home Assistant kan de administratie openen.');
        return;
      }
      // Het menu "Jouw slimme huis": in nieuwere HA staat de add-on in config.addon, in oudere in config.ingress.
      const slugVan = (p) => (p && p.config && (p.config.addon || p.config.ingress)) || '';
      const paneel = Object.values(h.panels || {}).find((p) => typeof slugVan(p) === 'string'
        && /(^|_)smarthome_koppeling$/.test(slugVan(p)));
      if (!paneel) { this._fout('De Smarthome-koppeling is niet gevonden. Staat de add-on aan?'); return; }
      try {
        const info = await h.callWS({ type: 'supervisor/api', endpoint: '/addons/' + slugVan(paneel) + '/info', method: 'get' });
        await this._sessie();
        const f = document.createElement('iframe');
        f.title = 'Jouw slimme administratie';
        f.src = info.ingress_url + PAD;
        this._tekst.hidden = true;
        this._wortel.appendChild(f);
        this._klok = setInterval(() => this._verleng(), 60000);
      } catch (e) {
        this._fout('De administratie kon niet geopend worden. Probeer het zo nog eens.');
      }
    }

    async _verleng() {
      try {
        await this._hass.callWS({ type: 'supervisor/api', endpoint: '/ingress/validate_session', method: 'post', data: { session: this._s } });
      } catch (e) {
        try { await this._sessie(); } catch (e2) { /* volgende minuut opnieuw */ }
      }
    }

    connectedCallback() {
      if (this._s && !this._klok) this._klok = setInterval(() => this._verleng(), 60000);
      if (this._s) this._verleng();
    }

    disconnectedCallback() { clearInterval(this._klok); this._klok = null; }
  }
  customElements.define(NAAM, Administratie);
})();
