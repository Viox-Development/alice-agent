// The bar's whole page (live.html, window-api.js, live.js) in node: a small stand-in for the DOM without layout, a server
// that answers from `reply`, and a clock the test moves. tests/test_live_page.py runs its scripts after this file.
const fs = require("fs"), path = require("path"), vm = require("vm");
const STATIC = path.join(__dirname, "..", "alice", "app", "static");
class Node_ {
  constructor(tag) {
    Object.assign(this, { tagName: tag, children: [], dataset: {}, attrs: {}, hidden: false, listeners: {}, value: "", disabled: false,
      text: "", scrollHeight: 0, offsetLeft: 0, offsetTop: 0, offsetWidth: 0, offsetHeight: 0, className: "" });
    this.style = { setProperty(k, v) { this[k] = v; }, removeProperty(k) { delete this[k]; } };
    this.classList = { add: (c) => { this.className += " " + c; }, toggle() {}, contains: (c) => this.className.split(" ").includes(c) };
  }
  set textContent(v) { this.text = String(v); this.children = []; }
  get textContent() { return this.text + this.children.map((c) => c.textContent).join(" "); }
  set innerHTML(v) { this.textContent = String(v).split("<").map((p, i) => (i ? p.slice(p.indexOf(">") + 1) : p)).join(""); }  // the words
  append(...n) { this.children.push(...n); for (const c of n) c.parent = this; }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this); }
  cloneNode() { const n = new Node_(this.tagName); n.hidden = this.hidden; n.text = this.textContent; return n; }
  replaceChildren(...n) { this.text = ""; this.children = n; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  fire(t, e = {}) { for (const f of this.listeners[t] || []) f({ type: t, target: this, preventDefault() {}, ...e }); }
  click() { if (!this.disabled) this.fire("click"); }
  contains(n) { return n === this || this.children.some((c) => c.contains(n)); }
  matches() { return false; }
  getBoundingClientRect() { return { height: parseFloat(this.style.height) || 0 }; }
  focus() { doc.activeElement = this; }
  blur() { doc.activeElement = null; }
}
const html = fs.readFileSync(path.join(STATIC, "live.html"), "utf8"), $ = {};
for (const m of html.matchAll(/<([a-z0-9]+)([^>]*)\bid="([^"]+)"([^>]*)>/gi)) {
  $[m[3]] = new Node_(m[1]);
  $[m[3]].hidden = /\bhidden\b/.test((m[2] + m[4]).replace(/"[^"]*"/g, ""));
}
const doc = new Node_("document"), win = new Node_("window");
doc.documentElement = new Node_("html");
doc.querySelector = (s) => (s.startsWith("meta") ? { content: "token" } : $[s.slice(1)] || null);
doc.createElement = (t) => new Node_(t);
win.innerHeight = 72;

let now = 0, timers = [], last = 0;
const later = (f, ms, every) => { timers.push({ id: ++last, at: now + (ms || 0), f, every }); return last; };
const settle = async () => { for (let i = 0; i < 25; i++) await new Promise((r) => setImmediate(r)); };
async function wait(ms) {
  const end = now + ms;
  await settle();
  for (;;) {
    const t = timers.filter((x) => x.at <= end).sort((a, b) => a.at - b.at || a.id - b.id)[0];
    if (!t) break;
    now = Math.max(now, t.at);
    if (t.every) t.at = now + t.every; else timers = timers.filter((x) => x !== t);
    t.f();
    await settle();
  }
  now = end;
}
const state = { ok: true, sid: "alice-live", mode: "drive", busy: false, privacy_seen: true, one: true, one_key: true };
const posts = [], asked = [];  // what the page sent; what it asked of its window
let reply = (_path, _body) => ({ ok: true }), down = false;
const windowSays = {};  // what its window answers
const windowApi = new Proxy({}, { get: (_t, k) => (...a) => { asked.push([k, ...a]); return windowSays[k] ? windowSays[k](...a) : undefined; } });
Object.assign(win, { pywebview: { api: windowApi } });
const ctx = {
  document: doc, window: win, console, performance: { now: () => now }, location: { search: "?win=1" }, Blob, btoa, URLSearchParams,
  Date: class extends Date { static now() { return now; } },
  setTimeout: (f, ms) => later(f, ms), setInterval: (f, ms) => later(f, ms, ms),
  clearTimeout: (id) => { timers = timers.filter((x) => x.id !== id); }, clearInterval: (id) => { timers = timers.filter((x) => x.id !== id); },
  requestAnimationFrame: (f) => later(f, 5), cancelAnimationFrame: (id) => { timers = timers.filter((x) => x.id !== id); },
  EventSource: class { constructor() { ctx.events = this; } close() {} },
  _: (s, a) => s.replace(/\{(\w+)\}/g, (m, k) => (a && k in a ? a[k] : m)), i18nApply() {},
  marked: { parse: (t) => t }, DOMPurify: { sanitize: (t) => t }, getComputedStyle: () => ({ borderTopLeftRadius: "0" }),
  navigator: { mediaDevices: { getUserMedia: async () => { throw Object.assign(new Error("no"), { name: "NotAllowedError" }); } } },
  fetch: async (p, o) => {
    if (down) throw new TypeError("Failed to fetch");
    const body = o.body ? JSON.parse(o.body) : null;
    if (body) posts.push([p, body]);
    return { status: 200, json: async () => (p.startsWith("/api/live/state") ? { ...state } : reply(p, body)) };
  },
};
ctx.globalThis = ctx;
vm.createContext(ctx);
for (const f of ["window-api.js", "attach.js", "live.js"]) vm.runInContext(fs.readFileSync(path.join(STATIC, f), "utf8"), ctx);
const L = win.LIVE.live, send = (ev) => win.LIVE.handlers[ev.type](ev);
const key = (t, k) => doc.fire(t, k);
const line = () => ($.status.hidden ? "" : $.status.textContent);
const card = () => ($.card.hidden ? null : $.reply.hidden ? "" : $.reply.textContent);
const out = (o) => { console.log(JSON.stringify(o)); process.exit(0); };
void [wait, L, send, key, line, card, out];  // for the test's script
