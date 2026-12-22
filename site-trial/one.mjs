// The one-page preview: every inner link leads to a view, language, theme and the way on work, nothing breaks after many changes of page.
import { chromium } from "playwright-core";
const [base, out] = process.argv.slice(2), browser = await chromium.launch({ channel: "chrome" });
for (const [size, o, theme] of [["desk", { viewport: { width: 1400, height: 760 } }, "dark"], ["phone", { viewport: { width: 390, height: 800 }, isMobile: true, hasTouch: true, deviceScaleFactor: 1.5 }, "light"]]) {
  const page = await (await browser.newContext({ ...o, colorScheme: "light", permissions: ["clipboard-read", "clipboard-write"] })).newPage();
  page.on("pageerror", (e) => console.log("ONE ERROR", e.message)); page.on("response", (r) => { if (r.status() >= 400) console.log("ONE", r.status(), r.url()); });
  await page.goto(base); await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme); await page.waitForTimeout(4500);
  console.log("ONE", size, "dead links:", await page.evaluate(() => JSON.stringify([...document.querySelectorAll('a[href^="#"]:not([data-files])')].filter((a) => !document.getElementById(a.hash.slice(1))).map((a) => a.outerHTML).slice(0, 5))), "same id twice:", await page.evaluate(() => { const i = [...document.querySelectorAll("[id]")].map((x) => x.id); return JSON.stringify(i.filter((x, n) => i.indexOf(x) !== n)); }));
  const see = () => page.evaluate(() => JSON.stringify([[...document.querySelectorAll(".view")].filter((v) => !v.hidden).map((v) => v.id), scrollY, document.querySelectorAll("svg.tail, .made, .al-layer").length, document.documentElement.dataset.go || ""]));
  await page.screenshot({ path: `${out}/one-${size}-home.jpg`, type: "jpeg", quality: 62 });
  for (let i = 0; i < 5; i++) { await page.evaluate(() => { document.documentElement.style.scrollBehavior = "auto"; scrollTo(0, 1e6); }); await page.waitForTimeout(700); await page.click(".view:not([hidden]) [data-next]"); if (i === 0) { await page.waitForTimeout(260); await page.screenshot({ path: `${out}/one-${size}-slide.jpg`, type: "jpeg", quality: 62 }); } await page.waitForTimeout(1500); console.log("ONE next", await see()); }
  if (size === "phone") { console.log("ONE copy", await page.evaluate(() => { const b = document.querySelector(".view:not([hidden]) details[open] .copy"); b?.click(); return !!b; })); await page.click(".view:not([hidden]) .menu"); }
  await page.click(".view:not([hidden]) .lang"); await page.waitForTimeout(900); console.log("ONE language", await see());
  await page.screenshot({ path: `${out}/one-${size}-en.jpg`, type: "jpeg", quality: 62 });
}
await browser.close();
