// Pictures of this concept. The helpers are given; the list at the bottom is yours. Each line ends up as one jpg in the job's log.
import { chromium } from "playwright-core";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
const [base, out] = process.argv.slice(2), log = [];
mkdirSync(out, { recursive: true });
const browser = await chromium.launch({ channel: "chrome" }), axe = readFileSync("node_modules/axe-core/axe.min.js", "utf8");
export async function open({ w = 1440, h = 900, theme = "light", still = false, lang = "tr-TR", ua } = {}) {
  const phone = w < 700;
  const page = await (await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: phone ? 1.5 : 1, isMobile: phone, hasTouch: phone, colorScheme: theme, reducedMotion: still ? "reduce" : "no-preference", locale: lang, bypassCSP: true, userAgent: ua })).newPage();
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
const WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36";
const at = (p, s, dy = 0) => p.evaluate(([s, dy]) => { document.documentElement.style.scrollBehavior = "auto"; scrollTo(0, document.querySelector(s).getBoundingClientRect().top + scrollY + dy); }, [s, dy]);
// scroll down as a person does, so that she has done everything on the way, then the whole sheet as one picture
const walk = async (p, step = 420, ms = 700) => { const H = await p.evaluate(() => document.documentElement.scrollHeight); for (let y = 0; y < H; y += step) { await p.mouse.wheel(0, step); await p.waitForTimeout(ms); } };
const parts = async (p, name, list) => { for (const [n, s, dy] of list) { await at(p, s, dy); await p.waitForTimeout(500); await shot(p, `${name}-${n}`); } };
const LIST = [["hero", "main", 0], ["film", ".film", -120], ["click", ".click", -80], ["hey", ".hey", -60], ["pair", ".pair", -60], ["gpu", ".gpu", -60], ["fly", ".fly", -20], ["odak", ".odak", 60], ["prizma", ".prizma", 0], ["tel", ".telefon", 0], ["kontrol", ".kontrol", 0], ["indir", ".indir", -120], ["end", "footer", -600]];
let p = await open({ ua: WIN }); await frames(p, "desk", 7, 480); await check(p, "desk");
await walk(p, 500, 600); await parts(p, "d", LIST.filter((x) => ["film", "pair", "fly", "odak", "indir", "end"].includes(x[0])));
const job = async (p, k) => { if (!(await p.isVisible(`[data-job=${k}]`))) await p.click(".open"); await p.click(`[data-job=${k}]`); };
p = await open(); await p.waitForTimeout(4200); await job(p, "cat"); await frames(p, "jcat", 3, 1000);
await p.click("[data-wipe]"); await p.waitForTimeout(150); await shot(p, "jwipe"); await p.waitForTimeout(900);
await job(p, "dark"); await frames(p, "jdark", 3, 520); await p.waitForTimeout(700); await job(p, "bike"); await frames(p, "jbike", 5, 1000);
await at(p, ".hey", -60); await p.waitForTimeout(2500); await job(p, "house"); await p.waitForTimeout(1200); await p.keyboard.press("Escape"); await p.waitForTimeout(120); await p.keyboard.press("Escape"); await p.waitForTimeout(500); await shot(p, "jstop");
await job(p, "house"); await p.waitForTimeout(3600); await shot(p, "jhouse"); await at(p, ".odak", 60); await job(p, "where"); await p.waitForTimeout(2000); await shot(p, "jwhere");
p = await open({ w: 390, h: 844, still: true }); await p.waitForTimeout(500); await check(p, "phone"); await parts(p, "m", LIST);
p = await open({ w: 390, h: 844 }); await p.waitForTimeout(4200); await p.click(".open"); await p.waitForTimeout(300); await shot(p, "pdock"); await p.click("[data-job=cat]"); await p.waitForTimeout(3000); await shot(p, "pcat");
p = await open({ still: true, theme: "dark" }); await p.waitForTimeout(500); await parts(p, "n", LIST.filter((x) => ["click", "gpu", "kontrol", "indir"].includes(x[0])));
/* ---------------------------------------------------------------- to here */
writeFileSync(`${out}/log.txt`, (log.join("\n") || "clean") + "\n"); console.log(log.join("\n") || "clean");
await browser.close();
