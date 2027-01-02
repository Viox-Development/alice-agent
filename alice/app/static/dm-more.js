/* ALICE Atelier phone: the More screen and its pages (Automations, Notes, Health), written from scratch (#1095).
   The same plain language as the desktop Settings window: a serif title, a sentence instead of stat boxes, sections
   under a thin rule, one line per setting with its value on the right. No icon tiles, no cards in cards. */

let rtt = null;

/* ------------------------------------------------------------------ pieces */
function mxSec(parent, title, note) {
  const s = el("section", "mx-sec" + (title ? "" : " is-bare"));
  if (title) s.appendChild(el("h2", "mx-sec-t", title));
  if (note) s.appendChild(el("p", "mx-sec-n", note));
  parent.appendChild(s);
  return s;
}
// A line that opens something: its name on the left, what it is set to on the right.
function mxGo(parent, name, value, onClick, o) {
  o = o || {};
  const b = el("button", "mx-go" + (o.warn ? " is-warn" : ""));
  b.type = "button";
  const w = el("span", "mx-go-w");
  w.appendChild(el("span", "mx-go-t", name));
  if (o.help) w.appendChild(el("span", "mx-go-h", o.help));
  b.appendChild(w);
  if (value) b.appendChild(el("span", "mx-go-v", value));
  b.appendChild(svg("chev", "mx-go-c"));
  b.addEventListener("click", () => { haptic(); onClick(); });
  parent.appendChild(b);
  return b;
}
// A switch the screen reader hears flip; it goes back if the change fails.
function mxSwitch(on, label, change, disabled) {
  const t = el("button", "mx-sw");
  t.type = "button";
  t.setAttribute("role", "switch");
  t.setAttribute("aria-checked", on ? "true" : "false");
  t.setAttribute("aria-label", label);
  t.disabled = !!disabled;
  t.addEventListener("click", async () => {
    haptic();
    const v = t.getAttribute("aria-checked") !== "true";
    t.setAttribute("aria-checked", v ? "true" : "false");
    t.disabled = true;
    let ok;
    try { ok = (await change(v)) !== false; } catch (e) { ok = false; }
    t.disabled = false;
    if (!ok) t.setAttribute("aria-checked", v ? "false" : "true");
  });
  return t;
}
function mxToggle(parent, name, help, on, change, disabled) {
  const r = el("div", "mx-line");
  const w = el("div", "mx-line-w");
  w.appendChild(el("div", "mx-line-t", name));
  if (help) w.appendChild(el("div", "mx-line-h", help));
  r.append(w, mxSwitch(on, name, change, disabled));
  parent.appendChild(r);
  return r;
}
// One entry in a list (a rule, a task, a note, a check): its text, a smaller line under it, an optional switch.
function mxItem(parent, text, meta, o) {
  o = o || {};
  const r = el("div", "mx-item" + (o.state ? " is-" + o.state : "") + (o.off ? " is-off" : ""));
  const w = el(o.onOpen ? "button" : "div", "mx-item-w");
  if (o.onOpen) { w.type = "button"; w.addEventListener("click", () => { haptic(); o.onOpen(); }); }
  if (o.time) w.appendChild(el("time", "mx-item-d", o.time));
  w.appendChild(el("span", "mx-item-t", text));
  if (meta) w.appendChild(el("span", "mx-item-m", meta));
  if (o.fix) w.appendChild(el("code", "mx-item-fix", o.fix));
  r.appendChild(w);
  if (o.sw) r.appendChild(o.sw);
  parent.appendChild(r);
  return r;
}
// The line you write in to add something: a plain underlined field, Enter saves.
function mxEntry(parent, placeholder, onSubmit) {
  const f = el("label", "mx-entry");
  const inp = el("input");
  inp.placeholder = placeholder;
  inp.setAttribute("aria-label", placeholder);
  inp.enterKeyHint = "done";
  f.appendChild(inp);
  inp.addEventListener("keydown", async (e) => {
    if (e.key !== "Enter" || !inp.value.trim() || inp.disabled) return;
    inp.disabled = true;
    try { if (await onSubmit(inp.value.trim())) inp.value = ""; } finally { inp.disabled = false; }
  });
  parent.appendChild(f);
  return inp;
}
function mxNote(parent, text, action) {
  const n = el("div", "mx-note");
  n.appendChild(el("p", "", text));
  if (action) n.appendChild(action);
  parent.appendChild(n);
  return n;
}
function mxPage(entry) { entry.pg.classList.add("mx-page"); }

/* ------------------------------------------------------------------ the More screen */
function renderMore() {
  const v = $("#v-more");
  if (STACK.more.length) return;
  v.replaceChildren();
  const hd = el("div", "dm-hd mx-hd");
  const x = el("button", "dm-x");
  x.setAttribute("aria-label", _("Close"));
  x.appendChild(svg("x"));
  x.addEventListener("click", () => show("chat"));
  hd.append(el("span", "grow"), x);
  const body = el("div", "scroll mx-body");
  body.id = "moreBody";
  v.append(hd, body);
  drawMoreTop();
  const t0 = performance.now();
  Promise.all([api("/api/remote/status"), api("/api/state"), api("/api/system"), api("/api/automations"), api("/api/assistant")])
    .then(([r, st, sys, au, as]) => {
    rtt = Math.round(performance.now() - t0);
    if (r && r.ok !== false) S.remote = r;
    if (st && st.session) applyStatus(st);
    S.sys = sys; S.auto = au; S.assist = as;
    drawMoreTop();
  });
}
function mxToday() {
  const r = S.remote || {};
  const asked = S.status.today_requests;
  const running = S.projects.filter((p) => p.active).length;
  const warn = (r.today && r.today.warnings) || 0;
  const parts = [];
  if (asked != null) parts.push(asked === 1 ? _("1 request today") : _("{n} requests today", { n: asked }));
  if (running) parts.push(running === 1 ? _("1 project running") : _("{n} projects running", { n: running }));
  parts.push(warn ? (warn === 1 ? _("1 warning") : _("{n} warnings", { n: warn })) : _("no warnings"));
  return parts.join(", ") + ".";
}
function drawMoreNow(body, r) {
  const now = mxSec(body, _("Right now"));
  const quiet = (r.forced || "") === "quiet";
  mxToggle(now, _("Do not disturb"), _("ALICE sends no notifications until you turn this off."), quiet, async (on) => {
    const res = await api("/api/system/action", { action: "quiet", on });
    if (!res || res.ok === false) { toast((res && res.error) || _("failed")); return false; }
    toast(on ? _("Notifications muted") : _("Do not disturb off"));
    refreshPc();
  });
  const voiceOn = !ALICE_WEB && !!(S.sys && S.sys.voice && S.sys.voice.enabled);
  const hey = mxToggle(now, "“Hey Alice”", _("The computer listens for its name."), voiceOn, async (on) => {
    const res = await api("/api/system/action", { action: "voice", on });
    if (!res || res.ok === false) { toast((res && res.error) || _("failed")); return false; }
    toast(on ? _("Voice assistant starting") : _("Voice assistant off"));
    if (S.sys && S.sys.voice) S.sys.voice.enabled = on;
  }, !S.sys || ALICE_WEB);
  if (ALICE_WEB) hey.querySelector(".mx-line-w").appendChild(needsPc("hey"));
}
function drawMoreTop() {
  const body = $("#moreBody");
  if (!body) return;
  body.replaceChildren();
  const r = S.remote || {};

  body.appendChild(el("h1", "mx-title", _("More")));
  const who = el("p", "mx-who" + (S.online ? "" : " is-off"));
  const where = [ALICE_WEB ? webWho() || "ALICE" : r.host || (AliceBackend.kind === "cloud" ? _("Cloud") : _("Computer")), S.online ? (NATIVE && NATIVE.network ? NATIVE.network() : _("connected")) : _("not connected")];
  if (S.online && rtt != null) where.push(rtt + " ms");
  who.textContent = where.join(" · ");
  body.appendChild(who);
  if (AliceBackend.can("remote/status")) body.appendChild(el("p", "mx-lead", mxToday()));
  if (AliceBackend.can("system/action")) drawMoreNow(body, r);

  const alice = mxSec(body, "ALICE");
  const au = S.auto || {};
  // both counts are of the ones that are on, the same as the Automations page counts them (#1150)
  const rules = (au.rules || []).filter((x) => x.enabled !== false).length, tasks = (au.tasks || []).filter((x) => x.enabled !== false).length;
  if (AliceBackend.can("automations")) mxGo(alice, _("Automations"), au.rules ? _("{rules} rules · {tasks} tasks", { rules, tasks }) : "", openAutomations);
  if (AliceBackend.can("notes")) mxGo(alice, _("Notes"), "", openNotes);
  const checks = (S.assist && S.assist.checks) || [];
  const bad = checks.filter((c) => c.status === "fail" || c.status === "warn").length;
  if (AliceBackend.can("assistant")) mxGo(alice, _("Health"), checks.length ? (bad ? _("{n} warnings", { n: bad }) : _("no problems")) : "", openHealth, { warn: !!bad });
  // every page of the computer's Settings window, with the same names (m-settings.js, #1154)
  if (AliceBackend.can("settings")) mxGo(alice, _("Settings"), "", openSettings);
  mxGo(alice, _("Chat history"), String(S.sessions.length || ""), () => { show("chat"); historySheet(); });
  const wfBusy = [...WFM.runs.values()].filter((x) => x.status === "running").length;
  if (WFM.runs.size) mxGo(alice, _("Workflows"), wfBusy ? _("{n} running", { n: wfBusy }) : String(WFM.runs.size), () => openWorkflows("more"));

  const phone = mxSec(body, _("This phone"));
  mxGo(phone, _("Model"), shortModel(S.status.model), modelSheet);
  mxGo(phone, _("Appearance"), { system: _("System"), light: _("Light"), dark: _("Dark") }[theme()] || _("System"), themeSheet);
  if (dmNativeHas("account")) mxGo(phone, _("Account and cloud"), AliceBackend.kind === "cloud" ? _("Cloud") : "", () => NATIVE.account());
  else if (ALICE_WEB) mxGo(phone, _("Account and cloud"), webWho(), openWebAccount);
  mxGo(phone, _("Connection"), AliceBackend.host(), () => (NATIVE && NATIVE.reconfigure ? NATIVE.reconfigure() : toast(_("Address: {host}", { host: AliceBackend.host() }))));
  appRow(phone);

  body.appendChild(el("p", "mx-foot", "ALICE " + (S.status.version || "") + (NATIVE && NATIVE.version ? _(" · app {version}", { version: NATIVE.version() }) : "")));
}
/* The phone app and its update (#1214). The app updates itself from GitHub Releases (the latest published release,
   never a draft), with the PC off too: it looks on start and once a day, and a tap here shows what it found. The screens
   are inside the app, so updating the app updates them; ALICE on the computer updates on its own. */
function appUpdate() {
  try { return NATIVE && NATIVE.updateState ? JSON.parse(NATIVE.updateState()) : null; } catch (e) { return null; }
}
const APP_WAITING = new Set(["available", "permission", "downloading", "verifying", "installing", "waiting"]);
function appRow(parent) {
  if (NATIVE && NATIVE.versionCode) {
    const u = appUpdate();
    if (!u) {  // an app from before #1214: its own check, as before
      mxGo(parent, _("App"), NATIVE.version(), () => { NATIVE.checkUpdate(); toast(_("Checking for updates…")); },
        { help: _("Tap to check for updates.") });
      return;
    }
    const waiting = APP_WAITING.has(u.state);
    mxGo(parent, _("App"), waiting && u.latest ? `v${u.current} → v${u.latest}` : "v" + u.current, appUpdateSheet,
      { warn: waiting || u.state === "failed",
        help: u.state === "failed" ? _("The last update failed. Tap to see why.") : u.state === "waiting" ? _("Waiting for Android's approval") : waiting ? _("An update is ready. Tap to install it.") : u.state === "store" ? _("Updates come from Google Play.") : _("Tap to check for updates.") });
  } else if (ALICE_WEB) {
    // the app's own row, off: what it would do, and the way to it
    const r = el("div", "mx-line"), w = el("div", "mx-line-w");
    w.append(el("div", "mx-line-t", _("App")), needsApp("update"), el("p", "needs-pc", NEEDS_APP.ring));
    r.appendChild(w);
    parent.appendChild(r);
  } else if (/Android/i.test(navigator.userAgent)) {
    mxGo(parent, _("Install the Android app"), "GitHub", () => {
      location.href = APP_DOWNLOAD;
      toast(_("When it downloads, open and install it. Then scan the QR code again in the app."));
    });
  }
}
function appSize(n) { return n ? (n / 1048576).toFixed(1) + " MB" : ""; }
// What the sheet says for each step of the app's update (Updater.java's states)
function appUpdateBody(c, u) {
  c.append(el("h3", "", _("Phone app")));
  const parts = el("dl", "mx-dl");
  parts.append(el("dt", "", _("This app (with its screens)")), el("dd", "", "v" + (u.current || "?")));
  if (S.status && S.status.version) parts.append(el("dt", "", _("ALICE on the computer")), el("dd", "", "v" + S.status.version));
  c.appendChild(parts);
  if (u.latest && u.state !== "current") {
    const line = el("p", "sub", `v${u.current} → v${u.latest}` + (u.size ? " · " + appSize(u.size) : ""));
    c.appendChild(line);
  }
  if (u.notes) {
    const a = el("a", "sub", _("Release notes"));
    a.href = u.notes;  // outside links open in the phone's browser
    a.rel = "noopener";
    c.appendChild(a);
  }
  const say = {
    store: _("Updates come from Google Play."),
    idle: _("The app looks for a new release on GitHub when it starts and once a day."),
    checking: _("Looking at GitHub…"),
    current: _("Up to date."),
    available: _("A new version is ready to install."),
    permission: u.error || _("Allow ALICE to install apps, then tap Update again."),
    downloading: _("Downloading from GitHub… {pct}%", { pct: Math.round((u.progress || 0) * 100) }),
    verifying: _("Checking the download…"),
    installing: _("Installing… Android may ask you to confirm."),
    waiting: _("Waiting for Android's approval. If its question is gone from the screen, tap Show again."),
    failed: u.error || _("The update failed."),
  }[u.state] || "";
  if (say) c.appendChild(el("p", u.state === "failed" ? "sub mx-err" : "sub", say));
  if (u.state === "downloading") {
    const bar = el("progress");
    bar.max = 1;
    bar.value = u.progress || 0;
    bar.style.width = "100%";
    c.appendChild(bar);
  }
  if (u.checked_at) c.appendChild(el("p", "sub", _("Last checked {when}", { when: new Date(u.checked_at).toLocaleString(ALICE_LOCALE) })));
  const busy = ["checking", "downloading", "verifying"].includes(u.state);
  const label = u.state === "failed" ? _("Try again") : u.state === "waiting" ? _("Show again") : u.state === "store" ? _("Open Google Play") : APP_WAITING.has(u.state) ? _("Update") : _("Check for updates");
  const row = el("div", "btns");
  const go = btn("btn p", label, () => { try { NATIVE.checkUpdate(); } catch (e) { /* none */ } });
  go.disabled = busy;
  row.append(btn("btn", _("Close"), () => closeSheet(null)), go);
  c.appendChild(row);
  if (NATIVE.updateLog && u.state !== "store") {
    const log = el("details", "sub");
    log.append(el("summary", "", _("Update log")));
    const pre = el("pre", "");
    pre.style.cssText = "white-space:pre-wrap;font-size:11px;max-height:30vh;overflow:auto";
    pre.textContent = NATIVE.updateLog() || "—";
    log.appendChild(pre);
    c.appendChild(log);
  }
}
let appUpdateCard = null;  // the open update sheet's card
function appUpdateSheet() {
  const u = appUpdate();
  if (!u) return;
  openSheet((c) => { appUpdateCard = c; appUpdateBody(c, u); });
  onSheetClosed = () => { appUpdateCard = null; onSheetClosed = null; };
}
// The app reports each step of its update (Updater.java): the More tab's App row and an open update sheet follow it,
// also for the daily check that runs without a tap.
window.aliceUpdate = (s) => {
  if (appUpdateCard && appUpdateCard.isConnected && !$("#sheet").hidden) { appUpdateCard.replaceChildren(); appUpdateBody(appUpdateCard, s); }
  if (S.tab === "more") drawMoreTop();
};
async function themeSheet() {
  const v = await pickSheet(_("Appearance"), "", [["system", _("System"), _("Follows the phone's setting")], ["light", _("Light")], ["dark", _("Dark")]], theme());
  if (!v) return;
  try { localStorage.setItem("alice-theme", v); } catch (e) { /* private window */ }
  applyTheme();
  drawMoreTop();
}

/* ------------------------------------------------------------------ Automations */
// a list of [label, value] lines; an empty value leaves its line out
function mxDl(lines) {
  const dl = el("dl", "mx-dl");
  for (const [k, val] of lines) if (val) dl.append(el("dt", "", k), el("dd", "", String(val)));
  return dl;
}
// One delete rule (#1151), as on the computer: a tap shows the item with Delete inside, Delete goes at once, and the
// toast offers Undo when the server handed back how to put it back (x.undo); sxGone is the computer's own (settings.js).
// change: when given, a Change button that hands the item back to its page to be written again.
function mxOpenItem(title, lines, del, gone, again, path, change) {
  return openSheet((c) => {
    c.append(el("h3", "", title));
    c.appendChild(mxDl(lines));
    const row = el("div", "btns");
    row.append(btn("btn", _("Close"), () => closeSheet(false)));
    if (change) row.append(btn("btn", _("Change"), () => { closeSheet(false); change(); }));
    row.append(btn("btn d", _("Delete"), async () => {
      closeSheet(true);
      const x = await del();
      if (!x || x.ok === false) { toast((x && x.error) || _("failed")); return; }
      sxGone(gone, path || "/api/automations/action", x.undo, again);
      again();
    }));
    c.appendChild(row);
  });
}

function openAutomations() {
  push("more", _("Automations"), (body, entry) => {
    mxPage(entry);
    const call = (action, extra) => api("/api/automations/action", Object.assign({ action }, extra || {}));
    const flip = (action, id) => async (on) => {
      const r = await call(action, { id, on });
      if (!r || r.ok === false) { toast((r && r.error) || _("failed")); return false; }
    };
    const wakeLines = (w) => [[_("When"), w.when], [_("Only if"), w.only_if], [_("ALICE"), w.then], [w.notify ? _("Message") : _("What to do"), w.task],
      [_("How often"), w.every ? _("every time") : _("once")], [_("Waits until"), w.until]];
    // the row being changed, { kind, id }: its sentence goes back in the box and Save replaces it, as on the computer
    let target = null;
    const draw = async () => {
      target = null;  // a redraw makes a new box, so a half-done change ends with it
      const d = await api("/api/automations");
      body.replaceChildren();
      body.appendChild(el("p", "mx-lead", _("Tell ALICE what to watch for, or what to do at a time. It works out which one you mean.")));
      if (!d.core_running) {
        const go = ALICE_WEB ? null : btn("mx-btn", _("Start the core"), async () => { await api("/api/system/action", { action: "start" }); toast(_("Starting")); setTimeout(draw, 3000); });
        mxNote(body, _("The core isn't running. Rules and tasks run while the core runs."), go);
      }
      const inp = mxEntry(body, _("What should I tell you about? Or: every morning at 9…"), async (text) => {
        // The server decides whether the sentence is a task (at a time), a rule (tell me when something happens) or a
        // wake (do something when it happens, #1970), in any language (#1120).
        const r = await call("parse", { text });
        if (!r || !r.ok) { toast((r && r.error) || _("I didn't understand")); return false; }
        const isTask = r.kind === "task", isWake = r.kind === "wake";
        // the readable view, as on the computer: the raw rule has no condition line and the raw task only a cron
        const v = r.view || {};
        const lines = isWake ? wakeLines(v) : isTask ? [[_("When"), v.when], [_("First run"), v.next], [_("What to do"), v.prompt]]
          : [[_("Condition"), v.condition], [_("Message"), v.message]];
        const ok = await openSheet((c) => {
          c.append(el("h3", "", _("What I understood")));
          c.appendChild(mxDl(lines));
          const row = el("div", "btns");
          row.append(btn("btn", _("Cancel"), () => closeSheet(false)), btn("btn acc", _("Save"), () => closeSheet(true)));
          c.appendChild(row);
        });
        if (!ok) return false;
        const s = await call(isWake ? "wake_add" : isTask ? "task_add" : "rule_add",
          Object.assign(isWake ? { wake: r.wake } : isTask ? { task: r.task } : { rule: r.rule }, target ? { replace: target } : {}));
        if (!s || !s.ok) { toast((s && s.error) || _("could not save")); return false; }
        target = null;
        toast(_("Saved"));
        draw();
        return true;
      });
      // isTask picks the kind of the computer's { kind, id }
      const change = (item, isTask) => () => {
        const kind = isTask ? "task" : `rule`;  // a template string: the quoted word was the old list class
        target = { kind, id: item.id };
        inp.value = item.text;
        inp.focus();
        toast(kind === "task" ? _("Editing the task: {text}", { text: item.text }) : _("Editing the rule: {text}", { text: item.text }));
      };

      const rs = mxSec(body, _("Rules"), (d.rules || []).length ? "" : _("None yet."));
      for (const r of d.rules || []) {
        mxItem(rs, r.text, r.condition, {
          off: !r.enabled,
          sw: mxSwitch(r.enabled, r.text, flip("rule_enable", r.id)),
          onOpen: () => mxOpenItem(r.text, [[_("Condition"), r.condition], [_("Message"), r.message]],
            () => call("rule_rm", { id: r.id }), _("rule deleted"), draw, "", change(r, false)),
        });
      }
      const ts = mxSec(body, _("Scheduled tasks"), (d.tasks || []).length ? "" : _("None. Write something like “summarize Discord every morning at 9” above."));
      for (const t of d.tasks || []) {
        mxItem(ts, t.text, t.when + (t.enabled && t.next ? _(" · next {when}", { when: t.next }) : ""), {
          off: !t.enabled,
          sw: mxSwitch(t.enabled, t.text, flip("task_enable", t.id)),
          onOpen: () => mxOpenItem(t.text, [[_("When"), t.when], [_("Next run"), t.enabled ? t.next : ""], [_("What to do"), t.prompt]],
            () => call("task_rm", { id: t.id }), _("task deleted"), draw, "", change(t, true)),
        });
      }
      const ws = mxSec(body, _("When this happens, do that"), (d.wakes || []).length ? "" : _("None. Write something like “when a zip arrives in Downloads, unpack it” above."));
      for (const w of d.wakes || []) {
        mxItem(ws, w.text, [w.when, w.only_if && _("only if: {checks}", { checks: w.only_if }), sxWakeState(w)].filter(Boolean).join(" · "), {
          off: !w.enabled,
          sw: mxSwitch(w.enabled, w.text, flip("wake_enable", w.id)),
          onOpen: () => mxOpenItem(w.text, [...wakeLines(w), [_("State"), sxWakeState(w)]], () => call("wake_rm", { id: w.id }), _("deleted"), draw),
        });
      }
      if ([d.rules, d.tasks, d.wakes].some((x) => (x || []).length)) body.appendChild(el("p", "mx-foot", _("Tap one to see, change or delete it.")));
    };
    entry.refresh = draw;
    draw();
  }, _("More"));
}

/* ------------------------------------------------------------------ Notes */
function openNotes() {
  push("more", _("Notes"), (body, entry) => {
    mxPage(entry);
    const draw = async () => {
      // only the notes: the morning summary's schedule is under Automations, not text to show here (#1158, item 44)
      const d = (await api("/api/notes")) || {};
      body.replaceChildren();
      mxEntry(body, _("New note"), async (text) => {
        const r = await api("/api/notes/action", { action: "add", text });
        if (!r || r.ok === false) { toast((r && r.error) || _("could not save")); return false; }
        draw();
        return true;
      });
      const ns = mxSec(body, _("Notes · {n}", { n: d.total || 0 }), (d.notes || []).length ? "" : _("No notes yet. Say “take a note: …” or write here."));
      for (const n of d.notes || []) {
        mxItem(ns, n.text, "", {
          time: rel(n.ts),
          onOpen: () => mxOpenItem(_("Note"), [["", n.text]], () => api("/api/notes/action", { action: "remove", ts: n.ts }),
            _("note deleted"), draw, "/api/notes/action"),
        });
      }
    };
    entry.refresh = draw;
    draw();
  }, _("More"));
}

/* ------------------------------------------------------------------ Health */
function openHealth() {
  push("more", _("Health"), async (body, entry) => {
    mxPage(entry);
    const d = await api("/api/assistant");
    const checks = (d && d.checks) || [];
    if (!checks.length) { body.appendChild(el("p", "mx-lead", _("Could not get the status."))); return; }
    const bad = checks.filter((c) => c.status === "fail").length, warn = checks.filter((c) => c.status === "warn").length;
    body.appendChild(el("p", "mx-lead", bad || warn ? _("{bad} failing, {warn} to look at, {ok} fine.", { bad, warn, ok: checks.length - bad - warn }) : _("Everything ALICE checks is fine.")));
    const order = { fail: 0, warn: 1, ok: 2, off: 3 };
    const state = { fail: "bad", warn: "warn", ok: "ok", off: "off" };
    const list = mxSec(body, "");
    for (const c of checks.slice().sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9))) {
      mxItem(list, c.name, c.detail, { state: state[c.status] || "off", fix: c.fix && c.status !== "ok" ? c.fix : "" });
    }
  }, _("More"));
}

// m.js's tab table points at the function, so the new one draws the tab
RENDER.more = () => renderMore();
