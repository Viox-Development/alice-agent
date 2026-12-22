"use strict";

/* ALICE Lumière's desktop page: what fills index.html. The rail (scenes and chats), the talk, Focus and its task pages,
   Prism, the search window, an open team, the day's cards. Loaded after app.js, ui.js, projects.js, tasks.js and
   pane.js, whose renderers of the same name it replaces, and before main.js starts the app. lumiere.css draws it. */

const LUM = { pageTask: null };

function luAgo(ts) {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return _("now");
  if (s < 3600) return _("{n} min ago", { n: Math.floor(s / 60) });
  if (s < 86400) return _("{n} h ago", { n: Math.floor(s / 3600) });
  if (s < 7 * 86400) return _("{n} days ago", { n: Math.floor(s / 86400) });
  if (s < 14 * 86400) return _("last week");
  return new Date(ts * 1000).toLocaleDateString(ALICE_LOCALE, { day: "numeric", month: "short" });
}
function luShort(ts) {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 3600) return _("{n} m", { n: Math.max(1, Math.floor(s / 60)) });
  if (s < 86400) return _("{n} h", { n: Math.floor(s / 3600) });
  return _("{n} d", { n: Math.floor(s / 86400) });
}
// A small square button that is only an icon; icon is one of app.js's IC paths or a name from icons.js.
function luIconBtn(icon, label, onClick) {
  const b = el("button", "lu-ib is-sm");
  b.type = "button";
  b.title = label;
  b.setAttribute("aria-label", label);
  b.appendChild(icon.startsWith("<") ? svg(icon) : atIc(icon));
  b.addEventListener("click", (e) => { e.stopPropagation(); onClick(e); });
  return b;
}
function luActions(root, buttons) {
  const strip = el("div", "lu-acts");
  for (const [icon, label, fn] of buttons) strip.appendChild(luIconBtn(icon, label, fn));
  root.appendChild(strip);
  return strip;
}
// The small lit square an icon sits in; k is its colour ([data-k] in lumiere.css).
function luTile(icon, k, tag) {
  const t = el(tag || "span", "lu-tile");
  t.dataset.k = k;
  t.appendChild(atIc(icon));
  return t;
}
// Something that acts like a button but holds other content: a click, Enter or Space opens it.
function luOpens(node, go) {
  node.setAttribute("role", "button");
  node.tabIndex = 0;
  node.addEventListener("click", go);
  node.addEventListener("keydown", (e) => {
    if (e.target !== node || (e.key !== "Enter" && e.key !== " ")) return;
    e.preventDefault();
    go(e);
  });
}

/* ================================================================== messages */
// Yours: a bubble at the end of the line. Its time and its buttons show under it when the pointer is on it.
function luMine(text, time) {
  const root = el("article", "turn-user lu-turn");
  root.setAttribute("aria-label", _("You"));
  root.dataset.say = text;
  const bubble = el("div", "lu-mine");
  bubble.tabIndex = -1;
  const words = el("div", "lu-mine-t");
  words.appendChild(document.createTextNode(text));
  bubble.appendChild(words);
  root.appendChild(bubble);
  if (time) root.dataset.time = time;
  return { root, bubble, words };
}
function luMineActs(root, acts) {
  const strip = luActions(root, acts);
  strip.classList.add("is-mine");
  if (root.dataset.time) strip.prepend(el("time", "", root.dataset.time));
}
function addUser(text, mi, images) {
  const { root, bubble, words } = luMine(text, new Date().toLocaleTimeString(ALICE_LOCALE, { hour: "2-digit", minute: "2-digit" }));
  root.dataset.mi = mi === undefined || mi === null ? "" : String(mi);  // ALICE's reactions find their bubble by it
  if (images && images.length) {
    const th = el("div", "thumbs");
    for (const src of images) {
      const img = el("img");
      img.alt = "";
      img.src = src.startsWith("data:") ? src : "data:image/png;base64," + src;
      img.addEventListener("click", () => showImage(img.src));
      th.appendChild(img);
    }
    words.before(th);
    words.hidden = !text;
  }
  const acts = [["copy", _("Copy"), () => copyText(text)]];
  if (mi !== undefined && mi !== null) {
    acts.push([IC.edit, _("Edit"), () => editInline(root, text, mi)]);
    acts.push([IC.rewind, _("Rewind"), () => rewindTo(mi, false)]);
    bubble.addEventListener("dblclick", () => editInline(root, text, mi));
  }
  luMineActs(root, acts);
  return add(root, true);
}

// Hers: her words on a quiet sheet. The thought, the steps and the files of a turn stand around it.
function luHers() {
  const root = el("article", "turn-ai lu-turn");
  root.setAttribute("aria-label", "ALICE");
  const sheet = el("div", "lu-hers");
  const prose = el("div", "prose");
  sheet.appendChild(prose);
  root.appendChild(sheet);
  return { root, prose, sheet };
}
function ensureAi() {
  if (S.cur) return S.cur;
  hideWorking();
  const { root, prose, sheet } = luHers();
  add(root);
  S.cur = { root, prose, sheet, text: "", thought: null, tStart: 0, raf: false };
  return S.cur;
}
function addAiStatic(text) {
  const { root, prose } = luHers();
  setMd(prose, text);
  aiActions(root, text, "");
  add(root);
}
function aiActions(root, text, source) {
  const strip = luActions(root, [
    ["copy", _("Copy"), () => copyText(text)],
    [IC.down, _("Didn't like it"), () => luDislike(root, strip, text)],
  ]);
  if (source) strip.appendChild(el("span", "lu-source", source));
}
function luDislike(root, strip, text) {
  if (strip.querySelector(".fb-note")) return;
  let say = "";
  for (let n = root.previousElementSibling; n; n = n.previousElementSibling) {
    if (n.classList.contains("turn-user")) { say = n.dataset.say || ""; break; }
  }
  const note = el("input", "fb-note");
  note.type = "text";
  note.placeholder = _("What didn't you like? (optional) Enter");
  const send = () => api("/api/feedback", { say, reply: text, note: note.value.trim() }).then((r) => {
    note.remove();
    toast(r && r.ok ? _("Saved, we'll work on it") : _("could not save"));
  });
  note.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); if (e.key === "Escape") note.remove(); });
  strip.appendChild(note);
  note.focus();
}
function onThinking(t) {
  const c = ensureAi();
  if (!c.thought) {
    const d = el("details", "thought lu-thought");
    const sum = el("summary");
    sum.append(atIc("chevron-right"), el("span", "shimmer", _("Thinking")));
    const body = el("div", "tbody");
    d.append(sum, body);
    c.root.insertBefore(d, c.sheet);
    c.thought = { d, sum, body, text: "" };
    c.tStart = performance.now();
  }
  c.thought.text += t;
  c.thought.body.textContent = c.thought.text;
  toBottom();
}
// Tool calls fold into one line, "4 steps"; the rows open under it.
function makeSteps() {
  const box = el("div", "steps lu-steps collapsed");
  const head = el("button", "steps-head");
  head.type = "button";
  const label = el("b", "", _("Working"));
  const meta = el("span", "lu-steps-meta");
  const errs = el("em");
  head.append(atIc("chevron-right"), label, errs, meta);
  head.setAttribute("aria-expanded", "false");
  head.addEventListener("click", () => {
    box.classList.toggle("collapsed");
    head.setAttribute("aria-expanded", String(!box.classList.contains("collapsed")));
  });
  const body = el("div", "steps-body");
  box.append(head, body);
  box._t = label; box._e = errs; box._meta = meta; box._body = body; box._t0 = performance.now();
  return box;
}
function updateSteps(box) {
  if (!box || !box._body) return;
  const tools = Array.from(box._body.querySelectorAll(".tool"));
  const running = tools.filter((x) => x.classList.contains("running")).length;
  const errs = tools.filter((x) => x.classList.contains("err")).length;
  box.classList.toggle("running", running > 0);
  box.classList.toggle("has-err", errs > 0);
  box._t.textContent = tools.length === 1 ? _("1 step") : _("{n} steps", { n: tools.length });
  box._t.classList.toggle("shimmer", running > 0);
  // ALICE's loader in front of the label while a step runs
  if (!box._ld) { box._ld = el("span", "lu-loader lu-loader-inline"); box._t.before(box._ld); }
  box._ld.hidden = !running;
  box._e.textContent = errs ? (errs === 1 ? _("1 error") : _("{n} errors", { n: errs })) : "";
  box._meta.textContent = !running && box._t1 && box._t1 > box._t0 ? fmtDur((box._t1 - box._t0) / 1000) : "";
}
function collapseSteps() {
  for (const b of $$(".steps")) {
    if (b._done) continue;
    b._done = true;
    if (!PREFS.verbose) b.classList.add("collapsed");
  }
}

/* ================================================================== the rail: chats and scenes */
function drawSessions() {
  const nav = $("#sessions");
  nav.replaceChildren();
  const f = LUM.filter || "all";
  const running = new Set(S.status.running || []);
  const rows = (S.sessions || []).filter((s) => f === "all" || (f === "running" && (running.has(s.id) || (s.id === S.sid && S.busy)))
    || (f === "pinned" && s.pinned) || (f === "here" && s.cwd === S.status.cwd));
  $("#sessAll").hidden = rows.length <= 12;
  if (!rows.length) {
    nav.appendChild(el("li", "lu-none", _("No chats yet")));
    drawChatTitle();
    return;
  }
  const ordered = [...rows.filter((s) => s.pinned), ...rows.filter((s) => !s.pinned)];
  for (const s of LUM.allSessions ? ordered : ordered.slice(0, 12)) nav.appendChild(luChatRow(s, running.has(s.id)));
  markSessions();
  drawChatTitle();
}
// A chat in the rail: what it is about, then when it moved last and in which folder. One on the account (cloud.js)
// has a cloud, opens through the account and can't be renamed there yet.
function luChatRow(s, busy) {
  const cloud = s.host === "cloud";
  const folder = cloud ? _("Cloud") : (s.cwd || "").split(/[\\/]/).filter(Boolean).pop() || "";
  const li = el("li");
  const a = el("div", "sess" + (cloud ? " is-cloud" : ""));
  a.dataset.id = s.id;
  a.setAttribute("aria-label", s.title || _("(empty)"));
  a.title = cloud ? `${s.title}\n${_("Cloud chat: runs on your ALICE account, even with this PC off")}` : `${s.title}\n${s.cwd}`;
  const t = el("span", "lu-past-t");
  t.appendChild(el("b", "st lu-cut", s.title || _("(empty)")));
  const sub = el("small", "lu-cut");
  if (busy) sub.append(el("span", "lu-loader lu-loader-inline"), el("span", "is-run", _("Working")));
  else sub.append(luAgo(s.updated));
  if (folder) sub.append(" · " + folder);
  t.appendChild(sub);
  a.append(atIc(cloud ? "cloud" : "code-xml"), t);
  if (s.unread) a.appendChild(el("span", "lu-dot"));
  const more = luIconBtn("ellipsis", _("Chat actions"), () => (cloud ? cloudMenu : sessionMenu)(more, s));
  a.appendChild(more);
  luOpens(a, (e) => { if (!e.target.closest("input")) (cloud ? openCloud : resume)(s.id); });
  if (!cloud) {
    a.addEventListener("keydown", (e) => { if (e.key === "F2") renameSession(s); });
    a.addEventListener("dblclick", (e) => { e.preventDefault(); renameSession(s); });
  }
  li.appendChild(a);
  return li;
}
function markSessions() {
  const running = new Set(S.status.running || []);
  $$(".sess").forEach((b) => {
    const on = b.dataset.id === S.status.session;
    b.classList.toggle("active", on);
    if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    b.classList.toggle("running", running.has(b.dataset.id));
  });
}

// Projects are work, so they are in Focus; the rail lists the scenes: chats kept for one topic (luDrawScenes, below).
function drawProjects() {
  const rows = S.projects || [];
  $("#projDot").hidden = !rows.some((p) => p.questions || (p.members || []).some((m) => m.status === "review"));
  luDrawScenes();
}

/* ================================================================== Focus: the list and a task's page */
// What a state looks like: its icon and its colour. A row's kind is one of these.
const LU_STATE = { needs: ["hand", "orange"], err: ["triangle-alert", "red"], run: ["loader-circle", "blue"], wait: ["clock", "blue"], ready: ["check", "green"],
  idle: ["clock", "gray"], off: ["circle-pause", "gray"], done: ["check", "gray"], idea: ["lightbulb", "violet"], timed: ["calendar-clock", "blue"] };
// The groups of a list, top to bottom, with the colour of their title: side.js reads the same order for "3 of 18".
function luLots(tab) {
  const rows = paneRows();
  if (tab === "needs") return [["idea", _("Suggested"), "violet", rows.filter((r) => r.suggestion)]];
  if (tab === "scheduled") {
    const timed = rows.filter((r) => r.task);
    return [["on", _("Scheduled"), "blue", timed.filter((r) => r.task.enabled)], ["off", _("Not running"), "gray", timed.filter((r) => !r.task.enabled)]];
  }
  const work = rows.filter((r) => !r.task && !r.suggestion);
  const of = (...kinds) => work.filter((r) => kinds.includes(r.kind) && !r.done);
  return [["needs", _("Waiting for you"), "orange", of("needs", "err")], ["run", _("Working"), "blue", of("run", "wait")],
    ["ready", _("Ready for you to look at"), "green", of("ready")], ["rest", _("Finished or stopped"), "gray", work.filter((r) => r.done || r.kind === "off" || r.kind === "idle")]];
}
// The line under a row. Its lot already says the state and the end of the row the time, so a task says only what is new:
// what it asks or why it stopped, otherwise what ALICE last did.
function luSays(r) {
  const w = r.work;
  if (!w || r.done) return [r.meta[0], r.meta[1]].filter(Boolean).join(" · ");
  const last = (w.activity && w.activity.text) || w.summary || "";
  const own = w.reason && !(w.outcome === "needs_user" && last) ? w.reason : "";
  return own || last || r.meta[1] || r.meta[0];
}
function drawPane() {
  const list = $("#tpList");
  for (const t of $$("#tasksPane [data-tp]")) t.setAttribute("aria-selected", String(t.dataset.tp === PANE.tab));
  list.replaceChildren();
  const lots = luLots(PANE.tab).filter((l) => l[3].length);
  if (!lots.length) {
    list.appendChild(el("li", "lu-none is-big", PANE.tab === "needs"
      ? _("No suggestions. ALICE adds jobs she could do for you here as she finds them.")
      : PANE.tab === "scheduled" ? _("No scheduled tasks.")
        : _("No tasks yet. Give ALICE a job; work that takes more than one answer shows up here.")));
  }
  for (const [id, title, k, rows] of lots) {
    const open = !PANE.closed[id];
    const head = el("li", "lu-lot");
    head.dataset.k = k;
    const b = el("button");
    b.type = "button";
    b.setAttribute("aria-expanded", String(open));
    b.append(el("span", "", title), el("small", "", String(rows.length)), atIc("chevron-right"));
    b.addEventListener("click", () => { PANE.closed[id] = open; drawPane(); });
    head.appendChild(b);
    list.appendChild(head);
    if (open) for (const r of rows) list.appendChild(paneRow(r));
  }
  if (LUM.pageTask) {
    const r = paneRows().find((x) => x.key === LUM.pageTask);
    if (r) taskPage(r); else closeTaskPage();
  }
}
// One line of work: the state's tile, what it is, when it moved, what it says now. o: key, title, icon, k, when, says,
// bar ([done, all]), current, mark ([label, run]) makes the tile a button, menu(anchor), open().
function luJob(o) {
  const li = el("li", "lu-job");
  li.dataset.k = o.k;
  if (o.key) li.dataset.key = o.key;
  if (o.current) li.setAttribute("aria-current", "true");
  const tile = luTile(o.icon, o.k, o.mark ? "button" : "span");
  if (o.mark) {
    tile.type = "button";
    tile.title = o.mark[0].split(",")[0];
    tile.setAttribute("aria-label", o.mark[0]);
    tile.addEventListener("click", (e) => { e.stopPropagation(); o.mark[1](); });
  }
  const body = el("div", "lu-job-b");
  body.setAttribute("aria-label", [o.title, o.says].filter(Boolean).join(", "));
  body.append(el("b", "lu-cut", o.title), el("time", "", o.when || ""), el("p", "lu-cut", o.says || ""));
  if (o.bar) {
    const bar = el("div", "lu-bar");
    bar.setAttribute("role", "img");
    bar.setAttribute("aria-label", _("{i} of {n}", { i: o.bar[0], n: o.bar[1] }));
    for (let i = 0; i < o.bar[1]; i++) bar.appendChild(el("i", i < o.bar[0] ? "on" : ""));
    body.appendChild(bar);
  }
  luOpens(body, () => o.open(body));
  li.append(tile, body);
  if (o.menu) {
    const more = luIconBtn("ellipsis", _("More"), () => o.menu(more));
    li.appendChild(more);
  }
  return li;
}
function paneRow(r) {
  const look = r.done ? "done" : r.suggestion ? "idea" : r.task && r.kind !== "run" && r.kind !== "err" && r.kind !== "needs" ? (r.task.enabled ? "timed" : "off") : r.kind;
  const [icon, k] = LU_STATE[look] || LU_STATE.idle;
  const mark = r.work ? (r.done ? [_("Mark as not done, {title}", { title: r.title }), () => luWorkReopen(r.work)] : [_("Mark as done, {title}", { title: r.title }), () => luWorkDone(r.work)])
    : r.suggestion ? [_("Start, {title}", { title: r.title }), () => luSuggestion(r.suggestion, "accept")]
      : r.task ? [_("Run now") + ", " + r.title, () => taskCall("run", { id: r.task.id }).then(taskAfter(_("started")))] : null;
  // a plan of a few steps shows as a bar; a longer one is a line of dust
  const [done, all] = (r.kind === "run" && r.work && r.work.plan) || [0, 0];
  return luJob({ key: r.key, title: r.title || _("(untitled)"), icon, k, when: r.ago ? luShort(r.ago) : "",
    says: luSays(r),
    bar: all > 1 && all <= 12 ? [done, all] : null, current: LUM.pageTask === r.key, mark,
    menu: (anchor) => luTaskMenu(anchor, r), open: (body) => (r.task ? luScheduleCard(body, r.task) : taskPage(r)) });
}
// The page itself is side.js's (ldTaskPage); this opens its frame and names it.
function taskPage(r) {
  LUM.pageTask = r.key;
  $("#taskPage").hidden = false;
  app.classList.add("task-page-open");
  // the narrow pane: the page covers the list, which must not take clicks; the Focus page has them side by side
  $("#tasksPane").inert = !app.classList.contains("tasks-max");
  $("#tpPageTitle").textContent = r.title || _("(untitled)");
  const says = r.work ? (r.done ? _("Mark as not done") : _("Mark as done")) : r.suggestion ? _("Start") : _("Run now");
  $("#tpDone").hidden = !(r.work || r.suggestion || r.task);
  $("#tpDone").title = says;
  $("#tpDone").setAttribute("aria-label", says);
  drawPaneMarks();
}
function drawPaneMarks() {
  for (const li of $$("#tpList .lu-job")) {
    if (li.dataset.key === LUM.pageTask) li.setAttribute("aria-current", "true"); else li.removeAttribute("aria-current");
  }
}
function closeTaskPage() {
  LUM.pageTask = null;
  $("#taskPage").hidden = true;
  app.classList.remove("task-page-open");
  $("#tasksPane").inert = false;
  drawPaneMarks();
}
/* ================================================================== search: one window for chats, scenes, tasks, pages */
const FIND = { items: [], shown: [], sel: 0 };
const FIND_ICON = { chat: "message-circle", task: "list-checks", page: "house", action: "terminal" };
function findItems() {
  // Chats, scenes, tasks (projects among them) and pages. ALICE's commands (theme, model, mode, compact...) are found
  // here too once you type: Ctrl+K is this window, nothing is lost.
  const items = [];
  for (const c of luScenes()) items.push({ kind: "chan", tint: c.channel.tint, label: c.title || _("(untitled)"), go: () => resume(c.id) });
  for (const r of paneRows()) {
    items.push({ kind: "task", label: r.title || _("(untitled)"), note: r.kind === "needs" ? r.meta[0] : "", go: () => { paneOpen(true); taskPage(r); } });
  }
  for (const s of (S.sessions || []).filter((x) => !x.channel)) items.push({ kind: "chat", label: s.title || _("(empty)"), go: () => resume(s.id) });
  items.push({ kind: "page", label: "ALICE", icon: "sun", go: () => goSection("chat") });
  items.push({ kind: "page", label: _("Focus"), icon: "list-checks", go: () => goSection("tasks") });
  items.push({ kind: "page", label: _("Prism"), icon: "triangle", go: () => goSection("projects") });
  items.push({ kind: "page", label: _("New scene"), icon: "plus", go: () => luSceneDialog(null) });
  for (const [k, l] of SETTINGS_TABS) items.push({ kind: "page", label: l, icon: "settings", settings: true, go: () => showSettings(k) });
  for (const a of paletteItems()) {
    if (a.group === _("Chats") || a.group === _("Go to")) continue;
    items.push({ kind: "action", group: a.group, label: a.label, hint: a.hint || "", key: a.key || "", go: a.run, onlyAsked: true });
  }
  return items;
}
const FIND_KIND = () => ({ chat: _("Session"), chan: _("Scene"), task: _("Task"), page: _("Page"), action: _("Command") });
function drawFind() {
  const q = $("#findInput").value.trim().toLocaleLowerCase(ALICE_LOCALE);
  const hit = (it) => (it.label + " " + (it.group || "") + " " + (it.hint || "")).toLocaleLowerCase(ALICE_LOCALE).includes(q);
  FIND.shown = FIND.items.filter((it) => (q ? hit(it) : !it.onlyAsked)).slice(0, 50);
  FIND.sel = Math.min(FIND.sel, Math.max(0, FIND.shown.length - 1));
  const ul = $("#findList");
  ul.replaceChildren();
  const kinds = FIND_KIND();
  FIND.shown.forEach((it, i) => {
    const li = el("li", "lu-find-row");
    li.id = "find" + i;
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", String(i === FIND.sel));
    li.appendChild(it.kind === "chan" ? luSceneTile(it.tint) : atIc(it.icon || FIND_ICON[it.kind]));
    const name = el("span", "lu-cut", it.label);
    name.title = it.label;
    li.appendChild(name);
    if (it.note) li.appendChild(el("span", "lu-find-note", it.note));
    li.appendChild(el("small", "", it.kind === "action" ? (it.key ? it.group + " · " + it.key : it.group) : kinds[it.kind]));
    li.setAttribute("aria-label", [it.label, it.note, kinds[it.kind]].filter(Boolean).join(", "));
    li.addEventListener("mousemove", () => { if (FIND.sel !== i) { FIND.sel = i; drawFind(); } });
    li.addEventListener("click", () => pickFind(i));
    ul.appendChild(li);
  });
  $("#findInput").setAttribute("aria-activedescendant", FIND.shown.length ? "find" + FIND.sel : "");
  const at = ul.children[FIND.sel];
  if (at) at.scrollIntoView({ block: "nearest" });
  if (!FIND.shown.length) ul.appendChild(el("li", "lu-none", _("No results")));
}
function openFind() {
  FIND.items = findItems();
  FIND.sel = 0;
  $("#findInput").value = "";
  $("#findLayer").hidden = false;
  drawFind();
  setTimeout(() => $("#findInput").focus(), 0);
}
function closeFind() { $("#findLayer").hidden = true; }
function pickFind(i) {
  const it = FIND.shown[i];
  closeFind();
  if (!it) return;
  // Opened over Settings: a chat, a page or a panel picked here would open behind it. Another Settings page just shows
  // in it, and a choice (theme, mode, thinking, model) leaves it open.
  const stays = it.settings || [_("Theme"), _("Permission mode"), _("Thinking level"), _("Model")].includes(it.group);
  if (!stays && !$("#setLayer").hidden) closeSettingsWindow();
  it.go();
}

/* ================================================================== dictation */
const DICT = { rec: null, chunks: [] };
async function luDictate() {
  const mic = $("#micBtn");
  if (DICT.rec) { DICT.rec.stop(); return; }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch (e) { toast(_("The microphone can't be used: {error}", { error: e.message || e.name })); return; }
  DICT.chunks = [];
  const rec = new MediaRecorder(stream);
  DICT.rec = rec;
  mic.classList.add("is-on");
  mic.setAttribute("aria-pressed", "true");
  rec.ondataavailable = (e) => { if (e.data.size) DICT.chunks.push(e.data); };
  rec.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop());
    DICT.rec = null;
    mic.classList.remove("is-on");
    mic.setAttribute("aria-pressed", "false");
    const blob = new Blob(DICT.chunks, { type: rec.mimeType || "audio/webm" });
    if (!blob.size) return;
    toast(_("Transcribing…"));
    const b64 = await new Promise((res) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1] || ""); r.readAsDataURL(blob); });
    const r = await api("/api/transcribe", { audio: b64, mime: blob.type });
    if (!r || !r.ok || !r.text) { toast((r && r.error) || _("Couldn't make out the audio")); return; }
    input.value = (input.value ? input.value.replace(/\s*$/, " ") : "") + r.text;
    autosize();
    input.focus();
  };
  rec.start();
  toast(_("Listening… press the microphone again to stop"));
}

/* ================================================================== wiring */
const _markSection = markSection;
markSection = function (sec) {  // eslint-disable-line no-func-assign
  _markSection(sec);
  if (!(sec in SECTIONS)) LUM.lastSec = sec;
  // ui.js names the rail's list after the open page; here it is always the scenes
  $("#sideTitle").textContent = _("Scenes");
  luMarkNav(sec);
};
// The rail's row of the open page.
function luMarkNav(sec) {
  for (const b of $$("#rail [data-sec]")) {
    if (b.dataset.sec === sec) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
}

(() => {
  for (const t of $$("#tasksPane [data-tp]")) t.addEventListener("click", () => { PANE.tab = t.dataset.tp; drawPane(); });
  const add = $("#tpAdd"), addGo = $("#tpAddGo");
  const syncAdd = () => { addGo.disabled = !add.value.trim(); };
  add.addEventListener("input", syncAdd);
  $("#tpForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = add.value.trim();
    if (!v) return;
    add.value = "";
    syncAdd();
    luQuickTask(v);
  });
  $("#paneClose").addEventListener("click", () => luPaneClose());
  $("#tpBack").addEventListener("click", closeTaskPage);
  // the open task's row, read when a button of its page is pressed
  const open = () => paneRows().find((x) => x.key === LUM.pageTask);
  $("#tpChat").addEventListener("click", () => {
    const r = open();
    closeTaskPage();
    if (r && r.work) resume(r.work.id); else goSection("chat");
  });
  $("#tpDone").addEventListener("click", () => {
    const r = open();
    if (!r) return;
    if (r.done) luWorkReopen(r.work);
    else if (r.work) luWorkDone(r.work).then((x) => { if (x) closeTaskPage(); });
    else if (r.suggestion) luSuggestion(r.suggestion, "accept");
    else if (r.task) taskCall("run", { id: r.task.id }).then(taskAfter(_("started")));
  });
  $("#tpMenu").addEventListener("click", (e) => { const r = open(); e.stopPropagation(); if (r) luTaskMenu($("#tpMenu"), r); });
  const reply = $("#tpReply"), send = $("#tpSend");
  const fit = () => { reply.style.height = "auto"; reply.style.height = Math.min(reply.scrollHeight, 160) + "px"; send.disabled = !reply.value.trim(); };
  reply.addEventListener("input", fit);
  const answer = async () => {
    const v = reply.value.trim(), r = open();
    if (!v || !r) return;
    reply.value = "";
    fit();
    if (r.approval) taskCall("answer", { id: r.approval.id, decision: "reply", reply: v }).then(taskAfter(_("answer sent")));
    else if (r.suggestion) {  // a note on a suggestion starts it with the note added
      const g = r.suggestion;
      await luWorkAct("dismiss", { id: g.id });
      const s = await luWorkAct("start", { text: g.prompt + "\n\n" + v, title: g.title }, _("Started as a task"));
      if (s && s.id) { LUM.pageTask = "w:" + s.id; drawPane(); }
    } else if (r.work) {
      const x = await api("/api/send", { text: v, sid: r.work.id });
      if (!x || !x.ok) return toast((x && x.error) || _("Could not send"));
      toast(_("Sent to the task"));
      luWorkSoon();
    } else if (r.task) taskDialog(Object.assign({}, r.task, { responsibility: (r.task.responsibility || "") + "\n" + v }));
  };
  reply.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); answer(); } });
  send.addEventListener("click", answer);
  $("#newProjectRow").addEventListener("click", () => luSceneDialog(null));
  // The filter narrows the chats by what they are doing.
  $("#railFilter").addEventListener("click", (e) => {
    e.stopPropagation();
    openMenu($("#railFilter"), (m) => {
      const pick = (v) => { LUM.filter = v; $("#railFilter").classList.toggle("is-on", v !== "all"); drawSessions(); };
      const cur = LUM.filter || "all";
      menuItem(m, cur === "all" ? IC.check : IC.list, _("All chats"), "", () => pick("all"));
      menuItem(m, cur === "running" ? IC.check : IC.bolt, _("Working now"), "", () => pick("running"));
      menuItem(m, cur === "pinned" ? IC.check : IC.pin, _("Pinned"), "", () => pick("pinned"));
      menuItem(m, cur === "here" ? IC.check : IC.folder, _("This folder"), "", () => pick("here"));
    }, "left", true);
  });
  $("#sessAll").addEventListener("click", () => {
    LUM.allSessions = !LUM.allSessions;
    $("#sessAll").textContent = LUM.allSessions ? _("Show less") : _("Show all");
    drawSessions();
  });
  $("#sessSearchBtn").addEventListener("click", openFind);
  $("#findInput").addEventListener("input", () => { FIND.sel = 0; drawFind(); });
  $("#findInput").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); FIND.sel = Math.min(FIND.sel + 1, FIND.shown.length - 1); drawFind(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); FIND.sel = Math.max(FIND.sel - 1, 0); drawFind(); }
    else if (e.key === "Enter") { e.preventDefault(); pickFind(FIND.sel); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeFind(); }
  });
  $("#findLayer").addEventListener("mousedown", (e) => { if (!e.target.closest("#findDlg")) closeFind(); });
  // The microphone: it records, the computer writes it down (/api/transcribe), the text goes into the message box.
  $("#micBtn").addEventListener("click", luDictate);
  $("#railMore").addEventListener("click", (e) => {
    e.stopPropagation();
    openMenu($("#railMore"), (m) => {
      menuItem(m, IC.bolt, _("Automations"), _("Rules, scheduled tasks, notifications"), () => goSection("auto"));
      menuItem(m, IC.term, _("System"), _("Health, core, usage, activity"), () => goSection("system"));
      menuItem(m, IC.plug, _("Connections"), _("Services and keys"), () => goSection("connect"));
    }, "left", true);
  });
})();
/* ================================================================== the Focus page: the pane across the sheet */
// "Focus" in the rail gives the pane the whole sheet, with the open task beside the list.
const _markSectionTasks = markSection;
markSection = function (sec) {  // eslint-disable-line no-func-assign
  const was = app.classList.contains("tasks-max");
  _markSectionTasks(sec);
  const on = sec === "tasks";
  if (on && !was) LUM.paneWas = app.classList.contains("tasks-open");
  app.classList.toggle("tasks-max", on);
  if (on) {
    app.classList.add("tasks-open");
    $("#tasksPane").inert = false;  // the list sits beside the open task and keeps its clicks
    app.classList.remove("in-page");
    $("#pageView").hidden = true;
  } else if (was) {
    app.classList.toggle("tasks-open", !!LUM.paneWas);
    closeTaskPage();
  }
};
showTasks = async function () {  // eslint-disable-line no-func-assign
  if (S.proj) closeProject();
  markSection("tasks");
  luTaskEmpty();
  await loadTasks();
  drawPane();
  if (!LUM.pageTask) { const first = luLots(PANE.tab).flatMap((l) => l[3]).find((x) => !x.project); if (first && !first.task) taskPage(first); }
};
drawTasks = function () {  // eslint-disable-line no-func-assign
  if (app.classList.contains("tasks-open")) drawPane();
};
function luTaskEmpty() {
  if ($("#tpEmpty")) return;
  const box = el("div", "lu-empty");
  box.id = "tpEmpty";
  box.append(el("b", "", _("No task open")), el("p", "", _("Pick a task on the left, or write a new one above the list.")));
  $("#taskPage").after(box);
}
/* ================================================================== Prism: ask for something, find what was made */
const _markSectionCreate = markSection;
markSection = function (sec) {  // eslint-disable-line no-func-assign
  _markSectionCreate(sec);
  const on = sec === "projects" && !S.proj;
  app.classList.toggle("create-max", on);
  $("#createTab").hidden = !on;
  // an open team shares this section: the rail marks no page for it
  if (sec === "projects" && S.proj) luMarkNav("");
  if (on) {
    app.classList.remove("in-page");
    $("#pageView").hidden = true;
  }
};
showProjects = function () {  // eslint-disable-line no-func-assign
  // a channel (open project) and Create share the "projects" section: going to Create leaves the channel
  if (S.proj) closeProject();
  markSection("projects");
  drawCreate();
  loadCreated();
};
// What stands under the message box is what ALICE made and sent (send_file), newest first (alice/work.py keeps the
// list); a click opens the file, its menu has the rest.
LUM.created = null;
async function loadCreated() {
  const r = await api("/api/created");
  if (Array.isArray(r)) { LUM.created = r; drawCreate(); }
  return LUM.created;
}
function luCreatedOpen(f) { return openFile(f); }
function luCreatedMenu(anchor, f) {
  openMenu(anchor, (m) => {
    menuItem(m, IC.expand, _("Open"), "", () => openFile(f));
    menuItem(m, IC.folder, _("Show in folder"), "", () => api("/api/reveal", { path: f.path, folder: true }));
    if (f.sid) menuItem(m, IC.chat, _("Open the chat"), _("Where ALICE made it"), () => resume(f.sid));
    menuItem(m, IC.trash, _("Archive"), _("Leaves Prism; the file stays on disk"), async () => {
      const r = await api("/api/work/action", { action: "archive_file", path: f.path });
      if (!r || r.ok === false) return toast((r && r.error) || _("Didn't work"));
      loadCreated();
    });
  }, "right", true);
}
// A thumbnail shows the file itself: a small sheet with the document's first lines, the picture, or the type's badge.
// Read once per file version (path + time).
LUM.thumbs = LUM.thumbs || {};
function luThumbSheet(r) {
  const sheet = el("div", "lu-thumb-sheet");
  if (r.kind === "office") {
    sheet.innerHTML = DOMPurify.sanitize(r.html || "", { ALLOWED_TAGS: ["h1", "h2", "h3", "h4", "p", "strong", "em", "ul", "li", "table", "tr", "td", "section"], ALLOWED_ATTR: [] });
  } else if (r.kind === "markdown") {
    sheet.replaceChildren(renderMd((r.text || "").slice(0, 1500)));
  } else {
    sheet.classList.add("lu-thumb-code");
    sheet.textContent = (r.text || "").slice(0, 900);
  }
  return sheet;
}
function luTileThumb(box, f) {
  if (!box) return;
  const [, tint] = luFileKind(f.name);
  const wrap = el("div", "lu-thumb");
  box.appendChild(wrap);
  const badge = () => {
    const b = el("span", "lu-thumb-badge", (f.name.split(".").pop() || "").slice(0, 4).toUpperCase());
    b.dataset.tint = tint;
    wrap.replaceChildren(b);
    wrap.classList.add("lu-thumb-plain");
  };
  if (!PREVIEWABLE.test(f.name) || /\.pdf$/i.test(f.name)) return badge();
  const key = f.path + "|" + f.ts;
  const fill = (r) => {
    if (!r || !r.ok) return badge();
    wrap.classList.remove("lu-thumb-plain");
    if (r.kind === "image") { const i = el("img"); i.alt = ""; i.src = `data:${r.mime};base64,${r.b64}`; wrap.replaceChildren(i); return; }
    if (r.kind === "html") return badge();
    const b = el("span", "lu-thumb-badge lu-thumb-corner", (f.name.split(".").pop() || "").slice(0, 4).toUpperCase());
    b.dataset.tint = tint;
    wrap.replaceChildren(luThumbSheet(r), b);
  };
  if (LUM.thumbs[key]) return fill(LUM.thumbs[key]);
  badge();
  api("/api/file_preview?path=" + encodeURIComponent(f.path)).then((r) => {
    if (r && r.ok && r.kind !== "image") delete r.b64;
    LUM.thumbs[key] = r;
    fill(r);
  });
}
function drawCreate() {
  if (!app.classList.contains("create-max")) return;
  const grid = $("#createGrid");
  const rows = LUM.created || [];
  const shown = LUM.allProjects ? rows : rows.slice(0, 12);
  // the same tiles: leave them be (a redraw under the mouse cancels the click it is in the middle of)
  const key = JSON.stringify([ALICE_LOCALE, !!LUM.allProjects, shown.map((f) => [f.path, f.size, f.ts])]);
  if (key === LUM.createKey && grid.childElementCount) { if (shown.length) LUM.createFresh = false; return; }
  LUM.createKey = key;
  grid.dataset.empty = LUM.created ? _("Nothing here yet. The documents, pages and files ALICE makes for you show up here.") : "…";
  grid.replaceChildren();
  for (const f of shown) {
    const li = el("li", "lu-file");
    li.title = f.path;
    const look = el("span", "lu-file-look");
    luTileThumb(look, f);
    const t = el("span", "lu-file-t");
    t.append(el("b", "lu-cut", f.name), el("small", "lu-cut", [luFileKind(f.name)[0], fmtSize(f.size || 0), luAgo(f.ts)].filter(Boolean).join(" · ")));
    const open = el("div", "lu-file-b");
    open.setAttribute("aria-label", f.name);
    open.append(look, t);
    luOpens(open, () => luCreatedOpen(f));
    const more = luIconBtn("ellipsis", _("More options for {name}", { name: f.name }), () => luCreatedMenu(more, f));
    li.append(open, more);
    grid.appendChild(li);
  }
  // the first tiles of this opening grow in one after another (the files arrive after the page has opened)
  if (LUM.createFresh && shown.length) { LUM.createFresh = false; atEnter(grid); }
  const all = $("#createAll");
  all.hidden = rows.length <= 12;
  all.textContent = LUM.allProjects ? _("Show less") : _("Show all");
}
// A kind stands in front of the text ("Web page x"); Enter hands the request to ALICE, who makes it as a task (and
// starts an agent team for a big one, as she does for any message).
const LU_KINDS = {
  doc: { label: _("Document"), icon: "file-text", tint: "blue", ask: _("Make a document") },
  site: { label: _("Web page"), icon: "globe", tint: "orange", ask: _("Make a web page") },
  sheet: { label: _("Spreadsheets"), icon: "table", tint: "aqua", ask: _("Make a spreadsheet") },
  deck: { label: _("Presentation"), icon: "presentation", tint: "yellow", ask: _("Make a presentation") },
  data: { label: _("Data"), icon: "chart-line", tint: "violet", ask: _("Make a data analysis") },
  design: { label: _("Design"), icon: "palette", tint: "violet", ask: _("Make a design") },
};
function luCreateKind(kind) {
  LUM.createKind = LU_KINDS[kind] ? kind : "";
  const k = LU_KINDS[LUM.createKind];
  const pill = $("#createPill");
  pill.hidden = !k;
  for (const b of $$("#createKinds [data-kind]")) b.setAttribute("aria-pressed", String(b.dataset.kind === LUM.createKind));
  if (!k) return;
  pill.dataset.k = k.tint;
  setIcon($("#createKindIcon"), k.icon);
  $("#createKindLabel").textContent = k.label;
}
function luCreateGo() {
  const inp = $("#createInput");
  const v = inp.value.trim();
  const k = LU_KINDS[LUM.createKind];
  if (!v && !k) { inp.focus(); return; }
  const text = k ? (v ? `${k.ask}: ${v}` : k.ask) : v;
  inp.value = "";
  inp.dispatchEvent(new Event("input"));
  luCreateKind("");
  // what is asked for here starts as a task: you land on its page in Focus and follow it there
  luWorkAct("start", { text, title: text.split("\n")[0].slice(0, 80) }, _("Started as a task")).then((r) => {
    if (!r || !r.id) return;
    goSection("tasks");
    PANE.tab = "all";
    LUM.pageTask = "w:" + r.id;
    drawPane();
  });
}
(() => {
  const inp = $("#createInput");
  const sync = () => {
    inp.style.height = "auto";
    inp.style.height = Math.min(inp.scrollHeight, 200) + "px";
    $("#createSend").disabled = !inp.value.trim() && !LUM.createKind;
  };
  inp.addEventListener("input", sync);
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); luCreateGo(); }
    else if (e.key === "Backspace" && !inp.value && LUM.createKind) { luCreateKind(""); sync(); }
  });
  $("#createSend").addEventListener("click", luCreateGo);
  $("#createKindX").addEventListener("click", () => { luCreateKind(""); sync(); inp.focus(); });
  for (const [id, k] of Object.entries(LU_KINDS)) {
    const b = el("button", "lu-kind");
    b.type = "button";
    b.dataset.kind = id;
    b.dataset.k = k.tint;
    b.setAttribute("aria-pressed", "false");
    b.append(atIc(k.icon), el("span", "", k.label));
    b.addEventListener("click", () => { luCreateKind(LUM.createKind === id ? "" : id); sync(); inp.focus(); });
    $("#createKinds").appendChild(b);
  }
  $("#createAll").addEventListener("click", () => { LUM.allProjects = !LUM.allProjects; drawCreate(); });
})();

/* ================================================================== an open team (a project) */
// A team opens as a conversation: its name and options over the talk, the chosen agent's messages in it, the message
// box writing to that agent, and the team in the side pane. projects.js still builds everything (answers, review,
// council, diff) in #projectView; only its frame is this page's.
chatBubble = function (text) {  // eslint-disable-line no-func-assign
  const { root } = luMine(text);
  luMineActs(root, [["copy", _("Copy"), () => copyText(text)]]);
  return root;
};
chatAi = function (text) {  // eslint-disable-line no-func-assign
  const { root, prose } = luHers();
  setMd(prose, text);
  aiActions(root, text, "");
  return root;
};
// a team message is a reply in the thread, its sender named above it (system notes stay a quiet line)
const _msgCard = msgCard;
msgCard = function (from, to, text) {  // eslint-disable-line no-func-assign
  if (from === "sistem" || from === "kullanıcı") return _msgCard(from, to, text);
  const { root, prose, sheet } = luHers();
  const who = el("div", "lu-from",
    (from === "alice" ? "Alice" : from) + (to && to !== "alice" ? " → " + to : ""));
  sheet.before(who);
  if (from === "kullanıcı") text = text.replace(/^Sorduğun soruya cevap \([\s\S]*?\): /, "");
  setMd(prose, text);
  aiActions(root, text, "");
  return root;
};
// an agent's tool calls fold into the "N steps" line, as in a chat
const _buildFeed = buildFeed;
buildFeed = function (history, isLead) {  // eslint-disable-line no-func-assign
  const out = _buildFeed(history, isLead);
  if (rawView()) return out;
  const res = [];
  let box = null;
  const isTool = (n) => n.classList && ["tool", "tool-group", "todo"].some((c) => n.classList.contains(c));
  for (const n of out) {
    if (isTool(n)) {
      if (!box) { box = makeSteps(); box._done = true; res.push(box); }
      box._body.appendChild(n);
    } else { box = null; res.push(n); }
  }
  for (const b of res) if (b._body) updateSteps(b);
  return res;
};
const LU_TEAM_KIND = { running: "run", waiting: "wait", asking: "needs", review: "needs", failed: "err", stopped: "err", done: "ready", queued: "idle", idle: "idle" };
// The bar over an open team or a scene: its name, a quiet line, its options; the name opens and closes the pane.
function luTopHead() {
  let h = $("#chanHead");
  if (h) return h;
  h = el("div", "lu-scene-head");
  h.id = "chanHead";
  const door = el("button", "lu-scene-door");
  door.type = "button";
  door.title = _("Show or hide the side pane");
  door.append(el("span", "lu-scene-mark"), el("b", "lu-cut"));
  door.addEventListener("click", () => {
    if (!S.proj) { luPaneToggle(); return; }
    LUM.chanPaneHidden = !LUM.chanPaneHidden;
    app.classList.toggle("chan-pane-off", LUM.chanPaneHidden);
  });
  const sub = el("span", "lu-cut");
  sub.id = "chanSub";
  const more = luIconBtn("ellipsis", _("Options"), () => (S.proj ? luTeamMenu : luSceneMenu)(more));
  h.append(door, sub, more);
  $("#headTitle").appendChild(h);
  return h;
}
function luHeadName(title, mark) {
  const h = luTopHead();
  h.querySelector("b").textContent = title;
  h.querySelector(".lu-scene-mark").replaceChildren(mark);
}
// The team's options: the project's buttons (add an agent, resume / stop) and the rest of its menu
function luTeamMenu(anchor) {
  const acts = [...document.querySelectorAll("#projectView .pv-actions > .btn")];
  const pvMore = $("#projectView .pv-more");
  const agentActs = [...document.querySelectorAll("#projectView .pv-detail .pd-head .btn")];
  const who = ($("#projectView .pv-detail .pd-name b") || {}).textContent || "";
  openMenu(anchor, (m) => {
    const ICON = { [_("Add an agent")]: IC.plus, [_("Resume")]: IC.play || IC.bolt, [_("Stop")]: IC.stop || IC.x };
    if (agentActs.length) {
      m.appendChild(el("div", "lu-menu-head", who));
      for (const b of agentActs) menuItem(m, b.classList.contains("on") ? IC.check : null, b.textContent.trim(), b.title || "", () => b.click());
      m.appendChild(el("div", "lu-menu-sep"));
      m.appendChild(el("div", "lu-menu-head", _("Team")));
    }
    for (const b of acts) menuItem(m, ICON[b.textContent.trim()] || IC.bolt, b.textContent.trim(), b.title || "", () => b.click());
    if (pvMore) {
      menuItem(m, IC.list, _("Project details"), _("Lead, settings, council, delete"), () => {
        pvMore.getBoundingClientRect = () => anchor.getBoundingClientRect();
        pvMore.click();
      });
    }
  }, "left", true);
}
function luTeamRow(th) {
  const name = (th.querySelector(".th-top b") || th).textContent.trim();
  const stEl = th.querySelector(".th-top small");
  const st = stEl ? ([...stEl.classList].find((c) => c.startsWith("st-")) || "").slice(3) : "";
  const nav = th.classList.contains("nav");
  const [icon, k] = nav ? ["users", "gray"] : LU_STATE[LU_TEAM_KIND[st] || "idle"];
  const says = [stEl && !nav ? stEl.textContent.trim() : "", (th.querySelector(".th-last") || {}).textContent || ""].filter(Boolean).join(" · ");
  return luJob({ title: name, icon, k, when: nav && stEl ? stEl.textContent.trim() : "", says, current: th.classList.contains("sel"), open: () => th.click() });
}
function luTeamPane() {
  let box = $("#chanPane");
  if (!box) {
    box = el("div", "lu-jobs-side");
    box.id = "chanPane";
    const ul = el("ul", "lu-jobs");
    ul.id = "chanList";
    box.appendChild(ul);
    $("#tasksPaneWrap").after(box);
  }
  const ul = $("#chanList");
  ul.replaceChildren();
  for (const node of document.querySelectorAll("#projectView .pv-threads > *")) {
    if (node.classList.contains("th-sec")) {
      const open = !node.classList.contains("closed");
      const li = el("li", "lu-lot");
      const b = el("button");
      b.type = "button";
      b.setAttribute("aria-expanded", String(open));
      b.append(el("span", "", (node.querySelector("span") || node).textContent), el("small", "", (node.querySelector("small") || {}).textContent || ""), atIc("chevron-right"));
      b.addEventListener("click", () => node.click());
      li.appendChild(b);
      ul.appendChild(li);
    } else if (node.classList.contains("th-group")) {
      for (const th of node.children) ul.appendChild(luTeamRow(th));
    }
  }
}
const _renderProject = renderProject;
renderProject = function () {  // eslint-disable-line no-func-assign
  _renderProject();
  const d = S.proj && S.proj.data;
  if (!d) return;
  app.classList.add("chan");
  luHeadName(d.title, luTile("users", "gray"));
  luTeamSub();
  luTeamPane();
  if (LUM.ph === undefined) LUM.ph = input.placeholder;
  const m = d.member;
  input.placeholder = m && m.name !== "alice" ? _("Write to {name}…", { name: m.name }) : _("Write to {name}…", { name: d.title });
  luPaneTitle();
};
// The quiet line beside the name: the open agent and what it is doing. Its own head row is not drawn (its buttons are in
// the options).
function luTeamSub() {
  luTopHead();
  const sub = $("#chanSub");
  const nm = $("#projectView .pv-detail .pd-name");
  const b = nm && nm.querySelector("b"), small = nm && nm.querySelector("small");
  const chips = [...document.querySelectorAll("#projectView .pv-detail .pd-head .chip")].map((c) => c.textContent.trim());
  // name and state only (the bar is half the width); tokens, model and the task are in the tooltip
  const state = small ? small.textContent.split(" · ")[0] : "";
  sub.textContent = [b && b.textContent, state, ...chips].filter(Boolean).join(" · ");
  // the agent's task (and its limits) on hover, as the full line was in ALICE's head row
  const task = $("#projectView .pv-detail .pd-task");
  sub.title = [small && small.textContent, task && task.innerText.trim(), nm && nm.title].filter(Boolean).join("\n");
}
const _closeProject = closeProject;
closeProject = function () {  // eslint-disable-line no-func-assign
  _closeProject();
  app.classList.remove("chan");
  if ($("#chanSub")) $("#chanSub").textContent = "";
  if (LUM.ph !== undefined) input.placeholder = LUM.ph;
  luPaneTitle();
};
// The composer writes to the open project's selected agent (Alice when a team page is open).
const _submit = submit;
submit = async function (textArg) {  // eslint-disable-line no-func-assign
  if (!(S.proj && S.proj.data && app.classList.contains("chan"))) return _submit(textArg);
  const own = textArg === undefined;
  if (own && !(await filesReady())) return;
  const text = (textArg ?? input.value).trim();
  // An agent gets the files by their path on the computer, pictures too (attachments.keep)
  const files = own ? attachPayload(S.textFiles).concat(S.attachments.map((b64, i) => ({ name: `image-${i + 1}.png`, data: b64 }))) : [];
  if (!text && !files.length) return;
  if (own) { input.value = ""; autosize(); }
  const sel = S.proj.sel && !S.proj.sel.startsWith("__") ? S.proj.sel : "alice";
  if (await projectAction("send", sel, text, undefined, files) && own && files.length) { S.textFiles = []; S.attachments = []; drawAttachments(); }
};

/* ================================================================== one pane, two tabs */
// Focus and the open chat's page (plan, changes, context, browser...) are the two tabs of one pane: one shows at a time,
// the button at the top right opens and closes the pane, its ✕ closes it.
function luPaneTab() { return app.classList.contains("panel-open") && !app.classList.contains("tasks-open") ? "chat" : "tasks"; }
function luPaneClose() {
  if (app.classList.contains("panel-open")) closePanel();
  if (app.classList.contains("tasks-open")) paneOpen(false);
}
function luPaneShow(tab) {
  LUM.paneTab = tab;
  try { localStorage.setItem("alice.paneTab", tab); } catch { /* storage is off */ }
  if (tab === "chat") openPanel(); else paneOpen(true);
}
function luPaneToggle() {
  if (app.classList.contains("panel-open") || app.classList.contains("tasks-open")) luPaneClose();
  else luPaneShow(LUM.paneTab || "tasks");
}
try { LUM.paneTab = localStorage.getItem("alice.paneTab") || "tasks"; } catch { LUM.paneTab = "tasks"; }
{
  const _openPanel = openPanel;
  openPanel = function (...a) {  // eslint-disable-line no-func-assign
    if (app.classList.contains("tasks-open")) app.classList.remove("tasks-open");
    return _openPanel.apply(this, a);
  };
  const _paneOpen = paneOpen;
  paneOpen = function (open) {  // eslint-disable-line no-func-assign
    if (open && app.classList.contains("panel-open")) { PREFS.panel = false; savePrefs(); app.classList.remove("panel-open"); }
    return _paneOpen(open);
  };
  togglePanel = luPaneToggle;  // eslint-disable-line no-func-assign
  // ui.js bound the old function to the button: this listener runs first and stops it
  $("#panelBtn").addEventListener("click", (e) => { e.stopImmediatePropagation(); luPaneToggle(); }, true);
  // both open from an earlier version: keep the session panel
  if (app.classList.contains("panel-open") && app.classList.contains("tasks-open")) app.classList.remove("tasks-open");
}
for (const b of $$("#paneTabs [data-pt]")) b.addEventListener("click", () => luPaneShow(b.dataset.pt));
// The pane's head: the two tabs beside a chat; just a title on the Focus page and beside a team.
function luPaneTitle() {
  const chan = app.classList.contains("chan"), max = app.classList.contains("tasks-max");
  $("#paneTitle").textContent = chan ? _("Team") : _("Focus");
  $("#paneTitle").hidden = !(chan || max);
  $("#paneTabs").hidden = chan || max;
  const cur = luPaneTab();
  for (const b of $$("#paneTabs [data-pt]")) {
    const on = b.dataset.pt === cur;
    b.setAttribute("aria-selected", String(on));
    b.tabIndex = on ? 0 : -1;
  }
}
for (const name of ["openPanel", "closePanel", "paneOpen", "markSection"]) {
  const orig = window[name];
  if (typeof orig !== "function") continue;
  window[name] = function (...args) { const r = orig.apply(this, args); luPaneTitle(); return r; };
}
luPaneTitle();

/* ================================================================== projects are work: they stand in Focus too */
// A team of agents on a goal joins the list next to the other tasks; its row opens the task's page, which leads to the team.
const luPaneRowsBase = paneRows;
// eslint-disable-next-line no-func-assign
paneRows = function () {
  const rows = luPaneRowsBase();
  for (const p of S.projects || []) {
    const rev = (p.members || []).filter((m) => m.status === "review").length;
    const kind = p.questions || rev ? "needs" : p.status === "failed" ? "err" : p.status === "done" ? "ready"
      : p.status === "stopped" || p.status === "paused" ? "off" : "run";
    const label = { needs: _("Needs your answer"), err: _("Failed"), ready: _("Ready for review"), off: _("Stopped"), run: _("Working") }[kind];
    const busy = (p.members || []).find((m) => m.status === "running");
    rows.push({ key: "p:" + p.id, kind, title: p.title, ago: p.updated, group: kind === "ready" || kind === "off" ? "later" : "now",
      meta: [label, (busy && busy.task) || (p.goal && !p.goal.startsWith((p.title || "").replace(/…$/, "")) ? p.goal : "")], project: p, scheduled: false });
  }
  rows.sort((a, b) => (b.ago || 0) - (a.ago || 0));
  return rows;
};
// a project changed (polled list): the Focus list shows it too
const luDrawProjectsBase = drawProjects;
// eslint-disable-next-line no-func-assign
drawProjects = function (...a) { const out = luDrawProjectsBase.apply(this, a); try { drawPane(); } catch { /* pane not built yet */ } return out; };

/* ================================================================== work that came back, under its own label */
// From the main chat ALICE starts sessions, subagents, workflows and commands, and their results come back to the chat
// as "[Session finished] 'title' (id): …", "[Subagent id · label finished]", "[Workflow id · name finished]",
// "[Command pid=… finished: …]". Such a report is not the user's message and never shows as one (#1219): the core
// sends it as a report item, it becomes the label over ALICE's answer to it (title · state), and the label opens it.
const LU_ROUTES = [
  [/^\[Session finished\] '([\s\S]*?)' \(([^)]*)\):\n?([\s\S]*)$/, (m) => ({ kind: "session", id: m[2], title: m[1], ok: true, body: m[3] })],
  [/^\[Subagent (\S+) · ([^\n]*?) (finished|failed)\]\n?([\s\S]*)$/, (m) => ({ kind: "subagent", id: m[1], title: m[2], ok: m[3] === "finished", body: m[4] })],
  [/^\[Workflow (\S+) · ([^\n]*?) (\w+)\]\n?([\s\S]*)$/, (m) => ({ kind: "workflow", id: m[1], title: m[2], ok: m[3] === "finished", body: m[4] })],
  [/^\[Command pid=(\d+) finished: ([^\]]*)\]\n?([\s\S]*)$/, (m) => ({ kind: "command", id: m[1], title: (m[3].split("\n")[0] || _("Command")).slice(0, 80), ok: /exit code 0\b/.test(m[2]), body: m[3].split("\n").slice(1).join("\n") })],
];
const luEmptyAnswer = (t) => !t || !t.trim() || /^(—|-|\(no answer\))$/.test(t.trim());
function luRoute(text) {
  if (typeof text !== "string" || text[0] !== "[") return null;
  const t = text.replace(/\n*\[saat [^\]]*\]\s*$/, "");
  for (const [re, make] of LU_ROUTES) {
    const m = re.exec(t);
    if (m) { const r = make(m); r.empty = luEmptyAnswer(r.body); return r; }
  }
  return null;
}
function luRouteState(r) {
  if (r.live) {
    // a task ALICE just started: Working while it runs (a moment before the core lists it as running, too)
    const run = new Set(S.status.running || []).has(r.id);
    if (run) r.seen = true;
    return run || (!r.seen && r.at && Date.now() - r.at < LU_LIVE_GRACE) ? _("Working") : _("Finished");
  }
  if (r.empty) return _("Finished without an answer");
  return r.ok ? _("Finished") : _("Failed");
}
function luRouteOpen(r) {
  if (r.kind === "session") { resume(r.id); return; }
  if (r.kind === "subagent") { luPaneShow("chat"); openPanel("agents"); return; }
  // a workflow or a command: its report is the whole story
  showDialog((d) => {
    d.classList.add("lu-report");
    d.append(el("h2", "", r.title), el("p", "lu-quiet", luRouteState(r)));
    const body = el("div", "lu-report-body");
    setMd(body, r.body || _("(no answer)"));
    const row = el("div", "dlg-actions");
    const ok = el("button", "btn primary", _("Close"));
    ok.addEventListener("click", closeDialog);
    row.appendChild(ok);
    d.append(body, row);
  });
}
// The label(s) over a reply: a button each, "title · state".
function luRouteLabel(root, routes) {
  if (!routes.length) return;
  const box = el("div", "lu-refs");
  for (const r of routes) {
    const b = el("button", "lu-ref");
    b.type = "button";
    const says = el("span", "lu-ref-s", luRouteState(r) + (r.n > 1 ? " ×" + r.n : ""));
    b.append(atIc(r.kind === "command" ? "terminal" : r.kind === "subagent" || r.kind === "workflow" ? "users" : "list-checks"), el("b", "lu-cut", r.title), says);
    b.setAttribute("aria-label", r.title + ", " + luRouteState(r));
    b.title = r.kind === "session" ? _("Open the chat") : _("Show the report");
    b.addEventListener("click", () => luRouteOpen(r));
    if (r.live) LUM.live.push({ r, aside: says });
    box.appendChild(b);
  }
  root.prepend(box);
}
// the user's own message: a label still waiting belongs to no answer of theirs
const _luAddUser = addUser;
// eslint-disable-next-line no-func-assign
addUser = function (text, mi, images) {
  LUM.routes = null;
  return _luAddUser(text, mi, images);
};
// a report waits for ALICE's answer; an empty answer leaves the label on its own (with the report's own text if any).
// A system note (a watch event, a continuation check) has no label: only ALICE's reply to it shows.
// eslint-disable-next-line no-func-assign
addReport = function (it) {
  const r = it && it.kind === "task_result" ? luRoute(it.text) : null;
  if (!r) return null;
  // the same work reporting again with nothing to say: count it on the label already shown
  const last = LUM.routeLone;
  if (r.empty && last && last.r.title === r.title && last.r.empty && last.root.isConnected && last.root === list.lastElementChild) {
    last.r.n = (last.r.n || 1) + 1;
    last.root.querySelector(".lu-ref-s").textContent = luRouteState(last.r) + " ×" + last.r.n;
    return last.root;
  }
  (LUM.routes = LUM.routes || []).push(r);
  return null;
};
// A task started with the session tool gets its label over the line ALICE said with it, or over her next line
// ("title · Working"); the label follows the task's state, and the result comes later under the same one.
const LU_STARTED = /^Separate session started: (\S+) \('([\s\S]*?)'\)\. It shows in the sidebar\./;
const LU_LIVE_GRACE = 15000;  // ms a just-started task reads Working before the core's status lists it
LUM.live = [];
function luLiveRoutes() {
  LUM.live = LUM.live.filter((x) => x.aside.isConnected);
  for (const x of LUM.live) {
    const a = x.aside.closest("button");
    x.aside.textContent = luRouteState(x.r);
    if (a) a.setAttribute("aria-label", x.r.title + ", " + x.aside.textContent);
  }
}
function luSessionStarted(ev) {
  if (ev.name !== "session" || ev.is_error) return;
  const m = LU_STARTED.exec(ev.text || "");
  if (!m) return;
  const r = { kind: "session", id: m[1], title: m[2], ok: true, body: "", live: true, at: Date.now() };
  let said = null;  // ALICE's line in this turn, said with the call
  for (let n = list.lastElementChild; n; n = n.previousElementSibling) {
    if (n.classList.contains("turn-user")) break;
    if (n.classList.contains("turn-ai")) { if (!n.querySelector(".lu-ref")) said = n; break; }
  }
  if (said) luRouteLabel(said, [r]); else (LUM.routes = LUM.routes || []).push(r);
  setTimeout(luLiveRoutes, LU_LIVE_GRACE + 500);
}
const _luApplyStatusLive = applyStatus;
// eslint-disable-next-line no-func-assign
applyStatus = function (s) {
  _luApplyStatusLive(s);
  luLiveRoutes();
};
document.addEventListener("DOMContentLoaded", () => {
  if (typeof handlers !== "object" || !handlers.tool_end) return;
  const _te = handlers.tool_end;
  handlers.tool_end = (ev) => { _te(ev); luSessionStarted(ev); };
});
function luTakeRoutes(root) {
  if (!LUM.routes) return;
  luRouteLabel(root, LUM.routes);
  LUM.routes = null;
}
const _luEnsureAi = ensureAi;
// eslint-disable-next-line no-func-assign
ensureAi = function () {
  const had = S.cur;
  const cur = _luEnsureAi();
  if (!had) luTakeRoutes(cur.root);
  return cur;
};
const _luAddAiStatic = addAiStatic;
// eslint-disable-next-line no-func-assign
addAiStatic = function (text, it) {
  // a reopened chat: the line ALICE said when she started a task carries the task's label
  if (it && it.task) (LUM.routes = LUM.routes || []).push({ kind: "session", id: it.task.id, title: it.task.title, ok: true, body: "", live: true });
  const routes = LUM.routes;
  if (routes && luEmptyAnswer(text)) {
    // nothing said back: the label stands alone, over the report's own text (or nothing when that is empty too)
    LUM.routes = null;
    const r = routes[routes.length - 1];
    const { root, prose } = luHers();
    setMd(prose, r.empty ? "" : r.body);
    if (r.empty) root.classList.add("lu-route-lone");
    luRouteLabel(root, routes);
    add(root);
    LUM.routeLone = { r, root };
    return;
  }
  if (luEmptyAnswer(text)) return;
  _luAddAiStatic(text);
  const rows = list.children;
  luTakeRoutes(rows[rows.length - 1]);
};
const _luRenderHistory = renderHistory;
// eslint-disable-next-line no-func-assign
renderHistory = function (items) {
  LUM.routes = null;
  LUM.routeLone = null;
  // a report nobody answered (the last item, or followed by another message): its label still shows
  const out = [];
  const list = items || [];
  for (let i = 0; i < list.length; i++) {
    out.push(list[i]);
    const it = list[i], nx = list[i + 1];
    if (it.type === "report" && it.kind === "task_result" && luRoute(it.text) && !(nx && nx.type === "assistant")) out.push({ type: "assistant", text: "" });
  }
  return _luRenderHistory(out);
};

/* ================================================================== scenes: chats for one topic */
// A scene is a chat with a name, a purpose and a colour (the core keeps them with the chat, as a "channel", and puts the
// purpose in its prompt). It is listed under Scenes, not under Sessions, and opens with its own head line.
// The keys are what is stored; the values its colour here ([data-k]) and that colour's name.
const LU_TINTS = {
  heather: ["violet", _("Violet")], cornflower: ["blue", _("Blue")], mineral: ["aqua", _("Turquoise")], cactus: ["green", _("Green")],
  ochre: ["yellow", _("Yellow")], jade: ["peach", _("Peach")], clay: ["orange", _("Orange")], clover: ["red", _("Red")],
  rose: ["pink", _("Pink")], plum: ["gray", _("Gray")],
};
function luSceneTile(tint) { return luTile("clapperboard", (LU_TINTS[tint] || LU_TINTS.heather)[0]); }
function luScenes() { return (S.sessions || []).filter((x) => x.channel); }
function luOpenScene() { return S.proj ? null : luScenes().find((x) => x.id === S.status.session) || null; }
function luDrawScenes() {
  const nav = $("#projects");
  if (!nav) return;
  nav.replaceChildren();
  for (const c of luScenes().sort((a, b) => (b.updated || 0) - (a.updated || 0))) {
    const b = el("button", "lu-scene");
    b.type = "button";
    b.dataset.chan = c.id;
    b.title = c.channel.purpose || c.title;
    b.append(luSceneTile(c.channel.tint), el("span", "lu-cut", c.title || _("(untitled)")));
    if (c.unread) b.appendChild(el("span", "lu-dot"));
    b.addEventListener("click", () => resume(c.id));
    nav.appendChild(b);
  }
  luMarkScene();
}
// the open chat is a scene: its head line over it, its row current in the rail
function luMarkScene() {
  const c = luOpenScene();
  const on = !!c && app.dataset.sec === "chat";
  app.classList.toggle("chan-chat", on);
  for (const r of $$("#projects [data-chan]")) {
    if (on && r.dataset.chan === c.id) r.setAttribute("aria-current", "page"); else r.removeAttribute("aria-current");
  }
  if (LUM.ph === undefined) LUM.ph = input.placeholder;
  if (on) {
    luHeadName(c.title, luSceneTile(c.channel.tint));
    $("#chanSub").textContent = c.channel.purpose || "";
    $("#chanSub").title = c.channel.purpose || "";
    input.placeholder = _("Write to {name}…", { name: c.title });
  } else if (!S.proj) {
    // a cloud chat (cloud.js) says where the message goes
    input.placeholder = typeof isCloud === "function" && isCloud() ? _("Message your cloud ALICE (works with this PC off)") : LUM.ph;
  }
}
const _luDrawSessions = drawSessions;
// eslint-disable-next-line no-func-assign
drawSessions = function () {
  // the scenes have their own list; Sessions keeps the other chats
  const all = S.sessions;
  // ... and ALICE's task chats are in Focus: Sessions are the chats you opened yourself
  S.sessions = (all || []).filter((x) => !x.channel && !x.task);
  try { _luDrawSessions(); } finally { S.sessions = all; }
  luDrawScenes();
};
const _luDrawChatTitle = drawChatTitle;
// eslint-disable-next-line no-func-assign
drawChatTitle = function () { _luDrawChatTitle(); luMarkScene(); };
const _luMarkSectionChan = markSection;
// eslint-disable-next-line no-func-assign
markSection = function (sec) { _luMarkSectionChan(sec); luMarkScene(); };

// A new scene, or an old one's name, purpose and colour. Create is on once there is a name.
function luSceneDialog(c) {
  const v = { name: c ? c.title : "", purpose: c ? c.channel.purpose || "" : "", tint: c ? c.channel.tint || "heather" : "heather" };
  showDialog((d) => {
    d.classList.add("lu-scene-dlg");
    const head = el("div", "lu-dlg-head");
    const mark = el("span", "lu-scene-mark");
    const drawTok = () => mark.replaceChildren(luSceneTile(v.tint));
    drawTok();
    head.append(mark, el("h2", "", c ? _("Edit scene") : _("New scene")), luIconBtn("x", _("Close"), closeDialog));
    d.appendChild(head);
    d.appendChild(el("p", "lu-quiet", _("A place to talk about one topic. Your main chat stays as it is.")));
    const name = el("input");
    name.type = "text";
    name.placeholder = _("Q4 planning");
    name.value = v.name;
    const purpose = el("textarea");
    purpose.rows = 3;
    purpose.placeholder = _("Goals, budget and who does what");
    purpose.value = v.purpose;
    d.appendChild(field(_("Name"), name));
    d.appendChild(field(_("Purpose (optional)"), purpose));
    const sw = el("div", "lu-swatches");
    sw.setAttribute("role", "radiogroup");
    sw.setAttribute("aria-label", _("Colour"));
    for (const [k, [colour, label]] of Object.entries(LU_TINTS)) {
      const b = el("button", "lu-swatch");
      b.type = "button";
      b.setAttribute("role", "radio");
      b.setAttribute("aria-label", label);
      b.title = label;
      b.dataset.k = colour;
      b.setAttribute("aria-checked", String(k === v.tint));
      b.addEventListener("click", () => {
        v.tint = k;
        for (const o of sw.children) o.setAttribute("aria-checked", String(o === b));
        drawTok();
      });
      sw.appendChild(b);
    }
    const fld = el("div", "fld");
    fld.append(el("span", "fl", _("Colour")), sw);
    d.appendChild(fld);
    const row = el("div", "dlg-actions");
    const cancel = el("button", "btn", _("Cancel"));
    cancel.addEventListener("click", closeDialog);
    const ok = el("button", "btn primary", c ? _("Save") : _("Create"));
    const sync = () => { ok.disabled = !name.value.trim(); };
    name.addEventListener("input", sync);
    sync();
    const go = async () => {
      if (ok.disabled) return;
      ok.disabled = true;
      const body = { name: name.value.trim(), purpose: purpose.value.trim(), tint: v.tint };
      if (c) body.id = c.id;
      if (!c && S.proj) closeProject();
      const r = await api("/api/channel", body);
      if (!r || !r.ok) { ok.disabled = false; return toast((r && r.error) || _("Could not save the scene")); }
      closeDialog();
      if (!c) { leaveChat(); clearChat(); applyStatus(r); markSection("chat"); }
      await loadSessions();
      luMarkScene();
      if (!c) input.focus();
    };
    ok.addEventListener("click", go);
    name.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
    row.append(cancel, ok);
    d.appendChild(row);
    setTimeout(() => name.focus(), 30);
  });
}
// a scene's options
function luSceneMenu(anchor) {
  const c = luOpenScene();
  if (!c) return;
  openMenu(anchor, (m) => {
    menuItem(m, IC.edit, _("Edit scene"), _("Name, purpose, colour"), () => luSceneDialog(c));
    menuItem(m, IC.chat || IC.list, _("Make it a plain chat"), _("It moves to Sessions; the chat stays"), async () => {
      const r = await api("/api/channel", { id: c.id, remove: true });
      if (!r || !r.ok) return toast((r && r.error) || _("Could not save the scene"));
      await loadSessions();
      luMarkScene();
    });
    m.appendChild(el("div", "lu-menu-sep"));
    menuItem(m, IC.more, _("Chat actions"), _("Pin, export, delete"), () => sessionMenu(anchor, c));
  }, "left", true);
}

/* ================================================================== Ctrl+K opens the search window */
// It lists the command palette's commands too (findItems), so the palette's keys open it.
window.addEventListener("keydown", (e) => {
  const mod = e.ctrlKey || e.metaKey;
  if (!mod || e.altKey) return;
  const k = e.key.toLowerCase();
  if ((k === "k" && !e.shiftKey) || (k === "p" && e.shiftKey)) {
    e.preventDefault();
    e.stopImmediatePropagation();
    if ($("#findLayer").hidden) openFind(); else closeFind();
  }
}, true);
$("#paletteBtn").addEventListener("click", (e) => { e.stopImmediatePropagation(); openFind(); }, true);

/* ================================================================== "ALICE" = the one main chat */
// The rail's first row is one chat, apart from the sessions: the core keeps which one it is (status.main,
// ~/.alice/main.json) and opens it at every start; this window follows. A session opened from the rail is that
// session, and the ALICE row goes back to the main chat.
LUM.main = "";
function luSetMain(id, tell) {
  LUM.main = id || "";
  return tell && LUM.main ? api("/api/main", { id: LUM.main }) : null;
}
const _luApplyStatusMain = applyStatus;
// eslint-disable-next-line no-func-assign
applyStatus = function (s) {
  _luApplyStatusMain(s);
  if (s && s.main && s.main !== LUM.main) {
    LUM.main = s.main;
    try { luMarkMain(); drawSessions(); } catch { /* not built yet */ }
  }
};
function luOnMain() {
  // a cloud chat (cloud.js) is never the PC's main chat
  if (!LUM.main && S.status.session && !S.status.main && !(typeof isCloud === "function" && isCloud())) luSetMain(S.status.session, true);
  return app.dataset.sec === "chat" && !S.proj && !luOpenScene() && S.status.session === LUM.main;
}
function luMarkMain() {
  const main = luOnMain();
  if (app.dataset.sec === "chat") luMarkNav(main ? "chat" : "");
  const inChat = app.dataset.sec === "chat" && !S.proj;
  for (const r of document.querySelectorAll("#sessions .sess")) {
    const on = inChat && !main && r.dataset.id === S.status.session;
    r.classList.toggle("active", on);
    if (on) r.setAttribute("aria-current", "page"); else r.removeAttribute("aria-current");
  }
}
async function luGoMain() {
  if (S.proj) closeProject();
  markSection("chat");
  if (LUM.main && S.status.session !== LUM.main) {
    const r = await api("/api/resume", { id: LUM.main });
    if (r.ok) { if (typeof leaveCloud === "function") leaveCloud(); leaveChat(); renderHistory(r.history); applyStatus(r); refreshChanges(); }
    else { await newChat(); luSetMain(S.status.session, true); }
  }
  showChat();
  luMarkMain();
}
for (const b of $$('#rail [data-sec="chat"]')) {
  b.addEventListener("click", (e) => { e.stopImmediatePropagation(); e.preventDefault(); luGoMain(); closeSideOnMobile(); }, true);
}
const _luMarkChannelMain = luMarkScene;
// eslint-disable-next-line no-func-assign
luMarkScene = function () { _luMarkChannelMain(); luMarkMain(); };
const _luMarkSessionsMain = markSessions;
// eslint-disable-next-line no-func-assign
markSessions = function () { _luMarkSessionsMain(); luMarkMain(); };
// the main chat has its own row, so it is not listed again under Sessions
const _luDrawSessionsMain = drawSessions;
// eslint-disable-next-line no-func-assign
drawSessions = function () {
  const all = S.sessions;
  S.sessions = (all || []).filter((x) => !x.main && x.id !== LUM.main);
  try { _luDrawSessionsMain(); } finally { S.sessions = all; }
  luMarkMain();
};

// /new in the main chat gives it a new one, on the computer too (the next status would bring the old one back)
const _luRunCommandMain = runCommand;
// eslint-disable-next-line no-func-assign
runCommand = async function (text) {
  const c = String(text).slice(1).split(" ")[0].toLowerCase();
  // /clear empties the main chat itself, so it stays the main one as it is
  if (c === "new" && luOnMain()) {
    if (!(await newChat())) return true;  // newChat said why; the main chat stays as it was
    await luSetMain(S.status.session, true);
    drawSessions();
    toast(_("New chat"));
    return true;
  }
  return _luRunCommandMain(text);
};

/* ================================================================== the message box */
// One row while the message is one line and the row leaves it room to be read; a longer message, or a narrow talk
// (a small window, the side pane open), takes the whole width and the buttons go on a row of their own under it.
(() => {
  const box = $("#composer"), tools = box.querySelector(".lu-tools");
  const fit = () => {
    box.classList.remove("is-tall", "is-tight");
    const cs = getComputedStyle(input);
    const line = parseFloat(cs.lineHeight) || 24;
    const text = input.scrollHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
    // a little give, so the edge of a window being dragged does not flip it back and forth
    const narrow = input.clientWidth < (LUM.tight ? 260 : 220);
    LUM.tight = narrow;
    box.classList.toggle("is-tall", narrow || input.value.includes("\n") || text > line * 1.5);
    box.classList.toggle("is-tight", tools.scrollWidth > tools.clientWidth + 1 || box.clientWidth < 460);
  };
  // the model list is read once at start, so the first open of the menu does not wait for it
  setTimeout(() => api("/api/models/all").then((d) => { if (d) _modelsMenuCache = d; }), 1500);
  input.addEventListener("input", fit);
  if (typeof ResizeObserver === "function") {
    let w = 0;
    new ResizeObserver(() => { if (box.clientWidth !== w) { w = box.clientWidth; fit(); } }).observe(box);
    new ResizeObserver(() => fit()).observe(tools);  // a model's name came or changed
  }
  fit();
})();

/* ================================================================== a quiet talk */
// A reply that only thought has no words to show (they went to a later reply), and an error said twice (a red note,
// then the reply saying the same) is said once: a sheet shows only with something on it, the note gives way.
function luTidyChat() {
  LUM.tidyRaf = 0;
  for (const sheet of list.querySelectorAll(".turn-ai > .lu-hers")) {
    const empty = !sheet.textContent.trim() && !sheet.querySelector("img, pre, table, .todo, .steps");
    if (sheet.hidden !== empty) sheet.hidden = empty;
  }
  for (const n of list.querySelectorAll(":scope > .note.err")) {
    const next = n.nextElementSibling;
    const said = next && next.classList.contains("turn-ai") && next.textContent.trim().length > 0;
    n.classList.toggle("lu-said-again", !!said);
  }
}
new MutationObserver(() => { if (!LUM.tidyRaf) LUM.tidyRaf = requestAnimationFrame(luTidyChat); })
  .observe(list, { childList: true, subtree: true, characterData: true });
const _luCloseThought = closeThought;
// eslint-disable-next-line no-func-assign
closeThought = function (c) {
  const was = c && c.thought && !c.thought.closed;
  _luCloseThought(c);
  if (was) c.thought.d.open = false;
};
/* ================================================================== "This chat" = one page */
// The open chat's page (dChatPage) and its parts are drawn by side.js (#1094); this keeps it fresh while it is open.
// a new reply, a plan change or a new title redraws the chat's page while it is open
{
  let t = 0;
  const redraw = () => { t = 0; if (PREFS.panel && PREFS.tab === "plan" && app.classList.contains("panel-open")) dChatPage(); };
  new MutationObserver(() => { if (!t) t = setTimeout(redraw, 400); }).observe($("#messages"), { childList: true });
}
{
  // the "This chat" tab always opens the chat's page, not the part that was open last
  const _luPaneShow = luPaneShow;
  // eslint-disable-next-line no-func-assign
  luPaneShow = function (tab) {
    if (tab === "chat") PREFS.tab = "plan";
    return _luPaneShow(tab);
  };
}

/* ================================================================== an answer arriving
   The words of an answer come in softly, a line's worth at a time. The answer is drawn again from its markdown on every
   frame, so each word keeps the moment it first appeared and its fade goes on from there; an older word is plain text. */
const LU_FADE_MS = 260;
function luRevealWords(node, born) {
  const now = performance.now();
  const walk = document.createTreeWalker(node, NodeFilter.SHOW_TEXT, {
    acceptNode: (t) => (t.parentElement && t.parentElement.closest("pre, code, .katex, svg") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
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
      if (age < LU_FADE_MS) young = true;
    }
    if (!young) continue;
    const frag = document.createDocumentFragment();
    let at = 0;
    for (const [i, w, age] of words) {
      if (age >= LU_FADE_MS) continue;
      if (i > at) frag.appendChild(document.createTextNode(s.slice(at, i)));
      const sp = document.createElement("span");
      sp.className = "lu-word";
      sp.style.animationDelay = -Math.round(age) + "ms";
      sp.textContent = w;
      frag.appendChild(sp);
      at = i + w.length;
    }
    if (at < s.length) frag.appendChild(document.createTextNode(s.slice(at)));
    t.replaceWith(frag);
  }
}
// eslint-disable-next-line no-func-assign
onDelta = function (t) {
  const c = ensureAi();
  closeThought(c);
  c.text += t;
  if (!c.born) c.born = new Map();
  if (c.raf) return;
  c.raf = true;
  requestAnimationFrame(() => {
    c.raf = false;
    if (S.cur !== c) return;
    const stick = nearBottom();
    setMd(c.prose, c.text);
    luRevealWords(c.prose, c.born);
    c.prose.classList.add("cursor");
    if (stick) scroller.scrollTop = scroller.scrollHeight;
    else updateJump();
  });
};
const _luOnStreamEnd = onStreamEnd;
// eslint-disable-next-line no-func-assign
onStreamEnd = function (text, source) {
  const c = S.cur;
  _luOnStreamEnd(text, source);
  if (c && c.born && text) {
    luRevealWords(c.prose, c.born);
  }
};
// a message sent now comes up into its place (one read from the history just stands there)
document.addEventListener("DOMContentLoaded", () => {
  if (typeof handlers !== "object" || !handlers.user) return;
  const _user = handlers.user;
  handlers.user = (ev) => {
    const before = list.lastElementChild;
    _user(ev);
    const row = list.lastElementChild;
    if (row && row !== before && row.classList.contains("turn-user")) row.classList.add("at-in");
  };
});

/* ================================================================== what ALICE is doing
   Said in two places with the same words: a quiet line at the end of the talk, and under her portrait, whose ring turns
   while she works. Her thinking is kept until the first words come, then folds into "thought for N s" over them. */
function luFace(state, says) {
  const f = $("#face");
  f.dataset.state = state;
  $("#faceSays").textContent = says || "";
}
showWorking = function (label) {  // eslint-disable-line no-func-assign
  label = label || _("Working");
  luFace("run", label);
  const w = S.working;
  if (w) {
    if (w !== list.lastElementChild) list.appendChild(w);
    w.querySelector(".lbl").textContent = label;
    return;
  }
  const line = el("div", "working lu-doing");
  line.setAttribute("role", "status");
  line.append(el("span", "lu-loader"), el("span", "lbl", label), el("span", "secs"));
  const t0 = S.turnStart || performance.now();
  line._timer = setInterval(() => {
    const s = Math.round((performance.now() - t0) / 1000);
    line.lastElementChild.textContent = s >= 3 ? fmtSecs(s) : "";
  }, 1000);
  S.working = add(line);
};
const _luApplyStatusFace = applyStatus;
applyStatus = function (s) {  // eslint-disable-line no-func-assign
  _luApplyStatusFace(s);
  if (!S.busy) luFace("idle", "");
  else if ($("#face").dataset.state !== "run") luFace("run", _("Working"));
};
const _luWaitThinking = onThinking;
// eslint-disable-next-line no-func-assign
onThinking = function (t) {
  if (S.cur) return _luWaitThinking(t);
  if (!LUM.th) LUM.th = { text: "", t0: performance.now() };
  LUM.th.text += t;
  showWorking(_("Thinking"));
};
const _luWaitEnsureAi = ensureAi;
// eslint-disable-next-line no-func-assign
ensureAi = function () {
  if (S.cur) return S.cur;
  const c = _luWaitEnsureAi();
  c.sheet.classList.add("at-in");
  if (LUM.th) {
    const th = LUM.th;
    LUM.th = null;
    _luWaitThinking(th.text);
    c.tStart = th.t0;
  }
  return c;
};

/* ================================================================== the menus of a task and a team */
function luTaskMenu(anchor, r) {
  const x = r.task;
  if (r.project) return luProjectMenu(anchor, r.project);
  openMenu(anchor, (m) => {
    if (r.approval) { menuItem(m, IC.chat, _("Reply"), "", () => taskPage(r)); return; }
    menuItem(m, IC.expand, _("Open the task"), "", () => taskPage(r));
    if (!x) return;
    menuItem(m, IC.reload, _("Run now"), "", () => taskCall("run", { id: x.id }).then(taskAfter(_("started"))));
    menuItem(m, IC.list, _("Log"), _("What it did and what it remembers"), () => taskLog(x.id));
    menuItem(m, x.enabled ? IC.clock : IC.bolt, x.enabled ? _("Pause") : _("Resume"), "",
      () => taskCall("enable", { id: x.id, enabled: !x.enabled }).then(taskAfter(x.enabled ? _("paused") : _("running again"))));
    menuItem(m, IC.edit, _("Edit"), _("Name, schedule, what it does"), () => taskDialog(x));
    menuItem(m, IC.trash, _("Delete"), "", async () => {
      if (await confirmDialog(_("Delete the task?"), _("The \"{name}\" task, its log and its memory will be deleted.", { name: x.name }), _("Delete")))
        taskCall("remove", { id: x.id }).then(taskAfter(_("task deleted")));
    });
  }, "right", true);
}
async function luProjectAct(p, action, text) {
  const r = await api("/api/project/action", { id: p.id, action, text: text || "" });
  if (!r || r.ok === false) { toast((r && r.error) || _("Didn't work")); return false; }
  if (r.note) toast(r.note);
  if (typeof loadProjects === "function") loadProjects();
  return true;
}
function luProjectMenu(anchor, p) {
  openMenu(anchor, (m) => {
    menuItem(m, IC.chat, _("Ask about this"), "", () => {
      if (typeof goSection === "function") goSection("chat");
      const inp = $("#input");
      if (!inp) return;
      inp.value = _("About the \"{name}\" project: ", { name: p.title || "" });
      inp.dispatchEvent(new Event("input"));
      inp.focus();
      inp.setSelectionRange(inp.value.length, inp.value.length);
    });
    menuItem(m, IC.expand, _("Open"), "", () => openProject(p.id));
    if (p.active) menuItem(m, IC.x, _("Stop"), _("The running agents stop; you can resume"), () => luProjectAct(p, "stop"));
    else menuItem(m, IC.bolt, _("Resume"), "", () => luProjectAct(p, "resume"));
    menuItem(m, IC.file, _("Save as a template"), "", () => luProjectAct(p, "save_template", p.title || ""));
    menuItem(m, IC.trash, _("Delete"), p.active ? _("Stops it first") : "", async () => {
      if (!(await confirmDialog(_("Delete the project?"), _("\"{name}\" will be deleted.", { name: p.title || "" }), _("Delete")))) return;
      if (p.active && !(await luProjectAct(p, "stop"))) return;
      luProjectAct(p, "delete");
    });
  }, "right", true);
}

/* ================================================================== files ALICE sends (send_file)
   A card under the reply: the file's type, its name, "type · size", Open and Show in folder; a picture shows itself
   above its card. (The pictures also sat in the step's body, which folds away when the turn ends.) */
const LU_FILE_KIND = [
  [/\.(png|jpe?g|gif|webp|bmp|svg)$/i, () => _("image"), "green"], [/\.pdf$/i, () => "PDF", "red"],
  [/\.(docx?|odt|rtf)$/i, () => _("Word document"), "blue"], [/\.(pptx?|odp|key)$/i, () => _("Presentation"), "orange"],
  [/\.(xlsx?|csv|tsv|ods)$/i, () => _("Spreadsheets"), "aqua"], [/\.(md|markdown|txt|log)$/i, () => _("text"), "gray"],
  [/\.(html?|css)$/i, () => "web", "orange"], [/\.(py|js|ts|json|toml|ya?ml|sh|ps1|sql|xml|ini|cfg)$/i, () => _("code"), "violet"],
  [/\.(zip|7z|rar|tar|gz)$/i, () => _("archive"), "yellow"], [/\.(mp3|wav|ogg|flac|mp4|mkv|webm)$/i, () => _("media"), "pink"]];
function luFileKind(name) {
  for (const [rx, label, tint] of LU_FILE_KIND) if (rx.test(name)) return [label(), tint];
  return [_("file"), "gray"];
}
// eslint-disable-next-line no-func-assign
fileCards = function (files) {
  const box = el("div", "lu-files");
  for (const f of files) {
    const [kind, tint] = luFileKind(f.name);
    if (/\.(png|jpe?g|gif|webp|bmp)$/i.test(f.name)) {
      const pic = el("button", "lu-file-pic");
      pic.setAttribute("aria-label", _("Preview") + ": " + f.name);
      const img = el("img");
      img.alt = f.name;
      pic.appendChild(img);
      api("/api/file_preview?path=" + encodeURIComponent(f.path)).then((r) => {
        if (r && r.ok && r.kind === "image") img.src = `data:${r.mime};base64,${r.b64}`; else pic.remove();
      });
      pic.addEventListener("click", () => img.src && showImage(img.src));
      box.appendChild(pic);
    }
    const card = el("div", "lu-file");
    card.title = f.path;
    const tile = el("span", "lu-file-tile", (f.name.split(".").pop() || "").slice(0, 4).toUpperCase());
    tile.dataset.tint = tint;
    const meta = el("span", "lu-file-meta");
    meta.append(el("b", "", f.name), el("small", "", kind + " · " + fmtSize(f.size || 0)));
    const acts = el("span", "lu-file-acts");
    meta.addEventListener("click", () => openFile(f));
    meta.classList.add("can-open");
    const open = el("button", "lu-file-btn", _("Open"));
    open.addEventListener("click", () => openFile(f));
    const folder = el("button", "lu-file-btn lu-file-icon");
    folder.title = _("Show in folder");
    folder.setAttribute("aria-label", folder.title);
    folder.appendChild(svg(IC.folder));
    folder.addEventListener("click", () => api("/api/reveal", { path: f.path, folder: true }));
    acts.append(open, folder);
    card.append(tile, meta, acts);
    box.appendChild(card);
  }
  return box;
};

/* ================================================================== work: ALICE's task chats, and what she suggests
   A job that takes more than one answer runs in its own chat (the session tool): that chat is a task. The list shows it
   with its state; its page (side.js) shows the request, the steps, the answer and the files, and its reply box talks to
   the task's chat. Suggested holds ALICE's proposals; nothing runs until one is started. */
let WORK = { tasks: [], suggested: [] };
const WORK_HIST = {};
let luWorkTimer = 0;
async function loadWork() {
  const r = await api("/api/work");
  if (r && Array.isArray(r.tasks)) {
    // redraw only when something changed: a redraw under the mouse cancels the click it is in the middle of
    const same = JSON.stringify(r) === JSON.stringify(WORK);
    WORK = r;
    if (!same) try { drawPane(); } catch { /* the pane is not built yet */ }
  }
  return WORK;
}
function luWorkSoon() {
  clearTimeout(luWorkTimer);
  luWorkTimer = setTimeout(() => { loadWork(); if (app.classList.contains("create-max")) loadCreated(); }, 400);
}
// main.js (handlers, onBackground) loads after this file: wire them once every script has run
document.addEventListener("DOMContentLoaded", () => {
  if (typeof handlers !== "object") return;
  handlers.work = luWorkSoon;
  const _busy = handlers.busy;
  handlers.busy = (ev) => { if (_busy) _busy(ev); if (!S.busy) luFace("idle", ""); luWorkSoon(); };
  // a task chat starting or finishing in the background
  const _bg = onBackground;
  // eslint-disable-next-line no-func-assign
  onBackground = function (ev) { const out = _bg(ev); if (ev.type === "busy" || ev.type === "stream_end") luWorkSoon(); return out; };
});
setTimeout(loadWork, 1200);
setInterval(() => { if (!document.hidden && (app.classList.contains("tasks-open") || app.dataset.sec === "tasks")) loadWork(); }, 15000);

const luPaneRowsWork = paneRows;
// eslint-disable-next-line no-func-assign
paneRows = function () {
  const rows = luPaneRowsWork();
  for (const w of WORK.tasks || []) {
    const run = w.state === "running";
    const st = wvTaskState(w), needs = st === "needs";
    rows.push({ key: "w:" + w.id, kind: { needs: "needs", run: "run", wait: "wait", stopped: "err", unknown: "err", paused: "off" }[st] || "ready", title: w.title || _("(untitled)"), ago: w.updated,
      group: run || needs ? "now" : "later", meta: [wvStateLabel(st), wvTaskLine(w, luAgo) || w.summary || ""], work: w });
  }
  // marked done in the last days: still listed, so a wrong click can be undone ("Mark as not done")
  for (const w of WORK.done || []) {
    rows.push({ key: "w:" + w.id, kind: "off", title: w.title || _("(untitled)"), ago: w.archived || w.updated,
      group: "later", meta: [_("Done"), w.summary || ""], work: w, done: true });
  }
  for (const g of WORK.suggested || []) {
    rows.push({ key: "s:" + g.id, kind: "idle", title: g.title, ago: g.ts, group: "later",
      meta: [_("Suggested"), g.why || ""], suggestion: g });
  }
  rows.sort((a, b) => (b.ago || 0) - (a.ago || 0));
  return rows;
};

// A scheduled task's card: when it runs, its next and last run, then what can be done with it.
function luScheduleCard(anchor, x) {
  openMenu(anchor, (m) => {
    m.appendChild(el("div", "lu-sched-head", x.name));
    if (x.when) m.appendChild(el("div", "lu-sched-line", x.when));
    if (x.next_run) m.appendChild(el("div", "lu-sched-line", _("Next run: {when}", { when: luWhen(x.next_run) })));
    if (x.last_run) m.appendChild(el("div", "lu-sched-line", _("Last run: {when}", { when: luWhen(x.last_run) })));
    menuItem(m, IC.reload, _("Run now"), "", () => taskCall("run", { id: x.id }).then(taskAfter(_("started"))));
    menuItem(m, IC.list, _("View history"), "", () => taskLog(x.id));
    menuItem(m, x.enabled ? IC.clock : IC.bolt, x.enabled ? _("Pause") : _("Resume"), "",
      () => taskCall("enable", { id: x.id, enabled: !x.enabled }).then(taskAfter(x.enabled ? _("paused") : _("running again"))));
    menuItem(m, IC.edit, _("Edit"), "", () => taskDialog(x));
    menuItem(m, IC.trash, _("Delete"), "", async () => {
      if (await confirmDialog(_("Delete the task?"), _("The \"{name}\" task, its log and its memory will be deleted.", { name: x.name }), _("Delete")))
        taskCall("remove", { id: x.id }).then(taskAfter(_("task deleted")));
    });
  }, "left", true);
}
function luWhen(ts) {
  const d = new Date((ts > 1e12 ? ts : ts * 1000));
  if (isNaN(d)) return String(ts);
  const today = new Date();
  const day = d.toDateString() === today.toDateString() ? _("today")
    : d.toDateString() === new Date(today.getTime() + 864e5).toDateString() ? _("tomorrow") : d.toLocaleDateString(ALICE_LOCALE);
  return day + " " + d.toLocaleTimeString(ALICE_LOCALE, { hour: "2-digit", minute: "2-digit" });
}

async function luWorkAct(action, body, ok) {
  const r = await api("/api/work/action", Object.assign({ action }, body));
  if (!r || r.ok === false) { toast((r && r.error) || _("Didn't work")); return null; }
  if (ok) toast(ok);
  await loadWork();
  return r;
}
// A task still working is not quietly shown as finished (#966): ask, and stop it first if the user wants it done.
async function luWorkDone(w) {
  if (w.state === "running") {
    if (!(await confirmDialog(_("The task is still working"), _("Stop \"{title}\" and mark it as done?", { title: w.title || _("(untitled)") }),
      _("Stop and mark done")))) return null;
    await api("/api/stop", { sid: w.id });
  }
  return luWorkAct("archive", { id: w.id }, _("Marked as done"));
}
function luWorkReopen(w) { return luWorkAct("unarchive", { id: w.id }, _("Marked as not done")); }
async function luSuggestion(g, action) {
  const r = await luWorkAct(action, { id: g.id }, action === "accept" ? _("Started as a task") : "");
  if (r && action === "accept" && r.id) { LUM.pageTask = "w:" + r.id; drawPane(); }
}

// The task menu for a task and a suggestion
const luTaskMenuBase = luTaskMenu;
// eslint-disable-next-line no-func-assign
luTaskMenu = function (anchor, r) {
  if (r.work) {
    const w = r.work;
    return openMenu(anchor, (m) => {
      menuItem(m, IC.expand, _("Open the task"), "", () => taskPage(r));
      menuItem(m, IC.chat, _("Open the chat"), _("The task's own conversation"), () => { closeTaskPage(); resume(w.id); });
      if (w.state === "running") menuItem(m, IC.x, _("Stop"), "", () => api("/api/stop", { sid: w.id }).then(luWorkSoon));
      if (r.done) menuItem(m, IC.reload, _("Mark as not done"), _("Back to the task list"), () => luWorkReopen(w));
      else menuItem(m, IC.check, _("Mark as done"), _("Goes to the archive"), () => luWorkDone(w));
      menuItem(m, IC.trash, _("Delete"), "", async () => {
        if (!(await confirmDialog(_("Delete the task?"), _("\"{title}\" and its chat will be deleted.", { title: r.title }), _("Delete")))) return;
        const x = await api("/api/session/delete", { id: w.id });
        if (x && x.ok === false) return toast(x.error || _("Could not delete"));
        if (LUM.pageTask === r.key) closeTaskPage();
        loadWork();
      });
    }, "right", true);
  }
  if (r.suggestion) {
    return openMenu(anchor, (m) => {
      menuItem(m, IC.bolt, _("Start"), _("ALICE starts it as a task"), () => luSuggestion(r.suggestion, "accept"));
      menuItem(m, IC.x, _("Not now"), _("Removes the suggestion"), () => luSuggestion(r.suggestion, "dismiss"));
    }, "right", true);
  }
  return luTaskMenuBase(anchor, r);
};

// A task from the line over the list: a sentence that names a time ("every morning…") becomes a scheduled task; anything
// else starts at once.
async function luQuickTask(text) {
  const inp = $("#tpAdd");
  const ph = inp.placeholder;
  inp.disabled = true;
  inp.placeholder = _("ALICE is setting up the task…");
  try {
    const timed = /\b(her|every)\b|\bsaat\s*\d|\d{1,2}[:.]\d{2}|\b(sabah|akşam|gece|hafta|günde|daily|weekly|hourly)\b/i.test(text);
    if (timed) {
      const r = await taskCall("parse", { text });
      if (r && r.ok && r.draft && r.draft.trigger && r.draft.trigger.type && r.draft.trigger.type !== "manual") {
        const c = await taskCall("create", Object.assign({}, r.draft, { notify: true }));
        if (taskAfter(_("scheduled"))(c)) { PANE.tab = "scheduled"; await loadTasks(); drawPane(); }
        return;
      }
    }
    const s = await luWorkAct("start", { text }, _("Started as a task"));
    if (s && s.id) { PANE.tab = "all"; LUM.pageTask = "w:" + s.id; drawPane(); }
  } finally {
    inp.disabled = false;
    inp.placeholder = ph;
  }
}

/* ================================================================== the day's cards in the main chat */
// The morning brief (a greeting and what is waiting), "Tool of the day" with something to try, and the suggestions
// ALICE's suggest_task leaves in the chat. The core places them after the messages the chat had when they were made
// (work.py / display_history).
const LU_TOOL_IC = {
  tasks: IC.list, create: IC.file, clock: IC.clock, channel: IC.chat, globe: IC.globe, memory: IC.brain,
  phone: '<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/>', mic: IC.sound,
};
const LU_CHOICE = {};  // card id -> what was chosen in this window (suggestions keep no answer on the core)
let luWorkSeen = false;  // the suggestion cards wait for the first /api/work: until then nobody knows if one is open
const _luLoadWorkCards = loadWork;
// eslint-disable-next-line no-func-assign
loadWork = async function () {
  const r = await _luLoadWorkCards();
  luWorkSeen = true;
  $$("#messages [data-card]").forEach((n) => n._fill && n._fill());
  return r;
};

function luCardRow(ts, cls) {
  const row = el("article", "lu-card-row" + (cls ? " " + cls : ""));
  if (ts) row.appendChild(el("time", "lu-day", luWhen(ts).replace(/^./, (c) => c.toUpperCase())));
  return row;
}
// What was chosen stays as a quiet line on your side.
function luChoiceLine(text) {
  const p = el("p", "lu-choice");
  p.append(_("Your choice:") + " ", el("bdi", "", text));
  return p;
}
function luCardBtns(opts) {
  const row = el("div", "lu-card-acts");
  opts.forEach(([label, fn, primary]) => {
    const b = el("button", primary ? "btn accent" : "btn", label);
    b.addEventListener("click", () => { row.querySelectorAll("button").forEach((x) => { x.disabled = true; }); fn(b); });
    row.appendChild(b);
  });
  return row;
}
// The card shows the choice at once (the core's card event may come late); a failed answer gives the buttons back
async function luAnswerCard(card, choice) {
  LU_CHOICE[card.id] = choice;
  const redraw = () => { const n = $(`#messages [data-card="${card.id}"]`); const m = cardNode(card); if (n && m) n.replaceWith(m); };
  redraw();
  const r = await api("/api/feed/answer", { id: card.id, choice });
  if (!r || r.ok === false) { delete LU_CHOICE[card.id]; redraw(); toast((r && r.error) || _("Didn't work")); return false; }
  return true;
}

function luBriefCard(card) {
  const row = luCardRow(card.ts);
  row.dataset.card = card.id;
  const box = el("div", "lu-brief");
  const h = el("header");
  h.append(luTile("sun", new Date(card.ts * 1000).getHours() >= 18 ? "violet" : "orange"), el("h3", "", card.title || ""));
  const prose = el("div", "prose");
  let text = card.lead || "";
  if ((card.items || []).length) text += "\n\n" + card.items.map((x) => "- **" + x.title + "**  \n" + (x.body || "")).join("\n");
  if (card.foot) text += "\n\n" + card.foot;
  setMd(prose, text);
  box.append(h, prose);
  row.appendChild(box);
  return row;
}

// How far the week of tools has come: a bar in steps, like a task's plan.
function luToolTrack(card) {
  const total = card.total || 8, i = card.index || 0;
  const bar = el("div", "lu-bar");
  bar.dataset.k = "blue";
  bar.setAttribute("role", "img");
  bar.setAttribute("aria-label", _("{n} of {total} tools so far", { n: i + 1, total }));
  for (let k = 0; k < total; k++) bar.appendChild(el("i", k <= i ? "on" : ""));
  return bar;
}
function luToolGo(card) {
  if (card.send) { submit(card.send); return; }
  if (card.go === "create") goSection("projects");
  else if (card.go === "channels") luSceneDialog(null);
  else if (card.go === "phone") showSettings("account");
  else if (card.go === "voice") {
    const m = $("#micBtn");
    if (m) { m.classList.add("lu-pulse"); setTimeout(() => m.classList.remove("lu-pulse"), 4000); }
    $("#input").focus();
  }
}
function luToolCard(card) {
  const row2 = luCardRow(card.ts);
  row2.dataset.card = card.id;
  const c = el("div", "lu-try");
  const h = el("header");
  const mark = el("span", "lu-tile");
  mark.dataset.k = "blue";
  mark.appendChild(svg(LU_TOOL_IC[card.icon] || IC.spark));
  const t = el("div");
  t.append(el("small", "", _("Tool of the day")), el("h3", "", card.line || ""));
  h.append(mark, t);
  c.append(h, el("p", "", [card.title, card.body].filter(Boolean).join(". ").replace("..", ".")), luToolTrack(card));
  row2.appendChild(c);
  const answer = card.answer || LU_CHOICE[card.id];
  if (answer) row2.appendChild(luChoiceLine(answer));
  else {
    const go = card.send ? _("Try it") : _("Show me");
    c.appendChild(luCardBtns([
      [go, () => { luAnswerCard(card, go); luToolGo(card); }, true],
      [_("Not now"), async () => { if (await luAnswerCard(card, _("Not now"))) toast(_("Okay. There's a new one tomorrow")); }],
    ]));
  }
  return row2;
}

// suggest_task in the chat: the proposal with Start / Not now (the same as Tasks > Suggested)
function luSuggestCard(card) {
  const row = luCardRow(0);
  row.dataset.card = card.id;
  const c = el("div", "lu-try");
  const h = el("header");
  const t = el("div");
  t.append(el("small", "", _("Suggested task")), el("h3", "", card.title || ""));
  h.append(luTile("lightbulb", "violet"), t);
  c.appendChild(h);
  if (card.why) c.appendChild(el("p", "", card.why));
  row.appendChild(c);
  const fill = () => {
    row.querySelectorAll(".lu-card-acts, .lu-choice").forEach((n) => n.remove());
    if (!luWorkSeen) return;
    const open = (WORK.suggested || []).some((g) => g.id === card.id);
    if (LU_CHOICE[card.id]) row.appendChild(luChoiceLine(LU_CHOICE[card.id]));
    else if (!open) row.appendChild(el("p", "lu-choice", _("Answered")));
    else {
      c.appendChild(luCardBtns([
        [_("Start"), async () => {
          LU_CHOICE[card.id] = _("Start");
          const r = await luWorkAct("accept", { id: card.id }, _("Started as a task"));
          if (!r) delete LU_CHOICE[card.id];
          fill();
        }, true],
        [_("Not now"), async () => { LU_CHOICE[card.id] = _("Not now"); await luWorkAct("dismiss", { id: card.id }); fill(); }],
      ]));
    }
  };
  row._fill = fill;
  if (luWorkSeen) fill(); else loadWork();
  return row;
}

// A short usage limit stopped the work: it goes on by itself at card.at (alice/limitwait.py), or now, or never
function luResumeCard(card) {
  const row = luCardRow(0);
  row.dataset.card = card.id;
  const c = el("div", "lu-try");
  const at = new Date((card.at || 0) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const h = el("header"), t = el("div");
  t.append(el("small", "", _("Usage limit reached")), el("h3", "", _("Continuing by itself at {time}", { time: at })));
  h.append(luTile("clock", "blue"), t);
  c.appendChild(h);
  row.appendChild(c);
  // the server answers the card when the plan ends (continued / cancelled): then it is a quiet line
  if (card.answer) row.appendChild(el("p", "lu-choice", card.answer));
  else {
    const act = async (action) => {
      const r = await api("/api/feed/answer", { id: card.id, action });
      if (!r || r.ok === false) toast((r && r.error) || _("Didn't work"));
    };
    c.appendChild(luCardBtns([[_("Continue now"), () => act("now"), true], [_("Cancel"), () => act("cancel")]]));
  }
  return row;
}

// eslint-disable-next-line no-func-assign
cardNode = function (card) {
  if (!card || !card.kind) return null;
  if (card.kind === "resume") return luResumeCard(card);
  if (card.kind === "brief") return luBriefCard(card);
  if (card.kind === "tool") return luToolCard(card);
  if (card.kind === "suggestion") return luSuggestCard(card);
  return null;
};

// Answers ALICE thinks you may give next, one tap each, at the end of the talk
function luDropPills() { $$("#messages .lu-taps").forEach((n) => n.remove()); }
function luShowPills(items) {
  luDropPills();
  if (!items || !items.length) return;
  const row = el("div", "lu-taps");
  row.setAttribute("role", "group");
  row.setAttribute("aria-label", _("Answer with one tap: {items}", { items: items.join(", ") }));
  for (const t of items) {
    const b = el("button", "", t);
    b.type = "button";
    b.addEventListener("click", () => { luDropPills(); submit(t); });
    row.appendChild(b);
  }
  add(row);
}
const _luAddUserPills = addUser;
// eslint-disable-next-line no-func-assign
addUser = function (...a) { luDropPills(); return _luAddUserPills(...a); };

// A card that arrives while the chat is open (made by the core in the background, or an answer from another window)
function luOnCard(ev) {
  const card = ev.card;
  if (!card || card.sid !== (S.status && S.status.session)) return;
  const old = $(`#messages [data-card="${card.id}"]`);
  const n = cardNode(card);
  if (!n) return;
  if (old) old.replaceWith(n); else add(n);
}
// The core makes the day's cards when the main chat is in front (not a channel, not a task): ask when it shows
function luFeedTick() {
  if (document.hidden || app.dataset.sec !== "chat" || S.busy) return;
  api("/api/feed/tick", {});
}
document.addEventListener("DOMContentLoaded", () => {
  const prevCard = handlers.card;
  handlers.card = (ev) => { if (prevCard) prevCard(ev); luOnCard(ev); };
  // main.js defines showSuggest after this file ran: this page's own replaces it here
  showSuggest = luShowPills;  // eslint-disable-line no-func-assign
  setTimeout(luFeedTick, 4000);
  setInterval(luFeedTick, 10 * 60 * 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) setTimeout(luFeedTick, 1500); });
});

/* ================================================================== a usage limit, as one line over the message box */
// "Claude Pro · 5-hour limit reached · resets 18:30", not a note in the chat. The newest one shows; the others are in
// its tooltip; × hides it.
const LU_QUOTA = [];
function luQuotaShort(text) {
  // "Quota warning: the Claude (Pro / Max) account x@y used 100% of its 5 hours quota, resets 13.12 18:30. Another…"
  const m = /the (.+?) account \S+ used (\d+)% of its (.+?) quota(?:, resets ([^.]+(?:\.\d+)?[^.]*))?\./i.exec(text || "");
  if (!m) return (text || "").split(". ")[0];
  const parts = [m[1].replace(/\s*\(.*?\)/, ""), _("{pct}% of the {window} limit used", { pct: m[2], window: m[3] })];
  if (m[4]) parts.push(_("resets {when}", { when: m[4].trim() }));
  if (/Another .* account is ready/i.test(text)) parts.push(_("switched to another account"));
  return parts.join(" · ");
}
function luQuotaDraw() {
  const slot = $("#composerWrap");
  if (!slot) return;
  let line = slot.querySelector(".lu-quota");
  if (!LU_QUOTA.length) { if (line) line.remove(); return; }
  if (!line) {
    line = el("div", "lu-quota");
    const txt = el("span", "lu-quota-text");
    const x = el("button", "lu-quota-x");
    x.type = "button";
    x.setAttribute("aria-label", _("Hide"));
    x.appendChild(svg(IC.x));
    x.addEventListener("click", () => { LU_QUOTA.length = 0; luQuotaDraw(); });
    line.append(txt, x);
    slot.insertBefore(line, $("#composer"));
  }
  const last = LU_QUOTA[LU_QUOTA.length - 1];
  const txt = line.querySelector(".lu-quota-text");
  txt.textContent = luQuotaShort(last) + (LU_QUOTA.length > 1 ? " (+" + (LU_QUOTA.length - 1) + ")" : "");
  line.title = LU_QUOTA.join("\n\n");
}
document.addEventListener("DOMContentLoaded", () => {
  handlers.quota = (ev) => {
    if (!ev.text) return;
    const i = LU_QUOTA.indexOf(ev.text);
    if (i >= 0) LU_QUOTA.splice(i, 1);
    LU_QUOTA.push(ev.text);
    if (LU_QUOTA.length > 4) LU_QUOTA.shift();
    luQuotaDraw();
  };
});
/* ================================================================== motion (docs/DESIGN.md, Motion) */
// Each page opens its own way, and only when it really opens (never on a redraw): the conversation fades back in,
// Create's compose box rises and its tiles grow in one after another, a channel rises in. Memory (kasa.js) and the
// side pane (side.js) do their own.
const _luMarkSectionMotion = markSection;
markSection = function (sec) {  // eslint-disable-line no-func-assign
  const was = LUM.motionAt;
  _luMarkSectionMotion(sec);
  // a settings page is shown in the Settings window (settings.js), over the page that stays: that page doesn't move
  if (sec in SECTIONS) return;
  const now = sec === "projects" && S.proj ? "chan:" + S.proj.id : sec;
  LUM.motionAt = now;
  if (now === was) return;
  if (sec === "tasks") LUM.tasksOpens = (LUM.tasksOpens || 0) + 1;
  if (sec === "chat") atEnter($("#scroller"), undefined, "fade");
  else if (sec === "projects" && !S.proj) { LUM.createFresh = true; atEnter($("#createTab"), undefined, "fade"); }
  else if (sec === "projects") atEnter($("#projectView"));
};
// another chat opened (or the same one rewound): its messages fade in rather than appear all at once
const _luRenderHistoryMotion = renderHistory;
renderHistory = function (items) {  // eslint-disable-line no-func-assign
  _luRenderHistoryMotion(items);
  if (app.dataset.sec === "chat" && !S.proj) atEnter($("#messages"), undefined, "fade");
};
$("#createGrid").classList.add("at-stagger", "is-grow");
// The task list comes in row after row when it opens (the Tasks page, the side pane) or shows another tab, and when its
// rows first arrive; never on the refresh every 15 seconds or when a group folds.
$("#tpList").classList.add("at-stagger");
const _luDrawPaneMotion = drawPane;
drawPane = function (...a) {  // eslint-disable-line no-func-assign
  const out = _luDrawPaneMotion.apply(this, a);
  const list = $("#tpList");
  if (!list) return out;
  const open = app.classList.contains("tasks-open");
  if (open && !LUM.tasksShown) LUM.tasksOpens = (LUM.tasksOpens || 0) + 1;
  LUM.tasksShown = open;
  if (open) atEnter(list, [LUM.tasksOpens || 0, PANE.tab, !!list.querySelector(".lu-job")].join(":"));
  return out;
};
// the list closes by many ways (its button, Escape, leaving the Tasks page): whichever, the next opening is a new one
if (typeof MutationObserver === "function") {
  new MutationObserver(() => { if (!app.classList.contains("tasks-open")) LUM.tasksShown = false; })
    .observe(app, { attributes: true, attributeFilter: ["class"] });
}
