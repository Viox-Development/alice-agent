"use strict";

/* The desktop page's side parts: the rows of Focus (approvals and scheduled tasks, from tasks.js; lumiere.js adds the rest
   and draws them), the card that answers an approval, the account menu under the rail, and the rail's width. */

const PANE = { tab: "all", closed: {} };

// The answer to loadTasks() can be here before lumiere.js, which draws the pane, has run: then once all scripts have.
function paneDraw() {
  if (typeof drawPane === "function") drawPane();
  else document.addEventListener("DOMContentLoaded", () => drawPane(), { once: true });
}
function paneOpen(open) {
  app.classList.toggle("tasks-open", open);
  try { localStorage.setItem("alice.pane", open ? "1" : "0"); } catch { /* yok */ }
  if (open) { if (TASKS) paneDraw(); else loadTasks().then(paneDraw); }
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

// An approval's card: pick an option, then confirm; a written answer is the third way.
function decisionCard(a) {
  const card = el("div", "tp-decide");
  card.appendChild(el("b", "", a.title));
  if (a.body) card.appendChild(el("div", "tp-body", a.body));
  if (a.action) card.appendChild(el("div", "tp-body", _("Done if you approve") + ": " + a.action));
  const opts = el("div", "tp-opts");
  opts.setAttribute("role", "radiogroup");
  let choice = null;
  const send = el("button", "btn primary tp-send", _("Confirm"));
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
      taskAfter(decision === "approve" ? _("approved, ALICE is doing it") : decision === "reject" ? _("denied") : _("answer sent"))(r);
      loadTasks().then(() => drawPane());
    });
  };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") answer(); });
  send.addEventListener("click", answer);
  card.append(opts, inp, send);
  return card;
}

/* Account menu in the rail footer: the sections that don't have a row in the rail live here. */
function accountMenu() {
  openMenu($("#accountBtn"), (m) => {
    menuItem(m, IC.gear, _("Settings"), "", () => goSection("settings"));
    menuItem(m, IC.term, _("System"), _("Health, core, usage, activity"), () => goSection("system"));
    menuItem(m, IC.plug, _("Connections"), _("Services and keys"), () => goSection("connect"));
    menuItem(m, IC.bolt, _("Automations"), _("Rules, scheduled tasks, notifications"), () => goSection("auto"));
    m.appendChild(el("div", "menu-sep"));
    menuItem(m, IC.keyboard, _("Shortcuts"), "", () => showSettings("keys"));
    menuItem(m, IC.search, _("Command palette"), "Ctrl K", () => { const p = $("#paletteBtn"); if (p) p.click(); });
    if (ALICE_WEB) {
      m.appendChild(el("div", "menu-sep"));
      menuItem(m, AT_ICONS["log-out"], _("Sign out"), _("Of this browser"), webSignOut);
    }
  }, "left", false);
}

/* Dragging the rail's right edge sets its width (200–420px), kept for the next start. */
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
    const move = (ev) => set(ev.clientX - left);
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
if (!ALICE_WEB) $("#liveBtn").addEventListener("click", () => api("/api/live/open", {}));
else {  // what it needs, in place of the bar; its key works on a computer only
  $("#liveBtn").addEventListener("click", () => openMenu($("#liveBtn"), (m) => m.appendChild(needsPc("screen")), "left", false));
  for (const name of ["title", "aria-label"]) $("#liveBtn").setAttribute(name, _("ALICE Live: let ALICE use the computer"));
  $("#liveBtn").setAttribute("aria-haspopup", "true");
}
$("#tasksBtn").addEventListener("click", () => paneOpen(!app.classList.contains("tasks-open")));
railResize();
// Open by default on a wide window; the choice is remembered.
(() => {
  let saved = null;
  try { saved = localStorage.getItem("alice.pane"); } catch { /* yok */ }
  if (saved === "1" || (saved === null && window.innerWidth >= 1280)) paneOpen(true);
})();
// Keep the pane in step with the Tasks page's data.
const _drawTasks = drawTasks;
drawTasks = function () { _drawTasks(); paneDraw(); };  // eslint-disable-line no-func-assign
const _taskBadge = taskBadge;
taskBadge = function () { _taskBadge(); paneDraw(); };  // eslint-disable-line no-func-assign
