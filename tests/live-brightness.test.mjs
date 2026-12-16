import assert from "node:assert/strict";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";

// Exercise the card's public lifecycle and input events without a browser or radio.
const elements = new Map();
globalThis.window = {};
globalThis.customElements = {
  define: (name, card) => elements.set(name, card),
  get: (name) => elements.get(name),
};
globalThis.HTMLElement = class {
  isConnected = true;
  attachShadow() {
    const nodes = {};
    return this.shadowRoot = { querySelector: key => nodes[key] ??= {} };
  }
};
await import("../custom_components/neewer_ble/neewer-live-brightness.js");
const Card = elements.get("neewer-live-brightness");

function setup(callService) {
  const calls = [];
  const card = new Card();
  const api = {
    entities: { "light.test": { platform: "neewer_ble" } },
    states: { "light.test": { state: "on", attributes: { brightness: 51 } } },
    callService: async (domain, service, data) => {
      calls.push({ domain, service, ...data });
      await callService?.();
    },
  };
  card.setConfig(Card.getStubConfig(api));
  card.hass = api;
  const slider = card.shadowRoot.querySelector("input");
  return { card, calls, api, slider, drag: value => {
    slider.value = value;
    slider.oninput();
  }};
}

test("drag sends intermediate values before release and always finishes at the target", async () => {
  const { calls, slider, drag, card, api } = setup();
  assert.equal(slider.value, 20);
  assert.equal(calls.length, 0);
  drag(25);
  assert.deepEqual(calls[0], {
    domain: "light", service: "turn_on", entity_id: "light.test",
    brightness_pct: 25, transition: 0,
  });
  await sleep(5);
  drag(35);
  drag(45);
  card.hass = api;
  assert.equal(slider.value, 45);
  await sleep(125);
  assert.deepEqual(calls.map(c => c.brightness_pct), [25, 45]);
  drag(75);
  slider.onchange();
  await sleep(125);
  assert.deepEqual(calls.map(c => c.brightness_pct), [25, 45, 75]);
});

test("slow service calls have one replaceable waiting target", async () => {
  let resume;
  const gate = new Promise(resolve => { resume = resolve; });
  const { calls, drag, slider } = setup(() => gate);
  drag(25);
  for (let i=30; i<=80; i++) drag(i);
  slider.onchange();
  assert.equal(calls.length, 1);
  resume();
  await sleep(0);
  assert.deepEqual(calls.map(c => c.brightness_pct), [25, 80]);
});

test("detach discards pending writes and unavailable entities cannot be controlled", async () => {
  const { calls, drag, card, api } = setup();
  drag(10);
  drag(60);
  card.disconnectedCallback();
  await sleep(125);
  assert.equal(calls.length, 1);
  api.states["light.test"].state = "unavailable";
  card.hass = api;
  drag(65);
  assert.equal(calls.length, 1);
  assert.throws(() => card.setConfig({entity:"light.all"}));
  assert.throws(() => card.setConfig({entity:"switch.example"}));
});

test("release does not duplicate a completed write and errors remain visible", async () => {
  const { calls, slider, drag, card } = setup();
  drag(80);
  await sleep(0);
  slider.onchange();
  await sleep(120);
  assert.equal(calls.length, 1);
  card.api.language = "de";
  card.api.callService = async () => { throw Error("offline"); };
  card.hass = card.api;
  drag(50);
  slider.onchange();
  await sleep(0);
  assert.match(card.shadowRoot.querySelector("[role=alert]").textContent, /Helligkeit/);
});

test("the card prefers migrated lights and keeps explicit legacy targets", () => {
  const api = {
    entities: { "light.old": { platform: "neewer_ble" }, "light.new": { platform: "neewer_ble_extended" } },
    states: { "light.old": {}, "light.new": {} },
  };
  assert.deepEqual(Card.getStubConfig(api), { entity: "light.new" });
  delete api.states["light.new"];
  assert.deepEqual(Card.getStubConfig(api), { entity: "light.old" });
});
