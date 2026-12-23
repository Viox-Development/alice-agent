// Pictures of the real desktop app and of the real web version of it, page by page, for putting side by side
// (scripts/ui_compare_sheets.py does that, and counts the pixels that differ).
//
//   python scripts/web_app/run.py > start.json          (or: python scripts/ui_compare_demo.py --serve > start.json)
//   node scripts/ui_compare.mjs start.json out/         → out/raw/*.png, out/pages.json, out/report.txt
//
// start.json is one line: {"url", "cookie": {"name", "value"}, "desktop_url"}. url is the web version (its session is the
// cookie), desktop_url the ordinary app with the same data. SHOTS_PAGES: only the pages with one of these words in their
// id. SHOTS_LANG: the browser's own language. Which pages there are and how each one is opened: ui_compare_pages.mjs.
//
// Nothing is answered or changed on the way and the page's Content-Security-Policy stays on: what is seen here is what a
// person gets. That is also why this file never uses page.waitForFunction (its polling evaluates text, which the policy
// refuses, #1173) and looks for itself instead. A page that can't be opened as described gets no picture: the log says
// "MISSING", which side, which page and which selector, and the run ends with exit code 1.
import { chromium } from "playwright-core";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { ACTIONS, Complaints, plain, plan, stops } from "./ui_compare_pages.mjs";

const [startFile, out = "ui-compare"] = process.argv.slice(2);
if (!startFile) { console.error("usage: node scripts/ui_compare.mjs START.json [outdir]"); process.exit(2); }
const start = JSON.parse(readFileSync(startFile, "utf8").trim().split("\n").filter((l) => l.startsWith("{")).pop());
const raw = join(out, "raw");
mkdirSync(raw, { recursive: true });
const TURKISH = (process.env.SHOTS_LANG || "tr") === "tr";
const WAIT = 12000;
const DEVICES = {
  desktop: { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 },
  phone: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true,
    userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36" },
};
class Missing extends Error {}
const complaints = new Complaints();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function until(test, ms, what) {
  const end = Date.now() + ms;
  for (;;) {
    let ok = false;
    try { ok = await test(); } catch { /* the page is on its way to another address */ }
    if (ok) return;
    if (Date.now() > end) throw new Missing(what);
    await sleep(120);
  }
}
const seen = (page, sel) => page.evaluate((s) => [...document.querySelectorAll(s)].some((n) => n.getClientRects().length && getComputedStyle(n).visibility !== "hidden"), sel);
const there = (page, sel) => page.evaluate((s) => !!document.querySelector(s), sel);

// The web version's session. A name that starts with __Host- is only taken when it is Secure, has the path / and no
// domain, which Playwright's own call can't always say; the browser's own command can.
async function signIn(ctx, page, url, cookie) {
  if (!cookie || !cookie.name) return;
  const u = new URL(url), secure = u.protocol === "https:" || /^__(Host|Secure)-/.test(cookie.name);
  const held = async () => (await ctx.cookies()).some((c) => c.name === cookie.name);
  const cdp = await ctx.newCDPSession(page);
  for (const at of [u.origin, `https://${u.host}`]) {
    await cdp.send("Network.setCookie", { name: cookie.name, value: cookie.value, url: at + "/", path: "/", secure, httpOnly: true, sameSite: "Strict" }).catch(() => {});
    if (await held()) break;
  }
  await cdp.detach();
  if (!(await held())) throw new Error("the browser did not take the web version's session cookie");
}

class Side {
  constructor(name, device, theme) { Object.assign(this, { name, device, theme, at: "start", busy: new Set(), kept: null, fails: 0, dead: "", shooting: false, broken: true }); }

  async open(browser) {
    this.url = this.name === "web" ? start.url : start.desktop_url;
    this.ctx = await browser.newContext({ ...DEVICES[this.device], colorScheme: this.theme, reducedMotion: "reduce", ignoreHTTPSErrors: true,
      locale: TURKISH ? "tr-TR" : "en-US", timezoneId: "Europe/Istanbul" });
    const page = this.page = await this.ctx.newPage();
    const say = (kind, text) => complaints.add(this.name, kind, text, `${this.at}`);
    // the screenshot itself may put a style into the page: what the policy says of that is not the page's doing
    // somebody who was here before: the setup of a first visit (wizard.js) doesn't stand over the pages
    await this.ctx.addInitScript(() => { try { localStorage.setItem("alice.wizard", "1"); } catch { /* a page without an origin */ } });
    await this.ctx.addInitScript(() => document.addEventListener("securitypolicyviolation", (e) =>
      console.debug(`[csp] ${e.effectiveDirective} refused ${e.blockedURI || "inline"} (${e.sourceFile || document.location.pathname}:${e.lineNumber})`)));
    page.on("console", (m) => {
      const text = m.text();
      if (text.startsWith("[csp] ")) { if (!(this.shooting && /style-src\S* refused inline/.test(text))) say("csp", text.slice(6)); }
      else if (m.type() === "error" && !/Content Security Policy|Failed to load resource/.test(text)) say("console", text);
    });
    page.on("pageerror", (e) => say("page error", e.message));
    const quiet = (r) => ["eventsource", "websocket"].includes(r.resourceType());
    page.on("request", (r) => { if (!quiet(r)) this.busy.add(r); });
    page.on("requestfinished", (r) => this.busy.delete(r));
    page.on("requestfailed", (r) => {
      this.busy.delete(r);
      const why = (r.failure() || {}).errorText || "";
      if (why !== "net::ERR_ABORTED") say("request", `${r.method()} ${new URL(r.url()).pathname} ${why}`);
    });
    page.on("response", (r) => { if (r.status() >= 400) say("request", `${r.request().method()} ${new URL(r.url()).pathname} ${r.status()}`); });
    if (this.name === "web") await signIn(this.ctx, page, this.url, start.cookie);
    // The app's phone page gets its events by the cookie of the phone's own server (alice/app/phone.py), which isn't here
    else if (this.device === "phone") {
      const key = new URL(this.url).searchParams.get("t");
      await page.route((u) => u.pathname === "/api/events" && !u.searchParams.has("t"), (r) => r.continue({ url: `${r.request().url()}?t=${key}` }));
    }
  }

  // The page as it is when it has just been opened, whatever the one before left behind.
  async fresh() {
    const { page } = this;
    if (this.kept) {
      await page.evaluate((kept) => { localStorage.clear(); sessionStorage.clear(); for (const [k, v] of Object.entries(kept)) localStorage.setItem(k, v); }, this.kept).catch(() => {});
    }
    this.busy.clear();
    // the phone's address sends itself on to /m while it loads (mode.js)
    await page.goto(this.url, { waitUntil: "commit", timeout: 30000 }).catch((e) => { if (!/interrupted by another navigation/.test(e.message)) throw e; });
    const main = this.device === "phone" ? ["show", "sxPhoneOpen", "openSettings"] : ["showSettings", "openWizard", "showKasa", "openFind"];
    await until(() => page.evaluate((names) => document.readyState === "complete" && names.every((n) => typeof window[n] === "function"), main), 30000, "")
      .catch(async () => { throw new Missing(`the page did not start: ${plain(page.url())} shows ${plain(await page.title().catch(() => ""))}`); });
    await this.settle();
    if (!this.kept) this.kept = await page.evaluate(() => ({ ...localStorage }));
    const mode = await page.evaluate(() => document.documentElement.dataset.mode);
    if (mode !== this.theme) throw new Missing(`the page is ${mode}, not ${this.theme}`);
  }

  // No request on its way (a slow one is not waited for longer than this) and the fonts there.
  async settle(ms = 4000) {
    const end = Date.now() + ms;
    for (let calm = 0; calm < 3 && Date.now() < end; await sleep(100)) calm = this.busy.size ? 0 : calm + 1;
    await this.page.evaluate(async () => { await document.fonts.ready; });
  }

  async step([kind, ...args]) {
    const { page } = this, [sel] = args;
    if (kind === "wait") return until(() => seen(page, sel), WAIT, sel);
    if (kind === "clickIf" && !(await seen(page, sel))) return;
    if (kind === "click" || kind === "clickIf") {
      await until(() => seen(page, sel), WAIT, sel);
      try { await page.locator(`${sel} >> visible=true`).first().click({ timeout: 5000 }); }
      catch (e) { throw new Missing(`${sel} can't be pressed: ${plain(e.message.split("\n")[0])}`); }
      return;
    }
    if (kind === "key") return page.keyboard.press(sel);
    if (kind === "call" || kind === "start") {
      const why = await page.evaluate(async ([name, wait, rest]) => {
        if (typeof window[name] !== "function") return `${name}()`;
        const r = window[name](...rest);
        if (wait) await Promise.race([r, new Promise((x) => setTimeout(x, 10000))]);
        return "";
      }, [args[0], kind === "call", args.slice(1)]);
      if (why) throw new Missing(why);
      return;
    }
    if (kind === "do") {
      const why = await page.evaluate(ACTIONS[args[0]]);
      if (why) throw new Missing(why);
      return;
    }
    if (kind === "find") {
      const [list, needs, back] = args;
      for (let i = 0; i < 8; i++) {
        for (const s of back) await this.step(s);
        await until(() => seen(page, list), WAIT, list);
        const rows = page.locator(`${list} >> visible=true`);
        if (i >= await rows.count()) break;
        await rows.nth(i).click({ timeout: 5000 });
        try { for (const n of needs) await until(() => seen(page, n), 2500, n); return; } catch { /* the next row */ }
      }
      throw new Missing(`no row of ${list} opens ${needs.join(" and ")}`);
    }
    if (kind === "frame") {
      const [frameSel, inside] = args;
      await until(() => there(page, frameSel), WAIT, frameSel);
      return until(async () => {
        const frame = await (await page.$(frameSel)).contentFrame();
        return !!frame && Promise.race([frame.evaluate((s) => document.readyState === "complete" && !!document.querySelector(s), inside), sleep(3000).then(() => false)]);
      }, WAIT, `${inside} in ${frameSel}: the page inside did not load`);
    }
    throw new Error(`no such step: ${kind}`);
  }

  // Shot again until two in a row are alike, so that nothing is caught half drawn.
  async still(file) {
    const { page } = this;
    let last = null;
    this.shooting = true;
    try {
      for (let i = 0; i < 8; i++) {
        const now = await page.screenshot({ type: "png", animations: "disabled" });
        if (last && now.equals(last)) { writeFileSync(join(raw, file), now); return true; }
        last = now;
        await sleep(200);
      }
      writeFileSync(join(raw, file), last);
      return false;
    } finally { await sleep(20); this.shooting = false; }
  }

  async take(p) {
    this.at = `${p.id} ${p.theme}`;
    if (this.dead) return { files: [], missing: this.dead };
    try {
      if (!p.stay || this.broken) await this.fresh();
      this.fails = 0;
      this.broken = false;  // from here on; before the first page it is true, so that one is always opened afresh
      for (const s of p.steps) await this.step(s);
      for (const sel of p.needs) await until(() => seen(this.page, sel), WAIT, sel);
      for (const sel of p.gone || []) await until(async () => !(await seen(this.page, sel)), WAIT, `${sel} is still there`);
      await this.settle(3000);
      const at = p.scroll ? await this.page.evaluate((s) => { const n = document.querySelector(s); return n && [n.scrollHeight, n.clientHeight]; }, p.scroll) : null;
      if (p.scroll && !at) throw new Missing(p.scroll);
      const files = [];
      let calm = true;
      for (const [i, y] of (at ? stops(...at, p.parts || 1) : [0]).entries()) {
        if (at) await this.page.evaluate(([s, top]) => { document.querySelector(s).scrollTop = top; }, [p.scroll, y]);
        const file = `${p.id}-${p.theme}-${this.name}-${i + 1}.png`;
        calm = (await this.still(file)) && calm;
        files.push(file);
      }
      return { files, still: calm, height: at ? at[0] : 0 };
    } catch (e) {
      this.broken = true;
      const missing = e instanceof Missing ? e.message : plain(String(e.message).split("\n")[0]);
      if (/^the page did not start/.test(missing) && ++this.fails > 1) this.dead = missing;  // it won't start for the others either
      return { files: [], missing };
    }
  }
}

const pages = plan((process.env.SHOTS_PAGES || "").split(",").map((w) => w.trim()).filter(Boolean));
if (!pages.length) { console.error("SHOTS_PAGES names no page"); process.exit(2); }
const browser = await chromium.launch({ channel: process.env.SHOTS_CHANNEL || "chrome" });
const done = [], missing = [], unsure = [];
try {
  let sides = [], group = "";
  for (const p of pages) {
    if (group !== `${p.device} ${p.theme}`) {
      group = `${p.device} ${p.theme}`;
      for (const s of sides) await s.ctx.close();
      sides = ["app", "web"].map((name) => new Side(name, p.device, p.theme));
      for (const s of sides) await s.open(browser);
    }
    const t0 = Date.now(), row = { id: p.id, title: p.title, device: p.device, theme: p.theme };
    for (const s of sides) {  // one after the other: the app and the web version may share what a press changes
      row[s.name] = await s.take(p);
      if (row[s.name].missing) missing.push(`MISSING ${s.name} ${p.id} (${p.theme}): ${row[s.name].missing}`);
      else if (!row[s.name].still) unsure.push(`MOVING ${s.name} ${p.id} (${p.theme}): it never stood still, a difference may be that`);
    }
    done.push(row);
    console.log(`${p.id} ${p.theme}: ${sides.map((s) => `${s.name} ${row[s.name].missing ? "MISSING" : row[s.name].files.length}`).join(", ")} (${((Date.now() - t0) / 1000).toFixed(1)} s)`);
  }
} finally {
  await browser.close();
  writeFileSync(join(out, "pages.json"), JSON.stringify(done, null, 1));
  const report = [...missing, ...unsure, `${complaints.rows.size} different complaints of the pages:`, ...complaints.lines()];
  writeFileSync(join(out, "report.txt"), report.join("\n") + "\n");
  console.log(report.join("\n"));
  if (missing.length || done.length < pages.length) process.exitCode = 1;
}
