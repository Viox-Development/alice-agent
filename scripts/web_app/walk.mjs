// ALICE Lumière on the web in real browsers, as a person goes through it, against scripts/web_app/run.py.
//
//   python scripts/web_app/run.py --https > start.json        (its top says what the machine needs for that)
//   node scripts/web_app/walk.mjs start.json out/ chrome      a new account with a passkey, and all of ALICE, on a wide
//                                                             screen; then once more on a phone's
//   node scripts/web_app/walk.mjs start.json out/ firefox     a shorter one with the account that is there already
//   node scripts/web_app/walk.mjs start.json out/ webkit      (also safari: macOS, through safaridriver, run.py without --https)
//
// Every step presses what is on the page and says "ok" or "BAD"; a step that fails leaves a picture and the next one goes
// on. out/: a picture of each part, and walk-<browser>.txt with the steps and with everything the pages complained about
// (console, errors, refusals of the Content-Security-Policy, requests that failed), each under the step it came in.
// It ends with exit code 1 when a step failed.
import { execFile, spawn } from "node:child_process";
import { createServer } from "node:http";
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { ACTIONS, plain } from "../ui_compare_pages.mjs";

const [startFile, out = "walk", who = "chrome"] = process.argv.slice(2);
if (!startFile) { console.error("usage: node scripts/web_app/walk.mjs START.json [outdir] [chrome|firefox|webkit|safari]"); process.exit(2); }
const start = JSON.parse(readFileSync(startFile, "utf8").split("\n").find((l) => l.startsWith("{")));
const TR = JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../../alice/locales/tr.json"), "utf8"));
let english = false;  // Safari speaks the machine's language, and the first page is sent in the browser's
const T = (text) => { if (!(text in TR)) throw new Error(`no Turkish for "${text}"`); return english ? text : TR[text]; };
const ORIGIN = new URL(start.url).origin, APP = ORIGIN + "/lumiere";
const pathOf = async (hand) => new URL(await hand.url()).pathname;
const WIDE = { width: 1440, height: 900 }, NARROW = { width: 390, height: 844 };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
mkdirSync(out, { recursive: true });

// ---------------------------------------------------------------------------------------------------- the report
const lines = [], said = new Map(), failed = [];
let at = "start", shots = 0;
const log = (text) => { lines.push(text); console.log(text); };
function complain(kind, text) {
  const key = `${kind}: ${plain(text).replace(/\s+/g, " ").slice(0, 400)}`;
  if (!said.has(key)) said.set(key, new Map());
  said.get(key).set(at, (said.get(key).get(at) || 0) + 1);
}
async function step(hand, name, act) {
  at = `${hand.name}, ${name}`;
  const t0 = Date.now();
  try {
    const more = await act();
    log(`ok   ${at}${more ? `  (${more})` : ""}  ${((Date.now() - t0) / 1000).toFixed(1)} s`);
    return true;
  } catch (e) {
    failed.push(at);
    log(`BAD  ${at}: ${plain(String(e.message || e)).split("\n").slice(0, 3).join(" ").slice(0, 500)}`);
    const there = await hand.js(() => `${location.pathname}: ${(document.body.innerText || "").replace(/\s+/g, " ").slice(-300)}`).catch(() => "");
    if (there) log(`     the page then: ${plain(there)}`);
    await picture(hand, `BAD-${name.replace(/[^a-z0-9]+/gi, "-").slice(0, 40)}`).catch(() => {});
    return false;
  }
}
const must = (yes, what) => { if (!yes) throw new Error(what); };
async function until(what, test, ms = 15000) {
  const end = Date.now() + ms;
  let last = "";
  for (;;) {
    try { const got = await test(); if (got) return got; } catch (e) { last = String(e.message || e).split("\n")[0]; }
    if (Date.now() > end) throw new Error(`waited for ${what}${last ? ` (${last})` : ""}`);
    await sleep(80);
  }
}

// ------------------------------------------------------------------------------ a browser, driven in one of two ways
// What runs in the page, for both: marks the first thing that can be seen, matches sel and says the words, for a real press.
const MARK = ([sel, words]) => {
  document.querySelectorAll("[data-walk]").forEach((n) => n.removeAttribute("data-walk"));
  const same = (s) => s.replace(/\s+/g, " ").trim();
  for (const n of document.querySelectorAll(sel)) {
    if (!n.getClientRects().length || getComputedStyle(n).visibility === "hidden" || n.disabled) continue;
    if (words && same(n.textContent) !== words && !same(n.textContent).startsWith(words)) continue;
    n.setAttribute("data-walk", "1");
    return true;
  }
  return false;
};
const SEEN = (sel) => [...document.querySelectorAll(sel)].some((n) => n.getClientRects().length && getComputedStyle(n).visibility !== "hidden");
const TEXT = (sel) => [...document.querySelectorAll(sel)].map((n) => n.innerText || n.textContent).join("\n");
const LISTEN = () => {
  if (window.walkHears) return;
  window.walkHears = true;
  window.walkSaid = [];
  document.addEventListener("securitypolicyviolation", (e) => {
    const text = `[csp] ${e.effectiveDirective} refused ${e.blockedURI || "inline"} (${e.sourceFile || location.pathname}:${e.lineNumber})`;
    window.walkSaid.push(text);
    console.debug(text);
  });
  addEventListener("error", (e) => window.walkSaid.push(`[error] ${e.message} (${e.filename}:${e.lineno})`));
  addEventListener("unhandledrejection", (e) => window.walkSaid.push(`[rejection] ${e.reason}`));
};

class Hand {
  async click(sel, words = "") {
    for (let n = 0; ; n++) {
      await until(`${sel}${words ? ` "${words}"` : ""}`, () => this.js(MARK, [sel, words]));
      // a list that is drawn again between the look and the press takes the mark with it
      try { return await this.press("[data-walk]"); } catch (e) { if (n > 2) throw e; }
    }
  }
  see(sel, ms) { return until(sel, () => this.js(SEEN, sel), ms); }
  gone(sel, ms) { return until(`the end of ${sel}`, async () => !(await this.js(SEEN, sel)), ms); }
  text(sel) { return this.js(TEXT, sel); }
}

class Played extends Hand {
  constructor(name, page) {
    super();
    Object.assign(this, { name, page });
    page.on("console", (m) => {
      const text = m.text();
      if (text.startsWith("[csp] ")) { if (!this.shooting) complain("csp", text.slice(6)); }
      else if (this.shooting && /style/.test(text)) return;
      else if (m.type() === "error" || (m.type() === "warning" && /policy|cookie/i.test(text))) complain(`console ${m.type()}`, text);
    });
    page.on("pageerror", (e) => complain("page error", e.message));
    page.on("requestfailed", (r) => complain("request", `${r.method()} ${r.url()} ${(r.failure() || {}).errorText || ""}`));
    page.on("response", (r) => { if (r.status() >= 400) complain("answer", `${r.request().method()} ${r.url()} ${r.status()}`); });
  }
  go(url) { return this.page.goto(url, { waitUntil: "load", timeout: 30000 }).catch((e) => { if (!/interrupted|aborted/i.test(e.message)) throw e; }); }
  async url() { return this.page.url(); }
  js(fn, arg) { return this.page.evaluate(fn, arg); }
  press(sel) { return this.page.locator(sel).first().click({ timeout: 2500 }); }
  async type(sel, text) { await this.see(sel); await this.page.locator(sel).first().click(); await this.page.keyboard.type(text, { delay: 8 }); }
  key(k) { return this.page.keyboard.press(k); }
  back() { return this.page.goBack({ waitUntil: "commit" }); }
  forward() { return this.page.goForward({ waitUntil: "commit" }); }
  async shot(file) {
    await this.page.bringToFront();  // what moves stands still in a tab behind another
    await sleep(250);
    this.shooting = true;  // the screenshot itself may put a style into the page: what the policy says of that isn't the page's doing
    try { await this.page.screenshot({ path: `${file}.jpg`, type: "jpeg", quality: 82 }); } finally { await sleep(30); this.shooting = false; }
  }
  // What the page inside a frame shows.
  async inside(sel) {
    const frame = await (await this.page.$(sel)).contentFrame();
    return frame.evaluate(() => document.body.innerText);
  }
}

// safaridriver, over WebDriver.
class Driven extends Hand {
  static async open(name) {
    const h = new Driven();
    h.name = name;
    h.proc = spawn("safaridriver", ["-p", "19515"], { stdio: "ignore" });
    const made = await until("safaridriver", () => h.ask("POST", "/session", { capabilities: { alwaysMatch: { browserName: "safari" } } }), 40000);
    h.base = `/session/${made.sessionId}`;
    log(`     ${name} ${made.capabilities.browserVersion}`);
    await h.ask("POST", `${h.base}/timeouts`, { script: 30000, pageLoad: 60000, implicit: 0 });
    return h;
  }
  async ask(method, path, body) {
    const said = await new Promise((ok, no) => {
      const curl = execFile("curl", ["-sS", "-X", method, "-H", "Content-Type: application/json", ...(body ? ["--data-binary", "@-"] : []),
        `http://127.0.0.1:19515${path}`], { maxBuffer: 1 << 28 }, (e, text) => (e ? no(e) : ok(text)));
      curl.stdin.end(body ? JSON.stringify(body) : "");
    });
    const { value } = JSON.parse(said);
    if (value && value.error) throw new Error(`${value.error}: ${value.message || ""}`);
    return value;
  }
  size(width, height) { return this.ask("POST", `${this.base}/window/rect`, { width, height }); }
  async js(fn, arg) {
    const r = await this.ask("POST", `${this.base}/execute/async`, { args: [arg === undefined ? null : arg],
      script: `const [arg, done] = arguments; Promise.resolve((${fn})(arg)).then((v) => done({ v }), (e) => done({ e: String(e) }));` });
    if (r && r.e) throw new Error(r.e);
    return r ? r.v : undefined;
  }
  async hear() {
    for (const text of await this.js(() => (window.walkSaid || []).splice(0)).catch(() => [])) complain("page", text);
    await this.js(LISTEN).catch(() => {});
  }
  async go(url) { await this.ask("POST", `${this.base}/url`, { url }); await this.hear(); }
  url() { return this.ask("GET", `${this.base}/url`); }
  async one(sel) { return Object.values(await this.ask("POST", `${this.base}/element`, { using: "css selector", value: sel }))[0]; }
  async press(sel) { await this.ask("POST", `${this.base}/element/${await this.one(sel)}/click`, {}); }
  async type(sel, text) { await this.see(sel); await this.press(sel).catch(() => {}); await this.ask("POST", `${this.base}/element/${await this.one(sel)}/value`, { text }); }
  key(k) {
    const value = { Enter: "\uE007", Escape: "\uE00C" }[k] || k;
    return this.ask("POST", `${this.base}/actions`, { actions: [{ type: "key", id: "k", actions: [{ type: "keyDown", value }, { type: "keyUp", value }] }] });
  }
  async shot(file) { await this.hear(); writeFileSync(`${file}.png`, Buffer.from(await this.ask("GET", `${this.base}/screenshot`), "base64")); }
  async inside(sel) {
    await this.ask("POST", `${this.base}/frame`, { id: { "element-6066-11e4-a52e-4f735466cecf": await this.one(sel) } });
    try { return await this.js(() => document.body.innerText); } finally { await this.ask("POST", `${this.base}/frame/parent`, {}); }
  }
  async close() { await this.ask("DELETE", this.base).catch(() => {}); this.proc.kill(); }
}

async function picture(hand, name) {
  await hand.js(() => Promise.race([document.fonts.ready.then(() => 1), new Promise((r) => setTimeout(r, 2000))])).catch(() => {});
  await sleep(450);  // what moves in has arrived
  const wide = await hand.js(() => { const n = document.scrollingElement; return n.scrollWidth - n.clientWidth; }).catch(() => 0);
  if (wide > 1) log(`     WIDE ${hand.name}, ${name}: the page is ${wide} px wider than the screen`);
  const file = `${hand.name}-${String(++shots).padStart(2, "0")}-${name}`;
  await hand.shot(join(out, file));
  log(`     ${file} at ${decodeURI(await hand.url().catch(() => "")).split("#")[0]}`);
}

// ---------------------------------------------------------------------------------------------------- the way in
const pane = (id, ms) => [`#v-${id}`, ms];
async function mailed(ask) {  // the code in the mail that ask() has sent
  const file = start.sign_in.codes;
  rmSync(file, { force: true });
  await ask();
  return until("the mail", () => (/\b(\d{6})\b/.exec(readFileSync(file, "utf8")) || [])[1]);
}
async function wayIn(hand, shoot) {  // from the web address to the account page's first view
  if (!(await hand.url()).endsWith("/lumiere/signin")) {
    await hand.go(ORIGIN + "/");  // the public site, its page about ALICE, and the door in it
    await hand.click("#to-lumiere");
    await hand.see("#open");
    must(await pathOf(hand) === "/lumiere", await hand.url());
    await shoot("introduction");
    await hand.click("#open");
  }
  await until("the way in", async () => await pathOf(hand) === "/lumiere/signin");
  await hand.see("form .at-btn");
  await shoot("way-in");
  await hand.click('input[name="own"]');
  await hand.click("form .at-btn");
  await hand.see(...pane("ways"));
  must(await pathOf(hand) === "/account/signin", await hand.url());
  await shoot("account-page");
}
async function address(hand, mail, shoot) {  // the address, and the code that was mailed to it
  const code = await mailed(async () => { await hand.type("#address", mail); await hand.click("#mail button"); await hand.see(...pane("code")); });
  await shoot("mailed-code");
  await hand.type("#digits", code);
  await hand.click("#code button");
}
async function home(hand, phone) {
  await until("ALICE's page", async () => (await pathOf(hand)).match(/^\/(lumiere(?!\/signin)|account(\/devices)?$)/) && hand.js((names) => document.readyState === "complete"
    && names.every((n) => typeof window[n] === "function"), phone ? ["show", "openWebAccount"] : ["showSettings", "openWizard", "showKasa"]), 40000);
  const lang = await hand.js(() => document.documentElement.lang);
  if ((lang === "en") !== english) { english = lang === "en"; log(`     the page is in ${lang}`); }
}
const none = async () => {};

// ---------------------------------------------------------------------------------------------------- in ALICE
const WIDE_CHAT = { field: "#input", send: "#sendBtn", list: "#messages", busy: "#app.busy" };
const PHONE_CHAT = { field: "#q", send: "#go", list: "#msgs", busy: '#face[data-state="run"], #face[data-state="think"]' };
/* Sends a message and watches the answer come: until its words are there and stay the same. */
async function talk(hand, chat, text, wait, ms = 60000) {
  const before = (await hand.text(chat.list)).length;
  await hand.type(chat.field, text);
  await hand.click(chat.send);
  const seen = new Set();
  await until(`"${wait}" in the answer`, async () => { const now = await hand.text(chat.list); seen.add(now.length); return now.slice(Math.max(0, before - 40)).includes(wait); }, ms);
  let calm = 0;
  for (let last = -1; calm < 6;) { const n = (await hand.text(chat.list)).length; seen.add(n); calm = n === last ? calm + 1 : 0; last = n; await sleep(100); }
  must(seen.size > 3, `it came at once, in ${seen.size} steps`);
  return `${seen.size} states of the page while it came`;
}
const rail = (hand, sec) => hand.click(`#rail [data-sec="${sec}"]`);
const PAGE = "Bana küçük bir web sayfası yapar mısın?", TEST = "test_dates.py kırılıyor, düzeltir misin?";
const talks = (hand, what) => (what === PAGE ? talk(hand, WIDE_CHAT, PAGE, "Hazır. Tek dosya") : talk(hand, WIDE_CHAT, TEST, "İki test de geçiyor"));

async function openPage(hand) {
  await rail(hand, "projects");
  await hand.see("#createKinds .pr-kind");
  await picture(hand, "prism");
  await hand.click('#createGrid .lu-made-f[title$=".html"] .lu-made-b');
  await hand.see("#dialog .pv-file iframe");
  const text = await until("the page's own words", () => hand.inside("#dialog .pv-file iframe"));
  await picture(hand, "prism-page");
  await hand.click("#dialog .pv-acts button:last-child");
  await hand.gone("#overlay");
  return `the page says "${text.split("\n")[0]}"`;
}
async function note(hand, title, body) {
  await rail(hand, "kasa");
  await hand.see("#kasaTitle");  // the first note is open: the side is drawn again when the notes arrive, button and all
  await hand.click("#kasaNewBtn");
  await hand.see("#kasaEditor");  // the title of the note before it is there until then
  await until("the new note's title", async () => (await hand.text("#kasaTitle")).startsWith(T("Untitled")));
  await sleep(300);
  await hand.js(() => { const t = document.querySelector("#kasaTitle"); t.focus(); getSelection().selectAllChildren(t); });
  if (hand.page) { await hand.page.keyboard.type(title); await hand.key("Enter"); await hand.see("#kasaEditor"); await sleep(600); }
  await hand.type("#kasaEditor", body);
  await sleep(2200);  // it saves as one types, a second after the last key
  await picture(hand, "memory-note");
  const kept = await hand.js(async () => {
    const h = { headers: { "X-Alice-Token": document.querySelector('meta[name="alice-token"]').content } };
    const notes = (await (await fetch("/lumiere/api/kasa/tree", h)).json()).notes.filter((n) => n.path.startsWith("notes/"));
    return Promise.all(notes.map(async (n) => [n.path, (await (await fetch("/lumiere/api/kasa/note?path=" + encodeURIComponent(n.path), h)).json()).content]));
  });
  const mine = kept.find(([, text]) => text.includes(body.split("\n")[0]));
  must(mine, "the server doesn't have the note's words");
  if (hand.page) must(mine[0] === `notes/${title}.md`, `the note is ${mine[0]}`);
}
const signedIn = (hand) => hand.js(async () => (await fetch("/lumiere/api/state", { headers: { "X-Alice-Token": (document.querySelector('meta[name="alice-token"]') || {}).content || "" } })).status);

/* Each page at its own address: a press puts it in the address bar; opening it, loading it again, Back and Forward lead
   there. pages: [address (or what gives it), what must be seen there, the press that leads there from the page before]. */
async function addresses(hand, pages, phone) {
  const on = (path) => until(`${path} in the address bar`, async () => decodeURI(await pathOf(hand)) === path || decodeURI(await pathOf(hand)).startsWith(path + "/") && /memory|focus|settings/.test(path), 12000);
  const been = [];
  for (const [path, seen, press] of pages) {
    if (!press) continue;
    await press();
    await hand.see(seen);
    await on(path);
    been.push([path, seen]);
    await sleep(1600);  // long enough to be a step of its own
  }
  for (const [path, seen] of been.slice(0, -1).reverse()) {
    await hand.back();
    // Settings opened on its first page before the one that was pressed: two presses, two steps
    if (!phone) { await sleep(900); if ((await pathOf(hand)) === "/lumiere/settings/general") await hand.back(); }
    await on(path);
    await hand.see(seen);
  }
  if (been.length > 1) { await hand.forward(); await on(been[1][0]); await hand.see(been[1][1]); }
  for (const [path, seen] of pages) {
    await hand.go(ORIGIN + path);
    await home(hand, phone);
    await hand.see(seen);
    await on(path);
    await sleep(1200);
    await on(path);  // and it stays
    await picture(hand, `at${path.replace(/[^a-z0-9]+/gi, "-")}`.slice(0, 40));
  }
  return `${been.length} by a press, ${pages.length} opened`;
}

// ---------------------------------------------------------------------------------------------------- A: Chrome, all of it
async function authenticator(ctx, page) {
  const cdp = await ctx.newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  const { authenticatorId } = await cdp.send("WebAuthn.addVirtualAuthenticator", { options: { protocol: "ctap2", transport: "internal",
    hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: false } });
  // The finger is put on it only when the page asks for it by a press, so that nothing signs in by itself in between
  const touch = (enabled) => cdp.send("WebAuthn.setAutomaticPresenceSimulation", { authenticatorId, enabled });
  return { touch, keys: async () => (await cdp.send("WebAuthn.getCredentials", { authenticatorId })).credentials.length };
}
const context = (browser, more) => browser.newContext({ locale: "tr-TR", timezoneId: "Europe/Istanbul", ...more });

async function newAccount(hand, finger, mail) {
  const shoot = (name) => picture(hand, name);
  await step(hand, "the way in", () => wayIn(hand, shoot));
  await step(hand, "create an account: the address and its code", async () => {
    await hand.click("#v-ways [data-join]");
    await shoot("create-account");
    await address(hand, mail, shoot);
    await hand.see(...pane("create"));
    await shoot("open-it");
    await hand.click("#create");
    await hand.see(...pane("new"));
    await shoot("add-passkey");
  });
  let codes = [];
  await step(hand, "a passkey", async () => {
    await finger.touch(true);
    await hand.click("#new-passkey");
    await hand.see(...pane("codes"));
    await finger.touch(false);
    codes = (await hand.text("#codes")).split(/\s+/).filter(Boolean);
    must(codes.length === 10 && await finger.keys() === 1, `${codes.length} codes, ${await finger.keys()} passkeys`);
    await shoot("backup-codes");
    return "ten backup codes, one passkey";
  });
  await hand.click("#kept").catch(() => {});
}
async function again(hand, finger, mail, phone) {  // sign in to the account that was made: the code, then the passkey
  await wayIn(hand, none);
  await address(hand, mail, none);
  await hand.see(...pane("second"));
  await picture(hand, "second-step");
  await finger.touch(true);
  await hand.click("#second-passkey");
  await home(hand, phone);
  await finger.touch(false);
}

async function wide(browser) {
  const ctx = await context(browser, { viewport: WIDE, colorScheme: "light" });
  await ctx.addInitScript(LISTEN);
  const hand = new Played("chrome", await ctx.newPage()), shoot = (name) => picture(hand, name);
  const finger = await authenticator(ctx, hand.page), mail = "deniz@example.com";
  await newAccount(hand, finger, mail);
  if (!await step(hand, "back in ALICE", () => home(hand))) return;
  await step(hand, "the first visit's setup, skipped", async () => {
    await hand.see("#wizard .wz-card");
    await shoot("setup");
    await hand.click("#wizard button", T("Get started"));
    await hand.see("#wizard .wz-key");
    await shoot("setup-model");
    await hand.click("#wizard button", T("Skip for now"));
    await hand.see("#wizard .wz-card");
    await shoot("setup-done");
    await hand.click("#wizard button", T("Start using ALICE"));
    await hand.gone("#wizard");
    await shoot("home");
  });
  await step(hand, "a message, commands and a changed file", async () => {
    const how = await talks(hand, TEST);
    const tools = await hand.js(() => document.querySelectorAll("#messages .tool").length);
    must(tools >= 4, `${tools} tools`);
    await shoot("answer");
    return `${tools} tools, ${how}`;
  });
  await step(hand, "she writes a page", async () => { const how = await talks(hand, PAGE); await shoot("answer-page"); return how; });
  await step(hand, "Focus", async () => { await rail(hand, "tasks"); await hand.see("#app.tasks-max"); await shoot("focus"); });
  await step(hand, "Prism, and the page in it", () => openPage(hand));
  await step(hand, "Memory: a note", () => note(hand, "Alışveriş listesi", "Süt ve ekmek\n"));
  await step(hand, "a scene", async () => {
    await rail(hand, "chat");
    await hand.click("#newProjectRow");
    await hand.see("#dialog .lu-swatches");
    await hand.type("#dialog input", "Uçuş notları");
    await hand.click("#dialog .lu-swatch:nth-child(3)");
    await shoot("scene-new");
    await hand.click("#dialog .btn.primary");
    await hand.gone("#overlay");
    await until("the scene in the rail", async () => (await hand.text("#projects")).includes("Uçuş notları"));
    await talk(hand, WIDE_CHAT, "Selam, burası uçuş notları.", "hemen başlayayım");
    await shoot("scene");
  });
  await step(hand, "every page has its address", async () => {
    const ids = await hand.js(() => ({ scene: S.sessions.find((x) => x.channel).id, chat: S.status.session, main: LUM.main }));
    const set = (tab) => async () => { await hand.click("#settingsBtn"); await hand.click(`#setNav [data-tab="${tab}"]`); };
    return addresses(hand, [
      ["/lumiere", "#dock", () => rail(hand, "chat")],
      ["/lumiere/scenes", ".lu-scenes-page .lu-job", () => hand.click("#sideTitle")],
      [`/lumiere/scenes/${ids.scene}`, "#app.chan-chat", () => hand.click(".lu-scenes-page .lu-job-b")],
      ["/lumiere/focus", "#app.tasks-max", () => rail(hand, "tasks")],
      ["/lumiere/prism", "#createKinds .pr-kind", () => rail(hand, "projects")],
      ["/lumiere/memory", "#kasaTitle", () => rail(hand, "kasa")],
      ["/lumiere/settings/models", "#setRows .sx-page", set("models")],
      ["/account", "#setRows .sx-page", () => hand.click('#setNav [data-tab="account"]')],
      ["/account/devices", "#setRows .sx-page"],
      ["/lumiere/settings", "#setRows .sx-page"],
      ["/lumiere", "#dock"],  // and the next step begins on ALICE's own page
    ]);
  });
  await step(hand, "a file and a picture with a message", async () => {
    await hand.click("#newChat");
    await until("an empty chat", async () => !(await hand.text("#messages")).trim());
    const png = await hand.page.screenshot({ type: "png", clip: { x: 0, y: 0, width: 200, height: 120 } });
    await hand.page.setInputFiles("#fileInput", [{ name: "liste.txt", mimeType: "text/plain", buffer: Buffer.from("süt\nekmek\n") },
      { name: "kayıt.bin", mimeType: "application/octet-stream", buffer: Buffer.alloc(3_000_000, 7) }, { name: "resim.png", mimeType: "image/png", buffer: png }]);
    await until("three attachments", () => hand.js(() => S.attachments.length + S.textFiles.length === 3 && !S.textFiles.some((f) => f.up)), 30000);
    await shoot("attached");
    await talk(hand, WIDE_CHAT, "Selam, bunlara bakar mısın?", "hemen başlayayım");
    await shoot("attached-sent");
  });
  await step(hand, "theme and language", async () => {
    await hand.click("#settingsBtn");
    await hand.click("#setRows .sx-opt", T("Dark"));
    await until("the dark theme", () => hand.js(() => document.documentElement.dataset.mode === "dark"));
    await shoot("settings-dark");
    await hand.click("#setRows .sx-opt", "English");
    await until("English", () => hand.js(() => document.documentElement.lang === "en" && document.readyState === "complete"));
    await home(hand);
    await hand.see("#setRows .sx-opt");  // the page loads again in the other language, and at the same address: Settings
    await shoot("english");
    must(english && (await hand.text("#rail")).includes("Focus"), "the rail isn't English");
    must(await hand.js(() => document.documentElement.dataset.mode) === "dark", "the theme didn't stay");
    await hand.click("#setRows .sx-opt", "Türkçe");
    await until("Turkish", () => hand.js(() => document.documentElement.lang === "tr" && document.readyState === "complete"));
    await home(hand);
    await hand.see("#setRows .sx-opt");
    await hand.click("#setClose");
    await until("/lumiere in the address bar", async () => (await pathOf(hand)) === "/lumiere" || (await pathOf(hand)).startsWith("/lumiere/chat/"));
  });
  const other = new Played("chrome-tab2", await ctx.newPage());
  await step(other, "a second tab keeps its own chat", async () => {
    await hand.click("#newChat");
    await until("an empty chat", async () => !(await hand.text("#messages")).trim());
    await other.go(start.url);
    await home(other);
    await other.click("#newChat");
    await until("an empty chat", async () => !(await other.text("#messages")).trim());
    await Promise.all([talk(hand, WIDE_CHAT, "Selam, birinci sekmeden.", "hemen başlayayım"), talk(other, WIDE_CHAT, "Selam, ikinci sekmeden.", "hemen başlayayım")]);
    const [one, two] = [await hand.text("#messages"), await other.text("#messages")];
    must(one.includes("birinci") && !one.includes("ikinci"), "the first tab shows the second's chat");
    must(two.includes("ikinci") && !two.includes("birinci"), "the second tab shows the first's chat");
    await picture(hand, "first-tab");
    await picture(other, "second-tab");
  });
  await step(hand, "a reload: still signed in, the chats are there", async () => {
    await hand.page.reload();
    await home(hand);
    must(await signedIn(hand) === 200, "signed out");
    await until("the chats in the rail", async () => (await hand.text("#sessions")).split("\n").filter(Boolean).length >= 3);
    await shoot("reloaded");
  });
  await step(hand, "the account's page", async () => {
    await hand.click("#cloudRow");
    await hand.see("#setRows .sx-page");
    await until("the page's last line", async () => (await hand.text("#setRows")).includes(T("Delete the account")));
    await shoot("account");
    await hand.js(() => { const n = document.querySelector("#setRows"); n.scrollTop = n.scrollHeight; });
    await shoot("account-end");
    await hand.click("#setClose");
  });
  await step(hand, "sign out", async () => {
    await hand.click("#accountBtn");
    await shoot("account-menu");
    await hand.click("#menu .mi", T("Sign out"));
    await until("the sign-in", async () => new URL(await hand.url()).pathname.startsWith("/lumiere") && !(await hand.js((s) => !!document.querySelector(s), 'meta[name="alice-account"]')));
    must(!(await hand.js(() => localStorage.length)), "something stayed in the browser");
    await shoot("signed-out");
    await hand.go(APP + "/scenes");  // the site's page about her, where they are now, may ask the server nothing
    must((await pathOf(hand)) === "/lumiere/signin", await hand.url());
    must(await signedIn(hand) === 401, "ALICE still answers");
    await until("the second tab's sign-in", async () => new URL(await other.url()).pathname.startsWith("/lumiere") && !(await other.js((s) => !!document.querySelector(s), 'meta[name="alice-account"]')), 30000);
    await picture(other, "second-tab-signed-out");
    await other.page.close();
  });
  await step(hand, "sign in again: the code and the passkey", async () => { await again(hand, finger, mail); await shoot("signed-in-again"); });
  await step(hand, "the chat is still there", async () => {
    await sleep(2000);
    if (await hand.js(SEEN, "#wizard .wz-card")) { log("     the setup opened again after signing in"); await hand.js(() => closeWizard()); }
    await hand.click("#sessions .sess", "");
    await until("a chat's words", async () => (await hand.text("#messages")).length > 40);
    const all = await hand.js(async () => {
      const h = { headers: { "X-Alice-Token": document.querySelector('meta[name="alice-token"]').content } };
      return (await (await fetch("/lumiere/api/sessions", h)).json()).length;
    });
    await shoot("chat-still-there");
    return `${all} chats`;
  });
  await ctx.close();
}

async function narrow(browser) {
  const ctx = await context(browser, { viewport: NARROW, deviceScaleFactor: 2, isMobile: true, hasTouch: true, colorScheme: "dark",
    userAgent: "Mozilla/5.0 (Linux; Android 16; Pixel 10) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36" });
  await ctx.addInitScript(LISTEN);
  const hand = new Played("phone", await ctx.newPage()), shoot = (name) => picture(hand, name);
  const finger = await authenticator(ctx, hand.page), mail = "ece@example.com";
  await newAccount(hand, finger, mail);
  if (!await step(hand, "back in ALICE", async () => { await home(hand, true); must(!!(await hand.js(() => !!document.getElementById("dmTabs"))) && await pathOf(hand) === "/lumiere", await hand.url()); })) return;
  await step(hand, "the first visit's question, skipped", async () => {
    await hand.see("#sheet .opt");
    await shoot("first-visit");
    await hand.click("#sheet .opt", T("Skip for now"));
    await hand.gone("#sheet");
    await shoot("home");
  });
  await phonePage(hand);
  await step(hand, "every page has its address", () => addresses(hand, [
    ["/lumiere", "#composer", () => hand.click('#dmTabs [data-tab="chat"]')],
    ["/lumiere/focus", "#v-bell", () => hand.click('#dmTabs [data-tab="bell"]')],
    ["/lumiere/prism", "#v-proj", () => hand.click('#dmTabs [data-tab="proj"]')],
    ["/lumiere/scenes", "#drawer"], ["/lumiere/memory", "#v-mem"], ["/lumiere/settings/models", "#v-more .sx-page"],
    ["/account", "#v-more .page"], ["/account/devices", "#v-more .page"]], true));
  await step(hand, "sign out, and in again", async () => {
    await hand.js(() => { show("more"); openWebAccount(); });
    await until("the account", async () => (await hand.text("#v-more")).includes(T("Sign out")));
    await shoot("account");
    await hand.click("#v-more button", T("Sign out"));
    await hand.see("#sheet .btns");
    await shoot("sign-out");
    await hand.click("#sheet .btns button", T("Sign out"));
    await until("the sign-in", async () => new URL(await hand.url()).pathname.startsWith("/lumiere") && !(await hand.js((s) => !!document.querySelector(s), 'meta[name="alice-account"]')));
    await again(hand, finger, mail, true);
    await hand.click("#sheet .opt", T("Skip for now"));
    await until("the chat", async () => (await hand.text("#msgs")).includes("Selam ALICE"));
    await shoot("signed-in-again");
  });
  await ctx.close();
}
async function phonePage(hand) {
  const shoot = (name) => picture(hand, `m-${name}`);
  await step(hand, "phone page: a message", async () => {
    const how = await talk(hand, PHONE_CHAT, "Selam ALICE", "hemen başlayayım");
    await shoot("answer");
    return how;
  });
  for (const [tab, name] of [["bell", "focus"], ["proj", "prism"], ["pc", "computer"]]) {
    await step(hand, `phone page: ${name}`, async () => { await hand.click(`#dmTabs [data-tab="${tab}"]`); await hand.see(`#v-${tab}`); await sleep(700); await shoot(name); });
  }
  await step(hand, "phone page: Memory", async () => {
    await hand.click('#dmTabs [data-tab="chat"]');
    await hand.click("#drawerBtn");
    await hand.see("#stage.is-open");
    await sleep(500);
    await shoot("drawer");
    await hand.click("#chMemory");
    await hand.see("#v-mem");
    await sleep(500);
    await shoot("memory");
  });
  await step(hand, "phone page: More", async () => { await hand.js(() => show("more")); await hand.see("#moreBody .mx-go"); await shoot("more"); });
}

// ---------------------------------------------------------------------------------------------------- B: the others
async function shorter(hand, what, backup, phone) {
  const shoot = (name) => picture(hand, name);
  const inside = await step(hand, "the way in: the code and a backup code", async () => {
    await wayIn(hand, shoot);
    await address(hand, start.sign_in.address, shoot);
    await hand.see(...pane("second"));
    await shoot("second-step");
    await hand.click("#second-backup");
    await hand.type("#spare-code", backup);
    await hand.click("#spare button");
    await until("what comes after it", async () => (await hand.js(SEEN, "#v-new")) || (await hand.url()).startsWith(APP));
    if (await hand.js(SEEN, "#v-new")) { await shoot("renew"); await hand.click("#later"); }
    await home(hand);
  });
  if (!inside && !await step(hand, "in with the cookie of run.py", async () => { await hand.cookie(start.cookie); await hand.go(start.url); await home(hand); })) return;
  await step(hand, "ALICE opens", async () => {
    await hand.see("#composer");
    await hand.see("#wizard .wz-card");  // it opens a moment after the page
    await shoot("setup");
    await hand.click("#wizard button", T("Get started"));
    await hand.click("#wizard button", T("Skip for now"));
    await hand.click("#wizard button", T("Start using ALICE"));
    await hand.gone("#wizard .wz-card");
    await sleep(600);
    await home(hand);  // it loads once more when the language of the setup isn't the page's
    await shoot("home");
  });
  await step(hand, "a message and its answer", async () => {
    await hand.click("#newChat");
    await until("an empty chat", async () => !(await hand.text("#messages")).trim());
    const how = await talks(hand, what);
    await shoot("answer");
    return how;
  });
  await step(hand, "Focus", async () => { await rail(hand, "tasks"); await hand.see("#tpList .lu-job-b"); await shoot("focus"); });
  await step(hand, "Prism, and a page in it", () => openPage(hand));
  await step(hand, "Prism: a project's site runs", async () => {
    await rail(hand, "projects");
    must(!await hand.js(ACTIONS.sitePreview), "no project with a site");
    await hand.see(".pv-host iframe");
    const text = await until("the site's words", async () => (await hand.inside(".pv-host iframe")).trim());
    await shoot("site");
    // in a tab of its own it stands under a line that says who made it
    await hand.go(await hand.js(() => document.querySelector(".pv-host iframe").src));
    must((await hand.text(".made-line")).trim() === T("ALICE made this page. Never type your password or a code from your mail here."), "no line over a page of hers");
    must((await until("the site in the tab", async () => (await hand.inside(".made-page")).trim())) === text, "another site in the tab");
    await shoot("site-tab");
    await hand.go(APP);
    await home(hand);
    return `it says "${text.split("\n")[0]}"`;
  });
  await step(hand, "Memory: a note", () => note(hand, `${hand.name} notu`, `Yazan ${hand.name}\n`));
  await step(hand, "Settings", async () => {
    await hand.click("#settingsBtn");
    await hand.click("#setRows .sx-opt", T("Dark"));
    await until("the dark theme", () => hand.js(() => document.documentElement.dataset.mode === "dark"));
    await shoot("settings");
    await hand.click("#setClose");
    await rail(hand, "chat");
    await shoot("dark");
  });
  await step(hand, "a reload: still signed in", async () => { await hand.go(start.url); await home(hand); must(await signedIn(hand) === 200, "signed out"); });
  await step(hand, "the phone page opens", async () => { await phone(); await home(hand, true); await sleep(1500);
    if (await hand.js(SEEN, "#sheet .opt")) { await hand.click("#sheet .opt", T("Skip for now")); await hand.gone("#sheet"); }
    await shoot("m-home");
  });
  await phonePage(hand);
  await step(hand, "sign out", async () => {
    await hand.js(() => { webAccount("sign_out").then(() => aliceLeave()); });
    await until("the sign-in", async () => new URL(await hand.url()).pathname.startsWith("/lumiere") && !(await hand.js((s) => !!document.querySelector(s), 'meta[name="alice-account"]')), 20000);
    await until("ALICE to stop answering", async () => await signedIn(hand) === 401);  // the page may still be on its way
  });
}

// ----------------------------------------------------------------------------------------------------
let close = none;
try {
  if (who === "safari") {
    const hand = await Driven.open(process.env.WALK_NAME || "safari");
    close = () => hand.close();
    await hand.size(WIDE.width, WIDE.height);
    // A page of nothing but words, to know whether this machine can take a picture of any page at all
    const plainPage = createServer((_q, r) => { r.setHeader("Content-Type", "text/html"); r.end("<!doctype html><title>x</title><h1>A plain page</h1>"); }).listen(0, "127.0.0.1");
    await until("a port", () => plainPage.address());
    await hand.go(`http://127.0.0.1:${plainPage.address().port}/`);
    await picture(hand, "a-plain-page");
    plainPage.close();
    hand.cookie = async (c) => { await hand.go(start.url); await hand.ask("POST", `${hand.base}/cookie`, { cookie: { ...c, path: "/", httpOnly: true, sameSite: "Strict" } }); };
    await shorter(hand, TEST, start.sign_in.backup[4], async () => { await hand.size(500, 900); await hand.go(`${APP}?phone`); });
  } else {
    const kinds = await import("playwright");
    const browser = who === "chrome" ? await kinds.chromium.launch({ channel: process.env.SHOTS_CHANNEL || "chrome" }) : await kinds[who].launch();
    close = () => browser.close();
    log(`     ${who} ${browser.version()}`);
    if (who === "chrome") {
      await wide(browser);
      await narrow(browser);
    } else {
      const ctx = await context(browser, { viewport: WIDE, colorScheme: "light", ignoreHTTPSErrors: true });
      await ctx.addInitScript(LISTEN);
      const hand = new Played(who, await ctx.newPage());
      hand.cookie = (c) => ctx.addCookies([{ ...c, url: start.url, httpOnly: true, secure: start.url.startsWith("https"), sameSite: "Strict" }]);
      await shorter(hand, who === "webkit" ? PAGE : TEST, start.sign_in.backup[who === "webkit" ? 1 : 0],
        async () => { await hand.page.setViewportSize(NARROW); await hand.go(`${APP}?phone`); });
    }
  }
} catch (e) {
  failed.push("the walk");
  log(`BAD  the walk ended early: ${plain(String(e.stack || e)).slice(0, 900)}`);
} finally {
  await close().catch(() => {});
  log(`\n${failed.length} steps failed${failed.length ? ": " + failed.join("; ") : ""}`);
  log(`${said.size} different complaints of the pages:`);
  for (const [text, where] of said) log(`  ${text} | ${[...where].slice(0, 4).map(([w, n]) => `${w} ×${n}`).join("; ")}${where.size > 4 ? "; …" : ""}`);
  writeFileSync(join(out, `walk-${process.env.WALK_NAME || who}.txt`), lines.join("\n") + "\n");
  process.exit(failed.length ? 1 : 0);
}
