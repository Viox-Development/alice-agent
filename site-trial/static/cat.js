// ALICE makes this page while you look at it. Everything she draws already stands in the HTML, so the page is complete without this file:
// here her pointer (alice.js) goes over those same lines one after the other, lets the cat's tail run on, and does the jobs you give her.
(() => {
// Starts one page (an element with class "page") and gives back what ends it.
function start(page) {
  const { svg, el, still, run, wait, clamp, write } = Alice, $ = (s, r = page) => r.querySelector(s), $$ = (s, r = page) => [...r.querySelectorAll(s)];
  const root = document.documentElement, main = $("main"), said = $(".said"), calm = still(), noir = page.classList.contains("noir"), T = JSON.parse(page.dataset.say);
  const end = new AbortController(), eyesOn = []; let dead = false;
  const addEventListener = (n, f, o = {}) => window.addEventListener(n, f, { ...o, signal: end.signal }), watch = (f, o) => { const w = new IntersectionObserver(f, o); eyesOn.push(w); return w; };
  const made = main.appendChild(el("div", "made")); made.setAttribute("aria-hidden", "true");
  const frame = page.appendChild(el("div", "frame")); frame.setAttribute("aria-hidden", "true");
  const her = new Alice(main, { size: 38 });
  const area = () => { const r = main.getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height }; };
  const view = () => { const o = area(); return { x: -o.x, y: -o.y, w: innerWidth, h: innerHeight }; };
  const seen = (n) => { const r = n.getBoundingClientRect(); return r.width > 0 && getComputedStyle(n).display !== "none"; };

  /* ---------------------------------------------------------------- what the download button does here */
  const ua = navigator.userAgent, own = /Android/.test(ua) ? "android" : /Windows/.test(ua) ? "windows" : /Linux|X11/.test(ua) ? "linux" : "", [file, says] = T.files[own] || [];
  if (file) { $$("[data-get]").forEach((a) => { a.href = file; }); const n = $("[data-says]"); if (n) n.textContent = says; }

  /* ---------------------------------------------------------------- one hand, many lines */
  const geo = (s) => $$("path, line, polyline, polygon, rect, circle, ellipse", s);
  const bare = (n) => { n.style.strokeDasharray = n.style.strokeDashoffset = n.style.visibility = n.style.fillOpacity = n.style.transition = ""; };
  // draws the shapes of `list` in their order within `ms`, whatever the frame rate: each from its start to its end, then its colour
  async function draw(list, { ms = 0, token = {}, speed = 4200, lead = true } = {}) {
    const o = area(); let total = 0, px = her.x, py = her.y;
    const steps = list.map((n) => {
      const m = n.getScreenCTM(), len = n.getTotalLength(), k = Math.sqrt(Math.abs(m.a * m.d - m.b * m.c)) || 1;
      const at = (l) => { const p = n.getPointAtLength(l); return [m.a * p.x + m.c * p.y + m.e - o.x, m.b * p.x + m.d * p.y + m.f - o.y]; };
      const [sx, sy] = at(0), [ex, ey] = at(len), hop = Math.min(500, Math.hypot(sx - px, sy - py) * .3) + 8, go = len * k + 10, st = { n, len, at, sx, sy, hop, go, t: total, fill: getComputedStyle(n).fill !== "none" };
      [px, py] = [ex, ey]; total += hop + go; n.style.visibility = "hidden"; if (st.fill) n.style.fillOpacity = 0; return st;
    });
    if (!steps.length) return true;
    if (lead) await her.go(steps[0].sx, steps[0].sy, { slow: 1 });
    if (token.off) return false;
    let i = 0, fx = her.x, fy = her.y;
    return run(ms || clamp(total / speed * 1000, 220, 1300), (u) => {
      const w = u * total;
      while (i < steps.length && w >= steps[i].t + steps[i].hop + steps[i].go) { const s = steps[i++]; bare(s.n); [fx, fy] = s.at(s.len); her.at(fx, fy); }
      if (i >= steps.length) return;
      const s = steps[i], q = w - s.t;
      if (q < s.hop) { const v = q / s.hop; return her.at(fx + (s.sx - fx) * v, fy + (s.sy - fy) * v); }
      const l = s.len * (q - s.hop) / s.go; s.n.style.visibility = ""; s.n.style.strokeDasharray = `${l} ${s.len + 40}`; her.at(...s.at(l));
    }, token);
  }

  /* ---------------------------------------------------------------- the cat's tail: from the cat to the download button, through every sheet */
  const tail = { L: 0, all: 0, pts: [], run: [], len: [], parts: [], w: 40 };
  const back = main.appendChild(svg("svg", { class: "tail", "aria-hidden": "true" })), front = main.appendChild(svg("svg", { class: "tail front", "aria-hidden": "true" }));
  const path = (a, b) => { let s = ""; for (let i = a; i <= b; i++) s += (s ? "L" : "M") + tail.pts[i][0].toFixed(1) + " " + tail.pts[i][1].toFixed(1); return s; };
  function lay() {
    const share = tail.all ? tail.L / tail.all : 0, o = area(), W = root.clientWidth;
    const marks = $$(".t", main).filter((n) => getComputedStyle(n).display !== "none").map((n) => { const r = n.getBoundingClientRect(); return [r.left - o.x, r.top - o.y, n.classList.contains("f"), n.dataset.band]; });
    if (marks.length < 2) return void (tail.all = 0);
    tail.w = clamp(W * .03, 24, 54); tail.edge = noir ? 2 : clamp(W * .0032, 3.5, 6);
    const P = [marks[0], ...marks, marks.at(-1)], pts = [], fr = [], own = [];
    for (let i = 1; i < P.length - 2; i++) {                                   // a smooth line through all marks (centripetal, so it never loops by itself)
      if (P[i][3]) own.push(pts.length);
      const [a, b, c, d] = [P[i - 1], P[i], P[i + 1], P[i + 2]], T = (p, q) => Math.max(1, Math.hypot(p[0] - q[0], p[1] - q[1])) ** .5;
      const t1 = T(a, b), t2 = t1 + T(b, c), t3 = t2 + T(c, d), n = Math.max(4, Math.round(Math.hypot(b[0] - c[0], b[1] - c[1]) / 9));
      for (let j = 0; j < n; j++) {
        const t = t1 + (t2 - t1) * j / n, mix = (p, q, s, e) => [0, 1].map((k) => ((e - t) * p[k] + (t - s) * q[k]) / (e - s));
        const A1 = mix(a, b, 0, t1), A2 = mix(b, c, t1, t2), A3 = mix(c, d, t2, t3), B1 = mix(A1, A2, 0, t2), B2 = mix(A2, A3, t1, t3);
        pts.push(mix(B1, B2, t1, t2)); fr.push(b[2] && c[2]);
      }
    }
    pts.push(marks.at(-1).slice(0, 2)); fr.push(marks.at(-1)[2]);
    if (marks.at(-1)[3]) own.push(pts.length - 1);
    Object.assign(tail, { pts, run: [], len: [], parts: [] }); let L = 0, y = -1e9;
    pts.forEach((p, i) => { if (i) L += Math.hypot(p[0] - pts[i - 1][0], p[1] - pts[i - 1][1]); tail.len.push(L); tail.run.push(y = Math.max(y, p[1])); }); tail.all = L;
    back.replaceChildren(); front.replaceChildren(); const bands = own.length ? own.map((i) => tail.len[i] - tail.w * .31) : Array.from({ length: Math.floor(L / (tail.w * 5.2)) + 1 }, (_, i) => i * tail.w * 5.2);
    const tipB = svg("circle", { class: "b", r: tail.w / 2 + tail.edge }), tipO = svg("circle", { class: "o", r: tail.w / 2 }); Object.assign(tail, { tipB, tipO });
    for (let a = 0, band = 0; a < pts.length - 1;) {
      let b = a + 1; while (b < pts.length - 1 && b - a < 60 && fr[b] === fr[a]) b++;
      const g = svg("g"), black = svg("path", { class: "b", "stroke-width": tail.w + 2 * tail.edge }), body = svg("path", { class: "o", "stroke-width": tail.w });
      g.append(black, body); const stripes = [];
      for (; bands[band] < tail.len[b]; band++) if (own.length ? bands[band] > 0 : bands[band] > tail.len[a] + tail.w && bands[band] < tail.len[b] - tail.w * 1.2) {
        const spot = (at) => { const i = tail.len.findIndex((v) => v >= at); return [i, Math.max(i + 1, tail.len.findIndex((v) => v >= at + tail.w * .62))]; }, bend = ([i, e]) => { const g = (n) => { const u = Math.max(0, Math.min(pts.length - 2, n)); return Math.atan2(pts[u + 1][1] - pts[u][1], pts[u + 1][0] - pts[u][0]); }, d = Math.abs(g(i - 2) - g(e + 1)); return Math.min(d, 2 * Math.PI - d); };
        // a stripe never sits in a tight bend, where its edges would fold over each other
        const near = own.length ? [0] : [0, .6, -.6, 1.2, -1.2, 1.8, -1.8].filter((o) => bands[band] + o * tail.w > tail.len[a] + tail.w && bands[band] + o * tail.w < tail.len[b] - tail.w * 1.2), best = near.find((o) => bend(spot(bands[band] + o * tail.w)) < .3) ?? near.reduce((x, o) => bend(spot(bands[band] + o * tail.w)) < bend(spot(bands[band] + x * tail.w)) ? o : x, 0);
        const at = bands[band] + best * tail.w, [i, e] = spot(at), k = svg("path", { class: "b", d: path(i, e), "stroke-width": tail.w }), s = svg("path", { class: "s", d: path(i, e), "stroke-width": tail.w });
        const [x1, y1] = pts[i], [x2, y2] = pts[e], q = tail.edge * .9 / Math.max(1, Math.hypot(x2 - x1, y2 - y1)); k.setAttribute("d", `M${x1 - (x2 - x1) * q} ${y1 - (y2 - y1) * q}L` + path(i, e).slice(1) + `L${x2 + (x2 - x1) * q} ${y2 + (y2 - y1) * q}`);
        const w = svg("g"); w.append(k, s); w.style.display = "none"; g.append(w); stripes.push([tail.len[e] + 6, w]);
      }
      const p = { a, b, g, black, body, stripes, from: tail.len[a], to: tail.len[b], state: 0, host: fr[a] ? front : back }; tail.parts.push(p); p.host.append(g); a = b;
    }
    tail.L = 0; grow(share * tail.all);
  }
  function grow(L) {
    if (!tail.all) return;
    tail.L = L = clamp(L, tail.L, tail.all); let last = null; if (L <= 0) return;
    for (const p of tail.parts) {
      if (p.state === 2) { last = p; continue; }
      if (p.from >= L && p.from > 0) break;
      last = p; const whole = p.to <= L; let e = p.b, extra = "";
      if (!whole) { e = p.a; while (tail.len[e + 1] <= L) e++; const q = (L - tail.len[e]) / (tail.len[e + 1] - tail.len[e]), [x, y] = tail.pts[e], [u, v] = tail.pts[e + 1]; extra = `L${x + (u - x) * q} ${y + (v - y) * q}`; }
      p.black.setAttribute("d", path(Math.max(0, p.a - 2), e) + extra); p.body.setAttribute("d", path(Math.max(0, p.a - 3), e) + extra);    // each piece starts a little inside the one before, so no seam shows
      for (const [at, n] of p.stripes) if (at <= L) n.style.display = "";
      p.state = whole ? 2 : 1;
    }
    const [x, y] = tip(L); for (const c of [tail.tipB, tail.tipO]) { c.setAttribute("cx", x); c.setAttribute("cy", y); }
    if (last && L > 0) { if (tail.tipB.nextSibling !== last.g) last.g.before(tail.tipB); if (last.g.nextSibling !== tail.tipO) last.g.after(tail.tipO); }
  }
  const tip = (L) => { let a = 0, b = tail.len.length - 1; while (b - a > 1) { const m = a + b >> 1; tail.len[m] <= L ? a = m : b = m; } const q = clamp((L - tail.len[a]) / (tail.len[b] - tail.len[a] || 1), 0, 1); return [0, 1].map((k) => tail.pts[a][k] + (tail.pts[b][k] - tail.pts[a][k]) * q); };
  const until = (y) => { if (!tail.all) return 0; let a = 0, b = tail.run.length; while (a < b) { const m = a + b >> 1; tail.run[m] <= y ? a = m + 1 : b = m; } return tail.len[Math.max(0, a - 1)]; };   // how long the tail is before it first goes below y

  /* ---------------------------------------------------------------- what she does by herself, sheet by sheet */
  const stations = $$(".st"); let life = {};
  const finish = (s) => { geo(s).forEach(bare); $$(".al-read", s).forEach((n) => { n.parentElement.textContent = n.textContent; }); s.classList.remove("on"); s.classList.add("done"); };
  const from = () => { const v = view(); if (her.y < v.y - 60 || her.y > v.y + v.h + 60) her.at(clamp(her.x, v.x + 40, v.x + v.w - 90), her.y < v.y ? v.y - 40 : v.y + v.h + 20); her.show(); };   // she comes in from the edge she left by
  async function letters(n, token) { const b = her.box(n); await her.go(b.x + 4, b.y + b.h * .7, { slow: 1 }); if (token.off) return; n.style.opacity = 1; const done = write(n, n.textContent, { token, pace: .7 }); const x = b.x + Math.min(b.w, 560) + 14, tight = x > innerWidth - 70; await her.go(tight ? innerWidth - 70 : x, b.y + (tight ? b.h + 70 : b.h * .4), { slow: 1.6 }); return Promise.race([done, run(1600, () => {}, token)]); }   // then she steps aside, off the words
  async function play(s, token) {
    const parts = $$("svg[data-draw], [data-w], [data-click]", s).filter(seen); from();
    for (const n of parts) if (!n.matches("[data-w]") && n.matches("svg")) geo(n).forEach((g) => { g.style.visibility = "hidden"; }); else if (n.matches("[data-w]")) n.style.opacity = 0;
    s.classList.add("on"); token.at = s;
    for (const n of parts) {
      if (n.matches("svg")) await draw(geo(n).sort((x, y) => ("late" in x.dataset) - ("late" in y.dataset)), { token }); else if (n.matches("[data-w]")) await letters(n, token);
      if (n.dataset.click && !token.off) { const b = her.box($$("img", n).filter(seen).at(-1) || n), [x, y] = n.dataset.click.split(" "); await her.go(b.x + b.w * x, b.y + b.h * y, { click: !("wait" in n.dataset) && !token.off }); if ("wait" in n.dataset) await wait(250); }
      if (token.off) break;
    }
    parts.forEach((n) => { if (n.matches("[data-w]")) n.style.opacity = ""; }); finish(s);
  }
  async function intro(token) {
    const s = stations[0], cap = $$(".caps [data-w]", s), abc = geo($(".letters", s)), cat = geo($(".cat", s)), v = view();
    [...abc, ...cat, ...geo($(".round", s))].forEach((n) => { n.style.visibility = "hidden"; }); $$("[data-w]", s).forEach((n) => { n.style.opacity = 0; });
    her.show(v.w * .5, v.h + 30); s.classList.add("on"); token.at = s;
    const names = (async () => { await wait(260); for (const n of cap) { if (token.off) return; n.style.opacity = 1; write(n, n.textContent, { token, pace: .8 }); await wait(130); } })();
    await draw(abc, { ms: 760, token }); await names; if (!token.off) await draw(cat, { ms: 1120, token });
    if (!token.off) { const L = until(v.y + v.h - 10); await chase(L, token, 340); }
    if (!token.off) await draw(geo($(".round", s)), { ms: 280, token }); if (!token.off) await letters($(".get .hand", s), token);
    $$("[data-w]", s).forEach((n) => { n.style.opacity = ""; }); finish(s);
  }
  // the tail grows to L, her pointer at its tip
  async function chase(L, token, ms = 0) { const a = tail.L; if (L - a < 2) return true; from(); token.at = "tail"; const [x, y] = tip(a); await her.go(x, y, { slow: 1 }); if (token.off) return false; return run(ms || clamp((L - a) / 4.5, 140, 700), (u) => { grow(a + (L - a) * u); her.at(...tip(tail.L)); }, token); }

  let wake = () => {}, job = null, ran = false, stopped = false, begun = false;
  const top = (n) => her.box(n).y;
  function next() {
    if (job) { const j = job; job = null; return j; }
    if (stopped || calm) return null;
    const v = view(), low = v.y + v.h;
    for (const s of stations) { const b = her.box(s); if (!s.matches(".done") && b.y + b.h < v.y + v.h * .22) finish(s); }                      // what you have passed is simply there
    const passed = until(v.y - 80); if (passed > tail.L) grow(passed);
    if (!begun) { begun = true; if (stations[0]?.matches("[data-intro]")) { if (v.y < 200) return intro; finish(stations[0]); } }
    const s = stations.find((n) => !n.matches(".done") && !("after" in n.dataset && tail.L < tail.all - 2) && low > top(n) + Math.min(n.offsetHeight * .3, v.h * .4));
    const goal = low > area().h - 3 ? tail.all : until(low - 30), turn = s && ran; ran = false;                                                                                // tail and drawings take turns, so neither waits for the other while you scroll
    if (goal - tail.L > 30 && !turn) { ran = true; return (t) => chase(Math.min(goal, tail.L + 2600), t); }
    return s ? (t) => play(s, t) : null;
  }
  async function live() { while (!dead) { const t = document.hidden ? null : next(); if (!t) { await new Promise((ok) => { wake = ok; }); continue; } life = {}; her.token = life; try { await t(life); } catch (e) { console.error(e); stations.forEach((s) => s.matches(".on") && finish(s)); } } }

  /* ---------------------------------------------------------------- the jobs you give her */
  const dock = $(".dock"), wipe = $("[data-wipe]"), halt = $("[data-halt]"), tell = (t) => { said.textContent = t; };
  const busy = (on) => page.classList.toggle("busy", on);
  function give(fn, words) { life.off = true; const on = stations.find((n) => n.matches(".on")); if (on) finish(on); stopped = false; halt.textContent = T.stop; busy(true); tell(words); job = async (t) => { from(); try { await fn(t); } finally { if (life === t) busy(false); } wipe.hidden = !made.children.length; settle(); if (!t.off) tell(T.done); if (calm) her.hide(); }; wake(); }
  function stop() {
    life.off = true; job = null; stopped = !stopped; halt.textContent = stopped ? T.go : T.stop; busy(false); $(".al-note", her.layer)?.remove(); picking(false); wipe.hidden = !made.children.length;
    if (stopped) { from(); const v = view(); her.note(T.stopped, clamp(her.x + 26, v.x + 12, v.x + v.w - 130), her.y + 54); setTimeout(() => $(".al-note", her.layer)?.remove(), 1800); tell(T.stopped); } else tell(T.going);
    wake();
  }
  const coats = [null, { "#ff7f27": "#9a9a9a", "#b97a57": "#4a4a4a", "#b5e61d": "#ffc90e" }, { "#ff7f27": "#4c8dff", "#b97a57": "#1757ac", "#b5e61d": "#fff200" }, { "#ff7f27": "#ffaec9", "#b97a57": "#e2649f", "#b5e61d": "#99d9ea" }]; let coat = 1;
  async function big(name, vb, box, { fit = "xMidYMid meet", keep = () => true, ms = 1900, colour } = {}, token) {
    let text = SKETCHES[name]; if (colour) text = text.replace(/#[0-9a-f]{6}/g, (c) => colour[c] || c);
    const src = new DOMParser().parseFromString(text, "image/svg+xml").documentElement, s = svg("svg", { viewBox: vb, preserveAspectRatio: fit, width: box.w, height: box.h, fill: "none", "stroke-width": 5 }); s.style.cssText = `left:${box.x}px;top:${box.y}px`;
    for (const n of geo(src).filter(keep)) { const c = document.importNode(n, true); for (let p = n.parentElement; p && p !== src.parentElement; p = p.parentElement) for (const a of ["fill", "stroke"]) if (!c.hasAttribute(a) && p.hasAttribute(a)) c.setAttribute(a, p.getAttribute(a)); if (noir || name === "bicycle") for (const a of ["fill", "stroke"]) if (c.getAttribute(a) === "#000000") c.style[a] = "var(--ink)"; s.append(c); }   // black tyres would be lost on a dark sheet
    s.dataset.name = name; made.append(s); await draw(geo(s), { ms: calm ? 1 : ms, token }); return s;
  }
  const jobs = {
    cat: [T.jobs.cat, async (t) => { const v = view(), k = Math.min(v.w / 384, v.h * 1.3 / 600), s = await big("cat", "60 14 620 606", { x: v.x + v.w / 2 - 230 * k - (v.w > 900 ? v.w * -.06 : -8), y: v.y + v.h * .05, w: 620 * k, h: 606 * k }, { colour: coats[coat++ % 4], ms: 2100 }, t); $$("ellipse", s).forEach((n) => n.classList.add("pu")); eyes(); }],
    house: [T.jobs.house, (t) => { const v = view(), h = v.w > 900 ? v.w / 1290 * 645 : v.h * .62; return big("house", "5 40 1290 605", { x: v.x, y: v.y + v.h - h * .94, w: v.w, h: h * .94 }, { fit: "xMinYMax slice", keep: (n) => n.getAttribute("width") !== "1290", ms: 2400 }, t); }],
    bike: [T.jobs.bike, async (t) => {
      const v = view(), w = Math.min(v.w * .94, v.h * 1.35), s = await big("bicycle", "70 110 860 490", { x: v.x + (v.w - w) / 2, y: v.y + v.h * (v.w > 900 ? .97 : .82) - w * .57, w, h: w * .57 }, { keep: (n) => n.getAttribute("x1") !== "40", ms: 1900 }, t);
      if (t.off || calm) return; await wait(420); if (t.off) return;
      const ms = 1900, o = { duration: ms, easing: "cubic-bezier(.5, 0, .9, .6)", fill: "forwards" }, far = v.x + v.w - s.getBoundingClientRect().left + 40, turn = far / (w / 860 * 152) * 57.3;       // she got the wheels right, so it rolls
      for (const [cx, test] of [[230, (x) => x < 380], [770, (x) => x > 620]]) for (const n of geo(s)) { const x = +(n.getAttribute("x1") || n.getAttribute("cx")), x2 = +(n.getAttribute("x2") || x); if (x && test(x) && test(x2)) { n.style.transformOrigin = `${cx}px 440px`; n.animate([{ rotate: "0deg" }, { rotate: `${turn}deg` }], o); } }
      s.style.willChange = "transform"; const a = s.animate([{ transform: "none" }, { transform: `translateX(${far}px)` }], o); her.go(v.x + v.w * .82, v.y + v.h * .3); while (a.playState === "running") { if (t.off) { s.getAnimations({ subtree: true }).forEach((x) => x.pause()); return; } await wait(40); } s.remove(); }],
    dark: [T.jobs.dark, async (t) => {
      const now = root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"), to = now === "dark" ? "light" : "dark", W = innerWidth, H = innerHeight, n = W > 900 ? 5 : 6, b = H / n, s = svg("svg", { class: "brush", "aria-hidden": "true" });
      let d = `M${-b} ${b * .4}`; for (let i = 0; i < n; i++) d += i % 2 ? `L${-b * .3} ${b * (i + .7)}` : `L${W + b * .3} ${b * (i + .3)}`; const p = svg("path", { d, stroke: to === "dark" ? "#191919" : "#fff", "stroke-width": b * 1.75 }); s.append(p); page.append(s);
      if (!calm && !(await draw([p], { ms: 1050, token: t }))) return s.remove();
      root.dataset.theme = to; try { localStorage.setItem("light", to); } catch { /* a private window */ } $("[data-job=dark]").textContent = to === "dark" ? T.light : T.dark; await wait(60); s.style.opacity = 0; await wait(260); s.remove(); }],
    where: [T.jobs.where, async (t) => {
      $(".btn", made)?.remove(); $(".big", made)?.remove(); const v = view(), wide = v.w > 900, a = el("a", "btn", T.get); a.href = file || T.download; const w = wide ? 320 : 230, h = wide ? 110 : 86, x = v.x + v.w * (wide ? .58 : .5) - (wide ? 0 : w / 2), y = v.y + v.h * (wide ? .3 : .5);
      const s = svg("svg", { class: "big", width: v.w, height: v.h }); s.style.cssText = `left:${v.x}px;top:${v.y}px`; const X = x - v.x, Y = y - v.y, P = (p) => svg("path", { d: p });
      const box = P(`M${X + 8} ${Y}L${X + w} ${Y - 2}L${X + w} ${Y + h}L${X} ${Y + h}L${X} ${Y - 4}`), arrow = wide ? [`M${v.w * .1} ${v.h * .82}C${v.w * .16} ${v.h * .3} ${v.w * .36} ${v.h * .22} ${X - 44} ${Y + h / 2}`, `M${X - 44} ${Y + h / 2}L${X - 128} ${Y - 26}M${X - 44} ${Y + h / 2}L${X - 132} ${Y + h + 6}`] : [`M${v.w * .16} ${v.h * .12}C${v.w * .9} ${v.h * .1} ${v.w * .8} ${v.h * .32} ${v.w * .5} ${Y - 26}`, `M${v.w * .5} ${Y - 26}L${v.w * .52} ${Y - 92}M${v.w * .5} ${Y - 26}L${v.w * .68} ${Y - 54}`];
      s.append(box); made.append(s); made.removeAttribute("aria-hidden"); await draw([box], { ms: 420, token: t }); if (t.off) return; a.style.cssText = `left:${x}px;top:${y}px`; made.append(a); a.focus({ preventScroll: true });
      const lines = arrow.map(P); s.append(...lines); await draw(lines, { ms: 620, token: t }); }],
  };
  let hue = 0; const marks = [
    (x, y, w, h) => [`M${x + w * .2} ${y - 8}C${x + w * .7} ${y - 26} ${x + w + 24} ${y - 8} ${x + w + 18} ${y + h * .5}C${x + w + 12} ${y + h + 18} ${x + w * .6} ${y + h + 22} ${x + w * .3} ${y + h + 14}C${x - 26} ${y + h + 4} ${x - 30} ${y + 4} ${x + w * .26} ${y - 14}`],
    (x, y, w, h) => [`M${x} ${y + h + 6}C${x + w * .3} ${y + h - 2} ${x + w * .7} ${y + h + 12} ${x + w} ${y + h + 2}`, `M${x + 8} ${y + h + 20}C${x + w * .4} ${y + h + 12} ${x + w * .7} ${y + h + 24} ${x + w * .92} ${y + h + 15}`],
    (x, y, w, h) => { const X = x + w * .5, Y = y + h + 8; return [`M${X + 190} ${Y + 170}C${X + 150} ${Y + 40} ${X + 60} ${Y + 90} ${X} ${Y}`, `M${X} ${Y}L${X + 6} ${Y + 44}M${X} ${Y}L${X + 44} ${Y + 14}`]; }];
  const mark = (node) => give(async (t) => {
    const b = her.box(node), s = svg("svg", { class: "mark", width: 1, height: 1 }); s.style.cssText = "left:0;top:0;overflow:visible"; s.append(...marks[hue++ % 3](b.x, b.y, b.w, b.h).map((d) => svg("path", { d }))); made.append(s); await draw(geo(s), { ms: calm ? 1 : 480, token: t }); }, T.jobs.pick);
  function picking(on) { root.classList.toggle("pick", on); $("[data-job=pick]").setAttribute("aria-pressed", on); if (on) tell(T.point); }
  page.addEventListener("click", (e) => { if (!root.classList.contains("pick") || e.target.closest(".dock")) return; e.preventDefault(); picking(false); const n = e.target.closest("a, button, h1, h2, h3, .q, .crop, video, .ph, .key, p, li, svg") || e.target; if (n !== main && main.contains(n)) mark(n); }, { capture: true, signal: end.signal });

  $(".jobs").addEventListener("click", (e) => { const b = e.target.closest("[data-job]"); if (!b) return; const k = b.dataset.job; dock.classList.remove("is-open"); $(".open").setAttribute("aria-expanded", "false");
    if (k === "pick") { if (e.detail === 0) { const v = innerHeight; mark($$("h2, .q").find((n) => { const r = n.getBoundingClientRect(); return r.top > 0 && r.bottom < v; }) || $("h1, h2")); } else picking(!root.classList.contains("pick")); return; }
    picking(false); give(jobs[k][1], jobs[k][0]); settle(); }, { signal: end.signal });
  $(".open").addEventListener("click", (e) => { const on = dock.classList.toggle("is-open"); e.currentTarget.setAttribute("aria-expanded", on); settle(); }, { signal: end.signal });
  halt.addEventListener("click", stop, { signal: end.signal }); halt.textContent = T.stop; wipe.hidden = true; if (calm) halt.hidden = true;
  wipe.addEventListener("click", () => give(async (t) => { const v = view(), old = [...made.children]; her.at(v.x + 10, v.y + v.h * .3); if (!calm) await run(420, (u) => { const x = v.x + v.w * u; made.style.clipPath = `inset(0 0 0 ${x}px)`; her.at(x, v.y + v.h * (.5 + .22 * Math.sin(u * 22))); }, {}); old.forEach((n) => n.remove()); made.style.clipPath = ""; made.setAttribute("aria-hidden", "true"); }, T.jobs.wipe), { signal: end.signal });
  // Esc twice, as in the app: a key on the keyboard or the two on the page
  let esc = 0; const twice = () => { const t = performance.now(); if (t - esc < 900) { esc = 0; if (!stopped) stop(); } else esc = t; };
  addEventListener("keydown", (e) => { if (e.key !== "Escape" || e.repeat) return; const k = $$(".key")[esc && performance.now() - esc < 900 ? 1 : 0]; if (k) { k.classList.add("down"); setTimeout(() => k.classList.remove("down"), 160); } twice(); });
  $$("[data-esc]").forEach((b) => b.addEventListener("click", twice, { signal: end.signal }));

  /* ---------------------------------------------------------------- cats watch pointers: yours, or hers while yours rests */
  let mx = 0, my = 0, mt = -1e9, asked = 0;
  function eyes() { asked = 0; const mine = performance.now() - mt < 2500, o = area(), x = mine ? mx : her.x + o.x, y = mine ? my : her.y + o.y;
    for (const p of $$(".pu")) { const r = p.ownerSVGElement.getBoundingClientRect(); if (r.bottom < 0 || r.top > innerHeight) continue; const c = p.getBoundingClientRect(), dx = x - c.left - c.width / 2, dy = y - c.top - c.height / 2, d = Math.hypot(dx, dy) || 1; p.style.transform = `translate(${(dx / d * Math.min(12, d / 14)).toFixed(1)}px, ${(dy / d * Math.min(5, d / 14)).toFixed(1)}px)`; } }
  const look = () => { asked ||= requestAnimationFrame(eyes); };
  if (!calm) { addEventListener("pointermove", (e) => { if (e.pointerType === "touch") return; mx = e.clientX; my = e.clientY; mt = performance.now(); look(); }, { passive: true }); const at = her.at.bind(her); her.at = (x, y) => { at(x, y); if (performance.now() - mt > 2500) look(); }; }

  /* ---------------------------------------------------------------- the film plays once when you get to it; the tail is laid again when the page changes its shape */
  const film = $("[data-play]"); if (!calm && film) watch((es, io) => es.forEach((e) => { if (e.isIntersecting) { film.play().catch(() => {}); io.disconnect(); } }), { threshold: .6 }).observe(film);
  if ($(".hero")) watch(([e]) => { dock.classList.toggle("small", e.intersectionRatio < .45); settle(); }, { threshold: [0, .45, .9] }).observe($(".hero")); else dock.classList.add("small", "off");                  // on the first sheet the bench lies open, further down it is one button
  // the small bench never lies on words, drawings or the tail: it steps aside while the page moves and comes back where there is room
  const opener = $(".open"), small = () => getComputedStyle(opener).display !== "none" && !dock.matches(".is-open"), plain = () => { dock.style.left = dock.style.top = dock.style.bottom = dock.style.translate = ""; };
  function room() {
    const W = root.clientWidth, H = innerHeight, w = dock.offsetWidth, h = dock.offsetHeight, no = [], near = (r) => r.bottom > -4 && r.top < H + 4 && r.width > 1 && r.height > 1, add = (r) => { if (near(r)) no.push([r.left, r.top, r.right, r.bottom]); };
    const words = document.createTreeWalker(page, NodeFilter.SHOW_TEXT), range = document.createRange();
    for (let n; n = words.nextNode();) { const p = n.parentElement; if (!n.data.trim() || p.closest(".dock, .al-layer, .made, .sr, .skip") || !near(p.getBoundingClientRect())) continue; range.selectNodeContents(n); for (const r of range.getClientRects()) add(r); }
    for (const n of $$("svg:not(.tail, .al-ink), video, img, .crop, .key, .btn, .slab a, .bar, .menu, .cmd")) if (!n.closest(".dock, .al-layer, .made, .frame")) add(n.getBoundingClientRect());
    const o = area(), k = tail.w / 2 + tail.edge; for (let i = 0; i < tail.pts.length; i += 2) { const [x, y] = tail.pts[i], X = x + o.x, Y = y + o.y; if (Y > -k && Y < H + k) no.push([X - k, Y - k, X + k, Y + k]); }
    const mid = (W - w) / 2, low = H - h - 14, gap = 8; let best = null, cost = 1e9;
    for (let y = low; y >= 8; y -= 10) { if ((low - y) * 1.5 > cost) break; for (let x = 10; x <= W - w - 10; x += 12) { const c = (low - y) * 1.5 + Math.abs(x - mid); if (c < cost && !no.some(([l, t, r, b]) => x < r + gap && x + w > l - gap && y < b + gap && y + h > t - gap)) { cost = c; best = [x, y]; } } }
    return best;
  }
  let rest = 0; const settle = () => { if (dead) return; if (!small()) { plain(); dock.classList.remove("off"); return; } const at = room(); if (at) { dock.style.left = `${at[0]}px`; dock.style.top = `${at[1]}px`; dock.style.bottom = "auto"; dock.style.translate = "none"; } else plain(); dock.classList.toggle("off", !at && !page.matches(".busy") && !dock.contains(document.activeElement)); };
  const moved = () => { clearTimeout(rest); rest = setTimeout(settle, 190); if (small() && !page.matches(".busy")) dock.classList.add("off"); };
  addEventListener("scroll", moved, { passive: true }); addEventListener("resize", moved); addEventListener("focusin", (e) => { if (dock.contains(e.target)) dock.classList.remove("off"); });
  $(".give").addEventListener("click", () => { dock.classList.add("is-open"); opener.setAttribute("aria-expanded", "true"); settle(); $(".jobs button").focus({ preventScroll: true }); }, { signal: end.signal });
  document.addEventListener("click", (e) => { if (dock.matches(".is-open") && !dock.contains(e.target) && !e.target.closest(".give")) { dock.classList.remove("is-open"); opener.setAttribute("aria-expanded", "false"); settle(); } }, { signal: end.signal });
  // you are always ahead of her if you want: what she is busy with is finished at once when it has left the screen
  const catchUp = () => { if (life.at && !life.off) { const v = view(), y = life.at === "tail" ? tip(tail.L)[1] : top(life.at) + life.at.offsetHeight; if (y < v.y - 20 || (life.at === "tail" ? y : top(life.at)) > v.y + v.h + 200) life.off = true; } wake(); };
  addEventListener("scroll", catchUp, { passive: true }); document.addEventListener("visibilitychange", () => wake(), { signal: end.signal });
  let size = "", soon = 0; const shape = new ResizeObserver(() => { const s = main.offsetWidth + " " + main.offsetHeight; if (s === size) return; size = s; clearTimeout(soon); soon = setTimeout(() => { lay(); if (calm) grow(tail.all); settle(); wake(); }, begun ? 120 : 0); }); shape.observe(main);
  (document.fonts?.ready || Promise.resolve()).then(() => { if (dead) return; size = main.offsetWidth + " " + main.offsetHeight; lay(); if (calm) { stations.forEach(finish); grow(tail.all); begun = true; } settle(); live(); });
  const t0 = matchMedia("(prefers-color-scheme: dark)").matches, now = root.dataset.theme || (t0 ? "dark" : "light"); if (!noir) $("[data-job=dark]").textContent = now === "dark" ? T.light : T.dark;
  window.she = { her, tail, stations, stop, room, get stopped() { return stopped; } };

  window.Play?.start(page, { signal: end.signal, calm });
  return () => {
    dead = true; life.off = true; end.abort(); wake(); shape.disconnect(); eyesOn.forEach((w) => w.disconnect()); clearTimeout(soon); clearTimeout(rest); plain(); dock.classList.remove("is-open", "small", "off"); film?.pause(); root.classList.remove("pick"); page.classList.remove("busy");
    stations.forEach((n) => { finish(n); n.classList.remove("done"); }); for (const n of [made, frame, back, front, her.layer]) n.remove();
  };
}
window.Cat = { start };
})();
