// One light for the whole page. This file holds where the light is, who carries it (the sun by day, ALICE's pointer by night)
// and what stands on the floor; geometry.js says where its light falls. Nothing is drawn while nothing moves.
(() => {
  const G = Geometry, root = document.documentElement, NS = "http://www.w3.org/2000/svg";
  const el = (t, a = {}, p) => { const n = document.createElementNS(NS, t); for (const k in a) n.setAttribute(k, a[k]); if (p) p.append(n); return n; };
  const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches, clamp = (v, a, b) => Math.min(b, Math.max(a, v)), mix = (a, b, t) => a + (b - a) * t;
  const store = { get: (k) => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* a private window */ } } };
  let greeted = false; try { greeted = sessionStorage.getItem("greeted"); } catch { /* the same */ }

  // Starts one page (an element with class "page") and gives back what ends it.
  function start(view) {
    const $ = (s, n = view) => n.querySelector(s), $$ = (s, n = view) => [...n.querySelectorAll(s)], off = new AbortController(), on = { signal: off.signal }, eyes = [];
    const watch = (fn, o, ...nodes) => { const e = new IntersectionObserver(fn, o); nodes.forEach((n) => e.observe(n)); eyes.push(e); return e; };
    const T = JSON.parse(view.dataset.say), track = $(".track"), lamp = $(".lamp"), lampName = $(".lamp-name"), first = $("[data-first]"), sky = $(".sky", first);
    const light = { x: 0, y: 0, dock: 38, lean: 0, leanY: 0 };      // px: x on the page, y in the first part, dock: from the window's top once that has gone
    let W = 0, VH = 0, S = null, taken = false, night = root.classList.contains("is-night"), dirty = true, frame = 0, R = 42, scrolled = scrollY, dead = false;
    let token = {};                                                 // whatever plays now; token.off ends it

    /* ---------------------------------------------------------------- what stands on the floor */
    const stages = [];
    class Stage {
      constructor(sec) { this.sec = sec; this.seen = false; this.items = []; stages.push(this); see.observe(sec); }
      // the light over this stage's floor, for a pane whose foot is at `base`
      light(base) {
        const top = this.top - scrolled, y = Math.max(light.y + light.leanY - scrolled, light.dock);
        let e = top + base - this.phi - y;                          // far down its light would run away from us for ever: it stops at a low sun
        if (this !== stages[0]) e = Math.max(e, 26); else if (scrolled > light.y - light.dock) e = Math.max(e, Math.min(S.sun.e * .7, S.horizon - light.y, S.horizon));
        return G.light(light.x + light.lean, e, { base: base - this.off, phi: this.phi, reach: this.reach });
      }
      draw(calm) { for (const i of this.items) i.draw(calm ? this.still(i.base) : this.light(i.base)); }
      still(base) { return G.light(this.rest.x, this.rest.e, { base: base - this.off, phi: this.phi, reach: this.reach }); }
    }
    const see = watch((all) => { for (const e of all) { const s = stages.find((s) => s.sec === e.target); s.seen = e.isIntersecting; if (s.seen) ask(); } }, { rootMargin: "80px" });
    const beam = (g, L, x, w, y1, y0 = 0) => g.setAttribute("d", G.strip(L, x, w, y1, y0));

    // the home page's first part: five letters of glass, drawn to fit the window
    class Opening extends Stage {
      constructor(sec) {
        super(sec); this.off = 0; this.hero = $(".hero", sec);
        this.ground = el("svg", { class: "ground", "aria-hidden": "true" }); this.front = el("svg", { class: "front", "aria-hidden": "true" }); this.sec.append(this.ground, this.front);
      }
      layout() {
        const H = this.hero.clientHeight, all = this.sec.clientHeight; this.top = this.sec.getBoundingClientRect().top + scrollY; S = G.hero(W, H);
        this.phi = S.phi; this.reach = all - S.base; this.ground.replaceChildren(); this.front.replaceChildren(); this.ground.style.setProperty("--full", H / all * 100 + "%");
        el("rect", { class: "floor-field", y: S.horizon, width: "100%", height: all }, this.ground); this.rest = { ...S.sun, phi: S.phi };
        this.items = S.panes.map((p) => {
          const g = el("g", { "data-tint": p.tint }, this.ground), b = el("path", { class: "beam" }, g), t = el("path", { class: "word" }, g), f = el("g", { "data-tint": p.tint }, this.front);
          el("path", { class: "glass", d: G.pane(p, S.base) }, f); el("path", { class: "letter", d: p.letter }, f);
          return { base: S.base, draw: (L) => { beam(b, L, p.x, p.w, p.h); t.setAttribute("d", G.cast(L, p.word)); } };
        });
      }
      draw(calm) { this.ground.style.setProperty("--say", (1 - clamp((scrolled - this.hero.clientHeight * .14) / (this.hero.clientHeight * .26), 0, 1)).toFixed(2)); super.draw(calm); }
    }

    // any other part: panes, pictures, lists and a board, each with its own light on the floor below
    class Floor extends Stage {
      constructor(sec) {
        super(sec); this.box = document.createElement("div"); this.box.className = "floor"; this.box.setAttribute("aria-hidden", "true");
        this.canvas = document.createElement("canvas"); this.svg = el("svg"); this.box.append(this.canvas, this.svg); sec.prepend(this.box);
        this.pics = []; this.ctx = this.canvas.getContext("2d");
        $$("img, video", sec).forEach((m) => m.addEventListener(m.tagName === "IMG" ? "load" : "loadeddata", () => layoutSoon(), on));
      }
      layout() {
        const r = this.sec.getBoundingClientRect(), H = r.height, small = W < 900, slim = W < 700, head = this === stages[0]; this.top = r.top + scrollY;
        const own = { phi: +this.sec.dataset.phi, rest: +this.sec.dataset.rest, ...(slim && this.sec.dataset.slim ? JSON.parse(this.sec.dataset.slim) : {}) };
        this.phi = own.phi * (small && !slim ? .85 : 1) * clamp(VH / 900, .7, 1.1);
        const panes = $$("[data-cast]", this.sec).filter((n) => n.offsetParent).map((n) => { const b = n.getBoundingClientRect(); return { n, x: b.left, w: b.width, h: b.height, base: b.bottom - r.top }; });
        if (!panes.length) return;
        this.off = Math.min(...panes.map((p) => p.base)); this.reach = H - this.off; this.box.style.top = this.off + "px";
        if (head && !panes[0].n.matches(".stand")) this.phi = clamp(this.off - (small ? 74 : 82) - panes[0].h / .74, 90, 260);     // so low a sun that the light of these panes runs far
        if (head) {
          const horizon = this.top + this.off - this.phi, x = W < 700 ? W * .14 : Math.max(58, W * .045), y = this.top + (small ? 74 : 82);
          S = { horizon, sun: { x, y, e: horizon - y } }; this.sec.style.setProperty("--horizon", this.off - this.phi + "px");
        }
        this.k = slim ? 1 : .75; this.canvas.width = W * this.k; this.canvas.height = this.reach * this.k; this.svg.replaceChildren(); this.items = []; this.pics = [];
        const rest = this.rest = { x: S.sun.x, e: head ? S.sun.e : own.rest * VH - this.phi - light.home, phi: this.phi };
        const strip = (tint, p, y1, y0 = 0, x = p.x, w = p.w) => { const g = el("g", { "data-tint": tint }, this.svg), b = el("path", { class: "beam" }, g), t = el("path", { class: "word" }, g); return { g, t, draw: (L) => beam(b, L, x, w, y1, y0) }; };
        for (const p of panes) {
          const { n } = p, tint = n.dataset.tint, media = $("video, canvas, img", n), text = n.dataset.cast;
          const add = (o, word) => this.items.push({ base: p.base, draw: (L) => { o.draw(L); if (word) this.speak(o.t, L, word); } });
          if (n.dataset.rows) {                                     // the lists in the picture: each throws its own colour and says what it is
            for (const [a, b, c, d, color, says] of JSON.parse(n.dataset.rows)[slim ? "slim" : "wide"]) {
              const x = p.x + a * p.w, w = (b - a) * p.w, y1 = (1 - c) * p.h, y0 = (1 - d) * p.h, a0 = G.reach(rest, y0), a1 = G.reach(rest, y1), pad = (a1 - a0) * .24;
              add(strip(color, p, y1, y0, x, w), G.sign(G.text(says), rest, { x, w, a1: a0 + pad, a2: a1 - pad, fill: .8, wide: 1.15, left: slim ? 44 : 16, right: W - (slim ? 64 : 40) }));
            }
          } else if (n.dataset.count != null) this.counter(p, rest, strip(tint, p, p.h), n.dataset.count);
          else if (n.dataset.shapes != null) {
            const o = strip(tint, p, p.h), low = G.reach(rest, p.h * (slim ? .6 : .5));
            add(o, G.word(G.text(text), rest, { x: p.x, w: p.w, a1: 8, low, right: W - (slim ? 8 : 60), fill: .62, wide: 1.25, cap: p.w * .24 })); this.items.push(this.shapes($("svg", n), p, o.g, r.top));
          } else if (media) { if (tint) add(strip(tint, p, p.h)); this.pics.push(this.picture(p, media)); }
          else add(strip(tint, p, p.h), text && G.word(G.text(text), rest, { x: p.x, w: p.w, a1: 12, low: Math.min(slim ? Math.min(this.reach * .72, 200) : this.reach * .62, G.reach(rest, p.h) * .9), right: W - (slim ? 30 : 90), fill: .6, wide: 1.2, cap: Math.min(p.w * .26, slim ? 46 : 92) }));
        }
      }
      // a word fades when the light stands so low that it lies stretched out over everything below
      speak(t, L, word) { t.setAttribute("d", G.cast(L, word)); t.style.opacity = clamp((L.e / this.rest.e - .3) / .2, 0, 1).toFixed(2); }
      // the light through the shapes of a drawn pane: every outline point by point
      shapes(art, p, g, top) {
        const m = art.getScreenCTM(), out = $$("rect, path, circle", art).map((n) => {
          const len = n.getTotalLength(), N = n.tagName === "circle" ? 36 : clamp(Math.round(len / 3), 16, 60), pts = [];
          for (let i = 0; i < N; i++) { const q = n.getPointAtLength(len * i / N); pts.push([q.x * m.a + m.e, p.base - (q.y * m.d + m.f - top)]); }
          return { pts, node: el("path", { class: "beam", style: `fill-opacity:${.62 * (n.getAttribute("opacity") || 1)}` }, g) };
        });
        return { base: p.base, draw: (L) => { for (const s of out) s.node.setAttribute("d", G.poly(L, s.pts)); } };
      }
      // the light through a window: its picture on the floor, line by line, the way a slide falls on a table. A film and a drawing fall live
      picture(p, media) {
        const small = document.createElement("canvas"), board = media.tagName === "CANVAS", film = media.tagName === "VIDEO", sw = small.width = board ? 900 : 420, sh = small.height = Math.round(sw * p.h / p.w), c = small.getContext("2d"), ctx = this.ctx, poster = media.poster && new Image();
        const take = () => { const src = film ? (media.readyState > 1 && media.currentTime > 0 ? media : poster) : media; if (src && src.complete !== false) try { if (board) c.clearRect(0, 0, sw, sh); c.drawImage(src, 0, 0, sw, sh); } catch { /* not there yet */ } };
        if (poster) { poster.onload = () => { take(); ask(); }; poster.src = media.poster; }
        take();
        return { p, take, live: () => film ? !media.paused : board && media.busy, draw: (L) => {
          const k = this.k, y0 = L.base, step = 1.25 / k; let last = sh;
          ctx.save(); ctx.scale(k, k); ctx.beginPath(); const strip = new Path2D(G.strip(L, p.x, p.w, p.h)); ctx.clip(strip); if (board) { ctx.fillStyle = "rgba(76, 141, 255, .4)"; ctx.fill(strip); }
          for (let a = 0; a < this.reach; a += step) {
            const q = a / (L.phi + a), y = q * L.e; if (y >= p.h) break;
            const s = 1 / (1 - q), row = (1 - y / p.h) * sh; ctx.drawImage(small, 0, Math.max(0, row - .5), sw, Math.max(1, Math.min(last - row, sh - row)), (p.x - q * L.x) * s - 1, y0 + a, p.w * s + 2, step + .5); last = row;
          }
          ctx.restore();
        } };
      }
      // ten seconds as a day: the light crosses the sky while the number runs down
      counter(p, rest, o, end) {
        const slim = W < 700, mid = () => ({ ...rest, x: this.live ? p.x + p.w / 2 : rest.x, e: this.live ? Math.max(60, this.light(p.base).e) : rest.e }), a = slim ? [14, 120] : [26, 205]; this.span = [p.x + p.w * .24, p.x + p.w * .76]; this.end = end;
        this.sign = (t) => { const m = mid(), done = t === end, at = done ? { ...m, x: rest.x } : m; o.word = G.sign(G.text(t), at, { x: p.x, w: p.w, a1: a[0], a2: Math.min(a[1], G.reach(at, p.h) * (done ? .74 : .9)), wide: done ? .9 : 1.15, fill: done ? .6 : .8, left: 16, right: W - 30 }); this.now = t; ask(); };
        this.sign(this.now || "10"); this.items.push({ base: p.base, draw: (L) => { o.draw(L); this.speak(o.t, L, o.word); } });
      }
      draw(calm) { if (this.pics.length) { this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height); for (const i of this.pics) { if (i.live() || i.p.n.fresh) i.take(); i.p.n.fresh = false; i.draw(calm ? this.still(i.p.base) : this.light(i.p.base)); } } super.draw(calm); }
    }

    /* ---------------------------------------------------------------- one frame, only when something changed */
    const ask = () => { dirty = true; if (!dead) frame ||= requestAnimationFrame(paint); };
    function paint() {
      frame = 0; if (!dirty || dead) return; dirty = false;
      track.classList.toggle("is-up", light.y + light.leanY - scrolled <= light.dock && scrolled > 0);
      lamp.style.marginTop = light.y + light.leanY - R + "px"; lamp.style.top = light.dock - R + "px"; lamp.style.transform = `translateX(${(light.x + light.lean - R).toFixed(1)}px)`;
      if (stages[0].seen && sky) sky.style.setProperty("--low", clamp(1 - (S.horizon - light.y) / S.sun.e, 0, 1).toFixed(3));
      let live = false;
      for (const s of stages) if (s.seen) { s.draw(); live ||= s.pics?.some((i) => i.live()); }
      if (live) ask();
    }
    function layout() {
      if (dead) return;
      const w = root.clientWidth, fresh = !W; W = w; VH = innerHeight; R = lamp.offsetWidth / 2 || 42; light.home = W < 900 ? 25 : 32;
      stages[0].layout();
      if (token.busy && !fresh) { /* the opening is on its way */ } else if (!taken || fresh) { light.x = S.sun.x; light.y = S.sun.y; light.dock = light.home; } else { light.x = clamp(light.x, 10, W - 10); light.y = clamp(light.y, 24, S.horizon - 10); }
      for (const s of stages) { if (s !== stages[0]) s.layout(); if (s.rest) s.draw(true); }
      boards.forEach((b) => b.fit()); ask();
    }
    let later = 0; const layoutSoon = () => { clearTimeout(later); later = setTimeout(layout, 60); };

    /* ---------------------------------------------------------------- moving it */
    const play = (ms, step, t = token) => new Promise((ok) => {
      let t0 = 0; const tick = (now) => { if (t.off || dead) return ok(false); t0 ||= now; const u = Math.min(1, (now - t0) / ms); step(u); ask(); u < 1 ? requestAnimationFrame(tick) : ok(true); };
      ms > 0 && !still() ? requestAnimationFrame(tick) : (step(1), ask(), ok(true));
    });
    const out = (u) => 1 - (1 - u) ** 3, soft = (u) => u * u * (3 - 2 * u), halt = () => { token.off = true; token = {}; };
    const go = (to, ms, ease = out) => { const a = { ...light }; return play(ms, (u) => { u = ease(u); for (const k in to) light[k] = mix(a[k], to[k], u); }); };
    function wear() {
      root.dataset.theme = night ? "dark" : "light"; root.classList.toggle("is-night", night);
      $$("source[data-t]").forEach((s) => { s.media = (s.dataset.t === "dark") === night ? s.dataset.at : "not all"; });
      lampName.textContent = night ? T.lampNight : T.lampDay;
    }
    // the light goes under the floor and the other one comes up: the sun hands over to ALICE, or she to the sun
    let handing = false;
    async function hand() {
      if (handing) return; handing = true; halt(); taken = true; note.gone();
      const turn = () => { night = !night; store.set("light", night ? "dark" : "light"); wear(); };
      if (track.classList.contains("is-up")) { await go({ dock: -60 }, 220, (u) => u * u); turn(); await go({ dock: light.home }, 700); }
      else { await go({ y: S.horizon + R * .8 }, 90 + Math.max(0, S.horizon - light.y) * 3, (u) => u * u); turn(); light.x = clamp(light.x, 30, W - 30); await go({ x: S.sun.x, y: S.sun.y }, 1300); }
      handing = false; ask();
    }
    const hers = () => { const a = note.a ||= new Alice(first, { name: "ALICE", size: W < 900 ? 24 : 30 }); a.layer.style.zIndex = 9; a.clear(); return a; };
    const note = { a: null, async beside(a, text, t) {
      const small = W < 900, px = S.sun.x + (small ? 34 : 58), py = S.sun.y - 20; await a.note(text, px, py); if (t.off) return;
      if (!night) { const n = $(".al-note", a.layer); await a.go(px + (n ? n.offsetWidth : 130) + (small ? 6 : 14), py + (small ? 14 : 22), { slow: 2.4 }); }
      setTimeout(() => { if (!t.off) this.gone(); }, 5000);
    }, gone() { if (this.a) { this.a.clear(); this.a.hide(); } } };

    let grab = null, quiet = false;                                  // quiet: the click that ends a drag is no press
    lamp.addEventListener("pointerdown", (e) => {
      if (e.button || handing) return; halt(); clearTimeout(back); lamp.setPointerCapture(e.pointerId); lamp.classList.add("is-held");
      light.x += light.lean; light.y += light.leanY; light.lean = light.leanY = 0;
      const up = track.classList.contains("is-up"); grab = { x: e.clientX - light.x, y: e.clientY - (up ? light.dock : light.y - scrolled), up, sx: e.clientX, sy: e.clientY, far: 0 };
    }, on);
    lamp.addEventListener("pointermove", (e) => {
      if (!grab || handing) return; grab.far = Math.max(grab.far, Math.hypot(e.clientX - grab.sx, e.clientY - grab.sy)); if (grab.far < 5) return;
      taken = true; note.gone(); light.x = clamp(e.clientX - grab.x, 6, W - 6); const y = e.clientY - grab.y;
      if (grab.up) light.dock = clamp(y, 8, VH * .5);
      else { light.y = Math.max(20, y + scrolled); if (light.y > S.horizon + R * .15) { grab = null; lamp.classList.remove("is-held"); quiet = true; setTimeout(() => { quiet = false; }, 400); return void hand(); } }
      ask();
    }, on);
    // left where the words can't be read, ALICE takes the light back to the one place from which they can
    let back = 0, times = 0;
    const backSoon = () => { clearTimeout(back); back = setTimeout(async () => {
      const r = S.sun; if (dead || handing || grab || scrolled > 60 || times > 1 || Math.hypot(light.x - r.x, light.y - r.y) < 24) return;
      times++; halt(); const t = token, a = hers();
      if (!night) { a.show(light.x + W * .2, S.horizon + 60); await Alice.wait(240); if (t.off) return a.hide(); await a.go(light.x + 4, light.y + 4, { slow: 2.4, click: true }); }
      const x0 = light.x, y0 = light.y; if (t.off || !await play(1500, (u) => { u = soft(u); light.x = mix(x0, r.x, u); light.y = mix(y0, r.y, u); if (!night) a.at(light.x + 4, light.y + 4); }, t)) return a.hide();
      note.beside(a, T.back, t);
    }, 4200); };
    const drop = () => { if (!grab) return; const g = grab; grab = null; lamp.classList.remove("is-held"); if (g.far >= 5) { quiet = true; setTimeout(() => { quiet = false; }, 50); if (g.up) go({ dock: light.home }, 500); else backSoon(); } };
    lamp.addEventListener("pointerup", drop, on); lamp.addEventListener("pointercancel", drop, on);
    lamp.addEventListener("click", () => { if (!quiet) hand(); }, on);
    lamp.addEventListener("keydown", (e) => {
      const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key]; if (!d || handing) return;
      e.preventDefault(); halt(); taken = true; note.gone(); light.x += light.lean; light.y += light.leanY; light.lean = light.leanY = 0;
      const step = e.shiftKey ? 60 : 18, up = track.classList.contains("is-up"), y = light.y + d[1] * step * .6; if (!up && y > S.horizon) return hand();
      go({ x: clamp(light.x + d[0] * step, 6, W - 6), ...(up ? {} : { y: Math.max(20, y) }) }, 140);
    }, on);

    // until somebody takes it, the light leans a little towards the pointer
    let want = null, leaning = false;
    const lean = () => { if (dead || taken || !want || token.busy) return void (leaning = false); const dx = want[0] - light.lean, dy = want[1] - light.leanY; light.lean += dx * .07; light.leanY += dy * .07; ask(); Math.abs(dx) + Math.abs(dy) > .3 ? requestAnimationFrame(lean) : (leaning = false); };
    if (matchMedia("(hover: hover) and (pointer: fine)").matches && !still()) first.addEventListener("pointermove", (e) => { if (taken) return; want = [(e.clientX / W - .35) * 70, (e.clientY / VH - .5) * 10]; if (!leaning) { leaning = true; requestAnimationFrame(lean); } }, on);

    /* ---------------------------------------------------------------- the board: ALICE draws on glass, or the visitor does */
    // The pictures are the ones her `sketch` tool is tried with: each line from its start to its end, back to front, then its colour.
    class Board {
      constructor(box) {
        this.box = box; this.canvas = $("canvas", box); this.c = this.canvas.getContext("2d"); this.under = document.createElement("canvas"); this.u = this.under.getContext("2d"); this.token = {}; this.stage = stages.find((s) => s.sec.contains(box)); this.bar = $(".jobs", this.stage.sec); this.word = $(".job-says", this.stage.sec); this.lines = [];
        this.a = new Alice(box, { name: "ALICE", size: 30 }); this.hid = el("svg", { width: 0, height: 0, style: "position:absolute" }, box); this.what = null;
        this.bar.addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; const j = b.dataset.job; j === "stop" ? this.stop(true) : j === "wipe" ? this.wipe() : j === "mine" ? this.mine(b.getAttribute("aria-pressed") !== "true") : this.draw(j); }, on);
        const pos = (e) => { const r = this.canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }, TINTS = ["blue", "orange", "aqua", "yellow", "violet", "pink"]; let pen = null, n = 0;
        this.canvas.addEventListener("pointerdown", (e) => { if (e.button || (e.pointerType === "touch" && !this.box.classList.contains("is-mine"))) return; this.stop(); e.preventDefault(); this.canvas.setPointerCapture(e.pointerId); pen = { color: getComputedStyle(root).getPropertyValue(`--tint-${TINTS[n++ % 6]}`).trim(), pts: [pos(e)] }; this.lines.push(pen); this.what ||= "own"; this.dot(pen); }, on);
        this.canvas.addEventListener("pointermove", (e) => { if (!pen) return; for (const q of e.getCoalescedEvents?.() || [e]) pen.pts.push(pos(q)); this.dot(pen); }, on);
        for (const k of ["pointerup", "pointercancel"]) this.canvas.addEventListener(k, () => { pen = null; }, on);
      }
      fit() {
        const w = this.canvas.clientWidth, h = this.canvas.clientHeight, k = Math.min(2, devicePixelRatio || 1); if (!w || (w === this.w && h === this.h)) return;
        const mid = this.canvas.busy; this.w = w; this.h = h; this.k = k; for (const c of [this.canvas, this.under]) { c.width = w * k; c.height = h * k; } this.lines = [];
        for (const c of [this.c, this.u]) { c.setTransform(k, 0, 0, k, 0, 0); c.lineCap = c.lineJoin = "round"; }
        if (this.what && this.what !== "own") { this.stop(); this.draw(this.what, !mid); }
      }
      show() { const { c } = this; c.clearRect(0, 0, this.w, this.h); c.drawImage(this.under, 0, 0, this.w, this.h); this.box.fresh = true; ask(); }
      dot(p) { const { u } = this, q = p.pts, i = Math.max(0, (p.at || 1) - 1); u.strokeStyle = p.color; u.lineWidth = Math.max(8, this.w / 90); u.setLineDash([]); u.beginPath(); u.moveTo(...q[i]); for (let j = i; j < q.length; j++) u.lineTo(...q[j]); u.lineTo(q.at(-1)[0] + .01, q.at(-1)[1]); u.stroke(); p.at = q.length; this.show(); }
      says(t) { this.word.textContent = t || ""; }
      mine(yes) { this.stop(); $('[data-job="mine"]', this.bar).setAttribute("aria-pressed", yes); this.box.classList.toggle("is-mine", yes); if (yes && this.what !== "own") { this.wipe(true); } this.says(yes ? T.mine : ""); }
      busy(yes) { this.canvas.busy = yes; const s = $('[data-job="stop"]', this.bar); s.disabled = !yes; ask(); }
      stop(loud) { if (!this.canvas.busy) return; this.token.off = true; this.a.stop(); this.busy(false); this.box.fresh = true; if (loud) this.says(T.stopped); }
      wipe(keep) { this.stop(); this.what = null; this.lines = []; this.u.clearRect(0, 0, this.w, this.h); this.show(); this.a.hide(); if (!keep) this.says(""); }
      async draw(name, at_once = still()) {
        if (!this.w) this.fit(); this.wipe(true); this.what = name; $('[data-job="mine"]', this.bar).setAttribute("aria-pressed", "false"); this.box.classList.remove("is-mine");
        const t = this.token = {}, { u, c, a, w, h } = this, tpl = document.createElement("template"); tpl.innerHTML = SKETCHES[name]; const src = tpl.content.firstElementChild, [, , vw, vh] = src.getAttribute("viewBox").split(/[\s,]+/).map(Number);
        const m = Math.min(w, h) * .07, k = Math.min((w - 2 * m) / vw, (h - m) / vh), ox = (w - vw * k) / 2, oy = h - vh * k; this.hid.replaceChildren();
        const parts = [...src.querySelectorAll("path, line, polyline, polygon, rect, circle, ellipse")].map((n) => {
          const get = (x) => { for (let p = n; p && p !== src.parentNode; p = p.parentElement) if (p.hasAttribute?.(x)) return p.getAttribute(x); return ""; }, len = (this.hid.append(n), n.getTotalLength()), N = Math.max(8, Math.ceil(len / 5)), pts = [];
          for (let i = 0; i <= N; i++) { const q = n.getPointAtLength(len * i / N); pts.push([ox + q.x * k, oy + q.y * k]); }
          const path = new Path2D(n.tagName === "path" ? n.getAttribute("d") : "M" + pts.map(([x, y]) => `${(x - ox) / k} ${(y - oy) / k}`).join("L") + (/rect|circle|ellipse|polygon/.test(n.tagName) ? "Z" : ""));
          return { path, pts, len: len * k, fill: get("fill") || "none", stroke: get("stroke") || "none" };
        });
        this.hid.replaceChildren(); const put = (g, p, share) => {
          g.save(); g.translate(ox, oy); g.scale(k, k); g.lineWidth = clamp(3.4 / k, 3, 9); g.lineCap = g.lineJoin = "round"; if (share === 1 && p.fill !== "none") { g.fillStyle = p.fill; g.fill(p.path); }
          if (p.stroke !== "none" || share < 1) { g.strokeStyle = p.stroke === "none" ? p.fill : p.stroke; g.setLineDash(share < 1 ? [p.len / k * share, 1e5] : []); g.stroke(p.path); } g.restore();
        };
        if (at_once) { parts.forEach((p) => put(u, p, 1)); this.show(); return this.says(T.drawn[name]); }
        this.busy(true); this.says(T.draws[name]); const rate = Math.max(1700, parts.reduce((s, p) => s + p.len, 0) / 5.2);
        if (!a.hand.classList.contains("is-on")) a.show(w * .5, h + 40);
        for (const p of parts) {
          await a.go(...p.pts[0], { slow: .45 }); if (t.off) return;
          const n = p.pts.length - 1; if (!await play(p.len / rate * 1000, (s) => { this.show(); put(c, p, s * .999); a.at(...p.pts[Math.round(s * n)]); }, t)) { put(u, p, .999); return; }
          put(u, p, 1); this.show();
        }
        this.busy(false); this.box.fresh = true; ask(); this.says(T.drawn[name]); await a.go(w * .5 + vw * k * .5 + 10, h * .4, { slow: 2 }); await Alice.wait(1600); if (!t.off) a.hide();
      }
      end() { this.token.off = true; this.a.stop(); this.a.layer.remove(); this.hid.remove(); }
    }

    /* ---------------------------------------------------------------- what happens by itself: each thing once */
    async function open() {
      if (still() || greeted || scrollY > 40 || !first.classList.contains("open")) return;
      greeted = true; try { sessionStorage.setItem("greeted", 1); } catch { /* fine */ }
      token.busy = true; const t = token, r = S.sun; light.y = S.horizon - r.e * .06; light.x = r.x + W * .05; ask(); const a = hers();
      await Alice.wait(180); if (t.off) return;
      if (!night) a.show(light.x + 4, light.y + 4);
      const x0 = light.x, y0 = light.y, ok = await play(1900, (u) => { u = 1 - (1 - u) ** 4; light.x = mix(x0, r.x, u); light.y = mix(y0, r.y, u); if (!night) a.at(light.x + 4, light.y + 4); }, t);
      if (!ok) return; token.busy = false; a.click(); if (!night) await Alice.wait(260); if (!t.off) note.beside(a, night ? T.grabNight : T.grab, t);
    }
    let counted = false;
    async function count(stage) {
      halt(); const t = token, x0 = light.x; t.count = true; counted = true; stage.live = !still(); if (still()) return stage.sign("10");
      const sweep = play(10000, (u) => { light.x = mix(...stage.span, u); const n = String(Math.max(1, 10 - Math.floor(u * 10))); if (stage.now !== n) stage.sign(n); }, t);
      if (await sweep) { stage.sign(stage.end); await go({ x: taken ? x0 : S.sun.x }, 1100, soft); } else if (!dead && stage.now !== stage.end) stage.sign("10");
    }

    first.classList.contains("open") ? new Opening(first) : new Floor(first);
    $$(".lit").forEach((n) => { if (n !== first) new Floor(n); });
    const boards = $$(".board").map((n) => new Board(n));
    root.classList.add("js"); wear(); lamp.classList.add("is-live"); layout();
    addEventListener("scroll", () => { scrolled = scrollY; ask(); }, { passive: true, ...on });
    addEventListener("resize", layoutSoon, on); addEventListener("load", layoutSoon, on); document.fonts?.ready.then(layoutSoon);
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => { if (!store.get("light") && e.matches !== night) hand(); }, on);
    const theme = new MutationObserver(() => { if (root.dataset.theme && (root.dataset.theme === "dark") !== night) { night = !night; wear(); ask(); } }); theme.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    open();

    for (const b of boards) { let once = false; watch(([e]) => { if (e.isIntersecting && !once) { once = true; if (!b.what) b.draw(b.box.dataset.starts); } }, { threshold: .55 }, b.box); }
    let byHand = false;
    for (const film of $$("video")) { film.addEventListener("play", ask, on); watch(([e]) => { if (still()) return; if (e.isIntersecting && !byHand) film.play().catch(() => {}); else if (!e.isIntersecting) film.pause(); }, { threshold: .35 }, film); }
    for (const bar of $$("[data-count]")) {
      const stage = stages.find((s) => s.sec.contains(bar));
      watch(([e]) => { if (e.isIntersecting && !counted && e.boundingClientRect.bottom < innerHeight * .72) count(stage); else if (!e.isIntersecting && token.count) { halt(); if (!taken) go({ x: S.sun.x }, 400); } }, { threshold: [0, 1], rootMargin: "0px 0px -28% 0px" }, bar);
      $(".again", stage.sec).addEventListener("click", () => count(stage), on);
    }

    // Esc twice stops everything here too, as it does on the screen she works on
    let esc = 0;
    addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return; const now = performance.now(), twice = now - esc < 700; esc = twice ? 0 : now; if (!twice) return;
      halt(); byHand = true; $$("video").forEach((v) => v.pause()); boards.forEach((b) => b.stop()); note.gone();
      const p = document.createElement("p"); p.className = "al-note"; p.setAttribute("role", "status"); p.textContent = T.stopped; p.style.cssText = `position:fixed;z-index:30;left:${Math.min(light.x + 44, W - 110)}px;top:${Math.max(12, light.y - scrolled - 20)}px`; view.append(p); setTimeout(() => p.remove(), 2600);
    }, on);

    return () => {
      dead = true; halt(); off.abort(); eyes.forEach((e) => e.disconnect()); theme.disconnect(); clearTimeout(back); clearTimeout(later); boards.forEach((b) => b.end()); note.a?.layer.remove(); $$("video").forEach((v) => v.pause());
      stages.forEach((s) => { s.box?.remove(); s.ground?.remove(); s.front?.remove(); });
    };
  }
  window.Light = { start };
})();
