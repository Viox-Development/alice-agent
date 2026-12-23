/* The phone page (m.html with every script it names) over the stand-in browser of page_dom.js.

     const p = await phone({ place: "web", account: "ada", own: true, answer: (method, path, body) => ({ ... }) });

   answer gives the server's JSON; {_status: 503, ...} an answer with that status, "down" no network. p.asked holds what the page asked for. */
const fs = require("fs"), path = require("path"), { page, Element_, Event } = require("./page_dom.js");
const STATIC = path.join(__dirname, "..", "alice", "app", "static");

/* The browser's own store, as far as backend.js uses it. disk: { database: { store: Map } }, which outlives a page. */
function idb(disk) {
  const soon = (f) => setImmediate(f);
  const store = (m) => ({
    get: (k) => ({ result: structuredClone(m.get(k)) }), put(v, k) { m.set(k, structuredClone(v)); return {}; }, delete(k) { m.delete(k); return {}; },
    openCursor() { const c = {}; soon(() => { c.result = null; if (c.onsuccess) c.onsuccess(); }); return c; } });
  const open = {};
  return {
    open(name) {
      const r = {};
      soon(() => {
        const fresh = !disk[name], s = disk[name] = disk[name] || {};
        r.result = { objectStoreNames: { contains: (n) => n in s }, createObjectStore(n) { s[n] = new Map(); }, close() { open[name] = null; },
          transaction() { const tx = { objectStore: (n) => store(s[n]) }; soon(() => tx.oncomplete && tx.oncomplete()); return tx; } };
        open[name] = r.result;
        if (fresh && r.onupgradeneeded) r.onupgradeneeded();
        r.onsuccess();
      });
      return r;
    },
    deleteDatabase(name) { const r = {}; soon(() => { if (open[name] && open[name].onversionchange) open[name].onversionchange(); delete disk[name]; r.onsuccess(); }); return r; },
    databases: async () => Object.keys(disk).map((name) => ({ name })),
  };
}

async function phone(o) {
  o = o || {};
  const place = o.place === undefined ? "web" : o.place;
  const base = place === "web" ? "/lumiere" : "";  // as the account server sends it (alice/app/statics.py)
  const moved = (u) => { if (u) p.win.location.pathname = u.split("?")[0]; };
  let html = fs.readFileSync(path.join(STATIC, "m.html"), "utf8").replace("{{TOKEN}}", o.token || "token").replace("{{LANG}}", "en")
    .replace("{{I18N}}", JSON.stringify({ lang: "en", locale: "en-US", catalog: {}, languages: [["en", "English", true], ["tr", "Türkçe", true]] }));
  if (place) html = html.replace("<html ", `<html data-place="${place}" data-base="${base}" `).replace('<meta charset="utf-8">', `<meta charset="utf-8"><meta name="alice-account" content="${o.account || "ada"}" data-own="${o.own === false ? 0 : 1}">`);
  const asked = [], opened = [], went = [], streams = [], clicked = [];
  const p = page(html, {
    location: { href: "https://app.example" + (base || "/m"), origin: "https://app.example", host: "app.example", pathname: o.at || base || "/m", search: "", hash: "", replace: (u) => went.push(u), reload: () => went.push("reload") },
    history: { state: null, pushed: [], pushState(s, _t, u) { this.pushed.push(s); moved(u); }, replaceState: (_s, _t, u) => moved(u), back() {} },
    fetch: o.fetch || (async (full, init) => {
      if (!String(full).startsWith(base + "/")) throw new Error("asked outside of its own part of the address: " + full);
      const url = String(full).slice(base.length);
      const method = ((init && init.method) || "GET").toUpperCase(), body = init && init.body ? JSON.parse(init.body) : undefined;
      asked.push([method, String(url), body]);
      const a = await (o.answer || (() => ({ ok: true })))(method, String(url), body);
      if (a === "down") throw new TypeError("Failed to fetch");
      const { _status, ...rest } = a && !Array.isArray(a) ? a : {};
      return new Response(JSON.stringify(Array.isArray(a) ? a : rest), { status: _status || 200, headers: { "Content-Type": "application/json" } });
    }),
    EventSource: class { constructor(u) { this.url = u; this.readyState = 0; streams.push(this); } close() { this.readyState = 2; } static get OPEN() { return 1; } static get CLOSED() { return 2; } },
    indexedDB: idb(o.disk || {}), open: (u) => { opened.push(u); return null; }, ...(o.more || {}),
  });
  if (o.agent) p.win.navigator.userAgent = o.agent;
  if (o.kept) for (const [k, v] of Object.entries(o.kept)) p.win.localStorage.setItem(k, v);
  Element_.clicked = (a, e) => { if (a && !e.defaultPrevented) clicked.push([a.getAttribute("href"), a.target]); };
  if (o.before) o.before(p);
  const scripts = p.doc.querySelectorAll("script[src]");
  for (const late of [false, true]) for (const s of scripts) if (s.hasAttribute("defer") === late) p.run(path.join(STATIC, s.getAttribute("src").replace("/static/", "")));
  p.doc.readyState = "complete";
  p.doc.dispatchEvent(new Event("DOMContentLoaded"));
  p.win.dispatchEvent(new Event("load"));
  await p.settle();
  const $ = (s) => p.doc.querySelector(s), $$ = (s) => p.doc.querySelectorAll(s);
  // the button or line with these words, in what is on screen
  const find = (words, within) => (within || p.doc.body).querySelectorAll("button, a").filter((b) => b.textContent.trim().startsWith(words) || b.getAttribute("aria-label") === words).pop();
  return Object.assign(p, { asked, opened, went, streams, clicked, $, $$, find, tap: async (words, within) => { const b = find(words, within); if (!b) throw new Error("nothing to tap: " + words); b.click(); await p.settle(); return b; } });
}
module.exports = { phone, STATIC, Event, PC_ONLY: ["/api/remote/screen", "/api/remote/windows", "/api/remote/apps", "/api/live/"] };
