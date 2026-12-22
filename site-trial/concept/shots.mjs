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
p = await open(); await p.waitForTimeout(3500);
await stand(p, ".focus .stand", .62); await p.waitForTimeout(800); await shot(p, "focus"); await speed(p, "focus");
await stand(p, ".six", .6); await p.waitForTimeout(800); await shot(p, "six"); await stand(p, "[data-count]", .46); await p.waitForTimeout(300); await frames(p, "count", 5, 2000); await p.waitForTimeout(2600); await shot(p, "count-end");
await stand(p, ".pocket .stand", .75); await p.waitForTimeout(1200); await shot(p, "pocket"); await stand(p, ".four", .55); await p.waitForTimeout(800); await shot(p, "four"); await stand(p, ".show", .7); await p.waitForTimeout(800); await shot(p, "show");
p = await open({ theme: "dark" }); await p.waitForTimeout(3500); await stand(p, "[data-count]", .46); await p.waitForTimeout(3500); await shot(p, "dark-count"); await stand(p, ".four", .55); await p.waitForTimeout(900); await shot(p, "dark-four"); await stand(p, ".pocket .stand", .7); await p.waitForTimeout(900); await shot(p, "dark-pocket");
p = await open({ w: 390, h: 760 }); await p.waitForTimeout(4200); await shot(p, "phone"); await check(p, "phone"); await speed(p, "phone");
p = await open({ w: 390, h: 760 }); await p.waitForTimeout(3000); for (const [n, sel, at] of [["hands", ".hands .stand", .6], ["focus", ".focus .stand", .7], ["six", ".six", .48], ["after", ".after", .9], ["charge", ".charge .stand", .42], ["pocket", ".pocket .stand", .66], ["four", ".four", .45], ["foot", "footer", 1]]) { await stand(p, sel, at); await p.waitForTimeout(n === "hands" ? 6000 : n === "charge" ? 3300 : 900); await shot(p, "phone-" + n); }
p = await open({ w: 390, h: 760, theme: "dark" }); await p.waitForTimeout(3000); for (const [n, sel, at] of [["six", ".six", .48], ["four", ".four", .45]]) { await stand(p, sel, at); await p.waitForTimeout(900); await shot(p, "phonedark-" + n); }
p = await open({ w: 768, h: 1024 }); await p.waitForTimeout(3500); await shot(p, "tab"); await stand(p, ".six", .5); await p.waitForTimeout(800); await shot(p, "tab-six"); await check(p, "tab");
// by keyboard: the light first, right, right, Enter for the night; Esc twice stops her
p = await open(); await p.waitForTimeout(700); await p.keyboard.press("Tab"); await p.keyboard.press("Tab"); for (let i = 0; i < 9; i++) await p.keyboard.press("ArrowRight"); await p.waitForTimeout(300); await shot(p, "keys"); await p.keyboard.press("Enter"); await p.waitForTimeout(2300); await p.keyboard.press("Escape"); await p.keyboard.press("Escape"); await p.waitForTimeout(150); await shot(p, "keys-night"); log.push("NAME " + await p.locator("#lamp").innerText() + " | " + await p.evaluate(() => document.activeElement.id));
const bare = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, javaScriptEnabled: false })).newPage(); await bare.goto(base + "index.html"); await bare.waitForTimeout(500); await shot(bare, "nojs", { fullPage: true });
p = await open({ still: true }); await p.waitForTimeout(900); await shot(p, "still"); await stand(p, ".hands .stand", .6); await p.waitForTimeout(500); await shot(p, "still-hands");
/* ---------------------------------------------------------------- to here */
writeFileSync(`${out}/log.txt`, (log.join("\n") || "clean") + "\n"); console.log(log.join("\n") || "clean");
await browser.close();
