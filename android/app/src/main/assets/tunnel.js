// ALICE app, away from home: the page's requests go to the PC through the ALICE account (#1126).
// The app intercepts them, but Android never shows it a request's body. So the body is handed to the app
// first (AliceTunnel.stash) and the request carries only its name in an X-Alice-Body header.
(() => {
  "use strict";
  const T = window.AliceTunnel;
  if (!T || window.__aliceTunnel) return;
  window.__aliceTunnel = true;
  let n = 0;
  const same = (url) => { try { return new URL(url, location.href).origin === location.origin; } catch (e) { return false; } };
  const needsBody = (m) => m !== "GET" && m !== "HEAD";
  const b64 = (buf) => {
    const u = new Uint8Array(buf);
    let s = "";
    for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
    return btoa(s);
  };
  // The body as bytes and its Content-Type (FormData gets its multipart boundary here).
  const serialize = async (method, body) => {
    const r = new Request(location.href, { method, body });
    return { buf: await r.arrayBuffer(), type: r.headers.get("content-type") };
  };
  const stash = (buf) => {
    const id = "b" + (++n) + "-" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
    if (!T.stash(id, b64(buf))) throw new TypeError("The request is too large to send to the computer.");
    return id;
  };

  const origFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const req = new Request(input, init);
    if (!needsBody(req.method) || !same(req.url)) return origFetch(input, init);
    const buf = await req.arrayBuffer();
    const headers = new Headers(req.headers);
    if (buf.byteLength) headers.set("X-Alice-Body", stash(buf));
    return origFetch(req.url, { method: req.method, headers, signal: req.signal, cache: req.cache,
                                credentials: req.credentials, redirect: req.redirect });
  };

  const X = XMLHttpRequest.prototype;
  const open = X.open, send = X.send, setHeader = X.setRequestHeader;
  X.open = function (method, url, ...rest) {
    this.__alice = { method: String(method).toUpperCase(), url, typed: false };
    return open.call(this, method, url, ...rest);
  };
  X.setRequestHeader = function (k, v) {
    if (this.__alice && String(k).toLowerCase() === "content-type") this.__alice.typed = true;
    return setHeader.call(this, k, v);
  };
  X.send = function (body) {
    const a = this.__alice;
    if (!a || body == null || !needsBody(a.method) || !same(a.url)) return send.call(this, body);
    serialize(a.method, body).then(({ buf, type }) => {
      if (buf.byteLength) setHeader.call(this, "X-Alice-Body", stash(buf));
      if (type && !a.typed) setHeader.call(this, "Content-Type", type);
      send.call(this, null);
    }).catch(() => {
      // Same as a network error for the page.
      this.dispatchEvent(new ProgressEvent("error"));
      this.dispatchEvent(new ProgressEvent("loadend"));
    });
  };

  if (navigator.sendBeacon) {
    navigator.sendBeacon = (url, data) => {
      if (!same(url)) return false;
      window.fetch(url, { method: "POST", body: data == null ? null : data, keepalive: true }).catch(() => {});
      return true;
    };
  }
})();
