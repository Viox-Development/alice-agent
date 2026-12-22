import { chromium } from "playwright-core";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { feed } from "./feed.mjs";
const [url, out, tag] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const browser = await chromium.launch({ channel: "chrome" });
const log = [];
for (const [size, vw, vh] of [["wide", 1280, 800], ["big", 1440, 900]]) {
  const page = await (await browser.newContext({ viewport: { width: vw, height: vh }, deviceScaleFactor: 2, reducedMotion: "reduce" })).newPage();
  page.on("pageerror", (e) => log.push(e.message));
  await feed(page);
  for (const t of ["light", "dark"]) {
    await page.goto(url); await page.waitForTimeout(1200);
    await page.evaluate((t) => { try { localStorage.setItem("alice-theme", t); } catch {} document.documentElement.dataset.theme = t; document.documentElement.dataset.mode = t; }, t);
    await page.evaluate(() => document.fonts.ready);
    const sec = (s) => page.click(`#rail [data-sec="${s}"]`, { timeout: 5000 });
    const shot = async (n) => { await page.mouse.move(2, 2); await page.waitForTimeout(700); await page.screenshot({ path: join(out, `${tag}-${size}-${n}-${t}.png`) }); };
    for (const [n, go] of [["prismfirst", async () => { await sec("projects"); await page.waitForTimeout(800); }], ["focus", async () => { await sec("tasks"); await page.click('#tpList .lu-job-b >> nth=3'); }], ["prismafter", async () => { await sec("projects"); await page.waitForTimeout(800); log.push(size + " " + t + " " + await page.evaluate(() => document.getElementById("app").className)); }]]) {
      try { await go(); await shot(n); } catch (e) { log.push(`${size} ${n} ${t}: ${e.message.split("\n")[0]}`); }
    }
  }
}
writeFileSync(join(out, `${tag}-log.txt`), log.join("\n") + "\n");
await browser.close();
