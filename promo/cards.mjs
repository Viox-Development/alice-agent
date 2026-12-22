import { chromium } from "playwright-core";
import { mkdirSync, copyFileSync } from "node:fs";
import { join } from "node:path";
const [url, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const u = new URL(url), base = u.origin, token = u.searchParams.get("t");
const browser = await chromium.launch({ channel: "chrome" });
const ctx = await browser.newContext({ viewport: { width: 640, height: 620 }, deviceScaleFactor: 3, reducedMotion: "reduce", bypassCSP: true });
const page = await ctx.newPage();
await page.route("**/api/live/state*", async (r) => { try { const res = await r.fetch(); await r.fulfill({ response: res, json: { ...(await res.json()), theme: "light" } }); } catch { await r.abort().catch(() => {}); } });
await page.goto(`${base}/live?t=${token}&win=1`, { waitUntil: "domcontentloaded" });
await page.waitForFunction(() => window.LIVE && document.readyState === "complete");
await page.waitForTimeout(800);
const scenes = {
  menu: () => { document.getElementById("mode").click(); },
  ask: () => { const { handlers: h, live: L } = window.LIVE; h.user({}); L.busy = true; h.permission({ id: "p1", name: "safety_gate", summary: "Click Send in Mail: the message goes to selin@example.com", seconds: 10, pill: true }); },
  taken: () => { const L = window.LIVE.live; L.busy = true; L.taken = true; L.paused = true; L.phase = "taken"; },
  plan: () => { const { handlers: h, live: L } = window.LIVE; h.user({}); h.tool_end({ id: "t1", name: "reflex", card: { kind: "next_step", recap: "Preview, nothing was done:\n1. Open Spotify\n2. Search for \"lofi\"\n3. Play the first playlist", options: ["Run live", "Cancel"] } }); },
};
for (const [name, fn] of Object.entries(scenes)) {
  await page.evaluate(() => {
    const { live: L } = window.LIVE;
    Object.assign(L, { mode: "drive", phase: "idle", busy: false, taken: false, paused: false, steps: [], reply: "", ask: null, choice: null, plan: null, cardHidden: false, listening: false, note: "", micNote: null, one: true, oneKey: true, allowed: { drive: true, guide: true, dry_run: true, background: true } });
    document.getElementById("menu").hidden = true;
    document.documentElement.style.background = "transparent";
    document.body.style.background = "transparent";
  });
  await page.evaluate(`(${fn.toString()})()`);
  await page.evaluate(() => window.LIVE.draw());
  await page.waitForTimeout(500);
  const sel = name === "menu" ? "#menu" : "#card";
  await page.locator(sel).screenshot({ path: join(out, `${name}.png`) });
  await page.screenshot({ path: join(out, `whole-${name}.png`) });
  copyFileSync(join(out, `${name}.png`), `/tmp/s/${name}.png`);
}
const sp = await browser.newPage({ viewport: { width: 1280, height: 640 } });
await sp.goto("file:///tmp/s/social.html");
await sp.evaluate(() => document.fonts.ready);
await sp.waitForTimeout(500);
await sp.screenshot({ path: join(out, "social-preview.png") });
await browser.close();
