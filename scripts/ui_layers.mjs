// Checks, in a real browser, that whatever opens over something else really is over it, whole and inside the window
// (#1592): every menu, dialog, palette, popup, preview, sheet, viewer and toast of the desktop window and the phone.
// scripts/ui_shots.mjs runs it with the pictures (SHOTS_ONLY=layers runs only this). A fault is an error, so it turns
// the UI shots job red.
import { join } from "node:path";

// "" when the element is open, inside the window, and nothing covers any part of it; otherwise what is wrong.
// round: a round button, looked at across its middle (its box's corners are not its own).
export async function covered(page, sel, round = false) {
  return page.evaluate(([s, mid]) => {
    const n = [...document.querySelectorAll(s)].find((x) => !x.hidden && x.getClientRects().length);
    if (!n) return "is not open";
    const r = n.getBoundingClientRect(), w = innerWidth, h = innerHeight;
    if (!r.width || !r.height) return "has no size";
    if (r.left < -1 || r.top < -1 || r.right > w + 1 || r.bottom > h + 1) return `runs off the window: left ${Math.round(r.left)}, top ${Math.round(r.top)}, right ${Math.round(r.right)}, bottom ${Math.round(r.bottom)} in ${w}x${h}`;
    const was = n.style.pointerEvents;
    n.style.pointerEvents = "auto";  // a toast lets the pointer through; what is asked here is what is painted on top
    let bad = "";
    for (const fx of mid ? [.3, .5, .7] : [.08, .5, .92]) for (const fy of mid ? [.3, .5, .7] : [.1, .3, .5, .7, .9]) {
      const at = document.elementFromPoint(r.left + r.width * fx, r.top + r.height * fy);
      if (!bad && (!at || !n.contains(at))) bad = `is behind ${at ? at.id || String(at.className).slice(0, 60) || at.tagName : "nothing"} at ${fx},${fy}`;
    }
    n.style.pointerEvents = was;
    return bad;
  }, [sel, round]);
}

const PHONE_UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36";
const line = (e) => String((e && e.message) || e).split("\n")[0];

export async function layerChecks({ browser, base, token, bundle, out, errors, setTheme }) {
  for (const [w, h] of [[1440, 900], [820, 560]]) {  // an ordinary window, and the smallest the app allows (window.py)
    try { await desktopLayers({ browser, base, token, out, errors, setTheme, w, h }); } catch (e) { errors.push(`layers ${w}x${h}: ${line(e)}`); }
  }
  try { await liveLayers({ browser, base, token, out, errors }); } catch (e) { errors.push(`live layers: ${line(e)}`); }
  try { await phoneLayers({ browser, base, token, bundle, out, errors }); } catch (e) { errors.push(`phone layers: ${line(e)}`); }
}

async function desktopLayers({ browser, base, token, out, errors, setTheme, w, h }) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 1, reducedMotion: "reduce", bypassCSP: true });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`layers ${w}x${h}: ${e.message}`));
  await page.route("**/api/buddy", (r) => r.fulfill({ json: { name: "Pip", art: ["(o.o)"], species: "cat", rarity: "common", stars: "*", persona: "calm", level: 1, mood: "happy", food: 50, energy: 50, happy: 50, say: "", say_ts: 0 } }));
  await page.goto(`${base}/?desktop&t=${token}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof showSettings === "function" && document.readyState === "complete", null, { timeout: 30000 });
  await page.waitForTimeout(1500);
  const at = `layers ${w}x${h}`;
  const clear = async () => {
    await page.evaluate(() => {
      closeMenu(); closePalette(); closeFind();
      if (!document.querySelector("#overlay").hidden) closeDialog();
      document.querySelectorAll(".kasa-menu, .kasa-modal-bg, .kasa-pop, #kasaSuggest, .layer-probe, .dmc-viewer").forEach((n) => n.remove());
      const z = document.querySelector("#wizard"); if (z) z.hidden = true;
      document.querySelector("#toast").hidden = true;
      if (!document.querySelector("#setLayer").hidden) { closeSettingsWindow(); document.querySelector("#setLayer").hidden = true; }
      if (S.pvHost) S.pvHost.hidden = true;
      document.querySelector("#input").value = ""; hidePopup();
    });
  };
  // open: a function run in the page, or an async function given the page. sel: what must be on top. shot: a picture's name
  const check = async (what, open, sel, shot, keep) => {
    try {
      if (open.length) await open(page); else await page.evaluate(open);
      await page.waitForTimeout(180);
      const bad = await covered(page, sel);
      if (bad) errors.push(`${at}: ${what} ${bad}`);
      if (bad || shot) await page.screenshot({ path: join(out, `layers-${w}-${(shot || what).replace(/[^a-z0-9]+/gi, "-").toLowerCase()}.jpg`), type: "jpeg", quality: 72 });
    } catch (e) { errors.push(`${at}: ${what}: ${line(e)}`); }
    if (!keep) await clear();
  };
  const toastOver = async (what) => { await check(`a toast over ${what}`, () => toast("Something to say about it"), "#toast", "", true); };
  await clear();

  // 1. the menu, from an anchor in every corner and in the middle, short and longer than the window
  const spots = () => page.evaluate(() => {
    const bad = [];
    for (const n of [3, 60]) for (const [name, x, y] of [["top left", 8, 8], ["top right", innerWidth - 48, 8], ["middle", innerWidth / 2, innerHeight / 2], ["bottom left", 8, innerHeight - 36], ["bottom right", innerWidth - 48, innerHeight - 36]])
      for (const align of ["left", "right"]) for (const below of [true, false]) {
        const b = document.createElement("button");
        b.className = "layer-probe";
        b.style.cssText = `position:fixed;left:${x}px;top:${y}px;width:40px;height:28px`;
        document.body.appendChild(b);
        openMenu(b, (m) => { for (let i = 0; i < n; i++) menuItem(m, null, "Choice " + i, "", () => {}); }, align, below);
        const r = document.querySelector("#menu").getBoundingClientRect(), a = b.getBoundingClientRect();
        const off = r.left < 0 || r.top < 0 || r.right > innerWidth || r.bottom > innerHeight;
        const over = r.left < a.right && r.right > a.left && r.top < a.bottom && r.bottom > a.top;
        if (off || over) bad.push(`${n} rows at the ${name}, ${align}${below ? ", below" : ""}: ${off ? "runs off the window" : "covers what opened it"}`);
        b.remove(); closeMenu();
      }
    return bad;
  });
  for (const s of await spots()) errors.push(`${at}: the menu with ${s}`);
  // the same with the interface zoomed (Ctrl +)
  await page.evaluate(() => setZoom(1.3));
  for (const s of await spots()) errors.push(`${at}, zoomed: the menu with ${s}`);
  await check("zoomed: Settings", () => showSettings("general"), "#setDlg");
  await check("zoomed: the project dialog", () => { projectDialog(null); }, "#dialog");
  await page.evaluate(() => setZoom(1));

  // 2. the buttons that open one, wherever they show
  for (const id of ["#railFilter", "#railMore", "#accountBtn", "#pillModel", "#pillThink", "#pillMode", "#composerMore", "#sessions .d-row-more", "#newProject"]) {
    const there = await page.evaluate((s) => { const n = document.querySelector(s); return !!n && n.getClientRects().length > 0; }, id);
    if (!there) continue;
    await check(`the menu of ${id}`, async (p) => { await p.click(id, { timeout: 4000, force: true }); }, "#menu:not([hidden]), #overlay:not([hidden]) #dialog", `menu ${id}`);
  }
  // commands that open a menu with no button on screen for it: it opens at the composer, not in a corner
  for (const cmd of ["/model", "/mode", "/effort"]) {
    await check(`the menu of ${cmd}`, async (p) => { await p.evaluate((c) => runCommand(c), cmd); await p.waitForTimeout(300); }, "#menu", `command ${cmd}`, true);
    const far = await page.evaluate(() => { const m = document.querySelector("#menu"); if (m.hidden) return "is not open"; const r = m.getBoundingClientRect(), c = document.querySelector("#composer").getBoundingClientRect(); return r.right < c.left || r.left > c.right || (c.top - r.bottom > 60 && r.top < c.top) ? `opens away from the composer (menu ${Math.round(r.left)},${Math.round(r.top)}; composer ${Math.round(c.left)},${Math.round(c.top)})` : ""; });
    if (far) errors.push(`${at}: the menu of ${cmd} ${far}`);
    await clear();
  }
  // a menu left open while the window changes size
  await check("a menu after the window got smaller", async (p) => {
    await p.evaluate(() => { const b = document.createElement("button"); b.className = "layer-probe"; b.style.cssText = "position:fixed;right:8px;bottom:8px;width:40px;height:28px"; document.body.appendChild(b); openMenu(b, (m) => { for (let i = 0; i < 8; i++) menuItem(m, null, "Choice " + i, "", () => {}); }, "right"); });
    await p.setViewportSize({ width: w - 200, height: h - 150 });
    await p.waitForTimeout(200);
    if (await p.evaluate(() => document.querySelector("#menu").hidden)) await p.evaluate(() => toast("closed"));  // closing it is fine too
  }, "#menu:not([hidden]), #toast:not([hidden])");
  await page.setViewportSize({ width: w, height: h });

  // 3. what opens while typing, in the chat as it is and in an empty one, where the composer stands high (#1642)
  const typing = async (where) => {
    for (const t of ["/", "@"]) await check(`the list for ${t}${where}`, async (p) => { await p.fill("#input", t); await p.waitForTimeout(500); }, "#popup", `popup ${t === "/" ? "commands" : "files"}${where}`);
    await check(`the companion${where}`, async (p) => { await p.waitForSelector(".buddy:not([hidden])", { timeout: 4000 }); }, ".buddy");
    await check(`the companion's menu${where}`, async (p) => { await p.waitForSelector(".buddy:not([hidden]) .bd-more", { timeout: 4000 }); await p.evaluate(() => document.querySelector(".buddy .bd-more").click()); }, ".buddy .bd-menu", `companion menu${where}`);
    await page.evaluate(() => document.body.click());
  };
  await typing("");
  await page.evaluate(() => newChat());
  await page.waitForTimeout(800);
  await typing(" in an empty chat");
  await setTheme(page, "dark");
  await check("the list for / in an empty dark chat", async (p) => { await p.fill("#input", "/"); await p.waitForTimeout(500); }, "#popup", "popup commands in an empty dark chat");
  await setTheme(page, "light");

  // 4. every dialog, then a toast and a menu over it
  const dialogs = {
    "a confirm dialog": () => { confirmDialog("Remove it?", "It can't be put back.", "Remove"); },
    "the channel dialog": () => { dChannelDialog(null); },
    "the task dialog": () => { taskDialog(null); },
    "the project dialog": () => { projectDialog(null); },
    "the folder picker": () => { pickFolder({ title: "Working folder", github: true }); },
    "the model settings dialog": () => { modelSettingsDialog(); },
    "a file preview": async () => { const f = (await api("/api/created"))[0]; await previewFile({ name: f.name, path: f.path, size: f.size }); },
    "a picture": () => { const c = document.createElement("canvas"); c.width = 3000; c.height = 4000; c.getContext("2d").fillRect(0, 0, 3000, 4000); showImage(c.toDataURL()); },
  };
  for (const [what, open] of Object.entries(dialogs)) {
    await check(what, open, "#dialog", what, true);
    await toastOver(what);
    await page.evaluate(() => { const b = document.querySelector("#dialog button"); if (b) openMenu(b, (m) => { for (let i = 0; i < 40; i++) menuItem(m, null, "Choice " + i, "", () => {}); }); });
    const bad = await page.evaluate(() => !document.querySelector("#dialog button")) ? "" : await covered(page, "#menu");
    if (bad) errors.push(`${at}: a menu over ${what} ${bad}`);
    await clear();
  }

  // 5. the search and the palette, with a toast; a page picked there is not left behind an open window
  await check("the search", () => openFind(), "#findDlg", "", true);
  await toastOver("the search");
  await clear();
  await check("the palette", () => openPalette(), "#palette .pal", "", true);
  await toastOver("the palette");
  await clear();
  await check("Settings", () => showSettings("general"), "#setDlg", "", true);
  await page.evaluate(() => { openFind(); });
  await page.waitForTimeout(150);
  if (await page.evaluate(() => { const i = FIND.shown.findIndex((x) => x.label === _("Create") || x.label === _("Memory") || x.label === _("Tasks")); if (i < 0) return false; pickFind(i); return true; })) {
    await page.waitForTimeout(400);
    if (await page.evaluate(() => !document.querySelector("#setLayer").hidden)) errors.push(`${at}: a page picked in the search opened behind Settings`);
  } else errors.push(`${at}: the search lists no page to pick`);
  await clear();
  for (const [what, open] of [["the search", () => openFind()], ["the palette", () => openPalette()], ["a menu", () => openMenu(document.querySelector("#input"), (m) => menuItem(m, null, "One", "", () => {}))], ["a confirm dialog", () => { confirmDialog("Remove it?", "", "Remove"); }]]) {
    await page.evaluate(open);
    await check(`Settings opened from ${what}`, () => showSettings("general"), "#setDlg");
  }

  // 6. the setup, each step, and what opens over it
  for (const step of [0, 1, 2, 3, 4]) await check(`setup step ${step + 1}`, async (p) => { await p.evaluate(async (s) => { await wzLoad(); openWizard(s); }, step); }, "#wizard .wz-card", step === 4 ? "" : `setup ${step + 1}`);
  await page.evaluate(async () => { await wzLoad(); openWizard(2); });
  await toastOver("the setup");
  await check("a confirm dialog over the setup", () => { confirmDialog("Remove it?", "", "Remove"); }, "#dialog");

  // 7. the Memory page's own menus, previews and windows
  const note = () => { KASA.notes = Array.from({ length: 30 }, (_x, i) => ({ path: `notes/Note number ${i}.md` })); KASA.cache.set("notes/Note number 1.md", { ok: true, path: "notes/Note number 1.md", content: "# Note\n\n" + "A line of the note.\n\n".repeat(40) }); };
  await page.evaluate(note);
  for (const [name, x, y] of [["top left", 4, 4], ["bottom right", w - 4, h - 4], ["bottom left", 4, h - 4]]) {
    await check(`the memory menu at the ${name}`, async (p) => { await p.evaluate(([cx, cy]) => kasaMenu({ clientX: cx, clientY: cy, preventDefault() {}, stopPropagation() {} }, Array.from({ length: 9 }, (_v, i) => ({ label: "Do thing " + i, fn() {} }))), [x, y]); }, ".kasa-menu", name === "bottom right" ? "memory menu" : "");
    await check(`the note preview at the ${name}`, async (p) => {
      await p.evaluate(([cx, cy]) => {
        const a = document.createElement("a"); a.className = "layer-probe"; a.textContent = "note";
        a.style.cssText = `position:fixed;left:${Math.max(4, cx - 40)}px;top:${Math.max(4, cy - 24)}px`;
        document.body.appendChild(a); kasaHoverPreview(a, "notes/Note number 1.md"); a.dispatchEvent(new MouseEvent("mouseenter"));
      }, [x, y]);
      await p.waitForSelector(".kasa-pop", { timeout: 3000 });
    }, ".kasa-pop", name === "bottom right" ? "memory preview" : "");
    await check(`the link list at the ${name}`, async (p) => {
      await p.evaluate(([cx, cy]) => {
        const t = document.createElement("textarea"); t.className = "layer-probe"; t.value = "[[Note";
        t.style.cssText = `position:fixed;left:${Math.min(innerWidth - 90, cx)}px;top:${Math.min(innerHeight - 40, cy)}px;width:80px;height:30px`;
        document.body.appendChild(t); t.selectionStart = t.selectionEnd = t.value.length; kasaSuggest(t);
      }, [x, y]);
    }, "#kasaSuggest", name === "bottom right" ? "memory links" : "");
  }
  await check("the note finder", () => kasaSwitcher(), ".kasa-modal", "", true);
  await toastOver("the note finder");
  await clear();
  for (const [what, open, sel] of [["a confirm dialog", () => { confirmDialog("Delete the note?", "", "Delete"); }, "#dialog"], ["Settings", () => showSettings("general"), "#setDlg"], ["the search", () => openFind(), "#findDlg"]]) {
    for (const [under, put] of [["a note preview", () => { const p = el("div", "kasa-pop", "note"); p.style.cssText = "left:300px;top:200px;height:300px"; document.body.append(p); }], ["the note finder", () => kasaSwitcher()]]) {
      await page.evaluate(put);
      await check(`${what} over ${under}`, open, sel);
    }
  }

  // 8. a site preview is a frame laid over the project page: what opens is over it
  const frame = () => { const f = previewHost(); f.hidden = false; f.style.cssText = "left:100px;top:60px;width:600px;height:440px"; };
  for (const [what, open, sel] of [["the search", () => openFind(), "#findDlg"], ["a confirm dialog", () => { confirmDialog("Delete it?", "", "Delete"); }, "#dialog"], ["Settings", () => showSettings("general"), "#setDlg"], ["a toast", () => toast("Saved"), "#toast"]]) {
    await page.evaluate(frame);
    await check(`${what} over a site preview`, open, sel);
  }
  // the drop hint covers everything a file can be dropped on
  await page.evaluate(() => showSettings("general"));
  await check("the drop hint over Settings", () => { document.querySelector("#dropzone").hidden = false; }, "#dropzone", "", true);
  await page.evaluate(() => { document.querySelector("#dropzone").hidden = true; });
  await clear();
  await ctx.close();
}

// ALICE Live's bar is a window of its own (alice/app/live.py): its menu fits it when the window has grown for it, and
// scrolls when it could not.
async function liveLayers({ browser, base, token, out, errors }) {
  for (const h of [640, 460, 320]) {
    const ctx = await browser.newContext({ viewport: { width: 640, height: h }, reducedMotion: "reduce", bypassCSP: true });
    const page = await ctx.newPage();
    page.on("pageerror", (e) => errors.push(`live layers ${h}: ${e.message}`));
    await page.goto(`${base}/live?t=${token}&win=1`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => window.LIVE && document.readyState === "complete", null, { timeout: 30000 });
    await page.waitForTimeout(600);
    await page.click("#mode", { timeout: 4000 });
    await page.waitForTimeout(250);
    const bad = await covered(page, "#menu");
    if (bad) errors.push(`live layers ${h}: the mode menu ${bad}`);
    const lost = await page.evaluate(() => { const m = document.querySelector("#menu"); return m.scrollHeight > m.clientHeight + 1 && innerHeight >= 640 ? `needs ${m.scrollHeight}px and has ${m.clientHeight}px` : ""; });
    if (lost) errors.push(`live layers ${h}: the mode menu ${lost}`);
    await page.screenshot({ path: join(out, `layers-live-${h}-menu.jpg`), type: "jpeg", quality: 80 });
    await ctx.close();
  }
}

async function phoneLayers({ browser, base, token, bundle, out, errors }) {
  for (const [w, h] of [[390, 844], [360, 640]]) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, reducedMotion: "reduce", bypassCSP: true, userAgent: PHONE_UA });
    const page = await ctx.newPage();
    const at = `phone layers ${w}x${h}`;
    page.on("pageerror", (e) => errors.push(`${at}: ${e.message}`));
    if (bundle) await ctx.addInitScript(([b, t]) => { window.ALICE_BACKEND = { kind: "pc", lan: b, active: b, token: t, app_version: "99.0.0" }; }, [base, token]);
    await page.goto(bundle || `${base}/m?t=${token}`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => typeof show === "function" && document.readyState === "complete", null, { timeout: 30000 });
    await page.waitForTimeout(1500);
    const clear = () => page.evaluate(() => {
      const sh = document.querySelector("#sheet"); if (!sh.hidden) { closeSheet(null); sh.hidden = true; }
      const v = document.querySelector("#viewer"); if (!v.hidden) { closeViewer(); v.hidden = true; }
      document.querySelectorAll(".dmc-viewer").forEach((n) => n.remove());
      document.querySelector("#toast").hidden = true; showOffline(false);
      if (DM.drawer) dmDrawer(false);
      const c = document.querySelector("#call"); if (c) { CALL = null; drawCall(); }
    });
    const check = async (what, open, sel, shot, keep) => {
      try {
        await page.evaluate(open);
        await page.waitForTimeout(350);
        const bad = await covered(page, sel);
        if (bad) errors.push(`${at}: ${what} ${bad}`);
        if (bad || shot) await page.screenshot({ path: join(out, `layers-phone-${w}-${what.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}.jpg`), type: "jpeg", quality: 72 });
      } catch (e) { errors.push(`${at}: ${what}: ${line(e)}`); }
      if (!keep) await clear();
    };
    const long = () => { openSheet((c) => { c.append(el("h3", "", "Models")); for (let i = 0; i < 60; i++) { const o = el("button", "opt"); const l = el("span", "l"); l.append(el("b", "", "Model " + i)); o.append(l); c.append(o); } }); };
    const ask = () => { confirmSheet("Delete it?", "It can't be put back.", "Delete", true); };
    const call = () => { CALL = { id: "x", state: "active", mode: "listening", queue: [], t0: Date.now(), caption: "", heard: "", audio: new Audio() }; drawCall(); };
    const pic = () => { const c = document.createElement("canvas"); c.width = c.height = 40; const v = el("div", "dmc-viewer open"); v.append(el("div", "dmc-viewer-top"), Object.assign(el("img"), { src: c.toDataURL() })); document.body.appendChild(v); };
    const say = () => toast("Something to say about it");
    const off = () => showOffline(true);
    for (const tab of await page.evaluate(() => Object.keys(RENDER))) {
      const ok = await page.evaluate((t) => { try { show(t); return true; } catch (e) { return false; } }, tab);
      if (!ok) continue;
      await page.waitForTimeout(500);
      await check(`${tab}: a long sheet`, long, "#sheet .sheet-card", tab === "chat");
      await check(`${tab}: a question`, ask, "#sheet .sheet-card", "", true);
      await check(`${tab}: a toast over a question`, say, "#toast");
      await check(`${tab}: a toast`, say, "#toast");
      await check(`${tab}: the offline line`, off, "#offline", true, true);
      for (const id of ["#drawerBtn", "#dmTabs"]) {  // it does not cover the header, and the tab bar is still whole
        const bad = await page.evaluate((s) => { const n = document.querySelector(s); return !n || !n.getClientRects().length; }, id) ? "" : await covered(page, id, true);
        if (bad) errors.push(`${at}: ${tab}: with the offline line, ${id} ${bad}`);
      }
      await clear();
    }
    await page.evaluate(() => show("chat"));
    await check("a call", call, "#call", "", true);
    await check("a toast in a call", say, "#toast", "", true);
    await check("a question in a call", ask, "#sheet .sheet-card");
    await check("a picture", pic, ".dmc-viewer", "", true);
    await check("a toast over a picture", say, "#toast", true);
    await check("the live screen", () => openViewer(), "#viewer", "", true);
    await check("a toast over the live screen", say, "#toast");
    await page.evaluate(() => { openViewer(); });
    await check("a question over the live screen", ask, "#sheet .sheet-card");
    await check("the drawer", () => dmDrawer(true), "#drawer", true, true);
    await check("a question over the drawer", ask, "#sheet .sheet-card", "", true);
    await check("a toast over the drawer", say, "#toast");
    for (const fn of ["modeSheet", "modelSheet", "thinkSheet", "attachMenu", "statusSheet", "helpSheet", "historySheet", "voiceSheet", "themeSheet", "dmChannelSheet", "modelSettingsSheet", "pcModeSheet"]) {
      const there = await page.evaluate((f) => typeof window[f] === "function", fn);
      if (!there) continue;
      await page.evaluate((f) => { Promise.resolve(window[f]()).catch(() => {}); }, fn);
      await page.waitForTimeout(700);
      if (await page.evaluate(() => document.querySelector("#sheet").hidden)) { await clear(); continue; }  // nothing to choose from here
      const bad = await covered(page, "#sheet .sheet-card");
      if (bad) errors.push(`${at}: ${fn} ${bad}`);
      await clear();
    }
    await ctx.close();
  }
}
