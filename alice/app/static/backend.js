"use strict";
/* The phone UI's one way to its backend (#1214). Every request, the event stream and the address of anything the page
   loads from ALICE go through window.AliceBackend, so where the data comes from can change without touching a screen.

   Kinds of backend, all with the same methods (kind, bundled, token, fetch, events, url, host, hello, onChange):
   - "served": the page came from ALICE on the computer (/m). Same origin; the key is written into the page.
   - "pc": the UI is bundled in the Android app (https://appassets.androidplatform.net) and talks to the PC's core over
     its versioned API (/api/v1): at home straight to the computer, away through the relay. The app hands over the
     addresses and the key as window.ALICE_BACKEND, set before any page script and only for the app's own origin.
   - later "cloud" (#1050, #1052, #1054, #1055, #1126): another object with the same methods; no screen changes.

   In the app the chat list, the open chat's messages and the last state are also kept on the phone (IndexedDB), so they
   stay readable while the PC is off ("Not connected to the PC"); sending is refused with a message until it is back.
   The hello says which API versions the core speaks and the oldest app it works with: an app that is too old says
   "update" with one button, instead of failing request by request. */
(function () {
  const APP_API = 1;  // the /api/v<N> this UI speaks
  const CACHE_DB = "alice-backend", CACHE_STORE = "kv", CACHE_KEEP = 40;
  const CACHED = /^\/api\/(sessions$|state$|history\?)/;

  // "0.7.1", "v0.7.1-beta.2", "0.7.1 (213)" -> [0, 7, 1]; null when there is no version in it
  function parseVersion(v) {
    const m = /(\d+)\.(\d+)(?:\.(\d+))?/.exec(String(v || ""));
    return m ? [Number(m[1]), Number(m[2]), Number(m[3] || 0)] : null;
  }
  function cmpVersion(a, b) {
    const x = parseVersion(a), y = parseVersion(b);
    if (!x || !y) return 0;  // unknown: never block on it
    for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
    return 0;
  }
  /* Can this UI (app version appVersion, API appApi) work with the core that sent this hello?
     {ok: true} | {ok: false, why: "app_old", need: "0.7.2"} | {ok: false, why: "core_old"} */
  function compat(hello, appVersion, appApi) {
    const api = appApi || APP_API;
    if (!hello || typeof hello !== "object") return { ok: true };
    const speaks = Array.isArray(hello.api_versions) && hello.api_versions.length ? hello.api_versions
      : hello.api_version != null ? [hello.api_version] : [];
    if (speaks.length && !speaks.includes(api)) {
      return Math.max(...speaks) < api ? { ok: false, why: "core_old" } : { ok: false, why: "app_old", need: hello.min_app_version || "" };
    }
    if (hello.min_app_version && appVersion && cmpVersion(appVersion, hello.min_app_version) < 0) {
      return { ok: false, why: "app_old", need: hello.min_app_version };
    }
    return { ok: true };
  }
  if (typeof window === "undefined") {  // node: the tests load the pure parts
    if (typeof module !== "undefined") module.exports = { compat, cmpVersion, parseVersion, APP_API, CACHED };
    return;
  }

  const log = (...a) => { try { console.info("[backend]", ...a); } catch (e) { /* none */ } };

  /* ----------------------------------------------------------- the phone's copy (IndexedDB) */
  let dbp = null;
  function db() {
    if (dbp) return dbp;
    dbp = new Promise((ok, no) => {
      if (!window.indexedDB) { no(new Error("no IndexedDB")); return; }
      const r = indexedDB.open(CACHE_DB, 1);
      r.onupgradeneeded = () => r.result.createObjectStore(CACHE_STORE);
      r.onsuccess = () => ok(r.result);
      r.onerror = () => no(r.error);
    });
    dbp.catch(() => { dbp = null; });
    return dbp;
  }
  async function store(mode, fn) {
    const d = await db();
    return new Promise((ok, no) => {
      const tx = d.transaction(CACHE_STORE, mode);
      const req = fn(tx.objectStore(CACHE_STORE));
      tx.oncomplete = () => ok(req && req.result);
      tx.onerror = () => no(tx.error);
    });
  }
  // Entries are keyed by the PC they came from (a short hash of its key), so pairing another PC never shows this one's
  // chats. Keeps the newest CACHE_KEEP answers (each open chat is one), trimmed in the same transaction as the write.
  const cache = {
    get: (owner, k) => store("readonly", (s) => s.get(owner + " " + k)).catch(() => null),
    async put(owner, k, body) {
      try {
        await store("readwrite", (s) => {
          s.put({ at: Date.now(), body }, owner + " " + k);
          const rows = [];
          const cur = s.openCursor();
          cur.onsuccess = () => {
            const c = cur.result;
            if (c) { rows.push([c.primaryKey, (c.value && c.value.at) || 0]); c.continue(); return; }
            if (rows.length <= CACHE_KEEP) return;
            rows.sort((a, b) => a[1] - b[1]);
            for (const [old] of rows.slice(0, rows.length - CACHE_KEEP)) s.delete(old);
          };
          return null;
        });
      } catch (e) { /* no copy this time */ }
    },
  };
  // FNV-1a of the key, as text: names the PC in the cache without storing its key there
  function owner(token) {
    let h = 0x811c9dc5;
    for (let i = 0; i < token.length; i++) { h ^= token.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
    return "pc-" + h.toString(36);
  }

  /* ----------------------------------------------------------- served by the computer */
  function served() {
    const meta = document.querySelector('meta[name="alice-token"]');
    const token = meta ? meta.content : "";
    return {
      kind: "served", bundled: false, token,
      url: (path) => path,
      host: () => location.host,
      fetch(path, init) {
        const o = Object.assign({}, init || {});
        const h = new Headers(o.headers || {});
        if (!h.has("X-Alice-Token")) h.set("X-Alice-Token", token);
        o.headers = h;
        return fetch(path, o);
      },
      // the HttpOnly cookie set when the page opened carries the key (alice/app/phone.py)
      events: () => new EventSource("/api/events"),
      hello: async () => null,
      onChange() { /* one address */ },
    };
  }

  /* ----------------------------------------------------------- the PC's core, from the app */
  function pc(cfg) {
    const token = String(cfg.token || "");
    const who = owner(token);
    const bases = [...new Set([cfg.active, cfg.lan, cfg.relay].filter(Boolean).map((b) => String(b).replace(/\/+$/, "")))];
    let cur = bases[0] || "";
    let lastPick = 0;
    const listeners = [];
    const v1 = (path) => (path.startsWith("/api/") ? "/api/v1/" + path.slice(5) : path);
    const abs = (base, path, key) => {
      let u = base + v1(path);
      if (key) u += (u.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(token);
      return u;
    };
    async function probe(base) {
      const ctl = new AbortController();
      const t = setTimeout(() => ctl.abort(), 2500);
      try {
        const r = await fetch(base + "/api/v1/hello", { headers: { "X-Alice-Token": token }, signal: ctl.signal });
        return r.ok ? await r.json() : null;
      } catch (e) { return null; } finally { clearTimeout(t); }
    }
    // home address or relay: the first that answers (at most every 5 s)
    async function repick() {
      if (bases.length < 2 || Date.now() - lastPick < 5000) return false;
      lastPick = Date.now();
      for (const b of bases) {
        if (await probe(b)) {
          if (b !== cur) { log("now via", b); cur = b; listeners.forEach((f) => { try { f(); } catch (e) { /* none */ } }); return true; }
          return false;
        }
      }
      return false;
    }
    const be = {
      kind: "pc", bundled: true, token,
      url: (path, opts) => abs(cur, path, !!(opts && opts.key)),
      host: () => { try { return new URL(cur).host; } catch (e) { return cur; } },
      async fetch(path, init) {
        const o = Object.assign({}, init || {});
        const method = String(o.method || "GET").toUpperCase();
        const h = new Headers(o.headers || {});
        h.set("X-Alice-Token", token);
        o.headers = h;
        o.credentials = "omit";
        const keep = method === "GET" && CACHED.test(path);
        let r;
        try {
          r = await fetch(abs(cur, path, false), o);
        } catch (e) {
          // The other address answers now (home Wi-Fi left, or back): send it there. The first address didn't answer
          // the hello either, so the request most likely never reached the PC; a send isn't doubled by this.
          if (await repick()) {
            try { r = await fetch(abs(cur, path, false), o); } catch (e2) { r = null; }
          }
          if (!r) {
            const hit = keep ? await cache.get(who, path) : null;
            if (hit) {
              return new Response(hit.body, { status: 200, headers: { "Content-Type": "application/json; charset=utf-8", "X-Alice-Cached": String(hit.at) } });
            }
            throw e;
          }
        }
        if (keep && r.ok) r.clone().text().then((t) => cache.put(who, path, t)).catch(() => {});
        return r;
      },
      events: () => new EventSource(abs(cur, "/api/events", true)),
      async hello() {
        let h = await probe(cur);
        if (!h && await repick()) h = await probe(cur);
        return h;
      },
      onChange(f) { listeners.push(f); },
    };
    return be;
  }

  const cfg = window.ALICE_BACKEND;
  const B = cfg && cfg.kind === "pc" ? pc(cfg) : served();
  B.compat = compat;
  B.cmpVersion = cmpVersion;
  B.API = APP_API;
  window.AliceBackend = B;

  if (!B.bundled) return;
  const app = String(cfg.app_version || "");

  /* The language and the update check come from the hello. The language is remembered for the next start (the bundle's
     boot script picks the catalog before the page's scripts run) and a change reloads the page once. */
  function blockWith(text, button) {
    const run = () => {
      let o = document.getElementById("alice-compat");
      if (!o) {
        o = document.createElement("div");
        o.id = "alice-compat";
        o.setAttribute("role", "alertdialog");
        o.style.cssText = "position:fixed;inset:0;z-index:2147483000;display:flex;flex-direction:column;align-items:center;"
          + "justify-content:center;gap:16px;padding:32px;text-align:center;background:var(--cds-surface-1,#191919);"
          + "color:var(--cds-text-primary,#eee);font:16px/1.45 system-ui,sans-serif";
        document.body.appendChild(o);
      }
      o.replaceChildren();
      const p = document.createElement("p");
      p.textContent = text;
      p.style.maxWidth = "28em";
      o.appendChild(p);
      if (button) {
        const b = document.createElement("button");
        b.textContent = button[0];
        b.style.cssText = "font:inherit;padding:10px 22px;border-radius:999px;border:0;background:#d97757;color:#fff";
        b.addEventListener("click", button[1]);
        o.appendChild(b);
      }
    };
    if (document.body) run(); else document.addEventListener("DOMContentLoaded", run);
  }
  function offlineText() {
    const n = document.getElementById("offline");
    if (n) n.textContent = _("Not connected to the PC · chats saved on this phone are shown");
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", offlineText); else offlineText();

  B.ready = B.hello().then((h) => {
    if (!h) { log("no hello: the PC is not reachable"); return null; }
    try {
      const was = JSON.parse(localStorage.getItem("alice.hello") || "null");
      localStorage.setItem("alice.hello", JSON.stringify({ lang: h.lang, locale: h.locale, languages: h.languages }));
      if (h.lang && h.lang !== (window.ALICE_LANG || "en") && (!was || was.lang !== h.lang) && !sessionStorage.getItem("alice.relang")) {
        sessionStorage.setItem("alice.relang", "1");
        location.reload();
        return h;
      }
    } catch (e) { /* private storage */ }
    const c = compat(h, app, APP_API);
    log("hello", "api", h.api_version, "core", h.core_version, "min app", h.min_app_version, "app", app, c.ok ? "ok" : c.why);
    if (c.why === "app_old") {
      const native = window.AliceNative;
      blockWith(_("Update the app for this ALICE version: {from} → {to}", { from: "v" + app, to: "v" + (c.need || "?") }),
        native && native.checkUpdate ? [_("Update"), () => { try { native.checkUpdate(); } catch (e) { /* none */ } }] : null);
    } else if (c.why === "core_old") {
      blockWith(_("This app needs a newer ALICE on the computer. Update ALICE on the PC, then open the app again."), null);
    }
    return h;
  });
})();
