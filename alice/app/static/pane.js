"use strict";

/* The Duet shell's extras: the tasks pane on the right of the chat, the account menu in the rail footer, and the
   draggable rail width. The pane reads the same data as the Tasks page (TASKS from tasks.js): approvals waiting for an
   answer are "Needs attention", running and failed tasks follow, the rest "Can wait". Opening an approval row shows
   Duet's decision card (approve / deny / answer) right under it. */

const PANE = { tab: "all", open: null, closed: {} };
const RING = {
  needs: '<circle cx="12" cy="12" r="8.5" stroke-dasharray="3 2.4"/>',
  ready: '<circle cx="12" cy="12" r="8.5"/><path d="M8.5 12.2l2.4 2.4 4.6-5"/>',
  run: '<path d="M12 3.5a8.5 8.5 0 1 1-8.5 8.5"/>',
  err: '<circle cx="12" cy="12" r="8.5"/><path d="M12 8v4.5M12 15.8v.2"/>',
  idle: '<circle cx="12" cy="12" r="8.5"/>',
  off: '<circle cx="12" cy="12" r="8.5" stroke-dasharray="1.5 3"/>',
};

function paneOpen(open) {
  app.classList.toggle("tasks-open", open);
  try { localStorage.setItem("alice.pane", open ? "1" : "0"); } catch { /* yok */ }
  if (open) { if (TASKS) drawPane(); else loadTasks().then(() => drawPane()); }
}
function paneRows() {
  const d = TASKS || {};
  const rows = [];
  for (const a of d.approvals || []) {
    rows.push({ key: "a:" + a.id, kind: "needs", title: a.title, ago: a.ts, group: "now",
      meta: [_("Needs your answer"), a.task || ""], approval: a });
  }
  for (const x of d.tasks || []) {
    const kind = x.running ? "run" : x.last_ok === false ? "err" : !x.enabled ? "off" : x.pending ? "needs" : x.last_run ? "ready" : "idle";
    const label = { run: _("Working"), err: _("Failed"), off: _("Paused"), needs: _("Needs your answer"), ready: _("Done"), idle: _("Not run yet") }[kind];
    rows.push({ key: "t:" + x.id, kind, title: x.name, ago: x.last_run, group: kind === "run" || kind === "err" ? "now" : "later",
      meta: [label, x.last_result || x.when || ""], task: x, scheduled: !!(x.trigger && x.trigger.type === "schedule") || /\d/.test(x.when || "") });
  }
  return rows;
}

function drawPane() {
  const box = $("#tasksPane");
  if (!box || !app.classList.contains("tasks-open")) return;
  const keep = box.querySelector(".tp-scroll") ? box.querySelector(".tp-scroll").scrollTop : 0;
  box.replaceChildren();

  const head = el("div", "tp-head");
  const tabs = el("div", "tp-tabs");
  tabs.setAttribute("role", "tablist");
  tabs.setAttribute("aria-label", _("Tasks to show"));
  for (const [id, label] of [["all", _("All")], ["needs", _("Needs you")], ["scheduled", _("Scheduled")]]) {
    const b = el("button", "tp-tab", label);
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(PANE.tab === id));
    b.addEventListener("click", () => { PANE.tab = id; drawPane(); });
    tabs.appendChild(b);
  }
  const full = el("button", "icon-btn");
  full.title = _("Open the Tasks page");
  full.setAttribute("aria-label", full.title);
  full.appendChild(svg(IC.expand));
  full.addEventListener("click", () => goSection("tasks"));
  const close = el("button", "icon-btn");
  close.title = _("Close");
  close.setAttribute("aria-label", close.title);
  close.appendChild(svg(IC.x));
  close.addEventListener("click", () => paneOpen(false));
  head.append(tabs, full, close);
  box.appendChild(head);

  // Quick add: the sentence goes to the task form, where the fast model fills in the rest.
  const add = el("label", "tp-add");
  add.appendChild(svg(IC.plus));
  const inp = el("input");
  inp.type = "text";
  inp.placeholder = _("Add a task, ALICE handles it");
  inp.setAttribute("aria-label", inp.placeholder);
  const go = el("button", "icon-btn");
  go.title = _("Add");
  go.setAttribute("aria-label", go.title);
  go.appendChild(svg(IC.up));
  const submit = () => { const v = inp.value.trim(); if (!v) return; inp.value = ""; taskDialog({ responsibility: v }); };
  go.addEventListener("click", submit);
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
  add.append(inp, go);
  box.appendChild(add);

  const scroll = el("div", "tp-scroll");
  if (TASKS && TASKS.core === false) {
    const w = el("div", "tp-warn");
    w.appendChild(el("span", "", _("The core isn't running; tasks wait until it starts.")));
    const s = el("button", "d-btn ghost", _("Start"));
    s.addEventListener("click", () => api("/api/system/action", { action: "start" }).then(() => { toast(_("Starting the core")); setTimeout(() => loadTasks().then(() => drawPane()), 3000); }));
    w.appendChild(s);
    scroll.appendChild(w);
  }
  let rows = paneRows();
  if (PANE.tab === "needs") rows = rows.filter((r) => r.kind === "needs" || r.kind === "err");
  if (PANE.tab === "scheduled") rows = rows.filter((r) => r.scheduled);
  if (!rows.length) {
    scroll.appendChild(el("div", "tp-empty", TASKS ? (PANE.tab === "all" ? _("No tasks yet. Write one above and ALICE keeps doing it in the background.")
      : _("Nothing here.")) : "…"));
  }
  for (const [gid, title] of [["now", _("Important")], ["later", _("Can wait")]]) {
    const part = rows.filter((r) => r.group === gid);
    if (!part.length) continue;
    const sec = el("button", "tp-sec");
    sec.setAttribute("aria-expanded", String(!PANE.closed[gid]));
    sec.append(svg(IC.chev), document.createTextNode(title), el("small", "", "· " + part.length));
    sec.addEventListener("click", () => { PANE.closed[gid] = !PANE.closed[gid]; drawPane(); });
    const g = el("div", "tp-group");
    for (const r of part) g.appendChild(paneRow(r));
    scroll.append(sec, g);
  }
  box.appendChild(scroll);
  scroll.scrollTop = keep;
}

function paneRow(r) {
  const wrap = el("div");
  const b = el("button", "tp-row" + (PANE.open === r.key ? " open" : ""));
  const ring = el("span", "tp-ring " + r.kind);
  ring.appendChild(svg(RING[r.kind] || RING.idle));
  const txt = el("span", "tp-txt");
  const top = el("span", "tp-top");
  top.append(el("span", "tp-title", r.title || _("(untitled)")), el("span", "tp-ago", r.ago ? relTime(r.ago) : ""));
  const meta = el("span", "tp-meta");
  meta.appendChild(el("b", r.kind, r.meta[0]));
  if (r.meta[1]) meta.appendChild(document.createTextNode(" · " + r.meta[1]));
  txt.append(top, meta);
  b.append(ring, txt);
  b.addEventListener("click", () => {
    if (r.approval) { PANE.open = PANE.open === r.key ? null : r.key; drawPane(); }
    else taskLog(r.task.id);
  });
  wrap.appendChild(b);
  if (r.approval && PANE.open === r.key) wrap.appendChild(decisionCard(r.approval));
  return wrap;
}

// Duet's decision card: pick an option, then confirm; a written answer is the third way.
function decisionCard(a) {
  const card = el("div", "tp-decide");
  card.appendChild(el("b", "", a.title));
  if (a.body) card.appendChild(el("div", "tp-body", a.body));
  if (a.action) card.appendChild(el("div", "tp-body", _("Done if you approve") + ": " + a.action));
  const opts = el("div", "tp-opts");
  opts.setAttribute("role", "radiogroup");
  let choice = null;
  const send = el("button", "d-btn tp-send", _("Confirm"));
  send.disabled = true;
  for (const [id, label] of [["approve", _("Approve")], ["reject", _("Deny")]]) {
    const o = el("button", "tp-opt");
    o.setAttribute("role", "radio");
    o.setAttribute("aria-checked", "false");
    o.append(document.createTextNode(label), el("i"));
    o.addEventListener("click", () => {
      choice = id;
      for (const x of opts.children) x.setAttribute("aria-checked", String(x === o));
      send.disabled = false;
    });
    opts.appendChild(o);
  }
  const inp = el("input");
  inp.type = "text";
  inp.placeholder = _("Or write an answer…");
  inp.setAttribute("aria-label", inp.placeholder);
  inp.addEventListener("input", () => { send.disabled = !choice && !inp.value.trim(); });
  const answer = () => {
    const reply = inp.value.trim();
    const decision = reply && !choice ? "reply" : choice;
    if (!decision) return;
    card.style.opacity = ".5";
    send.disabled = true;
    taskCall("answer", { id: a.id, decision, reply }).then((r) => {
      PANE.open = null;
      taskAfter(decision === "approve" ? _("approved, ALICE is doing it") : decision === "reject" ? _("denied") : _("answer sent"))(r);
      loadTasks().then(() => drawPane());
    });
  };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") answer(); });
  send.addEventListener("click", answer);
  card.append(opts, inp, send);
  return card;
}

/* Account menu in the rail footer: the sections that don't have a row in the rail live here (Duet keeps Settings there). */
function accountMenu() {
  openMenu($("#accountBtn"), (m) => {
    menuItem(m, IC.gear, _("Settings"), "", () => goSection("settings"));
    menuItem(m, IC.term, _("System"), _("Health, core, usage, activity"), () => goSection("system"));
    menuItem(m, IC.plug, _("Connections"), _("Services and keys"), () => goSection("connect"));
    menuItem(m, IC.bolt, _("Automations"), _("Rules, scheduled tasks, notifications"), () => goSection("auto"));
    m.appendChild(el("div", "menu-sep"));
    menuItem(m, IC.keyboard, _("Shortcuts"), "", () => showSettings("keys"));
    menuItem(m, IC.search, _("Command palette"), "Ctrl K", () => { const p = $("#paletteBtn"); if (p) p.click(); });
  }, "left", false);
}

/* Dragging the rail's right edge sets its width (200–420px), remembered like Duet. */
function railResize() {
  const h = $(".rail-resize");
  if (!h) return;
  const set = (w) => document.documentElement.style.setProperty("--rail-w", Math.round(Math.max(200, Math.min(420, w))) + "px");
  try { const w = +localStorage.getItem("alice.railw"); if (w) set(w); } catch { /* yok */ }
  h.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    h.setPointerCapture(e.pointerId);
    app.classList.add("rail-drag");
    const left = $("#sidebar").getBoundingClientRect().left;
    const move = (ev) => set((ev.clientX - left) / uiZoom());
    const up = () => {
      h.removeEventListener("pointermove", move);
      app.classList.remove("rail-drag");
      try { localStorage.setItem("alice.railw", parseInt(getComputedStyle(document.documentElement).getPropertyValue("--rail-w"), 10)); } catch { /* yok */ }
    };
    h.addEventListener("pointermove", move);
    h.addEventListener("pointerup", up, { once: true });
  });
  h.addEventListener("dblclick", () => { set(288); try { localStorage.removeItem("alice.railw"); } catch { /* yok */ } });
}

$("#accountBtn").addEventListener("click", accountMenu);
// ALICE Live (#1538): the bar that lets ALICE use the computer, in its own window on top of everything
$("#liveBtn").addEventListener("click", () => api("/api/live/open", {}));
$("#tasksBtn").addEventListener("click", () => paneOpen(!app.classList.contains("tasks-open")));
railResize();
// Open by default on a wide window, like Duet; the choice is remembered.
(() => {
  let saved = null;
  try { saved = localStorage.getItem("alice.pane"); } catch { /* yok */ }
  if (saved === "1" || (saved === null && window.innerWidth >= 1280)) paneOpen(true);
})();
// Keep the pane in step with the Tasks page's data.
const _drawTasks = drawTasks;
drawTasks = function () { _drawTasks(); drawPane(); };  // eslint-disable-line no-func-assign
const _taskBadge = taskBadge;
taskBadge = function () { _taskBadge(); drawPane(); };  // eslint-disable-line no-func-assign
