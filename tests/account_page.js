// The account server's sign-in page (account.html, i18n.js, account-page.js) in node: the real HTML in a small stand-in
// for the DOM, a server that answers from `answers`, and a clock the test moves. tests/test_account_page_js.py runs its
// scripts after this file.
const fs = require("fs"), path = require("path"), vm = require("vm");
const STATIC = path.join(__dirname, "..", "alice", "app", "static");
const VOID = new Set(["meta", "link", "input", "img", "br"]);
class Node_ {
  constructor(tag, attrs = {}) {
    Object.assign(this, { tagName: tag, attrs, children: [], text: "", parent: null, listeners: [], value: "", hidden: "hidden" in attrs, disabled: false, dataset: {} });
    for (const [k, v] of Object.entries(attrs)) if (k.startsWith("data-")) this.dataset[k.slice(5).replace(/-(\w)/g, (m, c) => c.toUpperCase())] = v;
    this.id = attrs.id || "";
    this.style = { setProperty: (k, v) => { this.style[k] = v; } };
  }
  set textContent(v) { this.text = String(v); this.children = []; }
  get textContent() { return this.text + this.children.map((c) => (typeof c === "string" ? c : c.textContent)).join(""); }
  get lang() { return this.attrs.lang; }
  set href(v) { this.attrs.href = v; }
  get href() { return this.attrs.href; }
  append(...n) { for (const c of n) { if (typeof c !== "string") c.parent = this; this.children.push(c); } }
  replaceChildren(...n) { this.text = ""; this.children = []; this.append(...n); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f, capture) { this.listeners.push({ t, f, capture: !!capture }); }
  fire(t) {
    let stop = false;
    const e = { type: t, target: this, preventDefault() {}, stopImmediatePropagation() { stop = true; } };
    for (const capture of [true, false]) for (const l of this.listeners) if (l.t === t && l.capture === capture && !stop) l.f(e);
  }
  *all() { yield this; for (const c of this.children) if (typeof c !== "string") yield* c.all(); }
  querySelector(q) { return this.querySelectorAll(q)[0] || null; }
  querySelectorAll(q) {
    const parts = q.split(" ");
    const is = (n, p) => (p[0] === "[" ? p.slice(1, -1) in n.attrs : n.tagName === p);
    return [...this.all()].filter((n) => {
      if (n === this || !is(n, parts[parts.length - 1])) return false;
      let up = n.parent;
      for (const p of parts.slice(0, -1).reverse()) { while (up && !is(up, p)) up = up.parent; if (!up) return false; }
      return true;
    });
  }
  focus() { doc.activeElement = this; }
}
function parse(html) {
  const top = new Node_("top");
  let at = top;
  for (const m of html.matchAll(/<!--.*?-->|<!doctype[^>]*>|<(\/?)([a-z0-9]+)((?:\s+[\w-]+(?:="[^"]*")?)*)\s*>|([^<]+)/gis)) {
    if (m[4]) { if (m[4].trim()) at.append(m[4].trim()); continue; }
    if (!m[2]) continue;
    const tag = m[2].toLowerCase();
    if (m[1]) { while (at.tagName !== tag) at = at.parent; at = at.parent; continue; }
    const attrs = {};
    for (const a of m[3].matchAll(/([\w-]+)(?:="([^"]*)")?/g)) attrs[a[1]] = a[2] || "";
    const n = new Node_(tag, attrs);
    at.append(n);
    if (!VOID.has(tag)) at = n;
  }
  return top;
}
const top_ = parse(fs.readFileSync(path.join(STATIC, "account.html"), "utf8").replace(/\r\n/g, "\n"));
const ready = [];
const doc = {
  documentElement: top_.querySelector("html"), activeElement: null,
  getElementById: (id) => [...top_.all()].find((n) => n.id === id) || null,
  querySelectorAll: (q) => top_.querySelectorAll(q),
  createElement: (t) => new Node_(t), createElementNS: (_ns, t) => new Node_(t),
  addEventListener: (t, f) => ready.push(f),
};
const $ = doc.getElementById;
let now = 1e12, timers = [], offline = false;
const answers = {}, calls = [], went = [];
const place = { hash: "#LINK", get href() { return went[went.length - 1] || ""; }, set href(v) { went.push(v); } };
class FakeDate extends Date { static now() { return now; } }
const ctx = {
  console, document: doc, location: place, navigator: { credentials: {} }, Date: FakeDate, JSON, Math, Object, Promise, Error,
  AbortController, addEventListener: (t, f) => { ctx["on_" + t] = f; },
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  setTimeout: (f, ms) => { timers.push({ at: now + ms, f }); return timers[timers.length - 1]; },
  clearTimeout: (t) => { timers = timers.filter((x) => x !== t); },
  // an answer is a body (200), or [status, body]; a list of answers under { next: [...] } is used up one by one
  fetch: async (url, o) => {
    if (offline) throw new TypeError("network");
    const action = url.replace("/account/v1/link/", ""), body = JSON.parse(o.body);
    if (o.method !== "POST" || body.link !== place.hash.slice(1)) throw new Error("a request without its link");
    calls.push([action, body]);
    let a = answers[action];
    if (a && a.next instanceof Array) a = a.next.length > 1 ? a.next.shift() : a.next[0];
    if (a === undefined) a = [500, {}];
    const [status, data] = Array.isArray(a) ? a : [200, a];
    return { ok: status < 300, status, json: async () => JSON.parse(JSON.stringify(data)) };
  },
};
ctx.window = ctx;
vm.createContext(ctx);
const flush = async () => { for (let i = 0; i < 60; i++) await null; };
async function tick(ms) {
  const end = now + ms;
  for (;;) {
    await flush();
    const t = timers.filter((x) => x.at <= end).sort((a, b) => a.at - b.at)[0];
    if (!t) break;
    timers = timers.filter((x) => x !== t);
    now = t.at;
    t.f();
  }
  now = end;
  await flush();
}
// a browser with (or without) passkeys
function passkeys(credential, autofill) {
  ctx.PublicKeyCredential = { parseCreationOptionsFromJSON: (o) => ({ made: o }), parseRequestOptionsFromJSON: (o) => ({ asked: o }) };
  ctx.PublicKeyCredential.isConditionalMediationAvailable = async () => !!autofill;
  const give = (kind) => async (o) => { calls.push(["browser " + kind, o]); if (!credential) throw new Error("NotAllowedError"); return { toJSON: () => credential }; };
  ctx.navigator.credentials = { create: give("create"), get: give("get") };
}
async function load() {
  for (const f of ["i18n.js", "account-page.js"]) vm.runInContext(fs.readFileSync(path.join(STATIC, f), "utf8").replace(/\r\n/g, "\n"), ctx, { filename: f });
  answers.picked = answers.picked || { picked: false };
  for (const f of ready) f();
  await flush();
}
const view = () => { const v = doc.querySelectorAll("section").filter((s) => !s.hidden); if (v.length > 1) throw new Error("two views at once"); return v.length ? v[0].id.slice(2) : ""; };
const seen = (n = top_.querySelector("main")) => (n.hidden ? "" : n.text + " " + n.children.map((c) => (typeof c === "string" ? c : seen(c))).join(" "));
const press = async (id) => { const n = $(id); if (n.hidden || n.disabled) throw new Error(id + " can't be pressed"); n.fire(n.tagName === "form" ? "submit" : "click"); await flush(); };
const back = async (from) => { const b = [...$("v-" + from).all()].find((n) => n.dataset.to); b.fire("click"); await flush(); };
const eq = (a, b) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error(JSON.stringify(a) + " is not " + JSON.stringify(b)); };
const has = (...words) => { const s = seen().replace(/\s+/g, " "); for (const w of words) if (!s.includes(w)) throw new Error("not on the page: " + w + "\n" + s); };
const hasNot = (...words) => { const s = seen().replace(/\s+/g, " "); for (const w of words) if (s.includes(w)) throw new Error("should not be on the page: " + w + "\n" + s); };
const sent = (action) => calls.filter((c) => c[0] === action).map((c) => c[1]);
const OPEN = { mode: "signin", google: true, email: true, passkey: true, password: true, signup: "open", invites: false, notice: false, logo: "", error: "" };
const DONE = { next: "done", code: "ABCD-EFGH", back: "http://127.0.0.1:5123/account/linked?link=LINK&code=ABCDEFGH" };
