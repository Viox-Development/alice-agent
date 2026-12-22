// Every page of the site in both themes at computer and phone size, plus what sticks out sideways and what axe finds.
import { chromium } from "playwright-core";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
const [base, out] = process.argv.slice(2), log = [];
mkdirSync(out, { recursive: true });
const axe = readFileSync("node_modules/axe-core/axe.min.js", "utf8");
const PAGES = [["home", ""], ["lumiere", "lumiere/"], ["download", "download/"], ["versions", "lumiere/releases/"], ["version", "lumiere/releases/0.8.0/"], ["models", "models/"], ["model", "models/example/"], ["privacy", "privacy/"], ["404", "404.html"]];
const browser = await chromium.launch({ channel: "chrome" });
for (const [size, o] of [["desk", { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 }], ["phone", { viewport: { width: 390, height: 844 }, deviceScaleFactor: 1.5, isMobile: true, hasTouch: true }]])
  for (const t of ["light", "dark"]) for (const lang of ["en", "tr"]) {
    const ctx = await browser.newContext({ ...o, colorScheme: t, reducedMotion: "reduce", locale: lang === "tr" ? "tr-TR" : "en-US", bypassCSP: true });
    const page = await ctx.newPage(); page.on("pageerror", (e) => log.push("ERROR " + e.message)); page.on("requestfailed", (r) => log.push("FAILED " + r.url())); page.on("response", (r) => { if (r.status() >= 400) log.push(`${r.status()} ${r.url()}`); });
    for (const [n, p] of PAGES) {
      if (n === "404" && lang === "tr") continue;
      await page.goto(base + (lang === "tr" ? "tr/" : "") + p); await page.evaluate(() => document.fonts.ready);
      await page.evaluate(async () => { document.querySelectorAll("img[loading]").forEach((i) => i.loading = "eager"); await Promise.all([...document.images].filter((i) => i.offsetParent).map((i) => i.decode().catch(() => {}))); });
      await page.waitForTimeout(250);
      const wide = await page.evaluate(() => { const w = document.documentElement.clientWidth; return document.documentElement.scrollWidth > w ? [...document.querySelectorAll("body *")].filter((x) => x.getBoundingClientRect().right > w + 1 && !x.closest(".scroll, pre, .skip")).slice(0, 4).map((x) => x.tagName + "." + x.className) : null; });
      if (wide) log.push(`WIDE ${size} ${lang} ${n}: ${wide}`);
      await page.evaluate(axe);
      for (const v of (await page.evaluate(() => axe.run())).violations) log.push(`AXE ${size} ${t} ${lang} ${n}: ${v.id} x${v.nodes.length} ${v.nodes[0].html.slice(0, 120)} ${(v.nodes[0].any[0] || {}).message || ""}`);
      if (lang === "en" && n !== "404" && (size === "desk") === (t === "dark")) continue;    // English: light on the computer, dark on the phone
      await page.screenshot({ path: `${out}/${size}-${n}-${lang}-${t}.jpg`, type: "jpeg", quality: 62, fullPage: true });
    }
    await ctx.close();
  }
for (const w of [320, 768, 1024]) {   // widths in between: only what sticks out
  const page = await (await browser.newContext({ viewport: { width: w, height: 900 }, locale: "tr-TR" })).newPage();
  for (const [n, p] of PAGES.slice(0, 8)) { await page.goto(base + "tr/" + p); await page.waitForTimeout(150);
    const x = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth); if (x > 0) log.push(`WIDE ${w} tr ${n}: ${x}px`); }
}
writeFileSync(`${out}/pages-log.txt`, [...new Set(log)].join("\n") + "\n"); console.log([...new Set(log)].join("\n"));
await browser.close();
