"use strict";
/* ALICE's phone screens on Duet's own phone markup. m.html carries Duet's phone interface as captured (channels drawer,
   header with the face, conversation, composer, the Chat / Tasks / Create capsule and the sessions disc); m.js keeps all
   of the phone's logic (chat stream, calls, the computer, approvals, the Android bridge). This file points m.js's
   drawing at Duet's markup: Chat = Duet's conversation, Tasks = approvals and background tasks, Create = projects,
   the disc = sessions and the computer, the drawer = Everything and the channels, the avatar = account and settings. */

const DM = { main: "", drawer: false, tasks: null, tasksTab: "all", allSess: false };
try { DM.main = localStorage.getItem("alice.duetMain") || ""; } catch (e) { /* private window */ }
function dmSetMain(id) { DM.main = id || ""; try { localStorage.setItem("alice.duetMain", DM.main); } catch (e) { /* private */ } }
function dmClone(id) {
  const t = document.getElementById(id);
  return t.content.firstElementChild.cloneNode(true);
}
const DM_GLYPH = { mic: "", send: "", stop: "" };
function dmAgo(ts) { return ts ? rel(ts) : ""; }

/* ================================================================== chat: Duet's conversation and composer */
// eslint-disable-next-line no-func-assign
buildChat = function () {
  const ta = $("#q"), go = $("#go"), plus = $("#plusBtn");
  plus.addEventListener("click", () => { haptic(); $("#imgPick").click(); });
  ta.addEventListener("input", () => { autosize(ta); updateComposer(); });
  ta.addEventListener("focus", () => document.body.classList.add("kb"));
  ta.addEventListener("blur", () => setTimeout(() => document.body.classList.remove("kb"), 120));
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(pointer: fine)").matches) { e.preventDefault(); send(); }
  });
  go.addEventListener("click", () => {
    haptic();
    if (S.busy && !ta.value.trim()) { api("/api/stop", { sid: S.sid }); return; }
    if (ta.value.trim() || S.images.length) send();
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
  const has = !!(ta.value.trim() || S.images.length);
  const kind = S.busy && !has ? "stop" : has ? "send" : "mic";
  if (go.dataset.kind === kind) return;
  go.dataset.kind = kind;
  const ic = go.querySelector('[data-cds="Icon"]');
  if (ic) ic.textContent = DM_GLYPH[kind];
  const name = kind === "stop" ? _("Stop") : kind === "send" ? _("Send") : _("Dictate");
  go.setAttribute("aria-label", name);
  go.title = name;
  go.classList.toggle("dm-go-on", kind !== "mic");
};
// the chat's name lives in the drawer (Everything / a channel); the header keeps Duet's face
// eslint-disable-next-line no-func-assign
drawChatHead = function () { dmDrawChannels(); };
// eslint-disable-next-line no-func-assign
emptyChat = function () {
  const e = el("div", "dm-empty");
  e.id = "chatEmpty";
  e.append(el("p", "dm-empty-hi", S.status.user ? _("Hi {name}. What shall we do?", { name: S.status.user }) : _("What shall we do?")));
  $("#msgs").appendChild(e);
};
// Duet's own message rows: the user's bubble and ALICE's reply sheet (templates from the desktop page)
function dmAgent() {
  const root = dmClone("tplAgent");
  root.classList.add("turn-ai", "dm-turn");
  for (const a of ["aria-posinset", "aria-setsize", "data-message-count", "data-message-position"]) root.removeAttribute(a);
  const sheet = root.querySelector("[data-reply-sheet]");
  if (sheet) {
    sheet.style.removeProperty("width");
    sheet.removeAttribute("data-fits-words");
    sheet.setAttribute("data-reply-sheet-opens", "");
    sheet.setAttribute("data-reply-sheet-ends", "");
  }
  return { root, prose: root.querySelector('[data-slot="text"]') };
}
const _dmAddNode = addNode;
// eslint-disable-next-line no-func-assign
addNode = function (n) {
  // m.js writes ALICE's replies into a bare div.a: put it in Duet's reply row and hand back its text box
  if (n.classList && n.classList.contains("a")) {
    const { root, prose } = dmAgent();
    prose.classList.add("a", "dm-a");
    if (n.classList.contains("cursor")) prose.classList.add("cursor");
    _dmAddNode(root);
    return prose;
  }
  return _dmAddNode(n);
};
// eslint-disable-next-line no-func-assign
addUser = function (text, images) {
  const root = dmClone("tplUser");
  root.classList.add("turn-user", "dm-turn");
  for (const a of ["aria-posinset", "aria-setsize", "data-message-count", "data-message-position"]) root.removeAttribute(a);
  const bubble = root.querySelector("[aria-keyshortcuts]");
  if (bubble) bubble.setAttribute("aria-label", _("You") + ": " + (text || ""));
  const prose = root.querySelector('[data-slot="text"]');
  if (images && images.length) {
    const th = el("div", "dm-thumbs");
    for (const src of images) {
      const i = el("img");
      i.src = src.startsWith("data:") ? src : "data:image/png;base64," + src;
      th.appendChild(i);
    }
    prose.appendChild(th);
  }
  if (text) prose.appendChild(document.createTextNode(text));
  _dmAddNode(root);
  stick(true);
};
// "Working": Duet's shimmering line, not three dots
// eslint-disable-next-line no-func-assign
showTyping = function (on) {
  if (on && !typingEl && S.chatBuilt) { typingEl = el("div", "dm-working", _("Working")); _dmAddNode(typingEl); }
  if (!on && typingEl) { typingEl.remove(); typingEl = null; }
  if (on && typingEl && typingEl !== $("#msgs").lastElementChild) $("#msgs").appendChild(typingEl);
};

/* ================================================================== the capsule, the disc and the views */
const DM_TABS = ["chat", "bell", "proj"];
const _dmShow = show;
// eslint-disable-next-line no-func-assign
show = function (tab) {
  dmDrawer(false);
  _dmShow(tab);
  dmMarkTabs();
};
function dmMarkTabs() {
  const i = DM_TABS.indexOf(S.tab);
  for (const s of $$("#dmTabs [data-tab]")) {
    const on = s.dataset.tab === S.tab;
    s.setAttribute("aria-checked", String(on));
    s.tabIndex = on ? 0 : -1;
    if (on) { s.setAttribute("data-checked", ""); s.removeAttribute("data-unchecked"); }
    else { s.setAttribute("data-unchecked", ""); s.removeAttribute("data-checked"); }
  }
  const thumb = $('#dmTabs [data-part="tab-thumb"]');
  if (thumb) { thumb.style.translate = (i < 0 ? 0 : i * 100) + "%"; thumb.style.opacity = i < 0 ? "0" : ""; }
  const disc = $("#pcBtn");
  disc.classList.toggle("dm-disc-on", S.tab === "pc");
  disc.setAttribute("aria-pressed", String(S.tab === "pc"));
  $("#card").dataset.tab = S.tab;
}
for (const s of $$("#dmTabs [data-tab], #pcBtn")) {
  s.addEventListener("click", () => { haptic(); show(s.dataset.tab); });
  s.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(s.dataset.tab); } });
}
// eslint-disable-next-line no-func-assign
updateBellBadge = function () {
  const n = S.pending.size + S.taskAsks.length + S.projects.filter((p) => p.questions).length;
  const b = $("#bellBadge");
  b.hidden = !n;
  const t = b.querySelector(".text-caption") || b;
  t.textContent = n;
  try { if (NATIVE && NATIVE.setBadge) NATIVE.setBadge(n); } catch (e) { /* yok */ }
};
// a page head the Duet way: a small title line, then the page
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
  return seg;
}
const DM_RING = { needs: "text-tint-yellow", err: "text-tint-red", run: "text-tint-blue", ready: "text-tint-green", idle: "text-secondary" };
function dmRow(title, ago, lead, kind, line, go) {
  const li = dmClone("tplTaskRow");
  li.querySelector('[data-part="task-title"]').textContent = title || _("(untitled)");
  li.querySelector('[data-part="task-ago"]').textContent = ago || "";
  const meta = li.querySelector('[data-part="line-meta"]');
  const ld = meta.querySelector('[data-part="needs-you"]');
  ld.textContent = lead ? lead + (line ? " ·" : "") : "";
  ld.className = "shrink-0 " + (DM_RING[kind] || "text-secondary");
  meta.querySelector('[data-cuts="line"]').textContent = line || "";
  const ring = li.querySelector('svg[data-part="task-state-icon"]');
  if (ring) {
    ring.setAttribute("class", "size-5 shrink-0 " + (DM_RING[kind] || "text-secondary"));
    const arc = ring.querySelectorAll("circle")[1];
    if (arc) arc.setAttribute("stroke-dasharray", kind === "run" ? "0.3 1" : kind === "idle" ? "0 1" : "1 1");
  }
  const tick = li.querySelector('[data-part="task-state-tick"]');
  if (tick) tick.addEventListener("click", (e) => { e.stopPropagation(); go(); });
  const open = li.querySelector('[data-part="line-open"]');
  open.setAttribute("aria-label", [title, lead, line].filter(Boolean).join(", "));
  open.setAttribute("role", "button");
  open.tabIndex = 0;
  open.addEventListener("click", () => { haptic(); go(); });
  const menu = li.querySelector('[data-part="task-menu"]');
  if (menu) menu.remove();
  return li;
}
function dmSec(title, n) {
  const sec = dmClone("tplTaskSec");
  const b = sec.querySelector('[data-part="tasks-pane-section"]');
  const spans = b.querySelector("span").children;
  spans[0].textContent = title;
  spans[1].textContent = "· " + n;
  if (spans[2]) spans[2].textContent = "";
  b.setAttribute("aria-expanded", "true");
  const chev = b.querySelector('[data-cds="Icon"]');
  if (chev) chev.setAttribute("data-open", "");
  return sec;
}

/* ================================================================== Tasks: what waits for you, and the background tasks */
async function dmLoadTasks() {
  const d = await api("/api/tasks");
  if (d && d.tasks) DM.tasks = d;
  if (S.tab === "bell" && !STACK.bell.length && DM.tasksTab === "all") renderBell();
}
// eslint-disable-next-line no-func-assign
renderBell = function () {
  const v = $("#v-bell");
  if (STACK.bell.length) return;
  v.replaceChildren();
  dmHead(v, _("Tasks"));
  const waiting = S.pending.size + S.taskAsks.length + S.projects.filter((p) => p.questions).length;
  v.appendChild(dmSeg([["all", _("All")], ["pending", _("Waiting"), waiting], ["events", _("Activity")]], DM.tasksTab,
    (k) => { DM.tasksTab = k; renderBell(); }));
  const body = el("div", "scroll dm-scroll");
  v.appendChild(body);
  if (DM.tasksTab === "pending") { S.notifTab = "pending"; drawPending(body); return; }
  if (DM.tasksTab === "events") { S.notifTab = "all"; drawEvents(body, false); return; }
  const ul = el("ul", "dm-list m-0 list-none flex flex-col gap-0.5 p-0");
  body.appendChild(ul);
  const needs = [];
  for (const p of S.pending.values()) {
    needs.push([p.kind === "choice" ? p.question : (PERM_TEXT[p.name] || _("Asks for permission")) + " " + (p.summary || ""), p.at, ""]);
  }
  for (const a of S.taskAsks) needs.push([a.title, a.ts, a.task || ""]);
  for (const p of S.projects.filter((x) => x.questions)) needs.push([p.title, p.updated, _("Project")]);
  const tasks = (DM.tasks && DM.tasks.tasks) || [];
  if (needs.length) {
    ul.appendChild(dmSec(_("Important"), needs.length));
    for (const [t, ts, line] of needs) ul.appendChild(dmRow(t, dmAgo(ts), _("Needs your reply"), "needs", line, () => { DM.tasksTab = "pending"; renderBell(); }));
  }
  if (tasks.length) {
    ul.appendChild(dmSec(_("Tasks"), tasks.length));
    for (const x of tasks) {
      const kind = x.running ? "run" : x.last_error ? "err" : x.enabled === false ? "idle" : x.last_result ? "ready" : "idle";
      const lead = x.running ? _("Working") : x.last_error ? _("Error") : x.enabled === false ? _("Off") : x.when || "";
      ul.appendChild(dmRow(x.name, dmAgo(x.last_run || x.updated), lead, kind, x.last_error || x.last_result || x.responsibility || "", () => dmTaskPage(x)));
    }
  }
  if (!needs.length && !tasks.length) {
    body.appendChild(el("p", "dm-none", DM.tasks ? _("No tasks yet. Tell ALICE a lasting job in the chat and it keeps doing it in the background.") : "…"));
  }
};
function dmTaskPage(x) {
  push("bell", x.name || _("Task"), (body) => {
    const p = el("div", "dm-task");
    if (x.responsibility || x.description) p.appendChild(el("p", "dm-task-body", x.responsibility || x.description));
    const meta = [x.when, x.last_run ? _("updated {ago}", { ago: rel(x.last_run) }) : ""].filter(Boolean).join(" · ");
    if (meta) p.appendChild(el("p", "dm-task-meta", meta));
    if (x.last_error || x.last_result) p.appendChild(el("p", "dm-task-res" + (x.last_error ? " err" : ""), x.last_error || x.last_result));
    const acts = el("div", "dm-acts");
    acts.appendChild(btn("dm-btn dm-btn-p", _("Run now"), async () => {
      const r = await api("/api/tasks/action", { action: "run", id: x.id });
      toast(r && r.ok !== false ? _("started") : (r && r.error) || _("didn't work"));
      dmLoadTasks();
    }));
    p.appendChild(acts);
    body.appendChild(p);
  }, _("Tasks"));
}

/* ================================================================== Create: the projects */
const _dmRenderProjects = renderProjects;
// eslint-disable-next-line no-func-assign
renderProjects = function () {
  if (STACK.proj.length) return;
  _dmRenderProjects();
  const v = $("#v-proj");
  const old = v.querySelector(":scope > .hd");
  const hd = el("div", "dm-hd");
  hd.appendChild(el("h2", "dm-title", _("Create")));
  if (old) old.replaceWith(hd);
  const hero = el("div", "dm-hero");
  hero.append(el("h3", "dm-hero-t", _("Build something that works for you")),
    el("p", "dm-hero-p", _("Give a big job to an agent team led by ALICE: it splits the work, reviews what's finished and writes you a summary at the end.")));
  hero.appendChild(btn("dm-btn dm-btn-p", _("New project"), newProject));
  DM.hero = hero;
  const list = $("#projList");
  if (list) list.prepend(hero);
};
const _dmDrawProjects = drawProjects;
// eslint-disable-next-line no-func-assign
drawProjects = async function () {
  await _dmDrawProjects();
  const list = $("#projList"), hero = DM.hero;
  if (list && hero && hero.parentElement !== list) list.prepend(hero);
  const empty = list && list.querySelector(":scope > .empty");
  if (empty && hero) empty.remove();
};

/* ================================================================== the disc: sessions, then the computer */
const _dmRenderPc = renderPc;
// eslint-disable-next-line no-func-assign
renderPc = function () {
  if (STACK.pc.length) return;
  _dmRenderPc();
  const v = $("#v-pc");
  const hd = v.querySelector(":scope > .hd");
  const head = el("div", "dm-hd");
  head.appendChild(el("h2", "dm-title", _("Sessions")));
  const x = el("button", "dm-x");
  x.setAttribute("aria-label", _("Close"));
  x.appendChild(svg("x"));
  x.addEventListener("click", () => show("chat"));
  head.appendChild(x);
  const mode = $("#pcMode");
  if (hd) hd.replaceWith(head);
  const body = $("#pcBody");
  const box = el("div", "dm-sess");
  box.id = "dmSess";
  body.prepend(box);
  dmDrawSessions();
  const pcHead = el("div", "dm-pc-head");
  const name = el("h3", "dm-sub", (S.remote && S.remote.host) || _("Your computer"));
  name.id = "pcName";
  pcHead.append(name);
  if (mode) pcHead.appendChild(mode);
  box.after(pcHead);
};
function dmDrawSessions() {
  const box = $("#dmSess");
  if (!box) return;
  box.replaceChildren();
  const nw = el("button", "dm-new");
  nw.append(svg("plus"), el("span", "", _("New session")));
  nw.addEventListener("click", async () => { haptic(); await newChat(); show("chat"); });
  box.appendChild(nw);
  const rows = (S.sessions || []).filter((s) => !s.channel && s.id !== DM.main);
  if (rows.length) box.appendChild(el("h3", "dm-sub", _("Earlier")));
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
    box.appendChild(r);
  }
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
  if (!DM.main && S.sid) dmSetMain(S.sid);
  dmDrawSessions();
  dmDrawChannels();
};

/* ================================================================== the drawer: Everything and the channels */
function dmDrawer(open) {
  if (DM.drawer === open) return;
  DM.drawer = open;
  const stage = $("#stage"), list = $("#drawer"), card = $("#card");
  stage.style.setProperty("--channels-progress", open ? "1" : "0");
  list.inert = !open;
  list.classList.toggle("invisible", !open);
  card.classList.toggle("rounded-[2.5rem]", open);
  card.classList.toggle("shadow-panel-lg", open);
  card.classList.toggle("dm-card-off", open);
  card.style.translate = open ? "calc(clamp(-0.06, var(--channels-progress), 1.3) * 83%) 0" : "";
  card.style.scale = open ? "calc(1 - clamp(0, var(--channels-progress), 1.2) * 0.04)" : "";
  if (open) dmDrawChannels();
}
$("#drawerBtn").addEventListener("click", (e) => { e.stopPropagation(); haptic(); dmDrawer(!DM.drawer); });
// a tap on the card that slid aside closes the drawer
$("#card").addEventListener("click", (e) => { if (DM.drawer) { e.stopPropagation(); e.preventDefault(); dmDrawer(false); } }, true);
function dmChannels() { return (S.sessions || []).filter((x) => x.channel).sort((a, b) => (b.updated || 0) - (a.updated || 0)); }
const DM_TINTS = { rose: "var(--cds-magenta-300)", clover: "rgb(235, 204, 204)", jade: "rgb(235, 201, 183)", clay: "var(--cds-orange-300)",
  ochre: "var(--cds-yellow-300)", cactus: "var(--cds-green-300)", mineral: "var(--cds-aqua-300)", plum: "rgb(197, 211, 224)",
  cornflower: "var(--cds-blue-300)", heather: "var(--cds-violet-300)" };
function dmToken(tint) {
  const t = dmClone("tplChanToken");
  const g = t.querySelectorAll("g");
  if (g[0]) g[0].setAttribute("fill", DM_TINTS[tint] || DM_TINTS.heather);
  return t;
}
function dmDrawChannels() {
  const ul = $("#chList");
  if (!ul) return;
  ul.replaceChildren();
  const cur = dmChannels().find((c) => c.id === S.sid);
  for (const c of dmChannels()) {
    const li = el("li");
    const b = $("#chNew").cloneNode(true);
    b.removeAttribute("id");
    b.dataset.chan = c.id;
    const round = b.querySelector('[data-part="room-new-round"]');
    if (round) round.replaceChildren(dmToken(c.channel.tint));
    const txt = b.querySelector("[data-i18n]");
    if (txt) { txt.removeAttribute("data-i18n"); txt.textContent = c.title || _("(untitled)"); }
    if (cur && cur.id === c.id) b.setAttribute("aria-current", "page");
    b.addEventListener("click", () => { haptic(); dmResume(c.id); });
    li.appendChild(b);
    ul.appendChild(li);
  }
  const main = $("#chMain");
  if (!cur && S.sid && S.sid === DM.main) main.setAttribute("aria-current", "page"); else main.removeAttribute("aria-current");
}
async function dmEverything() {
  dmDrawer(false);
  if (DM.main && DM.main !== S.sid) {
    const r = await api("/api/resume", { id: DM.main, detached: true });
    if (r && r.ok !== false && r.sid) { setSid(r.sid); applyStatus(r); show("chat"); loadHistory(); dmDrawChannels(); return; }
  }
  if (!DM.main || DM.main !== S.sid) { await _dmNewChat(); dmSetMain(S.sid); }
  show("chat");
  dmDrawChannels();
}
$("#chMain").addEventListener("click", (e) => { e.preventDefault(); haptic(); dmEverything(); });
$("#chNew").addEventListener("click", () => { haptic(); dmChannelSheet(); });
$("#chArchived").addEventListener("click", () => { dmDrawer(false); show("pc"); });
$("#chFilter").addEventListener("click", () => { dmDrawer(false); show("pc"); });
function dmChannelSheet() {
  dmDrawer(false);
  let name, purpose;
  openSheet((c) => {
    c.append(el("h3", "", _("New channel")), el("p", "sub", _("A place to talk about one topic. Your main chat stays as it is.")));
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
      if (!r || !r.ok) return toast((r && r.error) || _("Could not save the channel"));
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
// /clear and /new on Everything give Everything a fresh chat
const _dmNewChat = newChat;
// eslint-disable-next-line no-func-assign
newChat = async function () {
  const wasMain = !DM.main || S.sid === DM.main;
  await _dmNewChat();
  if (wasMain && S.sid) dmSetMain(S.sid);
  dmDrawChannels();
};

/* ================================================================== header: the face calls ALICE; plugins and account */
$("#faceBtn").addEventListener("click", () => { haptic(); startCall(); });
$("#plugBtn").addEventListener("click", () => { haptic(); show("more"); });
$("#acctBtn").addEventListener("click", () => { haptic(); dmAccount(); });
function dmAccount() {
  openSheet((c) => {
    c.classList.add("dm-acct");
    const r = S.remote || {};
    c.appendChild(el("p", "dm-acct-who", ["ALICE", r.host || "", S.online ? _("connected") : _("not connected")].filter(Boolean).join(" · ")));
    const item = (icon, label, go) => {
      const b = el("button", "dm-mi");
      b.append(svg(icon), el("span", "", label));
      b.addEventListener("click", () => { haptic(); closeSheet(); go(); });
      c.appendChild(b);
    };
    item("gear", _("Settings"), () => show("more"));
    item("moon", _("Appearance"), themeSheet);
    item("hist", _("Activity"), () => { DM.tasksTab = "events"; show("bell"); });
    item("bolt", _("Automations"), () => { show("more"); openAutomations(); });
    item("heart", _("Health"), () => { show("more"); openHealth(); });
    if (S.app && S.app.available && /Android/i.test(navigator.userAgent) && !(NATIVE && NATIVE.versionCode)) {
      item("dl", _("Install the Android app"), () => { location.href = "/api/phone/app.apk"; });
    }
    c.appendChild(el("hr", "dm-mi-sep"));
    item("phone", _("Call ALICE"), () => startCall());
    item("plus", _("New chat"), async () => { await newChat(); show("chat"); });
  });
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && DM.drawer) dmDrawer(false); });
setInterval(() => { if (!document.hidden && S.tab === "bell") dmLoadTasks(); }, 20000);
dmLoadTasks();
dmMarkTabs();
// m.js's tab table holds the functions it had at load time: point it at the Duet ones
RENDER.proj = () => renderProjects();
RENDER.bell = () => renderBell();

/* ================================================================== More: Duet's head line with an X, then the settings rows */
const _dmRenderMore = renderMore;
// eslint-disable-next-line no-func-assign
renderMore = function () {
  if (STACK.more.length) return;
  _dmRenderMore();
  const v = $("#v-more");
  const hd = v.querySelector(":scope > .hd");
  if (!hd) return;
  const head = el("div", "dm-hd");
  head.appendChild(el("h2", "dm-title", _("More")));
  const x = el("button", "dm-x");
  x.setAttribute("aria-label", _("Close"));
  x.appendChild(svg("x"));
  x.addEventListener("click", () => show("chat"));
  head.appendChild(x);
  hd.replaceWith(head);
};
RENDER.more = () => renderMore();

/* ================================================================== the model's thinking: Duet's "Thinking" line
   m.js never listened to thinking events, so a long think showed "Working" for its whole length; say "Thinking" while
   the model thinks, then the reply takes the line's place as before */
handlers.thinking = () => {
  if (!S.chatBuilt || S.cur) return;
  showTyping(true);
  if (typingEl && typingEl.textContent !== _("Thinking")) typingEl.textContent = _("Thinking");
};

/* ================================================================== streaming the Duet way (same as the desktop's duet.js):
   each new word fades in (.fade-in-text__word, a word keeps its first-seen time across redraws), the reply row rises in
   (message-fade-up), the user's bubble grows in */
const DM_FADE_MS = 400;
function dmRevealWords(node, born) {
  const now = performance.now();
  const walk = document.createTreeWalker(node, NodeFilter.SHOW_TEXT, {
    acceptNode: (t) => (t.parentElement && t.parentElement.closest("pre, code, svg") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const texts = [];
  for (let t = walk.nextNode(); t; t = walk.nextNode()) texts.push(t);
  let off = 0;
  for (const t of texts) {
    const s = t.data, start = off;
    off += s.length;
    const re = /\S+/g;
    let m, young = false;
    const words = [];
    while ((m = re.exec(s))) {
      const key = start + m.index;
      if (!born.has(key)) born.set(key, now);
      const age = now - born.get(key);
      words.push([m.index, m[0], age]);
      if (age < DM_FADE_MS) young = true;
    }
    if (!young) continue;
    const frag = document.createDocumentFragment();
    let at = 0;
    for (const [i, w, age] of words) {
      if (age >= DM_FADE_MS) continue;
      if (i > at) frag.appendChild(document.createTextNode(s.slice(at, i)));
      const sp = document.createElement("span");
      sp.className = "fade-in-text__word";
      sp.style.animationDelay = -Math.round(age) + "ms";
      sp.textContent = w;
      frag.appendChild(sp);
      at = i + w.length;
    }
    if (at < s.length) frag.appendChild(document.createTextNode(s.slice(at)));
    t.replaceWith(frag);
  }
}
const _dmDelta = handlers.delta;
handlers.delta = (ev) => {
  const had = S.cur;
  _dmDelta(ev);
  const c = S.cur;
  if (!c) return;
  if (!c.born) {
    c.born = new Map();
  }
  dmRevealWords(c.el, c.born);
};
const _dmStreamEnd = handlers.stream_end;
handlers.stream_end = (ev) => {
  const c = S.cur;
  _dmStreamEnd(ev);
  if (c && c.born && c.el.isConnected) dmRevealWords(c.el, c.born);
};
const _dmUser = handlers.user;
handlers.user = (ev) => {
  const before = $("#msgs").lastElementChild;
  _dmUser(ev);
  const row = $("#msgs").lastElementChild;
  if (row && row !== before && row.classList.contains("turn-user")) DWait.fly(row.querySelector("[aria-keyshortcuts]"), $("#composer"));
};

/* ================================================================== Duet's wait bubble (DWait in duet-mode.js)
   instead of the "Working" line: the pill says Working / Thinking; the first words turn it into dots and the reply grows
   out of its place */
// eslint-disable-next-line no-func-assign
showTyping = function (on) {
  if (on && S.chatBuilt) {
    if (typingEl && typingEl.classList.contains("is-dots")) return;
    if (!typingEl) { typingEl = DWait.create(_("Working")); _dmAddNode(typingEl); }
    if (typingEl !== $("#msgs").lastElementChild) $("#msgs").appendChild(typingEl);
    return;
  }
  if (!on && typingEl) { typingEl.remove(); typingEl = null; }
};
handlers.thinking = () => { if (S.chatBuilt && !S.cur) { showTyping(true); DWait.label(typingEl, _("Thinking")); } };
const DMW = { pre: "", landing: null, rect: null };
function dmLand(rect) {
  const c = S.cur;
  const sheet = c && c.el.closest("[data-reply-sheet]");
  if (sheet && rect) DWait.land(sheet, c.el, rect);
}
const _dmWaitDelta = handlers.delta;
handlers.delta = (ev) => {
  if (S.cur || !typingEl || !typingEl.classList.contains("d-wait")) return _dmWaitDelta(ev);
  DMW.pre += ev.text || "";
  if (DMW.landing) return;
  DMW.rect = typingEl.querySelector(".d-wait-shape").getBoundingClientRect();
  DMW.landing = DWait.dots(typingEl).then(() => {
    const pre = DMW.pre;
    DMW.pre = "";
    DMW.landing = null;
    if (!pre || S.cur) return;
    _dmWaitDelta({ text: pre });
    dmLand(DMW.rect);
  });
};
const _dmWaitEnd = handlers.stream_end;
handlers.stream_end = (ev) => {
  const rect = typingEl && typingEl.classList.contains("d-wait") ? typingEl.querySelector(".d-wait-shape").getBoundingClientRect() : DMW.rect;
  const fresh = !S.cur && DMW.landing;
  DMW.pre = "";
  if (fresh && ev && ev.text) {
    // the whole text came before the dots settled: write it into a fresh reply and grow that out of the bubble
    _dmWaitDelta({ text: ev.text });
    dmLand(rect);
  }
  _dmWaitEnd(ev);
};

/* ================================================================== files ALICE sends (send_file), as Duet's cards
   The phone can't open the computer's folder: a tap fetches the file (/api/file_get, only files ALICE sent) and the
   phone saves it or shows it; a picture shows itself above its card. */
const DM_FILE_KIND = [
  [/\.(png|jpe?g|gif|webp|bmp|svg)$/i, () => _("image"), "green"], [/\.pdf$/i, () => "PDF", "red"],
  [/\.(docx?|odt|rtf)$/i, () => _("Word document"), "blue"], [/\.(pptx?|odp|key)$/i, () => _("Presentation"), "orange"],
  [/\.(xlsx?|csv|tsv|ods)$/i, () => _("Spreadsheets"), "aqua"], [/\.(md|markdown|txt|log)$/i, () => _("text"), "gray"],
  [/\.(zip|7z|rar|tar|gz)$/i, () => _("archive"), "yellow"], [/\.(mp3|wav|ogg|flac|mp4|mkv|webm)$/i, () => _("media"), "pink"]];
function dmSize(n) { return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`; }
async function dmFileBlob(f) {
  const r = await fetch("/api/file_get?path=" + encodeURIComponent(f.path), { headers: { "X-Alice-Token": TOKEN } });
  if (!r.ok) throw new Error(String(r.status));
  return r.blob();
}
async function dmFileSave(f) {
  try {
    const url = URL.createObjectURL(await dmFileBlob(f));
    const a = el("a");
    a.href = url;
    a.download = f.name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (e) { toast(_("could not get the file")); }
}
function dmFileCards(files) {
  const box = el("div", "d-files");
  for (const f of files || []) {
    let kind = _("file"), tint = "gray";
    for (const [rx, label, t] of DM_FILE_KIND) if (rx.test(f.name)) { kind = label(); tint = t; break; }
    if (/\.(png|jpe?g|gif|webp|bmp)$/i.test(f.name)) {
      const pic = el("button", "d-file-pic");
      pic.setAttribute("aria-label", f.name);
      const img = el("img");
      img.alt = f.name;
      pic.appendChild(img);
      dmFileBlob(f).then((b) => { img.src = URL.createObjectURL(b); }, () => pic.remove());
      pic.addEventListener("click", () => img.src && window.open(img.src, "_blank"));
      box.appendChild(pic);
    }
    const card = el("button", "d-file");
    card.setAttribute("aria-label", _("Download") + ": " + f.name);
    const tile = el("span", "d-file-tile", (f.name.split(".").pop() || "").slice(0, 4).toUpperCase());
    tile.dataset.tint = tint;
    const meta = el("span", "d-file-meta");
    meta.append(el("b", "", f.name), el("small", "", kind + " · " + dmSize(f.size || 0)));
    const dl = el("span", "d-file-dl");
    dl.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 3v10m0 0-4-4m4 4 4-4M4 16h12"/></svg>';
    card.append(tile, meta, dl);
    card.addEventListener("click", () => dmFileSave(f));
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
