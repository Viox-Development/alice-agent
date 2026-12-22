// The site as people see it: every page whole in both themes and sizes, then the light and ALICE's hand while they move.
import { chromium } from "playwright-core";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
const [base, out] = process.argv.slice(2), log = [];
mkdirSync(out, { recursive: true });
const axe = readFileSync("node_modules/axe-core/axe.min.js", "utf8"), browser = await chromium.launch({ channel: "chrome" });
const PAGES = [["home", ""], ["lumiere", "lumiere/"], ["download", "download/"], ["versions", "lumiere/releases/"], ["version", "lumiere/releases/0.8.0/"], ["models", "models/"], ["model", "models/example/"], ["privacy", "privacy/"], ["404", "404.html"]];
const open = async ({ w = 1440, h = 900, theme = "light", still = false, lang = "tr", js = true } = {}) => {
  const phone = w < 700, page = await (await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: phone ? 1.5 : 1, isMobile: phone, hasTouch: phone, colorScheme: theme, reducedMotion: still ? "reduce" : "no-preference", locale: lang === "tr" ? "tr-TR" : "en-US", bypassCSP: true, javaScriptEnabled: js })).newPage();
  page.on("pageerror", (e) => log.push("ERROR " + e.message)); page.on("console", (m) => { if (m.type() === "error") log.push("CONSOLE " + m.text()); }); page.on("response", (r) => { if (r.status() >= 400) log.push(`${r.status()} ${r.url()}`); });
  page.lang = lang; return page;
};
const go = async (page, p) => { await page.goto(base + (page.lang === "tr" && p !== "404.html" ? "tr/" : "") + p); await page.evaluate(() => document.fonts.ready); };
const shot = (page, name, o = {}) => page.screenshot({ path: `${out}/${name}.jpg`, type: "jpeg", quality: 66, ...o });
for (const [size, w, h] of [["desk", 1440, 900], ["phone", 390, 800]]) for (const theme of ["light", "dark"]) for (const lang of ["tr", "en"]) {
  const page = await open({ w, h, theme, lang, still: true });
  for (const [n, p] of PAGES) {
    if (n === "404" && lang === "tr") continue;
    await go(page, p);
    await page.evaluate(async () => { document.querySelectorAll("img[loading]").forEach((i) => i.loading = "eager"); await Promise.all([...document.images].map((i) => i.decode().catch(() => {}))); }); await page.waitForTimeout(350);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth); if (wide > 0) log.push(`WIDE ${size} ${lang} ${n} ${wide}`);
    await page.evaluate(axe); for (const v of (await page.evaluate(() => axe.run())).violations) log.push(`AXE ${size} ${theme} ${lang} ${n}: ${v.id} x${v.nodes.length} ${v.nodes[0].html.slice(0, 120)} ${(v.nodes[0].any[0] || {}).message || ""}`);
    if (lang === "en" && n !== "404" && (size === "desk") === (theme === "dark")) continue;
    await shot(page, `${size}-${n}-${lang}-${theme}`, { fullPage: true });
  }
}
for (const w of [320, 700, 768, 1024, 1920]) { const page = await open({ w, still: true }); for (const [n, p] of PAGES.slice(0, 8)) { await go(page, p); await page.waitForTimeout(200); const x = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth); if (x > 0) log.push(`WIDE ${w} ${n} ${x}`); if (n === "home" || (w === 768 && n === "lumiere")) await shot(page, `w${w}-${n}`); } }
/* the moving parts */
const stand = (page, sel, at) => page.evaluate(([sel, at]) => { document.documentElement.style.scrollBehavior = "auto"; const r = document.querySelector(sel).getBoundingClientRect(); scrollTo(0, scrollY + r.bottom - innerHeight * at); }, [sel, at]);
const frames = async (page, name, n, ms) => { for (let i = 0; i < n; i++) { await shot(page, `m-${name}-${i}`); await page.waitForTimeout(ms); } };
const drag = async (page, name, to) => { const b = await page.locator(".lamp").boundingBox(); await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2); await page.mouse.down(); let i = 0; for (const [x, y] of to) { await page.mouse.move(x, y, { steps: 12 }); await page.waitForTimeout(150); await shot(page, `m-${name}-${i++}`); } await page.mouse.up(); };
let p = await open(); await go(p, ""); await frames(p, "intro", 3, 350); await p.waitForTimeout(3000); await shot(p, "m-home");
log.push("FPS " + await p.evaluate(() => new Promise((ok) => { let n = 0; const t0 = performance.now(); const go = (t) => { n++; document.querySelector(".lamp").dispatchEvent(new KeyboardEvent("keydown", { key: n % 40 < 20 ? "ArrowRight" : "ArrowLeft", bubbles: true })); t - t0 < 2000 ? requestAnimationFrame(go) : ok(Math.round(n / 2)); }; requestAnimationFrame(go); })));
await drag(p, "drag", [[500, 60], [900, 110]]); await p.waitForTimeout(6800); await shot(p, "m-back");
await stand(p, ".board", .62); await p.waitForTimeout(2500); await shot(p, "m-cat-0"); await p.waitForTimeout(2500); await shot(p, "m-cat-1"); await p.waitForTimeout(5000); await shot(p, "m-cat-2");
await p.click('[data-job="house"]'); await p.waitForTimeout(3500); await shot(p, "m-house-0"); await p.waitForTimeout(6000); await shot(p, "m-house-1");
await p.click('[data-job="mine"]'); { const b = await p.locator(".board canvas").boundingBox(); for (const s of [0, 1, 2]) { await p.mouse.move(b.x + 120 + s * 120, b.y + b.height - 30); await p.mouse.down(); for (let i = 0; i < 30; i++) await p.mouse.move(b.x + 120 + s * 120 + Math.sin(i / 4) * 50, b.y + b.height - 30 - i * 9); await p.mouse.up(); } } await p.waitForTimeout(400); await shot(p, "m-mine");
await stand(p, ".panes", .56); await p.waitForTimeout(700); await shot(p, "m-panes");
p = await open({ theme: "dark" }); await go(p, ""); await p.waitForTimeout(4500); await shot(p, "m-night"); await stand(p, ".board", .62); await p.waitForTimeout(8500); await shot(p, "m-night-cat");
p = await open(); await go(p, "lumiere/"); await p.waitForTimeout(6500); await shot(p, "m-lumiere"); await stand(p, ".focus .stand", .7); await p.waitForTimeout(700); await shot(p, "m-focus"); await stand(p, ".six", .6); await p.waitForTimeout(700); await shot(p, "m-six"); await stand(p, "[data-count]", .46); await p.waitForTimeout(3300); await shot(p, "m-count-0"); await p.waitForTimeout(9000); await shot(p, "m-count-1"); await stand(p, ".pocket .stand", .85); await p.waitForTimeout(700); await shot(p, "m-pocket");
for (const [n, u] of [["download", "download/"], ["versions", "lumiere/releases/"], ["privacy", "privacy/"], ["models", "models/"]]) { await go(p, u); await p.waitForTimeout(900); await shot(p, "m-" + n); }
p = await open({ w: 390, h: 760 }); await go(p, ""); await p.waitForTimeout(4300); await shot(p, "m-phone"); await stand(p, ".board", .55); await p.waitForTimeout(8000); await shot(p, "m-phone-cat"); await stand(p, ".panes", .45); await p.waitForTimeout(800); await shot(p, "m-phone-panes"); await go(p, "download/"); await p.waitForTimeout(800); await shot(p, "m-phone-download"); await go(p, "lumiere/"); await p.waitForTimeout(6000); await shot(p, "m-phone-lumiere"); await stand(p, "[data-count]", .4); await p.waitForTimeout(3300); await shot(p, "m-phone-count");
p = await open({ js: false }); await p.goto(base + "tr/"); await shot(p, "nojs-home"); await p.goto(base + "tr/download/"); await shot(p, "nojs-download");
writeFileSync(`${out}/pages-log.txt`, [...new Set(log)].join("\n") + "\n"); console.log([...new Set(log)].join("\n") || "clean");
await browser.close();
