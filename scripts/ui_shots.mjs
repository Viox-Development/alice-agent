// Screenshots of the Settings window (desktop) and the More screen (phone), in light and dark, for checking a design
// change by eye. Run scripts/ui_shots_server.py first and pass its URL:
//   node scripts/ui_shots.mjs "http://127.0.0.1:PORT/?t=TOKEN" out/ [BUNDLE_URL]
// BUNDLE_URL (the server's second line with SHOTS_BUNDLE set): the phone pictures come from the UI bundled in the
// Android app (scripts/bundle_phone_ui.py, #1214), not from the page the computer serves.
// Needs playwright-core and an installed Chrome (CI: ubuntu-latest has one). Not part of the test suite.
// Any error ends the run with exit code 1, so a job that took no pictures is red, not green with nothing to see (#1173).
import { chromium } from "playwright-core";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const [url, out = "ui-shots", bundle = ""] = process.argv.slice(2);
if (!url) { console.error("usage: node scripts/ui_shots.mjs URL [outdir]"); process.exit(2); }
mkdirSync(out, { recursive: true });
const u = new URL(url);
const token = u.searchParams.get("t");
const base = u.origin;
const TABS = (process.env.SHOTS_TABS || "general,models,voice,permissions,kairos,tools,keys,auto,notify,connect,apikeys,account,health,system,usage,activity").split(",");
const THEMES = ["light", "dark"];
const errors = [];

const browser = await chromium.launch({ channel: process.env.SHOTS_CHANNEL || "chrome" });

async function setTheme(page, theme) {
  await page.evaluate((t) => {
    try { localStorage.setItem("alice-theme", t); } catch (e) { /* ignore */ }
    document.documentElement.dataset.theme = t;
    document.documentElement.dataset.mode = t;
  }, theme);
  await page.waitForTimeout(150);
}

// A scrolling box is shot once per screenful, so a long page is seen whole.
async function shotScroll(page, sel, name) {
  const files = [];
  const h = await page.evaluate((s) => { const n = document.querySelector(s); return n ? [n.scrollHeight, n.clientHeight] : [0, 0]; }, sel);
  const [total, view] = h;
  const steps = view ? Math.min(6, Math.max(1, Math.ceil(total / Math.max(1, view - 80)))) : 1;
  for (let i = 0; i < steps; i++) {
    await page.evaluate(([s, y]) => { const n = document.querySelector(s); if (n) n.scrollTop = y; }, [sel, i * Math.max(1, view - 80)]);
    await page.waitForTimeout(120);
    const f = join(out, `${name}${steps > 1 ? "-" + (i + 1) : ""}.jpg`);
    await page.screenshot({ path: f, type: "jpeg", quality: 72 });
    files.push(f);
  }
  return files;
}


// A user message ALICE reacted to (#1194): the pill must sit on the bubble's corner. Short, multi-line and double reaction.
async function shotReacted(page, name, phone) {
  await page.keyboard.press("Escape");
  await page.evaluate(() => { document.querySelectorAll(".turn-user, .u").forEach((n) => n.remove()); });
  await page.evaluate(([ph]) => {
    const add = (t, em) => {
      const made = addUser(t);
      showReactions(ph ? userRowFor(t) : made, em);
    };
    add("saol canim", ["\u2764\ufe0f"]);
    add("a longer message\nover several lines\nto see the corner of a tall bubble", ["\ud83d\udc4d", "\ud83d\udc40"]);
    add("no reaction here", []);
  }, [phone]);
  await page.waitForTimeout(400);
  const r = await page.evaluate(() => {
    const out = [...document.querySelectorAll(".reacts")].map((n) => {
      const b = n.parentElement.getBoundingClientRect(), p = n.getBoundingClientRect();
      return { inBubble: p.left < b.right && p.bottom > b.bottom - 4 && p.top < b.bottom + 14, gap: p.top - b.bottom };
    });
    return out;
  });
  if (!r.length || r.some((x) => !x.inBubble)) errors.push(`${name}: reaction pill is not on the bubble corner: ${JSON.stringify(r)}`);
  const last = await page.$$(".reacts");
  if (last.length) await last[0].scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(out, `${name}.jpg`), type: "jpeg", quality: 80 });
}

// The files ALICE sent, on the phone (#1206): a picture with its preview and an HTML page as cards in the chat (Open and
// Download apart), then the picture full screen in the app. ui_shots_server.py lists the two files in Create.
async function shotFiles(page, name) {
  await page.keyboard.press("Escape");
  const n = await page.evaluate(async () => {
    document.querySelectorAll("#msgs .d-files, .d-fview").forEach((x) => x.remove());
    const rows = await api("/api/created");
    const files = (Array.isArray(rows) ? rows : []).filter((r) => /^(karsilastirma\.html|onizleme\.png)$/.test(r.name))
      .map((r) => ({ path: r.path, name: r.name, size: r.size }));
    addNode(dmFileCards(files));
    return files.length;
  });
  if (n !== 2) errors.push(`${name}: expected 2 sent files from /api/created, got ${n}`);
  await page.waitForFunction(() => { const i = document.querySelector("#msgs .d-file-pic img"); return i && i.complete && i.naturalWidth > 0; }, null, { timeout: 15000 });
  const cards = await page.evaluate(() => [...document.querySelectorAll("#msgs .d-file")].map((c) => !!c.querySelector(".d-file-open") && !!c.querySelector(".d-file-dl")));
  if (cards.length !== 2 || cards.some((ok) => !ok)) errors.push(`${name}: a file card lacks its Open or Download button: ${JSON.stringify(cards)}`);
  await (await page.$("#msgs .d-files")).scrollIntoViewIfNeeded();
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(out, `${name}.jpg`), type: "jpeg", quality: 80 });
  await page.click("#msgs .d-file-pic");
  await page.waitForFunction(() => { const i = document.querySelector(".d-fview img"); return i && i.complete && i.naturalWidth > 0; }, null, { timeout: 15000 });
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(out, `${name}-viewer.jpg`), type: "jpeg", quality: 80 });
  await page.evaluate(() => { const b = document.querySelector(".d-fview .dmc-ib"); if (b) b.click(); });
  await page.waitForTimeout(300);
}

async function desktop() {
  // bypassCSP: the pictures check the look, not the CSP; the page's script-src 'self' can refuse Playwright's polling
  // in waitForFunction and skip every desktop picture (#1173)
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, reducedMotion: "reduce", bypassCSP: true });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`desktop: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") errors.push(`desktop console: ${m.text()}`); });
  await page.goto(`${base}/?desktop&t=${token}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof showSettings === "function" && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForTimeout(1500);
  for (const theme of THEMES) {
    await setTheme(page, theme);
    for (const tab of TABS) {
      try {
        await page.evaluate((t) => showSettings(t), tab);
        await page.waitForTimeout(500);
        const box = (await page.$("#setRows")) ? "#setRows" : "#pageView";
        await shotScroll(page, box, `desktop-${theme}-${tab}`);
      } catch (e) { errors.push(`desktop ${theme} ${tab}: ${e.message}`); }
    }
    try { await page.evaluate(() => { if (typeof closeSettingsWindow === "function") closeSettingsWindow(); if (typeof showChat === "function") showChat(); }); await shotReacted(page, `desktop-${theme}-reactions`, false); }
    catch (e) { errors.push(`desktop ${theme} reactions: ${e.message}`); }
    // the search across every page (#1146): typed on General, it lists the matches from the other pages
    try {
      await page.evaluate(() => showSettings("general"));
      await page.waitForTimeout(400);
      await page.fill("#setSearch", process.env.SHOTS_SEARCH || "voice");
      await page.waitForSelector(".sx-found-i, .sx-found .sx-empty", { timeout: 20000 });
      await page.waitForTimeout(300);
      await shotScroll(page, "#setRows", `desktop-${theme}-search`);
      await page.fill("#setSearch", "");
    } catch (e) { errors.push(`desktop ${theme} search: ${e.message}`); }
  }
  await ctx.close();
}

async function phone() {
  const ctx = await browser.newContext({
    viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, reducedMotion: "reduce", bypassCSP: true,
    userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36",
  });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`phone: ${e.message}`));
  if (bundle) {
    // The UI the Android app carries, from its own origin, talking to the server's /api/v1 the way the app does: the
    // app sets window.ALICE_BACKEND before any page script, and so does this.
    await ctx.addInitScript(([b, t]) => { window.ALICE_BACKEND = { kind: "pc", lan: b, active: b, token: t, app_version: "99.0.0" }; }, [base, token]);
    await page.goto(bundle, { waitUntil: "domcontentloaded" });
  } else {
    await page.goto(`${base}/m?t=${token}`, { waitUntil: "domcontentloaded" });
  }
  await page.waitForFunction(() => typeof show === "function" && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForTimeout(1500);
  if (bundle) {
    const kind = await page.evaluate(() => (window.AliceBackend || {}).kind);
    const sessions = await page.evaluate(async () => Array.isArray(await api("/api/sessions")));
    if (kind !== "pc" || !sessions) errors.push(`phone: the bundled UI did not reach the server through its backend (kind ${kind}, sessions ${sessions})`);
  }
  for (const theme of THEMES) {
    await setTheme(page, theme);
    try {
      await page.evaluate(() => show("more"));
      await page.waitForTimeout(700);
      const box = (await page.$("#v-more .scroll")) ? "#v-more .scroll" : "#v-more";
      await shotScroll(page, box, `phone-${theme}-more`);
      // the pages More opens, one by one (each is a global function of the phone page)
      for (const fn of (process.env.SHOTS_PHONE_PAGES || "openAutomations,openNotes,openHealth,openPhoneSettings").split(",")) {
        const ok = await page.evaluate((f) => { if (typeof window[f] !== "function") return false; window[f](); return true; }, fn);
        if (!ok) continue;
        await page.waitForTimeout(700);
        const sub = (await page.$("#v-more .page.push:last-child .scroll")) ? "#v-more .page.push:last-child .scroll" : "#v-more";
        await shotScroll(page, sub, `phone-${theme}-more-${fn}`);
        await page.evaluate(() => { if (typeof popAll === "function") popAll("more"); });
        await page.waitForTimeout(300);
      }
    } catch (e) { errors.push(`phone ${theme}: ${e.message}`); }
  }
  // ALICE's reactions on the phone's chat (#1194)
  for (const theme of THEMES) {
    try {
      await setTheme(page, theme);
      await page.evaluate(() => show("chat"));
      await page.waitForTimeout(500);
      await shotReacted(page, `phone-${theme}-reactions`, true);
    } catch (e) { errors.push(`phone ${theme} reactions: ${e.message}`); }
    try { await shotFiles(page, `phone-${theme}-files`); } catch (e) { errors.push(`phone ${theme} files: ${e.message}`); }
  }
  // the computer's Settings pages on the phone (More → Settings, m-settings.js), in the light theme only: the dark one is
  // the same pages in the colours already seen above, and the log carries every picture
  await setTheme(page, "light");
  await page.evaluate(() => show("more"));
  await page.waitForTimeout(500);
  for (const tab of ["", ...TABS]) {
    try {
      const ok = await page.evaluate((t) => {
        if (typeof openSettings !== "function") return false;
        if (t) sxPhoneOpen(t); else openSettings();
        return true;
      }, tab);
      if (!ok) break;
      await page.waitForTimeout(1200);
      const sub = (await page.$("#v-more .page.push:last-child .scroll")) ? "#v-more .page.push:last-child .scroll" : "#v-more";
      await shotScroll(page, sub, `phone-settings-${tab || "list"}`);
      await page.evaluate(() => popAll("more"));
      await page.waitForTimeout(300);
    } catch (e) { errors.push(`phone settings ${tab}: ${e.message}`); }
  }
  await ctx.close();
}

try {
  try { await desktop(); } catch (e) { errors.push(`desktop: ${e.message}`); }
  try { await phone(); } catch (e) { errors.push(`phone: ${e.message}`); }
} finally {
  await browser.close();
  writeFileSync(join(out, "errors.txt"), errors.join("\n") + "\n");
  console.log(errors.length ? errors.join("\n") : "no page errors");
  if (errors.length) process.exitCode = 1;
}
