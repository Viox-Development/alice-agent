/* Just enough of a browser, in Node, to load one of ALICE's pages with its real scripts (phone_page.js) or its Markdown rules
   (md_page.js): a parser for well formed HTML, a tree with events and simple selectors, and a clock the test moves. It has no
   layout: nothing here shows how a page looks, only what it draws, asks for and reacts to. */
const fs = require("fs"), path = require("path"), vm = require("vm");

const HTML = "http://www.w3.org/1999/xhtml", VOID = new Set(["br", "hr", "img", "input", "source", "link", "meta", "path", "circle", "rect"]);
const RAW = new Set(["script", "style"]);
const dec = (s) => s.replace(/&(lt|gt|quot|#39|amp|nbsp);/g, (_m, n) => ({ lt: "<", gt: ">", quot: '"', "#39": "'", amp: "&", nbsp: " " }[n]));
const enc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const camel = (s) => s.replace(/-([a-z])/g, (_m, c) => c.toUpperCase()), kebab = (s) => s.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase());

class Target {
  constructor() { this.heard = {}; }
  addEventListener(t, f, o) { (this.heard[t] = this.heard[t] || []).push({ f, capture: o === true || !!(o && o.capture), once: !!(o && o.once) }); }
  removeEventListener(t, f) { this.heard[t] = (this.heard[t] || []).filter((x) => x.f !== f); }
  dispatchEvent(e) {
    e.target = e.target || this;
    const way = [];
    for (let n = this; n; n = n.up || (n.nodeType === 9 ? n.defaultView : null)) { way.push(n); if (e.bubbles === false) break; }
    const call = (n, capture) => {
      for (const x of [...(n.heard[e.type] || [])]) if (x.capture === capture && !e.stopped) { if (x.once) n.removeEventListener(e.type, x.f); e.currentTarget = n; x.f.call(n, e); }
      if (!capture && typeof n["on" + e.type] === "function") n["on" + e.type](e);
    };
    for (const n of [...way].reverse()) call(n, true);
    for (const n of way) call(n, false);
    return !e.defaultPrevented;
  }
}
class Event {
  constructor(type, o) { Object.assign(this, { type, bubbles: true, defaultPrevented: false, stopped: false }, o || {}); }
  preventDefault() { this.defaultPrevented = true; }
  stopPropagation() { this.stopped = true; }
}

class Node_ extends Target {
  constructor(type, name) { super(); this.nodeType = type; this.nodeName = name; this.kids = []; this.up = null; this.ownerDocument = Node_.doc; }
  get parentNode() { return this.up; }
  get parentElement() { return this.up && this.up.nodeType === 1 ? this.up : null; }
  get childNodes() { return this.kids; }
  get children() { return this.kids.filter((k) => k.nodeType === 1); }
  get childElementCount() { return this.children.length; }
  get firstChild() { return this.kids[0] || null; }
  get lastChild() { return this.kids[this.kids.length - 1] || null; }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children.pop() || null; }
  beside(d, list) { const k = this.up ? this.up[list] : []; return k[k.indexOf(this) + d] || null; }
  get nextSibling() { return this.beside(1, "kids"); }
  get nextElementSibling() { return this.beside(1, "children"); }
  get previousElementSibling() { return this.beside(-1, "children"); }
  get isConnected() { let n = this; while (n.up) n = n.up; return n.nodeType === 9; }
  hasChildNodes() { return this.kids.length > 0; }
  contains(n) { while (n && n !== this) n = n.up; return !!n; }
  removeChild(n) { this.kids = this.kids.filter((k) => k !== n); n.up = null; return n; }
  insertBefore(n, at) {
    for (const x of n.nodeType === 11 ? [...n.kids] : [n]) {
      if (x.up) x.up.removeChild(x);
      x.up = this;
      this.kids.splice(at ? this.kids.indexOf(at) : this.kids.length, 0, x);
    }
    return n;
  }
  appendChild(n) { return this.insertBefore(n, null); }
  append(...a) { for (const x of a) this.insertBefore(typeof x === "object" && x ? x : text(String(x)), null); }
  prepend(...a) { const first = this.kids[0] || null; for (const x of a) this.insertBefore(typeof x === "object" ? x : text(String(x)), first); }
  replaceChildren(...a) { for (const k of [...this.kids]) this.removeChild(k); this.append(...a); }
  before(...a) { for (const x of a) this.up.insertBefore(x, this); }
  after(...a) { const next = this.nextSibling, up = this.up; for (const x of a) up.insertBefore(x, next); }
  replaceWith(...a) { this.after(...a); this.remove(); }
  remove() { if (this.up) this.up.removeChild(this); }
  get textContent() { return this.nodeType === 3 ? this.data : this.kids.map((k) => k.textContent).join(""); }
  set textContent(v) { if (this.nodeType === 3) this.data = String(v); else this.replaceChildren(...(v === "" || v == null ? [] : [text(String(v))])); }
  cloneNode(deep) {
    const c = this.nodeType === 1 ? new Element_(this.nodeName) : new Node_(this.nodeType, this.nodeName);
    c.data = this.data;
    if (this.attributes) c.attributes = this.attributes.map((a) => ({ ...a }));
    if (deep) for (const k of this.kids) c.appendChild(k.cloneNode(true));
    return c;
  }
  querySelectorAll(s) { const out = [], walk = (n) => { for (const k of n.children) { if (fits(k, s, this)) out.push(k); walk(k); } }; walk(this); return out; }
  querySelector(s) { return this.querySelectorAll(s)[0] || null; }
  getElementsByTagName(t) { return this.querySelectorAll(t); }
}
function text(s) { const n = new Node_(3, "#text"); n.data = s; return n; }

class Element_ extends Node_ {
  constructor(name) {
    super(1, name.toUpperCase());
    Object.assign(this, { tagName: this.nodeName, namespaceURI: HTML, attributes: [], style: style(), scrollTop: 0, scrollHeight: 0, clientHeight: 0, scrollWidth: 0, clientWidth: 0, offsetWidth: 0 });
    this.dataset = new Proxy({}, {
      get: (_t, k) => { const v = this.getAttribute("data-" + kebab(String(k))); return v === null ? undefined : v; },
      set: (_t, k, v) => { this.setAttribute("data-" + kebab(k), v); return true; },
      deleteProperty: (_t, k) => { this.removeAttribute("data-" + kebab(k)); return true; },
      has: (_t, k) => this.hasAttribute("data-" + kebab(String(k))) });
    const list = () => (this.getAttribute("class") || "").split(/\s+/).filter(Boolean), keep = (l) => this.setAttribute("class", [...new Set(l)].join(" "));
    this.classList = { add: (...c) => keep([...list(), ...c]), remove: (...c) => keep(list().filter((x) => !c.includes(x))), contains: (c) => list().includes(c),
      toggle: (c, on) => { const now = on === undefined ? !list().includes(c) : !!on; keep(now ? [...list(), c] : list().filter((x) => x !== c)); return now; } };
  }
  getAttributeNode(n) { return this.attributes.find((a) => a.name === n) || null; }
  getAttribute(n) { const a = this.getAttributeNode(n); return a ? a.value : null; }
  hasAttribute(n) { return !!this.getAttributeNode(n); }
  setAttribute(n, v) { this.removeAttribute(n); this.attributes.push({ name: n, value: String(v), namespaceURI: null }); }
  removeAttribute(n) { this.attributes = this.attributes.filter((a) => a.name !== n); }
  toggleAttribute(n, on) { if (on === undefined ? !this.hasAttribute(n) : on) this.setAttribute(n, ""); else this.removeAttribute(n); }
  get innerHTML() { return this.kids.map(html).join(""); }
  set innerHTML(v) { this.replaceChildren(...[...parse(String(v)).kids]); }
  matches(s) { return fits(this, s, this); }
  closest(s) { let n = this; while (n && n.nodeType === 1 && !fits(n, s, n)) n = n.up; return n && n.nodeType === 1 ? n : null; }
  click() { if (!this.disabled && !this.closest("[inert]")) { const e = new Event("click"); this.dispatchEvent(e); if (Element_.clicked) Element_.clicked(this.closest("a[href]"), e); } }
  focus() { Node_.doc.activeElement = this; this.dispatchEvent(new Event("focus", { bubbles: false })); }
  blur() { if (Node_.doc.activeElement === this) Node_.doc.activeElement = Node_.doc.body; this.dispatchEvent(new Event("blur", { bubbles: false })); }
  select() {} setSelectionRange() {} scrollIntoView() {} animate() { return { finished: Promise.resolve(), cancel() {} }; }
  getAnimations() { return []; }
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
}
for (const n of ["hidden", "inert", "disabled", "checked", "open", "multiple"]) Object.defineProperty(Element_.prototype, n, { get() { return this.hasAttribute(n); }, set(v) { this.toggleAttribute(n, !!v); } });
for (const [p, n] of [["id", "id"], ["className", "class"], ["title", "title"], ["href", "href"], ["type", "type"], ["name", "name"], ["src", "src"], ["alt", "alt"], ["target", "target"], ["rel", "rel"],
  ["placeholder", "placeholder"], ["content", "content"], ["media", "media"], ["lang", "lang"], ["download", "download"]]) {
  Object.defineProperty(Element_.prototype, p, { get() { return this.getAttribute(n) || ""; }, set(v) { this.setAttribute(n, v); } });
}
Object.defineProperty(Element_.prototype, "value", { get() { return this._value === undefined ? this.getAttribute("value") || "" : this._value; }, set(v) { this._value = String(v); } });
function style() {
  const o = { setProperty(k, v) { o[k] = v; }, removeProperty(k) { delete o[k]; }, getPropertyValue: (k) => o[k] || "" };
  return o;
}
function html(n) {
  if (n.nodeType === 3) return enc(n.data);
  if (n.nodeType !== 1) return "";
  const t = n.nodeName.toLowerCase(), at = n.attributes.map((a) => ` ${a.name}="${a.value.replace(/&/g, "&amp;").replace(/"/g, "&quot;")}"`).join("");
  return `<${t}${at}>` + (VOID.has(t) ? "" : n.innerHTML + `</${t}>`);
}
function parse(s) {
  const root = new Element_("body");
  let at = root, i = 0;
  const TAG = /<!--[^]*?-->|<![^>]*>|<\/([\w-]+)\s*>|<([\w-]+)((?:\s+[^\s=>\/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>"'][^\s>]*))?)*)\s*(\/?)>|[^<]+|</y;
  while (i < s.length) {
    TAG.lastIndex = i;
    const m = TAG.exec(s);
    i = TAG.lastIndex;
    if (m[1]) { let n = at; while (n && n.nodeName !== m[1].toUpperCase()) n = n.up; if (n && n.up) at = n.up; } else if (m[2]) {
      const n = new Element_(m[2]), t = m[2].toLowerCase();
      for (const a of m[3].matchAll(/([^\s=>\/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) n.setAttribute(a[1].toLowerCase(), dec(a[2] ?? a[3] ?? a[4] ?? ""));
      at.appendChild(n);
      if (RAW.has(t)) { const end = s.indexOf(`</${t}>`, i); n.appendChild(text(s.slice(i, end))); i = end + t.length + 3; } else if (!VOID.has(t) && !m[4]) at = n;
    } else if (!m[0].startsWith("<!")) at.appendChild(text(dec(m[0])));
  }
  return root;
}

// a, .b, #c, [d="e"], :not(), :is(), :where(), :scope, :empty, :first-child, :last-child, with " ", ">", "+" and "," between them
function split(s, at) {
  const out = [""];
  let deep = 0;
  for (const c of s) { if ("([".includes(c)) deep++; if (")]".includes(c)) deep--; if (!deep && at.test(c)) out.push(c, ""); else out[out.length - 1] += c; }
  return out;
}
function fits(n, s, scope) {
  return split(s, /,/).filter((x) => x !== ",").some((one) => {
    const parts = split(one.trim().replace(/\s*([>+~])\s*(?![^(\[]*[)\]])/g, "$1"), /[ >+~]/);
    const back = (x, k) => {
      if (!simple(x, parts[k], scope)) return false;
      if (k === 0) return true;
      if (parts[k - 1] === ">") return !!x.parentElement && back(x.parentElement, k - 2);
      if (parts[k - 1] === "+") return !!x.previousElementSibling && back(x.previousElementSibling, k - 2);
      for (let up = x.parentElement; up; up = up.parentElement) if (back(up, k - 2)) return true;
      return false;
    };
    return back(n, parts.length - 1);
  });
}
function simple(n, s, scope) {
  const bits = s.match(/^[\w-]+|\*|[#.][\w-]+|\[[^\]]*\]|:[\w-]+(?:\((?:[^()]|\([^()]*\))*\))?/g) || [];
  if (bits.join("") !== s) throw new Error("the stand-in doesn't know this selector: " + s);
  return bits.every((b) => {
    if (b === "*") return true;
    if (b[0] === "#") return n.getAttribute("id") === b.slice(1);
    if (b[0] === ".") return n.classList.contains(b.slice(1));
    if (b[0] === "[") { const m = /^\[([\w-]+)(?:([*^$]?)=["']?(.*?)["']?)?\]$/.exec(b), v = n.getAttribute(m[1]); return v !== null && (m[3] === undefined || (m[2] === "*" ? v.includes(m[3]) : m[2] === "^" ? v.startsWith(m[3]) : m[2] === "$" ? v.endsWith(m[3]) : v === m[3])); }
    const p = /^:([\w-]+)(?:\((.*)\))?$/.exec(b);
    if (p && p[1] === "not") return !fits(n, p[2], scope);
    if (p && ["is", "where"].includes(p[1])) return fits(n, p[2], scope);
    if (b === ":scope") return n === scope;
    if (b === ":empty") return !n.kids.length;
    if (b === ":first-child") return !n.previousElementSibling;
    if (b === ":last-child") return !n.nextElementSibling;
    if (p) return false;  // :hover, :focus...
    return n.nodeName === b.toUpperCase();
  });
}

class Document_ extends Node_ {
  constructor(markup) {
    super(9, "#document");
    Node_.doc = this;
    this.ownerDocument = null;
    Object.assign(this, { readyState: "loading", hidden: false, visibilityState: "visible", activeElement: null, cookie: "", implementation: { createHTMLDocument() {} } });
    for (const k of parse(markup || "<html><head></head><body></body></html>").kids.filter((x) => x.nodeType === 1)) this.appendChild(k);
  }
  get documentElement() { return this.children[0]; }
  get head() { return this.querySelector("head"); }
  get body() { return this.querySelector("body"); }
  createElement(t) { return new Element_(t); }
  createElementNS(_ns, t) { return new Element_(t); }
  createTextNode(s) { return text(String(s)); }
  createDocumentFragment() { return new Node_(11, "#fragment"); }
  getElementById(id) { return this.querySelector("#" + id); }
  importNode(n) { return n; }
  execCommand() { return false; }
  createTreeWalker(root) {  // the pages walk texts with it
    const all = [], walk = (n) => { for (const k of n.kids) { if (k.nodeType === 3) all.push(k); walk(k); } };
    walk(root);
    return { nextNode() { return (this.currentNode = all.shift() || null); } };
  }
  createNodeIterator(root) {  // in the order of the text; one that was taken out is not visited again
    const order = (n) => [n, ...n.kids.flatMap(order)], seen = new Set();
    return { nextNode() { const n = order(root).find((x) => !seen.has(x)); if (n) seen.add(n); return n || null; } };
  }
}
class DOMParser_ { parseFromString(s) { const keep = Node_.doc, d = new Document_(`<html><head></head><body>${s}</body></html>`); Node_.doc = keep; return d; } }

/* A page: its window, its document, a clock, and run(file) for its scripts. more: what the test puts in or in place of it. */
function page(markup, more) {
  const doc = new Document_(markup), win = new Target();
  const clock = { now: 1e12, list: [], last: 0 };
  const later = (f, ms, every) => { clock.list.push({ id: ++clock.last, at: clock.now + Math.max(0, ms || 0), f, every }); return clock.last; };
  const drop = (id) => { clock.list = clock.list.filter((x) => x.id !== id); };
  const settle = async () => { for (let i = 0; i < 30; i++) await new Promise((r) => setImmediate(r)); };
  const wait = async (ms) => {
    const end = clock.now + ms;
    await settle();
    for (;;) {
      const t = clock.list.filter((x) => x.at <= end).sort((a, b) => a.at - b.at || a.id - b.id)[0];
      if (!t) break;
      clock.now = Math.max(clock.now, t.at);
      if (t.every) t.at = clock.now + t.every; else drop(t.id);
      t.f();
      await settle();
    }
    clock.now = end;
  };
  const box = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), clear: () => m.clear(), get length() { return m.size; }, key: (i) => [...m.keys()][i] ?? null, all: m }; };
  Object.assign(win, {
    document: doc, console, localStorage: box(), sessionStorage: box(), URL, URLSearchParams, TextEncoder, Headers, Response, AbortController, Blob, File: globalThis.File, crypto: globalThis.crypto, btoa, atob, structuredClone,
    performance: { now: () => clock.now }, setTimeout: (f, ms) => later(f, ms), setInterval: (f, ms) => later(f, ms, Math.max(1, ms)), clearTimeout: drop, clearInterval: drop, setImmediate,
    requestAnimationFrame: (f) => later(f, 16), cancelAnimationFrame: drop, queueMicrotask, getComputedStyle: () => ({ getPropertyValue: () => "" }),
    Date: class extends Date { constructor(...a) { if (a.length) super(...a); else super(clock.now); } static now() { return clock.now; } },
    matchMedia: (q) => ({ matches: /coarse|hover: none/.test(q), addEventListener() {}, addListener() {} }),
    MutationObserver: class { observe() {} disconnect() {} }, IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} }, ResizeObserver: class { observe() {} disconnect() {} },
    navigator: { userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1", language: "en" },
    history: { pushed: [], pushState(s) { this.pushed.push(s); }, replaceState() {}, back() {} }, scrollTo() {}, innerHeight: 800, innerWidth: 390, devicePixelRatio: 3,
    Audio: class { play() { return Promise.resolve(); } pause() {} }, Image: class {}, FileReader: class {}, Event, CustomEvent: Event,
    Node: Node_, Element: Element_, HTMLElement: Element_, HTMLFormElement: class {}, DocumentFragment: class {}, NamedNodeMap: Array, DOMParser: DOMParser_,
    NodeFilter: { SHOW_ELEMENT: 1, SHOW_COMMENT: 128, SHOW_TEXT: 4, SHOW_PROCESSING_INSTRUCTION: 64, SHOW_CDATA_SECTION: 8 }, ...(more || {}) });
  win.window = win.self = win.globalThis = win;
  doc.defaultView = win;
  vm.createContext(win);
  const run = (file) => vm.runInContext(fs.readFileSync(file, "utf8"), win, { filename: path.basename(file) });
  return { win, doc, clock, wait, settle, run, eval: (code) => vm.runInContext(code, win) };
}
module.exports = { page, Element_, Event };
