// The site as people see it: every page whole in both themes and sizes, whether the tail runs through words, then the page while ALICE draws it.
import { chromium, firefox, webkit } from "playwright-core";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
const [base, out, part] = process.argv.slice(2), log = [];
mkdirSync(out, { recursive: true });
const axe = readFileSync("node_modules/axe-core/axe.min.js", "utf8"), browser = await chromium.launch({ channel: "chrome" });
const WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36";
const PAGES = [["home", ""], ["lumiere", "lumiere/"], ["jobs", "lumiere/jobs/"], ["app", "lumiere/app/"], ["download", "lumiere/download/"], ["versions", "lumiere/releases/"], ["version", "lumiere/releases/0.8.0/"], ["models", "models/"], ["lemma", "models/lemma/"], ["news", "news/"], ["about", "about/"], ["privacy", "privacy/"], ["404", "404.html"]];
const open = async ({ w = 1440, h = 900, theme = "light", still = false, lang = "tr", js = true, b = browser } = {}) => {
  const phone = w < 700, page = await (await b.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: phone ? 1.5 : 1, ...(b === browser ? { isMobile: phone, hasTouch: phone, bypassCSP: true, userAgent: phone ? undefined : WIN } : {}), colorScheme: theme, reducedMotion: still ? "reduce" : "no-preference", locale: lang === "tr" ? "tr-TR" : "en-US", javaScriptEnabled: js })).newPage();
  page.on("pageerror", (e) => log.push("ERROR " + e.message)); page.on("console", (m) => { if (m.type() === "error") log.push("CONSOLE " + m.text()); }); page.on("response", (r) => { if (r.status() >= 400) log.push(`${r.status()} ${r.url()}`); });
  page.lang = lang; return page;
};
const go = async (page, p) => { await page.goto(base + (page.lang === "tr" && p !== "404.html" ? "tr/" : "") + p); await page.evaluate(() => document.fonts.ready); };
const shot = (page, name, o = {}) => page.screenshot({ path: `${out}/${name}.jpg`, type: "jpeg", quality: 62, ...o });
const cross = () => { const t = window.she?.tail; if (!t?.all) return []; const o = document.querySelector("main").getBoundingClientRect(), hit = new Map(), w = document.createTreeWalker(document.querySelector(".page"), NodeFilter.SHOW_TEXT);
  for (let n; n = w.nextNode();) { if (!n.data.trim() || n.parentElement.closest(".sr, .slab, .key, .btn, .menu, .dock, .bar, .try, style, .al-layer") || !n.parentElement.checkVisibility()) continue; const r = document.createRange(); r.selectNodeContents(n); for (const b of r.getClientRects()) { if (b.width < 3) continue; const sh = b.height > 60 ? b.height * .2 : 2, k = t.w / 2 + t.edge; let c = 0; for (const [x, y] of t.pts) { const X = x + o.left, Y = y + o.top; if (X > b.left - k && X < b.right + k && Y > b.top + sh - k && Y < b.bottom - sh + k) c++; } if (c) hit.set(n.data.trim().slice(0, 40), Math.max(c, hit.get(n.data.trim().slice(0, 40)) || 0)); } }
  return [...hit].map(([a, b]) => `${a} (${b})`); };
for (const [size, w, h] of [["desk", 1440, 900], ["wide", 1920, 960], ["low", 1366, 640], ["mid", 1024, 720], ["tab", 820, 1100], ["phone", 390, 800]]) for (const theme of ["light", "dark"]) for (const lang of ["tr", "en"]) {
  if (["desk", "phone"].includes(size) ? part !== `${size}-${theme}` : part !== "sizes" || theme === "dark") continue;
  const page = await open({ w, h, theme, lang, still: true });
  for (const [n, p] of PAGES) {
    if (n === "404" && lang === "tr") continue;
    await go(page, p);
    await page.evaluate(async () => { document.querySelectorAll("img[loading]").forEach((i) => i.loading = "eager"); await Promise.all([...document.images].filter((i) => i.offsetParent).map((i) => i.decode().catch(() => {}))); }); await page.waitForTimeout(400);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth); if (wide > 0) log.push(`WIDE ${size} ${lang} ${n} ${wide}`);
    if (theme === "light") for (const c of await page.evaluate(cross)) log.push(`CROSS ${size} ${lang} ${n}: ${c}`);
    if (["desk", "phone"].includes(size)) { await page.evaluate(axe); for (const v of (await page.evaluate(() => axe.run())).violations) log.push(`AXE ${size} ${theme} ${lang} ${n}: ${v.id} x${v.nodes.length} ${v.nodes[0].html.slice(0, 120)} ${(v.nodes[0].any[0] || {}).message || ""}`); if (theme === "light" && lang === "tr") log.push(`LONG ${size} ${n} ${await page.evaluate(() => (document.documentElement.scrollHeight / innerHeight).toFixed(1))}`); }
    if (lang === "en" && n !== "404" && (theme === "dark" || !["desk", "phone"].includes(size))) continue; if (["wide", "tab"].includes(size) && !["home", "lumiere", "app", "news", "about", "lemma"].includes(n)) continue;
    await shot(page, `${size}-${n}-${lang}-${theme}`, { fullPage: size !== "low", quality: 50 });
  }
  await page.context().close();
}
/* as it moves */
const walk = async (p, step, ms, name) => { const H = await p.evaluate(() => document.documentElement.scrollHeight - innerHeight); let i = 0; for (let y = 0; y < H; y += step) { await p.mouse.wheel(0, step); await p.waitForTimeout(ms); if (name) await shot(p, `m-${name}-${i++}`); } };
let p;
const wide = { w: 1536, h: 730 };
if (part === "home") {
  p = await open(wide); await go(p, ""); for (let i = 0; i < 4; i++) { await shot(p, `m-home-${i}`); await p.waitForTimeout(700); } await p.waitForTimeout(2600); await shot(p, "m-home-4"); await walk(p, 400, 900, "homewalk"); await p.waitForTimeout(900); await shot(p, "m-homeend");
  await p.click(".wing [data-next]"); for (let i = 0; i < 3; i++) { await p.waitForTimeout(130); await shot(p, `m-slide-${i}`); } await p.waitForTimeout(2600); await shot(p, "m-screen"); await walk(p, 420, 1100, "screenwalk");
  p = await open({ w: 390, h: 760 }); await go(p, ""); await p.waitForTimeout(4600); await shot(p, "m-phone"); await go(p, "lumiere/jobs/"); await p.waitForTimeout(900); await p.click(".menu"); await p.waitForTimeout(200); await shot(p, "m-phonemenu"); await p.click(".menu"); await p.click(".open"); await p.waitForTimeout(200); await shot(p, "m-phonedock");
  p = await open({ js: false }); await p.goto(base + "tr/"); await shot(p, "nojs-home"); await p.goto(base + "tr/lumiere/download/"); await shot(p, "nojs-download");
}
if (part === "home") {   // the picture that links to the site show
  for (const lang of ["en", "tr"]) { p = await open({ w: 1280, h: 640, still: true, lang }); await go(p, ""); await p.addStyleTag({ content: "header, .dock, .hero .say .get, .hero .say .small { display: none !important } .hero { padding: 26px 60px 0 !important; min-height: 640px !important; height: 640px } .hero h1 { width: 100% !important } .hero .cat { --cw: 330px; right: 50px !important } .hero .say { margin: auto 0 !important; padding: 0 0 30px !important; width: 700px !important } .hero .lead { font-size: 40px !important }" }); await p.waitForTimeout(500); await shot(p, `share-${lang}`, { quality: 88 }); }
  // for the report
  for (const [n, u] of [["news", "news/"], ["about", "about/"]]) { p = await open({ w: 1440, h: 810, still: true }); await go(p, u); await p.addStyleTag({ content: ".dock.small { display: none }" }); await p.waitForTimeout(400); await shot(p, `r-${n}`, { quality: 82 }); }
}
if (part === "walk") {   // the three drawings, on the home page and on Lemma's, and the foot of every page of Lumiere
  for (const [size, o] of [["desk", { w: 1440, h: 860 }], ["phone", { w: 390, h: 800 }]]) { p = await open({ ...o, still: true });
    for (const n of ["1", "2", "3"]) { await go(p, "models/lemma/"); await p.click(`.try [data-idea="${n}"]`); await p.waitForTimeout(500); await p.addStyleTag({ content: ".try, .dock { display: none !important }" }); await shot(p, `i-${size}-lemma-${n}`, { quality: 80 }); await go(p, "models/"); await p.click(`.try [data-idea="${n}"]`); await p.waitForTimeout(300); await shot(p, `i-${size}-models-${n}`, { fullPage: true, quality: 55 }); await go(p, ""); await p.click(`.try [data-idea="${n}"]`); await p.waitForTimeout(500); const b = await p.$(".f-noir.wing"); await b.scrollIntoViewIfNeeded(); await p.waitForTimeout(300); if (n === "1") await shot(p, `i-${size}-try`); await p.addStyleTag({ content: ".try, .dock { display: none !important }" }); await b.screenshot({ path: `${out}/i-${size}-home-${n}.jpg`, type: "jpeg", quality: 80 }); }
    for (const [n, u] of [["lumiere", "lumiere/"], ["jobs", "lumiere/jobs/"], ["app", "lumiere/app/"]]) { await go(p, u); await shot(p, `f-${size}-${n}-top`); await p.evaluate(() => { document.documentElement.style.scrollBehavior = "auto"; scrollTo(0, document.querySelector(".next").getBoundingClientRect().top + scrollY - innerHeight * .75); }); await p.waitForTimeout(300); await shot(p, `f-${size}-${n}-near`); await p.evaluate(() => scrollTo(0, 1e6)); await p.waitForTimeout(300); await shot(p, `f-${size}-${n}-foot`, { quality: 80 }); } }

  p = await open(wide);
  for (const [n, u] of [["front", "lumiere/"], ["models", "models/"], ["lemma", "models/lemma/"], ["news", "news/"], ["about", "about/"]]) { await go(p, u); await p.waitForTimeout(2500); await walk(p, 460, 1100, n); }
  await go(p, "lumiere/download/"); await p.waitForTimeout(3800); await shot(p, "m-download");
}
if (part === "jobs") {
  p = await open(wide);
  await go(p, ""); await p.waitForTimeout(4200); await p.click('.try [data-idea="2"]'); await p.waitForTimeout(700); await shot(p, "m-idea-a"); await p.waitForTimeout(2600); await shot(p, "m-idea-b"); await p.click('.try [data-idea="3"]'); await p.waitForTimeout(2600); await shot(p, "m-idea-c");
  await go(p, "lumiere/jobs/"); await p.mouse.wheel(0, 9000); await p.waitForTimeout(700); await shot(p, "m-fast"); await p.mouse.wheel(0, -9000); await p.waitForTimeout(900); await shot(p, "m-fastup"); await p.mouse.wheel(0, 1500); await p.waitForTimeout(600); await p.reload(); await p.waitForTimeout(2600); await shot(p, "m-reload"); await p.setViewportSize({ width: 1000, height: 700 }); await p.waitForTimeout(900); await shot(p, "m-resize");
  await p.setViewportSize({ width: 1536, height: 730 }); await go(p, "lumiere/app/"); await p.waitForTimeout(3500); for (const j of ["cat", "house", "bike", "dark", "where"]) { await p.click(".open"); await p.click(`[data-job=${j}]`); await p.waitForTimeout(j === "bike" ? 2500 : 3300); await shot(p, `m-job-${j}`); if (await p.isVisible("[data-wipe]")) { await p.click("[data-wipe]"); await p.waitForTimeout(900); } }
  await p.keyboard.press("Escape"); await p.keyboard.press("Escape"); await p.waitForTimeout(500); await shot(p, "m-esc");
}
if (part === "engines") for (const [k, b] of [["firefox", firefox], ["webkit", webkit]]) { const B = await b.launch(); for (const [n, w, h] of [["desk", 1440, 860], ["phone", 390, 760]]) { const q = await open({ w, h, b: B }); const L = log.length; await go(q, ""); await q.waitForTimeout(5200); await shot(q, `${k}-${n}-home`); await go(q, "models/lemma/"); await q.waitForTimeout(2600); await shot(q, `${k}-${n}-lemma`); await go(q, "lumiere/download/"); await q.waitForTimeout(3600); await shot(q, `${k}-${n}-download`); for (let i = L; i < log.length; i++) log[i] = k + " " + log[i]; } await B.close(); }
writeFileSync(`${out}/log-${part}.txt`, [...new Set(log)].join("\n") + "\n"); console.log([...new Set(log)].join("\n") || "clean");
await browser.close();
