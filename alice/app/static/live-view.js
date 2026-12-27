"use strict";
/* What ALICE Live's bar looks like (live.html, live.css), drawn from the state that live.js keeps (`live`): which one thing the
   line says, what stands in the card, the menu, and the window that follows the page. Nothing here talks to ALICE; a part
   of the page is only built again when what it says has changed, so a button is never swapped under the finger that presses it. */

const $ = (s) => document.querySelector(s);
const root = $("#live"), card = $("#card"), menu = $("#menu"), q = $("#q");
const shell = $("#shell"), topBox = $("#top"), mic = $("#mic");
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};
const SVG = (paths) => `<svg class="at-i" viewBox="0 0 24 24">${paths}</svg>`;
const ICON = {
  drive: '<path d="M4.04 4.69a.5.5 0 0 1 .65-.65l16 6.5a.5.5 0 0 1-.06.95l-6.13 1.58a2 2 0 0 0-1.43 1.43l-1.58 6.13a.5.5 0 0 1-.95.06z"/>',
  guide: '<path d="M12 13v8"/><path d="M12 3v3"/><path d="M18 6a2 2 0 0 1 1.39.56l2.3 2.22a1 1 0 0 1 0 1.44l-2.3 2.22A2 2 0 0 1 18 13H6a2 2 0 0 1-1.39-.56l-2.3-2.22a1 1 0 0 1 0-1.44l2.3-2.22A2 2 0 0 1 6 6z"/>',
  dry_run: '<path d="M2.06 12.35a1 1 0 0 1 0-.7 10.75 10.75 0 0 1 19.88 0 1 1 0 0 1 0 .7 10.75 10.75 0 0 1-19.88 0"/><circle cx="12" cy="12" r="3"/>',
  background: '<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z"/><path d="m2 12 8.58 3.91a2 2 0 0 0 1.66 0L21 12"/><path d="m2 17 8.58 3.91a2 2 0 0 0 1.66 0L21 17"/>',
  shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
  mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M19 10v1a7 7 0 0 1-14 0v-1"/>',
  text: '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>',
  sound: '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/>',
  monitor: '<rect width="20" height="14" x="2" y="3" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>',
  folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  command: '<path d="M15 6v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3V6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3"/>',
  step: '<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  clip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
  file: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>',
  window: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M10 4v4"/><path d="M2 8h20"/><path d="M6 4v4"/>',
  area: '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/><path d="M7 12h10"/><path d="M12 7v10"/>',
  pen: '<path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.38 2.62a2.12 2.12 0 1 1 3 3L12.36 14.64a2 2 0 0 1-.85.5l-2.87.84a.5.5 0 0 1-.62-.62l.84-2.87a2 2 0 0 1 .5-.85z"/>',
};
// The four ways ALICE works (alice/modes/policy.py MODES), each with its tint.
const MODES = {
  drive: { tint: "blue", name: () => _("Drive"), desc: () => _("ALICE clicks and types for you. Esc twice stops her.") },
  guide: { tint: "aqua", name: () => _("Guide"), desc: () => _("ALICE only shows you the way. She never clicks or types.") },
  dry_run: { tint: "yellow", name: () => _("Preview mode"), desc: () => _("ALICE plans the steps and shows them. Nothing runs until you say so.") },
  background: { tint: "violet", name: () => _("Background"), desc: () => _("ALICE works out of sight, without taking your screen or pointer.") },
};
const OFF = {
  drive: () => _("Turned off in Settings > Computer control."),
  background: () => _("Turn on Background actions in Settings > Computer control."),
};


/* ------------------------------------------------------------------ what she has to say, in one place */
// The line in the bar and the answer in the card. Whatever else is to show it (a pointer of her own on the screen) takes it from here.
const said = () => ({ phase: shownPhase(), line: statusText(), answer: live.reply, failed: live.replyErr });
function shownPhase() {
  // while the user's words are being recorded nothing that ends or begins meanwhile hides it, only a question that waits
  if (live.listening && !live.ear && !["asking", "taken"].includes(live.phase)) return "listening";
  if (["idle", "done"].includes(live.phase)) {
    if (live.replyErr) return "error";
    if (live.halted) return "stopped";
    if (live.ear) return "listening";
  }
  return live.phase;
}
function statusText() {
  const now = live.steps.find((s) => s.state === "now");
  if (live.gone) return _("ALICE isn't running. Close this bar and open it again");
  if (live.dropping) return _("Let go to attach");
  if (live.note && !["asking", "taken"].includes(live.phase)) return live.note;
  switch (shownPhase()) {
    case "listening": return live.partial ? "“" + live.partial + "”" : hearsText();
    case "thinking": return _("Thinking…");
    case "acting": return now ? now.text : _("Working…");
    case "asking": return _("Waiting for you");
    case "taken": return live.paused ? _("Paused") : _("Stopped");
    case "preview": return _("Preview ready, nothing ran");
    case "stopped": return _("Stopped");
    case "error": return live.ear ? hearsText() : live.phase === "done" ? _("Something went wrong") : "";
    case "done": return _("Done");
    default: return "";
  }
}
// what the microphone hears right now: never just "Listening…" when that isn't all there is to say
function hearsText() {
  const h = live.hears;
  if (live.deaf === "stopped") return _("Not listening: no sound comes from the microphone");
  if (live.deaf === "behind") return _("I'm catching up. Nothing you say is lost");
  if (h.state === "hearing") return h.said ? "“" + h.said + "”" : _("I hear you…");
  if (h.state === "unheard") return _("I made out no words. Say it again");
  if (h.state === "unanswered") return _("No answer came. Say it again");
  if (h.state === "press") return _("Press the microphone when you're done");
  return _("Listening…");
}

/* ------------------------------------------------------------------ the page */
// Build a part again only when what it shows is something else than before
const drawn = new Map();
function redo(id, what, build) {
  const key = JSON.stringify(what);
  if (drawn.get(id) === key) return false;
  drawn.set(id, key);
  build($("#" + id));
  return true;
}
const icon = (paths) => { const n = el("span", "at-ic"); n.innerHTML = SVG(paths); return n; };
const two = (title, text) => { const t = el("span", "lv-two"); t.append(el("b", null, title)); if (text) t.append(el("small", null, text)); return t; };

function draw() {
  if ((live.ask || live.choice) && !menu.hidden) openMenu(false);  // a question that waits is never behind a menu
  drawBar();
  drawCard();
  fitWindow();
}

function drawBar() {
  const m = MODES[live.mode] || MODES.drive, line = q.value && !live.note ? "" : statusText();
  root.dataset.mode = live.mode;
  root.dataset.tint = m.tint;
  root.dataset.phase = shownPhase();
  root.dataset.busy = String(live.busy);
  root.dataset.gone = String(live.gone);
  redo("modeIcon", live.mode, (n) => { n.innerHTML = ICON[live.mode]; });
  $("#mode").title = _("How ALICE works") + ": " + m.name();
  $("#mode").setAttribute("aria-label", $("#mode").title);
  const status = $("#status");
  status.hidden = !line;
  if (status.textContent !== line) status.textContent = line;
  status.dataset.long = String(line.length > 28);
  $("#mid").dataset.line = String(Boolean(line));
  $("#mid").title = line;
  $("#stop").hidden = !live.busy;
  mic.setAttribute("aria-pressed", String(live.listening));
  mic.dataset.open = String(live.ear);
  mic.dataset.deaf = live.listening ? live.deaf : "";
  mic.title = live.listening ? _("Turn the microphone off") : _("Talk");
  mic.setAttribute("aria-label", mic.title);
}

/* The card holds one thing at a time that has a title of its own (the commands, what Live sends, a plan), or the talk and what
   belongs to it. A question comes last, right above the bar, and the card is scrolled to it. */
function drawCard() {
  const panel = live.commands ? "commands" : live.privacyOpen && live.privacy ? "privacy" : "", asks = Boolean(live.ask || live.choice);
  const end = card.scrollTop + card.clientHeight >= card.scrollHeight - 24;  // read further up, it stays there
  drawCommands(panel === "commands" && !asks);
  drawPrivacy(panel === "privacy" && !asks);
  const talk = drawTalk(!panel || asks);
  redo("steps", panel && !asks ? [] : live.steps.filter((s) => s.state === "plan").map((s) => s.text), drawPlan);
  $("#plan").hidden = !live.plan || Boolean(panel) || asks;
  $("#taken").hidden = !live.taken || live.takenSeen || Boolean(panel) || asks;
  $("#takenPaused").hidden = !live.paused;
  $("#takenStopped").hidden = live.paused;
  $("#micNote").hidden = !live.micNote || Boolean(panel) || asks;
  if (live.micNote) {
    $("#micNoteTitle").textContent = live.micNote.title;
    $("#micNoteText").textContent = live.micNote.text;
  }
  drawAsk();
  const g = !asks && !panel ? live.guide : null;
  $("#guide").hidden = !g;
  if (g) {
    $("#guideLead").textContent = g.wrong ? _("That was “{name}”. Step {n} of {total}", { name: g.wrong, n: g.n, total: g.total }) : _("Step {n} of {total}", { n: g.n, total: g.total });
    $("#guideText").textContent = g.text;
  }
  drawAttached(!asks && !panel);
  $("#files").hidden = !live.files.length || asks || Boolean(panel);

  const goes = Boolean(live.attached || live.files.length), taken = live.taken && !live.takenSeen;
  const waits = taken || asks || live.plan || live.guide || panel || goes;
  const has = Boolean(waits || live.reply || live.micNote);
  leaveSoon(!waits);
  const title = asks ? "" : live.commands ? _("Your commands") : panel ? _("What ALICE Live sends and keeps") : live.plan ? _("The plan") : "";
  $("#cardTitle").textContent = title;
  card.dataset.plain = String(!title);
  // what only goes with the next message has its own way out, and a question is answered, not put away
  $("#cardHead").hidden = asks || (!title && !live.reply && !live.micNote && !taken);
  card.hidden = !has || (live.cardHidden && !asks);
  const now = asks ? "ask" + (live.ask || live.choice).id : panel;
  if (now !== card.dataset.now) { card.dataset.now = now; card.scrollTop = panel && !asks ? 0 : card.scrollHeight; }
  else if (talk && end && !panel) card.scrollTop = card.scrollHeight;
}

function drawPlan(list) {
  list.replaceChildren(...live.steps.filter((s) => s.state === "plan").map((s, i) => {
    const li = el("li", "lv-step");
    li.append(el("i", null, String(i + 1)), el("span", null, s.text));
    return li;
  }));
}

function drawAsk() {
  const ask = $("#ask"), choice = $("#choice");
  ask.hidden = !live.ask;
  if (live.ask) {
    // ask before each step (#1560): an ordinary step, in the mode's tint, to Allow or Skip; the gate's question about
    // something that can't be undone is orange, to Confirm or Cancel
    const step = live.ask.step;
    ask.dataset.tint = step ? (MODES[live.mode] || MODES.drive).tint : "orange";
    $("#askText").textContent = live.ask.summary;
    $("#askLead").textContent = step ? _("Next step") : _("ALICE is about to");
    $("#askYes").textContent = step ? _("Allow") : _("Confirm");
    $("#askNo").textContent = step ? _("Skip") : _("Cancel");
  }
  choice.hidden = !live.choice || Boolean(live.ask);
  if (!live.choice) { drawn.delete("choiceBtns"); return; }
  $("#choiceText").textContent = live.choice.text;
  redo("choiceBtns", [live.choice.id, live.choice.answers.map((a) => a[0])], (box) => {
    box.replaceChildren(...live.choice.answers.map(([label, send], i) => {
      const b = el("button", "at-btn is-sm" + (i === 0 ? " is-p" : ""), label);
      b.type = "button";
      b.addEventListener("click", send);
      return b;
    }));
  });
}

/* ------------------------------------------------------------------ her answer, under the words it answers. What was said before
   is in ALICE's own window. */
function drawTalk(may) {
  const text = may ? live.reply : "", you = live.replyErr ? "" : live.you, reply = $("#reply");
  $("#says").hidden = reply.hidden = !text;
  $("#sayActs").hidden = !text || live.replyErr || live.busy;
  $("#insert").hidden = live.mode !== "drive";
  $("#you").textContent = you;
  $("#you").title = you;
  return redo("reply", [text, live.replyErr], () => {
    reply.className = "lv-reply" + (live.replyErr ? " is-err" : "");
    if (live.replyErr) reply.textContent = text; else reply.innerHTML = mdHtml(text);  // md.js
  });
}

/* ------------------------------------------------------------------ what goes with the next message */
function drawAttached(may) {
  const a = live.attached;
  $("#att").hidden = !a || !may;
  if (!a) return;
  const n = (a.text || "").length, name = a.title || a.app, picked = a.kind === "selection";
  $("#attImg").hidden = !a.image;
  if (a.image) redo("attImg", a.image, (img) => { img.src = "data:image/png;base64," + a.image; });
  $("#attIcon").hidden = $("#attWhole").hidden = !picked;
  $("#attTitle").textContent = picked ? a.text.trim().replace(/\s+/g, " ").slice(0, 160) : a.kind === "area" ? _("A part of the screen") : name || _("The window");
  $("#attText").textContent = picked
    ? (a.cut ? _("The first {n} characters of the selected text", { n }) : _("Selected text, {n} characters", { n })) + (name ? " · " + name : "")
    : a.kind === "area" ? _("Picture, {w} × {h}", { w: a.w, h: a.h })
      : n ? _("Picture and {n} characters of its text", { n }) : _("Picture only: its text couldn't be read");
}
function drawFiles() {  // called when the list changes: a chip draws its own progress (attach.js)
  $("#files").replaceChildren(...live.files.map((f) => attachChip(f, () => dropFile(f))));
  draw();
}

/* ------------------------------------------------------------------ the user's own commands (#1562) */
function drawCommands(open) {
  $("#cmds").hidden = !open;
  if (!open) return;
  $("#cmdsEmpty").hidden = live.commands.length > 0;
  redo("cmdsList", live.commands, (list) => list.replaceChildren(...live.commands.map((c) => {
    const li = el("li"), b = el("button", "lv-cmd"), top = el("span", "lv-cmd-top");
    b.type = "button";
    top.append(el("code", null, "/" + c.name), el("span", null, c.description || ""));
    b.append(top);
    if ((c.phrases || []).length) {
      const says = el("span", "lv-cmd-p");
      says.append(el("small", null, _("Say")), ...c.phrases.map((p) => el("span", "at-chip", p)));
      b.append(says);
    }
    b.addEventListener("click", () => pickCommand(c));
    li.append(b);
    return li;
  })));
}

/* ------------------------------------------------------------------ what Live sends and keeps (#1559) */
const speechName = (s) => (s === "local" ? _("Whisper on this computer") : s);
const oneModelText = (m) => _("To {provider} ({model}): your voice while the microphone is on, and up to one picture a second while ALICE listens or works. On a free key Google may use it to improve its products", m);
function drawPrivacy(open) {
  $("#privacy").hidden = !open;
  if (!open) return;
  const p = live.privacy;
  redo("privList", p, (list) => list.replaceChildren(...privacyRows(p)));
  redo("privPerms", p.permissions || [], (list) => list.replaceChildren(...((p.permissions || []).length ? [el("h3", null, _("Permissions on this computer"))] : []),
    ...(p.permissions || []).map((c) => {
      const r = el("div", "lv-row");
      r.dataset.status = c.status;
      r.append(two(c.label, c.status === "ok" ? c.detail : c.fix || c.detail),
        el("span", "at-chip", c.status === "ok" ? _("Allowed") : c.status === "missing" ? _("Not allowed") : _("Check")));
      return r;
    })));
}
function privacyRows(p) {
  const models = (p.models || []).join(", ") || _("the chat model"), none = _("no speech-to-text is set up");
  const speech = (p.speech || []).map(speechName).join(", ") || none;
  const row = (name, title, text) => { const r = el("div", "lv-row"); r.append(icon(ICON[name]), two(title, text)); return r; };
  const one = p.one_model && p.one_model.on && p.one_model.key ? p.one_model : null;
  const kept = el("div", "lv-priv-grid");
  kept.append(
    two(_("Live's conversation, as text"), _("Until you start a new conversation. No pictures or sound.")),
    two(_("Screen steps"), _("Goals, window titles and button names, in a small log that trims itself")),
    two(_("Files you attach"), _("A copy, 30 days")),
    two(_("Long tool results"), _("7 days")),
    two(_("Voice timing"), _("Lengths only, never your words")));
  return [
    el("h3", null, _("Sent")),
    ...(one ? [row("mic", _("Your voice, your words, your screen and your files, live"), oneModelText(one)),
      row("text", _("A job the live model hands over"), _("To the chat model: {models}", { models }))]
      : [row("text", _("What you type, say or attach"), _("To the chat model: {models}", { models })),
        row("mic", p.opens ? _("Your voice, while the microphone is on") : _("Your voice, while you talk"), p.voice
          ? _("To {voice}'s live voice model; when it doesn't answer, to speech-to-text: {speech}", { voice: p.voice, speech })
          : _("To speech-to-text: {speech}", { speech }))]),
    row("monitor", _("The screen, when ALICE looks at it"), p.vision
      ? _("To {vision}, which describes it for the chat model", { vision: p.vision }) : _("To the chat model: {models}", { models })),
    row("sound", _("What the computer plays, only when you ask about it"), _("To speech-to-text: {speech}",
      { speech: (p.speech || []).filter((s) => s !== "ElevenLabs").map(speechName).join(", ") || none })),
    el("h3", null, _("Kept on this computer")),
    kept,
  ];
}

/* ------------------------------------------------------------------ the menu, behind ALICE's picture */
function openMenu(open, keys) {  // keys: opened with the keyboard, which goes on in it
  const was = !menu.hidden && menu.contains(document.activeElement);
  menu.hidden = !open;
  $("#mode").setAttribute("aria-expanded", String(open));
  if (open) {
    menu.replaceChildren(...menuParts());
    menu.scrollTop = 0;
    if (keys) menuFocus().find((b) => b.getAttribute("aria-checked") === "true").focus();
  } else if (was) q.focus();
  fitWindow();
}
const menuFocus = () => Array.from(menu.querySelectorAll("button:not(:disabled)"));
menu.addEventListener("keydown", (e) => {
  const by = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key], all = by || ["Home", "End"].includes(e.key) ? menuFocus() : [];
  if (!all.length) return;
  e.preventDefault();
  all[by ? (all.indexOf(document.activeElement) + by + all.length) % all.length : e.key === "Home" ? 0 : all.length - 1].focus();
});
function menuParts() {
  const ways = el("div", "lv-ways"), says = el("p", "lv-way-says");
  const may = (key) => live.allowed[key] !== false;
  const tell = (key) => { says.textContent = may(key) ? MODES[key].desc() : OFF[key](); };
  ways.setAttribute("role", "radiogroup");
  ways.setAttribute("aria-label", _("How ALICE works"));
  for (const [key, m] of Object.entries(MODES)) {
    const b = el("button", "lv-way");
    b.type = "button";
    b.dataset.tint = m.tint;
    b.dataset.mode = key;
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", String(key === live.mode));
    b.setAttribute("aria-disabled", String(!may(key)));
    b.innerHTML = SVG(ICON[key]);
    b.append(el("span", null, m.name()));
    b.addEventListener("pointerenter", () => tell(key));
    b.addEventListener("focus", () => tell(key));
    b.addEventListener("click", () => { if (may(key)) chooseMode(key); else tell(key); });
    ways.append(b);
  }
  ways.addEventListener("pointerleave", () => tell(live.mode));
  tell(live.mode);
  // what goes with the next message: files (#1726), the window (#1558), a part of the screen (#1588)
  const attach = menuLine("div", ICON.clip, _("Add to your message"));
  attach.append(menuSmall(ICON.file, _("Attach files"), "", () => $("#pick").click()),
    menuSmall(ICON.window, _("Attach the window you were using"), "Ctrl+Shift+A", attachWindow),
    menuSmall(ICON.area, _("Attach a part of the screen"), "Ctrl+Shift+S", attachArea));
  return [ways, says,
    // #1590: who hears and answers. Off: the words are written down first, then the chat model answers
    menuSwitch(ICON.mic, "Gemini Live", live.oneKey ? _("Hears you, sees your screen and does it itself.") : _("Needs a Gemini API key (Settings > Model keys and accounts)."),
      () => live.one, live.oneKey ? () => flip("/api/live/engine", !live.one) : null),
    // #1560: Guide and Preview never act, so it applies to Drive and Background
    menuSwitch(ICON.step, _("Ask before each step"), _("Drive and Background wait for your Allow."), () => live.confirmEach,
      () => flip("/api/live/confirm", !live.confirmEach)),
    el("hr"),
    attach,
    menuItem(ICON.pen, _("New conversation"), "", newConversation),
    menuItem(ICON.command, _("Your commands"), "", openCommands),  // #1562
    menuItem(ICON.shield, _("Privacy"), "", openPrivacy),  // #1559
    menuItem(ICON.x, _("Close"), "Esc", closeBar)];
}
function menuLine(tag, paths, title) {
  const b = el(tag, "lv-it");
  b.innerHTML = SVG(paths);
  b.append(el("span", null, title));
  return b;
}
function menuSmall(paths, title, keys, run) {
  const b = el("button", "lv-x");
  b.type = "button";
  b.title = keys ? title + " (" + keys + ")" : title;
  b.setAttribute("aria-label", title);
  b.innerHTML = SVG(paths);
  b.addEventListener("click", () => { openMenu(false); run(); });
  return b;
}
function menuItem(paths, title, keys, run) {
  const b = menuLine("button", paths, title);
  b.type = "button";
  if (keys) b.append(el("kbd", null, keys));
  b.addEventListener("click", () => { openMenu(false); run(); });
  return b;
}
function menuSwitch(paths, title, text, on, turn) {
  const row = menuLine("div", paths, title), sw = el("button", "at-switch");
  row.title = text;
  sw.type = "button";
  sw.setAttribute("role", "switch");
  sw.setAttribute("aria-checked", String(on()));
  sw.setAttribute("aria-label", title);
  sw.disabled = !turn;
  if (turn) sw.addEventListener("click", async () => { sw.disabled = true; await turn(); sw.disabled = false; sw.setAttribute("aria-checked", String(on())); sw.focus(); });
  row.append(sw);
  return row;
}

/* ------------------------------------------------------------------ what is over leaves by itself, once there was time to read
   it: nothing of a finished job stays over the user's work. Not while ALICE works, not under the pointer or a menu, and not what a
   failed request says: nobody may have been looking (#1714). */
let leaveTimer = 0, leaveFor = "";
// a short one stands beside ALICE's pointer as well, so the bar needn't keep it for long
const readFor = (text) => (!live.replyErr && !live.micNote && text.length <= live.beside + 1 ? 5000 : Math.min(30000, 7000 + text.length * 55));
function leaveSoon(may) {
  const idle = may && !live.busy && !live.replyStays, words = live.reply + (live.micNote ? live.micNote.title + live.micNote.text : "");
  const text = idle && (words || live.phase === "done") ? "." + words : "";
  if (text === leaveFor) return;
  leaveFor = text;
  clearTimeout(leaveTimer);
  if (text) leaveTimer = setTimeout(leave, words ? readFor(text) : 5000);
}
function leave() {
  if (!menu.hidden || card.matches(":hover") || card.contains(document.activeElement)) { leaveTimer = setTimeout(leave, 3000); return; }
  over();
  draw();
}

/* ------------------------------------------------------------------ the window follows the page (live.py WindowApi):
   its height, from the natural height of what is shown. What opens grows out of the bar and goes back into it: the window is made
   taller first, and smaller only when nothing is left up there. Where the window can't be see-through (`soft` is false), it is cut
   to the shape of the page instead, and what opens is simply there.
   Heights go in fours: at 125, 150 and 175 % those are whole pixels, and the bar doesn't move by one. */
const PAD = 8, BAR = 56, OPEN_MS = 180;
let fitTimer = 0, tall = 0, moving = null, soft = false, last = null, ghost = null;  // tall: the height of what is open, as it is on the screen now
function fitWindow() {
  cancelAnimationFrame(fitTimer);
  fitTimer = requestAnimationFrame(() => { settle(); });
}
async function settle() {
  const api = winApi(), up = !menu.hidden ? menu : card.hidden ? null : card;
  if (moving) { tall = Math.round(topBox.getBoundingClientRect().height); moving.cancel(); }
  const mine = moving = { cancel() { this.gone = true; if (this.run) this.run.cancel(); } };
  shell.dataset.open = String(Boolean(up));
  const want = up ? up.scrollHeight : 0, need = Math.ceil((PAD + BAR + want + PAD) / 4) * 4, slide = soft && tall !== want && !still();
  const hold = (h) => { topBox.style.height = h === null ? "" : h + "px"; topBox.classList.toggle("is-moving", h !== null); };
  hold(slide ? tall : null);
  if (up) last = up;
  // it goes back into the bar with what is on it, not as an empty box. A copy does: what is `hidden` stays hidden, whatever live.css
  // says (its base layer has it as !important).
  const goBack = (n) => {
    if (ghost) ghost.remove();
    ghost = n ? n.cloneNode(true) : null;
    if (ghost) { ghost.hidden = false; ghost.inert = true; topBox.append(ghost); }
  };
  goBack(slide && !up ? last : null);
  try {
    // which way it opens is known before the window grows, so that the bar never jumps to the other end of it
    if (!tall && want && api && api.side) root.dataset.down = String((await api.side(need, tallOne())) === "down");
    if (mine.gone) return;
    let room = window.innerHeight;
    if (need > room + 1 || (!slide && need < room - 1)) room = await resize(api, need);
    if (mine.gone) return;
    if (slide) {
      const to = Math.max(0, Math.min(want, room - PAD - BAR - PAD));
      mine.run = topBox.animate([{ height: tall + "px" }, { height: to + "px" }], { duration: OPEN_MS, easing: "cubic-bezier(.2, .8, .2, 1)" });
      topBox.style.height = to + "px";
      try { await mine.run.finished; } catch (e) { return; }  // something else opened meanwhile and goes on from here
      if (mine.gone) return;
      hold(null);
      if (need < room - 1) await resize(api, need);
    }
    tall = want;
    if (!mine.gone) { more(); shapeWindow(); }
  } finally {
    if (moving === mine) { moving = null; hold(null); goBack(null); }
  }
}
// more of it is further down
function more() {
  const up = menu.hidden ? card : menu;
  topBox.dataset.more = String(!up.hidden && up.scrollTop + up.clientHeight < up.scrollHeight - 4);
}
menu.addEventListener("scroll", more);
card.addEventListener("scroll", more);
const still = () => typeof topBox.animate !== "function" || (window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
// a menu and what Live sends and keeps are read whole, so the window may be taller for them (live.py MENU_H)
const tallOne = () => !menu.hidden || live.privacyOpen;
// the height the window has now
async function resize(api, need) {
  if (api && api.fit) return Number(await api.fit(need, tallOne())) || window.innerHeight;
  if (document.documentElement.classList.contains("is-framed")) {
    // an app window of the browser (live.py launch without pywebview): grow it upwards, the bar stays put
    const grow = need - window.innerHeight;
    try { window.resizeBy(0, grow); window.moveBy(0, -grow); } catch (e) { /* the browser said no: it scrolls */ }
  }
  return window.innerHeight;
}
async function shapeWindow() {
  const api = winApi();
  if (!api || !api.shape || soft) return;
  soft = (await api.shape([[shell.offsetLeft - 1, shell.offsetTop - 1, shell.offsetWidth + 2, shell.offsetHeight + 2,
    parseFloat(getComputedStyle(shell).borderTopLeftRadius) || 0]])) === "soft";
}
window.addEventListener("resize", () => requestAnimationFrame(shapeWindow));
