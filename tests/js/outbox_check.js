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

const tests = {
  async "a message restored after a restart is tried again on the timer, without a kick"() {
    const sent = [], t = clock();
    let up = false;
    const box = B.makeOutbox({ store: memory([{ id: "a", text: "1", seq: 1 }]), timers: t,
      send: async (i) => { sent.push(i.id); return up ? { ok: true } : { down: true }; } });
    await box.list();  // what the page does when it opens: load the queue, nothing else
    assert.equal(t.q.length, 1);
    await t.fire(); await settle();
    assert.deepEqual(sent, ["a"]);
    assert.equal(t.q.length, 1);  // still down: the next try is planned, with the wait doubled
    assert.ok(t.q[0].ms > 2000);
    up = true;
    await t.fire(); await settle();
    assert.deepEqual(sent, ["a", "a"]);
    assert.equal(box.pending, 0);
    assert.equal(t.q.length, 0);
  },
  async "an empty restored queue plans no timer"() {
    const t = clock();
    const box = B.makeOutbox({ store: memory([{ id: "f", text: "1", seq: 1, failed: "refused" }]), timers: t,
      send: async () => ({ ok: true }) });
    await box.list();
    assert.equal(t.q.length, 0);
  },
  async "a box that could not be read is not taken for an empty one"() {
    const kept = memory([{ id: "a", text: "1", seq: 1 }]), t = clock(), sent = [];
    let broken = true;
    const box = B.makeOutbox({ timers: t, send: async (i) => { sent.push(i.id); return { ok: true }; },
      store: { load: () => { if (broken) throw new Error("no database"); return kept.load(); }, save: kept.save } });
    await assert.rejects(box.add({ id: "b", text: "2" }));
    assert.deepEqual(kept.items.map((i) => i.id), ["a"]);
    broken = false;
    await box.add({ id: "b", text: "2" });
    assert.deepEqual(kept.items.map((i) => i.id), ["a", "b"]);
    await box.kick();
    assert.deepEqual(sent, ["a", "b"]);
  },
  async "a message written after its new chat was made goes to that chat too"() {
    const sent = [];
    let release;
    const box = B.makeOutbox({ store: memory(), timers: clock(), send: async (i) => {
      if (!i.sid) await box.bindDraft(i.draftId, "chat" + sent.length);  // as deliver() does: /api/new, then /api/send
      sent.push([i.id, i.sid]);
      if (i.id === "a") await new Promise((r) => { release = r; });
      return { ok: true };
    } });
    await box.add({ id: "a", text: "1", draftId: "d" });
    const done = box.kick();
    await settle(); await settle();
    await box.add({ id: "b", text: "2", draftId: "d" });
    release(); await done;
    assert.deepEqual(sent, [["a", "chat0"], ["b", "chat0"]]);
  },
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
  async "a refusal keeps the text as failed, tells why, and the next one goes (#1274)"() {
    const events = [], sent = [], store = memory();
    const box = B.makeOutbox({ store, timers: clock(), send: async (i) => {
      sent.push(i.id); return i.id === "a" ? { error: "empty message" } : { ok: true }; } });
    box.listen((e) => events.push(e.type + ":" + (e.item ? e.item.id : e.id) + (e.error ? ":" + e.error : "")));
    await box.add({ id: "a", text: "1" }); await box.add({ id: "b", text: "2" });
    await box.kick();
    assert.deepEqual(sent, ["a", "b"]);
    assert.ok(events.includes("failed:a:empty message"));
    assert.ok(events.includes("sent:b"));
    assert.equal(box.pending, 0);  // nothing waits on the backend
    const left = await box.list();
    assert.deepEqual(left.map((i) => [i.id, i.text, i.failed]), [["a", "1", "empty message"]]);
    assert.deepEqual(store.items.map((i) => i.id), ["a"]);  // kept on the phone, across a restart too
    await box.kick();
    assert.deepEqual(sent, ["a", "b"]);  // a failed one is not retried by itself
  },
  async "a failed message goes again on retry, or away on cancel"() {
    const sent = [];
    let refuse = true;
    const box = B.makeOutbox({ store: memory(), timers: clock(), send: async (i) => {
      sent.push(i.id); return refuse ? { error: "no" } : { ok: true }; } });
    await box.add({ id: "a", text: "1" }); await box.add({ id: "b", text: "2" });
    await box.kick();
    refuse = false;
    assert.equal(await box.retry("a"), true);
    await settle(); await box.kick();
    assert.deepEqual(sent, ["a", "b", "a"]);
    assert.deepEqual((await box.list()).map((i) => i.id), ["b"]);
    assert.equal(await box.retry("nope"), false);
    assert.equal(await box.cancel("b"), true);
    assert.equal((await box.list()).length, 0);
  },
  async "the issue's repro: 401, 409 and 500 keep the message and back off (#1274)"() {
    for (const status of [401, 409, 500]) {
      const t = clock(), store = memory();
      const box = B.makeOutbox({ store, timers: t, send: async () => B.sendResult(status, { ok: false, error: "x" }) });
      await box.add({ id: "a", text: "written offline" }); await box.kick();
      assert.equal(store.items.length, 1, "stored after HTTP " + status);
      assert.equal(box.pending, 1, "pending after HTTP " + status);
      assert.equal(t.q.length, 1, "a retry timer after HTTP " + status);
    }
  },
  async "which answers wait and which refuse"() {
    const r = (s, b) => B.sendResult(s, b || { ok: false, error: "e" });
    for (const s of [408, 429, 500, 502, 503, 504]) assert.equal(r(s).down, true, String(s));
    assert.deepEqual([401, 403].map((s) => r(s).why), ["auth", "auth"]);
    assert.equal(r(409).why, "busy");
    assert.deepEqual(r(409, { ok: false, error: "used", code: "id_reused" }), { error: "used" });
    for (const s of [400, 404, 413]) assert.deepEqual(r(s), { error: "e" }, String(s));
    assert.equal(B.sendResult(400, null).error, "HTTP 400");
  },
  async "a PC that stays busy turns into a failed message, kept for the user"() {
    const t = clock(), events = [];
    const box = B.makeOutbox({ store: memory(), timers: t, busyTries: 3, send: async () => ({ down: true, why: "busy", error: "ALICE is running right now" }) });
    box.listen((e) => events.push(e.type));
    await box.add({ id: "a", text: "1" });
    await box.kick(); await t.fire(); await settle();
    assert.equal(box.pending, 1);
    await t.fire(); await settle();
    const left = await box.list();
    assert.equal(left.length, 1);
    assert.equal(left[0].failed, "ALICE is running right now");
    assert.ok(events.includes("failed"));
  },
  async "signed out: it waits, says so once, and goes after sign-in"() {
    const t = clock(), events = [];
    let signedIn = false;
    const box = B.makeOutbox({ store: memory(), timers: t, send: async () => (signedIn ? { ok: true } : { down: true, why: "auth" }) });
    box.listen((e) => events.push(e.type + ":" + (e.why || "")));
    await box.add({ id: "a", text: "1" });
    await box.kick(); await t.fire(); await settle(); await t.fire(); await settle();
    assert.equal(events.filter((e) => e === "waiting:auth").length, 1);
    assert.equal(box.pending, 1);
    signedIn = true;
    await box.kick();
    assert.equal(box.pending, 0);
  },
  async "a storage failure is surfaced and never claims the message was queued (#1287)"() {
    const events = [], store = { load: () => [], save: () => { throw new Error("storage full"); } };
    const box = B.makeOutbox({ store, timers: clock(), send: async () => ({ down: true }) });
    box.listen((e) => events.push(e.type));
    await assert.rejects(box.add({ id: "a", text: "only copy" }), /storage full/);
    assert.deepEqual(await box.list(), []);
    assert.ok(!events.includes("queued"));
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
    assert.deepEqual(B.CLOUD_OPS.GET, ["hello", "sessions", "state", "history", "events", "models"]);
    assert.deepEqual(B.CLOUD_OPS.POST, ["new", "resume", "send", "stop", "upload", "session/delete", "model", "here", "report"]);
  },
};

(async () => {
  let failed = 0;
  for (const [name, fn] of Object.entries(tests)) {
    try { await fn(); console.log("ok   " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n" + (e && e.stack || e)); }
  }
  process.exit(failed ? 1 : 0);
})();
