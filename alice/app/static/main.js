"use strict";

/* ALICE — server events and startup.
   Plain (non-module) scripts: they all share one scope and load in index.html's order
   (i18n.js → app.js → projects.js → ui.js → main.js). Code that runs at load time uses only earlier files. */

/* ===================================================================== events */
const handlers = {
  status: applyStatus,
  // /clear from another page (the phone) emptied the chat in front: this page empties it too.
  cleared: () => { clearChat(); loadSessions(); refreshChanges(); },
  team: onTeamEvent,
  team_live: onTeamLive,
  project_note: onProjectNote,
  subagent: onSubagentEvent,
  user: (ev) => { addUser(ev.text, ev.mi, ev.images); if (ev.rid) wvMarkReceipt(ev.rid, ev.receipt, ev.text); },
  // a message sent while ALICE works: queued, delivered, read or not delivered (#1397)
  receipt: (ev) => wvMarkReceipt(ev.mid, ev.state),
  report: (ev) => addReport(ev),
  btw: (ev) => addBtw(ev),
  // a message written while ALICE works is answered at once; the work goes on
  reply: (ev) => addAiStatic(ev.text),
  reaction: (ev) => showReactions(userRowFor(ev), ev.emojis),
  suggest: (ev) => showSuggest(ev.items),
  busy: (ev) => { S.status.busy = ev.value; setBusy(ev.value); if (ev.value) showSuggest([]); else loadSessions(); },
  stream_start: () => { if (!S.cur) showWorking(_("Thinking")); },
  thinking: (ev) => onThinking(ev.text),
  delta: (ev) => onDelta(ev.text),
  stream_reset: () => { if (S.cur) { S.cur.text = ""; S.cur.prose.replaceChildren(); } },
  stream_end: (ev) => { onStreamEnd(ev.text, ev.source); if (S.busy) showWorking(_("Working")); },
  tool_start: (ev) => {
    toolRow(ev.id, ev.name, ev.summary, true);
    // While the agent works on the web, the built-in browser panel opens by itself (can be turned off in Settings).
    if ((ev.name === "browser" || ev.name === "preview") && PREFS.autoBrowser !== false
        && !(PREFS.panel && PREFS.tab === "browser")) openPanel("browser");
  },
  tool_end: (ev) => {
    const t = S.tools.get(ev.id) || toolRow(ev.id, ev.name, "", true);
    // If we were at the bottom before the result (diff, plan card) was added, stay at the bottom after it too.
    const stick = nearBottom();
    finishTool(t, ev, true);
    if (S.busy) showWorking(_("Working"));
    toBottom(stick);
  },
  update: renderUpdate,
  rest: () => aliceRestSoon(),
  permission: onPermission,
  permission_done: onPermissionDone,
  ask_choice: onChoice,
  ask_choice_done: onChoiceDone,
  // The server says how a note reads (#1120), so the colour does not depend on the interface language.
  info: (ev) => addNote(ev.text, ev.level === "err" || ev.level === "warn" ? ev.level : ""),
  route: (ev) => {
    const m = ev.text.match(/^brain -> (.+)$/);
    if (m) { applyStatus({ model: m[1] }); return; }
    // Model switches and provider errors: show which model was skipped and why.
    if (!/^(fast|vision) -> /.test(ev.text)) addNote(ev.text, ev.level === "warn" ? "warn" : "");
  },
};
// Always keep the working indicator at the bottom.
const keepWorkingLast = () => { if (S.working && S.working !== list.lastElementChild) list.appendChild(S.working); };
new MutationObserver(() => { keepWorkingLast(); updateJump(); }).observe(list, { childList: true });

// When new content arrives while scrolled up, the "scroll to bottom" button appears.
function updateJump() { $("#jump").hidden = app.classList.contains("empty") || nearBottom(); }
scroller.addEventListener("scroll", updateJump, { passive: true });
$("#jump").addEventListener("click", () => { scroller.scrollTo({ top: scroller.scrollHeight, behavior: "smooth" }); });

// When the server closes (while the core restarts), say so instead of silently freezing.
function setOnline(v) {
  if (S.online === v) return;
  S.online = v;
  clearTimeout(setOnline._t);
  if (v) { $("#conn").hidden = true; return; }
  // Don't blink on short drops (sleep, network).
  setOnline._t = setTimeout(() => { if (!S.online) $("#conn").hidden = false; }, 1500);
}

/* On the web ALICE is on the server, in a place of her own that is made ready when her person comes: the first answer can
   take a moment, and there may be no room for one more. The bar over the message box says which, and the page asks again. */
const connText = _("lost the connection to ALICE, reconnecting…");
function sayConn(text) {
  clearTimeout(setOnline._t);
  $("#conn").textContent = text || connText;
  $("#conn").hidden = !text;
}
async function aliceUp() {
  const slow = setTimeout(() => sayConn(_("Your ALICE is starting…")), 800);
  for (;;) {
    const r = await refreshStatus();
    if (r && r.version) break;
    clearTimeout(slow);
    sayConn((r && r.error) || _("Your ALICE is starting…"));
    await new Promise((ok) => setTimeout(ok, 5000));
  }
  clearTimeout(slow);
  sayConn("");
}
// The events stopped for good: signed out (this leads to the sign-in page), no room, or no way through?
async function aliceLost() {
  const r = await api("/api/hello");
  if (!S.online && r && r.ok === false && r.error) sayConn(r.error);
}

let connectedOnce = false;
function connect() {
  const chat = ALICE_WEB ? chatShown : "";
  const es = new EventSource(aliceKeyed("/api/events" + (chat ? "?sid=" + encodeURIComponent(chat) : ""), TOKEN));
  es.onopen = () => {
    if (ALICE_WEB) $("#conn").textContent = connText;
    setOnline(true);
    if (connectedOnce) {
      loadHistory().then(() => { if (S.busy) showWorking(_("Working")); });
      loadSessions();
      loadProjects();
      if (S.proj) refreshProject();
    }
    connectedOnce = true;
  };
  es.onerror = () => {
    setOnline(false);
    // The browser retries by itself; if the connection closed for good, we retry.
    if (es.readyState === EventSource.CLOSED) { es.close(); if (ALICE_WEB) aliceLost(); setTimeout(connect, 3000); }
  };
  es.onmessage = (m) => {
    let ev;
    try { ev = JSON.parse(m.data); } catch { return; }
    // A cloud chat is in front (cloud.js): the PC's chats are all in the background, and its state isn't the page's.
    if (typeof isCloud === "function" && isCloud()) {
      if (ev.type === "update") return renderUpdate(ev);
      if (ev.sid) onBackground(ev);
      return;
    }
    if (ev.type === "chat_deleted") {  // what is written on in it would not be kept
      if (ev.id !== S.status.session) return void loadSessions();
      return void leaveDeleted(ev.id).then((ok) => { if (ok) toast(_("That chat was deleted, so this is a new one")); });
    }
    // Events of a chat running in the background aren't drawn into the chat in front; it is only notified.
    if (ev.sid && S.status.session && ev.sid !== S.status.session) return onBackground(ev);
    // On the web another tab may have opened another chat: what comes without a chat is about that one, not this tab's.
    if (ALICE_WEB && ev.type === "status" && ev.session !== S.status.session) return otherTab();
    if (ALICE_WEB && ev.type === "route" && !S.busy) return;
    const h = handlers[ev.type];
    if (h) h(ev);
  };
}

function otherTab() {
  clearTimeout(otherTab._t);
  otherTab._t = setTimeout(refreshStatus, 300);
}
function sessionTitle(id) {
  const s = (S.sessions || []).find((x) => x.id === id);
  return s && s.title ? `“${s.title.slice(0, 40)}”` : _("A background chat");
}
function onBackground(ev) {
  if (ev.type === "busy") {
    if (!ev.value) toast(_("{chat} finished", { chat: sessionTitle(ev.sid) }));
    refreshStatus();
    loadSessions();
  } else if (ev.type === "permission" || ev.type === "ask_choice") {
    toast(_("{chat} is waiting for your approval; you'll see it when you switch to it", { chat: sessionTitle(ev.sid) }));
    refreshStatus();
  }
}

(async function boot() {
  greet();
  if (ALICE_WEB) await aliceUp(); else await refreshStatus();
  await loadHistory();
  if (ALICE_WEB && !list.childElementCount) {  // the tab's chat is empty or deleted: the one that was open last
    showsChat("");
    await refreshStatus();
    await loadHistory();
  }
  connect();
  if (PREFS.theme !== "system") api("/api/live/theme", { theme: PREFS.theme });  // the bar follows it
  loadSessions();
  const setup = maybeWizard();  // first start after the installer: language, a model, optional features
  await loadProjects();
  // Address from the phone or a link: #projects (open the list) or #p=<id> (open the project)
  const h = location.hash;
  if (h.startsWith("#p=")) openProject(decodeURIComponent(h.slice(3)));
  else if (h === "#projects") {
    if (window.innerWidth <= 760) $("#app").classList.add("side-open");
    const first = (S.projects || []).find((p) => p.status !== "done") || (S.projects || [])[0];
    if (first) openProject(first.id);
  }
  const cmds = await api("/api/commands");
  S.commands = Array.isArray(cmds) ? cmds : [];
  autosize();
  input.focus();
  refreshChanges();
  if (PREFS.panel) openPanel();
  // If SSE drops briefly the turn-done event can be missed and the UI stays on "Working" forever.
  // Always reconcile the state with the server; even while busy this is only a light GET.
  setInterval(refreshStatus, 10000);
  const clock = () => {
    const m = Math.floor((Date.now() - S.started) / 60000);
    $("#stClock").textContent = m < 60 ? _("{m} min", { m }) : _("{h} h {m} min", { h: Math.floor(m / 60), m: m % 60 });
  };
  clock();
  setInterval(clock, 30000);
  // A computer that joined its account before there was the one question (settings-cloud.js): asked at a quiet start, not
  // over the setup or another window. Then the Cloud and phone page asks it, or the next start.
  await setup;
  const wizard = $("#wizard");
  if ((!wizard || wizard.hidden) && $("#setLayer").hidden) sxAsk();
})();

/* "While you were away": if the window was hidden for over 20 minutes, summarize where the chat in front stands. */
(() => {
  let hiddenAt = 0;
  document.addEventListener("visibilitychange", async () => {
    if (document.hidden) { hiddenAt = Date.now(); return; }
    if (!hiddenAt || Date.now() - hiddenAt < 20 * 60 * 1000 || S.busy) return;
    hiddenAt = 0;
    if (isCloud()) return;  // the computer would sum up its own chat
    const asked = chatKey();
    const r = await api("/api/recap").catch(() => null);
    if (!r || !r.text || asked !== chatKey()) return;
    const card = el("div", "btw-card recap");
    card.append(el("div", "btw-q", _("While you were away")), el("div", "btw-a", r.text));
    add(card);
    toBottom(true);
  });
})();

/* Next-message suggestions: at most two buttons when a turn ends. A click puts it in the box (edit it before sending);
   they disappear when you start typing or a new turn starts. */
function showSuggest(items) {
  let box = document.getElementById("turnSuggest");
  if (!box) {
    box = el("div", "suggest");
    box.id = "turnSuggest";
    const wrap = document.getElementById("composerWrap");
    wrap.insertBefore(box, document.getElementById("composer"));
    document.getElementById("input").addEventListener("input", () => { if (box.childElementCount) box.replaceChildren(); });
  }
  box.replaceChildren();
  for (const t of items || []) {
    const b = el("button", "sg", t);
    b.addEventListener("click", () => {
      const inp = document.getElementById("input");
      inp.value = t;
      inp.focus();
      inp.dispatchEvent(new Event("input", { bubbles: true }));
      box.replaceChildren();
    });
    box.appendChild(b);
  }
}

/* Reply notification (#1018): tell the computer whether this window is in front, so a reply you are watching sends no
   notification. Repeated while in front; a window that closes without saying so counts as gone after 75 s. */
(() => {
  const page = "d" + Math.random().toString(36).slice(2, 10);
  const front = () => !document.hidden && document.hasFocus();
  const tell = () => { api("/api/focus", { page, client: "desktop", focused: front() }); };
  window.addEventListener("focus", tell);
  window.addEventListener("blur", tell);
  document.addEventListener("visibilitychange", tell);
  setInterval(() => { if (front()) tell(); }, 30000);
  tell();
})();
