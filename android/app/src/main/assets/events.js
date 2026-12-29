// ALICE app, over the ALICE account: event streams that arrive as they are written (#1834).
// WebView keeps back an intercepted answer until a large buffer is full, so a short event waits for the next ones. At the
// account's two addresses this takes EventSource's place, and the app hands it the events itself (LiveEvents.java).
(() => {
  "use strict";
  const app = window.AliceEvents, Native = window.EventSource;
  if (!app || !Native || window.__aliceEvents) return;
  window.__aliceEvents = true;
  const ORIGINS = ["https://pc.alice.invalid", "https://cloud.alice.invalid"];
  const AGAIN = 3000;  // how long a cut stream waits before it is opened again, as the browser's own does
  const streams = new Map();
  let n = 0;

  class Stream extends EventTarget {
    constructor(url) {
      super();
      this.url = url;
      this.withCredentials = false;
      this.onopen = this.onmessage = this.onerror = null;
      this._last = "";
      this._wait = AGAIN;
      this._open();
    }
    _open() {
      this.readyState = 0;
      this._rest = "";
      this._data = [];
      this._type = this._event = "";
      this._cr = false;
      this._id = "e" + (++n) + "-" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
      streams.set(this._id, this);
      app.postMessage(JSON.stringify({ open: this._id, url: this.url, last: this._last }));
    }
    _fire(e) {
      const on = this["on" + e.type];
      if (typeof on === "function") { try { on.call(this, e); } catch (err) { setTimeout(() => { throw err; }); } }
      this.dispatchEvent(e);
    }
    _take(m) {
      if (m.t === "open") {
        this.readyState = 1;
        this._fire(new Event("open"));
      } else if (m.t === "data") {
        this._read(m.d);
      } else {  // the end, or no stream to be had
        streams.delete(this._id);
        this.readyState = m.t === "end" ? 0 : 2;
        if (m.t === "end") this._timer = setTimeout(() => this._open(), this._wait);
        this._fire(new Event("error"));
      }
    }
    // The text/event-stream format: lines, and an empty one ends an event.
    _read(text) {
      if (this._cr && text[0] === "\n") text = text.slice(1);  // a CRLF cut in two
      this._cr = text.endsWith("\r");
      const lines = (this._rest + text).split(/\r\n|\n|\r/);
      this._rest = lines.pop();
      for (const line of lines) {
        if (this.readyState !== 1) return;  // closed by what it was told
        if (!line) { this._send(); continue; }
        const at = line.indexOf(":");
        if (at === 0) { this._fire(new Event("beat")); continue; }  // a comment, the server's sign of life: the page learns that the stream lives
        const field = at < 0 ? line : line.slice(0, at);
        let value = at < 0 ? "" : line.slice(at + 1);
        if (value[0] === " ") value = value.slice(1);
        if (field === "data") this._data.push(value);
        else if (field === "event") this._event = value;
        else if (field === "id" && !value.includes("\0")) this._last = value;
        else if (field === "retry" && /^\d+$/.test(value)) this._wait = Number(value);
      }
    }
    _send() {
      const data = this._data, type = this._event || "message";
      this._data = [];
      this._event = "";
      if (data.length) this._fire(new MessageEvent(type, { data: data.join("\n"), lastEventId: this._last, origin: new URL(this.url).origin }));
    }
    close() {
      clearTimeout(this._timer);
      this.readyState = 2;
      if (streams.delete(this._id)) app.postMessage(JSON.stringify({ close: this._id }));
    }
  }

  app.onmessage = (e) => {
    let m;
    try { m = JSON.parse(e.data); } catch (err) { return; }
    const s = streams.get(m.id);
    if (s) s._take(m);
  };

  function Events(url, init) {
    const full = new URL(url, location.href);
    return ORIGINS.includes(full.origin) ? new Stream(full.href) : new Native(url, init);
  }
  Object.assign(Events, { CONNECTING: 0, OPEN: 1, CLOSED: 2 });
  Events.prototype = Native.prototype;
  window.EventSource = Events;
})();
