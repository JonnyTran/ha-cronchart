class CronchartCard extends HTMLElement {
  setConfig(config) {
    if (!config.chart) throw new Error("cronchart-card: 'chart' is required");
    this._chart = config.chart;
    this._entity = undefined;
    if (this._hass) this._load();
  }
  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (this._card) this._card.hass = hass;
    const revision = this._entity && hass.states[this._entity]?.attributes.revision;
    if (first || (this._entity && revision !== this._revision)) this._load();
  }
  async _load() {
    const chart = this._chart;
    try {
      const { entity, revision, card } = await this._hass.callWS({ type: "cronchart/card", chart });
      if (chart !== this._chart) return;
      this._entity = entity;
      this._revision = revision;
      await this._show(card);
    } catch (err) {
      await this._show({ type: "markdown", content: `**cronchart** \`${chart}\`: ${err.message}` });
    }
  }
  async _show(config) {
    const { createCardElement } = await window.loadCardHelpers();
    const card = createCardElement(config);
    card.hass = this._hass;
    card.addEventListener("ll-rebuild", (ev) => { ev.stopPropagation(); this._show(config); }, { once: true });
    this._card = card;
    this.replaceChildren(card);
  }
  getCardSize() { return this._card?.getCardSize?.() ?? 4; }
  static getStubConfig() { return { chart: "" }; }
}
customElements.define("cronchart-card", CronchartCard);
