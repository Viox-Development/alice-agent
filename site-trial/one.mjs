// The one-page preview: every inner link leads to a view, the language and theme switches work, nothing sticks out.
import { chromium } from "playwright-core";
const [base, out] = process.argv.slice(2), browser = await chromium.launch({ channel: "chrome" });
for (const [size, o, theme] of [["desk", { viewport: { width: 1280, height: 800 } }, "dark"], ["phone", { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 1.5 }, "light"]]) {
  const page = await (await browser.newContext({ ...o, colorScheme: "light", reducedMotion: "no-preference", permissions: ["clipboard-read", "clipboard-write"] })).newPage();
  page.on("pageerror", (e) => console.log("ERROR", e.message)); page.on("response", (r) => { if (r.status() >= 400) console.log(r.status(), r.url()); });
  await page.goto(base); await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme); await page.waitForTimeout(300);
  console.log(size, "dead links:", await page.evaluate(() => [...document.querySelectorAll('a[href^="#"]')].filter((a) => !document.getElementById(a.hash.slice(1))).map((a) => a.outerHTML).slice(0, 5)), "same id twice:", await page.evaluate(() => { const i = [...document.querySelectorAll("[id]")].map((x) => x.id); return i.filter((x, n) => i.indexOf(x) !== n); }));
  const see = () => page.evaluate(() => [[...document.querySelectorAll(".view")].filter((v) => !v.hidden).map((v) => v.id), scrollY]);
  console.log("start", await see()); await page.click('.view:not([hidden]) .btn'); await page.waitForTimeout(200); console.log("download", await see());
  await page.click(".view:not([hidden]) .copy"); console.log("copied", await page.evaluate(() => navigator.clipboard.readText()), await page.textContent(".view:not([hidden]) .copy"));
  await page.screenshot({ path: `${out}/one-${size}-download.jpg`, type: "jpeg", quality: 70 });
  await page.click(".view:not([hidden]) .lang"); await page.waitForTimeout(200); console.log("language", await see());
  await page.click('.view:not([hidden]) nav a:nth-child(2)'); await page.waitForTimeout(2500); console.log("lumiere", await see(), "film plays", await page.evaluate(() => { const v = document.querySelector(".view:not([hidden]) video"); return [!v.paused, v.currentTime]; }));
  await page.screenshot({ path: `${out}/one-${size}-lumiere.jpg`, type: "jpeg", quality: 70 });
}
await browser.close();
