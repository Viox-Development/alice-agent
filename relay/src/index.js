// ALICE relay server (Cloudflare Workers, free plan).
//
// When the phone is away from home it can't reach the computer directly (CGNAT, closed ports). ALICE on the computer
// connects to this server itself and keeps the connection open (/_alice/pc, WebSocket, with PC_KEY). Every request the
// phone sends here is passed to the computer over that connection, and the answer streams back in chunks (live event stream and call audio included).
// Authentication doesn't change: ALICE on the computer checks the phone's key (t / X-Alice-Token).
//
// Setup: `alice relay deploy` (see alice/app/relay.py). Single user: each setup belongs to one computer.

const CHUNK = 256 * 1024; // body chunk per WebSocket message
const MAX_BODY = 25 * 1024 * 1024;
const HEAD_TIMEOUT = 45000;
const DROP_REQ = new Set(["connection", "keep-alive", "upgrade", "transfer-encoding", "accept-encoding", "cf-connecting-ip",
  "cf-ipcountry", "cf-ray", "cf-visitor", "x-forwarded-proto", "x-real-ip", "cdn-loop"]);
const DROP_RES = new Set(["connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding"]);
const NO_BODY = new Set([101, 204, 205, 304]);

function b64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
function unb64(s) {
  const bin = atob(s || "");
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
function sameSecret(a, b) {
  const x = new TextEncoder().encode(a || "");
  const y = new TextEncoder().encode(b || "");
  if (!y.length || x.length !== y.length) return false;
  return crypto.subtle.timingSafeEqual(x, y);
}
function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });
}
const OFFLINE = {
  en: ["The computer is offline", "The computer ALICE runs on isn't connected to the relay right now.<br>It may be off or without internet.", "Try again"],
  tr: ["Bilgisayar çevrimdışı", "ALICE'in çalıştığı bilgisayar şu an aktarma sunucusuna bağlı değil.<br>Kapalı ya da internetsiz olabilir.", "Yeniden dene"],
};
function offline(req) {
  const lang = /^tr\b/i.test(req.headers.get("Accept-Language") || "") ? "tr" : "en", [title, text, again] = OFFLINE[lang];
  return `<!doctype html><html lang="${lang}"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ALICE</title><body style="font:16px system-ui;background:#0d0f14;color:#e8e8ea;display:grid;place-items:center;height:90vh;text-align:center">
<div><h2>${title}</h2><p>${text}</p>
<button onclick="location.reload()" style="font:inherit;padding:10px 18px;border-radius:10px;border:0">${again}</button></div>`;
}

export class Hub {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.pending = new Map();
    this.seq = 0;
    // Answer the computer's liveness ping without waking the object (so it doesn't count as time on the free plan).
    state.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  pc() {
    const all = this.state.getWebSockets("pc");
    return all.length ? all[all.length - 1] : null;
  }

  async fetch(req) {
    const url = new URL(req.url);
    if (url.pathname === "/_alice/pc") return this.connectPc(req);
    if (url.pathname === "/_alice/status") return json({ ok: true, pc: !!this.pc() });
    const pc = this.pc();
    if (!pc) {
      const wantsHtml = (req.headers.get("Accept") || "").includes("text/html");
      return wantsHtml ? new Response(offline(req), { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } })
        : json({ ok: false, error: "the computer is offline", offline: true }, 503);
    }
    let body = null;
    if (req.method !== "GET" && req.method !== "HEAD") {
      body = new Uint8Array(await req.arrayBuffer());
      if (body.length > MAX_BODY) return json({ ok: false, error: "the request is too large" }, 413);
    }
    const headers = {};
    for (const [k, v] of req.headers) if (!DROP_REQ.has(k.toLowerCase())) headers[k] = v;
    const rid = String(++this.seq) + "-" + crypto.randomUUID().slice(0, 8);
    const { readable, writable } = new TransformStream();
    const writer = writable.getWriter();
    let gotHead;
    const head = new Promise((r) => { gotHead = r; });
    this.pending.set(rid, { writer, gotHead, pc });
    try {
      pc.send(JSON.stringify({ t: "req", rid, m: req.method, p: url.pathname + url.search, h: headers, n: body ? body.length : 0 }));
      if (body) for (let i = 0; i < body.length; i += CHUNK) pc.send(JSON.stringify({ t: "body", rid, b: b64(body.subarray(i, i + CHUNK)) }));
      pc.send(JSON.stringify({ t: "bend", rid }));
    } catch (e) {
      this.pending.delete(rid);
      return json({ ok: false, error: "could not be passed on to the computer" }, 502);
    }
    const timer = setTimeout(() => gotHead({ s: 504, h: {}, timeout: true }), HEAD_TIMEOUT);
    const h = await head;
    clearTimeout(timer);
    if (h.timeout || h.gone) {
      this.pending.delete(rid);
      try { pc.send(JSON.stringify({ t: "cancel", rid })); } catch (e) { /* closed */ }
      return json({ ok: false, error: h.gone ? "the connection to the computer was lost" : "the computer did not answer" }, h.gone ? 502 : 504);
    }
    const out = new Headers();
    for (const [k, v] of Object.entries(h.h || {})) if (!DROP_RES.has(k.toLowerCase())) out.append(k, v);
    if (NO_BODY.has(h.s) || req.method === "HEAD") {
      this.pending.delete(rid);
      try { writer.close(); } catch (e) { /* gone */ }
      return new Response(null, { status: h.s, headers: out });
    }
    return new Response(readable, { status: h.s, headers: out });
  }

  connectPc(req) {
    if ((req.headers.get("Upgrade") || "").toLowerCase() !== "websocket") return json({ ok: false, error: "WebSocket required" }, 426);
    if (!sameSecret(req.headers.get("X-Relay-Key"), this.env.PC_KEY)) return json({ ok: false, error: "not allowed" }, 401);
    for (const old of this.state.getWebSockets("pc")) { try { old.close(4000, "new connection"); } catch (e) { /* gone */ } }
    this.failAll();
    const [client, server] = Object.values(new WebSocketPair());
    this.state.acceptWebSocket(server, ["pc"]);
    return new Response(null, { status: 101, webSocket: client });
  }

  failAll(ws) {
    // If ws is given, only the ones waiting on that connection (so a late close of the old connection doesn't break the new one)
    for (const [rid, p] of this.pending) {
      if (ws && p.pc !== ws) continue;
      this.pending.delete(rid);
      p.gotHead({ s: 502, h: {}, gone: true });
      try { p.writer.close(); } catch (e) { /* gone */ }
    }
  }

  async webSocketMessage(ws, data) {
    let m;
    try { m = JSON.parse(typeof data === "string" ? data : new TextDecoder().decode(data)); } catch (e) { return; }
    const p = this.pending.get(m.rid);
    if (!p) return;
    if (m.t === "head") p.gotHead({ s: m.s | 0 || 502, h: m.h || {} });
    else if (m.t === "data") {
      p.writer.write(unb64(m.b)).catch(() => {
        // the phone closed the connection (e.g. event stream): the computer stops streaming
        this.pending.delete(m.rid);
        try { ws.send(JSON.stringify({ t: "cancel", rid: m.rid })); } catch (e) { /* gone */ }
      });
    } else if (m.t === "end") {
      this.pending.delete(m.rid);
      p.writer.close().catch(() => {});
    }
  }

  async webSocketClose(ws) { this.failAll(ws); }
  async webSocketError(ws) { this.failAll(ws); }
}

export default {
  async fetch(req, env) {
    const hub = env.HUB.get(env.HUB.idFromName("alice"));
    return hub.fetch(req);
  },
};
