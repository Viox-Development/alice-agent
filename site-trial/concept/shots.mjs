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
let p = await open(); await frames(p, "intro", 6, 90); await p.waitForTimeout(3000); await shot(p, "desk-rest"); await check(p, "desk");
const drag = async (page, name, to) => { const b = await page.locator("#lamp").boundingBox(); await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2); await page.mouse.down(); let i = 0; for (const [x, y] of to) { await page.mouse.move(x, y, { steps: 12 }); await page.waitForTimeout(150); if (name) await shot(page, `${name}-${i++}`); } await page.mouse.up(); };
await drag(p, "drag", [[620, 110]]); await p.waitForTimeout(5200); await frames(p, "back", 3, 700); await p.waitForTimeout(1500); await shot(p, "back-3");
p = await open(); await p.waitForTimeout(3500); await walk(p, "tour", TOUR);
await p.evaluate(() => { const r = document.querySelector("[data-count]").getBoundingClientRect(); scrollTo(0, scrollY + r.bottom - innerHeight * .5); document.querySelector("#again").click(); }); await p.waitForTimeout(700); await frames(p, "count", 4, 2900); 
await p.evaluate(() => { const r = document.querySelector("#paint").getBoundingClientRect(); scrollTo(0, scrollY + r.bottom - innerHeight * .62); }); await p.waitForTimeout(5000); await frames(p, "cat", 2, 2500);
p = await open({ theme: "dark" }); await p.waitForTimeout(4500); await walk(p, "dark", TOUR.filter((t) => t[0] !== "footer"));
await p.evaluate(() => { const r = document.querySelector("#paint").getBoundingClientRect(); scrollTo(0, scrollY + r.bottom - innerHeight * .62); }); await p.waitForTimeout(6500); await shot(p, "darkcat");
p = await open({ w: 390, h: 760 }); await p.waitForTimeout(4200); await shot(p, "phone"); await check(p, "phone"); await walk(p, "phonetour", [[".asks", .1], [".hands", 0], [".focus", -.2], [".six", .1], [".after", .4], [".charge", 0], [".pocket", -.2], [".four", .15], ["footer", .85]]);
p = await open({ w: 390, h: 664, theme: "dark" }); await p.waitForTimeout(4000); await shot(p, "phone-dark"); await walk(p, "phonedark", [[".asks", .1], [".hands", 0], [".six", .1]]);
p = await open({ still: true }); await p.waitForTimeout(900); await shot(p, "still", { fullPage: true });
/* ---------------------------------------------------------------- to here */
writeFileSync(`${out}/log.txt`, (log.join("\n") || "clean") + "\n"); console.log(log.join("\n") || "clean");
await browser.close();
