/* Settings, the System pages: Health, Core, Usage and Activity. Built with the kit in settings.js. Setup is gone since #1154:
   each of its parts is on the page it belongs to. */

/* A job on /api/setup that may run for a while (measuring the models, trying the providers, a sign-in): the last line it
   printed and a moving bar while it runs, its error when it failed. */
function sxJob(j) {
  const box = el("div", "sx-job");
  if (j.state === "running") box.append(sxMeter(0, true), sxText("p", "sx-job-l", (j.lines || []).slice(-1)[0] || _("starting…")));
  else if (j.state === "error") box.appendChild(sxNote(j.error || "", "bad"));
  return box;
}
const sxSetup = (action, extra) => api("/api/setup/action", Object.assign({ action }, extra || {}));
// The answer of a setup action: its error as a toast, or the message on success.
const sxDone = (msg) => (r) => {
  if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return false; }
  if (msg) toast(typeof msg === "function" ? msg(r) : msg);
  return true;
};

/* ================================================================== Health */
// The checks of alice/doctor.py that look at the person's own computer, by the names they show; on the web they are apart.
const SX_PC_CHECKS = new Map([[_("Computer use"), "screen"], [_("Screen reading (OCR)"), "screen"], [_("Welcome back"), "speaker"], [_("Live voice"), "hey"]]);
SX_DRAW.health = async () => {
  const d = (await api("/api/assistant")) || {};
  const mine = (d.checks || []).filter((c) => ALICE_WEB && SX_PC_CHECKS.has(c.name));
  const checks = (d.checks || []).filter((c) => !mine.includes(c));
  const by = (st) => checks.filter((c) => c.status === st);
  const bad = [...by("fail"), ...by("warn")], ok = by("ok"), off = by("off");
  const page = sxPage(_("Health"), _("Are ALICE's parts working? Problems are at the top, with how to fix them. Trying the model providers is on the Models page."));
  page.appendChild(sxFigures([[bad.length, _("need attention"), bad.length ? "warn" : "ok"], [ok.length, _("working"), "ok"], [off.length, _("off"), "off"]]));
  const item = (c) => {
    // what the machine misses, without the command that would add it: on the web the machine isn't the person's
    const detail = ALICE_WEB ? String(c.detail || "").replace(/: (sudo|apt|brew|pip) [^;]*/g, "") : c.detail;
    const it = sxItem(c.name, detail, [], { dot: c.status === "fail" ? "bad" : c.status });
    const fix = ALICE_WEB && /\b(sudo|apt|brew|pip) /.test(c.fix) ? _("Whoever runs this server takes care of that.") : c.fix;
    if (fix && c.status !== "ok") it.querySelector(".sx-item-w").appendChild(sxText("p", "sx-item-fix", fix));
    return it;
  };
  if (bad.length) { const s = sxSection(page, _("Needs attention")); bad.forEach((c) => s.appendChild(item(c))); }
  if (ok.length) { const s = sxSection(page, _("Working")); ok.forEach((c) => s.appendChild(item(c))); }
  if (off.length) page.appendChild(sxDisclose(_("Off ({n})", { n: off.length }), (b) => off.forEach((c) => b.appendChild(item(c)))));
  if (mine.length) {
    const s = sxSection(page, _("On your own computer"));
    for (const why of new Set(mine.map((c) => SX_PC_CHECKS.get(c.name)))) {
      const box = s.appendChild(el("div"));
      for (const c of mine) if (SX_PC_CHECKS.get(c.name) === why) box.appendChild(sxLine(c.name, ""));
      pcOnly(box, why);
    }
  }
  return page;
};

/* ================================================================== Core */
const SX_CORE_MODES = { auto: _("Automatic"), normal: _("Normal"), dev: _("Development"), flight: _("Flight"), quiet: _("Quiet") };
/* On the web there is nothing to start or stop: her core runs in her own place on the server, with the page. What it
   listens to, shows and installs is the computer's. */
SX_DRAW.system = async () => {
  const page = sxPage(_("Core"), ALICE_WEB ? _("The part of ALICE that runs in the background: notifications, scheduled tasks and rules. On the server it runs for you by itself.")
    : _("The part of ALICE that runs in the background: listening for \"Hey Alice\", notifications, scheduled tasks, ")
    + _("rules. It is the ALICE icon in the tray. It keeps running when you close this window."));
  const body = el("div");
  const parts = el("div");  // drawn once: the state above is drawn again every few seconds
  page.append(body, parts);
  let busy = false;
  const [setup0, v] = await Promise.all([api("/api/setup"), sxValues()]);
  const setup = setup0 || {};
  sxCoreParts(parts, v);
  const act = async (action, extra, msg) => {
    const r = await api("/api/system/action", Object.assign({ action }, extra || {}));
    if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return false; }
    if (msg) toast(msg);
    load();
    return true;
  };
  // Made once and put back at every redraw, so the button stays pressed while it works and its answer stays on the page.
  const freed = el("div");
  freed.setAttribute("role", "status");
  const freeLine = sxLine(_("Free up memory"), _("Before a game or a local model: closes what ALICE isn't using right now. It comes back by itself when she needs it."),
    sxBtn(_("Free up"), async () => {
      freed.replaceChildren(sxMeter(0, true));
      const r = await api("/api/system/action", { action: "free_memory" });
      freed.replaceChildren(r && r.ok ? sxNote(r.text) : sxNote((r && r.error) || _("didn't work"), "bad"));
    }));
  const draw = (d) => {
    body.replaceChildren();
    const c = d.core || {};
    const now = sxSection(body, _("State"));
    const state = c.busy ? c.busy + "…" : c.running ? _("Working") : _("Not running");
    const voiceTxt = !c.running ? "" : c.voice === "listening" ? _(" · listening for \"Hey Alice\"")
      : ALICE_WEB ? "" : c.voice === "no-mic" ? _(" · no microphone found, it only reads notifications aloud") : _(" · voice off");
    const sub = c.running ? _("focus: {mode}", { mode: SX_CORE_MODES[c.mode] || c.mode || "?" }) + (c.forced ? _(" (set by hand)") : "") + voiceTxt
      : ALICE_WEB ? _("Notifications and scheduled tasks aren't running right now. It starts by itself.") : _("Notifications, tasks and the voice assistant aren't running.");
    const acts = ALICE_WEB ? null : c.busy ? sxMeter(0, true)
      : c.running ? sxActions(sxBtn(_("Restart"), () => act("restart")), sxBtn(_("Stop"), () => act("stop")))
      : sxBtn(_("Start"), () => act("start"), "p");
    const stateLine = sxLine(state, sub, acts, { state: c.running ? "ok" : "off" });
    // the process id is for someone looking at the task manager, not a line of its own (#1158, item 7)
    if (c.running && c.pid) stateLine.title = _("Process id: {pid}", { pid: c.pid });
    now.append(
      stateLine,
      pcLine(sxLine(_("Start when I log in"), _("When you log in, the core starts by itself without opening a window."),
        sxSwitch(!!c.autostart, (on) => act("autostart", { on }, on ? _("auto-start set up") : _("auto-start removed")))), "setting"),
      // "Focus", not "Mode": the permission mode is another thing (#1154). Quiet is what the phone calls Do not disturb.
      sxLine(_("Focus"), ALICE_WEB ? _("What you are doing, so ALICE knows when to keep quiet. Quiet is the phone's Do not disturb.")
        : _("What you are doing, so ALICE knows when to keep quiet. Automatic: it switches by itself while a game, flight or code is open; if you choose by hand, it stays. Quiet is the phone's Do not disturb."),
        sxOptions((d.modes || []).filter((m) => !ALICE_WEB || m !== "flight").map((m) => [m, SX_CORE_MODES[m] || m]), c.forced || "auto",
          (mode) => act("mode", { mode }, _("Focus: {mode}", { mode: SX_CORE_MODES[mode] || mode })), _("Focus"), { lazy: true }), { stack: (d.modes || []).length > 4 }));
    if (!ALICE_WEB) now.append(freeLine, freed);
    const pk = sxSection(body, _("Packages"));
    // A missing one gets the same Install button as on Voice, not a pip command (#1158)
    for (const p of d.packages || []) {
      const get = p.ok ? null : sxBtn(_("Install"), () => act("install", { name: p.name }, _("installing {name}", { name: p.name })));
      if (get) get.disabled = !!c.busy;
      pk.appendChild(sxItem(p.name, p.why, get ? [get] : [], { dot: p.ok ? "ok" : "off", off: !p.ok }));
    }
    if ((d.packages || []).some((p) => !p.ok)) pk.appendChild(sxNote(_("The missing ones are optional; each one adds what its line says.")));
    const last = d.installed || {};
    if (last.name && !c.busy) {
      pk.appendChild(sxNote(last.ok ? _("{name} installed. Restart the core to use it.", { name: last.name })
        : _("Could not install {name}: {error}", { name: last.name, error: last.error || _("unknown error") }), last.ok ? "" : "bad"));
    }
    pcOnly(pk, "setting");
    // optional features and the Windows shortcut were on Setup (#1154)
    // the features dialog, the wizard and the Start menu shortcut are the computer's own
    if (!SX_PHONE) {
      const feat = sxSection(body, _("Features"));
      const wizard = sxBtn(_("Setup wizard"), () => openWizard(0));
      feat.appendChild(pcLine(sxLine(_("Optional features"), _("Voice, computer control, browser, background core, phone app: install what you need."),
        sxActions(sxBtn(_("Manage features"), () => openFeatures().then(() => setTimeout(load, 300)), "p"), !ALICE_WEB && wizard)), "setting"));
      if (ALICE_WEB) feat.appendChild(sxLine(_("Setup wizard"), _("The language and a model, step by step, as on your first visit."), wizard));
      if (setup.windows || ALICE_WEB) {
        feat.appendChild(pcLine(sxLine(_("Desktop and Start menu"), _("Open ALICE by pressing the Windows key and typing \"ALICE\"."),
          sxBtn(_("Create the shortcut"), () => sxSetup("shortcut").then(sxDone(_("shortcut created"))))), "desktop"));
      }
    }
    if ((d.events || []).length) {
      const ev = sxSection(body, _("Recent events"));
      const log = el("ol", "sx-log");
      for (const e of d.events) {
        const li = el("li", e.severity === "warn" || e.severity === "critical" ? "is-warn" : "");
        const t = new Date(e.ts * 1000);
        li.append(sxText("time", "", t.toLocaleString(ALICE_LOCALE, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })),
          sxText("span", "", e.title + " · " + e.kind + (e.body ? " · " + e.body : "")));
        log.appendChild(li);
      }
      ev.appendChild(log);
    }
    return !!c.busy;
  };
  // A redraw while a control has the keyboard focus would drop it (Tab or the arrows on Focus); it waits for it to move on.
  async function load() {
    const d = await api("/api/system");
    if (!d) return true;
    if (body.childElementCount && !(d.core || {}).busy && body.contains(document.activeElement)) return true;
    busy = draw(d);
    return true;
  }
  await load();
  sxPoll(body, load, () => (busy ? 800 : 5000));
  return page;
};

/* What the core starts besides itself (config.toml [hud] and [timeline], #1158). It reads these when it starts. */
function sxCoreParts(parts, v) {
  const restart = _("The core reads these when it starts: restart it above after a change.");
  const hud = sxSection(parts, _("On-screen HUD"), _("Threat arrows, edge glow and cards over the game and the desktop. Clicks go through it and it takes no focus. A game in exclusive fullscreen hides it: use a borderless window.") + " " + restart);
  const pct = [["0.6", "60%"], ["0.75", "75%"], ["0.92", "92%"], ["1", "100%"]];
  hud.append(
    sxLine(_("Show the HUD"), _("The core starts it and starts it again if it stops"), sxOnOff(v, "hud", "enabled", _("Show the HUD"))),
    sxLine(_("What it shows"), _("Automatic: in a game only threats and warnings, on the desktop everything"),
      sxOptions([["auto", _("Automatic")], ["all", _("Everything")], ["game", _("Game")], ["quiet", _("Only critical")]], v["hud.mode"] || "auto",
        (x) => sxSet("hud", "mode", x, _("What it shows")), _("What it shows")), { stack: true }),
    sxLine(_("Screen"), "", sxOptions([["0", _("Main")], ["1", _("Second")], ["2", _("Third")]], String(v["hud.monitor"] ?? 0),
      (x) => sxSet("hud", "monitor", Number(x), _("Screen")), _("Screen"))),
    sxLine(_("Opacity"), "", sxOptions(pct, String(v["hud.opacity"] ?? 0.92), (x) => sxSet("hud", "opacity", Number(x), _("Opacity")), _("Opacity"))),
    sxLine(_("Hide or bring back"), "", sxHotkey(v, "hud", "hotkey", _("Hide or bring back"))),
    sxLine(_("Next view"), _("Goes through what it shows"), sxHotkey(v, "hud", "mode_hotkey", _("Next view"))),
    sxLine(_("Missed notifications"), _("Shows the last ones it didn't show"), sxHotkey(v, "hud", "history_hotkey", _("Missed notifications"))));
  pcOnly(hud, "desktop");
  if (v["timeline.supported"] === false && !ALICE_WEB) return;  // only Windows says which window is in front and where it is
  const tl = sxSection(parts, _("Screen text timeline"), _("Keeps the text on your screen, encrypted, so you can ask \"find the link shared on Discord last week\". No pictures are kept; nothing in games, password managers and private browser windows.") + " " + restart);
  tl.append(
    sxLine(_("Keep a timeline"), "", sxOnOff(v, "timeline", "enabled", _("Keep a timeline"))),
    sxLine(_("Every"), _("Seconds between two reads of the screen"),
      sxOwn(v, "timeline", "every", _("Every"), [["15", "15"], ["30", "30"], ["60", "60"], ["120", "120"]], 30, 5, 3600), { stack: true }),
    sxLine(_("Keep for"), _("Days; older text is deleted"),
      sxOwn(v, "timeline", "keep_days", _("Keep for"), [["7", "7"], ["30", "30"], ["90", "90"]], 30, 1, 365), { stack: true }));
  pcOnly(tl, "screen");
}

/* ================================================================== Usage */
/* Today or the last seven days, picked at the top (#1158); this week also has a bar per day. The subscription quotas
   (sxQuotas, settings-connect.js) are shown here too, read only, since "how much is left" is a usage question. */
let SX_USAGE_SPAN = "today";
SX_DRAW.usage = async () => {
  const data = await api("/api/usage");
  const week = SX_USAGE_SPAN === "week";
  const page = sxPage(week ? _("Usage this week") : _("Usage today"), _("Requests per model, and how much of the input came from the cache, which is cheaper and faster."));
  page.appendChild(sxOptions([["today", _("Today")], ["week", _("Last 7 days")]], SX_USAGE_SPAN, (v) => { SX_USAGE_SPAN = v; sxRedraw(); }, _("Period")));
  const entries = Object.entries((data && (week ? data.week : data.today)) || {}).sort(([, a], [, b]) => (b.requests || 0) - (a.requests || 0));
  const k = (n) => decimal(((n || 0) / 1000).toFixed(1));
  const pct = (r) => (r.prompt_tokens ? Math.round((100 * (r.cached_tokens || 0)) / r.prompt_tokens) : 0);
  if (!entries.length) page.appendChild(sxEmpty(week ? _("No requests in the last 7 days.") : _("No requests today yet.")));
  else {
    const sum = entries.reduce((a, [, r]) => {
      for (const f of ["requests", "errors", "prompt_tokens", "cached_tokens", "cache_write_tokens", "completion_tokens"]) a[f] += r[f] || 0;
      return a;
    }, { requests: 0, errors: 0, prompt_tokens: 0, cached_tokens: 0, cache_write_tokens: 0, completion_tokens: 0 });
    const figs = sxFigures([[sum.requests, _("requests")], [sum.errors, _("errors"), sum.errors ? "warn" : ""],
      [k(sum.prompt_tokens) + "k", _("input")], [k(sum.completion_tokens) + "k", _("output")], [pct(sum) + "%", _("from the cache")]]);
    figs.title = _("The share of input read from the cache. Expected to be high in long chats; it drops when the model changes often.");
    page.appendChild(figs);
    if (sum.cache_write_tokens) page.appendChild(sxNote(_("{k}k tokens were written to the cache for the next requests.", { k: k(sum.cache_write_tokens) })));
    if (week) {
      const byDay = sxSection(page, _("By day"));
      const days = (data && data.days) || [];
      const top = Math.max(1, ...days.map((x) => x.requests || 0));
      for (const x of days) {
        const meter = el("span", "sx-quality");
        meter.appendChild(sxMeter((x.requests || 0) / top));
        const name = new Date(x.day + "T12:00:00").toLocaleDateString(ALICE_LOCALE, { weekday: "short", day: "numeric", month: "short" });
        byDay.appendChild(sxItem(name, _("{requests} requests · {errors} errors · {k}k input", { requests: x.requests || 0, errors: x.errors || 0, k: k(x.prompt_tokens) }), [meter],
          { dot: x.errors ? "warn" : "" }));
      }
    }
    const s = sxSection(page, _("By model"));
    const max = Math.max(1, ...entries.map(([, r]) => r.requests || 0));
    for (const [ref, r] of entries) {
      const meter = el("span", "sx-quality");
      meter.appendChild(sxMeter((r.requests || 0) / max));
      s.appendChild(sxItem(ref, _("{requests} requests · {errors} errors · {k}k input", { requests: r.requests || 0, errors: r.errors || 0, k: k(r.prompt_tokens) })
        + (r.cached_tokens ? _(" (cache {pct}%)", { pct: pct(r) }) : "") + _(" · {k}k output", { k: k(r.completion_tokens) }), [meter],
      { mono: true, dot: r.errors ? "warn" : "" }));
    }
  }
  await sxQuotas(page);
  return page;
};
/* ================================================================== Activity */
/* What ALICE did on your behalf: what it sent to other people and the answers you didn't like. They were on Automations >
   Logs; they are a record, not settings, so they are here, with the developer's test set folded under Advanced (#1154). */
SX_DRAW.activity = async () => {
  const page = sxPage(_("Activity"), _("What ALICE sent on your behalf, and answers you didn't like."));
  const d = await api("/api/logs");
  if (!d) { page.appendChild(sxNote(_("Could not read the status."), "bad")); return page; }
  const act = (action, extra) => api("/api/logs/action", Object.assign({ action }, extra || {}));

  const sent = sxSection(page, _("Sent ({n})", { n: d.sent.length }));
  if (!d.sent.length) sent.appendChild(sxEmpty(_("ALICE hasn't sent anything to anyone yet.")));
  for (const r of d.sent) {
    sent.appendChild(sxItem(r.summary, `${r.when} · ${r.tool} · ${r.status}` + (r.detail && r.outcome !== "sent" ? ": " + r.detail : ""), [],
      { dot: r.outcome === "sent" ? "ok" : "warn" }));
  }
  const fb = sxSection(page, _("Answers you didn't like ({n})", { n: d.feedback.length }));
  if (!d.feedback.length) fb.appendChild(sxEmpty(_("None. Use 👎 under an answer in a chat, or say \"that answer was bad\".")));
  for (const f of d.feedback) {
    fb.appendChild(sxItem(f.say || "?", `${f.when}${f.source ? " · " + f.source : ""}` + _(" · answer: {text}", { text: f.reply }) + (f.note ? _(" · note: {text}", { text: f.note }) : "")));
  }

  // the test set is a developer's tool: folded away under Advanced (#1154)
  const box = el("div");
  page.appendChild(sxDisclose(_("Advanced: the test set"), (b) => {
    b.append(sxText("p", "sx-sec-n", _("Every answer you didn't like goes into the test set; ")
      + _("\"Run the tests\" asks those again and shows whether they got better.")), box);
  }, (d.run || {}).state === "running"));
  const draw = (r) => {
    box.replaceChildren();
    const last = d.last_run ? _(" · last run {when}: {passed}/{total} passed", { when: d.last_run.when, passed: d.last_run.passed, total: d.last_run.total }) : "";
    let ctl;
    if (r.state === "running") ctl = sxBtn(_("Stop"), () => act("eval_stop").then(tick));
    else {
      const add = sxBtn(_("Add from voice.log"), () => act("eval_from_log", { n: 20 }).then((x) => { toast(x && x.ok ? _("{n} cases added", { n: x.added }) : _("could not add")); sxRedraw(); }), "q");
      add.title = _("Add your last 20 voice requests as cases");
      ctl = sxActions(add, sxBtn(_("Open the file"), () => act("eval_open").then((x) => { if (ownOpened(x)) return; if (!x || !x.ok) toast((x && x.error) || _("could not open")); }), "q"),
        sxBtn(_("Run the tests"), () => act("eval_run").then((x) => { if (!x || !x.ok) toast((x && x.error) || _("didn't start")); return tick().then(() => sxPoll(box, tick, 1000)); }), "p"));
    }
    const line = sxLine(_("{n} cases", { n: d.cases }) + last, "", ctl, { stack: r.state !== "running" });
    if (ALICE_WEB && r.state !== "running") {  // voice.log is what "Hey Alice" heard
      pcOff(ctl.firstChild);
      line.querySelector(".sx-line-w").appendChild(needsPc("hey"));
    }
    box.appendChild(line);
    if (r.state === "running") {
      box.append(sxMeter(r.done / Math.max(1, r.total)), sxText("p", "sx-job-l", _("{done}/{total} · now: {current}", { done: r.done, total: r.total, current: r.current || "…" })));
    } else if (r.summary) {
      box.appendChild(sxNote(r.summary, r.state === "error" ? "bad" : ""));
    }
    for (const x of r.results || []) {
      box.appendChild(sxItem(x.label, _("{secs} s", { secs: x.seconds }) + ` · ${x.model || "?"}` + (x.passed ? "" : " · " + x.reasons.join("; ") + _(" · answer: {text}", { text: x.reply })),
        [], { dot: x.passed ? "ok" : "bad" }));
    }
    return r.state === "running";
  };
  // a run that ended while it was on screen: the page is drawn again so "last run" is fresh
  async function tick() {
    const r = await api("/api/logs/eval");
    if (!r) return true;
    const running = draw(r);
    if (!running && (r.state === "done" || r.state === "stopped")) sxRedraw();
    return running;
  }
  if (draw(d.run || {})) sxPoll(box, tick, 1000);
  return page;
};
