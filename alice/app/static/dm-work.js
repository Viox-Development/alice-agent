"use strict";
/* The phone's task pages and its "This chat" page, written from scratch in ALICE Atelier's design language
   (atelier.css, docs/DESIGN.md), the same pages the desktop side pane draws (side.js), #1094.

   A page reads like a page, not a card: a small line with the kind and when it changed, the title in the serif, a dot
   and one sentence on its state, its request, its acts, then "3 of 18" to walk the list, what it did on a thin rail
   with the earlier steps folded, its answer with a rule down its side, its files and the reply box. "This chat" sits
   at the top of Sessions as the same few lines (the main chat is Everything, not its first request), and its state
   sentence comes from the chat's state and plan, never from its last reply.

   The rules live in workview.js, shared with the desktop. Loaded after dm.js, whose helpers (push, pop, dmWorkAct,
   dmFileCards, dmProse, dmResume) these pages use. */

const DMWORK = { open: {}, chatOpen: false };
const DMWORK_TINT = { run: "blue", needs: "yellow", review: "green", stopped: "red", wait: "orange", held: "orange", done: "green",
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
// The line under a title: a dot in the state's colour and a sentence; the dot breathes while the work runs.
function dmwState(state, text) {
  const p = el("p", "dmw-state");
  p.dataset.state = state;
  p.dataset.tint = DMWORK_TINT[state] || "gray";
  p.append(el("span", "dmw-dot"), el("span", "", text || dmwLabel(state)));
  return p;
}
// A page's opening: the kind and its facts on one small line, the serif title, the state, the request, the acts.
function dmwOpen(state, kicker, title, lede, facts, acts, line) {
  const h = el("header", "dmw-head");
  h.appendChild(el("p", "dmw-kicker", [kicker].concat(facts || []).filter(Boolean).join(" · ")));
  h.appendChild(el("h2", "at-display dmw-title", title || _("(untitled)")));
  h.appendChild(dmwState(state, line));
  if (lede) h.appendChild(el("p", "dmw-lede", lede));
  if (acts && acts.length) { const row = el("div", "dmw-acts"); row.append(...acts); h.appendChild(row); }
  return h;
}
function dmwSec(title, node, aside) {
  const s = el("section", "dmw-part");
  const h = el("div", "at-sec");
  h.appendChild(el("h3", "", title));
  if (aside) h.appendChild(aside instanceof Node ? aside : el("span", "dmw-sec-v", aside));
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
    fold.append(svg(DMWORK_IC.chev, "at-i"), el("span", "", open ? _("Hide earlier steps") : closed === 1 ? _("1 earlier step") : _("{n} earlier steps", { n: closed })));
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
// A pushed page with no big title row: the page's opening carries the title.
function dmwPage(build) {
  return push("bell", "", (body, entry) => {
    const t = entry.pg.querySelector(".hd + .hd");
    if (t) t.remove();
    body.classList.add("dmw-scroll");
    build(body, entry);
  }, _("Focus"));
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
    entry.at = "focus\nw:" + w.id;  // its address on the web (web-address.js)
    // the task as it stands now: the page was drawn from the row it was opened with
    const again = async () => {
      await dmLoadTasks();
      w = (DM.work.tasks || []).find((x) => x.id === w.id) || w;
      if (body.isConnected) draw(last);
    };
    let last = null;
    const draw = (items) => {
      last = items;
      body.replaceChildren();
      const state = wvTaskState(w);
      const said = wvFromHistory(items || []);
      const nav = dmwNav(w);
      if (nav) body.appendChild(dmwIn(nav, 0));
      const acts = [dmwBtn(_("Open the chat"), "is-sm", "chat", () => { pop("bell"); dmResume(w.id); })];
      if (w.state === "running") acts.push(dmwBtn(_("Stop"), "is-sm", "x", async () => {
        const x = await api("/api/stop", { sid: w.id });
        if (!x || x.ok === false) return toast((x && x.error) || _("failed"));
        toast(_("Stopped"));
        again();
      }));
      // stopped on an error or waiting for the usage limit: the task goes on from here (#1219)
      else if (state === "stopped" || state === "wait") {
        acts.push(dmwBtn(_("Continue"), "is-p is-sm", null, async () => {
          const x = await api("/api/send", { text: _("Continue"), sid: w.id });
          if (!x || !x.ok) return toast((x && x.error) || _("Could not send"));
          toast(_("Continuing"));
          again();
        }));
        // the same task on another model, when the one it stopped on can't go on (#1225)
        const other = dmwBtn(_("Another model"), "is-sm", null, () => wvResumeWithModel(other, w.id, dmLoadTasks));
        acts.push(other);
      }
      body.appendChild(dmwIn(dmwOpen(state, _("Task"), w.title, wvSummary(said.ask || w.summary || "", 200),
        [w.updated ? _("updated {ago}", { ago: luAgo(w.updated) }) : ""], acts,
        // the state, then why it waits or stopped, or what it did last and when (#1396)
        [dmwLabel(state), w.state === "done" ? "" : wvTaskLine(w, rel)].filter(Boolean).join(" · ")), 1));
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
      // nothing rises in again when the history arrives or the steps fold or open (atelier.js)
      atParts(body, "w:" + w.id);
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
    body.appendChild(dmwIn(dmwOpen("suggested", _("Suggestion"), g.title, wvSummary(g.why || "", 200),
      [g.ts ? _("added {ago}", { ago: luAgo(g.ts) }) : ""], acts), 0));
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
    body.appendChild(dmwIn(dmwOpen(state, _("Scheduled task"), x.name, wvSummary(x.responsibility || x.description || "", 200),
      [x.when || "", x.last_run ? _("updated {ago}", { ago: luAgo(x.last_run) }) : ""], acts), 0));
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
    body.appendChild(dmwIn(dmwOpen(state, _("Team"), pr.title, wvSummary(pr.goal || "", 200),
      [n ? wvTeamLine(pr.members) : "", pr.updated ? _("updated {ago}", { ago: luAgo(pr.updated) }) : ""], acts), 0));
    if (n) {
      const st = (s) => ({ done: "done", stopped: "error", failed: "error", running: "doing", review: "done" }[s] || "");
      body.appendChild(dmwIn(dmwSec(_("The team"), dmwTimeline(wvTeamSteps(pr.members, st), true, null)), 1));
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
    const b = el("button", "dmw-chatline at-press");
    const t = el("span", "dmw-chatline-t");
    t.append(el("span", "dmw-kicker", name.kicker), el("span", "at-display dmw-chatline-h", name.title));
    const line = el("span", "dmw-state");
    line.dataset.state = state;
    line.dataset.tint = DMWORK_TINT[state] || "gray";
    line.append(el("span", "dmw-dot"), el("span", "", wvChatLine(state, said.plan, S.pending ? S.pending.size : 0)));
    t.appendChild(line);
    b.append(t, svg("chev", "at-i dmw-go"));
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
    const draw = (items) => {
      const row = dmwChatRow();
      const name = wvChatTitle(row, DM.main);
      const { said, state } = dmwChatFacts(items);
      const facts = [row && row.updated ? _("updated {ago}", { ago: luAgo(row.updated) }) : ""];
      const line = wvChatLine(state, said.plan, S.pending ? S.pending.size : 0);
      body.replaceChildren(dmwIn(dmwOpen(state, name.kicker, name.title, "", facts,
        [dmwBtn(_("Open the chat"), "is-sm", "chat", () => { pop("pc"); show("chat"); })], line), 0));
      if (said.plan.length) body.appendChild(dmwIn(dmwSec(_("Plan"), dmwTimeline(said.plan, DMWORK.chatOpen, () => { DMWORK.chatOpen = !DMWORK.chatOpen; draw(items); }), wvPlanCount(said.plan)), 1));
      else if (items) {
        const steps = wvToolSteps(items.filter((it) => it && it.name !== "todo_write").slice(-12), S.busy, (it) => verb(String(it.name || "")));
        if (steps.length) body.appendChild(dmwIn(dmwSec(_("Latest steps"), dmwTimeline(steps, true, null)), 1));
      }
      body.appendChild(dmwIn(dmwSec(_("In this chat"), dmwDoors()), 2));
      // the history arrives after the first draw, and the page is drawn again as the chat works (atelier.js)
      atParts(body, "chat");
    };
    let last = DMWORK_HIST.sid === S.sid ? DMWORK_HIST.items : null;
    entry.refresh = async () => { const [items] = await Promise.all([dmwChatHistory(true), dmwPeek()]); last = items; draw(items); };
    draw(last);
    dmwChatHistory(true).then((items) => { last = items; draw(items); });
    dmwPeek().then(() => draw(last));
  }, _("Sessions"));
}
// Sessions gets the card right under its "This chat" heading
{
  const _dmwRenderPc = renderPc;
  // eslint-disable-next-line no-func-assign
  renderPc = function () {
    const out = _dmwRenderPc.apply(this, arguments);
    const set = $("#dmChips");
    if (set && !$("#dmwChat") && AliceBackend.can("changes")) {  // its page is the computer's: changes, PRs, agents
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

/* ================================================================== the chat's five parts on the phone (#1094)
   Under the plan, a way into the same five parts the desktop pane has: Changes, Context, Browser, Pull requests,
   Subagents. Each has its own page; the chat's page holds one row for each and nothing more. */
const DMWP = { changes: null, prs: null, subs: null, tabs: null, files: {}, at: 0 };
function dmwTok(n) {
  n = n || 0;
  if (n >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M";
  if (n >= 1000) return Math.round(n / 1000) + "k";
  return String(n);
}
function dmwPM(a, d) {
  const s = el("span", "dmw-pm");
  s.append(el("span", "is-add", "+" + (a || 0)), el("span", "is-del", "−" + (d || 0)));
  return s;
}
function dmwTotals() {
  const rows = Array.isArray(DMWP.changes) ? DMWP.changes : [];
  return { rows, n: rows.length, a: rows.reduce((t, c) => t + (c.added || 0), 0), d: rows.reduce((t, c) => t + (c.removed || 0), 0) };
}
function dmwCtx() {
  const st = S.status || {};
  const win = st.ctx_window || st.ctx_limit || 0;
  const used = st.ctx_tokens || 0;
  return { win, used, pct: win ? Math.min(100, (100 * used) / win) : 0, limit: st.ctx_limit || 0 };
}
function dmwMeter(c, big) {
  const m = el("span", "dmw-meter" + (big ? " is-big" : ""));
  m.setAttribute("role", "meter");
  m.setAttribute("aria-valuemin", "0");
  m.setAttribute("aria-valuemax", "100");
  m.setAttribute("aria-valuenow", String(Math.round(c.pct)));
  m.setAttribute("aria-label", _("Context used"));
  if (c.pct > 75) m.classList.add("is-hot");
  const fill = el("span", "dmw-fill");
  fill.style.transform = `scaleX(${c.pct / 100})`;
  m.appendChild(fill);
  if (c.limit && c.win && c.limit < c.win) {
    const mark = el("span", "dmw-limit");
    mark.style.insetInlineStart = (100 * c.limit) / c.win + "%";
    m.appendChild(mark);
  }
  return m;
}
function dmwHost(url) { try { return new URL(url).host || url; } catch { return url || ""; } }
function dmwDotFor(kind) { const s = el("span", "dmw-ci"); s.dataset.ci = kind; return s; }
function dmwPrCi(w) { return w.state === "merged" ? "merged" : w.state === "closed" ? "closed" : w.mergeable === false ? "failure" : (w.ci || "none"); }
function dmwAgentWord(s) { return { running: _("Working"), done: _("Done"), failed: _("Failed"), stopped: _("Stopped") }[s.status] || String(s.status || ""); }
const dmwAgentCi = (s) => ({ running: "pending", done: "success", failed: "failure" }[s.status] || "none");
const dmwRunFirst = (subs) => subs.filter((s) => s.status === "running").concat(subs.filter((s) => s.status !== "running"));

// The parts are of the chat that is open here, not of the one in front on the computer.
const dmwOf = () => (S.sid ? "?sid=" + encodeURIComponent(S.sid) : "");
async function dmwPeek() {
  const get = (p) => api(p).catch(() => null);
  const [changes, prs, subs, tabs] = await Promise.all([get("/api/changes" + dmwOf()), get("/api/prs"), get("/api/subagents" + dmwOf()), get("/api/browser/tabs")]);
  Object.assign(DMWP, { changes: Array.isArray(changes) ? changes : [], prs, subs, tabs, at: Date.now() });
}
// The chat's page only points the way on the phone too: one row for each part, its mark, its name and one short
// value; a tap opens the part's own page. Nothing of what a part holds is shown here.
const DMW_DOOR_IC = {
  changes: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 14h6M12 11v6"/>',
  context: '<path d="M4 18a8 8 0 1 1 16 0"/><path d="M12 18l4-6"/>',
  browser: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  prs: '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="8" r="2"/><path d="M6 7v10M18 10c0 4-6 3-11.2 7.3"/>',
  agents: DMWORK_IC.team,
};
function dmwDoor(part, title, value, tone, open) {
  const b = el("button", "dmw-door");
  b.type = "button";
  b.dataset.part = part;
  b.appendChild(svg(DMW_DOOR_IC[part], "at-i dmw-door-i"));
  b.appendChild(el("span", "dmw-door-t", title));
  const v = el("span", "dmw-door-v", value || "");
  if (tone) v.dataset.tone = tone;
  b.appendChild(v);
  b.appendChild(svg(DMWORK_IC.fwd, "at-i dmw-door-go"));
  b.setAttribute("aria-label", value ? `${title}, ${value}` : title);
  b.addEventListener("click", () => { haptic(); open(); });
  return b;
}
function dmwDoors() {
  const nav = el("nav", "dmw-doors");
  nav.setAttribute("aria-label", _("In this chat"));
  const known = DMWP.at > 0;
  const { n } = dmwTotals();
  nav.appendChild(dmwDoor("changes", _("Changes"), n === 1 ? _("1 file") : n ? _("{n} files", { n }) : known ? _("None") : "", "", dmwChangesPage));
  const c = dmwCtx();
  nav.appendChild(dmwDoor("context", _("Context"), c.win ? Math.round(c.pct) + "%" : "", c.pct > 75 ? "hot" : "", dmwContextPage));
  const t = DMWP.tabs;
  const tabs = t && t.ok ? t.tabs || [] : [];
  nav.appendChild(dmwDoor("browser", _("Browser"), tabs.length ? (tabs.length === 1 ? _("1 tab") : _("{n} tabs", { n: tabs.length })) : known ? _("Closed") : "", "", dmwBrowserPage));
  const prs = (DMWP.prs && DMWP.prs.watching) || [];
  const red = prs.filter((w) => w.state === "open" && (w.ci === "failure" || w.mergeable === false)).length;
  nav.appendChild(dmwDoor("prs", _("Pull requests"), red ? _("{n} failing", { n: red }) : prs.length ? String(prs.length) : known ? _("None") : "", red ? "bad" : "", dmwPrsPage));
  const subs = (DMWP.subs && DMWP.subs.subs) || [];
  const run = subs.filter((s) => s.status === "running").length;
  nav.appendChild(dmwDoor("agents", _("Subagents"), run ? _("{n} working", { n: run }) : subs.length ? String(subs.length) : known ? _("None") : "", run ? "live" : "", dmwAgentsPage));
  return nav;
}

/* a part's own page: the part's name in the serif and one sentence, then what it holds */
function dmwDetail(title, lede, build) {
  push("pc", "", (body, entry) => {
    const t = entry.pg.querySelector(".hd + .hd");
    if (t) t.remove();
    body.classList.add("dmw-scroll");
    const draw = () => {
      const h = el("header", "dmw-head");
      h.appendChild(el("h2", "at-display dmw-title", title));
      const l = typeof lede === "function" ? lede() : lede;
      if (l) h.appendChild(typeof l === "string" ? el("p", "dmw-lede", l) : l);
      body.replaceChildren(dmwIn(h, 0));
      build(body, draw);
    };
    entry.refresh = async () => { await dmwPeek(); draw(); };
    draw();
  }, _("This chat"));
}
function dmwDiff(text) {
  const pre = el("pre", "dmw-diff");
  for (const ln of String(text || "").replace(/\n+$/, "").split("\n").slice(0, 400)) {
    const k = ln.startsWith("+++") || ln.startsWith("---") ? "is-meta" : ln.startsWith("+") ? "is-add" : ln.startsWith("-") ? "is-del" : ln.startsWith("@@") ? "is-hunk" : "";
    pre.appendChild(el("span", k, ln + "\n"));
  }
  return pre;
}
/* The acts of a part's page are the desktop's: undo a file, summarize the chat, drive the browser, watch and steer a
   pull request, stop or follow up an agent, and add, change or delete a custom agent. */
// a quiet act in words ("Undo", "Stop watching"), tall enough for a thumb
function dmwAct(label, fn, cls) {
  const b = el("button", "dmw-act" + (cls ? " " + cls : ""), label);
  b.type = "button";
  b.addEventListener("click", (e) => { e.stopPropagation(); haptic(); fn(b); });
  return b;
}
function dmwSwitch(on, label, fn) {
  const b = el("button", "at-switch");
  b.type = "button";
  b.setAttribute("role", "switch");
  b.setAttribute("aria-checked", on ? "true" : "false");
  b.setAttribute("aria-label", label);
  b.addEventListener("click", () => { haptic(); fn(!on); });
  return b;
}
function dmwActs(...kids) { const r = el("div", "dmw-acts"); r.append(...kids.filter(Boolean)); return r; }
const dmwSaid = (r, fallback) => { if (!r || !r.ok) { toast((r && r.error) || fallback || _("didn't work")); return false; } if (r.note) toast(r.note); return true; };

/* ---------------------------------------------------------- Changes */
async function dmwUndo(c, draw) {
  const sid = S.sid;  // the chat whose change this is: another may be in front by the time the sheet is answered
  const ok = await confirmSheet(_("Undo the change?"),
    c.status === "added" ? _("{path} goes back to how it was at the start of this session (deleted, since ALICE created it).", { path: c.path })
      : _("{path} goes back to how it was at the start of this session.", { path: c.path }), _("Undo"), true);
  if (!ok) return;
  const r = await api("/api/changes/revert", { path: c.abs || c.path, sid });
  if (!r || !r.ok) { toast((r && r.error) || _("Could not undo")); return; }
  DMWP.changes = r.changes || [];
  toast(_("{path} undone", { path: c.path }));
  draw();
}
function dmwChangesPage() {
  dmwDetail(_("Changes"), () => {
    const { n, a, d } = dmwTotals();
    if (!n) return _("ALICE hasn't changed a file in this chat yet. When it does, each file shows here with what changed in it, and you can undo it.");
    const p = el("p", "dmw-lede");
    p.append(document.createTextNode(n === 1 ? _("1 file changed, ") : _("{n} files changed, ", { n })), dmwPM(a, d),
      document.createTextNode(_(". Each one can be undone on its own.")));
    return p;
  }, (body, draw) => {
    const { rows, n } = dmwTotals();
    if (!n) return;
    const open = (c, i) => (c.path in DMWP.files ? DMWP.files[c.path] : n <= 2 && i === 0);
    const anyOpen = rows.some(open);
    const all = dmwAct(anyOpen ? _("Fold all") : _("Show all"), () => {
      for (const c of rows) DMWP.files[c.path] = !anyOpen;
      draw();
    }, "is-quiet");
    const list = el("div", "dmw-files");
    rows.forEach((c, i) => {
      const isOpen = open(c, i);
      const f = el("div", "dmw-file" + (isOpen ? " is-open" : ""));
      const top = el("div", "dmw-file-top");
      const h = el("button", "dmw-file-h");
      h.type = "button";
      h.setAttribute("aria-expanded", String(isOpen));
      const st = el("span", "dmw-st", { added: "A", deleted: "D", modified: "M" }[c.status] || "M");
      st.dataset.st = c.status || "modified";
      h.append(st, el("span", "dmw-path", c.path), dmwPM(c.added, c.removed));
      h.addEventListener("click", () => { DMWP.files[c.path] = !isOpen; draw(); });
      const undo = dmwAct(_("Undo"), () => dmwUndo(c, draw), "is-undo");
      undo.setAttribute("aria-label", _("Undo {path}", { path: c.path }));
      top.append(h, undo);
      f.appendChild(top);
      if (isOpen) f.appendChild(c.binary ? el("p", "dmw-quiet", _("A binary file: there is no text to compare.")) : c.diff ? dmwDiff(c.diff) : el("p", "dmw-quiet", _("No difference to show.")));
      list.appendChild(f);
    });
    body.appendChild(dmwIn(dmwSec(_("Files"), list, all), 1));
  });
}

/* ---------------------------------------------------------- Context */
async function dmwCompact(b, draw) {
  if (S.busy) { toast(_("Stop the current job first")); return; }
  b.disabled = true;
  toast(_("Summarizing…"));
  const r = await api("/api/compact", { sid: S.sid });
  toast(r && r.ok ? _("Context summarized") : (r && r.error) || _("Nothing to summarize"));
  if (r && r.ok && S.status) Object.assign(S.status, { ctx_tokens: r.ctx_tokens != null ? r.ctx_tokens : S.status.ctx_tokens });
  draw();
}
function dmwContextPage() {
  dmwDetail(_("Context"), () => {
    const c = dmwCtx();
    return c.win ? _("This chat uses {used} of the {all} tokens the model can hold at once.", { used: dmwTok(c.used), all: dmwTok(c.win) })
      : _("No request has gone to the model yet, so nothing is counted.");
  }, (body, draw) => {
    const c = dmwCtx();
    if (c.win) {
      const g = el("div", "dmw-gauge");
      const num = el("p", "dmw-big");
      num.append(el("span", "", String(Math.round(c.pct))), el("small", "", "%"));
      const scale = el("div", "dmw-scale");
      scale.append(el("span", "", "0"), el("span", "", dmwTok(c.win)));
      g.append(num, dmwMeter(c, true), scale);
      body.appendChild(dmwIn(g, 1));
      body.appendChild(dmwIn(el("p", "dmw-prose", c.limit
        ? _("At {limit} tokens ALICE summarizes the older part of the chat by itself and goes on. The count is what the provider reported for the last request, tool definitions included.", { limit: dmwTok(c.limit) })
        : _("The count is what the provider reported for the last request, tool definitions included.")), 2));
      body.appendChild(dmwIn(dmwActs(dmwBtn(_("Summarize now"), "is-sm", null, (e) => dmwCompact(e.currentTarget, draw))), 3));
    }
    const st = S.status || {};
    const dl = el("dl", "dmw-facts");
    for (const [k, v, mono] of [[_("Model"), st.model || _("none"), !!st.model], [_("Effort"), thinkText()], [_("Permission mode"), (MODES[st.mode] || [st.mode || ""])[0]],
      [_("Folder"), st.cwd || "", true], [_("Git branch"), st.branch || _("none"), true], [_("Session"), st.session || "", true]]) {
      dl.append(el("dt", "", k), el("dd", mono ? "is-mono" : "", v));
    }
    body.appendChild(dmwIn(dmwSec(_("About this chat"), dl), 4));
  });
}

/* ---------------------------------------------------------- Browser */
// The computer's browser as a picture that follows it about once a second while the page is open; a tap on the
// picture is a click there, and the address line, the arrows and the tabs drive it.
const DMWB = { img: null, url: null, foot: null, frame: null, timer: 0, busy: false };
async function dmwBTick() {
  if (DMWB.busy || !DMWB.img || !DMWB.img.isConnected) { if (DMWB.img && !DMWB.img.isConnected) { clearInterval(DMWB.timer); DMWB.timer = 0; } return; }
  if (document.hidden) return;
  DMWB.busy = true;
  try {
    const box = DMWB.img.parentElement.getBoundingClientRect();
    const w = Math.max(320, Math.round(box.width * (window.devicePixelRatio > 1 ? 1.5 : 1)));
    const h = Math.round(w * 1.25);
    const f = await api(`/api/browser/frame?q=55&w=${w}&h=${h}`);
    if (!DMWB.img || !DMWB.img.isConnected) return;
    if (f && f.ok) {
      DMWB.frame = f;
      DMWB.img.src = "data:image/jpeg;base64," + f.b64;
      DMWB.img.hidden = false;
      if (document.activeElement !== DMWB.url) DMWB.url.value = f.url === "about:blank" ? "" : f.url;
      DMWB.foot.textContent = f.title || "";
    }
  } finally { DMWB.busy = false; }
}
async function dmwBSend(cmd, draw) {
  const r = await api("/api/browser/input", cmd);
  if (r && !r.ok && r.error) toast(r.error);
  if (cmd.type === "tab" || cmd.type === "new_tab" || cmd.type === "close_tab" || cmd.type === "start") {
    DMWP.tabs = await api("/api/browser/tabs").catch(() => null);
    if (draw) draw();
  }
  dmwBTick();
}
function dmwBrowserPage() {
  dmwDetail(_("Browser"), () => {
    const t = DMWP.tabs;
    const n = t && t.ok ? (t.tabs || []).length : 0;
    if (n && ALICE_WEB) return n === 1 ? _("ALICE's browser has 1 tab open. Tap the page to click on it.") : _("ALICE's browser has {n} tabs open. Tap the page to click on it.", { n });
    return n ? (n === 1 ? _("ALICE's browser on the computer has 1 tab open. Tap the page to click on it.") : _("ALICE's browser on the computer has {n} tabs open. Tap the page to click on it.", { n }))
      : _("The browser is closed. It opens when ALICE works on the web, or when you start it.");
  }, (body, draw) => {
    const t = DMWP.tabs;
    const tabs = t && t.ok ? t.tabs || [] : [];
    if (!tabs.length && t && t.none && ALICE_WEB) body.appendChild(dmwIn(needsPc("browser"), 1));
    else if (!tabs.length) {
      const start = dmwBtn(_("Start the browser"), "is-p", null, async () => {
        start.disabled = true;
        start.textContent = _("Opening…");
        await dmwBSend({ type: "start" }, draw);
      });
      body.appendChild(dmwIn(dmwActs(start), 1));
      const why = ALICE_WEB && S.status.missing && S.status.missing.browser;  // there is none where ALICE runs (alice/places.py)
      if (why) { start.disabled = true; body.appendChild(needsPc(why)); }
      return;
    }
    const bar = el("div", "dmw-bb-bar");
    const ib = (icon, label, fn) => { const b = btn("at-ib", "", fn, icon); b.title = label; b.setAttribute("aria-label", label); const ic = b.querySelector("svg"); if (ic) ic.setAttribute("class", "at-i"); return b; };
    const url = el("input", "at-field dmw-bb-url");
    url.type = "url";
    url.placeholder = _("Address or search");
    url.setAttribute("aria-label", url.placeholder);
    url.spellcheck = false;
    url.setAttribute("enterkeyhint", "go");
    url.addEventListener("keydown", (e) => { if (e.key === "Enter") { dmwBSend({ type: "navigate", url: url.value }); url.blur(); } });
    bar.append(ib(DMWORK_IC.back, _("Back"), () => dmwBSend({ type: "back" })), ib(DMWORK_IC.fwd, _("Forward"), () => dmwBSend({ type: "forward" })),
      ib(DMWORK_IC.reload, _("Reload"), () => dmwBSend({ type: "reload" })), url);
    const view = el("div", "dmw-bb-view");
    const img = el("img", "dmw-bb-img");
    img.alt = _("The browser's page");
    img.draggable = false;
    img.hidden = true;
    img.addEventListener("click", (e) => {
      const f = DMWB.frame, r = img.getBoundingClientRect();
      if (!f) return;
      haptic();
      dmwBSend({ type: "click", x: ((e.clientX - r.left) / r.width) * f.w, y: ((e.clientY - r.top) / r.height) * f.h });
    });
    view.appendChild(img);
    // tap a field in the picture, then write here: it goes into the page
    const say = el("div", "dmw-reply"), words = el("input", "at-field dmw-reply-f");
    words.placeholder = _("Type into the page");
    words.setAttribute("aria-label", words.placeholder);
    words.autocapitalize = "off";
    words.autocomplete = "off";
    const type = async (enter) => {
      if (words.value) await dmwBSend({ type: "text", text: words.value });
      words.value = "";
      if (enter) await dmwBSend({ type: "key", key: "Enter" });
    };
    words.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); type(true); } });
    say.append(words, dmwBtn(_("Type"), "is-p", null, () => type(false)), dmwBtn(_("Delete"), "", null, () => dmwBSend({ type: "key", key: "Backspace" })));
    const foot = el("p", "dmw-bb-foot");
    body.append(dmwIn(bar, 1), dmwIn(view, 2), dmwIn(say, 3), foot);
    Object.assign(DMWB, { img, url, foot });
    clearInterval(DMWB.timer);
    DMWB.timer = setInterval(dmwBTick, 1000);
    dmwBTick();
    const list = el("div", "dmw-list");
    for (const x of tabs) {
      const row = el("div", "dmw-item dmw-tab" + (x.id === t.current ? " is-cur" : ""));
      const go = el("button", "dmw-tab-go");
      go.type = "button";
      go.append(el("span", "dmw-item-t", x.title || dmwHost(x.url) || _("New tab")), el("span", "dmw-item-s is-mono", dmwHost(x.url)));
      go.addEventListener("click", () => { haptic(); dmwBSend({ type: "tab", id: x.id }, draw); });
      row.appendChild(go);
      if (tabs.length > 1) row.appendChild(dmwAct(_("Close"), () => dmwBSend({ type: "close_tab", id: x.id }, draw), "is-quiet"));
      list.appendChild(row);
    }
    body.appendChild(dmwIn(dmwSec(_("Tabs"), list), 3));
    body.appendChild(dmwIn(dmwActs(dmwAct(_("New tab"), () => dmwBSend({ type: "new_tab" }, draw))), 4));
  });
}

/* ---------------------------------------------------------- Pull requests */
const DMW_PR_FLAGS = [
  ["auto_fix", _("Fix when CI is red")],
  ["address_comments", _("Apply review comments")],
  ["auto_review", _("Review every commit independently")],
  ["auto_merge", _("Merge when everything is green")],
];
const DMWPR = { fold: {}, hist: {} };
async function dmwPrAct(path, body, draw) {
  const r = await api("/api/prs/" + path, body);
  if (!r || !r.ok) toast((r && r.error) || _("didn't work"));
  else if (r.note && path !== "flag") toast(r.note);
  DMWP.prs = await api("/api/prs?force=1").catch(() => DMWP.prs);
  draw();
}
function dmwPr(w, draw) {
  const key = w.repo + "#" + w.number;
  const row = el("article", "dmw-pr");
  const top = el("span", "dmw-item-top");
  top.append(dmwDotFor(dmwPrCi(w)), el("span", "dmw-num", `#${w.number}`), el("span", "dmw-word", wvPrWord(w)));
  row.append(top, el("span", "dmw-item-t", w.title || ""));
  if (w.state !== "merged" && w.state !== "closed") {
    const say = [w.error || "", wvPrSay(w)].filter(Boolean).join(" ");
    if (say) row.appendChild(el("span", "dmw-item-s", say));
  }
  if (w.status) row.appendChild(el("span", "dmw-pr-now", w.status));
  const bits = [w.repo];
  if (w.head) bits.push(`${w.head} → ${w.base}`);
  if (w.draft) bits.push(_("draft"));
  row.appendChild(el("span", "dmw-item-s is-mono", bits.join(" · ")));
  const live = !w.finished && w.state !== "merged" && w.state !== "closed";
  if (live) {
    const on = DMW_PR_FLAGS.filter(([k]) => w[k]).length;
    const fold = el("details", "dmw-own");
    fold.open = !!DMWPR.fold[key];
    fold.addEventListener("toggle", () => { DMWPR.fold[key] = fold.open; });
    const sum = el("summary", "");
    sum.append(el("span", "", _("What ALICE does on its own")), el("span", "dmw-own-n", on ? _("{n} of {all} on", { n: on, all: DMW_PR_FLAGS.length }) : _("all off")));
    fold.appendChild(sum);
    for (const [k, label] of DMW_PR_FLAGS) {
      const r = el("div", "dmw-own-row");
      r.append(el("span", "", label), dmwSwitch(!!w[k], label, async (v) => {
        let confirmed = false;
        if (k === "auto_merge" && v) {
          confirmed = await confirmSheet(_("Automatic merge"),
            _("#{n}: ALICE will merge the PR itself when CI is green and there are no open comments or conflicts.", { n: w.number }), _("Turn on"));
          if (!confirmed) return;
        }
        dmwPrAct("flag", { repo: w.repo, number: w.number, flag: k, value: v, confirmed }, draw);
      }));
      fold.appendChild(r);
    }
    row.appendChild(fold);
  }
  const acts = el("div", "dmw-acts");
  if (live && w.ci === "failure") acts.appendChild(dmwAct(_("Run the red jobs again"), (b) => { b.disabled = true; dmwPrAct("rerun", { repo: w.repo, number: w.number }, draw); }));
  if (w.history && w.history.length) acts.appendChild(dmwAct(DMWPR.hist[key] ? _("Hide what happened") : _("What happened"), () => { DMWPR.hist[key] = !DMWPR.hist[key]; draw(); }));
  if (w.url) {
    const a = el("a", "dmw-act", _("Open on GitHub"));
    a.href = w.url; a.target = "_blank"; a.rel = "noopener";
    acts.appendChild(a);
  }
  acts.appendChild(dmwAct(w.finished || !live ? _("Remove") : _("Stop watching"), () => dmwPrAct("unwatch", { repo: w.repo, number: w.number }, draw), "is-quiet"));
  row.appendChild(acts);
  if (DMWPR.hist[key] && w.history && w.history.length) {
    const ol = el("ol", "dmw-hist");
    for (const h of w.history) ol.appendChild(el("li", "", h));
    row.appendChild(ol);
  }
  return row;
}
function dmwPrsPage() {
  dmwDetail(_("Pull requests"), () => {
    const prs = (DMWP.prs && DMWP.prs.watching) || [];
    return prs.length ? (prs.length === 1 ? _("ALICE watches one pull request. When its checks turn red, or a review comment or a conflict arrives, it can fix it by itself.")
      : _("ALICE watches {n} pull requests. When their checks turn red, or a review comment or a conflict arrives, it can fix them by itself.", { n: prs.length }))
      : _("ALICE watches the pull requests it opens, or one you name in a chat (\"follow this PR\"). When checks turn red, or a review comment or a conflict arrives, it can fix it by itself.");
  }, (body, draw) => {
    const r = DMWP.prs;
    const prs = (r && r.watching) || [];
    body.appendChild(dmwIn(dmwActs(dmwAct(_("Check again now"), async (b) => {
      b.disabled = true;
      DMWP.prs = await api("/api/prs?force=1").catch(() => DMWP.prs);
      draw();
    })), 1));
    if (r && r.ok === false && !prs.length) body.appendChild(dmwIn(el("p", "dmw-warn", r.error || _("GitHub could not be reached.")), 2));
    if (r && r.suggest) {
      const s = r.suggest;
      const offer = el("div", "dmw-offer");
      offer.append(el("p", "", _("The open pull request of this branch ({branch}) isn't watched yet.", { branch: s.head })),
        el("p", "dmw-strong", `#${s.number} ${s.title}`));
      const b = dmwBtn(_("Watch it"), "is-p is-sm", null, () => { b.disabled = true; dmwPrAct("watch", { repo: s.repo, number: s.number }, draw); });
      offer.appendChild(b);
      body.appendChild(dmwIn(offer, 2));
    }
    if (!prs.length) return;
    const list = el("div", "dmw-list");
    for (const w of prs) list.appendChild(dmwPr(w, draw));
    body.appendChild(dmwIn(list, 3));
    body.appendChild(dmwIn(el("p", "dmw-quiet", _("ALICE's core looks every few minutes. A fix arrives in the chat that opened the pull request.")), 4));
  });
}

/* ---------------------------------------------------------- Subagents */
const DMWA = { editing: null };
async function dmwAgAct(path, body, draw) {
  const r = await api(path, body);
  const ok = dmwSaid(r);
  DMWP.subs = await api("/api/subagents" + dmwOf()).catch(() => DMWP.subs);
  draw();
  return ok;
}
function dmwAgent(s, draw) {
  const row = el("article", "dmw-pr");
  const top = el("span", "dmw-item-top");
  top.append(dmwDotFor(dmwAgentCi(s)), el("span", "dmw-word", dmwAgentWord(s)), el("span", "dmw-num", s.kind || ""));
  row.append(top, el("span", "dmw-item-t", s.label || s.id));
  const bits = [s.steps === 1 ? _("1 step") : _("{n} steps", { n: s.steps || 0 })];
  if (s.secs) bits.push(s.secs < 60 ? _("{n} s", { n: s.secs }) : _("{m} min", { m: Math.round(s.secs / 60) }));
  if (s.background) bits.push(_("in the background"));
  if (s.turns > 1) bits.push(_("turn {n}", { n: s.turns }));
  row.appendChild(el("span", "dmw-item-s", bits.join(" · ")));
  if (s.status === "running" && s.last) row.appendChild(el("span", "dmw-pr-now", s.last));
  const said = s.result || s.error;
  if (said && s.status !== "running") row.appendChild(el("span", "dmw-agent-r", said));
  if (s.status === "running") {
    row.appendChild(dmwActs(dmwAct(_("Stop it"), (b) => { b.disabled = true; dmwAgAct("/api/subagents/stop", { id: s.id, sid: S.sid }, draw); }, "is-bad")));
  } else {
    const form = el("div", "dmw-follow");
    const inp = el("input", "at-field");
    inp.type = "text";
    inp.placeholder = _("A follow-up for this agent…");
    inp.setAttribute("aria-label", inp.placeholder);
    inp.setAttribute("enterkeyhint", "send");
    const go = dmwBtn(_("Send"), "is-sm", null, () => send());
    const send = () => {
      const t = inp.value.trim();
      if (!t || go.disabled) return;
      go.disabled = true;
      dmwAgAct("/api/subagents/send", { id: s.id, text: t, sid: S.sid }, draw);
    };
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
    form.append(inp, go);
    row.appendChild(form);
  }
  return row;
}
function dmwAgentForm(a, draw) {
  const f = el("form", "dmw-form");
  f.addEventListener("submit", (e) => e.preventDefault());
  const field = (label, node) => { const w = el("label", "dmw-field"); w.append(el("span", "dmw-field-l", label), node); return w; };
  const input = (v, ph) => { const i = el("input", "at-field"); i.type = "text"; i.value = v || ""; i.placeholder = ph; return i; };
  const name = input(a.name, "test-writer");
  if (a.editing) name.disabled = true;
  const desc = input(a.description, _("Writes unit tests for changed code; doesn't change the application code"));
  const prompt = el("textarea", "at-field");
  prompt.rows = 6;
  prompt.value = a.prompt || "";
  prompt.placeholder = _("You are a meticulous test writer. Read the given files, write tests for the missing cases, run them and report briefly…");
  const tools = input((a.tools || []).join(", "), _("empty: all · e.g. read_file, grep, glob, list_dir, git"));
  const model = input(a.model, _("empty: the main agent · brain, fast or provider:model"));
  const steps = el("input", "at-field");
  steps.type = "number"; steps.min = 1; steps.max = 200; steps.value = a.max_steps || 40;
  steps.inputMode = "numeric";
  const where = el("select", "at-field");
  for (const [v, t] of [["user", _("In every project (~/.alice/agents)")], ["project", _("Only in this project (.alice/agents)")]]) {
    const o = el("option", "", t); o.value = v; where.appendChild(o);
  }
  where.value = a.where || "user";
  const err = el("p", "dmw-warn");
  err.hidden = true;
  const save = dmwBtn(a.editing ? _("Save") : _("Add"), "is-p is-sm", null, async () => {
    save.disabled = true;
    const r = await api("/api/agents/save", { name: name.value, description: desc.value, prompt: prompt.value,
      tools: tools.value.split(",").map((t) => t.trim()).filter(Boolean), model: model.value,
      max_steps: Number(steps.value) || 40, where: where.value });
    save.disabled = false;
    if (!r || !r.ok) { err.textContent = (r && r.error) || _("could not save"); err.hidden = false; return; }
    DMWA.editing = null;
    toast(r.note || _("saved"));
    DMWP.subs = await api("/api/subagents" + dmwOf()).catch(() => DMWP.subs);
    draw();
  });
  f.append(el("p", "dmw-form-t", a.editing ? _("Edit {name}", { name: a.name }) : _("A new agent")),
    field(_("Name"), name), field(_("When to use it"), desc), field(_("Instructions"), prompt), field(_("Tools"), tools),
    field(_("Model"), model), field(_("Most steps"), steps), field(_("Where"), where), err,
    dmwActs(save, dmwAct(_("Cancel"), () => { DMWA.editing = null; draw(); }, "is-quiet")));
  return f;
}
function dmwAgentsPage() {
  dmwDetail(_("Subagents"), () => {
    const subs = (DMWP.subs && DMWP.subs.subs) || [];
    const run = subs.filter((s) => s.status === "running").length;
    if (!subs.length) return _("When ALICE hands a job to a subagent (\"research this in the background\", \"review the three modules in parallel\") you watch it here: what it is doing and how far it got.");
    if (run === 1) return _("1 of the {n} agents this chat handed work to is working now. Stop it, or send a finished one a follow-up.", { n: subs.length });
    return run ? _("{run} of the {n} agents this chat handed work to are working now. Stop one, or send a finished one a follow-up.", { run, n: subs.length })
      : _("This chat handed work to {n} agents. Send a finished one a follow-up to go on where it stopped.", { n: subs.length });
  }, (body, draw) => {
    const subs = dmwRunFirst((DMWP.subs && DMWP.subs.subs) || []);
    if (subs.length) {
      const list = el("div", "dmw-list");
      for (const s of subs) list.appendChild(dmwAgent(s, draw));
      body.appendChild(dmwIn(list, 1));
    }
    const defs = (DMWP.subs && DMWP.subs.defs) || [];
    const box = el("div", "dmw-defs");
    if (DMWA.editing) box.appendChild(dmwAgentForm(DMWA.editing, draw));
    if (!defs.length && !DMWA.editing) {
      box.appendChild(el("p", "dmw-quiet", _("None yet. Give a role a name and instructions (a reviewer that only reads, a test writer) and ALICE calls it when a job fits. You can also ask for one in a chat: \"define a test-writer agent for me\".")));
    }
    if (defs.length) {
      const list = el("div", "dmw-list");
      for (const a of defs) {
        const d = el("article", "dmw-pr");
        const top = el("span", "dmw-item-top");
        top.append(el("span", "dmw-item-t", a.name), el("span", "dmw-word", a.where === "project" ? _("this project") : _("every project")));
        d.append(top);
        if (a.description) d.appendChild(el("span", "dmw-item-s", a.description));
        d.appendChild(el("span", "dmw-item-s", [_("tools: {tools}", { tools: (a.tools || []).length ? a.tools.join(", ") : _("all") }),
          _("model: {model}", { model: a.model || _("the main agent") }), _("{n} steps", { n: a.max_steps })].join(" · ")));
        d.appendChild(dmwActs(dmwAct(_("Edit"), () => { DMWA.editing = { ...a, editing: true }; draw(); }),
          dmwAct(_("Delete"), async () => {
            if (await confirmSheet(_("Delete the agent"), _("The definition of {name} will be deleted ({path}).", { name: a.name, path: a.path || "" }), _("Delete"), true)) {
              dmwAgAct("/api/agents/delete", { name: a.name }, draw);
            }
          }, "is-bad")));
        list.appendChild(d);
      }
      box.appendChild(list);
    }
    const sec = dmwSec(_("Custom agents"), box);
    sec.querySelector(".at-sec").appendChild(dmwAct(_("New agent"), () => { DMWA.editing = {}; draw(); }));
    body.appendChild(dmwIn(sec, 2));
  });
}

