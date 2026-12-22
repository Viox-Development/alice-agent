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
const walk = async (page, name, list) => { for (const [id, at] of list) { await page.evaluate(([id, at]) => { document.documentElement.style.scrollBehavior = "auto"; const r = document.querySelector(id).getBoundingClientRect(); scrollTo(0, scrollY + r.top - innerHeight * at); }, [id, at]); await page.waitForTimeout(900); await shot(page, `${name}-${id.replace(/\W/g, "")}`); } };
const TOUR = [[".asks", .1], [".hands", 0], [".focus", 0], [".prism", 0], [".after", .4], [".charge", 0], [".pocket", 0], [".get", 0], ["footer", .85]];
const drag = async (page, name, to) => { const b = await page.locator("#lamp").boundingBox(); await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2); await page.mouse.down(); let i = 0; for (const [x, y] of to) { await page.mouse.move(x, y, { steps: 12 }); await page.waitForTimeout(150); if (name) await shot(page, `${name}-${i++}`); } await page.mouse.up(); };
const stand = (page, sel, at) => page.evaluate(([sel, at]) => { document.documentElement.style.scrollBehavior = "auto"; const r = document.querySelector(sel).getBoundingClientRect(); scrollTo(0, scrollY + r.bottom - innerHeight * at); }, [sel, at]);
// how many frames a second while the light is moved, on this machine without a graphics card
const speed = async (page, name) => log.push(`FPS ${name} ` + await page.evaluate(() => new Promise((ok) => { let n = 0; const t0 = performance.now(), long = []; let last = t0; const go = (t) => { n++; long.push(t - last); last = t; document.querySelector("#lamp").dispatchEvent(new KeyboardEvent("keydown", { key: n % 40 < 20 ? "ArrowRight" : "ArrowLeft", bubbles: true })); t - t0 < 2000 ? requestAnimationFrame(go) : ok(Math.round(n / 2) + ", longest " + Math.round(Math.max(...long.slice(2))) + " ms"); }; requestAnimationFrame(go); })));
let p = await open(); await p.waitForTimeout(4200); await shot(p, "desk"); await check(p, "desk"); await speed(p, "open");
p = await open(); await p.waitForTimeout(3500); await stand(p, ".hands .stand", .62); await p.waitForTimeout(7000); await shot(p, "cat");
for (const at of [.72, .62]) { await stand(p, ".focus .stand", at); await p.waitForTimeout(700); await shot(p, "focus-" + at * 100); }
await stand(p, ".six", .6); await p.waitForTimeout(700); await shot(p, "six"); await stand(p, "[data-count]", .46); await p.waitForTimeout(6300); await shot(p, "count"); await p.waitForTimeout(6000); await shot(p, "count-end");
for (const at of [.6, .5]) { await stand(p, ".four", at); await p.waitForTimeout(700); await shot(p, "four-" + at * 10); }
p = await open({ theme: "dark" }); await p.waitForTimeout(4200); await shot(p, "dark"); await stand(p, ".hands .stand", .62); await p.waitForTimeout(7000); await shot(p, "dark-cat"); await stand(p, "[data-count]", .46); await p.waitForTimeout(5300); await shot(p, "dark-count");
p = await open({ w: 1920, h: 1080 }); await p.waitForTimeout(3800); await shot(p, "wide"); await stand(p, ".six", .6); await p.waitForTimeout(700); await shot(p, "wide-six"); await stand(p, ".four", .55); await p.waitForTimeout(700); await shot(p, "wide-four"); await check(p, "wide");
p = await open({ w: 1366, h: 640 }); await p.waitForTimeout(3800); await shot(p, "low"); await stand(p, ".focus .stand", .7); await p.waitForTimeout(700); await shot(p, "low-focus"); await stand(p, ".four", .55); await p.waitForTimeout(700); await shot(p, "low-four");
p = await open({ w: 1024, h: 768 }); await p.waitForTimeout(3800); await shot(p, "mid"); await stand(p, ".six", .6); await p.waitForTimeout(700); await shot(p, "mid-six");
p = await open({ w: 390, h: 760 }); await p.waitForTimeout(4200); await shot(p, "phone"); await check(p, "phone"); for (const [n, sel, at] of [["focus", ".focus .stand", .65], ["six", ".six", .48], ["charge", ".charge .stand", .42], ["four", ".four", .45]]) { await stand(p, sel, at); await p.waitForTimeout(n === "charge" ? 6300 : 900); await shot(p, "phone-" + n); } await p.waitForTimeout(500);
await stand(p, ".charge .stand", .42); await p.locator("#again").tap(); await p.waitForTimeout(11800); await shot(p, "phone-charge-end");
p = await open({ w: 390, h: 760, theme: "dark" }); await p.waitForTimeout(3500); await shot(p, "phone-dark"); await p.locator("#lamp").tap(); await p.waitForTimeout(2600); await shot(p, "phone-tapped");
/* ---------------------------------------------------------------- to here */
writeFileSync(`${out}/log.txt`, (log.join("\n") || "clean") + "\n"); console.log(log.join("\n") || "clean");
await browser.close();
