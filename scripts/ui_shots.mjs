// Screenshots of the Settings window (desktop) and the More screen (phone), in light and dark, for checking a design
// change by eye. Run scripts/ui_shots_server.py first and pass its URL:
//   node scripts/ui_shots.mjs "http://127.0.0.1:PORT/?t=TOKEN" out/ [BUNDLE_URL [CLOUD_URL]]
// BUNDLE_URL (the server's second line with SHOTS_BUNDLE set): the phone pictures come from the UI bundled in the
// Android app (scripts/bundle_phone_ui.py, #1214), not from the page the computer serves.
// CLOUD_URL (its third line): a fake ALICE cloud chat (scripts/ui_shots_server.py FakeCloud). The bundled UI is opened
// again as the app opens it with no PC, window.ALICE_BACKEND = {kind: "cloud"}: a cloud chat, then a message written
// while the cloud can't be reached waiting in the phone's outbox ("sırada · gönderilecek"), then sent once it is back.
// The same fake cloud is the desktop's account too: its chat in Sessions with a cloud, opened, written to (#1050 step 11).
// Needs playwright-core and an installed Chrome (CI: ubuntu-latest has one). Not part of the test suite.
// Any error ends the run with exit code 1, so a job that took no pictures is red, not green with nothing to see (#1173).
import { chromium } from "playwright-core";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { covered, layerChecks } from "./ui_layers.mjs";
import { desktopShots } from "./ui_desktop.mjs";
import { phoneShots } from "./ui_phone.mjs";

const [url, out = "ui-shots", bundle = "", cloudBase = ""] = process.argv.slice(2);
if (!url) { console.error("usage: node scripts/ui_shots.mjs URL [outdir]"); process.exit(2); }
mkdirSync(out, { recursive: true });
const u = new URL(url);
const token = u.searchParams.get("t");
const base = u.origin;
const TABS = (process.env.SHOTS_TABS || "general,models,voice,permissions,computer,kairos,tools,keys,auto,notify,connect,apikeys,account,health,system,usage,activity").split(",");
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
// Download apart), then the picture full screen in the app. ui_shots_server.py lists the two files in Prism.
async function shotFiles(page, name) {
  await page.keyboard.press("Escape");
  const n = await page.evaluate(async () => {
    document.querySelectorAll("#msgs .lu-files, .dm-fview").forEach((x) => x.remove());
    const rows = await api("/api/created");
    const files = (Array.isArray(rows) ? rows : []).filter((r) => /^(karsilastirma\.html|onizleme\.png)$/.test(r.name))
      .map((r) => ({ path: r.path, name: r.name, size: r.size }));
    addNode(dmFileCards(files));
    return files.length;
  });
  if (n !== 2) errors.push(`${name}: expected 2 sent files from /api/created, got ${n}`);
  await page.waitForFunction(() => { const i = document.querySelector("#msgs .lu-file-pic img"); return i && i.complete && i.naturalWidth > 0; }, null, { timeout: 15000 });
  const cards = await page.evaluate(() => [...document.querySelectorAll("#msgs .lu-file")].map((c) => !!c.querySelector(".lu-file-open") && !!c.querySelector(".lu-ib")));
  if (cards.length !== 2 || cards.some((ok) => !ok)) errors.push(`${name}: a file card lacks its Open or Download button: ${JSON.stringify(cards)}`);
  await (await page.$("#msgs .lu-files")).scrollIntoViewIfNeeded();
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(out, `${name}.jpg`), type: "jpeg", quality: 80 });
  await page.click("#msgs .lu-file-pic");
  await page.waitForFunction(() => { const i = document.querySelector(".dm-fview img"); return i && i.complete && i.naturalWidth > 0; }, null, { timeout: 15000 });
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(out, `${name}-viewer.jpg`), type: "jpeg", quality: 80 });
  await page.evaluate(() => { const b = document.querySelector(".dm-fview .dmc-ib"); if (b) b.click(); });
  await page.waitForTimeout(300);
}

// Files attached to a message (#1722): kinds of every tint, a long name, one still going up, and a picture; then the
// message as it was sent. The files are real ones and go to the server through /api/upload, all but the one held back.
async function shotAttached(page, name, send) {
  const hold = async (route) => {
    const b = JSON.parse(route.request().postData() || "{}");
    if (/^film/.test(b.name || "")) return route.fulfill({ json: { ok: true, id: "00000000000000ff", got: 1500000, done: false } });
    if (b.id === "00000000000000ff") return;  // never answered: it stays at 40%
    return route.continue();
  };
  await page.route("**/api/upload", hold);
  await page.route("**/api/v1/upload", hold);
  await page.evaluate(async () => {
    const f = (n, size, type) => new File([new Uint8Array(size)], n, { type: type || "" });
    const c = document.createElement("canvas"); c.width = 300; c.height = 200;
    const x = c.getContext("2d"); x.fillStyle = "#6a8"; x.fillRect(0, 0, 300, 200);
    const pic = await new Promise((r) => c.toBlob(r, "image/png"));
    await addFiles([f("Fatura 2026-12.pdf", 184320, "application/pdf"), f("Proje teslim raporu son hali duzeltilmis kopya 3.docx", 48000), f("giderler.xlsx", 9800),
      f("kaynak-kod.zip", 2400000), f("film.mp4", 3700000, "video/mp4"), new File(["a,b"], "liste.csv"), new File([pic], "ekran.png", { type: "image/png" })]);
  });
  await page.waitForFunction(() => document.querySelectorAll(".at-file.is-up").length === 1, null, { timeout: 20000 });
  await page.waitForTimeout(400);
  const r = await page.evaluate(() => [...document.querySelectorAll(".at-file")].map((n) => {
    const b = n.getBoundingClientRect(), t = n.querySelector("b").getBoundingClientRect(), x = n.querySelector(".at-file-x").getBoundingClientRect();
    return { in: t.right <= x.left + 1 && x.right <= b.right, sub: n.querySelector("small").textContent };
  }));
  if (r.length !== 6 || r.some((x) => !x.in) || !r.some((x) => x.sub.startsWith("40%"))) errors.push(`${name}: attached files are not drawn right: ${JSON.stringify(r)}`);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
  if (wide) errors.push(`${name}: the attached files make the page wider than the screen`);
  await page.screenshot({ path: join(out, `${name}.jpg`), type: "jpeg", quality: 82 });
  await page.evaluate(() => [...document.querySelectorAll(".at-file")].find((n) => /film/.test(n.title)).querySelector(".at-file-x").click());
  await send();
  await page.waitForFunction(() => !document.querySelector(".at-file") && [...document.querySelectorAll(".turn-user")].some((n) => /Fatura 2026-12\.pdf/.test(n.textContent)), null, { timeout: 20000 });
  await page.waitForTimeout(1500);
  await page.screenshot({ path: join(out, `${name}-sent.jpg`), type: "jpeg", quality: 82 });
  await page.unroute("**/api/upload", hold);
  await page.unroute("**/api/v1/upload", hold);
}

async function desktop() {
  // bypassCSP: the pictures check the look, not the CSP; the page's script-src 'self' can refuse Playwright's polling
  // in waitForFunction and skip every desktop picture (#1173)
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, reducedMotion: "reduce", bypassCSP: true });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`desktop: ${e.message}`));
  // no Gemini key here: Computer control is shown as it is with one, the one live model on (#1590)
  await page.route("**/api/live/privacy", async (route) => {
    const j = await (await route.fetch()).json();
    await route.fulfill({ json: { ...j, one_model: { on: true, key: true, provider: "Google Gemini", model: "gemini-live-1",
      today: { answers: 42, tokens: 512300, usd: 0.61 } } } });
  });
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
    try { await shotAttached(page, `desktop-${theme}-attached`, async () => { await page.fill("#input", "Summarise these"); await page.press("#input", "Enter"); }); }
    catch (e) { errors.push(`desktop ${theme} attached: ${e.message}`); }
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

// What opens from inside Settings opens over it: the model list (with as many models as a real account has), and a model
// in it can be clicked; the toast after that; a confirm dialog; the search and the command palette. Escape and a click outside close
// the list first and leave Settings open. The models are made up here: the shots server has only one.
async function settingsLayers() {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, reducedMotion: "reduce", bypassCSP: true });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`settings layers: ${e.message}`));
  const providers = [["alpha", 9], ["beta", 14], ["gamma", 12], ["delta", 16]].map(([name, n]) => ({
    name, enabled: true, hidden: false, native: false, key: "",
    models: Array.from({ length: n }, (_x, i) => ({ ref: `${name}:${name}-model-${i + 1}`, model: `${name}-model-${i + 1}`, status: "ready", ok: true, hidden: false, retired: false, vision: true, chat: true, twin: false, main: true })),
  }));
  let pins = {};
  const first = [{ ref: "alpha:alpha-model-1", status: "ready", ok: true }];
  await page.route(/\/api\/models(\?|$)/, (r) => r.fulfill({ json: { brain: first, fast: first, voice: first, vision: first } }));
  await page.route(/\/api\/models\/all(\?|$)/, (r) => r.fulfill({ json: { providers, brain: [first[0].ref], pinned: null, pins, retired: [], refreshing: false } }));
  await page.route(/\/api\/model(\?|$)/, (r) => { const b = JSON.parse(r.request().postData() || "{}"); pins = { [b.role]: b.ref }; return r.fulfill({ json: { ok: true } }); });
  await page.goto(`${base}/?desktop&t=${token}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof showSettings === "function" && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForTimeout(1200);
  const open = (id) => page.evaluate((i) => !document.querySelector(i).hidden, id);
  const pick = "#setRows .sx-pick >> nth=1";  // Quick tasks
  for (const theme of THEMES) {
    const check = async (what, sel) => { const bad = await covered(page, sel); if (bad) errors.push(`settings layers ${theme}: ${what} ${bad}`); };
    const settingsStay = async (after) => { if (!(await open("#setLayer"))) { errors.push(`settings layers ${theme}: ${after} closed Settings too`); await page.evaluate(() => showSettings("models")); await page.waitForTimeout(400); } };
    try {
      await setTheme(page, theme);
      pins = {};
      await page.evaluate(() => showSettings("models"));
      await page.waitForSelector(pick, { timeout: 15000 });
      await page.waitForTimeout(500);
      await page.click(pick, { timeout: 5000 });
      await page.waitForTimeout(300);
      await check("the model list", "#menu");
      const over = await page.evaluate(() => { const m = document.querySelector("#menu").getBoundingClientRect(), b = document.querySelectorAll("#setRows .sx-pick")[1].getBoundingClientRect(); return m.top < b.bottom && m.bottom > b.top; });
      if (over) errors.push(`settings layers ${theme}: the model list covers the row that opened it`);
      await page.screenshot({ path: join(out, `desktop-${theme}-settings-model-list.jpg`), type: "jpeg", quality: 80 });
      await page.click("#menu .mi:has-text('delta-model-7')", { timeout: 5000 });  // far down the list: it scrolls to it
      await page.waitForFunction(() => /delta-model-7/.test(document.querySelectorAll("#setRows .sx-pick")[1].textContent), null, { timeout: 5000 });
      if (pins.fast !== "delta:delta-model-7") errors.push(`settings layers ${theme}: the clicked model was not saved`);
      await check("the toast", "#toast");
      await page.screenshot({ path: join(out, `desktop-${theme}-settings-model-picked.jpg`), type: "jpeg", quality: 80 });
      await page.click(pick, { timeout: 5000 });
      await page.waitForTimeout(200);
      await page.keyboard.press("Escape");
      if (await open("#menu")) errors.push(`settings layers ${theme}: Escape left the model list open`);
      await settingsStay("Escape in the model list");
      await page.click(pick, { timeout: 5000 });
      await page.waitForTimeout(200);
      await page.mouse.click(6, 450);
      if (await open("#menu")) errors.push(`settings layers ${theme}: a click outside left the model list open`);
      await settingsStay("a click outside the model list");
      await page.evaluate(() => { confirmDialog("Remove the account?", "ada@example.com", "Remove"); });
      await page.waitForTimeout(300);
      await check("the confirm dialog", "#dialog");
      await page.screenshot({ path: join(out, `desktop-${theme}-settings-confirm.jpg`), type: "jpeg", quality: 80 });
      await page.keyboard.press("Escape");
      if (await open("#overlay")) errors.push(`settings layers ${theme}: Escape left the confirm dialog open`);
      await settingsStay("Escape in the confirm dialog");
      for (const [keys, what, sel, layer, shot] of [["Control+k", "the search", "#findDlg", "#findLayer", "search"], ["", "the command palette", "#palette .pal", "#palette", "palette"]]) {
        if (keys) await page.keyboard.press(keys);
        else await page.evaluate(() => openPalette());  // what /resume opens
        await page.waitForTimeout(300);
        await check(what, sel);
        await page.screenshot({ path: join(out, `desktop-${theme}-settings-${shot}.jpg`), type: "jpeg", quality: 80 });
        await page.keyboard.press("Escape");
        if (await open(layer)) errors.push(`settings layers ${theme}: Escape left ${what} open`);
        await settingsStay(`Escape in ${what}`);
      }
      // and Settings, opened while one of them is open, is not behind it
      await page.evaluate(() => { closeSettingsWindow(); });
      await page.waitForTimeout(400);
      await page.keyboard.press("Control+k");
      await page.waitForTimeout(200);
      await page.keyboard.press("Control+,");
      await page.waitForTimeout(400);
      await check("Settings opened from the search", "#setDlg");
    } catch (e) { errors.push(`settings layers ${theme}: ${e.message.split("\n")[0]}`); }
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
    await ctx.addInitScript(([b, t]) => { window.ALICE_BACKEND = { kind: "pc", lan: b, active: b, token: t, trusted: true, app_version: "99.0.0" }; }, [base, token]);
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
  for (const theme of THEMES) {
    try {
      await setTheme(page, theme);
      await shotAttached(page, `phone-${theme}-attached`, async () => { await page.fill("#q", "Summarise these"); await page.click("#go"); });
      await page.click("#plusBtn");
      await page.waitForTimeout(500);
      await page.screenshot({ path: join(out, `phone-${theme}-attach-menu.jpg`), type: "jpeg", quality: 80 });
      await page.evaluate(() => closeSheet());
      await page.waitForTimeout(300);
    } catch (e) { errors.push(`phone ${theme} attached: ${e.message}`); }
  }
  // ALICE Live on the phone's Computer screen (#1538): ready to start a job, working with Stop, and the user's control
  try {
    await page.evaluate(() => { show("pc"); if (typeof dmPcPick === "function") dmPcPick("pc"); });
    await page.waitForTimeout(1500);
    await page.evaluate(() => { clearTimeout(window.DM_LIVE.timer); window.dmLiveRefresh = () => {}; });
    const scenes = {
      ready: { ok: true, mode: "drive", busy: false, taken: false, allowed: { drive: true, guide: true, dry_run: true, background: false } },
      working: { ok: true, mode: "drive", busy: true, taken: false, step: "Clicking Send in Mail", allowed: { drive: true, guide: true, dry_run: true, background: true } },
      paused: { ok: true, mode: "drive", busy: true, taken: true, paused: true, step: "Scrolling to Display", allowed: { drive: true, guide: true, dry_run: true, background: true } },
      preview: { ok: true, mode: "dry_run", busy: false, taken: false, allowed: { drive: true, guide: true, dry_run: true, background: true } },
    };
    for (const theme of THEMES) {
      await setTheme(page, theme);
      for (const [name, st] of Object.entries(scenes)) {
        await page.evaluate((x) => { window.DM_LIVE.st = x; window.DM_LIVE.mode = x.mode; window.dmLiveDraw(); const b = document.querySelector("#pcBody"); if (b) b.scrollTop = 0; }, st);
        await page.waitForTimeout(300);
        await page.screenshot({ path: join(out, `phone-${theme}-live-${name}.jpg`), type: "jpeg", quality: 80 });
      }
    }
  } catch (e) { errors.push(`phone live: ${e.message}`); }
  // the computer's Settings pages on the phone (More → Settings, m-settings.js), light and dark
  for (const theme of THEMES) for (const tab of ["", ...TABS]) {
    try {
      if (!tab) {
        await setTheme(page, theme);
        await page.evaluate(() => { show("more"); popAll("more"); });
        await page.waitForTimeout(500);
      }
      const ok = await page.evaluate((t) => {
        if (typeof openSettings !== "function") return false;
        if (t) sxPhoneOpen(t); else openSettings();
        return true;
      }, tab);
      if (!ok) break;
      await page.waitForTimeout(1200);
      const sub = (await page.$("#v-more .page.push:last-child .scroll")) ? "#v-more .page.push:last-child .scroll" : "#v-more";
      await shotScroll(page, sub, `phone-settings-${theme === "dark" ? "dark-" : ""}${tab || "list"}`);
      await page.evaluate(() => popAll("more"));
      await page.waitForTimeout(300);
    } catch (e) { errors.push(`phone settings ${theme} ${tab}: ${e.message}`); }
  }
  await ctx.close();
}

// The phone with no PC at all (#1214 step 2): the app's cloud kind against a fake cloud, in Turkish, light and dark.
async function phoneCloud() {
  const ctx = await browser.newContext({
    viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, reducedMotion: "reduce", bypassCSP: true,
    userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36",
  });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`phone cloud: ${e.message}`));
  await ctx.addInitScript(([b]) => {
    window.ALICE_BACKEND = { kind: "cloud", base: b, account: "shots", server: "https://cloud.example", app_version: "99.0.0" };
    try { localStorage.setItem("alice.hello", JSON.stringify({ lang: "tr", locale: "tr-TR" })); } catch (e) { /* none */ }
  }, [cloudBase]);
  const flip = async (down) => { const r = await fetch(`${cloudBase}/../__down?on=${down ? 1 : 0}`); if (!r.ok) errors.push("phone cloud: fake cloud switch failed"); };
  // only numbers leave this function: errors.txt never carries what the fake cloud or the page said
  const stats = async () => { const sent = (await (await fetch(`${cloudBase}/../__stats`)).json()).sent || {}; const n = Object.values(sent).map(Number); return { ids: n.length, most: Math.max(0, ...n) }; };
  await flip(false);
  await page.goto(bundle, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof show === "function" && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForTimeout(1500);
  const kind = await page.evaluate(() => (window.AliceBackend || {}).kind);
  const shown = await page.evaluate(() => { show("chat"); return document.querySelectorAll("#msgs .turn-user, #msgs .u").length; });
  await page.waitForTimeout(800);
  const turns = await page.evaluate(() => document.querySelectorAll("#msgs .turn-user").length);
  if (kind !== "cloud" || turns < 1) errors.push(`phone cloud: the bundled UI did not show the cloud chat (kind ${String(kind).slice(0, 12)}, user rows ${Number(turns)}, ${Number(shown)})`);
  for (const theme of THEMES) {
    await setTheme(page, theme);
    await page.screenshot({ path: join(out, `phone-cloud-${theme}-chat.jpg`), type: "jpeg", quality: 80 });
  }
  // the chat's model, beside the line that says where it runs
  for (const theme of THEMES) {
    await setTheme(page, theme);
    await page.click(".dm-cloud-model", { timeout: 10000 }).catch(() => errors.push("phone cloud: the chat has no model button"));
    await page.waitForTimeout(600);
    await page.screenshot({ path: join(out, `phone-cloud-${theme}-model.jpg`), type: "jpeg", quality: 80 });
    await page.locator("button.opt", { hasText: /sonnet/i }).click({ timeout: 10000 }).catch(() => errors.push("phone cloud: the model sheet has no Sonnet"));
    await page.waitForFunction(() => /sonnet/i.test((document.querySelector(".dm-cloud-model") || {}).textContent || ""), null, { timeout: 10000 })
      .catch(() => errors.push("phone cloud: the picked model does not show"));
  }
  // the line over the composer says where the chat runs, and that the cloud has no model yet (dm.js dmCloudLine)
  const lines = {};
  for (const ready of [true, false]) {
    lines[ready] = await page.evaluate((r) => { S.status.model_ready = r; drawChips(); return (document.getElementById("cloudLine") || {}).textContent || ""; }, ready);
    if (!ready) for (const theme of THEMES) {
      await setTheme(page, theme);
      await page.screenshot({ path: join(out, `phone-cloud-${theme}-no-model.jpg`), type: "jpeg", quality: 80 });
    }
  }
  if (!lines.true || !lines.false || lines.true === lines.false) errors.push("phone cloud: the line over the composer does not say where the chat runs or that there is no model");
  await page.evaluate(() => { S.status.model_ready = true; drawChips(); });
  // the cloud can't be reached: the message waits on the phone
  await setTheme(page, "light");
  await flip(true);
  await page.fill("#q", "Remind me to call Ada at 5 pm");
  await page.evaluate(() => send());
  await page.waitForSelector("#msgs [data-queued]", { timeout: 15000 }).catch(() => errors.push("phone cloud: the unsent message was not queued"));
  await page.waitForTimeout(2200);  // the offline banner shows after 1.5 s
  const queued = await page.evaluate(() => ({ rows: document.querySelectorAll("#msgs [data-queued]").length,
    marked: /sırada · gönderilecek/.test((document.querySelector("#msgs [data-queued] .q-meta") || {}).textContent || ""),
    banner: /Buluta bağlı değil · bu telefondaki sohbetler gösteriliyor/.test((document.getElementById("offline") || {}).textContent || "") }));
  if (queued.rows !== 1 || !queued.marked) errors.push(`phone cloud: expected one queued message marked "sırada · gönderilecek" (rows ${queued.rows}, marked ${queued.marked})`);
  if (!queued.banner) errors.push("phone cloud: the offline banner does not say the cloud is not connected");
  for (const theme of THEMES) {
    await setTheme(page, theme);
    await page.screenshot({ path: join(out, `phone-cloud-${theme}-queued.jpg`), type: "jpeg", quality: 80 });
  }
  // the cloud is back: it goes out once, and the queue empties
  await setTheme(page, "light");
  await flip(false);
  await page.evaluate(() => AliceBackend.outbox.kick());
  await page.waitForFunction(() => !document.querySelector("#msgs [data-queued]"), null, { timeout: 15000 }).catch(() => errors.push("phone cloud: the queued message stayed after the cloud was back"));
  await page.waitForTimeout(1500);
  const sent = await stats();
  if (sent.ids !== 1 || sent.most !== 1) errors.push(`phone cloud: expected one message sent once, the cloud saw ${sent.ids} ids, the most-repeated ${sent.most} times`);
  await page.screenshot({ path: join(out, "phone-cloud-light-sent.jpg"), type: "jpeg", quality: 80 });
  await ctx.close();
}

// The desktop with the account's cloud chats (#1050 step 11): the fake cloud's chat in Sessions with a cloud, opened, and
// a message written to it. After phoneCloud, whose count of sent messages must not see this one.
async function desktopCloud() {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, reducedMotion: "reduce", bypassCSP: true });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`desktop cloud: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") errors.push(`desktop cloud console: ${m.text()}`); });
  const ids = async () => Object.keys((await (await fetch(`${cloudBase}/../__stats`)).json()).sent || {}).length;
  await page.goto(`${base}/?desktop&t=${token}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof openCloud === "function" && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForSelector("#sessions .sess.is-cloud", { timeout: 20000 }).catch(() => errors.push("desktop cloud: no cloud chat in Sessions"));
  const button = await page.evaluate(() => { const b = document.getElementById("newCloudChat"); return !!b && !b.hidden; });
  if (!button) errors.push("desktop cloud: no New cloud chat button for a signed-in PC");
  for (const theme of THEMES) {
    await setTheme(page, theme);
    await page.screenshot({ path: join(out, `desktop-cloud-${theme}-list.jpg`), type: "jpeg", quality: 80 });
    // a short placeholder with room to spare stays on the buttons' line in both themes (#1524)
  }
  await setTheme(page, "light");
  await page.click("#sessions .sess.is-cloud");
  await page.waitForFunction(() => isCloud() && document.querySelectorAll("#messages .turn-user").length > 0, null, { timeout: 15000 })
    .catch(() => errors.push("desktop cloud: the cloud chat did not open with its messages"));
  await page.waitForTimeout(600);
  const ph = await page.evaluate(() => document.getElementById("input").placeholder);
  if (!/cloud|bulut/i.test(ph)) errors.push("desktop cloud: the composer does not say the message goes to the cloud");
  const pills = await page.evaluate(() => [...document.querySelectorAll("#cwdBtn, #thinkBtn, #modeBtn")].some((b) => b.offsetParent !== null));
  if (pills) errors.push("desktop cloud: the PC's folder / effort / mode pills still show in a cloud chat");
  for (const theme of THEMES) {
    await setTheme(page, theme);
    await page.screenshot({ path: join(out, `desktop-cloud-${theme}-chat.jpg`), type: "jpeg", quality: 80 });
    await page.click("#modelBtn").catch(() => errors.push("desktop cloud: a cloud chat has no model button"));
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(out, `desktop-cloud-${theme}-model.jpg`), type: "jpeg", quality: 80 });
    await page.keyboard.press("Escape");
  }
  await setTheme(page, "light");
  await page.click("#modelBtn");
  await page.click('.menu .mi:has-text("Sonnet"), #menu .mi:has-text("Sonnet")').catch(() => errors.push("desktop cloud: the model menu has no Sonnet"));
  await page.waitForFunction(() => /sonnet/i.test(document.getElementById("modelLabel").textContent), null, { timeout: 10000 })
    .catch(() => errors.push("desktop cloud: the picked model does not show on the button"));
  const before = await ids();
  await page.fill("#input", "Move the review to Thursday");
  await page.evaluate(() => submit());
  await page.waitForFunction(() => document.querySelectorAll("#messages .turn-user").length > 1, null, { timeout: 15000 })
    .catch(() => errors.push("desktop cloud: the sent message did not come back from the cloud"));
  await page.waitForTimeout(800);
  if ((await ids()) !== before + 1) errors.push("desktop cloud: expected the message to reach the cloud once");
  await page.screenshot({ path: join(out, "desktop-cloud-light-sent.jpg"), type: "jpeg", quality: 80 });
  // back to one of the PC's chats: the cloud's events stop drawing here
  await page.evaluate(() => newChat());
  await page.waitForTimeout(500);
  if (await page.evaluate(() => isCloud() || document.getElementById("app").classList.contains("cloud-chat"))) errors.push("desktop cloud: a new PC chat did not leave the cloud chat");
  await ctx.close();
}

// ALICE in the cloud on the desktop: Settings → Cloud and phone in every state an account can be in, its windows, the
// sidebar's Cloud row, a cloud chat with and without a model, and the first run's last step. The shots server has no
// account, so what the page asks for is answered here. English and Turkish, light and dark. (The phone has no such page:
// its account screens are the Android app's own; a phone's browser meets the sign-in page, signInPage below.)
const PC = { ok: true, signed_in: true, url: "https://alice.example", account: "a1", state: "approved", device: "d1", name: "Workstation",
  fingerprint: "AB12-CD34-EF56-7890", own_server: false, recovery_unseen: false };
const PREVIEW = {
  memory: { on: true, files: 42, bytes: 318000, new: 42, new_bytes: 318000, names: [], too_large: [], too_large_count: 0 },
  logins: [{ name: "claude-ada@example.com.json", provider: "claude", where: "local" }, { name: "codex-ada.json", provider: "codex", where: "local" }],
  keys: [], keys_left: ["GEMINI_API_KEY", "GROQ_API_KEY"],
};
const WAYS = { identities: [{ kind: "google", id: "g", hint: "a•••@example.com" }, { kind: "email", id: "e", hint: "a•••@example.com" }],
  passkeys: [{ id: "p", created: 1797500000, last_used: 1797800000, synced: true }], password: false, name: "" };
const accountAnswers = (qr) => ({
  "/api/account": PC,
  "/api/cloud/state": { ok: true, model_ready: false },
  about: { ok: true, info: { ways: WAYS, usage: { items: 61, bytes: 1900000, most_items: 5000, most_bytes: 50000000 }, limited: true, reset: null, fresh: true, offers: { google: true, email: true } } },
  upload: (b) => ({ ok: true, state: "ask", preview: b.preview ? PREVIEW : undefined }),
  offer: { ok: true, show: "" },
  secrets: { ok: true, logins: PREVIEW.logins.map((x, i) => ({ ...x, where: i ? "devices" : "cloud", moving_to: "", here: true })),
    env: [{ name: "GEMINI_API_KEY", marked: true, in_cloud: true }, { name: "GROQ_API_KEY", marked: false, in_cloud: false }] },
  devices: { ok: true, account_fingerprint: "5F2A-91C0-77D4-0B1E", devices: [
    { id: "d1", name: "Workstation", kind: "pc", state: "approved", fingerprint: "AB12-CD34-EF56-7890", this: true },
    { id: "d2", name: "Pixel 8", kind: "phone", state: "approved", fingerprint: "77E1-0B3C-19AA-4D02" },
    { id: "d3", name: "Laptop", kind: "pc", state: "pending", fingerprint: "0C44-8E21-B7F0-6A19" }] },
  gateway: { ok: true, enabled: false, connected: false, recent: [] },
  approval_code: { ok: true, code: "K7MP-3XQR", fingerprint: "AB12-CD34-EF56-7890", qr: qr.svg },
  check: { ok: true, state: "pending" },
  connect: { ok: true, url: "https://alice.example/account#x", ends: 9999999999 },
  connect_state: { ok: true, state: "opened" },
  invite: { ok: true, qr: qr.svg, ends: 9999999999 },
  invite_state: { ok: true, found: null },
  new_recovery: { ok: true, recovery_code: "7KQP-M2XW-94TD-RB6H-CVJ8-3FNY-A5ZE-KS1G" },
});
const ON = { upload: (b) => ({ ok: true, state: "on", memory: true, new_logins: "devices", preview: b.preview ? { ...PREVIEW, memory: { ...PREVIEW.memory, in_cloud: 42 }, logins: PREVIEW.logins.map((x, i) => ({ ...x, where: i ? "devices" : "cloud" })) } : undefined }) };
// the one question of a computer that joined
const OFFER = { ok: true, show: "all", keys: ["GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "ELEVENLABS_API_KEY", "MISTRAL_API_KEY", "CEREBRAS_API_KEY", "GITHUB_TOKEN"], memory: true, notes: 214, logins: 2 };
const PRINT = "5F2A-91C0-77D4-0B1E";
const press = (words) => async (page) => {  // a button by its English words, in the page's language; of the open window, if there is one
  const why = await page.evaluate((w) => {
    const t = _(w), box = document.getElementById("overlay").hidden ? "#setRows" : "#dialog";
    const b = [...document.querySelectorAll(box + " button")].find((n) => n.offsetParent && n.textContent === t);
    if (!b) return `no button in ${box}: ${w}`;
    if (b.disabled) return `the button can't be pressed: ${w}`;
    b.click();
    return "";
  }, words);
  if (why) throw new Error(why);
};
const pause = (ms) => (page) => page.waitForTimeout(ms);
const title = (words) => (page) => page.waitForFunction((w) => !document.getElementById("overlay").hidden && [...document.querySelectorAll("#dialog h2")].some((h) => h.textContent === _(w)), words, { timeout: 12000 });
const unfold = (page) => page.evaluate(() => { document.querySelector("#setRows .acct-scene details.sx-more").open = true; });
const letIn = async (page) => {  // Approve, the two values from the other screen, Approve
  await press("Approve")(page);
  await page.evaluate(() => { const [code, print] = document.querySelectorAll("#dialog input"); code.value = "K7MP-3XQR"; print.value = "0C44-8E21-B7F0-6A19"; });
  await press("Approve")(page);
};
// a PC that waits until its first "check", which says that it is in
const justIn = () => {
  let state = "pending";
  return { "/api/account": () => ({ ...PC, state }), check: () => ({ ok: true, state: (state = "approved"), account_fingerprint: PRINT }) };
};
const IN_FOUR_DAYS = Math.round(Date.now() / 1000) + 4 * 86400;
const OUT = { ok: true, signed_in: false, url: "", state: "", own_server: false };
const ABOUT = accountAnswers({}).about;
const aboutWith = (more) => ({ ok: true, info: { ...ABOUT.info, ...more } });
// A new person's whole way in, in one walk: the browser's window, the recovery code, what the cloud may use, getting ready.
let walk = "";
const newAccount = () => {
  walk = "out";
  let asked = false;
  return {
    offer: () => (walk === "in" && !asked ? OFFER : { ok: true, show: "" }),
    offer_seen: () => { asked = true; return { ok: true }; },
    "/api/account": () => (walk === "in" || walk === "given" ? PC : OUT),
    connect_state: () => (walk === "out" ? { ok: true, state: "opened" } : walk === "done" ? { ok: true, state: "done" }
      : { ok: true, state: "finished", result: { ok: true, state: "approved", new: true, recovery_code: "7KQP-M2XW-94TD-RB6H-CVJ8-3FNY-A5ZE-KS1G" } }),
    upload: (b) => (walk === "given" ? ON.upload(b) : { ok: true, state: "ask", preview: b.preview ? PREVIEW : undefined }),
    give: () => { walk = "given"; return { ok: true }; },
  };
};
const NEW_ACCOUNT = [
  press("Continue with your account"), title("Go on in your browser"), (page, shoot) => shoot("browser"),
  () => { walk = "done"; }, (page) => page.waitForSelector("#dialog .acct-typed:not([hidden])", { timeout: 12000 }), (page, shoot) => shoot("browser-code"),
  () => { walk = "in"; }, title("Keep your recovery code"), pause(300), (page, shoot) => shoot("recovery-new"),
  press("I wrote it down on paper"), (page, shoot) => shoot("recovery-kept"),
  press("Continue"), title("Should it all work in the cloud too?"), (page, shoot) => shoot("ask-new"),
  press("Let me choose"), title("Which one should work in the cloud?"), (page, shoot) => shoot("give-empty"),
  (page) => page.click("#dialog .acct-tick input"), (page, shoot) => shoot("give-ticked"),
  press("Begin"), title("Your first cloud chat is getting ready"),
];
// name: [what differs from accountAnswers (or a function that makes it afresh), what is pressed on the page (a step may
// take a picture of its own: shoot(name)), "whole": shot over its whole length, "light": in the light theme only]
const ACCOUNT_SCENES = {
  "signed-out": [{ "/api/account": OUT }, [], "whole"],
  "getting-ready": [newAccount, NEW_ACCOUNT],
  unreachable: [{ "/api/account": OUT, connect: { ok: false, code: "unreachable", error: "" } }, [press("Continue with your account"), title("The server can't be reached")]],
  "ran-out": [{ "/api/account": OUT, connect_state: { ok: true, state: "gone" } }, [press("Continue with your account"), title("The page ran out")], "light"],
  "old-server": [{ "/api/account": { ...OUT, url: "https://alice.example", own_server: true }, connect: { ok: false, code: "old", error: "" } }, [press("Continue with your account"), pause(600)], "whole"],
  pending: [{ "/api/account": { ...PC, state: "pending" }, about: { ok: true, info: { reset: null } } }, [], "whole"],
  "pending-other": [{ "/api/account": { ...PC, state: "pending" }, about: { ok: true, info: { reset: null } } }, [unfold], "whole"],
  "pending-reset": [{ "/api/account": { ...PC, state: "pending" }, about: { ok: true, info: { reset: { mine: true, at: IN_FOUR_DAYS } } } }, [unfold], "whole light"],
  "approved-here": [justIn, [title("This computer was added")]],
  "no-model": [{}, [], "whole"],
  "recovery-unseen": [{ "/api/account": { ...PC, recovery_unseen: true } }, [], "light"],
  "no-ai": [{ upload: (b) => ({ ok: true, state: "ask", preview: b.preview ? { ...PREVIEW, logins: [], keys_left: [] } : undefined }) }, [press("Choose")], "light"],
  "ask-all": [{ ...ON, offer: OFFER }, [title("Should it all work in the cloud too?")]],
  "ask-keys": [{ ...ON, offer: { ...OFFER, keys: ["GEMINI_API_KEY"], memory: false, notes: 0, logins: 0 } }, [title("Should it all work in the cloud too?")], "light"],
  "getting-model": [ON, []],
  ready: [{ ...ON, "/api/cloud/state": { ok: true, model_ready: true, model: "claude:claude-sonnet" } }, [], "whole"],
  "cloud-down": [{ ...ON, "/api/cloud/state": { ok: false, code: "unreachable", error: "unreachable" } }, []],
  "add-address": [{ ...ON, about: aboutWith({ ways: { identities: [], passkeys: [], password: true, name: "ada" } }) }, []],
  "add-way": [ON, [press("Add another way"), title("Go on in your browser")], "light"],
  "take-back": [ON, [press("Choose again"), (page) => page.evaluate(() => { for (const i of document.querySelectorAll("#dialog .acct-tick input")) if (i.checked) i.click(); })], "light"],
  "memory-off": [ON, [(page) => page.evaluate(() => { const l = [...document.querySelectorAll("#setRows .sx-line")].find((n) => n.textContent.includes(_("What ALICE remembers about you"))); l.querySelector("button, input").click(); })], "light"],
  "old-server-in": [{ ...ON, about: { ok: true, old: true, info: {} } }, [], "whole light"],
  "removal-unfinished": [{ ...ON, devices: { ...accountAnswers({}).devices, rotate: true } }, [], "whole light"],
  invite: [ON, [press("Add my phone"), title("Scan this square with your phone")]],
  "let-in": [{ ...ON, invite_state: { ok: true, found: { name: "Pixel 8", kind: "phone" } } }, [press("Add my phone"), title("Add this phone?")]],
  "approve-pc": [ON, [press("Approve")]],
  "approved-there": [{ ...ON, approve: { ok: true, account_fingerprint: PRINT } }, [letIn], "light"],
  recovery: [ON, [press("New recovery code"), press("Make a new one")], "light"],
  "reset-asked": [{ ...ON, about: aboutWith({ limited: false, reset: { mine: false, at: IN_FOUR_DAYS } }) }, [], "light"],
  delete: [ON, [press("Delete")], "light"],
};
// The page in Turkish: the server gives one language to every page, so its answer is changed on the way.
async function inTurkish(page) {
  await page.route((u) => u.origin === base && u.pathname === "/", async (route) => {
    const res = await route.fetch();
    const body = (await res.text()).replace(/(id="alice-i18n"[^>]*>)([\s\S]*?)(<\/script>)/, (m, a, json, z) =>
      a + JSON.stringify({ ...JSON.parse(json), lang: "tr", locale: "tr-TR" }).replace(/<\//g, "<\\/") + z + '<script src="/static/i18n/tr.js"></script>');
    await route.fulfill({ response: res, body });
  });
}
async function accountShots() {
  const qr = cloudBase ? await (await fetch(new URL("/__qr", cloudBase))).json() : { svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><path d="M0 0h9v9H0z" fill="#fff"/><path d="M1 1h7v7H1z"/></svg>', modules: ["1"] };
  for (const lang of ["en", "tr"]) {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, reducedMotion: "reduce", bypassCSP: true });
    const page = await ctx.newPage();
    page.on("pageerror", (e) => errors.push(`desktop account ${lang}: ${e.message}`));
    let now = accountAnswers(qr), cloudIs = null;  // cloudIs: what the sidebar is told, when it isn't the scene's own account
    const answer = (key, body) => { const a = now[key]; return typeof a === "function" ? a(body) : a || { ok: true }; };
    await page.route("**/api/account", (r) => r.fulfill({ json: answer("/api/account", {}) }));
    await page.route("**/api/account/action", (r) => { const b = JSON.parse(r.request().postData() || "{}"); return r.fulfill({ json: answer(b.action, b) }); });
    await page.route("**/api/cloud/state*", (r) => r.fulfill({ json: answer("/api/cloud/state", {}) }));
    await page.route("**/api/cloud/status", (r) => { const a = answer("/api/account", {}); return r.fulfill({ json: cloudIs || { ok: true, signed_in: a.signed_in, state: a.state } }); });
    await page.route("**/api/cloud/sessions", (r) => r.fulfill({ json: [] }));
    await page.route("**/api/cloud/new", (r) => r.fulfill({ json: { ok: true, sid: "20261221-091500-c1d2", session: "20261221-091500-c1d2", model_ready: false } }));
    await page.route("**/api/cloud/history*", (r) => r.fulfill({ json: [] }));
    await page.route("**/api/cloud/events*", (r) => r.fulfill({ contentType: "text/event-stream", body: "" }));
    if (lang === "tr") await inTurkish(page);
    await page.goto(`${base}/?desktop&t=${token}`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => typeof showSettings === "function" && typeof acctContinue === "function" && document.readyState === "complete", null, { timeout: 30000 });
    await page.waitForTimeout(1200);
    if ((await page.evaluate(() => window.ALICE_LANG)) !== lang) errors.push(`desktop account: the page did not open in ${lang}`);
    for (const theme of THEMES) {
      const tag = `account-${lang}-${theme}`;
      await setTheme(page, theme);
      cloudIs = null;
      for (const [name, [differs, steps, how = ""]] of Object.entries(ACCOUNT_SCENES)) {
        if (how.includes("light") && theme !== "light") continue;
        now = { ...accountAnswers(qr), ...(typeof differs === "function" ? differs() : differs) };
        const fits = async (what) => {
          const wide = await page.evaluate(() => ["setRows", "dialog"].filter((id) => { const r = document.getElementById(id); return r.offsetParent && r.scrollWidth > r.clientWidth + 1; }));
          if (wide.length) errors.push(`${tag} ${what}: wider than its window: ${wide.join(", ")}`);
        };
        const shoot = async (what) => {
          await page.waitForTimeout(200);
          await fits(what);
          await page.screenshot({ path: join(out, `${tag}-${what}.jpg`), type: "jpeg", quality: 78 });
        };
        try {
          await page.evaluate(async () => {
            Object.assign(SX_ACCOUNT, { old: null, joining: false, asked: false });
            localStorage.removeItem("acctNoAddress");
            closeDialog();
            document.getElementById("toast").hidden = true;  // what the state before said
            await refreshCloudSessions(true);
            await showSettings("account");
            document.getElementById("setRows").scrollTop = 0;
          });
          await page.waitForTimeout(250);
          for (const step of steps) { await step(page, shoot); await page.waitForTimeout(350); }
          if (how.includes("whole")) { await fits(name); await shotScroll(page, "#setRows", `${tag}-${name}`); }
          else await shoot(name);
        } catch (e) { errors.push(`${tag} ${name}: ${e.message}`); }
      }
      // the sidebar: signed out, waiting, in; and a cloud chat's line over the composer
      try {
        await page.evaluate(() => { closeDialog(); $("#setLayer").hidden = true; });
        for (const [name, status] of [["sidebar", { signed_in: false, state: "" }], ["sidebar-waiting", { signed_in: true, state: "pending" }], ["sidebar-in", { signed_in: true, state: "approved" }]]) {
          cloudIs = { ok: true, ...status };
          await page.evaluate(() => refreshCloudSessions(true));
          await page.waitForTimeout(200);
          const said = await page.evaluate(() => { const b = document.getElementById("cloudRow"); return b ? [b.offsetParent !== null, b.scrollWidth <= b.clientWidth + 1, b.textContent] : []; });
          if (!said[0] || !said[1]) errors.push(`${tag} ${name}: the Cloud row is missing or cut: ${JSON.stringify(said)}`);
          await page.screenshot({ path: join(out, `${tag}-${name}.jpg`), type: "jpeg", quality: 78 });
        }
        await page.evaluate(() => newCloudChat());
        await page.waitForSelector("#cloudLine", { timeout: 10000 });
        for (const model of [false, true]) {
          await page.evaluate((m) => { CLOUD.model = m; drawCloudLine(); }, model);
          await page.waitForTimeout(200);
          await page.screenshot({ path: join(out, `${tag}-chat-${model ? "ready" : "no-model"}.jpg`), type: "jpeg", quality: 78 });
        }
        await page.evaluate(() => { leaveCloud(); newChat(); });
      } catch (e) { errors.push(`${tag} sidebar and chat: ${e.message}`); }
      try {
        await wzLoadForShot(page);
        await page.screenshot({ path: join(out, `${tag}-wizard-done.jpg`), type: "jpeg", quality: 78 });
        if (!(await page.$(".wz-account"))) errors.push(`${tag}: the first run's last step does not offer the account`);
        await page.evaluate(() => closeWizard());
      } catch (e) { errors.push(`${tag} wizard: ${e.message}`); }
    }
    if (lang === "en") {  // what the browser shows when it comes back: signed in, or to a sign-in nobody started. In the server's language
      for (const theme of THEMES) for (const [name, link] of [["linked", "shots"], ["linked-too-late", "none"]]) {
        try {
          await page.emulateMedia({ colorScheme: theme });
          await page.goto(`${base}/account/linked?link=${link}&code=ABCDEFGH`, { waitUntil: "load" });
          await page.screenshot({ path: join(out, `account-en-${theme}-${name}.jpg`), type: "jpeg", quality: 78 });
        } catch (e) { errors.push(`account ${name}: ${e.message}`); }
      }
    }
    await ctx.close();
  }
}

// The account server's own sign-in page (account.html), on a computer and on a phone, in every view. The page and its
// files come from the fake cloud; what it asks is answered here, in the server's own words (alice/account/link.py).
const DOOR = { mode: "signin", google: true, email: true, passkey: true, password: true, invites: false, signup: "open", notice: true, logo: "", error: "" };
const DOOR_BARE = { google: false, email: false, passkey: false, signup: "soon" };  // the server before mail and Google are set up
const DOOR_DONE = { next: "done", code: "K7MP-3XQR", back: "http://127.0.0.1:5123/account/linked?link=x&code=y" };
const DOOR_MAIL = "ada@example.com";
const no = (status, code, error) => ({ status, json: { error, code } });
const tap = (id) => (page) => page.click("#" + id);
const type = (id, text, enter) => async (page) => { await page.fill("#" + id, text); if (enter) await page.press("#" + id, "Enter"); };
const tapJoin = (page) => page.click("section:not([hidden]) [data-join]");
const signUp = [tap("new-password"), type("nuser", "ada"), type("nsecret", "correct horse battery", true), (page) => page.waitForSelector("#qr svg")];
// name: [what /v1/link/open says beside DOOR (a function of status and json: it refuses), what is done on the page,
// {action: another answer}, "light": in the light theme only]
const DOOR_VIEWS = {
  ways: [{}, []],
  "ways-logo": [{ logo: "/account/google-logo" }, [(page) => page.waitForFunction(() => document.getElementById("logo").naturalWidth > 0)]],
  "ways-error": [{ error: "Google didn't confirm who you are. Try again, or sign in another way." }, [], {}, "light"],
  join: [{}, [tapJoin]],
  "ways-mail": [{ google: false }, []],
  "join-mail": [{ google: false }, [tapJoin]],
  "join-full": [{ signup: "full" }, [tapJoin], {}, "light"],
  "join-closed": [{ signup: "closed" }, [tapJoin], {}, "light"],
  other: [{}, [tap("to-other")]],
  "passkey-refused": [{}, [tap("to-other"), tap("passkey")], {}, "light"],
  code: [{ next: "code", address: DOOR_MAIL }, []],
  "code-wrong": [{ next: "code", address: DOOR_MAIL }, [type("digits", "123456", true)]],
  create: [{ next: "create", address: DOOR_MAIL }, []],
  done: [DOOR_DONE, []],
  "done-fallback": [DOOR_DONE, [(page) => page.waitForSelector("#fallback:not([hidden])", { timeout: 9000 })]],
  "done-typed": [{ ...DOOR_DONE, back: "" }, [], {}, "light"],
  start: [DOOR_BARE, []],
  password: [{ ...DOOR_BARE, passkey: true }, [tap("to-password")]],
  "password-otp": [DOOR_BARE, [tap("to-password"), type("user", "ada"), type("secret", "correct horse battery", true)]],
  "password-wrong": [DOOR_BARE, [tap("to-password"), type("user", "ada"), type("secret", "correct horse battery", true), type("otp", "123456", true)], {}, "light"],
  invite: [DOOR_BARE, [tap("join")]],
  "invite-wrong": [DOOR_BARE, [tap("join"), type("ticket", "ABCD-EFGH", true)], { invite: no(400, "invite", "That invitation isn't right, or it was already used.") }, "light"],
  new: [{ next: "new" }, []],
  newpass: [{ next: "new" }, [tap("new-password")]],
  totp: [{ next: "new" }, signUp],
  add: [{ mode: "add" }, []],
  "add-other": [{ mode: "add" }, [tap("to-other")]],
  confirm: [{ mode: "confirm" }, []],
  failed: [{ next: "failed", error: "That way to sign in was removed or changed meanwhile." }, [], {}, "light"],
  "stop-gone": [no(410, "gone", "This page ran out. Go back to ALICE and start again."), []],
  "stop-tries": [{ next: "code", address: DOOR_MAIL }, [type("digits", "123456", true)], { "email/code": no(410, "tries", "Too many wrong codes. Go back to ALICE and start again.") }],
  "stop-full": [{ next: "create", address: DOOR_MAIL }, [tap("create")], { create: no(403, "full", "There is no room for new accounts right now. ALICE on your computer works without one.") }],
  "stop-elsewhere": [no(403, "elsewhere", ""), [], {}, "light"],
};
async function signInPage() {
  const origin = new URL(cloudBase).origin;
  const qr = await (await fetch(`${origin}/__qr`)).json();
  const usual = {  // what the page's own actions get when a view says nothing else
    totp: { status: 200, json: { text: "JBSW Y3DP EHPK 3PXP", uri: "", modules: qr.modules } },
    passkey: { status: 200, json: { publicKey: { challenge: "AAAA", rpId: "127.0.0.1", allowCredentials: [], userVerification: "required" } } },
    picked: { status: 200, json: { picked: false } },
    password: no(401, "", "Sign-in failed. Check the name, password and code, or try again later."),
  };
  for (const [size, viewport, more] of [["wide", { width: 1280, height: 800 }, {}], ["phone", { width: 390, height: 844 }, { isMobile: true, hasTouch: true, deviceScaleFactor: 2 }]]) {
    for (const lang of ["en", "tr"]) for (const theme of THEMES) {
      const ctx = await browser.newContext({ viewport, ...more, locale: lang === "tr" ? "tr-TR" : "en-US", colorScheme: theme, reducedMotion: "reduce", bypassCSP: true });
      const page = await ctx.newPage();
      const tag = `signin-${size}-${lang}-${theme}`;
      page.on("pageerror", (e) => errors.push(`${tag}: ${e.message}`));
      let open = {}, answers = {};
      await page.route("**/v1/link/**", (r) => {
        const action = r.request().url().split("/v1/link/")[1];
        if (action === "open") return r.fulfill(open.status ? open : { json: { ...DOOR, ...open } });
        return r.fulfill(answers[action] || usual[action] || no(400, "code", "That code isn't right."));
      });
      await page.route("**/account/linked*", (r) => r.fulfill({ status: 204, body: "" }));  // the page stays, so it can be seen
      await ctx.addInitScript(() => {  // nobody answers the browser's own passkey window here
        if (window.PublicKeyCredential) navigator.credentials.get = async () => { throw new DOMException("no", "NotAllowedError"); };
      });
      for (const [name, [differs, steps, said = {}, how = ""]] of Object.entries(DOOR_VIEWS)) {
        if (how === "light" && theme !== "light") continue;
        open = differs;
        answers = said;
        try {
          await page.goto("about:blank");
          await page.goto(`${origin}/account#shots`, { waitUntil: "load" });
          await page.waitForSelector("section:not([hidden])", { state: "attached", timeout: 10000 });
          for (const step of steps) { await step(page); await page.waitForTimeout(150); }
          await page.waitForTimeout(350);
          const wrong = await page.evaluate(() => {
            const bad = [];
            if (document.documentElement.scrollWidth > innerWidth) bad.push("wider than the screen");
            if (document.querySelectorAll("section:not([hidden])").length !== 1) bad.push("not one view");
            for (const b of document.querySelectorAll("main button, main input, main a")) if (b.offsetParent && b.getBoundingClientRect().height < 43.5) bad.push(`small: ${b.id || b.textContent}`);
            return bad;
          });
          if (wrong.length) errors.push(`${tag} ${name}: ${wrong.join(", ")}`);
          await page.screenshot({ path: join(out, `${tag}-${name}.jpg`), type: "jpeg", quality: 76, fullPage: true });
        } catch (e) { errors.push(`${tag} ${name}: ${e.message}`); }
      }
      if (lang === "en" && theme === "light") {
        await page.goto(`${origin}/privacy`, { waitUntil: "load" });
        await page.screenshot({ path: join(out, `${tag}-privacy.jpg`), type: "jpeg", quality: 76, fullPage: true });
      }
      await ctx.close();
    }
  }
}
// ALICE Live (#1538): the computer-control bar in its own window, over a stand-in desktop, light and dark. Each state is
// drawn through the page's own event handlers (window.LIVE), as the event stream would draw it.
const LONG_ANSWER = "Here is what is on your calendar tomorrow:\n\n* **09:30** Stand-up with the team\n* **11:00** Dentist, Tunalı Hilmi Caddesi\n* **14:00** Call with Selin about the budget\n* **16:30** Pick up the package\n\nThe dentist and the call are an hour apart from each other, so you have time for lunch in between. Shall I set a reminder for the package?";
const LIVE_SCENES = {
  idle: [],
  menu: [["menu"]],
  acting: [["user"], ["busy", true], ["tool", "t1", "Opened Mail"], ["end", "t1"], ["tool", "t2", "Clicked New message"], ["end", "t2"],
    ["tool", "t3", "Typing the address: selin@example.com"]],
  asking: [["user"], ["busy", true], ["tool", "t1", "Wrote the message"], ["end", "t1"], ["tool", "t2", "Pressing Send"],
    ["ask", "Click Send in Mail: the message goes to selin@example.com"]],
  paused: [["user"], ["busy", true], ["tool", "t1", "Opened Settings"], ["end", "t1"], ["tool", "t2", "Scrolling to Display"],
    ["paused"]],
  taken: [["user"], ["busy", true], ["tool", "t1", "Opened Settings"], ["end", "t1"], ["tool", "t2", "Scrolling to Display"],
    ["taken"], ["busy", false]],
  preview: [["mode", "dry_run"], ["user"], ["busy", true], ["tool", "t1", "Planning the steps"],
    ["plan", "Open Spotify\nSearch for \"lofi\"\nPlay the first playlist"], ["busy", false]],
  done: [["user"], ["busy", true], ["tool", "t1", "Opened the Downloads folder"], ["end", "t1"], ["tool", "t2", "Sorted the files by date"],
    ["end", "t2"], ["reply", "Your three newest downloads are **report.pdf**, **photo.jpg** and **setup.exe**."], ["busy", false]],
  // a talk: what was said before above what is said now, and one sentence over two steps
  talk: [["user", "2048'i aç ve oyna"], ["busy", true], ["says", "Açtım, tahta hazır. Köşeyi doldurarak başlıyorum."], ["busy", false],
    ["user", "Kaç puan oldu?"], ["busy", true], ["says", "Şu an **1.284**. En büyük taş 128."], ["busy", false],
    ["user", "Güzel, ikişer hamle yaparak devam et"], ["busy", true], ["says", "Dizilim fena değil. Aşağı ve sağa"], ["tool", "t1", "Pressing the down arrow"],
    ["end", "t1"], ["says", "yaparak taşları köşeye sıkıştırıyorum."], ["tool", "t2", "Pressing the right arrow"]],
  background: [["mode", "background"], ["user"], ["busy", true], ["tool", "t1", "Renaming 24 photos in Pictures\\Trip"]],
  listening: [["listen"]],
  // #1555: what the bar heard so far, while the user is still talking
  "listening-stream": [["listen"], ["partial", "open YouTube and find the OpenAI GPT"]],
  // #1560: ask before each step, on in the menu and asking about a step
  "menu-step": [["confirm"], ["menu"]],
  step: [["confirm"], ["user"], ["busy", true], ["tool", "t1", "Opened Mail"], ["end", "t1"],
    ["askstep", "click “Send” (reflex)"]],
  // #1562: the user's own commands
  commands: [["commands"]],
  // #1558: the window attached to the next message
  attached: [["attach"]],
  // #1588: only the text selected in it, or a part of the screen
  selection: [["attach", "selection"]],
  area: [["attach", "area"]],
  // #1726: files dropped on the bar, one still going up; one alone; and files held over it
  files: [["files", 5]],
  file: [["files", 1]],
  drop: [["drop"]],
  // #1559: what Live sends and keeps, as the first start shows it
  privacy: [["privacy"]],
  privacyone: [["privacy", "one"]],
  ear: [["ear"]],
  hearing: [["ear"], ["hearing", "merhaba, alışveriş listesini"]],
  earacting: [["ear"], ["user"], ["busy", true], ["tool", "t1", "Clicked the second video"]],
  // the answer is long; the microphone gives nothing; a job ended with an error; ALICE herself is gone
  long: [["user"], ["busy", true], ["reply", LONG_ANSWER], ["busy", false]],
  micnote: [["micnote"]],
  error: [["user"], ["busy", true], ["error", "Gemini Live couldn't be reached: the connection was refused"], ["busy", false]],
  gone: [["gone"]],
  // stopped by the user; a permission with several answers; words written over what she would say
  stopped: [["user", "Sort my downloads"], ["busy", true], ["tool", "t1", "Opening the Downloads folder"], ["stopped"], ["busy", false]],
  choice: [["user", "Clean up the folder"], ["busy", true], ["choice", "Which files may go?", ["Everything older than a year", "Only the installers", "Nothing"]]],
  typing: [["typed", "Open my calendar and move the dentist to Friday"]],
};
async function liveShots() {
  const ctx = await browser.newContext({ viewport: { width: 400, height: 640 }, deviceScaleFactor: 1.5, reducedMotion: "reduce", bypassCSP: true });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`live: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") errors.push(`live console: ${m.text()}`); });
  // the bar asks for its state every few seconds and takes the theme from it, so the state says the theme being shot
  let shot = "light";
  await page.route("**/api/live/state*", async (r) => {
    try { const res = await r.fetch(); await r.fulfill({ response: res, json: { ...(await res.json()), theme: shot } }); }
    catch (e) { await r.abort().catch(() => {}); }
  });
  await page.goto(`${base}/live?t=${token}&win=1`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => window.LIVE && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForTimeout(800);
  // English first, then Turkish (the owner's language): the page's own catalog, applied over the English it opened with
  for (const [lang, theme] of [["en", "light"], ["en", "dark"], ["tr", "light"], ["tr", "dark"]]) {
    if (lang === "tr" && !(await page.evaluate(() => window.ALICE_CATALOG && window.ALICE_CATALOG.Drive))) {
      await page.evaluate(async () => {
        await new Promise((ok, bad) => { const sc = document.createElement("script"); sc.src = "/static/i18n/tr.js"; sc.onload = ok; sc.onerror = bad; document.head.append(sc); });
        const cat = window.ALICE_CATALOG || {};
        window._ = (t, v) => { const o = cat[t] || t; return v ? o.replace(/\{(\w+)\}/g, (m, k) => (k in v ? String(v[k]) : m)) : o; };
        i18nApply();
      });
    }
    shot = theme;
    const tag = lang === "en" ? theme : `${lang}-${theme}`;
    for (const [name, steps] of Object.entries(LIVE_SCENES)) {
      try {
        await page.evaluate(([th, steps]) => {
          // a stand-in desktop behind the transparent window: a wallpaper and a window, to see the bar over them
          document.documentElement.style.background = th === "dark"
            ? "radial-gradient(60% 80% at 20% 10%, #3b4a6b, transparent), linear-gradient(160deg, #1c2233, #2d2238 60%, #3a2b26)"
            : "radial-gradient(60% 80% at 20% 10%, #b9cdf0, transparent), linear-gradient(160deg, #d9e4f5, #ecd9e6 60%, #f4e1cf)";
          const { handlers: h, live: L, draw } = window.LIVE;
          Object.assign(L, { mode: "drive", phase: "idle", busy: false, taken: false, paused: false, steps: [], reply: "", you: "", lead: "", piece: "", replyErr: false,
            ask: null, choice: null, plan: null, cardHidden: false, listening: false, ear: false, gone: false, note: "", micNote: null, one: true, oneKey: true, hears: { state: "", said: "" }, halted: false, takenSeen: false, replyStays: false, confirmEach: false, privacyOpen: false, privacy: null, attached: null, files: [], dropping: false, commands: null, partial: "",
            allowed: { drive: true, guide: true, dry_run: true, background: true } });
          openMenu(false);
          document.getElementById("q").value = "";
          document.getElementById("shell").dataset.drop = "false";
          document.getElementById("files").replaceChildren();
          document.getElementById("live").style.removeProperty("--lv-level");
          for (const [k, a, b] of steps) {
            if (k === "menu") openMenu(true);
            else if (k === "mode") L.mode = a;
            else if (k === "user") h.user({ text: a });
            else if (k === "says") { h.stream_start({}); h.delta({ text: a }); }
            else if (k === "busy") { L.busy = a; if (!a) { for (const s of L.steps) if (s.state === "now") s.state = L.taken ? "stop" : "done"; if (L.phase !== "preview" && !L.taken) L.phase = "done"; } else if (L.phase === "idle") L.phase = "thinking"; }
            else if (k === "tool") h.tool_start({ id: a, name: "computer", summary: b });
            else if (k === "end") h.tool_end({ id: a, name: "computer", is_error: false });
            else if (k === "ask") h.permission({ id: "p1", name: "safety_gate", summary: a, seconds: 10, pill: true });
            else if (k === "askstep") h.permission({ id: "p2", name: "safety_gate", summary: a, seconds: 30, pill: true, step: true });
            else if (k === "confirm") L.confirmEach = true;
            else if (k === "partial") L.partial = a;
            else if (k === "commands") L.commands = [
              { name: "morning", description: "Start my morning", phrases: ["good morning", "günaydın rutini"] },
              { name: "standup", description: "Write today's standup from my commits", phrases: ["standup"] },
              { name: "review", description: "Review the changes in this project", phrases: [] }];
            else if (k === "attach") {  // a stand-in picture: a small window drawn on a canvas
              const c = document.createElement("canvas");
              c.width = 360; c.height = 240;
              const g = c.getContext("2d");
              g.fillStyle = "#f4f6fa"; g.fillRect(0, 0, 360, 240);
              g.fillStyle = "#3b82f6"; g.fillRect(0, 0, 360, 34);
              g.fillStyle = "#d6dbe4"; for (let i = 0; i < 5; i++) g.fillRect(20, 54 + i * 34, 220 + (i % 2) * 80, 16);
              L.attached = a === "selection" ? { kind: "selection", title: "Command Prompt", app: "cmd.exe", image: "",
                text: "ERROR 1045 (28000): Access denied for user 'root'@'localhost' (using password: YES)\nCheck the user name and the password." }
              : a === "area" ? { kind: "area", title: "", app: "", image: c.toDataURL("image/png").split(",")[1], text: "", w: 412, h: 268 }
              : { title: "Invoice 2026-118.pdf - Adobe Acrobat", app: "Acrobat.exe",
                image: c.toDataURL("image/png").split(",")[1], text: "x".repeat(1840) };
            }
            else if (k === "files") {
              const c = document.createElement("canvas");
              c.width = c.height = 80;
              const g = c.getContext("2d");
              g.fillStyle = "#7fb4e6"; g.fillRect(0, 0, 80, 80); g.fillStyle = "#3f7d4a"; g.fillRect(0, 50, 80, 30);
              L.files = [{ name: "Kira sözleşmesi 2026.pdf", size: 2418000 }, { name: "Bütçe.xlsx", size: 48200 },
                { name: "tatil.jpg", size: 3120000, image: c.toDataURL("image/png").split(",")[1] },
                { name: "Toplantı kaydı, uzun adı olan bir ses dosyası.m4a", size: 41000000, sent: 17000000, up: {} },
                { name: "proje.zip", size: 128000000 }].slice(0, a);
              document.getElementById("files").replaceChildren(...L.files.map((f) => attachChip(f, () => {})));
            }
            else if (k === "drop") { L.dropping = true; document.getElementById("shell").dataset.drop = "true"; }
            else if (k === "privacy") {
              L.privacy = { models: ["chatgpt:gpt-6.3-astra"], vision: "", speech: ["Groq", "local"], seen: false,
                permissions: [{ name: "uia", label: "UI Automation", status: "ok", detail: "available", fix: "" },
                  { name: "microphone", label: "Microphone", status: "missing", detail: "blocked for desktop apps",
                    fix: "Settings > Privacy & security > Microphone > Let desktop apps access your microphone" }] };
              // the one live model on (#1590)
              if (a === "one") L.privacy.one_model = { on: true, key: true, provider: "Google Gemini", model: "gemini-live-1" };
              L.privacyOpen = true;
            }
            else if (k === "taken") { L.taken = true; L.phase = "taken"; }
            else if (k === "paused") { L.taken = true; L.paused = true; L.phase = "taken"; }
            else if (k === "plan") h.tool_end({ id: "t1", name: "reflex", card: { kind: "next_step", recap: "Preview, nothing was done:\n" + a.split("\n").map((l, i) => `${i + 1}. ${l}`).join("\n"), options: ["Run live", "Cancel"] } });
            else if (k === "reply") h.stream_end({ text: a });
            else if (k === "hearing") L.hears = { state: "hearing", said: a };
            else if (k === "error") h.info({ level: "err", text: a });
            else if (k === "gone") L.gone = true;
            else if (k === "stopped") L.halted = true;
            else if (k === "typed") document.getElementById("q").value = a;
            else if (k === "choice") h.ask_choice({ id: "c1", question: a, options: b });
            else if (k === "micnote") L.micNote = { title: "No sound from Microphone (Realtek(R) Audio)", text: "Check that it isn't muted and that it is the input chosen in Windows' sound settings." };
            else if (k === "ear") { L.ear = L.listening = true; L.phase = "listening"; }
            else if (k === "listen") { L.listening = true; L.phase = "listening"; document.getElementById("live").style.setProperty("--lv-level", "0.6"); }
            draw();
          }
          draw();
        }, [theme, steps]);
        await page.waitForTimeout(350);
        await page.screenshot({ path: join(out, `live-${tag}-${name}.jpg`), type: "jpeg", quality: 82 });
      } catch (e) { errors.push(`live ${tag} ${name}: ${e.message}`); }
    }
  }
  await ctx.close();
}
// The question on the Memory page when very many notes are about to be deleted at once (alice/sync/memory.py), on both pages.
async function memoryAsked() {
  const now = Date.now() / 1000;
  const notes = ["people/Ada.md", "people/Bob.md", "projects/Greenhouse.md", "Shopping.md"].map((path, i) => ({ path, size: 90, mtime: now - 3600 * i }));
  for (const [name, more, open] of [
    ["desktop", { viewport: { width: 1440, height: 900 } }, () => showKasa()],
    ["phone", { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true }, () => show("mem")]]) {
    const ctx = await browser.newContext({ ...more, reducedMotion: "reduce", bypassCSP: true });
    const page = await ctx.newPage();
    page.on("pageerror", (e) => errors.push(`memory ${name}: ${e.message}`));
    await page.route("**/api/kasa/tree*", (r) => r.fulfill({ json: { ok: true, vault: "", notes, asked: { id: "x", n: 48 } } }));
    await page.route("**/api/kasa/note?*", (r) => r.fulfill({ json: { ok: true, path: notes[0].path, content: "# Ada\n\nLikes tea without sugar.", sha256: "0", backlinks: [], outgoing: [] } }));
    let said = null;
    await page.route("**/api/kasa/asked", (r) => { said = r.request().postDataJSON(); return r.fulfill({ json: { ok: true } }); });
    await page.goto(name === "desktop" ? `${base}/?desktop&t=${token}` : `${base}/m?t=${token}`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction((n) => document.readyState === "complete" && (n === "desktop" ? typeof showKasa === "function" : !!document.getElementById("v-mem")), name, { timeout: 30000 });
    await page.waitForTimeout(1200);
    await page.evaluate(open);
    const box = page.locator(name === "desktop" ? ".kasa-asked" : ".mk-asked");
    await box.waitFor({ timeout: 10000 }).catch(() => errors.push(`memory ${name}: the question does not show`));
    for (const theme of THEMES) {
      await setTheme(page, theme);
      await page.waitForTimeout(300);
      await page.screenshot({ path: join(out, `${name}-memory-asked-${theme}.jpg`), type: "jpeg", quality: 80 });
    }
    await box.locator("button").first().click({ timeout: 5000 }).catch(() => {});
    await page.waitForTimeout(500);
    if (!said || said.keep !== true || said.id !== "x" || await box.count()) errors.push(`memory ${name}: "Keep them" was not said, or the question stayed`);
    await ctx.close();
  }
}
async function wzLoadForShot(page) {
  await page.evaluate(async () => { await wzLoad(); openWizard(4); });
  await page.waitForTimeout(500);
}

try {
  // "account", "cloud", "memory", "live", "layers", "desktop", "phone", or some of them with commas: just those pictures (a quick run)
  const only = (process.env.SHOTS_ONLY || "").split(",").filter(Boolean), want = (group) => !only.length || only.includes(group);
  if (want("layers")) { try { await settingsLayers(); } catch (e) { errors.push(`settings layers: ${e.message}`); } }
  if (want("layers")) await layerChecks({ browser, base, token, bundle, out, errors, setTheme });
  if (want("desktop")) { try { await desktopShots(browser, url, out, errors, setTheme); } catch (e) { errors.push(`desktop: ${e.message}`); } }
  if (want("phone")) { try { await phoneShots(browser, url, out, errors, setTheme); } catch (e) { errors.push(`phone: ${e.message}`); } }
  if (want("live")) { try { await liveShots(); } catch (e) { errors.push(`live: ${e.message}`); } }
  if (!only.length) {
    try { await desktop(); } catch (e) { errors.push(`desktop: ${e.message}`); }
    try { await phone(); } catch (e) { errors.push(`phone: ${e.message}`); }
  }
  if (want("memory")) { try { await memoryAsked(); } catch (e) { errors.push(`memory: ${e.message}`); } }
  if (want("account")) {
    try { await accountShots(); } catch (e) { errors.push(`desktop account: ${e.message}`); }
    if (cloudBase) { try { await signInPage(); } catch (e) { errors.push(`sign-in page: ${e.message}`); } }
  }
  if (bundle && cloudBase && (want("cloud") || only.some((g) => g === "live" || g === "layers"))) { try { await phoneCloud(); } catch (e) { errors.push(`phone cloud: ${e.message}`); } }
  if (bundle && cloudBase && (want("cloud") || only.some((g) => g === "live" || g === "layers"))) { try { await desktopCloud(); } catch (e) { errors.push(`desktop cloud: ${e.message}`); } }
} finally {
  await browser.close();
  writeFileSync(join(out, "errors.txt"), errors.join("\n") + "\n");
  console.log(errors.length ? errors.join("\n") : "no page errors");
  if (errors.length) process.exitCode = 1;
}
