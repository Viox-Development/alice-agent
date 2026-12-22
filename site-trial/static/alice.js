// ALICE's own hand on a web page: her pointer with its name, the way it moves, and her handwriting.
// The numbers are the app's own: alice/hud/style.py (Pointer) and alice/hud/writing.py (Hand).
// Everything she draws is decoration for the eye (aria-hidden); the page has to read the same without it.
(() => {
  const NS = "http://www.w3.org/2000/svg";
  const svg = (tag, attrs = {}) => { const n = document.createElementNS(NS, tag); for (const k in attrs) n.setAttribute(k, attrs[k]); return n; };
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const wait = (ms) => new Promise((ok) => setTimeout(ok, ms));
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  // one animation frame loop per call; `step(share)` gets 0..1. `token.off` ends it at once
  const run = (ms, step, token = {}) => new Promise((ok) => {
    if (ms <= 0) { step(1); return ok(true); }
    let t0 = 0;
    const tick = (t) => { if (token.off) return ok(false); t0 ||= t; const u = Math.min(1, (t - t0) / ms); step(u); u < 1 ? requestAnimationFrame(tick) : ok(true); };
    requestAnimationFrame(tick);
  });

  // style.py _pointer_layer: the arrow's outline, its tip at 0,0, for a size of 1
  const ARROW = [[0, 0], [0, .78], [.21, .6], [.36, .95], [.5, .89], [.35, .55], [.62, .55]];
  const GLIDE_MIN = 160, GLIDE_MAX = 340, RIPPLE = 550;

  const d = (pts) => "M" + pts.map((p) => p.map((v) => v.toFixed(1)).join(" ")).join("L");

  // writing.py Hand: letters come one after the other, each with her colour in it that turns into the text's own.
  // Keeps the element's own text for screen readers and its final size from the first frame on.
  async function write(node, text = node.textContent, { token = {}, pace = 1 } = {}) {
    if (still()) { node.textContent = text; return; }
    node.textContent = "";
    const read = el("span", "al-read", text), show = el("span", "al-show");
    show.setAttribute("aria-hidden", "true");
    const all = [];
    for (const word of text.split(/(\s+)/)) {
      if (/^\s*$/.test(word)) { show.append(word); continue; }
      const w = el("span", "al-word");          // a word never breaks while its letters come
      for (const ch of word) { const s = el("i", "", ch); w.append(s); all.push(s); }
      show.append(w);
    }
    node.append(read, show);
    const ms = Math.min(1200, 300 + text.length / 160 * 1000) * pace, gap = ms / Math.max(1, all.length);
    all.forEach((s, i) => { s.style.animationDelay = `${Math.round(i * gap)}ms`; });
    await wait(ms + 260);
    if (!token.off) node.textContent = text;
  }

  class Alice {
    // `host`: a positioned element her layer covers (position: relative). Coordinates are px inside it.
    constructor(host, { name = "ALICE", tint = "", size = 30 } = {}) {
      this.host = host; this.x = this.y = 0; this.size = size; this.token = {};
      this.layer = el("div", "al-layer"); this.layer.setAttribute("aria-hidden", "true");
      if (tint) this.layer.dataset.tint = tint;
      this.ink = svg("svg", { class: "al-ink" });
      this.hand = el("div", "al-hand");
      const s = svg("svg", { viewBox: "-4 -4 34 40", width: 34 * size / 30, height: 40 * size / 30 });
      s.append(svg("path", { d: d(ARROW.map(([a, b]) => [a * 30, b * 30])) + "Z" }));
      this.hand.append(s);
      if (name) this.hand.append(el("b", "al-name", name));
      this.layer.append(this.ink, this.hand);
      host.append(this.layer);
    }
    // where an element is, inside the host: {x, y, w, h}
    box(node) { const a = node.getBoundingClientRect(), b = this.host.getBoundingClientRect(); return { x: a.left - b.left, y: a.top - b.top, w: a.width, h: a.height }; }
    at(x, y) { this.x = x; this.y = y; this.hand.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`; }
    show(x = this.x, y = this.y) { this.at(x, y); this.hand.classList.add("is-on"); }
    hide() { this.hand.classList.remove("is-on"); }
    stop() { this.token.off = true; this.token = {}; }              // whatever she is doing ends where it is
    clear() { this.stop(); this.ink.replaceChildren(); this.layer.querySelectorAll(".al-note, .al-ring").forEach((n) => n.remove()); }

    // she never jumps: a curved path, soft start and stop, .16 to .34 s by distance. `slow` stretches that for a page nobody asked to hurry
    async go(x, y, { click = false, slow = 1.6 } = {}) {
      const token = this.token, x0 = this.x, y0 = this.y, dx = x - x0, dy = y - y0, dist = Math.hypot(dx, dy);
      const bend = Math.min(.18 * dist, 140), nx = dist > 1 ? -dy / dist : 0, ny = dist > 1 ? dx / dist : 0, cx = (x0 + x) / 2 + nx * bend, cy = (y0 + y) / 2 + ny * bend;
      const ms = dist < 2 || still() ? 0 : Math.min(GLIDE_MAX, GLIDE_MIN + dist / 5) * slow;
      const ok = await run(ms, (u) => { u = u * u * (3 - 2 * u); const a = (1 - u) ** 2, b = 2 * (1 - u) * u, c = u * u; this.at(a * x0 + b * cx + c * x, a * y0 + b * cy + c * y); }, token);
      if (ok && click) this.click();
      return ok;
    }
    click() { const r = el("span", "al-ring"); r.style.left = this.x + "px"; r.style.top = this.y + "px"; this.layer.append(r); setTimeout(() => r.remove(), RIPPLE + 50); }

    // a note in her hand's place: white paper (dark at night), words written on. Returns the element
    async note(text, x, y, { width = 0 } = {}) {
      const n = el("p", "al-note"); n.style.left = x + "px"; n.style.top = y + "px"; if (width) n.style.width = width + "px";
      this.layer.append(n); await write(n, text, { token: this.token }); return n;
    }

  }
  Object.assign(Alice, { write, wait, run, still });
  window.Alice = Alice;
})();
