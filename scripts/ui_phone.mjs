// Pictures of the phone page's own screens with made-up content, light and dark: the chat, the drawer with the scenes, Focus,
// a task, Prism, the computer, Memory, More, the sheets, a small phone. scripts/ui_shots.mjs runs it (SHOTS_ONLY=phone runs
// only this). It shares its content with scripts/ui_desktop.mjs, so that both show the same day.
import { join } from "node:path";
import { feed, watched, wider } from "./ui_desktop.mjs";

export async function phoneShots(browser, url, out, errors, setTheme) {
  const u = new URL(url);
  const page = await (await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true,
    userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36" })).newPage();
  page.on("pageerror", (e) => errors.push(`phone: ${e.message}`));
  await feed(page);
  const tap = (sel) => page.click(sel, { timeout: 4000 });
  const tab = (t) => tap(`#dmTabs [data-tab="${t}"]`);
  const sheetOff = async () => { await page.evaluate(() => closeSheet()); await page.waitForTimeout(350); };
  const top = () => page.evaluate(() => { document.querySelectorAll("#views .scroll, #chatScroll").forEach((n) => { n.scrollTop = 0; }); });
  const SCREENS = [
    ["chat", async () => { await tab("chat");  }],
    ["busy", async () => { await page.evaluate(() => { dmDoing(_("Running a command")); }); }, () => page.evaluate(() => { showTyping(false); luFace("idle", ""); })],
    ["watches", async () => { await watched(page, true); }, () => watched(page, false)],
    ["typing", async () => { await page.fill("#q", "Can you also look at the menu? It stands over the text on my old phone, and the last link can't be reached."); }, () => page.fill("#q", "")],
    ["attach", async () => { await tap("#plusBtn"); }, sheetOff],
    ["account", async () => { await tap("#acctBtn"); }, sheetOff],
    ["drawer", async () => { await tap("#drawerBtn"); }, () => page.evaluate(() => dmDrawer(false))],
    ["scene-new", async () => { await tap("#drawerBtn"); await page.waitForTimeout(350); await tap("#chNew"); }, sheetOff],
    ["focus", async () => { await tab("bell"); }],
    ["task", async () => { await tap("#v-bell .lu-job-b >> nth=1"); }, () => tab("bell")],
    ["prism", async () => { await tab("proj"); }],
    ["prism-kind", async () => { await tap('#dmcKinds [data-kind="sheet"]'); await page.fill("#dmcInput", "December's invoices, added up by type"); }, async () => { await page.fill("#dmcInput", ""); await tap("#dmcPill button"); }],
    ["prism-list", async () => { await tap("#dmcView"); }, async () => { await tap("#dmcView"); await top(); }],
    ["prism-sort", async () => { await tap("#dmcSort"); }, sheetOff],
    ["pc", async () => { await tab("pc"); }],
    ["more", async () => { await tap("#plugBtn"); }],
    ["memory", async () => { await tap("#drawerBtn"); await page.waitForTimeout(350); await tap("#chMemory"); }],
    ["small-chat", async () => { await page.setViewportSize({ width: 340, height: 640 }); await tab("chat"); }],
    ["small-focus", async () => { await tab("bell"); }],
    ["small-prism", async () => { await tab("proj"); await top(); }],
    ["wide-prism", async () => { await page.setViewportSize({ width: 820, height: 1100 }); }],
    ["wide-chat", async () => { await tab("chat"); }],
  ];
  for (const t of process.env.SHOTS_THEMES ? process.env.SHOTS_THEMES.split(",") : ["light", "dark"]) {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${u.origin}/m?t=${u.searchParams.get("t")}`);
    await page.waitForFunction(() => typeof show === "function" && document.readyState === "complete", null, { timeout: 20000 });
    await page.waitForTimeout(1200);
    await setTheme(page, t);
    // the made-up answers come with no "still here": the line that says so is not what these pictures are for
    await page.evaluate(() => { showOffline(false); window.showOffline = () => {}; });
    await page.evaluate(() => document.fonts.ready);
    for (const [name, go, after] of SCREENS) {
      try {
        await go();
        await page.waitForTimeout(550);
        await page.screenshot({ path: join(out, `phone-${name}-${t}.jpg`), type: "jpeg", quality: 80 });
        await wider(page, `phone-${name}-${t}`, join(out, "notes.txt"));
        if (after) await after();
      } catch (e) { errors.push(`phone ${name} ${t}: ${String(e.message).split("\n")[0]}`); await sheetOff().catch(() => {}); }
    }
  }
  await page.context().close();
}
