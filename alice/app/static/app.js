"use strict";

/* ===================================================================== temel */
const TOKEN = document.querySelector('meta[name="alice-token"]').content;
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const app = $("#app");
const scroller = $("#scroller");
const list = $("#messages");
const input = $("#input");

const S = {
  busy: false,
  status: {},
  cur: null,          // the assistant answer that is streaming in
  working: null,      // the "working" indicator
  tools: new Map(),
  perms: new Map(),
  attachments: [],    // base64 PNG
  textFiles: [],      // attached files other than pictures: {name, size, text} or, once uploaded, {name, size, id} (attach.js)
  queue: [],          // messages typed while busy
  commands: [],
  popup: null,        // {kind, items, sel, start}
  turnStart: 0,       // when the work started (performance.now)
  sent: [],           // sent messages, recalled with the up arrow
  sentIdx: -1,
  online: true,
  todo: "",           // the latest plan (todo_write output)
  turn: null,         // this turn's counters: tools, errors, changed files
  changes: [],        // file changes in the session (/api/changes)
  started: Date.now(),
};

/* User preferences (theme, text size, tool details, panel) are kept in the browser. */
const PREFS_KEY = "alice.prefs";
const PREFS = Object.assign({ theme: "system", size: "normal", verbose: false, panel: false, tab: "plan" },
  (() => { try { return JSON.parse(localStorage.getItem(PREFS_KEY) || "{}"); } catch { return {}; } })());
function savePrefs() { try { localStorage.setItem(PREFS_KEY, JSON.stringify(PREFS)); } catch { /* yok */ } }
function applyPrefs() {
  const root = document.documentElement;
  if (PREFS.theme === "system") delete root.dataset.theme; else root.dataset.theme = PREFS.theme;
  root.dataset.size = PREFS.size;
  app.classList.toggle("verbose", !!PREFS.verbose);
}
applyPrefs();

async function api(path, body) {
  [path, body] = forChat(path, body);  // on the web: which chat this tab shows (place.js)
  const opts = { headers: { "X-Alice-Token": TOKEN } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  try {
    const r = await fetch(aliceAt(path), opts);
    aliceSignedOut(r.status, r);
    return await r.json();
  } catch (e) {
    // in a browser the way to ALICE is the internet: no way through, or an answer that isn't hers
    if (ALICE_WEB) return { ok: false, code: "unreachable", error: _("ALICE can't be reached right now. Check your connection and try again.") };
    return { ok: false, error: String(e) };
  }
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}
function svg(paths, cls) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  if (cls) s.setAttribute("class", cls);
  s.innerHTML = paths;
  return s;
}
const IC = {
  back: '<path d="M15 6l-6 6 6 6"/>',
  fwd: '<path d="M9 6l6 6-6 6"/>',
  reload: '<path d="M20 12a8 8 0 1 1-2.34-5.66M20 4v4h-4"/>',
  ext: '<path d="M14 5h5v5M19 5l-8 8M18 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h4"/>',
  home: '<path d="M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6h-6v6H5a1 1 0 0 1-1-1z"/>',
  disk: '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 14h.01M11 14h6"/>',
  clock: '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
  up: '<path d="M12 19V5M6 11l6-6 6 6"/>',
  more: '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>',
  pin: '<path d="M9 4h6l-1 5 3 3v2H7v-2l3-3zM12 14v6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  rewind: '<path d="M4 12a8 8 0 1 0 2.3-5.6"/><path d="M4 4v4.5h4.5"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  trash: '<path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  chev: '<path d="M9 6l6 6-6 6"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
  pen: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  term: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9l3 3-3 3M13 15h4"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.3-4.3"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  screen: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
  cursor: '<path d="M5 3l14 7-6 2-2 6z"/>',
  folder: '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2h7.5A2.5 2.5 0 0 1 21 9.5v7a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 16.5z"/>',
  list: '<path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01"/>',
  bolt: '<path d="M13 3L5 13h6l-1 8 8-10h-6z"/>',
  brain: '<path d="M9 4a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 6 1V5a2 2 0 0 0-3-1zM15 4a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-6 1"/>',
  spark: '<path d="M12 2v6M12 16v6M2 12h6M16 12h6M4.9 4.9l4.2 4.2M14.9 14.9l4.2 4.2M4.9 19.1l4.2-4.2M14.9 9.1l4.2-4.2"/>',
  shield: '<path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z"/>',
  map: '<path d="M9 4L3 6v14l6-2 6 2 6-2V4l-6 2z"/><path d="M9 4v14M15 6v14"/>',
  hand: '<path d="M8 13V5a1.5 1.5 0 0 1 3 0v6M11 11V4a1.5 1.5 0 0 1 3 0v7M14 11V5.5a1.5 1.5 0 0 1 3 0V14a7 7 0 0 1-7 7 6 6 0 0 1-5.5-3.5L3 14a1.5 1.5 0 0 1 2.6-1.4L8 15"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3M14 9l2 2"/>',
  down: '<path d="M7 14V4M7 14l4 6c1.5 0 2.5-1 2.3-2.5L13 14h5a2 2 0 0 0 2-2.3l-1-6A2 2 0 0 0 17 4H7"/>',
  sound: '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/>',
  unlock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 7.5-2"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  panel: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M15 4v16"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/>',
  chat: '<path d="M4 5h16v11H8l-4 4z"/>',
  laptop: '<path d="M18 5a2 2 0 0 1 2 2v8.526a2 2 0 0 0 .212.897l1.068 2.127a1 1 0 0 1-.9 1.45H3.62a1 1 0 0 1-.9-1.45l1.068-2.127A2 2 0 0 0 4 15.526V7a2 2 0 0 1 2-2z"/><path d="M20.054 15.987H3.946"/>',
  cloud: '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>',
  code: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5"/>',
  diff: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 14h6M12 11v6"/>',
  gauge: '<path d="M4 18a8 8 0 1 1 16 0"/><path d="M12 18l4-6"/>',
  keyboard: '<rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10"/>',
  expand: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  update: '<path d="M12 4v10M8 10l4 4 4-4"/><path d="M5 18h14"/>',
  plug: '<path d="M9 3v6M15 3v6"/><path d="M6 9h12v3a6 6 0 0 1-12 0z"/><path d="M12 18v3"/>',
  branch: '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="8" r="2"/><path d="M6 7v10M18 10c0 4-6 3-11.2 7.3"/>',
};

marked.setOptions({ gfm: true, breaks: false });
function renderMd(text) {
  const tpl = document.createElement("template");
  tpl.innerHTML = mdHtml(text);  // md.js
  // Wrap code blocks in a box with a header and a copy button.
  for (const pre of tpl.content.querySelectorAll("pre")) {
    const code = pre.querySelector("code");
    const lang = ((code && code.className.match(/language-([\w+#-]+)/)) || [])[1] || "";
    const box = el("div", "codeblock");
    const head = el("div", "cb-head");
    const src = code ? code.textContent : pre.textContent;
    if (code && AliceHL.langOf(lang)) code.innerHTML = AliceHL.highlight(src, lang);
    const nLines = src.replace(/\n$/, "").split("\n").length;
    const title = el("span", "cb-lang", lang || _("code"));
    if (nLines > 1) title.appendChild(el("small", "", _("{n} lines", { n: nLines })));
    head.appendChild(title);
    const cp = el("button", "act");
    cp.dataset.copy = "code";
    cp.appendChild(svg(IC.copy));
    cp.appendChild(document.createTextNode(_("Copy")));
    head.appendChild(cp);
    pre.replaceWith(box);
    box.append(head, pre);
  }
  return tpl.content;
}
function setMd(node, text) {
  node.replaceChildren(renderMd(text));
}

// act: {label, run}, a button on the toast (Undo after a delete, #1151); the toast then stays long enough to reach it
function toast(msg, act) {
  const t = $("#toast");
  t.replaceChildren(document.createTextNode(msg));
  if (act) {
    const b = el("button", "toast-act", act.label);
    b.type = "button";
    b.addEventListener("click", () => { clearTimeout(toast._t); t.hidden = true; return act.run(); });
    t.appendChild(b);
  }
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, act ? 6000 : 2200);
}
async function copyText(text, btn) {
  try { await navigator.clipboard.writeText(text); }
  catch {
    const ta = el("textarea"); ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
  }
  if (btn) {
    const old = btn.innerHTML;
    btn.replaceChildren(svg(IC.check), document.createTextNode(_("Copied")));
    setTimeout(() => { btn.innerHTML = old; }, 1400);
  } else toast(_("Copied"));
}

/* ================================================================== scrolling */
function nearBottom() { return scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 140; }
function toBottom(force) { if (force || nearBottom()) scroller.scrollTop = scroller.scrollHeight; updateJump(); }
function add(node, force) {
  const stick = force || nearBottom();
  setEmpty(false);
  list.appendChild(node);
  if (stick) scroller.scrollTop = scroller.scrollHeight;
  return node;
}
function setEmpty(v) { app.classList.toggle("empty", v); }
function clearChat() {
  hideWorking();
  list.replaceChildren();
  // The counters of running tool rows stop too: on a chat switch or reconnect the row was dropped but its interval kept
  // updating the detached node forever (tool_end goes to a new row).
  for (const t of S.tools.values()) clearInterval(t._timer);
  S.tools.clear(); S.perms.clear(); S.cur = null;
  setTodo("");
  const ts = document.getElementById("turnSuggest");
  if (ts) ts.replaceChildren();
  setEmpty(true);
  greet();
}
function greet() {
  const h = new Date().getHours();
  const part = h < 5 ? _("Good night") : h < 12 ? _("Good morning") : h < 18 ? _("Good afternoon") : h < 23 ? _("Good evening") : _("Good night");
  const name = S.status.user ? `, ${S.status.user}` : "";
  $("#greeting").textContent = part + name;
  if (typeof drawOnboarding === "function" && !greet._ob) { greet._ob = true; drawOnboarding().finally(() => { greet._ob = false; }); }
}

/* ================================================================== mesajlar */
// A turn ALICE put in the chat herself (#1219): a task's result or a system note ({type: "report", kind, text}). It
// goes to the model only and is never the user's bubble: the chat shows ALICE's reply to it. lumiere.js hangs a
// task's result on that reply as the task's label.
// eslint-disable-next-line no-unused-vars
function addReport() {}  // lumiere.js has it
function addUser(text, mi, images) {
  const wrap = el("div", "turn-user");
  wrap.dataset.say = text;  // when the answer gets a 👎, know which request it answered
  wrap.dataset.mi = mi === undefined || mi === null ? "" : String(mi);  // ALICE's reactions find their bubble by it
  const b = el("div", "bubble");
  if (images && images.length) {
    const th = el("div", "thumbs");
    for (const src of images) {
      const img = el("img");
      img.src = src.startsWith("data:") ? src : "data:image/png;base64," + src;
      img.addEventListener("click", () => showImage(img.src));
      th.appendChild(img);
    }
    b.appendChild(th);
  }
  b.appendChild(document.createTextNode(text));
  const acts = el("div", "msg-actions");
  const cp = el("button", "act"); cp.title = _("Copy"); cp.setAttribute("aria-label", cp.title); cp.appendChild(svg(IC.copy));
  cp.addEventListener("click", () => copyText(text));
  acts.appendChild(cp);
  if (mi !== undefined && mi !== null) {
    const ed = el("button", "act"); ed.title = _("Edit the message and resend from here (double-click works too)");
    ed.append(svg(IC.edit), document.createTextNode(_("Edit")));
    ed.addEventListener("click", () => editInline(wrap, text, mi));
    b.addEventListener("dblclick", () => editInline(wrap, text, mi));
    const rw = el("button", "act"); rw.title = _("Rewind to before this message (files included)");
    rw.append(svg(IC.rewind), document.createTextNode(_("Rewind")));
    rw.addEventListener("click", () => rewindTo(mi, false));
    acts.append(ed, rw);
  }
  wrap.append(b, acts);
  return add(wrap, true);
}

// The indicator also shows the time spent, so the interface doesn't look frozen during a long step.
function showWorking() {}  // lumiere.js has it
function hideWorking() { if (S.working) { clearInterval(S.working._timer); S.working.remove(); S.working = null; } }
function fmtSecs(s) { return s < 60 ? _("{secs} s", { secs: s }) : _("{m} min {s} s", { m: Math.floor(s / 60), s: s % 60 }); }

function ensureAi() {
  if (S.cur) return S.cur;
  hideWorking();
  const root = el("div", "turn-ai");
  const prose = el("div", "prose");
  root.appendChild(prose);
  add(root);
  S.cur = { root, prose, text: "", thought: null, tStart: 0, raf: false };
  return S.cur;
}
function aiActions(root, text, source) {
  const acts = el("div", "msg-actions");
  const cp = el("button", "act"); cp.append(svg(IC.copy), document.createTextNode(_("Copy")));
  cp.addEventListener("click", () => copyText(text, cp));
  acts.appendChild(cp);
  const bad = el("button", "act"); bad.title = _("I didn't like this answer: it goes into the test set and is tried in later versions");
  bad.append(svg(IC.down), document.createTextNode(_("Didn't like it")));
  bad.addEventListener("click", () => {
    if (acts.querySelector(".fb-note")) return;
    let say = "";
    for (let n = root.previousElementSibling; n; n = n.previousElementSibling) {
      if (n.classList.contains("turn-user")) { say = n.dataset.say || ""; break; }
    }
    const note = el("input", "fb-note");
    note.type = "text";
    note.placeholder = _("What didn't you like? (optional) Enter");
    const send = () => api("/api/feedback", { say, reply: text, note: note.value.trim() }).then((r) => {
      note.remove();
      bad.classList.add("on");
      toast(r && r.ok ? _("Saved, we'll work on it") : _("could not save"));
    });
    note.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); if (e.key === "Escape") note.remove(); });
    acts.appendChild(note);
    note.focus();
  });
  acts.appendChild(bad);
  if (source) acts.appendChild(el("span", "source", source));
  root.appendChild(acts);
}

function onThinking(t) {
  const c = ensureAi();
  if (!c.thought) {
    const d = el("details", "thought");
    const sum = el("summary");
    sum.append(svg(IC.chev), el("span", "shimmer", _("Thinking")));
    const body = el("div", "tbody");
    d.append(sum, body);
    c.root.insertBefore(d, c.prose);
    c.thought = { d, sum, body, text: "" };
    c.tStart = performance.now();
  }
  c.thought.text += t;
  c.thought.body.textContent = c.thought.text;
  toBottom();
}
function closeThought(c) {
  if (!c || !c.thought || c.thought.closed) return;
  c.thought.closed = true;
  const secs = Math.max(1, Math.round((performance.now() - c.tStart) / 1000));
  c.thought.sum.lastChild.className = "";
  c.thought.sum.lastChild.textContent = _("thought for {secs} s", { secs });
}

function onDelta() {}  // lumiere.js has it
function onStreamEnd(text, source) {
  const c = S.cur;
  if (!text) {
    if (c) { closeThought(c); if (!c.text && !c.thought) c.root.remove(); }
    S.cur = null;
    return;
  }
  const cc = c || ensureAi();
  closeThought(cc);
  cc.text = text;
  setMd(cc.prose, text);
  cc.prose.classList.remove("cursor");
  aiActions(cc.root, text, source);
  S.cur = null;
  toBottom();
}
function addAiStatic(text) {
  const root = el("div", "turn-ai");
  const prose = el("div", "prose");
  setMd(prose, text);
  root.appendChild(prose);
  aiActions(root, text, "");
  add(root);
}
/* ALICE's emoji reactions on a user message (react tool: 👍 done, 👌 got it, 👀 looking into it...): a small pill on the
   bubble's bottom corner. An empty list takes the row off (👀 comes off when ALICE answers in words). */
function showReactions(row, emojis) {
  if (!row) return;
  let box = row.querySelector(".reacts");
  if (!emojis || !emojis.length) { if (box) box.remove(); return; }
  // the pill sits on the bubble's bottom corner (absolute, so it never changes the layout): the bubble is the row's
  // the bubble, or the row itself on the phone's plain .u
  if (!box) { box = el("div", "reacts"); (row.querySelector(".lu-mine, .bubble") || row).appendChild(box); }
  box.replaceChildren(...emojis.map((e) => el("span", "react", e)));
}
// the user bubble a reaction event is about: by its place in the history, else by its text (a message sent while
// ALICE worked has no place); never a guess
function userRowFor(ev) {
  const rows = [...list.querySelectorAll(".turn-user")];
  const at = ev.mi === undefined || ev.mi === null ? "" : String(ev.mi);
  return (at && rows.find((r) => r.dataset.mi === at)) || rows.reverse().find((r) => r.dataset.say === ev.text) || null;
}
// When the same note comes again and again (model skipped, limit...), count it instead of adding rows.
/* /btw side question: asked while work runs, not written into the conversation. First a "thinking" card, then the answer fills that card. */
function addBtw(ev) {
  let card = [...document.querySelectorAll(".btw-card.pending")].find((c) => c._q === ev.q);
  if (!card) {
    card = el("div", "btw-card pending");
    card._q = ev.q;
    card.append(el("div", "btw-q", _("Side question: {q}", { q: ev.q })), el("div", "btw-a md", _("thinking…")));
    add(card);
  }
  if (!ev.pending) {
    card.classList.remove("pending");
    card.querySelector(".btw-a").replaceChildren(renderMd(ev.a || ""));
  }
  toBottom();
}

function addNote(text, kind) {
  const last = lastContent();
  if (last && last.classList.contains("note") && last._text === text) {
    last._n = (last._n || 1) + 1;
    last.textContent = `${text} (×${last._n})`;
    return last;
  }
  const n = el("div", "note" + (kind ? " " + kind : ""), text);
  n._text = text;
  return add(n);
}

/* =================================================================== tools */
const VERBS = {
  send_file: [_("Sent a file"), IC.file], generate_image: [_("Made a picture"), IC.spark], suggest_task: [_("Suggested a task"), IC.bolt], session: [_("Started a task"), IC.bolt],
  read_file: [_("Read"), IC.file], write_file: [_("Written"), IC.pen], edit_file: [_("Edited"), IC.pen],
  multi_edit: [_("Edited"), IC.pen],
  list_dir: [_("Folder"), IC.folder], glob: [_("Files searched"), IC.search], grep: [_("Searched"), IC.search],
  run_command: [_("Command"), IC.term], process_output: [_("Process output"), IC.term], process_stop: [_("Process stopped"), IC.term],
  web_fetch: [_("Page read"), IC.globe], web_search: [_("Searched the web"), IC.globe], browser: [_("Browser"), IC.globe],
  computer: [_("Screen"), IC.screen], windows: [_("Window"), IC.screen], ui_elements: [_("UI scanned"), IC.cursor],
  ui_act: [_("UI"), IC.cursor], clipboard: [_("Clipboard"), IC.copy], system_info: [_("System info"), IC.screen],
  process_list: [_("Processes"), IC.list], process_kill: [_("Process ended"), IC.x], todo_write: [_("Plan"), IC.list],
  memory: [_("Memory"), IC.brain], memory_notes: [_("Memory"), IC.brain], task: [_("Subagent"), IC.spark], reflex: ["Reflex", IC.bolt],
};
Object.assign(VERBS, {
  assign: [_("Agent set up"), IC.spark], plan: [_("Plan presented"), IC.list], review: [_("Review decision"), IC.check],
  message: [_("Message"), IC.chat], team_send: [_("Message"), IC.chat], team_wait: [_("Waited for an answer"), IC.chat],
  diff: [_("Looked at the diff"), IC.diff], council: [_("Asked the council"), IC.shield], apply_patch: [_("Patch"), IC.pen],
  file_ops: [_("File operation"), IC.folder], git: ["Git", IC.branch], http_request: [_("Request"), IC.globe],
});
function verbFor(name) {
  if (name.startsWith("mcp__")) {
    const [, srv, tool] = name.split("__");
    return [`${srv} · ${tool}`, IC.plug];
  }
  return VERBS[name] || [name, IC.bolt];
}

// Read-only calls in a row are gathered on one line: "3 files read, 2 searches".
const GROUP_KIND = {
  read_file: "file", list_dir: "dir", glob: "search", grep: "search", web_search: "web", web_fetch: "page",
  system_info: "sys", process_list: "sys", process_output: "sys",
};
const GROUP_TEXT = {
  file: (n) => _("{n} files read", { n }), dir: (n) => _("{n} folders listed", { n }), search: (n) => _("{n} searches", { n }),
  web: (n) => _("{n} web searches", { n }), page: (n) => _("{n} pages read", { n }), sys: (n) => _("{n} system queries", { n }),
};
function lastContent() {
  let n = list.lastElementChild;
  if (n && n === S.working) n = n.previousElementSibling;
  return n;
}
function makeGroup() {
  const g = el("div", "tool-group");
  const row = el("div", "tool-row");
  row.appendChild(svg(IC.list, "ti"));
  const v = el("span", "verb");
  const meta = el("span", "meta");
  row.append(v, el("span", "arg"), meta, svg(IC.chev, "tchev"));
  const body = el("div", "group-body");
  g.append(row, body);
  row.addEventListener("click", () => g.classList.toggle("open"));
  if (PREFS.verbose) g.classList.add("open");
  g._v = v; g._meta = meta; g._body = body;
  return g;
}
function updateGroup(g) {
  if (!g) return;
  const members = Array.from(g._body.children);
  const counts = {};
  let running = 0, errors = 0;
  for (const m of members) {
    const k = GROUP_KIND[m._name] || "sys";
    counts[k] = (counts[k] || 0) + 1;
    if (m.classList.contains("running")) running++;
    if (m.classList.contains("err")) errors++;
  }
  const order = ["file", "dir", "search", "web", "page", "sys"];
  const text = order.filter((k) => counts[k]).map((k) => GROUP_TEXT[k](counts[k])).join(", ");
  g._v.textContent = text.charAt(0).toUpperCase() + text.slice(1);
  g._v.classList.toggle("shimmer", running > 0);
  g._meta.replaceChildren();
  if (errors) g._meta.appendChild(el("span", "d", _("{n} errors", { n: errors })));
}

// Steps card: a summary in the header ("4 steps · 2 files · 1.2 s"), click to open or close. When the work ends, cards
// with 3+ steps and no errors close by themselves; raw outputs show only when the card is opened.
const FILE_TOOLS = new Set(["write_file", "edit_file", "multi_edit", "apply_patch", "notebook_edit"]);
function makeSteps() {
  const box = el("div", "steps");
  const head = el("button", "steps-head");
  const ic = el("span", "sh-ic");
  ic.append(svg(IC.check, "ok"), el("i", "spin"));
  const t = el("b", "sh-t", _("Working"));
  const meta = el("span", "sh-meta");
  head.append(ic, t, meta, el("span", "grow"), svg(IC.chev, "tchev"));
  head.addEventListener("click", () => box.classList.toggle("collapsed"));
  const body = el("div", "steps-body");
  box.append(head, body);
  box._t = t; box._meta = meta; box._body = body; box._t0 = performance.now();
  return box;
}
function updateSteps(box) {
  if (!box || !box._body) return;
  const tools = Array.from(box._body.querySelectorAll(".tool"));
  const running = tools.filter((x) => x.classList.contains("running")).length;
  const errs = tools.filter((x) => x.classList.contains("err")).length;
  const files = new Set(tools.filter((x) => FILE_TOOLS.has(x._name)).map((x) => x._summary.split(" ")[0]));
  box.classList.toggle("running", running > 0);
  box.classList.toggle("has-err", errs > 0);
  box._t.textContent = running ? _("Working · {n} steps", { n: tools.length }) : _("{n} steps", { n: tools.length });
  const parts = [];
  if (files.size) parts.push(_("{n} files", { n: files.size }));
  if (errs) parts.push(_("{n} errors", { n: errs }));
  if (!running && box._t1 && box._t1 > box._t0) parts.push(fmtDur((box._t1 - box._t0) / 1000));
  box._meta.textContent = parts.join(" · ");
}
function collapseSteps() {
  for (const b of $$(".steps")) {
    if (b._done) continue;
    b._done = true;
    const n = b._body.querySelectorAll(".tool").length;
    if (n >= 3 && !b.classList.contains("has-err") && !PREFS.verbose) b.classList.add("collapsed");
  }
}

// Tool row (without adding it to the list): chats and project conversations use the same piece.
function makeTool(name, summary, running) {
  const [verb, icon] = verbFor(name);
  const t = el("div", "tool" + (running ? " running" : ""));
  const row = el("div", "tool-row");
  // Status slot: a spinning ring while running, then the tool icon and a green/red dot.
  const st = el("span", "tstat");
  st.append(svg(icon, "ti"), el("i", "spin"));
  row.appendChild(st);
  const v = el("span", "verb" + (running ? " shimmer" : ""), verb);
  row.append(v, el("span", "arg", summary || ""));
  const meta = el("span", "meta");
  row.append(meta, svg(IC.chev, "tchev"));
  const peek = el("div", "tool-peek");
  const body = el("div", "tool-body");
  t.append(row, peek, body);
  row.addEventListener("click", () => t.classList.toggle("open"));
  t._v = v; t._meta = meta; t._body = body; t._peek = peek; t._name = name; t._summary = summary || "";
  t._t0 = running ? performance.now() : 0;
  return t;
}
function toolRow(id, name, summary, running) {
  hideWorking();
  if (S.cur) { closeThought(S.cur); if (!S.cur.text && !S.cur.thought) S.cur.root.remove(); S.cur = null; }
  const t = makeTool(name, summary, running);
  if (running && S.turn) S.turn.tools++;
  if (running) {
    // For a long-running tool, show the elapsed time live (as in Claude Code).
    t._timer = setInterval(() => {
      const s = (performance.now() - t._t0) / 1000;
      if (s >= 2) t._meta.textContent = fmtDur(s);
    }, 500);
  }
  if (id) S.tools.set(id, t);
  // Tools in a row are gathered in one "steps" card; an answer, plan or permission card in between starts a new card.
  // The task list stands under the card of the steps that work on it, so it doesn't start a new one.
  let box = lastContent();
  if (box && box.classList.contains("todo")) box = box.previousElementSibling;
  if (!box || !box.classList.contains("steps")) box = add(makeSteps());
  const card = box;
  box = card._body;
  setTimeout(() => updateSteps(card), 0);
  if (GROUP_KIND[name]) {
    const last = box.lastElementChild;
    let g = null;
    if (last && last.classList.contains("tool-group")) g = last;
    else if (last && last.classList.contains("tool") && GROUP_KIND[last._name]) {
      g = makeGroup();
      box.insertBefore(g, last);
      g._body.appendChild(last);
    }
    if (g) {
      g._body.appendChild(t);
      updateGroup(g);
      toBottom();
      return t;
    }
  }
  const stick = nearBottom();
  box.appendChild(t);
  toBottom(stick);
  return t;
}
// Short token counts such as 1.8k, 840k, 1M.
function fmtTok(n) {
  if (n >= 1e6) {
    const m = n / 1048576;
    return decimal(Math.abs(m - Math.round(m)) < 0.01 ? String(Math.round(m)) : (n / 1e6).toFixed(1)) + "M";
  }
  if (n >= 1e4) return `${Math.round(n / 1000)}k`;
  return `${decimal((n / 1000).toFixed(1))}k`;
}
// "8.4" in English, "8,4" in Turkish.
// The locale's decimal separator ("," in tr-TR, de-DE), read from Intl so a new language needs no code here.
const DECIMAL = (1.5).toLocaleString(ALICE_LOCALE).replace(/\d/g, "") || ".";
function decimal(text) { return DECIMAL === "." ? text : text.replace(".", DECIMAL); }
function fmtDur(s) { return s < 10 ? _("{secs} s", { secs: decimal(s.toFixed(1)) }) : fmtSecs(Math.round(s)); }

// Unified diff with line numbers and colors (as in Codex/Claude Code).
function renderDiff(diff, title) {
  const box = el("div", "diff");
  const head = el("div", "diff-head");
  const lines = diff.split("\n");
  const file = title || (lines.find((l) => l.startsWith("+++ b/")) || "").slice(6);
  let a = 0, d = 0, on = 0, nn = 0;
  const body = el("div", "diff-body");
  const hl = (code) => AliceHL.highlight(code, file);
  for (const line of lines) {
    if (line.startsWith("+++") || line.startsWith("---")) continue;
    const row = el("div", "dl");
    const lo = el("span", "ln"), ln = el("span", "ln"), sg = el("span", "dsg"), code = el("span", "code");
    if (line.startsWith("@@")) {
      const m = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)/);
      if (m) { on = +m[1]; nn = +m[2]; }
      row.className = "dl hunk";
      code.textContent = line;
    } else if (line.startsWith("+")) {
      row.className = "dl add"; a++;
      ln.textContent = nn++; sg.textContent = "+"; code.innerHTML = hl(line.slice(1));
    } else if (line.startsWith("-")) {
      row.className = "dl del"; d++;
      lo.textContent = on++; sg.textContent = "−"; code.innerHTML = hl(line.slice(1));
    } else if (line.startsWith("\\")) {
      row.className = "dl hunk"; code.textContent = line;
    } else {
      lo.textContent = on++; ln.textContent = nn++; code.innerHTML = hl(line.slice(1)) || " ";
    }
    row.append(lo, ln, sg, code);
    body.appendChild(row);
  }
  head.append(svg(IC.file), el("b", "", file), el("span", "a", `+${a}`), el("span", "d", `−${d}`));
  box.append(head, body);
  return { box, a, d, file };
}

function parseTodo(text) {
  const out = [];
  for (const line of (text || "").split("\n")) {
    const m = line.match(/^\[( |~|x)\]\s*(?:#\d+ )?(.*)$/);
    if (m) out.push({ state: m[1] === "x" ? "done" : m[1] === "~" ? "doing" : "", text: m[2] });
  }
  return out;
}
function todoRow(e) {
  const t = makeTool("todo_write", e.text, false);
  t.classList.add("ok", "todo-ev");
  t._v.textContent = TODO_VERB[e.what];
  if (e.about.length) t._body.appendChild(el("p", "todo-about", e.about.join("\n")));
  const times = el("dl", "todo-times");
  for (const [k, v] of e.times || []) if (TODO_TIME[k]) times.append(el("dt", "", TODO_TIME[k]), el("dd", "", v));
  t._body.appendChild(times);
  return t;
}
function renderTodo(text, big) {
  const items = parseTodo(text);
  const done = items.filter((i) => i.state === "done").length;
  const box = el("div", "todo" + (big ? " big" : ""));
  const head = el("div", "todo-title");
  head.append(svg(IC.list), el("span", "", _("Tasks")), el("span", "todo-n", `${done}/${items.length}`));
  const bar = el("i", "todo-bar");
  const fill = el("i");
  fill.style.width = items.length ? (100 * done) / items.length + "%" : "0";
  bar.appendChild(fill);
  box.append(head, bar);
  const ul = el("ul");
  for (const it of items) {
    const li = el("li", it.state);
    const bx = el("span", "box");
    if (it.state === "done") bx.appendChild(svg(IC.check));
    li.append(bx, el("span", "", it.text));
    ul.appendChild(li);
  }
  box.appendChild(ul);
  box.addEventListener("click", () => openPanel("plan"));
  return box;
}

// Command output in a terminal view: command, exit code, output. The tool writes "exit code N"; chats saved
// before that was English say "çıkış kodu N", so both are recognized (same for background starts).
const EXIT_RX = /^(?:exit code|çıkış kodu) (-?\d+)\n?/;
const BACKGROUND_RX = /^(?:started in the background|arka planda)/;
function renderTerm(cmd, text, isErr) {
  const m = (text || "").match(EXIT_RX);
  const code = m ? +m[1] : null;
  const out = m ? text.slice(m[0].length) : text || "";
  const box = el("div", "term");
  const head = el("div", "term-head");
  const c = el("span", "term-cmd");
  c.append(el("span", "pr", "$"), el("span", "", cmd));
  head.appendChild(c);
  if (code !== null) head.appendChild(el("span", "exit " + (code === 0 ? "ok" : "bad"), _("exit {code}", { code })));
  else if (isErr) head.appendChild(el("span", "exit bad", _("error")));
  const pre = el("pre", "term-out", out.trim() || _("(no output)"));
  box.append(head, pre);
  return { box, code };
}

function peekText(t, ev) {
  let txt = ev.text || "";
  if (t._name === "run_command") txt = txt.replace(EXIT_RX, "");
  const lines = txt.split("\n").map((l) => l.trimEnd()).filter((l) => l.trim());
  if (!lines.length) return "";
  const shown = lines.slice(0, 2).map((l) => (l.length > 140 ? l.slice(0, 137) + "…" : l));
  if (lines.length > 2) shown.push(_("… +{n} lines", { n: lines.length - 2 }));
  return shown.join("\n");
}

function finishTool(t, ev, live) {
  clearInterval(t._timer);
  t.classList.remove("running");
  t._v.classList.remove("shimmer");
  t.classList.add(ev.is_error ? "err" : "ok");
  const group = t.parentElement && t.parentElement.closest(".tool-group");
  if (group) setTimeout(() => updateGroup(group), 0);
  const steps = t.closest(".steps");
  if (steps) { steps._t1 = live ? performance.now() : 0; setTimeout(() => updateSteps(steps), 0); }
  const body = t._body;
  body.replaceChildren();
  t._meta.replaceChildren();
  if (live && S.turn && ev.is_error) S.turn.errs++;
  if (t._name === "todo_write" && !ev.is_error) {
    setTodo(ev.text || "");
    // The older plan card of the same turn is removed; the current one stays at the end (one plan, as in Codex).
    for (let n = list.lastElementChild; n && !n.classList.contains("turn-user"); n = n.previousElementSibling) {
      if (n.classList.contains("todo")) { n.remove(); break; }
    }
    // The plan card sits right below the steps card, not inside it; what changed on it is a step like any other.
    const todo = renderTodo(ev.text || "");
    const rows = todoEvents(ev.text).map(todoRow);
    if (steps) {
      steps.after(todo);
      t.replaceWith(...rows);
      if (!steps._body.childElementCount) steps.replaceWith();
      else updateSteps(steps);
    } else t.replaceWith(todo);
    return;
  }
  if (ev.diff) {
    const { box, a, d, file } = renderDiff(ev.diff);
    body.appendChild(box);
    t._meta.append(el("span", "a", `+${a}`), document.createTextNode(" "), el("span", "d", `−${d}`));
    t.classList.add("open");
    if (live && S.turn) {
      const f = S.turn.files.get(file) || { a: 0, d: 0 };
      f.a += a; f.d += d;
      S.turn.files.set(file, f);
      refreshChanges();
    }
  } else if (t._name === "run_command" && !BACKGROUND_RX.test(ev.text || "")) {
    const { box, code } = renderTerm(t._summary, ev.text, ev.is_error);
    body.appendChild(box);
    if (code !== null) t._meta.appendChild(el("span", "exit " + (code === 0 ? "ok" : "bad"), _("exit {code}", { code })));
  } else if (ev.text) {
    body.appendChild(el("pre", "out", ev.text));
  }
  const took = t._t0 ? (performance.now() - t._t0) / 1000 : 0;
  if (took >= 0.05) t._meta.appendChild(el("span", "dur", fmtDur(took)));
  if (PREFS.verbose && body.childNodes.length) t.classList.add("open");
  if (!ev.diff) t._peek.textContent = peekText(t, ev);
  if (ev.images && ev.images.length) {
    const imgs = el("div", "imgs");
    for (const b64 of ev.images) {
      const img = el("img");
      img.src = "data:image/png;base64," + b64;
      img.addEventListener("click", () => showImage(img.src));
      imgs.appendChild(img);
    }
    body.appendChild(imgs);
    t.classList.add("open");
  }
  // File cards and the summary box are at message level, not inside the steps: when the turn ended the steps folded and
  // the card disappeared with them.
  if (ev.files && ev.files.length) placeAfter(t, fileCards(ev.files));
  if (ev.card && ev.card.kind === "next_step") placeAfter(t, nextStepCard(ev.card, live));
  if (ev.card && ev.card.kind === "suggestion") { const n = cardNode(ev.card); if (n) placeAfter(t, n); }
  if (ev.card && ev.card.kind === "usage") {
    const card = el("div", "usage-card");
    card.appendChild(renderUsage(ev.card));
    placeAfter(t, card);
  }
}
function placeAfter(t, node) {
  const step = t.closest(".tool-group") || t.closest(".steps") || t;
  const top = step.closest("#messages > *") || step;
  if (top.parentElement === list) top.after(node); else list.appendChild(node);
  if (S.working) list.appendChild(S.working);
}

/* send_file: files shown to the user. Open / Show in folder work only for these files (/api/reveal). */
function fmtSize(n) {
  return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`;
}
const FILE_KIND = [
  [/\.(png|jpe?g|gif|webp|svg|bmp)$/i, _("image"), "#22c55e"], [/\.pdf$/i, "PDF", "#ef4444"],
  [/\.(md|markdown|txt|log)$/i, _("text"), "#a3a3a3"], [/\.(csv|tsv|xlsx?)$/i, _("table"), "#10b981"],
  [/\.(html?|css)$/i, "web", "#f97316"], [/\.(py|js|ts|json|toml|ya?ml|sh|ps1|sql|xml|ini|cfg)$/i, _("code"), "#60a5fa"],
  [/\.(zip|7z|rar|tar|gz)$/i, _("archive"), "#eab308"], [/\.(exe|msi|apk)$/i, _("program"), "#a78bfa"],
  [/\.(mp3|wav|ogg|flac|mp4|mkv|webm)$/i, _("media"), "#ec4899"]];
const PREVIEWABLE = /\.(png|jpe?g|gif|webp|svg|bmp|pdf|md|markdown|txt|log|csv|tsv|json|py|js|ts|html?|css|toml|ya?ml|xml|sh|ps1|sql|ini|cfg|docx|xlsx|pptx)$/i;
// "Open" has one meaning everywhere: ALICE's own viewer when it can show the file (the viewer then offers the
// computer's program, if there is one), the computer's program for anything else.
async function openFile(f) {
  if (PREVIEWABLE.test(f.name)) return previewFile(f);
  return openInApp(f);
}
async function openInApp(f) {
  if (ALICE_WEB) return WEB_SHOWS.test(f.name) ? openInTab(f) : downloadFile(f);
  const r = await api("/api/reveal", { path: f.path });
  if (r && !r.ok) toast(r.error || _("could not open"));
}
/* On the web no program of the computer can open a file and there is no folder to show it in: it opens in a tab of its
   own when a browser can show it, and "Show in folder" is "Download". Both ask /api/file_get, which only gives what ALICE
   sent; the tab has no origin (alice/account/web_rules.py shown), so a page she made can't reach this one. */
const WEB_SHOWS = /\.(png|jpe?g|gif|webp|svg|bmp|html?|txt|log|json|mp3|wav|ogg|flac|mp4|webm)$/i;
const fileAddress = (f) => aliceAt("/api/file_get?path=") + encodeURIComponent(f.path);
function openInTab(f) { window.open(fileAddress(f) + "&inline=1", "_blank", "noopener"); }
function downloadFile(f) {
  const a = el("a");
  a.href = fileAddress(f);
  a.download = f.name || "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}
const FOLDER_WORD = ALICE_WEB ? _("Download") : _("Show in folder");
function showInFolder(f) { return ALICE_WEB ? downloadFile(f) : api("/api/reveal", { path: f.path, folder: true }); }
function fileKind(name) {
  for (const [rx, label, color] of FILE_KIND) if (rx.test(name)) return [label, color];
  return [_("file"), "var(--faint)"];
}
function fileCards() {}  // lumiere.js has it
// Show a file without leaving the app: markdown is rendered, code highlighted, CSV becomes a table, HTML is in an isolated frame.
async function previewFile(f) {
  const r = await api("/api/file_preview?path=" + encodeURIComponent(f.path));
  if (!r || !r.ok) return toast((r && r.error) || _("could not preview"));
  showDialog((d) => {
    d.classList.add("preview");
    // a file window: what it is on the left; the computer's program (only when there is one), its folder, close
    const head = el("div", "pv-head");
    const ext = el("span", "pv-ext", (r.name.split(".").pop() || "").slice(0, 4).toUpperCase());
    if (typeof luFileKind === "function") ext.dataset.tint = luFileKind(r.name)[1];
    const title = el("span", "pv-title");
    const kind = typeof luFileKind === "function" ? luFileKind(r.name)[0] : fileKind(r.name)[0];
    title.append(el("b", "", r.name), el("small", "", kind + (r.size ? " · " + fmtSize(r.size) : "")));
    const acts = el("span", "pv-acts");
    if (ALICE_WEB ? WEB_SHOWS.test(r.name) : r.app) {
      const inApp = el("button", "btn ghost pv-app", ALICE_WEB ? _("Open") : _("Open in app"));
      inApp.title = ALICE_WEB ? _("Opens in a new tab") : _("Opens with the program this computer uses for this file type");
      inApp.addEventListener("click", () => { closeDialog(); openInApp(f); });
      acts.appendChild(inApp);
    }
    acts.append(iconAct(ALICE_WEB ? AT_ICONS.download : IC.folder, FOLDER_WORD, () => showInFolder(f)),
                iconAct(IC.x, _("Close"), closeDialog));
    head.append(ext, title, acts);
    const esc = (e) => { if (e.key === "Escape") { e.preventDefault(); closeDialog(); } };
    document.addEventListener("keydown", esc);
    const body = el("div", "pv-body pv-file");
    if (r.kind === "image") {
      const img = el("img");
      img.src = `data:${r.mime};base64,${r.b64}`;
      body.appendChild(img);
    } else if (r.kind === "pdf") {
      const bytes = Uint8Array.from(atob(r.b64), (c) => c.charCodeAt(0));
      const fr = el("iframe");
      const url = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
      fr.src = url;
      onDialogClose = () => URL.revokeObjectURL(url);  // every preview PDF (up to 15 MB) was left in memory
      body.appendChild(fr);
    } else if (r.kind === "markdown") {
      const md = el("div", "md");
      md.replaceChildren(renderMd(r.text));
      body.appendChild(md);
    } else if (r.kind === "office") {
      // Word / Excel / PowerPoint read on the core (office_preview.py), sanitized again here
      const doc = el("div", "md pv-office");
      doc.innerHTML = DOMPurify.sanitize(r.html || "", { ALLOWED_TAGS: ["h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "strong", "em", "u", "s", "ul", "li", "table", "tr", "td", "section"], ALLOWED_ATTR: ["style", "class"] });
      body.appendChild(doc);
    } else if (r.kind === "html") {
      const fr = el("iframe");
      fr.setAttribute("sandbox", "");  // no scripts run, and it can't reach ALICE
      fr.srcdoc = r.text;
      body.appendChild(fr);
    } else if (r.kind === "csv") {
      const sep = /\.tsv$/i.test(r.name) ? "\t" : r.text.split("\n")[0].split(";").length > r.text.split("\n")[0].split(",").length ? ";" : ",";
      const table = el("table", "pv-table");
      r.text.split(/\r?\n/).filter(Boolean).slice(0, 500).forEach((line, i) => {
        const tr = el("tr");
        for (const cell of line.split(sep)) tr.appendChild(el(i ? "td" : "th", "", cell.replace(/^"|"$/g, "")));
        table.appendChild(tr);
      });
      body.appendChild(table);
    } else {
      const pre = el("pre", "pv-code");
      const code = el("code", "language-" + (r.lang || "text"));
      code.textContent = r.text;
      pre.appendChild(code);
      body.appendChild(pre);
      if (r.kind === "code" && window.AliceHL && AliceHL.langOf(r.lang)) code.innerHTML = AliceHL.highlight(r.text, r.lang);
    }
    if (r.truncated) body.appendChild(el("small", "pv-note", _("The file is large: only the start is shown.")));
    d.append(head, body);
    const prev = onDialogClose;
    onDialogClose = () => { document.removeEventListener("keydown", esc); if (prev) prev(); };
  });
}

/* End-of-turn box (next_step tool): a short summary, a single question if there is one, and buttons. A button sends
   its text as the answer. Only the last box is clickable; once a new message is written the older ones fade. */
// the day's cards and suggestion cards (lumiere.js draws them and replaces this)
// eslint-disable-next-line no-unused-vars
function cardNode() {}  // lumiere.js has it
function nextStepCard(card, live) {
  $$(".next-step").forEach((n) => n.classList.add("stale"));
  const box = el("div", "next-step" + (live ? "" : " stale"));
  box.appendChild(el("p", "ns-recap", card.recap || ""));
  if (card.question) {
    const q = el("div", "ns-q");
    q.appendChild(el("b", "", card.question));
    const row = el("div", "ns-acts");
    (card.options || []).forEach((label, i) => {
      const b = el("button", i ? "btn" : "btn accent", label);
      b.addEventListener("click", () => {
        if (box.classList.contains("stale")) return;
        box.classList.add("stale", "answered");
        b.classList.add("chosen");
        submit(label);
      });
      row.appendChild(b);
    });
    q.appendChild(row);
    box.appendChild(q);
  }
  return box;
}

/* ===================================================================== izin */
function onPermission(ev) {
  if (S.perms.has(ev.id)) return;
  hideWorking();
  const card = el("div", "perm" + (ev.risk === "danger" ? " danger" : ev.risk === "send" ? " send" : ""));
  const q = el("div", "perm-q");
  const [verb, icon] = verbFor(ev.name);
  const ic = el("span", "perm-ic");
  ic.appendChild(svg(ev.risk === "danger" ? IC.shield : icon));
  const qt = el("div", "perm-qt");
  const head = ev.risk === "danger" ? _("This may not be undoable")
    : ev.risk === "send" ? _("This message will go to someone else") : _("ALICE asks for permission");
  const headEl = el("b", "", head);
  qt.append(headEl,
    el("small", "", `${verb} · ${ev.name}`));
  q.append(ic, qt);
  const acts = el("div", "perm-actions");
  // The 1-4 keys answer too (as in Claude Code).
  const mk = (label, ans, cls, key) => {
    const b = el("button", "btn " + (cls || ""));
    b.append(document.createTextNode(label), el("kbd", "", key));
    b.addEventListener("click", () => api("/api/permission", { id: ev.id, answer: ans }));
    return b;
  };
  let tick = 0;
  if (ev.pill) {
    // The safety gate's confirmation pill (#1379): only Now and Cancel, and the countdown runs out as Cancel.
    headEl.textContent = _("Confirm before ALICE goes on");
    const left = el("span", "perm-countdown");
    const end = Date.now() + (Number(ev.seconds) || 10) * 1000;
    const draw = () => {
      left.textContent = _("Cancels in {n} s", { n: Math.max(0, Math.ceil((end - Date.now()) / 1000)) });
      if (Date.now() >= end) clearInterval(tick);
    };
    draw();
    tick = setInterval(draw, 250);
    acts.append(mk(_("Now"), "y", "primary", "1"), mk(_("Cancel"), "n", "danger", "2"), left);
  } else {
    // No permanent permission for dangerous or outgoing actions (the server refuses it too).
    const lasting = ev.risk !== "danger" && ev.risk !== "send";
    acts.append(mk(_("Allow"), "y", "primary", "1"), mk(_("Always allow in this session"), "a", "", "2"));
    if (lasting) acts.append(mk(_("Always allow in this project"), "p", "", "3"));
    acts.append(mk(_("Deny"), "n", "danger", lasting ? "4" : "3"));
  }
  const pre = el("pre", ev.name === "run_command" ? "cmd" : "", ev.summary);
  card.append(q, pre, acts);
  card._id = ev.id;
  card._acts = acts;
  card._tick = tick;
  S.perms.set(ev.id, card);
  add(card, true);
}
function onPermissionDone(ev) {
  const card = S.perms.get(ev.id);
  if (!card) return;
  if (card._tick) clearInterval(card._tick);
  const pill = { now: _("Going ahead"), cancel: _("Cancelled"), stopped: _("Cancelled"), timeout: _("Cancelled: no answer in time") }[ev.pill];
  const txt = pill || { y: _("Allowed"), a: _("This tool is always allowed in this session"),
    p: _("Allowed permanently in this project (.alice/permissions.toml)"), n: _("Denied") }[ev.answer] || ev.answer;
  card._acts.replaceWith(el("div", "perm-done " + (ev.answer === "n" ? "no" : "yes"), txt));
  card.classList.add("answered");
}
/* ===================================================================== multiple-choice question */
function onChoice(ev) {
  if (S.perms.has(ev.id)) return;
  hideWorking();
  const card = el("div", "perm choice");
  const q = el("div", "perm-q");
  const qt = el("div", "perm-qt");
  qt.append(el("b", "", ev.question), el("small", "", ev.multi ? _("You can choose more than one") : _("ALICE asks")));
  q.append(qt);
  const acts = el("div", "perm-actions choice-actions");
  const send = (ans) => api("/api/choice", { id: ev.id, answer: ans });
  const picked = new Set();
  (ev.options || []).forEach((o, i) => {
    const [label, desc] = String(o).split(" — ");
    const b = el("button", "btn" + (i === 0 && !ev.multi ? " primary" : ""));  // of several, filled means picked
    b.append(document.createTextNode(label), el("kbd", "", String(i + 1)));
    if (desc) b.title = desc;
    b.addEventListener("click", () => {
      if (!ev.multi) return send(o);
      picked.has(o) ? picked.delete(o) : picked.add(o);
      b.classList.toggle("primary", picked.has(o));
    });
    acts.append(b);
  });
  const other = el("input", "choice-other");
  other.placeholder = _("Write another answer, Enter");
  other.addEventListener("keydown", (e) => { if (e.key === "Enter" && other.value.trim()) send(other.value.trim()); });
  acts.append(other);
  if (ev.multi) {
    const ok = el("button", "btn primary", _("Send"));
    ok.addEventListener("click", () => send([...picked].join(", ") || other.value.trim()));
    acts.append(ok);
  }
  card.append(q, acts);
  card._id = ev.id;
  card._acts = acts;
  card._choice = true;
  S.perms.set(ev.id, card);
  add(card, true);
}
function onChoiceDone(ev) {
  const card = S.perms.get(ev.id);
  if (!card) return;
  card._acts.replaceWith(el("div", "perm-done " + (ev.answer ? "yes" : "no"), ev.answer ? _("Answer: {answer}", { answer: ev.answer }) : _("Cancelled")));
  card.classList.add("answered");
}
function pendingPerm() {
  for (const c of S.perms.values()) if (!c.classList.contains("answered")) return c;
  return null;
}

/* ==================================================================== durum */
const MODES = {
  plan: [_("Plan"), _("Only reads and researches, writes a plan without changing anything"), IC.map],
  ask: [_("Ask"), _("Asks before anything other than reading"), IC.hand],
  auto: [_("Automatic"), _("Asks only for dangerous actions"), IC.shield],
  yolo: [_("Full access"), _("Never asks"), IC.unlock],
};
function shortModel(ref) {
  if (!ref) return _("no model");
  const m = ref.split(":").slice(1).join(":");
  return (m.split("/").pop() || ref).replace(/:free$/, "");
}
// The copy row shows only on the last answer of a turn (as in Claude).
function markFinals() {
  const kids = Array.from(list.children);
  kids.forEach((n, i) => {
    if (!n.classList.contains("turn-ai")) return;
    let final = true;
    for (let j = i + 1; j < kids.length; j++) {
      const k = kids[j];
      if (k.classList.contains("turn-user")) break;
      if (k.classList.contains("turn-ai") || k.classList.contains("tool") || k.classList.contains("todo") ||
          k.classList.contains("tool-group") || k.classList.contains("steps") ||
          k.classList.contains("perm")) { final = false; break; }
    }
    n.classList.toggle("final", final && !(S.busy && i === kids.length - 1 - (S.working ? 1 : 0)));
  });
}

function setBusy(v) {
  if (v && !S.busy) {
    S.turnStart = performance.now();
    S.turn = { tools: 0, errs: 0, files: new Map() };
  }
  const ended = S.busy && !v;
  S.busy = !!v;
  app.classList.toggle("busy", S.busy);
  document.title = S.busy ? "● ALICE" : "ALICE";
  $("#sendBtn").title = S.busy ? _("Stop (Esc)") : _("Send (Enter)");
  $("#sendBtn").setAttribute("aria-label", $("#sendBtn").title);
  if (S.busy && !S.cur && !S.working) showWorking(_("Working"));
  if (!S.busy) { hideWorking(); markFinals(); flushQueue(); setTimeout(collapseSteps, 0); }
  if (ended) { turnSummary(); refreshChanges(); }
  setTodo(S.todo);
  updateSend();
}
// When the work ends, a one-line summary: time, tool count, changed files.
function turnSummary() {
  const t = S.turn;
  S.turn = null;
  if (!t) return;
  const secs = (performance.now() - S.turnStart) / 1000;
  if (!t.tools && secs < 4) return;
  const row = el("div", "turn-sum" + (t.errs ? " has-err" : ""));
  row.appendChild(svg(t.errs ? IC.x : IC.check));
  const parts = [fmtDur(secs)];
  if (t.tools) parts.push(_("{n} tools", { n: t.tools }));
  if (t.errs) parts.push(_("{n} errors", { n: t.errs }));
  row.appendChild(el("span", "", parts.join(" · ")));
  if (t.files.size) {
    let a = 0, d = 0;
    for (const f of t.files.values()) { a += f.a; d += f.d; }
    const ch = el("button", "ts-files");
    ch.append(svg(IC.diff), document.createTextNode(_("{n} files", { n: t.files.size }) + " "), el("span", "a", `+${a}`),
      document.createTextNode(" "), el("span", "d", `−${d}`));
    ch.title = Array.from(t.files.keys()).join("\n");
    ch.addEventListener("click", () => openPanel("changes"));
    row.appendChild(ch);
  }
  add(row);
}
/* ================================================================ update */
// The server checks the branch on GitHub at start and every hour; this bar appears when there is a new commit.
// A version dismissed with "Later" is remembered: the bar came back on every status refresh. It shows again for a new commit.
const updateKey = (u) => (u.available ? "r:" + u.remote : "s:" + u.local);
function updateDismissed(u) {
  try { return localStorage.getItem("alice.updateLater") === updateKey(u); } catch (e) { return false; }
}
function renderUpdate(u, manual) {
  const bar = $("#update");
  S.update = u && (u.available || u.stale) ? u : null;
  if (!S.update) { bar.hidden = true; return; }
  // The bar does not pop up by itself when the repo is on another branch (development), when the code only moved on
  // disk through a manual `git pull` (while developing that is every merge, and the bar kept nagging), or when the
  // user said "Sonra"; the dot next to the version stays and "Güncellemeleri denetle" still shows it. An update that
  // ALICE pulled itself is not hand_pulled, so its _("Restart") bar still appears for everyone.
  const handPulled = !u.available && u.stale && u.hand_pulled;
  const quiet = !manual && bar.hidden && ((u.available && u.off_branch) || handPulled || updateDismissed(u));
  const v0 = $("#ver");
  if (v0 && !v0.querySelector(".up-dot")) v0.appendChild(el("i", "up-dot"));
  if (quiet) return;
  const n = u.count || 0;
  $("#upText").textContent = !u.available
    ? _("New version downloaded · it opens after a restart")
    : (n ? _("A new version is ready · {n} changes", { n }) : _("A new version is ready")) + (u.blocked ? ` — ${u.blocked}` : "");
  $("#upText").title = (u.commits || []).join("\n") || `${u.local} → ${u.remote}`;
  const btn = $("#upApply");
  btn.disabled = false;
  btn.hidden = false;
  btn.textContent = !u.available ? _("Restart") : u.blocked ? _("Update anyway") : _("Update and restart");
  $("#upLater").hidden = false;
  bar.hidden = false;
}
async function applyUpdate() {
  const btn = $("#upApply");
  const forced = !!(S.update && S.update.blocked);
  btn.disabled = true;
  btn.textContent = _("Updating…");
  const r = await api("/api/update/apply", { force: forced });
  if (!r || !r.ok) {
    btn.disabled = false;
    btn.textContent = forced ? _("Update anyway") : _("Update and restart");
    return toast((r && (r.error || r.note)) || _("Could not update"));
  }
  btn.hidden = true;
  $("#upLater").hidden = true;
  $("#upText").textContent = r.note + _(" — ALICE is restarting, a new window opens shortly.");
}
async function checkUpdate() {
  if (ALICE_WEB) return toast(_("ALICE is kept up to date on the server"));
  toast(_("Checking for updates…"));
  const u = await api("/api/update/check", {});
  if (!u) return toast(_("Could not check"));
  if (!u.available && !u.stale) return toast(u.error || _("ALICE is up to date"));
  renderUpdate(u, true);
}

function applyStatus(s) {
  Object.assign(S.status, s);
  const st = S.status;
  if (s.session && !(typeof isCloud === "function" && isCloud())) showsChat(s.session);
  // Session time counts from the chat's first opening (it isn't reset when the page reloads or the app reopens).
  if (s.started) S.started = s.started * 1000;
  if ("moved_to" in s) drawMovedLine();
  if ("team" in s) renderTeam(s.team);
  if (st.cwd !== undefined) {
    // Only the folder name in the top bar; the full path on hover.
    $("#cwd").textContent = st.cwd.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || st.cwd;
    $("#cwdBtn").title = st.cwd + "\n" + _("Click to change the folder");
  }
  if (st.version) $("#ver").textContent = "ALICE " + st.version;
  if ("update" in s) renderUpdate(s.update);
  if (st.user) { $("#userName").textContent = st.user; $("#avatar").textContent = st.user[0].toUpperCase(); }
  else if (ALICE_WEB) $("#userName").textContent = _("Your account");  // nobody has told ALICE a name yet
  if (st.mode) {
    const [label, , icon] = MODES[st.mode] || [st.mode, "", IC.shield];
    $("#modeLabel").textContent = label;
    $("#modeIcon").innerHTML = icon;
    $("#modeBtn").className = "c-btn pill m-" + st.mode;
  }
  $("#modelLabel").textContent = st.model ? prettyModel(st.model) : shortModel(st.model);
  if (st.thinking) {
    // The level the selected model really applies (the nearest one if it doesn't support it); the button fades without support.
    const merged = { ...S.status, ...st };
    const lab = thinkLabel(merged);
    if (lab) {
      const ultra = !!merged.ultracode;
      $("#thinkLabel").textContent = (merged.thinking_kind === "none" ? (ultra ? "" : _("no thinking setting")) : lab[0])
        + (ultra ? (merged.thinking_kind === "none" ? "" : " · ") + "Ultracode" : "");
      const off = merged.thinking_modes ? merged.thinking_mode === "off" : (merged.thinking_effective || st.thinking) === "off";
      $("#thinkIcon").innerHTML = off ? IC.bolt : IC.brain;
      $("#thinkBtn").title = merged.thinking_kind === "none" ? _("This model has no thinking setting")
        : _("Thinking: {level}", { level: lab[1] });
      $("#thinkBtn").classList.toggle("dim", merged.thinking_kind === "none" && !ultra);
      $("#thinkBtn").classList.toggle("ultra", ultra);
    }
  }
  // If the pinned model couldn't answer and a fallback took over, the button shows the chosen one and the bar the one that answered.
  const served = st.served_model || st.model;
  const fellBack = st.brain_pinned && st.served_model && st.served_model !== st.model;
  $("#modelBtn").title = fellBack ? _("Chosen: {model} · last answer from: {served} (the chosen model could not answer)", { model: st.model, served: st.served_model }) : st.model || "";
  $("#stModel").textContent = served || _("no model");
  $("#stModel").classList.toggle("warn", !!fellBack);
  if (st.stats) renderStats(st.stats, st);
  if (st.ctx_limit) {
    const win = st.ctx_window || st.ctx_limit;
    const pct = Math.min(100, (100 * st.ctx_tokens) / win);
    const m = $("#stCtx .meter");
    m.firstElementChild.style.width = pct + "%";
    m.classList.toggle("hot", pct > 75);
    $("#stCtx span").textContent = `${fmtTok(st.ctx_tokens)} / ${fmtTok(win)}`;
  }
  if (st.today_requests !== undefined) $("#stReq").textContent = _("{n} requests today", { n: st.today_requests });
  if (st.decider) $("#stDec").textContent = _("decider: {name}", { name: st.decider });
  if (st.branch !== undefined) {
    $("#branch").textContent = st.branch;
    $("#branchChip").hidden = !st.branch;
    $("#stBranch").textContent = st.branch ? "⎇ " + st.branch : "";
    $$(".st-br").forEach((n) => { n.hidden = !st.branch; });
  }
  if (PREFS.panel && PREFS.tab === "context") renderPanel();
  // Apply busy only when the incoming status has it: a partial update (e.g. a model change) must not end the work with an old busy value.
  if (s.busy !== undefined && s.busy !== S.busy) setBusy(s.busy);
  // A background chat's question isn't drawn into the front one (its event isn't either; the card stayed open after its answer came).
  for (const p of st.pending || []) {
    if (!p.sid || !st.session || p.sid === st.session) (p.type === "ask_choice" ? onChoice : onPermission)(p);
  }
  markSessions();
  onWorkflowSession();
  drawChatTitle();
  if (app.classList.contains("empty")) greet();
}
async function refreshStatus() {
  if (typeof isCloud === "function" && isCloud()) return refreshCloudStatus();  // the open chat is a cloud chat (cloud.js)
  const asked = S.status.session;
  const s = await api("/api/state");
  if (ALICE_WEB && asked !== S.status.session) return s;  // another chat was opened meanwhile
  if (s && s.version && !(typeof isCloud === "function" && isCloud())) applyStatus(s);
  return s;
}
$("#upApply").addEventListener("click", applyUpdate);
$("#upLater").addEventListener("click", () => {
  $("#update").hidden = true;
  try { if (S.update) localStorage.setItem("alice.updateLater", updateKey(S.update)); } catch (e) { /* storage is off */ }
});

/* ============================================================ history/session */
// A long chat draws only its last messages: every row stays in the page, and a chat of 500 messages held ~25,000
// elements and ~170 MB more in the window's renderer than its last 120 (#1175). "Load earlier messages" draws more.
const HISTORY_WINDOW = 120;
const HIST = { items: [], shown: HISTORY_WINDOW, more: false, drawn: 0 };
// Where the drawn part starts: back to the user message that opens the turn when it is close, so a turn isn't cut.
function historyStart(items, shown) {
  const start = Math.max(0, items.length - shown);
  if (start === 0) return 0;  // drawn whole (an empty chat too)
  for (let i = start; i >= 0 && start - i < 40; i--) {
    if (items[i].type === "user") return i;
  }
  return start;
}
function earlierButton(hidden) {
  const b = el("button", "hist-earlier", _("Load earlier messages ({n})", { n: hidden }));
  b.addEventListener("click", async () => {
    if (S.busy) { toast(_("Wait until the reply finishes")); return; }  // a redraw would drop the running rows
    const drawn = HIST.drawn;
    // Fetched again: messages sent and answered since the chat was drawn are only on the page, not in HIST.items.
    const fresh = await api(typeof isCloud === "function" && isCloud() ? "/api/cloud/history?sid=" + encodeURIComponent(CLOUD.sid) : "/api/history");
    if (!Array.isArray(fresh)) { toast(_("Could not load the earlier messages")); return; }  // keep what is on the page
    if (HIST.drawn !== drawn) return;  // another chat was drawn meanwhile
    if (S.busy) { toast(_("Wait until the reply finishes")); return; }
    const fromBottom = scroller.scrollHeight - scroller.scrollTop;
    HIST.shown += HISTORY_WINDOW;
    HIST.more = true;  // a flag, not an argument: lumiere.js wraps renderHistory(items)
    try { renderHistory(fresh); } finally { HIST.more = false; }
    const keep = () => { scroller.scrollTop = scroller.scrollHeight - fromBottom; updateJump(); };
    keep();
    setTimeout(keep, 0);  // after the steps fold
  });
  return b;
}
function renderHistory(items) {
  clearChat();
  HIST.items = items || [];
  if (!HIST.more) HIST.shown = HISTORY_WINDOW;
  HIST.more = false;
  HIST.drawn++;
  const start = historyStart(HIST.items, HIST.shown);
  if (start > 0) add(earlierButton(start), true);
  for (const it of HIST.items.slice(start)) {
    if (it.type === "user") {
      const row = addUser(it.text, it.mi, null, it); remember(it.text); if (it.reactions) showReactions(row, it.reactions);
      if (it.rids && typeof wvMarkReceipt === "function") wvMarkReceipt(it.rids, it.receipt, it.text);
    }
    else if (it.type === "report") addReport(it);
    else if (it.type === "assistant") addAiStatic(it.text, it);
    else if (it.type === "info") addNote(it.text);
    else if (it.type === "tool") finishTool(toolRow(null, it.name, it.summary, false), { is_error: it.is_error, text: it.text,
      files: it.files, card: it.card });
    else if (it.type === "card") { const n = cardNode(it.card); if (n) add(n, true); }
  }
  if (!items || !items.length) setEmpty(true);
  markFinals();
  setTimeout(collapseSteps, 0);  // after the summaries are written (with setTimeout)
  toBottom(true);
}
async function loadHistory() {
  if (typeof isCloud === "function" && isCloud()) return loadCloudHistory();
  loadWorkflows();  // at the start and after a reconnect: events may have been missed
  const key = chatKey();
  const items = await api("/api/history");
  if (key && chatKey() !== key) return;  // another chat was opened meanwhile: it draws its own
  if (!(typeof isCloud === "function" && isCloud())) renderHistory(items);
}

// Sidebar: chats filtered by search and grouped by date.
async function loadSessions() {
  const rows = await api("/api/sessions");
  S.pcSessions = Array.isArray(rows) ? rows : [];
  S.sessions = typeof withCloudSessions === "function" ? withCloudSessions(S.pcSessions) : S.pcSessions;  // and the account's cloud chats (cloud.js), read now and then
  drawSessions();
  if (typeof refreshCloudSessions === "function") refreshCloudSessions();
}
function relTime(ts) {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return _("now");
  if (s < 3600) return _("{n} min", { n: Math.floor(s / 60) });
  if (s < 86400) return _("{n} h", { n: Math.floor(s / 3600) });
  if (s < 7 * 86400) return _("{n} d", { n: Math.floor(s / 86400) });
  return new Date(ts * 1000).toLocaleDateString(ALICE_LOCALE, { day: "numeric", month: "short" });
}
function dayGroup(ts) {
  if (!ts) return _("Older");
  const d = new Date(ts * 1000), now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000;
  if (ts >= start) return _("Today");
  if (ts >= start - 86400) return _("Yesterday");
  if (ts >= start - 6 * 86400) return _("This week");
  if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth()) return _("This month");
  return _("Older");
}
function drawSessions() {
  const nav = $("#sessions");
  nav.replaceChildren();
  const q = ($("#sessSearch").value || "").trim().toLocaleLowerCase(ALICE_LOCALE);
  const rows = (S.sessions || []).filter((s) => !q || (s.title + " " + s.cwd).toLocaleLowerCase(ALICE_LOCALE).includes(q));
  if (!rows.length) {
    nav.appendChild(el("div", "side-empty", q ? _("No matching chats") : _("No chats yet")));
    drawChatTitle();
    return;
  }
  // Pinned ones on top, the rest by day.
  const ordered = [...rows.filter((s) => s.pinned), ...rows.filter((s) => !s.pinned)];
  let group = null;
  for (const s of ordered) {
    const g = s.pinned ? _("Pinned") : dayGroup(s.updated);
    if (g !== group) { group = g; nav.appendChild(el("div", "side-label", g)); }
    const b = el("div", "sess" + (s.pinned ? " pinned" : ""));
    b.dataset.id = s.id;
    b.tabIndex = 0;
    b.title = `${s.title}\n${s.cwd}`;
    // Two lines: the title, and under it when it was last used and in which folder.
    const ic = el("i", "sess-ic");
    ic.appendChild(svg(IC.code));
    const txt = el("div", "sess-txt");
    const folder = (s.cwd || "").split(/[\\/]/).filter(Boolean).pop() || "";
    txt.append(el("span", "st", s.title || _("(empty)")), el("small", "sess-sub", [relTime(s.updated), folder].filter(Boolean).join(" · ")));
    b.append(ic, txt);
    const more = el("button", "more");
    more.title = _("More");
    more.setAttribute("aria-label", _("Chat actions"));
    more.appendChild(svg(IC.more));
    more.addEventListener("click", (e) => { e.stopPropagation(); sessionMenu(more, s); });
    b.appendChild(more);
    b.addEventListener("click", () => resume(s.id));
    b.addEventListener("keydown", (e) => { if (e.key === "Enter") resume(s.id); if (e.key === "F2") renameSession(s); });
    b.addEventListener("dblclick", (e) => { e.preventDefault(); renameSession(s); });
    nav.appendChild(b);
  }
  markSessions();
  drawChatTitle();
}
function sessionMenu(anchor, s) {
  openMenu(anchor, (m) => {
    menuItem(m, IC.edit, _("Rename"), _("F2 or double-click"), () => renameSession(s));
    menuItem(m, IC.pin, s.pinned ? _("Unpin") : _("Pin"), s.pinned ? "" : _("Stays at the top of the list"), async () => {
      await api("/api/session/pin", { id: s.id, pinned: !s.pinned });
      loadSessions();
    });
    moveItems(m, s);
    menuItem(m, IC.file, _("Export as Markdown"), _("Saves the chat as a .md file"), () => exportSession(s));
    menuItem(m, IC.trash, _("Delete"), _("Permanently from history"), async () => {
      if (!(await confirmDialog(_("Delete the chat?"), _("\"{title}\" will be deleted from history permanently.", { title: s.title || _("(empty)") }), _("Delete")))) return;
      const r = await api("/api/session/delete", { id: s.id });
      if (r && r.ok === false) return toast(r.error || _("Could not delete"));
      leaveDeleted(s.id);
      loadSessions();
    });
  }, "right", true);
}
// A chat as Markdown (#573): the server builds the text, the browser saves it as "<chat title>.md".
async function exportSession(s) {
  const r = await api("/api/session/export?id=" + encodeURIComponent(s.id));
  if (!r || r.ok === false || typeof r.markdown !== "string") return toast((r && r.error) || _("Could not export"));
  // Characters Windows and macOS refuse in file names become "_"; a long title is cut.
  const name = (r.title || s.title || "chat").replace(/[\\/:*?"<>|\x00-\x1f]+/g, "_").trim().slice(0, 80) || "chat";
  const url = URL.createObjectURL(new Blob([r.markdown], { type: "text/markdown;charset=utf-8" }));
  const a = el("a");
  a.href = url;
  a.download = name + ".md";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
// Rename in place: the title in the row or the top bar turns into a text box. Enter saves, Esc cancels;
// leaving it empty goes back to the automatic title.
function renameSession(s, host) {
  const span = host || document.querySelector(`.sess[data-id="${CSS.escape(s.id)}"] .st`);
  if (!span) return;
  const inp = el("input", "rename-in");
  inp.type = "text";
  inp.value = s.title || "";
  inp.placeholder = s.auto_title || _("Chat name");
  const done = async (save) => {
    if (inp._done) return;
    inp._done = true;
    const value = inp.value.trim();
    inp.replaceWith(span);
    if (save && value !== (s.title || "")) {
      span.textContent = value || s.auto_title || s.title;
      await api("/api/session/rename", { id: s.id, title: value });
      await loadSessions();
    }
  };
  inp.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") done(true);
    if (e.key === "Escape") done(false);
  });
  inp.addEventListener("click", (e) => e.stopPropagation());
  inp.addEventListener("blur", () => done(true));
  span.replaceWith(inp);
  inp.focus(); inp.select();
}
// Top bar: the name of the open chat (click to rename).
function drawChatTitle() {
  const t = $("#chatTitle");
  if (!t) return;
  const s = (S.sessions || []).find((x) => x.id === S.status.session);
  t.textContent = s ? (s.title || _("(empty)")) : _("New chat");
  t.classList.toggle("new", !s);
  const rename = s && s.host !== "cloud";  // the cloud can't rename a chat yet (cloud.js)
  t.title = rename ? _("Click to rename") : "";
  t.disabled = !rename;
}
// The chat in front and the ones still running in the background (you can switch chats while one is working).
function markSessions() {
  const running = new Set(S.status.running || []);
  $$(".sess").forEach((b) => {
    b.classList.toggle("active", b.dataset.id === S.status.session);
    b.classList.toggle("running", running.has(b.dataset.id));
    if (running.has(b.dataset.id)) b.title = b.title.replace(/^(⏳ [^\n]*\n)?/, "⏳ " + _("running in the background") + "\n");
  });
}
// On a chat switch: the front chat's pending messages must not go to the new one, nor its turn summary be written there.
// The busy state is dropped quietly; the new chat's state arrives through applyStatus.
// What was typed, attached or queued stays with the chat it was written in (takeDraft gives it back there): it used to be sent
// to whatever chat was opened next, or, when it was queued, to be thrown away.
const DRAFTS = {};
const chatKey = () => (typeof isCloud === "function" && isCloud() ? "cloud:" + CLOUD.sid : S.status.session || "");
// from: the key of the chat being left, taken before the server was asked: a status event of the new chat can arrive before
// the answer (a chat in another folder), and the draft then went along into that chat.
function leaveChat(from = chatKey()) {
  const text = input.value.startsWith("/") ? "" : input.value;  // a command such as /new is what leads away
  if (text.trim() || S.attachments.length || S.textFiles.length || S.queue.length) {
    DRAFTS[from] = { text, images: S.attachments, files: S.textFiles, pasted: S.pasted, queue: S.queue };
  }
  if (S.queue.length) toast(_("The queued message waits in that chat until you open it again"));
  input.value = ""; S.attachments = []; S.textFiles = []; S.pasted = []; S.queue = [];
  drawAttachments();
  autosize();
  drawQueue();
  if (typeof LD !== "undefined" && LD.peek) { LD.peek.at = 0; LD.peek.subs = null; }  // that chat's subagents
  S.busy = false;
  setBusy(false);
}
// After applyStatus of the chat that was opened.
function takeDraft() {
  const d = DRAFTS[chatKey()];
  if (!d) return;
  delete DRAFTS[chatKey()];
  if (!input.value) input.value = d.text;
  S.attachments = d.images.concat(S.attachments); S.textFiles = d.files.concat(S.textFiles); S.pasted = d.pasted;
  S.queue = d.queue.concat(S.queue);
  drawAttachments();
  autosize();
  drawQueue();
  if (!S.busy) flushQueue();
}
// A message went out: exactly it leaves the box it was written in, or that chat's saved draft when another chat was opened
// meanwhile. What was written or attached since stays. key, typed: the chat and the box's words as it was sent.
function sentOut(key, typed, images, files) {
  const rest = (text) => (typed && text.startsWith(typed) ? text.slice(typed.length).trimStart() : text);
  const unsent = (list) => list.filter((x) => !images.includes(x) && !files.includes(x));
  const still = (list, text) => (list || []).filter((p) => text.includes(p));
  const d = DRAFTS[key];
  if (d) {
    d.text = rest(d.text); d.images = unsent(d.images); d.files = unsent(d.files); d.pasted = still(d.pasted, d.text);
  } else if (chatKey() === key || input.value === typed) {
    input.value = rest(input.value); S.attachments = unsent(S.attachments); S.textFiles = unsent(S.textFiles);
    S.pasted = still(S.pasted, input.value);
    drawAttachments();
    autosize();
  }
}
$("#sessSearch").addEventListener("input", drawSessions);
$("#sessSearch").addEventListener("keydown", (e) => { if (e.key === "Escape") { e.target.value = ""; drawSessions(); e.target.blur(); } });
// The last chat clicked wins: the answer of an earlier click, when it comes after, is dropped. from: the chat on screen while
// an answer is awaited (a status event can name the new chat before that).
const OPENING = { clicks: 0, from: null };
function opening() {
  const click = ++OPENING.clicks, from = OPENING.from ?? (OPENING.from = chatKey());
  return { from, late: () => { if (click !== OPENING.clicks) return true; OPENING.from = null; return false; } };
}
async function resume(id) {
  if (app.dataset.sec !== "chat") markSection("chat");
  // Clicking a chat while the project screen is open closes the project first; for the same chat it just returns to it.
  if (S.proj) { closeProject(); drawSessions(); }
  // While another chat is on its way, the one on screen is asked for again: the computer may have switched already.
  if (id === S.status.session && OPENING.from === null) { closeSideOnMobile(); return; }
  // A working chat doesn't stop: it goes on in the background and is marked in the sidebar.
  const mine = opening(), from = mine.from;
  const r = await api("/api/resume", { id });
  if (mine.late()) return;
  if (!r.ok) return toast(r.error || _("Could not load the session"));
  leaveChat(from);
  if (typeof leaveCloud === "function") leaveCloud();
  if (r.session) S.status.session = r.session;  // the history's pictures are asked for by the chat's id
  renderHistory(r.history);
  applyStatus(r);
  takeDraft();
  refreshChanges();
  closeSideOnMobile();
}
// /clear: the chat in front is emptied in place. It used to open a new chat, and the one /clear was typed in kept
// everything (hayat, Dec 16). false: it could not (a job is running) and said why.
async function clearChat_() {
  if (S.proj) closeProject();
  markSection("chat");
  const from = chatKey();
  const r = await api("/api/clear", {});
  if (!r.ok) { toast(r.error || _("Could not clear the conversation")); return false; }
  const waiting = S.queue;  // queued: back into the box, not sent by itself into the emptied chat
  S.queue = [];
  leaveChat(from);
  if (typeof leaveCloud === "function") leaveCloud();
  clearChat(); applyStatus(r); takeDraft(); loadSessions(); refreshChanges(); input.focus();  // the same chat: what was attached stays
  S.queue = waiting;
  queueBack();
  return true;
}
// The chat in front was deleted, here or on the phone: what is written on in it would not be kept. Both the answer and the event say so.
let LEFT = "";
async function leaveDeleted(id) {
  if (id !== S.status.session || LEFT === id) return false;
  LEFT = id;
  const ok = await newChat();
  if (!ok) { LEFT = ""; return ok; }
  const d = DRAFTS[id];  // what was being written goes on in the new chat: the deleted one can't be opened again
  if (d) {
    delete DRAFTS[id];
    d.text = [...d.queue.map((q) => q.text), d.text].filter((t) => t && t.trim()).join("\n\n");  // queued: not sent by itself
    d.pasted = (d.pasted || []).concat(d.queue.flatMap((q) => q.pasted || []));
    d.images = d.queue.flatMap((q) => q.images || []).concat(d.images);
    d.files = d.queue.flatMap((q) => q.chips || []).concat(d.files);
    d.queue = [];
    DRAFTS[chatKey()] = d;
    takeDraft();
  }
  return ok;
}
async function newChat() {
  if (S.proj) closeProject();
  markSection("chat");
  const mine = opening(), from = mine.from;
  const r = await api("/api/new", {});
  if (mine.late()) return false;
  if (!r.ok) { toast(r.error || _("Could not open a new chat")); return false; }
  leaveChat(from);
  if (typeof leaveCloud === "function") leaveCloud();
  clearChat(); applyStatus(r); loadSessions(); refreshChanges(); input.focus();
  return true;
}
async function rewindTo(mi, edit) {
  if (typeof isCloud === "function" && isCloud()) return;  // the computer would rewind its own chat, and its files
  if (S.busy) return toast(_("Stop the current job first"));
  const key = chatKey();
  const ok = await confirmDialog(edit ? _("Edit the message") : _("Rewind to here"),
    _("The conversation goes back to before this message. Changes ALICE made with the file tools after it are undone (changes made with commands can't be undone)."),
    edit ? _("Edit") : _("Rewind"));
  if (!ok || chatKey() !== key) return;  // the server rewinds the chat in front, which is another one by now
  const r = await api("/api/rewind", { mi });
  if (!r.ok) return toast(r.error || _("Could not rewind"));
  if (chatKey() !== key) return;  // another chat was opened meanwhile
  renderHistory(r.history);
  applyStatus(r);
  refreshChanges();
  toast(r.restored && r.restored.length ? _("Rewound, {n} files restored", { n: r.restored.length }) : _("Rewound"));
  if (edit) { input.value = r.text; S.pasted = r.pasted || []; autosize(); input.focus(); }
}

// Edit a message in place: the bubble turns into a text box; Send rewinds the conversation to before that message and sends the new text.
function editInline(wrap, text, mi) {
  if (wrap.querySelector(".edit-box")) return;
  const box = el("div", "edit-box");
  const ta = el("textarea");
  ta.setAttribute("aria-label", _("Edit the message"));
  ta.value = text;
  ta.rows = 1;
  const fit = () => { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 320) + "px"; };
  const row = el("div", "edit-row");
  row.appendChild(el("small", "", _("Everything after it is deleted and ALICE's file changes are undone")));
  const cancel = el("button", "btn", _("Cancel"));
  const send = el("button", "btn primary", _("Send"));
  row.append(cancel, send);
  box.append(ta, row);
  wrap.classList.add("editing");
  wrap.appendChild(box);
  const close = () => { box.remove(); wrap.classList.remove("editing"); };
  const go = async () => {
    const t = ta.value.trim();
    if (!t || send.disabled) return;  // Enter again while the first is on its way
    send.disabled = cancel.disabled = true;
    if (!(await resendFrom(mi, t))) { send.disabled = cancel.disabled = false; return; }
  };
  cancel.addEventListener("click", close);
  send.addEventListener("click", go);
  ta.addEventListener("input", fit);
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }  // not Stop as well
    else if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); go(); }
  });
  fit();
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
}
// If ALICE is working, stop it first (waits at most ~10 sec for it to finish), then rewind and send the new text.
async function resendFrom(mi, text) {
  if (typeof isCloud === "function" && isCloud()) return false;
  const key = chatKey();
  // Another chat was opened meanwhile: the new words are neither sent into it nor lost.
  const elsewhere = () => {
    if (chatKey() === key) return false;
    const d = DRAFTS[key] || (DRAFTS[key] = { text: "", images: [], files: [], pasted: [], queue: [] });
    d.text = [d.text, text].filter((t) => t && t.trim()).join("\n\n");
    toast(_("Your edited message is waiting in that chat, not sent"));
    return true;
  };
  if (S.busy) {
    stop();
    for (let i = 0; i < 50 && S.busy; i++) { await new Promise((r) => setTimeout(r, 200)); await refreshStatus(); }
    if (S.busy && chatKey() === key) { toast(_("ALICE hasn't stopped yet, try again in a moment")); return false; }
  }
  if (elsewhere()) return false;
  const r = await api("/api/rewind", { mi });
  if (!r.ok) { toast(r.error || _("Could not edit")); return false; }
  if (elsewhere()) return true;
  renderHistory(r.history);
  applyStatus(r);
  refreshChanges();
  if (r.restored && r.restored.length) toast(_("{n} files restored", { n: r.restored.length }));
  if ((await submit(text, r.pasted || [])) === false && !elsewhere()) {  // rewound but not sent: the new words are not lost
    S.pasted = (S.pasted || []).concat(r.pasted || []);
    input.value = [text, input.value].filter((t) => t && t.trim()).join("\n\n");
    autosize();
  }
  return true;
}

/* ============================================================ status bar panels */
// Session statistics, token use and context breakdown: a short summary in the bar, a detail panel on hover.
function fmtDurShort(s) {
  s = Math.round(s || 0);
  if (s < 60) return _("{s}s", { s });
  const m = Math.floor(s / 60), r = s % 60;
  return m < 60 ? _("{m}m{s}s", { m, s: String(r).padStart(2, "0") }) : _("{h}h{m}m", { h: Math.floor(m / 60), m: String(m % 60).padStart(2, "0") });
}
function popRows(pop, title, total, rows, extra) {
  pop.replaceChildren();
  const head = el("div", "sp-head");
  head.append(el("b", "", title), el("span", "", total));
  pop.appendChild(head);
  if (extra) pop.appendChild(extra);
  for (const [label, value, dot] of rows) {
    const r = el("div", "sp-row");
    const l = el("span", "sp-l");
    if (dot) { const d = el("i", "sp-dot"); d.style.background = dot; l.appendChild(d); }
    l.appendChild(document.createTextNode(label));
    r.append(l, el("span", "sp-v", value));
    pop.appendChild(r);
  }
}
function renderStats(s, st) {
  const nf = (n) => Number(n || 0).toLocaleString(ALICE_LOCALE);
  const stats = $("#stStats"), tok = $("#stTok"), ctx = $("#stCtx");
  stats.hidden = !s.turns;
  if (s.turns) {
    stats.querySelector("span").textContent = _("{turns} turns {steps} steps", { turns: s.turns, steps: s.steps }) + (s.tps ? ` · ${s.tps} tok/s` : "");
    popRows(stats.querySelector(".st-pop"), _("Session stats"), _("{turns} turns {steps} steps", { turns: s.turns, steps: s.steps }), [
      [_("Model time"), fmtDurShort(s.llm_s)], [_("Tool time"), fmtDurShort(s.tool_s)],
      [_("Avg. time to first token (TTFT)"), s.ttft ? _("{s}s", { s: s.ttft.toFixed(1) }) : "—"],
      [_("Tokens per second (TPS)"), s.tps ? `${s.tps} tok/s` : "—"]]);
  }
  const total = (s.input || 0) + (s.output || 0);
  tok.hidden = !total;
  if (total) {
    const hit = s.input ? Math.round(100 * (s.cached || 0) / s.input) : 0;
    tok.querySelector("span").textContent = `${fmtTok(total)} tok` + (s.cached ? _(" · cache {pct}%", { pct: hit }) : "");
    const more = el("button", "act sp-more", _("Breakdown: where the tokens went →"));
    more.addEventListener("click", (e) => { e.stopPropagation(); showTokenUsage(); });
    popRows(tok.querySelector(".st-pop"), _("Token usage"), `${nf(total)} tok`, [
      [_("From cache (cache hit)"), s.cached ? `%${hit}` : "—"], [_("Uncached input"), nf((s.input || 0) - (s.cached || 0))],
      [_("Input from cache"), nf(s.cached)], [_("Written to cache"), s.written ? nf(s.written) : "—"],
      [_("Output"), nf(s.output)]]);
    tok.querySelector(".st-pop").appendChild(more);
  }
  const win = st.ctx_window || st.ctx_limit;
  if (win && s.ctx) {
    const pct = Math.min(100, Math.round(100 * (st.ctx_tokens || s.ctx.total) / win));
    const bar = el("div", "sp-bar");
    for (const [v, c] of [[s.ctx.system, "var(--faint)"], [s.ctx.tools, "#a78bfa"], [s.ctx.messages, "var(--accent)"]]) {
      const i = el("i");
      i.style.width = Math.max(0, 100 * v / win) + "%";
      i.style.background = c;
      bar.appendChild(i);
    }
    const note = el("small", "sp-note", _("At {n} tokens the older conversation is summarized automatically.", { n: fmtTok(st.ctx_limit) }));
    const box = el("div");
    box.append(bar, note);
    popRows(ctx.querySelector(".st-pop"), _("Context {pct}% full", { pct }), `~${fmtTok(st.ctx_tokens || s.ctx.total)} / ${fmtTok(win)}`, [
      [_("System prompt"), "~" + fmtTok(s.ctx.system), "var(--faint)"], [_("Tool definitions"), "~" + fmtTok(s.ctx.tools), "#a78bfa"],
      [_("Messages"), "~" + fmtTok(s.ctx.messages), "var(--accent)"]], box);
  }
}

/* Usage breakdown: which model the tokens went to in this session, and which tool outputs the context went to. Opens from the
   token bubble in the status bar or from the usage tool's card. */
function usageBars(rows, label, value, sub, color) {
  const box = el("div", "us-list");
  const max = Math.max(1, ...rows.map(value));
  for (const r of rows) {
    const row = el("div", "us-row");
    const head = el("div", "us-head");
    head.append(el("span", "us-name", label(r)), el("span", "us-v", fmtTok(value(r))));
    const bar = el("div", "us-bar");
    const fill = el("i");
    fill.style.width = (100 * value(r) / max) + "%";
    fill.style.background = color;
    bar.appendChild(fill);
    row.append(head, bar, el("small", "", sub(r)));
    box.appendChild(row);
  }
  return box;
}
function renderUsage(u) {
  const box = el("div", "usage");
  const nf = (n) => Number(n || 0).toLocaleString(ALICE_LOCALE);
  const hit = u.input ? Math.round(100 * (u.cached || 0) / u.input) : 0;
  box.appendChild(el("div", "us-sum", _("{turns} turns · {steps} model calls · input {input} (cache {pct}%) · output {output}",
    { turns: u.turns, steps: u.steps, input: fmtTok(u.input), pct: hit, output: fmtTok(u.output) })));
  box.appendChild(el("div", "sec", _("Models (input + output)")));
  if (u.models && u.models.length) {
    box.appendChild(usageBars(u.models, (m) => m.model, (m) => m.input + m.output,
      (m) => _("{calls} calls · input {input} (from cache {cached}{written}) · output {output} · {time}", {
        calls: m.calls, input: nf(m.input), cached: nf(m.cached), output: nf(m.output), time: fmtDurShort(m.seconds),
        written: m.written ? _(", written {n}", { n: nf(m.written) }) : "" }),
      "var(--accent)"));
  } else box.appendChild(el("div", "note", _("No model calls yet.")));
  box.appendChild(el("div", "sec", _("Tool output (added to the context)")));
  if (u.tools && u.tools.length) {
    box.appendChild(usageBars(u.tools.slice(0, 12), (t) => t.tool, (t) => t.tokens,
      (t) => _("{n} times", { n: t.calls }) + (t.errors ? " · " + _("{n} errors", { n: t.errors }) : ""), "#a78bfa"));
  } else box.appendChild(el("div", "note", _("No tools used.")));
  const c = u.ctx || {};
  box.appendChild(el("div", "sec", _("Context now ~{n}", { n: fmtTok(c.total || 0) })));
  box.appendChild(usageBars([{ n: _("System prompt"), v: c.system || 0 }, { n: _("Tool definitions"), v: c.tools || 0 },
    { n: _("Messages"), v: c.messages || 0 }], (r) => r.n, (r) => r.v, () => "", "var(--faint)"));
  const tip = [];
  if (u.input && hit < 30 && u.steps > 4) tip.push(_("Low cache rate: if the model switches often, the context is paid for again on every switch."));
  const big = (u.tools || [])[0];
  if (big && c.total && big.tokens > c.total * 0.3) tip.push(_("{tool} output fills most of the context; narrower queries or /compact help.", { tool: big.tool }));
  if (u.steps && c.tools && c.total && c.tools > c.total * 0.35) tip.push(_("Tool definitions are over a third of the context: turning off unneeded connections frees room."));
  for (const t of tip) box.appendChild(el("div", "us-tip", t));
  return box;
}
async function showTokenUsage() {
  const u = await api("/api/usage");
  if (!u || u.ok === false) return toast((u && u.error) || _("could not get the stats"));
  showDialog((d) => {
    d.classList.add("usage-dialog");
    d.append(el("h3", "", _("Usage breakdown")), renderUsage(u));
    const row = el("div", "row");
    const ok = el("button", "btn primary", _("Close"));
    ok.addEventListener("click", closeDialog);
    row.appendChild(ok);
    d.appendChild(row);
  });
}
