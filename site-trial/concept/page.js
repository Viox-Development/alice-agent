// One light for the whole page. This file holds where the light is, who carries it (the sun by day, ALICE's pointer by night)
// and what stands on the floor; geometry.js says where its shadows fall. Nothing is drawn while nothing moves.
(() => {
  const G = Geometry, root = document.documentElement, $ = (s, n = document) => n.querySelector(s), $$ = (s, n = document) => [...n.querySelectorAll(s)];
  const NS = "http://www.w3.org/2000/svg", el = (t, a = {}, p) => { const n = document.createElementNS(NS, t); for (const k in a) n.setAttribute(k, a[k]); if (p) p.append(n); return n; };
  const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches, clamp = (v, a, b) => Math.min(b, Math.max(a, v)), mix = (a, b, t) => a + (b - a) * t;
  const track = $("#track"), lamp = $("#lamp"), hero = $("#hero"), sky = $(".sky"), lampName = $("#lamp-name");
  const light = { x: 0, y: 0, dock: 38, lean: 0, leanY: 0 };        // px: x on the page, y in the opening, dock: from the window's top once the opening has gone
  let W = 0, VH = 0, S = null, taken = false, night = root.classList.contains("is-night"), dirty = true, frame = 0, R = 42, scrolled = scrollY;
  let token = {};                                                   // whatever plays now; token.off ends it

  /* ---------------------------------------------------------------- what stands on the floor */
  const stages = [];
  class Stage {
    constructor(sec) { this.sec = sec; this.seen = false; this.items = []; stages.push(this); see.observe(sec); }
    // the light over this stage's floor, for a pane whose foot is at `base`
    light(base) {
      const top = this.top - scrolled, y = Math.max(light.y + light.leanY - scrolled, light.dock);
      let e = top + base - this.phi - y; // far down its light would run away from us for ever: it stops at a low sun
      if (this !== opening) e = Math.max(e, 26); else if (scrolled > light.y - light.dock) e = Math.max(e, Math.min(S.sun.e * .7, S.horizon - light.y, S.horizon));
      return G.light(light.x + light.lean, e, { base: base - this.off, phi: this.phi, reach: this.reach });
    }
    draw(calm) {
      if (this === opening) this.ground.style.setProperty("--say", (1 - clamp((scrolled - hero.clientHeight * .14) / (hero.clientHeight * .26), 0, 1)).toFixed(2));
      for (const i of this.items) i.draw(calm ? this.still(i.base) : this.light(i.base));
    }
    still(base) { return G.light(this.rest.x, this.rest.e, { base: base - this.off, phi: this.phi, reach: this.reach }); }
  }
  const see = new IntersectionObserver((all) => { for (const e of all) { const s = stages.find((s) => s.sec === e.target); s.seen = e.isIntersecting; if (s.seen) ask(); } }, { rootMargin: "80px" });

  // a strip of coloured light and the word in it
  const beam = (g, L, x, w, y1, y0 = 0) => g.setAttribute("d", G.strip(L, x, w, y1, y0));
  class Opening extends Stage {
    constructor(sec) {
      super(sec); $$(".baked").forEach((n) => n.remove()); this.off = 0;
      this.ground = el("svg", { class: "ground", "aria-hidden": "true" }); this.front = el("svg", { class: "front", "aria-hidden": "true" });
      this.sec.append(this.ground, this.front);
    }
    layout() {
      const H = hero.clientHeight, all = this.sec.clientHeight; this.top = 0; S = this.scene = G.hero(W, H, GLYPHS);
      this.phi = S.phi; this.reach = all - S.base; this.ground.replaceChildren(); this.front.replaceChildren();
      this.ground.style.setProperty("--full", H / all * 100 + "%");
      el("rect", { class: "floor-field", y: S.horizon, width: "100%", height: all }, this.ground);
      this.items = S.panes.map((p) => {
        const g = el("g", { "data-tint": p.tint }, this.ground), b = el("path", { class: "beam" }, g), t = el("path", { class: "word" }, g), f = el("g", { "data-tint": p.tint }, this.front);
        el("rect", { class: "glass", x: p.x, y: S.base - p.h, width: p.w, height: p.h, rx: 8 }, f); el("path", { class: "letter", d: p.letter }, f);
        return { base: S.base, draw: (L) => { beam(b, L, p.x, p.w, p.h); t.setAttribute("d", G.cast(L, p.word)); } };
      });
    }
  }

  class Floor extends Stage {
    constructor(sec) {
      super(sec); this.box = document.createElement("div"); this.box.className = "floor"; this.box.setAttribute("aria-hidden", "true");
      this.canvas = document.createElement("canvas"); this.svg = el("svg"); this.box.append(this.canvas, this.svg); sec.prepend(this.box);
      this.pics = []; this.ctx = this.canvas.getContext("2d");
      $$("img, video", sec).forEach((m) => m.addEventListener(m.tagName === "IMG" ? "load" : "loadeddata", () => { layoutSoon(); }));
    }
    layout() {
      const r = this.sec.getBoundingClientRect(), H = r.height, small = W < 900; this.top = r.top + scrollY;
      const own = W < 700 && this.sec.dataset.slim ? JSON.parse(this.sec.dataset.slim) : {};
      this.phi = (own.phi || +this.sec.dataset.phi * (small ? .85 : 1)) * clamp(VH / 900, .7, 1.1);
      const panes = $$("[data-cast], .six li", this.sec).map((n) => { const b = n.getBoundingClientRect(); return { n, x: b.left, w: b.width, h: b.height, base: b.bottom - r.top }; });
      if (!panes.length) return;
      this.off = Math.min(...panes.map((p) => p.base)); this.reach = H - this.off; this.box.style.top = this.off + "px";
      this.k = W < 700 ? 1 : .75; this.canvas.width = W * this.k; this.canvas.height = this.reach * this.k; this.svg.replaceChildren(); this.items = []; this.pics = [];
      const rest = this.rest = { x: S.sun.x, e: (own.rest || +this.sec.dataset.rest) * VH - this.phi - light.home, phi: this.phi };
      const strip = (tint, p, y1, y0 = 0, x = p.x, w = p.w) => { const g = el("g", { "data-tint": tint }, this.svg), b = el("path", { class: "beam" }, g), t = el("path", { class: "word" }, g); return { g, t, draw: (L) => beam(b, L, x, w, y1, y0) }; };
      for (const p of panes) {
        const { n } = p, tint = n.dataset.tint, media = $("video, img", n);
        // where panes stand in two rows on a narrow screen, only the light of a pane's lower part is drawn: it would end under the next row
        const next = Math.min(1e9, ...panes.map((q) => q.base - q.h - p.base).filter((v) => v > 0)), high = next < 1e8 ? Math.min(p.h, G.height(next * .94, rest.e, this.phi)) : p.h;
        const add = (o, word) => this.items.push({ base: p.base, draw: (L) => { o.draw(L); if (word) this.speak(o.t, L, word); } });
        if (n.dataset.rows) {                                         // the lists in the picture: each throws its own colour and says what it is
          for (const [a, b, c, d, color, text] of JSON.parse(n.dataset.rows)[W < 700 ? "slim" : "wide"]) {
            const x = p.x + a * p.w, w = (b - a) * p.w, y1 = (1 - c) * p.h, y0 = (1 - d) * p.h, a0 = G.reach(rest, y0), a1 = G.reach(rest, y1), pad = (a1 - a0) * .24;
            add(strip(color, p, y1, y0, x, w), G.sign(GLYPHS[text], rest, { x, w, a1: a0 + pad, a2: a1 - pad, fill: .8, wide: 1.15 }));
          }
        } else if (n.dataset.count != null) { this.counter(p, rest, strip(tint, p, p.h)); }
        else if (n.matches(".six li")) {
          const o = strip(tint, p, high), art = $("svg", n), word = GLYPHS[n.dataset.word], low = G.reach(rest, p.h * .5);
          add(o, G.word(word, rest, { x: p.x, w: p.w, a1: 8, low, right: W - 6, fill: .62, wide: 1.25, cap: p.w * .24 }));
          if (high === p.h) this.items.push(this.shapes(art, p, o.g, r.top));
        } else if (media) this.pics.push(this.picture(p, media));
        else add(strip(tint, p, high), G.word(GLYPHS[n.dataset.cast], rest, { x: p.x, w: p.w, a1: 12, low: W < 700 ? 128 : this.reach * .8, right: W - 10, fill: .6, wide: 1.2, cap: p.w * .3 }));
      }
    }
    // a word fades when the light stands so low that it lies stretched out over everything below
    speak(t, L, word) { t.setAttribute("d", G.cast(L, word)); t.style.opacity = clamp((L.e / this.rest.e - .3) / .2, 0, 1).toFixed(2); }
    // the light through the shapes of a drawn pane: every outline point by point
    shapes(art, p, g, top) {
      const m = art.getScreenCTM(), out = $$("rect, path, circle", art).map((n) => {
        const len = n.getTotalLength(), N = n.tagName === "circle" ? 36 : clamp(Math.round(len / 3), 16, 60), pts = [];
        for (let i = 0; i < N; i++) { const q = n.getPointAtLength(len * i / N); pts.push([q.x * m.a + m.e, p.base - (q.y * m.d + m.f - top)]); }
        return { pts, o: +(n.getAttribute("opacity") || 1), node: el("path", { class: "beam", style: `fill-opacity:${.62 * (n.getAttribute("opacity") || 1)}` }, g) };
      });
      return { base: p.base, draw: (L) => { for (const s of out) s.node.setAttribute("d", G.poly(L, s.pts)); } };
    }
    // the light through a window: its picture on the floor, line by line, the way a slide falls on a table. A video falls live.
    picture(p, media) {
      const small = document.createElement("canvas"), sw = small.width = 420, sh = small.height = Math.round(420 * p.h / p.w), c = small.getContext("2d"), ctx = this.ctx, poster = media.poster && new Image();
      const take = () => { const src = media.tagName === "VIDEO" ? (media.readyState > 1 ? media : poster) : media; if (src && (src.complete !== false)) try { c.drawImage(src, 0, 0, sw, sh); } catch { /* not there yet */ } };
      if (poster) { poster.onload = () => { take(); ask(); }; poster.src = media.poster; }
      take();
      return { p, take, live: media.tagName === "VIDEO" ? media : null, draw: (L) => {
        const k = this.k, y0 = L.base, step = 1.25 / k; let last = sh;
        ctx.save(); ctx.scale(k, k); ctx.beginPath(); ctx.clip(new Path2D(G.strip(L, p.x, p.w, p.h))); 
        for (let a = 0; a < this.reach; a += step) {
          const q = a / (L.phi + a), y = q * L.e; if (y >= p.h) break;
          const s = 1 / (1 - q), row = (1 - y / p.h) * sh; ctx.drawImage(small, 0, Math.max(0, row - .5), sw, Math.max(1, Math.min(last - row, sh - row)), (p.x - q * L.x) * s - 1, y0 + a, p.w * s + 2, step + .5); last = row;
        }
        ctx.restore();
      } };
    }
    // ten seconds as a day: ALICE takes the light across the sky while the number runs down
    counter(p, rest, o) {
      const mid = { ...rest, x: p.x + p.w / 2 }, a = W < 700 ? [16, 130] : [26, 230]; this.span = [p.x + p.w * .14, p.x + p.w * .86];
      const sign = (t) => { o.word = G.sign(GLYPHS[t], t === "yapmaz" ? rest : mid, { x: p.x, w: p.w, a1: a[0], a2: Math.min(a[1], G.reach(rest, p.h) * .86), wide: 1.1, fill: .8 }); o.now = t; ask(); };
      this.sign = sign; sign(this.now || "10");
      this.items.push({ base: p.base, draw: (L) => { o.draw(L); this.speak(o.t, L, o.word); } });
      Object.defineProperty(this, "now", { get: () => o.now, configurable: true });
    }
    draw(calm) { if (this.pics.length) { this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height); for (const i of this.pics) { if (i.live && !i.live.paused) i.take(); i.draw(calm ? this.still(i.p.base) : this.light(i.p.base)); } } super.draw(calm); }
  }

  /* ---------------------------------------------------------------- one frame, only when something changed */
  const ask = () => { dirty = true; frame ||= requestAnimationFrame(paint); };
  function paint() {
    frame = 0; if (!dirty) return; dirty = false;
    const up = light.y + light.leanY - scrolled <= light.dock;
    track.classList.toggle("is-up", up && scrolled > 0);
    lamp.style.marginTop = light.y + light.leanY - R + "px"; lamp.style.top = light.dock - R + "px"; lamp.style.transform = `translateX(${(light.x + light.lean - R).toFixed(1)}px)`;
    if (opening.seen) sky.style.setProperty("--low", clamp(1 - (S.horizon - light.y) / S.sun.e, 0, 1).toFixed(3));
    let live = false;
    for (const s of stages) if (s.seen) { s.draw(); live ||= s.pics?.some((i) => i.live && !i.live.paused); }
    if (live) ask();
  }
  function layout() {
    const w = document.documentElement.clientWidth, first = !W; W = w; VH = innerHeight; R = lamp.offsetWidth / 2 || 42;
    opening.layout(); light.home = W < 900 ? 22 : 38;
    if (token.busy && !first) { /* the opening is on its way */ } else if (!taken || first) { light.x = S.sun.x; light.y = S.sun.y; light.dock = light.home; } else { light.x = clamp(light.x, 10, W - 10); light.y = clamp(light.y, 24, S.horizon - 10); }
    for (const s of stages) if (s !== opening) { s.layout(); if (s.rest) s.draw(true); }
    ask();
  }
  let later = 0; const layoutSoon = () => { clearTimeout(later); later = setTimeout(layout, 60); };

  /* ---------------------------------------------------------------- moving it */
  const play = (ms, step, t = token) => new Promise((ok) => {
    let t0 = 0; const tick = (now) => { if (t.off) return ok(false); t0 ||= now; const u = Math.min(1, (now - t0) / ms); step(u); ask(); u < 1 ? requestAnimationFrame(tick) : ok(true); };
    ms > 0 && !still() ? requestAnimationFrame(tick) : (step(1), ask(), ok(true));
  });
  const out = (u) => 1 - (1 - u) ** 3, soft = (u) => u * u * (3 - 2 * u);
  const halt = () => { token.off = true; token = {}; };
  const go = (to, ms, ease = out) => { const a = { ...light }; return play(ms, (u) => { u = ease(u); for (const k in to) light[k] = mix(a[k], to[k], u); }); };
  function wear() {
    root.dataset.theme = night ? "dark" : "light"; root.classList.toggle("is-night", night);
    $$("source[data-t]").forEach((s) => { const at = s.dataset.at, on = (s.dataset.t === "dark") === night; s.media = on ? at : "not all"; });
    say();
  }
  const say = () => { lampName.textContent = night ? "Işık, şu an gece ve ALICE'in imlecinde" : "Işık, şu an gündüz ve güneşte"; };
  // the light goes under the floor and the other one comes up: the sun hands over to ALICE, or she to the sun
  let handing = false;
  async function hand() {
    if (handing) return; handing = true; halt(); taken = true; note.gone();
    const up = track.classList.contains("is-up");
    if (up) { await go({ dock: -60 }, 220, (u) => u * u); night = !night; wear(); await go({ dock: light.home }, 700); }
    else {
      await go({ y: S.horizon + R * .8 }, 90 + Math.max(0, S.horizon - light.y) * 3, (u) => u * u); night = !night; wear();
      light.x = clamp(light.x, 30, W - 30); await go({ x: S.sun.x, y: S.sun.y }, 1300);
    }
    handing = false; ask();
  }

  const note = { alice: null, async beside(a, text, t) {
    const small = W < 900, px = S.sun.x + (small ? 34 : 58), py = S.sun.y - 20; await a.note(text, px, py); if (t.off) return;
    if (!night) { const n = $(".al-note", a.layer), w = n ? n.offsetWidth : 130; await a.go(px + w + (small ? 6 : 14), py + (small ? 14 : 22), { slow: 2.4 }); }
    setTimeout(() => { if (!t.off) { a.clear(); a.hide(); } }, 5000);
  }, gone() { if (this.a) { this.a.clear(); this.a.hide(); } } };

  let grab = null;
  lamp.addEventListener("pointerdown", (e) => {
    if (e.button || handing) return; halt(); clearTimeout(back); lamp.setPointerCapture(e.pointerId); lamp.classList.add("is-held");
    light.x += light.lean; light.y += light.leanY; light.lean = light.leanY = 0;
    const up = track.classList.contains("is-up"); grab = { x: e.clientX - light.x, y: e.clientY - (up ? light.dock : light.y - scrolled), up, sx: e.clientX, sy: e.clientY, far: 0 };
  });
  lamp.addEventListener("pointermove", (e) => {
    if (!grab || handing) return; grab.far = Math.max(grab.far, Math.hypot(e.clientX - grab.sx, e.clientY - grab.sy)); if (grab.far < 5) return;
    if (!taken) taken = true; note.gone();
    light.x = clamp(e.clientX - grab.x, 6, W - 6); const y = e.clientY - grab.y;
    if (grab.up) light.dock = clamp(y, 8, VH * .5);
    else { light.y = Math.max(20, y + scrolled); if (light.y > S.horizon + R * .15) { grab = null; lamp.classList.remove("is-held"); return void hand(); } }
    ask();
  });
  // left where the words can't be read, ALICE takes the light back to the one place from which they can
  let back = 0, times = 0;
  const backSoon = () => { clearTimeout(back); back = setTimeout(async () => {
    const r = S.sun; if (handing || grab || scrolled > 60 || times > 1 || Math.hypot(light.x - r.x, light.y - r.y) < 24) return;
    times++; halt(); const t = token, a = note.alice ||= new Alice(hero, { name: "ALICE", size: W < 900 ? 24 : 30 }); note.a = a; a.clear(); a.layer.style.zIndex = 9;
    if (!night) { a.show(light.x + W * .2, S.horizon + 60); await Alice.wait(240); if (t.off) return a.hide(); await a.go(light.x + 4, light.y + 4, { slow: 2.4, click: true }); }
    const x0 = light.x, y0 = light.y; if (t.off || !await play(1500, (u) => { u = soft(u); light.x = mix(x0, r.x, u); light.y = mix(y0, r.y, u); if (!night) a.at(light.x + 4, light.y + 4); }, t)) return a.hide();
    note.beside(a, "Buradan okunuyor.", t);
  }, 4200); };
  const drop = () => { if (!grab) return; const g = grab; grab = null; lamp.classList.remove("is-held"); if (g.far >= 5) { quiet = true; setTimeout(() => { quiet = false; }, 50); if (g.up) go({ dock: light.home }, 500); else backSoon(); } };
  let quiet = false;                                                 // the click that ends a drag is no press
  lamp.addEventListener("pointerup", drop); lamp.addEventListener("pointercancel", drop);
  lamp.addEventListener("click", () => { if (!quiet) hand(); });
  lamp.addEventListener("keydown", (e) => {
    const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key]; if (!d || handing) return;
    e.preventDefault(); halt(); taken = true; note.gone(); light.x += light.lean; light.y += light.leanY; light.lean = light.leanY = 0;
    const step = e.shiftKey ? 60 : 18, up = track.classList.contains("is-up"), y = light.y + d[1] * step * .6;
    if (!up && y > S.horizon) return hand();
    go({ x: clamp(light.x + d[0] * step, 6, W - 6), ...(up ? {} : { y: Math.max(20, y) }) }, 140);
  });

  // until somebody takes it, the light leans a little towards the pointer
  let want = null, leaning = false;
  const lean = () => { if (taken || !want || token.busy) return void (leaning = false); const dx = want[0] - light.lean, dy = want[1] - light.leanY; light.lean += dx * .07; light.leanY += dy * .07; ask(); Math.abs(dx) + Math.abs(dy) > .3 ? requestAnimationFrame(lean) : (leaning = false); };
  if (matchMedia("(hover: hover) and (pointer: fine)").matches && !still()) hero.addEventListener("pointermove", (e) => { if (taken) return; want = [(e.clientX / W - .35) * 70, (e.clientY / VH - .5) * 10]; if (!leaning) { leaning = true; requestAnimationFrame(lean); } });

  /* ---------------------------------------------------------------- what happens by itself: the opening once, the ten seconds once, the video while it is seen */
  async function open() {
    if (still() || scrollY > 40) return;
    token.busy = true; const t = token, r = S.sun; light.y = S.horizon - r.e * .06; light.x = r.x + W * .05; ask();
    const a = note.alice = new Alice(hero, { name: "ALICE", size: W < 900 ? 24 : 30 }); a.layer.style.zIndex = 9; note.a = a;
    await Alice.wait(180); if (t.off) return;
    if (!night) a.show(light.x + 4, light.y + 4);
    const x0 = light.x, y0 = light.y;
    const ok = await play(1900, (u) => { u = 1 - (1 - u) ** 4; light.x = mix(x0, r.x, u); light.y = mix(y0, r.y, u); if (!night) a.at(light.x + 4, light.y + 4); }, t);
    if (!ok) return; token.busy = false; a.click();
    if (!night) await Alice.wait(260); if (!t.off) note.beside(a, night ? "Işık bende. Tut ve çek." : "Işığı tut ve çek.", t);
  }
  let counted = false;
  async function count(stage) {
    halt(); const t = token, x0 = light.x; t.count = true; counted = true; if (still()) return stage.sign("10");
    const sweep = play(10000, (u) => { light.x = mix(...stage.span, u); const n = Math.max(1, 10 - Math.floor(u * 10)); if (stage.now !== String(n)) stage.sign(String(n)); }, t);
    if (await sweep) { stage.sign("yapmaz"); await go({ x: taken ? x0 : S.sun.x }, 1100, soft); } else if (stage.now !== "yapmaz") stage.sign("10");
  }

  const opening = new Opening($(".open"));
  $$(".lit").forEach((n) => new Floor(n));
  if (root.dataset.theme) night = root.dataset.theme === "dark"; wear(); lamp.classList.add("is-live"); layout();
  addEventListener("scroll", () => { scrolled = scrollY; ask(); }, { passive: true });
  addEventListener("resize", layoutSoon); addEventListener("load", layoutSoon); document.fonts?.ready.then(layoutSoon);
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => { if (e.matches !== night) hand(); });
  open();

  const paintVideo = $("#paint"); let byHand = false; paintVideo.addEventListener("play", ask);
  new IntersectionObserver(([e]) => { if (still()) return; if (e.isIntersecting && !byHand) paintVideo.play().catch(() => {}); else if (!e.isIntersecting) paintVideo.pause(); }, { threshold: .35 }).observe(paintVideo);
  const charge = stages.find((s) => s.sec.id === "onay"), bar = $("[data-count]");
  new IntersectionObserver(([e]) => { if (e.isIntersecting && !counted && e.boundingClientRect.bottom < innerHeight * .72) count(charge); else if (!e.isIntersecting && token.count) { halt(); if (!taken) go({ x: S.sun.x }, 400); } }, { threshold: [0, 1], rootMargin: "0px 0px -28% 0px" }).observe(bar);
  $("#again").addEventListener("click", () => count(charge));

  // Esc twice stops everything here too, as it does on the screen she works on
  let esc = 0;
  addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return; const now = performance.now(), twice = now - esc < 700; esc = twice ? 0 : now; if (!twice) return;
    halt(); byHand = true; paintVideo.pause(); note.gone();
    const p = document.createElement("p"); p.className = "al-note"; p.setAttribute("role", "status"); p.textContent = "Durdum."; p.style.cssText = `position:fixed;z-index:30;left:${light.x + 44}px;top:${Math.max(12, light.y - scrolled - 20)}px`; document.body.append(p); setTimeout(() => p.remove(), 2600);
  });
})();
