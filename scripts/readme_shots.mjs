// The README's pictures of the desktop app (#230), in the interface language the server was started with.
// Start the app with the demo project first, then pass its URL and where the pictures go:
//   SHOTS_DEMO=1 SHOTS_LANG=en python scripts/ui_shots_server.py      (prints the URL)
//   node scripts/readme_shots.mjs "http://127.0.0.1:PORT/?t=TOKEN" docs/screenshots/en
// The page uses its own bundled fonts (Geist, Source Serif 4), so the pictures look the same on any machine.
// Needs playwright-core and an installed Chrome or Edge (SHOTS_CHANNEL=msedge). Any page error ends with exit code 1.
import { chromium } from "playwright-core";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const [url, out = "docs/screenshots/en"] = process.argv.slice(2);
if (!url) { console.error("usage: node scripts/readme_shots.mjs URL [outdir]"); process.exit(2); }
mkdirSync(out, { recursive: true });
const u = new URL(url);
const token = u.searchParams.get("t");
const base = u.origin;
const ASK = { en: "test_dates.py is failing, can you fix it?", tr: "test_dates.py kırılıyor, düzeltir misin?" };
const errors = [];

const browser = await chromium.launch({ channel: process.env.SHOTS_CHANNEL || "chrome" });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1.5, reducedMotion: "reduce", bypassCSP: true });
const page = await ctx.newPage();
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => { if (m.type() === "error") errors.push(`console: ${m.text()}`); });

async function api(path, body) {
  const r = await fetch(base + path, {
    method: body ? "POST" : "GET",
    headers: { "X-Alice-Token": token, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  return r.json();
}
async function theme(t) {
  await page.evaluate((x) => {
    try { localStorage.setItem("alice-theme", x); } catch (e) { /* ignore */ }
    document.documentElement.dataset.theme = x;
    document.documentElement.dataset.mode = x;
  }, t);
  await page.waitForTimeout(300);
}
async function shot(name) {
  await page.waitForTimeout(500);
  await page.screenshot({ path: join(out, `${name}.png`) });
  console.log("wrote", join(out, `${name}.png`));
}

try {
  await page.goto(`${base}/?desktop&t=${token}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof showSettings === "function" && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForTimeout(1500);

  // 1. the start screen, before anything is asked
  await theme("dark");
  await shot("start");

  // 2. the demo task, end to end: ALICE runs the test, reads the code, fixes it, runs the test again. The question is
  // in the page's own language (the server's ALICE_LANG), so it matches ALICE's answers.
  const lang = await page.evaluate(() => document.documentElement.lang || "en");
  const ask = process.env.SHOTS_ASK || ASK[lang.slice(0, 2)] || ASK.en;
  const sent = await api("/api/send", { text: ask });
  if (!sent || sent.ok === false) throw new Error(`send failed: ${JSON.stringify(sent)}`);
  // done when the chat holds the question, two test runs and a last answer, and ALICE is no longer busy
  const until = Date.now() + 120000;
  for (;;) {
    await new Promise((r) => setTimeout(r, 1000));
    const h = await api("/api/history");
    const items = Array.isArray(h) ? h : [];
    const tools = items.filter((x) => x.type === "tool").length;
    const st = await api("/api/state");
    if (tools >= 4 && items.length && items[items.length - 1].type === "assistant" && st && st.busy === false) break;
    if (Date.now() > until) throw new Error("the demo task did not finish in 2 minutes");
  }
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => document.querySelectorAll("#messages > *").length > 2, null, { timeout: 30000 });
  await page.waitForTimeout(1500);
  // the steps open, so the commands, the file and the test run show
  await page.evaluate(() => document.querySelectorAll("#messages .steps:not(.open) > :first-child")
    .forEach((n) => { try { n.click(); } catch (e) { /* ignore */ } }));
  await page.waitForTimeout(600);
  await page.evaluate(() => { const s = document.getElementById("scroller"); if (s) s.scrollTop = 0; });
  await theme("dark");
  await shot("chat-dark");
  await theme("light");
  await shot("chat-light");
  await page.evaluate(() => { const s = document.getElementById("scroller"); if (s) s.scrollTop = s.scrollHeight; });
  await shot("chat-light-end");

  // 3. the command palette (Ctrl+K)
  await page.evaluate(() => openPalette(""));
  await shot("palette");
  await page.keyboard.press("Escape");

  // 4. Settings
  await page.evaluate(() => showSettings("general"));
  await shot("settings");
} catch (e) {
  errors.push(e.message);
} finally {
  await browser.close();
  console.log(errors.length ? errors.join("\n") : "no page errors");
  if (errors.length) process.exitCode = 1;
}
