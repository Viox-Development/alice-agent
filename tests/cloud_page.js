// The Cloud and phone page (settings.js's kit, settings-cloud.js) in node: a small stand-in for the DOM without layout,
// a server that answers from `answers`, and a clock the test moves. tests/test_settings_cloud_page.py runs its scripts
// after this file.
const fs = require("fs"), path = require("path"), vm = require("vm");
const STATIC = path.join(__dirname, "..", "alice", "app", "static");
class Node_ {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), children: [], dataset: {}, attrs: {}, hidden: false, listeners: {}, value: "", disabled: false,
      text: "", className: "", parent: null, checked: false, open: false });
    this.style = {};
    this.classList = {
      toggle: (c, on) => { if (on === undefined ? !this.classList.contains(c) : on) this.classList.add(c); else this.classList.remove(c); },
      add: (...c) => { this.className = [...new Set([...this.className.split(" "), ...c])].join(" ").trim(); },
      remove: (...c) => { this.className = this.className.split(" ").filter((x) => !c.includes(x)).join(" "); },
      contains: (c) => this.className.split(" ").includes(c),
    };
  }
  set textContent(v) { this.text = String(v); this.children = []; }
  get textContent() { return [this.text, ...this.children.map((c) => c.textContent)].filter(Boolean).join(" "); }
  append(...n) { for (let c of n) { if (typeof c === "string") { const t = new Node_("#text"); t.text = c; c = t; } if (c.parent) c.remove(); c.parent = this; this.children.push(c); } }
  appendChild(c) { this.append(c); return c; }
  remove() { if (this.parent) { this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null; } }
  replaceWith(n) { const p = this.parent, i = p.children.indexOf(this); this.parent = null; n.parent = p; p.children[i] = n; }
  replaceChildren(...n) { this.text = ""; for (const c of this.children) c.parent = null; this.children = []; this.append(...n); }
  get isConnected() { for (let n = this; n; n = n.parent) if (n === body) return true; return false; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  fire(t, e = {}) { for (let n = this; n; n = n.parent) for (const f of n.listeners[t] || []) f({ type: t, target: this, preventDefault() {}, ...e }); }
  click() { if (this.download) saved.push({ name: this.download, text: this.href.text }); if (!this.disabled) this.fire("click"); }
  matches() { return false; }
  contains(n) { for (; n; n = n.parent) if (n === this) return true; return false; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  focus() {}
  before(n) { const p = this.parent, i = p.children.indexOf(this); n.parent = p; p.children.splice(i, 0, n); }
  after(n) { const p = this.parent, i = p.children.indexOf(this); n.parent = p; p.children.splice(i + 1, 0, n); }
  cloneNode() {
    const n = new Node_(this.tagName);
    Object.assign(n, { className: this.className, text: this.text, id: this.id || "", dataset: { ...this.dataset }, attrs: { ...this.attrs }, title: this.title || "" });
    n.append(...this.children.map((c) => c.cloneNode()));
    return n;
  }
  // one simple selector: a tag, #id, .class or [data-x] / [data-x=y]
  is(q) {
    if (q[0] === "#") return this.id === q.slice(1);
    if (q[0] === ".") return this.classList.contains(q.slice(1));
    const m = q.match(/^\[data-([\w-]+)(?:=["']?([^"'\]]*)["']?)?\]$/);
    if (m) { const v = this.dataset[m[1].replace(/-(\w)/g, (x, c) => c.toUpperCase())]; return v !== undefined && (m[2] === undefined || v === m[2]); }
    return this.tagName === q.toUpperCase();
  }
  querySelectorAll(q) { return [...this.all()].filter((n) => n !== this && n.is(q)); }
  querySelector(q) { return this.querySelectorAll(q)[0] || null; }
  closest(q) { for (let n = this; n; n = n.parent) if (n.is(q)) return n; return null; }
  *all() { yield this; for (const c of this.children) yield* c.all(); }
}
const body = new Node_("body"), overlay = new Node_("div"), dialog = new Node_("div");
overlay.hidden = true;
body.append(overlay);
overlay.append(dialog);
let now = 0, timers = [], timerId = 0;
const answers = {}, calls = [], toasts = [], saved = [], kept = {};
URL.createObjectURL = (blob) => blob;
URL.revokeObjectURL = () => {};
const ctx = {
  console, URL, ALICE_WEB: false, Date, Math, JSON, Promise, Set, Map, Object, encodeURIComponent, ALICE_LOCALE: "en-US",
  document: { createElement: (t) => new Node_(t), body },
  el(tag, cls, text) { const e = new Node_(tag); if (cls) e.className = cls; if (text !== undefined && text !== null) e.textContent = text; return e; },
  _: (s, v) => String(s).replace(/\{(\w+)\}/g, (m, k) => (v && k in v ? String(v[k]) : m)),
  $: (q) => ({ "#overlay": overlay, "#dialog": dialog })[q] || null,
  toast: (t) => toasts.push(t),
  setTimeout: (f, ms) => { timers.push({ id: ++timerId, at: now + (ms || 0), f }); return timerId; },
  clearTimeout: (id) => { timers = timers.filter((t) => t.id !== id); },
  confirmDialog: async () => true,
  navigator: { clipboard: { writeText: async () => {} } },
  localStorage: { getItem: (k) => kept[k] || null, setItem: (k, v) => { kept[k] = v; } },
  Blob: class { constructor(parts) { this.text = parts.join(""); } },
  refreshCloudSessions() {}, newCloudChat() { calls.push(["newCloudChat"]); }, closeSettingsWindow() {},
  // what the server says: answers["/api/account"], or an action's name; a list is used up one by one, its last one stays
  api: async (url, sent) => {
    const key = url === "/api/account/action" ? sent.action : url;
    calls.push([key, sent]);
    let a = answers[key];
    if (Array.isArray(a)) a = a.length > 1 ? a.shift() : a[0];
    if (typeof a === "function") a = a(sent);
    return a === undefined ? { ok: false, error: "no answer for " + key } : JSON.parse(JSON.stringify(a));
  },
};
ctx.window = ctx;
vm.createContext(ctx);
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8").replace(/\r\n/g, "\n");
const ui = read("ui.js"), kit = read("settings.js");
const part = (s, a, b) => s.slice(s.indexOf(a), s.indexOf(b));
const run = (code, name) => vm.runInContext(code.replace(/^(const|let) /gm, "var "), ctx, { filename: name });
run(part(ui, "let onDialogClose", '$("#overlay").addEventListener') + ui.slice(ui.indexOf("function dialogClose("), ui.indexOf("\n}\n", ui.indexOf("function dialogClose(")) + 3), "ui.js");
run("function aliceAt(path) { return path; }", "mode.js");
run(read("place.js"), "place.js");
run(kit.slice(0, kit.indexOf("function sxNav(")), "settings.js");
run(read("settings-cloud.js"), "settings-cloud.js");
const flush = async () => { for (let i = 0; i < 60; i++) await null; };
async function tick(ms) {
  for (const end = now + ms; ;) {
    await flush();
    const next = timers.filter((t) => t.at <= end).sort((a, b) => a.at - b.at)[0];
    if (!next) { now = end; break; }
    timers = timers.filter((t) => t !== next);
    now = next.at;
    next.f();
  }
  await flush();
}
let page = null, opened = 0;
async function draw() {
  opened++;
  if (page) page.remove();
  page = new Node_("article");
  body.append(page);
  await ctx.sxAccount(page);
  await flush();
  return page.textContent;
}
ctx.sxRedraw = draw;
ctx.showSettings = draw;
const unfold = (root) => { for (const d of root.querySelectorAll("details")) { d.open = true; d.fire("toggle"); } };
const button = (root, words) => {
  const b = [...root.all()].filter((n) => (n.tagName === "BUTTON") && n.textContent === words);
  if (!b.length) throw new Error("no button " + words + " in: " + root.textContent);
  return b[0];
};
const press = async (root, words) => { button(root, words).click(); await flush(); };
const has = (s, ...words) => { for (const w of words) if (!s.includes(w)) throw new Error("not on the page: " + w + "\n" + s); };
const hasNot = (s, ...words) => { for (const w of words) if (s.includes(w)) throw new Error("should not be on the page: " + w + "\n" + s); };
const sent = (action) => calls.filter((c) => c[0] === action).map((c) => c[1]);
const eq = (a, b) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error(JSON.stringify(a) + " is not " + JSON.stringify(b)); };
