"use strict";
// The phone's outbox (alice/app/static/backend.js makeOutbox), run by tests/test_phone_outbox.py: node, no browser.
// Time is a fake clock: timers are collected and fired by hand, so the backoff is checked without waiting.
const assert = require("node:assert/strict");
const path = require("node:path");
const B = require(path.join(__dirname, "..", "..", "alice", "app", "static", "backend.js"));

function clock() {
  const q = [];
  let id = 0;
  return {
    set: (f, ms) => { q.push({ id: ++id, f, ms }); return id; },
    clear: (t) => { const i = q.findIndex((x) => x.id === t); if (i >= 0) q.splice(i, 1); },
    q,
    async fire() { const t = q.shift(); if (t) await t.f(); return t; },
  };
}
const memory = (start) => { const s = { items: start || [], saves: 0 }; return Object.assign(s, {
  load: () => s.items.slice(), save: (x) => { s.items = x.slice(); s.saves++; } }); };
const settle = () => new Promise((r) => setImmediate(r));
async function idle(box) { await settle(); await box.kick(); await settle(); }

const tests = {
  async "sends in the order written, once each"() {
    const sent = [], t = clock();
    const box = B.makeOutbox({ store: memory(), timers: t, send: async (i) => { sent.push(i.id); return { ok: true }; } });
    await box.add({ id: "a", text: "1" }); await box.add({ id: "b", text: "2" }); await box.add({ id: "c", text: "3" });
    await box.kick(); await box.kick();
    assert.deepEqual(sent, ["a", "b", "c"]);
    assert.equal(box.pending, 0);
  },
  async "the same client_message_id is queued once"() {
    const sent = [];
    const box = B.makeOutbox({ store: memory(), timers: clock(), send: async (i) => { sent.push(i.id); return { ok: true }; } });
    await box.add({ id: "a", text: "1" }); await box.add({ id: "a", text: "1" });
    assert.equal((await box.list()).length, 1);
    await box.kick();
    assert.deepEqual(sent, ["a"]);
  },
  async "cancel removes a waiting message and it is never sent"() {
    const sent = [], t = clock();
    const box = B.makeOutbox({ store: memory(), timers: t, send: async (i) => { sent.push(i.id); return { down: true }; } });
    await box.add({ id: "a", text: "1" }); await box.add({ id: "b", text: "2" });
    assert.equal(await box.cancel("a"), true);
    assert.equal(await box.cancel("a"), false);
    assert.deepEqual((await box.list()).map((i) => i.id), ["b"]);
    await box.kick();
    assert.ok(!sent.includes("a"));
  },
  async "a message being sent can't be cancelled"() {
    let release;
    const box = B.makeOutbox({ store: memory(), timers: clock(), send: () => new Promise((r) => { release = () => r({ ok: true }); }) });
    await box.add({ id: "a", text: "1" });
    const done = box.kick();
    await settle();
    assert.equal(await box.cancel("a"), false);
    release(); await done;
    assert.equal(box.pending, 0);
  },
  async "an unreachable backend keeps the order: the first stays first, nothing overtakes it"() {
    const tried = [], t = clock();
    let up = false;
    const box = B.makeOutbox({ store: memory(), timers: t, send: async (i) => { tried.push(i.id); return up ? { ok: true } : { down: true }; } });
    await box.add({ id: "a", text: "1" }); await box.add({ id: "b", text: "2" });
    await box.kick();
    assert.deepEqual(tried, ["a"]);  // b was not tried while a waits
    up = true;
    await box.kick(); await box.kick();
    assert.deepEqual(tried, ["a", "a", "b"]);
    assert.equal(box.pending, 0);
  },
  async "a send that throws counts as unreachable, not lost"() {
    let n = 0;
    const box = B.makeOutbox({ store: memory(), timers: clock(), send: async () => { if (n++ === 0) throw new TypeError("network"); return { ok: true }; } });
    await box.add({ id: "a", text: "1" });
    await box.kick();
    assert.equal(box.pending, 1);
    await box.kick();
    assert.equal(box.pending, 0);
  },
  async "backoff doubles from the base up to five minutes, and resets after a delivery"() {
    const t = clock();
    let up = false;
    const box = B.makeOutbox({ store: memory(), timers: t, base: 2000, max: 300000, send: async () => (up ? { ok: true } : { down: true }) });
    await box.add({ id: "a", text: "1" });
    const waits = [];
    for (let i = 0; i < 10; i++) { const w = t.q.at(-1); waits.push(w.ms); await t.fire(); await settle(); }
    assert.deepEqual(waits.slice(0, 4), [2000, 4000, 8000, 16000]);
    assert.equal(Math.max(...waits), 300000);
    assert.equal(waits.at(-1), 300000);
    up = true;
    await t.fire(); await settle();
    assert.equal(box.pending, 0);
    await box.add({ id: "b", text: "2" });
    assert.equal(t.q.at(-1).ms, 2000);  // starts over
  },
  async "a refusal (4xx) drops the message, tells why, and the next one goes"() {
    const events = [], sent = [];
    const box = B.makeOutbox({ store: memory(), timers: clock(), send: async (i) => {
      sent.push(i.id); return i.id === "a" ? { error: "empty message" } : { ok: true }; } });
    box.listen((e) => events.push(e.type + ":" + (e.item ? e.item.id : e.id) + (e.error ? ":" + e.error : "")));
    await box.add({ id: "a", text: "1" }); await box.add({ id: "b", text: "2" });
    await box.kick();
    assert.deepEqual(sent, ["a", "b"]);
    assert.ok(events.includes("dropped:a:empty message"));
    assert.ok(events.includes("sent:b"));
    assert.equal(box.pending, 0);
  },
  async "the queue survives a restart, in order"() {
    const store = memory();
    const first = B.makeOutbox({ store, timers: clock(), send: async () => ({ down: true }) });
    await first.add({ id: "a", text: "1" }); await first.add({ id: "b", text: "2" });
    const sent = [];
    const second = B.makeOutbox({ store, timers: clock(), send: async (i) => { sent.push(i.id); return { ok: true }; } });
    assert.deepEqual((await second.list()).map((i) => i.id), ["a", "b"]);
    await second.kick(); await second.kick();
    assert.deepEqual(sent, ["a", "b"]);
    assert.deepEqual(store.items, []);
  },
  async "kick while a flush is running doesn't send twice"() {
    const sent = [];
    let release;
    const box = B.makeOutbox({ store: memory(), timers: clock(), send: (i) => new Promise((r) => { sent.push(i.id); release = () => r({ ok: true }); }) });
    await box.add({ id: "a", text: "1" });
    const one = box.kick(), two = box.kick();
    await settle();
    release(); await Promise.all([one, two]);
    assert.deepEqual(sent, ["a"]);
  },
  async "uuid4 is a version 4 uuid and different every time"() {
    const a = B.uuid4(), b = B.uuid4();
    assert.match(a, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    assert.notEqual(a, b);
  },
  async "down means 502, 503 and 504 only"() {
    assert.deepEqual([400, 401, 404, 409, 429, 500, 502, 503, 504].map((s) => B.DOWN(s)), [false, false, false, false, false, false, true, true, true]);
  },
  async "the cloud answers only its own operations"() {
    assert.deepEqual(B.CLOUD_OPS.GET, ["hello", "sessions", "state", "history", "events"]);
    assert.deepEqual(B.CLOUD_OPS.POST, ["new", "resume", "send", "stop", "session/delete"]);
  },
};

(async () => {
  let failed = 0;
  for (const [name, fn] of Object.entries(tests)) {
    try { await fn(); console.log("ok   " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n" + (e && e.stack || e)); }
  }
  process.exit(failed ? 1 : 0);
})();
