// Look study pictures: today's screens (the running app, with made-up content) and the drafts in this folder.
import { chromium } from "playwright-core";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
const [url, mock, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const errors = [], log = [];
const u = new URL(url), token = u.searchParams.get("t"), base = u.origin;
const browser = await chromium.launch({ channel: "chrome" });
const snap = (page, name) => page.screenshot({ path: join(out, name + ".jpg"), type: "jpeg", quality: 88 });
const DESK = { viewport: { width: 1440, height: 900 } }, PHONE = { viewport: { width: 390, height: 844 } };

for (const mode of ["light", "dark"]) for (const v of ["main", "focus", "prism-a", "prism-b", "prism-c", "p-chat", "p-focus", "p-prism-a", "p-prism-b", "p-prism-c", "p-rooms"]) {
  const ph = v.startsWith("p-");
  const ctx = await browser.newContext({ ...(ph ? PHONE : DESK), deviceScaleFactor: ph ? 2 : 1.5 });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`new ${v}: ${e.message}`));
  await page.goto(`${mock}/design/look/look.html?view=${v}&mode=${mode}`);
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(250);
  // text cut without meaning to: anything wider than its box that is not a .cut
  const over = await page.evaluate(() => [...document.querySelectorAll("#stage *")].filter((n) => n.scrollWidth > n.clientWidth + 1 && n.clientWidth && getComputedStyle(n).display !== "inline").map((n) => `${n.className || n.tagName}: ${n.textContent.trim().slice(0, 40)} ${n.scrollWidth}>${n.clientWidth}`).slice(0, 12));
  if (over.length) log.push(`${v} ${mode}: ${over.join(" | ")}`);
  await snap(page, `new-${v}-${mode}`);
  await ctx.close();
}

const now = Date.now() / 1000;
const T = (id, title, state, ago, text, outcome, phase, reason) => ({ id, title, state, updated: now - ago, started: now - ago - 300, steps: 3, summary: text, outcome, archived: 0,
  phase, reason: reason || "", activity: { kind: "answer", text, at: now - ago } });
const work = { done: [], suggested: [], tasks: [
  T("a", "PR açıklamasını göndereyim mi?", "ready", 240, "Taslak hazır, senin onayını bekliyor.", "needs_user", "needs_answer", "Yanıtını bekliyor"),
  T("b", "Portfolyo sitesini telefona uyarla", "running", 20, "Menüyü dar ekranda deniyor.", "", "working"),
  T("c", "Aralık giderlerini tabloya geçir", "running", 120, "12 faturadan 7'sini okudu.", "", "working"),
  T("d", "Kırılan tarih testini düzelt", "ready", 2280, "İki test de geçiyor.", "done", "finished"),
  T("e", "F/A-18C soğuk çalıştırma listesi", "ready", 3700, "Tek sayfa, yazdırmaya hazır.", "done", "finished")] };
const created = [["F-18C soğuk çalıştırma.md", 3600], ["Aralık giderleri.csv", 120], ["Test süreleri.html", 90000], ["portfolyo.html", 91000]].map(([name, ago]) => ({ path: "/home/ada/" + name, name, size: 8400, ts: now - ago, sid: "d" }));
const chan = (id, title, tint) => ({ id, title, cwd: "", updated: now - 500, channel: { tint, purpose: "" } });
const sessions = [chan("k1", "Portfolyo sitesi", "mineral"), chan("k2", "DCS notları", "cornflower"), chan("k3", "Ev bütçesi", "cactus"),
  { id: "s1", title: "Kırılan tarih testini düzelt", cwd: "/home/ada/dates", updated: now - 2280 }, { id: "s2", title: "Haftayı planla", cwd: "/home/ada", updated: now - 90000 }];
const history = [{ type: "user", text: "test_dates.py kırılıyor, düzeltir misin?" }, { type: "assistant", text: "Önce testleri çalıştırıp neyin kırıldığına bakıyorum." },
  { type: "tool", name: "run_command", summary: "pytest -q test_dates.py", is_error: true, text: "2 failed" }, { type: "tool", name: "read_file", summary: "dates.py", text: "ok" },
  { type: "tool", name: "edit_file", summary: "dates.py", text: "ok" }, { type: "tool", name: "run_command", summary: "pytest -q test_dates.py", text: "2 passed" },
  { type: "assistant", text: "Düzeldi. `days_between` yalnız aradaki günleri sayıyordu, artık iki ucu da sayıyor.\n\n| | Önce | Sonra |\n|---|---|---|\n| Aynı gün | 0 | 1 |\n| 1 Ocak, 7 Ocak | 6 | 7 |\n\n```python\nreturn (end - start).days + 1\n```\n\nİki test de geçiyor." },
  { type: "user", text: "süper, siteyi de telefona uyarla" }];
const TEXT = { "F-18C soğuk çalıştırma.md": "# Soğuk çalıştırma\n\n1. Akü anahtarı: ON\n2. APU: ON, yeşil ışığı bekle\n3. Sağ motor: CRANK R\n4. %10 devirde gaz: IDLE", "Aralık giderleri.csv": "Market,6420\nElektrik,1180\nİnternet,649\nUlaşım,1350" };
async function feed(page) {
  await page.route("**/api/**", (r) => {
    const p = new URL(r.request().url());
    const send = (json) => r.fulfill({ json });
    if (p.pathname.endsWith("/api/work")) return send(work);
    if (p.pathname.endsWith("/api/created")) return send(created);
    if (p.pathname.endsWith("/api/sessions")) return send(sessions);
    if (p.pathname.endsWith("/api/history")) return send(history);
    if (p.pathname.endsWith("/api/file_preview")) { const n = (p.searchParams.get("path") || "").split("/").pop(); return send(TEXT[n] ? { ok: true, kind: n.endsWith(".md") ? "markdown" : "text", text: TEXT[n] } : { ok: false }); }
    return r.continue();
  });
}
const theme = (page, t) => page.evaluate((x) => { try { localStorage.setItem("alice-theme", x); } catch (e) { /* none */ } document.documentElement.dataset.theme = x; document.documentElement.dataset.mode = x; }, t);
const step = async (name, fn) => { try { await fn(); } catch (e) { errors.push(`${name}: ${e.message.split("\n")[0]}`); } };

if (process.env.LOOK_OLD === "1") {
{ // today's desktop
  const ctx = await browser.newContext({ ...DESK, deviceScaleFactor: 1.5, reducedMotion: "reduce", bypassCSP: true });
  const page = await ctx.newPage();
  await feed(page);
  await page.goto(`${base}/?desktop&t=${token}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof showSettings === "function" && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForTimeout(2500);
  for (const mode of ["light", "dark"]) {
    await theme(page, mode);
    await step("old main " + mode, async () => { await page.evaluate((h) => { goSection("chat"); setEmpty(false); renderHistory(h); app.classList.add("tasks-open"); drawPane(); }, history); await page.waitForTimeout(900); await snap(page, `old-main-${mode}`); });
    await step("old focus " + mode, async () => { await page.evaluate(() => { goSection("tasks"); DUET.pageTask = "w:b"; drawPane(); }); await page.waitForTimeout(900); await snap(page, `old-focus-${mode}`); });
    await step("old prism " + mode, async () => { await page.evaluate(() => { showProjects(); }); await page.waitForTimeout(1500); await snap(page, `old-prism-${mode}`); });
  }
  await ctx.close();
}
{ // today's phone
  const ctx = await browser.newContext({ ...PHONE, deviceScaleFactor: 2, isMobile: true, hasTouch: true, reducedMotion: "reduce", bypassCSP: true, userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36" });
  const page = await ctx.newPage();
  await feed(page);
  await page.goto(`${base}/m?t=${token}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof show === "function" && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForTimeout(2000);
  for (const mode of ["light", "dark"]) {
    await theme(page, mode);
    for (const [v, tab] of [["p-chat", "chat"], ["p-focus", "bell"], ["p-prism", "proj"]]) await step(`old ${v} ${mode}`, async () => { await page.evaluate((t) => { window.showOffline = () => {}; document.querySelectorAll('#offline, .offline').forEach((n) => { n.hidden = true; }); document.body.classList.remove("is-offline"); show(t); }, tab); await page.waitForTimeout(1300); await snap(page, `old-${v}-${mode}`); });
    await step("old rooms " + mode, async () => { await page.evaluate(() => { show("chat"); dmDrawChannels(); dmDrawer(true); }); await page.waitForTimeout(900); await snap(page, `old-p-rooms-${mode}`); await page.evaluate(() => dmDrawer(false)); await page.waitForTimeout(400); });
  }
  await ctx.close();
}
}
await browser.close();
writeFileSync(join(out, "notes.txt"), ["errors:", ...errors, "overflow:", ...log].join("\n"));
