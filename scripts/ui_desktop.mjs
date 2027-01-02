// Pictures of the desktop window's own screens with made-up content, light and dark: the chat, Focus as a pane and as a
// page, a task, This chat, Prism, Memory, a scene, the menus and dialogs, a narrow window. scripts/ui_shots.mjs runs it
// (SHOTS_ONLY=desktop runs only this). Text wider than its box, where nothing cuts it on purpose, goes into notes.txt.
import { join } from "node:path";
import { appendFileSync } from "node:fs";

const now = Date.now() / 1000;
const task = (id, title, state, ago, text, outcome, phase, reason, plan) => ({ id, title, state, updated: now - ago, started: now - ago - 300,
  steps: 3, summary: text, outcome, archived: 0, plan: plan || [], phase, reason: reason || "", activity: { kind: "answer", text, at: now - ago } });
const WORK = { done: [task("z", "Rename the holiday photos", "done", 90000, "214 files renamed.", "done", "done")],
  suggested: [{ id: "q1", title: "Back up the notes folder", prompt: "Back up my notes", why: "Nothing has been saved since Monday.", ts: now - 9000 }],
  tasks: [
    task("a", "Send the pull request text?", "ready", 240, "The draft is ready and waits for your word.", "needs_user", "needs_answer", "Waiting for your reply"),
    task("b", "Fit the portfolio site to a phone", "running", 20, "Trying the menu on a narrow screen.", "", "working", "", [3, 5]),
    task("c", "Put December's expenses in a table", "running", 120, "Read 7 of the 12 invoices.", "", "working", "", [1, 4]),
    task("d", "Fix the failing date test", "ready", 2280, "Both tests pass.", "done", "finished"),
    task("e", "A cold start checklist with quite a long name that does not fit on one line", "ready", 3700, "One page, ready to print.", "done", "finished")] };
const FILES = [["Cold start.md", 3600], ["December expenses.csv", 120], ["Test times.html", 90000], ["portfolio.html", 91000], ["Slides for Friday.pptx", 200000], ["cat.png", 400000], ["Old plan.pdf", 500000]]
  .map(([name, ago]) => ({ path: "/home/ada/" + name, name, size: 8400, ts: now - ago, sid: "d" }));
const scene = (id, title, tint) => ({ id, title, cwd: "", updated: now - 500, channel: { tint, purpose: "What we are building and why" } });
const SESSIONS = [scene("k1", "Portfolio site", "mineral"), scene("k2", "Flight notes", "cornflower"), scene("k3", "House budget", "cactus"),
  { id: "s1", title: "Fix the failing date test", cwd: "/home/ada/dates", updated: now - 2280 }, { id: "s2", title: "Plan the week", cwd: "/home/ada", updated: now - 90000 }];
export const HISTORY = [{ type: "user", text: "test_dates.py fails, can you fix it?" }, { type: "assistant", text: "Let me run the tests first to see what fails." },
  { type: "tool", name: "run_command", summary: "pytest -q test_dates.py", is_error: true, text: "2 failed" }, { type: "tool", name: "read_file", summary: "dates.py", text: "ok" },
  { type: "tool", name: "edit_file", summary: "dates.py", text: "ok" }, { type: "tool", name: "run_command", summary: "pytest -q test_dates.py", text: "2 passed" },
  { type: "assistant", text: "Fixed. `days_between` counted only the days in between, now it counts both ends.\n\n| | Before | After |\n|---|---|---|\n| Same day | 0 | 1 |\n| Jan 1 to Jan 7 | 6 | 7 |\n\n```python\nreturn (end - start).days + 1\n```\n\nBoth tests pass." },
  { type: "user", text: "great, now fit the site to a phone too" }];
const WATCHED = [{ id: 1, name: "train.log", target: "logs/train.log", state: "ok", said: "", last: 'step 1200 {"tok_s": 158.2, "loss": 1.84}', last_at: now - 20, ends: now + 90000 },
  { id: 2, name: "nightly-build-with-quite-a-long-name.log", target: "build.log", state: "silent", said: "", last: "Linking portfolio.exe", last_at: now - 840, ends: now + 7000 }];
// the card of watched jobs; its own clock would ask the server, which watches nothing
export const watched = (page, on) => page.evaluate((rows) => { clearTimeout(WT.timer); WT.rows = rows; wtDraw(); }, on ? WATCHED : []);
const TEXT = { "Cold start.md": "# Cold start\n\n1. Battery: ON\n2. APU: ON, wait for the green light\n3. Right engine: CRANK\n4. At 10% throttle: IDLE", "December expenses.csv": "Groceries,6420\nPower,1180\nInternet,649\nTravel,1350",
  "portfolio.html": "<body style='margin:0;font:18px/1.5 sans-serif;color:#222'><header style='padding:48px 40px;background:#fff3ea'><h1 style='margin:0 0 8px;font-size:44px'>Hi, I'm Ada.</h1><p>I build games and small tools. My latest work is below, all of it open.</p></header><main style='padding:32px 40px'><h2>Latest work</h2><p>A cockpit panel, a date library and a cat that types.</p></main></body>",
  "Test times.html": "<body style='margin:0;padding:36px;font:18px sans-serif'><h1>Test times, seconds</h1><div style='display:flex;align-items:end;gap:18px;height:330px'>" + [92, 80, 84, 55, 41, 34].map((h) => `<i style='flex:1;height:${h}%;background:#9a7cff;border-radius:8px 8px 0 0'></i>`).join("") + "</div></body>" };
const CAT = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200"><rect width="320" height="200" fill="#f6c28b"/><circle cx="250" cy="52" r="24" fill="#fff1d6"/><path d="M0 160q80-26 160-8t160-6v54H0z" fill="#7a9e7e"/><path d="M112 84l8-34 24 18h32l24-18 8 34q8 20 0 40-14 30-48 30t-48-30q-8-20 0-40z" fill="#3b3a42"/><circle cx="141" cy="100" r="7" fill="#f7e27a"/><circle cx="179" cy="100" r="7" fill="#f7e27a"/><path d="M156 114h8l-4 5z" fill="#f29ca3"/></svg>`;
const LOOKS = { "cat.png": { kind: "image", mime: "image/svg+xml", b64: Buffer.from(CAT).toString("base64") },
  "Slides for Friday.pptx": { kind: "office", html: "<section><h2>Friday review</h2><p>What we shipped this week</p><ul><li>The date library counts both ends</li><li>The site fits a phone</li></ul></section>" } };

export async function feed(page) {
  await page.route("**/api/**", (r) => {
    const p = new URL(r.request().url());
    const send = (json) => r.fulfill({ json });
    if (r.request().method() === "GET") {
      if (p.pathname.endsWith("/api/work")) return send(WORK);
      if (p.pathname.endsWith("/api/created")) return send(FILES);
      if (p.pathname.endsWith("/api/sessions")) return send(SESSIONS);
      if (p.pathname.endsWith("/api/history")) return send(HISTORY);
      if (p.pathname.endsWith("/api/file_preview")) {
        const n = (p.searchParams.get("path") || "").split("/").pop();
        if (LOOKS[n]) return send({ ok: true, ...LOOKS[n] });
        return send(TEXT[n] ? { ok: true, kind: n.endsWith(".md") ? "markdown" : n.endsWith(".html") ? "html" : "text", text: TEXT[n] } : { ok: false });
      }
    }
    // a made-up chat can't be opened by the server: it answers with its own state and the made-up conversation
    if (p.pathname.endsWith("/api/resume")) {
      const id = (r.request().postDataJSON() || {}).id;
      return r.fetch({ url: `${p.origin}/api/state`, method: "GET" }).then((x) => x.json()).then((st) => send({ ...st, ok: true, session: id, history: HISTORY }));
    }
    return r.continue();
  });
}

// text wider than its box, where nothing cuts it on purpose (left out: what hangs over its box by design, like the ring round
// a portrait, the drawer beside the phone's stage and ALICE's little figure on the message box)
export async function wider(page, name, notes) {
  const wide = await page.evaluate(() => [...document.querySelectorAll("#app *, #findDlg *, #menu *, #dialog *, #root *, #sheet *")].filter((n) => {
    if (n.scrollWidth <= n.clientWidth + 5 || !n.clientWidth) return false;
    const c = getComputedStyle(n);
    return c.display !== "inline" && c.textOverflow !== "ellipsis" && !["auto", "scroll"].includes(c.overflowX) && !n.closest("svg, .pr-look, .side-hidden #sidebar, .lu-face") && !["sidebar", "stage", "dock", "composerWrap"].includes(n.id);
  }).slice(0, 6).map((n) => `${n.id || n.className || n.tagName} ${n.scrollWidth}>${n.clientWidth}`));
  if (wide.length) appendFileSync(notes, `${name}: wider than its box: ${wide.join(" | ")}\n`);
}

// the sheet's blocks stand beside each other from top to bottom: one on or under another (the task pane and Prism) is an error
async function alone(page, name, errors) {
  const over = await page.evaluate(() => {
    const on = [...document.querySelectorAll(".lu-sheet > *")].filter((n) => n.getClientRects().length && getComputedStyle(n).position !== "absolute")
      .map((n) => [n.id || n.className, n.getBoundingClientRect()]);
    return on.flatMap(([a, p], i) => on.slice(i + 1).filter(([, q]) => p.left < q.right - 1 && q.left < p.right - 1 && p.top < q.bottom - 1 && q.top < p.bottom - 1)
      .map(([b]) => `${a} and ${b}`)).concat(on.filter(([, p]) => p.top > 1 || Math.abs(p.bottom - innerHeight) > 1).map(([a]) => `${a} not from top to bottom`));
  });
  if (over.length) errors.push(`desktop ${name}: out of place: ${over.join(", ")}`);
}

export async function desktopShots(browser, url, out, errors, setTheme) {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1.25 })).newPage();
  page.on("pageerror", (e) => errors.push(`desktop: ${e.message}`));
  await feed(page);
  const theme = process.env.SHOTS_THEMES ? process.env.SHOTS_THEMES.split(",") : ["light", "dark"];
  const click = (sel) => page.click(sel, { timeout: 4000 });
  const sec = (s) => click(`#rail [data-sec="${s}"]`);
  const close = async () => { await page.keyboard.press("Escape"); await page.waitForTimeout(120); };
  const paneOff = async () => { if (await page.isVisible("#paneClose")) await click("#paneClose"); };
  const main = async () => { await sec("chat"); await paneOff(); };
  const SCREENS = [
    ["main", main],
    ["steps", async () => { await click("#messages .lu-steps > .steps-head"); }],
    ["pane-focus", async () => { await main(); await click("#tasksBtn"); }],
    ["pane-task", async () => { await click('#tpList .lu-job-b >> nth=1'); }],
    ["pane-chat", async () => { await main(); await click("#panelBtn"); await click('#paneTabs [data-pt="chat"]'); }],
    ["busy", async () => { await main(); await page.evaluate(() => { showWorking(_("Running a command")); }); }],
    ["watches", async () => { await main(); await watched(page, true); }, () => watched(page, false)],
    ["model", async () => { await main(); await click("#modelBtn"); }, close],
    ["account", async () => { await click("#accountBtn"); }, close],
    ["search", async () => { await page.keyboard.press("Control+k"); await page.fill("#findDlg input", "te"); }, close],
    ["scene-new", async () => { await click("#newProjectRow"); }, close],
    ["scene", async () => { await click("#projects .lu-scene >> nth=0"); }],
    ["focus", async () => { await sec("tasks"); }],
    ["focus-task", async () => { await click('#tpList .lu-job-b >> nth=3'); }],
    ["focus-reply", async () => {
      await page.setInputFiles("#tpPick", [{ name: "December invoices.csv", mimeType: "text/csv", buffer: Buffer.from("a,b\n1,2") }]);
      await page.fill("#tpReply", "Use this one instead");
      await page.waitForSelector("#tpFiles .at-file", { timeout: 4000 });
    }],
    ["prism", async () => { await sec("projects"); }],
    ["prism-kind", async () => { await click('#createKinds [data-kind="sheet"]'); await page.fill("#createInput", "December's invoices, added up by type, with a total under each one and a small chart of the months next to it"); }],
    ["prism-find", async () => { await page.fill("#createInput", ""); await click("#createKindX"); await click("#createFind"); await page.fill("#createQ", "t"); }, async () => { await click("#createFind"); }],
    ["memory", async () => { await sec("kasa"); }],
    // every page gone to with the side pane open, and from a scene, whose own pane is open: one block of the sheet at a time
    ...["pane", "scene"].flatMap((from) => [["prism", "projects"], ["focus", "tasks"], ["memory", "kasa"]].map(([to, s]) => [`${from}-to-${to}`, async () => {
      await main();
      await click(from === "pane" ? "#tasksBtn" : "#projects .lu-scene >> nth=0");
      await page.waitForTimeout(300);
      await sec(s);
      await page.waitForTimeout(400);
      await alone(page, `${from}-to-${to}`, errors);
    }])),
    ["narrow", async () => { await page.setViewportSize({ width: 860, height: 700 }); await sec("chat"); }],
    ["narrow-pane", async () => { await click("#tasksBtn"); }],
    ["no-rail", async () => { await paneOff(); await page.setViewportSize({ width: 1100, height: 760 }); await page.keyboard.press("Control+b"); }],
    ["no-rail-focus", async () => { await page.keyboard.press("Control+b"); await sec("tasks"); await page.keyboard.press("Control+b"); }],
  ];
  for (const t of theme) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(url);
    await page.waitForTimeout(900);
    await setTheme(page, t);
    await page.evaluate(() => document.fonts.ready);
    for (const [name, go, after] of SCREENS) {
      try {
        await go();
        await page.waitForTimeout(500);
        await page.screenshot({ path: join(out, `desk-${name}-${t}.jpg`), type: "jpeg", quality: 82 });
        await wider(page, `desk-${name}-${t}`, join(out, "notes.txt"));
        if (after) await after();
      } catch (e) { errors.push(`desktop ${name} ${t}: ${String(e.message).split("\n")[0]}`); await close(); }
    }
    await page.keyboard.press("Control+b");
  }
  await page.context().close();
}
