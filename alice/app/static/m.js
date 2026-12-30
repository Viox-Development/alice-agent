"use strict";
/* ALICE phone app: Chat, Projects, Computer, Notifications, More.
   The same server and APIs as the desktop, reached through window.AliceBackend (backend.js): served by the computer, or
   bundled in the Android app and talking to the computer's /api/v1 (#1214). The app provides the phone's speech
   recognition, vibration and notifications through window.AliceNative; the page also works in a browser without it. */

const TOKEN = AliceBackend.token;
const NATIVE = window.AliceNative || null;
/* Page errors are written on the computer (~/.alice/phone-errors.log), to find errors that don't show on the phone. */
function reportError(text) {
  try {
    AliceBackend.fetch("/api/client_error", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: String(text).slice(0, 1500) + " | " + navigator.userAgent.slice(0, 120) }) }).catch(() => {});
  } catch (e) { /* yok */ }
}
window.addEventListener("error", (e) => reportError("error: " + e.message + " @" + e.filename + ":" + e.lineno + ":" + e.colno));
window.addEventListener("unhandledrejection", (e) => reportError("promise: " + ((e.reason && (e.reason.stack || e.reason.message)) || e.reason)));
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

const S = {
  sid: (() => { try { return localStorage.getItem(AliceBackend.sidKey || "alice.sid") || ""; } catch (e) { return ""; } })(),
  tab: "chat", status: {}, sessions: [], busy: false, pending: new Map(), online: true,
  remote: null, projects: [], images: [], files: [], cur: null, steps: null, lastSeenEvent: 0,
  taskAsks: [], stream: true, echoes: [],
};

/* ================================================================== helpers */
async function api(path, body) {
  [path, body] = forChat(path, body, S.sid);  // on the web: the chat this page shows (place.js)
  // X-Alice-Client: ALICE is told a message came from the phone (the user is not at the computer).
  const opts = { headers: { "X-Alice-Client": "phone" } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const offline = () => ({ ok: false, unreachable: true,
    error: ALICE_WEB ? AliceBackend.trouble || _("ALICE can't be reached right now")
      : AliceBackend.bundled && body !== undefined ? _("Not connected to the PC: not sent") : _("could not reach the computer") });
  try {
    const r = await AliceBackend.fetch(path, opts);
    webStarted();
    // 502/503/504: the backend (the PC through the relay, or the cloud) can't be reached; a send waits in the outbox
    const down = r.status === 502 || r.status === 503 || r.status === 504;
    setOnline(!down && !r.headers.get("X-Alice-Cached"));  // the phone's own copy: the computer is not reachable
    if (down && body !== undefined) return offline();
    return await r.json();
  } catch (e) {
    webStarted();
    setOnline(false);
    return offline();
  }
}
/* On the web a person's ALICE sleeps while nobody uses her, and the first answer waits until she is up: the line at the
   top says so when it takes longer than a moment. */
let waking = 0;
function webStarting() {
  if (ALICE_WEB && !waking) waking = setTimeout(() => { waking = -1; showOffline(true); }, 2000);
}
function webStarted() {
  if (!waking) return;
  const shown = waking === -1;
  clearTimeout(waking);
  waking = 0;
  if (shown) showOffline(!S.online);
}
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}
const P = {
  chat: '<path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v8a2.5 2.5 0 0 1-2.5 2.5H10l-4 3v-3a2 2 0 0 1-2-2z"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', up: '<path d="M12 19V5M6 11l6-6 6 6"/>', hist: '<path d="M4 6h16M4 12h10M4 18h7"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>', check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  out: '<path d="M9 20H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h3"/><path d="M15 16l4-4-4-4M19 12H9"/>',
  chev: '<path d="M9 6l6 6-6 6"/>', back: '<path d="M15 5l-7 7 7 7"/>', stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  cloud: '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>',
  phone: '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/>',
  bolt: '<path d="M13 3L5 13h6l-1 8 8-10h-6z"/>', shield: '<path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z"/>',
  brain: '<path d="M9 4a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 6 1V5a2 2 0 0 0-3-1zM15 4a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-6 1"/>',
  type: '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 10h.01M11 10h.01M15 10h.01M8 14h8"/>',
  expand: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>', play: '<path d="M8 5v14l11-7z"/>', pause: '<path d="M7 5h3v14H7zM14 5h3v14h-3z"/>',
  skipb: '<path d="M19 6L9 12l10 6zM6 6v12"/>', skipf: '<path d="M5 6l10 6-10 6zM18 6v12"/>',
  moon: '<path d="M20 14A8 8 0 1 1 10 4a6 6 0 0 0 10 10z"/>', note: '<path d="M6 4h9l4 4v12H6z"/><path d="M14 4v5h5M9 13h7M9 17h5"/>',
  heart: '<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/>',
  dl: '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3"/>', wifi: '<path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0"/><circle cx="12" cy="19" r="1"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
  img: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
  trash: '<path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/>', pin: '<path d="M9 4h6l-1 5 3 3v2H7v-2l3-3zM12 14v6"/>',
};
function svg(name, cls) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  if (cls) s.setAttribute("class", cls);
  s.innerHTML = P[name] || name;
  return s;
}
function btn(cls, label, onClick, icon) {
  const b = el("button", cls);
  if (icon) b.appendChild(svg(icon));
  if (label != null) b.appendChild(document.createTextNode(label));
  if (onClick) b.addEventListener("click", (e) => { haptic(); onClick(e); });
  return b;
}
function iconBtn(icon, label, onClick, cls) {
  const b = el("button", "ib" + (cls ? " " + cls : ""));
  b.setAttribute("aria-label", label);
  b.title = label;
  b.appendChild(svg(icon));
  if (onClick) b.addEventListener("click", (e) => { haptic(); onClick(e); });
  return b;
}
function haptic(ms) {
  try { if (NATIVE && NATIVE.vibrate) NATIVE.vibrate(ms || 8); else if (navigator.vibrate) navigator.vibrate(ms || 8); } catch (e) { /* yok */ }
}
let toastTimer = null;
// act: {label, run} puts one button on the toast, like the computer's (Undo after a delete, #1151); it stays a
// little longer so there is time to press it
function toast(text, act) {
  const t = $("#toast");
  t.textContent = text;
  if (act && act.label) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "toast-act";
    b.textContent = act.label;
    b.addEventListener("click", () => { t.hidden = true; clearTimeout(toastTimer); act.run(); });
    t.append(" ", b);
  }
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, act ? 6000 : 2600);
}
function rel(ts) {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 45) return _("now");
  if (s < 3600) return _("{n} min", { n: Math.round(s / 60) });
  if (s < 86400) return _("{n} h", { n: Math.round(s / 3600) });
  return new Date(ts * 1000).toLocaleDateString(ALICE_LOCALE, { day: "numeric", month: "short" });
}
const hhmm = (ts) => new Date(ts * 1000).toLocaleTimeString(ALICE_LOCALE, { hour: "2-digit", minute: "2-digit" });
const md = mdHtml;  // md.js
const shortModel = (ref) => (ref ? ref.split(":").slice(1).join(":") || ref : _("no model"));
const COLORS = ["#2f6bff", "#c2410c", "#15803d", "#7c3aed", "#a16207", "#be123c", "#0e7490", "#4d7c0f"];
const colorOf = (name) => COLORS[[...String(name)].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % COLORS.length];
function setOnline(v) {
  if (S.online === v) return;
  S.online = v;
  clearTimeout(setOnline._t);
  if (v) { showOffline(!S.stream && !!setStream.shown); return; }
  setOnline._t = setTimeout(() => { if (!S.online) showOffline(true); }, 1500);
}
/* Whether the event stream brings anything is a question of its own: every request that was answered used to say
   "online" over a stream that had been dead for minutes. */
function setStream(v) {
  if (S.stream === v) return;
  S.stream = v;
  clearTimeout(setStream._t);
  setStream.shown = false;
  if (v) { showOffline(!S.online); return; }
  setStream._t = setTimeout(() => { setStream.shown = true; if (!S.stream) showOffline(true); }, 4000);
}
// The line takes its own room at the top: the page moves down under it, or it would cover the header's buttons.
function showOffline(on) {
  const bar = $("#offline");
  if (showOffline.own === undefined) showOffline.own = bar.textContent;  // whose place this is: the computer, or the cloud
  if (S.online && !S.stream && waking !== -1) bar.textContent = _("Live updates stopped, connecting again…");
  else if (ALICE_WEB) bar.textContent = waking === -1 ? _("Starting your ALICE…") : AliceBackend.trouble || _("Can't reach ALICE, retrying…");
  else bar.textContent = showOffline.own;
  bar.hidden = !on;
  document.body.classList.toggle("is-offline", on);
  if (on) document.body.style.setProperty("--offline-h", Math.ceil(bar.getBoundingClientRect().bottom + 4) + "px");
}

/* ================================================================== alt sayfa (sheet) */
let sheetClose = null;
// shown, and not on its way out (atLeave keeps it on screen for a moment after it was closed)
const isShown = (n) => !n.hidden && !n.classList.contains("is-leaving");
// the scrim fades and the card rises from the bottom (atelier.css .at-scrim/.at-sheet); closing plays them back out
$("#sheet").classList.add("at-scrim");
$("#sheet .sheet-card").classList.add("at-sheet");
function openSheet(build) {
  const sh = $("#sheet"), card = $(".sheet-card", sh);
  atStay(sh);  // opened again while the last one was still on its way out
  card.replaceChildren();
  card.classList.remove("is-kept");
  build(card);
  sh.hidden = false;
  return new Promise((resolve) => { sheetClose = resolve; });
}
/* What is typed into a page that is drawn again by itself (a team, an agent, what waits) is still there afterwards. */
const TYPED = {};
function keepTyped(inp, key) {
  if (TYPED[key]) inp.value = TYPED[key];
  inp.addEventListener("input", () => { TYPED[key] = inp.value; });
  return inp;
}
const typingIn = (box) => { const a = document.activeElement; return !!a && /^(INPUT|TEXTAREA)$/.test(a.tagName) && box.contains(a); };
// A sheet with a form of its own (is-kept, web-files.js) is closed by its buttons: a tap beside it or Back would lose the text.
const sheetKept = () => $("#sheet .sheet-card").classList.contains("is-kept");
function closeSheet(v) {
  const sh = $("#sheet");
  // the answer goes back at once; only the picture lingers for its way out (unless another sheet opened meanwhile)
  atLeave(sh, () => { sh.hidden = true; });
  const f = sheetClose;
  sheetClose = null;
  if (typeof onSheetClosed === "function") onSheetClosed();
  if (f) f(v);
}
let onSheetClosed = null;
$("#sheet").addEventListener("click", (e) => { if (e.target.id === "sheet" && !sheetKept()) closeSheet(null); });
function confirmSheet(title, text, okLabel, danger) {
  return openSheet((c) => {
    c.append(el("h3", "", title));
    if (text) c.appendChild(el("p", "sub", text));
    const row = el("div", "btns");
    row.append(btn("btn", _("Cancel"), () => closeSheet(false)), btn("btn " + (danger ? "d" : "p"), okLabel || _("Yes"), () => closeSheet(true)));
    c.appendChild(row);
  });
}
function pickSheet(title, sub, options, current) {
  return openSheet((c) => {
    c.append(el("h3", "", title));
    if (sub) c.appendChild(el("p", "sub", sub));
    for (const [value, label, hint, dim] of options) {
      const o = el("button", "opt" + (dim ? " dim" : ""));
      const l = el("span", "l");
      l.append(el("b", "", label));
      if (hint) l.appendChild(el("small", "", hint));
      o.appendChild(l);
      if (value === current) o.appendChild(svg("check", "ck"));
      o.addEventListener("click", () => { haptic(); closeSheet(value); });
      c.appendChild(o);
    }
  });
}

/* ================================================================== tabs and the page stack */
const STACK = { chat: [], proj: [], pc: [], bell: [], more: [] };
function show(tab) {
  if (!Object.prototype.hasOwnProperty.call(RENDER, tab)) tab = "chat"; // unknown or stored tab name: never call arbitrary keys
  if (S.tab === tab && STACK[tab].length) { popAll(tab); return; }
  S.tab = tab;
  $$("#views .view").forEach((v) => { v.hidden = v.dataset.tab !== tab; });
  try { localStorage.setItem("alice-tab", tab); } catch (e) { /* private window */ }
  const draw = new Map(Object.entries(RENDER)).get(tab);  // its own pages only, nothing inherited
  if (typeof draw === "function") draw();
}
// Opens a detail page over a tab (project, agent, automations...). The Android back key and "‹" close it.
function push(tab, title, build, backLabel) {
  const v = $("#v-" + tab);
  const pg = el("div", "page push");
  const hd = el("div", "hd");
  const back = el("button", "back");
  back.append(svg("back"), document.createTextNode(backLabel || _("Back")));
  back.addEventListener("click", () => { haptic(); pop(tab); });
  hd.append(back, el("span", "grow"));
  const h = el("div", "hd");
  h.style.paddingTop = "0";
  const h1 = el("h1", "", title);
  h.appendChild(h1);
  const body = el("div", "scroll");
  pg.append(hd, h, body);
  v.appendChild(pg);
  const entry = { pg, body, hd, refresh: null };
  STACK[tab].push(entry);
  history.pushState({ alice: tab }, "");
  build(body, entry, hd);
  // the page slides in (m.css .page.push) and what it holds follows, part after part
  body.classList.add("at-stagger");
  atEnter(body);
  return entry;
}
function pop(tab) {
  const e = STACK[tab].pop();
  if (e) { const pg = e.pg; atLeave(pg, () => pg.remove()); if (e.onClose) e.onClose(); }
  const top = STACK[tab][STACK[tab].length - 1];
  if (top && top.refresh) top.refresh();
  else if (!top) RENDER[tab]();
}
function popAll(tab) { while (STACK[tab].length) pop(tab); }
window.addEventListener("popstate", () => {
  if (isShown($("#sheet"))) {
    if (!sheetKept()) closeSheet(null);
    history.pushState({}, "");
    return;
  }
  if (isShown($("#viewer"))) { closeViewer(); return; }
  if (overPage) { overPage(); return; }
  if (STACK[S.tab].length) pop(S.tab);
});
/* A picture or a file over the page (dm.js, dm-create.js): the phone's Back closes it first, not the page under it. shut
   is its own way to close; what this returns is called when it has closed. */
let overPage = null;
function openOver(shut) {
  const before = window.aliceBack;
  overPage = shut;
  window.aliceBack = () => { shut(); return true; };
  if (!NATIVE) history.pushState({ over: 1 }, "");  // the app has its own back key (aliceBack)
  return () => { if (overPage === shut) { overPage = null; window.aliceBack = before; } };
}
// The Android app sends the back key here: if this returns true, the app doesn't close.
window.aliceBack = () => {
  if (CALL) {  // during a call the back key doesn't leave the call
    if (isShown($("#sheet"))) closeSheet(null); else toast(_("Press Hang up to end the call"));
    return true;
  }
  if (isShown($("#sheet"))) { if (!sheetKept()) closeSheet(null); return true; }
  if (isShown($("#viewer"))) { closeViewer(); return true; }
  if (STACK[S.tab].length) { pop(S.tab); return true; }
  if (S.tab !== "chat") { show("chat"); return true; }
  return false;
};

/* Draw the streaming reply. Each draw runs marked and DOMPurify over the whole reply so far, so drawing on every delta
   cost O(length) per word and fell behind on a phone (a 6,000-character answer: 1,500 draws). requestAnimationFrame
   folds the deltas of one frame into one draw; dm.js wraps this to fade the new words in. */
function renderCur(c) {
  c.raf = 0;
  if (S.cur !== c) return;
  c.el.innerHTML = md(c.text);
  stick();
}

/* Safari's keyboard on a phone lies over the page and pushes it up, where other browsers make the page shorter
   (interactive-widget in m.html): the page gets the height that is left (dm.css --dm-vh) and stays where it is. */
(function safariKeyboard() {
  const vv = window.visualViewport;
  if (NATIVE || !vv || !window.CSS || !CSS.supports("-webkit-touch-callout", "none")) return;
  const fit = () => {
    const open = vv.scale === 1 && window.innerHeight - vv.height > 120, root = document.documentElement;
    if (!open) { root.style.removeProperty("--dm-vh"); return; }
    const h = Math.round(vv.height) + "px";
    if (root.style.getPropertyValue("--dm-vh") !== h) { root.style.setProperty("--dm-vh", h); stick(); }
    window.scrollTo(0, 0);
  };
  vv.addEventListener("resize", fit);
  vv.addEventListener("scroll", fit);
})();

/* A link in an answer, a note or a task opens beside ALICE, never in her place; "#" leads nowhere and would count as a
   step back. The Android app opens outside addresses itself (MainActivity). */
document.addEventListener("click", (e) => {
  const a = !NATIVE && !e.defaultPrevented && e.target.closest ? e.target.closest("a[href]") : null;
  const href = a ? a.getAttribute("href") : "";
  if (href.startsWith("#")) e.preventDefault();
  else if (a && !a.target && !a.hasAttribute("download") && !/^(mailto|tel|sms):/i.test(href)) {
    a.target = "_blank";
    a.rel = "noopener noreferrer";
  }
});

/* ================================================================== olaylar */
const handlers = {
  // A status about another chat (the computer's front chat) must not paint its model and mode on this chat's pills
  // (#1207, #1213): it only says something changed, so the phone asks for its own chat's.
  status: (ev) => (S.sid && ev.session && ev.session !== S.sid ? refreshOwnState() : applyStatus(ev)),
  // /clear on another page (the computer) emptied the chat open here: empty it too.
  cleared: (ev) => { if (ev.sid && ev.sid === S.sid) showCleared(); loadSessions(); },
  user: (ev) => { if (S.chatBuilt) { if (!echoIsHere(ev)) addUser(ev.text, ev.images); if (ev.rid) wvMarkReceipt(ev.rid, ev.receipt, ev.text); } },
  // a message sent while ALICE works: queued, delivered, read or not delivered (#1397)
  receipt: (ev) => { if (S.chatBuilt) wvMarkReceipt(ev.mid, ev.state); },
  busy: (ev) => { S.busy = !!ev.value; updateComposer(); if (!S.busy) { finishSteps(); loadSessions(); } else showTyping(true); },
  stream_start: () => { S.cur = null; },
  // The reply's first words are drawn at once; after that, many deltas share one draw per frame (renderCur).
  delta: (ev) => {
    if (!S.chatBuilt) return;
    showTyping(false);
    closeSteps();
    let fresh = !S.cur;
    if (fresh) S.cur = { el: addNode(el("div", "a cursor")), text: "", raf: 0 };
    // the open chat was drawn again from its history (a reconnect, #1294): the reply so far goes back at the end
    else if (S.cur.el.isConnected === false) { S.cur.el = addNode(el("div", "a cursor")); fresh = true; }
    const c = S.cur;
    c.text += ev.text;
    if (fresh) renderCur(c);
    else if (!c.raf) c.raf = requestAnimationFrame(() => renderCur(c));
  },
  stream_reset: () => { if (S.cur) { cancelAnimationFrame(S.cur.raf); S.cur.el.remove(); S.cur = null; } },
  stream_end: (ev) => {
    if (!S.chatBuilt) return;
    showTyping(false);
    if (!S.cur && ev.text) S.cur = { el: addNode(el("div", "a")), text: ev.text };
    if (S.cur) { cancelAnimationFrame(S.cur.raf); S.cur.el.classList.remove("cursor"); S.cur.el.innerHTML = md(ev.text || S.cur.text); }
    S.cur = null;
    if (S.busy) showTyping(true);
    stick();
  },
  tool_start: (ev) => { if (S.chatBuilt) { showTyping(false); stepStart(ev.id, ev.name, ev.summary); } },
  tool_end: (ev) => { if (S.chatBuilt) { stepEnd(ev.id, ev.name, ev.is_error, ev.text); if (S.busy) showTyping(true); } },
  // a message written while ALICE works is answered at once; the work goes on
  reply: (ev) => { if (S.chatBuilt && ev.text) { closeSteps(); addNode(el("div", "a")).innerHTML = md(ev.text); if (S.busy) showTyping(true); stick(); } },
  reaction: (ev) => { if (S.chatBuilt) showReactions(userRowFor(ev.text), ev.emojis); },
  permission: (ev) => addPending(ev, "permission"),
  permission_done: (ev) => dropPending(ev.id),
  ask_choice: (ev) => addPending(ev, "choice"),
  ask_choice_done: (ev) => dropPending(ev.id),
  // The server says how a note reads (#1120): the phone keeps the ones that failed or stopped, whatever the language.
  info: (ev) => { if (S.chatBuilt && (ev.level === "err" || ev.level === "warn")) addNode(el("div", "note " + ev.level, ev.text)); },
  btw: (ev) => {  // a side question: its answer comes beside the work
    if (!S.chatBuilt) return;
    if (!ev.pending) for (const n of $$("#msgs .note.btw")) if (n.dataset.q === ev.q) n.remove();
    const n = el("div", "note btw", ev.pending ? ev.q + " …" : ev.q + "\n" + (ev.a || ""));
    n.dataset.q = ev.q;
    addNode(n);
  },
  project_note: () => loadProjects(),
  team: () => loadProjects(),
  workflow: (ev) => onWorkflow(ev),
  call: (ev) => incomingCall(ev),
  call_state: (ev) => callState(ev),
  call_audio: (ev) => callAudio(ev),
  call_turn_done: (ev) => callTurnDone(ev),
  call_end: (ev) => callEnded(ev),
  call_pcm: (ev) => callPcm(ev),
  call_pcm_clear: (ev) => {
    if (!CALL || ev.id !== CALL.id) return;
    if (CALL.live) liveClear(CALL);
    else if (CALL.mode !== "listening") bargeIn();
  },
  call_mic_missing: (ev) => { if (CALL && ev.id === CALL.id) liveNativeMic(CALL, _("The microphone audio isn't reaching the computer; going on with the phone's speech recognition")); },
  call_text: (ev) => callText(ev),
};
const CHAT_EVENTS = new Set(["user", "busy", "stream_start", "delta", "stream_reset", "stream_end", "tool_start", "tool_end",
  "reply", "reaction", "thinking", "info", "btw"]);
let es = null;
/* The event stream only carries what happens while it is open: a reply that finished while the phone was offline never
   reaches the open chat as events. So when the stream opens again after it was cut, the open chat is read again from its
   history and its state (busy or not) asked for, instead of waiting for the next message (#1294). The first opening
   needs none of this: the chat was just read. */
let esCut = false;
async function reconcile() {
  if (!S.chatBuilt || !S.sid) return;
  const sid = S.sid, asked = [...S.pending.keys()];
  const st = await api(stateUrl());
  if (S.sid !== sid) return;  // another chat was opened meanwhile: it was read when it opened
  if (st && st.session !== undefined) {
    applyStatus(st);
    // answered elsewhere while the stream was cut: its "done" event was missed
    if (st.pending) for (const id of asked) if (!st.pending.some((p) => p.id === id)) dropPending(id);
    if (!S.busy) { finishSteps(); S.cur = null; }  // the turn ended while the stream was cut: no "working" dots left behind
  }
  await loadHistory(true);
}
/* Is anybody still speaking on the stream? The server says something every 10 to 15 seconds: "beat" on a PC's stream, a
   comment that the app's own stream passes on as a beat (events.js). An older ALICE sends the page no beat; what it does
   always send is its status as the first thing, and events while it works. A stream that is "open" and silent is opened
   again, and until one speaks the chat is read from its history every few seconds. */
const STREAM = { heard: 0, made: 0, any: false, beats: false, deaf: 0, tick: 0 };
function streamHeard(beat) {
  STREAM.heard = Date.now();
  STREAM.any = true;
  STREAM.deaf = 0;
  if (beat) STREAM.beats = true;
  setStream(true);
}
function reopenStream(deaf) {
  if (deaf) { STREAM.deaf++; setStream(false); }
  esCut = true;
  if (es) es.close();
  clearTimeout(STREAM.again);
  connect();
}
function watchStream() {
  if (document.hidden || !es) return;
  const now = Date.now(), quiet = now - STREAM.heard;
  if (es.readyState === EventSource.OPEN) {
    const limit = !STREAM.any ? Math.min(60000, 8000 * 2 ** STREAM.deaf) : STREAM.beats ? 40000 : S.busy ? 30000 : Infinity;
    if (quiet > limit) return reopenStream(true);
  } else if (es.readyState !== EventSource.CLOSED && now - STREAM.made > (ALICE_WEB ? 90000 : 20000)) return reopenStream(true);
  if (!S.stream && S.online && (S.busy || S.echoes.length || STREAM.tick++ % 4 === 0)) reconcile();
}
setInterval(watchStream, 5000);
function connect() {
  // The key is not in the address: requests are verified with the HttpOnly cookie set when the page opens (alice/app/phone.py phone_handler).
  es = AliceBackend.events();
  const mine = es;
  STREAM.made = STREAM.heard = Date.now();
  STREAM.any = STREAM.beats = false;
  if (es.addEventListener) es.addEventListener("beat", () => { if (es === mine) streamHeard(true); });
  es.onopen = () => {
    setOnline(true);
    STREAM.heard = Date.now();
    if (esCut) { esCut = false; reconcile(); }
    loadWorkflows();
    if (AliceBackend.outbox && AliceBackend.outbox.pending) AliceBackend.outbox.kick();
  };
  es.onerror = () => {
    if (es !== mine) return;  // another one took its place
    esCut = true;
    STREAM.any = STREAM.beats = false;
    STREAM.made = Date.now();
    setStream(false);
    api("/api/hello");  // is ALICE out of reach, or only the stream? The answer says so (setOnline)
    if (es.readyState === EventSource.CLOSED) { es.close(); clearTimeout(STREAM.again); STREAM.again = setTimeout(connect, 2500); }
  };
  es.onmessage = (m) => {
    let ev;
    try { ev = JSON.parse(m.data); } catch (e) { return; }
    if (es !== mine) return;
    streamHeard(ev.type === "beat");
    // Another chat's stream (a background chat, a phone call) must not be written into the open chat.
    if (CHAT_EVENTS.has(ev.type) && ev.sid && S.sid && ev.sid !== S.sid) return;
    const h = handlers[ev.type];
    if (h) h(ev);
  };
}
// home address or relay: when the app's backend moves, the event stream follows it
AliceBackend.onChange(() => reopenStream());
/* The phone keeps its own open chat (S.sid). It used to follow the computer's front chat: starting a new chat on the phone
   switched the computer to it too, and switching chats on the computer sent the phone's message there. */
function setSid(sid) {
  const changed = S.sid !== (sid || "");
  S.sid = sid || "";
  if (S.sid) S.draftId = "";
  if (changed) S.cur = null;  // the half-written reply was the other chat's
  if (changed) wfReset();  // another chat has other workflows
  if (changed && S.sid) refreshOwnState();  // and its own model and mode
  try { localStorage.setItem(AliceBackend.sidKey || "alice.sid", S.sid); } catch (e) { /* gizli sekme */ }
  if (changed) takeRefused();
}
// A message refused after another chat was opened waits for its own chat (send()), ahead of what is in the box. When that
// chat is deleted it comes into the box of the chat that is open then.
function takeRefused(sid = S.sid) {
  const d = S.refused && S.refused.get(sid), ta = $("#q");
  if (!d) return;
  S.refused.delete(sid);
  ta.value = [d.text, ta.value].filter(Boolean).join("\n");
  S.images = d.images.concat(S.images);
  S.files = d.files.concat(S.files);
  autosize(ta); drawAttachments(); updateComposer();
}
// The state as the chat open here sees it: its model, mode and effort are its own (#1207, #1213).
function stateUrl() { return "/api/state" + (S.sid ? "?sid=" + encodeURIComponent(S.sid) : ""); }
let ownStateTimer = 0;
function refreshOwnState() {
  clearTimeout(ownStateTimer);
  ownStateTimer = setTimeout(() => {
    const sid = S.sid;  // an answer that comes after another chat was opened is that other chat's
    api(stateUrl()).then((st) => { if (st && st.session !== undefined && S.sid === sid) applyStatus(st); });
  }, 120);
}
function applyStatus(st) {
  if (!st) return;
  Object.assign(S.status, st);
  if (st.session !== undefined) S.status.moved_to = st.moved_to || null;  // the chat went on elsewhere (#1055)
  if (!S.sid && st.session) setSid(st.session);  // first opening: start with the chat open on the computer
  if (st.busy !== undefined || st.running) {
    S.busy = S.sid === st.session ? !!st.busy : (st.running || []).includes(S.sid);
    updateComposer();
  }
  for (const p of st.pending || []) addPending(p, p.type === "ask_choice" ? "choice" : "permission");
  if (S.tab === "chat" && !STACK.chat.length) drawChatHead();
  if (S.chatBuilt) drawChips();
}

/* ================================================================== SOHBET */
const VERBS = {
  read_file: _("Read"), write_file: _("Wrote"), edit_file: _("Edited"), multi_edit: _("Edited"), apply_patch: _("Patch"),
  list_dir: _("Folder"), glob: _("Searched files"), grep: _("Searched"), run_command: _("Command"), web_fetch: _("Read a page"),
  web_search: _("Searched the web"), browser: _("Browser"), computer: _("Screen"), windows: _("Window"), ui_elements: _("UI"),
  ui_act: _("UI"), clipboard: _("Clipboard"), system_info: _("System"), process_list: _("Processes"), todo_write: "Plan",
  memory: _("Memory"), memory_notes: _("Memory"), task: _("Subagent"), reflex: "Reflex", git: "Git", http_request: _("Request"), file_ops: _("File"),
};
const verb = (name) => VERBS[name] || name.replace(/^mcp__/, "").replace(/__/g, " · ");
const MODES = { plan: ["Plan", _("Only reads, writes a plan")], ask: [_("Ask"), _("Asks before every action")],
  auto: [_("Automatic"), _("Asks only for dangerous actions")], yolo: [_("Full access"), _("Never asks")] };
const THINK = { off: [_("Off"), _("Answers right away without thinking")], low: [_("Low"), _("Quick, for simple tasks")],
  medium: [_("Medium"), _("Balanced: for everyday work")], high: [_("High"), _("Thinks through hard tasks")],
  xhigh: [_("Extra high"), _("For long, difficult work")], max: [_("Max"), _("No limit: the slowest, for the hardest problems")],
  default: [_("Auto"), _("The model's own setting")] };
const THINK_BINARY = { off: [_("Off"), _("Answers right away without thinking")], high: [_("On"), _("Thinks before answering")],
  default: [_("Auto"), _("The model's own setting")] };
// Levels the selected model supports (the server gives them per model).
function thinkOpts() {
  const table = S.status.thinking_kind === "binary" ? THINK_BINARY : THINK;
  return (S.status.thinking_levels || Object.keys(THINK)).filter((k) => table[k]).map((k) => [k, ...table[k]]);
}
function thinkText() {
  const table = S.status.thinking_kind === "binary" ? THINK_BINARY : THINK;
  const ultra = S.status.ultracode ? " · Ultracode" : "";
  if (S.status.thinking_kind === "none") return ultra ? "Ultracode" : _("no thinking");
  return ultra ? levelText(table) + ultra : levelText(table);
}
function levelText(table) {
  return ((table[S.status.thinking_effective || S.status.thinking] || [_("thinking")])[0]);
}

function buildChat() {}  // dm.js has it
function autosize(ta) { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 140) + "px"; }
function updateComposer() {}  // dm.js has it
function drawChatHead() {}  // dm.js has it
function drawChips() {
  const c = $("#chips");
  if (!c) return;
  c.replaceChildren();
  if (AliceBackend.kind === "cloud") {  // the mode and the effort are the server's
    if (S.status.model_menu && S.status.model_ready) c.append(btn("chip", prettyModel(S.status.model), modelSheet, "bolt"));
    return;
  }
  const m = MODES[S.status.mode] || ["mod", ""];
  const mode = btn("chip" + (S.status.mode === "yolo" ? " warn" : ""), m[0], modeSheet, "shield");
  const model = btn("chip", shortModel(S.status.model), modelSheet, "bolt");
  const think = btn("chip", thinkText(), thinkSheet, "brain");
  c.append(mode, model, think);
}
async function modeSheet() {
  const v = await pickSheet(_("Permission mode"), ALICE_WEB ? _("When should ALICE ask before doing something?") : _("When should ALICE ask before doing something on the computer?"),
    Object.entries(MODES).map(([k, [l, h]]) => [k, l, h]), S.status.mode);
  if (v) await setMode(v);
}
async function thinkSheet() {
  // why it looks this way (#1227): not confirmed yet, could not be detected, or the server rejected it
  const note = [S.status.thinking_kind === "none" ? _("This model has no thinking setting.") : "",
    S.status.thinking_note || ""].filter(Boolean).join(" ");
  const opts = [...(S.status.thinking_kind === "none" ? [] : thinkOpts()), ["ultracode",
    "Ultracode · " + (S.status.ultracode ? _("On") : _("Off")),
    _("For big jobs ALICE writes workflows: many agents work in parallel and check each other, at any effort. Uses a lot of quota; on until ALICE restarts")]];
  opts.push(["detect", _("Detect again"), _("Look at this model's thinking setting again")],
    ["byhand", _("Set by hand"), _("When ALICE got this model wrong")]);
  const v = await pickSheet(_("Effort"), note, opts, S.status.thinking_effective || S.status.thinking);
  const set = async (path, body) => {  // false: the old setting still holds, and the phone says why
    const r = await api(path, body);
    if (!r || r.ok === false) { toast((r && r.error) || _("Could not save")); return false; }
    applyStatus(r);
    return true;
  };
  if (v === "ultracode") { await set("/api/ultracode", { on: !S.status.ultracode, sid: S.sid }); return; }
  if (v === "detect") {
    if (await set("/api/thinking/detect", { sid: S.sid })) toast(_("Checking what this model supports…"));
    return;
  }
  if (v === "byhand") return modelSettingsSheet();
  if (v) await set("/api/thinking", { level: v, sid: S.sid });
}
// "Set by hand" (#1227): the chat's model's thinking style, context window, tools and vision, for when ALICE got
// them wrong. Automatic goes back to what is detected; what is set is written as [models."provider:model"].
const M_STYLES = [
  ["", _("Automatic"), _("What ALICE detected")],
  ["effort_none", _("Effort, none turns it off"), "reasoning_effort"],
  ["template_toggle", _("Chat template switch"), "chat_template_kwargs.enable_thinking"],
  ["thinking_type", _("Thinking type (DeepSeek, GLM)"), "thinking.type"],
  ["effort_low", _("Effort only, always thinks"), "reasoning_effort"],
  ["none", _("No thinking setting"), _("Send nothing")],
];
const M_INFO_SOURCE = {
  "manual": _("set by you"), "server": _("read from the server"), "database": _("from ALICE's model table"),
  "": _("the server's setting"),
};
async function saveModelSetting(key, value) {
  const r = await api("/api/model/settings", { settings: { [key]: value }, sid: S.sid });
  if (!r || r.ok === false) { toast((r && r.error) || _("could not save")); return false; }
  applyStatus(r);
  return true;
}
function numberSheet(title, sub, value, placeholder) {
  return openSheet((c) => {
    c.append(el("h3", "", title));
    if (sub) c.appendChild(el("p", "sub", sub));
    const inp = el("input", "at-field");
    inp.type = "number"; inp.inputMode = "numeric"; inp.min = 1024; inp.value = value || ""; inp.placeholder = placeholder;
    inp.setAttribute("aria-label", title);
    c.appendChild(inp);
    const row = el("div", "btns");
    row.append(btn("btn", _("Automatic"), () => closeSheet("")), btn("btn p", _("Save"), () => closeSheet(inp.value.trim() || "")));
    c.appendChild(row);
  });
}
async function modelSettingsSheet() {
  const st = S.status, info = st.model_info || {}, own = info.set || {};
  const yn = (b) => (b ? _("yes") : _("no"));
  const now = (k, shown) => (k in own ? _("{value}, set by you", { value: shown })
    : _("{value}, {source}", { value: shown, source: M_INFO_SOURCE[info[k + "_source"] || ""] || "" }));
  const style = M_STYLES.find(([k]) => k === (st.thinking_style || "")) || M_STYLES[0];
  const v = await pickSheet(_("Set by hand"), _("For when ALICE got this model wrong. Automatic goes back to what ALICE detects."), [
    ["thinking", _("Thinking"), style[1]],
    ["context", _("Context window"), now("context", _("{n} tokens", { n: (info.context || 0).toLocaleString(ALICE_LOCALE) }))],
    ["tools", _("Tools"), now("tools", yn(info.tools))],
    ["vision", _("Vision"), now("vision", yn(info.vision))],
  ], null);
  if (v === "thinking") {
    const k = await pickSheet(_("How this model takes thinking"), "", M_STYLES, st.thinking_style || "");
    if (k !== null && k !== undefined && await saveModelSetting("thinking_style", k)) toast(_("Saved"));
  } else if (v === "context") {
    const n = await numberSheet(_("Context window"), _("How many tokens this model takes"), own.context,
      _("Automatic ({n} tokens)", { n: (info.context || 0).toLocaleString(ALICE_LOCALE) }));
    if (n !== null && n !== undefined && await saveModelSetting("context", n === "" ? null : Number(n))) toast(_("Saved"));
  } else if (v === "tools" || v === "vision") {
    const cur = v in own ? String(own[v]) : "auto";
    const k = await pickSheet(v === "tools" ? _("Tools") : _("Vision"), "", [
      ["auto", _("Automatic ({value})", { value: yn(info[v]) }), _("What ALICE detected")],
      ["true", _("Yes"), ""], ["false", _("No"), ""]], cur);
    if (k && await saveModelSetting(v, k === "auto" ? null : k === "true")) toast(_("Saved"));
  }
}
// A cloud chat's model: what the account can use there. The pick stays with the chat, on every device.
async function cloudModelSheet(full) {
  const sid = S.sid || S.status.session;
  const all = await api("/api/models?sid=" + encodeURIComponent(sid));
  if (!all || !all.ok) return toast((all && all.error) || _("Could not get the model list"));
  let rest = 0;
  const opts = [["default", _("Default"), all.default ? prettyModel(all.default) : ""]];
  for (const p of all.providers) {
    for (const m of p.models) {
      if (full === true || m.main || m.ref === all.picked) opts.push([m.ref, full === true ? m.model : prettyModel(m.ref), [p.label || p.name, m.ok ? "" : m.status].filter(Boolean).join(" · "), !m.ok]);
      else rest++;
    }
  }
  if (rest) opts.push(["more", _("More models ({n})", { n: rest }), ""]);
  const v = await pickSheet(_("This chat's model"), "", opts, all.picked || "default");
  if (!v) return;
  if (v === "more") return cloudModelSheet(true);
  const ref = v === "default" ? "" : v;
  const r = await api("/api/model", { sid, ref });
  if (!r || !r.ok) return toast((r && r.error) || _("could not change"));
  applyStatus(r);
  toast(ref ? _("This chat's model: {model}", { model: prettyModel(ref) }) : _("This chat uses your default model"));
}
async function modelSheet(full) {
  if (AliceBackend.kind === "cloud") return cloudModelSheet(full);
  const all = await api("/api/models/all" + (S.sid ? "?sid=" + encodeURIComponent(S.sid) : ""));  // this chat's pick
  let rest = 0;
  const opts = [["reset", _("Automatic"), _("The first suitable model; the next one at the limit")]];
  for (const p of (all && all.providers) || []) {
    if (!p.enabled || p.hidden) continue;
    for (const m of p.models || []) {
      if (m.hidden || m.twin || m.chat === false) continue;
      if (full === true || m.main !== false) opts.push([m.ref, m.model, (p.label || p.name) + " · " + m.status, !m.ok]);
      else rest++;
    }
  }
  if (rest) opts.push(["more", _("More models ({n})", { n: rest }), ""]);
  const v = await pickSheet("Model", "", opts, all && all.pinned ? all.pinned : "reset");
  if (!v) return;
  if (v === "more") return modelSheet(true);
  const r = await api("/api/model", { role: "brain", ref: v, sid: S.sid });
  if (!r || r.ok === false) return toast((r && r.error) || _("Could not save"));
  applyStatus(await api(stateUrl()));
  toast(v === "reset" ? _("Automatic choice") : _("Model: {name}", { name: shortModel(v) }));
}
async function newChat() {
  const r = await api("/api/new", { detached: true });
  if (!r || r.ok === false || !r.sid) {
    reportError("new chat: " + JSON.stringify(r).slice(0, 300));
    toast((r && r.error) || _("Could not open a new chat"));
    return false;
  }
  setSid(r.sid);
  applyStatus(r);
  $("#msgs").replaceChildren();
  emptyChat();
  loadSessions();
  return true;
}
// /clear: the open chat is emptied in place, same chat, same place in the list. It used to open a new chat and leave
// the one /clear was typed in as it was (hayat, Dec 16).
async function clearChat() {
  const r = await api("/api/clear", { sid: S.sid });
  if (!r || r.ok === false) {
    toast((r && r.error) || _("Could not clear the conversation"));
    return false;
  }
  applyStatus(r);
  showCleared();
  loadSessions();
  return true;
}
function showCleared() {
  allHistoryItems = [];
  $("#msgs").replaceChildren();
  emptyChat();
}
function emptyChat() {}  // dm.js has it
function addNode(n) {
  const e = $("#chatEmpty");
  if (e) e.remove();
  $("#msgs").appendChild(n);
  stick();
  return n;
}
function stick(force) {
  const sc = $("#chatScroll");
  if (!sc) return;
  if (force || sc.scrollHeight - sc.scrollTop - sc.clientHeight < 160) sc.scrollTop = sc.scrollHeight;
}
let typingEl = null;
function showTyping() {}  // dm.js has it
/* ALICE's emoji reactions on a user message (👍 done, 👌 got it, 👀 looking into it...), on its bubble's corner */
function showReactions(row, emojis) {
  if (!row) return;
  let box = row.querySelector(".reacts");
  if (!emojis || !emojis.length) { if (box) box.remove(); return; }
  // the pill sits on the bubble's bottom corner (absolute, so it never changes the layout): the bubble is the row's
  // .lu-mine, or the row itself where a plain .u was drawn
  if (!box) { box = el("div", "reacts"); (row.querySelector(".lu-mine") || row).appendChild(box); }
  box.replaceChildren(...emojis.map((e) => el("span", "react", e)));
}
const userRowFor = (text) => [...$$(".u, .turn-user", $("#msgs"))].reverse().find((r) => r.dataset.say === text) || null;
function addUser() {}  // dm.js has it
// Tools in a row share one "steps" card; the header is a summary, a tap opens the list.
function makeSteps() {
  const box = el("div", "steps run");
  const h = el("button", "steps-h");
  const ic = el("span", "st-ic");
  ic.appendChild(svg("check"));
  const t = el("b", "", _("Working"));
  const meta = el("span", "", "");
  h.append(ic, t, meta, el("span", "grow"), svg("chev", "chev"));
  h.addEventListener("click", () => box.classList.toggle("open"));
  const b = el("div", "steps-b");
  box.append(h, b);
  box._t = t; box._meta = meta; box._b = b; box._t0 = Date.now(); box._ids = new Map();
  return box;
}
function updateSteps(box) {
  const rows = $$(".step", box._b);
  const run = rows.filter((r) => r.classList.contains("run")).length;
  const err = rows.filter((r) => r.classList.contains("err")).length;
  box.classList.toggle("run", run > 0);
  box.classList.toggle("err", err > 0);
  box._t.textContent = run ? _("Working · {n} steps", { n: rows.length }) : _("{n} steps", { n: rows.length });
  const secs = ((box._t1 || Date.now()) - box._t0) / 1000;
  box._meta.textContent = [err ? _("{n} errors", { n: err }) : "", !run && box._t1 && secs >= 0.1 ? "· " + _("{secs} s", { secs: secs.toLocaleString(ALICE_LOCALE, { minimumFractionDigits: 1, maximumFractionDigits: 1 }) }) : ""].filter(Boolean).join(" ");
}
function stepStart(id, name, summary) {
  if (name === "todo_write") return;
  if (!S.steps) S.steps = addNode(makeSteps());
  const r = el("div", "step run");
  r.append(el("b", "", verb(name)), el("span", "", summary || ""));
  S.steps._b.appendChild(r);
  if (id) S.steps._ids.set(id, r);
  updateSteps(S.steps);
  stick();
}
// The task list (todo_write): each change is a step, a tap opens its times and description; the list stands under the card.
function taskSteps(text) {
  if (!S.steps) S.steps = addNode(makeSteps());
  for (const e of todoEvents(text)) {
    const r = el("div", "step task");
    const times = (e.times || []).filter(([k]) => TODO_TIME[k]).map(([k, v]) => `${TODO_TIME[k]} ${v}`);
    r.append(el("b", "", TODO_VERB[e.what]), el("span", "", e.text), el("p", "", [...e.about, times.join(" · ")].join("\n")));
    r.addEventListener("click", () => r.classList.toggle("open"));
    S.steps._b.appendChild(r);
  }
  const items = wvParsePlan(text);
  $$("#msgs .tasks").forEach((n) => n.remove());
  if (items.length) {
    const box = el("ul", "tasks");
    for (const it of items) box.appendChild(el("li", it.state, it.text));
    S.steps.after(box);
  }
  updateSteps(S.steps);
  stick();
}
function stepEnd(id, name, isErr, text) {
  if (name === "todo_write") { if (!isErr) taskSteps(text || ""); return; }
  if (!S.steps) return;
  const r = (id && S.steps._ids.get(id)) || $$(".step.run", S.steps._b).pop();
  if (r) { r.classList.remove("run"); if (isErr) r.classList.add("err"); }
  S.steps._t1 = Date.now();
  updateSteps(S.steps);
}
function closeSteps() { if (S.steps) { updateSteps(S.steps); S.steps = null; } }
function finishSteps() { showTyping(false); closeSteps(); }

let allHistoryItems = [];
let historyRenderCount = 80;
let historyEnd = null;  // the last node drawn from the history: what stands after it came since

// Everything's day cards (morning brief, tool of the day) and suggestion cards: dm.js draws them
// eslint-disable-next-line no-unused-vars
function cardNode() {}  // dm.js has it
function renderHistoryBatch(items) {
  const msgs = $("#msgs");
  if (!msgs) return;
  msgs.replaceChildren();
  S.steps = null;
  if (!items.length) { emptyChat(); return; }
  
  if (items.length > historyRenderCount) {
    const moreBtn = el("button", "pill-btn", _("Load earlier messages ({n})", { n: items.length - historyRenderCount }));
    moreBtn.style.margin = "8px auto 16px auto";
    moreBtn.style.display = "block";
    moreBtn.addEventListener("click", () => {
      const prevScrollHeight = $("#chatScroll") ? $("#chatScroll").scrollHeight : 0;
      historyRenderCount += 80;
      // queued and just-sent bubbles, and what the stream brought, are not in items: they are kept
      const all = [...msgs.children], since = historyEnd ? all.slice(all.indexOf(historyEnd) + 1) : [], steps = S.steps;
      renderHistoryBatch(items);
      msgs.append(...since);
      if (since.includes(steps)) S.steps = steps;
      if ($("#chatScroll")) {
        $("#chatScroll").scrollTop = $("#chatScroll").scrollHeight - prevScrollHeight;
      }
    });
    msgs.appendChild(moreBtn);
  }

  const slice = items.slice(-historyRenderCount);
  for (const it of slice) {
    if (it.type === "user") {
      closeSteps(); addUser(it.text, it.images, it); if (it.reactions) showReactions($("#msgs").lastElementChild, it.reactions);
      if (it.rids) wvMarkReceipt(it.rids, it.receipt, it.text);
    }
    else if (it.type === "assistant") { closeSteps(); if (it.text) addNode(el("div", "a")).innerHTML = md(it.text); }
    else if (it.type === "tool") { stepStart(null, it.name, it.summary); stepEnd(null, it.name, it.is_error, it.text); }
    else if (it.type === "info" && (it.level === "err" || it.level === "warn")) addNode(el("div", "note " + it.level, it.text));
    else if (it.type === "card") { closeSteps(); const n = cardNode(it.card); if (n) addNode(n); }
  }
  if (S.steps) { S.steps._t1 = 0; updateSteps(S.steps); S.steps = null; }
  $$(".steps", msgs).forEach((b) => { b._t1 = 0; updateSteps(b); });
  historyEnd = msgs.lastElementChild;
  if (S.busy) showTyping(true);
}

/* Each read of a chat's messages gets a number. An answer that comes back after a newer read was started, or after
   another chat was opened, is thrown away before it touches anything: a slow answer for chat A arriving after B was
   opened used to replace B's messages under B's name (#1291). */
let historyGen = 0, historyShown = "";
/* What was sent shows at once, and is one bubble also when the stream, or the history, brings it as well. An ALICE of this
   version names the message (mid); of an older one it is known by its words. */
const echoHere = (e) => !e.sid || e.sid === S.sid;
const echoSays = (e, say) => say === e.say || (e.files && String(say || "").startsWith(e.say));
const echoRows = (e) => $$(".turn-user", $("#msgs")).filter((r) => !r.dataset.queued && echoSays(e, r.dataset.say));
// How often the whole chat says it: the bubbles on screen and the older messages that are not drawn. The screen alone
// holds the last 80, where a new "ok" can push an old one out and the number stays the same.
const echoCount = (e) => echoRows(e).length + (historyShown.startsWith((S.sid || "") + "[")
  ? allHistoryItems.slice(0, -historyRenderCount).filter((i) => i.type === "user" && echoSays(e, i.text)).length : 0);
function echoShow(e) {
  addUser(e.say, e.images);
  e.row = $$(".turn-user", $("#msgs")).pop();
}
function echoSend(mid, sid, text, images, files) {
  if (!S.chatBuilt || !mid || text.startsWith("/")) return;
  const e = { mid, sid, say: text || files.map((f) => f.name || _("File")).join(", "), images, files: files.length, sent: 0, at: Date.now() };
  e.seen = echoCount(e);
  echoShow(e);
  if (e.row) e.row.classList.add("at-in");
  S.echoes.push(e);
}
function echoForget(mid) {
  const e = S.echoes.find((x) => x.mid === mid);
  if (e) S.echoes = S.echoes.filter((x) => x !== e);
  return e;
}
function echoRefused(mid) {
  const e = echoForget(mid);
  if (e && e.row) e.row.remove();
}
// The server has it. Its event comes within a moment; when nothing came since it went out, the stream is dead, whatever
// it says it is. The stream is often quicker than the answer: an echo that is gone was brought by it already.
function echoTaken(mid, sid) {
  const e = S.echoes.find((x) => x.mid === mid), on = es;
  if (!e) return;
  e.sent = Date.now();
  if (!e.sid) e.sid = sid || S.sid;
  setTimeout(() => { if (es === on && STREAM.heard < e.at && !document.hidden) reopenStream(true); }, 5000);
}
const echoDone = [];
function echoIsHere(ev) {
  const mid = ev.mid || ev.client_message_id || ev.rid;
  if (mid && echoDone.includes(mid)) return true;  // the history brought it already
  const e = S.echoes.find((x) => (mid ? x.mid === mid : echoHere(x) && (x.say === ev.text || (x.files && String(ev.text || "").startsWith(x.say)))));
  if (!e) return false;
  echoForget(e.mid);
  if (!e.row || e.row.isConnected === false) return false;
  if (e.row.dataset.say === (ev.text || "")) return true;
  e.row.remove();  // with files its words are the server's
  return false;
}
// After the chat was drawn from its history: what the history doesn't have yet goes back under it.
function echoAgain() {
  for (const e of S.echoes.slice()) {
    if (!echoHere(e)) continue;
    const named = allHistoryItems.some((i) => i.client_message_id === e.mid || (i.rids || []).includes(e.mid));
    if (named || echoCount(e) > e.seen || (e.sent && Date.now() - e.sent > 60000)) {
      echoForget(e.mid);
      echoDone.push(e.mid);
      if (echoDone.length > 50) echoDone.shift();
    } else echoShow(e);
  }
}
/* again: the chat is on screen and is only brought up to date. Nothing new: nothing is drawn. Somebody who reads further
   up stays where they are. */
async function loadHistory(again) {
  const sid = S.sid || "", gen = ++historyGen;
  const stale = () => gen !== historyGen || (S.sid || "") !== sid;
  // brief: tool calls come without their results, which the phone never shows
  const h = await api("/api/history?brief=1&sid=" + encodeURIComponent(sid));
  if (stale()) return false;
  if (!h || h.ok === false || (h.error && !h.messages)) {  // no answer: what is on screen stays
    const msgs = $("#msgs");
    if (again || (historyShown.startsWith(sid + "[") && msgs.children.length)) return false;
    // another chat is on screen, or none: say so, an empty chat would read as a lost one
    allHistoryItems = [];
    historyShown = "";
    S.steps = null;
    msgs.replaceChildren(el("div", "note warn", (h && h.error) || _("could not reach the computer")));
    echoAgain();
    await drawQueued();
    return false;
  }
  allHistoryItems = Array.isArray(h) ? h : ((h && h.messages) || []);
  const shown = sid + JSON.stringify(allHistoryItems);
  if (again && shown === historyShown) return true;
  historyShown = shown;
  const sc = $("#chatScroll"), top = again && sc && sc.scrollHeight - sc.scrollTop - sc.clientHeight > 160 ? sc.scrollTop : null;
  if (!again) historyRenderCount = 80;
  renderHistoryBatch(allHistoryItems);
  echoAgain();
  const last = allHistoryItems.length ? allHistoryItems[allHistoryItems.length - 1] : null;
  if (S.cur && S.cur.text) {  // a reply half written: it is in the history by now, or goes on under it
    if (last && last.type === "assistant" && String(last.text || "").startsWith(S.cur.text.trim())) S.cur = null;
    else { S.cur.el = addNode(el("div", "a cursor")); renderCur(S.cur); }
  }
  await drawQueued();
  if (stale()) return false;
  if (top === null) stick(true); else sc.scrollTop = top;
  return true;
}
/* The outbox (backend.js): messages written while the backend couldn't be reached wait on the phone, under the open
   chat, as "queued · will be sent" with a Cancel, and go out by themselves, in order, when it is back. */
async function drawQueued() {
  const OB = AliceBackend.outbox, msgs = $("#msgs");
  if (!OB || !msgs) return;
  const items = await OB.list();
  $$("[data-queued]", msgs).forEach((n) => n.remove());
  for (const it of items) {
    // one without a chat yet belongs to the empty screen; refused, it is shown anywhere so it can be resent or cancelled
    if (it.sid ? it.sid !== S.sid : S.sid && !it.failed) continue;
    addUser(it.text);
    const row = msgs.lastElementChild;
    if (!row) continue;
    row.dataset.queued = it.id;
    row.classList.add("queued");
    const meta = el("div", "q-meta");
    if (it.failed) {
      // refused (#1274): the text stays here until it is sent again or cancelled
      row.classList.add("failed");
      meta.appendChild(el("span", "", _("Not sent: {error}", { error: it.failed })));
      const again = el("button", "q-cancel", _("Send again"));
      again.type = "button";
      again.addEventListener("click", async () => { await OB.retry(it.id); drawQueued(); });
      meta.appendChild(again);
    } else meta.appendChild(el("span", "", _("queued · will be sent")));
    const x = el("button", "q-cancel", _("Cancel"));
    x.type = "button";
    x.addEventListener("click", async () => { if (!(await OB.cancel(it.id))) toast(_("It is being sent right now")); drawQueued(); });
    meta.appendChild(x);
    row.appendChild(meta);
  }
}
if (AliceBackend.outbox) {
  AliceBackend.outbox.listen((ev) => {
    if (ev.type === "failed") toast(_("Not sent: {error}", { error: ev.error || _("refused") }));
    if (ev.type === "waiting" && ev.why === "auth") toast(_("Queued messages go out once this phone is signed in again"));
    if (ev.type === "sent") {
      if (!S.sid && ev.result && ev.result.sid) setSid(ev.result.sid);
      loadSessions();
      // with the event stream open its "user" event draws the message; without it, read the chat again
      const live = es && es.readyState === EventSource.OPEN;
      if (!live && S.chatBuilt && (!ev.item.sid || ev.item.sid === S.sid)) { loadHistory(); return; }
    }
    drawQueued();
  });
}
// The page's own commands, as on the desktop (ui.js runCommand). The computer only knows the commands that become a
// message (/init, /kurul, /review, /btw, the user's own); everything else went there and came back "unknown command".
// true: done here (the text is cleared); false: it failed and said why (the text stays); null: not a page command.
const PC_COMMANDS = ["compact", "rewind", "usage", "cwd", "tools", "mcp", "memory"];
async function phoneCommand(text) {
  const [first, ...rest] = text.slice(1).split(/\s+/);
  const cmd = first.toLowerCase(), arg = rest.join(" ").trim();
  const AB = typeof AliceBackend === "undefined" ? {} : AliceBackend;  // (the tests run phoneCommand() alone)
  // What a command needs of the backend; where that is missing, it says so instead of asking and being refused.
  const op = { clear: "clear", plan: "mode", mode: "mode", think: "thinking", rewind: "rewind", export: "session/export",
    rename: "session/rename", recap: "recap", help: "commands" }[PHONE_ALIASES[cmd] || cmd];
  if (op && AB.can && !AB.can(op)) { toast(_("Not available in the cloud yet")); return true; }
  switch (cmd) {
    // /clear empties the phone's open chat in place; /new opens a fresh one (a running job goes on in its own chat).
    case "clear":
      if (!(await clearChat())) return false;  // clearChat said why; the text stays to try again
      toast(_("Conversation cleared"));
      return true;
    case "new":
      if (!(await newChat())) return false;  // newChat said why; the text stays to try again
      toast(_("New chat"));
      return true;
    case "plan": case "mode": {
      const mode = cmd === "plan" ? "plan" : arg.toLowerCase();
      if (!MODES[mode]) { modeSheet(); return true; }  // no mode or an unknown one: the list, as on the desktop
      const r = await api("/api/mode", { mode, sid: S.sid });
      if (!r || r.ok === false) { toast((r && r.error) || _("could not change")); return false; }
      applyStatus(r);
      toast(_("Permission mode: {mode}", { mode: MODES[mode][0] }));
      return true;
    }
    case "think": {
      const level = arg.toLowerCase();
      if (level !== "ultracode" && !THINK[level]) { thinkSheet(); return true; }
      const r = level === "ultracode" ? await api("/api/ultracode", { on: !S.status.ultracode, sid: S.sid })
        : await api("/api/thinking", { level, sid: S.sid });
      if (!r || r.ok === false) { toast((r && r.error) || _("could not change")); return false; }
      applyStatus(r);
      toast(_("Effort: {level}", { level: level === "ultracode" ? "Ultracode" : THINK[level][0] }));
      return true;
    }
    case "model": {
      if (!arg || AB.kind === "cloud") { modelSheet(); return true; }  // a cloud chat's model is picked from its list
      const ref = arg.includes(":") ? arg : "reset";
      const r = await api("/api/model", { role: "brain", ref, sid: S.sid });
      if (!r || r.ok === false) { toast((r && r.error) || _("could not change")); return false; }
      applyStatus(await api(stateUrl()));
      toast(ref === "reset" ? _("Automatic choice") : _("Model: {name}", { name: shortModel(ref) }));
      return true;
    }
    case "help": helpSheet(); return true;
    default: {
      // Claude Code's other names for these (/cost, /undo, /effort, /cd...): typed in full they run the command
      const alias = PHONE_ALIASES[cmd];
      if (alias) return phoneCommand("/" + alias + (arg ? " " + arg : ""));
      const more = await phoneMore(cmd, arg);
      if (more !== null) return more;
      if (!PC_COMMANDS.includes(cmd)) return null;  // /init, /kurul, /review, /btw and the user's own go to ALICE
      if (ALICE_WEB) return webCommand(cmd);
      toast(_("/{name} works in ALICE on the computer", { name: cmd }));
      return true;
    }
  }
}
const PHONE_ALIASES = { cost: "usage", stats: "usage", undo: "rewind", checkpoint: "rewind", effort: "think", cd: "cwd",
  settings: "config", sessions: "resume" };
// Commands taken from Claude Code's list (code.claude.com/docs/en/commands). The ones the phone can do run here; the
// ones that need the computer's window say so. null: not one of them.
async function phoneMore(cmd, arg) {
  switch (cmd) {
    case "copy": {  // /copy [N]: ALICE's last reply, or the Nth from the end
      const n = Math.max(1, parseInt(arg, 10) || 1);
      const h = await api("/api/history?brief=1&sid=" + encodeURIComponent(S.sid || ""));
      const replies = replyTexts(Array.isArray(h) ? h : (h && h.messages) || []);
      if (replies.length < n) { toast(_("No reply to copy")); return true; }
      const text = replies[replies.length - n];
      // Safari copies only within a tap, and reading the chat took longer than one: a second tap on the line does it
      if (await phoneCopy(text)) toast(_("Copied"));
      else if (ALICE_WEB) toast(_("The reply is ready."), { label: _("Copy"), run: async () => toast((await phoneCopy(text)) ? _("Copied") : _("Could not copy")) });
      else toast(_("Could not copy"));
      return true;
    }
    case "export": return exportChat();
    case "rename": {
      const s = (S.sessions || []).find((x) => x.id === S.sid);
      if (!arg) { if (s) renameSession(s); else toast(_("This chat is not saved yet")); return true; }
      const r = await api("/api/session/rename", { id: S.sid, title: arg });
      if (!r || r.ok === false) { toast((r && r.error) || _("Could not rename")); return false; }
      toast(_("Chat name: {title}", { title: arg }));
      loadSessions();
      return true;
    }
    case "resume": historySheet(); return true;
    case "status": case "context": statusSheet(); return true;
    case "recap": {
      const r = await api("/api/recap?sid=" + encodeURIComponent(S.sid || ""));
      if (!r || !r.text) { toast(_("Nothing to sum up yet")); return true; }
      openSheet((c) => c.append(el("h3", "", _("Recap")), el("p", "sub", r.text)));
      return true;
    }
    case "free": {
      toast(_("Giving memory back…"));
      const r = await api("/api/system/action", { action: "free_memory" });
      if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return false; }
      openSheet((c) => c.append(el("h3", "", _("Free up memory")), ...r.text.split("\n").map((t) => el("p", "sub", t))));
      return true;
    }
    case "stop":
      if (!S.busy) { toast(_("Nothing is running")); return true; }
      await api("/api/stop", { sid: S.sid });
      return true;
    case "diff": case "doctor": case "config": case "permissions": case "tasks": case "theme": case "update":
      if (ALICE_WEB) return webCommand(cmd);
      toast(_("/{name} works in ALICE on the computer", { name: cmd }));
      return true;
    default: return null;
  }
}
/* /rewind: the person's own messages, the newest first; the chat goes back to before the one they pick, as Rewind under
   a message does on the wide page. A message that was summarized away, or that came in the middle of a turn, has no place
   to go back to (display_history gives it no number). */
async function rewindSheet() {
  if (S.busy) return toast(_("Stop the current job first"));
  const sid = S.sid || "";
  const h = await api("/api/history?brief=1&sid=" + encodeURIComponent(sid));
  const mine = (Array.isArray(h) ? h : (h && h.messages) || []).filter((x) => x.type === "user" && Number.isInteger(x.mi)).reverse().slice(0, 40);
  if (!mine.length) return toast(_("No message to rewind to"));
  const mi = await pickSheet(_("Rewind to here"), _("The chat goes back to before the message you pick."),
    mine.map((x, i) => [x.mi, x.text || _("Picture"), i ? "" : _("your last message")]));
  if (!Number.isInteger(mi)) return;
  const ok = await confirmSheet(_("Rewind to here"), _("The conversation goes back to before this message. Changes ALICE made with the file tools after it are undone (changes made with commands can't be undone)."), _("Rewind"), true);
  if (!ok) return;
  const r = await api("/api/rewind", { mi, sid });
  if (!r || !r.ok) return toast((r && r.error) || _("Could not rewind"));
  if (sid !== (S.sid || "")) return;  // another chat was opened meanwhile
  applyStatus(r);
  await loadHistory();
  toast(r.restored && r.restored.length ? _("Rewound, {n} files restored", { n: r.restored.length }) : _("Rewound"));
}
/* On the web there is no other computer to send anyone to: each of those commands opens the page here that does the same. */
function webCommand(cmd) {
  const over = (tab, open) => { show(tab); popAll(tab); open(); };
  const go = {
    compact: () => over("pc", dmwContextPage), cwd: () => over("pc", dmwContextPage), diff: () => over("pc", () => { dmwChangesPage(); STACK.pc[STACK.pc.length - 1].refresh(); }),
    usage: () => over("more", () => sxPhoneOpen("usage")), tools: () => over("more", () => sxPhoneOpen("tools")), mcp: () => over("more", () => sxPhoneOpen("tools")),
    permissions: () => over("more", () => sxPhoneOpen("permissions")), config: () => over("more", openSettings), doctor: () => over("more", openHealth),
    memory: () => show("mem"), tasks: () => show("bell"), theme: themeSheet, update: checkUpdate,
    rewind: () => { show("chat"); rewindSheet(); },
  }[cmd];
  go();
  return true;
}
// ALICE's replies from /api/history items, oldest first: one turn's assistant texts joined, one string per turn.
function replyTexts(items) {
  const out = [];
  let cur = [];
  for (const it of items) {
    if (it.type === "user") { if (cur.length) out.push(cur.join("\n\n")); cur = []; }
    else if (it.type === "assistant" && (it.text || "").trim()) cur.push(it.text.trim());
  }
  if (cur.length) out.push(cur.join("\n\n"));
  return out;
}
// The clipboard API needs a secure page; the phone page is often plain http on the home network, so the old way is
// the fallback.
async function phoneCopy(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* not a secure page, or not in a tap */ }
  const ta = el("textarea");
  ta.value = text;
  ta.readOnly = true;  // no keyboard for the moment it is there
  document.body.appendChild(ta);
  ta.select();
  ta.setSelectionRange(0, text.length);  // Safari on a phone selects nothing with select()
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
  ta.remove();
  return ok;
}
// /export: the chat as Markdown (the computer's Export). The phone's share sheet when it can take a file, otherwise
// a download.
async function exportChat() {
  const r = await api("/api/session/export?id=" + encodeURIComponent(S.sid || ""));
  if (!r || r.ok === false || typeof r.markdown !== "string") { toast((r && r.error) || _("Could not export")); return false; }
  const name = ((r.title || "chat").replace(/[\\/:*?"<>|\x00-\x1f]+/g, "_").trim().slice(0, 80) || "chat") + ".md";
  const blob = new Blob([r.markdown], { type: "text/markdown" });
  try {
    const file = new File([blob], name, { type: "text/markdown" });
    if (navigator.canShare && navigator.canShare({ files: [file] })) { await navigator.share({ files: [file], title: r.title || name }); return true; }
  } catch (e) { /* share closed or not possible: download below */ }
  const url = URL.createObjectURL(blob);
  const a = el("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}
// /status and /context: what the chat runs with and how full its context is.
function statusSheet() {
  const st = S.status || {};
  const win = st.ctx_window || st.ctx_limit || 0;
  const pct = win ? Math.min(100, Math.round((100 * (st.ctx_tokens || 0)) / win)) : 0;
  openSheet((c) => {
    c.append(el("h3", "", _("Chat status")));
    for (const [k, v] of [[_("Model"), shortModel(st.model || "") || _("none")],
      [_("Effort"), (THINK[st.thinking] || [st.thinking || "-"])[0]], [_("Permission mode"), (MODES[st.mode] || [st.mode || "-"])[0]],
      [_("Context"), win ? `${pct}% · ${st.ctx_tokens || 0} / ${win}` : "-"], [_("Folder"), st.cwd || "-"],
      [_("Version"), st.version || "-"]]) {
      const row = el("p", "sub");
      row.append(el("b", "", k + ": "), document.createTextNode(v));
      c.appendChild(row);
    }
  });
}
async function helpSheet() {
  const list = await api("/api/commands");
  const opts = (Array.isArray(list) ? list : []).map((c) => [c.name, "/" + c.name, c.description || ""]);
  const v = await pickSheet(_("Commands"), _("Tap one to write it"), opts, "");
  if (!v) return;
  const ta = $("#q");
  ta.value = "/" + v + " ";
  autosize(ta);
  updateComposer();
  ta.focus();
}
async function send() {
  const ta = $("#q");
  // A second tap on the draft that is already going out does nothing (#1288): the draft is claimed at once, before
  // anything is awaited, and let go when its send ends. Another draft (edited, or typed after) still goes.
  const claimed = ta.value;
  if (!S.sending) S.sending = new Set();
  if (S.sending.has(claimed)) return;
  S.sending.add(claimed);
  try {
    if (S.files.length && attachBusy(S.files)) {
      if (S.waitingFiles) return;  // it goes by itself once the files are there, unless one failed or another chat was opened
      const at = S.sid;
      S.waitingFiles = true;
      toast(_("Sending once the files are uploaded"));
      try { if (!(await attachSettled(S.files)) || attachBusy(S.files) || S.sid !== at) return; } finally { S.waitingFiles = false; }
    }
    // The chat this message was written in. The request, the outbox and its retries all go there, whatever chat is
    // opened while it goes out (#1285): S.sid is read once, here, before anything is awaited.
    let sid = S.sid;
    const draft = ta.value;  // what is cleared once it went out, and only that (#1286)
    const text = draft.trim();
    if (!text && !S.images.length && !S.files.length) return;
    const done = text.startsWith("/") && !S.images.length && !S.files.length ? await phoneCommand(text) : null;
    if (done !== null) {
      if (done && ta.value === draft) { ta.value = ""; autosize(ta); }
      return;
    }
    if (S.busy && text.startsWith("/")) return toast(_("A command starts new work; send it when ALICE finishes, or stop it"));
    const images = S.images.slice(), held = S.files.slice(), files = held.length ? attachPayload(held) : [];
    const AB = typeof AliceBackend === "undefined" ? {} : AliceBackend;  // (the tests run send() alone)
    const cloud = AB.kind === "cloud";
    // The outbox (backend.js) keeps a text message that couldn't go out; earlier ones waiting there go first.
    const OB = !images.length && !files.length ? AB.outbox : null;
    const seq = OB && OB.reserve ? await OB.reserve() : undefined;
    let draftId = "";
    if (!sid && OB) {
      if (!S.draftId) {  // written before the app was opened again and still waiting on this empty screen: the same new chat
        const left = (await OB.list()).filter((i) => !i.sid && !i.failed && i.draftId).pop();
        if (left && !S.draftId) S.draftId = left.draftId;
      }
      if (!S.draftId) S.draftId = "d-" + (seq || 0) + "-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 8);
      draftId = S.draftId;
    }
    const waiting = OB ? (await OB.list()).filter((i) => !i.failed).length : 0;
    const mid = AB.newId ? AB.newId() : undefined;
    let r = waiting ? { unreachable: true } : null;
    if (!r && cloud && !sid) {  // the first cloud chat
      const n = await api("/api/new", { detached: true });
      if (n && n.sid) {
        sid = n.sid;
        if (!S.sid) { setSid(n.sid); applyStatus(n); }  // still on the empty chat: open the one just made
      } else if (!n || !n.unreachable) { toast((n && n.error) || _("Could not open a new chat")); return; } else r = n;
    }
    // A message sent while working is passed to the work (ALICE sees it at the next step); it doesn't wait for the end.
    // It shows at once, and the box is free for the next one; what wasn't taken goes back into it.
    const early = !r && !text.startsWith("/");
    if (early) {
      echoSend(mid, sid, text, images, held);
      if (ta.value === draft) { ta.value = ""; autosize(ta); ta.blur(); }
      S.images = S.images.filter((x) => !images.includes(x));
      S.files = S.files.filter((x) => !held.includes(x));
      drawAttachments();
      updateComposer();
    }
    const giveBack = () => {  // the words to say, when it went back to a chat that is not the open one
      if (!early) return "";
      echoRefused(mid);
      if (S.sid === sid || !sid || (S.gone && S.gone.has(sid))) {
        ta.value = ta.value ? draft + "\n" + ta.value : draft;
        S.images = images.concat(S.images);
        S.files = held.concat(S.files);
        autosize(ta); drawAttachments(); updateComposer();
        return "";
      }
      if (!S.refused) S.refused = new Map();
      const d = S.refused.get(sid) || { text: "", images: [], files: [] };
      S.refused.set(sid, { text: [d.text, draft].filter(Boolean).join("\n"), images: d.images.concat(images), files: d.files.concat(held) });
      return _("Not sent. Your message is waiting in the chat you wrote it in.");
    };
    if (!r) r = await api("/api/send", { text, images, files, sid, client_message_id: mid });
    if (r && r.unreachable && OB && mid) {
      try { await OB.add({ id: mid, sid, draftId, text, seq }); }
      catch (e) { const away = giveBack(); toast(away || _("Could not save this message on the phone; the draft was kept")); return; }
      if (early) echoRefused(mid);  // it stands among the queued ones now
      if (waiting) OB.kick();
      else toast(_("Queued: it goes out when the connection is back"));
    } else if (!r || !r.ok) { const away = giveBack(); toast(away || (r && r.error) || _("could not send")); return; }
    else if (early) echoTaken(mid, r.sid);
    // Only what was sent is cleared: a new draft typed while it went out, or the next chat's text, stays editable.
    if (!early && ta.value === draft) { ta.value = ""; autosize(ta); ta.blur(); }
    S.images = S.images.filter((x) => !images.includes(x));
    S.files = S.files.filter((x) => !held.includes(x));
    drawAttachments();
    updateComposer();
  } finally {
    S.sending.delete(claimed);
  }
}
function drawAttachments() {
  const a = $("#att");
  if (!a) return;
  a.replaceChildren();
  a.hidden = !S.images.length && !S.files.length;
  S.images.forEach((b64, i) => {
    const w = el("span");
    const img = el("img");
    img.src = "data:image/png;base64," + b64;
    const x = el("button");
    x.setAttribute("aria-label", _("Remove the image"));
    x.appendChild(svg("x"));
    x.addEventListener("click", () => { S.images.splice(i, 1); drawAttachments(); updateComposer(); });
    w.append(img, x);
    a.appendChild(w);
  });
  for (const f of S.files) a.appendChild(attachChip(f, () => dropFile(f)));
}
// The + button: a photo goes through the gallery picker, any other file through the file picker (no accept filter:
// every kind can be attached).
async function attachMenu() {
  const pick = await pickSheet(_("Attach"), "", [
    ["image", _("Photo or image")],
    ["file", _("File"), _("PDF, Word, Excel, zip, sound, video or any other file")],
  ]);
  if (pick === "image") $("#imgPick").click();
  else if (pick === "file") $("#filePick").click();
}
function dropFile(f) { S.files = S.files.filter((x) => x !== f); drawAttachments(); updateComposer(); }
// Picked, dropped or pasted files, of any kind (attach.js).
function addFiles(files) {
  return attachFiles(files, { image: addImageBlob,
    add: (f) => { S.files.push(f); drawAttachments(); updateComposer(); const a = $("#att"); if (a) a.scrollLeft = a.scrollWidth; }, drop: dropFile, fail: (msg) => toast(msg) },
    { files: S.files.length, images: S.images.length });
}
// A file copied in another app, or put in by the keyboard (a GIF, a screenshot); and a drop, on a tablet or a computer.
document.addEventListener("paste", (e) => {
  if (!e.target || e.target.id !== "q") return;
  const files = attachDropped(e.clipboardData, (msg) => toast(msg));
  if (files.length) { e.preventDefault(); addFiles(files); }
});
document.addEventListener("dragover", (e) => { if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) e.preventDefault(); });
document.addEventListener("drop", (e) => {
  if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes("Files")) return;
  e.preventDefault();  // without it the browser would leave the page and open the file
  if (S.tab === "chat") addFiles(attachDropped(e.dataTransfer, (msg) => toast(msg)));
});
$("#filePick").addEventListener("change", (e) => {
  const fs = Array.from(e.target.files || []);
  e.target.value = "";
  addFiles(fs);
});
$("#imgPick").addEventListener("change", (e) => {
  const f = e.target.files && e.target.files[0];
  e.target.value = "";
  if (f) addFiles([f]);
});
const CLOUD_IMAGE = 700 * 1024;
function addImageBlob(f, other) {
  const img = new Image();
  img.onerror = () => { URL.revokeObjectURL(img.src); if (other) other(); };
  img.onload = () => {
    // Large photos are scaled down: 1600 px is enough for the model, and the upload is faster. The cloud takes a
    // picture of at most CLOUD_IMAGE bytes (alice/account/cloud_app.py MAX_IMAGE): smaller and plainer until it fits.
    const cloud = typeof AliceBackend !== "undefined" && AliceBackend.kind === "cloud";
    let b64 = "";
    for (const [side, q] of cloud ? [[1600, 0.85], [1280, 0.8], [1024, 0.75], [800, 0.7], [640, 0.6]] : [[1600, 0.85]]) {
      const k = Math.min(1, side / Math.max(img.width, img.height));
      const c = document.createElement("canvas");
      c.width = Math.round(img.width * k);
      c.height = Math.round(img.height * k);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      b64 = c.toDataURL("image/jpeg", q).split(",")[1];
      if (!cloud || b64.length * 3 / 4 <= CLOUD_IMAGE) break;
    }
    S.images.push(b64);
    URL.revokeObjectURL(img.src);
    drawAttachments();
    updateComposer();
  };
  img.src = URL.createObjectURL(f);
}

// Past chats: pinned ones on top; tap to open, long press to rename/pin/delete.
async function loadSessions() {
  const r = await api("/api/sessions");
  // an error (the backend down and no copy on the phone) keeps the list already shown instead of emptying it (#1292)
  if (Array.isArray(r)) S.sessions = r;
  else if (!S.sessions) S.sessions = [];
  drawChatHead();
}
function historySheet() {
  openSheet((c) => {
    c.append(el("h3", "", _("Chats")));
    const nw = el("button", "opt new");
    nw.append(svg("plus", "ic"), el("span", "l", _("New chat")));
    nw.addEventListener("click", () => { closeSheet(); newChat(); });
    c.appendChild(nw);
    if (movesHere()) {
      const cl = el("button", "opt new");
      cl.append(svg("cloud", "ic"), el("span", "l", _("Cloud chats")));
      cl.addEventListener("click", () => { closeSheet(); cloudChatsSheet(); });
      c.appendChild(cl);
    }
    const rows = [...S.sessions.filter((s) => s.pinned), ...S.sessions.filter((s) => !s.pinned)];
    if (!rows.length) c.appendChild(el("p", "sub", _("No chats yet.")));
    for (const s of rows) {
      const o = el("button", "opt");
      const l = el("span", "l");
      l.append(el("b", "", (s.pinned ? "• " : "") + (s.title || _("(empty)"))), el("small", "", rel(s.updated) + " · " + (s.cwd || "").split(/[\\/]/).pop()));
      o.appendChild(l);
      if (s.id === S.sid) o.appendChild(svg("check", "ck"));
      o.addEventListener("click", async () => {
        closeSheet();
        const r = await api("/api/resume", { id: s.id, detached: true });
        if (!r || !r.ok) return toast((r && r.error) || _("could not open"));
        setSid(r.sid);
        applyStatus(r);
        loadHistory();
      });
      let t = null;
      o.addEventListener("touchstart", () => { t = setTimeout(() => { haptic(20); closeSheet(); sessionMenu(s); }, 550); }, { passive: true });
      o.addEventListener("touchend", () => clearTimeout(t));
      o.addEventListener("touchmove", () => clearTimeout(t), { passive: true });
      o.addEventListener("contextmenu", (e) => { e.preventDefault(); closeSheet(); sessionMenu(s); });
      c.appendChild(o);
    }
    c.appendChild(el("p", "sub", AliceBackend.can("session/rename") ? _("Long-press: rename, pin, move or delete.") : _("Long-press: move or delete.")));
  });
}
/* Moving a chat between the computer and the account's cloud (#1055). The computer does it (/api/session/move,
   alice/app/chat_move.py), so it works while the phone is connected to her; the cloud alone can only say how. */
function movesHere() { return AliceBackend.kind !== "cloud" && AliceBackend.kind !== "web"; }
function moveOptions(s) {
  if (AliceBackend.kind === "web") return [];
  const cloud = AliceBackend.kind === "cloud", out = [];
  if (s.moved_to) { if (!cloud) out.push(["move", _("Where it continues"), _("Here it can only be read")]); }
  else if (cloud) out.push(["move", _("Continue on your computer"), _("The messages come over; the files stay in the cloud")]);
  else if (!s.main && !s.channel && !s.task && s.id !== DM.main) out.push(["move", _("Continue in the cloud"), _("It goes on with the computer off; the files stay there")]);
  return out;
}
async function moveChat(s) {
  if (!movesHere()) {
    return openSheet((c) => {
      c.append(el("h3", "", _("Continue on your computer")),
        el("p", "sub", _("Your computer brings the chat over. On the computer, open this chat's menu and press Continue on this PC. Or connect this app to your computer, then open Chats and Cloud chats.")));
      const row = el("div", "btns");
      row.append(btn("btn p", _("OK"), () => closeSheet()));
      c.append(row);
    });
  }
  let r = await api("/api/session/move", { id: s.id, to: "cloud" });
  if (r && r.code === "ask") {
    if (!(await confirmSheet(_("Continue this chat in the cloud?"), (r && r.error) || "", _("Continue in the cloud")))) return;
    toast(_("Moving the chat…"));
    r = await api("/api/session/move", { id: s.id, to: "cloud", agree: true });
  }
  if (!r || !r.ok) return toast((r && r.error) || _("Could not move the chat"));
  toast(_("It continues in the cloud: you find it there when this app is connected to the cloud, and on the computer."));
  if (s.id === S.sid) refreshOwnState();
  loadSessions();
}
// The account's cloud chats, for one to go on on the computer.
async function cloudChatsSheet() {
  const all = await api("/api/session/move");
  if (!all || !all.ok) return toast((all && all.error) || _("Could not load the cloud chats"));
  if (!all.signed_in) return toast(_("The computer isn't signed in to your ALICE account."));
  if (!all.chats.length) return toast(_("There are no cloud chats yet."));
  const id = await pickSheet(_("Cloud chats"), _("Pick one to continue on the computer. In the cloud it can then only be read."),
    all.chats.map((c) => [c.id, c.title || _("(empty)"), c.moved_to ? _("Continues on {name}", { name: c.moved_to.name || _("your computer") }) : rel(c.updated)]));
  if (!id) return;
  toast(_("Moving the chat…"));
  const r = await api("/api/session/move", { id, to: "pc" });
  if (!r || !r.ok) return toast((r && r.error) || _("Could not move the chat"));
  await dmResume(r.sid);
  loadSessions();
}
async function sessionMenu(s) {
  const v = await pickSheet(s.title || _("(empty)"), "", [
    ...(AliceBackend.can("session/rename") ? [["rename", _("Rename")]] : []),
    ...(AliceBackend.can("session/pin") ? [["pin", s.pinned ? _("Unpin") : _("Pin")]] : []),
    ...moveOptions(s), ["del", _("Delete")]]);
  if (v === "move") moveChat(s);
  if (v === "rename") renameSession(s);
  if (v === "pin") { await api("/api/session/pin", { id: s.id, pinned: !s.pinned }); loadSessions(); }
  if (v === "del" && await confirmSheet(_("Delete the chat?"), _("\"{title}\" will be deleted from history permanently.", { title: s.title || _("(empty)") }), _("Delete"), true)) {
    const r = await api("/api/session/delete", { id: s.id });
    if (!r || r.ok === false) return toast((r && r.error) || _("could not delete"));
    (S.gone || (S.gone = new Set())).add(s.id);
    if (s.id === S.sid) await newChat(); else loadSessions();
    takeRefused(s.id);
  }
}
function renameSession(s) {
  let inp;
  openSheet((c) => {
    c.append(el("h3", "", _("The chat's name")));
    inp = el("input", "field");
    inp.value = s.title || "";
    inp.placeholder = s.auto_title || _("Chat name");
    const row = el("div", "btns");
    const save = async () => {
      closeSheet();
      await api("/api/session/rename", { id: s.id, title: inp.value.trim() });
      loadSessions();
    };
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") save(); });
    row.append(btn("btn", _("Cancel"), () => closeSheet()), btn("btn p", _("Save"), save));
    c.append(inp, row);
    setTimeout(() => inp.focus(), 50);
  });
}

/* ================================================================== VOICE TYPING */
/* Three ways: the phone's speech recognition in the Android app (live text), the browser microphone on a secure connection,
   and when neither is there, the phone's voice recorder (a file), transcribed on the computer (/api/transcribe). */
let voice = null;
// put(text): where what was said goes; without it, into the chat and off
function voiceSheet(put) {
  if (!NATIVE && !(navigator.mediaDevices && window.isSecureContext && window.MediaRecorder)) { audioInto = put; $("#audioPick").click(); return; }
  voice = { put, text: "", partial: "", t0: Date.now(), timer: null, rec: null, chunks: [], stream: null };
  let wave, heard, info, root;
  openSheet((c) => {
    root = el("div", "voice");
    const top = el("div", "row");
    info = el("span", "", _("Listening · 0:00"));
    top.append(info, el("span", "", put ? _("Goes into the box when you stop talking") : _("Sends when you stop talking")));
    wave = el("div", "wave");
    for (let i = 0; i < 18; i++) wave.appendChild(el("i"));
    heard = el("div", "heard", "");
    const bottom = el("div", "row");
    const cancel = iconBtn("x", _("Cancel"), () => { stopVoice(false); closeSheet(); });
    const mic = el("div", "bigmic");
    mic.appendChild(svg("mic"));
    const ok = iconBtn("up", _("Send"), () => stopVoice(true));
    bottom.append(cancel, mic, ok);
    root.append(el("div", "grow"), top, wave, heard, el("div", "grow"), bottom);
    root.firstChild.style.display = "none";
    c.appendChild(root);
  });
  onSheetClosed = () => { if (voice) stopVoice(false); onSheetClosed = null; };
  voice.render = () => {
    const s = Math.round((Date.now() - voice.t0) / 1000);
    info.textContent = (voice.done ? _("Transcribing") : _("Listening")) + ` · ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    heard.replaceChildren(document.createTextNode(voice.text ? "“" + voice.text : (voice.partial ? "“" : "")));
    if (voice.partial) heard.appendChild(el("span", "", (voice.text ? " " : "") + voice.partial));
    if (voice.text || voice.partial) heard.appendChild(document.createTextNode("”"));
  };
  voice.level = (lv) => {
    const bars = $$("i", wave);
    bars.forEach((b, i) => { b.style.height = Math.max(6, Math.min(66, lv * 70 * (0.5 + Math.abs(Math.sin(Date.now() / 160 + i))))) + "px"; });
  };
  voice.timer = setInterval(() => voice && voice.render(), 250);
  if (NATIVE && NATIVE.listen) { NATIVE.listen(ALICE_LOCALE); return; }
  const asked = voice;  // cancelled before the permission came: its microphone is closed at once
  navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
    if (voice !== asked) return stream.getTracks().forEach((t) => t.stop());
    voice.stream = stream;
    const rec = new MediaRecorder(stream);
    voice.rec = rec;
    rec.ondataavailable = (e) => asked.chunks.push(e.data);  // the last piece comes after stopVoice let go
    rec.start(250);
    try {
      const ctx = new AudioContext();
      const an = ctx.createAnalyser();
      ctx.createMediaStreamSource(stream).connect(an);
      const buf = new Uint8Array(an.fftSize);
      const tick = () => {
        if (!voice || !voice.rec) return ctx.close();
        an.getByteTimeDomainData(buf);
        let m = 0;
        for (const x of buf) m = Math.max(m, Math.abs(x - 128));
        voice.level(m / 128);
        requestAnimationFrame(tick);
      };
      tick();
    } catch (e) { /* no visualization */ }
  }).catch(() => { if (voice !== asked) return; stopVoice(false); closeSheet(); toast(_("Microphone permission wasn't given")); });
}
// The Android app sends speech recognition events here.
window.aliceVoice = (ev) => {
  if (CALL && CALL.listening) return callVoice(ev);
  if (!voice) return;
  if (ev.type === "partial") voice.partial = ev.text || "";
  else if (ev.type === "final") { voice.text = ((voice.text ? voice.text + " " : "") + (ev.text || "")).trim(); voice.partial = ""; }
  else if (ev.type === "level") voice.level(Math.max(0, Math.min(1, ev.level || 0)));
  else if (ev.type === "error") { toast(ev.text || _("Couldn't make out the audio")); if (!voice.text) { stopVoice(false); closeSheet(); return; } }
  else if (ev.type === "end") { if (voice.text) { stopVoice(true); return; } }
  voice.render();
};
async function stopVoice(sendIt) {
  const v = voice;
  if (!v) return;
  voice = null;
  clearInterval(v.timer);
  if (NATIVE && NATIVE.listen) {
    try { if (sendIt) NATIVE.stopListening(); else NATIVE.cancelListening(); } catch (e) { /* yok */ }
    const text = (v.text + " " + v.partial).trim();
    closeSheet();
    if (sendIt && text) (v.put || putAndSend)(text);
    return;
  }
  if (v.rec) {
    const done = new Promise((res) => { v.rec.onstop = res; });
    try { v.rec.stop(); } catch (e) { /* zaten durdu */ }
    await done;
    v.stream.getTracks().forEach((t) => t.stop());
  }
  closeSheet();
  if (!sendIt || !v.chunks.length) return;
  transcribeAndSend(new Blob(v.chunks, { type: v.rec.mimeType || "audio/webm" }), v.put);
}
let audioInto = null;
$("#audioPick").addEventListener("change", (e) => {
  const f = e.target.files && e.target.files[0];
  e.target.value = "";
  if (f) transcribeAndSend(f, audioInto);
});
async function transcribeAndSend(blob, put) {
  toast(_("Transcribing…"));
  const sid = S.sid;
  const b64 = await new Promise((res) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1] || ""); r.readAsDataURL(blob); });
  const r = await api("/api/transcribe", { audio: b64, mime: blob.type || "audio/webm" });
  if (!r || !r.ok || !r.text) return toast((r && r.error) || _("Couldn't make out the audio"));
  if (!put && S.sid !== sid) {  // said to the chat before: written down here, but not sent to this one
    const ta = $("#q");
    if (ta) { ta.value = (ta.value ? ta.value + " " : "") + r.text; autosize(ta); updateComposer(); }
    return toast(_("You opened another chat meanwhile, so it wasn't sent"));
  }
  (put || putAndSend)(r.text);
}
function putAndSend(text) {
  const ta = $("#q");
  if (!ta) return;
  ta.value = (ta.value ? ta.value + " " : "") + text;
  autosize(ta);
  updateComposer();
  send();
}

/* ================================================================== PROJELER */
const PST = { planning: _("planning"), running: _("working"), review: _("in review"), needs_you: _("waiting for you"), done: _("done"), stopped: _("stopped"), failed: _("failed") };
const MST = { running: _("working"), planning: _("planning"), review: _("awaiting review"), asking: _("asking"), waiting: _("waiting"), done: _("approved"),
  failed: _("failed"), stopped: _("stopped"), idle: _("idle") };
async function loadProjects() {
  const rows = await api("/api/projects");
  if (!Array.isArray(rows)) return;  // no list (the computer can't be reached): the badge and the questions stay
  S.projects = rows;
  const waiting = S.projects.filter((p) => p.questions || (p.members || []).some((m) => m.status === "review")).length;
  const b = $("#projBadge");
  b.hidden = !waiting;
  b.textContent = waiting;
  if (S.tab === "proj" && !STACK.proj.length) drawProjects();
  const top = STACK.proj[STACK.proj.length - 1];
  if (S.tab === "proj" && top && top.refresh && !typingIn(document.body)) top.refresh();
  updateBellBadge();
}
function renderProjects() {}  // dm-create.js has it
function drawProjects() {}  // dm-create.js has it
// A question of a team is answered once: not by a second tap, not from the box a new drawing made, not from the other
// screen that shows it. A refused answer can be sent again.
const ANSWERED = new Set();
async function answerProject(pid, qid, text) {
  const key = pid + ":" + qid;
  if (ANSWERED.has(key)) return false;
  ANSWERED.add(key);
  const r = await api("/api/project/action", { id: pid, action: "answer", name: qid, text });
  if (!r || !r.ok) { ANSWERED.delete(key); toast((r && r.error) || _("failed")); return false; }
  return true;
}
function askBox(pid, q) {
  const box = el("div", "ask");
  const p = el("div");
  p.append(el("b", "", _("{name} asks: ", { name: q.member || "Alice" })), document.createTextNode(q.text));
  const row = el("div", "ans");
  const inp = keepTyped(el("input"), "project:" + pid + ":" + q.id);
  inp.placeholder = _("Your answer…");
  const go = el("button", "", _("Send"));
  const sendIt = async () => {
    const t = inp.value.trim();
    if (!t || !(await answerProject(pid, q.id, t))) return;
    toast(_("Answer sent"));
    loadProjects();
  };
  go.addEventListener("click", sendIt);
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") sendIt(); });
  row.append(inp, go);
  box.append(p, row);
  return box;
}
function openProject(p) {
  push("proj", p.title || _("Project"), (body, entry) => {
    entry.at = "scenes\n" + p.id;  // its address on the web (web-address.js)
    let read = false;
    const draw = async () => {
      const d = await api("/api/project?id=" + encodeURIComponent(p.id));
      if (!d || !d.id) {  // what was read stays; a page that never loaded says why
        if (!read) body.replaceChildren(el("div", "empty", (d && d.error) || _("Could not open the project")), btn("btn", _("Try again"), draw));
        return;
      }
      read = true;
      body.replaceChildren();
      const head = el("div", "meta");
      head.style.marginTop = "0";
      const [done, total] = d.progress || [0, 0];
      head.append(el("span", "st st-" + d.status, PST[d.status] || d.status), el("span", "", total ? _("{done}/{total} jobs approved", { done: done, total: total }) : ""));
      body.appendChild(head);
      if (d.goal && !d.goal.startsWith((d.title || "").replace(/[….]+$/, ""))) body.appendChild(el("p", "goal", d.goal));
      for (const q of (d.questions || []).filter((x) => !x.answer)) body.appendChild(askBox(p.id, q));
      body.appendChild(el("div", "lbl", _("Team")));
      const lead = el("button", "mem");
      const la = el("span", "av"); la.style.background = colorOf("Alice"); la.textContent = "A";
      const ll = el("span", "l"); ll.append(el("b", "", "Alice"), el("small", "", _("Plans, leads, reviews")));
      lead.append(la, ll);
      lead.addEventListener("click", () => openMember(p, { name: "alice", status: d.lead && d.lead.status, task: _("Lead") }));
      body.appendChild(lead);
      const memRow = (m, host) => {
        const ended = wvAgentEnded(m);
        const r = el("button", "mem" + (ended ? " ended" : ""));
        const a = el("span", "av", m.name[0].toUpperCase());
        a.style.background = colorOf(m.name);
        a.appendChild(el("i", "dot s-" + m.status));
        const l = el("span", "l");
        const model = wvAgentModel(m);
        l.append(el("b", "", model ? `${m.name} · ${model}` : m.name), el("small", "", ended ? m.task || "" : m.last || m.task || ""));
        r.append(a, l, el("span", "s s-" + m.status, ended ? wvAgentEnd(m) : MST[m.status] || m.status));
        r.addEventListener("click", () => { haptic(); openMember(p, m); });
        host.appendChild(r);
      };
      const groups = wvTeamGroups(d.members);
      for (const m of groups.live) memRow(m, body);
      if (groups.ended.length) {  // ended agents fold away: they no longer run a model
        const fold = el("details", "mem-ended");
        fold.open = !!entry.endedOpen;
        fold.addEventListener("toggle", () => { entry.endedOpen = fold.open; });
        fold.appendChild(el("summary", "lbl", _("Ended ({n})", { n: groups.ended.length })));
        for (const m of groups.ended) memRow(m, fold);
        body.appendChild(fold);
      }
      const acts = el("div", "btns");
      if (d.active) acts.appendChild(btn("btn d", _("Stop"), async () => { if (await confirmSheet(_("Stop the project?"), _("The running agents stop; you can resume them later."), _("Stop"), true)) projAct(p.id, "stop", ""); }));
      else if (d.status !== "done") acts.appendChild(btn("btn", _("Resume"), () => projAct(p.id, "resume", "")));
      body.appendChild(acts);
    };
    entry.refresh = draw;
    draw();
    const t = setInterval(() => { if (STACK.proj[STACK.proj.length - 1] === entry && !document.hidden && !typingIn(body)) draw(); }, 6000);
    entry.onClose = () => clearInterval(t);
  }, _("Projects"));
}
async function projAct(id, action, name, text) {
  const r = await api("/api/project/action", { id, action, name, text: text || "" });
  if (!r || !r.ok) { toast((r && r.error) || _("failed")); return false; }
  if (r.note && !["send", "answer"].includes(action)) toast(r.note);
  const top = STACK.proj[STACK.proj.length - 1];
  if (top && top.refresh) top.refresh();
  loadProjects();
  return true;
}
function openMember(p, m) {
  push("proj", m.name === "alice" ? "Alice" : m.name, (body, entry) => {
    entry.pg.appendChild((() => {
      const say = el("div", "say");
      const inp = el("input");
      inp.placeholder = m.name === "alice" ? _("Write to Alice…") : _("Write to {name}: it continues where it left off…", { name: m.name });
      const go = btn("round", null, async () => {
        const t = inp.value.trim();
        if (!t) return;
        inp.value = "";
        if (!(await projAct(p.id, "send", m.name, t)) && !inp.value) inp.value = t;
      }, "up");
      go.setAttribute("aria-label", _("Send"));
      inp.setAttribute("aria-label", inp.placeholder);
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter") go.click(); });
      say.append(inp, go);
      return say;
    })());
    let read = false;
    const draw = async () => {
      const d = await api(`/api/project?id=${encodeURIComponent(p.id)}&member=${encodeURIComponent(m.name)}`);
      if (!d || !d.id) {  // what was read stays; a page that never loaded says why
        if (!read) body.replaceChildren(el("div", "empty", (d && d.error) || _("Could not open the project")), btn("btn", _("Try again"), draw));
        return;
      }
      // At the end it follows what comes; further up something is being read, and it stays there.
      const at = read && body.scrollHeight - body.scrollTop - body.clientHeight > 40 ? body.scrollTop : -1;
      body.replaceChildren();
      const mem = d.member || (d.members || []).find((x) => x.name === m.name) || m;
      if (mem.task) body.appendChild(el("p", "goal", mem.task));
      if (mem.status === "review") {
        const rv = el("div", "review");
        rv.appendChild(el("p", "", _("The work is done and awaiting review. Alice is reviewing too; you can make the call if you like.")));
        const fb = keepTyped(el("textarea"), "review:" + p.id + ":" + m.name);
        fb.placeholder = _("If you want changes, what's missing?");
        const row = el("div", "btns");
        row.append(btn("btn", _("Request changes"), async () => { const t = fb.value.trim(); if (!t) { fb.focus(); return toast(_("Write what's missing first")); } if (await projAct(p.id, "revise", m.name, t)) delete TYPED["review:" + p.id + ":" + m.name]; }),
          btn("btn acc", _("Approve"), () => projAct(p.id, "approve", m.name)));
        rv.append(fb, row);
        body.appendChild(rv);
      }
      const hist = (mem.history || d.history || []).slice(-40);
      if (!hist.length) body.appendChild(el("div", "empty", _("No messages yet")));
      for (const it of hist) {
        const f = el("div", "feed-item");
        if (it.type === "tool") { f.append(el("div", "who", verb(it.name)), el("div", "tx mono", (it.summary || "").slice(0, 200))); f.querySelector(".tx").style.fontSize = "12.5px"; }
        else {
          f.appendChild(el("div", "who", it.type === "user" ? (it.from || _("task")) : (m.name === "alice" ? "Alice" : m.name)));
          const tx = el("div", "tx");
          tx.innerHTML = md(it.text || "");
          f.appendChild(tx);
        }
        body.appendChild(f);
      }
      body.scrollTop = at < 0 ? body.scrollHeight : at;
      read = true;
    };
    entry.refresh = draw;
    draw();
    const t = setInterval(() => { if (STACK.proj[STACK.proj.length - 1] === entry && !document.hidden && !typingIn(body)) draw(); }, 5000);
    entry.onClose = () => clearInterval(t);
  }, p.title && p.title.length < 18 ? p.title : _("Project"));
}

/* ================================================================== COMPUTER */
let shotUrl = null, shotTimer = null, viewerTimer = null, apps = null;
function renderPc() {
  const v = $("#v-pc");
  if (STACK.pc.length) return;
  v.replaceChildren();
  const hd = el("div", "hd");
  const h1 = el("h1", "", pcHost());
  h1.id = "pcName";
  const mode = btn("pill-btn", _("Automatic"), pcModeSheet, "bolt");
  mode.id = "pcMode";
  hd.append(h1, mode);
  const body = el("div", "scroll");
  body.id = "pcBody";
  const hero = el("button", "hero");
  hero.id = "hero";
  hero.setAttribute("aria-label", _("Open the screen full size"));
  const img = el("img");
  img.alt = "";
  img.hidden = true;
  const none = ALICE_WEB ? el("div", "none", _("Your computer's screen")) : el("div", "none lu-loading", _("Loading the screen…"));
  const ov = el("div", "ov");
  const g = el("div", "grow");
  g.append(el("b", "", ""), el("small", "stale", ALICE_WEB ? "" : _("connecting")));
  const ex = el("span", "ex");
  ex.appendChild(svg("expand"));
  ov.append(g, ex);
  hero.append(img, none, ov);
  hero.addEventListener("click", () => { haptic(); openViewer(); });
  const tele = el("div", "tele");
  tele.id = "tele";
  for (const [k, label] of [["cpu", "CPU"], ["ram", "RAM"], ["gpu", "GPU"], ["gpu_temp", _("Temperature")]]) {
    const c = el("div");
    c.dataset.k = k;
    c.append(el("span", "", label), document.createElementNS("http://www.w3.org/2000/svg", "svg"), el("b", "", "–"));
    c.children[1].setAttribute("class", "sp");
    c.children[1].setAttribute("viewBox", "0 0 54 20");
    tele.appendChild(c);
  }
  const np = el("div", "nowp");
  np.id = "nowp";
  np.hidden = true;
  const wins = el("div");
  wins.id = "wins";
  const cmd = el("div", "cmd");
  const inp = el("input");
  inp.id = "cmdIn";
  inp.placeholder = _("Type, open or copy on the computer");
  inp.setAttribute("enterkeyhint", "go");
  cmd.append(svg("type"), inp);
  const cacts = el("div", "cmd-acts");
  cacts.id = "cmdActs";
  inp.addEventListener("input", drawCmdActs);
  inp.addEventListener("focus", () => { document.body.classList.add("kb"); if (!apps) api("/api/remote/apps").then((r) => { apps = r.apps || []; drawCmdActs(); }); });
  inp.addEventListener("blur", () => setTimeout(() => document.body.classList.remove("kb"), 150));
  // Enter is always _("Type on the computer") (it used to press the first button: when the word looked like an app name,
  // "Open: …" ran instead of typing).
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); const f = $("#cmdType"); if (f) f.click(); } });
  const banner = el("div", "banner");
  banner.id = "shutBanner";
  banner.hidden = true;
  banner.append(el("span", "", _("The computer shuts down in 60 seconds.")), btn("", _("Cancel it"), async () => { if (await remote("cancel_shutdown")) banner.hidden = true; }));
  const power = el("div", "power");
  power.append(
    btn("", _("Lock"), () => remote("lock")),
    btn("", _("Sleep"), async () => { if (await confirmSheet(_("Put it to sleep?"), _("The computer sleeps, and so does ALICE."), _("Sleep"))) remote("sleep"); }),
    btn("", "HUD", () => remote("hud")),
    btn("d", _("Shut down"), async () => {
      if (await confirmSheet(_("Shut down the computer?"), _("It shuts down after 60 seconds; you can cancel in that time."), _("Shut down"), true) && await remote("shutdown")) banner.hidden = false;
    }),
  );
  body.append(hero, tele, np, wins, cmd, cacts, banner, power);
  v.append(hd, body);
  refreshPc();
  grabShot();
  clearInterval(shotTimer);
  shotTimer = setInterval(() => { if (S.tab === "pc" && !document.hidden && $("#viewer").hidden) grabShot(); }, 4000);
}
async function remote(action, extra) {
  const r = await api("/api/remote/action", Object.assign({ action }, extra || {}));
  if (!r || !r.ok) { toast((r && r.error) || _("failed")); return false; }
  if (r.text && r.text !== _("ok")) toast(r.text);  // a plain "ok" needs no toast
  return true;
}
async function pcModeSheet() {
  const cur = (S.remote && S.remote.forced) || "auto";
  const v = await pickSheet(_("Mode"), _("Automatic: it switches by itself while a game, flight or code is open."),
    [["auto", _("Automatic")], ["normal", _("Normal")], ["dev", _("Development")], ["flight", _("Flight"), _("Talks only about the flight")], ["quiet", _("Quiet"), _("Notifications are muted")]], cur);
  if (!v) return;
  const r = await api("/api/system/action", { action: "mode", mode: v });
  if (!r || r.ok === false) toast((r && r.error) || _("the mode didn't change"));
  setTimeout(refreshPc, 500);
}
function spark(svgEl, vals, cls) {
  svgEl.setAttribute("class", "sp" + (cls ? " " + cls : ""));
  svgEl.replaceChildren();
  if (!vals || vals.length < 2) return;
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const span = Math.max(hi - lo, 8);
  const pts = vals.map((v, i) => `${(i * 54 / (vals.length - 1)).toFixed(1)},${(18 - ((v - lo) / span) * 16).toFixed(1)}`).join(" ");
  const pl = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  pl.setAttribute("points", pts);
  svgEl.appendChild(pl);
}
// on the web the status is of the server ALICE runs on, whose name and load say nothing about the person's computer
const pcHost = () => (!ALICE_WEB && S.remote && S.remote.host) || _("Computer");
async function refreshPc() {
  const s = await api("/api/remote/status");
  if (!s || s.ok === false) return;
  S.remote = s;
  const name = $("#pcName");
  if (name) name.textContent = pcHost();
  const MN = { auto: _("Automatic"), normal: _("Normal"), dev: _("Development"), flight: _("Flight"), quiet: _("Quiet") };
  const pm = $("#pcMode");
  if (pm) { pm.replaceChildren(svg("bolt"), document.createTextNode(MN[s.forced || "auto"] || _("Automatic"))); }
  for (const c of $$("#tele > div")) {
    const k = c.dataset.k, v = ALICE_WEB ? null : s[k];
    const temp = k === "gpu_temp";
    const lvl = v == null ? "" : temp ? (v >= 90 ? "c" : v >= 80 ? "w" : "") : (v >= 95 ? "c" : v >= 85 ? "w" : "");
    const b = c.children[2];
    b.className = lvl;
    b.replaceChildren(document.createTextNode(v == null ? "–" : Math.round(v)));
    if (v != null) b.appendChild(el("small", "", temp ? "°" : "%"));
    spark(c.children[1], ALICE_WEB ? null : (s.series || {})[k], lvl);
  }
  const np = $("#nowp");
  if (np) {
    const pl = ALICE_WEB ? null : s.playing;
    np.hidden = !pl;
    if (pl) {
      np.replaceChildren();
      np.classList.toggle("paused", pl.status !== "playing");
      const eq = el("span", "eq");
      eq.append(el("i"), el("i"), el("i"));
      const l = el("span", "l");
      l.append(el("b", "", pl.title || pl.artist || _("Playing")), el("small", "", pl.title ? pl.artist || pl.app || "" : pl.app || ""));
      const c = el("span", "c");
      const pp = btn("pp", null, () => remote("play_pause").then(() => setTimeout(refreshPc, 600)), pl.status === "playing" ? "pause" : "play");
      pp.setAttribute("aria-label", pl.status === "playing" ? _("Pause") : _("Resume"));
      c.append(iconBtn("skipb", _("Previous"), () => remote("previous")), pp, iconBtn("skipf", _("Next"), () => remote("next").then(() => setTimeout(refreshPc, 900))));
      np.append(eq, l, c);
    }
  }
  const hero = $("#hero");
  if (hero) $("b", hero).textContent = ALICE_WEB ? "" : s.app || "";
  if (S.tab === "more" && !STACK.more.length) drawMoreTop();
  drawChatHead();
  loadWindows();
}
async function loadWindows() {
  const w = $("#wins");
  if (!w || ALICE_WEB) return;
  const r = await api("/api/remote/windows");
  const rows = (r && r.windows) || [];
  w.replaceChildren();
  if (!rows.length) return;
  w.appendChild(el("div", "lbl", "")).append(el("span", "", _("Open windows")), el("span", "", _("tap: bring to front")));
  for (const x of rows.slice(0, 6)) {
    const b = el("button", "win");
    const ap = el("span", "ap", (x.app || "?")[0].toUpperCase());
    ap.style.background = colorOf(x.app);
    const l = el("span", "l");
    l.append(el("b", "", x.app), el("small", "", x.title === x.app ? (x.minimized ? _("minimized") : "") : x.title));
    b.append(ap, l);
    if (x.active) b.appendChild(el("span", "fg", _("in front")));
    b.addEventListener("click", async () => { haptic(); if (await remote("focus", { title: x.title })) setTimeout(() => { loadWindows(); grabShot(); }, 600); });
    w.appendChild(b);
  }
}
function drawCmdActs() {
  const box = $("#cmdActs"), t = ($("#cmdIn") || {}).value || "";
  if (!box) return;
  box.replaceChildren();
  const text = t.trim();
  if (!text) return;
  const low = text.toLocaleLowerCase(ALICE_LOCALE);
  const looksUrl = /\.[a-z]{2,}(\/|$)/i.test(text) || /^https?:/i.test(text);
  const hit = looksUrl ? text : (apps || []).find((a) => a.toLocaleLowerCase(ALICE_LOCALE).startsWith(low)) || (apps || []).find((a) => a.toLocaleLowerCase(ALICE_LOCALE).includes(low));
  const clear = () => { $("#cmdIn").value = ""; drawCmdActs(); };
  if (hit) box.appendChild(btn("p", _("Open: ") + hit, async () => { if (await remote("open", { target: hit })) clear(); }));
  const typeBtn = btn(hit ? "" : "p", _("Type on the computer"), async () => { if (await remote("type", { text })) clear(); });
  typeBtn.id = "cmdType";
  box.appendChild(typeBtn);
  box.appendChild(btn("", _("Type + Enter"), async () => { if (await remote("type", { text, enter: true })) clear(); }));
  box.appendChild(btn("", _("Copy to the clipboard"), async () => { if (await remote("clipboard", { text })) clear(); }));
}
async function grabShot(target) {
  if (ALICE_WEB) return false;  // no screen where ALICE runs
  try {
    const r = await AliceBackend.fetch("/api/remote/screen");
    if (!r.ok) throw new Error(String(r.status));
    const url = URL.createObjectURL(await r.blob());
    const imgs = [$("#hero img"), target].filter(Boolean);
    for (const i of imgs) { i.src = url; i.hidden = false; }
    if (shotUrl) URL.revokeObjectURL(shotUrl);
    shotUrl = url;
    const none = $("#hero .none");
    if (none) none.hidden = true;
    const sm = $("#hero small");
    if (sm) { sm.className = ""; sm.textContent = _("live · ") + new Date().toLocaleTimeString(ALICE_LOCALE, { hour: "2-digit", minute: "2-digit", second: "2-digit" }); }
    return true;
  } catch (e) {
    const none = $("#hero .none");
    if (none) { none.hidden = false; none.classList.remove("lu-loading"); none.textContent = _("Could not get the screen. The computer may be locked or asleep."); }
    const hi = $("#hero img");
    if (hi && !hi.getAttribute("src")) hi.hidden = true;
    const sm = $("#hero small");
    if (sm) { sm.className = "stale"; sm.textContent = _("no screen"); }
    return false;
  }
}
function openViewer() {
  const v = $("#viewer");
  atStay(v);
  v.hidden = false;
  atEnter(v, undefined, "grow");  // the live screen grows into place; it fades away when closed (.at-scrim)
  history.pushState({ viewer: 1 }, "");
  const img = $("img", v);
  const tick = async () => { if (!v.hidden && !document.hidden) { if (await grabShot(img)) $("#viewerInfo").textContent = _("Live · ") + new Date().toLocaleTimeString(ALICE_LOCALE) + _(" · tap: click, hold: right-click, two fingers: scroll"); } };
  tick();
  clearInterval(viewerTimer);
  viewerTimer = setInterval(tick, 1000);
}
function closeViewer() {
  const v = $("#viewer");
  clearInterval(viewerTimer);
  v.classList.remove("at-enter");  // closed while still growing in: the way out wins
  atLeave(v, () => { v.hidden = true; });
}
$("#viewer").classList.add("at-scrim");
/* Touch control on the live screen: tap = click, long press = right click, two-finger scroll = wheel. The screen used to
   be view-only and touching did nothing. Since the image is fitted into its box (object-fit: contain), the touched
   point is converted to a 0-1 fraction of the image after removing the margins. */
function viewerPoint(img, cx, cy) {
  const r = img.getBoundingClientRect(), nw = img.naturalWidth, nh = img.naturalHeight;
  if (!nw || !nh) return null;
  const k = Math.min(r.width / nw, r.height / nh), w = nw * k, h = nh * k;
  const x = (cx - r.left - (r.width - w) / 2) / w, y = (cy - r.top - (r.height - h) / 2) / h;
  return x >= 0 && x <= 1 && y >= 0 && y <= 1 ? { x, y } : null;
}
(function viewerTouch() {
  const img = $("#viewer img");
  let t0 = 0, sx = 0, sy = 0, moved = false, two = false, lastY = 0, acc = 0, timer = null, longDone = false;
  const refresh = () => setTimeout(() => grabShot(img), 350);
  img.addEventListener("touchstart", (e) => {
    two = e.touches.length >= 2;
    const t = e.touches[0];
    t0 = Date.now(); sx = t.clientX; sy = t.clientY; moved = false; longDone = false; acc = 0;
    lastY = two ? (e.touches[0].clientY + e.touches[1].clientY) / 2 : t.clientY;
    clearTimeout(timer);
    if (!two) timer = setTimeout(async () => {  // long press: right click
      if (moved) return;
      const p = viewerPoint(img, sx, sy);
      if (!p) return;
      longDone = true; haptic(30);
      if (await remote("click", { x: p.x, y: p.y, button: "right" })) refresh();
    }, 550);
  }, { passive: true });
  img.addEventListener("touchmove", (e) => {
    const t = e.touches[0];
    if (Math.hypot(t.clientX - sx, t.clientY - sy) > 12) { moved = true; clearTimeout(timer); }
    if (e.touches.length >= 2) {
      two = true;
      const y = (e.touches[0].clientY + e.touches[1].clientY) / 2;
      acc += lastY - y; lastY = y;
      const steps = Math.trunc(acc / 40);
      if (steps) {
        acc -= steps * 40;
        const p = viewerPoint(img, (e.touches[0].clientX + e.touches[1].clientX) / 2, y) || { x: 0.5, y: 0.5 };
        remote("scroll", { x: p.x, y: p.y, dy: steps }).then(refresh);
      }
    }
  }, { passive: true });
  img.addEventListener("touchend", async (e) => {
    clearTimeout(timer);
    if (two || moved || longDone || e.touches.length) return;
    if (Date.now() - t0 > 550) return;
    const p = viewerPoint(img, sx, sy);
    if (!p) return;
    haptic(10);
    if (await remote("click", { x: p.x, y: p.y })) refresh();
  });
})();
$("#viewerClose").addEventListener("click", () => { closeViewer(); });

/* ================================================================== NOTIFICATIONS */
// Waiting for approval: actions ALICE asks permission for, its multiple-choice questions and the projects' questions. The tab badge is the total.
const PERM_TEXT = {
  run_command: _("I want to run this command:"), write_file: _("I want to write to a file:"), edit_file: _("I want to edit a file:"),
  multi_edit: _("I want to edit a file:"), file_ops: _("I want to do this with files:"), apply_patch: _("I want to apply a patch to files:"),
  process_kill: _("I want to close a program:"), computer: _("I want to do this on the screen:"), ui_act: _("I want to do this in a window:"),
  browser: _("I want to do this in the browser:"), http_request: _("I want to send this request:"),
};
function addPending(ev, kind) {
  if (!ev || !ev.id || S.pending.has(ev.id)) return;
  S.pending.set(ev.id, Object.assign({ kind, at: Date.now() / 1000 }, ev));
  updateBellBadge();
  if (CALL && ev.sid && ev.sid === CALL.sid) { haptic(60); drawCall(); }
  if (S.tab === "bell") renderBell();
  if (document.hidden && NATIVE && NATIVE.notify) {
    try { NATIVE.notify(_("ALICE asks for approval"), kind === "choice" ? ev.question : (PERM_TEXT[ev.name] || _("Asks for permission")) + " " + (ev.summary || ""), "perm-" + ev.id); } catch (e) { /* yok */ }
  }
}
function dropPending(id) {
  if (!S.pending.delete(id)) return;
  updateBellBadge();
  if (CALL) drawCall();
  if (S.tab === "bell") renderBell();
}
/* Task approvals (alice/core/tasks.py): when a background task needs a decision. The computer has the same box;
   answered on one, it drops from the other. While the app is closed the Android service posts the notification from the alert event. */
async function loadTaskAsks() {
  const r = await api("/api/tasks/approvals");
  if (!r || !Array.isArray(r.approvals)) return;
  const known = new Set(S.taskAsks.map((a) => a.id));
  S.taskAsks = r.approvals;
  const fresh = S.taskAsks.filter((a) => !known.has(a.id));
  if (fresh.length && S.tasksRead && document.hidden && NATIVE && NATIVE.notify) {
    try { NATIVE.notify(_("Waiting for approval · {task}", { task: fresh[0].task || _("Task") }), fresh[0].title, "task-" + fresh[0].id); } catch (e) { /* yok */ }
  }
  S.tasksRead = true;  // what the first list holds is not news; what comes into an empty one later is
  updateBellBadge();
  if (S.tab === "bell" && !STACK.bell.length && (fresh.length || known.size !== S.taskAsks.length)) renderBell();
}
function drawTaskAsks(body) {
  for (const a of S.taskAsks) {
    const box = el("div", "ask2 task");
    box.append(who(_("Task · ") + (a.task || ""), a.ts), el("p", "", a.title));
    if (a.body) box.appendChild(el("code", "", a.body));
    if (a.action) {
      const det = el("details", "ta-act");
      det.append(el("summary", "", _("Done if you approve")), el("code", "", a.action));
      box.appendChild(det);
    }
    const answer = async (decision, reply) => {
      box.classList.add("done");
      const r = await api("/api/tasks/action", { action: "answer", id: a.id, decision, reply: reply || "" });
      if (!r || r.ok === false) { box.classList.remove("done"); return toast((r && r.error) || _("failed")); }
      haptic(15);
      toast(decision === "approve" ? _("Approved, ALICE is doing it") : decision === "reject" ? _("Denied") : _("Answer sent"));
      S.taskAsks = S.taskAsks.filter((x) => x.id !== a.id);
      updateBellBadge();
      renderBell();
    };
    const acts = el("div", "acts");
    acts.append(btn("go", _("Approve"), () => answer("approve")), btn("no", _("Deny"), () => answer("reject")));
    const ans = el("div", "ans");
    const inp = keepTyped(el("input"), "task:" + a.id);
    inp.placeholder = _("Write an answer or a change");
    const go = btn("", _("Send"), () => { const t = inp.value.trim(); if (t) answer("reply", t); });
    ans.append(inp, go);
    box.append(acts, ans);
    body.appendChild(box);
  }
}
function updateBellBadge() {}  // dm.js has it
function renderBell() {}  // dm.js has it
function who(text, ts) {
  const w = el("div", "who");
  const img = el("img");
  img.src = aliceAt("/static/alice.png");
  img.alt = "";
  w.append(img, document.createTextNode(text));
  if (ts) w.appendChild(el("span", "t", rel(ts)));
  return w;
}
// The answers to a question of hers: one tap, or several picks and Send when it takes several.
function choiceOpts(p, done) {
  const opts = el("div", "opts" + (p.multi ? " many" : ""));  // of several, filled means picked
  const picked = p.picked || (p.picked = new Set());
  const say = async (answer) => {
    if (done) done(true);
    const r = await api("/api/choice", { id: p.id, answer });
    if (!r || r.ok === false) { if (done) done(false); return toast((r && r.error) || _("Could not send")); }  // still to be answered
    dropPending(p.id);
  };
  for (const o of p.options || []) {
    const b = btn(picked.has(o) ? "on" : "", String(o).split(" — ")[0], () => {
      if (!p.multi) return say(o);
      picked.has(o) ? picked.delete(o) : picked.add(o);
      b.classList.toggle("on", picked.has(o));
      b.setAttribute("aria-pressed", String(picked.has(o)));
    });
    if (p.multi) b.setAttribute("aria-pressed", String(picked.has(o)));
    opts.appendChild(b);
  }
  return { opts, send: (more) => { const t = [...picked, more || ""].filter(Boolean).join(", "); if (t) say(t); } };
}
async function drawPending(body) {
  drawTaskAsks(body);
  const items = [...S.pending.values()].sort((a, b) => b.at - a.at);
  for (const p of items) {
    const box = el("div", "ask2");
    if (p.kind === "choice") {
      box.append(who(_("ALICE asks"), p.at), el("p", "", p.question));
      const { opts, send } = choiceOpts(p, (on) => box.classList.toggle("done", on));
      const ans = el("div", "ans");
      const inp = keepTyped(el("input"), "choice:" + p.id);
      inp.placeholder = _("Write another answer");
      const go = btn("", _("Send"), () => send(inp.value.trim()));
      ans.append(inp, go);
      box.append(opts, ans);
    } else {
      const send = p.risk === "send";
      box.appendChild(who("ALICE · " + (send ? _("will send it out") : verb(p.name)), p.at));
      const txt = el("p");
      txt.textContent = send ? _("I'll send this:") : (PERM_TEXT[p.name] || _("I want to do this:"));
      box.append(txt, el("code", "", p.summary || p.name));
      const acts = el("div", "acts");
      const answer = async (a) => { box.classList.add("done"); const r = await api("/api/permission", { id: p.id, answer: a }); if (!r || r.ok === false) { box.classList.remove("done"); return toast((r && r.error) || _("failed")); } dropPending(p.id); };
      acts.append(btn("go", send ? _("Send") : _("Allow"), () => answer("y")), btn("no", _("Deny"), () => answer("n")));
      if (!send && p.risk !== "danger" && !p.pill) acts.appendChild(btn("more", _("Always in this session ›"), () => answer("a")));
      box.appendChild(acts);
    }
    body.appendChild(box);
  }
  const asking = S.projects.filter((x) => x.questions);
  for (const p of asking) {
    const d = await api("/api/project?id=" + encodeURIComponent(p.id));
    for (const q of ((d && d.questions) || []).filter((x) => !x.answer)) {
      const box = el("div", "ask2");
      box.append(who(_("Project · {title}", { title: p.title || "" }), p.updated), el("p", "", (q.member ? _("{name} asks: ", { name: q.member }) : "") + q.text));
      const ans = el("div", "ans");
      const inp = keepTyped(el("input"), "project:" + p.id + ":" + q.id);
      inp.placeholder = _("Your answer…");
      const go = btn("", _("Send"), async () => {
        const t = inp.value.trim();
        if (!t || !(await answerProject(p.id, q.id, t))) return;
        box.classList.add("done");
        loadProjects();
      });
      ans.append(inp, go);
      box.appendChild(ans);
      body.appendChild(box);
    }
  }
  if (!body.children.length) body.appendChild(el("div", "empty", _("Nothing waiting. It shows here when ALICE waits for permission or an answer") + (NATIVE ? _(" and you get a notification on your phone.") : ".")));
}
async function drawEvents(body, warnOnly) {
  const s = await api("/api/remote/status");
  if (!s || s.ok === false) return;
  S.remote = s;
  const evs = (s.events || []).filter((e) => !warnOnly || e.severity === "warn" || e.severity === "critical");
  body.replaceChildren();
  if (!evs.length) { body.appendChild(el("div", "empty", warnOnly ? _("No warnings.") : ALICE_WEB ? _("No events yet. Important things pile up here.") : _("No events yet. Important things on the computer pile up here while the core runs."))); return; }
  let day = null, tl = null;
  for (const e of evs) {
    const d = new Date(e.ts * 1000);
    const today = new Date();
    const label = d.toDateString() === today.toDateString() ? _("Today") : d.toDateString() === new Date(today - 86400000).toDateString() ? _("Yesterday")
      : d.toLocaleDateString(ALICE_LOCALE, { day: "numeric", month: "long" });
    if (label !== day) { day = label; body.appendChild(el("div", "day", label)); tl = el("div", "tl"); body.appendChild(tl); }
    const it = el("div", "tli " + (e.severity || ""));
    it.append(el("time", "", hhmm(e.ts)), el("b", "", e.title));
    if (e.body && e.body !== e.title) it.appendChild(el("small", "", e.body));
    tl.appendChild(it);
  }
}

/* ================================================================== theme (the More screen itself is in dm-more.js) */
function theme() { try { return localStorage.getItem("alice-theme") || "system"; } catch (e) { return "system"; } }
function applyTheme() {
  const t = theme();
  if (t === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.dataset.theme = t;
  // the browser's bars follow the choice too, not only the phone's setting (m.html has one colour for each)
  for (const m of $$('meta[name="theme-color"]')) m.content = (t === "system" ? /dark/.test(m.media) : t === "dark") ? "#191919" : "#ffffff";
  try { if (NATIVE && NATIVE.setTheme) NATIVE.setTheme(t); } catch (e) { /* yok */ }
}

/* ================================================================== CALL */
/* A voice call between the phone and ALICE. The phone listens with speech recognition (Android app), what is said goes to the
   computer; ALICE's answer is turned into speech on the computer sentence by sentence and played here (without audio the phone reads it in its own voice).
   Tapping the circle in the middle while ALICE speaks silences it and switches to listening. */
let CALL = null;
const CALL_END_TEXT = { missed: _("Missed call"), declined: _("Call declined"), hangup: _("Call ended"), silence: _("You were silent; the call ended") };
function callUI() {
  let root = $("#call");
  if (!root) {
    root = el("div", "call");
    root.id = "call";
    document.body.appendChild(root);
  }
  return root;
}
function fmtDur(s) { return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`; }
function drawCall() {
  const c = CALL;
  const root = callUI();
  if (!c) { root.hidden = true; root.replaceChildren(); document.body.classList.remove("in-call"); return; }
  root.hidden = false;
  document.body.classList.add("in-call");
  root.replaceChildren();
  root.className = "call " + c.state + (c.outbound ? " outbound" : "") + (c.mode ? " m-" + c.mode : "");
  const top = el("div", "c-top");
  const title = c.state === "ringing" ? (c.outbound ? _("ALICE is calling") : _("Calling…")) : "ALICE";
  const sub = c.state === "ringing" ? (c.reason || _("Voice call")) : fmtDur((Date.now() - c.t0) / 1000);
  top.append(el("b", "", title), el("small", "c-time", sub));
  const orb = el("button", "c-orb");
  orb.setAttribute("aria-label", c.mode === "speaking" ? _("Interrupt and talk") : _("Talk"));
  const img = el("img");
  img.src = aliceAt("/static/alice.png");
  img.alt = "";
  orb.append(el("i", "r1"), el("i", "r2"), img);
  orb.addEventListener("click", () => { if (c.state === "active") { haptic(14); bargeIn(); } });
  const perm = [...S.pending.values()].find((p) => p.sid && p.sid === c.sid);
  const mode = el("div", "c-mode", c.state === "ringing" ? "" : perm ? (perm.kind === "choice" ? _("ALICE asks") : _("Waiting for your approval")) : { listening: c.muted ? _("Microphone off") : _("Listening"), thinking: _("Thinking…"),
    speaking: _("Speaking · tap to interrupt"), idle: "" }[c.mode || "idle"] || "");
  const said = el("div", "c-said", c.caption || "");
  const heard = el("div", "c-heard", c.heard ? "“" + c.heard + "”" : "");
  const mid = el("div", "c-mid");
  mid.append(orb, mode, said, heard);
  if (perm) mid.appendChild(callPermission(perm));
  const bar = el("div", "c-bar");
  if (c.state === "ringing" && c.outbound) {
    bar.append(callBtn("x", _("Deny"), "red", () => { api("/api/call/decline", { id: c.id }); endCall("declined"); }),
      callBtn("phone", _("Open"), "green", () => answerCall()));
  } else {
    bar.append(callBtn("mic", c.muted ? _("Unmute") : _("Quiet"), c.muted ? "on" : "", () => toggleMute()),
      callBtn("phone", _("Close"), "red hang", () => hangup()),
      callBtn("type", _("Type"), "", () => typeInCall()));
  }
  root.append(top, mid, bar);
}
function callBtn(icon, label, cls, fn) {
  const w = el("div", "c-btn " + (cls || ""));
  const b = el("button");
  b.setAttribute("aria-label", label);
  b.appendChild(svg(icon));
  b.addEventListener("click", () => { haptic(12); fn(); });
  w.append(b, el("small", "", label));
  return w;
}
function callPermission(p) {
  const box = el("div", "c-perm");
  box.append(el("small", "", PERM_TEXT[p.name] || _("Asks for permission")), el("code", "", p.summary || p.question || ""));
  if (p.kind === "choice") {  // a question, not a permission: "y" was sent as its answer
    const { opts, send } = choiceOpts(p);
    box.appendChild(opts);
    if (p.multi) box.appendChild(btn("btn p", _("Send"), () => send()));
    return box;
  }
  const say = async (answer) => {  // it stays until the answer has arrived
    if (p.answering) return;  // one answer per question; kept on the question, as a redraw makes new buttons
    p.answering = true;
    const r = await api("/api/permission", { id: p.id, answer });
    p.answering = false;
    if (!r || r.ok === false) return toast((r && r.error) || _("failed"));
    dropPending(p.id);
  };
  const row = el("div", "btns");
  row.append(btn("btn", _("Deny"), () => say("n")),
    btn("btn p", _("Allow"), () => say("y")));
  box.appendChild(row);
  return box;
}
// Who hears a call that has no live voice: the phone's own speech recognition, or the browser's microphone (web-mic.js).
const ears = () => (NATIVE && NATIVE.listen ? NATIVE : ALICE_WEB ? webEars : null);
function newCall(id, opts) {
  CALL = Object.assign({ id, state: "active", outbound: false, reason: "", queue: [], turn: 0, turnDone: 0, endAfter: false,
    mode: "thinking", caption: "", heard: "", text: "", listening: false, muted: false, silence: 0, t0: Date.now(), sid: "",
    audio: new Audio(), timer: null }, opts || {});
  CALL.audio.preload = "auto";
  CALL.timer = setInterval(() => { const t = $("#call .c-time"); if (t && CALL && CALL.state === "active") t.textContent = fmtDur((Date.now() - CALL.t0) / 1000); }, 1000);
  try { if (NATIVE && NATIVE.keepScreen) NATIVE.keepScreen(true); else if (ALICE_WEB) webAwake(true); } catch (e) { /* yok */ }
  drawCall();
}
async function startCall() {
  if (CALL) return drawCall();
  const canLive = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  if (!canLive && (!NATIVE || !NATIVE.listen)) return toast(_("A voice call needs microphone permission"));
  newCall("", { state: "ringing", outbound: false });
  const c = CALL;
  liveAudio(c);  // the audio player is unlocked by a tap (the browser blocks audio started later)
  const r = await api("/api/call/start", {});
  if (CALL !== c) { if (r && r.ok) api("/api/call/hangup", { id: r.id }); return; }  // hung up while it was being set up
  if (!r || !r.ok) { endCall(); return toast((r && r.error) || _("Could not call")); }
  CALL.id = r.id;
  CALL.state = "active";
  CALL.outbound = !!r.outbound;
  CALL.t0 = Date.now();
  CALL.sid = r.sid || "";
  CALL.live = !!r.live;
  if (CALL.live) { CALL.mode = "thinking"; startLiveMic(CALL); }
  drawCall();
  // The greeting may have arrived before the "call started" answer: handle the waiting events once the id is known.
  const early = CALL.early || [];
  CALL.early = [];
  for (const ev of early) if (ev.id === r.id) (handlers[ev.type] || (() => {}))(ev);
}
function incomingCall(ev) {
  if (CALL && CALL.id === ev.id) return;
  if (CALL) return;
  newCall(ev.id, { state: "ringing", outbound: true, reason: ev.reason || "", caption: ev.text || "" });
  CALL.mode = "idle";
  // If the app is in the background the notification rings; ringing here too would ring twice.
  if (!document.hidden) { try { if (NATIVE && NATIVE.ring) NATIVE.ring(true); else if (ALICE_WEB) webRing(true); else haptic(400); } catch (e) { /* yok */ } }
  drawCall();
}
async function answerCall() {
  const c = CALL;
  if (!c || c.answering) return;  // a second tap would open a second microphone
  c.answering = true;
  try { if (NATIVE && NATIVE.ring) NATIVE.ring(false); else if (ALICE_WEB) webRing(false); } catch (e) { /* yok */ }
  liveAudio(c);
  const r = await api("/api/call/answer", { id: c.id });
  if (CALL !== c) return;  // hung up meanwhile: no microphone for a call that is over
  if (!r || r.ok === false) { endCall(); return toast((r && r.error) || _("Could not open the call")); }
  c.state = "active";
  c.t0 = Date.now();
  if (r.live) { c.live = true; c.mode = "thinking"; startLiveMic(c); return drawCall(); }
  if (!ears()) toast(_("Listening needs the Android app; you'll still hear ALICE"));
  // The first sentence may have arrived before this answer and started playing (or even finished).
  if (c.mode === "speaking") return drawCall();
  if (c.queue.length) return playNext();
  if (c.played) return startCallListening();
  c.mode = "thinking";
  drawCall();
}
function callState(ev) {
  if (earlyEvent(ev)) return;
  if (!CALL || ev.id !== CALL.id) {
    if (!CALL && ev.state === "active" && ev.outbound === false) return;  // a call opened from another device
    return;
  }
  if (ev.state === "ended") return endCall(ev.end_reason);
  if (ev.state === "active" && CALL.state !== "active") { CALL.state = "active"; CALL.t0 = Date.now(); }
  if (ev.sid) CALL.sid = ev.sid;
  if (CALL.live && ev.live === false && CALL.state === "active") liveOver(CALL);
  if (ev.lines && ev.lines.length && !CALL.caption) CALL.caption = ev.lines.filter((l) => l.who === "alice").map((l) => l.text).pop() || "";
  drawCall();
}
function earlyEvent(ev) {
  if (!CALL || CALL.id) return false;
  (CALL.early = CALL.early || []).push(ev);
  return true;
}
function callAudio(ev) {
  if (earlyEvent(ev)) return;
  const c = CALL;
  if (!c || ev.id !== c.id || ev.turn < c.turn) return;
  c.queue.push(ev);
  if (c.listening) stopCallListening();
  if (c.mode !== "speaking") playNext();
}
function callTurnDone(ev) {
  if (earlyEvent(ev)) return;
  const c = CALL;
  if (!c || ev.id !== c.id || ev.turn < c.turn) return;
  c.turnDone = ev.turn;
  c.endAfter = !!ev.end;
  if (c.mode !== "speaking" && !c.queue.length) afterSpeech();
}
function playNext() {
  const c = CALL;
  if (!c) return;
  const seg = c.queue.shift();
  if (!seg) {
    if (c.turnDone >= c.turn) afterSpeech();
    else { c.mode = "thinking"; drawCall(); }
    return;
  }
  c.mode = "speaking";
  c.played = true;
  c.caption = seg.turn === c.capTurn ? (c.caption + " " + seg.text).trim() : seg.text;
  c.capTurn = seg.turn;
  c.heard = "";
  drawCall();
  const next = () => { if (CALL === c && c.mode === "speaking") playNext(); };
  if (seg.audio) {
    c.audio.onended = next;
    c.audio.onerror = () => speakText(seg.text, next);
    // verified by cookie when served by the computer; the app's backend puts the key in the address
    c.audio.src = AliceBackend.url(`/api/call/audio?id=${encodeURIComponent(c.id)}&n=${seg.n}`, { key: true });
    c.audio.play().catch(() => speakText(seg.text, next));
  } else speakText(seg.text, next);
}
// If the computer couldn't make the audio, the phone's own voice; without that the text stays on screen for its reading time.
function speakText(text, done) {
  if (NATIVE && NATIVE.speak) {
    window.aliceSpoke = () => { window.aliceSpoke = null; done(); };
    try {
      if (NATIVE.voiceLanguage) NATIVE.voiceLanguage(S.status.speech_tag || ALICE_LOCALE);
      NATIVE.speak(text);
      return;
    } catch (e) { /* yok */ }
  }
  if (ALICE_WEB && webSpeak(text, done)) return;
  setTimeout(done, Math.min(8000, 600 + text.length * 55));
}
function afterSpeech() {
  const c = CALL;
  if (!c) return;
  if (c.state !== "active") { c.mode = "idle"; return drawCall(); }
  if (c.endAfter) { setTimeout(() => hangup(), 400); return; }
  startCallListening();
}
function startCallListening() {
  const c = CALL;
  if (!c) return;
  c.mode = "listening";
  c.text = "";
  c.heard = "";
  drawCall();
  if (c.muted || !ears()) return;
  c.listening = true;
  try { ears().listen(ALICE_LOCALE); } catch (e) { c.listening = false; }
}
function stopCallListening() {
  const c = CALL;
  if (!c || !c.listening) return;
  c.listening = false;
  try { ears().cancelListening(); } catch (e) { /* yok */ }
}
function callVoice(ev) {
  const c = CALL;
  if (!c) return;
  if (ev.type === "partial") { c.heard = ((c.text ? c.text + " " : "") + (ev.text || "")).trim(); return drawCallHeard(); }
  if (ev.type === "final") { c.text = ((c.text ? c.text + " " : "") + (ev.text || "")).trim(); c.heard = c.text; return drawCallHeard(); }
  if (ev.type === "level") return levelOrb(ev.level || 0);
  if (ev.type === "deaf") {  // no microphone, or no key to write it down with: the call goes on in writing
    c.listening = false;
    c.muted = true;
    toast(ev.text);
    return drawCall();
  }
  if (ev.type === "error" || ev.type === "end") {
    c.listening = false;
    const text = (c.text || c.heard || "").trim();
    if (text) { c.silence = 0; return sayInCall(text); }
    if (c.muted || c.mode !== "listening") return;
    c.silence += 1;
    if (c.silence >= 4) { toast(CALL_END_TEXT.silence); return hangup(); }
    setTimeout(() => { if (CALL === c && c.mode === "listening" && !c.listening) startCallListening(); }, 250);
  }
}
function drawCallHeard() {
  const h = $("#call .c-heard");
  if (h && CALL) h.textContent = CALL.heard ? "“" + CALL.heard + "”" : "";
}
function levelOrb(lv) {
  const o = $("#call .c-orb");
  if (o) o.style.setProperty("--lv", String(Math.max(0, Math.min(1, lv))));
}
async function sayInCall(text, typed = false) {
  const c = CALL;
  if (!c) return;
  if (c.live) {
    c.heard = text;
    c.mode = "thinking";
    drawCall();
    const r = await api("/api/call/say", { id: c.id, text, typed });
    if (CALL === c && (!r || !r.ok)) { toast((r && r.error) || _("Could not send")); liveMode(c); }
    return;
  }
  c.mode = "thinking";
  c.heard = text;
  c.queue = [];
  c.turn += 1;  // delayed sentences of an old turn aren't read out
  drawCall();
  const r = await api("/api/call/say", { id: c.id, text, typed });
  if (CALL !== c) return;
  if (!r || !r.ok) { toast((r && r.error) || _("Could not send")); return startCallListening(); }
  c.turn = r.turn;
}
function bargeIn() {
  const c = CALL;
  if (!c) return;
  if (c.live) {
    liveClear(c);
    if (c.id) api("/api/call/interrupt", { id: c.id });
    c.muted = false;
    return liveMode(c);
  }
  c.queue = [];
  try { c.audio.pause(); } catch (e) { /* yok */ }
  try { if (NATIVE && NATIVE.stopSpeaking) NATIVE.stopSpeaking(); else if (ALICE_WEB) webHush(); } catch (e) { /* yok */ }
  c.turn += 1;
  if (c.muted) { c.muted = false; }
  startCallListening();
}
function toggleMute() {
  const c = CALL;
  if (!c) return;
  c.muted = !c.muted;
  if (c.live && !c.nativeMic) return drawCall();  // the microphone stream sends silence while muted
  if (c.muted) stopCallListening();
  if (!c.muted && c.mode === "listening") startCallListening();
  else drawCall();
}
function typeInCall() {
  let inp;
  openSheet((box) => {
    box.append(el("h3", "", _("Write to ALICE")));
    inp = el("input", "field");
    inp.placeholder = _("What you want to say…");
    const go = () => { const t = inp.value.trim(); closeSheet(); if (t) { stopCallListening(); sayInCall(t, true); } };
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
    const row = el("div", "btns");
    row.append(btn("btn", _("Cancel"), () => closeSheet()), btn("btn p", _("Send"), go));
    box.append(inp, row);
    setTimeout(() => inp.focus(), 50);
  });
}
function hangup() {
  const c = CALL;
  if (!c) return;
  if (c.id) api("/api/call/hangup", { id: c.id });
  endCall("hangup");
}
function callEnded(ev) {
  if (CALL && ev.id === CALL.id) endCall(ev.reason);
  else if (!CALL && ev.reason === "missed") toast(_("Missed call: ") + (ev.text || "ALICE"));
}
function endCall(reason) {
  const c = CALL;
  if (!c) return;
  CALL = null;
  clearInterval(c.timer);
  stopLiveMic(c);
  liveClear(c);
  try { if (c.out) c.out.close(); } catch (e) { /* yok */ }
  try { c.audio.pause(); } catch (e) { /* yok */ }
  try { if (NATIVE) { NATIVE.ring && NATIVE.ring(false); NATIVE.stopSpeaking && NATIVE.stopSpeaking(); NATIVE.keepScreen && NATIVE.keepScreen(false); } } catch (e) { /* yok */ }
  if (c.listening) { try { ears().cancelListening(); } catch (e) { /* yok */ } }
  if (ALICE_WEB) { webHush(); webRing(false); webAwake(false); webEars.close(); }
  drawCall();
  if (reason && reason !== "hangup") toast(CALL_END_TEXT[reason] || _("Call ended"));
  else if (c.state === "active") toast(_("Call ended · ") + fmtDur((Date.now() - c.t0) / 1000));
  loadSessions();
}
// The Android app sends it here when opened from a notification with _("Open") or _("Deny").
window.aliceCallIntent = async (it) => {
  const cur = await api("/api/call");
  if (!cur || !cur.id || (it.id && cur.id !== it.id) || cur.state === "ended") return toast(_("The call is gone"));
  if (it.action === "decline") { api("/api/call/decline", { id: cur.id }); if (CALL) endCall("declined"); return; }
  if (cur.state === "ringing") {
    if (!CALL) incomingCall({ id: cur.id, reason: cur.reason, text: (cur.lines || [])[0] ? cur.lines[0].text : "" });
    if (it.action === "answer") answerCall();
  } else if (!CALL) resumeCall();
};
// If the page reloads, go back to the running call.
async function resumeCall() {
  const cur = await api("/api/call");
  if (!cur || !cur.id || cur.state === "ended" || CALL) return;
  if (cur.state === "ringing" && cur.outbound) return incomingCall({ id: cur.id, reason: cur.reason, text: "" });
  if (cur.state === "active" && cur.live) {
    newCall(cur.id, { state: "active", outbound: cur.outbound, t0: (cur.answered || cur.started) * 1000, live: true, mode: "listening" });
    CALL.caption = (cur.lines || []).filter((l) => l.who === "alice").map((l) => l.text).pop() || "";
    startLiveMic(CALL);
    return;
  }
  if (cur.state === "active" && ears()) {
    newCall(cur.id, { state: "active", outbound: cur.outbound, t0: (cur.answered || cur.started) * 1000 });
    CALL.caption = (cur.lines || []).filter((l) => l.who === "alice").map((l) => l.text).pop() || "";
    startCallListening();
  }
}

/* Live call (the same path as the voice assistant on the computer): the microphone streams to the computer as 16 kHz PCM
   in ~120 ms chunks, ChatGPT Realtime listens and speaks; ALICE's voice comes in call_pcm chunks and plays without gaps through WebAudio.
   The phone's echo canceller removes the echo, so the user can interrupt while ALICE speaks. */
// Safari plays a sound that comes later only from a player that a tap has started, and speaks only after a tap: both are
// begun, silent, in the tap that opens the call.
const CALL_SILENCE = "data:audio/wav;base64,UklGRnQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YVAAAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgA==";
function callTapped(c) {
  c.audio.src = CALL_SILENCE;
  c.audio.play().catch(() => {});
  if (window.speechSynthesis) speechSynthesis.speak(new SpeechSynthesisUtterance(""));
}
function liveAudio(c) {
  if (c.out) return c.out;
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return null;
  try { c.out = new AC({ sampleRate: 24000 }); } catch (e) { c.out = new AC(); }
  c.next = 0;
  c.srcs = [];
  if (ALICE_WEB) callTapped(c);
  return c.out;
}
function callPcm(ev) {
  if (earlyEvent(ev)) return;
  const c = CALL;
  if (!c || ev.id !== c.id) return;
  const ctx = liveAudio(c);
  if (!ctx) return;
  if (c.nativeMic) stopCallListening();  // the recognizer would take her voice for yours; liveMode listens again
  if (ctx.state === "suspended") ctx.resume();
  const bin = atob(ev.pcm || "");
  const n = bin.length >> 1;
  if (!n) return;
  const buf = ctx.createBuffer(1, n, 24000);
  const ch = buf.getChannelData(0);
  for (let i = 0; i < n; i++) {
    let v = bin.charCodeAt(2 * i) | (bin.charCodeAt(2 * i + 1) << 8);
    if (v >= 32768) v -= 65536;
    ch[i] = v / 32768;
  }
  const src = ctx.createBufferSource();
  src.buffer = buf;
  src.connect(ctx.destination);
  const fresh = !c.next || c.next < ctx.currentTime;
  const t = fresh ? ctx.currentTime + 0.25 : c.next;  // new speech: a short buffer against network jitter
  src.start(t);
  c.next = t + buf.duration;
  c.srcs.push(src);
  src.onended = () => {
    c.srcs = c.srcs.filter((x) => x !== src);
    if (c.srcs.length || CALL !== c) return;
    clearTimeout(c.quietT);  // a short pause between sentences doesn't hand the turn to the user
    c.quietT = setTimeout(() => { if (CALL === c && !(c.srcs && c.srcs.length)) liveMode(c); }, 700);
  };
  c.played = true;
  if (c.mode !== "speaking") { c.mode = "speaking"; drawCall(); }
}
function liveClear(c) {
  for (const s of c.srcs || []) { try { s.onended = null; s.stop(); } catch (e) { /* yok */ } }
  c.srcs = [];
  c.next = 0;
}
/* The computer gave up the live voice and the call goes on the other way: her sentences come as audio files, the phone
   writes down what you say. What was still playing or waiting belonged to the live voice; without this the call stood
   there "listening" and heard nothing. */
function liveOver(c) {
  if (!c.live) return;
  stopLiveMic(c);
  liveClear(c);
  clearTimeout(c.quietT);
  stopCallListening();
  c.live = c.nativeMic = false;
  c.mode = "thinking";
  if (c.queue.length) playNext();
  // her sentence about it may never come (the stream was cut): listen all the same
  setTimeout(() => { if (CALL === c && c.state === "active" && c.mode === "thinking" && !c.turn && !c.queue.length) startCallListening(); }, 8000);
}
function liveMode(c) {
  const m = (c.srcs && c.srcs.length) ? "speaking" : "listening";
  if (c.nativeMic && m === "listening") { if (!c.listening) startCallListening(); return; }
  if (c.mode !== m) { c.mode = m; drawCall(); }
}
/* If the live microphone doesn't work (the WebView gives no audio): the phone's speech recognition listens, the text goes to the
   live session, and ALICE still answers with live voice. */
function liveNativeMic(c, msg) {
  if (!c || c.nativeMic || CALL !== c) return;
  stopLiveMic(c);
  if (!ears()) { toast(_("Can't get the microphone audio")); return; }
  c.nativeMic = true;
  toast(msg);
  if (!(c.srcs && c.srcs.length)) startCallListening();
}
function callText(ev) {
  if (earlyEvent(ev)) return;
  const c = CALL;
  if (!c || ev.id !== c.id) return;
  if (ev.who === "alice") { c.caption = ev.text || ""; c.heard = ""; drawCall(); return; }
  c.heard = ev.text || "";
  if (c.mode !== "speaking") c.mode = "thinking";
  drawCall();
}
function micSender(c) {
  let inflight = 0;
  return (b64) => {
    if (inflight > 6) return;  // the network is clogged: piling up old audio grows the delay
    inflight++;
    api("/api/call/mic", { id: c.id, pcm: b64 }).then((r) => {
      inflight--;
      if (r && r.ok === false && r.live === false && CALL === c) liveOver(c);
    });
  };
}
function startNativeMic(c) {
  if (!NATIVE || !NATIVE.micStart) return false;
  const send = micSender(c);
  window.aliceMic = (ev) => {
    if (CALL !== c || !c.live || !ev || !ev.pcm) return;
    c.micFrames = (c.micFrames || 0) + 1;
    send(c.muted ? ev.pcm.replace(/[^=]/g, "A") : ev.pcm);  // susturulduysa sessizlik
    if (c.mode !== "speaking") levelOrb(c.muted ? 0 : (ev.lv || 0) * 2);
  };
  window.aliceMicPermission = (ok) => { if (CALL === c && ok && !c.mic) startLiveMic(c); };
  let ok = false;
  try { ok = !!NATIVE.micStart(); } catch (e) { ok = false; }
  if (!ok) { window.aliceMic = null; return false; }
  c.mic = { native: true };
  return true;
}
async function startLiveMic(c) {
  if (startNativeMic(c)) {
    setTimeout(() => { if (CALL === c && c.mic && !c.micFrames) liveNativeMic(c, _("Couldn't get the microphone audio; going on with the phone's speech recognition")); }, 4000);
    return;
  }
  if (!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)) {
    // Old app + home network (http): no live microphone. If permission is pending (micStart false), do nothing.
    if (NATIVE && NATIVE.micStart) return;
    return liveNativeMic(c, _("Update the phone app for the live microphone; using speech recognition for now"));
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
  } catch (e) {
    if (CALL !== c) return;
    // what is said turns into text and still goes to the live session
    return liveNativeMic(c, _("Couldn't open the microphone; going on with the phone's speech recognition"));
  }
  if (CALL !== c) { stream.getTracks().forEach((t) => t.stop()); return; }
  const AC = window.AudioContext || window.webkitAudioContext;
  let ctx;
  // The device's own sample rate: in some WebViews a 16 kHz context gets silence from the microphone. Resampled to 16 kHz here.
  ctx = new AC();
  if (ctx.state === "suspended") ctx.resume().catch(() => {});
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(1024, 1, 1);
  const step = ctx.sampleRate / 16000;
  let pos = 0, pend = new Int16Array(4096), len = 0, inflight = 0, lvT = 0;
  const flush = () => {
    if (!len) return;
    const bytes = new Uint8Array(pend.buffer, 0, len * 2);
    let bin = "";
    for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    len = 0;
    if (inflight > 6) return;  // the network is clogged: piling up old audio grows the delay
    inflight++;
    api("/api/call/mic", { id: c.id, pcm: btoa(bin) }).then((r) => {
      inflight--;
      if (r && r.ok === false && r.live === false && CALL === c) liveOver(c);
    });
  };
  proc.onaudioprocess = (e) => {
    if (CALL !== c || !c.live) return;
    c.micFrames = (c.micFrames || 0) + 1;
    const inp = e.inputBuffer.getChannelData(0);
    let peak = 0;
    for (; pos < inp.length; pos += step) {
      const v = Math.max(-1, Math.min(1, inp[pos | 0]));
      if (Math.abs(v) > peak) peak = Math.abs(v);
      if (len < pend.length) pend[len++] = c.muted ? 0 : v * 32767;
    }
    pos -= inp.length;
    const now = Date.now();
    if (now - lvT > 80) { lvT = now; if (c.mode !== "speaking") levelOrb(c.muted ? 0 : peak * 2); }
    if (len >= 1920) flush();  // 120 ms
  };
  src.connect(proc);
  proc.connect(ctx.destination);  // ScriptProcessor doesn't run unless connected; its output is silent
  c.mic = { stream, ctx, proc };
  setTimeout(() => { if (CALL === c && c.mic && !c.micFrames) liveNativeMic(c, _("Couldn't get the microphone audio; going on with the phone's speech recognition")); }, 4000);
  if (c.mode === "thinking" && !c.played) drawCall();
}
function stopLiveMic(c) {
  const m = c && c.mic;
  if (!m) return;
  c.mic = null;
  if (m.native) {
    window.aliceMic = null;
    try { NATIVE.micStop(); } catch (e) { /* yok */ }
    return;
  }
  try { m.proc.onaudioprocess = null; m.proc.disconnect(); } catch (e) { /* yok */ }
  try { m.stream.getTracks().forEach((t) => t.stop()); } catch (e) { /* yok */ }
  try { m.ctx.close(); } catch (e) { /* yok */ }
}

/* ================================================================== workflows
   Runs of the workflow engine: a line in the chat while one works, and a page with its phases and agents. Everything a
   run says is untrusted text and only goes into textContent. */
const WFM = { runs: new Map(), open: new Map(), cards: new Map(), box: null, tick: 0, touched: new Map(), timer: 0, at: 0,
  touch: -1e6, busy: false, again: false };
const WF_ST = { queued: _("Queued"), running: _("Working"), done: _("Done"), failed: _("Error"),
  cached: _("Kept from the earlier run"), stopped: _("Stopped") };
const wfKnown = (s) => (Object.prototype.hasOwnProperty.call(WF_ST, s) ? s : "");
const wfLabel = (s) => (wfKnown(s) ? WF_ST[s] : String(s || ""));
function wfTok(n) { return n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e4 ? `${Math.round(n / 1000)}k` : `${(n / 1000).toFixed(1)}k`; }
function wfTime(run, secs, running) {
  const s = Math.max(0, Math.round((secs || 0) + (running ? (performance.now() - run._at) / 1000 : 0)));
  return s < 60 ? _("{secs} s", { secs: s }) : s < 3600 ? _("{m} min {s} s", { m: Math.floor(s / 60), s: s % 60 })
    : _("{h} h {m} min", { h: Math.floor(s / 3600), m: Math.floor((s % 3600) / 60) });
}
const wfAgents = (run) => (run.phases || []).flatMap((p) => p.agents || []);
const wfOver = (agents) => agents.filter((a) => a.status !== "queued" && a.status !== "running").length;
function wfRuns() {
  const num = (r) => Number((/\d+/.exec(r.id) || [0])[0]);
  return [...WFM.runs.values()].sort((a, b) => num(b) - num(a) || String(b.id).localeCompare(String(a.id)));
}
function wfPut(run) { run._at = performance.now(); run._new = true; WFM.runs.set(run.id, run); }
function onWorkflow(ev) {
  if (!ev.id || (ev.sid && S.sid && ev.sid !== S.sid)) return;
  WFM.touched.set(ev.id, ++WFM.tick);
  WFM.at = performance.now();
  wfPut(ev);
  wfSoon();
}
function wfSoon() { if (!WFM.timer) WFM.timer = setTimeout(() => { WFM.timer = 0; wfDraw(); }, 500); }
async function loadWorkflows() {
  if (WFM.busy) { WFM.again = true; return; }
  WFM.busy = true;
  const from = WFM.tick, sid = S.sid;
  let r = null;
  try { r = await api("/api/workflows?sid=" + encodeURIComponent(sid || "")); } finally { WFM.busy = false; }
  WFM.at = performance.now();
  if (WFM.again) { WFM.again = false; setTimeout(loadWorkflows, 50); }
  if (!r || !Array.isArray(r.runs) || sid !== S.sid) return;
  const mine = r.runs.filter((x) => x.id && (!x.sid || !sid || x.sid === sid));
  const listed = new Set(mine.map((x) => x.id));
  const newer = (id) => (WFM.touched.get(id) || 0) > from;  // an event that came meanwhile is newer than the list
  for (const id of [...WFM.runs.keys()]) if (!listed.has(id) && !newer(id)) WFM.runs.delete(id);
  for (const run of mine) if (!newer(run.id)) wfPut(run);
  wfDraw();
}
function wfReset() {
  WFM.runs.clear();
  WFM.open.clear();
  WFM.touched.clear();
  wfDraw();
  loadWorkflows();
}
function wfDraw() {
  wfLine();
  if (!WFM.box || !WFM.box.isConnected) return;
  // A redraw between finger down and finger up would swallow the tap.
  if (performance.now() - WFM.touch < 600) { wfSoon(); return; }
  const runs = wfRuns(), box = WFM.box;
  for (const [id, c] of WFM.cards) if (!WFM.runs.has(id)) { c.remove(); WFM.cards.delete(id); }
  const none = $(".empty", box);
  if (none) none.remove();
  if (!runs.length) box.appendChild(el("div", "empty", _("No workflows in this chat.")));
  runs.forEach((run, i) => {
    const old = WFM.cards.get(run.id);
    if (old && !run._new) return;
    run._new = false;
    const c = wfCard(run);
    if (old) old.replaceWith(c); else box.insertBefore(c, box.children[i] || null);
    WFM.cards.set(run.id, c);
  });
}
// The user's own choice is kept by key, so a redrawn card opens the same way.
function wfFold(key, title, right, open, fill) {
  const d = el("details", "wf-fold"), s = el("summary");
  const want = WFM.open.has(key) ? WFM.open.get(key) : open;
  s.append(svg("chev", "chev"), el("b", "", title), el("small", "", right || ""));
  d.appendChild(s);
  let full = false;
  const build = () => { if (!full) { full = true; fill(d); } };
  d.open = want;
  if (want) build();
  s.addEventListener("click", () => { WFM.open.set(key, !d.open); build(); });
  return d;
}
function wfCard(run) {
  const running = run.status === "running", agents = wfAgents(run), over = wfOver(agents);
  const failed = agents.filter((a) => a.status === "failed").length;
  const c = el("div", "proj wf");
  const h = el("div", "h");
  h.append(el("b", "", run.name || run.id), el("span", "st st-" + wfKnown(run.status), wfLabel(run.status)));
  c.appendChild(h);
  if (run.description) c.appendChild(el("p", "goal", run.description));
  if (agents.length) {
    const bar = el("div", "bar"), i = el("i");
    i.style.width = `${(100 * over) / agents.length}%`;
    bar.appendChild(i);
    c.appendChild(bar);
  }
  const spent = run.spent || 0;
  const bits = [agents.length ? _("{done}/{total} agents", { done: over, total: agents.length }) : "",
    failed ? _("{n} failed", { n: failed }) : "", wfTime(run, run.secs, running),
    run.budget ? _("{spent} of {budget} tokens", { spent: wfTok(spent), budget: wfTok(run.budget) })
      : spent ? _("{n} tokens", { n: wfTok(spent) }) : ""];
  c.appendChild(el("div", "meta", bits.filter(Boolean).join(" · ")));
  if (run.error) c.appendChild(el("div", "wf-err", run.error));
  const seen = new Map();
  for (const p of run.phases || []) {
    const list = p.agents || [], title = p.title || "";
    const nth = (seen.get(title) || 0) + 1;
    seen.set(title, nth);
    if (!list.length) continue;
    c.appendChild(wfFold(`${run.id}/p${nth}/${title}`, title || _("Agents"), `${wfOver(list)}/${list.length}`,
      running && list.some((a) => a.status === "running"), (d) => {
        for (const a of list) d.appendChild(wfRow(a));
      }));
  }
  const log = run.log || [];
  if (log.length) {
    c.appendChild(wfFold(run.id + "/log", _("Log ({n})", { n: log.length }), "", false,
      (d) => d.appendChild(el("pre", "wf-text", log.join("\n")))));
  }
  if (run.result) c.appendChild(wfFold(run.id + "/result", _("Result"), "", false, (d) => d.appendChild(el("pre", "wf-text", run.result))));
  if (running || run.resumable) {
    const row = el("div", "btns");
    const b = btn("btn" + (running ? " d" : " p"), running ? _("Stop") : _("Resume"), async () => {
      b.disabled = true;
      const r = await api("/api/workflows/" + (running ? "stop" : "resume"), { id: run.id, sid: S.sid });
      if (!r || !r.ok) { toast((r && r.error) || _("failed")); b.disabled = false; }
      else if (r.note) toast(r.note);
      loadWorkflows();
    });
    row.appendChild(b);
    c.appendChild(row);
  }
  return c;
}
function wfRow(a) {
  const row = el("div", "mem"), l = el("span", "l");
  l.append(el("b", "", a.label || `#${a.n}`));
  const nums = [a.steps ? _("{n} steps", { n: a.steps }) : "", a.tokens ? wfTok(a.tokens) : "",
    a.status === "running" || a.status === "failed" ? a.last || "" : ""].filter(Boolean).join(" · ");
  if (nums) l.appendChild(el("small", "", nums));
  row.append(l, el("span", "s s-" + wfKnown(a.status), wfLabel(a.status)));
  return row;
}
function openWorkflows(tab) {
  push(tab, _("Workflows"), (body, entry) => {
    const top = WFM.box;
    WFM.box = body;
    WFM.cards.clear();
    for (const run of WFM.runs.values()) run._new = true;
    body.addEventListener("touchstart", () => { WFM.touch = performance.now(); }, { passive: true });
    // The page can be open in two tabs: the last one opened is live, the other one takes over when it closes.
    entry.onClose = () => { if (WFM.box === body) { WFM.box = top; WFM.cards.clear(); if (top) top.replaceChildren(); wfRedraw(); } };
    wfDraw();
    loadWorkflows();
  });
}
function wfRedraw() {
  for (const run of WFM.runs.values()) run._new = true;
  wfDraw();
}
function wfLine() {
  const chips = $("#chips");
  if (!chips) return;
  let b = $("#wfLine");
  const runs = wfRuns().filter((r) => r.status === "running");
  if (!b) {
    if (!runs.length) return;
    b = btn("wf-line", null, () => openWorkflows("chat"));
    b.id = "wfLine";
    b.append(el("i"), el("b"), el("small"));
    chips.before(b);
  }
  b.hidden = !runs.length;
  if (!runs.length) return;
  const agents = runs.flatMap(wfAgents);
  b.children[1].textContent = runs.length > 1 ? _("{n} workflows are running", { n: runs.length })
    : _("Workflow: {name}", { name: runs[0].name || runs[0].id });
  b.children[2].textContent = [agents.length ? `${wfOver(agents)}/${agents.length}` : "",
    wfTime(runs[0], runs[0].secs, true)].filter(Boolean).join(" · ");
}
setInterval(() => {
  if (document.hidden || ![...WFM.runs.values()].some((r) => r.status === "running")) return;
  wfLine();
  if (performance.now() - WFM.at > 20000) loadWorkflows();  // an event may have been lost with the connection
}, 1000);

/* ================================================================== startup */
const RENDER = {
  chat: () => { if (!S.chatBuilt) buildChat(); else { drawChatHead(); drawChips(); } },
  proj: renderProjects,
  pc: () => { if (!$("#pcBody")) renderPc(); else { refreshPc(); grabShot(); } },
  bell: renderBell,
  more: () => renderMore(),  // dm-more.js
};
let hiddenAt = 0;
document.addEventListener("visibilitychange", () => {
  if (document.hidden) { hiddenAt = Date.now(); return; }
  webStarting();
  // Android stops the page's timers and may drop its connections while another app is in front, without a word.
  if (Date.now() - hiddenAt > 30000 || !S.stream) reopenStream();
  if (CALL && CALL.state === "ringing" && CALL.outbound) { try { NATIVE && NATIVE.ring && NATIVE.ring(true); } catch (e) { /* yok */ } }
  if (S.tab === "pc") { refreshPc(); grabShot(); }
  if (S.chatBuilt && S.sid) reconcile(); else api(stateUrl()).then(applyStatus);
  loadProjects();
  loadTaskAsks();
  loadWorkflows();
});
setInterval(() => { if (!document.hidden && S.tab === "pc") refreshPc(); }, 5000);
setInterval(() => { if (!document.hidden) loadProjects(); }, 20000);
setInterval(loadTaskAsks, 20000);  // also while hidden: the in-app notification needs it (cheap: one small request)
loadTaskAsks();
applyTheme();
webStarting();
connect();
(async () => {
  const st = await api(stateUrl());
  if (st && st.session !== undefined) applyStatus(st);
  await Promise.all([loadSessions(), loadProjects(), api("/api/remote/status").then((r) => { if (r && r.ok !== false) S.remote = r; })]);
  let saved = "chat";
  try { saved = localStorage.getItem("alice-tab") || "chat"; } catch (e) { /* private window */ }
  // If opened from a notification (like #bell), that tab.
  const hash = location.hash.replace("#", "");
  show(RENDER[hash] ? hash : RENDER[saved] ? saved : "chat");
  drawChatHead();
  resumeCall();
})();

/* Reply notification (#1018): tell the computer whether the phone page is in front. A reply you are watching here sends
   no notification, and while you use ALICE on the phone the Android app gets the "answered" notification. */
(() => {
  const page = "m" + Math.random().toString(36).slice(2, 10);
  const tell = () => { api("/api/focus", { page, client: "phone", focused: !document.hidden }); };
  document.addEventListener("visibilitychange", tell);
  setInterval(() => { if (!document.hidden) tell(); }, 30000);
  tell();
})();
