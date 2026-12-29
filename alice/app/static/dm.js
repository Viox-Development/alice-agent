"use strict";
/* ALICE's phone screens (dm: the phone). m.html is their frame, m.js keeps all of the phone's logic (chat stream, calls,
   the computer, approvals, the Android bridge), and this file draws what it shows: ALICE = the conversation, Focus =
   approvals and the work she has on, Prism = what she makes (dm-create.js), Computer = the sessions and the computer; the
   drawer holds ALICE, Memory and the scenes, the avatar the account and the settings. parts.js has the pieces the desktop
   draws the same way. */

const DM = { main: "", drawer: false, tasks: null, tasksTab: "all", allSess: false };
// ALICE's own chat comes from the core (status.main): the same one on the computer and the phone
function dmSetMain(id, tell) {
  DM.main = id || "";
  return tell && DM.main ? api("/api/main", { id: DM.main }) : null;
}
const DM_ICON = { mic: "mic", send: "arrow-up", stop: "square-solid" };
function dmAgo(ts) { return ts ? rel(ts) : ""; }

/* ================================================================== the conversation and its message box */
// eslint-disable-next-line no-func-assign
buildChat = function () {
  const ta = $("#q"), go = $("#go"), plus = $("#plusBtn");
  plus.addEventListener("click", () => { haptic(); attachMenu(); });
  ta.addEventListener("input", () => { autosize(ta); updateComposer(); });
  ta.addEventListener("focus", () => document.body.classList.add("kb"));
  ta.addEventListener("blur", () => setTimeout(() => document.body.classList.remove("kb"), 120));
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(pointer: fine)").matches) { e.preventDefault(); send(); }
  });
  go.addEventListener("click", () => {
    haptic();
    if (S.busy && !ta.value.trim()) { api("/api/stop", { sid: S.sid }); return; }
    if (ta.value.trim() || S.images.length || S.files.length) send();
    else voiceSheet();
  });
  S.chatBuilt = true;
  drawChatHead();
  drawChips();
  updateComposer();
  wfLine();
  loadHistory();
};
// eslint-disable-next-line no-func-assign
updateComposer = function () {
  const go = $("#go"), ta = $("#q");
  if (!go) return;
  const has = !!(ta.value.trim() || S.images.length || S.files.length);
  const kind = S.busy && !has ? "stop" : has ? "send" : "mic";
  if (go.dataset.kind === kind) return;
  go.dataset.kind = kind;
  setIcon(go.querySelector("i"), DM_ICON[kind]);
  const name = kind === "stop" ? _("Stop") : kind === "send" ? _("Send") : _("Dictate");
  go.setAttribute("aria-label", name);
  go.title = name;
  go.classList.toggle("is-mic", kind === "mic");
};
// the chat's name lives in the drawer (ALICE or a scene); the head line keeps her portrait
// eslint-disable-next-line no-func-assign
drawChatHead = function () { dmDrawChannels(); };
// eslint-disable-next-line no-func-assign
emptyChat = function () {
  const e = el("div", "dm-empty");
  e.id = "chatEmpty";
  e.append(el("p", "dm-empty-hi", S.status.user ? _("Hi {name}. What shall we do?", { name: S.status.user }) : _("What shall we do?")));
  $("#msgs").appendChild(e);
};
// A message: yours a bubble at the end of the line, hers a quiet sheet (the same shapes as on the desktop)
function dmAgent() {
  const root = el("article", "lu-turn turn-ai dm-turn");
  const sheet = el("div", "lu-hers");
  const prose = el("div", "a dm-a");
  sheet.appendChild(prose);
  const flag = luIconBtn(REPORT_FLAG, _("Report this answer"), () => reportAnswer(prose.innerText));
  flag.classList.add("rp-flag");
  root.append(sheet, flag);
  return { root, prose };
}
const _dmAddNode = addNode;
// eslint-disable-next-line no-func-assign
addNode = function (n) {
  // m.js writes ALICE's replies into a bare div.a: put it on its sheet and hand back the box the text goes into
  if (n.classList && n.classList.contains("a")) {
    const { root, prose } = dmAgent();
    if (n.classList.contains("cursor")) prose.classList.add("cursor");
    _dmAddNode(root);
    return prose;
  }
  return _dmAddNode(n);
};
// eslint-disable-next-line no-func-assign
addUser = function (text, images, past) {
  const root = el("article", "lu-turn turn-user dm-turn");
  root.dataset.say = text || "";  // ALICE's reactions find their bubble by it
  const bubble = el("div", "lu-mine");
  bubble.setAttribute("aria-label", _("You") + ": " + (text || ""));
  if (images && images.length) {
    const th = el("div", "thumbs");
    for (const src of images) {
      const i = el("img");
      i.src = src.startsWith("data:") ? src : "data:image/png;base64," + src;
      th.appendChild(i);
    }
    bubble.appendChild(th);
  }
  if (past && past.n_images) {  // a message of an opened chat: the picture where it is still kept, else how many
    let gone = 0, line = null;
    const count = (n) => { if (n <= 0) return; if (line) line.remove(); line = luPictureCount(n); bubble.appendChild(line); };
    const shown = past.pictures ? past.pictures.n : 0;
    if (shown) bubble.appendChild(luPictures(S.sid, past.pictures, () => count(past.n_images - shown + ++gone)));
    count(past.n_images - shown);
  }
  if (text) bubble.appendChild(el("span", "lu-mine-t", text));
  root.appendChild(bubble);
  _dmAddNode(root);
  stick(true);
};
// What ALICE is doing, until her words come: the loader and a word under the last message, and the ring round her portrait
function dmDoing(text) {
  if (!S.chatBuilt) return;
  if (!typingEl) {
    typingEl = el("div", "lu-doing");
    typingEl.setAttribute("role", "status");
    typingEl.append(el("i", "lu-loader"), el("span"));
    _dmAddNode(typingEl);
  }
  const s = typingEl.lastElementChild;
  if (s.textContent !== text) s.textContent = text;
  if (typingEl !== $("#msgs").lastElementChild) $("#msgs").appendChild(typingEl);
  luFace("run", text);
}
// eslint-disable-next-line no-func-assign
showTyping = function (on) {
  if (on) { dmDoing(_("Working")); return; }
  if (typingEl) { typingEl.remove(); typingEl = null; }
};

/* ================================================================== the tab bar and the views */
const _dmShow = show;
// eslint-disable-next-line no-func-assign
show = function (tab) {
  dmDrawer(false);
  // a saved tab or a notification's #bell must not open a page this backend has nothing for
  if ((tab === "bell" && !AliceBackend.can("work")) || (tab === "proj" && !AliceBackend.can("projects"))) tab = "chat";
  _dmShow(tab);
  dmMarkTabs();
};
function dmMarkTabs() {
  for (const b of $$("#dmTabs [data-tab]")) {
    if (b.dataset.tab === S.tab) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
  $("#card").dataset.tab = S.tab;
}
for (const b of $$("#dmTabs [data-tab]")) b.addEventListener("click", () => { haptic(); show(b.dataset.tab); });
// eslint-disable-next-line no-func-assign
updateBellBadge = function () {
  const n = S.pending.size + S.taskAsks.length + S.projects.filter((p) => p.questions).length;
  const b = $("#bellBadge");
  b.hidden = !n;
  b.textContent = n;
  try { if (NATIVE && NATIVE.setBadge) NATIVE.setBadge(n); } catch (e) { /* yok */ }
};
// a page's head: its title and what stands beside it, then the page
function dmHead(v, title, right) {
  const hd = el("div", "dm-hd");
  hd.appendChild(el("h2", "dm-title", title));
  if (right) hd.appendChild(right);
  v.appendChild(hd);
  return hd;
}
function dmSeg(items, cur, pick) {
  const seg = el("div", "dm-seg");
  seg.setAttribute("role", "tablist");
  for (const [k, label, n] of items) {
    const o = el("button", "dm-seg-o" + (k === cur ? " on" : ""), label + (n ? " · " + n : ""));
    o.setAttribute("role", "tab");
    o.setAttribute("aria-selected", String(k === cur));
    o.addEventListener("click", () => { haptic(); pick(k); });
    seg.appendChild(o);
  }
  // picking a tab redraws the row, which starts scrolled to the left: on a narrow phone the picked tab (Waiting) was
  // off screen, so bring it back into view once the row is on the page
  requestAnimationFrame(() => {
    const on = seg.querySelector(".dm-seg-o.on");
    if (on && seg.scrollWidth > seg.clientWidth) on.scrollIntoView({ block: "nearest", inline: "nearest" });
  });
  return seg;
}
// markdown outside the chat (a task's answer, a suggestion, the brief) with the chat's prose look: without it lists
// lost their bullets, tables their lines, and a long code line pushed the whole page sideways
function dmProse(cls) {
  return el("div", cls + " dm-prose");
}
// One line of work: the state's tile, what it is, when it moved, what it says (parts.js luJob).
function dmRow(title, ago, lead, kind, line, go, bar) {
  const [icon, k] = LU_STATE[kind] || LU_STATE.idle;
  return luJob({ title: title || _("(untitled)"), when: ago || "", icon, k, says: [lead, line].filter(Boolean).join(" · "), bar, open: () => { haptic(); go(); } });
}
function dmSec(title, n, k) {
  const li = el("li", "lu-lot");
  if (k) li.dataset.k = k;
  const h = el("h3");
  h.append(el("span", "", title), el("small", "", String(n)));
  li.appendChild(h);
  return li;
}

/* ================================================================== Focus (the same lists as the desktop's)
   All = what waits for your reply and the work ALICE runs for you (each job of more than one answer runs in its own
   chat: that chat is a task), Suggested = ALICE's proposals (nothing starts until you start one), Scheduled = the
   jobs that run on a schedule. A big job ALICE runs with an agent team is a task too; its agents are rows in it. */
DM.tasksTab = DM.tasksTab || "all";
DM.work = { tasks: [], suggested: [] };
async function dmLoadTasks() {
  const [d, w] = await Promise.all([api("/api/tasks"), api("/api/work")]);
  if (d && d.tasks) DM.tasks = d;
  if (w && Array.isArray(w.tasks)) DM.work = w;
  if (S.tab === "bell" && !STACK.bell.length && !typingIn($("#v-bell"))) renderBell();
}
let dmWorkTimer = 0;
handlers.work = () => { clearTimeout(dmWorkTimer); dmWorkTimer = setTimeout(() => { dmLoadTasks(); if (S.tab === "proj" && !STACK.proj.length) dmLoadCreated(); }, 400); };
{
  const _busy = handlers.busy;
  handlers.busy = (ev) => { if (_busy) _busy(ev); handlers.work(); };
}
async function dmWorkAct(action, body, ok) {
  const r = await api("/api/work/action", Object.assign({ action }, body));
  if (!r || r.ok === false) { toast((r && r.error) || _("didn't work")); return null; }
  if (ok) toast(ok);
  await dmLoadTasks();
  return r;
}
// eslint-disable-next-line no-func-assign
renderBell = function () {
  const v = $("#v-bell");
  if (STACK.bell.length) return;
  if (!["all", "suggested", "scheduled", "pending"].includes(DM.tasksTab)) DM.tasksTab = "all";
  v.replaceChildren();
  dmHead(v, _("Focus"));
  const waiting = S.pending.size + S.taskAsks.length + S.projects.filter((p) => p.questions).length;  // as on the badge
  const sugg = (DM.work.suggested || []).length;
  v.appendChild(dmSeg([["all", _("All")], ["suggested", _("Suggested"), sugg], ["scheduled", _("Scheduled")], ["pending", _("Waiting"), waiting]],
    DM.tasksTab, (k) => { DM.tasksTab = k; renderBell(); }));
  const body = el("div", "scroll dm-scroll");
  v.appendChild(body);
  if (DM.tasksTab === "pending") { S.notifTab = "pending"; drawPending(body); return; }
  const ul = el("ul", "lu-jobs dm-list");
  body.appendChild(ul);
  const none = (t) => body.appendChild(el("p", "dm-none", t));
  if (DM.tasksTab === "suggested") {
    const rows = DM.work.suggested || [];
    if (!rows.length) return none(_("No suggestions. ALICE adds jobs she could do for you here as she finds them."));
    ul.appendChild(dmSec(_("Suggested"), rows.length, "violet"));
    for (const g of rows) ul.appendChild(dmRow(g.title, luShort(g.ts), "", "idea", g.why || "", () => dmSuggestPage(g)));
    return;
  }
  if (DM.tasksTab === "scheduled") {
    const tasks = (DM.tasks && DM.tasks.tasks) || [];
    if (!tasks.length) return none(DM.tasks ? _("No scheduled tasks.") : "…");
    const on = tasks.filter((x) => x.enabled !== false), off = tasks.filter((x) => x.enabled === false);
    for (const [title, part, k] of [[_("Scheduled"), on, "blue"], [_("Not running"), off, "gray"]]) {
      if (!part.length) continue;
      ul.appendChild(dmSec(title, part.length, k));
      for (const x of part) {
        const kind = x.running ? "run" : x.last_error ? "err" : x.enabled === false ? "off" : x.last_result ? "ready" : "timed";
        const lead = x.running ? _("Working") : x.last_error ? _("Error") : x.enabled === false ? _("Off") : x.when || "";
        ul.appendChild(dmRow(x.name, luShort(x.last_run || x.updated), lead, kind, x.last_error || x.last_result || x.responsibility || "", () => dmTaskPage(x)));
      }
    }
    return;
  }
  // All: what waits for you, what ALICE is working on, what is ready to look at, what is over
  const needs = [], run = [], ready = [], rest = [];
  const lot = { needs, err: needs, run, wait: run, ready };
  for (const p of S.pending.values()) {
    needs.push(dmRow(p.kind === "choice" ? p.question : (PERM_TEXT[p.name] || _("Asks for permission")) + " " + (p.summary || ""), luShort(p.at),
      _("Needs your reply"), "needs", "", () => { DM.tasksTab = "pending"; renderBell(); }));
  }
  for (const a of S.taskAsks) needs.push(dmRow(a.title, luShort(a.ts), _("Needs your reply"), "needs", a.task || "", () => { DM.tasksTab = "pending"; renderBell(); }));
  for (const w of DM.work.tasks || []) {
    const st = wvTaskState(w);
    const kind = { needs: "needs", run: "run", wait: "wait", held: "wait", stopped: "err", unknown: "err", paused: "off" }[st] || "ready";
    const [done, all] = (kind === "run" && w.plan) || [];
    (lot[kind] || rest).push(dmRow(w.title, luShort(w.updated), "", kind, luSays({ work: w, meta: [wvStateLabel(st), wvTaskLine(w, dmAgo)] }),
      () => dmWorkPage(w), all > 1 && all <= 12 ? [done, all] : null));
  }
  for (const p of S.projects || []) {
    const kind = p.questions ? "needs" : p.status === "failed" ? "err" : p.status === "done" ? "ready" : p.active ? "run" : "off";
    (lot[kind] || rest).push(dmRow(p.title, luShort(p.updated), kind === "err" ? _("Error") : kind === "off" ? _("Stopped") : "", kind,
      wvTeamLine(p.members), () => dmTeamPage(p)));
  }
  for (const [title, k, rows] of [[_("Waiting for you"), "orange", needs], [_("Working"), "blue", run], [_("Ready for you to look at"), "green", ready], [_("Finished or stopped"), "gray", rest]]) {
    if (rows.length) ul.append(dmSec(title, rows.length, k), ...rows);
  }
  if (!ul.children.length) none(DM.tasks ? _("No tasks yet. Give ALICE a job; work that takes more than one answer shows up here.") : "…");
};
// the tasks marked done, newest first; each opens its page, where "Mark as not done" brings it back
function dmArchived() {
  dmDrawer(false);
  show("bell");
  popAll("bell");
  push("bell", _("Archived"), (body, entry) => {
    const draw = async () => {
      const w = await api("/api/work?archived=1");
      const rows = ((w && w.tasks) || []).filter((t) => t.state === "done")
        .sort((a, b) => (b.archived || b.updated || 0) - (a.archived || a.updated || 0));
      body.replaceChildren();
      if (!rows.length) { body.appendChild(el("p", "dm-none", _("Nothing archived yet. Tasks you mark as done show up here."))); return; }
      const ul = el("ul", "lu-jobs dm-list");
      for (const t of rows) ul.appendChild(dmRow(t.title, luShort(t.archived || t.updated), "", "done", t.summary || "", () => dmWorkPage(t)));
      body.appendChild(ul);
    };
    entry.refresh = draw;
    draw();
  }, _("Focus"));
}
// the computer's events (what the core noticed while it ran), newest day first; it used to set a Tasks tab that
// doesn't exist, so the Tasks list opened with no tab picked and the events never showed
function dmActivity() {
  dmDrawer(false);
  show("bell");
  popAll("bell");
  push("bell", _("Activity"), (body, entry) => {
    entry.refresh = () => drawEvents(body, false);
    drawEvents(body, false);
  }, _("Focus"));
}
/* A task's, a suggestion's, a scheduled task's and a team's pages, and This chat, are in dm-work.js (#1094).
   Prism is in dm-create.js. */

/* ================================================================== the disc: the computer, then the sessions
   The disc used to open one long column with everything in it: the sessions, this chat's settings, then the computer's
   screen, numbers, windows, typing box and power buttons. It has two parts now, picked at the top like Tasks' tabs:
   Computer (the live screen, quick actions under it, the numbers, typing and the open windows) and Sessions (a new
   session, this chat's settings as rows, the earlier sessions). m.js still builds and refreshes the computer's pieces
   by their ids; this only places and styles them. The part last picked opens again. */
// On the web the sessions come first: the computer's part waits for ALICE on a computer.
DM.pcSeg = ALICE_WEB || !AliceBackend.can("remote/status") ? "sess" : (() => { try { return localStorage.getItem("alice.pcSeg") === "sess" ? "sess" : "pc"; } catch (e) { return "pc"; } })();
// the quick actions' icons, in m.js's order of the power buttons: lock, sleep, HUD, shut down
const DM_PC_QUICK = ['<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>', "moon",
  '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>', '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/>'];
function dmPcSec(title, right) {
  const h = el("div", "dm-pc-sec");
  h.appendChild(el("h3", "", title));
  if (right) h.appendChild(right);
  return h;
}
const _dmRenderPc = renderPc;
// eslint-disable-next-line no-func-assign
renderPc = function () {
  if (STACK.pc.length) return;
  if (!AliceBackend.can("remote/status")) { dmSessionsOnly(); return; }  // no computer behind this backend
  _dmRenderPc();
  const v = $("#v-pc"), body = $("#pcBody");
  const hd = v.querySelector(":scope > .hd");
  if (hd) hd.remove();
  // the head: the computer's name (refreshPc keeps it current) and the close button, then the two parts
  const head = el("div", "dm-hd");
  const name = el("h2", "dm-title", pcHost());
  name.id = "pcName";
  const x = el("button", "dm-x");
  x.setAttribute("aria-label", _("Close"));
  x.appendChild(svg("x"));
  x.addEventListener("click", () => show("chat"));
  head.append(name, x);
  const keys = ["pc", "sess"];
  const seg = dmSeg([["pc", _("Computer")], ["sess", _("Sessions")]], DM.pcSeg, dmPcPick);
  seg.id = "dmPcSeg";
  [...seg.children].forEach((o, i) => { o.dataset.k = keys[i]; });
  v.prepend(head, seg);

  // Computer: m.js's pieces, in the order they are used
  const pick = (s) => body.querySelector(s);
  const power = pick(".power"), cmd = pick(".cmd"), mode = $("#pcMode");
  // the power buttons become icon tiles right under the screen; shutting down still asks first (m.js)
  power.className = "dm-pc-quick";
  [...power.children].forEach((b, i) => {
    const label = b.textContent;
    b.replaceChildren(svg(DM_PC_QUICK[i] || "bolt"), el("span", "", label));
    b.setAttribute("aria-label", label);
  });
  const pc = el("div", "dm-pane");
  pc.id = "dmPanePc";
  pc.append(dmLiveCard(), $("#shutBanner"), $("#hero"), power, dmPcSec(_("Status"), mode), $("#tele"), $("#nowp"), cmd, $("#cmdActs"), $("#wins"));
  pcOnly(pc, "screen");

  const sess = dmSessPane();
  body.replaceChildren(pc, sess);
  dmPcShow(DM.pcSeg);
  dmDrawSessions();
  drawChips();
};
// Sessions: a new one, this chat's settings, the earlier ones
function dmSessPane() {
  const sess = el("div", "dm-pane");
  sess.id = "dmPaneSess";
  const nw = el("button", "dm-new");
  nw.append(svg("plus"), el("span", "", _("New session")));
  nw.addEventListener("click", async () => { haptic(); await newChat(); show("chat"); });
  // the chat's settings (permission mode, model, effort): here, not over the chat box, so the chat stays lean
  // and the controls stay on their own screen (#983)
  const set = el("div", "dm-group");
  set.id = "dmChips";
  const box = el("div");
  box.id = "dmSess";
  sess.append(nw, dmPcSec(_("This chat")), set, box);
  return sess;
}
// Where the page has no computer to show (the cloud), the Computer tab is only the sessions.
function dmSessionsOnly() {
  const v = $("#v-pc"), body = el("div", "scroll"), sess = dmSessPane();
  body.id = "pcBody";
  body.appendChild(sess);
  const x = el("button", "dm-x");
  x.setAttribute("aria-label", _("Close"));
  x.appendChild(svg("x"));
  x.addEventListener("click", () => show("chat"));
  v.replaceChildren();
  dmHead(v, _("Sessions"), x);
  v.appendChild(body);
  dmDrawSessions();
  drawChips();
}
/* ALICE Live on the phone (#1538): what ALICE is doing on the computer right now, Stop from the phone, and a job to
   start there in one of the four ways she works. It reads /api/live/state every two seconds while the Computer part is
   open, and talks to ALICE Live's own chat on the computer (alice-live, the one the bar shows, #1546), never to the
   phone's own chat or the computer's front chat. */
const DM_LIVE_MODES = [["drive", "blue", () => _("Drive")], ["guide", "aqua", () => _("Guide")],
  ["dry_run", "yellow", () => _("Preview mode")], ["background", "violet", () => _("Background")]];
const DM_LIVE = { st: null, mode: "drive", timer: 0 };
const DM_LIVE_ICONS = {
  drive: '<path d="M4.04 4.69a.5.5 0 0 1 .65-.65l16 6.5a.5.5 0 0 1-.06.95l-6.13 1.58a2 2 0 0 0-1.43 1.43l-1.58 6.13a.5.5 0 0 1-.95.06z"/>',
  guide: '<path d="M12 13v8"/><path d="M12 3v3"/><path d="M18 6a2 2 0 0 1 1.39.56l2.3 2.22a1 1 0 0 1 0 1.44l-2.3 2.22A2 2 0 0 1 18 13H6a2 2 0 0 1-1.39-.56l-2.3-2.22a1 1 0 0 1 0-1.44l2.3-2.22A2 2 0 0 1 6 6z"/>',
  dry_run: '<path d="M2.06 12.35a1 1 0 0 1 0-.7 10.75 10.75 0 0 1 19.88 0 1 1 0 0 1 0 .7 10.75 10.75 0 0 1-19.88 0"/><circle cx="12" cy="12" r="3"/>',
  background: '<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z"/><path d="m2 12 8.58 3.91a2 2 0 0 0 1.66 0L21 12"/><path d="m2 17 8.58 3.91a2 2 0 0 0 1.66 0L21 17"/>',
};
function dmLiveIcon(paths, cls) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("class", "at-i" + (cls ? " " + cls : ""));
  s.innerHTML = paths;
  return s;
}
function dmLiveCard() {
  const card = el("section", "dm-live");
  card.id = "dmLive";
  card.dataset.tint = "blue";
  const head = el("div", "dm-live-hd");
  const ic = el("span", "at-ic");
  ic.appendChild(dmLiveIcon('<path d="M4.04 4.69a.5.5 0 0 1 .65-.65l16 6.5a.5.5 0 0 1-.06.95l-6.13 1.58a2 2 0 0 0-1.43 1.43l-1.58 6.13a.5.5 0 0 1-.95.06z"/>'));
  const t = el("span", "dm-live-t");
  t.append(el("b", "", "ALICE Live"), el("small", "dm-live-st", _("Ready")));
  const chip = el("span", "at-chip dm-live-chip");
  head.append(ic, t, chip);
  const step = el("p", "dm-live-step");
  step.hidden = true;
  const stop = el("button", "at-btn is-d dm-live-stop");
  stop.append(dmLiveIcon('<rect x="6" y="6" width="12" height="12" rx="2"/>'), el("span", "", _("Stop")));
  stop.hidden = true;
  stop.addEventListener("click", async () => {
    haptic();
    stop.disabled = true;
    const r = await api("/api/stop", { sid: (DM_LIVE.st && DM_LIVE.st.sid) || "alice-live" });  // Live's own chat
    stop.disabled = false;
    toast(r && r.ok ? _("Stopped") : (r && r.error) || _("could not reach the computer"));
    dmLiveRefresh();
  });
  // a job to start on the computer: the way ALICE works, then what to do
  const start = el("div", "dm-live-start");
  // the four ways, two by two: each its icon and its name in its tint, so no name is cut on a narrow phone
  const seg = el("div", "dm-live-modes");
  seg.setAttribute("role", "radiogroup");
  seg.setAttribute("aria-label", _("How ALICE works"));
  for (const [k, tint, name] of DM_LIVE_MODES) {
    const o = el("button", "dm-live-mode");
    o.type = "button";
    o.setAttribute("role", "radio");
    o.dataset.k = k;
    o.dataset.tint = tint;
    o.append(dmLiveIcon(DM_LIVE_ICONS[k]), el("span", "", name()));
    o.addEventListener("click", () => dmLiveMode(k));
    seg.appendChild(o);
  }
  const note = el("p", "at-note dm-live-note");
  const form = el("form", "dm-live-form");
  const f = el("input", "at-field");
  f.placeholder = _("Tell ALICE what to do");
  f.setAttribute("aria-label", _("What should ALICE do on the computer?"));
  const go = el("button", "dm-live-go");
  go.type = "submit";
  go.setAttribute("aria-label", _("Start"));
  go.appendChild(dmLiveIcon('<path d="M12 19V5"/><path d="m5 12 7-7 7 7"/>'));
  form.append(f, go);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = f.value.trim();
    if (!text) return;
    haptic();
    go.disabled = true;
    const m = await api("/api/live/mode", { mode: DM_LIVE.mode });
    const sid = (DM_LIVE.st && DM_LIVE.st.sid) || "alice-live";
    const r = m && m.ok === false ? m : await api("/api/send", { text, sid });  // Live's own chat (#1546)
    go.disabled = false;
    if (!r || r.ok === false) { toast((r && r.error) ? dmLiveWhy(r.error) : _("could not reach the computer")); return; }
    f.value = "";
    toast(_("Sent to the computer"));
    dmLiveRefresh();
  });
  start.append(seg, note, form);
  card.append(head, step, stop, start);
  dmLiveRefresh();
  return card;
}
function dmLiveWhy(err) {
  return err === "drive_off" ? _("Turned off in Settings > Computer control.")
    : err === "background_off" ? _("Turn on Background actions in Settings > Computer control.") : String(err);
}
function dmLiveMode(k) {
  const st = DM_LIVE.st || {};
  if (st.allowed && st.allowed[k] === false) { toast(dmLiveWhy(k === "drive" ? "drive_off" : "background_off")); return; }
  DM_LIVE.mode = k;
  dmLiveDraw();
}
function dmLiveDraw() {
  const card = $("#dmLive");
  if (!card) return;
  const st = DM_LIVE.st || {};
  const mode = DM_LIVE_MODES.find((m) => m[0] === DM_LIVE.mode) || DM_LIVE_MODES[0];
  const busy = !!st.busy, taken = !!st.taken;
  const phase = !st.mode ? "off" : taken ? "taken" : busy ? "working" : "idle";
  card.dataset.phase = phase;
  const running = DM_LIVE_MODES.find((m) => m[0] === st.mode) || mode;
  card.dataset.tint = taken ? "green" : busy ? running[1] : mode[1];
  card.querySelector(".dm-live-st").textContent = phase === "off" ? _("could not reach the computer")
    : taken ? (st.paused ? _("You have control, I'll go on when you let go") : _("You have control"))
    : busy ? _("Working on the computer") : ALICE_WEB ? _("On your computer") : _("Ready");
  const chip = card.querySelector(".dm-live-chip");
  chip.textContent = running[2]();
  chip.hidden = !busy;
  const step = card.querySelector(".dm-live-step");
  step.textContent = st.step || "";
  step.hidden = !busy || !st.step;
  card.querySelector(".dm-live-stop").hidden = !busy;
  card.querySelector(".dm-live-start").hidden = busy || phase === "off";
  for (const o of card.querySelectorAll(".dm-live-mode")) {
    o.setAttribute("aria-checked", String(o.dataset.k === DM_LIVE.mode));
    // a way that is off stays tappable: the tap says where to turn it on
    o.setAttribute("aria-disabled", String(!!(st.allowed && st.allowed[o.dataset.k] === false)));
  }
  card.querySelector(".dm-live-note").textContent = {
    drive: _("ALICE clicks and types for you. Esc twice stops her."),
    guide: _("ALICE only shows you the way. She never clicks or types."),
    dry_run: _("ALICE plans the steps and shows them. Nothing runs until you say so."),
    background: _("ALICE works out of sight, without taking your screen or pointer."),
  }[DM_LIVE.mode];
}
async function dmLiveRefresh() {
  clearTimeout(DM_LIVE.timer);
  if (ALICE_WEB) { DM_LIVE.st = { mode: DM_LIVE.mode }; dmLiveDraw(); return; }  // it runs on a computer only
  const r = await api("/api/live/state");
  const first = !DM_LIVE.st;
  DM_LIVE.st = r && r.ok ? r : {};
  if (first && DM_LIVE.st.mode) DM_LIVE.mode = DM_LIVE.st.mode;  // start from the way the computer's bar is set
  dmLiveDraw();
  const pane = $("#dmPanePc");
  if (pane && !pane.hidden && S.tab === "pc") DM_LIVE.timer = setTimeout(dmLiveRefresh, 2000);
}
window.DM_LIVE = DM_LIVE;  // scripts/ui_shots.mjs draws its states
window.dmLiveDraw = dmLiveDraw;

function dmPcPick(k) {
  if (k === DM.pcSeg) return;
  DM.pcSeg = k;
  try { localStorage.setItem("alice.pcSeg", k); } catch (e) { /* yok */ }
  dmPcShow(k);
}
function dmPcShow(k) {
  for (const o of $$("#dmPcSeg [data-k]")) {
    const on = o.dataset.k === k;
    o.classList.toggle("on", on);
    o.setAttribute("aria-selected", String(on));
  }
  const pc = $("#dmPanePc"), sess = $("#dmPaneSess");
  if (!pc || !sess) return;
  pc.hidden = k !== "pc";
  sess.hidden = k !== "sess";
  // the part that opens rises in, its blocks one after the other (CSS: .dm-pane-in, off for reduced motion)
  const cur = k === "pc" ? pc : sess;
  [...cur.children].forEach((c, i) => c.style.setProperty("--i", String(Math.min(i, 8))));
  cur.classList.remove("dm-pane-in");
  void cur.offsetWidth;
  cur.classList.add("dm-pane-in");
  const body = $("#pcBody");
  if (body) body.scrollTop = 0;
  if (k === "pc") { grabShot(); dmLiveRefresh(); }
}
const _dmGrabShot = grabShot;
// eslint-disable-next-line no-func-assign
grabShot = function (target) {
  // m.js fetches the screen every few seconds while the disc is open; not while Sessions hides it (the full-size
  // viewer passes its own image and keeps going)
  if (!target && S.tab === "pc" && DM.pcSeg === "sess") return Promise.resolve(false);
  return _dmGrabShot(target);
};
const _dmDrawChips = drawChips;
// eslint-disable-next-line no-func-assign
drawChips = function () {
  const chips = $("#chips");
  _dmDrawChips();
  const kept = $("#dmChips");
  if (kept) {
    // m.js's pills (permission mode, model, effort) as setting rows: a name, the current value, a chevron. They keep
    // their own handlers, which open the same sheets as before.
    const names = AliceBackend.kind === "cloud" ? [_("Model")] : [_("Permission mode"), _("Model"), _("Effort")];
    const rows = [...chips.children].map((c, i) => {
      const value = c.textContent, icon = c.querySelector("svg");
      c.className = "dm-set-row" + (c.classList.contains("warn") ? " warn" : "");
      c.replaceChildren(...[icon, el("span", "dm-set-l", names[i] || ""), el("span", "dm-set-v", value), svg("chev", "chev")].filter(Boolean));
      c.setAttribute("aria-label", (names[i] ? names[i] + ": " : "") + value);
      return c;
    });
    kept.replaceChildren(...rows);
  }
  chips.replaceChildren();
  dmCloudLine();
  dmMovedLine();
};
// A chat that went on elsewhere (#1055) can only be read: one line says where, and the message box is gone.
function dmMovedLine() {
  const to = S.status.moved_to;
  document.body.classList.toggle("chat-moved", !!to);
  let l = $("#movedLine");
  if (!to) { if (l) l.remove(); return; }
  if (!l) {
    l = el("div");
    l.id = "movedLine";
    l.setAttribute("role", "status");
    $("#chips").before(l);
  }
  const cloud = to.host === "cloud";
  l.replaceChildren(atIc(cloud ? "cloud" : "laptop"), el("span", "", cloud ? _("This chat continues in the cloud. Here it can only be read.")
    : _("This chat continues on {name}. Here it can only be read.", { name: to.name || _("your computer") })));
}
/* Over the composer while the phone chats with the account's cloud: where the chat runs, and what it still needs (the
   desktop says the same, cloud.js). A PC's chat has no such line. */
function dmCloudLine() {
  if (AliceBackend.kind !== "cloud") return;
  let l = $("#cloudLine");
  if (!l) {
    l = el("div");
    l.id = "cloudLine";
    l.setAttribute("role", "status");
    $("#chips").before(l);
  }
  const none = S.status.model_ready === false, model = !none && S.status.model_menu ? prettyModel(S.status.model) : "", key = none ? "none" : "ok " + model;
  if (l.dataset.state === key) return;
  l.dataset.state = key;
  l.replaceChildren(atIc("cloud"), el("span", "", none ? _("ALICE in the cloud has no model yet. On your computer, open Cloud in ALICE and press Choose.") : _("Also with your PC off")));
  if (!model) return;
  const b = btn("dm-cloud-model", null, modelSheet);
  b.append(el("span", "", model), svg("chev", "chev"));
  b.setAttribute("aria-label", _("Model") + ": " + model);
  l.append(b);
}
function dmDrawSessions() {
  const box = $("#dmSess");
  if (!box) return;
  box.replaceChildren();
  // Sessions = the chats you opened yourself; ALICE's task chats are in Tasks
  const rows = (S.sessions || []).filter((s) => !s.channel && !s.task && !s.main && s.id !== DM.main);
  if (!rows.length) return;
  box.appendChild(dmPcSec(_("Earlier")));
  const list = el("div", "dm-group");
  const shown = DM.allSess ? rows : rows.slice(0, 6);
  for (const s of shown) {
    const r = el("button", "dm-srow" + (s.id === S.sid ? " on" : ""));
    const t = el("span", "dm-srow-t");
    t.append(el("b", "", (s.pinned ? "• " : "") + (s.title || _("(empty)"))),
      el("small", "", [rel(s.updated), (s.cwd || "").split(/[\\/]/).pop()].filter(Boolean).join(" · ")));
    r.append(t, svg("chev", "chev"));
    r.addEventListener("click", () => { haptic(); dmResume(s.id); });
    r.addEventListener("contextmenu", (e) => { e.preventDefault(); sessionMenu(s); });
    let tm = null;
    r.addEventListener("touchstart", () => { tm = setTimeout(() => { haptic(20); sessionMenu(s); }, 550); }, { passive: true });
    r.addEventListener("touchend", () => clearTimeout(tm));
    r.addEventListener("touchmove", () => clearTimeout(tm), { passive: true });
    list.appendChild(r);
  }
  box.appendChild(list);
  if (rows.length > shown.length) {
    const all = el("button", "dm-all", _("Show all ({n})", { n: rows.length }));
    all.addEventListener("click", () => { DM.allSess = true; dmDrawSessions(); });
    box.appendChild(all);
  }
}
async function dmResume(id) {
  dmDrawer(false);
  if (id === S.sid) { show("chat"); return; }
  const r = await api("/api/resume", { id, detached: true });
  if (!r || r.ok === false) { toast((r && r.error) || _("could not open")); return; }
  setSid(r.sid);
  applyStatus(r);
  show("chat");
  loadHistory();
  dmDrawChannels();
}
const _dmLoadSessions = loadSessions;
// eslint-disable-next-line no-func-assign
loadSessions = async function () {
  await _dmLoadSessions();
  if (!DM.main && S.sid && !S.status.main) dmSetMain(S.sid, true);
  dmDrawSessions();
  dmDrawChannels();
};

/* ================================================================== the drawer: ALICE, Memory and the scenes */
// The page slides aside and shows what lies under it (dm.css .dm-stage.is-open); a tap on the page closes it again.
function dmDrawer(open) {
  if (DM.drawer === open) return;
  DM.drawer = open;
  $("#stage").classList.toggle("is-open", open);
  $("#drawer").inert = !open;
  $("#drawerBtn").setAttribute("aria-expanded", String(open));
  if (open) dmDrawChannels();
}
$("#drawerBtn").addEventListener("click", (e) => { e.stopPropagation(); haptic(); dmDrawer(!DM.drawer); });
$("#card").addEventListener("click", (e) => { if (DM.drawer) { e.stopPropagation(); e.preventDefault(); dmDrawer(false); } }, true);
function dmChannels() { return (S.sessions || []).filter((x) => x.channel).sort((a, b) => (b.updated || 0) - (a.updated || 0)); }
function dmDrawChannels() {
  const ul = $("#chList");
  if (!ul) return;
  ul.replaceChildren();
  const cur = dmChannels().find((c) => c.id === S.sid);
  for (const c of dmChannels()) {
    const li = el("li");
    const b = el("button", "dm-door");
    b.type = "button";
    b.dataset.chan = c.id;
    b.append(luSceneTile(c.channel.tint), el("span", "lu-cut", c.title || _("(untitled)")));
    if (cur && cur.id === c.id) b.setAttribute("aria-current", "page");
    b.addEventListener("click", () => { haptic(); dmResume(c.id); });
    li.appendChild(b);
    ul.appendChild(li);
  }
  const main = $("#chMain");
  if (!cur && S.sid && S.sid === DM.main && S.tab !== "mem") main.setAttribute("aria-current", "page"); else main.removeAttribute("aria-current");
}
async function dmEverything() {
  dmDrawer(false);
  if (DM.main && DM.main !== S.sid) {
    const r = await api("/api/resume", { id: DM.main, detached: true });
    if (r && r.ok !== false && r.sid) { setSid(r.sid); applyStatus(r); show("chat"); loadHistory(); dmDrawChannels(); return; }
  }
  if (!DM.main || DM.main !== S.sid) { await _dmNewChat(); dmSetMain(S.sid, true); }
  show("chat");
  dmDrawChannels();
}
$("#chMain").addEventListener("click", (e) => { e.preventDefault(); haptic(); dmEverything(); });
$("#chNew").addEventListener("click", () => { haptic(); dmChannelSheet(); });
// Archived = the tasks marked done, on their own page over Tasks (it opened Sessions and the computer, #986)
$("#chArchived").addEventListener("click", () => { haptic(); dmArchived(); });
function dmChannelSheet() {
  dmDrawer(false);
  let name, purpose;
  openSheet((c) => {
    c.append(el("h3", "", _("New scene")), el("p", "sub", _("A place to talk about one topic. Your main chat stays as it is.")));
    name = el("input", "field");
    name.placeholder = _("Q4 planning");
    purpose = el("input", "field");
    purpose.placeholder = _("Goals, budget and who does what");
    const row = el("div", "btns");
    const ok = btn("btn p", _("Create"), async () => {
      const n = name.value.trim();
      if (!n) return;
      closeSheet();
      const r = await api("/api/channel", { name: n, purpose: purpose.value.trim(), tint: "heather", detached: true });
      if (!r || !r.ok) return toast((r && r.error) || _("Could not save the scene"));
      if (r.sid || r.session) { setSid(r.sid || r.session); applyStatus(r); }
      show("chat");
      loadHistory();
      loadSessions();
    });
    row.append(btn("btn", _("Cancel"), () => closeSheet()), ok);
    c.append(name, purpose, row);
    setTimeout(() => name.focus(), 50);
  });
}
// /new in ALICE's own chat gives it a fresh start (/clear empties it in place and needs nothing here). The computer is told: its next status named the old
// chat as main, and the phone went back to it.
const _dmNewChat = newChat;
// eslint-disable-next-line no-func-assign
newChat = async function () {
  const wasMain = !DM.main || S.sid === DM.main;
  const ok = await _dmNewChat();
  if (ok && wasMain && S.sid) await dmSetMain(S.sid, true);
  dmDrawChannels();
  return ok;
};

/* ================================================================== the head line: her portrait calls ALICE; more and the account */
$("#faceBtn").addEventListener("click", () => { haptic(); startCall(); });
$("#plugBtn").addEventListener("click", () => { haptic(); show("more"); });
$("#acctBtn").addEventListener("click", () => { haptic(); dmAccount(); });
function dmAccount() {
  openSheet((c) => {
    c.classList.add("dm-acct");
    const r = S.remote || {};
    c.appendChild(el("p", "dm-acct-who", ["ALICE", ALICE_WEB ? webWho() : r.host || "", S.online ? _("connected") : _("not connected")].filter(Boolean).join(" · ")));
    const item = (icon, label, go) => {
      const b = el("button", "dm-mi");
      b.append(svg(icon), el("span", "", label));
      b.addEventListener("click", () => { haptic(); closeSheet(); go(); });
      c.appendChild(b);
    };
    item("gear", _("Settings"), () => show("more"));
    if (dmNativeHas("account")) item("cloud", _("Account and cloud"), () => NATIVE.account());
    else if (ALICE_WEB) item("cloud", _("Account and cloud"), () => { show("more"); popAll("more"); openWebAccount(); });
    item("moon", _("Appearance"), themeSheet);
    if (AliceBackend.can("remote/status")) item("hist", _("Activity"), dmActivity);
    if (AliceBackend.can("automations")) item("bolt", _("Automations"), () => { show("more"); openAutomations(); });
    if (AliceBackend.can("assistant")) item("heart", _("Health"), () => { show("more"); openHealth(); });
    if (/Android/i.test(navigator.userAgent) && !(NATIVE && NATIVE.versionCode)) {
      item("dl", _("Install the Android app"), () => { if (ALICE_WEB) openAddress(APP_DOWNLOAD); else location.href = APP_DOWNLOAD; });  // GitHub's latest release
    }
    c.appendChild(el("hr", "dm-mi-sep"));
    if (AliceBackend.can("call/start")) item("phone", _("Call ALICE"), () => startCall());
    item("plus", _("New chat"), async () => { await newChat(); show("chat"); });
    if (ALICE_WEB) item("out", _("Sign out"), () => webSignOut());
  });
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && DM.drawer) dmDrawer(false); });
/* A control whose operation the backend doesn't have is not shown (backend.js can): each would end in "Not available in
   the cloud yet", or open a page that stays empty. */
(function dmHideUnsupported() {
  const hide = (sel) => { const n = $(sel); if (n) n.hidden = true; };
  if (!AliceBackend.can("call/start")) {  // her portrait stays, as the state she is in; it just isn't a button to call
    const face = $("#faceBtn");
    face.disabled = true;
    for (const a of ["title", "data-i18n-attr"]) face.removeAttribute(a);
    face.setAttribute("aria-label", "ALICE");
  }
  if (!AliceBackend.can("work")) hide('#dmTabs [data-tab="bell"]');
  if (!AliceBackend.can("projects")) hide('#dmTabs [data-tab="proj"]');
  if (!AliceBackend.can("remote/status")) {
    const b = $("#pcBtn"), label = $("#pcBtn b");
    label.removeAttribute("data-i18n");
    label.textContent = _("Sessions");
    b.removeAttribute("data-i18n-attr");
    b.title = _("Sessions");
  }
  // whole list items: the buttons' own display rule would win over hidden
  if (!AliceBackend.can("kasa/tree")) { const n = $("#chMemory"); if (n) n.parentElement.hidden = true; }
  if (!AliceBackend.can("channel")) { hide("#drawer .dm-drawer-h"); hide("#chList"); $("#chNew").parentElement.hidden = true; }
  if (!AliceBackend.can("work")) $("#chArchived").parentElement.hidden = true;
})();
setInterval(() => { if (!document.hidden && S.tab === "bell") dmLoadTasks(); }, 20000);
dmLoadTasks();
dmMarkTabs();
// m.js's tab table holds the functions it had at load time: point it at the ones here
RENDER.proj = () => renderProjects();
RENDER.bell = () => renderBell();

/* ================================================================== while she works
   "Thinking" while the model thinks (m.js never listened to it), a tool's own words while it runs; her portrait goes quiet
   when the turn ends. Each new word of the answer fades in (parts.js luRevealWords). */
handlers.thinking = () => { if (S.chatBuilt && !S.cur) dmDoing(_("Thinking")); };
{
  const _tool = handlers.tool_start;
  handlers.tool_start = (ev) => {
    _tool(ev);
    const now = [...$$("#msgs .step b")].pop();
    if (now) luFace("run", now.textContent);
  };
  const _busy = handlers.busy;
  handlers.busy = (ev) => { _busy(ev); if (!S.busy) luFace("idle", ""); };
}
// m.js draws the streaming reply at most once a frame (renderCur): fade in the new words after each draw
const _dmRenderCur = renderCur;
// eslint-disable-next-line no-func-assign
renderCur = function (c) {
  _dmRenderCur(c);
  if (S.cur !== c) return;
  if (!c.born) c.born = new Map();
  luRevealWords(c.el, c.born);
};
const _dmStreamEnd = handlers.stream_end;
handlers.stream_end = (ev) => {
  const c = S.cur;
  _dmStreamEnd(ev);
  if (c && c.born && c.el.isConnected) luRevealWords(c.el, c.born);
};
// a message you send rises into place
const _dmUser = handlers.user;
handlers.user = (ev) => {
  const before = $("#msgs").lastElementChild;
  _dmUser(ev);
  const row = $("#msgs").lastElementChild;
  if (row && row !== before && row.classList.contains("turn-user")) row.classList.add("at-in");
};

/* ================================================================== files ALICE sends (send_file)
   The phone can't open the computer's folder: a tap fetches the file (/api/file_get, only files ALICE sent) and the
   phone saves it or shows it; a picture shows itself above its card. */
function dmSize(n) { return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`; }
const DM_PIC = /\.(png|jpe?g|gif|webp|bmp)$/i;
// The Android app's WebView has no downloads, no new windows and no share sheet (#1206: Download did nothing there).
// Newer apps save and open files themselves (AliceNative.saveFile / openFile, bytes as base64); the bridge carries
// at most this much (base64 through the JS bridge is copied a few times: kept well under a small phone's heap).
const DM_NATIVE_MAX = 20 * 1048576;
function dmNativeHas(fn) { try { return !!(NATIVE && typeof NATIVE[fn] === "function"); } catch (e) { return false; } }
async function dmFileBlob(f) {
  const r = await AliceBackend.fetch("/api/file_get?path=" + encodeURIComponent(f.path));
  if (!r.ok) throw new Error(r.status === 404 ? (ALICE_WEB ? _("the file is no longer there") : _("the file is no longer on the computer")) : r.status === 413 ? _("the file is too big") : String(r.status));
  return r.blob();
}
function dmB64(blob) {
  return new Promise((ok, no) => {
    const r = new FileReader();
    r.onload = () => ok(String(r.result).slice(String(r.result).indexOf(",") + 1));
    r.onerror = () => no(r.error || new Error("read"));
    r.readAsDataURL(blob);
  });
}
// A short-lived signed address of the file (/api/file_link): the phone's browser or viewer opens it without the key.
async function dmFileLink(f, inline) {
  const r = await api("/api/file_link?path=" + encodeURIComponent(f.path));
  if (!r || r.ok === false || !r.url) throw new Error((r && r.error) || _("could not get the file"));
  return new URL(AliceBackend.url(r.url + (inline ? "&inline=1" : "")), location.href).href;
}
async function dmNativeBytes(f) {
  const b = await dmFileBlob(f);
  if (b.size > DM_NATIVE_MAX) throw new Error(_("the file is too big"));
  return [b.type || "application/octet-stream", await dmB64(b)];
}
function dmFileFailed(f, e) {
  toast(_("Could not save {name}: {why}", { name: f.name, why: (e && e.message) || _("could not get the file") }));
}
// an app too old to save files: say so, and how to get the new one
function dmOldApp() {
  toast(_("This version of the phone app can't save files. Update it in More → App."),
    dmNativeHas("checkUpdate") ? { label: _("Update"), run: () => { try { NATIVE.checkUpdate(); } catch (e) { /* yok */ } } } : null);
}
/* Save: the Android app writes it to Downloads; a browser offers the share sheet when it takes files, otherwise
   downloads it (Content-Disposition: attachment). Every way ends in a toast: saved, or why not. */
async function dmFileSave(f) {
  try {
    if (dmNativeHas("saveFile")) {
      const [mime, b64] = await dmNativeBytes(f);
      const err = NATIVE.saveFile(f.name, mime, b64);
      if (err) throw new Error(err);
      toast(_("Saved to Downloads"));
      return;
    }
    if (NATIVE) { dmOldApp(); return; }
    if (navigator.canShare && window.File) {
      const b = await dmFileBlob(f);
      const file = new File([b], f.name, { type: b.type || "application/octet-stream" });
      if (navigator.canShare({ files: [file] })) {
        try { await navigator.share({ files: [file], title: f.name }); return; } catch (e) {
          if (e && e.name === "AbortError") return;  // the user closed the sheet
          // not allowed (the tap was too long ago) or failed: a download instead
        }
      }
    }
    const a = el("a");
    a.href = await dmFileLink(f, false);
    a.download = f.name;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast(_("Saved to Downloads"));
  } catch (e) { dmFileFailed(f, e); }
}
/* Open: a picture over the screen in the app; anything else in the phone's own viewer (Android app: the file is handed
   to the app that opens its type) or the browser (a signed link, LAN or relay). An older app shows HTML in the app. */
async function dmFileOpen(f) {
  if (DM_PIC.test(f.name)) { dmFileViewer(f); return; }
  // a browser's own PDF viewer doesn't open in the closed page that ALICE's files are sent as on the web: the phone's does
  if (ALICE_WEB && /\.pdf$/i.test(f.name)) { dmFileSave(f); return; }
  if (dmNativeHas("openFile")) {
    try {
      const [mime, b64] = await dmNativeBytes(f);
      const err = NATIVE.openFile(f.name, mime, b64);
      if (err) throw new Error(err);
    } catch (e) { toast(_("Could not open {name}: {why}", { name: f.name, why: (e && e.message) || "" })); }
    return;
  }
  if (NATIVE) {
    if (/\.html?$/i.test(f.name)) { dmFileViewer(f); return; }
    dmOldApp();
    return;
  }
  const w = window.open("", "_blank");  // before any wait: a window opened later counts as a pop-up
  try {
    const url = await dmFileLink(f, true);
    // pop-ups blocked: never navigate the app itself away; HTML in the in-app viewer, anything else saved
    if (w) { w.opener = null; w.location.href = url; } else if (/\.html?$/i.test(f.name)) dmFileViewer(f, url);
    else dmFileSave(f);
  } catch (e) {
    if (w) w.close();
    toast(_("Could not open {name}: {why}", { name: f.name, why: (e && e.message) || "" }));
  }
}
function dmFvBtn(icon, label) {
  const b = el("button", "dmc-ib");
  b.type = "button";
  b.setAttribute("aria-label", label);
  b.appendChild(atIc(icon));
  return b;
}
/* The in-app viewer: a picture, or an HTML page in a sandboxed frame (the server sends it with a sandbox CSP too).
   Android gives window.AliceNative to every frame, so in the app the page is shown without its scripts. */
function dmFileViewer(f, url) {
  const v = el("div", "dmc-viewer dm-fview");
  v.setAttribute("role", "dialog");
  v.setAttribute("aria-label", f.name);
  const top = el("div", "dmc-viewer-top");
  const close = dmFvBtn("x", _("Close"));
  const save = dmFvBtn("download", _("Download"));
  top.append(close, el("b", "", f.name), save);
  v.appendChild(top);
  let blobUrl = "";
  if (DM_PIC.test(f.name)) {
    const img = el("img");
    img.alt = f.name;
    v.appendChild(img);
    dmFileBlob(f).then((b) => { blobUrl = URL.createObjectURL(b); img.src = blobUrl; },
      (e) => { toast(_("Could not open {name}: {why}", { name: f.name, why: e.message })); shut(); });
    img.addEventListener("click", shut);
  } else {
    const fr = el("iframe", "dm-fview-frame");
    fr.setAttribute("sandbox", NATIVE ? "" : "allow-scripts allow-popups allow-popups-to-escape-sandbox");
    fr.setAttribute("referrerpolicy", "no-referrer");
    fr.title = f.name;
    v.appendChild(fr);
    (url ? Promise.resolve(url) : dmFileLink(f, true)).then((u) => { fr.src = u; },
      (e) => { toast(_("Could not open {name}: {why}", { name: f.name, why: e.message })); shut(); });
  }
  document.body.appendChild(v);
  requestAnimationFrame(() => v.classList.add("open"));
  const closed = openOver(shut);  // the phone's Back closes the viewer first
  function shut() {
    if (!v.isConnected) return;
    closed();
    v.classList.remove("open");
    document.removeEventListener("keydown", key);
    setTimeout(() => { v.remove(); if (blobUrl) URL.revokeObjectURL(blobUrl); }, 200);
  }
  function key(e) { if (e.key === "Escape") shut(); }
  document.addEventListener("keydown", key);
  close.addEventListener("click", () => { haptic(); shut(); });
  save.addEventListener("click", () => { haptic(); dmFileSave(f); });
  v.addEventListener("click", (e) => { if (e.target === v) shut(); });
  return v;
}
function dmFileCards(files) {
  const box = el("div", "lu-files");
  for (const f of files || []) {
    if (!f || !f.name) continue;
    const [kind, tint] = luFileKind(f.name);
    if (DM_PIC.test(f.name) && AliceBackend.can("file_get")) {
      const pic = el("button", "lu-file-pic");
      pic.type = "button";
      pic.setAttribute("aria-label", _("Open") + ": " + f.name);
      const img = el("img");
      img.alt = f.name;
      img.decoding = "async";
      pic.appendChild(img);
      dmFileBlob(f).then((b) => { img.src = URL.createObjectURL(b); }, () => pic.remove());
      pic.addEventListener("click", () => { haptic(); dmFileViewer(f); });
      box.appendChild(pic);
    }
    const card = el("div", "lu-file");
    const open = el("button", "lu-file-open");
    open.type = "button";
    open.setAttribute("aria-label", _("Open") + ": " + f.name);
    const tile = el("span", "lu-file-tile", (f.name.split(".").pop() || "").slice(0, 4).toUpperCase());
    tile.dataset.tint = tint;
    const meta = el("span", "lu-file-meta");
    meta.append(el("b", "", f.name), el("small", "", kind + " · " + dmSize(f.size || 0)));
    open.append(tile, meta);
    open.addEventListener("click", () => { haptic(); dmFileOpen(f); });
    if (!AliceBackend.can("file_get")) {  // a chat moved from a computer: its files aren't here, so the card only names them
      open.disabled = true;
      card.append(open);
      box.appendChild(card);
      continue;
    }
    const dl = el("button", "lu-ib");
    dl.type = "button";
    dl.setAttribute("aria-label", _("Download") + ": " + f.name);
    dl.appendChild(atIc("download"));
    dl.addEventListener("click", () => { haptic(); dmFileSave(f); });
    card.append(open, dl);
    box.appendChild(card);
  }
  return box;
}
{
  const _te = handlers.tool_end;
  handlers.tool_end = (ev) => {
    _te(ev);
    if (S.chatBuilt && ev.files && ev.files.length) { closeSteps(); addNode(dmFileCards(ev.files)); if (S.busy) showTyping(true); }
  };
  // History: each card goes after the steps block its tool sits in (one block per run of tools, in order).
  const _rh = renderHistoryBatch;
  // eslint-disable-next-line no-func-assign
  renderHistoryBatch = function (items) {
    _rh(items);
    const shown = (items || []).slice(-historyRenderCount);
    if (!shown.some((it) => it.type === "tool" && it.files && it.files.length)) return;
    const blocks = $$("#msgs .steps");
    let bi = -1, prevTool = false;
    for (const it of shown) {
      const isTool = it.type === "tool";
      if (isTool && !prevTool) bi++;
      prevTool = isTool;
      if (isTool && it.files && it.files.length) {
        const cards = dmFileCards(it.files);
        if (blocks[bi]) blocks[bi].after(cards); else $("#msgs").appendChild(cards);
      }
    }
  };
}

/* ================================================================== ALICE's own chat: the day's cards */
// The same cards as the desktop (lumiere.js): the morning brief, "Tool of the day", ALICE's suggestions, and the one-tap
// answers under her last message. The core keeps them (work.py) and places them in the history.
const DM_TOOL_IC = { tasks: "list-checks", create: "triangle", clock: "clock", channel: "clapperboard", globe: "globe", memory: "brain", phone: "laptop", mic: "mic" };
const DM_CHOICE = {};
function dmBrief(card) {
  const row = luCardRow(card.ts);
  row.dataset.card = card.id;
  const box = el("div", "lu-brief");
  const h = el("header");
  h.append(luTile("sun", new Date(card.ts * 1000).getHours() >= 18 ? "violet" : "orange"), el("h3", "", card.title || ""));
  let text = card.lead || "";
  if ((card.items || []).length) text += "\n\n" + card.items.map((x) => "- **" + x.title + "**  \n" + (x.body || "")).join("\n");
  if (card.foot) text += "\n\n" + card.foot;
  const prose = dmProse("prose");
  prose.innerHTML = md(text);
  box.append(h, prose);
  row.appendChild(box);
  return row;
}
// a card with a small line, a title and a text; dmTool, dmSuggest and dmResumeCard fill it
function dmTryCard(icon, k, small, title, body) {
  const c = el("div", "lu-try");
  const h = el("header"), t = el("div");
  t.append(el("small", "", small), el("h3", "", title || ""));
  h.append(luTile(icon, k), t);
  c.appendChild(h);
  if (body) c.appendChild(el("p", "", body));
  return c;
}
// What "Show me" does on the phone, for every "go" in work.TOOLS_OF_DAY (#1178). Each one has to change something on
// screen: "channels" used to show the chat tab the card already sits on, so the button looked dead.
// Sends these words and leaves what is typed or attached in the box as it is.
async function dmSay(text) {
  const r = await api("/api/send", { text, sid: S.sid });
  if (!r || !r.ok) toast((r && r.error) || _("Could not send"));
}
function dmToolGo(card) {
  if (card.send) return dmSay(card.send);
  if (card.go === "create") show("proj");
  else if (card.go === "channels") dmChannelSheet();
  else if (card.go === "phone") toast(ALICE_WEB ? _("You're already on your phone: the same chats, tasks and files are in every browser you sign in to")
    : _("You're already on your phone: the same chats, tasks and files are on your computer too"));
  else if (card.go === "voice") {
    const go = $("#go");
    if (go) { go.classList.add("dm-pulse"); setTimeout(() => go.classList.remove("dm-pulse"), 4000); }
    toast(_("Tap the microphone and speak"));
  } else show("more");
}
function dmTool(card) {
  const row = luCardRow(card.ts);
  row.dataset.card = card.id;
  const c = dmTryCard(DM_TOOL_IC[card.icon] || "lightbulb", "blue", _("Tool of the day"), card.line,
    luToolText(card));
  c.appendChild(luToolTrack(card));
  row.appendChild(c);
  const answer = card.answer || DM_CHOICE[card.id];
  if (answer) row.appendChild(luChoiceLine(answer));
  else {
    // the card shows the choice at once (the server's card event may come late or not at all); a failed answer
    // says so and gives the buttons back, it used to look exactly like a working one (#1178)
    const answerIt = async (choice) => {
      DM_CHOICE[card.id] = choice;
      const redraw = () => { const n = $(`#msgs [data-card="${card.id}"]`); if (n) n.replaceWith(dmTool(card)); };
      redraw();
      const r = await api("/api/feed/answer", { id: card.id, choice });
      if (!r || r.ok === false) { delete DM_CHOICE[card.id]; redraw(); toast((r && r.error) || _("Didn't work")); return false; }
      return true;
    };
    const go = card.send ? _("Try it") : _("Show me");
    c.appendChild(luCardBtns([
      [go, () => { answerIt(go); dmToolGo(card); }, true],
      [_("Not now"), async () => { if (await answerIt(_("Not now"))) toast(_("Okay. There's a new one tomorrow")); }],
    ]));
  }
  return row;
}
function dmSuggest(card) {
  const row = luCardRow(0);
  row.dataset.card = card.id;
  const c = dmTryCard("lightbulb", "violet", _("Suggested task"), card.title, card.why);
  row.appendChild(c);
  row._fill = () => {
    row.querySelectorAll(".lu-card-acts, .lu-choice").forEach((n) => n.remove());
    if (!DM.workSeen) return;
    const open = (DM.work.suggested || []).some((g) => g.id === card.id);
    if (DM_CHOICE[card.id]) row.appendChild(luChoiceLine(DM_CHOICE[card.id]));
    else if (!open) row.appendChild(el("p", "lu-choice", _("Answered")));
    else {
      c.appendChild(luCardBtns([
        [_("Start"), async () => {
          DM_CHOICE[card.id] = _("Start");
          if (!(await dmWorkAct("accept", { id: card.id }, _("Started as a task")))) delete DM_CHOICE[card.id];
          row._fill();
        }, true],
        [_("Not now"), async () => { DM_CHOICE[card.id] = _("Not now"); await dmWorkAct("dismiss", { id: card.id }); row._fill(); }],
      ]));
    }
  };
  if (DM.workSeen) row._fill(); else dmLoadTasks();
  return row;
}
// the "usage limit reached, continuing at …" card; its own name, because a second function called dmResume replaced
// the one that opens a chat, and tapping a session, a channel or a task's "Open the chat" did nothing (#1098)
function dmResumeCard(card) {
  const row = luCardRow(0);
  row.dataset.card = card.id;
  const at = new Date((card.at || 0) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const c = dmTryCard("clock", "yellow", _("Usage limit reached"), _("Continuing by itself at {time}", { time: at }));
  row.appendChild(c);
  if (card.answer) row.appendChild(el("p", "lu-choice", card.answer));
  else {
    const act = (action) => api("/api/feed/answer", { id: card.id, action });
    c.appendChild(luCardBtns([[_("Continue now"), () => act("now"), true], [_("Cancel"), () => act("cancel")]]));
  }
  return row;
}
// eslint-disable-next-line no-func-assign
cardNode = function (card) {
  if (!card || !card.kind) return null;
  if (card.kind === "resume") return dmResumeCard(card);
  if (card.kind === "brief") return dmBrief(card);
  if (card.kind === "tool") return dmTool(card);
  if (card.kind === "suggestion") return dmSuggest(card);
  return null;
};
{
  const _lt = dmLoadTasks;
  // eslint-disable-next-line no-func-assign
  dmLoadTasks = async function (...a) {
    const r = await _lt(...a);
    DM.workSeen = true;
    $$("#msgs [data-card]").forEach((n) => n._fill && n._fill());
    return r;
  };
  // a suggestion made during the turn: its card goes under the steps, like a file card
  const _te2 = handlers.tool_end;
  handlers.tool_end = (ev) => {
    _te2(ev);
    if (S.chatBuilt && ev.card && ev.card.kind === "suggestion") { closeSteps(); addNode(cardNode(ev.card)); if (S.busy) showTyping(true); }
  };
  const _rh2 = renderHistoryBatch;
  // eslint-disable-next-line no-func-assign
  renderHistoryBatch = function (items) {
    _rh2(items);
    const shown = (items || []).slice(-historyRenderCount);
    if (!shown.some((it) => it.type === "tool" && it.card && it.card.kind === "suggestion")) return;
    const blocks = $$("#msgs .steps");
    let bi = -1, prevTool = false;
    for (const it of shown) {
      const isTool = it.type === "tool";
      if (isTool && !prevTool) bi++;
      prevTool = isTool;
      if (isTool && it.card && it.card.kind === "suggestion") {
        const n = cardNode(it.card);
        if (blocks[bi]) blocks[bi].after(n); else $("#msgs").appendChild(n);
      }
    }
  };
  // a card made or answered while the chat is open
  handlers.card = (ev) => {
    const card = ev.card;
    if (!card || !S.chatBuilt || card.sid !== S.sid) return;
    const old = $(`#msgs [data-card="${card.id}"]`);
    const n = cardNode(card);
    if (!n) return;
    if (old) old.replaceWith(n); else addNode(n);
  };
  // one-tap answers under ALICE's last message
  const dropPills = () => $$("#msgs .lu-taps").forEach((n) => n.remove());
  handlers.suggest = (ev) => {
    dropPills();
    if (!S.chatBuilt || !(ev.items || []).length || (ev.sid && S.sid && ev.sid !== S.sid)) return;
    const row = el("div", "lu-taps");
    row.setAttribute("role", "group");
    row.setAttribute("aria-label", _("Answer with one tap: {items}", { items: ev.items.join(", ") }));
    for (const t of ev.items) row.appendChild(btn("", t, () => { dropPills(); dmSay(t); }));
    addNode(row);
  };
  const _au = handlers.user;
  handlers.user = (ev) => { dropPills(); _au(ev); };
  // the day's cards are made for the main chat when it is open
  const tick = () => { if (!document.hidden && !S.busy) api("/api/feed/tick", {}); };
  setTimeout(tick, 5000);
  setInterval(tick, 10 * 60 * 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) setTimeout(tick, 1500); });
}

{
  const _as = applyStatus;
  // eslint-disable-next-line no-func-assign
  applyStatus = function (st) {
    _as(st);
    if (st && st.main && st.main !== DM.main) { DM.main = st.main; try { dmDrawSessions(); dmDrawChannels(); } catch (e) { /* not built yet */ } }
  };
}

/* ================================================================== motion (docs/DESIGN.md, Motion) */
// Each screen moves its own way, and only when it really opens: another tab fades in (a whole view holds things
// fixed to the screen, so no transform), and the Tasks list has its rows rise one after another when you open it, pick
// another of its tabs or its rows first arrive, never on the redraw every 20 seconds. Pages pushed over a tab slide
// in with what they hold following (m.js push); sheets and the live screen open and close in m.js too.
DM.bellOpens = 0;
const _dmShowMotion = show;
show = function (tab) {  // eslint-disable-line no-func-assign
  const was = S.tab;
  if (tab === "bell" && was !== "bell") DM.bellOpens++;
  _dmShowMotion(tab);
  if (S.tab !== was) atEnter($("#v-" + S.tab), undefined, "fade");
};
const _dmRenderBellMotion = renderBell;
renderBell = function () {  // eslint-disable-line no-func-assign
  _dmRenderBellMotion();
  if (STACK.bell.length) return;
  const ul = $("#v-bell .dm-list");
  if (!ul) return;
  ul.classList.add("at-stagger");
  const key = DM.bellOpens + ":" + DM.tasksTab + ":" + (ul.childElementCount > 0);
  if (key === DM.bellKey) return;
  DM.bellKey = key;
  if (ul.childElementCount) atEnter(ul);
};
