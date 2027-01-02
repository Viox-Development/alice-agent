/* Settings, the Automations pages: Rules and tasks, and Notifications. Built with the kit in settings.js. Notes are on the
   Memory page (kasa.js) and the logs on System > Activity since #1154. */

/* ================================================================== Rules and tasks */
// What of the person's a rule reads that isn't there on the web (place.js' reason), or "".
const sxRuleNeeds = (condition) => (!ALICE_WEB ? "" : /^\s*pc\./.test(condition) ? "metrics" : /^\s*watch\./.test(condition) ? "watch" : "");
/* A rule ("tell me if the GPU goes over 85") or a scheduled task ("every morning at 9 ...") is written as a plain sentence
   in one box, as on the phone: ALICE works out which kind it is, shows what it understood and saves it once you
   approve (#1158). A row's Edit puts its sentence back in the box; saving then replaces that row, in its place. */
function sxUnderstood(call) {
  const box = el("div", "sx-new");
  const field = sxField(_("What should I tell you about, or do, and when?"), "");
  const out = el("div");
  const editing = el("div", "sx-editing");
  editing.hidden = true;
  let target = null; // { kind, id } of the row being edited
  const stopEditing = () => { target = null; editing.hidden = true; editing.replaceChildren(); };
  const go = sxBtn(_("Add"), async () => {
    const text = field.value.trim();
    if (!text) return;
    go.textContent = _("understanding…");
    const r = await call("parse", { text });
    go.textContent = target ? _("Update") : _("Add");
    out.replaceChildren();
    if (!r || !r.ok) { toast((r && r.error) || _("not understood")); return; }
    const isTask = r.kind === "task", isWake = r.kind === "wake";
    const v = r.view || {};
    const lines = isWake ? [[_("When"), v.when], [_("Only if"), v.only_if], [_("ALICE"), v.then], [v.notify ? _("Message") : _("What to do"), v.task],
      [_("How often"), v.every ? _("every time") : _("once")], [_("Waits until"), v.until]] : isTask
      ? [[_("When"), v.when], [_("First run"), v.next], [_("What to do"), v.prompt], [_("If missed"), v.catch_up ? _("made up for on start") : _("skipped")]]
      : [[_("Condition"), v.condition], [_("Message"), v.message], [_("Severity"), v.severity], [_("Modes"), (v.modes || []).join(", ")],
        [_("Asks first"), v.confirm], [_("What ALICE does"), v.agent]];
    const card = el("div", "sx-understood");
    card.appendChild(sxText("h3", "sx-sub-t", isWake ? _("What I understood: when this happens, do that") : isTask ? _("What I understood: a scheduled task") : _("What I understood: a rule")));
    if (target && target.kind !== r.kind) card.appendChild(sxNote(isWake ? _("This now reads as a job for when something happens, so it moves there.") : isTask ? _("This now reads as a task, so it moves from the rules to the tasks.") : _("This now reads as a rule, so it moves from the tasks to the rules.")));
    const dl = el("dl", "sx-dl");
    for (const [k, val] of lines) if (val) dl.append(sxText("dt", "", k), sxText("dd", "", val));
    const needs = isTask || isWake ? "" : sxRuleNeeds(v.condition);  // understood, but nothing here could ever tell it
    if (needs) card.appendChild(needsPc(needs));
    card.append(dl, sxActions(
      !needs && sxBtn(_("Save"), async () => {
        const body = isWake ? { wake: r.wake } : isTask ? { task: r.task } : { rule: r.rule };
        if (target) body.replace = target;
        const x = await call(isWake ? "wake_add" : isTask ? "task_add" : "rule_add", body);
        if (x && x.ok) { field.value = ""; out.replaceChildren(); stopEditing(); toast(_("saved")); sxRedraw(); }
        else toast((x && x.error) || _("didn't work"));
      }, "p"),
      sxBtn(_("Cancel"), () => out.replaceChildren(), "q")));
    out.appendChild(card);
  }, "p");
  box.append(editing, sxEntry(field, go), sxText("p", "sx-hint", _("Example: ") + (ALICE_WEB ? _("\"summarize the Discord messages every morning at 9\"")
    : _("\"tell me if the GPU stays over 85 degrees for 2 minutes\", \"summarize the Discord messages every morning at 9\""))), out);
  // Edit on a row: its sentence goes back in the box, and Save replaces it
  box.edit = (kind, item) => {
    target = { kind, id: item.id };
    field.value = item.text;
    out.replaceChildren();
    go.textContent = _("Update");
    editing.replaceChildren(sxText("span", "sx-item-m", kind === "task" ? _("Editing the task: {text}", { text: item.text }) : _("Editing the rule: {text}", { text: item.text })),
      sxBtn(_("Cancel"), () => { stopEditing(); field.value = ""; out.replaceChildren(); go.textContent = _("Add"); }, "q"));
    editing.hidden = false;
    field.focus();
    if (box.scrollIntoView) box.scrollIntoView({ block: "nearest" });
  };
  return box;
}
// The morning summary and the weekly report are scheduled tasks with these ids (alice/app/journal.py): they get a line of
// their own with their time and Show now, so the plain list leaves them out (#1154, they used to be on Notes).
const SX_REPORT_IDS = new Set(["brief", "weekly-report"]);
SX_DRAW.auto = async () => {
  const [d, n0, v] = await Promise.all([api("/api/automations"), api("/api/notes"), sxValues()]);
  const reportInfo = n0 || {};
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
    page.appendChild(sxLine(_("The core isn't running"), ALICE_WEB ? _("Notifications and scheduled tasks aren't running right now. It starts by itself.") : _("Rules, tasks and feeds run while the core is running."),
      ALICE_WEB ? null : sxBtn(_("Go to the core"), () => showSettings("system")), { state: "warn" }));
  }

  const one = sxUnderstood(call);
  sxSection(page, _("Add")).appendChild(one);
  const rules = sxSection(page, _("Rules ({n})", { n: d.rules.length }));
  for (const text of d.file_problems || []) rules.appendChild(sxNote(text, "warn"));
  // on the web the rules about the computer's own figures, or the watch's, stay in the list, off
  const pcRules = {};
  for (const r of d.rules) {
    const why = sxRuleNeeds(r.condition);
    if (why && !pcRules[why]) pcRules[why] = el("div");
    (why ? pcRules[why] : rules).appendChild(sxItem(r.text, r.condition + " · " + r.message + (r.agent ? _(" · ALICE looks into it") : "") + (r.enabled ? "" : _(" · off")), [
      sxBtn(_("Edit"), () => one.edit("rule", r), "q"),
      sxSwitch(r.enabled, (on) => call("rule_enable", { id: r.id, on }).then(after()), r.enabled ? _("Turn the rule off") : _("Turn the rule on")),
      sxBtn(_("Delete"), () => call("rule_rm", { id: r.id }).then((x) => { if (after()(x)) sxGone(_("rule deleted"), "/api/automations/action", x.undo); }), "d"),
    ], { off: !r.enabled }));
  }
  for (const [why, box] of Object.entries(pcRules)) rules.appendChild(pcOnly(box, why));

  const tasks = sxSection(page, _("Scheduled tasks ({n})", { n: d.tasks.length }));
  const out = el("div", "sx-report");
  const show = (label, action) => {
    const b = sxBtn(label, async () => {
      b.textContent = _("preparing…");
      const r = await api("/api/notes/action", { action });
      b.textContent = label;
      if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return; }
      out.replaceChildren(sxCode(r.text));
      if (r.path) out.appendChild(sxActions(sxBtn(_("Open the page"), () => {
        const ask = () => api("/api/notes/action", { action: "report_show", open: true });
        return ALICE_WEB ? ownPage(ask) : ask();
      })));
    }, "q");
    return b;
  };
  tasks.append(
    sxSchedule(_("Morning summary"), _("Every morning: the weather, your schedule and Google Calendar (when connected), what happened overnight and notes left from yesterday."), reportInfo.brief, "08:00", true, "brief", show(_("Show now"), "brief_show")),
    sxLine(_("Weather for"), _("The city for the weather; empty: the morning summary leaves the weather out"), sxWords(v, "brief", "city", _("Weather for"), _("City"))),
    pcLine(sxSchedule(_("Weekly report"), _("Sunday evening: temperatures, disk, the biggest memory users, warnings."), reportInfo.report, "20:00", false, "report", show(_("Show now"), "report_show")), "metrics"),
    out);
  for (const t of d.tasks.filter((x) => !SX_REPORT_IDS.has(x.id))) {
    const meta = el("div", "sx-item-m");
    meta.textContent = t.when + (t.enabled ? _(" · next: {when}", { when: t.next }) : _(" · off"))
      + _(" · last: {when}", { when: t.last || _("never") }) + (t.pending ? _(" · runs on the next tick") : "");
    const w = el("div");
    w.appendChild(meta);
    if (t.result) w.appendChild(sxDisclose(_("last result"), (b) => b.appendChild(sxText("p", "sx-result", t.result))));
    tasks.appendChild(sxItem(t.text, w, [
      sxBtn(_("Edit"), () => one.edit("task", t), "q"),
      sxBtn(_("Run now"), () => call("task_run", { id: t.id }).then(after(d.core_running ? _("runs on the next core tick") : _("runs when the core starts"))), "q"),
      sxSwitch(t.enabled, (on) => call("task_enable", { id: t.id, on }).then(after()), t.enabled ? _("Turn the task off") : _("Turn the task on")),
      sxBtn(_("Delete"), () => call("task_rm", { id: t.id }).then((x) => { if (after()(x)) sxGone(_("task deleted"), "/api/automations/action", x.undo); }), "d"),
    ], { off: !t.enabled }));
  }

  sxWakes(page, d.wakes || [], call, after);

  // config.toml [night] (#1158)
  sxSection(page, _("At night")).appendChild(sxLine(_("Night review"), _("Between 03:00 and 07:00 ALICE reads its own records (repeated errors, false wakes, broken tools) and in the morning asks once whether to fix what it found. It changes nothing by itself."),
    sxOnOff(v, "night", "enabled", _("Night review"))));

  const feeds = sxSection(page, _("Feeds ({n})", { n: d.feeds.length }));
  feeds.appendChild(sxLine(_("Watch connected services"), _("Like telling you when your name comes up on Discord or a friend starts a game. ")
    + _("The definitions are in {path}.", { path: d.feeds_path }),
    sxBtn(d.feeds_file ? _("Open the file") : _("Create a sample file"), () => call("feed_open").then((r) => {
      if (!r || !r.ok) { toast((r && r.error) || _("could not open")); return; }
      if (ownOpened(r)) return sxRedraw();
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
    // on or off here, not only in the file (#1158)
    const sw = sxSwitch(!!f.enabled, async (on) => {
      const r = await call("feed_enable", { name: f.name, on });
      if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return false; }
      toast(on ? _("{name} turned on", { name: f.name }) : _("{name} turned off", { name: f.name }));
      sxRedraw();
    }, _("{name} on or off", { name: f.name }));
    feeds.appendChild(sxItem(f.name, meta, [test, sw], { off: !f.enabled }));
  }
  return page;
};

/* ================================================================== when this happens, do that (#1970) */
const SX_WAKE_ENDED = { done: _("did its work"), over: _("its time is over, it did not happen"), circle: _("paused: it woke ALICE too often"), lost: _("could not be done") };
function sxWakeState(w) {  // the phone's page says it in the same words (dm-more.js)
  const now = w.enabled ? (w.next ? _("next: {when}", { when: w.next }) : _("waits until {when}", { when: w.until })) : SX_WAKE_ENDED[w.status] || _("off");
  return [now, _("last run: {when}", { when: w.last || _("never") }), w.event && _("last event: {when}", { when: w.event }) + (w.why ? " (" + w.why + ")" : ""),
    w.waiting ? _("{n} waiting", { n: w.waiting }) : ""].filter(Boolean).join(" · ");
}
function sxWakes(page, rows, call, after) {
  const box = sxSection(page, _("When this happens, do that ({n})", { n: rows.length }), _("ALICE waits without using a model. Tell her in a chat, or write it above: \"when a zip arrives in Downloads, unpack it\"."));
  for (const w of rows) {
    const meta = el("div"), out = el("div", "sx-report");
    meta.append(sxText("div", "sx-item-m", [w.when, w.only_if && _("only if: {checks}", { checks: w.only_if }), w.then, w.every ? _("every time") : _("once")].filter(Boolean).join(" · ")),
      sxText("div", "sx-item-m", sxWakeState(w)));
    if (w.command) meta.appendChild(sxCode(w.task));  // the title is only what it was called: this is what runs
    meta.appendChild(out);
    box.appendChild(sxItem(w.text, meta, [
      sxBtn(_("Try"), () => (out.childElementCount ? out.replaceChildren() : sxWakeTry(out, w, call)), "q"),
      sxSwitch(w.enabled, (on) => call("wake_enable", { id: w.id, on }).then(after()), _("{name} on or off", { name: w.text })),
      sxBtn(_("Delete"), () => call("wake_rm", { id: w.id }).then((x) => { if (after()(x)) sxGone(_("deleted"), "/api/automations/action", x.undo); }), "d"),
    ], { off: !w.enabled, dot: w.status === "circle" || w.status === "lost" ? "warn" : "" }));
  }
}
// A sample event: what came, and how it ended where that can be said.
function sxWakeTry(out, w, call) {
  const ends = ["command", "task", "watch", "pr", "hook"].includes(w.on), says = el("div");
  const bare = ["time", "program_starts", "program_ends", "measure"].includes(w.on);  // nothing about it can be written
  const what = sxField(w.on === "file" ? _("Name of a file that arrives") : w.on === "message" ? _("What the message says") : _("What the result says"), "");
  const run = (fine) => async () => {
    const r = await call("wake_test", w.on === "file" ? { id: w.id, name: what.value, fine } : { id: w.id, sample: what.value, fine });
    says.replaceChildren();
    if (!r || !r.ok) { says.appendChild(sxNote((r && r.error) || _("didn't work"), "bad")); return; }
    says.appendChild(sxText("p", "", r.says));
    if (r.reads) says.appendChild(sxDisclose(w.notify ? _("What you would be told") : _("What ALICE would read"), (b) => b.appendChild(sxCode(r.reads))));
  };
  const acts = ends ? sxActions(sxBtn(_("It ended well"), run(true)), sxBtn(_("It failed"), run(false))) : sxActions(sxBtn(_("Play it"), run(true)));
  const box = el("div", "sx-try");
  box.append(sxText("p", "sx-hint", _("Plays a made-up event. Nothing is done and no model is asked.")), ...(bare ? [] : [what]), acts, says);
  out.appendChild(box);
  if (!bare) what.focus();
}

/* ================================================================== the reports */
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
  // Undo sets it up again at the same time (#1151)
  if (info) ctl.appendChild(sxBtn(_("Remove"), () => api("/api/notes/action", { action: prefix + "_remove" }).then((r) => {
    if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return; }
    sxGone(_("{name} removed", { name: title }), "/api/notes/action", { action: prefix + "_install", at: info.at || def, weekdays: !!info.weekdays });
    sxRedraw();
  }), "q"));
  ctl.appendChild(show);
  return sxLine(title, info ? _("installed: {when}", { when: info.when }) + (info.enabled ? "" : _(" (off)")) : sub, ctl, { stack: true });
}
/* ================================================================== Notifications */
/* What ALICE tells you about on its own and where. Email notifications were on Assistant (#1154). */
SX_DRAW.notify = async () => {
  const v = await sxValues();
  const page = sxPage(_("Notifications"), _("What ALICE tells you about on its own. Rules and KAIROS decide what is worth telling; this is where it reaches you."));
  const mail = sxSection(page, _("Email"));
  mail.appendChild(sxLine(_("Email notifications"), _("Tell me when an important new email arrives"), sxOnOff(v, "gmail", "notify", _("Email notifications"))));
  // On the web these two stay where they are, off, with the reason (place.js).
  const onPc = (reason, line) => { if (!ALICE_WEB) return line; const box = el("div"); box.appendChild(line); return pcOnly(box, reason); };
  // config.toml [notify] and [core] (#1158)
  const work = sxSection(page, _("Replies and tasks"), _("When ALICE finishes something while you are not looking."));
  work.append(
    sxLine(_("A reply is ready"), _("A chat answer that took a while"), sxOnOff(v, "notify", "replies", _("A reply is ready"))),
    sxLine(_("A task is done"), _("A background task finished or needs you"), sxOnOff(v, "notify", "tasks", _("A task is done"))),
    sxLine(_("Only after"), _("Seconds; a quicker reply notifies nothing, you were most likely still there"),
      sxOwn(v, "notify", "reply_min_seconds", _("Only after"), [["0", _("Always")], ["10", "10"], ["30", "30"], ["60", "60"]], 10, 1, 600), { stack: true }),
    onPc("setting", sxLine(_("To the phone"), _("Minutes without keyboard or mouse on the computer before it goes to the phone instead; it also goes there when you last used ALICE on the phone"),
      sxOwn(v, "notify", "phone_away_minutes", _("To the phone"), [["0", _("Never")], ["5", "5"], ["15", "15"], ["30", "30"]], 5, 1, 240), { stack: true })));
  if (ALICE_WEB) await webPushSection(page);
  const pc = sxSection(page, _("On this computer"));
  pc.append(onPc("desktop", sxLine(_("Desktop notifications"), _("The system's own notification; a game or a flight mutes it"), sxOnOff(v, "core", "desktop_notifications", _("Desktop notifications")))));
  (ALICE_WEB ? work : pc).append(
    sxLine(_("Quiet hours"), _("Only warnings and above, and nothing spoken, like 00:30-08:00; empty for none"), sxHours(v, "core", "quiet_hours", _("Quiet hours"))));
  return page;
};
