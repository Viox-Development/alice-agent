"use strict";
/* The phone UI's one way to its backend (#1214). Every request, the event stream and the address of anything the page
   loads from ALICE go through window.AliceBackend, so where the data comes from can change without touching a screen.

   Kinds of backend, all with the same methods (kind, bundled, token, fetch, events, url, host, hello, onChange):
   - "served": the page came from ALICE on the computer (/m). Same origin; the key is written into the page.
   - "pc": the UI is bundled in the Android app (https://appassets.androidplatform.net) and talks to the PC's core over
     its versioned API (/api/v1): at home straight to the computer, away through the relay. The app hands over the
     addresses and the key as window.ALICE_BACKEND, set before any page script and only for the app's own origin.
     The key itself only goes to an https address; at the home address makeLan's pass goes in its place.
   - "cloud" (#1214 step 2, #1126): the UI bundled in the app talks to the ALICE account server's cloud chat, so it
     works with every PC off. The page asks its own origin (base = <app origin>/cloud) and the app sends each request on
     to <server>/v1/app/api/v1/<op>, signed with this phone's device keys (CloudWeb.java); the keys never reach the page.
     Chats only for now: hello, sessions, state, history, events, new, resume, send, stop, upload.
   - "web": the page came from the account server (place "web", mode.js). Same origin; a cookie says who asks. Nothing that
     was read is written into the browser. A message that couldn't go out waits in the outbox: in IndexedDB when the person
     said that the browser is their own, otherwise only while the page is open (mode.js aliceForget ends both).

   In the app the chat list, the open chat's messages and the last state are also kept on the phone (IndexedDB), so they
   stay readable while the PC (or the cloud) can't be reached. A message sent then waits in the phone's outbox (below)
   and goes out, once and in order, when the backend is back.
   The hello says which API versions the core speaks and the oldest app it works with: an app that is too old says
   "update" with one button, instead of failing request by request. */
(function () {
  const APP_API = 1;  // the /api/v<N> this UI speaks
  const CACHE_DB = "alice-backend", CACHE_STORE = "kv", OUTBOX_STORE = "outbox", CACHE_KEEP = 40;
  const CACHED = /^\/api\/(sessions$|state(\?|$)|history\?)/;
  // What the cloud chat answers (alice/account/cloud_app.py); anything else is not asked for at all.
  const CLOUD_OPS = { GET: ["hello", "sessions", "state", "history", "events", "models"], POST: ["new", "resume", "send", "stop", "upload", "session/delete", "model", "here", "report"] };
  // The backend can't be reached: the app's own 502 (no network, server down), or a proxy's.
  const DOWN = (status) => status === 502 || status === 503 || status === 504;

  /* What a refused send from the outbox means (#1274): wait and try again, or a real refusal. Only an answer that will
     never change gives {error}; the outbox keeps even those, as failed, for the user to retry or cancel.
       408, 429, 5xx: the backend or the way to it is in trouble          -> {down}
       401, 403: signed out or the phone's key no longer valid            -> {down, why: "auth"} (back after sign-in)
       409 id_reused: this id already carried another message              -> {error}
       409 moved: the chat goes on somewhere else (#1055)                  -> {error}
       409 otherwise: the PC is busy (a job running, the background limit) -> {down, why: "busy"} (a few tries)
       anything else (400, 404, 413, ...)                                  -> {error} */
  function sendResult(status, body) {
    const error = (body && body.error) || "HTTP " + status;
    if (DOWN(status) || status === 408 || status === 429 || status >= 500) return { down: true, error };
    if (status === 401 || status === 403) return { down: true, why: "auth", error };
    if (status === 409) return body && (body.code === "id_reused" || body.code === "moved") ? { error } : { down: true, why: "busy", error };
    return { error };
  }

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

  // A random (version 4) UUID: the client_message_id the server de-dupes a message by.
  function uuid4(rand) {
    const b = rand ? rand(16) : crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
    return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
  }

  /* The outbox: messages written while the backend couldn't be reached (#1214, #1126). Each keeps the
     client_message_id it was first sent with, so a send whose answer got lost is not doubled by the server. They go out
     one at a time, oldest first: when the backend is back (kick: online, hello, the page in front, the event stream
     open) or on a timer that doubles from `base` up to `max` (about 5 minutes). One that can't be delivered now
     ({down}: unreachable, a server error, signed out, the PC busy) stays first in line; `why` says what it waits for.
     A PC that stays busy for `busyTries` tries in a row is treated as a refusal. A refused one ({error}) is never
     deleted (#1274: the outbox may hold the only copy of the text): it stays, marked failed with the reason, until
     the user sends it again (retry) or cancels it; the ones after it go on.
       store: {load() -> items, save(items)}   timers: {set, clear}
       send(item) -> {ok} | {down: true, why?: "auth" | "busy" | ...} | {error} */
  function makeOutbox(o) {
    const set = (o.timers && o.timers.set) || ((f, ms) => setTimeout(f, ms));
    const clear = (o.timers && o.timers.clear) || ((t) => clearTimeout(t));
    const base = o.base || 2000, max = o.max || 300000, busyTries = o.busyTries || 6;
    const listeners = [];
    let items = [], loaded = null, running = null, flying = null, timer = null, tries = 0, busy = 0, held = "", nextSeq = 1;
    const made = new Map();  // draftId -> the chat made for it: a message written in it meanwhile goes there too
    const next = () => items.find((x) => !x.failed);
    const sortItems = () => {
      items = items.map((x, idx) => ({ x, idx })).sort((a, b) => {
        const sa = typeof a.x.seq === "number" ? a.x.seq : Infinity;
        const sb = typeof b.x.seq === "number" ? b.x.seq : Infinity;
        return sa !== sb ? sa - sb : a.idx - b.idx;
      }).map((p) => p.x);
    };
    const ready = () => loaded || (loaded = Promise.resolve().then(() => o.store.load())
      .then((x) => {
        if (Array.isArray(x)) items = x.filter((i) => i && i.id).concat(items);
        sortItems();
        for (const it of items) { if (typeof it.seq === "number" && it.seq >= nextSeq) nextSeq = it.seq + 1; }
        // Messages left from before a restart wait on the same timer as new ones: with no online event, no hello and
        // no event stream (the backend still down when the app opened) nothing else would ever try them again.
        if (next() && timer === null && !running) later();
        return true;
      }).catch(() => { loaded = null; return false; }));  // read it again next time: it is not empty
    const save = () => Promise.resolve().then(() => o.store.save(items.slice()));
    const emit = (ev) => listeners.forEach((f) => { try { f(ev); } catch (e) { /* a listener's own error */ } });
    function later() {
      if (timer !== null) clear(timer);
      const ms = Math.min(max, base * 2 ** tries);
      tries++;
      timer = set(() => { timer = null; flush(); }, ms);
      return ms;
    }
    function flush() {
      if (running) return running;
      running = (async () => {
        await ready();
        for (let it = next(); it; it = next()) {
          flying = it.id;
          let res;
          try { res = await o.send(it); } catch (e) { res = { down: true }; }
          flying = null;
          if (!res) res = { down: true };
          if (!(res.down && res.why === "busy")) busy = 0;
          if (res.down && res.why === "busy" && ++busy >= busyTries) res = { error: String(res.error || "") };
          if (res.down) {
            const why = String(res.why || "");
            if (why !== held) { held = why; emit({ type: "waiting", item: it, why }); }
            later();
            return;
          }
          tries = 0; held = "";
          if (res.ok) {
            items = items.filter((x) => x.id !== it.id);
            await save();
            emit({ type: "sent", item: it, result: res });
          } else {
            it.failed = String(res.error || "") || "refused";
            await save();
            emit({ type: "failed", item: it, error: String(res.error || "") });
          }
        }
        if (timer !== null) { clear(timer); timer = null; }
        tries = 0;
      })().finally(() => { running = null; });
      return running;
    }
    return {
      async reserve() { await ready(); return nextSeq++; },
      async add(item) {
        if (!(await ready())) throw new Error("the outbox can't be read");  // saving now would overwrite it
        if (!items.some((x) => x.id === item.id)) {
          const seq = typeof item.seq === "number" ? item.seq : nextSeq++;
          if (seq >= nextSeq) nextSeq = seq + 1;
          const queued = Object.assign({ at: Date.now(), seq }, item);
          if (!queued.sid && made.has(queued.draftId)) queued.sid = made.get(queued.draftId);
          items.push(queued);
          sortItems();
          try { await save(); }
          catch (e) {
            items = items.filter((x) => x !== queued);
            throw e;
          }
          emit({ type: "queued", item });
        }
        if (timer === null && !running) later();
      },
      async bindDraft(draftId, sid) {
        await ready();
        const d = String(draftId || "");
        if (!d) return false;
        made.set(d, sid);
        let changed = false;
        for (const it of items) {
          if (!it.sid && String(it.draftId || "") === d) { it.sid = sid; changed = true; }
        }
        if (changed) await save();
        return changed;
      },
      async list() { await ready(); return items.slice(); },
      // a failed message (the user's Retry): back in line where it was, and try now
      async retry(id) {
        await ready();
        const it = items.find((x) => x.id === id);
        if (!it || !it.failed) return false;
        delete it.failed;
        await save();
        emit({ type: "queued", item: it });
        if (timer !== null) { clear(timer); timer = null; }
        tries = 0; busy = 0;
        flush();
        return true;
      },
      // false: it is being sent right now (it can't be called back any more)
      async cancel(id) {
        await ready();
        if (flying === id) return false;
        const before = items.length;
        items = items.filter((x) => x.id !== id);
        if (items.length === before) return false;
        await save();
        emit({ type: "cancelled", id });
        return true;
      },
      // the backend looks reachable again: try now, and start the waits from the beginning
      kick() {
        if (timer !== null) { clear(timer); timer = null; }
        tries = 0;
        return flush();
      },
      listen(f) { listeners.push(f); },
      // waiting to go out (failed ones wait for the user, not for the backend)
      get pending() { return items.filter((x) => !x.failed).length; },
    };
  }

  /* What opens ALICE at an address (alice/app/phone.py, LanProof.java). An https address (the relay) gets the key: its
     certificate says who it is. An http one is on whatever network the phone is in now, so the computer there first has
     to show that it has the key: it answers a number made up here with a signature for the address that was asked. Then
     a pass goes to it, made from the key for this address and a few minutes. "" when it didn't show it: nothing may be
     sent. trusted: the user said that this older ALICE, which can't show it, is theirs on this network; the app checks
     the network on every request (MainActivity.lanGate).
       ask(address) -> {until, proof} or null */
  const LAN_FRESH = 60000;
  function makeLan(o) {
    const now = o.now || (() => Date.now()), text = new TextEncoder();
    const hex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
    const key = () => crypto.subtle.importKey("raw", text.encode(o.key), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
    const plain = (base) => !/^https:/i.test(base);
    let known = null, asking = null;
    async function prove(base) {
      const u = new URL(base), address = u.hostname + ":" + (u.port || "80");
      const nonce = hex(crypto.getRandomValues(new Uint8Array(32)));
      const a = await o.ask(base + "/api/v1/lan/proof?n=" + nonce);
      if (!a || !Number.isSafeInteger(a.until) || !/^[0-9a-f]{64}$/.test(String(a.proof))) return "";
      const k = await key(), said = Uint8Array.from(a.proof.match(/../g), (x) => parseInt(x, 16));
      const line = (...parts) => text.encode(["alice-lan/1", ...parts].join("\n"));
      if (!await crypto.subtle.verify("HMAC", k, said, line("proof", address, nonce, a.until))) return "";
      return `lan1.${a.until}.${hex(new Uint8Array(await crypto.subtle.sign("HMAC", k, line("pass", address, a.until))))}`;
    }
    return {
      async pass(base) {
        if (!plain(base)) return o.key;
        if (known && known.base === base && now() - known.at < LAN_FRESH) return known.pass;
        if (!asking || asking.base !== base) {
          const mine = asking = { base, at: now() };
          mine.answer = prove(base).catch(() => "").then((p) => {
            const pass = p || (o.trusted ? o.key : "");
            if (asking === mine) { asking = null; known = pass ? { base, pass, at: mine.at } : null; }
            return pass;
          });
        }
        return asking.answer;
      },
      // the last one, for an address that is written down at once
      last: (base) => (!plain(base) ? o.key : known && known.base === base ? known.pass : ""),
      drop() { known = asking = null; },
    };
  }

  if (typeof window === "undefined") {  // node: the tests load the pure parts
    if (typeof module !== "undefined") module.exports = { compat, cmpVersion, parseVersion, APP_API, CACHED, CLOUD_OPS, DOWN, sendResult, uuid4, makeOutbox, makeLan };
    return;
  }

  const log = (...a) => { try { console.info("[backend]", ...a); } catch (e) { /* none */ } };

  /* ----------------------------------------------------------- the phone's copy (IndexedDB) */
  let dbp = null;
  function db() {
    if (dbp) return dbp;
    dbp = new Promise((ok, no) => {
      if (!window.indexedDB) { no(new Error("no IndexedDB")); return; }
      const r = indexedDB.open(CACHE_DB, 2);
      r.onupgradeneeded = () => {
        for (const name of [CACHE_STORE, OUTBOX_STORE]) if (!r.result.objectStoreNames.contains(name)) r.result.createObjectStore(name);
      };
      r.onsuccess = () => {
        r.result.onversionchange = () => { r.result.close(); dbp = null; };  // it is being deleted (mode.js aliceForget)
        ok(r.result);
      };
      r.onerror = () => no(r.error);
    });
    dbp.catch(() => { dbp = null; });
    return dbp;
  }
  async function store(mode, fn, name) {
    const d = await db();
    return new Promise((ok, no) => {
      const tx = d.transaction(name || CACHE_STORE, mode);
      const req = fn(tx.objectStore(name || CACHE_STORE));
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
  /* A GET the phone keeps a copy of, when the backend can't answer it (no network, or the relay or a proxy answering
     502/503/504 for a PC that is off): the copy, marked X-Alice-Cached so the page shows it is offline; null when there
     is no copy. The PC and the cloud share it (#1292: the PC used it only when the request threw). */
  async function offlineCopy(who, path) {
    const hit = await cache.get(who, path);
    return hit ? new Response(hit.body, { status: 200, headers: { "Content-Type": "application/json; charset=utf-8", "X-Alice-Cached": String(hit.at) } }) : null;
  }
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
      url: (path) => aliceAt(path),
      host: () => location.host,
      fetch(path, init) {
        const o = Object.assign({}, init || {});
        const h = new Headers(o.headers || {});
        if (!h.has("X-Alice-Token")) h.set("X-Alice-Token", token);
        o.headers = h;
        const answer = fetch(aliceAt(path), o);
        if (typeof aliceSignedOut === "function") answer.then((r) => aliceSignedOut(r.status, r), () => { /* the caller's */ });
        return answer;
      },
      // the HttpOnly cookie set when the page opened carries the key (alice/app/phone.py), or says who asks (alice/account/web.py)
      events: () => new EventSource(aliceAt("/api/events?beat=1")),
      hello: async () => null,
      onChange() { /* one address */ },
    };
  }

  /* ----------------------------------------------------------- a browser, through the account server */
  function web() {
    const be = served(), ask = be.fetch, kept = new Map();
    return Object.assign(be, {
      kind: "web", account: ALICE_WHO.account,
      trouble: "",  // the server's own words on why ALICE doesn't answer
      // The chats that were read stay readable while the page is open, also when ALICE or the way to her is gone.
      async fetch(path, init) {
        const keep = String((init && init.method) || "GET").toUpperCase() === "GET" && CACHED.test(path);
        let r = null, err = null;
        try { r = await ask(path, init); } catch (e) { err = e; }
        const down = !r || DOWN(r.status);
        be.trouble = !down || !r ? "" : String((await r.clone().json().catch(() => null) || {}).error || "");
        if (down && keep && kept.has(path)) {
          return new Response(kept.get(path), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8", "X-Alice-Cached": "1" } });
        }
        if (!r) throw err;
        if (keep && r.ok) {
          r.clone().text().then((t) => {
            kept.delete(path);
            kept.set(path, t);
            if (kept.size > 12) kept.delete(kept.keys().next().value);
          }).catch(() => {});
        }
        return r;
      },
    });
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
    const abs = (base, path, pass) => {
      let u = base + v1(path);
      if (pass) u += (u.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(pass);
      return u;
    };
    // a short question with a JSON answer; null: none came
    async function ask(url, init) {
      const ctl = new AbortController();
      const t = setTimeout(() => ctl.abort(), 2500);
      try {
        const r = await fetch(url, Object.assign({ signal: ctl.signal, credentials: "omit" }, init));
        return r.ok ? await r.json() : null;
      } catch (e) { return null; } finally { clearTimeout(t); }
    }
    const lan = makeLan({ key: token, trusted: cfg.trusted === true, ask: (url) => ask(url, { redirect: "error", cache: "no-store" }) });
    window.addEventListener("online", () => lan.drop());  // perhaps another network
    async function probe(base) {
      const pass = await lan.pass(base);
      return pass ? ask(base + "/api/v1/hello", { headers: { "X-Alice-Token": pass } }) : null;
    }
    async function request(path, o) {
      const base = cur, pass = await lan.pass(base);
      if (!pass) throw new TypeError("The computer at this address didn't show that it is the paired one.");
      const h = new Headers(o.headers || {});
      h.set("X-Alice-Token", pass);
      const r = await fetch(abs(base, path, ""), Object.assign({}, o, { headers: h, credentials: "omit" }));
      if (r.status === 403) lan.drop();  // it doesn't take this pass (any more): ask again next time
      return r;
    }
    /* An event stream whose address holds a fresh pass. The browser's own reconnecting would send the old one to whatever
       is at the address by then, so a cut stream is closed, and the page opens the next one (m.js connect). */
    function stream(path) {
      const s = { readyState: 0, onopen: null, onmessage: null, onerror: null, close() { s.readyState = 2; if (es) es.close(); } };
      const say = (e) => { const f = s["on" + e.type]; if (f) f.call(s, e); };
      const base = cur;
      let es = null;
      lan.pass(base).then((pass) => {
        if (s.readyState === 2) return;
        if (!pass) { s.close(); say(new Event("error")); return; }
        es = new EventSource(abs(base, path, pass));
        es.onopen = (e) => { s.readyState = 1; say(e); };
        es.onmessage = say;
        es.onerror = (e) => { if (s.readyState !== 2) { s.close(); say(e); } };
      });
      return s;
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
      url: (path, opts) => abs(cur, path, opts && opts.key ? lan.last(cur) : ""),
      host: () => { try { return new URL(cur).host; } catch (e) { return cur; } },
      async fetch(path, init) {
        const o = Object.assign({}, init || {});
        const method = String(o.method || "GET").toUpperCase();
        const keep = method === "GET" && CACHED.test(path);
        let r;
        try {
          r = await request(path, o);
        } catch (e) {
          // The other address answers now (home Wi-Fi left, or back): send it there. The first address didn't answer
          // the hello either, so the request most likely never reached the PC; a send isn't doubled by this.
          if (await repick()) {
            try { r = await request(path, o); } catch (e2) { r = null; }
          }
          if (!r) {
            const copy = keep ? await offlineCopy(who, path) : null;
            if (copy) return copy;
            throw e;
          }
        }
        if (keep && DOWN(r.status)) {  // the relay answers for a PC that is off: the phone's copy, as when it throws
          const copy = await offlineCopy(who, path);
          if (copy) return copy;
        }
        if (keep && r.ok) r.clone().text().then((t) => cache.put(who, path, t)).catch(() => {});
        return r;
      },
      events: () => stream("/api/events?beat=1"),
      async hello() {
        let h = await probe(cur);
        if (!h && await repick()) h = await probe(cur);
        return h;
      },
      onChange(f) { listeners.push(f); },
    };
    return be;
  }

  /* ----------------------------------------------------------- the cloud, from the app */
  function cloud(cfg) {
    const account = String(cfg.account || "");
    const who = "cloud-" + account;
    const base = String(cfg.base || location.origin + "/cloud").replace(/\/+$/, "");
    const target = (path) => base + "/api/v1/" + path.slice(5);  // "/api/history?sid=x" -> <base>/api/v1/history?sid=x
    const op = (path) => (path.startsWith("/api/") ? path.slice(5).split(/[?#]/)[0] : "");
    const json = (status, body, extra) => new Response(JSON.stringify(body), {
      status, headers: Object.assign({ "Content-Type": "application/json; charset=utf-8" }, extra || {}) });
    // Android shows the app no request body: it goes to the app first (AliceTunnel.stash, TunnelWeb.Bodies) and the
    // request names it in the address (_ab). The page's origin isn't the cloud's, so a custom header would need a CORS
    // preflight and application/json too: the request stays a "simple" one (text/plain, no custom header). In a plain
    // browser (the UI pictures) the body goes as usual.
    let n = 0;
    function stashBody(body) {
      const T = window.AliceTunnel;
      if (!T || !T.stash) return "";
      const bytes = new TextEncoder().encode(body);
      let s = "";
      for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      const id = "c" + (++n) + "-" + Date.now().toString(36);
      if (!T.stash(id, btoa(s))) throw new TypeError("The request is too large.");
      return id;
    }
    return {
      kind: "cloud", bundled: true, token: "", account,
      url: (path) => target(path),
      host: () => String(cfg.server || "").replace(/^https?:\/\//, "").replace(/\/.*$/, "") || _("Cloud"),
      async fetch(path, init) {
        const o = Object.assign({}, init || {});
        const method = String(o.method || "GET").toUpperCase();
        // Only what the cloud chat answers; the PC's other pages (projects, the screen, settings) say so at once.
        if (!(CLOUD_OPS[method] || []).includes(op(path))) {
          return json(404, { ok: false, error: _("Not available in the cloud yet") }, { "X-Alice-Unsupported": "1" });
        }
        const req = { method, credentials: "omit", cache: "no-store" };
        if (o.signal) req.signal = o.signal;
        let url = target(path);
        if (method === "POST") {
          const text = typeof o.body === "string" ? o.body : "{}";
          const id = stashBody(text);
          req.headers = { "Content-Type": "text/plain;charset=UTF-8" };
          if (id) url += (url.includes("?") ? "&" : "?") + "_ab=" + id; else req.body = text;
        }
        const keep = method === "GET" && CACHED.test(path);
        let r = null, err = null;
        try { r = await fetch(url, req); } catch (e) { err = e; }
        if (!r || (keep && DOWN(r.status))) {
          const copy = keep ? await offlineCopy(who, path) : null;
          if (copy) return copy;
          if (!r) throw err;
        }
        if (keep && r.ok) r.clone().text().then((t) => cache.put(who, path, t)).catch(() => {});
        return r;
      },
      events: () => new EventSource(target("/api/events")),
      async hello() {
        const ctl = new AbortController();
        const t = setTimeout(() => ctl.abort(), 8000);
        try {
          const r = await fetch(target("/api/hello"), { credentials: "omit", cache: "no-store", signal: ctl.signal });
          return r.ok ? await r.json() : null;
        } catch (e) { return null; } finally { clearTimeout(t); }
      },
      onChange() { /* one address */ },
    };
  }

  const cfg = window.ALICE_BACKEND;
  const B = cfg && cfg.kind === "pc" ? pc(cfg) : cfg && cfg.kind === "cloud" ? cloud(cfg)
    : typeof ALICE_WEB !== "undefined" && ALICE_WEB ? web() : served();
  B.compat = compat;
  B.cmpVersion = cmpVersion;
  B.API = APP_API;
  // Whether a control's operation can be answered here: the screens don't show what the cloud chat doesn't have.
  B.can = (op) => B.kind !== "cloud" || CLOUD_OPS.GET.includes(op) || CLOUD_OPS.POST.includes(op);
  B.newId = () => uuid4();
  // The phone's open chat is kept per backend: a PC's chat id means nothing to the cloud, nor one account's to another.
  B.sidKey = B.kind === "cloud" || B.kind === "web" ? `alice.sid.${B.kind}-${B.account}` : "alice.sid";
  B.outbox = null;
  window.AliceBackend = B;

  const onWeb = B.kind === "web";
  if (!B.bundled && !onWeb) return;
  const app = String((cfg && cfg.app_version) || "");

  /* The outbox (makeOutbox), kept in IndexedDB per backend, so a PC's queued message never goes to the cloud. */
  const boxKey = B.kind === "pc" ? owner(B.token) : B.kind + "-" + B.account;
  async function deliver(it) {
    const post = (path, body) => B.fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Alice-Client": "phone" },
      body: JSON.stringify(body) });
    let sid = it.sid || "";
    if (!sid && B.kind === "cloud") {  // written before the first cloud chat existed
      const r = await post("/api/new", { detached: true });
      const j = await r.json().catch(() => ({}));
      sid = r.ok ? String(j.sid || j.session || "") : "";
      if (!sid) return sendResult(r.status, j);
      await B.outbox.bindDraft(it.draftId || "", sid);
    }
    const r = await post("/api/send", { text: it.text, sid, client_message_id: it.id, images: [], files: [] });
    const j = await r.json().catch(() => null);
    if (r.ok && !(j && j.ok === false)) return { ok: true, sid };
    return sendResult(r.status, j);
  }
  /* Nothing waiting in the outbox goes out before a hello has said that this app and the backend work together
     (#1293). An app the hello tells to update keeps its queue on the phone; every way a delivery starts (the hello,
     online, the page in front, the event stream, the retry timer, a new send) passes here. fit: null until a hello
     answered, then whether it fits. */
  let fit = onWeb ? true : null;  // on the web the server sends the page and the core together
  async function compatible() {
    if (fit === null) {
      const h = await B.hello();
      if (h && fit === null) fit = compat(h, app, APP_API).ok;
    }
    return fit === true;
  }
  B.outbox = makeOutbox({
    store: onWeb && !ALICE_WHO.own ? { load: () => [], save: () => {} } : {
      load: () => store("readonly", (s) => s.get(boxKey), OUTBOX_STORE),
      save: (items) => store("readwrite", (s) => (items.length ? s.put(items, boxKey) : s.delete(boxKey)), OUTBOX_STORE),
    },
    send: async (it) => ((await compatible()) ? deliver(it) : { down: true }),
  });
  const kick = () => { if (B.outbox.pending) B.outbox.kick(); };
  window.addEventListener("online", kick);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) kick(); });
  B.outbox.list().then((l) => { if (l.length) log("outbox:", l.length, "waiting"); });

  if (onWeb) {
    // On someone else's computer a waiting message is only on this page: closing it asks first.
    if (!ALICE_WHO.own) window.addEventListener("beforeunload", (e) => { if (B.outbox.pending && !aliceLeaving) e.preventDefault(); });
    return;
  }

  /* The language and the update check come from the hello. The language is remembered for the next start (the bundle's
     boot script picks the catalog before the page's scripts run) and a change reloads the page once. */
  function blockWith(text, button) {
    const run = () => {
      let o = document.getElementById("alice-compat");
      if (!o) {
        o = document.createElement("div");
        o.id = "alice-compat";
        o.setAttribute("role", "alertdialog");
        o.style.cssText = "position:fixed;inset:0;z-index:var(--at-z-stop,1000);display:flex;flex-direction:column;align-items:center;"
          + "justify-content:center;gap:16px;padding:32px;text-align:center;background:var(--at-surface,#191919);"
          + "color:var(--at-text,#eee);font:16px/1.45 system-ui,sans-serif";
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
    if (n) n.textContent = B.kind === "cloud" ? _("Not connected to the cloud · chats saved on this phone are shown")
      : _("Not connected to the PC · chats saved on this phone are shown");
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", offlineText); else offlineText();

  B.ready = B.hello().then((h) => {
    if (!h) { log("no hello: the backend is not reachable"); return null; }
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
    fit = c.ok;
    log("hello", "api", h.api_version, "core", h.core_version, "min app", h.min_app_version, "app", app, c.ok ? "ok" : c.why);
    if (c.ok) B.outbox.kick();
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
