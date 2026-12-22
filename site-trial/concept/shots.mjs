// Pictures of this concept. The helpers are given; the list at the bottom is yours. Each line ends up as one jpg in the job's log.
import { chromium } from "playwright-core";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
const [base, out] = process.argv.slice(2), log = [];
mkdirSync(out, { recursive: true });
const browser = await chromium.launch({ channel: "chrome" }), axe = readFileSync("node_modules/axe-core/axe.min.js", "utf8");
export async function open({ w = 1440, h = 900, theme = "light", still = false, lang = "tr-TR" } = {}) {
  const phone = w < 700;
  const page = await (await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: phone ? 1.5 : 1, isMobile: phone, hasTouch: phone, colorScheme: theme, reducedMotion: still ? "reduce" : "no-preference", locale: lang, bypassCSP: true })).newPage();
  page.on("pageerror", (e) => log.push("ERROR " + e.message)); page.on("console", (m) => { if (m.type() === "error") log.push("CONSOLE " + m.text()); });
  await page.goto(base + "index.html"); await page.evaluate(() => document.fonts.ready);
  return page;
}
const shot = (page, name, o = {}) => page.screenshot({ path: `${out}/${name}.jpg`, type: "jpeg", quality: 68, ...o });
// a row of moments: frames(page, "hero", 6, 500) takes six pictures half a second apart
const frames = async (page, name, n, ms) => { for (let i = 0; i < n; i++) { await shot(page, `${name}-${i}`); await page.waitForTimeout(ms); } };
const check = async (page, name) => {
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth); if (wide > 0) log.push(`WIDE ${name} ${wide}px`);
  await page.evaluate(axe); for (const v of (await page.evaluate(() => axe.run())).violations) log.push(`AXE ${name}: ${v.id} x${v.nodes.length} ${v.nodes[0].html.slice(0, 140)}`);
};
/* ---------------------------------------------------------------- yours from here */
const names = ["first", "mail", "guide", "focus", "prism", "cat", "fly", "night"];
const day = async (page, tag, list = names) => { for (const n of list) { await page.evaluate((c) => scrollTo(0, document.querySelector(".hour." + c).offsetTop), n); await page.waitForTimeout(450); await shot(page, `${tag}-${n}`); } await page.evaluate(() => scrollTo(0, 1e6)); await page.waitForTimeout(400); await shot(page, `${tag}-z-floor`); };
let p = await open(); await frames(p, "open", 8, 550); await check(p, "desk"); await day(p, "desk");
const y = await p.evaluate(() => [...document.querySelectorAll(".hour")].map((n) => n.offsetTop)); log.push("follows by " + await p.evaluate(() => document.querySelector(".by-scroll") ? "compositor" : "script")); log.push("tops " + y.join(" "));
for (const [n, v] of [["focus2", y[3] + 480], ["prism2", y[4] + 480], ["dusk1", y[6] + (y[7] - y[6]) * .35], ["dusk2", y[6] + (y[7] - y[6]) * .6]]) { await p.evaluate((t) => scrollTo(0, t), v); await p.waitForTimeout(300); await shot(p, "mid-" + n); }
p = await open({ theme: "dark" }); await p.waitForTimeout(6500); await shot(p, "dark-open");
await p.click(".hourswitch"); await p.waitForTimeout(300); await frames(p, "switch", 3, 500);
p = await open({ theme: "dark" }); await p.waitForTimeout(6000); for (const f of [.3, .5, .7]) { await p.evaluate((g) => scrollTo(0, document.querySelector(".mail").offsetTop * g), f); await p.waitForTimeout(250); await shot(p, "dark-pass-" + f * 10); }
p = await open({ w: 390, h: 844 }); await p.waitForTimeout(6500); await check(p, "phone"); await day(p, "phone"); for (const [n, v] of [["focus", 420], ["prism", 420], ["fly", 300]]) { await p.evaluate(([c, d]) => scrollTo(0, document.querySelector(".hour." + c).offsetTop + d), [n, v]); await p.waitForTimeout(300); await shot(p, "phone2-" + n); }
{ const c = await p.context().newCDPSession(p); await c.send("Emulation.setCPUThrottlingRate", { rate: 4 });
  const r = await p.evaluate(() => new Promise((ok) => { let n = 0, t0 = 0, y = 0; const d = []; scrollTo(0, 0); const f = (t) => { if (t0) d.push(t - t0); t0 = t; y += 36; scrollTo(0, y); if (++n < 200) requestAnimationFrame(f); else { d.sort((a, b) => a - b); ok([d[100], d[180], d.at(-1)].map((v) => Math.round(v))); } }; requestAnimationFrame(f); }));
  log.push("phone frame ms at 4x slower cpu, median p90 max: " + r.join(" ")); }
p = await open({ w: 1100, h: 700 }); await p.waitForTimeout(6500); await day(p, "small", ["first", "focus", "cat"]);
p = await open({ w: 390, h: 844, theme: "dark" }); await p.waitForTimeout(6500); await shot(p, "phone-dark");
p = await open({ w: 768, h: 1024 }); await p.waitForTimeout(6500); await day(p, "tab", ["first", "focus", "fly"]);
{ const c = await browser.newContext({ viewport: { width: 1440, height: 900 }, javaScriptEnabled: false }), q = await c.newPage(); await q.goto(base + "index.html"); await q.waitForTimeout(800); await shot(q, "nojs", { fullPage: true }); }
p = await open({ still: true, theme: "dark" }); await p.waitForTimeout(500); await shot(p, "still-dark");
p = await open(); await p.waitForTimeout(6500); for (let i = 0; i < 5; i++) await p.keyboard.press("Tab"); await shot(p, "keyboard"); log.push("focus " + await p.evaluate(() => document.activeElement.outerHTML.slice(0, 80)));
for (const [i, d] of [0, 260, 520, 780, 1040, 1300].entries()) { await p.evaluate((v) => scrollTo(0, v), 3273 + d); await p.waitForTimeout(200); await shot(p, "walk-" + i); }
p = await open({ still: true }); await p.waitForTimeout(600); await shot(p, "still", { fullPage: true, scale: "css" }); await check(p, "still");
/* ---------------------------------------------------------------- to here */
writeFileSync(`${out}/log.txt`, (log.join("\n") || "clean") + "\n"); console.log(log.join("\n") || "clean");
await browser.close();
