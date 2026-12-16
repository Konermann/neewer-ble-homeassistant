// A standalone Lovelace card. No listeners on Home Assistant's own controls.
const tag = "neewer-live-brightness";
const interval = 100;

class NeewerLiveBrightness extends HTMLElement {
  static getStubConfig(hass) {
    const lights = Object.keys(hass.states).filter((id) => id.startsWith("light."));
    const first = (domain) => lights.find((id) => hass.entities?.[id]?.platform === domain);
    const lamp = first("neewer_ble_extended") || first("neewer_ble");
    return { entity: lamp || "light.neewer" };
  }

  constructor() {
    super();
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <style>
        ha-card { display: block; padding: 16px 18px 10px; }
        label { display: flex; align-items: center; gap: 12px; font-weight: 500; }
        ha-icon { color: var(--state-light-active-color, #e5a528); }
        span { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        output { font-variant-numeric: tabular-nums; color: var(--secondary-text-color); }
        input { width: 100%; height: 44px; margin: 4px 0 0; cursor: pointer;
                accent-color: var(--primary-color); touch-action: pan-y; }
        input:disabled { cursor: default; }
        [role=alert] { color: var(--error-color); padding-bottom: 6px; }
        [role=alert]:empty { display: none; }
      </style>
      <ha-card>
        <label for="level">
          <ha-icon icon="mdi:brightness-6"></ha-icon>
          <span></span><output for="level"></output>
        </label>
        <input id="level" type="range" min="1" max="100" step="1" disabled>
        <div role="alert"></div>
      </ha-card>`;
    this.slider = root.querySelector("input");
    this.titleNode = root.querySelector("span");
    this.level = root.querySelector("output");
    this.error = root.querySelector("[role=alert]");
    this.slider.oninput = () => this.queue(false);
    this.slider.onchange = () => this.queue(true);
  }

  setConfig(config) {
    if (!/^light\.[a-z0-9_]+$/.test(config.entity) || config.entity === "light.all") {
      throw new Error("Specify a single light entity");
    }
    this.reset();
    this.config = config;
    this.render();
  }

  connectedCallback() { this.render(); }
  disconnectedCallback() { this.reset(); }
  getCardSize() { return 2; }

  set hass(hass) {
    this.api = hass;
    this.render();
  }

  reset() {
    clearTimeout(this.timer);
    this.run = {};
    this.pending = this.sending = null;
    this.lastInput = null;
    this.next = 0;
    this.error.textContent = "";
  }

  render() {
    if (!this.config || !this.api) return;
    const entity = this.config.entity;
    const lamp = this.api.states[entity];
    this.de = this.api.language?.startsWith("de");
    this.titleNode.textContent = this.config.name || lamp?.attributes.friendly_name || entity;
    this.slider.disabled = !lamp || lamp.state === "unavailable";
    if (this.slider.disabled) {
      this.reset();
      this.level.textContent = this.de ? "Nicht verfügbar" : "Unavailable";
      return;
    }
    if (this.sending != null || this.pending != null || this.lastInput != null) return;
    const value = lamp.state === "on" && lamp.attributes.brightness;
    if (value) {
      this.display(Math.max(1, Math.round(value * 100 / 255)));
    } else {
      this.slider.value = 1;
      this.level.textContent = lamp.state === "off" ? (this.de ? "Aus" : "Off") : "—";
    }
  }

  display(value) {
    this.slider.value = value;
    this.level.textContent = value + "%";
  }

  queue(final) {
    if (this.slider.disabled || !this.isConnected) return;
    const value = Number(this.slider.value);
    const alreadySent = final && this.lastInput === value && this.pending == null;
    this.lastInput = final ? null : value;
    if (alreadySent && !this.error.textContent) return;
    this.display(value);
    this.error.textContent = "";
    // Keep at most one service call in flight and overwrite stale targets.
    this.pending = value === this.sending ? null : value;
    if (final) this.next = 0;
    this.flush();
  }

  async flush() {
    clearTimeout(this.timer);
    if (this.sending != null || this.pending == null || !this.isConnected) return;
    const wait = this.next - performance.now();
    if (wait > 0) {
      this.timer = setTimeout(() => this.flush(), wait);
      return;
    }
    const run = this.run;
    const value = this.pending;
    this.pending = null;
    this.sending = value;
    this.next = performance.now() + interval;
    try {
      await this.api.callService("light", "turn_on", {
        entity_id: this.config.entity, brightness_pct: value, transition: 0,
      });
    } catch {
      if (run === this.run && this.pending == null) {
        this.error.textContent = this.de ? "Helligkeit konnte nicht geändert werden." :
          "Could not change brightness.";
      }
    } finally {
      if (run === this.run) {
        this.sending = null;
        if (this.error.textContent) this.render();
        this.flush();
      }
    }
  }
}

if (!customElements.get(tag)) {
  customElements.define(tag, NeewerLiveBrightness);
  window.customCards ??= [];
  window.customCards.push({
    type: tag, name: "Neewer Live Brightness",
    description: "Adjust brightness while dragging · Helligkeit beim Ziehen ändern",
  });
}
