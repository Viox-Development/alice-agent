"use strict";

/* ALICE's renderers on Duet's own markup. index.html carries Duet's interface as captured (rail, conversation, tasks
   pane, task page) plus <template>s of its rows: a user bubble, an agent reply, a session row, a task row, a task
   section, a meta chip, the "N steps" button and a step line. The functions below replace app.js / projects.js /
   pane.js renderers of the same name, so every message, chat, project and task the app draws is a clone of Duet's own
   row with ALICE's data in it. Loaded after those files and before main.js starts the app. */

const DUET = { pageTask: null };

function dClone(id) {
  const t = document.getElementById(id);
  return t ? t.content.firstElementChild.cloneNode(true) : null;
}
// The deepest element holding the given text node (Duet wraps labels in several spans).
function dTextHost(root) {
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.data.trim() && !n.parentElement.closest('[data-cds="Icon"], .sr-only') ? 1 : 2),
  });
  const n = w.nextNode();
  return n ? n.parentElement : null;
}
function dAgo(ts) {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return _("now");
  if (s < 3600) return _("{n} min ago", { n: Math.floor(s / 60) });
  if (s < 86400) return _("{n} h ago", { n: Math.floor(s / 3600) });
  if (s < 7 * 86400) return _("{n} days ago", { n: Math.floor(s / 86400) });
  if (s < 14 * 86400) return _("last week");
  return new Date(ts * 1000).toLocaleDateString(ALICE_LOCALE, { day: "numeric", month: "short" });
}
function dShort(ts) {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 3600) return _("{n} m", { n: Math.max(1, Math.floor(s / 60)) });
  if (s < 86400) return _("{n} h", { n: Math.floor(s / 3600) });
  return _("{n} d", { n: Math.floor(s / 86400) });
}
// A ghost icon button as Duet draws them (the rail's "more" button is the model), with one of ALICE's icons.
function dIconBtn(icon, label, onClick) {
  const b = $("#railMore").cloneNode(true);
  b.removeAttribute("id");
  b.removeAttribute("data-i18n-attr");
  b.title = label;
  b.setAttribute("aria-label", label);
  const ic = b.querySelector('[data-cds="Icon"]');
  if (ic) ic.replaceWith(svg(icon, "d-svg"));
  b.addEventListener("click", (e) => { e.stopPropagation(); onClick(e); });
  return b;
}
function dActions(root, buttons) {
  const strip = el("div", "d-acts");
  for (const [icon, label, fn] of buttons) strip.appendChild(dIconBtn(icon, label, fn));
  root.appendChild(strip);
  return strip;
}

/* ================================================================== messages */
function addUser(text, mi, images) {
  const root = dClone("tplUser");
  root.classList.add("turn-user", "d-turn");
  for (const a of ["aria-posinset", "aria-setsize", "data-message-count", "data-message-position"]) root.removeAttribute(a);
  root.dataset.say = text;
  root.dataset.mi = mi === undefined || mi === null ? "" : String(mi);  // ALICE's reactions find their bubble by it
  const bubble = root.querySelector("[aria-keyshortcuts]");
  if (bubble) bubble.setAttribute("aria-label", _("You") + ": " + text);
  const prose = root.querySelector('[data-slot="text"]');
  prose.classList.add("d-user-text");
  if (images && images.length) {
    const th = el("div", "thumbs d-thumbs");
    for (const src of images) {
      const img = el("img");
      img.src = src.startsWith("data:") ? src : "data:image/png;base64," + src;
      img.addEventListener("click", () => showImage(img.src));
      th.appendChild(img);
    }
    prose.appendChild(th);
  }
  prose.appendChild(document.createTextNode(text));
  const time = root.querySelector('[data-slot="time"]');
  if (time) time.textContent = new Date().toLocaleTimeString(ALICE_LOCALE, { hour: "2-digit", minute: "2-digit" });
  const acts = [[IC.copy, _("Copy"), () => copyText(text)]];
  if (mi !== undefined && mi !== null) {
    acts.push([IC.edit, _("Edit"), () => editInline(root, text, mi)]);
    acts.push([IC.rewind, _("Rewind"), () => rewindTo(mi, false)]);
    (bubble || prose).addEventListener("dblclick", () => editInline(root, text, mi));
  }
  dActions(root, acts).classList.add("d-acts-user");
  return add(root, true);
}

function dAgent() {
  const root = dClone("tplAgent");
  root.classList.add("turn-ai", "d-turn");
  for (const a of ["aria-posinset", "aria-setsize", "data-message-count", "data-message-position"]) root.removeAttribute(a);
  const sheet = root.querySelector("[data-reply-sheet]");
  if (sheet) {
    sheet.style.removeProperty("width");
    sheet.removeAttribute("data-fits-words");
    // one reply = one sheet: rounded at both ends, as Duet draws a lone reply
    sheet.setAttribute("data-reply-sheet-opens", "");
    sheet.setAttribute("data-reply-sheet-ends", "");
  }
  const prose = root.querySelector('[data-slot="text"]');
  return { root, prose, sheet };
}
function ensureAi() {
  if (S.cur) return S.cur;
  hideWorking();
  const { root, prose, sheet } = dAgent();
  add(root);
  S.cur = { root, prose, sheet, text: "", thought: null, tStart: 0, raf: false };
  return S.cur;
}
function addAiStatic(text) {
  const { root, prose } = dAgent();
  setMd(prose, text);
  aiActions(root, text, "");
  add(root);
}
function aiActions(root, text, source) {
  const strip = dActions(root, [
    [IC.copy, _("Copy"), () => copyText(text)],
    [IC.down, _("Didn't like it"), () => dDislike(root, strip, text)],
  ]);
  if (source) strip.appendChild(el("span", "d-source text-caption text-secondary", source));
}
function dDislike(root, strip, text) {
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
    const d = el("details", "thought d-thought");
    const sum = el("summary", "text-footnote text-secondary");
    sum.append(svg(IC.chev), el("span", "shimmer", _("Thinking")));
    const body = el("div", "tbody text-footnote text-secondary");
    d.append(sum, body);
    const at = c.sheet || c.prose;
    at.parentNode.insertBefore(d, at);
    c.thought = { d, sum, body, text: "" };
    c.tStart = performance.now();
  }
  c.thought.text += t;
  c.thought.body.textContent = c.thought.text;
  toBottom();
}

// While a turn runs: Duet's quiet status line instead of a card.
function showWorking(label) {
  if (S.working) { S.working.querySelector(".lbl").textContent = label; return; }
  const w = el("div", "working d-working text-footnote text-secondary");
  w.appendChild(el("span", "lbl shimmer", label));
  const secs = el("span", "secs");
  w.appendChild(secs);
  const t0 = S.turnStart || performance.now();
  w._timer = setInterval(() => {
    const s = Math.round((performance.now() - t0) / 1000);
    secs.textContent = s >= 3 ? " · " + fmtSecs(s) : "";
  }, 1000);
  S.working = add(w);
}

// Tool calls: Duet folds the work into one quiet "N steps" line; the rows open under it.
function makeSteps() {
  const box = el("div", "steps d-steps collapsed");
  const head = dClone("tplStepsBtn");
  head.classList.add("steps-head");
  const label = dTextHost(head);
  label.textContent = _("Working");
  const meta = el("span", "d-steps-meta");
  label.after(meta);
  head.setAttribute("aria-expanded", "false");
  head.addEventListener("click", () => {
    box.classList.toggle("collapsed");
    head.setAttribute("aria-expanded", String(!box.classList.contains("collapsed")));
  });
  const body = el("div", "steps-body");
  box.append(head, body);
  box._t = label; box._meta = meta; box._body = body; box._t0 = performance.now();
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
  if (!box._ld) { box._ld = el("span", "d-loader d-loader-inline"); box._t.before(box._ld); }
  box._ld.hidden = !running;
  const parts = [];
  if (errs) parts.push(_("{n} errors", { n: errs }));
  if (!running && box._t1 && box._t1 > box._t0) parts.push(fmtDur((box._t1 - box._t0) / 1000));
  box._meta.textContent = parts.length ? " · " + parts.join(" · ") : "";
}
function collapseSteps() {
  for (const b of $$(".steps")) {
    if (b._done) continue;
    b._done = true;
    if (!PREFS.verbose) b.classList.add("collapsed");
  }
}

/* ================================================================== rail: sessions and channels */
function drawSessions() {
  const nav = $("#sessions");
  nav.replaceChildren();
  const q = ($("#sessSearch").value || "").trim().toLocaleLowerCase(ALICE_LOCALE);
  const f = DUET.filter || "all";
  const runningNow = new Set(S.status.running || []);
  const rows = (S.sessions || []).filter((s) => !q || (s.title + " " + s.cwd).toLocaleLowerCase(ALICE_LOCALE).includes(q))
    .filter((s) => f === "all" || (f === "running" && (runningNow.has(s.id) || (s.id === S.sid && S.busy)))
      || (f === "pinned" && s.pinned) || (f === "here" && s.cwd === S.status.cwd));
  if (!rows.length) {
    nav.appendChild(el("li", "side-empty text-footnote text-secondary", q ? _("No matching chats") : _("No chats yet")));
    drawChatTitle();
    return;
  }
  const ordered = [...rows.filter((s) => s.pinned), ...rows.filter((s) => !s.pinned)];
  const shown = DUET.allSessions || q ? ordered : ordered.slice(0, 12);
  const running = new Set(S.status.running || []);
  for (const s of shown) {
    const li = dClone("tplSess");
    const a = li.querySelector('[data-part="rail-session-row"]');
    a.classList.add("sess");
    a.dataset.id = s.id;
    a.tabIndex = 0;
    a.setAttribute("role", "button");
    a.setAttribute("aria-label", s.title || _("(empty)"));
    a.title = `${s.title}\n${s.cwd}`;
    const tips = a.querySelectorAll('[data-cds="OverflowTooltip"]');
    const title = tips[0].querySelector("span");
    title.textContent = s.title || _("(empty)");
    title.classList.add("st");
    const folder = (s.cwd || "").split(/[\\/]/).filter(Boolean).pop() || "";
    const sub = tips[1].firstElementChild;
    sub.replaceChildren();
    const state = el("span", running.has(s.id) ? "text-tint-blue" : "", running.has(s.id) ? _("Working") : dAgo(s.updated));
    if (running.has(s.id)) state.prepend(el("span", "d-loader d-loader-inline"));
    sub.append(state, document.createTextNode(folder ? " · " + folder : ""));
    const dot = a.querySelector('[data-part="new-dot"]');
    if (dot) dot.hidden = !s.unread;
    const more = dIconBtn(IC.more, _("Chat actions"), () => sessionMenu(more, s));
    more.classList.add("d-row-more");
    a.appendChild(more);
    a.addEventListener("click", () => resume(s.id));
    a.addEventListener("keydown", (e) => { if (e.key === "Enter") resume(s.id); if (e.key === "F2") renameSession(s); });
    a.addEventListener("dblclick", (e) => { e.preventDefault(); renameSession(s); });
    nav.appendChild(li);
  }
  const all = $("#sessAll");
  if (all) all.hidden = rows.length <= 12 || !!q;
  markSessions();
  drawChatTitle();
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

// Duet's channels: chats kept for one topic (name, purpose, colour). ALICE's projects are work, so they are in Tasks
// and Create; the rail lists the channel chats (dDrawChannels, below).
function drawProjects() {
  const rows = S.projects || [];
  const dot = $("#projDot");
  if (dot) dot.hidden = !rows.some((p) => p.questions || (p.members || []).some((m) => m.status === "review"));
  // only redraw Create's tiles here: showProjects() would load the projects again, whose arrival calls this again
  if (app.classList.contains("create-max")) drawCreate();
  dDrawChannels();
}

/* ================================================================== tasks pane and task page */
const D_RING = { needs: "text-tint-yellow", err: "text-tint-red", run: "text-tint-blue", ready: "text-tint-green",
  idle: "text-secondary", off: "text-secondary" };
function drawPane() {
  const list = $("#tpList");
  if (!list) return;
  const box = $("#tasksPane");
  for (const t of box.querySelectorAll("[data-tp]")) {
    const on = t.dataset.tp === PANE.tab;
    t.setAttribute("aria-selected", String(on));
    if (on) { t.setAttribute("data-active", ""); t.setAttribute("data-composite-item-active", ""); }
    else { t.removeAttribute("data-active"); t.removeAttribute("data-composite-item-active"); }
  }
  list.replaceChildren();
  // Duet's tabs: All = the work ALICE does for you (and what waits for your answer), Suggested = her proposals,
  // Scheduled = the jobs that run on a schedule (with the ones not running in their own group).
  let rows = paneRows();
  let groups = [["now", _("Important")], ["later", _("Can wait")]];
  if (PANE.tab === "needs") { rows = rows.filter((r) => r.suggestion); groups = [["later", _("Suggested")]]; }
  else if (PANE.tab === "scheduled") {
    rows = rows.filter((r) => r.task).map((r) => Object.assign({}, r, { group: r.task.enabled ? "on" : "off" }));
    groups = [["on", _("Scheduled")], ["off", _("Not running")]];
  } else rows = rows.filter((r) => !r.task && !r.suggestion);
  if (!rows.length) {
    list.appendChild(el("li", "d-empty text-footnote text-secondary", PANE.tab === "needs"
      ? _("No suggestions. ALICE adds jobs she could do for you here as she finds them.")
      : PANE.tab === "scheduled" ? _("No scheduled tasks.")
        : _("No tasks yet. Give ALICE a job; work that takes more than one answer shows up here.")));
  }
  for (const [gid, title] of groups) {
    const part = rows.filter((r) => r.group === gid);
    if (!part.length) continue;
    const sec = dClone("tplTaskSec");
    const btn = sec.querySelector('[data-part="tasks-pane-section"]');
    const spans = btn.querySelector("span").children;
    spans[0].textContent = title;
    spans[1].textContent = "· " + part.length;
    if (spans[2]) spans[2].textContent = _("{n} tasks", { n: part.length });
    const open = !PANE.closed[gid];
    btn.setAttribute("aria-expanded", String(open));
    const chev = btn.querySelector('[data-cds="Icon"]');
    if (chev) { if (open) chev.setAttribute("data-open", ""); else chev.removeAttribute("data-open"); }
    btn.addEventListener("click", () => { PANE.closed[gid] = !PANE.closed[gid]; drawPane(); });
    list.appendChild(sec);
    if (open) for (const r of part) list.appendChild(paneRow(r));
  }
  if (DUET.pageTask) {
    const r = paneRows().find((x) => x.key === DUET.pageTask);
    if (r) taskPage(r); else closeTaskPage();
  }
}
function paneRow(r) {
  const li = dClone("tplTaskRow");
  li.querySelector('[data-part="task-title"]').textContent = r.title || _("(untitled)");
  li.querySelector('[data-part="task-ago"]').textContent = r.ago ? dShort(r.ago) : "";
  const meta = li.querySelector('[data-part="line-meta"]');
  const lead = meta.querySelector('[data-part="needs-you"]');
  lead.textContent = r.meta[0] + (r.meta[1] ? " ·" : "");
  lead.className = "shrink-0 " + (D_RING[r.kind] === "text-secondary" ? "text-secondary" : D_RING[r.kind]);
  meta.querySelector('[data-cuts="line"]').textContent = r.meta[1] || "";
  const ring = li.querySelector('svg[data-part="task-state-icon"]');
  if (ring) {
    ring.setAttribute("class", "size-5 shrink-0 " + D_RING[r.kind]);
    const arc = ring.querySelectorAll("circle")[1];
    if (arc) arc.setAttribute("stroke-dasharray", r.kind === "run" ? "0.3 1" : r.kind === "idle" || r.kind === "off" ? "0 1" : "1 1");
  }
  const tick = li.querySelector('[data-part="task-state-tick"]');
  if (tick) { tick.setAttribute("aria-label", _("Run now")); tick.addEventListener("click", (e) => { e.stopPropagation(); if (r.task) taskCall("run", { id: r.task.id }).then(taskAfter(_("started"))); }); }
  const open = li.querySelector('[data-part="line-open"]');
  open.setAttribute("aria-label", [r.title, r.meta[0], r.meta[1]].filter(Boolean).join(", "));
  open.setAttribute("role", "button");
  open.tabIndex = 0;
  if (DUET.pageTask === r.key) open.setAttribute("aria-current", "page");
  const go = () => taskPage(r);
  open.addEventListener("click", go);
  open.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  const menu = li.querySelector('[data-part="task-menu"]');
  if (menu) {
    menu.removeAttribute("id");
    menu.setAttribute("aria-label", _("More"));
    menu.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); dTaskMenu(menu, r); });
  }
  return li;
}
function dMeta(text, cls) {
  const m = dClone("tplMeta");
  const last = m.lastElementChild;
  last.textContent = text;
  last.className = cls || "";
  return m;
}
function taskPage(r) {
  DUET.pageTask = r.key;
  const pg = $("#taskPage");
  pg.hidden = false;
  app.classList.add("task-page-open");
  // the narrow pane: the page covers the list, which must not take clicks; the full Tasks page has them side by side
  const under = $("#tasksPaneWrap [data-under-page]");
  if (under) under.inert = !app.classList.contains("tasks-max");
  $("#tpPageTitle").textContent = r.title || _("(untitled)");
  $("#tpOvTitle").textContent = r.title || _("(untitled)");
  const x = r.task || {}, a = r.approval || {};
  $("#tpOvBody").textContent = a.body || x.responsibility || x.description || x.last_result || "";
  const metaRow = $("#tpOvMetaRow");
  metaRow.replaceChildren(dMeta(r.meta[0], D_RING[r.kind] === "text-secondary" ? "" : D_RING[r.kind]));
  if (r.ago) metaRow.appendChild(dMeta(_("updated {ago}", { ago: dAgo(r.ago) })));
  if (x.when) metaRow.appendChild(dMeta(x.when));
  const steps = $("#tpSteps");
  steps.replaceChildren();
  const lines = [];
  if (x.last_result) lines.push([x.name || r.title, x.last_result]);
  if (a.action) lines.push([_("Done if you approve"), a.action]);
  for (const [head, res] of lines) {
    const li = dClone("tplStepLi");
    const t = dTextHost(li);
    if (t) t.textContent = head;
    const p = li.querySelector('[data-part="step-result"] p');
    if (p) p.textContent = res;
    for (const sr of li.querySelectorAll(".sr-only")) sr.remove();
    steps.appendChild(li);
  }
  $("#tpStepsBox").hidden = !lines.length;
  const extra = $("#tpExtra");
  extra.replaceChildren();
  if (r.approval) extra.appendChild(decisionCard(r.approval));
  drawPaneMarks();
}
function drawPaneMarks() {
  for (const o of $$('#tpList [data-part="line-open"]')) o.removeAttribute("aria-current");
}
function closeTaskPage() {
  DUET.pageTask = null;
  $("#taskPage").hidden = true;
  app.classList.remove("task-page-open");
  const under = $("#tasksPaneWrap [data-under-page]");
  if (under) under.inert = false;
}

// ALICE's thinking / permission menus anchor on their own (hidden) composer buttons; open them at the chevron.
function dMenuFrom(sel, fn) {
  const b = $(sel);
  if (!b) return fn();
  b.getBoundingClientRect = () => $("#composerMore").getBoundingClientRect();
  try { fn(); } finally { delete b.getBoundingClientRect; }
}

/* ================================================================== settings: Duet's settings window */
// Rows, segmented controls and switches are clones of the ones in Duet's settings; ui.js builds every settings page
// with setRow() and segmented(), so overriding those two puts each page into Duet's own rows.
function dSegThumb(seg) {
  const on = seg.querySelector('[role="radio"][aria-checked="true"]');
  const thumb = seg.querySelector("[data-flip-at]");
  if (!thumb) return;
  if (!on || !on.offsetWidth) { thumb.style.visibility = "hidden"; return; }
  thumb.style.width = on.offsetWidth + "px";
  thumb.style.transform = `translateX(${on.offsetLeft}px)`;
  thumb.style.visibility = "inherit";
}
function dSwitch(on, onPick) {
  const sw = dClone("tplSetSw");
  const set = (v) => {
    sw.setAttribute("aria-checked", String(v));
    for (const x of [sw, ...sw.querySelectorAll("span")]) { if (v) x.setAttribute("data-checked", ""); else x.removeAttribute("data-checked"); }
  };
  set(on);
  sw.tabIndex = 0;
  const flip = () => { const v = sw.getAttribute("aria-checked") !== "true"; set(v); onPick(v); };
  sw.addEventListener("click", flip);
  sw.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); flip(); } });
  return sw;
}
function segmented(options, value, onPick) {
  const keys = options.map(([k]) => String(k)).sort().join(",");
  if (options.length === 2 && keys === "0,1") return dSwitch(String(value) === "1", (v) => onPick(v ? "1" : "0"));
  const seg = dClone("tplSeg");
  const box = seg.querySelector(".contents .contents") || seg;
  for (const [k, label] of options) {
    const o = dClone("tplSegOpt");
    o.textContent = label;
    const on = k === value;
    o.setAttribute("aria-checked", String(on));
    if (on) { o.setAttribute("data-checked", ""); o.removeAttribute("data-unchecked"); }
    else { o.setAttribute("data-unchecked", ""); o.removeAttribute("data-checked"); }
    o.tabIndex = on ? 0 : -1;
    o.addEventListener("click", () => {
      onPick(k);
      for (const x of box.querySelectorAll('[role="radio"]')) {
        const me = x === o;
        x.setAttribute("aria-checked", String(me));
        if (me) { x.setAttribute("data-checked", ""); x.removeAttribute("data-unchecked"); }
        else { x.setAttribute("data-unchecked", ""); x.removeAttribute("data-checked"); }
      }
      dSegThumb(seg);
    });
    box.appendChild(o);
  }
  requestAnimationFrame(() => dSegThumb(seg));
  return seg;
}
function setRow(title, sub, control) {
  const r = dClone("tplSetRow");
  r.querySelector(".settings-row-title").textContent = title;
  const desc = r.querySelector("[data-settings-desc]");
  if (sub) desc.textContent = sub; else desc.remove();
  const ctl = r.querySelector("[data-settings-control]");
  if (control) {
    // A switch or field whose only label is the row's title: screen readers read it as just "switch" (#548).
    if (!control.hasAttribute("aria-label") && !control.hasAttribute("aria-labelledby")
        && control.matches('[role="switch"], [role="radiogroup"], input, select, textarea')) control.setAttribute("aria-label", title);
    ctl.appendChild(control);
  }
  return r;
}
// ALICE's own text buttons inside a settings page become Duet's settings button; the click goes to the original.
function dSetButtons(root) {
  for (const b of root.querySelectorAll("button.btn")) {
    if (b.closest("[data-cds]") || b.dataset.dDone) continue;
    b.dataset.dDone = "1";
    const d = dClone("tplSetBtn");
    const label = dTextHost(d) || d.lastElementChild;
    if (label) label.textContent = b.textContent.trim();
    d.disabled = b.disabled;
    d.addEventListener("click", (e) => { e.stopPropagation(); b.click(); });
    b.hidden = true;
    b.after(d);
  }
}
const SET_ORDER = ["general", "models", "voice", "tools", "memory", "assistant", "auto", "notes", "logs", "connect", "apikeys",
  "health", "system", "setup", "usage", "keys"];
const _showSettings = showSettings;
showSettings = async function (tab) {  // eslint-disable-line no-func-assign
  tab = tab || "general";
  const back = DUET.lastSec || "chat";
  await _showSettings(tab);
  const pane = $("#pageView .set-pane");
  const rows = $("#setRows");
  rows.replaceChildren();
  if (pane) {
    const tabs = pane.querySelector(".page-tabs");
    if (tabs) tabs.remove();
    const h2 = pane.querySelector(":scope > h2");
    $("#setTitle").textContent = h2 ? h2.textContent : "";
    if (h2) h2.remove();
    rows.appendChild(pane);
    dSetButtons(pane);
  }
  // the page under the window stays what it was
  goSection(back);
  const labels = Object.fromEntries(SETTINGS_TABS.map(([k, l, i]) => [k, [l, i]]));
  const nav = $("#setNav");
  nav.replaceChildren();
  for (const k of SET_ORDER) {
    if (!labels[k]) continue;
    const li = dClone(k === tab ? "tplSetOn" : "tplSetOff");
    const b = li.querySelector("button");
    const ic = b.querySelector('[data-cds="Icon"]');
    if (ic) { ic.textContent = ""; ic.appendChild(svg(labels[k][1], "d-svg")); }
    const t = b.querySelector(".truncate") || dTextHost(b);
    if (t) t.textContent = labels[k][0];
    b.dataset.tab = k;
    b.addEventListener("click", () => showSettings(k));
    nav.appendChild(li);
  }
  dFilterSet();
  $("#setLayer").hidden = false;
  requestAnimationFrame(() => rows.querySelectorAll('[data-cds="SegmentedControl"]').forEach(dSegThumb));
};
function dFilterSet() {
  const q = ($("#setSearch").value || "").trim().toLocaleLowerCase(ALICE_LOCALE);
  for (const li of $("#setNav").children) li.hidden = !!q && !li.textContent.toLocaleLowerCase(ALICE_LOCALE).includes(q);
  for (const r of $("#setRows").querySelectorAll("[data-settings-row]")) r.hidden = !!q && !r.textContent.toLocaleLowerCase(ALICE_LOCALE).includes(q);
}
function closeSettingsWindow() { $("#setLayer").hidden = true; }

/* ================================================================== search window (the rail's search button) */
const FIND = { items: [], shown: [], sel: 0 };
const FIND_ICON = { chat: "message-circle-solid", task: "circle-check", page: "settings" };
function findItems() {
  // Duet's "Go to a channel, task or page": channels, tasks (ALICE's projects among them), sessions, pages. ALICE's
  // commands (theme, model, mode, compact...) are found here too once you type: Ctrl+K is this window, nothing is lost.
  const items = [];
  for (const c of dChannels()) items.push({ kind: "chan", tint: c.channel.tint, label: c.title || _("(untitled)"), go: () => resume(c.id) });
  for (const r of (typeof paneRows === "function" ? paneRows() : [])) {
    items.push({ kind: "task", label: r.title || _("(untitled)"), note: r.kind === "needs" ? r.meta[0] : "", go: () => { paneOpen(true); taskPage(r); } });
  }
  for (const s of (S.sessions || []).filter((x) => !x.channel)) items.push({ kind: "chat", label: s.title || _("(empty)"), go: () => resume(s.id) });
  items.push({ kind: "page", label: _("Everything"), go: () => goSection("chat") });
  items.push({ kind: "page", label: _("Tasks"), go: () => goSection("tasks") });
  items.push({ kind: "page", label: _("Create"), go: () => goSection("projects") });
  items.push({ kind: "page", label: _("New channel"), go: () => dChannelDialog(null) });
  for (const [k, l] of SETTINGS_TABS) items.push({ kind: "page", label: l, go: () => showSettings(k) });
  for (const a of paletteItems()) {
    if (a.group === _("Chats") || a.group === _("Go to")) continue;
    items.push({ kind: "action", group: a.group, label: a.label, hint: a.hint || "", key: a.key || "", go: a.run, onlyAsked: true });
  }
  return items;
}
const FIND_KIND = () => ({ chat: _("Session"), chan: _("Channel"), task: _("Task"), page: _("Page"), action: _("Command") });
function drawFind() {
  const q = $("#findInput").value.trim().toLocaleLowerCase(ALICE_LOCALE);
  const hit = (it) => (it.label + " " + (it.group || "") + " " + (it.hint || "")).toLocaleLowerCase(ALICE_LOCALE).includes(q);
  FIND.shown = FIND.items.filter((it) => (q ? hit(it) : !it.onlyAsked)).slice(0, 50);
  FIND.sel = Math.min(FIND.sel, Math.max(0, FIND.shown.length - 1));
  const ul = $("#findList");
  ul.replaceChildren();
  const kinds = FIND_KIND();
  FIND.shown.forEach((it, i) => {
    const li = dClone("tplFind");
    const on = i === FIND.sel;
    li.setAttribute("aria-selected", String(on));
    if (on) { li.setAttribute("data-highlighted", ""); li.classList.add("bg-fill-ghost-selected", "text-primary"); li.classList.remove("text-secondary"); }
    else { li.removeAttribute("data-highlighted"); li.classList.remove("bg-fill-ghost-selected", "text-primary"); li.classList.add("text-secondary"); }
    const ic = li.querySelector('[data-cds="Icon"]');
    if (ic && it.kind === "chan") ic.replaceWith(dChanToken(it.tint));
    else if (ic) setCdsIcon(ic, FIND_ICON[it.kind] || FIND_ICON.page);
    const t = li.querySelector(".truncate");
    t.title = it.label;
    t.firstElementChild.textContent = it.label;
    const kind = li.querySelector('[data-part="thread-picker-kind"]');
    if (kind) kind.lastChild.textContent = it.kind === "action" ? (it.key ? it.group + " · " + it.key : it.group) : kinds[it.kind];
    if (it.note) {
      const n = el("span", "shrink-0 text-tint-yellow");
      n.append(el("span", "text-secondary", "· "), document.createTextNode(it.note));
      t.after(n);
    }
    li.setAttribute("aria-label", [it.label, it.note, kinds[it.kind]].filter(Boolean).join(", "));
    li.addEventListener("mousemove", () => { if (FIND.sel !== i) { FIND.sel = i; drawFind(); } });
    li.addEventListener("click", () => pickFind(i));
    ul.appendChild(li);
  });
  if (!FIND.shown.length) ul.appendChild(el("li", "px-3 py-2 text-body text-secondary", _("No results")));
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
  if (it) it.go();
}

/* ================================================================== dictation */
const DICT = { rec: null, chunks: [] };
async function dDictate() {
  const mic = $("#micBtn");
  if (DICT.rec) { DICT.rec.stop(); return; }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch (e) { toast(_("The microphone can't be used: {error}", { error: e.message || e.name })); return; }
  DICT.chunks = [];
  const rec = new MediaRecorder(stream);
  DICT.rec = rec;
  mic.classList.add("d-recording");
  rec.ondataavailable = (e) => { if (e.data.size) DICT.chunks.push(e.data); };
  rec.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop());
    DICT.rec = null;
    mic.classList.remove("d-recording");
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
// The rail's list title stays "Channels" whichever section is open (Duet's rail doesn't change).
const _markSection = markSection;
markSection = function (sec) {  // eslint-disable-line no-func-assign
  _markSection(sec);
  if (!(sec in SECTIONS)) DUET.lastSec = sec;
  // Duet's rail marks the open page with aria-current and its selected-row look
  for (const b of document.querySelectorAll("[data-sec].df-link-card")) {
    const on = b.dataset.sec === sec;
    if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    const li = b.closest("li");
    if (li) li.className = "group/row relative rounded-lg hover:layers-1-fill-ghost-hover forced-colors:after:hidden"
      + (on ? " current-nav-row bg-fill-ghost-selected" : "");
  }
  $("#sideTitle").textContent = _("Channels");
};

(() => {
  $("#sideTitle").textContent = _("Channels");
  const box = $("#tasksPane");
  for (const t of box.querySelectorAll("[data-tp]")) {
    t.addEventListener("click", () => { PANE.tab = t.dataset.tp; drawPane(); });
  }
  const form = $("#tpAdd").closest("form");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const v = $("#tpAdd").value.trim();
    if (!v) return;
    $("#tpAdd").value = "";
    dQuickTask(v);
  });
  // Settings window: ✕, Escape and a click outside close it; its search filters the list and the rows.
  $("#setClose").addEventListener("click", closeSettingsWindow);
  $("#setSearch").addEventListener("input", dFilterSet);
  $("#setLayer").addEventListener("mousedown", (e) => { if (!e.target.closest("#setDlg")) closeSettingsWindow(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#setLayer").hidden && $("#overlay").hidden && $("#menu").hidden) { e.stopPropagation(); closeSettingsWindow(); }
  }, true);
  // Duet's pane toggle (the ✕ at the pane's top, Ctrl+Alt+.) closes ALICE's tasks pane
  for (const tg of document.querySelectorAll('[aria-keyshortcuts="Control+Alt+."]')) {
    tg.setAttribute("aria-label", _("Close the pane"));
    tg.title = _("Close the pane");
    tg.addEventListener("click", () => dPaneClose());
  }
  // its "Add" button is enabled only while there is text, as in Duet
  const addBtn = form.querySelector('button[aria-label="Add"], button[type="submit"]');
  if (addBtn) {
    const sync = () => { addBtn.disabled = !$("#tpAdd").value.trim(); };
    $("#tpAdd").addEventListener("input", sync);
    form.addEventListener("submit", () => setTimeout(sync));
  }
  const close = $("#tasksPaneWrap").querySelector('[aria-label="Kapat"], [aria-label="Close"]');
  if (close) { close.setAttribute("aria-label", _("Close")); close.addEventListener("click", () => paneOpen(false)); }
  $("#tpBack").addEventListener("click", closeTaskPage);
  $("#tpChat").addEventListener("click", () => { closeTaskPage(); goSection("chat"); });
  $("#tpDone").addEventListener("click", () => {
    const r = paneRows().find((x) => x.key === DUET.pageTask);
    if (r && r.task) taskCall("run", { id: r.task.id }).then(taskAfter(_("started")));
  });
  $("#tpMenu") && $("#tpMenu").addEventListener("click", (e) => {
    const r = paneRows().find((x) => x.key === DUET.pageTask);
    if (r) { e.stopPropagation(); dTaskMenu($("#tpMenu"), r); }
  });
  const reply = $("#tpReply");
  reply.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey) return;
    e.preventDefault();
    const v = reply.value.trim();
    const r = paneRows().find((x) => x.key === DUET.pageTask);
    if (!v || !r) return;
    reply.value = "";
    if (r.approval) taskCall("answer", { id: r.approval.id, decision: "reply", reply: v }).then(taskAfter(_("answer sent")));
    else if (r.task) taskDialog(Object.assign({}, r.task, { responsibility: (r.task.responsibility || "") + "\n" + v }));
  });

  // Rail: "New channel" = new project, the filter button opens the search, "Show all" lists every session.
  $("#newProjectRow").addEventListener("click", () => dChannelDialog(null));
  // Filter: Duet's "Status" menu; ALICE filters the session list by what the chat is doing.
  $("#railFilter").addEventListener("click", (e) => {
    e.stopPropagation();
    openMenu($("#railFilter"), (m) => {
      const pick = (v) => { DUET.filter = v; $("#railFilter").toggleAttribute("aria-pressed", v !== "all"); drawSessions(); };
      const cur = DUET.filter || "all";
      menuItem(m, cur === "all" ? IC.check : IC.list, _("All chats"), "", () => pick("all"));
      menuItem(m, cur === "running" ? IC.check : IC.bolt, _("Working now"), "", () => pick("running"));
      menuItem(m, cur === "pinned" ? IC.check : IC.pin, _("Pinned"), "", () => pick("pinned"));
      menuItem(m, cur === "here" ? IC.check : IC.folder, _("This folder"), "", () => pick("here"));
    }, "left", true);
  });
  $("#sessAll").addEventListener("click", () => {
    DUET.allSessions = !DUET.allSessions;
    const t = dTextHost($("#sessAll"));
    if (t) t.textContent = DUET.allSessions ? _("Show less") : _("Show all");
    drawSessions();
  });
  // The rail's search button opens Duet's search window: chats, channels, tasks and pages in one list.
  $("#sessSearchBtn").addEventListener("click", openFind);
  $("#findInput").addEventListener("input", () => { FIND.sel = 0; drawFind(); });
  $("#findInput").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); FIND.sel = Math.min(FIND.sel + 1, FIND.shown.length - 1); drawFind(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); FIND.sel = Math.max(FIND.sel - 1, 0); drawFind(); }
    else if (e.key === "Enter") { e.preventDefault(); pickFind(FIND.sel); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeFind(); }
  });
  $("#findLayer").addEventListener("mousedown", (e) => { if (!e.target.closest("#findDlg")) closeFind(); });
  // Duet's microphone: record, the computer transcribes (/api/transcribe), the text goes into the composer.
  const mic = $("#micBtn").querySelector("button:not(#composerMore)");
  if (mic) mic.addEventListener("click", dDictate);
  $("#railMore").addEventListener("click", (e) => {
    e.stopPropagation();
    openMenu($("#railMore"), (m) => {
      menuItem(m, IC.bolt, _("Automations"), _("Rules, notes, logs"), () => goSection("auto"));
      menuItem(m, IC.term, _("System"), _("Core, assistant, voice"), () => goSection("system"));
      menuItem(m, IC.plug, _("Connections"), _("Services and keys"), () => goSection("connect"));
    }, "left", true);
  });
  // The microphone's chevron: model, thinking and permission mode, which Duet keeps out of the composer.
  $("#composerMore").addEventListener("click", (e) => {
    e.stopPropagation();
    openMenu($("#composerMore"), (m) => {
      menuItem(m, IC.spark, _("Model"), $("#modelBtn") ? $("#modelBtn").textContent.trim() : "", () => modelMenu($("#composerMore")));
      menuItem(m, IC.brain, _("Thinking"), $("#thinkBtn") ? $("#thinkBtn").textContent.trim() : "", () => dMenuFrom("#thinkBtn", thinkMenu));
      menuItem(m, IC.shield, _("Permissions"), $("#modeBtn") ? $("#modeBtn").textContent.trim() : "", () => dMenuFrom("#modeBtn", modeMenu));
    }, "right", false);
  });
})();

/* ================================================================== Tasks page = Duet's maximized tasks pane */
// Duet has no separate Tasks page: "Tasks" in the rail maximizes the tasks pane, with the open task beside the list.
const _markSectionTasks = markSection;
markSection = function (sec) {  // eslint-disable-line no-func-assign
  const was = app.classList.contains("tasks-max");
  _markSectionTasks(sec);
  const on = sec === "tasks";
  if (on && !was) DUET.paneWas = app.classList.contains("tasks-open");
  app.classList.toggle("tasks-max", on);
  const lay = $('[data-part="tabs-column"]');
  if (lay) lay.dataset.pane = on ? "maximized" : "open";
  if (on) {
    app.classList.add("tasks-open");
    const under = $("#tasksPaneWrap [data-under-page]");
    if (under) under.inert = false;  // full page: the list sits beside the open task and keeps its clicks
    app.classList.remove("in-page");
    $("#pageView").hidden = true;
  } else if (was) {
    app.classList.toggle("tasks-open", !!DUET.paneWas);
    closeTaskPage();
    drawPaneMarks();
  }
};
showTasks = async function () {  // eslint-disable-line no-func-assign
  if (S.proj) closeProject();
  markSection("tasks");
  dTaskEmpty();
  await loadTasks();
  drawPane();
  if (!DUET.pageTask) { const first = paneRows().find((x) => !x.project); if (first) taskPage(first); }
};
drawTasks = function () {  // eslint-disable-line no-func-assign
  if (app.classList.contains("tasks-open")) drawPane();
};
function dTaskEmpty() {
  if ($("#tpEmpty")) return;
  const box = el("div", "");
  box.id = "tpEmpty";
  box.append(el("p", "text-body font-medium text-primary", _("No task open")),
    el("p", "text-footnote text-secondary", _("Pick a task on the left, or write a new one above the list.")));
  $("#taskPage").after(box);
}
/* ================================================================== Create page = Duet's maximized pages tab */
// "Create" in the rail: Duet's hero compose box asks ALICE to make something; the files she made are the tiles below.
const _markSectionCreate = markSection;
markSection = function (sec) {  // eslint-disable-line no-func-assign
  _markSectionCreate(sec);
  const on = sec === "projects" && !S.proj;
  app.classList.toggle("create-max", on);
  $("#createTab").hidden = !on;
  // an open project is a channel: its row in the rail is the current one, not "Create"
  if (sec === "projects" && S.proj) {
    for (const b of document.querySelectorAll('[data-sec="projects"].df-link-card')) {
      b.removeAttribute("aria-current");
      const li = b.closest("li");
      if (li) li.classList.remove("current-nav-row", "bg-fill-ghost-selected");
    }
  }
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
// Duet's Create: the tiles under the compose box are the files Claude made. ALICE's are the files she made and sent
// you (send_file), newest first (alice/work.py keeps the list); a tile previews or opens the file, its ⋯ menu has
// Preview / Open / Show in folder / Open the chat / Archive.
DUET.created = null;
async function loadCreated() {
  const r = await api("/api/created");
  if (Array.isArray(r)) { DUET.created = r; drawCreate(); }
  return DUET.created;
}
function dCreatedOpen(f) { return openFile(f); }
function dCreatedMenu(anchor, f) {
  openMenu(anchor, (m) => {
    menuItem(m, IC.expand, _("Open"), "", () => openFile(f));
    menuItem(m, IC.folder, _("Show in folder"), "", () => api("/api/reveal", { path: f.path, folder: true }));
    if (f.sid) menuItem(m, IC.chat, _("Open the chat"), _("Where ALICE made it"), () => resume(f.sid));
    menuItem(m, IC.trash, _("Archive"), _("Leaves Create; the file stays on disk"), async () => {
      const r = await api("/api/work/action", { action: "archive_file", path: f.path });
      if (!r || r.ok === false) return toast((r && r.error) || _("Didn't work"));
      loadCreated();
    });
  }, "right", true);
}
// A tile shows the file itself, like Duet: a small sheet with the document's first lines, the picture, or the type's
// coloured badge. Read once per file version (path + time).
DUET.thumbs = DUET.thumbs || {};
function dThumbSheet(r) {
  const sheet = el("div", "d-thumb-sheet");
  if (r.kind === "office") {
    sheet.innerHTML = DOMPurify.sanitize(r.html || "", { ALLOWED_TAGS: ["h1", "h2", "h3", "h4", "p", "strong", "em", "ul", "li", "table", "tr", "td", "section"], ALLOWED_ATTR: [] });
  } else if (r.kind === "markdown") {
    sheet.replaceChildren(renderMd((r.text || "").slice(0, 1500)));
  } else {
    sheet.classList.add("d-thumb-code");
    sheet.textContent = (r.text || "").slice(0, 900);
  }
  return sheet;
}
function dTileThumb(box, f) {
  if (!box) return;
  const [, tint] = dFileKind(f.name);
  const wrap = el("div", "d-thumb");
  box.appendChild(wrap);
  const badge = () => {
    const b = el("span", "d-thumb-badge", (f.name.split(".").pop() || "").slice(0, 4).toUpperCase());
    b.dataset.tint = tint;
    wrap.replaceChildren(b);
    wrap.classList.add("d-thumb-plain");
  };
  if (!PREVIEWABLE.test(f.name) || /\.pdf$/i.test(f.name)) return badge();
  const key = f.path + "|" + f.ts;
  const fill = (r) => {
    if (!r || !r.ok) return badge();
    wrap.classList.remove("d-thumb-plain");
    if (r.kind === "image") { const i = el("img"); i.alt = ""; i.src = `data:${r.mime};base64,${r.b64}`; wrap.replaceChildren(i); return; }
    if (r.kind === "html") return badge();
    const b = el("span", "d-thumb-badge d-thumb-corner", (f.name.split(".").pop() || "").slice(0, 4).toUpperCase());
    b.dataset.tint = tint;
    wrap.replaceChildren(dThumbSheet(r), b);
  };
  if (DUET.thumbs[key]) return fill(DUET.thumbs[key]);
  badge();
  api("/api/file_preview?path=" + encodeURIComponent(f.path)).then((r) => {
    if (r && r.ok && r.kind !== "image") delete r.b64;
    DUET.thumbs[key] = r;
    fill(r);
  });
}
function drawCreate() {
  if (!app.classList.contains("create-max")) return;
  const grid = $("#createGrid");
  const rows = DUET.created || [];
  const shown = DUET.allProjects ? rows : rows.slice(0, 12);
  // the same tiles: leave them be (a redraw under the mouse cancels the click it is in the middle of)
  const key = JSON.stringify([ALICE_LOCALE, !!DUET.allProjects, shown.map((f) => [f.path, f.size, f.ts])]);
  if (key === DUET.createKey && grid.childElementCount) return;
  DUET.createKey = key;
  grid.dataset.empty = DUET.created ? _("Nothing here yet. The documents, pages and files ALICE makes for you show up here.") : "…";
  grid.replaceChildren();
  for (const f of shown) {
    const tile = dClone("tplTile");
    const title = tile.querySelector('[data-part="tile-title"]');
    title.textContent = f.name;
    title.tabIndex = 0;
    tile.title = f.path;
    const meta = tile.querySelector('[data-part="tile-meta"]');
    meta.textContent = [dFileKind(f.name)[0], fmtSize(f.size || 0), dAgo(f.ts)].filter(Boolean).join(" · ");
    dTileThumb(tile.querySelector('[data-cds="CardMedia"] > span'), f);
    const said = tile.querySelector('[data-part="tile-said"]');
    if (said) said.textContent = (f.path || "").replace(/[\\/][^\\/]*$/, "");
    const more = tile.querySelector('[data-part="more"]');
    if (more) {
      more.setAttribute("aria-label", _("More options for {name}", { name: f.name }));
      more.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); dCreatedMenu(more, f); });
    }
    const go = () => dCreatedOpen(f);
    tile.querySelector('[data-cds="PictureTile"]').addEventListener("click", go);
    title.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
    grid.appendChild(tile);
  }
  const all = $("#createAll");
  all.hidden = rows.length <= 12;
  const lab = all.querySelector(".cds-btn-label");
  if (lab) lab.textContent = DUET.allProjects ? _("Show less") : _("Show all");
}
// Duet's Create: a kind card puts its coloured chip in front of the text ("Web page ×"); Enter hands the request to
// the conversation, where ALICE makes it (and starts an agent team for big jobs, as she does for any message).
const D_KINDS = {
  doc: { label: _("Document"), icon: "file", tint: "blue", ask: _("Make a document") },
  site: { label: _("Web page"), icon: "globe", tint: "orange", ask: _("Make a web page") },
  sheet: { label: _("Spreadsheets"), icon: "table", tint: "aqua", ask: _("Make a spreadsheet") },
  deck: { label: _("Presentation"), icon: "presentation", tint: "yellow", ask: _("Make a presentation") },
  data: { label: _("Data"), icon: "chart-line", tint: "violet", ask: _("Make a data analysis") },
  design: { label: _("Design"), icon: "palette", tint: "violet", ask: _("Make a design") },
};
function dCreateKind(kind) {
  DUET.createKind = D_KINDS[kind] ? kind : "";
  const k = D_KINDS[DUET.createKind];
  const pill = $("#createPill");
  pill.hidden = !k;
  for (const b of document.querySelectorAll("#createTab [data-kind]")) b.toggleAttribute("aria-current", b.dataset.kind === DUET.createKind);
  const inp = $("#createInput");
  if (!k) { inp.style.removeProperty("--skill-mark-w"); return; }
  const badge = $("#createBadge");
  badge.className = badge.className.replace(/\b(bg|text)-tint-[a-z]+\b/g, "").trim() + ` bg-tint-${k.tint} text-tint-${k.tint}`;
  setCdsIcon($("#createKindIcon"), k.icon);
  $("#createKindLabel").textContent = k.label;
  inp.style.setProperty("--skill-mark-w", pill.offsetWidth + "px");
}
function dCreateGo() {
  const inp = $("#createInput");
  const v = inp.value.trim();
  const k = D_KINDS[DUET.createKind];
  if (!v && !k) { inp.focus(); return; }
  const text = k ? (v ? `${k.ask}: ${v}` : k.ask) : v;
  inp.value = "";
  $("#createTab").classList.remove("has-text");
  dCreateKind("");
  // Duet: what you ask for in Create starts as a task; you land on its page in Tasks and follow it there
  dWorkAct("start", { text, title: text.split("\n")[0].slice(0, 80) }, _("Started as a task")).then((r) => {
    if (!r || !r.id) return;
    goSection("tasks");
    PANE.tab = "all";
    DUET.pageTask = "w:" + r.id;
    drawPane();
  });
}
(() => {
  const inp = $("#createInput");
  const sync = () => $("#createTab").classList.toggle("has-text", !!inp.value);
  inp.addEventListener("input", sync);
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); dCreateGo(); }
    else if (e.key === "Backspace" && !inp.value && DUET.createKind) dCreateKind("");
  });
  $("#createSend").addEventListener("click", dCreateGo);
  $("#createKindX").addEventListener("click", () => { dCreateKind(""); inp.focus(); });
  for (const b of document.querySelectorAll("#createTab [data-kind]")) {
    b.addEventListener("click", () => { dCreateKind(DUET.createKind === b.dataset.kind ? "" : b.dataset.kind); inp.focus(); });
  }
  $("#createAll").addEventListener("click", () => { DUET.allProjects = !DUET.allProjects; drawCreate(); });
})();

/* ================================================================== projects = Duet channels */
// A Duet channel is the normal conversation: the channel's name and options in the thread bar, its messages in the
// thread, Duet's composer under it and the side pane beside it. An ALICE project opens the same way: the selected
// agent's conversation is the thread, the composer writes to it, the team is listed in the pane with Duet's task rows.
// ALICE's own project renderer still builds everything (answers, review, council, diff); only its frame is swapped.
chatBubble = function (text) {  // eslint-disable-line no-func-assign
  const root = dClone("tplUser");
  root.classList.add("turn-user", "d-turn");
  for (const a of ["aria-posinset", "aria-setsize", "data-message-count", "data-message-position"]) root.removeAttribute(a);
  const prose = root.querySelector('[data-slot="text"]');
  prose.classList.add("d-user-text");
  prose.appendChild(document.createTextNode(text));
  const time = root.querySelector('[data-slot="time"]');
  if (time) time.textContent = "";
  dActions(root, [[IC.copy, _("Copy"), () => copyText(text)]]).classList.add("d-acts-user");
  return root;
};
chatAi = function (text) {  // eslint-disable-line no-func-assign
  const { root, prose } = dAgent();
  setMd(prose, text);
  aiActions(root, text, "");
  return root;
};
// a team message is a reply in the thread, its sender named above it (system notes stay a quiet line)
const _msgCard = msgCard;
msgCard = function (from, to, text) {  // eslint-disable-line no-func-assign
  if (from === "sistem" || from === "kullanıcı") return _msgCard(from, to, text);
  const { root, prose, sheet } = dAgent();
  const who = el("div", "text-footnote font-medium text-secondary d-from",
    (from === "alice" ? "Alice" : from) + (to && to !== "alice" ? " → " + to : ""));
  (sheet || prose).before(who);
  if (from === "kullanıcı") text = text.replace(/^Sorduğun soruya cevap \([\s\S]*?\): /, "");
  setMd(prose, text);
  aiActions(root, text, "");
  return root;
};
// an agent's tool calls fold into Duet's "N steps" line, as in a chat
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
const D_TEAM_RING = { running: "run", waiting: "run", asking: "needs", review: "needs", failed: "err", stopped: "err",
  done: "ready", queued: "idle", idle: "idle" };
function dChanHead() {
  let h = $("#chanHead");
  if (h) return h;
  h = dClone("tplChanHead");
  h.id = "chanHead";
  document.querySelector('[data-testid="messages-thread-title"]').appendChild(h);
  const more = h.querySelector('[data-part="chan-more"]');
  more.addEventListener("click", (e) => { e.stopPropagation(); if (S.proj) dChanMenu(more); else dChanChatMenu(more); });
  h.querySelector('[data-details-door="door"]').addEventListener("click", () => {
    DUET.chanPaneHidden = !DUET.chanPaneHidden;
    app.classList.toggle("chan-pane-off", DUET.chanPaneHidden);
  });
  return h;
}
// "Channel options": the project's buttons (add an agent, resume / stop) and the rest of its ⋯ menu
function dChanMenu(anchor) {
  const acts = [...document.querySelectorAll("#projectView .pv-actions > .btn")];
  const pvMore = $("#projectView .pv-more");
  const agentActs = [...document.querySelectorAll("#projectView .pv-detail .pd-head .btn")];
  const who = ($("#projectView .pv-detail .pd-name b") || {}).textContent || "";
  openMenu(anchor, (m) => {
    const ICON = { [_("Add an agent")]: IC.plus, [_("Resume")]: IC.play || IC.bolt, [_("Stop")]: IC.stop || IC.x };
    if (agentActs.length) {
      m.appendChild(el("div", "d-menu-head", who));
      for (const b of agentActs) menuItem(m, b.classList.contains("on") ? IC.check : null, b.textContent.trim(), b.title || "", () => b.click());
      m.appendChild(el("div", "d-menu-sep"));
      m.appendChild(el("div", "d-menu-head", _("Channel")));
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
function dChanRow(th) {
  const li = dClone("tplTaskRow");
  const name = (th.querySelector(".th-top b") || th).textContent.trim();
  const stEl = th.querySelector(".th-top small");
  const st = stEl ? ([...stEl.classList].find((c) => c.startsWith("st-")) || "").slice(3) : "";
  const nav = th.classList.contains("nav");
  const kind = nav ? "idle" : D_TEAM_RING[st] || "idle";
  const lead = stEl && !nav ? stEl.textContent.trim() : "";
  const line = (th.querySelector(".th-last") || {}).textContent || "";
  li.querySelector('[data-part="task-title"]').textContent = name;
  li.querySelector('[data-part="task-ago"]').textContent = nav && stEl ? stEl.textContent.trim() : "";
  const meta = li.querySelector('[data-part="line-meta"]');
  const ld = meta.querySelector('[data-part="needs-you"]');
  ld.textContent = lead ? lead + " ·" : "";
  ld.className = "shrink-0 " + (D_RING[kind] || "text-secondary");
  meta.querySelector('[data-cuts="line"]').textContent = line;
  const ring = li.querySelector('svg[data-part="task-state-icon"]');
  if (ring) {
    ring.setAttribute("class", "size-5 shrink-0 " + D_RING[kind]);
    const arc = ring.querySelectorAll("circle")[1];
    if (arc) arc.setAttribute("stroke-dasharray", kind === "run" ? "0.3 1" : kind === "idle" ? "0 1" : "1 1");
  }
  const tick = li.querySelector('[data-part="task-state-tick"]');
  if (tick) { tick.setAttribute("aria-label", lead || name); tick.addEventListener("click", (e) => { e.stopPropagation(); th.click(); }); }
  const open = li.querySelector('[data-part="line-open"]');
  open.setAttribute("aria-label", [name, lead, line].filter(Boolean).join(", "));
  open.setAttribute("role", "button");
  open.tabIndex = 0;
  if (th.classList.contains("sel")) open.setAttribute("aria-current", "page");
  open.addEventListener("click", () => th.click());
  open.addEventListener("keydown", (e) => { if (e.key === "Enter") th.click(); });
  const menu = li.querySelector('[data-part="task-menu"]');
  if (menu) menu.remove();
  return li;
}
function dChanPane() {
  let box = $("#chanPane");
  if (!box) {
    box = el("div", "relative flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-y-contain");
    box.id = "chanPane";
    const ul = el("ul", $("#tpList") ? $("#tpList").className : "m-0 list-none flex flex-col gap-0.5 p-0");
    ul.id = "chanList";
    box.appendChild(ul);
    $("#tasksPaneWrap").after(box);
  }
  const ul = $("#chanList");
  ul.replaceChildren();
  for (const node of document.querySelectorAll("#projectView .pv-threads > *")) {
    if (node.classList.contains("th-sec")) {
      const sec = dClone("tplTaskSec");
      const btn = sec.querySelector('[data-part="tasks-pane-section"]');
      const spans = btn.querySelector("span").children;
      spans[0].textContent = (node.querySelector("span") || node).textContent;
      spans[1].textContent = "· " + ((node.querySelector("small") || {}).textContent || "");
      if (spans[2]) spans[2].textContent = "";
      const open = !node.classList.contains("closed");
      btn.setAttribute("aria-expanded", String(open));
      const chev = btn.querySelector('[data-cds="Icon"]');
      if (chev) { if (open) chev.setAttribute("data-open", ""); else chev.removeAttribute("data-open"); }
      btn.addEventListener("click", () => node.click());
      ul.appendChild(sec);
    } else if (node.classList.contains("th-group")) {
      for (const th of node.children) ul.appendChild(dChanRow(th));
    }
  }
}
const _renderProject = renderProject;
renderProject = function () {  // eslint-disable-line no-func-assign
  _renderProject();
  const d = S.proj && S.proj.data;
  if (!d) return;
  app.classList.add("chan");
  dChanHead().querySelector('[data-part="chan-name"]').textContent = d.title;
  dChanSub();
  dChanTabs();
  dChanPane();
  if (DUET.ph === undefined) DUET.ph = input.placeholder;
  const m = d.member;
  input.placeholder = m && m.name !== "alice" ? _("Write to {name}…", { name: m.name }) : _("Message #{name}", { name: d.title });
  dPaneTitle();
};
// Duet's session header: the name, and under it one quiet line with its state. The open agent (or team page) goes
// there; ALICE's own head row for it is not drawn, its buttons are in "Channel options".
function dChanSub() {
  const head = $("#chanHead");
  let sub = $("#chanSub");
  if (!sub) {
    sub = el("span", "d-chan-sub text-footnote text-secondary truncate");
    sub.id = "chanSub";
    const nm = head.querySelector('[data-part="chan-name"]');
    nm.after(sub);
  }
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
// Conversation / Changes / Council: Duet's pill tabs, the same as over the task list
function dChanTabs() {
  const tabs = $("#projectView .pd-tabs");
  const model = document.querySelector('[role="tablist"][aria-label="Tasks to show"]');
  if (!tabs || !model) return;
  const tab = model.querySelector('[role="tab"]');
  tabs.className = model.className + " pd-tabs";
  tabs.setAttribute("role", "tablist");
  for (const b of tabs.querySelectorAll(".pd-tab")) {
    const on = b.classList.contains("on");
    b.className = tab.className + " pd-tab" + (on ? " on" : "");
    b.setAttribute("role", "tab");
    b.dataset.cdsTabVariant = "pill";
    b.setAttribute("aria-selected", String(on));
    b.toggleAttribute("data-active", on);
  }
}
const _closeProject = closeProject;
closeProject = function () {  // eslint-disable-line no-func-assign
  _closeProject();
  app.classList.remove("chan");
  if ($("#chanSub")) $("#chanSub").textContent = "";
  if (DUET.ph !== undefined) input.placeholder = DUET.ph;
  dPaneTitle();
};
// The composer writes to the open project's selected agent (Alice when a team page is open).
const _submit = submit;
submit = async function (textArg) {  // eslint-disable-line no-func-assign
  if (!(S.proj && S.proj.data && app.classList.contains("chan"))) return _submit(textArg);
  const text = (textArg ?? input.value).trim();
  if (!text) return;
  if (textArg === undefined) { input.value = ""; autosize(); }
  const sel = S.proj.sel && !S.proj.sel.startsWith("__") ? S.proj.sel : "alice";
  await projectAction("send", sel, text);
};

/* ================================================================== one pane, two tabs */
// Duet has one pane beside the conversation. ALICE had two things wanting that spot: the tasks and the session panel
// (plan, changes, context, browser...). They are now two tabs of the same pane: one shows at a time, the top-right
// button opens and closes the pane, the ✕ closes it, and the tabs in its header switch between them.
function dPaneTab() { return app.classList.contains("panel-open") && !app.classList.contains("tasks-open") ? "chat" : "tasks"; }
function dPaneClose() {
  if (app.classList.contains("panel-open")) closePanel();
  if (app.classList.contains("tasks-open")) paneOpen(false);
}
function dPaneShow(tab) {
  DUET.paneTab = tab;
  try { localStorage.setItem("alice.paneTab", tab); } catch { /* storage is off */ }
  if (tab === "chat") openPanel(); else paneOpen(true);
}
function dPaneToggle() {
  if (app.classList.contains("panel-open") || app.classList.contains("tasks-open")) dPaneClose();
  else dPaneShow(DUET.paneTab || "tasks");
}
try { DUET.paneTab = localStorage.getItem("alice.paneTab") || "tasks"; } catch { DUET.paneTab = "tasks"; }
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
  togglePanel = dPaneToggle;  // eslint-disable-line no-func-assign
  // ui.js bound the old function to the button: this listener runs first and stops it
  $("#panelBtn").addEventListener("click", (e) => { e.stopImmediatePropagation(); dPaneToggle(); }, true);
  // both open from an earlier version: keep the session panel
  if (app.classList.contains("panel-open") && app.classList.contains("tasks-open")) app.classList.remove("tasks-open");
}
function dPaneTabs() {
  let tl = $("#paneTabs");
  if (tl) return tl;
  const src = document.querySelector('[role="tablist"][aria-label="Tasks to show"]');
  const head = document.querySelector('[data-testid="messages-pane-tabs"]');
  if (!src || !head) return null;
  tl = src.cloneNode(true);
  tl.id = "paneTabs";
  tl.setAttribute("aria-label", _("Pane"));
  const btns = [...tl.querySelectorAll('[role="tab"]')];
  for (const b of btns.slice(2)) b.remove();
  [["tasks", _("Tasks")], ["chat", _("This chat")]].forEach(([k, label], i) => {
    const b = btns[i];
    for (const a of ["data-tp", "data-messages-shows", "data-messages-opens", "data-active", "data-composite-item-active"]) b.removeAttribute(a);
    b.dataset.pt = k;
    b.querySelector("span").textContent = label;
    b.querySelector("span").removeAttribute("data-i18n");
    b.addEventListener("click", () => dPaneShow(k));
  });
  head.firstElementChild.after(tl);
  return tl;
}
// The header: the two tabs in a chat; just a title on the tasks page and in a project (the team).
function dPaneTitle() {
  const t = document.querySelector('[data-testid="messages-pane-tabs"] > span > span');
  if (!t) return;
  const chan = app.classList.contains("chan");
  const max = app.classList.contains("tasks-max");
  t.textContent = chan ? _("Team") : _("Tasks");
  t.parentElement.hidden = !(chan || max);
  const tl = dPaneTabs();
  if (!tl) return;
  tl.hidden = chan || max;
  const cur = dPaneTab();
  for (const b of tl.querySelectorAll('[role="tab"]')) {
    const on = b.dataset.pt === cur;
    b.setAttribute("aria-selected", String(on));
    b.tabIndex = on ? 0 : -1;
    b.toggleAttribute("data-active", on);
  }
}
for (const name of ["openPanel", "closePanel", "paneOpen", "markSection"]) {
  const orig = window[name];
  if (typeof orig !== "function") continue;
  window[name] = function (...args) { const r = orig.apply(this, args); dPaneTitle(); return r; };
}
dPaneTitle();

// the row whose task is open is marked in the list
drawPaneMarks = function () {  // eslint-disable-line no-func-assign
  const rows = document.querySelectorAll('#tpList [data-part="line-open"]');
  for (const o of rows) o.removeAttribute("aria-current");
  const row = DUET.pageTask && paneRows().find((x) => x.key === DUET.pageTask);
  if (!row) return;
  const label = [row.title, row.meta[0], row.meta[1]].filter(Boolean).join(", ");
  for (const o of rows) if (o.getAttribute("aria-label") === label) o.setAttribute("aria-current", "page");
};

/* ================================================================== quick task */
// Duet adds a task straight from the line over the list: "Add a task, Claude starts working on it". ALICE does the
// same: her own reading of the sentence (the form's "Fill in") names the task and picks its trigger and tools, the
// task is created read-only (it asks before changing anything) and, if it runs by hand, it starts at once. The long
// form only opens if the sentence could not be read.
async function dQuickTask(text) {
  const inp = $("#tpAdd");
  const ph = inp.placeholder;
  inp.disabled = true;
  inp.placeholder = _("ALICE is setting up the task…");
  try {
    const r = await taskCall("parse", { text });
    if (!r || !r.ok || !r.draft) { taskDialog({ responsibility: text }); return; }
    const c = await taskCall("create", Object.assign({}, r.draft, { notify: true }));
    if (!taskAfter("")(c) || !c.task) return;
    const manual = !r.draft.trigger || r.draft.trigger.type === "manual";
    if (manual) await taskCall("run", { id: c.task.id });
    toast(manual ? _("Task added; ALICE is working on it") : _("Task added: {when}", { when: r.when || "" }));
    await loadTasks();
    drawPane();
    const row = paneRows().find((x) => x.key === "t:" + c.task.id);
    if (row) taskPage(row);
  } finally {
    inp.disabled = false;
    inp.placeholder = ph;
    inp.focus();
  }
}

/* ================================================================== session panel tabs */
// The session panel's tabs (Plan, Changes, Context...) take Duet's pill tabs, the ones over the task list.
(() => {
  const model = document.querySelector('[role="tablist"][aria-label="Tasks to show"] [role="tab"]');
  const row = $("#panel .tabs");
  if (!model || !row) return;
  row.className = (document.querySelector('[role="tablist"][aria-label="Tasks to show"]').className || "") + " tabs";
  for (const b of row.querySelectorAll(".tab")) {
    b.className = model.className + " tab";
    b.dataset.cdsTabVariant = "pill";
    b.type = "button";
  }
  const sync = () => {
    for (const b of row.querySelectorAll(".tab")) b.toggleAttribute("data-active", b.getAttribute("aria-selected") === "true");
  };
  new MutationObserver(sync).observe(row, { subtree: true, attributes: true, attributeFilter: ["aria-selected"] });
  sync();
})();

/* ================================================================== ALICE's buttons as Duet buttons */
// The buttons ALICE's renderers still make (.btn, .btn.primary / .accent, .btn.ghost, .btn.danger) in panels, dialogs
// and the project view become Duet's: its classes and its paint layer, from the captured buttons. They keep the .btn
// class and every listener, so ALICE's code still finds and drives them.
function dDuetBtn(b) {
  if (b.dataset.cds) return;
  const kind = b.classList.contains("primary") || b.classList.contains("accent") ? "tplBtnP" : b.classList.contains("ghost") ? "tplBtnG" : "tplBtn";
  const model = $("#" + kind).content.firstElementChild;
  const keep = [...b.classList];
  b.className = model.className;
  for (const c of keep) b.classList.add(c);
  b.dataset.cds = "Button";
  if (model.hasAttribute("data-cds-ghost")) b.setAttribute("data-cds-ghost", "");
  if (b.classList.contains("danger")) b.classList.add("text-danger");
  if (b.classList.contains("on")) b.setAttribute("aria-pressed", "true");
  const label = model.querySelector(".cds-btn-label").cloneNode(false);
  label.append(...b.childNodes);
  b.append(model.firstElementChild.cloneNode(true), label);
}
function dDuetBtns(root) {
  if (root.matches && root.matches(".btn")) dDuetBtn(root);
  if (root.querySelectorAll) for (const b of root.querySelectorAll(".btn:not([data-cds])")) dDuetBtn(b);
}
dDuetBtns(document.body);
new MutationObserver((recs) => {
  for (const r of recs) {
    for (const n of r.addedNodes) if (n.nodeType === 1) dDuetBtns(n);
    // ALICE rewrote a converted button's text (b.textContent = "…"): its paint went with it, put it back
    const t = r.target;
    if (t.nodeType === 1 && t.matches(".btn[data-cds]") && !t.querySelector(':scope > [aria-hidden] > [data-cds-part="paint"], :scope > [aria-hidden]')) {
      delete t.dataset.cds;
      dDuetBtn(t);
    }
  }
}).observe(document.body, { childList: true, subtree: true });

/* ================================================================== ALICE's dialogs in Duet's dialog look */
// Duet's "New channel" dialog (captured from Duet): its fields, labels and title. ALICE's dialogs (new task, new
// project, confirmations...) take these classes as they open; their markup and code stay ALICE's.
const D_FIELD = "cds-input cds-reset h-control ps-md pe-md rounded bg-fill-field shadow-field-ring field-fill field-fill-hover font-sans " +
  "text-body font-normal text-primary transition duration-fast w-full placeholder:text-placeholder outline-none focus-visible:outline-hidden " +
  "enabled:[&:hover:not(:focus):not([data-invalid])]:shadow-field-hover focus-visible:shadow-focus";
const D_AREA = "cds-reset w-full cds-input font-normal rounded bg-fill-field shadow-field-ring field-fill field-fill-hover px-md py-sm " +
  "transition duration-fast enabled:[&:hover:not(:focus):not([data-invalid])]:shadow-field-hover focus-visible:shadow-focus font-sans " +
  "text-body text-primary placeholder:text-placeholder outline-none focus-visible:outline-hidden";
function dDialogDress(d) {
  d.classList.add("bg-surface-popover", "rounded-dialog", "shadow-panel-lg", "text-body");
  const h = d.querySelector("h2");
  if (h) h.classList.add("text-primary", "font-semibold");
  for (const i of d.querySelectorAll('input[type="text"], input:not([type]), input[type="number"], select')) {
    if (!i.dataset.dDressed) { i.dataset.dDressed = "1"; for (const c of D_FIELD.split(" ")) i.classList.add(c); }
  }
  for (const t of d.querySelectorAll("textarea")) {
    if (!t.dataset.dDressed) { t.dataset.dDressed = "1"; for (const c of D_AREA.split(" ")) t.classList.add(c); }
  }
  for (const l of d.querySelectorAll(".fl")) l.classList.add("text-body", "font-medium", "text-primary");
}
new MutationObserver(() => { const d = $("#dialog"); if (d && !$("#overlay").hidden) dDialogDress(d); })
  .observe($("#dialog"), { childList: true, subtree: true });

/* ================================================================== projects in the Tasks list (Duet's workflow) */
// In Duet, work Claude carries on in the background is a task: it sits in the Tasks list with its state ring and
// "Ready for review" when it is done. ALICE's projects are that kind of work (a team of agents working on a goal),
// so they join the list next to the scheduled tasks; a row opens the project's channel.
const dPaneRowsBase = paneRows;
// eslint-disable-next-line no-func-assign
paneRows = function () {
  const rows = dPaneRowsBase();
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
const dTaskPageBase = taskPage;
// eslint-disable-next-line no-func-assign
taskPage = function (r) {
  const out = dTaskPageBase(r);
  if (r && r.project) dTeamPage(r);
  return out;
};
// A big job ALICE runs with a team of agents is just a task: its page shows the goal, one row per agent
// ("Coder · working · writes the parser"), the team's answer when there is one, and a link to the team's own view.
function dTeamPage(r) {
  const p = r.project;
  const row = $("#tpOvMetaRow");
  row.replaceChildren(dMeta(r.meta[0], D_RING[r.kind]));
  const n = (p.members || []).length;
  if (n) row.appendChild(dMeta(_("{n} agents", { n })));
  if (p.updated) row.appendChild(dMeta(_("updated {ago}", { ago: dAgo(p.updated) })));
  $("#tpOvBody").textContent = p.goal || "";
  const steps = $("#tpSteps");
  steps.replaceChildren();
  const box = $("#tpStepsBox");
  for (const b of box.querySelectorAll(".d-steps-more")) b.remove();
  for (const m of p.members || []) {
    const li = dClone("tplStepLi");
    const t = li.querySelector(".text-footnote");
    const st = { done: _("Done"), stopped: _("Stopped"), running: _("Working"), failed: _("Failed"), review: _("Ready for review") }[m.status]
      || PROJ_ST[m.status] || m.status;
    if (t) t.textContent = [m.name || m.role || _("Agent"), st, m.task || ""].filter(Boolean).join(" · ");
    const res = li.querySelector('[data-part="step-result"]');
    if (res) res.remove();
    for (const sr of li.querySelectorAll(".sr-only")) sr.textContent = t ? t.textContent : "";
    steps.appendChild(li);
  }
  box.hidden = !n;
  const extra = $("#tpExtra");
  extra.replaceChildren();
  if (p.summary || p.result) {
    const sheet = el("div", "d-task-answer");
    sheet.appendChild(renderMd(String(p.summary || p.result)));
    extra.appendChild(sheet);
  }
  const acts = el("div", "d-task-acts");
  const open = el("button", "btn", _("Open the team"));
  open.addEventListener("click", () => { closeTaskPage(); openProject(p.id); });
  acts.appendChild(open);
  dDuetBtn(open);
  extra.appendChild(acts);
}
const dPaneRowBase = paneRow;
// eslint-disable-next-line no-func-assign
paneRow = function (r) {
  const li = dPaneRowBase(r);
  if (r.project) { const tick = li.querySelector('[data-part="task-state-tick"]'); if (tick) tick.remove(); }
  // Duet colours its "needs-you" label as a warning; other states keep their own tint (green "Ready for review")
  const lead = li.querySelector('[data-part="needs-you"]');
  if (lead && r.kind !== "needs") lead.dataset.part = "task-state-label";
  return li;
};
// a project changed (polled list): the Tasks list shows it too
const dDrawProjectsBase = drawProjects;
// eslint-disable-next-line no-func-assign
drawProjects = function (...a) { const out = dDrawProjectsBase.apply(this, a); try { drawPane(); } catch { /* pane not built yet */ } return out; };

/* ================================================================== Everything: work reports under the work's label */
// Duet's main thread is where the work comes back: Claude hands jobs to background tasks and each reply about one carries
// that task's label on top (title · state, tied to the bubble by a curve); the label opens the task. ALICE works the same
// way: from the main chat she starts sessions, subagents, workflows and commands, and their results come back to the
// chat as "[Session finished] 'title' (id): …", "[Subagent id · label finished]", "[Workflow id · name finished]",
// "[Command pid=… finished: …]". Such a report is not the user's message: it becomes the label over ALICE's answer
// to it, and the report itself opens from the label.
const D_ROUTES = [
  [/^\[Session finished\] '([\s\S]*?)' \(([^)]*)\):\n?([\s\S]*)$/, (m) => ({ kind: "session", id: m[2], title: m[1], ok: true, body: m[3] })],
  [/^\[Subagent (\S+) · ([^\n]*?) (finished|failed)\]\n?([\s\S]*)$/, (m) => ({ kind: "subagent", id: m[1], title: m[2], ok: m[3] === "finished", body: m[4] })],
  [/^\[Workflow (\S+) · ([^\n]*?) (\w+)\]\n?([\s\S]*)$/, (m) => ({ kind: "workflow", id: m[1], title: m[2], ok: m[3] === "finished", body: m[4] })],
  [/^\[Command pid=(\d+) finished: ([^\]]*)\]\n?([\s\S]*)$/, (m) => ({ kind: "command", id: m[1], title: (m[3].split("\n")[0] || _("Command")).slice(0, 80), ok: /exit code 0\b/.test(m[2]), body: m[3].split("\n").slice(1).join("\n") })],
];
const dEmptyAnswer = (t) => !t || !t.trim() || /^(—|-|\(no answer\))$/.test(t.trim());
function dRoute(text) {
  if (typeof text !== "string" || text[0] !== "[") return null;
  const t = text.replace(/\n*\[saat [^\]]*\]\s*$/, "");
  for (const [re, make] of D_ROUTES) {
    const m = re.exec(t);
    if (m) { const r = make(m); r.empty = dEmptyAnswer(r.body); return r; }
  }
  return null;
}
function dRouteState(r) {
  if (r.live) {
    // a task ALICE just started: Working while it runs (a moment before the core lists it as running, too)
    const run = new Set(S.status.running || []).has(r.id);
    if (run) r.seen = true;
    return run || (!r.seen && r.at && Date.now() - r.at < D_LIVE_GRACE) ? _("Working") : _("Finished");
  }
  if (r.empty) return _("Finished without an answer");
  return r.ok ? _("Finished") : _("Failed");
}
function dRouteOpen(r) {
  if (r.kind === "session") { resume(r.id); return; }
  if (r.kind === "subagent") { dPaneShow("chat"); openPanel("agents"); return; }
  // a workflow or a command: its report is the whole story
  showDialog((d) => {
    d.classList.add("d-report");
    d.append(el("h2", "", r.title), el("p", "text-footnote text-secondary", dRouteState(r)));
    const body = el("div", "d-report-body");
    setMd(body, r.body || _("(no answer)"));
    const row = el("div", "dlg-actions");
    const ok = el("button", "btn primary", _("Close"));
    ok.addEventListener("click", closeDialog);
    row.appendChild(ok);
    d.append(body, row);
  });
}
// the label(s) over a reply row
function dRouteLabel(root, routes) {
  const cells = root.querySelector("[data-row-cells]");
  if (!cells || !routes.length) return;
  const refs = dClone("tplTaskRef");
  const model = refs.querySelector('[data-part="task-reference"]');
  model.remove();
  for (const r of routes) {
    const one = model.cloneNode(true);
    one.querySelector('[data-part="task-label-title"]').textContent = r.title;
    const aside = one.querySelector('[data-part="task-label-aside"] [data-cds="ShimmerText"]');
    aside.textContent = dRouteState(r) + (r.n > 1 ? " ×" + r.n : "");
    if (r.live) DUET.live.push({ r, aside });
    const a = one.querySelector("a");
    a.setAttribute("aria-label", r.title + ", " + dRouteState(r));
    a.title = r.kind === "session" ? _("Open the chat") : _("Show the report");
    a.addEventListener("click", (e) => { e.preventDefault(); dRouteOpen(r); });
    refs.appendChild(one);
  }
  // ALICE's reply sheet is the row's cells too: the label goes over the sheet, outside its fill
  cells.dataset.part = "referenced-bubble";
  cells.before(refs);
  cells.parentElement.classList.add("d-ref-host");
  const head = root.querySelector("[data-message-head]");
  if (head) head.dataset.rowGap = "labels";
}
// a report waits for ALICE's answer; an empty answer leaves the label on its own (with the report's own text if any)
const _dAddUser = addUser;
// eslint-disable-next-line no-func-assign
addUser = function (text, mi, images) {
  const r = dRoute(text);
  if (!r) { DUET.routes = null; return _dAddUser(text, mi, images); }
  // the same work reporting again with nothing to say: count it on the label already shown
  const last = DUET.routeLone;
  if (r.empty && last && last.r.title === r.title && last.r.empty && last.root.isConnected && last.root === list.lastElementChild) {
    last.r.n = (last.r.n || 1) + 1;
    last.root.querySelector('[data-part="task-label-aside"] [data-cds="ShimmerText"]').textContent = dRouteState(last.r) + " ×" + last.r.n;
    return last.root;
  }
  (DUET.routes = DUET.routes || []).push(r);
  return null;
};
// Duet's coordinator: "Tamam, şimdi yayınlatıyorum, hazır olunca haber vereceğim" under the task's label (title ·
// Working), and the result later under the same label (Finished). A task started with the session tool gets its label
// over the line ALICE said with it, or over her next line; the label follows the task's state.
const D_STARTED = /^Separate session started: (\S+) \('([\s\S]*?)'\)\. It shows in the sidebar\./;
const D_LIVE_GRACE = 15000;  // ms a just-started task reads Working before the core's status lists it
DUET.live = [];
function dLiveRoutes() {
  DUET.live = DUET.live.filter((x) => x.aside.isConnected);
  for (const x of DUET.live) {
    const a = x.aside.closest("a");
    x.aside.textContent = dRouteState(x.r);
    if (a) a.setAttribute("aria-label", x.r.title + ", " + x.aside.textContent);
  }
}
function dSessionStarted(ev) {
  if (ev.name !== "session" || ev.is_error) return;
  const m = D_STARTED.exec(ev.text || "");
  if (!m) return;
  const r = { kind: "session", id: m[1], title: m[2], ok: true, body: "", live: true, at: Date.now() };
  let said = null;  // ALICE's line in this turn, said with the call
  for (let n = list.lastElementChild; n; n = n.previousElementSibling) {
    if (n.classList.contains("turn-user")) break;
    if (n.classList.contains("turn-ai")) { if (!n.querySelector('[data-part="task-reference"]')) said = n; break; }
  }
  if (said) dRouteLabel(said, [r]); else (DUET.routes = DUET.routes || []).push(r);
  setTimeout(dLiveRoutes, D_LIVE_GRACE + 500);
}
const _dApplyStatusLive = applyStatus;
// eslint-disable-next-line no-func-assign
applyStatus = function (s) {
  _dApplyStatusLive(s);
  dLiveRoutes();
};
document.addEventListener("DOMContentLoaded", () => {
  if (typeof handlers !== "object" || !handlers.tool_end) return;
  const _te = handlers.tool_end;
  handlers.tool_end = (ev) => { _te(ev); dSessionStarted(ev); };
});
function dTakeRoutes(root) {
  if (!DUET.routes) return;
  dRouteLabel(root, DUET.routes);
  DUET.routes = null;
}
const _dEnsureAi = ensureAi;
// eslint-disable-next-line no-func-assign
ensureAi = function () {
  const had = S.cur;
  const cur = _dEnsureAi();
  if (!had) dTakeRoutes(cur.root);
  return cur;
};
const _dAddAiStatic = addAiStatic;
// eslint-disable-next-line no-func-assign
addAiStatic = function (text, it) {
  // a reopened chat: the line ALICE said when she started a task carries the task's label
  if (it && it.task) (DUET.routes = DUET.routes || []).push({ kind: "session", id: it.task.id, title: it.task.title, ok: true, body: "", live: true });
  const routes = DUET.routes;
  if (routes && dEmptyAnswer(text)) {
    // nothing said back: the label stands alone, over the report's own text (or nothing when that is empty too)
    DUET.routes = null;
    const r = routes[routes.length - 1];
    const { root, prose } = dAgent();
    setMd(prose, r.empty ? "" : r.body);
    if (r.empty) root.classList.add("d-route-lone");
    dRouteLabel(root, routes);
    add(root);
    DUET.routeLone = { r, root };
    return;
  }
  if (dEmptyAnswer(text)) return;
  _dAddAiStatic(text);
  const rows = list.children;
  dTakeRoutes(rows[rows.length - 1]);
};
const _dRenderHistory = renderHistory;
// eslint-disable-next-line no-func-assign
renderHistory = function (items) {
  DUET.routes = null;
  DUET.routeLone = null;
  // a report nobody answered (the last item, or followed by another message): its label still shows
  const out = [];
  const list = items || [];
  for (let i = 0; i < list.length; i++) {
    out.push(list[i]);
    const it = list[i], nx = list[i + 1];
    if (it.type === "user" && dRoute(it.text) && !(nx && nx.type === "assistant")) out.push({ type: "assistant", text: "" });
  }
  return _dRenderHistory(out);
};

/* ================================================================== channels: chats for one topic */
// Duet's "New channel": "a place to talk about one topic; your main chat stays as it is". An ALICE channel is a chat
// with a name, a purpose and a colour (the core keeps them with the chat and puts the purpose in its prompt); it is
// listed under Channels, not under Sessions, and opens with Duet's channel bar (# name · purpose · ⋯).
const D_TINTS = {
  rose: ["var(--cds-magenta-300)", "magenta", _("Deep pink")], clover: ["rgb(235, 204, 204)", "red", _("Coral")],
  jade: ["rgb(235, 201, 183)", "orange", _("Peach")], clay: ["var(--cds-orange-300)", "orange", _("Terracotta")],
  ochre: ["var(--cds-yellow-300)", "yellow", _("Pencil yellow")], cactus: ["var(--cds-green-300)", "green", _("Matcha green")],
  mineral: ["var(--cds-aqua-300)", "aqua", _("Mineral green")], plum: ["rgb(197, 211, 224)", "blue", _("Cloud")],
  cornflower: ["var(--cds-blue-300)", "blue", _("Sky blue")], heather: ["var(--cds-violet-300)", "violet", _("Lavender gray")],
};
function dChanToken(tint) {
  const t = dClone("tplChanToken");
  const [fill, ink] = D_TINTS[tint] || D_TINTS.heather;
  t.dataset.tint = D_TINTS[tint] ? tint : "heather";
  const g = t.querySelectorAll("g");
  if (g[0]) g[0].setAttribute("fill", fill);
  if (g[1]) { g[1].setAttribute("fill", `var(--cds-text-tint-${ink})`); g[1].setAttribute("stroke", `var(--cds-text-tint-${ink})`); }
  return t;
}
function dChannels() { return (S.sessions || []).filter((x) => x.channel); }
function dCurChannel() { return S.proj ? null : dChannels().find((x) => x.id === S.status.session) || null; }
function dDrawChannels() {
  const nav = $("#projects");
  if (!nav) return;
  nav.replaceChildren();
  for (const c of dChannels().sort((a, b) => (b.updated || 0) - (a.updated || 0))) {
    const b = $("#newProjectRow").cloneNode(true);
    b.removeAttribute("id");
    b.classList.add("d-chan");
    b.dataset.chan = c.id;
    b.setAttribute("aria-label", _("{name} channel", { name: c.title }));
    b.title = c.channel.purpose || c.title;
    const ic = b.querySelector('[data-cds="Icon"]');
    if (ic) ic.replaceWith(dChanToken(c.channel.tint));
    const txt = b.querySelector("[data-i18n]") || dTextHost(b);
    txt.removeAttribute("data-i18n");
    txt.textContent = c.title || _("(untitled)");
    txt.classList.add("d-chan-name");
    for (let e = txt.parentElement; e && e !== b; e = e.parentElement) e.classList.add("d-chan-fit");
    if (c.unread) b.appendChild(el("span", "d-chan-dot"));
    b.addEventListener("click", () => resume(c.id));
    nav.appendChild(b);
  }
  dMarkChannel();
}
// the open chat is a channel: Duet's channel bar over it, its row current in the rail, "Everything" not
function dMarkChannel() {
  const c = dCurChannel();
  const on = !!c && app.dataset.sec === "chat";
  app.classList.toggle("chan-chat", on);
  for (const r of $$("#projects [data-chan]")) {
    if (on && r.dataset.chan === c.id) r.setAttribute("aria-current", "page"); else r.removeAttribute("aria-current");
  }
  for (const b of document.querySelectorAll('[data-sec="chat"].df-link-card')) {
    const li = b.closest("li");
    if (on) { b.removeAttribute("aria-current"); if (li) li.classList.remove("current-nav-row", "bg-fill-ghost-selected"); }
    else if (app.dataset.sec === "chat") { b.setAttribute("aria-current", "page"); if (li) li.classList.add("current-nav-row", "bg-fill-ghost-selected"); }
  }
  if (DUET.ph === undefined) DUET.ph = input.placeholder;
  if (on) {
    const h = dChanHead();
    h.querySelector('[data-part="chan-name"]').textContent = c.title;
    const sub = dChanSubEl(h);
    sub.textContent = c.channel.purpose || "";
    sub.title = c.channel.purpose || "";
    const door = h.querySelector('[data-details-door="door"]');
    const ic = door && door.querySelector('[data-cds="Icon"], [data-part="channel-token"]');
    if (ic) ic.replaceWith(dChanToken(c.channel.tint));
    input.placeholder = _("Message #{name}", { name: c.title });
  } else if (!S.proj) {
    input.placeholder = DUET.ph;
  }
}
function dChanSubEl(h) {
  let sub = $("#chanSub");
  if (!sub) {
    sub = el("span", "d-chan-sub text-footnote text-secondary");
    sub.id = "chanSub";
    const nm = h.querySelector('[data-part="chan-name"]');
    nm.after(sub);
  }
  return sub;
}
const _dDrawSessions = drawSessions;
// eslint-disable-next-line no-func-assign
drawSessions = function () {
  // channels are listed under Channels; Sessions keeps the other chats
  const all = S.sessions;
  // ... and ALICE's task chats are in Tasks: Sessions are the chats you opened yourself
  S.sessions = (all || []).filter((x) => !x.channel && !x.task);
  try { _dDrawSessions(); } finally { S.sessions = all; }
  dDrawChannels();
};
const _dDrawChatTitle = drawChatTitle;
// eslint-disable-next-line no-func-assign
drawChatTitle = function () { _dDrawChatTitle(); dMarkChannel(); };
const _dMarkSectionChan = markSection;
// eslint-disable-next-line no-func-assign
markSection = function (sec) { _dMarkSectionChan(sec); dMarkChannel(); };

// Duet's "New channel" dialog: name, purpose (optional), colour; Create is on once there is a name.
function dChannelDialog(c) {
  const v = { name: c ? c.title : "", purpose: c ? c.channel.purpose || "" : "", tint: c ? c.channel.tint || "heather" : "heather" };
  showDialog((d) => {
    d.classList.add("d-chan-dlg");
    const head = el("div", "d-dlg-head");
    head.appendChild(el("h2", "", c ? _("Edit channel") : _("New channel")));
    const x = dIconBtn(IC.x, _("Close"), closeDialog);
    head.appendChild(x);
    d.appendChild(head);
    d.appendChild(el("p", "text-body text-secondary d-dlg-said", _("A place to talk about one topic. Your main chat stays as it is.")));
    const tok = el("div", "d-chan-dlg-token");
    const drawTok = () => { tok.replaceChildren(dChanToken(v.tint)); };
    drawTok();
    d.appendChild(tok);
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
    const sw = el("div", "d-swatches");
    sw.setAttribute("role", "radiogroup");
    sw.setAttribute("aria-label", _("Colour"));
    for (const [k, [fill, , label]] of Object.entries(D_TINTS)) {
      const b = el("button", "d-swatch");
      b.type = "button";
      b.setAttribute("role", "radio");
      b.setAttribute("aria-label", label);
      b.title = label;
      b.style.backgroundColor = fill;
      b.setAttribute("aria-checked", String(k === v.tint));
      b.addEventListener("click", () => {
        v.tint = k;
        for (const o of sw.children) o.setAttribute("aria-checked", String(o === b));
        drawTok();
      });
      sw.appendChild(b);
    }
    const colour = el("div", "fld");
    colour.append(el("span", "fl", _("Colour")), sw);
    d.appendChild(colour);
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
      if (!r || !r.ok) { ok.disabled = false; return toast((r && r.error) || _("Could not save the channel")); }
      closeDialog();
      if (!c) { leaveChat(); clearChat(); applyStatus(r); markSection("chat"); }
      await loadSessions();
      dMarkChannel();
      if (!c) input.focus();
    };
    ok.addEventListener("click", go);
    name.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
    row.append(cancel, ok);
    d.appendChild(row);
    setTimeout(() => name.focus(), 30);
  });
}
// "Channel options" for a channel chat
function dChanChatMenu(anchor) {
  const c = dCurChannel();
  if (!c) return;
  openMenu(anchor, (m) => {
    menuItem(m, IC.edit, _("Edit channel"), _("Name, purpose, colour"), () => dChannelDialog(c));
    menuItem(m, IC.chat || IC.list, _("Make it a plain chat"), _("It moves to Sessions; the chat stays"), async () => {
      const r = await api("/api/channel", { id: c.id, remove: true });
      if (!r || !r.ok) return toast((r && r.error) || _("Could not save the channel"));
      await loadSessions();
      dMarkChannel();
    });
    m.appendChild(el("div", "d-menu-sep"));
    menuItem(m, IC.more, _("Chat actions"), _("Pin, export, delete"), () => sessionMenu(anchor, c));
  }, "left", true);
}

/* ================================================================== Ctrl+K = Duet's "Go to" window */
// ALICE's own palette gave way to Duet's search window (findItems lists the palette's commands too).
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

/* ================================================================== "This chat" = Duet's task detail */
// Duet's pane shows a piece of work as its task page: the title big, what it is about, a state line, then the steps
// (done ones folded behind "N previous steps", each with its tick or its ring). "This chat" is the work of this chat,
// so its Plan tab is drawn that way; every empty state in the pane is Duet's plain two lines, and the files ALICE
// changed are Duet's cards.
DUET.planOpen = false;
function dRing(kind) {
  const ring = dClone("tplTaskRow").querySelector('svg[data-part="task-state-icon"]').cloneNode(true);
  ring.setAttribute("class", "size-4 shrink-0 " + (D_RING[kind] || "text-secondary"));
  const arc = ring.querySelectorAll("circle")[1];
  if (arc) arc.setAttribute("stroke-dasharray", kind === "run" ? "0.3 1" : "0 1");
  return ring;
}
function dPlanSteps() {
  const body = $("#panelBody");
  const items = parseTodo(S.todo);
  if (!body || !items.length) return;
  const done = items.filter((i) => i.state === "done").length;
  const s = (S.sessions || []).find((x) => x.id === S.status.session);
  const page = el("div", "d-plan flex flex-col gap-md");
  page.appendChild(el("p", "m-0 text-title text-primary d-plan-title", (s && s.title) || _("This chat")));
  const meta = el("span", "flex flex-wrap d-plan-meta");
  const working = S.busy && done < items.length;
  meta.appendChild(dMeta(working ? _("Working") : done === items.length ? _("Done") : _("Waiting"),
    working ? "text-tint-blue" : done === items.length ? "text-tint-green" : ""));
  meta.appendChild(dMeta(_("{done} of {n} steps", { done, n: items.length })));
  page.appendChild(meta);
  const box = el("div", "flex flex-col");
  const ul = el("ul", "flex flex-col text-body text-secondary d-plan-steps");
  // the steps already done, but the last one, fold behind Duet's "N previous steps"
  const lastDone = items.map((i) => i.state).lastIndexOf("done");
  const folded = Math.max(0, lastDone);
  if (folded > 0) {
    const btn = dClone("tplStepsBtn");
    const lab = btn.querySelector(".text-footnote");
    if (lab) lab.lastChild.textContent = _("{n} previous steps", { n: folded });
    btn.setAttribute("aria-expanded", String(DUET.planOpen));
    const ic = btn.querySelector('[data-cds="Icon"]');
    if (ic && DUET.planOpen) ic.style.transform = "rotate(90deg)";
    btn.addEventListener("click", () => { DUET.planOpen = !DUET.planOpen; dPlanSteps(); });
    box.appendChild(btn);
  }
  items.forEach((it, i) => {
    if (i < folded && !DUET.planOpen) return;
    const li = dClone("tplStepLi");
    const t = li.querySelector(".text-footnote");
    if (t) t.textContent = it.text;
    const res = li.querySelector('[data-part="step-result"]');
    if (res) res.remove();
    const sr = li.querySelector(".sr-only");
    if (sr) sr.textContent = (it.state === "done" ? _("Done") : it.state === "doing" ? _("Working") : _("Waiting")) + ": " + it.text;
    if (it.state !== "done") {
      const ic = li.querySelector('[data-cds="Icon"]');
      if (ic) ic.replaceWith(dRing(it.state === "doing" ? "run" : "idle"));
      if (t) t.classList.add(it.state === "doing" ? "text-primary" : "text-secondary");
    }
    ul.appendChild(li);
  });
  box.appendChild(ul);
  page.appendChild(box);
  body.replaceChildren(page);
}
// ALICE's empty states (icon, bold line, text) become Duet's two plain lines
function dEmptyDuet(root) {
  for (const e of root.querySelectorAll(".p-empty:not(.d-empty-duet)")) {
    const b = e.querySelector("b"), p = e.querySelector("p");
    e.classList.add("d-empty-duet");
    e.replaceChildren(el("p", "m-0 text-body font-medium text-primary", b ? b.textContent : ""),
      el("p", "m-0 text-footnote text-secondary", p ? p.textContent : ""));
  }
}
const _dRenderPanel = renderPanel;
// eslint-disable-next-line no-func-assign
renderPanel = function () {
  _dRenderPanel();
  if (!PREFS.panel) return;
  if (PREFS.tab === "plan") dPlanSteps();
  dEmptyDuet($("#panel"));
};
new MutationObserver(() => dEmptyDuet($("#panel"))).observe($("#panel"), { childList: true, subtree: true });

/* ================================================================== Everything = one main chat */
// Duet's "Everything" is one thread, apart from the sessions. ALICE keeps which chat that is (the chat open when ALICE
// first ran this, or a new one); a session opened from the rail is that session, and Everything goes back to the main.
// The core keeps which chat it is (status.main, ~/.alice/main.json) and opens it at every start; this window follows.
DUET.main = "";
function dSetMain(id, tell) {
  DUET.main = id || "";
  if (tell && DUET.main) api("/api/main", { id: DUET.main });
}
const _dApplyStatusMain = applyStatus;
// eslint-disable-next-line no-func-assign
applyStatus = function (s) {
  _dApplyStatusMain(s);
  if (s && s.main && s.main !== DUET.main) {
    DUET.main = s.main;
    try { dMarkEverything(); drawSessions(); } catch { /* not built yet */ }
  }
};
function dOnMain() {
  if (!DUET.main && S.status.session && !S.status.main) dSetMain(S.status.session, true);
  return app.dataset.sec === "chat" && !S.proj && !dCurChannel() && S.status.session === DUET.main;
}
function dMarkEverything() {
  const main = dOnMain();
  for (const b of document.querySelectorAll('[data-sec="chat"].df-link-card')) {
    const li = b.closest("li");
    if (main) { b.setAttribute("aria-current", "page"); if (li) li.classList.add("current-nav-row", "bg-fill-ghost-selected"); }
    else { b.removeAttribute("aria-current"); if (li) li.classList.remove("current-nav-row", "bg-fill-ghost-selected"); }
  }
  const inChat = app.dataset.sec === "chat" && !S.proj;
  for (const r of document.querySelectorAll("#sessions .sess")) {
    const on = inChat && !main && r.dataset.id === S.status.session;
    r.classList.toggle("d-sess-on", on);
    if (on) r.setAttribute("aria-current", "page"); else r.removeAttribute("aria-current");
  }
}
async function dGoEverything() {
  if (S.proj) closeProject();
  markSection("chat");
  if (DUET.main && S.status.session !== DUET.main) {
    const r = await api("/api/resume", { id: DUET.main });
    if (r.ok) { leaveChat(); renderHistory(r.history); applyStatus(r); refreshChanges(); }
    else { await newChat(); dSetMain(S.status.session, true); }
  }
  showChat();
  dMarkEverything();
}
for (const b of document.querySelectorAll('#sidebar [data-sec="chat"]')) {
  b.addEventListener("click", (e) => { e.stopImmediatePropagation(); e.preventDefault(); dGoEverything(); closeSideOnMobile(); }, true);
}
const _dMarkChannelMain = dMarkChannel;
// eslint-disable-next-line no-func-assign
dMarkChannel = function () { _dMarkChannelMain(); dMarkEverything(); };
const _dMarkSessionsMain = markSessions;
// eslint-disable-next-line no-func-assign
markSessions = function () { _dMarkSessionsMain(); dMarkEverything(); };
// the main chat is Everything, so it is not listed again under Sessions
const _dDrawSessionsMain = drawSessions;
// eslint-disable-next-line no-func-assign
drawSessions = function () {
  const all = S.sessions;
  S.sessions = (all || []).filter((x) => !x.main && x.id !== DUET.main);
  try { _dDrawSessionsMain(); } finally { S.sessions = all; }
  dMarkEverything();
};

// /clear and /new on Everything clear Everything: the new chat becomes the main one (else Everything would bring the old back)
const _dRunCommandMain = runCommand;
// eslint-disable-next-line no-func-assign
runCommand = async function (text) {
  const c = String(text).slice(1).split(" ")[0].toLowerCase();
  if ((c === "clear" || c === "new") && dOnMain()) {
    await newChat();
    dSetMain(S.status.session);
    drawSessions();
    return true;
  }
  return _dRunCommandMain(text);
};

/* ================================================================== composer: model, thinking, permissions */
// Three small ghost buttons beside the microphone, like the model picker in Claude's composer: each shows its value
// and opens its own menu at once (the microphone's chevron, a menu behind a menu, is gone).
function dPill(id, icon, label, open) {
  const b = dClone("tplBtnG");
  b.id = id;
  b.classList.add("d-pill");
  b.setAttribute("aria-label", label);
  b.title = label;
  const lab = b.querySelector(".cds-btn-label") || b;
  lab.replaceChildren(svg(icon, "d-pill-ic"), el("span", "d-pill-text"), svg(IC.chev, "d-pill-caret"));
  b.addEventListener("click", (e) => { e.stopPropagation(); open(b); });
  return b;
}
function dMenuAt(sel, fn, anchor) {
  const b = $(sel);
  if (!b) return fn();
  b.getBoundingClientRect = () => anchor.getBoundingClientRect();
  try { fn(); } finally { delete b.getBoundingClientRect; }
}
(() => {
  const mic = $("#micBtn");
  const host = mic && mic.closest(".justify-end");
  if (!host) return;
  const box = el("div", "d-pills flex items-center");
  // The working folder sits first: its name, the whole path in the tooltip; a click opens the folder picker (#1097).
  const folder = dPill("pillFolder", IC.folder, _("Working folder"), () => askCwd());
  folder.querySelector(".d-pill-caret")?.remove();
  const pills = [
    [folder, () => ($("#cwd") ? $("#cwd").textContent.trim() : ""), () => S.status.cwd || ""],
    [dPill("pillModel", IC.spark, _("Model"), (b) => modelMenu(b)), () => ($("#modelBtn") ? $("#modelBtn").textContent.trim() : "")],
    [dPill("pillThink", IC.brain, _("Thinking"), (b) => dMenuAt("#thinkBtn", thinkMenu, b)), () => ($("#thinkLabel") ? $("#thinkLabel").textContent.trim() : "")],
    [dPill("pillMode", IC.shield, _("Permissions"), (b) => dMenuAt("#modeBtn", modeMenu, b)), () => ($("#modeLabel") ? $("#modeLabel").textContent.trim() : "")],
  ];
  for (const [b] of pills) box.appendChild(b);
  host.insertBefore(box, host.firstChild);
  const sync = () => {
    for (const [b, get, full] of pills) {
      const t = get();
      const span = b.querySelector(".d-pill-text");
      if (span.textContent !== t) span.textContent = t;
      const long = full ? full() : t;
      b.title = b.getAttribute("aria-label") + (long ? ": " + long : "");
    }
  };
  sync();
  for (const s of ["#cwd", "#modelBtn", "#thinkLabel", "#modeLabel"]) {
    const n = $(s);
    if (n) new MutationObserver(sync).observe(n, { childList: true, characterData: true, subtree: true });
  }
  const more = $("#composerMore");
  if (more) more.hidden = true;
  // the model list is read once at start, so the first open of the menu does not wait for it
  setTimeout(() => api("/api/models/all").then((d) => { if (d) _modelsMenuCache = d; }), 1500);
})();

/* ================================================================== chat while talking: Duet's quiet thread */
// A reply that only thought (its text went to a later reply) left an empty grey bubble; the error said twice (a red
// note, then the reply saying the same); a footer under every turn ("13 s · 4 tools"); thoughts left open. Duet shows
// none of these: the bubble only with text, the error once, no footers, "Thought for N s" folded.
function dTidyChat() {
  DUET.tidyRaf = 0;
  for (const sheet of list.querySelectorAll(".turn-ai [data-reply-sheet-opens]")) {
    const empty = !sheet.textContent.trim() && !sheet.querySelector("img, pre, table, .todo, .steps");
    if (sheet.hidden !== empty) sheet.hidden = empty;
  }
  for (const n of list.querySelectorAll(":scope > .note.err")) {
    const next = n.nextElementSibling;
    const said = next && next.classList.contains("turn-ai") && next.textContent.trim().length > 0;
    n.classList.toggle("d-said-again", !!said);
  }
}
new MutationObserver(() => { if (!DUET.tidyRaf) DUET.tidyRaf = requestAnimationFrame(dTidyChat); })
  .observe(list, { childList: true, subtree: true, characterData: true });
const _dCloseThought = closeThought;
// eslint-disable-next-line no-func-assign
closeThought = function (c) {
  const was = c && c.thought && !c.thought.closed;
  _dCloseThought(c);
  if (was) c.thought.d.open = false;
};
const _dShowWorking = showWorking;
// eslint-disable-next-line no-func-assign
showWorking = function (label) { _dShowWorking(label || _("Working")); };

/* ================================================================== "This chat" = one Duet task page */
// Duet's pane has no tab row: a piece of work is one page (title, what it is about, the state line, the steps, then
// cards). ALICE's extra views of a chat (changed files, context, browser, pull requests, subagents) are the page's
// cards; a card opens its page under Duet's "‹" row, and "‹" comes back to the chat's page.
const D_CHAT_PARTS = ["changes", "context", "browser", "prs", "agents"];
function dChatTitle() {
  const s = (S.sessions || []).find((x) => x.id === S.status.session);
  return (s && s.title) || _("This chat");
}
function dChatAbout() {
  const turns = $$("#messages .turn-ai");
  for (let i = turns.length - 1; i >= 0; i--) {
    const t = turns[i].textContent.replace(/\s+/g, " ").trim();
    if (t) return t.length > 260 ? t.slice(0, 257).trimEnd() + "…" : t;
  }
  return "";
}
function dChatCard(part, title, sub, extra) {
  const b = el("button", "d-chat-card");
  b.type = "button";
  b.dataset.part = part;
  const txt = el("span", "d-chat-card-t");
  txt.append(el("span", "text-body text-primary", title), el("span", "text-footnote text-secondary", sub));
  b.appendChild(txt);
  if (extra) b.appendChild(extra);
  b.appendChild(svg(IC.fwd, "d-svg d-chat-card-go"));
  b.addEventListener("click", () => openPanel(part));
  return b;
}
function dChatPage() {
  const body = $("#panelBody");
  const page = el("div", "d-plan d-chat-page flex flex-col gap-md");
  page.appendChild(el("p", "m-0 text-title text-primary d-plan-title", dChatTitle()));
  const about = dChatAbout();
  if (about) page.appendChild(el("p", "m-0 text-body text-primary d-chat-about", about));
  const items = parseTodo(S.todo);
  const done = items.filter((i) => i.state === "done").length;
  const meta = el("span", "flex flex-wrap d-plan-meta");
  meta.appendChild(dMeta(S.busy ? _("Working") : items.length && done < items.length ? _("Waiting") : _("Done"),
    S.busy ? "text-tint-blue" : items.length && done < items.length ? "" : "text-tint-green"));
  if (items.length) meta.appendChild(dMeta(_("{done} of {n} steps", { done, n: items.length })));
  page.appendChild(meta);
  body.replaceChildren(page);
  if (items.length) {
    // dPlanSteps draws the steps into the pane's body: draw them, then keep them under this page's head
    dPlanSteps();
    const steps = body.querySelector(".d-plan:not(.d-chat-page) .d-plan-steps");
    const box = steps && steps.parentElement;
    body.replaceChildren(page);
    if (box) page.appendChild(box);
  }
  const cards = el("div", "d-chat-cards flex flex-col gap-sm");
  const { a, d, n } = changeTotals();
  const nums = el("span", "d-chat-card-n text-footnote");
  if (n) nums.append(el("span", "a", `+${a}`), el("span", "d", `−${d}`));
  cards.appendChild(dChatCard("changes", n ? _("{n} files changed", { n }) : _("Changes"),
    n ? _("Undo them file by file") : _("No file changed in this chat yet"), n ? nums : null));
  const st = S.status;
  const win = st.ctx_window || st.ctx_limit || 0;
  const pct = win ? Math.min(100, Math.round((100 * (st.ctx_tokens || 0)) / win)) : 0;
  cards.appendChild(dChatCard("context", _("Context"), win ? _("{pct}% used · {used} / {all} tokens", { pct, used: fmtTok(st.ctx_tokens || 0), all: fmtTok(win) }) : _("How much of the model's memory this chat uses")));
  cards.appendChild(dChatCard("browser", _("Browser"), _("What ALICE's browser shows, live")));
  cards.appendChild(dChatCard("prs", _("Pull requests"), _("The working folder's open pull requests")));
  cards.appendChild(dChatCard("agents", _("Subagents"), _("The agents this chat started, and your custom agents")));
  page.appendChild(cards);
}
const D_PART_TITLE = () => ({ changes: _("Changes"), context: _("Context"), browser: _("Browser"), prs: _("Pull requests"), agents: _("Subagents") });
function dChatBack(part) {
  let row = $("#dChatBack");
  if (!row) {
    row = el("div", "d-chat-back");
    row.id = "dChatBack";
    row.appendChild(dIconBtn(IC.back, _("Back"), () => openPanel("plan")));
    row.appendChild(el("span", "text-body font-medium text-primary d-chat-back-t"));
    $("#panelBody").before(row);
  }
  row.hidden = !part;
  if (part) row.querySelector(".d-chat-back-t").textContent = D_PART_TITLE()[part] || "";
}
{
  const _dRenderPanel2 = renderPanel;
  // eslint-disable-next-line no-func-assign
  renderPanel = function () {
    if (!PREFS.panel) return;
    // the old "Plan" tab is the chat's page
    if (!D_CHAT_PARTS.includes(PREFS.tab)) PREFS.tab = "plan";
    app.classList.toggle("d-chat-detail", PREFS.tab !== "plan");
    dChatBack(PREFS.tab === "plan" ? null : PREFS.tab);
    if (PREFS.tab === "plan") {
      app.classList.remove("panel-browser");
      dChatPage();
      return;
    }
    _dRenderPanel2();
  };
}
// a new reply, a plan change or a new title redraws the chat's page while it is open
{
  let t = 0;
  const redraw = () => { t = 0; if (PREFS.panel && PREFS.tab === "plan" && app.classList.contains("panel-open")) dChatPage(); };
  new MutationObserver(() => { if (!t) t = setTimeout(redraw, 400); }).observe($("#messages"), { childList: true });
}
{
  // the "This chat" tab always opens the chat's page, not the card page that was open last
  const _dPaneShow = dPaneShow;
  // eslint-disable-next-line no-func-assign
  dPaneShow = function (tab) {
    if (tab === "chat") PREFS.tab = "plan";
    return _dPaneShow(tab);
  };
}
// opened with the pane already on (ui.js drew its old tab before this file ran): start on the chat's page
if (PREFS.panel) { PREFS.tab = "plan"; renderPanel(); }

/* ================================================================== the composer's trailing buttons take their room
   Duet's own script writes --cmp-trail-w (the width of the model / effort / mode / mic buttons at the end of the box) so
   the text stops before them. Without it a long placeholder ("Message #<a long channel name>") ran under the buttons. */
(function dTrailWidth() {
  const inp = $("#input"), mic = $("#micBtn");
  if (!inp || !mic || typeof ResizeObserver !== "function") return;
  let trail = mic;
  while (trail && trail.parentElement && getComputedStyle(trail).position !== "absolute") trail = trail.parentElement;
  const host = inp.closest('[class*="cmp-trail-w"]');
  if (!trail || !host) return;
  const lead = trail.parentElement && [...trail.parentElement.children].find((c) => c !== trail && getComputedStyle(c).position === "absolute");
  // Text longer than the one row between the + and the buttons: the text takes the whole width and the buttons get a
  // row of their own under it (as in Duet). Without this a long message wrapped in a narrow column beside the buttons,
  // with the scroll bar in the middle of the box.
  const oneRow = () => {
    host.style.removeProperty("--cmp-lead-w");
    host.style.setProperty("--cmp-trail-w", Math.ceil(trail.getBoundingClientRect().width) + "px");
    host.style.paddingBottom = "";
    return !inp.value.includes("\n") && inp.scrollHeight <= parseFloat(getComputedStyle(inp).minHeight) + 1;
  };
  const set = () => {
    if (oneRow()) { host.removeAttribute("data-stacked"); return; }
    host.setAttribute("data-stacked", "");
    host.style.setProperty("--cmp-lead-w", "0px");
    host.style.setProperty("--cmp-trail-w", "0px");
    const row = Math.max(trail.getBoundingClientRect().height, lead ? lead.getBoundingClientRect().height : 0);
    host.style.paddingBottom = Math.ceil(row) + 8 + "px";
  };
  // the buttons change width (model name), the text changes height (typed, cleared after send, recalled from history)
  const ro = new ResizeObserver(() => set());
  ro.observe(trail);
  ro.observe(inp);
  inp.addEventListener("input", set);
  set();
})();

/* ================================================================== streaming the Duet way: each new word fades in
   Duet wraps a reply's new words in .fade-in-text__word (opacity 0 -> 1 in .4s, its own keyframes), lifts a new reply row
   in with message-fade-up and lets the user's bubble grow in (code-user-bubble-enter). The reply is drawn again from its
   markdown every frame, so each word keeps the time it first appeared and its animation goes on from there (a negative
   delay); a word older than the fade is plain text again. */
const D_FADE_MS = 400;
function dRevealWords(node, born) {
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
      if (age < D_FADE_MS) young = true;
    }
    if (!young) continue;
    const frag = document.createDocumentFragment();
    let at = 0;
    for (const [i, w, age] of words) {
      if (age >= D_FADE_MS) continue;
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
    dRevealWords(c.prose, c.born);
    c.prose.classList.add("cursor");
    if (c.landRect && !c.landed) { c.landed = true; DWait.land(c.sheet, c.prose, c.landRect); }
    if (stick) scroller.scrollTop = scroller.scrollHeight;
    else updateJump();
  });
};
const _dOnStreamEnd = onStreamEnd;
// eslint-disable-next-line no-func-assign
onStreamEnd = function (text, source) {
  const c = S.cur;
  _dOnStreamEnd(text, source);
  if (c && c.born && text) {
    dRevealWords(c.prose, c.born);
  }
};
// the user's bubble grows in when it is sent now (not when the history is drawn)
document.addEventListener("DOMContentLoaded", () => {
  if (typeof handlers !== "object" || !handlers.user) return;
  const _user = handlers.user;
  handlers.user = (ev) => {
    const before = list.lastElementChild;
    _user(ev);
    const row = list.lastElementChild;
    if (row && row !== before && row.classList.contains("turn-user")) {
      const b = row.querySelector("[aria-keyshortcuts]");
      const inp = $("#input");
      DWait.fly(b, inp && inp.closest("[data-cds-part]"));
    }
  };
});

/* ================================================================== Duet's wait bubble while a turn runs
   (DWait in duet-mode.js): the pill says what ALICE is doing; the model's thinking is kept until the first words come, so
   the pill stays on screen (the folded "thought for N s" line still appears over the reply); the first words turn the
   pill into dots and the reply grows out of it. */
// eslint-disable-next-line no-func-assign
showWorking = function (label) {
  label = label || _("Working");
  const w = S.working;
  if (w && w.classList.contains("d-wait") && !w.classList.contains("is-dots")) {
    if (w !== list.lastElementChild) list.appendChild(w);  // on the page first, then the pill measures its words
    DWait.label(w, label);
    return;
  }
  if (w) hideWorking();
  S.working = add(DWait.create(label));
};
const _dWaitThinking = onThinking;
// eslint-disable-next-line no-func-assign
onThinking = function (t) {
  if (S.cur) return _dWaitThinking(t);
  if (!DUET.th) DUET.th = { text: "", t0: performance.now() };
  DUET.th.text += t;
  showWorking(_("Thinking"));
};
const _dWaitEnsureAi = ensureAi;
// eslint-disable-next-line no-func-assign
ensureAi = function () {
  if (S.cur) return S.cur;
  const w = S.working;
  const rect = w && w.classList.contains("d-wait") ? w.querySelector(".d-wait-shape").getBoundingClientRect() : null;
  const c = _dWaitEnsureAi();
  c.landRect = rect;
  c.root._landRect = rect;
  if (DUET.th) {
    const th = DUET.th;
    DUET.th = null;
    _dWaitThinking(th.text);
    c.tStart = th.t0;
  }
  return c;
};
const _dWaitDelta = onDelta;
// eslint-disable-next-line no-func-assign
onDelta = function (t) {
  const w = S.working;
  if (S.cur || !w || !w.classList.contains("d-wait")) return _dWaitDelta(t);
  DUET.pre = (DUET.pre || "") + t;
  if (DUET.landing) return;
  DUET.landing = DWait.dots(w).then(() => {
    const pre = DUET.pre || "";
    DUET.pre = "";
    DUET.landing = null;
    if (pre) _dWaitDelta(pre);
  });
};
const _dWaitEnd = onStreamEnd;
// eslint-disable-next-line no-func-assign
onStreamEnd = function (text, source) {
  if (DUET.landing) DUET.pre = "";   // the whole text is here: it lands now, the dots' timer finds nothing left
  const fresh = !S.cur && text;
  _dWaitEnd(text, source);
  const last = list.lastElementChild;
  const c = fresh && last && last.classList.contains("turn-ai") ? last : null;
  if (c && c._landRect) DWait.land(c.querySelector("[data-reply-sheet-opens]"), c.querySelector('[data-slot="text"]'), c._landRect);
};

/* ================================================================== the "⋯" menus of Tasks and Create (Duet's lists)
   Duet's task menu: Reply, Open the task, Show in the main channel, Move, Mark done, Rename, Archive, Delete; its Create
   tile menu: Ask about this, Archive, Delete. ALICE's tasks are its scheduled jobs and its Create tiles its projects,
   so the menus carry what those can do. */
function dTaskMenu(anchor, r) {
  const x = r.task;
  if (r.project) return dProjectMenu(anchor, r.project);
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
async function dProjectAct(p, action, text) {
  const r = await api("/api/project/action", { id: p.id, action, text: text || "" });
  if (!r || r.ok === false) { toast((r && r.error) || _("Didn't work")); return false; }
  if (r.note) toast(r.note);
  if (typeof loadProjects === "function") loadProjects();
  return true;
}
function dProjectMenu(anchor, p) {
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
    if (p.active) menuItem(m, IC.x, _("Stop"), _("The running agents stop; you can resume"), () => dProjectAct(p, "stop"));
    else menuItem(m, IC.bolt, _("Resume"), "", () => dProjectAct(p, "resume"));
    menuItem(m, IC.file, _("Save as a template"), "", () => dProjectAct(p, "save_template", p.title || ""));
    menuItem(m, IC.trash, _("Delete"), p.active ? _("Stops it first") : "", async () => {
      if (!(await confirmDialog(_("Delete the project?"), _("\"{name}\" will be deleted.", { name: p.title || "" }), _("Delete")))) return;
      if (p.active && !(await dProjectAct(p, "stop"))) return;
      dProjectAct(p, "delete");
    });
  }, "right", true);
}

/* ================================================================== files ALICE sends (send_file), as Duet's cards
   A card under the reply: the file's type tile, its name, "type · size", Preview / Open / Show in folder; a picture shows
   itself above its card. (The pictures also sat in the step's body, which folds away when the turn ends.) */
const D_FILE_KIND = [
  [/\.(png|jpe?g|gif|webp|bmp|svg)$/i, () => _("image"), "green"], [/\.pdf$/i, () => "PDF", "red"],
  [/\.(docx?|odt|rtf)$/i, () => _("Word document"), "blue"], [/\.(pptx?|odp|key)$/i, () => _("Presentation"), "orange"],
  [/\.(xlsx?|csv|tsv|ods)$/i, () => _("Spreadsheets"), "aqua"], [/\.(md|markdown|txt|log)$/i, () => _("text"), "gray"],
  [/\.(html?|css)$/i, () => "web", "orange"], [/\.(py|js|ts|json|toml|ya?ml|sh|ps1|sql|xml|ini|cfg)$/i, () => _("code"), "violet"],
  [/\.(zip|7z|rar|tar|gz)$/i, () => _("archive"), "yellow"], [/\.(mp3|wav|ogg|flac|mp4|mkv|webm)$/i, () => _("media"), "pink"]];
function dFileKind(name) {
  for (const [rx, label, tint] of D_FILE_KIND) if (rx.test(name)) return [label(), tint];
  return [_("file"), "gray"];
}
// eslint-disable-next-line no-func-assign
fileCards = function (files) {
  const box = el("div", "d-files");
  for (const f of files) {
    const [kind, tint] = dFileKind(f.name);
    if (/\.(png|jpe?g|gif|webp|bmp)$/i.test(f.name)) {
      const pic = el("button", "d-file-pic");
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
    const card = el("div", "d-file");
    card.title = f.path;
    const tile = el("span", "d-file-tile", (f.name.split(".").pop() || "").slice(0, 4).toUpperCase());
    tile.dataset.tint = tint;
    const meta = el("span", "d-file-meta");
    meta.append(el("b", "", f.name), el("small", "", kind + " · " + fmtSize(f.size || 0)));
    const acts = el("span", "d-file-acts");
    meta.addEventListener("click", () => openFile(f));
    meta.classList.add("can-open");
    const open = el("button", "d-file-btn", _("Open"));
    open.addEventListener("click", () => openFile(f));
    const folder = el("button", "d-file-btn d-file-icon");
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

/* ================================================================== Duet's Tasks for ALICE (work chats, Suggested)
   A job that takes more than one answer runs in its own chat (the session tool): that chat is a task. The list shows
   it with its state ring (blue = working, green = ready for review); its page shows the request, the steps folded
   behind "N previous steps", the last answer, the files it sent, "Mark done" (archives it) and a reply box that
   talks to the task's chat. Suggested holds ALICE's proposals; nothing runs until one is started. */
let WORK = { tasks: [], suggested: [] };
const WORK_HIST = {};
let dWorkTimer = 0;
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
function dWorkSoon() {
  clearTimeout(dWorkTimer);
  dWorkTimer = setTimeout(() => { loadWork(); if (app.classList.contains("create-max")) loadCreated(); }, 400);
}
// main.js (handlers, onBackground) loads after this file: wire them once every script has run
document.addEventListener("DOMContentLoaded", () => {
  if (typeof handlers !== "object") return;
  handlers.work = dWorkSoon;
  const _busy = handlers.busy;
  handlers.busy = (ev) => { if (_busy) _busy(ev); dWorkSoon(); };
  // a task chat starting or finishing in the background
  const _bg = onBackground;
  // eslint-disable-next-line no-func-assign
  onBackground = function (ev) { const out = _bg(ev); if (ev.type === "busy" || ev.type === "stream_end") dWorkSoon(); return out; };
});
setTimeout(loadWork, 1200);
setInterval(() => { if (!document.hidden && (app.classList.contains("tasks-open") || app.dataset.sec === "tasks")) loadWork(); }, 15000);

// The tabs read as Duet's: All, Suggested, Scheduled tasks
for (const t of document.querySelectorAll("#tasksPane [data-tp=needs]")) {
  const host = dTextHost(t) || t;
  host.textContent = _("Suggested");
}

const dPaneRowsWork = paneRows;
// eslint-disable-next-line no-func-assign
paneRows = function () {
  const rows = dPaneRowsWork();
  for (const w of WORK.tasks || []) {
    const run = w.state === "running";
    rows.push({ key: "w:" + w.id, kind: run ? "run" : "ready", title: w.title || _("(untitled)"), ago: w.updated,
      group: run ? "now" : "later", meta: [run ? _("Working") : _("Ready for review"), w.summary || ""], work: w });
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

// Row: the ring marks a task done (Duet's tick), starts a suggestion; a scheduled job opens its card (Duet's popover)
const dPaneRowWork = paneRow;
// eslint-disable-next-line no-func-assign
paneRow = function (r) {
  const li = dPaneRowWork(r);
  const tick = li.querySelector('[data-part="task-state-tick"]');
  if (tick && (r.work || r.suggestion)) {
    const fresh = tick.cloneNode(true);
    tick.replaceWith(fresh);
    fresh.setAttribute("aria-label", r.done ? _("Mark as not done, {title}", { title: r.title })
      : r.work ? _("Mark as done, {title}", { title: r.title }) : _("Start, {title}", { title: r.title }));
    fresh.addEventListener("click", (e) => {
      e.stopPropagation();
      if (r.done) dWorkReopen(r.work); else if (r.work) dWorkDone(r.work); else dSuggestion(r.suggestion, "accept");
    });
  }
  if (r.task) {
    const open = li.querySelector('[data-part="line-open"]');
    if (open) {
      const fresh = open.cloneNode(true);
      open.replaceWith(fresh);
      const go = () => dScheduleCard(fresh, r.task);
      fresh.addEventListener("click", go);
      fresh.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
    }
  }
  return li;
};
// Duet's scheduled task card: when it runs, next and last run, then Run now / History / Pause
function dScheduleCard(anchor, x) {
  openMenu(anchor, (m) => {
    m.appendChild(el("div", "d-sched-head", x.name));
    if (x.when) m.appendChild(el("div", "d-sched-line", x.when));
    if (x.next_run) m.appendChild(el("div", "d-sched-line", _("Next run: {when}", { when: dWhen(x.next_run) })));
    if (x.last_run) m.appendChild(el("div", "d-sched-line", _("Last run: {when}", { when: dWhen(x.last_run) })));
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
function dWhen(ts) {
  const d = new Date((ts > 1e12 ? ts : ts * 1000));
  if (isNaN(d)) return String(ts);
  const today = new Date();
  const day = d.toDateString() === today.toDateString() ? _("today")
    : d.toDateString() === new Date(today.getTime() + 864e5).toDateString() ? _("tomorrow") : d.toLocaleDateString(ALICE_LOCALE);
  return day + " " + d.toLocaleTimeString(ALICE_LOCALE, { hour: "2-digit", minute: "2-digit" });
}

async function dWorkAct(action, body, ok) {
  const r = await api("/api/work/action", Object.assign({ action }, body));
  if (!r || r.ok === false) { toast((r && r.error) || _("Didn't work")); return null; }
  if (ok) toast(ok);
  await loadWork();
  return r;
}
// A task still working is not quietly shown as finished (#966): ask, and stop it first if the user wants it done.
async function dWorkDone(w) {
  if (w.state === "running") {
    if (!(await confirmDialog(_("The task is still working"), _("Stop \"{title}\" and mark it as done?", { title: w.title || _("(untitled)") }),
      _("Stop and mark done")))) return null;
    await api("/api/stop", { sid: w.id });
  }
  return dWorkAct("archive", { id: w.id }, _("Marked as done"));
}
function dWorkReopen(w) { return dWorkAct("unarchive", { id: w.id }, _("Marked as not done")); }
async function dSuggestion(g, action) {
  const r = await dWorkAct(action, { id: g.id }, action === "accept" ? _("Started as a task") : "");
  if (r && action === "accept" && r.id) { DUET.pageTask = "w:" + r.id; drawPane(); }
}

// The task menu for a task and a suggestion
const dTaskMenuBase = dTaskMenu;
// eslint-disable-next-line no-func-assign
dTaskMenu = function (anchor, r) {
  if (r.work) {
    const w = r.work;
    return openMenu(anchor, (m) => {
      menuItem(m, IC.expand, _("Open the task"), "", () => taskPage(r));
      menuItem(m, IC.chat, _("Open the chat"), _("The task's own conversation"), () => { closeTaskPage(); resume(w.id); });
      if (w.state === "running") menuItem(m, IC.x, _("Stop"), "", () => api("/api/stop", { sid: w.id }).then(dWorkSoon));
      if (r.done) menuItem(m, IC.reload, _("Mark as not done"), _("Back to the task list"), () => dWorkReopen(w));
      else menuItem(m, IC.check, _("Mark as done"), _("Goes to the archive"), () => dWorkDone(w));
      menuItem(m, IC.trash, _("Delete"), "", async () => {
        if (!(await confirmDialog(_("Delete the task?"), _("\"{title}\" and its chat will be deleted.", { title: r.title }), _("Delete")))) return;
        const x = await api("/api/session/delete", { id: w.id });
        if (x && x.ok === false) return toast(x.error || _("Could not delete"));
        if (DUET.pageTask === r.key) closeTaskPage();
        loadWork();
      });
    }, "right", true);
  }
  if (r.suggestion) {
    return openMenu(anchor, (m) => {
      menuItem(m, IC.bolt, _("Start"), _("ALICE starts it as a task"), () => dSuggestion(r.suggestion, "accept"));
      menuItem(m, IC.x, _("Not now"), _("Removes the suggestion"), () => dSuggestion(r.suggestion, "dismiss"));
    }, "right", true);
  }
  return dTaskMenuBase(anchor, r);
};

// The task page
const dTaskPageWork = taskPage;
// eslint-disable-next-line no-func-assign
taskPage = function (r) {
  const out = dTaskPageWork(r);
  if (r && r.work) dWorkPage(r);
  else if (r && r.suggestion) dSuggestPage(r);
  return out;
};
function dWorkMetaRow(r, w) {
  const row = $("#tpOvMetaRow");
  row.replaceChildren(dMeta(r.meta[0], D_RING[r.kind]));
  if (w.updated) row.appendChild(dMeta(_("updated {ago}", { ago: dAgo(w.updated) })));
  const link = el("button", "d-link text-footnote", _("Open the chat"));
  link.addEventListener("click", () => { closeTaskPage(); resume(w.id); });
  const m = dMeta("");
  m.lastElementChild.replaceWith(link);
  row.appendChild(m);
}
function dWorkPage(r) {
  const w = r.work;
  dWorkMetaRow(r, w);
  const h = WORK_HIST[w.id];
  if (h && h.updated === w.updated) return dWorkFill(r, h.items);
  $("#tpOvBody").textContent = w.summary || "";
  api("/api/history?sid=" + encodeURIComponent(w.id)).then((x) => {
    const items = Array.isArray(x) ? x : (x && x.messages) || [];
    WORK_HIST[w.id] = { updated: w.updated, items };
    if (DUET.pageTask === r.key) dWorkFill(r, items);
  });
}
function dWorkFill(r, items) {
  const w = r.work;
  const ask = items.find((it) => it.type === "user");
  $("#tpOvBody").textContent = ask ? String(ask.text || "").split("\n")[0].slice(0, 400) : w.summary || "";
  // steps: what the task did, the last one open, the others behind "N previous steps"
  const tools = items.filter((it) => it.type === "tool");
  const steps = $("#tpSteps");
  steps.replaceChildren();
  const box = $("#tpStepsBox");
  for (const b of box.querySelectorAll(".d-steps-more")) b.remove();
  const folded = Math.max(0, tools.length - 1);
  if (folded) {
    const btn = dClone("tplStepsBtn");
    btn.classList.add("d-steps-more");
    const lab = btn.querySelector(".text-footnote");
    if (lab) lab.lastChild.textContent = _("{n} previous steps", { n: folded });
    btn.setAttribute("aria-expanded", String(!!DUET.workStepsOpen));
    const ic = btn.querySelector('[data-cds="Icon"]');
    if (ic && DUET.workStepsOpen) ic.style.transform = "rotate(90deg)";
    btn.addEventListener("click", () => { DUET.workStepsOpen = !DUET.workStepsOpen; dWorkFill(r, items); });
    steps.before(btn);
  }
  tools.forEach((it, i) => {
    if (i < folded && !DUET.workStepsOpen) return;
    const li = dClone("tplStepLi");
    const t = li.querySelector(".text-footnote");
    if (t) t.textContent = verbFor(it.name)[0] + (it.summary ? " · " + String(it.summary).slice(0, 140) : "");
    const res = li.querySelector('[data-part="step-result"]');
    if (res) res.remove();
    const sr = li.querySelector(".sr-only");
    if (sr) sr.textContent = (it.is_error ? _("Failed") : _("Done")) + ": " + (t ? t.textContent : "");
    steps.appendChild(li);
  });
  box.hidden = !tools.length;
  // the answer, the files it sent, then "Mark as done"
  const extra = $("#tpExtra");
  extra.replaceChildren();
  const answers = items.filter((it) => it.type === "assistant" && it.text);
  const last = answers[answers.length - 1];
  if (last) {
    const sheet = el("div", "d-task-answer");
    sheet.appendChild(renderMd(last.text));
    extra.appendChild(sheet);
  }
  const files = tools.flatMap((it) => it.files || []);
  if (files.length) extra.appendChild(fileCards(files));
  if (r.kind !== "run") {
    const done = el("button", "btn primary", _("Mark as done"));
    done.prepend(svg(IC.check));
    done.addEventListener("click", () => dWorkDone(w).then(() => closeTaskPage()));
    extra.appendChild(done);
    dDuetBtn(done);
  }
}
function dSuggestPage(r) {
  const g = r.suggestion;
  $("#tpOvBody").textContent = g.why || "";
  $("#tpOvMetaRow").replaceChildren(dMeta(_("Suggested")), dMeta(_("added {ago}", { ago: dAgo(g.ts) })));
  $("#tpStepsBox").hidden = true;
  const extra = $("#tpExtra");
  extra.replaceChildren();
  const plan = el("div", "d-task-answer");
  plan.appendChild(renderMd(g.prompt));
  extra.appendChild(plan);
  const row = el("div", "d-task-acts");
  const go = el("button", "btn primary", _("Start"));
  go.addEventListener("click", () => dSuggestion(g, "accept"));
  const no = el("button", "btn", _("Not now"));
  no.addEventListener("click", () => dSuggestion(g, "dismiss").then(() => closeTaskPage()));
  row.append(go, no);
  extra.appendChild(row);
  dDuetBtn(go);
  dDuetBtn(no);
}
// The page's top bar: the check marks the task done, the chat icon opens its chat; the reply goes to the task's chat
{
  const top = (id, fn) => { const b = $(id); if (b) b.addEventListener("click", (e) => { const r = paneRows().find((x) => x.key === DUET.pageTask); if (r && (r.work || r.suggestion)) { e.stopImmediatePropagation(); fn(r); } }, true); };
  top("#tpDone", (r) => (r.work ? dWorkDone(r.work).then(() => closeTaskPage()) : dSuggestion(r.suggestion, "accept")));
  top("#tpChat", (r) => { if (r.work) { closeTaskPage(); resume(r.work.id); } });
  const reply = $("#tpReply");
  reply.addEventListener("keydown", async (e) => {
    if (e.key !== "Enter" || e.shiftKey) return;
    const r = paneRows().find((x) => x.key === DUET.pageTask);
    if (!r || !(r.work || r.suggestion)) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    const v = reply.value.trim();
    if (!v) return;
    reply.value = "";
    if (r.suggestion) { // a note on a suggestion starts it with the note added
      const g = r.suggestion;
      await dWorkAct("dismiss", { id: g.id });
      const s = await dWorkAct("start", { text: g.prompt + "\n\n" + v, title: g.title }, _("Started as a task"));
      if (s && s.id) { DUET.pageTask = "w:" + s.id; drawPane(); }
      return;
    }
    const x = await api("/api/send", { text: v, sid: r.work.id });
    if (!x || !x.ok) return toast((x && x.error) || _("Could not send"));
    toast(_("Sent to the task"));
    dWorkSoon();
  }, true);
}

// Duet's "Add a task, Claude starts working on it": a sentence that names a schedule ("every morning…") becomes a
// scheduled task; anything else starts at once as a task.
// eslint-disable-next-line no-func-assign
dQuickTask = async function (text) {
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
    const s = await dWorkAct("start", { text }, _("Started as a task"));
    if (s && s.id) { PANE.tab = "all"; DUET.pageTask = "w:" + s.id; drawPane(); }
  } finally {
    inp.disabled = false;
    inp.placeholder = ph;
  }
};

/* ================================================================== Everything: Duet's day cards */
// The morning brief ("Hey, good morning Hayat" + what is waiting), "Tool of the day" with its try card, and the
// suggestion cards ALICE's suggest_task leaves in the chat. Drawn with Duet's own classes (captured from Duet's thread);
// the core places them after the messages the chat had when they were made (work.py / display_history).
const D_TOOL_IC = {
  tasks: IC.list, create: IC.file, clock: IC.clock, channel: IC.chat, globe: IC.globe, memory: IC.brain,
  phone: '<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/>', mic: IC.sound,
};
const D_CHOICE = {};  // card id -> what was chosen in this window (suggestions keep no answer on the core)
let dWorkSeen = false;  // the suggestion cards wait for the first /api/work: until then nobody knows if one is open
const _dLoadWorkCards = loadWork;
// eslint-disable-next-line no-func-assign
loadWork = async function () {
  const r = await _dLoadWorkCards();
  dWorkSeen = true;
  $$("#messages [data-card]").forEach((n) => n._fill && n._fill());
  return r;
};

function dCardRow(ts, cls) {
  const row = el("div", "flex flex-col pt-xl d-card-row" + (cls ? " " + cls : ""));
  row.setAttribute("role", "article");
  if (ts) {
    const t = el("div", "self-center pt-md pb-md text-caption font-normal text-secondary", dWhen(ts).replace(/^./, (c) => c.toUpperCase()));
    t.dataset.part = "time-line";
    row.appendChild(t);
  }
  return row;
}
// Duet's "Your choice: Not now": the answer stands as a quiet line on the user's side
function dChoiceLine(text) {
  const p = el("div", "self-center px-sm text-body text-secondary d-choice");
  p.append(_("Your choice:") + " ", el("bdi", "", text));
  return p;
}
function dCardBtns(opts) {
  const row = el("div", "d-card-acts");
  opts.forEach(([label, fn, primary]) => {
    const b = el("button", primary ? "btn accent" : "btn", label);
    b.addEventListener("click", () => { row.querySelectorAll("button").forEach((x) => { x.disabled = true; }); fn(b); });
    dDuetBtn(b);
    row.appendChild(b);
  });
  return row;
}
async function dAnswerCard(card, choice) {
  const r = await api("/api/feed/answer", { id: card.id, choice });
  if (!r || r.ok === false) toast((r && r.error) || _("Didn't work"));
}

function dBriefCard(card) {
  const row = dCardRow(card.ts);
  row.dataset.card = card.id;
  const cells = el("div", "flex flex-col d-card-cells");
  const box = el("div", "flex w-full flex-col gap-xs bg-neutral d-brief");
  box.dataset.part = "brief-card";
  const pic = el("div", "d-brief-pic");
  pic.dataset.part = "brief-drawing";
  pic.appendChild(svg(new Date(card.ts * 1000).getHours() >= 18 ? IC.moon : IC.sun));
  const h = el("h3", "m-0 text-body font-semibold text-primary", card.title || "");
  h.dataset.part = "brief-title";
  const prose = el("div", "min-w-0 text-prose text-primary break-words d-brief-prose");
  let text = card.lead || "";
  if ((card.items || []).length) text += "\n\n" + card.items.map((x) => "- **" + x.title + "**  \n" + (x.body || "")).join("\n");
  if (card.foot) text += "\n\n" + card.foot;
  setMd(prose, text);
  box.append(pic, h, prose);
  cells.appendChild(box);
  row.appendChild(cells);
  return row;
}

function dToolTrack(card) {
  const total = card.total || 8, i = card.index || 0;
  const track = el("div", "d-tod-track");
  track.setAttribute("role", "img");
  track.setAttribute("aria-label", _("{n} of {total} tools so far", { n: i + 1, total }));
  for (let k = 0; k < total; k++) {
    if (k) track.appendChild(el("span", "d-tod-line" + (k <= i ? " on" : "")));
    if (k < i) { const c = el("span", "d-tod-dot past"); c.appendChild(svg(D_TOOL_IC[(card.past || [])[k]] || IC.check)); track.appendChild(c); }
    else if (k === i) { const c = el("span", "d-tod-dot today"); c.appendChild(svg(D_TOOL_IC[card.icon] || IC.spark)); track.appendChild(c); }
    else track.appendChild(el("span", "d-tod-dot later"));
  }
  return track;
}
function dToolGo(card) {
  if (card.send) { submit(card.send); return; }
  if (card.go === "create") goSection("projects");
  else if (card.go === "channels") dChannelDialog(null);
  else if (card.go === "phone") showSettings("connect");
  else if (card.go === "voice") {
    const m = $("#micBtn");
    if (m) { m.classList.add("d-pulse"); setTimeout(() => m.classList.remove("d-pulse"), 4000); }
    $("#input").focus();
  }
}
function dToolCard(card) {
  const wrap = el("div", "d-card-group");
  wrap.dataset.card = card.id;
  const row = dCardRow(card.ts);
  const box = el("div", "flex flex-col p-4 text-primary bg-neutral d-tod");
  box.append(el("p", "m-0 text-footnote text-secondary", _("Tool of the day")), el("h3", "m-0 text-body font-semibold", card.line || ""), dToolTrack(card));
  row.appendChild(box);
  wrap.appendChild(row);
  // the try card under it: Duet's small Card, with its two answers until one is chosen
  const row2 = dCardRow(0, "d-card-tight");
  const c = el("div", "d-try rounded-card bg-fill-card");
  c.dataset.cds = "Card";
  c.append(el("p", "m-0 text-footnote text-primary d-try-title", card.title || ""), el("p", "m-0 text-footnote text-secondary", card.body || ""));
  row2.appendChild(c);
  const answer = card.answer || D_CHOICE[card.id];
  if (answer) row2.appendChild(dChoiceLine(answer));
  else {
    const go = card.send ? _("Try it") : _("Show me");
    c.appendChild(dCardBtns([
      [go, () => { D_CHOICE[card.id] = go; dAnswerCard(card, go); dToolGo(card); }, true],
      [_("Not now"), () => { D_CHOICE[card.id] = _("Not now"); dAnswerCard(card, _("Not now")); }],
    ]));
  }
  wrap.appendChild(row2);
  return wrap;
}

// suggest_task in the chat: the proposal with Start / Not now (the same as Tasks > Suggested)
function dSuggestCard(card) {
  const row = dCardRow(0, "d-card-tight");
  row.dataset.card = card.id;
  const c = el("div", "d-try rounded-card bg-fill-card");
  c.dataset.cds = "Card";
  c.append(el("p", "m-0 text-footnote text-secondary", _("Suggested task")), el("p", "m-0 text-footnote text-primary d-try-title", card.title || ""));
  if (card.why) c.appendChild(el("p", "m-0 text-footnote text-secondary", card.why));
  row.appendChild(c);
  const fill = () => {
    row.querySelectorAll(".d-card-acts, .d-choice").forEach((n) => n.remove());
    if (!dWorkSeen) return;
    const open = (WORK.suggested || []).some((g) => g.id === card.id);
    if (D_CHOICE[card.id]) row.appendChild(dChoiceLine(D_CHOICE[card.id]));
    else if (!open) row.appendChild(el("div", "self-center px-sm text-footnote text-secondary d-choice", _("Answered")));
    else {
      c.appendChild(dCardBtns([
        [_("Start"), async () => {
          D_CHOICE[card.id] = _("Start");
          const r = await dWorkAct("accept", { id: card.id }, _("Started as a task"));
          if (!r) delete D_CHOICE[card.id];
          fill();
        }, true],
        [_("Not now"), async () => { D_CHOICE[card.id] = _("Not now"); await dWorkAct("dismiss", { id: card.id }); fill(); }],
      ]));
    }
  };
  row._fill = fill;
  if (dWorkSeen) fill(); else loadWork();
  return row;
}

// A short usage limit stopped the work: it goes on by itself at card.at (alice/limitwait.py), or now, or never
function dResumeCard(card) {
  const row = dCardRow(0, "d-card-tight");
  row.dataset.card = card.id;
  const c = el("div", "d-try rounded-card bg-fill-card");
  c.dataset.cds = "Card";
  const at = new Date((card.at || 0) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  c.append(el("p", "m-0 text-footnote text-secondary", _("Usage limit reached")),
    el("p", "m-0 text-footnote text-primary d-try-title", _("Continuing by itself at {time}", { time: at })));
  row.appendChild(c);
  // the server answers the card when the plan ends (continued / cancelled): then it is a quiet line
  if (card.answer) row.appendChild(el("div", "self-center px-sm text-footnote text-secondary d-choice", card.answer));
  else {
    const act = async (action) => {
      const r = await api("/api/feed/answer", { id: card.id, action });
      if (!r || r.ok === false) toast((r && r.error) || _("Didn't work"));
    };
    c.appendChild(dCardBtns([[_("Continue now"), () => act("now"), true], [_("Cancel"), () => act("cancel")]]));
  }
  return row;
}

// eslint-disable-next-line no-func-assign
cardNode = function (card) {
  if (!card || !card.kind) return null;
  if (card.kind === "resume") return dResumeCard(card);
  if (card.kind === "brief") return dBriefCard(card);
  if (card.kind === "tool") return dToolCard(card);
  if (card.kind === "suggestion") return dSuggestCard(card);
  return null;
};

// Duet's one-tap answers ("Sends as your reply"): ALICE's next-message suggestions as pills at the end of the thread
function dDropPills() { $$("#messages .d-pills").forEach((n) => n.remove()); }
function dShowPills(items) {
  dDropPills();
  if (!items || !items.length) return;
  const row = el("div", "flex flex-col d-pills");
  row.dataset.part = "stock-answer-pills";
  const line = el("div", "flex items-center gap-sm d-pills-row");
  line.setAttribute("role", "group");
  line.setAttribute("aria-label", _("Answer with one tap: {items}", { items: items.join(", ") }));
  for (const t of items) {
    const wrap = el("span", "flex shrink-0 rounded-full bg-surface-2 shadow-field-ring d-pill");
    const b = el("button", "btn ghost", t);
    b.addEventListener("click", () => { dDropPills(); submit(t); });
    dDuetBtn(b);
    b.classList.add("rounded-full");
    wrap.appendChild(b);
    line.appendChild(wrap);
  }
  row.appendChild(line);
  add(row);
}
const _dAddUserPills = addUser;
// eslint-disable-next-line no-func-assign
addUser = function (...a) { dDropPills(); return _dAddUserPills(...a); };

// A card that arrives while the chat is open (made by the core in the background, or an answer from another window)
function dOnCard(ev) {
  const card = ev.card;
  if (!card || card.sid !== (S.status && S.status.session)) return;
  const old = $(`#messages [data-card="${card.id}"]`);
  const n = cardNode(card);
  if (!n) return;
  if (old) old.replaceWith(n); else add(n);
}
// The core makes the day's cards when the main chat is in front (not a channel, not a task): ask when it shows
function dFeedTick() {
  if (document.hidden || app.dataset.sec !== "chat" || S.busy) return;
  api("/api/feed/tick", {});
}
document.addEventListener("DOMContentLoaded", () => {
  const prevCard = handlers.card;
  handlers.card = (ev) => { if (prevCard) prevCard(ev); dOnCard(ev); };
  // main.js defines showSuggest after this file ran: the Duet pills replace it here
  showSuggest = dShowPills;  // eslint-disable-line no-func-assign
  setTimeout(dFeedTick, 4000);
  setInterval(dFeedTick, 10 * 60 * 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) setTimeout(dFeedTick, 1500); });
});

/* ================================================================== quota: Duet's limit line over the message box */
// "Claude Pro · 5-hour limit reached · resets 18:30" stands as one quiet line in the composer's notice slot (Duet's
// ChatComposerNotices), not as notes in the chat. The newest one shows; the others are in its tooltip; × hides it.
const D_QUOTA = [];
function dQuotaShort(text) {
  // "Quota warning: the Claude (Pro / Max) account x@y used 100% of its 5 hours quota, resets 13.12 18:30. Another…"
  const m = /the (.+?) account \S+ used (\d+)% of its (.+?) quota(?:, resets ([^.]+(?:\.\d+)?[^.]*))?\./i.exec(text || "");
  if (!m) return (text || "").split(". ")[0];
  const parts = [m[1].replace(/\s*\(.*?\)/, ""), _("{pct}% of the {window} limit used", { pct: m[2], window: m[3] })];
  if (m[4]) parts.push(_("resets {when}", { when: m[4].trim() }));
  if (/Another .* account is ready/i.test(text)) parts.push(_("switched to another account"));
  return parts.join(" · ");
}
function dQuotaDraw() {
  // right above the message box (the dock slot in the captured markup belongs to the task page)
  const slot = $("#composerWrap");
  if (!slot) return;
  let line = slot.querySelector(".d-quota");
  if (!D_QUOTA.length) { if (line) line.remove(); return; }
  if (!line) {
    line = el("div", "d-quota text-footnote text-secondary");
    const txt = el("span", "d-quota-text");
    const x = el("button", "d-quota-x");
    x.type = "button";
    x.setAttribute("aria-label", _("Hide"));
    x.appendChild(svg(IC.x));
    x.addEventListener("click", () => { D_QUOTA.length = 0; dQuotaDraw(); });
    line.append(txt, x);
    slot.insertBefore(line, $("#composer"));
  }
  const last = D_QUOTA[D_QUOTA.length - 1];
  const txt = line.querySelector(".d-quota-text");
  txt.textContent = dQuotaShort(last) + (D_QUOTA.length > 1 ? " (+" + (D_QUOTA.length - 1) + ")" : "");
  line.title = D_QUOTA.join("\n\n");
}
document.addEventListener("DOMContentLoaded", () => {
  handlers.quota = (ev) => {
    if (!ev.text) return;
    const i = D_QUOTA.indexOf(ev.text);
    if (i >= 0) D_QUOTA.splice(i, 1);
    D_QUOTA.push(ev.text);
    if (D_QUOTA.length > 4) D_QUOTA.shift();
    dQuotaDraw();
  };
});
