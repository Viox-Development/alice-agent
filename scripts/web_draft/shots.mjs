// Pictures of the web version's draft screens, for the owner to look at before any code is written.
//   node scripts/web_draft/shots.mjs OUTDIR
// Serves scripts/web_draft/*.html with the app's own stylesheets, fonts and icons, opens each page in Chrome at its
// size in light and dark, and ends with exit code 1 when a page scrolls sideways, a text is cut or covered, a font or
// a file is missing, or a script fails. Needs playwright-core and an installed Chrome (CI: ubuntu-latest).
import { createServer } from "node:http";
import { mkdirSync, readFileSync } from "node:fs";
import { basename, dirname, extname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const here = process.env.DRAFT_DIR || dirname(fileURLToPath(import.meta.url));
const assets = join(here, "../../alice/app/static");
const out = process.argv[2] || "web-draft";
mkdirSync(out, { recursive: true });

const PC = [1440, 900], TEL = [390, 844];
const SHOTS = [
  ["1-giris", "giris", "giris"], ["1b-parmak-izi", "koru", "koru"], ["2-ilk-acilis", "pc-ilk", "tel-ilk"], ["3-anahtar-ekleme", "pc-anahtar", "tel-anahtar"],
  ["4-sohbet", "pc-sohbet", "tel-sohbet"], ["4b-sohbet-listesi", null, "tel-liste"],
  ["5-bilgisayar-gerekince", "pc-bilgisayar", "tel-bilgisayar"], ["6a-ayarlar-yapay-zeka", "pc-ayar-yapay-zeka", "tel-ayar-yapay-zeka"],
  ["6b-ayarlar-hesap", "pc-ayar-hesap", "tel-ayar-hesap"], ["7-sunucu-dolu", "dolu", "dolu"],
];
const TYPES = { ".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".woff2": "font/woff2", ".png": "image/png", ".webp": "image/webp" };

const server = createServer((req, res) => {
  const [, dir, name] = /^\/(static|account|draft)\/([\w.-]+)$/.exec(new URL(req.url, "http://x").pathname) || [];
  try {
    if (!name) throw new Error("no such path");
    let body = readFileSync(join(dir === "draft" ? here : assets, basename(name)));
    if (extname(name) === ".html") body = body.toString().replace(/<!--#include ([\w.-]+)-->/g, (_, f) => readFileSync(join(here, "parts", f), "utf8"));
    res.writeHead(200, { "Content-Type": TYPES[extname(name)] || "application/octet-stream" }).end(body);
  } catch { res.writeHead(req.url === "/favicon.ico" ? 204 : 404).end(); }
});
await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
const base = `http://127.0.0.1:${server.address().port}`;

// What is wrong with the open page, and how much of it lies under the fold.
function look() {
  const bad = [], root = document.documentElement, W = innerWidth, H = innerHeight;
  if (Math.max(root.scrollWidth, document.body.scrollWidth) > W) bad.push(`scrolls sideways: ${root.scrollWidth} > ${W}`);
  const over = document.querySelector("#setLayer"), drawer = document.querySelector(".dm-stage.is-open");
  let under = 0;
  for (const n of document.querySelectorAll("body *")) {
    const cs = getComputedStyle(n);
    if (/(auto|scroll)/.test(cs.overflowX) && n.scrollWidth > n.clientWidth + 1) bad.push(`scrolls sideways inside: ${n.tagName}.${n.className} ${n.scrollWidth} > ${n.clientWidth}`);
    if (/(auto|scroll)/.test(cs.overflowY) && n.tagName !== "TEXTAREA") under = Math.max(under, n.scrollHeight - n.clientHeight);
    if (n.matches("input, textarea") && n.scrollWidth > n.clientWidth + 1) bad.push(`field cut: ${n.placeholder}`);
  }
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let t; (t = walk.nextNode());) {
    const text = t.data.trim(), el = t.parentElement;
    if (!text || el.closest("script, style, .ap-sr")) continue;
    if (getComputedStyle(el).visibility === "hidden") continue;
    if (over && !over.contains(el)) continue;           // the chat behind Settings
    if (drawer && el.closest(".dm-card")) continue;     // the page pushed aside by the drawer
    const range = document.createRange();
    range.selectNodeContents(t);
    for (const r of range.getClientRects()) {
      if (r.width < 1) continue;
      if (r.left < -1 || r.right > W + 1) bad.push(`outside the window: ${text}`);
      let shown = r.top >= 0 && r.bottom <= H;
      for (let p = el; p && p !== document.body; p = p.parentElement) {
        const cs = getComputedStyle(p);
        if (cs.overflowX === "visible" && cs.overflowY === "visible") continue;
        const b = p.getBoundingClientRect();
        if (r.left < b.left - 1 || r.right > b.right + 1) bad.push(`cut: ${text}`);
        if (r.top < b.top || r.bottom > b.bottom) { shown = false; if (cs.overflowY === "hidden" && r.height < b.height) bad.push(`cut in height: ${text}`); }
      }
      if (!shown) continue;
      const top = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
      if (top && !top.contains(el) && !el.contains(top)) bad.push(`covered by ${top.tagName}.${top.className}: ${text}`);
    }
  }
  for (const f of document.fonts) if (f.status === "error") bad.push(`font missing: ${f.family}`);
  if (![...document.fonts].some((f) => /Geist/.test(f.family) && f.status === "loaded")) bad.push("Geist isn't used");
  return { bad: [...new Set(bad)], under };
}

const browser = await chromium.launch({ channel: process.env.SHOTS_CHANNEL || "chrome" });
let failed = 0;
for (const mode of ["light", "dark"]) {
  for (const [size, [width, height]] of [["bilgisayar", PC], ["telefon", TEL]]) {
    const tel = size === "telefon";
    const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 2, colorScheme: mode, reducedMotion: "reduce", isMobile: tel, hasTouch: tel, locale: "tr-TR" });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
    page.on("response", (r) => { if (r.status() >= 400) errors.push(`${r.status()} ${r.url()}`); });
    for (const [name, pc, phone] of SHOTS) {
      const file = tel ? phone : pc;
      if (!file) continue;
      errors.length = 0;
      await page.goto(`${base}/draft/${file}.html`, { waitUntil: "load" });
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(450);
      const { bad, under } = await page.evaluate(look);
      const path = `${name}-${size}-${mode === "light" ? "acik" : "koyu"}.png`;
      await page.screenshot({ path: join(out, path) });
      const all = [...errors, ...bad];
      failed += all.length;
      console.log(`${all.length ? "BAD " : "ok  "} ${path}${under > 0 ? `  (${under}px under the fold)` : ""}`);
      for (const b of all) console.log("     " + b);
    }
    await ctx.close();
  }
}
await browser.close();
server.close();
if (failed) { console.log(`${failed} problems`); process.exitCode = 1; }
