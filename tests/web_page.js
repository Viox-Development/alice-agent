// The whole desktop page (index.html and every script it names, in its order) in node, as a browser has it at ALICE's web
// address: a small stand-in for the DOM without layout, and a server that answers from `answers`, or a real one.
// tests/test_web_page.py runs its scripts after this file; by hand, against scripts/web_app/run.py:
//   node tests/web_page.js /tmp/run.json        (opens every page there is and says what each shows and what went wrong)
"use strict";
const fs = require("fs"), path = require("path"), vm = require("vm");
const STATIC = path.join(__dirname, "..", "alice", "app", "static");
const VOID = new Set(["META", "LINK", "IMG", "INPUT", "BR", "HR", "PATH", "CIRCLE", "RECT", "LINE", "POLYLINE", "POLYGON"]);
const PROPS = ["content", "id", "href", "src", "alt", "title", "type", "placeholder", "rel", "target", "download", "name", "htmlFor"];

class Node_ {
  constructor(tag, doc) {
    Object.assign(this, { tagName: tag.toUpperCase(), nodeName: tag.toUpperCase(), nodeType: 1, childNodes: [], attrs: {}, listeners: {}, parentNode: null, ownerDocument: doc,
      _value: undefined, checked: false, disabled: false, scrollTop: 0, offsetHeight: 20, offsetWidth: 200, scrollHeight: 0, clientHeight: 0, selectionStart: 0 });
    this.style = { setProperty() {}, removeProperty() {} };
    const classes = () => (this.attrs.class || "").split(/\s+/).filter(Boolean);
    this.classList = {
      add: (...c) => { this.attrs.class = [...new Set([...classes(), ...c])].join(" "); },
      remove: (...c) => { this.attrs.class = classes().filter((x) => !c.includes(x)).join(" "); },
      contains: (c) => classes().includes(c),
      toggle: (c, on) => { const want = on === undefined ? !classes().includes(c) : !!on; this.classList[want ? "add" : "remove"](c); return want; },
      replace: (a, b) => { this.classList.remove(a); this.classList.add(b); },
    };
    this.dataset = new Proxy({}, {
      get: (_t, k) => this.attrs["data-" + dash(k)], has: (_t, k) => "data-" + dash(k) in this.attrs,
      set: (_t, k, v) => { this.attrs["data-" + dash(k)] = String(v); return true; }, deleteProperty: (_t, k) => delete this.attrs["data-" + dash(k)],
      ownKeys: () => [], getOwnPropertyDescriptor: () => undefined,
    });
  }
  get className() { return this.attrs.class || ""; }
  set className(v) { this.attrs.class = String(v); }
  get hidden() { return "hidden" in this.attrs; }
  set hidden(v) { if (v) this.attrs.hidden = ""; else delete this.attrs.hidden; }
  get open() { return "open" in this.attrs; }
  set open(v) { const was = this.open; if (v) this.attrs.open = ""; else delete this.attrs.open; if (was !== !!v && this.tagName === "DETAILS") this.fire("toggle"); }
  get value() { return this._value !== undefined ? this._value : this.tagName === "SELECT" ? (this.children[0] || { value: "" }).value : this.attrs.value || ""; }
  set value(v) { this._value = String(v); }
  get children() { return this.childNodes.filter((c) => c.nodeType === 1); }
  get childElementCount() { return this.children.length; }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get parentElement() { return this.parentNode; }
  get nextElementSibling() { const all = this.parentNode ? this.parentNode.children : []; return all[all.indexOf(this) + 1] || null; }
  get previousElementSibling() { const all = this.parentNode ? this.parentNode.children : []; return all[all.indexOf(this) - 1] || null; }
  get isConnected() { for (let n = this; n; n = n.parentNode) if (n === this.ownerDocument.documentElement) return true; return false; }
  get options() { return this.children; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(...(v === "" || v == null ? [] : [String(v)])); }
  get innerHTML() { return this.textContent; }
  // a <template>'s markup goes to its content, a fragment apart from the page, as in a browser (renderMd in app.js)
  set innerHTML(v) { const into = this.tagName === "TEMPLATE" ? this.content : this; into.replaceChildren(); parse(String(v), into, this.ownerDocument); }
  insertAdjacentHTML(_where, v) { parse(String(v), this, this.ownerDocument); }
  _put(at, nodes) {
    const all = nodes.flatMap((n) => (n && n.nodeType === 11 ? [...n.childNodes] : [n])).map((n) => (n && n.nodeType ? n : new Text_(String(n))));
    for (const n of all) if (n.parentNode) n.remove();
    this.childNodes.splice(Math.min(at, this.childNodes.length), 0, ...all);
    for (const n of all) n.parentNode = this;
  }
  append(...n) { this._put(this.childNodes.length, n); }
  appendChild(n) { this.append(n); return n; }
  prepend(...n) { this._put(0, n); }
  insertBefore(n, ref) { if (n.parentNode) n.remove(); this._put(ref ? this.childNodes.indexOf(ref) : this.childNodes.length, [n]); return n; }
  removeChild(n) { n.remove(); return n; }
  remove() { if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); this.parentNode = null; }
  before(...n) { this.parentNode._put(this.parentNode.childNodes.indexOf(this), n); }
  after(...n) { this.parentNode._put(this.parentNode.childNodes.indexOf(this) + 1, n); }
  replaceWith(...n) { const p = this.parentNode; if (!p) return; const at = p.childNodes.indexOf(this); this.remove(); p._put(at, n); }
  replaceChildren(...n) { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; this.append(...n); }
  cloneNode(deep) { const n = new Node_(this.tagName, this.ownerDocument); Object.assign(n.attrs, this.attrs); if (deep) n.append(...this.childNodes.map((c) => c.cloneNode(true))); return n; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  toggleAttribute(k, on) { if (on === undefined ? k in this.attrs : !on) delete this.attrs[k]; else this.attrs[k] = ""; }
  addEventListener(t, f, o) { (this.listeners[t] = this.listeners[t] || []).push({ f, capture: o === true || !!(o && o.capture), once: !!(o && o.once) }); }
  removeEventListener(t, f) { this.listeners[t] = (this.listeners[t] || []).filter((x) => x.f !== f); }
  dispatchEvent(e) { this.fire(e.type, e); return true; }
  // capture, target, bubble; an inert part, or a disabled button, takes no click
  fire(type, init = {}) {
    const way = []; for (let n = this; n; n = n.parentNode) way.push(n);
    way.push(this.ownerDocument, this.ownerDocument.defaultView);
    if (type === "click" && (this.disabled || way.some((n) => n.inert))) return null;
    let stop = false, now = false;
    const e = { bubbles: true, key: "", ...init, type, target: this, defaultPrevented: false, preventDefault() { e.defaultPrevented = true; }, stopPropagation() { stop = true; },
      stopImmediatePropagation() { stop = now = true; } };
    const run = (n, capture) => {
      e.currentTarget = n;
      for (const l of [...((n.listeners || {})[type] || [])]) {
        if (now || (l.capture !== capture && n !== this)) continue;
        if (l.once) n.removeEventListener(type, l.f);
        if (typeof l.f === "function") l.f.call(n, e); else l.f.handleEvent(e);
      }
    };
    for (const n of [...way].reverse()) if (!stop && n !== this) run(n, true);
    if (!stop) run(this, true);
    for (const n of way.slice(1)) if (!stop && init.bubbles !== false) run(n, false);
    return e;
  }
  click() {
    const e = this.fire("click");
    if (e && !e.defaultPrevented && this.tagName === "A" && this.href) this.ownerDocument.followed.push({ href: this.href, target: this.target || "", download: this.hasAttribute("download") ? this.download : null });
    return e;
  }
  focus() { this.ownerDocument.activeElement = this; this.fire("focus", { bubbles: false }); }
  blur() { this.ownerDocument.activeElement = this.ownerDocument.body; }
  select() {} scrollIntoView() {} scrollTo() {} setPointerCapture() {} setSelectionRange() {}
  getContext() { return new Proxy({}, { get: (_t, k) => (k === "measureText" ? () => ({ width: 10 }) : () => {}), set: () => true }); }
  animate() { return { finished: Promise.resolve(), cancel() {}, addEventListener() {} }; }
  getAnimations() { return []; }
  getBoundingClientRect() { return { left: 10, right: 210, top: 100, bottom: 130, width: 200, height: 30 }; }
  contains(n) { for (; n; n = n.parentNode) if (n === this) return true; return false; }
  closest(q) { for (let n = this; n; n = n.parentNode) if (matches(n, q)) return n; return null; }
  matches(q) { return matches(this, q); }
  *all() { for (const c of this.children) { yield c; yield* c.all(); } }
  querySelectorAll(q) { return [...this.all()].filter((n) => matches(n, q, this)); }
  querySelector(q) { for (const n of this.all()) if (matches(n, q, this)) return n; return null; }
}
for (const p of PROPS) {
  Object.defineProperty(Node_.prototype, p, { configurable: true, get() { return this.attrs[p] || ""; }, set(v) { this.attrs[p] = String(v); } });
}
const contentAttr = Object.getOwnPropertyDescriptor(Node_.prototype, "content");
Object.defineProperty(Node_.prototype, "content", {
  configurable: true,
  get() {
    if (this.tagName !== "TEMPLATE") return contentAttr.get.call(this);  // <meta content>
    if (!this._content) { this._content = new Node_("fragment", this.ownerDocument); this._content.nodeType = 11; }
    return this._content;
  },
  set(v) { contentAttr.set.call(this, v); },
});
class Text_ {
  constructor(t) { this.nodeType = 3; this.textContent = t; this.parentNode = null; }
  remove() { if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); this.parentNode = null; }
  cloneNode() { return new Text_(this.textContent); }
}
function dash(k) { return String(k).replace(/[A-Z]/g, (c) => "-" + c.toLowerCase()); }

const compiled = new Map();
function compile(q) {
  if (!compiled.has(q)) {
    compiled.set(q, split(q, ",").map((one) => {
      const parts = []; let rest = one.trim(), how = " ";
      while (rest) {
        const m = /^(?:\[[^\]]*\]|:[\w-]+(?:\((?:[^()]|\([^()]*\))*\))?|[#.]?(?:\\.|[\w-])+|\*)+/.exec(rest);
        if (!m) throw new Error("selector: " + q);
        parts.push([how, simple(m[0])]);
        rest = rest.slice(m[0].length);
        const c = /^\s*([>+~])?\s*/.exec(rest);
        how = c[1] || " ";
        rest = rest.slice(c[0].length);
      }
      return parts;
    }));
  }
  return compiled.get(q);
}
function split(q, by) { const out = [""]; let deep = 0; for (const c of q) { if ("([".includes(c)) deep++; if (")]".includes(c)) deep--; if (c === by && !deep) out.push(""); else out[out.length - 1] += c; } return out; }
function simple(s) {
  const tests = [];
  for (const m of s.matchAll(/\[([\w-]+)(?:([~^$*|]?=)["']?([^"'\]]*)["']?)?\]|:([\w-]+)(?:\(((?:[^()]|\([^()]*\))*)\))?|([#.]?)((?:\\.|[\w-])+)|\*/g)) {
    const [, attr, op, val, pseudo, arg, mark, name] = m;
    if (attr) tests.push((n) => { const v = n.attrs[attr]; return v !== undefined && (!op || (op === "=" ? v === val : op === "^=" ? v.startsWith(val) : op === "$=" ? v.endsWith(val) : v.includes(val))); });
    else if (pseudo === "not") tests.push((n, root) => !matches(n, arg, root));
    else if (pseudo === "scope") tests.push((n, root) => n === root);
    else if (pseudo === "checked") tests.push((n) => n.checked);
    else if (pseudo === "focus") tests.push((n) => n.ownerDocument.activeElement === n);
    else if (pseudo) tests.push(() => false);
    else if (mark === "#") tests.push((n) => n.attrs.id === name);
    else if (mark === ".") tests.push((n) => n.classList.contains(name));
    else if (name) tests.push((n) => n.tagName === name.toUpperCase());
  }
  return (n, root) => tests.every((t) => t(n, root));
}
function matches(n, q, root) {
  return compile(q).some((parts) => {
    const at = (node, i) => {
      if (!node || node.nodeType !== 1 || !parts[i][1](node, root)) return false;
      if (i === 0) return true;
      const how = parts[i][0];
      if (how === ">") return at(node.parentNode, i - 1);
      if (how === "+") return at(node.previousElementSibling, i - 1);
      for (let p = how === "~" ? node.previousElementSibling : node.parentNode; p; p = how === "~" ? p.previousElementSibling : p.parentNode) if (at(p, i - 1)) return true;
      return false;
    };
    return at(n, parts.length - 1);
  });
}
const plain = (s) => s.replace(/&quot;/g, '"').replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&#39;/g, "'").replace(/&amp;/g, "&");
function parse(html, into, doc) {
  let here = into;
  for (const m of html.matchAll(/<!--[^]*?-->|<!doctype[^>]*>|<script([^>]*)>([^]*?)<\/script>|<style[^>]*>[^]*?<\/style>|<\/([\w-]+)>|<([\w-]+)((?:\s+[\w:-]+(?:=(?:"[^"]*"|'[^']*'|[^\s"'>][^\s>]*)?)?)*)\s*(\/?)>|([^<]+)/gi)) {
    if (m[7] !== undefined) { if (m[7].trim()) here.append(plain(m[7].replace(/\s+/g, " "))); continue; }
    if (m[3]) { for (let n = here; n && n !== into; n = n.parentNode) if (n.tagName === m[3].toUpperCase()) { here = n.parentNode; break; } continue; }
    const script = m[2] !== undefined, tag = script ? "script" : m[4];
    if (!tag) continue;
    const n = new Node_(tag, doc);
    for (const a of (script ? m[1] : m[5]).matchAll(/([\w:-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\s>]*)))?/g)) n.attrs[a[1]] = plain(a[2] ?? a[3] ?? a[4] ?? "");
    here.append(n);
    if (script) n.append(m[2]); else if (!m[6] && !VOID.has(n.tagName)) here = n;
  }
}

const clean = { sanitize: (h) => h, addHook() {}, setConfig() {}, isSupported: true };
/* The page. o: {lang, place, answer(path, body): anything, or {status, body}; fetch: a real one instead} */
async function openPage(o) {
  const store = () => { const kept = {}; return { getItem: (k) => (k in kept ? kept[k] : null), setItem: (k, v) => { kept[k] = String(v); }, removeItem: (k) => { delete kept[k]; } }; };
  const doc = { followed: [], listeners: {}, hidden: false, visibilityState: "visible", readyState: "loading", hasFocus: () => true, execCommand: () => true };
  doc.createElement = (t) => new Node_(t, doc);
  doc.createElementNS = (_ns, t) => new Node_(t, doc);
  doc.createTextNode = (t) => new Text_(String(t));
  doc.createDocumentFragment = () => { const f = new Node_("fragment", doc); f.nodeType = 11; return f; };
  doc.getSelection = () => ({ isCollapsed: true, removeAllRanges() {}, addRange() {}, selectAllChildren() {} });
  for (const f of ["addEventListener", "removeEventListener"]) doc[f] = Node_.prototype[f];
  doc.documentElement = new Node_("html", doc);
  const page = { doc, calls: [], opened: [], went: [], errors: [], streams: [], steps: [] };
  const html = fs.readFileSync(path.join(STATIC, "index.html"), "utf8").replace(/\r\n/g, "\n").replace("{{TOKEN}}", o.token || "t").replace("{{LANG}}", o.lang || "en")
    .replace("{{I18N}}", JSON.stringify({ lang: o.lang || "en", languages: [["en", "English", true], ["tr", "Türkçe", true]] }));
  parse(html.slice(html.indexOf("<head>")), doc.documentElement, doc);
  doc.head = doc.documentElement.querySelector("head"); doc.body = doc.activeElement = doc.documentElement.querySelector("body");
  doc.querySelector = (q) => (q === "html" ? doc.documentElement : doc.documentElement.querySelector(q));
  doc.querySelectorAll = (q) => doc.documentElement.querySelectorAll(q);
  doc.getElementById = (id) => doc.querySelector("#" + id);
  const web = (o.place || "web") === "web", base = web ? "/lumiere" : "";  // as the account server sends it (alice/app/statics.py)
  if (web) Object.assign(doc.documentElement.dataset, { place: "web", base });
  if (web && o.own !== undefined) { const m = doc.createElement("meta"); m.setAttribute("name", "alice-account"); m.content = "acc_1"; m.dataset.own = o.own ? "1" : "0"; doc.head.append(m); }
  let waiting = 0;  // answers still on their way
  const ask = async (...a) => { waiting++; try { return await asked(...a); } finally { waiting--; } };
  const asked = async (full, init = {}) => {
    if (!full.startsWith(base + "/")) throw new Error("asked outside of its own part of the address: " + full);
    const url = o.fetch ? full : full.slice(base.length);
    const body = init.body ? JSON.parse(init.body) : undefined;
    page.calls.push([url, body]);
    if (o.fetch) return o.fetch(url, init);
    let a = await o.answer(url, body);
    if (a === undefined) a = { ok: false, error: "no answer for " + url };
    const status = a && a.status && "body" in a ? a.status : 200, out = status === 200 ? a : a.body;
    return { status, ok: status < 400, json: async () => { if (out === "html") throw new SyntaxError("not JSON"); return JSON.parse(JSON.stringify(out)); } };
  };
  const moved = (u) => { if (u) win.location.pathname = u.split("?")[0]; return !!u; };
  const timers = new Set();
  const later = (every) => (f, ms, ...a) => { const t = (every ? setInterval : setTimeout)(() => { try { const r = f(...a); if (r && r.catch) r.catch((e) => page.errors.push(e)); } catch (e) { page.errors.push(e); } }, o.quick && !every ? Math.min(ms || 0, 20) : ms); timers.add(t); return t; };
  class Watcher { observe() {} disconnect() {} unobserve() {} takeRecords() { return []; } }
  const win = {
    console, document: doc, fetch: ask, URL, URLSearchParams, TextEncoder, TextDecoder, Blob, structuredClone, crypto: globalThis.crypto, atob, btoa, queueMicrotask, Intl,
    localStorage: store(), sessionStorage: store(), performance, listeners: {}, innerWidth: 1400, innerHeight: 900, devicePixelRatio: 1, scrollX: 0, scrollY: 0, isSecureContext: true,
    location: { pathname: o.at || base || "/", search: "", hash: "", href: "https://app.example" + (base || "/"), origin: "https://app.example", host: "app.example", replace: (u) => page.went.push(u), reload: () => page.went.push("reload") },
    history: { state: null, replaceState: (_s, _t, u) => moved(u), pushState: (_s, _t, u) => { if (moved(u)) page.steps.push(u); } }, navigator: { userAgent: o.agent || "X11; Linux x86_64", platform: "Linux", language: "en", onLine: true, clipboard: { writeText: async () => {} }, ...o.navigator },
    setTimeout: later(false), setInterval: later(true), clearTimeout: (t) => clearTimeout(t), clearInterval: (t) => clearInterval(t),
    requestAnimationFrame: (f) => setTimeout(() => f(Date.now()), 0), cancelAnimationFrame: clearTimeout, requestIdleCallback: (f) => setTimeout(f, 0),
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }), getComputedStyle: () => ({ getPropertyValue: () => "", overflowX: "hidden", display: "block" }),
    MutationObserver: Watcher, ResizeObserver: Watcher, IntersectionObserver: Watcher, Event: class { constructor(t, i) { Object.assign(this, i, { type: t }); } },
    CustomEvent: class { constructor(t, i) { Object.assign(this, i, { type: t }); } }, Node: Node_, Element: Node_, HTMLElement: Node_, HTMLInputElement: Node_, Image: class { set src(v) { this._s = v; } }, Audio: class { play() { return Promise.resolve(); } pause() {} },
    CSS: { escape: (s) => s }, getSelection: doc.getSelection, open: (u, t, f) => { page.opened.push([u, t, f]); return null; }, scrollTo() {}, prompt: () => null, confirm: () => true, alert() {},
    EventSource: class { constructor(u) { Object.assign(this, { url: u, readyState: 0 }); page.streams.push(this); } close() { this.readyState = 2; } },
    DOMPurify: Object.assign(() => clean, clean), marked: { parse: (t) => t.replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2">$1</a>'), use() {}, setOptions() {}, Renderer: class {} },
    ...o.window,
  };
  win.EventSource.CLOSED = 2;
  for (const f of ["addEventListener", "removeEventListener", "dispatchEvent"]) win[f] = Node_.prototype[f];
  win.fire = (t, i) => { const n = Object.assign(new Node_("window", doc)); n.listeners = win.listeners; return n.fire(t, i); };
  win.window = win.self = win.globalThis = win.top = win;
  doc.defaultView = win; doc.ownerDocument = doc;
  if (o.lang && o.lang !== "en") win.ALICE_CATALOG = JSON.parse(fs.readFileSync(path.join(STATIC, "..", "..", "locales", o.lang + ".json"), "utf8"));
  vm.createContext(win);
  page.win = win;
  // top level const and let of one script are seen by the next, as in a browser; `page.get("NAME")` reads one from here
  page.get = (expr) => vm.runInContext(expr, win);
  const caught = (e) => page.errors.push(e);
  process.on("unhandledRejection", caught);
  const scripts = doc.documentElement.querySelectorAll("script").filter((s) => s.src);
  for (const s of [...scripts.filter((x) => !x.hasAttribute("defer")), ...scripts.filter((x) => x.hasAttribute("defer"))]) {
    const name = s.src.replace("/static/", "");
    if (/\.min\.js$/.test(name)) continue;
    try { vm.runInContext(fs.readFileSync(path.join(STATIC, name), "utf8"), win, { filename: name }); } catch (e) { caught(e); }
  }
  doc.readyState = "interactive";
  for (const l of doc.listeners.DOMContentLoaded || []) { try { l.f({ type: "DOMContentLoaded" }); } catch (e) { caught(e); } }
  if (web) win.fire("load");  // from here on the address follows the page (web-address.js)
  // The wait, and then what is still being asked: a slow machine answers later. An answer that a test holds back ends it too.
  const turns = async (n) => { for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 5)); };
  page.settle = async (ms = 60) => {
    await turns(ms / 5);
    for (let i = 0; i < 400 && waiting; i++) await turns(1);
  };
  // The page has opened what its address names (web-address.js), so it goes nowhere by itself from here on.
  page.started = async () => {
    await page.settle(400);
    const ready = () => { const st = page.get("S"); return st.status && st.status.session && Array.isArray(st.sessions); };
    for (let i = 0; i < 400 && !ready(); i++) await turns(5);
    await page.settle(500);
  };
  page.close = () => { for (const t of timers) { clearTimeout(t); clearInterval(t); } process.off("unhandledRejection", caught); };
  page.$ = (q) => doc.querySelector(q);
  page.$$ = (q) => doc.querySelectorAll(q);
  page.text = (n) => (typeof n === "string" ? doc.querySelector(n) : n).textContent.replace(/\s+/g, " ").trim();
  // a settings page as the window shows it: its lines [title, text under it, off or not]
  page.settings = async (tab, ms) => {
    await win.showSettings(tab);
    await page.settle(ms);
    const off = (n) => { for (let x = n; x; x = x.parentNode) if (x.inert) return true; return n.querySelectorAll(".sx-line-c, .sx-item-a").some((c) => c.inert); };
    return page.$$("#setRows [data-settings-row]").map((r) => {
      const t = r.querySelector(".sx-line-t, .sx-item-t"), h = r.querySelector(".sx-line-h, .sx-item-m");
      return { title: t ? page.text(t) : "", help: h ? page.text(h) : "", off: off(r), row: r };
    });
  };
  await page.settle();
  return page;
}
module.exports = { openPage, STATIC };

if (require.main === module && process.argv[2]) (async () => {
  const about = JSON.parse(fs.readFileSync(process.argv[2], "utf8").split("\n")[0]);
  const cookie = `${about.cookie.name}=${about.cookie.value}`, origin = new URL(about.url).origin;
  const html = await (await fetch(about.url, { headers: { Cookie: cookie } })).text();
  const token = /name="alice-token" content="([0-9a-f]{64})"/.exec(html)[1];
  const refused = [];
  // not fetch(): it sets the Origin and Sec-Fetch headers itself
  const real = (url, init = {}) => new Promise((ok, bad) => {
    const q = require("http").request(origin + url, { method: init.method || "GET", headers: { ...init.headers, Cookie: cookie, Origin: origin, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "empty" } }, (r) => {
      const parts = [];
      r.on("data", (c) => parts.push(c));
      r.on("end", () => {
        const raw = Buffer.concat(parts).toString();
        if (r.statusCode >= 400) refused.push(`${init.method || "GET"} ${url} ${r.statusCode} ${raw.slice(0, 120)}`);
        ok({ status: r.statusCode, ok: r.statusCode < 400, json: async () => JSON.parse(raw) });
      });
    });
    q.on("error", bad);
    q.end(init.body);
  });
  const p = await openPage({ fetch: real, token, lang: process.argv[3] || "en" });
  await p.settle(4000);
  console.log("greeting:", p.text("#greeting"), "| getting started:", p.$("#onboard").hidden ? "hidden" : p.text("#onboard"), "| setup:", p.$("#wizard") && !p.$("#wizard").hidden ? p.text("#wizard") : "closed");
  for (const [tab, label] of p.get("SETTINGS_TABS")) {
    const rows = await p.settings(tab, 500);
    console.log(`\n== ${label}: ${p.text("#setRows .sx-head")}`);
    for (const r of rows) console.log(`  ${r.off ? "[off] " : "      "}${r.title} | ${r.help}`.slice(0, 170));
    for (const n of p.$$("#setRows .needs-pc")) console.log("   !", p.text(n));
    for (const n of p.$$("#setRows .sx-note")) console.log("   note:", p.text(n));
  }
  console.log("\nanswers of 400 and more:", refused);
  console.log("errors:", p.errors.map((e) => String((e && e.stack) || e).split("\n").slice(0, 3).join(" < ")));
  process.exit(p.errors.length ? 1 : 0);
})();
