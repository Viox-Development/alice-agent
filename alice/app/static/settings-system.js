/* Settings, the System pages: Health, Core, Setup and Usage. Built with the kit in settings.js. */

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
SX_DRAW.health = async () => {
  const d = (await api("/api/assistant")) || {};
  const checks = d.checks || [];
  const by = (st) => checks.filter((c) => c.status === st);
  const bad = [...by("fail"), ...by("warn")], ok = by("ok"), off = by("off");
  const page = sxPage(_("Health"), _("Are ALICE's parts working? Problems are at the top, with how to fix them."));
  page.appendChild(sxFigures([[bad.length, _("need attention"), bad.length ? "warn" : "ok"], [ok.length, _("working"), "ok"], [off.length, _("off"), "off"]]));
  const item = (c) => {
    const it = sxItem(c.name, c.detail, [], { dot: c.status === "fail" ? "bad" : c.status });
    if (c.fix && c.status !== "ok") it.querySelector(".sx-item-w").appendChild(sxText("p", "sx-item-fix", c.fix));
    return it;
  };
  if (bad.length) { const s = sxSection(page, _("Needs attention")); bad.forEach((c) => s.appendChild(item(c))); }
  if (ok.length) { const s = sxSection(page, _("Working")); ok.forEach((c) => s.appendChild(item(c))); }
  if (off.length) page.appendChild(sxDisclose(_("Off ({n})", { n: off.length }), (b) => off.forEach((c) => b.appendChild(item(c)))));

  // Try the providers (alice doctor)
  const sec = sxSection(page, _("Try the model providers"), _("Sends a short request to each provider and tries the decision engine (alice doctor)."));
  const box = el("div");
  sec.appendChild(box);
  const mark = { ok: "ok", warn: "warn", off: "off", fail: "bad", skip: "off" };
  const draw = (doc) => {
    box.replaceChildren();
    const run = sxBtn(doc.state === "running" ? _("Trying…") : doc.result ? _("Try again") : _("Try all"),
      () => sxSetup("doctor_run").then(() => tick()).then(() => sxPoll(box, tick, 1000)), "p");
    run.disabled = doc.state === "running";
    box.append(sxActions(run), sxJob(doc));
    if (doc.state === "done" && doc.result) {
      for (const p of doc.result.providers || []) box.appendChild(sxItem(p.name, (p.model ? p.model + " · " : "") + p.detail, [], { dot: mark[p.status] || "off" }));
      box.appendChild(sxItem(_("decision engine"), doc.result.decider, [], { dot: doc.result.decider_ok ? "ok" : "bad" }));
    }
    return doc.state === "running";
  };
  const tick = () => api("/api/setup").then((s) => (s ? draw(s.doctor || {}) : false));
  tick().then((running) => { if (running) sxPoll(box, tick, 1000); });
  return page;
};

/* ================================================================== Core */
const SX_CORE_MODES = { auto: _("Automatic"), normal: _("Normal"), dev: _("Development"), flight: _("Flight"), quiet: _("Quiet") };
// "<scroll_lock>" -> "Scroll Lock", "<ctrl>+<alt>+a" -> "Ctrl + Alt + A"
function keyName(k) {
  return String(k).split("+").map((p) => p.replace(/[<>]/g, "").split("_")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ")).join(" + ");
}
SX_DRAW.system = async () => {
  const page = sxPage(_("Core"), _("The part of ALICE that runs in the background: listening for \"Hey Alice\", notifications, scheduled tasks, ")
    + _("rules. It is the ALICE icon in the tray. It keeps running when you close this window."));
  const body = el("div");
  page.appendChild(body);
  const mic = sxMicTest();  // made once: a running test isn't reset while the state refreshes
  let busy = false;
  const act = async (action, extra, msg) => {
    const r = await api("/api/system/action", Object.assign({ action }, extra || {}));
    if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return false; }
    if (msg) toast(msg);
    load();
    return true;
  };
  const draw = (d) => {
    body.replaceChildren();
    const c = d.core || {};
    const v = d.voice || {};
    const now = sxSection(body, _("State"));
    const state = c.busy ? c.busy + "…" : c.running ? _("Working") : _("Not running");
    const voiceTxt = !c.running ? "" : c.voice === "listening" ? _(" · listening for \"Hey Alice\"")
      : c.voice === "no-mic" ? _(" · no microphone found, it only reads notifications aloud") : _(" · voice off");
    const sub = c.running ? _("mode: {mode}", { mode: SX_CORE_MODES[c.mode] || c.mode || "?" }) + (c.forced ? _(" (set by hand)") : "") + `${voiceTxt} · pid ${c.pid}`
      : _("Notifications, tasks and the voice assistant aren't running.");
    const acts = c.busy ? sxMeter(0, true)
      : c.running ? sxActions(sxBtn(_("Restart"), () => act("restart")), sxBtn(_("Stop"), () => act("stop")))
      : sxBtn(_("Start"), () => act("start"), "p");
    now.append(
      sxLine(state, sub, acts, { state: c.running ? "ok" : "off" }),
      sxLine(_("Start when I log in"), _("When you log in, the core starts by itself without opening a window."),
        sxSwitch(!!c.autostart, (on) => act("autostart", { on }, on ? _("auto-start set up") : _("auto-start removed")))),
      sxLine(_("Mode"), _("Automatic: it switches by itself while a game, flight or code is open. If you choose by hand, it stays."),
        sxOptions((d.modes || []).map((m) => [m, SX_CORE_MODES[m] || m]), c.forced || "auto",
          (mode) => act("mode", { mode }, _("mode: {mode}", { mode: SX_CORE_MODES[mode] || mode }))), { stack: (d.modes || []).length > 4 }));
    const voice = sxSection(body, _("Voice assistant"));
    voice.append(
      sxLine(_("Talk with \"Hey Alice\""),
        _("Turning it on restarts the core, which starts listening to the microphone.") + (v.ptt_key ? _(" Push-to-talk key: {key}.", { key: keyName(v.ptt_key) }) : ""),
        sxSwitch(!!v.enabled, (on) => act("voice", { on }, on ? _("voice assistant starting") : _("voice assistant turned off")))),
      sxLine(_("Microphone"), (v.mic ? _("found") : _("not found")) + _(" · speech to text: ") + ((v.stt || []).join(", ") || _("none (enter a Groq or Gemini key)")),
        sxDot(v.mic ? "ok" : "bad")),
      mic);
    const pk = sxSection(body, _("Packages"));
    for (const p of d.packages || []) pk.appendChild(sxItem(p.name, p.why, [], { dot: p.ok ? "ok" : "off", off: !p.ok }));
    if ((d.packages || []).some((p) => !p.ok)) pk.appendChild(sxNote(_("The missing ones are optional. To install: pip install \"alice-harness[voice]\"")));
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
  // A redraw while a control has the keyboard focus would drop it (Tab or the arrows on Mode); it waits for it to move on.
  async function load() {
    const d = await api("/api/system");
    if (!d) return true;
    if (body.childElementCount && !(d.core || {}).busy && body.contains(document.activeElement) && !mic.contains(document.activeElement)) return true;
    busy = draw(d);
    return true;
  }
  await load();
  sxPoll(body, load, () => (busy ? 800 : 5000));
  return page;
};
/* The microphone test: five seconds of speech, the level live, and what ALICE heard. */
function sxMicTest() {
  const box = el("div", "sx-mic");
  const draw = (s) => {
    box.replaceChildren();
    const b = sxBtn(s.state === "listening" ? _("listening… {n}", { n: Math.ceil(s.left || 0) }) : s.state === "transcribing" ? _("transcribing…") : _("Test"),
      () => api("/api/system/action", { action: "mic_test" }).then(poll));
    b.disabled = s.state === "listening" || s.state === "transcribing";
    box.appendChild(sxLine(_("Microphone test"), _("Speak for 5 seconds; it shows the level and what ALICE hears."), b));
    if (s.state === "listening") box.appendChild(sxMeter(s.level || 0));
    else if (s.state === "done" || s.state === "error") {
      if (s.text) box.appendChild(sxText("p", "sx-quote", "“" + s.text + "”"));
      box.appendChild(sxNote(s.text ? _("heard{engine} · peak level {peak}", { engine: s.engine ? " (" + s.engine + ")" : "", peak: Number(s.peak).toFixed(3) }) : s.message,
        s.text ? "" : "bad"));
    }
    return s.state === "listening" || s.state === "transcribing";
  };
  let timer = 0, shown = false;
  function poll() {
    clearTimeout(timer);
    api("/api/system/mictest").then((s) => {
      if (!s || (shown && !box.isConnected)) return;
      shown = true;
      if (draw(s)) timer = setTimeout(poll, 150);
    });
  }
  poll();
  return box;
}

/* ================================================================== Setup */
SX_DRAW.setup = async () => {
  const page = sxPage(_("Setup"), _("One-time jobs and troubleshooting. If something doesn't work, start with \"Try all\"."));
  const body = el("div");
  page.appendChild(body);
  let running = false;
  const again = () => load();
  const draw = (d) => {
    body.replaceChildren();
    const feat = sxSection(body, _("Features"));
    feat.appendChild(sxLine(_("Optional features"), _("Voice, computer control, browser, background core, phone app: install what you need."),
      sxActions(sxBtn(_("Manage features"), () => openFeatures().then(() => setTimeout(again, 300)), "p"), sxBtn(_("Setup wizard"), () => openWizard(0)))));

    const mo = d.models || {};
    const ms = sxSection(body, _("Models"));
    ms.appendChild(sxLine(_("Measure the free models"), (mo.probed_at ? _("last measured: ") + mo.probed_at + ". " : _("not measured yet. "))
      + _("Tries each model with a real tool call and puts the fast, accurate ones first (~1-2 min)."),
      sxActions(
        !mo.auto && sxBtn(_("Switch to the automatic order"), () => sxSetup("models_auto").then(sxDone(_("the roles will be ordered by the measurements"))).then(again)),
        (() => { const b = sxBtn(mo.state === "running" ? _("measuring…") : _("Measure again"), () => sxSetup("models_refresh").then(sxDone()).then(again), "p"); b.disabled = mo.state === "running"; return b; })()),
      { stack: true }));
    ms.appendChild(sxJob(mo));
    if (mo.state === "done" && mo.result) ms.appendChild(sxNote(_("{working}/{total} models working", { working: mo.result.working, total: mo.result.total })));
    const chains = (mo.state === "done" && mo.result ? mo.result.chains : mo.chains) || {};
    for (const [role, refs] of Object.entries(chains)) {
      ms.appendChild(sxItem({ brain: _("main model"), fast: _("fast"), vision: _("vision") }[role] || role, (refs || []).slice(0, 5).join(" → ") || "-", [], { mono: true }));
    }

    const g = d.google || { steps: [] };
    const gs = sxSection(body, _("Google Calendar and Gmail"), g.client ? _("You can connect the calendar and Gmail accounts.")
      : _("At each step \"Open\" opens the right page; do it, then go to the next. At the end, choose the downloaded file here."));
    if (!g.client) {
      const ol = el("ol", "sx-steps-list");
      g.steps.forEach((st, i) => {
        const li = el("li");
        const w = el("div", "sx-steps-w");
        w.append(sxText("b", "", st.title), sxText("span", "", st.how));
        li.append(w, sxBtn(_("Open"), () => sxSetup("google_open", { step: i }), "q"));
        ol.appendChild(li);
      });
      gs.appendChild(ol);
      if (g.found_json) gs.appendChild(sxLine(_("Found in Downloads: ") + g.found_json, _("Is this the file you downloaded from Google?"),
        sxBtn(_("Use this"), () => sxSetup("google_client", { use_download: true }).then(sxDone(_("Google client saved"))).then(again), "p")));
      const id = sxField(_("Client ID (….apps.googleusercontent.com) or the JSON content"), "");
      const secret = sxField(_("Client secret"), "", { type: "password" });
      const row = el("div", "sx-entry");
      row.append(id, secret, sxBtn(_("Save"), () => sxSetup("google_client", { text: id.value, secret: secret.value }).then(sxDone(_("Google client saved"))).then(again), "p"));
      gs.appendChild(row);
    } else {
      gs.appendChild(sxLine(_("Google client saved ✓"), "", sxBtn(_("Connect the calendar"),
        () => api("/api/connect/auth", { name: "google_calendar" }).then((r) => toast((r && (r.note || r.error)) || _("check the browser"))))));
      const acc = sxField(_("Gmail account name (e.g. school)"), "");
      gs.appendChild(sxEntry(acc, sxBtn(_("Add Gmail"), () => api("/api/assistant/action", { action: "gmail_connect", account: acc.value.trim() })
        .then((x) => toast(x && x.ok ? _("The permission page opened in the browser") : (x && x.error) || _("could not start"))))));
    }

    const ph = d.phone || {};
    const ps = sxSection(body, _("Phone"));
    ps.appendChild(sxLine(_("ALICE on your phone"), _("Chat, voice typing, projects, computer control and approval notifications with the Android app. Works on the same Wi-Fi while the core runs."),
      sxSwitch(!!ph.enabled, (on) => sxSetup("phone_enable", { on }).then(sxDone(on ? _("phone bridge starting") : _("phone bridge turned off"))).then((ok) => { again(); return ok; }))));
    if (ph.enabled) {
      const box = el("div", "sx-phone");
      // As an image: the app's icon rule (svg { fill: none; stroke }) would repaint an inline SVG.
      if (ph.qr) { const q = el("img", "sx-qr"); q.alt = _("QR code"); q.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(ph.qr); box.appendChild(q); }
      const info = el("div", "sx-phone-w");
      const app = ph.app || {};
      info.append(
        sxText("p", "", _("Scan the QR code with the phone's camera. If the app is installed choose \"Open with ALICE\"; otherwise the page opens in the browser and offers to install the app.")),
        sxCode(ph.url || ""),
        sxText("p", "", app.available ? _("Android app {version} is ready on the computer. When a new version comes out, the app on the phone updates itself.", { version: app.version_name })
          : _("The Android app hasn't downloaded to the computer yet") + (app.error ? ` (${app.error})` : "") + _(". It downloads by itself once it's built on GitHub.")));
      if (!ph.qr_lib) info.appendChild(sxText("p", "", _("For the QR code: pip install qrcode")));
      info.appendChild(sxActions(sxBtn(_("New key"), () => sxSetup("phone_new_token").then(sxDone(_("the old address no longer works"))).then(again))));
      box.appendChild(info);
      ps.appendChild(box);
    }

    const dc = d.dcs || { dirs: [] };
    const installed = dc.dirs.some((x) => x.installed);
    const ds = sxSection(body, "DCS World");
    ds.appendChild(sxLine(_("Flight data and kneeboard"), dc.dirs.length
      ? dc.dirs.map((x) => x.path + (x.installed ? _(" ✓ installed") : _(" · not installed"))).join(" · ") + (dc.mission ? _(" · last mission: ") + dc.mission : "")
      : _("DCS Saved Games folder not found (DCS must have been opened once)."),
      dc.dirs.length ? sxActions(
        sxBtn(_("Write the kneeboard"), () => sxSetup("dcs_kneeboard").then(sxDone((r) => _("{n} pages written", { n: r.pages }) + (r.mission ? " (" + r.mission + ")" : ""))).then(again)),
        sxBtn(installed ? _("Remove") : _("Install"), () => sxSetup("dcs_install", { on: !installed }).then(sxDone(installed ? _("removed") : _("installed; restart DCS"))).then(again), installed ? "" : "p")) : null,
      { stack: dc.dirs.length > 0 }));

    const pl = d.plugins || { items: [], errors: [], dir: "" };
    const pls = sxSection(body, _("Plugins ({n})", { n: pl.items.length }), _("Your own tools") + ". " + _("As Python files in ") + pl.dir + _(". Changes apply when ALICE restarts."));
    const name = sxField(_("new plugin name"), "");
    pls.append(sxEntry(name, sxBtn(_("Create a template"), () => sxSetup("plugin_new", { name: name.value.trim() }).then(sxDone(_("created and opened"))).then(again))),
      sxActions(sxBtn(_("Open the folder"), () => sxSetup("plugin_folder").then(sxDone()))));
    for (const p of pl.items) pls.appendChild(sxItem(p.name + (p.version ? " " + p.version : ""), p.mode + " · " + (p.tools.join(", ") || "-"), [], { dot: "ok" }));
    for (const e of pl.errors) pls.appendChild(sxNote(e, "bad"));

    if (d.windows) {
      sxSection(body, _("Shortcut")).appendChild(sxLine(_("Desktop and Start menu"), _("Open ALICE by pressing the Windows key and typing \"ALICE\"."),
        sxBtn(_("Create the shortcut"), () => sxSetup("shortcut").then(sxDone(_("shortcut created"))))));
    }
    return (d.doctor || {}).state === "running" || mo.state === "running";
  };
  // doesn't redraw while you type, so the text isn't erased
  async function load() {
    const d = await api("/api/setup");
    if (!d) return true;
    if (body.querySelector("input:focus")) return true;
    running = draw(d);
    return true;
  }
  await load();
  sxPoll(body, () => (running ? load() : true), 1000);
  return page;
};

/* ================================================================== Usage */
SX_DRAW.usage = async () => {
  const data = await api("/api/usage");
  const page = sxPage(_("Usage today"), _("Requests per model today, and how much of the input came from the cache, which is cheaper and faster."));
  const entries = Object.entries((data && data.today) || {}).sort(([, a], [, b]) => (b.requests || 0) - (a.requests || 0));
  if (!entries.length) { page.appendChild(sxEmpty(_("No requests today yet."))); return page; }
  const k = (n) => decimal(((n || 0) / 1000).toFixed(1));
  const pct = (r) => (r.prompt_tokens ? Math.round((100 * (r.cached_tokens || 0)) / r.prompt_tokens) : 0);
  const sum = entries.reduce((a, [, r]) => {
    for (const f of ["requests", "errors", "prompt_tokens", "cached_tokens", "cache_write_tokens", "completion_tokens"]) a[f] += r[f] || 0;
    return a;
  }, { requests: 0, errors: 0, prompt_tokens: 0, cached_tokens: 0, cache_write_tokens: 0, completion_tokens: 0 });
  const figs = sxFigures([[sum.requests, _("requests")], [sum.errors, _("errors"), sum.errors ? "warn" : ""],
    [k(sum.prompt_tokens) + "k", _("input")], [k(sum.completion_tokens) + "k", _("output")], [pct(sum) + "%", _("from the cache")]]);
  figs.title = _("The share of input read from the cache. Expected to be high in long chats; it drops when the model changes often.");
  page.appendChild(figs);
  if (sum.cache_write_tokens) page.appendChild(sxNote(_("{k}k tokens were written to the cache for the next requests.", { k: k(sum.cache_write_tokens) })));
  const s = sxSection(page, _("By model"));
  const max = Math.max(1, ...entries.map(([, r]) => r.requests || 0));
  for (const [ref, r] of entries) {
    const meter = el("span", "sx-quality");
    meter.appendChild(sxMeter((r.requests || 0) / max));
    s.appendChild(sxItem(ref, _("{requests} requests · {errors} errors · {k}k input", { requests: r.requests || 0, errors: r.errors || 0, k: k(r.prompt_tokens) })
      + (r.cached_tokens ? _(" (cache {pct}%)", { pct: pct(r) }) : "") + _(" · {k}k output", { k: k(r.completion_tokens) }), [meter],
    { mono: true, dot: r.errors ? "warn" : "" }));
  }
  return page;
};
