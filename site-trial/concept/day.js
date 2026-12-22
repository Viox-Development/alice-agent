// The day: a sunlit copy of the page, cut to the light of the window (light.js), and the hour told by how far the page is scrolled.
(() => {
  const root = document.documentElement, page = document.querySelector(".page");
  const still = matchMedia("(prefers-reduced-motion: reduce)"), dark = matchMedia("(prefers-color-scheme: dark)");
  const night = () => root.dataset.theme ? root.dataset.theme === "dark" : dark.matches;
  const DOWNLOADS = "https://github.com/Viox-Development/alice-agent/releases/latest/download/";
  const os = /android/i.test(navigator.userAgent) ? "ALICE.apk" : /windows/i.test(navigator.userAgent) ? "ALICE-Setup.exe" : /linux|x11/i.test(navigator.userAgent) ? "ALICE-x86_64.AppImage" : "";
  for (const a of document.querySelectorAll("[data-get]")) a.href = os ? DOWNLOADS + os : "#indir";

  /* ---- the sunlit copy: the same words in black, the app in its light theme */
  const hourswitch = document.querySelector(".hourswitch"); hourswitch.hidden = false;
  const name = () => { const t = night() ? "Gündüze geç" : "Geceye geç"; for (const b of document.querySelectorAll(".hourswitch")) b.textContent = t; };
  const sun = Object.assign(document.createElement("div"), { className: "sun" }), copy = page.cloneNode(true);
  for (const n of copy.querySelectorAll("[id]")) n.removeAttribute("id");
  for (const i of copy.querySelectorAll("img")) { i.loading = "eager"; i.src = i.getAttribute("src").replace("-dark.", "-light."); i.alt = ""; }
  for (const s of copy.querySelectorAll("source")) s.srcset = s.srcset.replace("-dark.", "-light.");
  for (const v of copy.querySelectorAll("video")) { const b = document.createElement("div"); b.style.aspectRatio = "900 / 534"; v.replaceWith(b); }
  const hourShadow = Alice.svg("svg", { class: "hourshadow" });
  sun.append(hourShadow, copy);
  sun.setAttribute("aria-hidden", "true"); sun.inert = true; document.body.append(sun);
  // words change colour at the window's edge but not at its bars: ink stays ink where a thin shadow crosses it. Only the name is cut by both
  const words = document.createElement("div"), print = copy.cloneNode(true); words.className = "sun words"; for (const i of print.querySelectorAll("img, source")) { i.removeAttribute("src"); i.removeAttribute("srcset"); } words.append(print);
  words.setAttribute("aria-hidden", "true"); words.inert = true; document.body.append(words);
  // what the mouse or the keyboard is on shows in the light too
  const all = "a, button", own = page.querySelectorAll(all), twin = copy.querySelectorAll(all);
  own.forEach((n, i) => { for (const [on, off, c] of [["pointerenter", "pointerleave", "is-hover"], ["focus", "blur", "is-focus"]]) { n.addEventListener(on, () => { if (c === "is-hover" || n.matches(":focus-visible")) twin[i].classList.add(c); }); n.addEventListener(off, () => twin[i].classList.remove(c)); } });

  /* ---- the hour */
  const hours = [...page.querySelectorAll(".hour")], sunHours = [...copy.querySelectorAll(".hour")];
  let W = 0, H = 0, R, marks = [], start = night() ? -1.35 : 7.7, drawn = false, drawing = null, last = null;
  function measure() {
    W = root.clientWidth; H = innerHeight; R = room(W, H);
    const y = hours.map((n) => n.offsetTop), h = hours.map((n) => +n.dataset.hour);
    marks = y.map((v, i) => [v, h[i]]);
    marks[0][1] = start;
    if (start < 4) marks.splice(1, 0, [y[1] * .38, 2.4], [y[1] * .56, 5.4]);
    marks.splice(-1, 0, [y.at(-1) - (y.at(-1) - y.at(-2)) * .2, 20.4]);     // the sun is down before the night's words arrive
    root.style.setProperty("--end", root.scrollHeight - H);
  }
  function hourAt(y) {
    let i = 1; while (i < marks.length - 1 && marks[i][0] < y) i++;
    const [a, h] = marks[i - 1], [b, g] = marks[i], t = hold((y - a) / (b - a || 1));
    return mix(h, g, .45 * t + .55 * t * t * (3 - 2 * t));                     // it lingers a little where there is something to read
  }
  const lit = (h) => colour(LIT, h);
  function paint(h) {
    last = h;
    const real = h > 21 && h < 25.5 && playing ? h - 24 : h, t = throwOf(real, R), wall = colour(WALL, real);
    root.style.backgroundColor = wall;
    const on = t.up > 0 && H > 0;
    sun.style.visibility = on ? "" : "hidden";
    words.style.opacity = on && h > 6.6 && h < 19.5 ? 1 : 0;                 // over a wall this dark, black print would be lost in the bars
    if (glass) { glass.style.stroke = wall; glass.firstChild?.setAttribute("transform", glassAt(t)); }
    if (!on) return;
        sun.style.clipPath = `path(evenodd, "${lightPath(t, R, { cat: drawn ? 1 : 0 }) || "M0 0"}")`;
    words.style.clipPath = `path("${outline(t, R) || "M0 0"}")`;
    if (hourShadow.childNodes.length !== 1) hourShadow.replaceChildren(Alice.svg("path"));
    hourShadow.firstChild.setAttribute("d", hourPath(t, R, real)); hourShadow.firstChild.style.fill = wall;
    sun.style.backgroundColor = lit(real); sun.classList.toggle("moon", t.moon);
    sun.style.setProperty("--shade", wall); sun.style.setProperty("--sx", t.k.toFixed(3)); sun.style.setProperty("--sy", t.s.toFixed(3));
  }

  /* ---- scrolling: the copy follows on the compositor where the browser can, else here */
  let byScroll = CSS.supports("animation-timeline: scroll(root block)");
  let asked = false, playing = false;
  function follow() {
    asked = false;
    if (!byScroll) copy.style.transform = print.style.transform = `translateY(${-scrollY}px)`;
    if (!playing) paint(hourAt(scrollY));
  }
  // a phone whose bars slide in and out can count the page's length differently: when the two copies drift apart, follow by hand
  let rest = 0;
  const check = () => { if (byScroll && Math.abs(copy.getBoundingClientRect().top - page.getBoundingClientRect().top) > 1) { byScroll = false; for (const c of [copy, print]) c.classList.remove("by-scroll"); follow(); } };
  const ask = () => { if (!asked) { asked = true; requestAnimationFrame(follow); } };

  // a stretch of the day in a second and a half: when the page opens, and when the switch is pressed
  let token = {};
  function pass(from, to, ms) {
    token.off = true; const mine = token = {}; playing = true;
    return Alice.run(ms, (u) => paint(mix(from, to, 1 - (1 - u) ** 3)), mine).then((ok) => { if (ok) { playing = false; ask(); } return ok; });
  }

  /* ---- the cat: ALICE draws it on the glass once, and from then on it is a shadow like the bars */
  let glass = null, hand = null;
  const catPane = () => panes(R).find((p) => p.i === R.cat[0] && p.j === R.cat[1]);
  const glassAt = (t) => { const c = catAt(catPane()), m = t.m, [x, y] = put(m, c.u, c.v); return `matrix(${m[0] * c.k} ${m[1] * c.k} ${m[2] * c.k} ${m[3] * c.k} ${x} ${y})`; };
  async function drawCat() {
    const mine = drawing = {}, host = document.createElement("div"); host.className = "handhost"; document.body.append(host);
    glass = Alice.svg("svg", { class: "glass", "aria-hidden": "true" }); const g = Alice.svg("g"); glass.append(g); document.body.append(glass);
    hand = new Alice(host, { size: W < 700 ? 24 : 30 }); paint(last);
    const at = (p, len) => { const q = p.getPointAtLength(len).matrixTransform(g.getCTM()); return [q.x, q.y]; };
    hand.show(W * .5, H + 40);
    for (const d of CAT_LINES) {
      const p = Alice.svg("path", { d }); p.style.visibility = "hidden"; g.append(p);
      const len = p.getTotalLength(); p.style.strokeDasharray = `${len} ${len + 20}`;
      await hand.go(...at(p, 0), { slow: d === CAT_LINES[0] ? 2.6 : 1 });
      if (mine.off) return;
      p.style.visibility = "";
      if (!await Alice.run(Math.max(160, len / 2.6), (u) => { const e = u * u * (3 - 2 * u); p.style.strokeDashoffset = len * (1 - e); hand.at(...at(p, len * e)); }, mine)) return;
    }
    await Alice.wait(120); if (mine.off) return;
    hand.click(); endCat(true);
    const p = catPane(), [x, y] = put(throwOf(last, R).m, p.u + p.w * (W < 700 ? .74 : 1.16), p.v + p.h * (W < 700 ? .06 : .3));
    hand.go(x, y);
  }
  function endCat(stay) { drawn = true; if (drawing) drawing.off = true; glass?.remove(); glass = null; if (!stay && hand) { const h = hand; hand = null; h.stop(); h.hide(); setTimeout(() => h.host.remove(), 250); } if (!playing && last !== null && !still.matches) paint(last); }

  /* ---- standing still: one light an hour, none of it moves */
  function stand() {
    let P = "", Q = ""; sun.classList.remove("moon"); hourShadow.replaceChildren();
    hours.forEach((n, i) => {
      const h = i ? +n.dataset.hour : start, t = throwOf(h, R);
      n.style.setProperty("--wall", colour(WALL, h));
      const s = sunHours[i].style; s.setProperty("--lit", lit(h)); s.setProperty("--shade", colour(WALL, h)); s.setProperty("--sx", t.k); s.setProperty("--sy", t.s);
      if (h < 21) { P += lightPath(t, R, { dy: n.offsetTop }); hourShadow.append(Alice.svg("path", { d: hourPath(t, R, h, n.offsetTop), fill: colour(WALL, h) })); if (!t.moon) Q += outline(t, R, n.offsetTop); }
    });
    sun.style.clipPath = `path(evenodd, "${P}")`; words.style.clipPath = `path("${Q}")`; words.style.opacity = 1; sun.style.visibility = ""; root.style.backgroundColor = "";
  }

  let wired = false;
  function set() {
    token.off = true; playing = false; name(); measure();
    root.classList.toggle("moving", !still.matches); root.classList.toggle("standing", still.matches);
    for (const c of [copy, print]) c.classList.toggle("by-scroll", byScroll && !still.matches);
    if (still.matches) { endCat(false); copy.style.transform = print.style.transform = "none"; return stand(); }
    copy.style.transform = print.style.transform = "";
    if (!wired) { wired = true; addEventListener("scroll", () => { if (scrollY > 24 && (!drawn || hand)) endCat(false); if (playing) { token.off = true; playing = false; } ask(); clearTimeout(rest); rest = setTimeout(check, 160); }, { passive: true }); }
    follow();
  }
  hourswitch.addEventListener("click", async () => {
    const from = last ?? start, to = night() ? "light" : "dark"; root.dataset.theme = to; start = to === "dark" ? -1.35 : 7.7;
    if (hand || !drawn) endCat(false);
    set(); if (still.matches) return;
    await pass(from, to === "dark" ? 22.65 : 7.7, 2200);
  });
  still.addEventListener("change", set);
  dark.addEventListener("change", () => { if (!root.dataset.theme) { start = night() ? -1.35 : 7.7; set(); } });
  let w0 = innerWidth, h0 = innerHeight;
  addEventListener("resize", () => { if (innerWidth !== w0 || Math.abs(innerHeight - h0) > 130) { w0 = innerWidth; h0 = innerHeight; set(); } else root.style.setProperty("--end", root.scrollHeight - innerHeight); });
  document.fonts.ready.then(() => { if (wired) { measure(); ask(); } else set(); });
  addEventListener("load", () => { measure(); still.matches ? stand() : ask(); });

  if (scrollY > 24) drawn = true;
  set();
  if (!still.matches && !drawn) pass(start - 1.9, start, 1500).then((ok) => { if (ok && !drawn && scrollY <= 24) drawCat(); });

  // the film of her drawing runs once when it is seen
  const film = document.querySelector("video");
  new IntersectionObserver((e, io) => { if (e[0].isIntersecting && !still.matches) { io.disconnect(); film.play().catch(() => {}); } }, { threshold: .6 }).observe(film);
})();
