const TAG = "apexcharts-card";
const RETRY_MS = [2000, 5000, 15000, 60000];

class CronchartCard extends HTMLElement {
  setConfig(config) {
    if (!config?.chart) throw new Error("cronchart-card: 'chart' is required");
    if (config.chart === this._chart) return;
    this._chart = config.chart;
    this._entity = this._shown = this._asked = this._card = this._config = undefined;
    this._failed = false;
    this._tries = 0;
    this._stopTimer();
    this._update();
  }

  set hass(hass) {
    this._hass = hass;
    if (this._card) this._feed();
    this._update();
  }

  connectedCallback() {
    if (this._failed) this._retryLater();
    else this._update();
  }

  disconnectedCallback() {
    this._stopTimer();
  }

  // apexcharts-card draws nothing for an entity without a state, as with a disabled connection
  _feed() {
    let hass = this._hass;
    if (!hass.states[this._entity]) {
      hass = { ...hass, states: { ...hass.states, [this._entity]: this._stub } };
    }
    this._card.hass = hass;
  }

  _revision() {
    return this._hass.states[this._entity]?.attributes.revision;
  }

  _update() {
    if (!this._chart || !this._hass || this._busy) return;
    if (this._entity === undefined) {
      if (!this._failed) this._load();
      return;
    }
    // _asked limits each sensor revision to one request, even if the answer differs
    const revision = this._revision();
    if (revision === this._shown) this._asked = undefined;
    else if (revision !== undefined && revision !== this._asked) this._load();
  }

  _retryLater() {
    if (this._timer || !this.isConnected) return;
    const delay = RETRY_MS[Math.min(this._tries++, RETRY_MS.length - 1)];
    this._timer = setTimeout(() => {
      this._timer = undefined;
      if (!this._busy) this._load();
    }, delay);
  }

  _stopTimer() {
    clearTimeout(this._timer);
    this._timer = undefined;
  }

  async _load() {
    const chart = this._chart;
    this._busy = true;
    this._stopTimer();
    this._asked = this._entity && this._revision();
    let answer, error;
    try {
      answer = await this._hass.callWS({ type: "cronchart/card", chart });
    } catch (err) {
      error = err;
    }
    this._busy = false;
    if (chart !== this._chart) return this._update();
    this._failed = !answer;
    if (answer) {
      this._tries = 0;
      this._entity = answer.entity;
      const since = new Date().toISOString();
      this._stub = { entity_id: answer.entity, state: "unavailable", attributes: {}, last_changed: since, last_updated: since };
      this._shown = answer.revision;
      await this._show(answer.card);
      this._update();
    } else {
      this._error(error?.message ?? String(error));
      this._retryLater();
    }
  }

  async _show(config) {
    this._config = config;
    const { createCardElement } = await window.loadCardHelpers();
    if (config !== this._config) return;
    if (!customElements.get(TAG)) {
      this._error(`${TAG} is not loaded. Install it from the Marketplace or HACS, then reload the page.`);
      this._config = config;
      customElements.whenDefined(TAG).then(() => config === this._config && this._show(config));
      return;
    }
    const card = createCardElement(config);
    this._card = card;
    this._feed();
    card.addEventListener("ll-rebuild", (ev) => { ev.stopPropagation(); if (config === this._config) this._show(config); }, { once: true });
    this.replaceChildren(card);
  }

  _error(message) {
    this._card = this._config = undefined;
    const box = document.createElement("ha-card");
    box.setAttribute("role", "alert");
    box.style.padding = "16px";
    box.textContent = `cronchart ${this._chart}: ${message}`;
    this.replaceChildren(box);
  }

  getCardSize() { return this._card?.getCardSize?.() ?? 4; }

  static getStubConfig() { return { chart: "" }; }
}

customElements.define("cronchart-card", CronchartCard);
window.customCards = window.customCards || [];
window.customCards.push({ type: "cronchart-card", name: "Cronchart", description: "Chart stored by the cronchart integration" });
