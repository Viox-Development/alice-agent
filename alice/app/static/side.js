"use strict";
/* The desktop side pane's two pages, drawn in ALICE Atelier's design language (atelier.css, docs/DESIGN.md), #1094.

   "This chat" is the open chat as one page: a tinted hero with what kind of chat it is, its real title, a short
   summary of where it stands and its state, then the steps of its plan on a timeline (the finished ones before the
   last fold away), then the chat's parts as a group of rows (changed files, context, browser, pull requests,
   subagents), each opening its own view under the pane's back row.

   A task in the Tasks list opens the same way: "3 of 18" with arrows to walk through the list, a hero with the
   task's title, its request in a sentence or two and its state, the timeline of what it did, its answer and files,
   and the actions it allows. The reply box under the page keeps talking to the task's chat (duet.js).

   The rules (titles, summaries, states, folding, order) live in workview.js, shared with the phone. Loaded after
   duet.js, whose task page and pane wrappers this builds on. */

const SV = { chatOpen: false, taskOpen: {}, hist: {} };
const SV_TINT = { run: "blue", needs: "yellow", review: "green", stopped: "red", wait: "orange", done: "green",
  idle: "gray", paused: "orange", suggested: "violet", scheduled: "aqua", off: "gray" };

function svIcon(paths) { return svg(paths, "at-i"); }
// A part that rises in after the one before it.
function svIn(node, i) { node.classList.add("at-in"); node.style.setProperty("--i", String(i)); return node; }
function svBtn(label, cls, icon, fn) {
  const b = el("button", "at-btn " + (cls || ""));
  b.type = "button";
  if (icon) b.appendChild(svIcon(icon));
  b.appendChild(document.createTextNode(label));
  b.addEventListener("click", fn);
  return b;
}
// a scheduled task's states are not a chat's: it runs on its schedule, or it is paused
function svLabel(state) { return state === "scheduled" ? _("Scheduled") : state === "off" ? _("Not running") : wvStateLabel(state); }
function svChip(state, text) {
  const c = el("span", "at-chip sd-chip");
  c.dataset.tint = SV_TINT[state] || "gray";
  c.dataset.state = state;
  c.appendChild(el("span", "sd-dot"));
  c.appendChild(document.createTextNode(text || svLabel(state)));
  return c;
}
// The hero card: kind, title, summary, then a line of chips and facts, then optional buttons.
function svHero(state, kicker, title, summary, facts, acts) {
  const h = el("section", "at-hero sd-hero");
  h.dataset.tint = SV_TINT[state] || "gray";
  h.appendChild(el("p", "sd-kicker", kicker));
  h.appendChild(el("h2", "at-display sd-title", title));
  if (summary) h.appendChild(el("p", "at-hero-p sd-sum", summary));
  const line = el("div", "sd-facts");
  line.appendChild(svChip(state));
  for (const f of facts || []) if (f) line.appendChild(el("span", "sd-fact", f));
  h.appendChild(line);
  if (acts && acts.length) {
    const row = el("div", "sd-acts");
    row.append(...acts);
    h.appendChild(row);
  }
  return h;
}
// A small grey heading for a part, with an optional action at its end.
function svSec(title, act) {
  const s = el("div", "at-sec");
  s.appendChild(el("h3", "", title));
  if (act) s.appendChild(act);
  return s;
}
// The timeline: a rail with a mark per step (done, working, failed, to do), the earlier finished ones folded.
function svTimeline(steps, open, onToggle) {
  const v = wvSteps(steps, open);
  const closed = open ? wvSteps(steps, false).folded : v.folded;
  const box = el("div", "sd-tl");
  if (closed > 0 && onToggle) {
    const fold = el("button", "sd-fold");
    fold.type = "button";
    fold.setAttribute("aria-expanded", String(!!open));
    fold.appendChild(svIcon(IC.chev));
    fold.appendChild(el("span", "", open ? _("Hide earlier steps") : _("{n} earlier steps", { n: closed })));
    fold.addEventListener("click", onToggle);
    box.appendChild(fold);
  }
  const ul = el("ol", "sd-steps");
  for (const s of v.shown) {
    const li = el("li", "sd-step");
    li.dataset.state = s.state || "todo";
    if (s.current) li.setAttribute("aria-current", "step");
    const mark = el("span", "sd-mark");
    if (s.state === "done") mark.appendChild(svIcon(IC.check));
    else if (s.state === "error") mark.appendChild(svIcon(IC.x));
    li.appendChild(mark);
    li.appendChild(el("span", "sd-step-t", s.text));
    const said = s.state === "done" ? _("Done") : s.state === "error" ? _("Failed") : s.state === "doing" ? _("Working") : _("To do");
    li.setAttribute("aria-label", said + ": " + s.text);
    ul.appendChild(li);
  }
  box.appendChild(ul);
  return box;
}
// A row in a group: an icon tile, a title with a grey line, a value, a chevron; the whole row is a button.
function svRow(tint, icon, title, sub, value, fn) {
  const b = el("button", "at-row sd-row");
  b.type = "button";
  b.dataset.tint = tint;
  const ic = el("span", "at-ic");
  ic.appendChild(svIcon(icon));
  const t = el("span", "at-row-t");
  t.append(el("b", "", title));
  if (sub) t.append(el("small", "", sub));
  b.append(ic, t);
  if (value) { const v = typeof value === "string" ? el("span", "at-row-v", value) : value; b.appendChild(v); }
  b.appendChild(svg(IC.fwd, "at-i at-chev"));
  b.addEventListener("click", fn);
  return b;
}

/* ================================================================== This chat */
// The open chat's row: the session list leaves the main chat out (it is Everything), so it is made up here.
function svChatRow() {
  const id = S.status.session;
  if (!id) return null;
  if (id === DUET.main || id === S.status.main) return { id, main: true };
  const row = (S.sessions || []).find((x) => x.id === id);
  if (row) return row;
  return { id, title: S.status.title || "" };
}
function svLastReply() {
  const turns = $$("#messages .turn-ai");
  for (let i = turns.length - 1; i >= 0; i--) {
    const body = turns[i].querySelector(".md, .msg-body") || turns[i];
    const t = body.innerText || body.textContent || "";
    if (t.trim()) return t;
  }
  return "";
}
function dChatPage() {
  const body = $("#panelBody");
  if (!body) return;
  const row = svChatRow();
  const name = wvChatTitle(row, DUET.main);
  const items = parseTodo(S.todo);
  const state = wvChatState({ busy: S.busy, needs: S.perms ? S.perms.size : 0, items });
  const summary = wvSummary(svLastReply(), 240) || (state === "idle" ? _("Nothing has happened in this chat yet. Its plan, its changes and its tools show here as it works.") : "");
  const facts = [];
  const done = items.filter((i) => i.state === "done").length;
  if (items.length) facts.push(_("{done} of {n} steps", { done, n: items.length }));
  if (row && row.updated) facts.push(_("updated {ago}", { ago: dAgo(row.updated) }));
  const page = el("div", "sd-page sd-chat");
  page.appendChild(svIn(svHero(state, name.kicker, name.title, summary, facts), 0));
  if (items.length) {
    const sec = el("section", "sd-part");
    sec.append(svSec(_("Plan")), svTimeline(items, SV.chatOpen, () => { SV.chatOpen = !SV.chatOpen; dChatPage(); }));
    page.appendChild(svIn(sec, 1));
  }
  const g = el("div", "at-group sd-parts");
  const { a, d, n } = changeTotals();
  let nums = null;
  if (n) { nums = el("span", "at-row-v sd-nums"); nums.append(el("span", "sd-add", `+${a}`), el("span", "sd-del", `−${d}`)); }
  g.appendChild(svRow("green", IC.diff, n ? _("{n} files changed", { n }) : _("Changes"),
    n ? _("Undo them file by file") : _("No file changed in this chat yet"), nums, () => openPanel("changes")));
  const st = S.status;
  const win = st.ctx_window || st.ctx_limit || 0;
  const pct = win ? Math.min(100, Math.round((100 * (st.ctx_tokens || 0)) / win)) : 0;
  g.appendChild(svRow("violet", IC.gauge, _("Context"), win ? _("{used} of {all} tokens", { used: fmtTok(st.ctx_tokens || 0), all: fmtTok(win) })
    : _("How much of the model's memory this chat uses"), win ? pct + "%" : "", () => openPanel("context")));
  g.appendChild(svRow("blue", IC.globe, _("Browser"), _("What ALICE's browser shows, live"), "", () => openPanel("browser")));
  g.appendChild(svRow("orange", IC.branch, _("Pull requests"), _("The working folder's open pull requests"), "", () => openPanel("prs")));
  g.appendChild(svRow("pink", IC.spark, _("Subagents"), _("The agents this chat started, and your custom agents"), "", () => openPanel("agents")));
  const parts = el("section", "sd-part");
  parts.append(svSec(_("In this chat")), g);
  page.appendChild(svIn(parts, 2));
  body.replaceChildren(page);
  // it is drawn again for every new message and every step: it rises in once, when the pane opens on this chat
  atParts(body, "chat:" + (row ? row.id : ""));
}
// opened with the pane already on (ui.js drew its old tab before this file ran): start on the chat's page
if (PREFS.panel) { PREFS.tab = "plan"; renderPanel(); }

/* ================================================================== a task's page */
// The rows in the order the list shows them, for "3 of 18" and the arrows.
function svListKeys() {
  let rows = paneRows();
  if (PANE.tab === "needs") rows = rows.filter((r) => r.suggestion);
  else if (PANE.tab === "scheduled") {
    rows = rows.filter((r) => r.task);
    rows = rows.filter((r) => r.task.enabled).concat(rows.filter((r) => !r.task.enabled));
  } else {
    rows = rows.filter((r) => !r.task && !r.suggestion);
    rows = rows.filter((r) => r.group === "now").concat(rows.filter((r) => r.group !== "now"));
  }
  return rows.map((r) => r.key);
}
function svNav(r) {
  const nav = wvNav(svListKeys(), r.key);
  const bar = el("div", "sd-nav");
  const go = (key) => { const x = key && paneRows().find((y) => y.key === key); if (x) taskPage(x); };
  const prev = el("button", "at-ib sd-prev");
  prev.type = "button";
  prev.setAttribute("aria-label", _("Previous task"));
  prev.title = _("Previous task");
  prev.appendChild(svIcon(IC.back));
  prev.disabled = !nav.prev;
  prev.addEventListener("click", () => go(nav.prev));
  const next = el("button", "at-ib sd-next");
  next.type = "button";
  next.setAttribute("aria-label", _("Next task"));
  next.title = _("Next task");
  next.appendChild(svIcon(IC.fwd));
  next.disabled = !nav.next;
  next.addEventListener("click", () => go(nav.next));
  bar.append(prev, el("span", "sd-pos", nav.total ? _("{i} of {n}", { i: nav.index, n: nav.total }) : ""), next);
  return bar;
}
function svTaskHost() {
  let host = $("#svTask");
  if (!host) {
    host = el("div", "sd-page sd-task");
    host.id = "svTask";
    const old = $('#taskPage [data-part="task-overview"]');
    old.parentElement.prepend(host);
  }
  // the page's old overview is drawn by duet.js underneath; this page takes its place
  $('#taskPage [data-part="task-overview"]').hidden = true;
  $("#tpExtra").hidden = true;
  return host;
}
function svAnswer(md) {
  const card = el("div", "sd-answer");
  card.appendChild(renderMd(String(md)));
  return card;
}
function svWorkPage(r, host) {
  const w = r.work;
  const state = r.done ? "done" : wvTaskState(w);
  const h = SV.hist[w.id];
  const items = h && h.updated === w.updated ? h.items : null;
  if (!items) {
    api("/api/history?sid=" + encodeURIComponent(w.id)).then((x) => {
      SV.hist[w.id] = { updated: w.updated, items: Array.isArray(x) ? x : (x && x.messages) || [] };
      if (DUET.pageTask === r.key) svTaskPage(r);
    });
  }
  const said = wvFromHistory(items || []);
  const summary = wvSummary(said.ask || w.summary || "", 220);
  const facts = [w.updated ? _("updated {ago}", { ago: dAgo(w.updated) }) : ""];
  const acts = [svBtn(_("Open the chat"), "is-sm", IC.chat, () => { closeTaskPage(); resume(w.id); })];
  if (w.state === "running") acts.push(svBtn(_("Stop"), "is-sm", IC.x, () => api("/api/stop", { sid: w.id }).then(dWorkSoon)));
  host.appendChild(svIn(svHero(state, _("Task"), r.title, summary, facts, acts), 1));
  if (!items) { host.appendChild(svIn(el("span", "at-skel"), 2)); return; }
  const steps = wvTaskSteps(items, w.state === "running", (it) => verbFor(it.name)[0]);
  if (steps.length) {
    const sec = el("section", "sd-part");
    const open = !!SV.taskOpen[w.id];
    sec.append(svSec(_("What ALICE did")), svTimeline(steps, open, () => { SV.taskOpen[w.id] = !open; svTaskPage(r); }));
    host.appendChild(svIn(sec, 2));
  }
  if (said.answer) {
    const sec = el("section", "sd-part");
    sec.append(svSec(_("The answer")), svAnswer(said.answer));
    host.appendChild(svIn(sec, 3));
  }
  const files = items.filter((it) => it.type === "tool").flatMap((it) => it.files || []);
  if (files.length) {
    const sec = el("section", "sd-part");
    sec.append(svSec(_("Files")), fileCards(files));
    host.appendChild(svIn(sec, 4));
  }
  if (w.state !== "running") {
    const row = el("div", "sd-foot");
    if (r.done) row.appendChild(svBtn(_("Mark as not done"), "", IC.reload, () => dWorkReopen(w)));
    else row.appendChild(svBtn(_("Mark as done"), "is-p", IC.check, () => dWorkDone(w).then(() => closeTaskPage())));
    host.appendChild(svIn(row, 5));
  }
}
function svSuggestPage(r, host) {
  const g = r.suggestion;
  const acts = [svBtn(_("Start"), "is-p is-sm", IC.bolt, () => dSuggestion(g, "accept")),
    svBtn(_("Not now"), "is-sm", IC.x, () => dSuggestion(g, "dismiss").then(() => closeTaskPage()))];
  host.appendChild(svIn(svHero("suggested", _("Suggestion"), r.title, wvSummary(g.why || "", 220),
    [g.ts ? _("added {ago}", { ago: dAgo(g.ts) }) : ""], acts), 1));
  if (g.prompt) {
    const sec = el("section", "sd-part");
    sec.append(svSec(_("What ALICE would do")), svAnswer(g.prompt));
    host.appendChild(svIn(sec, 2));
  }
}
function svSchedulePage(r, host) {
  const x = r.task;
  const state = x.enabled ? "scheduled" : "off";
  const facts = [x.when || "", x.next_run ? _("Next run: {when}", { when: dWhen(x.next_run) }) : ""];
  const acts = [svBtn(_("Run now"), "is-p is-sm", IC.reload, () => taskCall("run", { id: x.id }).then(taskAfter(_("started")))),
    svBtn(x.enabled ? _("Pause") : _("Resume"), "is-sm", x.enabled ? IC.clock : IC.bolt,
      () => taskCall("enable", { id: x.id, enabled: !x.enabled }).then(taskAfter(x.enabled ? _("paused") : _("running again")))),
    svBtn(_("View history"), "is-sm", IC.list, () => taskLog(x.id))];
  host.appendChild(svIn(svHero(state, _("Scheduled task"), x.name || r.title, wvSummary(x.responsibility || x.description || "", 220), facts, acts), 1));
  if (x.last_result) {
    const sec = el("section", "sd-part");
    sec.append(svSec(x.last_run ? _("Last run: {when}", { when: dWhen(x.last_run) }) : _("Last run")), svAnswer(x.last_result));
    host.appendChild(svIn(sec, 2));
  }
}
function svProjectPage(r, host) {
  const p = r.project;
  const state = { needs: "needs", err: "stopped", ready: "review", off: "paused", run: "run" }[r.kind] || "idle";
  const n = (p.members || []).length;
  const acts = [svBtn(_("Open the team"), "is-sm", IC.chat, () => { closeTaskPage(); openProject(p.id); })];
  host.appendChild(svIn(svHero(state, _("Team"), r.title, wvSummary(p.goal || "", 220),
    [n ? _("{n} agents", { n }) : "", p.updated ? _("updated {ago}", { ago: dAgo(p.updated) }) : ""], acts), 1));
  if (n) {
    const st = (s) => ({ done: "done", stopped: "error", failed: "error", running: "doing", review: "done" }[s] || "");
    const steps = p.members.map((m) => ({ text: [m.name || m.role || _("Agent"), m.task || ""].filter(Boolean).join(" · "), state: st(m.status) }));
    const sec = el("section", "sd-part");
    sec.append(svSec(_("The team")), svTimeline(steps, true, null));
    host.appendChild(svIn(sec, 2));
  }
  if (p.summary || p.result) {
    const sec = el("section", "sd-part");
    sec.append(svSec(_("The answer")), svAnswer(p.summary || p.result));
    host.appendChild(svIn(sec, 3));
  }
}
function svApprovalPage(r, host) {
  const a = r.approval;
  host.appendChild(svIn(svHero("needs", _("Waiting for you"), r.title, wvSummary(a.body || "", 220),
    [r.ago ? _("updated {ago}", { ago: dAgo(r.ago) }) : ""]), 1));
  const sec = el("section", "sd-part");
  sec.append(svSec(_("Your answer")), decisionCard(a));
  host.appendChild(svIn(sec, 2));
}
function svTaskPage(r) {
  const host = svTaskHost();
  // a redraw keeps the reader where they were
  const scroller = host.closest('[data-part="thread-scroller"]');
  const top = scroller && host.dataset.key === r.key ? scroller.scrollTop : 0;
  host.dataset.key = r.key;
  host.replaceChildren(svIn(svNav(r), 0));
  if (r.work) svWorkPage(r, host);
  else if (r.suggestion) svSuggestPage(r, host);
  else if (r.task) svSchedulePage(r, host);
  else if (r.project) svProjectPage(r, host);
  else if (r.approval) svApprovalPage(r, host);
  else host.appendChild(svIn(svHero("idle", _("Task"), r.title, "", []), 1));
  // nothing rises in again on a redraw of the same task (atelier.js)
  atParts(host, r.key);
  if (scroller && top) scroller.scrollTop = top;
}
{
  // a page that closes rises in again when it opens next, the same task or chat included
  const svCloseTaskBase = closeTaskPage;
  // eslint-disable-next-line no-func-assign
  closeTaskPage = function (...a) { atPartsForget($("#svTask")); return svCloseTaskBase.apply(this, a); };
  const svClosePanelBase = closePanel;
  // eslint-disable-next-line no-func-assign
  closePanel = function (...a) { atPartsForget($("#panelBody")); return svClosePanelBase.apply(this, a); };
}
{
  const svTaskPageBase = taskPage;
  // eslint-disable-next-line no-func-assign
  taskPage = function (r) {
    const out = svTaskPageBase(r);
    if (r) svTaskPage(r);
    return out;
  };
}
