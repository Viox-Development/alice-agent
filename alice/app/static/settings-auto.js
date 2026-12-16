/* Settings, the Automations pages: Rules and tasks, and Notifications. Built with the kit in settings.js. Notes are on the
   Memory page (kasa.js) and the logs on System > Activity since #1154. */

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
  const out = el("div", "sx-report");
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
  tasks.append(
    sxSchedule(_("Morning summary"), _("Every morning: calendar, weather, what happened overnight and notes left from yesterday."), reportInfo.brief, "08:00", true, "brief", show(_("Show now"), "brief_show")),
    sxLine(_("Weather for"), _("The city for the weather; empty: the morning summary leaves the weather out"), sxWords(v, "brief", "city", _("Weather for"), _("City"))),
    sxSchedule(_("Weekly report"), _("Sunday evening: temperatures, disk, the biggest memory users, warnings."), reportInfo.report, "20:00", false, "report", show(_("Show now"), "report_show")),
    out);
  for (const t of d.tasks.filter((x) => !SX_REPORT_IDS.has(x.id))) {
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

  // config.toml [night] (#1158)
  sxSection(page, _("At night")).appendChild(sxLine(_("Night review"), _("Between 03:00 and 07:00 ALICE reads its own records (repeated errors, false wakes, broken tools) and in the morning asks once whether to fix what it found. It changes nothing by itself."),
    sxOnOff(v, "night", "enabled", _("Night review"))));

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
  if (info) ctl.appendChild(sxBtn(_("Remove"), () => api("/api/notes/action", { action: prefix + "_remove" }).then(() => { toast(_("{name} removed", { name: title })); sxRedraw(); }), "q"));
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
  // config.toml [notify] and [core] (#1158)
  const work = sxSection(page, _("Replies and tasks"), _("When ALICE finishes something while you are not looking."));
  work.append(
    sxLine(_("A reply is ready"), _("A chat answer that took a while"), sxOnOff(v, "notify", "replies", _("A reply is ready"))),
    sxLine(_("A task is done"), _("A background task finished or needs you"), sxOnOff(v, "notify", "tasks", _("A task is done"))),
    sxLine(_("Only after"), _("Seconds; a quicker reply notifies nothing, you were most likely still there"),
      sxOwn(v, "notify", "reply_min_seconds", _("Only after"), [["0", _("Always")], ["10", "10"], ["30", "30"], ["60", "60"]], 10, 1, 600), { stack: true }),
    sxLine(_("To the phone"), _("Minutes without keyboard or mouse on the computer before it goes to the phone instead; it also goes there when you last used ALICE on the phone"),
      sxOwn(v, "notify", "phone_away_minutes", _("To the phone"), [["0", _("Never")], ["5", "5"], ["15", "15"], ["30", "30"]], 5, 1, 240), { stack: true }));
  const pc = sxSection(page, _("On this computer"));
  pc.append(
    sxLine(_("Desktop notifications"), _("The system's own notification; a game or a flight mutes it"), sxOnOff(v, "core", "desktop_notifications", _("Desktop notifications"))),
    sxLine(_("Quiet hours"), _("Only warnings and above, and nothing spoken, like 00:30-08:00; empty for none"), sxHours(v, "core", "quiet_hours", _("Quiet hours"))));
  return page;
};
