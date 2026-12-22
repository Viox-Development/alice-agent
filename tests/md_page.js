/* Runs static/md.js with the real marked and the real DOMPurify in Node, over just enough of a document for them: a
   parser for well formed HTML, a tree, an iterator that survives removals. Not a browser: it shows what the rules keep
   and drop, not how a browser reads broken HTML. usage: node md_page.js <static>; texts as JSON on stdin, HTML as JSON out. */
const fs = require("fs"), path = require("path"), vm = require("vm");
const STATIC = process.argv[2], HTML = "http://www.w3.org/1999/xhtml", VOID = new Set(["br", "hr", "img", "input", "source", "link", "meta"]);
const unescape_ = (s) => s.replace(/&(lt|gt|quot|#39|amp);/g, (_m, n) => ({ lt: "<", gt: ">", quot: '"', "#39": "'", amp: "&" }[n]));
const escape_ = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

class Node_ {
  constructor(type, name) { this.nodeType = type; this.nodeName = name; this.kids = []; this.up = null; this.ownerDocument = doc; }
  get parentNode() { return this.up; }
  get childNodes() { return this.kids; }
  get firstChild() { return this.kids[0] || null; }
  get nextSibling() { const k = this.up ? this.up.kids : []; return k[k.indexOf(this) + 1] || null; }
  hasChildNodes() { return this.kids.length > 0; }
  removeChild(n) { this.kids = this.kids.filter((k) => k !== n); n.up = null; return n; }
  insertBefore(n, at) { if (n.up) n.up.removeChild(n); n.up = this; const i = at ? this.kids.indexOf(at) : this.kids.length; this.kids.splice(i, 0, n); return n; }
  appendChild(n) { return this.insertBefore(n, null); }
  get textContent() { return this.nodeType === 3 ? this.data : this.kids.map((k) => k.textContent).join(""); }
  cloneNode(deep) {
    const c = this.nodeType === 1 ? new Element_(this.nodeName) : new Node_(this.nodeType, this.nodeName);
    c.data = this.data;
    if (this.attributes) c.attributes = this.attributes.map((a) => ({ ...a }));
    if (deep) for (const k of this.kids) c.appendChild(k.cloneNode(true));
    return c;
  }
}
class Element_ extends Node_ {
  constructor(name) { super(1, name.toUpperCase()); this.tagName = this.nodeName; this.namespaceURI = HTML; this.attributes = []; }
  get firstElementChild() { return this.kids.find((k) => k.nodeType === 1) || null; }
  getAttributeNode(n) { return this.attributes.find((a) => a.name === n) || null; }
  removeAttribute(n) { this.attributes = this.attributes.filter((a) => a.name !== n); }
  setAttribute(n, v) { this.removeAttribute(n); this.attributes.push({ name: n, value: v, namespaceURI: null }); }
  remove() { if (this.up) this.up.removeChild(this); }
  get innerHTML() { return this.kids.map(html).join(""); }
}
function html(n) {
  if (n.nodeType === 3) return escape_(n.data);
  if (n.nodeType !== 1) return "";
  const t = n.nodeName.toLowerCase(), at = n.attributes.map((a) => ` ${a.name}="${a.value.replace(/&/g, "&amp;").replace(/"/g, "&quot;")}"`).join("");
  return `<${t}${at}>` + (VOID.has(t) ? "" : n.innerHTML + `</${t}>`);
}
const text = (s) => { const n = new Node_(3, "#text"); n.data = unescape_(s); return n; };
function parse(s) {
  const body = new Element_("body");
  let at = body;
  for (const m of s.matchAll(/<!--[^]*?-->|<\/([\w-]+)\s*>|<([\w-]+)((?:\s+[^\s=>\/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|[^<]+|</g)) {
    if (m[1]) { let n = at; while (n && n.nodeName !== m[1].toUpperCase()) n = n.up; if (n && n.up) at = n.up; } else if (m[2]) {
      const n = new Element_(m[2]);
      for (const a of m[3].matchAll(/([^\s=>\/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) n.setAttribute(a[1].toLowerCase(), unescape_(a[2] ?? a[3] ?? a[4] ?? ""));
      at.appendChild(n);
      if (!VOID.has(m[2].toLowerCase())) at = n;
    } else if (!m[0].startsWith("<!--")) at.appendChild(text(m[0]));
  }
  return body;
}
const doc = {
  nodeType: 9, implementation: { createHTMLDocument() {} }, createDocumentFragment: () => new Node_(11, "#fragment"),
  createElement: (t) => new Element_(t),
  getElementsByTagName() { return [this.body]; }, importNode: (n) => n,
  createNodeIterator(root) {  // the next in the order of the text, from where the last one stood before it was taken out
    const order = (n) => [n, ...n.kids.flatMap(order)];
    const seen = new Set();
    return { nextNode() { const n = order(root).find((x) => !seen.has(x)); if (n) seen.add(n); return n || null; } };
  },
};
class DOMParser { parseFromString(s) { const d = Object.create(doc); d.body = d.documentElement = parse(s); d.body.ownerDocument = d; return d; } }
const window = { document: doc, Node: Node_, Element: Element_, NodeFilter: { SHOW_ELEMENT: 1, SHOW_COMMENT: 128, SHOW_TEXT: 4, SHOW_PROCESSING_INSTRUCTION: 64, SHOW_CDATA_SECTION: 8 },
  NamedNodeMap: Array, HTMLFormElement: class {}, DOMParser, DocumentFragment: class {} };
const ctx = { window, console };
vm.createContext(ctx);
ctx.globalThis = ctx.self = ctx;
Object.assign(window, { window });
const run = (f) => vm.runInContext(fs.readFileSync(path.join(STATIC, f), "utf8"), ctx, { filename: f });
ctx.document = doc;
run("marked.min.js");
const factory = fs.readFileSync(path.join(STATIC, "purify.min.js"), "utf8");
vm.runInContext("var exports = undefined, module = undefined;\n" + factory, ctx);
run("md.js");
const asked = JSON.parse(fs.readFileSync(0, "utf8"));
if (!ctx.DOMPurify(window).isSupported) throw new Error("the stand-in document isn't enough for DOMPurify");
ctx.asked = asked;
console.log(JSON.stringify(vm.runInContext("asked.map(mdHtml)", ctx)));
