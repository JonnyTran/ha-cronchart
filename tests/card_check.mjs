import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

let Card;
const timers = new Map();
let timerId = 0;
let resize;
class HTMLElement {
  isConnected = true;
  style = {};
  replaceChildren(child) { this.child = child; }
}
const element = () => ({ style: {}, setAttribute() {}, addEventListener() {} });
const defined = new Set(["apexcharts-card"]);
const window = { loadCardHelpers: async () => ({ createCardElement: (config) => ({ ...element(), config }) }) };
new Function("HTMLElement", "customElements", "window", "document", "setTimeout", "clearTimeout", "ResizeObserver",
  readFileSync(new URL("../custom_components/cronchart/cronchart-card.js", import.meta.url), "utf8"))(
  HTMLElement,
  { define: (_, c) => { Card = c; }, get: (t) => defined.has(t), whenDefined: () => new Promise(() => {}) },
  window,
  { createElement: element },
  (fn, ms) => { timers.set(++timerId, { fn, ms }); return timerId; },
  (id) => timers.delete(id),
  class { constructor(fn) { resize = (width) => fn([{ contentRect: { width } }]); } observe() {} disconnect() {} },
);

const tick = () => new Promise((r) => setImmediate(r));
const calls = [];
const hass = (revision) => ({
  states: { "sensor.x": { attributes: revision === undefined ? {} : { revision } } },
  callWS: (msg) => new Promise((resolve, reject) => calls.push({ msg, resolve, reject })),
});
const answer = async (revision, i = calls.length - 1) => {
  calls[i].resolve({ entity: "sensor.x", revision, card: { revision } });
  await tick();
};
const fail = async (message) => { calls.at(-1).reject({ message }); await tick(); };
const fire = async () => {
  const [[id, timer]] = timers;
  timers.delete(id);
  timer.fn();
  await tick();
  return timer.ms;
};

const card = new Card();
card.hass = hass("a");
assert.equal(calls.length, 0, "nothing before setConfig");
card.setConfig({ chart: "one" });
card.hass = hass("a");
card.hass = hass("b");
assert.equal(calls.length, 1, "one request in flight");
await answer("b");
assert.equal(calls.length, 1);
assert.equal(card.child.config.revision, "b");
card.hass = { ...hass("b"), states: {} };
assert.equal(card.child.hass.states["sensor.x"].state, "unavailable", "a sensor without a state still draws");
card.hass = hass("b");
assert.equal(card.child.hass.states["sensor.x"].state, undefined);

for (const revision of [undefined, "b", undefined]) card.hass = hass(revision);
assert.equal(calls.length, 1, "a missing revision never reloads");
card.hass = hass("c");
card.hass = hass("c");
assert.equal(calls.length, 2, "a new revision reloads once");
await fail("<img src=x>");
assert.equal(card.child.textContent, "cronchart one: <img src=x>");
for (let i = 0; i < 20; i++) card.hass = hass("c");
assert.equal(calls.length, 2, "a failure is not retried on hass updates");
const delays = [await fire()];
assert.equal(calls.length, 3);
for (let i = 0; i < 5; i++) { await fail("x"); delays.push(await fire()); }
assert.deepEqual(delays, [2000, 5000, 15000, 60000, 60000, 60000]);
await answer("c");
assert.equal(timers.size, 0);
assert.equal(card.child.config.revision, "c");

let count = calls.length;
card.hass = hass("d");
await answer("e");
card.hass = hass("d");
assert.equal(calls.length, count + 1);
card.hass = hass("e");
card.hass = hass("d");
assert.equal(calls.length, count + 2);
await answer("d");

count = calls.length;
card.setConfig({ chart: "two" });
card.setConfig({ chart: "three" });
assert.equal(calls.length, count + 1, "still one in flight");
await answer("stale");
assert.equal(card.child.config.revision, "d", "stale answer dropped");
assert.equal(calls.at(-1).msg.chart, "three");
await fail("down");
assert.equal(timers.size, 1);
card.isConnected = false;
card.disconnectedCallback();
assert.equal(timers.size, 0, "disconnect stops the timer");
card.isConnected = true;
card.connectedCallback();
assert.equal(timers.size, 1);

await fire();
const wide = { header: { show: true, title: "long" }, list: [1, 2] };
calls.at(-1).resolve({ entity: "sensor.x", revision: "d", card: { ...wide, responsive: [
  { breakpoint: 300, options: { header: { title: "tiny" } } },
  { breakpoint: 480, options: { header: { title: "short" }, list: [3] } },
] } });
await tick();
assert.deepEqual(card.child.config, wide, "an unknown width changes nothing");
const at = async (width) => { const before = card.child; resize(width); await tick(); return [card.child.config.header.title, card.child !== before]; };
assert.deepEqual(await at(900), ["long", false]);
assert.deepEqual(await at(479), ["short", true]);
assert.deepEqual(card.child.config, { header: { show: true, title: "short" }, list: [3] });
assert.deepEqual(await at(470), ["short", false], "no redraw within a range");
assert.deepEqual(await at(200), ["tiny", true], "the narrowest wins");
assert.deepEqual(await at(485), ["short", true], "a few pixels do not flip it back");
assert.deepEqual(await at(500), ["long", true]);

defined.clear();
card.setConfig({ chart: "four" });
await answer("f");
assert.match(card.child.textContent, /apexcharts-card is not loaded/);
