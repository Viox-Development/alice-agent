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
let p = await open({ ua: WIN }); await p.waitForTimeout(3300); await shot(p, "desk"); await check(p, "desk");
await at(p, ".film", -120); await p.waitForTimeout(2500); await shot(p, "film");
await at(p, ".click", -80); await frames(p, "click", 5, 420);
await at(p, ".gpu", -60); await frames(p, "gpu", 4, 420); await at(p, ".fly", 180); await frames(p, "fly", 5, 450);
await at(p, ".kontrol", 0); await p.waitForTimeout(1600); await frames(p, "kontrol", 3, 600); await at(p, ".indir", -80); await frames(p, "indir", 5, 480);
const pick = async (sel) => { if (!(await p.isVisible("[data-job=pick]"))) await p.click(".open"); await p.click("[data-job=pick]"); await p.click(sel); await p.waitForTimeout(1500); };
await at(p, ".telefon", 0); await p.waitForTimeout(2500); await pick(".telefon h2"); await pick(".ph.b"); await shot(p, "pick");
p = await open({ theme: "dark" }); await p.waitForTimeout(3600); await p.click("[data-job=bike]"); await p.waitForTimeout(2900); await shot(p, "darkbike");
p = await open({ still: true, theme: "dark" }); await p.waitForTimeout(500); await parts(p, "n", LIST.filter((x) => ["film", "fly", "prizma", "tel", "indir"].includes(x[0])));
p = await open({ w: 768, h: 1024, still: true }); await p.waitForTimeout(500); await check(p, "tablet"); await parts(p, "t", LIST);
p = await open({ w: 1920, h: 1080, still: true }); await p.waitForTimeout(500); await check(p, "wide"); await parts(p, "x", LIST.filter((x) => ["hero", "film", "fly", "kontrol", "indir"].includes(x[0])));
p = await open({ w: 390, h: 844 }); await frames(p, "ph", 5, 700); await parts(p, "m", LIST.filter((x) => ["fly", "tel", "kontrol", "indir"].includes(x[0])));
/* ---------------------------------------------------------------- to here */
writeFileSync(`${out}/log.txt`, (log.join("\n") || "clean") + "\n"); console.log(log.join("\n") || "clean");
await browser.close();
