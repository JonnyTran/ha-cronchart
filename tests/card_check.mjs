import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

let Card;
const timers = new Map();
let timerId = 0;
class HTMLElement {
  isConnected = true;
  replaceChildren(child) { this.child = child; }
}
const element = () => ({ style: {}, setAttribute() {}, addEventListener() {} });
const defined = new Set(["apexcharts-card"]);
const window = { loadCardHelpers: async () => ({ createCardElement: (config) => ({ ...element(), config }) }) };
new Function("HTMLElement", "customElements", "window", "document", "setTimeout", "clearTimeout",
  readFileSync(new URL("../custom_components/cronchart/cronchart-card.js", import.meta.url), "utf8"))(
  HTMLElement,
  { define: (_, c) => { Card = c; }, get: (t) => defined.has(t), whenDefined: () => new Promise(() => {}) },
  window,
  { createElement: element },
  (fn, ms) => { timers.set(++timerId, { fn, ms }); return timerId; },
  (id) => timers.delete(id),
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

defined.clear();
await fire();
await answer("f");
assert.match(card.child.textContent, /apexcharts-card is not loaded/);
