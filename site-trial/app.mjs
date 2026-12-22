import { chromium } from "playwright-core";
import { mkdirSync, writeFileSync } from "node:fs";
import { feed } from "./feed.mjs";
const [url, out, lang] = process.argv.slice(2), u = new URL(url), log = [];
mkdirSync(out, { recursive: true });
const browser = await chromium.launch({ channel: "chrome" });
const theme = (page, t) => page.evaluate((t) => { try { localStorage.setItem("alice-theme", t); } catch {} document.documentElement.dataset.theme = t; document.documentElement.dataset.mode = t; }, t);
const run = async (n, f) => { try { await f(); } catch (e) { log.push(`${n}: ${String(e.message).split("\n")[0]}`); } };
for (const t of ["light", "dark"]) {
  await run("prism " + t, async () => {
    const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2, reducedMotion: "reduce" })).newPage();
    await feed(page); await page.goto(url); await page.waitForTimeout(1200); await theme(page, t); await page.evaluate(() => document.fonts.ready);
    await page.click('#rail [data-sec="projects"]'); await page.waitForTimeout(1500); await page.mouse.move(2, 2); await page.waitForTimeout(500);
    await page.screenshot({ path: `${out}/prism-${lang}-${t}.png` });
    await page.click('#rail [data-sec="tasks"]'); await page.click('#tpList .lu-job-b >> nth=3'); await page.waitForTimeout(1500); await page.mouse.move(2, 2); await page.waitForTimeout(500);
    await page.screenshot({ path: `${out}/focus-${lang}-${t}.png` });
  });
  await run("phone " + t, async () => {
    const page = await (await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true,
      userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36" })).newPage();
    await feed(page); await page.goto(`${u.origin}/m?t=${u.searchParams.get("t")}`);
    await page.waitForFunction(() => typeof show === "function" && document.readyState === "complete", null, { timeout: 20000 });
    await page.waitForTimeout(1200); await theme(page, t);
    await page.evaluate(() => { showOffline(false); window.showOffline = () => {}; }); await page.evaluate(() => document.fonts.ready);
    for (const [n, tab] of [["focus", "bell"], ["prism", "proj"]]) {
      await page.click(`#dmTabs [data-tab="${tab}"]`); await page.waitForTimeout(900);
      await page.screenshot({ path: `${out}/phone-${n}-${lang}-${t}.png`, clip: { x: 0, y: 72, width: 390, height: 772 } });   // below the header, so without the portrait
    }
  });
  await run("live " + t, async () => {
    const page = await (await browser.newContext({ viewport: { width: 640, height: 460 }, deviceScaleFactor: 2, reducedMotion: "reduce", bypassCSP: true })).newPage();
    await page.route("**/api/live/state*", async (r) => { try { const res = await r.fetch(); await r.fulfill({ response: res, json: { ...(await res.json()), theme: t } }); } catch { await r.abort().catch(() => {}); } });
    await page.goto(`${u.origin}/live?t=${u.searchParams.get("t")}&win=1`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => window.LIVE && document.readyState === "complete", null, { timeout: 30000 });
    await page.waitForTimeout(800); await theme(page, t);
    await page.evaluate((q) => window.LIVE.handlers.permission({ id: "p1", name: "safety_gate", summary: q, seconds: 10, pill: true }), lang === "tr" ? "Hazırladığı maili Selin'e göndermek" : "send the mail she wrote to Selin");
    await page.waitForTimeout(500);
    log.push("ask " + JSON.stringify(await page.evaluate(() => ["#ask", "#card", "#top"].map((s) => { const b = document.querySelector(s).getBoundingClientRect(); return [s, b.x, b.y, b.width, b.height, document.querySelector(s).innerText]; }))));
    await page.locator("#card").screenshot({ path: `${out}/confirm-${lang}-${t}.png` });
  });
}
writeFileSync(`${out}/${lang}-log.txt`, log.join("\n") + "\n"); console.log(log.join("\n"));
await browser.close();
