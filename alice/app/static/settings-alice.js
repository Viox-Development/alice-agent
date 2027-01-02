/* Settings, the ALICE pages: General, Models, Voice, Permissions and safety, KAIROS, Tools and Shortcuts. Built with the
   kit in settings.js; what each page reads and saves is the server's API, unchanged. */

/* ================================================================== General */
SX_DRAW.general = async () => {
  const v = await sxValues();
  const page = sxPage(_("General"), _("How ALICE looks, how a chat works and how it stays up to date."));
  const look = sxSection(page, _("Appearance"));
  look.append(
    sxLine(_("Language / Dil"), [_("The language of the interface and ALICE's messages"), voiceNote(S.status.language || "en")].filter(Boolean).join(" "),
      sxOptions(ALICE_LANGUAGES, S.status.language || "en", async (v) => {
        const r = await sxCall("/api/features/action", { action: "lang", lang: v });
        if (!r) return false;
        S.status.language = v;
        location.reload();
      }, _("Language"), { lazy: true })));
  if (ALICE_WEB) look.append(sxLine(_("Your name"), _("What ALICE calls you"), sxWords(v, "ui", "name", _("Your name"), S.status.user || "")));
  // how the computer's window looks and works: the phone has its own Appearance on More
  if (!SX_PHONE) {
    look.append(
      sxLine(_("Theme"), _("System follows your computer's light or dark setting"),
        sxOptions([["system", _("System")], ["light", _("Light")], ["dark", _("Dark")]], PREFS.theme, (v) => setPref("theme", v))),
      sxLine(_("Text size"), _("Size of the chat text"),
        sxOptions([["small", _("Small")], ["normal", _("Normal")], ["large", _("Large")]], PREFS.size, (v) => setPref("size", v))));
    const chat = sxSection(page, _("Chat"));
    chat.append(
      sxLine(_("Working folder"), (S.status.cwd || _("not set")) + (ALICE_WEB ? " · " + _("on the server") : ""), sxBtn(_("Change"), () => askCwd())),
      sxLine(_("Tool details"), _("Show command output and read files expanded (Ctrl+O)"),
        sxSwitch(!!PREFS.verbose, (on) => { if (on !== !!PREFS.verbose) toggleVerbose(); })),
      sxLine(_("Side panel"), _("Plan, changes and context (Ctrl+J)"),
        sxSwitch(!!PREFS.panel, (on) => (on ? openPanel() : closePanel()))));
  }
  // the little companion beside the chat box: it is how ALICE looks, so it is here and not with the safety settings
  if (!SX_PHONE) sxSection(page, "BUDDY").append(
    sxLine("BUDDY", _("The little companion next to the chat box; talking feeds it, petting cheers it up"),
      sxSwitch(v["buddy.enabled"] !== false && !(window.buddyHidden && window.buddyHidden()), async (on) => {
        const ok = await sxSet("buddy", "enabled", on, "BUDDY");
        if (!ok) return false;
        if (on && window.buddyShow) window.buddyShow();
        else if (window.buddyRefresh) setTimeout(window.buddyRefresh, 300);
      })),
    sxLine(_("BUDDY comments"), _("Let it make a short side comment on conversations now and then"), sxOnOff(v, "buddy", "chatter", _("BUDDY comments"))));
  const up = sxSection(page, _("Updates"));
  if (ALICE_WEB) {  // nothing to choose: one ALICE is kept for everyone there, by whoever runs the server
    up.appendChild(sxLine(_("Version"), "ALICE " + (S.status.version || "") + " · " + _("kept up to date on the server")));
    return page;
  }
  const modeName = { auto: _("Automatic"), notify: _("Notify"), off: _("Off") };
  up.append(
    sxLine(_("When a new version is out"), updateHelp(S.status.update_mode || "auto"),
      sxOptions(Object.entries(modeName), S.status.update_mode || "auto", async (v) => {
        const r = await sxCall("/api/update/mode", { mode: v });
        if (!r) return false;
        S.status.update_mode = r.mode;
        toast(_("Updates: {mode}", { mode: modeName[v] || v }));
        sxRedraw();
      }, _("When a new version is out"))),
    sxLine(_("Version"), "ALICE " + (S.status.version || ""), sxBtn(_("Check now"), () => checkUpdate())));
  return page;
};

// What each update mode does, said for the one that is chosen (#1153).
function updateHelp(mode) {
  return {
    auto: _("Automatic: on start it updates to the newest release (on the main channel, the newest commit on main) and opens with it"),
    notify: _("Notify: it tells you when a new version is out and updates when you say so"),
    off: _("Off: it never looks for updates; Check now still works"),
  }[mode] || "";
}

/* ================================================================== Models */
// The main model's row is the default for new chats (#1213): a model picked in a chat stays with that chat.
const SX_ROLES = [
  ["brain", _("Default model"), _("New chats start with it; a model you pick in a chat stays with that chat")],
  ["fast", _("Quick tasks"), _("Titles, summaries and other small jobs in the background")],
  ["voice", _("Voice"), _("Spoken replies when you talk to ALICE")],
  ["vision", _("Images"), _("Reads pictures and screenshots you send")],
];
const sxRoleName = (role) => (SX_ROLES.find((r) => r[0] === role) || [role, role])[1];
const SX_MODELS = { open: new Set(), refetched: false, orderRole: "brain" };

// The model a job uses now: the one you picked, or the first ready one in its automatic order.
function sxModelNow(role, models, all) {
  const picked = (all.pins || {})[role];
  if (picked) return { ref: picked, picked: true };
  const ready = ((models || {})[role] || []).find((r) => r.ok && !sxPcProvider({ name: r.ref.split(":")[0] }));
  return { ref: ready ? ready.ref : "", picked: false };
}
// The models that suit a job, from every provider that is on and shown. Images lists only models that read pictures.
function sxModelChoices(role, all) {
  const out = [];
  for (const p of all.providers || []) {
    if (!p.enabled || p.hidden || sxPcProvider(p)) continue;
    const rows = (p.models || []).filter((x) => !x.hidden && !x.twin && x.chat !== false && !x.retired &&
      (role !== "vision" || x.vision) && (role !== "brain" || x.main !== false));
    if (rows.length) out.push([p, rows]);
  }
  return out;
}
// Settings picks what new chats start with; the chat's own pill picks the chat's model (#1213).
async function sxDefaultModel(ref) {
  const r = await api("/api/model", { role: "brain", ref, default: true });
  if (!r || r.ok === false) return toast((r && r.error) || _("Could not save"));
  toast(ref === "reset" ? _("New chats: automatic model choice") : _("New chats: {model}", { model: shortModel(ref) }));
}
const sxPinRole = (ref, role) => (role === "brain" ? sxDefaultModel(ref) : pinModel(ref, role));
function sxModelMenu(anchor, role, models, all) {
  const cur = sxModelNow(role, models, all);
  const pick = async (ref) => { await sxPinRole(ref, role); sxRedraw(); };
  openMenu(anchor, (m) => {
    m.appendChild(el("div", "menu-title", sxRoleName(role)));
    const find = el("input", "menu-find");
    find.type = "search";
    find.placeholder = _("Search models");
    find.setAttribute("aria-label", find.placeholder);
    m.appendChild(find);
    menuItem(m, null, _("Automatic"), _("ALICE picks a ready model and moves to the next one at its limit"), () => pick("reset"), !cur.picked);
    const groups = sxModelChoices(role, all);
    if (!groups.length) m.appendChild(el("div", "menu-title", _("No model suits this job yet. Add a key under Keys.")));
    for (const [p, rows] of groups) {
      m.appendChild(el("div", "menu-title", provLabel(p)));
      for (const x of rows) menuItem(m, null, x.model, x.ok ? "" : x.status, () => pick(x.ref), cur.picked && cur.ref === x.ref);
    }
    find.addEventListener("input", () => {
      const q = find.value.trim().toLowerCase();
      $$(".mi", m).forEach((b) => { b.hidden = !!q && !b.textContent.toLowerCase().includes(q); });
      $$(".menu-title", m).forEach((t, i) => { t.hidden = !!q && i > 0; });
    });
    setTimeout(() => find.focus(), 0);
  }, "right", true);
}
// A provider that only ALICE on the person's own computer can reach: a model that runs there, a subscription's sign-in.
const SX_PC_PROVIDERS = { ollama: "model", chatgpt: "subscription", cliproxy: "subscription" };
const sxPcProvider = (p) => (ALICE_WEB ? SX_PC_PROVIDERS[p.name.split("-")[0]] || "" : "");
// A provider's state: [rank, dot, words].
function sxProvState(p) {
  const models = p.models || [];
  if (sxPcProvider(p)) return [5, "off", _("needs ALICE on your computer")];
  if (p.hidden) return [4, "off", _("hidden, left out of the automatic choice and the model menu")];
  if (p.enabled && !models.length && p.error) return [2, "bad", _("the models aren't answering: {error}", { error: p.error.slice(0, 200) })];
  if (p.enabled && models.length) {
    const on = models.filter((x) => !x.hidden && !x.retired).length;
    return [1, "ok", _("{shown}/{total} models on", { shown: on, total: models.length })];
  }
  if (p.enabled) return [2, "off", _("no model")];
  return [3, "off", p.name === "chatgpt" ? _("not signed in") : _("no {key}", { key: p.key || _("key") })];
}

SX_DRAW.models = async () => {
  const [models, all0, v] = await Promise.all([api("/api/models"), api("/api/models/all"), sxValues()]);
  const all = all0 || { providers: [] };
  const page = sxPage(_("Models"), ALICE_WEB ? _("Each job has a short order of models, from the keys you added. You can pick one model yourself for any job.")
    : _("Each job has a short order of models: your subscriptions first, then the free keys. You can pick one model yourself for any job."));

  const jobs = sxSection(page, _("What each job uses"));
  const retired = Object.fromEntries((all.retired || []).map((x) => [x.role, x]));
  for (const [role, name, about] of SX_ROLES) {
    const cur = sxModelNow(role, models, all);
    const gone = retired[role];
    const pick = sxPick(cur.ref ? shortModel(cur.ref) : _("no model"), gone ? _("no longer offered") : cur.picked ? _("your pick") : _("automatic"),
      (b) => sxModelMenu(b, role, models, all), _("{role}: {model}. Change", { role: name, model: cur.ref ? shortModel(cur.ref) : _("no model") }));
    pick.title = cur.ref || "";
    jobs.appendChild(sxLine(name, about, pick, { state: gone ? "warn" : "" }));
    if (gone) {
      // the pick its provider retired: say so under it and offer the replacement in one press
      const fix = el("div", "sx-fix");
      fix.appendChild(sxNote(_("{role}: {model} is no longer offered by its provider.", { role: name, model: shortModel(gone.ref) }), "warn"));
      fix.appendChild(sxActions(
        gone.suggest && sxBtn(_("Use {model}", { model: shortModel(gone.suggest) }), async () => { await sxPinRole(gone.suggest, role); sxRedraw(); }, "p"),
        sxBtn(_("Back to automatic"), async () => { await sxPinRole("reset", role); sxRedraw(); })));
      jobs.appendChild(fix);
    }
  }

  sxOrder(page, all);

  const effort = sxSection(page, _("Effort"));
  effort.appendChild(sxLine(_("How hard the main model thinks"), (thinkLabel() || ["", ""])[1],
    sxOptions(thinkOptions().map(([k, [l]]) => [k, l]), S.status.thinking_effective || S.status.thinking, async (v) => { await setThinking(v); sxRedraw(); }),
    { stack: thinkOptions().length > 4 }));
  // The other jobs: config.toml [thinking], read every time a job asks (#1158). One a model doesn't know is left out.
  const levels = ["off", "low", "medium", "high", "default"].map((k) => [k, THINK[k][0]]);
  for (const [role, name, about] of SX_ROLES.slice(1)) {
    const label = _("{role}: effort", { role: name });
    effort.appendChild(sxLine(name, about, sxOptions(levels, v["thinking." + role] || v["thinking.default"] || "default",
      (x) => sxSet("thinking", role, x, label), label), { stack: true }));
  }
  const limit = sxSection(page, _("Usage limits"));
  limit.appendChild(sxLine(_("Wait and go on"), _("When every model is at a short (5-hour) limit, the chat or task waits until it resets and goes on by itself. A daily or weekly limit still stops it."),
    sxOnOff(v, "agent", "resume_after_limit", _("Wait and go on"))));

  // Providers: each one a line with its state; opening it lists its models, each with a switch.
  const provs = (all.providers || []).slice().sort((a, b) =>
    (sxProvState(a)[0] - sxProvState(b)[0]) || ((b.models || []).length - (a.models || []).length) || provLabel(a).localeCompare(provLabel(b)));
  const ready = provs.filter((p) => sxProvState(p)[1] === "ok").length;
  const prov = sxSection(page, _("Providers"), _("{ready} of {total} ready. Open one to choose which of its models ALICE may use.", { ready, total: provs.length }));
  const find = sxField(_("Search models"), "", { type: "search" });
  find.classList.add("sx-find");
  const list = el("div", "sx-list");
  prov.append(find, list);
  const usedFor = (ref) => Object.entries(all.pins || {}).filter(([, r]) => r === ref).map(([role]) => sxRoleName(role));
  const draw = () => {
    list.replaceChildren();
    const q = find.value.trim().toLowerCase();
    for (const p of provs) {
      const rows = (p.models || []).filter((x) => !q || x.ref.toLowerCase().includes(q));
      if (q && !rows.length) continue;
      const [, dot, words] = sxProvState(p);
      const open = SX_MODELS.open.has(p.name) || !!q;
      const toggle = sxBtn(open ? _("Close") : _("Open"), () => {
        SX_MODELS.open.has(p.name) ? SX_MODELS.open.delete(p.name) : SX_MODELS.open.add(p.name);
        draw();
      }, "q");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      const pc = sxPcProvider(p);
      const item = sxItem(provLabel(p), words, pc ? [] : [toggle], { dot, off: dot === "off" });
      if (pc) item.querySelector(".sx-item-w").appendChild(needsPc(pc));
      list.appendChild(item);
      if (!open || pc) continue;
      const body = el("div", "sx-sub");
      body.appendChild(sxActions(
        !p.enabled && !p.hidden && sxBtn(p.name === "chatgpt" ? _("Sign in") : _("Add a key"), () => showSettings("apikeys"), "p"),
        sxBtn(p.hidden ? _("Show") : _("Hide"), async () => { await hideModel(p.name, !p.hidden, provLabel(p)); sxRedraw(); })));
      for (const x of rows) {
        const used = usedFor(x.ref);
        const meta = used.length ? _("Your pick for {jobs}", { jobs: used.join(", ") }) : x.status;
        const sw = sxSwitch(!x.hidden, async () => { await hideModel(x.ref, !x.hidden); sxRedraw(); },
          _("Use {model} in the automatic choice", { model: x.model }));
        body.appendChild(sxItem(x.model, meta, [sw], { mono: true, off: x.hidden || x.retired, dot: x.retired ? "warn" : "" }));
      }
      list.appendChild(body);
    }
    if (!list.children.length) list.appendChild(sxEmpty(_("No matching models.")));
  };
  find.addEventListener("input", draw);
  draw();

  sxDoctor(page);

  // the page opened with the last known lists; when fresh ones are still being read, show them once they land
  if (SX.indexing) return page;  // read off screen for the search: nothing to wait for
  // (the subscription proxy downloads its model list first, so that can take more than one look)
  if (all.refreshing && !SX_MODELS.refetched) {
    let looks = 0;
    sxPoll(page, async () => {
      const now = await api("/api/models/all");
      if (now && now.refreshing && ++looks < 8) return true;
      SX_MODELS.refetched = true;
      sxRedraw();
      return false;
    }, 4000);
  } else if (!all.refreshing) {
    SX_MODELS.refetched = false;
  }
  return page;
};

/* Trying the providers (alice doctor): a short request to each one and the decision engine. It was on Health as well;
   trying the models is one job, so it is here only (#1154). */
function sxDoctor(page) {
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
  const tick = () => api("/api/setup").then((s) => (s && box.isConnected ? draw(s.doctor || {}) : false));
  if (!SX.indexing) tick().then((running) => { if (running) sxPoll(box, tick, 1000); });
  else draw({});
}

/* The order each job tries its models in (#1152): ALICE's own until the user moves something, then theirs. Moving a line
   saves the whole order. To leave a model out everywhere there is its switch under Providers. */
function sxOrder(page, all) {
  const sec = sxSection(page, _("Order"), _("Each job starts at the top and moves on when a model is at its limit or doesn't answer. Move the ones you prefer up."));
  const box = el("div");
  sec.appendChild(box);
  let orders = null;
  const draw = () => {
    box.replaceChildren();
    const role = SX_MODELS.orderRole;
    box.appendChild(sxLine(_("Job"), "", sxOptions(SX_ROLES.map(([k, n]) => [k, n]), role, (r) => { SX_MODELS.orderRole = r; draw(); }, _("Job")), { stack: true }));
    const now = (orders || {})[role];
    if (!now) return;
    const refs = now.rows.map((r) => r.ref);
    const save = async (next) => {
      const r = await sxCall("/api/models/order", { role, refs: next });
      if (!r) return;
      orders = r.orders;
      draw();
    };
    if ((all.pins || {})[role]) box.appendChild(sxNote(_("You picked {model} for this job, so the order waits until you go back to automatic.", { model: shortModel(all.pins[role]) })));
    const label = Object.fromEntries((all.providers || []).flatMap((p) => (p.models || []).map((x) => [x.ref, provLabel(p)])));
    now.rows.forEach((r, i) => {
      const move = (to, name, icon) => {
        const b = sxBtn("", () => { const next = refs.slice(); next.splice(i, 1); next.splice(to, 0, r.ref); return save(next); }, "q");
        b.classList.add("is-icon");
        b.innerHTML = atIcon(icon);
        b.title = name;
        b.setAttribute("aria-label", _("{action}: {model}", { action: name, model: r.model }));
        b.disabled = to < 0 || to >= refs.length;
        return b;
      };
      box.appendChild(sxItem(`${i + 1}. ${r.model}`, [label[r.ref] || r.provider, r.status].join(" · "),
        [move(i - 1, _("Move up"), "arrow-up"), move(i + 1, _("Move down"), "arrow-down")], { mono: true, dot: r.ok ? "ok" : "off" }));
    });
    if (!now.rows.length) box.appendChild(sxEmpty(_("No model suits this job yet. Add a key under Keys.")));
    const add = sxBtn(_("Add a model"), () => openMenu(add, (m) => {
      for (const [p, rows] of sxModelChoices(role, all)) {
        const rest = rows.filter((x) => !refs.includes(x.ref));
        if (!rest.length) continue;
        m.appendChild(el("div", "menu-title", provLabel(p)));
        for (const x of rest) menuItem(m, null, x.model, x.ok ? "" : x.status, () => save([x.ref, ...refs]));
      }
    }, "right", true));
    box.appendChild(sxActions(add, now.own && sxBtn(_("Back to ALICE's order"), () => save(null))));
  };
  draw();
  api("/api/models/order").then((d) => { if (d && box.isConnected) { orders = d; draw(); } });
}

/* ================================================================== Voice */
let sxVoiceAudio = null;
/* Voice: everything about talking with ALICE in one place (#1154). It was spread over three pages: "Hey Alice" and the
   microphone test on Core, the voiceprint and the voices here, the spoken welcome on Assistant. */
SX_DRAW.voice = async () => {
  const [d0, sys0, vals] = await Promise.all([api("/api/voice"), api("/api/system"), sxValues()]);
  const d = d0 || {}, sys = (sys0 && sys0.voice) || {}, core = (sys0 && sys0.core) || {};
  const page = sxPage(_("Voice"), _("Talking with ALICE: \"Hey Alice\" and the microphone, the voiceprint that makes it answer only your voice, the spoken welcome and the voice it speaks with."));
  const talk = sxSection(page, _("Talking"));
  if (ALICE_WEB && sys.stt) {  // the server's list names it whether it is installed there or not
    const local = ((sys0 && sys0.packages) || []).some((p) => p.name === "faster_whisper" && p.ok);
    sys.stt = sys.stt.filter((x) => local || x !== "local-whisper");
  }
  talk.append(
    sxLine(_("Talk with \"Hey Alice\""),
      _("Turning it on restarts the core, which starts listening to the microphone.")
        + (core.running ? "" : " " + _("The core isn't running; it listens once the core starts.")),
      sxSwitch(!!sys.enabled, async (on) => {
        const r = await api("/api/system/action", { action: "voice", on });
        if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return false; }
        toast(on ? _("voice assistant starting") : _("voice assistant turned off"));
      })),
    ALICE_WEB ? webMicLine(sys.stt) : sxLine(_("Microphone"), (sys.mic ? _("found") : _("not found")) + _(" · speech to text: ") + ((sys.stt || []).join(", ") || _("none (enter a Groq or Gemini key)")),
      sxDot(sys.mic ? "ok" : "bad")),
    ...(ALICE_WEB || !(sys.inputs || []).length ? [] : [sxLine(_("Which microphone"), _("\"Hey Alice\" and the ALICE Live bar listen to it from the next time they open it"),
      sxSelect([["", _("The computer's own choice")], ...[...new Set([...sys.inputs, ...(vals["voice.input_device"] ? [vals["voice.input_device"]] : [])])]
        .map((n) => [n, sys.inputs.includes(n) ? n : _("{name} (not connected)", { name: n })])],
      vals["voice.input_device"] || "", (x) => sxSet("voice", "input_device", x, _("Which microphone")), _("Which microphone")))]),
    ALICE_WEB ? webMicTest() : sxMicTest());
  // config.toml [voice]: the voice module reads these when the core starts (#1158)
  const how = sxSection(page, _("Keys and volume"), _("The voice reads these when the core starts: restart it on the Core page after a change."));
  // #1548: "GPT" came out as "GPD"; the app's mic uses a change at once, "Hey Alice" after a restart
  const names = sxLine(_("Names to spell right"), _("Names speech recognition gets wrong, separated by commas. GPT, OpenAI, Claude, YouTube and other common names are already known"),
    sxNames(vals, "voice", "stt_hints", _("Names to spell right"), "GPT-6.3 Astra, Lumière"), { stack: true });
  if (ALICE_WEB) {
    pcLine(talk.querySelector(".sx-line"), "hey");
    talk.appendChild(names);
  }
  const vol = [["0.25", "25%"], ["0.5", "50%"], ["0.75", "75%"], ["1", "100%"]];
  const volOf = (k, def) => String(vals["voice." + k] ?? def);
  how.append(
    sxLine(_("Who hears \"Hey Alice\""), d.one_model
      ? _("Gemini, as \"One live model does it all\" is on (Computer control)")
      : _("Automatic: ChatGPT's live voice through the Claude Code proxy, Gemini Live when it doesn't answer. With Gemini the ALICE Live bar doesn't send your voice to ChatGPT either"),
      d.one_model ? null : sxOptions([["auto", _("Automatic")], ["gemini", "Gemini"], ["chatgpt", "ChatGPT"]], String(vals["voice.live_backend"] || "auto"),
        (x) => sxSet("voice", "live_backend", x, _("Who hears \"Hey Alice\"")), _("Who hears \"Hey Alice\""))),
    sxLine(_("Push-to-talk key"), _("Hold it and speak, without saying \"Hey Alice\""), sxHotkey(vals, "voice", "ptt_key", _("Push-to-talk key"), true)),
    sxLine(_("Go on without \"Hey Alice\""), _("After ALICE answers, you can go on talking for this many seconds"),
      sxOptions([["0", _("Off")], ["3", _("3 s")], ["5", _("5 s")]], String(vals["voice.follow_up"] ?? 5), (x) => sxSet("voice", "follow_up", Number(x), _("Go on without \"Hey Alice\"")), _("Go on without \"Hey Alice\""))),
    ...(ALICE_WEB ? [] : [names]),
    sxLine(_("Speech volume"), "", sxOptions(vol, volOf("volume", 1), (x) => sxSet("voice", "volume", Number(x), _("Speech volume")), _("Speech volume"))),
    sxLine(_("Alert volume"), _("Flight and game alerts (War Thunder, DCS)"),
      sxOptions(vol, volOf("alert_volume", 0.5), (x) => sxSet("voice", "alert_volume", Number(x), _("Alert volume")), _("Alert volume"))));
  pcOnly(how, "hey");
  const vp = sxSection(page, _("Voiceprint"), _("With your voice enrolled, ALICE answers \"Alice\" only when you say it."));
  vp.appendChild(sxEnroll());
  pcOnly(vp, "hey");
  const greet = sxSection(page, _("Spoken welcome"));
  greet.append(
    sxLine(_("Welcome back"), _("After a long absence, a short spoken briefing with the rest of today's calendar and important unread email"), sxOnOff(vals, "greeting", "enabled", _("Welcome back"))),
    sxLine(_("Time away"), _("Coming back after this many minutes away counts as a return"),
      sxOwn(vals, "greeting", "away_minutes", _("Time away"), [["60", "60"], ["90", "90"], ["120", "120"], ["180", "180"]], 90, 5, 1440), { stack: true }),
    sxLine(_("No welcome during"), _("Hours when it stays quiet, like 00:30-07:00; empty for none"), sxHours(vals, "greeting", "quiet_hours", _("No welcome during"))));
  pcOnly(greet, "speaker");
  const voices = (d.voices || []).slice().sort((a, b) => (b.name === d.live) - (a.name === d.live));
  const list = sxSection(page, _("Voices · {n}", { n: voices.length }), [ALICE_WEB ? _("ALICE's speaking voice. Listen plays a short sample in that voice (the first time takes a few seconds).") : _("ALICE's speaking voice. Listen plays a short sample in that voice (the first time takes a few seconds). The voice you choose applies from the next \"Hey Alice\" in live conversation."),
    d.speaker && !ALICE_WEB ? _("Now {who} answers \"Hey Alice\", with its own voice ({voice}). The voice below counts when Gemini answers.", { who: d.speaker, voice: d.chatgpt_voice }) : "",
    d.can_preview ? "" : _("Listening to a sample needs a Gemini key (Connections → Model keys and accounts).")].filter(Boolean).join(" "));
  // A long list: a filter by name or description, like Tools (#1158)
  const find = sxField(_("Search voices"), "", { type: "search" });
  const bar = el("div", "sx-bar");
  bar.appendChild(find);
  const rows = el("div");
  list.append(bar, rows);
  const items = [];
  for (const v of voices) {
    const on = v.name === d.live;
    const listen = sxBtn(_("Listen"), async () => {
      listen.textContent = _("Making a sample…");
      const r = await api("/api/voice/preview", { voice: v.name });
      listen.textContent = _("Listen");
      if (!r || !r.ok) { toast((r && r.error) || _("could not make a sample")); return; }
      if (sxVoiceAudio) sxVoiceAudio.pause();
      sxVoiceAudio = new Audio("data:audio/wav;base64," + r.audio);
      sxVoiceAudio.play().catch((e) => toast(_("could not play the audio: ") + ((e && e.message) || e)));
    }, "q");
    listen.disabled = !d.can_preview;
    const choose = on ? sxText("span", "sx-mark", _("chosen")) : sxBtn(_("Choose"), async () => {
      const r = await api("/api/voice/set", { voice: v.name });
      toast(r && r.ok ? _("{voice} chosen; ALICE speaks with this voice from the next conversation", { voice: v.name }) : _("could not save"));
      sxRedraw();
    });
    const it = sxItem(v.name, v.desc, [listen, choose], { dot: on ? "ok" : "" });
    items.push([(v.name + " " + (v.desc || "")).toLowerCase(), it]);
    rows.appendChild(it);
  }
  const none = sxEmpty(_("No matching voices."));
  find.addEventListener("input", () => {
    const q = find.value.trim().toLowerCase();
    for (const [text, it] of items) it.hidden = !!q && !text.includes(q);
    none.hidden = !items.some(([, it]) => !it.hidden);
  });
  none.hidden = true;
  rows.appendChild(none);
  bar.hidden = voices.length < 6;
  if (!voices.length) list.appendChild(sxEmpty(_("No voices to choose from.")));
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
/* Enrolling the voice: the sentence to read is shown large and the microphone level live. Recording runs on the computer
   with the microphone; the page reads its state often while it works and stops when it leaves the screen. */
const SX_ENROLL_BUSY = ["preparing", "installing", "downloading", "recording", "testing"];
function sxEnroll() {
  const box = el("div", "sx-enroll");
  const act = async (action) => {
    const r = await api("/api/voice/enroll", { action });
    if (r && r.ok === false && r.error) toast(r.error);
    poll();
  };
  const b = (label, action, kind) => sxBtn(label, () => act(action), kind);
  const draw = (s) => {
    box.replaceChildren();
    const busy = SX_ENROLL_BUSY.includes(s.state);
    const prof = s.profile;
    if (!busy) {
      if (prof) {
        box.appendChild(sxLine(_("Your voice is enrolled"), _("{n} sentences · threshold {threshold} · consistency {consistency}. ALICE answers \"Alice\" only in your voice.",
          { n: prof.samples, threshold: Number(prof.threshold).toFixed(2), consistency: Number(prof.consistency).toFixed(2) }), sxDot("ok")));
        // deletes the voiceprint: ALICE then answers everyone's voice again
        // it can't be put back: enrolling again takes a minute of reading, so it asks first (#1151)
        const del = sxBtn(_("Delete my voiceprint"), async () => {
          if (await confirmDialog(_("Delete your voiceprint?"), _("ALICE answers everyone's voice again until you enroll again."), _("Delete"))) await act("remove");
        }, "d");
        del.title = _("ALICE answers everyone's voice again until you enroll again.");
        box.appendChild(sxActions(b(_("Try"), "test"), b(_("Enroll again"), "start"), del));
      } else {
        box.appendChild(sxLine(_("Not enrolled"), _("Takes about a minute. Read the way you talk on Discord or in a game."),
          !s.available ? b(_("Install what's needed"), "install", "p") : b(_("Enroll my voice"), "start", "p")));
      }
      if (!s.available) box.appendChild(sxNote(_("The voice recognition package (sherpa-onnx) isn't installed; \"Install what's needed\" installs it once.")));
      else if (!s.model) box.appendChild(sxNote(_("The voice recognition model downloads the first time (~40 MB).")));
    }
    if (busy) {
      const steps = el("div", "sx-steps");
      for (let i = 1; i <= (s.total || 0); i++) {
        steps.appendChild(el("i", i < s.step || (i === s.step && s.state === "testing") ? "is-done" : i === s.step && s.state === "recording" ? "is-on" : ""));
      }
      if (s.state === "recording") {
        box.append(steps, sxText("p", "sx-enroll-n", _("{step} of {total} · read this sentence aloud", { step: s.step, total: s.total })),
          sxText("p", "sx-enroll-say", "“" + s.sentence + "”"));
      } else if (s.state === "testing") {
        box.append(steps, sxText("p", "sx-enroll-say is-small", _("Now say a sentence of your own and let's try it.")));
      }
      if (s.state === "recording" || s.state === "testing") {
        const status = s.got ? s.got
          : s.hearing ? _("Listening… {secs} s. It takes the sentence by itself when you stop; if you're done, press \"Done reading\".", { secs: decimal(Number(s.took || 0).toFixed(1)) })
          : (s.message === "oku" ? _("listening, read it aloud") : s.message || "") + (s.left ? " (" + _("{secs} s", { secs: s.left }) + ")" : "");
        box.append(sxMeter(s.level || 0), sxText("p", "sx-enroll-st" + (s.got ? " is-got" : s.hearing ? " is-on" : ""), status));
      } else {
        box.appendChild(sxText("p", "sx-enroll-say is-small", s.message || "…"));
        if (s.state === "downloading" && s.progress != null) box.append(sxMeter(s.progress), sxText("p", "sx-enroll-st", Math.round(s.progress * 100) + "%"));
        else box.appendChild(sxMeter(0, true));
      }
      box.appendChild(sxActions(
        (s.state === "recording" || s.state === "testing") && !s.got && b(_("Done reading"), "done", "p"),
        s.state === "recording" && !s.got && b(_("Skip this sentence"), "skip"),
        b(_("Cancel"), "cancel", "q")));
    } else if (s.state === "done" && s.result) {
      const r = s.result;
      const msg = r.score == null ? s.message
        : (r.recognized ? _("Test: recognized you. Similarity {score}, threshold {threshold}.") : _("Test: didn't recognize you. Similarity {score}, threshold {threshold}."))
          .replace("{score}", Number(r.score).toFixed(2)).replace("{threshold}", Number(r.threshold).toFixed(2));
      box.appendChild(sxNote(msg, r.recognized === false ? "bad" : ""));
      if (r.recognized === false || r.noisy) box.appendChild(sxNote(_("The recordings didn't sound much alike or the test didn't match: enroll again at a quiet moment, at the same distance from the microphone.")));
    } else if ((s.state === "error" || s.state === "cancelled" || s.message) && s.state !== "done") {
      box.appendChild(sxNote(s.message || "", s.state === "error" ? "bad" : ""));
    }
    return busy;
  };
  let shown = false, timer = 0;
  function poll() {
    clearTimeout(timer);
    api("/api/voice/enroll").then((s) => {
      if (!s || (shown && !box.isConnected)) return;
      shown = true;
      if (draw(s)) timer = setTimeout(poll, 150);
    });
  }
  poll();
  return box;
}

/* ================================================================== KAIROS */
// Why KAIROS put a wake-up off: an English code from kairos.py, shown in the interface language. An older state file may
// still hold a Turkish reason; that one is shown as it is.
const SX_MODE_NAMES = { auto: _("Automatic"), normal: _("Normal"), dev: _("Development"), flight: _("Flight"), quiet: _("Quiet") };
function kairosReason(why) {
  if (why === "quiet_hours") return _("quiet hours");
  if (why === "daily_limit") return _("daily limit");
  if (why === "token_limit") return _("daily token limit");
  if (why.startsWith("mode:")) return _("mode: {mode}", { mode: SX_MODE_NAMES[why.slice(5)] || why.slice(5) });
  return why;
}
// Why a wake-up ran and how it ended (alice/kairos.py view(): history[].reason and history[].error are codes). A wake-up with
// no summary and no error was a quiet look: KAIROS found nothing worth telling, so it says so instead of a blank line.
function kairosWake(h) {
  const why = { scheduled: _("on schedule"), signal: _("something changed"), forced: _("woken by hand") }[h.reason] || "";
  const err = !h.error ? "" : h.error === "timeout" ? _("took too long") : h.error === "token_limit" ? _("hit the token limit")
    : h.error === "stuck" ? _("got stuck") : String(h.error).startsWith("error:") ? _("error: {text}", { text: String(h.error).slice(6).trim() }) : String(h.error);
  const what = h.summary || (err ? "" : h.signals ? _("looked at {n} new things, nothing worth telling", { n: h.signals }) : _("looked around, nothing worth telling"));
  const told = (h.notified || []).filter((n) => n && n.title).map((n) => (n.delivered === false
    ? _("couldn't tell you: {title}", { title: n.title }) : _("told you: {title}", { title: n.title })));
  return [why, what, ...told, err, h.tokens ? _("{n} tokens", { n: h.tokens < 1000 ? String(h.tokens) : sxTok(h.tokens) }) : "",
    h.sleep ? _("chose to wake in {m} min", { m: h.sleep }) : ""].filter(Boolean).join(" · ");
}
const KAIROS_SOURCES = { calendar: _("calendar"), mail: _("email"), github: "GitHub", memory: _("memory"), web: _("web") };
/* KAIROS: the background watch. On or off, what it is doing and when it wakes next, wake it now, where it looks, and its
   last wake-ups. How KAIROS works is alice/kairos.py's; this shows what /api/kairos returns. */
function kairosBlock(page) {
  const sec = sxSection(page, "KAIROS", _("ALICE wakes at intervals it picks and keeps an eye on things; it tells you only when something is really useful. It only reads and changes nothing."));
  const box = el("div");
  sec.appendChild(box);
  const draw = (k) => {
    box.replaceChildren();
    if (!k) { box.appendChild(sxNote(_("Could not read the status."), "bad")); return; }
    box.appendChild(sxLine(_("Watch"), "", sxSwitch(!!k.enabled, async (on) => {
      const r = await api("/api/kairos", { action: on ? "on" : "off" });
      if (!r || !r.ok) return false;
      toast("KAIROS " + (on ? _("turned on") : _("turned off")));
      draw(r);
    })));
    const now = !k.enabled ? _("While off, ALICE works only when you ask")
      : k.core_running === false ? (ALICE_WEB ? _("Her background part isn't up right now, so nothing wakes KAIROS. It starts by itself.")
        : _("The core isn't running, so nothing wakes KAIROS. Start it on the Core page."))
      : k.running ? _("Awake now") : k.forced ? _("Wakes on the core's next tick") : k.next ? _("Next wake {time}", { time: sxWhen(k.next) }) : _("First wake within a few minutes");
    const facts = [k.last ? _("last {time}", { time: sxWhen(k.last) }) : "",
      k.daily_wakes ? _("{n} of {max} wakes today", { n: k.wakes || 0, max: k.daily_wakes }) : _("{n} wakes today", { n: k.wakes || 0 }),
      k.daily_tokens ? _("{n} of {max} tokens", { n: k.tokens ? sxTok(k.tokens) : "0", max: sxTok(k.daily_tokens) }) : "",
      k.skipped ? _("last postponed: {why}", { why: kairosReason(k.skipped) }) : ""].filter(Boolean).join(" · ");
    const wake = sxBtn(_("Wake now"), async () => {
      const r = await api("/api/kairos", { action: "wake" });
      if (r && r.ok) { toast(_("KAIROS will wake on the core's next tick")); draw(r); }
      else if (r && r.reason === "off") { toast(_("KAIROS is off; turn it on first")); draw(r); }
    });
    wake.disabled = !k.enabled;
    const warn = k.enabled && k.core_running === false;
    box.appendChild(sxLine(now, k.enabled ? facts : "", k.enabled && warn ? ALICE_WEB ? null : sxBtn(_("Open Core"), () => showSettings("system")) : wake, { state: warn ? "warn" : "" }));
    if ((k.history || []).length) {
      const h = el("ol", "sx-log");
      for (const w of k.history) {
        const li = el("li", w.error ? "is-warn" : "");
        li.append(sxText("time", "", sxWhen(w.ts)), sxText("span", "", kairosWake(w)));
        h.appendChild(li);
      }
      box.append(sxText("h3", "sx-sub-t", _("Last wake-ups")), h);
    }
  };
  api("/api/kairos").then(draw).catch(() => draw(null));
}

// KAIROS is a page of its own (#1154): it was a section of Assistant.
SX_DRAW.kairos = async () => {
  const page = sxPage(_("KAIROS"), _("The background watch: ALICE wakes at intervals it picks, looks at your sources and tells you only what is really useful."));
  kairosBlock(page);
  // Its limits and sources were only in config.toml (#1158); the core reads them on each wake-up, so a change counts at once
  const v = await sxValues();
  const lim = sxSection(page, _("Limits"), _("KAIROS stops for the day when it reaches either one."));
  lim.append(
    sxLine(_("Wake-ups a day"), _("At most this many a day"),
      sxOwn(v, "kairos", "daily_wakes", _("Wake-ups a day"), [["8", "8"], ["16", "16"], ["24", "24"], ["48", "48"]], 16, 1, 200), { stack: true }),
    sxLine(_("Tokens a day"), _("All of a day's wake-ups together"),
      sxOwn(v, "kairos", "daily_tokens", _("Tokens a day"), [["0", _("No cap")], ["200000", "200K"], ["400000", "400K"], ["1000000", "1M"]], 400000, 10000, 20000000), { stack: true }),
    sxLine(_("Quiet hours"), _("No wake-ups during these hours, like 00:30-07:00; empty for none"), sxHours(v, "kairos", "quiet_hours", _("Quiet hours"))));
  const src = sxSection(page, _("Where it looks"), _("A wake-up only reads these; it never changes anything."));
  sxSubset(v, "kairos", "sources", _("Where it looks"), Object.entries(KAIROS_SOURCES), src);
  return page;
};

/* ================================================================== Permissions and safety */
/* What ALICE may do without asking, how careful it is with outside content and how far one answer may go: the permission
   mode (it was on General), the sandbox and the injection guard, the limits and the permission rules (they were on
   Assistant), on one page (#1154). */
SX_DRAW.permissions = async () => {
  const d = (await api("/api/assistant")) || {};
  const v = d.settings || {};
  const page = sxPage(_("Permissions and safety"), _("What ALICE may do without asking you, how careful it is after reading outside content, and how far one answer may go."));
  const mode = sxSection(page, _("Permission mode"));
  // Background work has no one to ask: Plan would only write a plan, so it isn't offered (#1158)
  const taskModes = Object.entries(MODES).filter(([k]) => k !== "plan").map(([k, [l]]) => [k, l]);
  // What new chats start with (#1207); each chat keeps the mode picked in it, after a restart and on the phone too.
  const startMode = v["agent.default_permission_mode"] || S.status.default_mode || "auto";
  mode.append(
    sxLine(_("Default permission mode"), _("New chats start with it; a mode you pick in a chat stays with that chat"),
      sxSelect(taskModes, startMode, (x) => sxSet("agent", "default_permission_mode", x, _("Default permission mode"))
        .then((ok) => { if (ok) S.status.default_mode = x; return ok; }), _("Default permission mode"))),
    sxLine(_("This chat"), (MODES[S.status.mode] || ["", ""])[1],
      sxSelect(Object.entries(MODES).map(([k, [l]]) => [k, l]), S.status.mode, (x) => setMode(x).then(() => sxRedraw()))));
  mode.append(
    sxLine(_("Background tasks"), _("Scheduled tasks and research rules run while you are away; a step that needs approval is refused"),
      sxSelect(taskModes, v["core.task_permission_mode"] || "auto", (x) => sxSet("core", "task_permission_mode", x, _("Background tasks")))),
    sxLine(_("Ask before messages to others"), _("Discord, WhatsApp, email and other messages that go to someone else wait for your OK in Automatic mode too; a sent message can't be taken back"),
      sxOnOff(v, "agent", "confirm_outward", _("Ask before messages to others"))));

  const safety = sxSection(page, _("Outside content"));
  safety.append(
    // on the web there is only her own container: "Always" would make every command fail (alice/doctor.py check_sandbox)
    ALICE_WEB && v["agent.sandbox"] !== "on" ? sxLine(_("Command sandbox"), _("Commands run in a small computer of your own on the server. In a turn that read outside content they ask for your approval"))
      : sxLine(_("Command sandbox"), _("Automatic: in a turn that read outside content (web, email), commands run in a sandbox that can't write outside the project"),
      sxOptions([["off", _("Off")], ["auto", _("Automatic")], ["on", _("Always")]], v["agent.sandbox"] || "auto", (x) => sxSet("agent", "sandbox", x, _("Command sandbox")), _("Command sandbox"))),
    sxLine(_("Prompt injection guard"), _("In a turn that read outside content, commands and sending messages need approval"),
      sxOnOff(v, "agent", "taint_guard", _("Prompt injection guard"))));

  const limits = sxSection(page, _("Limits"));
  limits.append(
    sxLine(_("Turn token budget"), _("The most tokens one request may spend (cache excluded); past it the turn stops, \"continue\" resumes it"),
      sxOwn(v, "agent", "turn_token_budget", _("Turn token budget"),
        [["0", _("Unlimited")], ["200000", "200K"], ["500000", "500K"], ["1000000", "1M"], ["2000000", "2M"]], 0, 10000, 20000000), { stack: true }),
    sxLine(_("Step limit"), _("Tool steps one answer in a chat may take before it stops and asks you to continue"),
      sxOwn(v, "agent", "max_steps", _("Step limit"), [["80", "80"], ["150", "150"], ["300", "300"], ["500", "500"]], 80, 10, 2000), { stack: true }),
    sxLine(_("Task step limit"), _("Tool steps a background task may take; the turn token budget still applies"),
      sxOwn(v, "agent", "session_max_steps", _("Task step limit"), [["200", "200"], ["400", "400"], ["800", "800"], ["1500", "1500"]], 400, 20, 10000), { stack: true }));

  const rules = sxSection(page, _("Permission rules"), _("Added when you choose \"Always allow in this project\" on an approval card."));
  for (const text of d.rule_problems || []) rules.appendChild(sxNote(text, "bad"));
  for (const r of d.rules || []) {
    const kind = r.kind === "allow" ? _("allow") : r.kind === "deny" ? _("deny") : _("ask");
    const where = r.source === "project" ? _("this project (.alice/permissions.toml)") : _("config.toml (edit the file)");
    const item = sxItem(r.rule, kind + " · " + where + (r.untrusted ? _(" · not approved, not applied") : ""), [
      r.untrusted && (() => {
        const t = sxBtn(_("Approve"), async () => { if (await sxCall("/api/assistant/action", { action: "rules_trust" })) sxRedraw(); });
        t.title = _("This rule file was written or changed outside ALICE (e.g. a cloned repository). It applies once you approve it.");
        return t;
      })(),
      r.source === "project" && sxBtn(_("Delete"), async () => {
        if (!(await confirmDialog(_("Delete the rule?"), r.rule + " · " + kind, _("Delete")))) return;
        if (await sxCall("/api/assistant/action", { action: "rule_delete", kind: r.kind, rule: r.rule })) item.remove();
      }, "d"),
    ], { mono: true, dot: r.untrusted ? "warn" : "" });
    rules.appendChild(item);
  }
  if (!(d.rules || []).length) rules.appendChild(sxEmpty(_("No rules yet.")));
  return page;
};

/* ================================================================== Computer control */
/* How ALICE uses this computer's screen, mouse and keyboard (#1351): Drive mode and its takeover guard, Guide mode, the
   emergency stop, the apps it never sees, and the parts that can be turned off one by one. These were only in
   config.toml; each takes effect at ALICE's next screen step, with no restart. */
SX_DRAW.computer = async () => {
  const v = await sxValues();
  const page = sxPage(_("Computer control"), _("How ALICE uses this computer's screen, mouse and keyboard, and how you stop it."));

  // ALICE Live (#1538): the bar that starts, shows and stops computer control
  const live = sxSection(page, "ALICE Live", _("The bar at the bottom of the screen that starts, shows and stops ALICE's work on this computer."));
  const pv = await api("/api/live/privacy").catch(() => null);
  const om = (pv && pv.one_model) || { provider: "Google Gemini", model: "", key: false };
  // #1686: what the one live model has no use for says so, instead of a switch that does nothing
  const unused = om.on && _("Not used while the one live model is on");
  live.append(
    // #1590: one live model instead of recognition, routing, screen reading and clicking one after the other
    sxLine(_("One live model does it all"), om.key
      ? _("{provider} ({model}) hears you, watches your screen and clicks, for “Hey Alice” and for this bar in every mode. Your voice goes straight to it and to nothing else; when it can't answer, ALICE says why. While it listens or works, your screen goes to Google, up to one picture a second; on a free key Google may use it to improve its products. Off: everything works as before, from your next request", om)
      : _("Needs a Gemini API key (Settings > Model keys and accounts). One Google model would hear you, watch your screen and click, all at once"),
      // with the next one on it is on whatever its own switch says, so there is nothing to switch
      om.one_alice ? sxText("span", "sx-mark", _("on")) : sxOnOff(v, "live", "one_model", _("One live model does it all"), true)),
    // #1643: the same chat, memory and "dur" for the bar and for "Hey Alice"
    sxLine(_("“Hey Alice” and the bar are one"), om.key
      ? _("Both know what the other did, and “dur” said to either stops everything. The bar works silently and writes; “Hey Alice” opens no window and says briefly what came of it. What you say to either is kept in Live's conversation. While this is on, so is the one live model above. Off: they are separate again, from your next request")
      : _("Needs a Gemini API key too"),
      sxOnOff(v, "live", "one_alice", _("“Hey Alice” and the bar are one"), true)),
    // how long the one live model thinks before it acts ([live] one_model_thinking)
    ...(om.on && om.key ? [sxLine(_("Think before acting"), _("More thinking helps with long and vague requests, and each answer may begin a little later. Counts from your next request"),
      sxOptions([["auto", _("Quickest")], ["low", _("A little")], ["medium", _("Longer")], ["high", _("As long as it needs")]],
        String(v["live.one_model_thinking"] || "auto"), (x) => sxSet("live", "one_model_thinking", x, _("Think before acting")), _("Think before acting")))] : []),
    ...(om.on && om.unpaid ? [sxLine(_("Not answering now"), om.unpaid === "cap"
      ? _("Your Gemini spend cap is reached. Raise it at aistudio.google.com/spend.")
      : _("The Gemini balance is empty. Top it up at aistudio.google.com/billing."))] : []),
    ...(om.on && om.key && om.today ? [sxLine(_("Used today"), om.today.answers
      ? _("{answers} answers, {tokens} tokens: about ${usd} with a paid key, nothing with a free one. An estimate from Google's prices; Google AI Studio has the bill",
        { answers: om.today.answers, tokens: om.today.tokens.toLocaleString(), usd: om.today.usd.toFixed(2) })
      : _("Nothing yet"))] : []),
    sxLine(_("Open ALICE Live"), _("Works in any app, like the quick bar's shortcuts. A change counts after the core restarts (Core page)"), sxHotkey(v, "live", "hotkey", _("Open ALICE Live"))),
    sxLine(_("Talk straight to the live voice model"), unused || _("ChatGPT's live voice hears you as you talk and picks the first step, so nothing waits for speech-to-text. Off, or without the Claude Code proxy: your recording is transcribed first"),
      unused ? null : sxOnOff(v, "live", "direct_voice", _("Talk straight to the live voice model"))),
    // #1555: the bar sends what was said so far and gets ALICE ready; nothing is done before you finish
    sxLine(_("Start while I'm still talking"), unused || _("The bar shows what it heard as you talk and gets ALICE's tools ready; she acts once you finish. Each update is one more speech-to-text request"),
      unused ? null : sxOnOff(v, "live", "stream", _("Start while I'm still talking"))),
    // #1360: also for "Hey Alice"; its switch wrote a setting that nothing read (#1753)
    sxLine(_("Prepare ahead"), unused || _("While you talk, ALICE reads the buttons and fields of the window you are in, so work on the screen starts sooner. This stays on your computer, and she acts only once you finish"),
      unused ? null : sxOnOff(v, "voice", "live_prepare", _("Prepare ahead"))),
    // #1554: hold one key in any app to talk; the bar opens if it is closed
    sxLine(_("Hold to talk"), _("Hold this key in any app: the bar opens and listens until you let go. Scroll Lock is also voice mode's key. From ALICE's next start"),
      sxOptions([["", _("Off")], ["<f9>", "F9"], ["<f10>", "F10"], ["<pause>", "Pause"], ["<scroll_lock>", "Scroll Lock"]],
        String(v["live.talk_key"] || ""), (x) => sxSet("live", "talk_key", x, _("Hold to talk")), _("Hold to talk"))),
    sxLine(_("Keep the keyboard in the bar"), _("Off: after you send, the keyboard goes back to the window you were in, where ALICE works"),
      sxOnOff(v, "live", "keep_focus", _("Keep the keyboard in the bar"))),
    // #1553: end of speech without letting go of the key
    sxLine(_("Stop listening after a pause"), om.on
      ? _("Not used while the one live model is on: the microphone stays open until you press it again, or a minute without a word")
      : _("Off: ALICE listens until you let go of Ctrl+Space or press the microphone again"),
      om.on ? null : sxOptions([["0", _("Off")], ["0.8", "0.8 s"], ["1.2", "1.2 s"], ["2", "2 s"]], String(v["live.auto_stop"] ?? 1.2),
        (x) => sxSet("live", "auto_stop", Number(x), _("Stop listening after a pause")), _("Stop listening after a pause"))),
    sxLine(_("How ALICE should use your computer"), _("In your own words; ALICE follows it whenever she uses the screen, mouse or keyboard"),
      sxOwnWords(v, "live", "instructions", _("How ALICE should use your computer"), _("e.g. Never close my browser tabs. Use Firefox, not Edge.")), { stack: true }));

  // #1559: what ALICE Live sends and keeps, from this computer's own setup, as the bar shows it
  if (pv && pv.ok !== false) {
    const models = (pv.models || []).join(", ") || _("the chat model");
    const speech = (pv.speech || []).map((s) => (s === "local" ? _("Whisper on this computer") : s)).join(", ")
      || _("no speech-to-text is set up");
    const sec = sxSection(page, _("What ALICE Live sends and keeps"), _("ALICE saves no audio and no screenshots. Each service above has its own rules for what it keeps."));
    const one = om.on && om.key;
    if (one) {
      sec.append(sxLine(_("Your voice, your words, your screen and your files, live"),
        _("To {provider} ({model}): your voice while the microphone is on, and up to one picture a second while ALICE listens or works, which ends 15 seconds after the last word. On a free key Google may use it to improve its products", om)),
        sxLine(_("A job the live model hands over"), _("To the chat model: {models}", { models })));
    } else {
      sec.append(sxLine(_("What you type, say or attach"), _("To the chat model: {models}", { models })),
        sxLine(_("Your voice, while you talk"), pv.voice
          ? _("To {voice}'s live voice model; when it doesn't answer, to speech-to-text: {speech}", { voice: pv.voice, speech })
          : _("To speech-to-text: {speech}", { speech })));
    }
    sec.append(
      sxLine(_("The screen, when ALICE looks at it"), pv.vision
        ? _("To {vision}, which describes it for the chat model", { vision: pv.vision }) : _("To the chat model: {models}", { models })),
      sxLine(_("What the computer plays, only when you ask about it"), _("To speech-to-text: {speech}", { speech: (pv.speech || [])
        .filter((s) => s !== "ElevenLabs").map((s) => (s === "local" ? _("Whisper on this computer") : s)).join(", ") || _("no speech-to-text is set up") })),
      sxLine(_("Live's conversation, as text"), _("Until you start a new conversation. No pictures or sound.")),
      sxLine(_("What “Hey Alice” heard and answered"), _("As text, in voice.log on this computer; the oldest goes after 4 MB")),
      sxLine(_("Screen steps"), _("Goals, window titles and button names, in a small log that trims itself")),
      sxLine(_("Long tool results"), _("7 days")),
      sxLine(_("Files you attach"), _("A copy, 30 days")),
      sxLine(_("Voice timing"), _("Lengths only, never your words")));
    for (const c of pv.permissions || []) {
      sec.append(sxLine(c.label, c.status === "ok" ? c.detail : (c.fix || c.detail), null,
        { state: c.status === "ok" ? "ok" : c.status === "missing" ? "bad" : "warn" }));
    }
  }

  const drive = sxSection(page, _("Drive mode"), _("A click or a key of yours in the window ALICE works in takes control back. While she uses your mouse, moving it is enough."));
  drive.append(
    sxLine(_("Let ALICE use the mouse and keyboard"), _("Off: ALICE shows you the steps instead and never clicks or types itself"),
      sxOnOff(v, "drive", "allow_drive_mode", _("Let ALICE use the mouse and keyboard"))),
    sxLine(_("A mouse and keyboard of her own"), _("Yours stay free while ALICE works: on Windows, and on Linux (X11) in Background mode. In an app that doesn't take hers, she uses yours for that step on Windows"),
      sxOnOff(v, "drive", "own_pointer", _("A mouse and keyboard of her own"))),
    sxLine(_("Speed"), _("Deliberate shows each click longer before it happens and types slower"),
      sxOptions([["deliberate", _("Deliberate")], ["balanced", _("Balanced")], ["fast", _("Fast")]], v["drive.speed"] || "balanced",
        (x) => sxSet("drive", "speed", x, _("Speed")), _("Speed"))),
    sxLine(_("Watch for me taking over"), _("ALICE notices your own move, click or key while she drives. Off: she doesn't watch, and Esc twice is the only way to stop her"),
      sxOnOff(v, "computer_use", "drive_takeover_guard", _("Watch for me taking over"))),
    sxLine(_("When you take over"), _("Pause: ALICE waits and goes on from where she was once you let go. Stop: she stops and asks"),
      sxOptions([["pause", _("Pause")], ["stop", _("Stop")]], v["drive.on_takeover"] || "pause",
        (x) => sxSet("drive", "on_takeover", x, _("When you take over")), _("When you take over"))),
    sxLine(_("Go on after"), _("How long the mouse and keyboard rest before ALICE goes on after a pause"),
      sxOptions([["1.5", "1.5 s"], ["2.5", "2.5 s"], ["4", "4 s"], ["8", "8 s"]], String(v["drive.resume_after"] ?? 2.5),
        (x) => sxSet("drive", "resume_after", Number(x), _("Go on after")), _("Go on after"))),
    sxLine(_("Pointer drift allowed"), _("Pixels the pointer may drift (a head pointer, a gamepad) before it counts as you taking over"),
      sxOwn(v, "drive", "takeover_tolerance", _("Pointer drift allowed"), [["4", "4"], ["8", "8"], ["16", "16"], ["32", "32"]], 8, 1, 64), { stack: true }));

  const stop = sxSection(page, _("Emergency stop"));
  stop.append(
    sxLine(_("Esc twice stops everything"), _("Pressing Esc twice within a second stops what ALICE does on the screen, with the chat that does it, and lets go of every key and button. Off: Drive mode won't start"),
      sxOnOff(v, "safety", "kill_switch", _("Esc twice stops everything"))));

  const privacy = sxSection(page, _("Apps ALICE doesn't see"));
  privacy.append(
    sxLine(_("Hide password managers"), _("1Password, Bitwarden, KeePass and the like are blacked out unless you name them in the task"),
      sxOnOff(v, "safety", "hide_password_managers", _("Hide password managers"))),
    sxLine(_("Never"), _("Their windows are blacked out of every screenshot and screen tasks on them are refused. Part of the window title or program name, separated by commas"),
      sxNames(v, "safety", "never_capture_apps", _("Never"), "1Password, KeePass"), { stack: true }),
    sxLine(_("Only when the task names them"), _("Seen only when you ask for something in that app, blacked out otherwise"),
      sxNames(v, "safety", "private_target_only", _("Only when the task names them"), _("e.g. Bitwarden")), { stack: true }));

  // #1557: Guide's circles and arrows and Preview's pointer are drawn by the on-screen overlay (HUD), which is off by default
  const tints = [["aqua", _("Aqua")], ["blue", _("Blue")], ["green", _("Green")], ["yellow", _("Yellow")], ["orange", _("Orange")],
    ["pink", _("Pink")], ["violet", _("Violet")]];
  const ink = sxSection(page, _("Drawings on screen"), _("How Guide shows you where to click, and how Preview shows the steps it would take."));
  ink.append(
    sxLine(_("Show drawings on screen"), _("Guide and Preview open the on-screen overlay for their drawings even when the HUD is off, and close it after 10 minutes with nothing drawn. Off: ALICE tells you the steps in words"),
      sxOnOff(v, "hud", "start_for_guide", _("Show drawings on screen"))),
    sxLine(_("Colour"), _("The colour Guide's circles, boxes and arrows are drawn in"),
      sxOptions(tints, String(v["hud.guide_tint"] ?? "aqua"), (x) => sxSet("hud", "guide_tint", x, _("Colour")), _("Colour")), { stack: true }),
    sxLine(_("Label size"), _("How large Guide's text on the screen is"),
      sxOptions([["normal", _("Normal")], ["large", _("Large")]], v["hud.guide_label_size"] || "normal",
        (x) => sxSet("hud", "guide_label_size", x, _("Label size")), _("Label size"))),
    sxLine(_("Label background"), _("Glass lets the screen show through. Light and Dark are solid, so the text reads the same over any window"),
      sxOptions([["glass", _("Glass")], ["light", _("Light")], ["dark", _("Dark")]], v["hud.guide_label_background"] || "glass",
        (x) => sxSet("hud", "guide_label_background", x, _("Label background")), _("Label background"))),
    sxLine(_("Label beside the shape"), _("Guide also writes the label next to the circle, box or arrow. Off: only at the top of the screen"),
      sxOnOff(v, "hud", "guide_label_near", _("Label beside the shape"))),
    sxLine(_("Words beside ALICE's pointer"), _("What ALICE says in Live and Hey Alice is written next to her own pointer, for as long as it takes to read. Off: only in the bar"),
      sxOnOff(v, "hud", "pointer_text", _("Words beside ALICE's pointer"))));

  const parts = sxSection(page, _("How it works"), _("Each part can be turned off on its own if it misbehaves; ALICE goes back to the older way at once."));
  parts.append(
    sxLine(_("Guide mode"), _("When you ask how to do something, ALICE shows you the steps on screen instead of doing them"),
      sxOnOff(v, "computer_use", "guide_mode", _("Guide mode"))),
    sxLine(_("Instant commands"), _("Simple commands like scroll down, next tab or open Notepad run without asking a model"),
      sxOnOff(v, "computer_use", "instant_commands", _("Instant commands"))),
    sxLine(_("Read only what changed"), _("ALICE looks only at the part of the window that changed and stops waiting as soon as the screen settles"),
      sxOnOff(v, "computer_use", "diff_perception", _("Read only what changed"))),
    sxLine(_("Check every step"), _("After each action ALICE checks that something really changed, and never says done without proof"),
      sxOnOff(v, "computer_use", "verify_outcomes", _("Check every step"))),
    sxLine(_("Flowing screen work"), _("In longer screen jobs each command is done the moment the model has written it. New, so it is off until you try it"),
      sxOnOff(v, "computer_use", "stream_commands", _("Flowing screen work"))),
    sxLine(_("Background actions"), _("ALICE works in a window without taking the mouse, keyboard or focus from you. Off until it has been tried on this computer"),
      sxOnOff(v, "computer_use", "background_mode", _("Background actions"))));
  return pcOnly(page, "screen");
};

/* ================================================================== Tools */
const SX_TOOL_CATS = [
  [_("Files and code"), /^(read_file|write_file|edit_file|multi_edit|list_dir|glob|grep|file_ops|notebook_edit|apply_patch|git|github|find_files)$/],
  [_("Command"), /^(run_command|process_output|process_stop|blender|sandbox)/],
  ["Web", /^(web_|http_request|browser)/],
  [_("Computer and screen"), /^(computer|windows|ui_|clipboard|reflex|system_info|process_list|process_kill|pc|screen|vision)/],
  [_("Agents and plans"), /^(todo|task|team|council|run_plan|ask_user|skill|load_tools|project|agent)/],
  [_("Memory and automation"), /^(memory|feedback|rules|schedule|feeds|notes|report|metrics|action_log|weather)/],
  [_("Home, phone, media"), /^(wifi|android|tv|samsung|media|youtube|spotify|discord|steam|phone|modem|home|whatsapp|gmail|calendar)/],
  [_("Games and flight"), /^(flight|dcs|war|sim|game)/],
];
/* The tools that work on the person's own computer or the things around it (alice/tools/placement.py PC_TOOLS, without the
   ones that work in ALICE's own place on the server): on the web they are listed and off. */
const SX_GAME_TOOLS = ["dcs_wingman", "flight", "game"];
const SX_PC_TOOLS = ["app", "clipboard", "computer", "computer_task", "draw", "guide", "hands", "look", "play", "reflex", "sketch", "ui_act", "ui_elements", "windows",
  "media", "pc_sound", "youtube", "blender", "timeline", "android", "pc", "tv", "wifi", ...SX_GAME_TOOLS];
// and the ones that go when the server has no browser, or its owner allows no programs (alice/places.py)
const SX_BROWSER_TOOLS = ["browser", "preview"];
const SX_COMMAND_TOOLS = ["run_command", "process_output", "process_stop", "process_wait", "process_kill", "process_list", "test_run", "git", "code_review",
  "code_intel", "monitor", "hooks", "make_tool", "mcp_resources"];
const SX_RISK = { read: _("reads"), write: _("writes"), exec: _("runs commands"), computer: _("uses the screen"), network: _("uses the network"), send: _("sends out"), danger: _("dangerous") };
function sxToolCat(name) {
  if (name.startsWith("mcp__")) return _("MCP tools");
  for (const [c, re] of SX_TOOL_CATS) if (re.test(name)) return c;
  return _("Other");
}
/* Tools: what ALICE can use, and everything that adds to it or runs around it (#1154): web search, skills and subagents
   (they were on Assistant), hooks (on Rules and tasks), plugins and DCS (on Setup). */
SX_DRAW.tools = async () => {
  const [r, v, a0, au0, st0] = await Promise.all([api("/api/tools"), sxValues(), api("/api/assistant"), api("/api/automations"), api("/api/setup")]);
  const why = {};  // on the web: a tool that isn't there: place.js' reason
  if (ALICE_WEB) for (const name of SX_PC_TOOLS) why[name] = SX_GAME_TOOLS.includes(name) ? "game" : "screen";
  if (webMissing("browser")) for (const name of SX_BROWSER_TOOLS) why[name] = "browser";
  if (webMissing("commands")) for (const name of SX_COMMAND_TOOLS) why[name] = "commands";
  const onPc = (t) => why[t.name];
  const tools = Array.isArray(r) ? r : [];
  // where ALICE isn't given them at all, they are listed by their names
  if (tools.length) for (const name of Object.keys(why)) if (!tools.some((t) => t.name === name)) tools.push({ name, risk: "", description: "" });
  const off = tools.filter((t) => t.off || onPc(t)).length;
  const page = sxPage(_("Tools"), off ? _("ALICE can use {n} tools; {off} are off.", { n: tools.length - off, off }) : _("ALICE can use {n} tools.", { n: tools.length }));
  sxSection(page, _("Web search")).appendChild(sxLine(_("Google search"), _("web_search tries Google (Gemini) first, DuckDuckGo when the quota runs out"),
    sxOnOff(v, "agent", "search_grounding", _("Google search"))));
  // Which services make pictures was only in config.toml (#1158); image_generate reads it on each use
  const pics = sxSection(page, _("Pictures"), _("The services that may make pictures; ALICE tries the ones it has a key for, one after another, until one works."));
  const plans = { antigravity: "Antigravity", chatgpt: "ChatGPT", grok: "Grok" };  // these make pictures with a subscription
  sxSubset(v, "images", "providers", _("Pictures"), [["antigravity", "Antigravity"], ["chatgpt", "ChatGPT"], ["grok", "Grok"],
    ["cloudflare", "Cloudflare"], ["gemini", "Gemini"]].filter(([k]) => !(ALICE_WEB && plans[k])), pics);
  if (ALICE_WEB) {
    const box = pics.appendChild(el("div"));
    for (const title of Object.values(plans)) box.appendChild(sxLine(title, "", sxSwitch(false, () => false)));
    pcOnly(box, "subscription");
  }
  // a tool's description is the one ALICE itself reads when it picks a tool, so it is in English in every language
  if (window.ALICE_LANG !== "en") page.appendChild(sxNote(_("Each description is the one ALICE reads when it picks a tool, so it is in English.")));
  const cats = [...SX_TOOL_CATS.map(([c]) => c), _("MCP tools"), _("Other")].filter((c) => tools.some((t) => sxToolCat(t.name) === c));
  const bar = el("div", "sx-bar");
  const find = sxField(_("Search tools"), "", { type: "search" });
  const cat = sxSelect([["", _("All kinds ({n})", { n: tools.length })], ...cats.map((c) => [c, `${c} (${tools.filter((t) => sxToolCat(t.name) === c).length})`])], "", () => draw(), _("Kind"));
  bar.append(find, cat);
  page.appendChild(bar);
  const box = el("div");
  page.appendChild(box);
  // Each tool on or off (#1158): an off one isn't sent to the model, and a call to it by name is refused.
  const turn = async (name, on, label) => {
    const r = await sxCall("/api/tools/switch", { name, on }, on ? _("{name} turned on", { name: label }) : _("{name} turned off", { name: label }));
    if (!r) return false;
    sxRedraw();
  };
  const item = (t, name) => {
    const risk = sxText("span", "sx-risk is-" + t.risk, SX_RISK[t.risk] || t.risk);
    const sw = sxSwitch(!t.off, (on) => turn(t.name, on, t.name), _("{name} on or off", { name: t.name }));
    const it = sxItem(name, t.description || "", [t.risk && risk, sw], { mono: true, off: !!t.off });
    it.title = name === t.name ? t.description || "" : t.name + ": " + (t.description || "");
    return it;
  };
  const draw = () => {
    box.replaceChildren();
    const q = find.value.toLowerCase();
    const rows = tools.filter((t) => (!cat.value || sxToolCat(t.name) === cat.value) && (!q || (t.name + " " + (t.description || "")).toLowerCase().includes(q)));
    const groups = new Map();
    for (const t of rows) { const c = sxToolCat(t.name); if (!groups.has(c)) groups.set(c, []); groups.get(c).push(t); }
    for (const [c, list] of groups) {
      const s = sxSection(box, `${c} · ${list.length}`);
      if (c === _("MCP tools") && list.length > 6) {
        // many MCP tools: one fold per server
        const byServer = new Map();
        for (const t of list) {
          const parts = t.name.split("__");
          const srv = parts.length >= 3 ? parts[1] : "mcp";
          if (!byServer.has(srv)) byServer.set(srv, []);
          byServer.get(srv).push(t);
        }
        for (const [srv, srvTools] of byServer) {
          // a whole server at once: one entry, mcp__<server>__*, that also covers tools it adds later
          const allOff = srvTools.every((t) => t.off);
          s.appendChild(sxLine(_("{server}: every tool", { server: srv }), "",
            sxSwitch(!allOff, (on) => turn("mcp__" + srv + "__*", on, srv), _("{name} on or off", { name: srv }))));
          s.appendChild(sxDisclose(_("{server} ({n} tools)", { server: srv, n: srvTools.length }),
            (b) => { for (const t of srvTools) b.appendChild(item(t, t.name.replace(/^mcp__.*?__/, ""))); }, !!q || cat.value === _("MCP tools")));
        }
      } else {
        for (const t of list) if (!onPc(t)) s.appendChild(item(t, t.name));
        for (const reason of new Set(list.map(onPc).filter(Boolean))) {
          const pcs = list.filter((t) => onPc(t) === reason);
          const part = s.appendChild(el("div"));
          for (const t of pcs) part.appendChild(item(t, t.name));
          pcOnly(part, reason);
        }
      }
    }
    if (!rows.length) box.appendChild(sxEmpty(_("No matching tools.")));
  };
  find.addEventListener("input", draw);
  draw();
  if (!SX.indexing) setTimeout(() => find.focus(), 0);
  await sxMcp(page);
  sxSkills(page, a0 || {});
  sxHooks(page, au0 || {});
  sxPlugins(page, (st0 || {}).plugins || { items: [], errors: [], dir: "" });
  sxDcs(page, (st0 || {}).dcs || { dirs: [] });
  return page;
};
/* MCP servers (#1158): added here, not only under [mcp.servers] in config.toml. The server is started and asked for its
   tools before anything is written, and its tools join the open chats at once. Adding one runs a program on this
   computer, so the window asks first and shows the command. */
async function sxMcp(page) {
  const d = (await api("/api/mcp")) || {};
  const list = d.servers || [];
  const sec = sxSection(page, _("MCP servers ({n})", { n: list.length }), _("Services and programs that give ALICE more tools (Notion, GitHub, a database, Blender...). Each one's tools are named mcp__<server>__<tool>."));
  const form = el("div", "sx-sub sx-form");
  form.hidden = true;
  const field = (label, ph, o) => {
    const f = sxField(ph, "", Object.assign({ label, mono: true }, o || {}));
    const row = el("label", "sx-form-r");
    row.append(sxText("span", "sx-entry-l", label), f);
    form.appendChild(row);
    return f;
  };
  const name = field(_("Name"), _("e.g. github"));
  const url = field(_("Address"), _("e.g. https://mcp.notion.com/mcp"));
  const key = field(_("Key"), _("only if the server has no sign-in page"), { type: "password" });
  form.appendChild(sxNote(_("Or, for a server that runs on this computer:")));
  const cmd = field(_("Command"), _("e.g. npx"));
  const args = field(_("Arguments"), _("e.g. -y @modelcontextprotocol/server-github"));
  const env = field(_("Environment"), _("NAME=value, one a line; a token is kept with your keys"), { area: true });
  env.rows = 3;
  const add = sxBtn(_("Try and add"), async () => {
    const line = [cmd.value.trim(), args.value.trim()].filter(Boolean).join(" ");
    const at = url.value.trim();
    if (!name.value.trim() || !(at || cmd.value.trim())) { toast(_("a name and an address or a command are needed")); return; }
    if (at) {
      if (!(await confirmDialog(_("Connect {name}?", { name: name.value.trim() }), _("What ALICE asks this server for leaves this computer: {url}. If it wants a sign-in, the page opens in your browser.", { url: at }), _("Connect")))) return;
    } else if (!(await confirmDialog(_("Start {name}?", { name: name.value.trim() }), ALICE_WEB ? _("ALICE runs this program in her place on the server and asks it for its tools: {command}", { command: line })
      : _("ALICE runs this program on this computer and asks it for its tools: {command}", { command: line }), _("Start")))) return;
    const r = await api("/api/mcp/add", at ? { name: name.value.trim(), url: at, key: key.value.trim() }
      : { name: name.value.trim(), command: cmd.value.trim(), args: args.value, env: env.value });
    if (!r || !r.ok) { toast((r && r.error) || _("could not add")); return; }
    toast(_("{name} added · {n} tools", { name: name.value.trim(), n: (r.tools || []).length }));
    sxRedraw();
  }, "p");
  form.appendChild(sxActions(add, sxBtn(_("Cancel"), () => { form.hidden = true; }, "q")));
  sec.append(sxActions(sxBtn(_("Add a server"), () => { form.hidden = !form.hidden; if (!form.hidden) setTimeout(() => name.focus(), 0); })), form);
  for (const x of list) {
    const state = !x.enabled ? _("off in config.toml") : x.running ? _("{n} tools", { n: x.tools }) : _("didn't start; see Health");
    const remove = sxBtn(_("Remove"), async () => {
      if (!(await confirmDialog(_("Remove {name}?", { name: x.name }), x.url ? _("Its tools and its sign-in leave ALICE, and its lines leave config.toml.")
        : _("The program stops, its tools leave ALICE and its lines leave config.toml."), _("Remove")))) return;
      if (await sxCall("/api/mcp/remove", { name: x.name }, _("{name} removed", { name: x.name }))) sxRedraw();
    }, "d");
    const acts = [remove];
    if (x.url && !x.key && x.enabled) acts.unshift(sxBtn(_("Sign in"), async () => {
      toast(_("the sign-in page opens in your browser"));
      if (await sxCall("/api/mcp/signin", { name: x.name }, _("{name} connected", { name: x.name }))) sxRedraw();
    }));
    sec.appendChild(sxItem(x.name, (x.url || [x.command, ...x.args].join(" ")) + " · " + state, acts, { dot: !x.enabled ? "off" : x.running ? "ok" : "bad", mono: true }));
  }
  if (!list.length) sec.appendChild(sxEmpty(_("None yet.")));
  if (webMissing("commands")) pcOnly(sec, "commands");
}
/* Skills and subagents: on or off, edited and added here (#1158); they were read-only, and the only way was a file by hand.
   A skill from the memory vault or a .claude folder isn't changed in place: saving writes your own copy, which wins. */
function sxSkills(page, d) {
  const skills = sxSection(page, _("Skills and subagents"), _("Each description is the one written in that skill's or subagent's own file, in the language it was written in."));
  const form = el("div", "sx-sub sx-form");
  form.hidden = true;
  const field = (label, ph, o) => {
    const f = sxField(ph, "", Object.assign({ label }, o || {}));
    const row = el("label", "sx-form-r");
    row.append(sxText("span", "sx-entry-l", label), f);
    form.appendChild(row);
    return [f, row];
  };
  const [name] = field(_("Name"), _("e.g. unity-build"), { mono: true });
  const [desc] = field(_("Description"), _("One line: when to use it"));
  const [body] = field(_("Instructions"), _("What ALICE should do, step by step"), { area: true });
  body.rows = 8;
  const [tools, toolsRow] = field(_("Tools"), _("all when empty, or e.g. read_file, grep, git"), { mono: true });
  const [model, modelRow] = field(_("Model"), _("same as the chat when empty, or brain, fast or provider:model"), { mono: true });
  const whereRow = el("label", "sx-form-r");
  const where = sxSelect([["user", _("In every project")], ["project", _("Only in this project")]], "user", () => {}, _("Where"));
  whereRow.append(sxText("span", "sx-entry-l", _("Where")), where);
  form.appendChild(whereRow);
  const copyNote = sxNote(_("This one comes from the memory vault or a .claude folder. Saving keeps that file and writes your own copy, which ALICE uses instead."));
  form.appendChild(copyNote);
  let kind = "skill", steps = 40;
  const open = (k, x) => {
    kind = k;
    name.value = x ? x.name : "";
    name.disabled = !!x;
    desc.value = x ? x.description || "" : "";
    body.value = x ? x.body || "" : "";
    tools.value = x && x.tools ? x.tools.join(", ") : "";
    model.value = x ? x.model || "" : "";
    steps = x && x.max_steps ? x.max_steps : 40;
    where.value = x && x.where === "project" ? "project" : "user";
    toolsRow.hidden = modelRow.hidden = k !== "agent";
    copyNote.hidden = !(x && x.where === "other");
    save.textContent = x ? _("Save") : k === "agent" ? _("Add the subagent") : _("Add the skill");
    form.hidden = false;
    setTimeout(() => (x ? desc : name).focus(), 0);
  };
  const save = sxBtn(_("Save"), async () => {
    const n = name.value.trim();
    const r = kind === "agent"
      ? await api("/api/agents/save", { name: n, description: desc.value, prompt: body.value, model: model.value.trim(), max_steps: steps, where: where.value,
        tools: tools.value.split(",").map((t) => t.trim()).filter(Boolean) })
      : await api("/api/skills/save", { name: n, description: desc.value, body: body.value, where: where.value });
    if (!r || !r.ok) { toast((r && r.error) || _("could not save")); return; }
    toast(r.note || _("saved"));
    sxRedraw();
  }, "p");
  form.appendChild(sxActions(save, sxBtn(_("Cancel"), () => { form.hidden = true; }, "q")));
  skills.appendChild(sxActions(sxBtn(_("New skill"), () => open("skill")), sxBtn(_("New subagent"), () => open("agent"))));
  skills.appendChild(form);
  const edit = async (k, x) => {
    if (k === "skill") {
      const r = await api("/api/skills/read", { name: x.name });
      if (!r || !r.ok) { toast((r && r.error) || _("could not read it")); return; }
      open(k, r);
      return;
    }
    const all = await api("/api/subagents");
    const def = ((all && all.defs) || []).find((a) => a.name === x.name);
    if (!def) { toast(_("could not read it")); return; }
    open(k, Object.assign({}, def, { body: def.prompt, where: x.where }));
  };
  const items = [...(d.skills || []).map((x) => ["skill", x]), ...(d.agents || []).map((x) => ["agent", x])];
  for (const [k, x] of items) {
    const label = k === "skill" ? _("skill") : _("subagent");
    const on = sxSwitch(!x.off, async (v) => {
      const r = await sxCall("/api/skills/switch", { kind: k, name: x.name, on: v }, v ? _("{name} turned on", { name: x.name }) : _("{name} turned off", { name: x.name }));
      if (!r) return false;
      sxRedraw();
    }, _("{name} on or off", { name: x.name }));
    const acts = [sxBtn(_("Edit"), () => edit(k, x), "q"), on];
    if (k === "agent" && x.where !== "other") {
      acts.splice(1, 0, sxBtn(_("Delete"), async () => {
        if (!(await confirmDialog(_("Delete {name}?", { name: x.name }), _("Its file is removed: {path}", { path: x.path }), _("Delete")))) return;
        if (await sxCall("/api/agents/delete", { name: x.name }, _("deleted"))) sxRedraw();
      }, "d"));
    }
    const it = sxItem(x.name, x.description ? label + " · " + x.description : label, acts, { off: !!x.off });
    it.title = x.path || "";
    skills.appendChild(it);
  }
  if (!items.length) skills.appendChild(sxEmpty(_("None yet. New skill teaches ALICE how to do one job; New subagent makes a helper with its own instructions and tools.")));
}
// How the last run of a hook went. One that keeps failing says why, since a broken hook is skipped without a word (#1969).
function hookRun(r) {
  if (!r.at) return sxText("div", "sx-item-m", _("has not run yet"));
  const ran = _("last run {when} · {secs} s · exit {code}", { when: sxWhen(r.at), secs: r.secs, code: r.code });
  if (r.fails) return sxNote(ran + " · " + _("failed {n} times in a row: {error}", { n: r.fails, error: r.error || "" }), "bad");
  return sxText("div", "sx-item-m", ran + (r.error ? " · " + _("last error {when}: {error}", { when: sxWhen(r.error_at), error: r.error }) : ""));
}
// Hooks: commands that run around a tool call or an answer. A developer feature, so it is with the tools (#1154).
function sxHooks(page, d) {
  const call = (action, extra) => api("/api/automations/action", Object.assign({ action }, extra || {}));
  const after = (msg) => (r) => {
    if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return false; }
    if (msg) toast(msg);
    sxRedraw();
    return true;
  };
  const hooks = sxSection(page, _("Hooks ({n})", { n: (d.hooks || []).length }), _("PostToolUse: after a tool (exit 2 = the error goes to ALICE) · ")
    + _("PreToolUse: before (2 = block) · Stop: when the answer ends (2 = keep going) · UserPromptSubmit / SessionStart: the output ")
    + _("is added to the context. File: ") + (d.hooks_path || ""));
  for (const text of d.hook_problems || []) hooks.appendChild(sxNote(text, "bad"));
  hooks.appendChild(sxNote(_("TaskEnd: a background job has ended · SubagentStop: a subagent has ended · Watch: a watch reports something · PermissionRequest: ALICE asks for permission · SessionEnd: a chat is closed. ALICE doesn't wait for these.")));
  // Sending an event out of the computer: a switch of its own, and only the fields typed here go (alice/hook_http.py).
  const WEB = _("Send events to web addresses");
  hooks.appendChild(sxLine(WEB, _("A hook can then send an event to an address of yours, such as Discord or ntfy. Only the fields you choose are sent."),
    sxSwitch(!!d.hook_http_on, (on) => sxSet("agent", "http_hooks", on, WEB).then((ok) => { if (ok) sxRedraw(); return ok || false; }), WEB)));
  const how = sxSelect([["command", _("Run a command")], ["http", _("Send to an address")]], "command", (x) => shape(x), _("What the hook does"));
  how.hidden = !d.hook_http_on;
  const url = sxField(_("address, or a name from .env such as ${DISCORD_WEBHOOK}"), "", { mono: true });
  const fields = sxField(_("fields to send, e.g. name, ok"), "", { mono: true });
  fields.title = (d.hook_fields || []).join(", ");
  const form = sxSelect([["json", "JSON"], ["text", _("Text (ntfy)")], ["discord", "Discord"]], "json", () => {}, _("Format"));
  const shape = (x) => {
    const web = x === "http";
    cmd.hidden = web; url.hidden = fields.hidden = form.hidden = !web;
    bgFor(ev.value);
  };
  const bg = sxSelect([["", _("ALICE waits for it")], ["1", _("In the background")]], "", () => {}, _("Does ALICE wait for the hook?"));
  const bgFor = (e) => { bg.hidden = how.value === "http" || !(d.hook_background || []).includes(e); if (bg.hidden) bg.value = ""; };
  const ev = sxSelect((d.hook_events || []).map((e) => [e, e]), "PostToolUse", (e) => bgFor(e), _("Event type"));
  const mt = sxField(_("tool (regex) e.g. edit_file|write_file|multi_edit"), "", { mono: true });
  const cmd = sxField(_("command e.g. ruff format \"$ALICE_TOOL_PATH\""), "", { mono: true });
  shape("command");
  const addH = sxBtn(_("Add"), async () => {
    if (how.value === "http") {
      if (!url.value.trim()) { toast(_("the address is empty")); return; }
      const sent = ["event", ...fields.value.split(",").map((f) => f.trim()).filter(Boolean)].join(", ");
      const yes = await confirmDialog(_("Add the hook?"),
        _("On every {event}{matcher} event this is sent to {address}:\n{fields}", { event: ev.value, matcher: mt.value ? " [" + mt.value + "]" : "", address: url.value.trim(), fields: sent }), _("Add"));
      if (yes) await call("hook_add", { event: ev.value, matcher: mt.value, url: url.value.trim(), fields: fields.value, format: form.value }).then(after(_("hook added")));
      return;
    }
    if (!cmd.value.trim()) { toast(_("the command is empty")); return; }
    const ok = await confirmDialog(_("Add the hook?"),
      _("On every {event}{matcher} event this command will run:\n{command}", { event: ev.value, matcher: mt.value ? " [" + mt.value + "]" : "", command: cmd.value }), _("Add"));
    if (ok) await call("hook_add", { event: ev.value, matcher: mt.value, command: cmd.value, background: bg.value === "1" }).then(after(_("hook added")));
  }, "p");
  const hform = el("div", "sx-new sx-hook");
  const entry = sxEntry(cmd, addH);
  entry.insertBefore(url, addH);
  hform.append(how, ev, bg, form, mt, fields, entry);
  hooks.appendChild(hform);
  for (const h of d.hooks || []) {
    const out = el("div", "sx-item-m");
    const meta = el("div");
    meta.append(sxText("div", "sx-item-m", h.event + (h.matcher ? " · " + h.matcher : _(" · every tool")) + " · " + _("{secs} s", { secs: h.timeout })
      + (h.http ? " · " + _("sends: {fields}", { fields: ["event", ...h.fields].join(", ") }) + (d.hook_http_on ? "" : " · " + _("turned off"))
        : h.background ? " · " + _("in the background") : "") + (h.fixed ? _(" · in config.toml") : "")), hookRun(h.last || {}), out);
    hooks.appendChild(sxItem(h.command, meta, h.fixed ? [] : [
      sxBtn(_("Try"), () => call("hook_test", { index: h.index }).then((r) => {
        if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return; }
        out.textContent = _("exit {code}", { code: r.code }) + (r.stdout ? " · " + r.stdout : "") + (r.stderr ? " · " + r.stderr : "");
      }), "q"),
      sxBtn(_("Delete"), () => call("hook_rm", { index: h.index }).then((x) => { if (after()(x)) sxGone(_("hook deleted"), "/api/automations/action", x.undo); }), "d"),
    ], { mono: true }));
  }
  if (webMissing("commands")) pcOnly(hooks, "commands");
}
// Your own tools as Python files (they were on Setup).
function sxPlugins(page, pl) {
  const pls = sxSection(page, _("Plugins ({n})", { n: pl.items.length }), _("Your own tools") + ". " + _("As Python files in ") + pl.dir + _(". Changes apply when ALICE restarts."));
  const name = sxField(_("new plugin name"), "");
  pls.append(sxEntry(name, sxBtn(_("Create a template"), () => sxSetup("plugin_new", { name: name.value.trim() }).then((r) => ownOpened(r) || sxDone(_("created and opened"))(r)).then(sxRedraw))),
    sxActions(sxBtn(_("Open the folder"), () => sxSetup("plugin_folder").then((r) => ownOpened(r) || sxDone()(r)))));
  for (const p of pl.items) pls.appendChild(sxItem(p.name + (p.version ? " " + p.version : ""), p.mode + " · " + (p.tools.join(", ") || "-"), [], { dot: "ok" }));
  for (const e of pl.errors) pls.appendChild(sxNote(e, "bad"));
}
// DCS World: the flight data export and the kneeboard ALICE writes, which the flight tools read (it was on Setup).
function sxDcs(page, dc) {
  const installed = dc.dirs.some((x) => x.installed);
  const ds = sxSection(page, "DCS World");
  ds.appendChild(sxLine(_("Flight data and kneeboard"), dc.dirs.length
    ? dc.dirs.map((x) => x.path + (x.installed ? _(" ✓ installed") : _(" · not installed"))).join(" · ") + (dc.mission ? _(" · last mission: ") + dc.mission : "")
    : _("DCS Saved Games folder not found (DCS must have been opened once)."),
    dc.dirs.length ? sxActions(
      sxBtn(_("Write the kneeboard"), () => sxSetup("dcs_kneeboard").then(sxDone((r) => _("{n} pages written", { n: r.pages }) + (r.mission ? " (" + r.mission + ")" : ""))).then(sxRedraw)),
      sxBtn(installed ? _("Remove") : _("Install"), () => sxSetup("dcs_install", { on: !installed }).then(sxDone(installed ? _("removed") : _("installed; restart DCS"))).then(sxRedraw), installed ? "" : "p")) : null,
    { stack: dc.dirs.length > 0 }));
  pcOnly(ds, "game");
}

/* ================================================================== Shortcuts */
// On a Mac the Ctrl key is shown as ⌘.
const IS_MAC = /Mac|iPhone|iPad/.test((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || navigator.userAgent || "");
const macKeys = (k) => (IS_MAC ? k.replace(/\bCtrl\b/g, "⌘") : k);
// Every key here has its handler in ui.js, lumiere.js or procs.js; tests/test_settings_shortcuts.py checks the two agree (#1148).
const SHORTCUTS = [
  ["Ctrl+K", _("Go to: chats, pages and commands")], ["Ctrl+Shift+P", _("Go to (the same window)")],
  ["Ctrl+,", _("Settings")], ["Ctrl+B", _("Sidebar")], ["Ctrl+Shift+O", _("New chat")],
  ["Ctrl+J", _("Side panel (plan, changes, context)")], ["Ctrl+O", _("Expand/collapse tool details")],
  ["Ctrl+Shift+E", _("Widen / narrow the chat")], ["Ctrl+Shift+B", _("Move the running command to the background")],
  ["Ctrl + / Ctrl −", _("Zoom the interface in / out (Ctrl+0 resets)")],
  ["Enter", _("Send (while ALICE works it goes to the running work; commands and files wait for the end)")], ["Shift+Enter", _("New line")], ["Ctrl+V", _("Paste an image")],
  ["↑ / ↓", _("Bring back earlier messages (when the box is empty)")], ["Shift+Tab", _("Change the permission mode")],
  ["1 / 2 / 3 / 4", _("Answer the permission card: allow / always in this session / always in this project / deny")],
  ["1 … 6", _("Pick an answer on a question card")], ["Esc", _("Stop / close the menu")],
];
const SX_BROWSER_KEEPS = new Set(["Ctrl+Shift+P"]);  // Firefox opens a private window; Ctrl+K does the same as it
const SX_WEB_KEYS = [["Alt+N", _("Memory: new note")], ["Alt+W", _("Memory: close this tab")], ["Alt+T", _("Memory: next tab (with Shift, the one before)")]];
SX_DRAW.keys = async () => {
  const page = sxPage(_("Shortcuts"), _("Keys that work anywhere in ALICE, and the commands you can type after a slash in the message box."));
  const kb = sxSection(page, _("Keyboard"));
  for (const [k, v] of SHORTCUTS) if (!(ALICE_WEB && SX_BROWSER_KEEPS.has(k))) kb.appendChild(sxLine(v, "", sxKeys(macKeys(k))));
  // the browser keeps Ctrl+N, Ctrl+W and Ctrl+Tab for itself: Memory has these in their place (kasa.js)
  if (ALICE_WEB && !SX_PHONE) for (const [k, v] of SX_WEB_KEYS) kb.appendChild(sxLine(v, "", sxKeys(k.replace("Alt+", IS_MAC ? "⌥" : "Alt+"))));
  // The quick bar's keys were only in config.toml (#1158); the core starts the bar, so it takes them when it starts again
  const vals = await sxValues();
  const quick = sxSection(page, _("Quick bar"), _("Keys that work everywhere on this computer while the core runs. A change counts after the core restarts (Core page)."));
  quick.append(
    sxLine(_("Quick bar"), _("Ask ALICE from any app"), sxOnOff(vals, "quick", "enabled", _("Quick bar"))),
    sxLine(_("Open the quick bar"), "", sxHotkey(vals, "quick", "hotkey", _("Open the quick bar"))),
    sxLine(_("Ask about part of the screen"), "", sxHotkey(vals, "quick", "region_hotkey", _("Ask about part of the screen"))),
    sxLine(_("Explain the copied text"), "", sxHotkey(vals, "quick", "clipboard_hotkey", _("Explain the copied text"))));
  pcOnly(quick, "hotkey");
  const cmds = sxSection(page, _("Slash commands"));
  // the computer's page has the list already, the phone asks for it (#1770)
  const list = (S.commands || []).length ? S.commands : await api("/api/commands").catch(() => null);
  const all = Array.isArray(list) ? list : [];
  for (const c of all) cmds.appendChild(sxItem("/" + c.name, (c.description || "") + (c.kind === "custom" ? _(" (custom)") : ""), [], { mono: true }));
  if (!all.length) cmds.appendChild(sxEmpty(_("No commands.")));
  return page;
};
