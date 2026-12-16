"use strict";
/* The phone's task pages and its "This chat" page, in ALICE Atelier's design language (atelier.css, docs/DESIGN.md),
   the same pages the desktop side pane draws (side.js), #1094.

   A task opens as a tinted hero (what kind it is, its title, its request in a sentence or two, its state), then
   "3 of 18" to walk through the list, the timeline of what it did with the earlier steps folded, its answer and
   files, its actions and the reply box. "This chat" sits at the top of the disc's Sessions part: a card with the open
   chat's real title (the main chat is Everything, not its first request), its state and a short summary, which opens
   the chat's page with its plan.

   The rules live in workview.js, shared with the desktop. Loaded after dm.js, whose helpers (push, pop, dmWorkAct,
   dmFileCards, dmProse, dmResume) these pages use. */

const DMWORK = { open: {}, chatOpen: false };
const DMWORK_TINT = { run: "blue", needs: "yellow", review: "green", stopped: "red", wait: "orange", done: "green",
  idle: "gray", paused: "orange", suggested: "violet", scheduled: "aqua", off: "gray" };
const DMWORK_IC = {
  chat: "chat", check: "check", x: "x", bolt: "bolt", back: "back", chev: "chev",
  fwd: '<path d="M9 6l6 6-6 6"/>', reload: '<path d="M20 12a8 8 0 1 1-2.34-5.66M20 4v4h-4"/>',
  pause: '<path d="M8 5v14M16 5v14"/>', play: "play", team: '<circle cx="9" cy="8" r="3"/><path d="M3 20a6 6 0 0 1 12 0M16 4a3 3 0 0 1 0 6M21 20a6 6 0 0 0-4-5.6"/>',
};

function dmwLabel(state) { return state === "scheduled" ? _("Scheduled") : state === "off" ? _("Not running") : wvStateLabel(state); }
function dmwIn(node, i) { node.classList.add("at-in"); node.style.setProperty("--i", String(i)); return node; }
function dmwBtn(label, cls, icon, fn) {
  const b = btn("at-btn " + (cls || ""), label, fn, icon ? DMWORK_IC[icon] || icon : null);
  const ic = b.querySelector("svg");
  if (ic) ic.setAttribute("class", "at-i");
  return b;
}
function dmwChip(state) {
  const c = el("span", "at-chip dmw-chip");
  c.dataset.tint = DMWORK_TINT[state] || "gray";
  c.dataset.state = state;
  c.append(el("span", "dmw-dot"), document.createTextNode(dmwLabel(state)));
  return c;
}
function dmwHero(state, kicker, title, summary, facts, acts) {
  const h = el("section", "at-hero dmw-hero");
  h.dataset.tint = DMWORK_TINT[state] || "gray";
  h.append(el("p", "dmw-kicker", kicker), el("h2", "at-display dmw-title", title || _("(untitled)")));
  if (summary) h.appendChild(el("p", "at-hero-p dmw-sum", summary));
  const line = el("div", "dmw-facts");
  line.appendChild(dmwChip(state));
  for (const f of facts || []) if (f) line.appendChild(el("span", "dmw-fact", f));
  h.appendChild(line);
  if (acts && acts.length) { const row = el("div", "dmw-acts"); row.append(...acts); h.appendChild(row); }
  return h;
}
function dmwSec(title, node) {
  const s = el("section", "dmw-part");
  const h = el("div", "at-sec");
  h.appendChild(el("h3", "", title));
  s.append(h, node);
  return s;
}
// the timeline: one mark per step, the finished ones before the last folded behind "N earlier steps"
function dmwTimeline(steps, open, onToggle) {
  const v = wvSteps(steps, open);
  const closed = open ? wvSteps(steps, false).folded : v.folded;
  const box = el("div", "dmw-tl");
  if (closed > 0 && onToggle) {
    const fold = el("button", "dmw-fold");
    fold.setAttribute("aria-expanded", String(!!open));
    fold.append(svg(DMWORK_IC.chev, "at-i"), el("span", "", open ? _("Hide earlier steps") : _("{n} earlier steps", { n: closed })));
    fold.addEventListener("click", () => { haptic(); onToggle(); });
    box.appendChild(fold);
  }
  const ol = el("ol", "dmw-steps");
  for (const s of v.shown) {
    const li = el("li", "dmw-step");
    li.dataset.state = s.state || "todo";
    if (s.current) li.setAttribute("aria-current", "step");
    const mark = el("span", "dmw-mark");
    if (s.state === "done") mark.appendChild(svg("check", "at-i"));
    else if (s.state === "error") mark.appendChild(svg("x", "at-i"));
    li.append(mark, el("span", "dmw-step-t", s.text));
    ol.appendChild(li);
  }
  box.appendChild(ol);
  return box;
}
function dmwAnswer(text) {
  const a = dmProse("dmw-answer");
  a.innerHTML = md(text || "");
  return a;
}
// A pushed page with no big title row: the hero carries the title.
function dmwPage(build) {
  return push("bell", "", (body, entry) => {
    const t = entry.pg.querySelector(".hd + .hd");
    if (t) t.remove();
    body.classList.add("dmw-scroll");
    build(body, entry);
  }, _("Tasks"));
}

/* ================================================================== walking through the list */
// The order the All tab shows: what waits for you and what runs, then the rest, newest first in each.
function dmwKeys() {
  const now = [], later = [];
  for (const w of DM.work.tasks || []) (w.state === "running" ? now : later).push(w);
  return now.concat(later).map((w) => w.id);
}
function dmwNav(w) {
  const nav = wvNav(dmwKeys(), w.id);
  if (!nav.total || !nav.index) return null;
  const go = (id) => {
    const next = id && (DM.work.tasks || []).find((x) => x.id === id);
    if (!next) return;
    pop("bell");
    dmWorkPage(next);
  };
  const bar = el("div", "dmw-nav");
  const prev = iconBtn("back", _("Previous task"), () => go(nav.prev), "at-ib");
  const nx = iconBtn(DMWORK_IC.fwd, _("Next task"), () => go(nav.next), "at-ib");
  prev.disabled = !nav.prev;
  nx.disabled = !nav.next;
  bar.append(prev, el("span", "dmw-pos", _("{i} of {n}", { i: nav.index, n: nav.total })), nx);
  return bar;
}

/* ================================================================== a task chat */
function dmWorkPage(w) {
  dmwPage(async (body, entry) => {
    const draw = (items) => {
      body.replaceChildren();
      const state = wvTaskState(w);
      const said = wvFromHistory(items || []);
      const nav = dmwNav(w);
      if (nav) body.appendChild(dmwIn(nav, 0));
      const acts = [dmwBtn(_("Open the chat"), "is-sm", "chat", () => { pop("bell"); dmResume(w.id); })];
      if (w.state === "running") acts.push(dmwBtn(_("Stop"), "is-sm", "x", async () => { await api("/api/stop", { sid: w.id }); dmLoadTasks(); }));
      body.appendChild(dmwIn(dmwHero(state, _("Task"), w.title, wvSummary(said.ask || w.summary || "", 200),
        [w.updated ? _("updated {ago}", { ago: rel(w.updated) }) : ""], acts), 1));
      if (!items) { body.appendChild(el("span", "at-skel")); return; }
      const steps = wvTaskSteps(items, w.state === "running", (it) => verb(String(it.name || "")));
      if (steps.length) {
        body.appendChild(dmwIn(dmwSec(_("What ALICE did"), dmwTimeline(steps, !!DMWORK.open[w.id], () => { DMWORK.open[w.id] = !DMWORK.open[w.id]; draw(items); })), 2));
      }
      if (said.answer) body.appendChild(dmwIn(dmwSec(_("The answer"), dmwAnswer(said.answer)), 3));
      const files = items.filter((it) => it.type === "tool").flatMap((it) => it.files || []);
      if (files.length) body.appendChild(dmwIn(dmwSec(_("Files"), dmFileCards(files)), 4));
      const foot = el("div", "dmw-foot");
      if (w.state === "done") foot.appendChild(dmwBtn(_("Mark as not done"), "", "reload", async () => { if (await dmWorkAct("unarchive", { id: w.id }, _("Marked as not done"))) pop("bell"); }));
      else if (w.state !== "running") foot.appendChild(dmwBtn(_("Mark as done"), "is-p", "check", async () => { if (await dmWorkAct("archive", { id: w.id }, _("Marked as done"))) pop("bell"); }));
      if (foot.children.length) body.appendChild(dmwIn(foot, 5));
      // the reply goes to the task's own chat
      const row = el("div", "dmw-reply");
      const reply = el("textarea", "at-field dmw-reply-f");
      reply.rows = 1;
      reply.placeholder = _("Reply to the task");
      const send = dmwBtn(_("Send"), "is-p", null, async () => {
        const v = reply.value.trim();
        if (!v) return;
        const r = await api("/api/send", { text: v, sid: w.id });
        if (!r || !r.ok) return toast((r && r.error) || _("Could not send"));
        reply.value = "";
        toast(_("Sent to the task"));
      });
      row.append(reply, send);
      body.appendChild(dmwIn(row, 6));
      // nothing rises in again when the steps fold or open
      if (entry.drawn) for (const x of body.querySelectorAll(".at-in")) x.classList.remove("at-in");
      entry.drawn = true;
    };
    draw(null);
    const x = await api("/api/history?sid=" + encodeURIComponent(w.id));
    draw(Array.isArray(x) ? x : (x && x.messages) || []);
  });
}

/* ================================================================== a suggestion */
function dmSuggestPage(g) {
  dmwPage((body) => {
    const acts = [
      dmwBtn(_("Start"), "is-p is-sm", "bolt", async () => { if (await dmWorkAct("accept", { id: g.id }, _("Started as a task"))) { pop("bell"); DM.tasksTab = "all"; renderBell(); } }),
      dmwBtn(_("Not now"), "is-sm", "x", async () => { if (await dmWorkAct("dismiss", { id: g.id })) pop("bell"); }),
    ];
    body.appendChild(dmwIn(dmwHero("suggested", _("Suggestion"), g.title, wvSummary(g.why || "", 200),
      [g.ts ? _("added {ago}", { ago: rel(g.ts) }) : ""], acts), 0));
    if (g.prompt) body.appendChild(dmwIn(dmwSec(_("What ALICE would do"), dmwAnswer(g.prompt)), 1));
  });
}

/* ================================================================== a scheduled task */
function dmTaskPage(x) {
  dmwPage((body) => {
    const on = x.enabled !== false;
    const state = x.running ? "run" : x.last_error ? "stopped" : on ? "scheduled" : "off";
    const acts = [
      dmwBtn(_("Run now"), "is-p is-sm", "reload", async () => {
        const r = await api("/api/tasks/action", { action: "run", id: x.id });
        toast(r && r.ok !== false ? _("started") : (r && r.error) || _("didn't work"));
        dmLoadTasks();
      }),
      dmwBtn(on ? _("Pause") : _("Resume"), "is-sm", on ? "pause" : "play", async () => {
        const r = await api("/api/tasks/action", { action: "enable", id: x.id, enabled: !on });
        toast(r && r.ok !== false ? (on ? _("paused") : _("running again")) : (r && r.error) || _("didn't work"));
        pop("bell");
        dmLoadTasks();
      }),
    ];
    body.appendChild(dmwIn(dmwHero(state, _("Scheduled task"), x.name, wvSummary(x.responsibility || x.description || "", 200),
      [x.when || "", x.last_run ? _("updated {ago}", { ago: rel(x.last_run) }) : ""], acts), 0));
    const res = x.last_error || x.last_result;
    if (res) {
      const a = dmwAnswer(res);
      if (x.last_error) a.classList.add("is-err");
      body.appendChild(dmwIn(dmwSec(_("Last run"), a), 1));
    }
  });
}

/* ================================================================== an agent team */
function dmTeamPage(pr) {
  dmwPage((body) => {
    const state = pr.questions ? "needs" : pr.status === "failed" ? "stopped" : pr.status === "done" ? "review" : pr.active ? "run" : "paused";
    const n = (pr.members || []).length;
    const acts = [dmwBtn(_("Open the team"), "is-sm", DMWORK_IC.team, () => { pop("bell"); show("proj"); openProject(pr); })];
    body.appendChild(dmwIn(dmwHero(state, _("Team"), pr.title, wvSummary(pr.goal || "", 200),
      [n ? _("{n} agents", { n }) : "", pr.updated ? _("updated {ago}", { ago: rel(pr.updated) }) : ""], acts), 0));
    if (n) {
      const st = (s) => ({ done: "done", stopped: "error", failed: "error", running: "doing", review: "done" }[s] || "");
      const steps = pr.members.map((m) => ({ text: [m.name || m.role || _("Agent"), m.task || ""].filter(Boolean).join(" · "), state: st(m.status) }));
      body.appendChild(dmwIn(dmwSec(_("The team"), dmwTimeline(steps, true, null)), 1));
    }
  });
}

/* ================================================================== This chat */
// The open chat's row: the session list leaves the main chat out (it is Everything), so it is made up here.
function dmwChatRow() {
  if (!S.sid) return null;
  if (S.sid === DM.main || (S.status && S.status.main && S.status.main === S.sid)) return { id: S.sid, main: true };
  return (S.sessions || []).find((x) => x.id === S.sid) || { id: S.sid };
}
// The chat's history, kept until the chat changes or a turn ends.
const DMWORK_HIST = { sid: "", items: null, at: 0 };
let dmwHistLoad = null;
async function dmwChatHistory(fresh) {
  if (!fresh && DMWORK_HIST.sid === S.sid && DMWORK_HIST.items) return DMWORK_HIST.items;
  // one request at a time: the card is drawn from several places at once
  if (dmwHistLoad && dmwHistLoad.sid === S.sid) return dmwHistLoad.p;
  const sid = S.sid;
  const p = dmwFetchHistory(sid);
  dmwHistLoad = { sid, p };
  try { return await p; } finally { if (dmwHistLoad && dmwHistLoad.p === p) dmwHistLoad = null; }
}
async function dmwFetchHistory(sid) {
  const x = await api("/api/history?sid=" + encodeURIComponent(sid));
  const items = Array.isArray(x) ? x : (x && x.messages) || [];
  if (sid === S.sid) Object.assign(DMWORK_HIST, { sid, items, at: Date.now() });
  return items;
}
function dmwChatFacts(items) {
  const said = wvFromHistory(items || []);
  const state = wvChatState({ busy: S.busy, needs: S.pending ? S.pending.size : 0, items: said.plan });
  return { said, state };
}
// the card at the top of Sessions
async function dmwDrawChatCard() {
  const host = $("#dmwChat");
  if (!host) return;
  const row = dmwChatRow();
  if (!row) { host.replaceChildren(); return; }
  const name = wvChatTitle(row, DM.main);
  const draw = (items) => {
    const { said, state } = dmwChatFacts(items);
    const b = el("button", "at-hero dmw-chatcard at-press");
    b.dataset.tint = DMWORK_TINT[state] || "gray";
    const t = el("span", "dmw-chatcard-t");
    t.append(el("span", "dmw-kicker", name.kicker), el("b", "dmw-chatcard-h", name.title));
    const sum = wvSummary(said.answer, 120);
    if (sum) t.appendChild(el("span", "dmw-chatcard-s", sum));
    const line = el("span", "dmw-facts");
    line.appendChild(dmwChip(state));
    if (said.plan.length) line.appendChild(el("span", "dmw-fact", _("{done} of {n} steps", { done: said.plan.filter((i) => i.state === "done").length, n: said.plan.length })));
    t.appendChild(line);
    b.append(t, svg("chev", "at-i at-chev"));
    b.addEventListener("click", () => { haptic(); dmwChatPage(); });
    host.replaceChildren(b);
  };
  draw(DMWORK_HIST.sid === S.sid ? DMWORK_HIST.items : []);
  draw(await dmwChatHistory(false));
}
function dmwChatPage() {
  push("pc", "", (body, entry) => {
    const t = entry.pg.querySelector(".hd + .hd");
    if (t) t.remove();
    body.classList.add("dmw-scroll");
    const draw = (items, again) => {
      const row = dmwChatRow();
      const name = wvChatTitle(row, DM.main);
      const { said, state } = dmwChatFacts(items);
      const facts = [said.plan.length ? _("{done} of {n} steps", { done: said.plan.filter((i) => i.state === "done").length, n: said.plan.length }) : "",
        row && row.updated ? _("updated {ago}", { ago: rel(row.updated) }) : ""];
      body.replaceChildren(dmwIn(dmwHero(state, name.kicker, name.title,
        wvSummary(said.answer, 240) || _("Nothing has happened in this chat yet. Its plan, its changes and its tools show here as it works."),
        facts, [dmwBtn(_("Open the chat"), "is-sm", "chat", () => { pop("pc"); show("chat"); })]), 0));
      if (said.plan.length) body.appendChild(dmwIn(dmwSec(_("Plan"), dmwTimeline(said.plan, DMWORK.chatOpen, () => { DMWORK.chatOpen = !DMWORK.chatOpen; draw(items, true); })), 1));
      else if (items) {
        const steps = wvToolSteps(items.filter((it) => it && it.name !== "todo_write").slice(-12), S.busy, (it) => verb(String(it.name || "")));
        if (steps.length) body.appendChild(dmwIn(dmwSec(_("Latest steps"), dmwTimeline(steps, true, null)), 1));
      }
      if (again) for (const x of body.querySelectorAll(".at-in")) x.classList.remove("at-in");
    };
    entry.refresh = async () => draw(await dmwChatHistory(true), true);
    draw(DMWORK_HIST.sid === S.sid ? DMWORK_HIST.items : null);
    dmwChatHistory(true).then((items) => draw(items, true));
  }, _("Sessions"));
}
// Sessions gets the card right under its "This chat" heading
{
  const _dmwRenderPc = renderPc;
  // eslint-disable-next-line no-func-assign
  renderPc = function () {
    const out = _dmwRenderPc.apply(this, arguments);
    const set = $("#dmChips");
    if (set && !$("#dmwChat")) {
      const host = el("div", "dmw-chathost");
      host.id = "dmwChat";
      set.before(host);
    }
    dmwDrawChatCard();
    return out;
  };
  // a turn ending, a new chat or a renamed one: the card follows
  const _dmwBusy = handlers.busy;
  handlers.busy = (ev) => { if (_dmwBusy) _dmwBusy(ev); if (!ev.value) { DMWORK_HIST.items = null; dmwDrawChatCard(); } };
  const _dmwDrawSessions = dmDrawSessions;
  // eslint-disable-next-line no-func-assign
  dmDrawSessions = function () { const out = _dmwDrawSessions.apply(this, arguments); dmwDrawChatCard(); return out; };
}
