/* Settings, the Automations pages: Rules and tasks, Notes and Logs. Built with the kit in settings.js. */

/* ================================================================== Rules and tasks */
/* A rule ("tell me if the GPU goes over 85"), a scheduled task ("every morning at 9 ...") is written as a plain sentence;
   ALICE shows what it understood and saves it once you approve. */
function sxUnderstood(placeholder, example, parse, preview, save) {
  const box = el("div", "sx-new");
  const field = sxField(placeholder, "");
  const out = el("div");
  const go = sxBtn(_("Add"), async () => {
    const text = field.value.trim();
    if (!text) return;
    go.textContent = _("understanding…");
    const r = await parse(text);
    go.textContent = _("Add");
    out.replaceChildren();
    if (!r || !r.ok) { toast((r && r.error) || _("not understood")); return; }
    const card = el("div", "sx-understood");
    card.appendChild(sxText("h3", "sx-sub-t", _("What I understood")));
    const dl = el("dl", "sx-dl");
    for (const [k, v] of preview(r.view)) if (v) dl.append(sxText("dt", "", k), sxText("dd", "", v));
    card.append(dl, sxActions(
      sxBtn(_("Save"), async () => {
        const x = await save(r);
        if (x && x.ok) { field.value = ""; out.replaceChildren(); toast(_("saved")); sxRedraw(); }
        else toast((x && x.error) || _("didn't work"));
      }, "p"),
      sxBtn(_("Cancel"), () => out.replaceChildren(), "q")));
    out.appendChild(card);
  }, "p");
  box.append(sxEntry(field, go), sxText("p", "sx-hint", _("Example: ") + example), out);
  return box;
}
SX_DRAW.auto = async () => {
  const d = await api("/api/automations");
  const page = sxPage(_("Rules and tasks"), _("What ALICE does on its own. Write it in plain words; it shows what it understood and saves it when you approve. ")
    + _("Saying \"every morning at 9 ...\" by voice or in a chat writes to the same place."));
  if (!d) { page.appendChild(sxNote(_("Could not read the status."), "bad")); return page; }
  const call = (action, extra) => api("/api/automations/action", Object.assign({ action }, extra || {}));
  const after = (msg) => (r) => {
    if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return false; }
    if (msg) toast(msg);
    sxRedraw();
    return true;
  };
  if (!d.core_running) {
    page.appendChild(sxLine(_("The core isn't running"), _("Rules, tasks and feeds run while the core is running."),
      sxBtn(_("Go to the core"), () => showSettings("system")), { state: "warn" }));
  }

  const rules = sxSection(page, _("Rules ({n})", { n: d.rules.length }));
  rules.appendChild(sxUnderstood(_("What should I tell you about?"), _("\"tell me if the GPU stays over 85 degrees for 2 minutes\", \"warn me when the disk is 90% full\""),
    (text) => call("rule_parse", { text }),
    (v) => [[_("Condition"), v.condition], [_("Message"), v.message], [_("Severity"), v.severity], [_("Modes"), (v.modes || []).join(", ")],
      [_("Asks first"), v.confirm], [_("What ALICE does"), v.agent]],
    (r) => call("rule_add", { rule: r.rule })));
  for (const r of d.rules) {
    rules.appendChild(sxItem(r.text, r.condition + " · " + r.message + (r.agent ? _(" · ALICE looks into it") : "") + (r.enabled ? "" : _(" · off")), [
      sxSwitch(r.enabled, (on) => call("rule_enable", { id: r.id, on }).then(after()), r.enabled ? _("Turn the rule off") : _("Turn the rule on")),
      sxBtn(_("Delete"), () => call("rule_rm", { id: r.id }).then(after(_("rule deleted"))), "d"),
    ], { off: !r.enabled }));
  }

  const tasks = sxSection(page, _("Scheduled tasks ({n})", { n: d.tasks.length }));
  tasks.appendChild(sxUnderstood(_("What should I do, and when?"), _("\"summarize the Discord messages every morning at 9\", \"weekly report on Friday at 18:00\""),
    (text) => call("task_parse", { text }),
    (v) => [[_("When"), v.when], [_("First run"), v.next], [_("What to do"), v.prompt], [_("If missed"), v.catch_up ? _("made up for on start") : _("skipped")]],
    (r) => call("task_add", { task: r.task })));
  for (const t of d.tasks) {
    const meta = el("div", "sx-item-m");
    meta.textContent = t.when + (t.enabled ? _(" · next: {when}", { when: t.next }) : _(" · off"))
      + _(" · last: {when}", { when: t.last || _("never") }) + (t.pending ? _(" · runs on the next tick") : "");
    const w = el("div");
    w.appendChild(meta);
    if (t.result) w.appendChild(sxDisclose(_("last result"), (b) => b.appendChild(sxText("p", "sx-result", t.result))));
    tasks.appendChild(sxItem(t.text, w, [
      sxBtn(_("Run now"), () => call("task_run", { id: t.id }).then(after(d.core_running ? _("runs on the next core tick") : _("runs when the core starts"))), "q"),
      sxSwitch(t.enabled, (on) => call("task_enable", { id: t.id, on }).then(after()), t.enabled ? _("Turn the task off") : _("Turn the task on")),
      sxBtn(_("Delete"), () => call("task_rm", { id: t.id }).then(after(_("task deleted"))), "d"),
    ], { off: !t.enabled }));
  }

  const hooks = sxSection(page, _("Hooks ({n})", { n: (d.hooks || []).length }), _("PostToolUse: after a tool (exit 2 = the error goes to ALICE) · ")
    + _("PreToolUse: before (2 = block) · Stop: when the answer ends (2 = keep going) · UserPromptSubmit / SessionStart: the output ")
    + _("is added to the context. File: ") + (d.hooks_path || ""));
  const ev = sxSelect((d.hook_events || []).map((e) => [e, e]), "PostToolUse", () => {}, _("Event type"));
  const mt = sxField(_("tool (regex) e.g. edit_file|write_file|multi_edit"), "", { mono: true });
  const cmd = sxField(_("command e.g. ruff format \"$ALICE_TOOL_PATH\""), "", { mono: true });
  const addH = sxBtn(_("Add"), async () => {
    if (!cmd.value.trim()) { toast(_("the command is empty")); return; }
    const ok = await confirmDialog(_("Add the hook?"),
      _("On every {event}{matcher} event this command will run:\n{command}", { event: ev.value, matcher: mt.value ? " [" + mt.value + "]" : "", command: cmd.value }), _("Add"));
    if (ok) await call("hook_add", { event: ev.value, matcher: mt.value, command: cmd.value }).then(after(_("hook added")));
  }, "p");
  const hform = el("div", "sx-new sx-hook");
  hform.append(ev, mt, sxEntry(cmd, addH));
  hooks.appendChild(hform);
  for (const h of d.hooks || []) {
    const out = el("div", "sx-item-m");
    const meta = el("div");
    meta.append(sxText("div", "sx-item-m", h.event + (h.matcher ? " · " + h.matcher : _(" · every tool")) + " · " + _("{secs} s", { secs: h.timeout })
      + (h.fixed ? _(" · in config.toml") : "")), out);
    hooks.appendChild(sxItem(h.command, meta, h.fixed ? [] : [
      sxBtn(_("Try"), () => call("hook_test", { index: h.index }).then((r) => {
        if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return; }
        out.textContent = _("exit {code}", { code: r.code }) + (r.stdout ? " · " + r.stdout : "") + (r.stderr ? " · " + r.stderr : "");
      }), "q"),
      sxBtn(_("Delete"), () => call("hook_rm", { index: h.index }).then(after(_("hook deleted"))), "d"),
    ], { mono: true }));
  }

  const feeds = sxSection(page, _("Feeds ({n})", { n: d.feeds.length }));
  feeds.appendChild(sxLine(_("Watch connected services"), _("Like telling you when your name comes up on Discord or a friend starts a game. ")
    + _("The definitions are in {path}.", { path: d.feeds_path }),
    sxBtn(d.feeds_file ? _("Open the file") : _("Create a sample file"), () => call("feed_open").then((r) => {
      if (!r || !r.ok) { toast((r && r.error) || _("could not open")); return; }
      toast(r.created ? _("sample file created and opened; the core reads it when you save") : _("file opened"));
      sxRedraw();
    }))));
  for (const e of d.feed_errors || []) feeds.appendChild(sxNote(e, "warn"));
  for (const f of d.feeds) {
    const out = el("div", "sx-verdicts");
    const meta = el("div");
    meta.append(sxText("div", "sx-item-m", f.describe + (f.agent ? " · ALICE: " + f.agent : "")), out);
    const test = sxBtn(_("Try"), async () => {
      test.textContent = _("checking…");
      const r = await call("feed_test", { name: f.name });
      test.textContent = _("Try");
      out.replaceChildren();
      if (!r || !r.ok) { out.appendChild(sxNote((r && r.error) || _("didn't work"), "bad")); return; }
      out.appendChild(sxText("p", "sx-item-m", _("{total} items, {passed} meet the condition (no notification sent)", { total: r.total, passed: r.passed })));
      const ul = el("ul", "sx-verdict-l");
      for (const v of r.items) {
        const li = el("li", v.ok ? "is-ok" : "");
        li.append(sxDot(v.ok ? (v.severity === "critical" ? "warn" : "ok") : "off"), sxText("span", "", v.title + (v.body ? ": " + v.body : "")), sxText("small", "", v.reason));
        ul.appendChild(li);
      }
      out.appendChild(ul);
    }, "q");
    feeds.appendChild(sxItem(f.name + (f.enabled ? "" : _(" (off)")), meta, [test], { off: !f.enabled }));
  }
  return page;
};

/* ================================================================== Notes */
/* A report on a schedule (the morning summary, the weekly report): its time, weekdays only, set up or remove. */
function sxSchedule(title, sub, info, def, weekdaysOpt, prefix, show) {
  const at = el("input", "sx-field sx-time");
  at.type = "time";
  at.value = (info && info.at) || def;
  at.setAttribute("aria-label", _("{name}: time", { name: title }));
  const ctl = el("div", "sx-sched");
  ctl.appendChild(at);
  let wd = null;
  if (weekdaysOpt) {
    wd = el("label", "sx-check");
    const c = el("input");
    c.type = "checkbox";
    c.checked = !!(info && info.weekdays);
    wd.append(c, sxText("span", "", _("on weekdays")));
    wd.box = c;
    ctl.appendChild(wd);
  }
  ctl.appendChild(sxBtn(info ? _("Update") : _("Install"), () => api("/api/notes/action", { action: prefix + "_install", at: at.value, weekdays: wd ? wd.box.checked : false })
    .then((r) => { toast(r && r.ok ? _("{name} set up", { name: title }) : (r && r.error) || _("could not set up")); sxRedraw(); }), info ? "" : "p"));
  if (info) ctl.appendChild(sxBtn(_("Remove"), () => api("/api/notes/action", { action: prefix + "_remove" }).then(() => { toast(_("{name} removed", { name: title })); sxRedraw(); }), "q"));
  ctl.appendChild(show);
  return sxLine(title, info ? _("installed: {when}", { when: info.when }) + (info.enabled ? "" : _(" (off)")) : sub, ctl, { stack: true });
}
SX_DRAW.notes = async () => {
  const page = sxPage(_("Notes"), _("What you told ALICE with \"take a note: ...\" is here. You can also ask by voice \"what did I note yesterday\"."));
  const field = sxField(_("Type a new note or search your notes"), "");
  const addNote = sxBtn(_("Take a note"), async () => {
    const text = field.value.trim();
    if (!text) return;
    const r = await api("/api/notes/action", { action: "add", text });
    if (!r || !r.ok) { toast((r && r.error) || _("could not save")); return; }
    field.value = "";
    toast(_("note saved"));
    load();
  }, "p");
  page.appendChild(sxEntry(field, addNote));
  const list = sxSection(page, "");
  const reports = sxSection(page, _("Morning summary and weekly report"));
  const out = el("div", "sx-report");
  let timer = 0;
  const show = (label, action) => {
    const b = sxBtn(label, async () => {
      b.textContent = _("preparing…");
      const r = await api("/api/notes/action", { action });
      b.textContent = label;
      if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return; }
      out.replaceChildren(sxCode(r.text));
      if (r.path) out.appendChild(sxActions(sxBtn(_("Open the page"), () => api("/api/notes/action", { action: "report_show", open: true }))));
    }, "q");
    return b;
  };
  async function load() {
    const q = field.value.trim();
    const d = await api("/api/notes?q=" + encodeURIComponent(q));
    if (!d) return;
    list.replaceChildren(sxText("h2", "sx-sec-t", q ? _("Matching ({n})", { n: d.notes.length }) : _("Notes ({n})", { n: d.total })));
    if (!d.notes.length) list.appendChild(sxEmpty(q ? _("No matching notes; add one with \"Take a note\".") : _("No notes yet.")));
    for (const n of d.notes) {
      const it = sxItem(n.text, n.when, [sxBtn(_("Delete"), () => api("/api/notes/action", { action: "remove", ts: n.ts }).then(() => { toast(_("note deleted")); load(); }), "d")]);
      it.classList.add("is-note");
      list.appendChild(it);
    }
    reports.replaceChildren(sxText("h2", "sx-sec-t", _("Morning summary and weekly report")),
      sxSchedule(_("Morning summary"), _("Every morning: calendar, weather, what happened overnight and notes left from yesterday."), d.brief, "08:00", true, "brief", show(_("Show now"), "brief_show")),
      sxSchedule(_("Weekly report"), _("Sunday evening: temperatures, disk, the biggest memory users, warnings."), d.report, "20:00", false, "report", show(_("Show now"), "report_show")),
      out);
  }
  field.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 250); });
  await load();
  return page;
};

/* ================================================================== Logs */
SX_DRAW.logs = async () => {
  const page = sxPage(_("Logs"), _("What ALICE sent on your behalf, and answers you didn't like. Every answer you didn't like goes into the test set; ")
    + _("\"Run the tests\" asks those again and shows whether they got better."));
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

  const tests = sxSection(page, _("Test set"));
  const box = el("div");
  tests.appendChild(box);
  const draw = (r) => {
    box.replaceChildren();
    const last = d.last_run ? _(" · last run {when}: {passed}/{total} passed", { when: d.last_run.when, passed: d.last_run.passed, total: d.last_run.total }) : "";
    let ctl;
    if (r.state === "running") ctl = sxBtn(_("Stop"), () => act("eval_stop").then(tick));
    else {
      const add = sxBtn(_("Add from voice.log"), () => act("eval_from_log", { n: 20 }).then((x) => { toast(x && x.ok ? _("{n} cases added", { n: x.added }) : _("could not add")); sxRedraw(); }), "q");
      add.title = _("Add your last 20 voice requests as cases");
      ctl = sxActions(add, sxBtn(_("Open the file"), () => act("eval_open").then((x) => { if (!x || !x.ok) toast((x && x.error) || _("could not open")); }), "q"),
        sxBtn(_("Run the tests"), () => act("eval_run").then((x) => { if (!x || !x.ok) toast((x && x.error) || _("didn't start")); return tick().then(() => sxPoll(box, tick, 1000)); }), "p"));
    }
    box.appendChild(sxLine(_("{n} cases", { n: d.cases }) + last, "", ctl, { stack: r.state !== "running" }));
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
