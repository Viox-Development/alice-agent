"use strict";
/* ALICE Live (#1538): the bar that starts, shows and stops ALICE's work on the computer.

   The bar: ALICE's picture in a ring of the mode's tint, a field (type, or the microphone to talk), the mode, and Stop
   while she works. What she hears and does is one line in it (`said`). The card above is there only while there is
   something to answer or to read: a question that waits for the user (the safety gate's countdown, a permission, a
   choice), the plan of a Preview with Run live / Cancel, that the user has taken the mouse back, or her answer, which
   leaves by itself. Nothing of an earlier request stays; the conversation is kept in ALICE's own window. It reads the same event stream as every other screen;
   the mode, what may be chosen and a takeover come from /api/live/state. In its own pywebview window (live.py) the
   window follows the page: it grows upwards when the card opens and, on Windows, is cut to the shapes drawn. */

const TOKEN = document.querySelector('meta[name="alice-token"]').content;
const $ = (s) => document.querySelector(s);
const root = $("#live"), card = $("#card"), menu = $("#menu"), q = $("#q");
const shell = $("#shell"), topBox = $("#top");
const statusEl = $("#status"), stepsEl = $("#steps"), replyEl = $("#reply"), mic = $("#mic");
const SVG = (paths) => `<svg class="at-i" viewBox="0 0 24 24">${paths}</svg>`;
const ICON = {
  drive: '<path d="M4.04 4.69a.5.5 0 0 1 .65-.65l16 6.5a.5.5 0 0 1-.06.95l-6.13 1.58a2 2 0 0 0-1.43 1.43l-1.58 6.13a.5.5 0 0 1-.95.06z"/>',
  guide: '<path d="M12 13v8"/><path d="M12 3v3"/><path d="M18 6a2 2 0 0 1 1.39.56l2.3 2.22a1 1 0 0 1 0 1.44l-2.3 2.22A2 2 0 0 1 18 13H6a2 2 0 0 1-1.39-.56l-2.3-2.22a1 1 0 0 1 0-1.44l2.3-2.22A2 2 0 0 1 6 6z"/>',
  dry_run: '<path d="M2.06 12.35a1 1 0 0 1 0-.7 10.75 10.75 0 0 1 19.88 0 1 1 0 0 1 0 .7 10.75 10.75 0 0 1-19.88 0"/><circle cx="12" cy="12" r="3"/>',
  background: '<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z"/><path d="m2 12 8.58 3.91a2 2 0 0 0 1.66 0L21 12"/><path d="m2 17 8.58 3.91a2 2 0 0 0 1.66 0L21 17"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
  mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M19 10v1a7 7 0 0 1-14 0v-1"/>',
  text: '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>',
  sound: '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/>',
  monitor: '<rect width="20" height="14" x="2" y="3" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>',
  folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  command: '<path d="M15 6v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3V6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3"/>',
  step: '<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
  file: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>',
  window: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M10 4v4"/><path d="M2 8h20"/><path d="M6 4v4"/>',
  area: '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/><path d="M7 12h10"/><path d="M12 7v10"/>',
  pen: '<path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.38 2.62a2.12 2.12 0 1 1 3 3L12.36 14.64a2 2 0 0 1-.85.5l-2.87.84a.5.5 0 0 1-.62-.62l.84-2.87a2 2 0 0 1 .5-.85z"/>',
  pause: '<path d="M9 6v12"/><path d="M15 6v12"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
};
// The four ways ALICE works (alice/modes/policy.py MODES), each with its tint.
const MODES = {
  drive: { tint: "blue", name: () => _("Drive"), desc: () => _("ALICE uses the mouse and keyboard. Move the mouse to take over.") },
  guide: { tint: "aqua", name: () => _("Guide"), desc: () => _("ALICE only shows you the way. She never clicks or types.") },
  dry_run: { tint: "yellow", name: () => _("Preview mode"), desc: () => _("ALICE plans the steps and shows them. Nothing runs until you say so.") },
  background: { tint: "violet", name: () => _("Background"), desc: () => _("ALICE works out of sight, without taking your screen or pointer.") },
};
const OFF = {
  drive: () => _("Turned off in Settings > Computer control."),
  background: () => _("Turn on Background actions in Settings > Computer control."),
};

const live = {
  mode: "drive", allowed: { drive: true, guide: true, dry_run: true, background: false },
  // session: ALICE Live's own chat (alice-live, #1546); the bar sends there and draws only its events (#1547)
  phase: "idle", busy: false, session: "alice-live", taken: false, paused: false, keepFocus: false,
  // reply: what stands in her bubble, `lead` + `piece`: the words before the last step and those after it. you: the words it answers.
  // talk: the exchanges before this one. alone: this answer is whole, nothing is added to it
  talk: [], you: "", lead: "", piece: "", alone: false,
  steps: [], reply: "", replyErr: false, replyStays: false, ask: null, choice: null, plan: null, cardHidden: false, listening: false,
  // [live] auto_stop (#1553): seconds of silence after speech that end the recording; 0 = push-to-talk only
  autoStop: 0, early: 0,
  // ask before each step (#1560): every click, key or typing waits for the user's Allow
  confirmEach: false,
  // what Live sends and keeps (#1559): the server's answer, and whether the panel is open
  privacy: null, privacyOpen: false,
  // what goes with the next message (#1558, #1588): {kind: "window" | "selection" | "area", title, app, image, text}
  attached: null,
  // files that go with it (#1726, attach.js): {name, size, text | id | image, up while it is being uploaded}
  files: [], dropping: false,
  // the user's own commands (#1562): [{name, description, phrases}] while the list is open, else null
  commands: null,
  // start while still talking (#1555): stream on, and what was heard so far
  stream: false, partial: "",
  // the microphone stays open and the one live model listens until it is pressed again (#1590)
  ear: false,
  one: false,  // [live] one_model is on: the sound goes to it and to nobody else
  opens: false,  // without it: a press opens the microphone for ChatGPT's live voice until the next one, the same way
  oneKey: false,  // there is a Gemini key, so it can be turned on in the menu
  // what the open microphone hears (Ear in alice/voice/one_model_bar.py): {state, said}; and what is wrong with the
  // microphone or the way it takes, said in the card until the next words come through: {title, text}
  hears: { state: "", said: "" }, micNote: null, deaf: "",
  beside: 0,  // characters of an answer that ALICE's own pointer shows as well (alice/hud/companion.py)
  gone: false,  // ALICE herself no longer answers
  note: "",  // a line for a few seconds: another live model goes on (#1590)
};

/* ------------------------------------------------------------------ talking to ALICE */
async function api(path, body) {
  const opts = { headers: { "X-Alice-Token": TOKEN } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  try {
    return await (await fetch(path, opts)).json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

const md = mdHtml;  // md.js
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};

/* ------------------------------------------------------------------ drawing */
// What ALICE has to say right now, in one place: the line in the bar, and the answer in the card. Whatever else is to show
// it (a pointer of her own on the screen) takes it from here.
const said = () => ({ phase: shownPhase(), line: statusText(), answer: live.reply, failed: live.replyErr });
// while the user's words are being recorded nothing that ends or begins meanwhile hides it, only a question that waits
const shownPhase = () => (live.listening && !live.ear && !["asking", "taken"].includes(live.phase) ? "listening" : live.phase);
function statusText() {
  const now = live.steps.find((s) => s.state === "now");
  if (live.gone) return _("ALICE isn't running. Close this bar and open it again");
  if (live.dropping) return _("Let go to attach");
  switch (shownPhase()) {
    case "listening": return live.note ? live.note : live.partial ? "“" + live.partial + "”" : hearsText();
    case "thinking": return _("Thinking…");
    case "acting": return now ? now.text : _("Working…");
    case "asking": return _("Waiting for you");
    case "taken": return live.paused ? _("You have control, I'll go on when you let go") : _("You have control");
    case "preview": return _("Preview ready, nothing ran");
    case "done": return live.note ? live.note : live.ear ? hearsText() : live.replyErr ? _("Stopped") : _("Done");
    default: return live.note || (live.ear ? hearsText() : "");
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

function cardTitle() {
  if (live.commands) return _("Your commands");
  if ((live.attached || live.files.length) && ["idle", "listening"].includes(live.phase) && !live.privacyOpen) return _("Goes with your next message");
  if (live.privacyOpen) return _("What ALICE Live sends and keeps");
  if (live.phase === "taken") return live.paused ? _("Paused") : _("Stopped");
  if (live.phase === "asking") return _("ALICE needs you");
  if (live.phase === "preview") return _("The plan");
  return "";
}

function drawMenu() {
  menu.replaceChildren();
  for (const [key, m] of Object.entries(MODES)) {
    const ok = live.allowed[key] !== false;
    const b = el("button", "lv-opt");
    b.type = "button";
    b.setAttribute("role", "menuitemradio");
    b.setAttribute("aria-checked", String(key === live.mode));
    b.dataset.tint = m.tint;
    b.dataset.mode = key;
    b.disabled = !ok;
    const ic = el("span", "at-ic");
    ic.innerHTML = SVG(ICON[key]);
    const t = el("span", "lv-opt-t");
    t.append(el("b", null, m.name()), el("small", null, ok ? m.desc() : OFF[key]()));
    const k = el("span", "lv-opt-k");
    k.innerHTML = SVG(ICON.check);
    b.append(ic, t, k);
    b.addEventListener("click", () => chooseMode(key));
    menu.append(b);
  }
  menu.append(
    el("hr", "lv-menu-hr"),
    // #1590: who hears and answers. Off: the words are written down first, then the chat model answers
    menuSwitch(ICON.mic, "Gemini Live", live.oneKey ? _("Hears you, sees your screen and does it itself.") : _("Needs a Gemini API key (Settings > Model keys and accounts)."),
      live.one, live.oneKey ? () => flip("/api/live/engine", !live.one) : null),
    // #1560: Guide and Preview never act, so it applies to Drive and Background
    menuSwitch(ICON.step, _("Ask before each step"), _("Drive and Background wait for your Allow."), live.confirmEach,
      () => flip("/api/live/confirm", !live.confirmEach)),
    el("hr", "lv-menu-hr"),
    menuItem(ICON.file, _("Attach files"), "", () => $("#pick").click()),  // #1726
    menuItem(ICON.window, _("Attach the window you were using"), "Ctrl+Shift+A", attachWindow),
    menuItem(ICON.area, _("Attach a part of the screen"), "Ctrl+Shift+S", attachArea),
    menuItem(ICON.command, _("Your commands"), "", openCommands),  // #1562
    menuItem(ICON.pen, _("New conversation"), "", newConversation),
    menuItem(ICON.shield, _("What ALICE Live sends and keeps"), "", openPrivacy),  // #1559
  );
}
async function flip(path, on) {
  const r = await api(path, { on });
  applyState(r);
  if (!r.ok) showError(_("That couldn't be changed: {error}", { error: r.error || "?" }));
}
function menuItem(icon, title, keys, run) {
  const b = el("button", "lv-opt is-line");
  b.type = "button";
  b.setAttribute("role", "menuitem");
  const ic = el("span", "at-ic");
  ic.innerHTML = SVG(icon);
  b.append(ic, el("b", null, title));
  if (keys) b.append(el("kbd", null, keys));
  b.addEventListener("click", () => { openMenu(false); run(); });
  return b;
}
function menuSwitch(icon, title, text, on, turn) {
  const row = el("div", "lv-opt lv-opt-sw");
  const ic = el("span", "at-ic");
  ic.innerHTML = SVG(icon);
  const t = el("span", "lv-opt-t");
  t.append(el("b", null, title), el("small", null, text));
  const sw = el("button", "at-switch");
  sw.type = "button";
  sw.setAttribute("role", "switch");
  sw.setAttribute("aria-checked", String(on));
  sw.setAttribute("aria-label", title);
  sw.disabled = !turn;
  if (turn) sw.addEventListener("click", async () => { sw.disabled = true; await turn(); if (!menu.hidden) drawMenu(); });
  row.append(ic, t, sw);
  return row;
}

/* ------------------------------------------------------------------ the user's own commands (#1562) */
async function openCommands() {
  const r = await api("/api/live/commands");
  if (!r || r.ok === false) { showError((r && r.error) || _("could not read your commands")); return; }
  live.commands = r.commands || [];
  live.privacyOpen = false;
  live.cardHidden = false;
  draw();
}
function drawCommands() {
  const box = $("#cmds");
  box.hidden = !live.commands;
  if (!live.commands) return;
  $("#cmdsEmpty").hidden = live.commands.length > 0;
  const list = $("#cmdsList");
  list.replaceChildren();
  for (const c of live.commands) {
    const li = el("li");
    const b = el("button", "lv-cmd");
    b.type = "button";
    const top = el("span", "lv-cmd-top");
    top.append(el("code", "lv-cmd-n", "/" + c.name), el("span", "lv-cmd-d", c.description || ""));
    b.append(top);
    if ((c.phrases || []).length) {
      const says = el("span", "lv-cmd-p");
      says.append(el("small", null, _("Say")));
      for (const p of c.phrases) says.append(el("span", "at-chip", p));
      b.append(says);
    }
    // picked here: the command goes into the field, to add words and send
    b.addEventListener("click", () => { q.value = "/" + c.name + " "; live.commands = null; draw(); q.focus(); });
    li.append(b);
    list.append(li);
  }
}

/* ------------------------------------------------------------------ attach the window in front (#1558), the text
   selected in it or a part of the screen (#1588) */
function drawAttached() {
  const box = $("#att"), a = live.attached;
  box.hidden = !a;
  if (!a) return;
  const n = (a.text || "").length, name = a.title || a.app;
  $("#attImg").hidden = !a.image;
  if (a.image) $("#attImg").src = "data:image/png;base64," + a.image;
  $("#attIcon").hidden = $("#attWhole").hidden = a.kind !== "selection";
  if (a.kind === "selection") {
    $("#attTitle").textContent = a.text.trim().replace(/\s+/g, " ").slice(0, 160);
    $("#attText").textContent = (a.cut ? _("The first {n} characters of the selected text", { n }) : _("Selected text, {n} characters", { n })) + (name ? " · " + name : "");
  } else if (a.kind === "area") {
    $("#attTitle").textContent = _("A part of the screen");
    $("#attText").textContent = _("Picture, {w} × {h}", { w: a.w, h: a.h });
  } else {
    $("#attTitle").textContent = name || _("The window");
    $("#attText").textContent = n ? _("Picture and {n} characters of its text", { n }) : _("Picture only: its text couldn't be read");
  }
}
// ask: {} the window or what is selected in it, {whole: true} the window anyway, {part: "area"} picked with the mouse
async function attach(ask) {
  if (live.busy || live.attaching) return;
  live.attaching = true;
  const win = ask.part === "area" && winApi();
  let r;
  try {
    if (win && win.aside) {  // the bar is not in the picture, nor over what the user picks
      win.aside(true);
      await new Promise((ok) => setTimeout(ok, 150));
    }
    r = await api("/api/live/attach", ask);
  } finally {
    live.attaching = false;
    if (win && win.aside) win.aside(false);
  }
  if (r && r.cancelled) { q.focus(); return; }  // Esc: what was attached before stays
  if (!r || r.ok === false) { showError((r && r.error) || _("could not attach the window")); return; }
  live.attached = { kind: r.kind || "window", title: r.title || "", app: r.app || "", image: r.image || "", text: r.text || "", cut: Boolean(r.cut), w: r.w, h: r.h };
  live.cardHidden = false;
  draw();
  q.focus();
  if (one) attachToVoice(one);
}
// With the microphone open it goes to the one live model at once: "what is this?", said next, is about it
async function attachToVoice(o) {
  const a = live.attached;
  if (!a || !o.out.id || o.ending) return;
  const r = await api("/api/live/voice/attach", { id: o.out.id, attached: a });
  if (r && r.ok && live.attached === a) { live.attached = null; draw(); }
}
const attachWindow = () => attach({});
const attachArea = () => attach({ part: "area" });

/* ------------------------------------------------------------------ files (#1726): dropped on the bar, pasted into it or
   picked, of any kind (attach.js) */
function drawFiles() {
  $("#files").replaceChildren(...live.files.map((f) => attachChip(f, () => dropFile(f))));
  live.cardHidden = false;
  draw();
}
function dropFile(f) {
  live.files = live.files.filter((x) => x !== f);
  drawFiles();
  if (f.given) giveFiles();
}
function addFiles(list) {
  if (!list.length) return;
  const add = (f) => { live.files.push(f); drawFiles(); giveFiles(); };
  const pics = live.files.filter((f) => f.image).length, a = live.attached;
  attachFiles(list, {
    image: (file, other) => attachPicture(file, (image) => add({ name: file.name || _("Picture"), size: file.size, image }), other),
    add, drop: dropFile, fail: (msg) => showError(msg),
  }, { files: live.files.length - pics + (a && a.text ? 1 : 0), images: pics + (a && a.image ? 1 : 0) });
  q.focus();
}
const filesBody = (list) => ({ files: attachPayload(list.filter((f) => !f.image)), images: list.filter((f) => f.image).map((f) => f.image) });
// The words wait for the files that are still going up. False: one of them failed, and what was meant is not all there.
async function filesReady() {
  if (!attachBusy(live.files)) return true;
  if (live.waiting) return false;
  live.waiting = true;
  live.note = _("Sending once the files are uploaded");
  clearTimeout(noteTimer);
  draw();
  try { return (await attachSettled(live.files)) && !attachBusy(live.files); } finally { live.waiting = false; live.note = ""; draw(); }
}
// With the one live model listening they go to it as soon as they are up, as a window does. They stay in the bar until a
// request takes them ("live_files"): then the chat has them too.
let giving = 0;
async function giveFiles() {
  const o = one, mine = ++giving;
  if (!o || !o.out.id || o.ending) return;
  await attachSettled(live.files);
  if (mine !== giving || one !== o || o.ending || !(live.files.length || o.given)) return;
  const list = live.files.slice();
  const r = await api("/api/live/voice/files", { id: o.out.id, ...filesBody(list) });
  if (!r || !r.ok) { if (r && r.error) showError(r.error); return; }
  o.given = list.length > 0;
  for (const f of list) f.given = true;
}

/* ------------------------------------------------------------------ what Live sends and keeps (#1559) */
const speechName = (s) => (s === "local" ? _("Whisper on this computer") : s);
function privLine(icon, title, text) {
  const li = el("div", "lv-priv-l");
  const ic = el("span", "at-ic");
  ic.innerHTML = SVG(ICON[icon]);
  const t = el("span", "lv-priv-t");
  t.append(el("b", null, title), el("small", null, text));
  li.append(ic, t);
  return li;
}
function drawPrivacy() {
  const box = $("#privacy");
  box.hidden = !live.privacyOpen || !live.privacy;
  if (box.hidden) return;
  const p = live.privacy;
  const models = (p.models || []).join(", ") || _("the chat model");
  const speech = (p.speech || []).map(speechName).join(", ") || _("no speech-to-text is set up");
  const kept = el("div", "lv-priv-grid");
  for (const [title, text] of [
    [_("Live's conversation, as text"), _("Until you start a new conversation. No pictures or sound.")],
    [_("Screen steps"), _("Goals, window titles and button names, in a small log that trims itself")],
    [_("Long tool results"), _("7 days")],
    [_("Files you attach"), _("A copy, 30 days")],
    [_("Voice timing"), _("Lengths only, never your words")]]) {
    const t = el("span", "lv-priv-t");
    t.append(el("b", null, title), el("small", null, text));
    kept.append(t);
  }
  const list = $("#privList");
  const one = p.one_model && p.one_model.on && p.one_model.key ? p.one_model : null;
  list.replaceChildren(
    el("h3", "lv-priv-h", _("Sent")),
    ...(one ? [privLine("mic", _("Your voice, your words, your screen and your files, live"), oneModelText(one)),
      privLine("text", _("A job the live model hands over"), _("To the chat model: {models}", { models }))]
      : [privLine("text", _("What you type, say or attach"), _("To the chat model: {models}", { models })),
    privLine("mic", p.opens ? _("Your voice, while the microphone is on") : _("Your voice, while you talk"), p.voice
      ? _("To {voice}'s live voice model; when it doesn't answer, to speech-to-text: {speech}", { voice: p.voice, speech })
      : _("To speech-to-text: {speech}", { speech }))]),
    privLine("monitor", _("The screen, when ALICE looks at it"), p.vision
      ? _("To {vision}, which describes it for the chat model", { vision: p.vision })
      : _("To the chat model: {models}", { models })),
    privLine("sound", _("What the computer plays, only when you ask about it"), _("To speech-to-text: {speech}",
      { speech: (p.speech || []).filter((s) => s !== "ElevenLabs").map(speechName).join(", ") || _("no speech-to-text is set up") })),
    el("h3", "lv-priv-h", _("Kept on this computer")),
    kept,
  );
  const perms = $("#privPerms");
  perms.replaceChildren();
  if ((p.permissions || []).length) perms.append(el("h3", "lv-priv-h", _("Permissions on this computer")));
  for (const c of p.permissions || []) {
    const r = el("div", "lv-perm");
    r.dataset.status = c.status;
    const chip = el("span", "at-chip", c.status === "ok" ? _("Allowed") : c.status === "missing" ? _("Not allowed") : _("Check"));
    const t = el("span", "lv-priv-t");
    t.append(el("b", null, c.label), el("small", null, c.status === "ok" ? c.detail : (c.fix || c.detail)));
    r.append(t, chip);
    perms.append(r);
  }
}
const oneModelText = (m) => _("To {provider} ({model}): your voice while the microphone is on, and up to one picture a second while ALICE listens or works. On a free key Google may use it to improve its products", m);
async function openPrivacy() {
  const r = await api("/api/live/privacy");
  if (!r || r.ok === false) { showError((r && r.error) || _("could not read it")); return; }
  live.privacy = r;
  live.privacyOpen = true;
  live.commands = null;
  live.cardHidden = false;
  draw();
}
function closePrivacy() {
  live.privacyOpen = false;
  if (live.privacy && !live.privacy.seen) { live.privacy.seen = true; api("/api/live/privacy", {}); }
  draw();
}

function drawSteps() {  // the plan of a Preview; while she works, the step she is on is the line in the bar
  stepsEl.replaceChildren();
  live.steps.filter((s) => s.state === "plan").forEach((s, i) => {
    const li = el("li", "lv-step");
    li.dataset.state = s.state;
    const n = el("span", "lv-step-n");
    n.textContent = String(i + 1);
    li.append(n, el("span", "lv-step-t", s.text));
    li.title = s.text;
    stepsEl.append(li);
  });
}

function draw() {
  const m = MODES[live.mode] || MODES.drive;
  root.dataset.mode = live.mode;
  root.dataset.tint = m.tint;
  root.dataset.phase = shownPhase();
  root.dataset.ask = live.ask && live.ask.step ? "step" : "";
  $("#modeIcon").innerHTML = ICON[live.mode];
  $("#modeName").textContent = m.name();
  const st = said().line;
  statusEl.hidden = !st;
  statusEl.textContent = st;
  q.placeholder = live.one ? _("Talk or type to {name}", { name: "Gemini Live" }) : _("Talk or type");
  $("#stop").hidden = !live.busy;
  $("#close").hidden = live.busy;
  mic.setAttribute("aria-pressed", String(live.listening));
  mic.dataset.open = String(live.ear);
  mic.dataset.deaf = live.listening ? live.deaf : "";
  mic.title = live.listening ? _("Turn the microphone off") : _("Talk");
  mic.setAttribute("aria-label", mic.title);
  // the card's parts
  $("#taken").hidden = !live.taken;
  $("#takenPaused").hidden = !live.paused;
  $("#takenStopped").hidden = live.paused;
  const ask = $("#ask");
  ask.hidden = !live.ask;
  if (live.ask) {
    $("#askText").textContent = live.ask.summary;
    // ask before each step (#1560): an ordinary step, in the mode's tint, to Allow or Skip; the gate's question about
    // something that can't be undone stays orange, to Confirm or Cancel
    ask.dataset.tint = live.ask.step ? (MODES[live.mode] || MODES.drive).tint : "orange";
    $("#askLead").textContent = live.ask.step ? _("Next step") : _("ALICE is about to");
    $("#askYes").textContent = live.ask.step ? _("Allow") : _("Confirm");
    $("#askNo").textContent = live.ask.step ? _("Skip") : _("Cancel");
  }
  const ch = $("#choice");
  ch.hidden = !live.choice;
  if (live.choice) {
    $("#choiceText").textContent = live.choice.text;
    const btns = $("#choiceBtns");
    btns.replaceChildren();
    live.choice.answers.forEach(([label, send], i) => {
      const b = el("button", "at-btn is-sm" + (i === 0 ? " is-p" : ""), label);
      b.addEventListener("click", send);
      btns.append(b);
    });
  }
  drawSteps();
  drawPrivacy();
  drawAttached();
  drawCommands();
  $("#micNote").hidden = !live.micNote;
  if (live.micNote) {
    $("#micNoteTitle").textContent = live.micNote.title;
    $("#micNoteText").textContent = live.micNote.text;
  }
  const end = card.scrollTop + card.clientHeight >= card.scrollHeight - 24;  // read further up, it stays there
  drawTalk();
  replyEl.hidden = !live.reply;
  replyEl.classList.toggle("is-err", live.replyErr);
  if (live.reply) replyEl.innerHTML = live.replyErr ? "" : md(live.reply);
  if (live.reply && live.replyErr) replyEl.textContent = live.reply;
  if (end) card.scrollTop = card.scrollHeight;
  $("#plan").hidden = !live.plan;
  $("#cardTitle").textContent = cardTitle();
  card.dataset.plain = String(!$("#cardTitle").textContent);
  $("#files").hidden = !live.files.length;
  const waits = live.taken || live.ask || live.choice || live.plan || live.privacyOpen || live.attached || live.files.length || live.commands;
  const has = Boolean(waits || live.reply || live.micNote);
  leaveSoon(has && !waits);
  // a question never hides: it waits on the user
  card.hidden = !has || (live.cardHidden && !live.ask && !live.choice);
  fitWindow();
}

/* The talk: their words on the right, hers on the left, the last two exchanges above the one that runs. Only the newest answer
   stood here, without what it was to, and every step wiped it, so that a sentence was left as "birleştirelim.". */
const TALK = 2, TALK_FOR = 180000;  // how many exchanges, and for how long one still belongs to what is said now
const FULL_STOP = /[.!?…:)"”*`]\s*$/;
function drawTalk() {
  const list = $("#talk"), rows = [];
  if (live.reply && !live.replyErr) {
    for (const t of live.talk.filter((x) => Date.now() - x.at < TALK_FOR).slice(-TALK)) rows.push(["you", t.you, true], ["alice", t.alice, true]);
    rows.push(["you", live.you, false]);
  }
  const shown = rows.filter((r) => r[1]), key = JSON.stringify(shown);
  list.hidden = !shown.length;
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...shown.map(([who, text, past]) => {
    const li = el("li", "lv-say");
    li.dataset.who = who;
    li.dataset.past = String(past);
    if (who === "alice") li.innerHTML = md(text); else li.textContent = text;
    return li;
  }));
}
function keepTalk() {  // the exchange is over: it stands above the next one
  if (live.reply && !live.replyErr) live.talk = [...live.talk, { you: live.you, alice: live.reply, at: Date.now() }].slice(-6);
  live.you = "";
  setReply("");
}
function setReply(text) {
  live.alone = false;
  live.lead = "";
  live.piece = live.reply = text;
  live.replyErr = live.replyStays = false;
}
// The words after a step go on where those before it stopped. Of a long job only the last few sentences stay.
function nextPiece() {
  if (live.alone) keepTalk();  // an answer of its own, to words said meanwhile: the job's own go on below it
  let lead = live.replyErr ? "" : live.reply.trimEnd();
  if (lead.length > 280) lead = lead.slice(-280).replace(/^[\s\S]*?[.!?…]\s+/, "");
  live.lead = lead;
  live.piece = "";
}
function addPiece(text) {
  live.piece = text;
  const glue = !live.lead ? "" : FULL_STOP.test(live.lead) && /\n|^\s*([#|>*-]|\d+\.)\s/.test(text) ? "\n\n" : " ";
  live.reply = live.lead + (text ? glue + (live.lead ? text.trimStart() : text) : "");
  live.replyErr = live.replyStays = false;
}

/* An answer leaves by itself once there was time to read it: nothing of a finished job stays over the user's work. Not while
   ALICE works, not under the pointer, and not what a failed request says: nobody may have been looking (#1714). */
let leaveTimer = 0, leaveFor = "";
// a short one stands beside ALICE's pointer as well, so the bar needn't keep it for long
const readFor = (text) => (!live.replyErr && !live.micNote && text.length <= live.beside ? 5000 : Math.min(30000, 7000 + text.length * 55));
function leaveSoon(may) {
  const text = may && !live.busy && !live.replyStays ? live.reply + (live.micNote ? live.micNote.title + live.micNote.text : "") : "";
  if (text === leaveFor) return;
  leaveFor = text;
  clearTimeout(leaveTimer);
  if (text) leaveTimer = setTimeout(leave, readFor(text));
}
function leave() {
  if (card.matches(":hover") || card.contains(document.activeElement)) { leaveTimer = setTimeout(leave, 3000); return; }
  over();
  draw();
}
function over() {  // the last request is done with
  live.steps = [];
  keepTalk();
  live.replyErr = live.replyStays = false;
  live.micNote = null;
  if (live.phase === "done") live.phase = live.listening ? "listening" : "idle";
}

/* the window follows the page (live.py WindowApi): its height, from the natural height of what is shown. What opens grows out
   of the bar and goes back into it: the window is made taller first, and smaller only when nothing is left up there. Where the
   window can't be see-through (`soft`), it is cut to the shape of the page instead, and what opens is simply there.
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
    if (!tall && want && api && api.side) root.dataset.down = String((await api.side(need)) === "down");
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
// the height the window has now
async function resize(api, need) {
  if (api && api.fit) return Number(await api.fit(need, !menu.hidden)) || window.innerHeight;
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

async function newConversation() {
  if (live.busy) return;
  const r = await api("/api/clear", { sid: live.session });
  if (r && r.ok === false) { showError(r.error || _("could not start over")); return; }
  newTurn();
  live.talk = [];
  live.phase = "idle";
  note(_("New conversation"));
  q.focus();
}

/* ------------------------------------------------------------------ the mode */
function openMenu(open) {
  menu.hidden = !open;
  $("#mode").setAttribute("aria-expanded", String(open));
  if (open) drawMenu();
  fitWindow();
}

async function chooseMode(key) {
  openMenu(false);
  if (key === live.mode) return;
  const r = await api("/api/live/mode", { mode: key });
  applyState(r);
  if (!r.ok) showError(r.error === "drive_off" ? OFF.drive() : r.error === "background_off" ? OFF.background() : _("That mode can't be used now."));
  q.focus();
}

// ALICE was closed or started again while the bar was open: nothing it shows is true any more, and Stop reaches nobody
let missed = 0;
function reached(s) {
  if (s && s.sid) { missed = 0; if (live.gone) { live.gone = false; live.note = ""; } return; }
  if (++missed < 3 || live.gone) return;
  live.gone = true;
  if (one) closeOne();
  dropRec();
  live.ask = live.choice = live.plan = null;
  live.taken = false;
  live.steps = [];
  live.busy = false;
  live.phase = "idle";
  draw();
}
/* light, dark or the system's, as chosen in ALICE's window; remembered here so that the bar opens in it */
function applyTheme(theme) {
  const page = document.documentElement;
  if (theme === "light" || theme === "dark") page.dataset.theme = theme; else delete page.dataset.theme;
  try { localStorage.setItem("alice.live.theme", theme); } catch (e) { /* no storage: it follows once the state is there */ }
}
try { applyTheme(localStorage.getItem("alice.live.theme") || "system"); } catch (e) { /* the same */ }

function applyState(s) {
  if (!s || typeof s !== "object") return;
  for (const ev of s.pending || []) {  // asked before this bar was open, or while it had lost ALICE
    if (!live.ask && !live.choice && !answered.has(ev.id) && handlers[ev.type]) { setBusy(true); handlers[ev.type](ev); }
  }
  if (s.sid) live.session = s.sid;
  if (s.mode && MODES[s.mode]) live.mode = s.mode;
  if (s.allowed) live.allowed = Object.assign({}, live.allowed, s.allowed);
  if (typeof s.keep_focus === "boolean") live.keepFocus = s.keep_focus;
  if (typeof s.auto_stop === "number") live.autoStop = s.auto_stop;
  if (typeof s.early === "number") live.early = s.early;
  if (typeof s.confirm_each === "boolean") live.confirmEach = s.confirm_each;
  if (typeof s.stream === "boolean") live.stream = s.stream;
  if (typeof s.one === "boolean") live.one = s.one;
  if (typeof s.opens === "boolean") live.opens = s.opens;
  if (typeof s.one_key === "boolean") live.oneKey = s.one_key;
  if (typeof s.beside === "number") live.beside = s.beside;
  if (typeof s.theme === "string") applyTheme(s.theme);
  if (typeof s.paused === "boolean") live.paused = s.paused;
  if (typeof s.taken === "boolean" && s.taken !== live.taken) {
    live.taken = s.taken;
    // the user took the mouse; when a pause ends (they let go) ALICE goes on with the step she was on
    if (live.taken) live.phase = "taken";
    else if (live.busy && live.phase === "taken") live.phase = "acting";
  }
  if (typeof s.busy === "boolean" && !s.busy && live.busy) setBusy(false);
  draw();
}

/* ------------------------------------------------------------------ a turn */
function newTurn() {
  live.steps = [];
  keepTalk();
  live.plan = null;
  live.commands = null;
  if (live.privacyOpen) closePrivacy();
  live.micNote = null;
  live.taken = false;
  live.cardHidden = false;
}

function showError(text, stays) {  // stays: the request failed, so it waits to be read
  live.reply = text;
  live.replyErr = true;
  live.replyStays = Boolean(stays);
  live.cardHidden = false;  // an error nobody sees is worse than a card in the way
  draw();
}

function setBusy(on) {
  live.busy = on;
  const win = winApi();
  if (win && win.unseen) win.unseen(on);  // ALICE's own pictures of the screen are of the user's work, not of this bar
  if (on) {
    if (["idle", "done", "preview", "taken"].includes(live.phase)) live.phase = "thinking";
    pollState();
  } else {
    // the step ALICE was on when she stopped: finished, or (after a takeover) left where she stopped
    for (const s of live.steps) if (s.state === "now") s.state = live.taken ? "stop" : "done";
    if (!live.taken && live.phase !== "preview") live.phase = (live.steps.length || live.reply) ? "done" : "idle";
  }
  draw();
}

// while ALICE works, a takeover (the user moved the mouse) is read from the server: no event carries it. bar=1 tells
// the server this bar is open, so the hold-to-talk key doesn't open a second one (#1554).
let pollTimer = 0;
function pollState() {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(async () => {
    const s = await api("/api/live/state?bar=1");
    reached(s);
    applyState(s);
    if (live.busy) pollState();
  }, live.taken ? 500 : 1000);
}
setInterval(async () => {
  if (live.busy) return;
  const s = await api("/api/live/state?bar=1");
  reached(s);
  if (!live.listening) applyState(s);  // what was changed in Settings meanwhile counts for the next press
  // the one live model was turned on while the bar was open: what goes out now is said before anything is (#1590)
  if (s && s.privacy_seen === false && live.privacy && live.privacy.seen && !live.privacyOpen && !live.listening) openPrivacy();
}, 3000);

// The step in words. Some tools give their arguments as they are: then the one that says what it is about.
const TELLING = ["goal", "request", "query", "text", "label", "title", "url", "app", "path", "command", "action"];
function stepText(ev) {
  let t = String(ev.summary || "").replace(/\s+/g, " ").trim();
  const at = t.search(/[{[]\s*["{[]/);
  if (at >= 0) {
    let args = null;
    try { args = JSON.parse(t.slice(at)); } catch (e) { /* cut short */ }
    const key = args && TELLING.find((k) => typeof args[k] === "string" && args[k].trim());
    t = key ? args[key].trim() : t.slice(0, at).trim();
  }
  if (ev.name === "web_search" && t) return _("Searching the web: {query}", { query: t }).slice(0, 140);
  const s = t || String(ev.name || "").replace(/_/g, " ");
  return (s.charAt(0).toUpperCase() + s.slice(1)).slice(0, 140);
}

// first: the key of the step the live voice model chose for these words (server: alice/app/live_voice.py), if any.
// spoken: how they were said, for logs/voice-timing.log (#1584): {via, last: when the last word ended, and the lengths
// of the steps before this one}. Times only.
async function send(text, first, spoken) {
  const typed = text === undefined;
  text = (text ?? q.value).trim();
  if (!text && !(typed && live.files.length)) return;
  openMenu(false);
  if (live.files.length && !(await filesReady())) {
    if (text && !q.value.trim()) q.value = text;
    return;
  }
  if (!live.busy) newTurn();
  const body = { text, sid: live.session };
  if (first) body.first = first;
  if (spoken) {
    const { last, ...timing } = spoken;
    if (last) timing.since_ms = Math.round(performance.now() - last);
    body.timing = timing;
    if (last && live.busy) body.word_ms = timing.since_ms;  // more words for the job that runs (#1582)
  }
  const att = live.attached;
  if (att) {  // what the user attached goes with this message: its picture, and its text as a file (#1558)
    if (att.image) body.images = [att.image];
    const name = (att.title || att.app || "window").slice(0, 60);
    if (att.text) body.files = [{ name: (att.kind === "selection" ? "Selected text - " : "") + name + ".txt", text: att.text }];
  }
  const sent = live.files.slice();
  if (sent.length) {
    const { files, images } = filesBody(sent);
    if (files.length) body.files = (body.files || []).concat(files);
    if (images.length) body.images = (body.images || []).concat(images);
  }
  const r = await api("/api/send", body);
  if (r.ok && att) { live.attached = null; draw(); }
  if (r.ok && sent.length) { live.files = live.files.filter((f) => !sent.includes(f)); drawFiles(); }
  if (!r.ok) {  // what was said is not said again: it waits in the field
    if (!q.value.trim()) q.value = text;
    showError(r.error || _("could not send"));
    return;
  }
  q.value = "";
  giveBack();
}
// Settings > Computer control > Keep the keyboard in the bar: off, the keyboard goes back to the window you were in
function giveBack() {
  const win = winApi();
  if (!live.keepFocus && win && win.give_back) { q.blur(); win.give_back(); }
}

async function stop() {
  live.ask = null;
  live.choice = null;
  const r = await api("/api/stop", { sid: live.session });
  if (r && r.ok === false) reached(null);
  draw();
}

/* ------------------------------------------------------------------ events */
let askTimer = 0, noteTimer = 0;
const answered = new Set();  // questions that are over: a state read just before must not bring one back
function startAsk(ev) {
  const seconds = Math.max(1, Number(ev.seconds) || 10);
  live.ask = { id: ev.id, summary: ev.summary || "", end: Date.now() + seconds * 1000, seconds, step: Boolean(ev.step) };
  live.phase = "asking";
  live.privacyOpen = false;  // the question first; it is in the menu, and opens again the next time if it wasn't read
  live.commands = null;
  const tick = () => {
    if (!live.ask) return;
    const left = Math.max(0, Math.ceil((live.ask.end - Date.now()) / 1000));
    $("#askLeft").textContent = String(left);
    $("#askArc").style.setProperty("--lv-gone", String(100 - (left / live.ask.seconds) * 100));
    if (left > 0) askTimer = setTimeout(tick, 250);
  };
  clearTimeout(askTimer);
  draw();
  tick();
}

function note(text) {  // a line in the bar for a few seconds
  live.note = text;
  clearTimeout(noteTimer);
  noteTimer = setTimeout(() => { live.note = ""; draw(); }, 8000);
  draw();
}

function answer(id, ans) {
  api("/api/permission", { id, answer: ans });
}

const handlers = {
  live: (ev) => {
    applyState(ev);
    if (ev.focus) {
      const win = winApi();
      if (win && win.focus) win.focus();
      q.focus();
    }
    // the hold-to-talk key (#1554), held in any app: listen while it is down, send when it is let go
    if (ev.talk === true) startRec();
    else if (ev.talk === false) stopRec();
    if (ev.ear_id && ev.hears) heardBy(ev);
    if (ev.ear_id && ev.mic) micIs(ev);
    if (ev.ear === false && one && ev.ear_id === one.out.id) {  // closed on the server: a long silence, Stop, a failure
      closeOne();
      if (ev.why) { notGemini(ev.why); draw(); } else if (ev.closed) note(ev.closed);
    }
  },
  // speech-to-text found no words in what was said
  live_unheard: () => { live.hears = { state: "unheard", said: "" }; draw(); },
  live_said: (ev) => {
    setReply(ev.text || "");
    if (!live.busy && live.phase === "thinking") live.phase = "done";  // answered without a turn
    draw();
  },
  // what she answers to words said while she works (#1714): the job goes on, and its own words take this one's place
  reply: (ev) => {
    if (!ev.text) return;
    live.fresh = true;
    live.cardHidden = false;
    keepTalk();
    handlers.live_said(ev);
    live.alone = true;
  },
  live_files: () => { live.files = live.files.filter((f) => !f.given); drawFiles(); },
  user: (ev) => {
    const text = String(ev.text || "").trim();
    if (!live.busy) newTurn();
    else if (text && text !== live.you) keepTalk();  // said while she works
    if (text) live.you = text;
    live.phase = "thinking";
    draw();
  },
  report: () => { if (!live.busy) newTurn(); draw(); },  // a turn that no words of the user began
  busy: (ev) => setBusy(Boolean(ev.value)),
  // an answer goes on after what she said before the last step, and takes the place of an error
  stream_start: () => { live.fresh = true; },
  delta: (ev) => {
    if (live.fresh || live.replyErr) nextPiece();
    live.fresh = false;
    addPiece(live.piece + (ev.text || ""));
    draw();
  },
  stream_reset: () => { if (!live.fresh) addPiece(""); draw(); },
  stream_end: (ev) => {
    if (ev.text && ev.failed) { showError(ev.text, true); return; }
    if (ev.text) {
      if (live.fresh || live.replyErr) nextPiece();
      live.fresh = false;
      addPiece(ev.text);
    }
    draw();
  },
  tool_start: (ev) => {
    for (const s of live.steps) if (s.state === "now") s.state = "done";
    live.steps.push({ id: ev.id, text: stepText(ev), state: "now" });
    if (!live.ask && !live.choice) live.phase = "acting";
    draw();
  },
  tool_end: (ev) => {
    const s = live.steps.find((x) => x.id === ev.id);
    if (s) s.state = ev.is_error ? "fail" : "done";
    const c = ev.card || {};
    if (c.kind === "next_step" && Array.isArray(c.options) && c.options.length) {
      // A Preview's plan (#1374): its lines become the steps, numbered; Run live sends the button's label as the
      // user's own message, the go-ahead the plan asks for.
      const lines = String(c.recap || "").split("\n").slice(1).map((l) => l.replace(/^\s*\d+\.\s*/, "").trim()).filter(Boolean);
      live.steps = lines.map((text, i) => ({ id: "plan" + i, text, state: "plan" }));
      live.plan = { run: c.options[0], cancel: c.options[1] || "" };
      live.phase = "preview";
    }
    draw();
  },
  permission: (ev) => {
    if (ev.name === "safety_gate" || ev.pill) { startAsk(ev); return; }
    live.choice = {
      id: ev.id, text: _("Allow {name}: {summary}?", { name: ev.name, summary: ev.summary || "" }),
      answers: [[_("Allow"), () => answer(ev.id, "y")], [_("Don't allow"), () => answer(ev.id, "n")]],
    };
    live.phase = "asking";
    draw();
  },
  permission_done: (ev) => {
    answered.add(ev.id);
    if (live.ask && live.ask.id === ev.id) { live.ask = null; clearTimeout(askTimer); }
    if (live.choice && live.choice.id === ev.id) live.choice = null;
    if (live.phase === "asking") live.phase = live.busy ? "acting" : "idle";
    draw();
  },
  ask_choice: (ev) => {
    live.choice = {
      id: ev.id, text: ev.question || "",
      answers: (ev.options || []).map((o) => [String(o).split(" — ")[0], () => api("/api/choice", { id: ev.id, answer: o })]),
    };
    live.phase = "asking";
    draw();
  },
  ask_choice_done: (ev) => handlers.permission_done(ev),
  info: (ev) => {
    if (ev.level === "live") {
      note(ev.text || "");
      return;
    }
    if (ev.level === "err" || /error|failed/i.test(ev.text || "")) showError(ev.text || "", live.busy);
  },
};
window.LIVE = { handlers, live, draw, said };  // scripts/ui_shots.mjs draws each state through these

function connect() {
  const es = new EventSource("/api/events?t=" + encodeURIComponent(TOKEN));
  es.onerror = () => { if (es.readyState === EventSource.CLOSED) { es.close(); setTimeout(connect, 3000); } };
  es.onmessage = (m) => {
    let ev;
    try { ev = JSON.parse(m.data); } catch { return; }
    // only Live's own chat (#1547): the chat in front, the phone's and background work never show here; "live" (the
    // mode, a takeover) is the bar's own
    if (ev.type !== "live" && ev.sid !== live.session) return;
    if (handlers[ev.type]) handlers[ev.type](ev);
  };
}

/* ------------------------------------------------------------------ the microphone */
let rec = null, chunks = [], meter = 0;
const LOOK = 16;  // ms between two looks at how loud it is
// End of speech (#1553): the level counts as voice above VOICE; with auto_stop on, that much silence after the user
// has spoken ends the recording, as releasing Ctrl+Space does. MAX_QUIET ends a recording nobody stops, never one in which
// somebody still talks (#1714); MAX_REC is for a room that is never quiet.
const VOICE = 0.15, MAX_QUIET = 60000, MAX_REC = 600000, NOBODY = 10000;
const voiceTimes = { heard: 0, last: 0, start: 0, stopped: 0, held: false };
// Two waits (#1595, alice/voice/complete.py): what was said is a "whole" command and needs no more than WHOLE ms of
// quiet, or an "open" half sentence that gets MORE. A key that is held means the user decides when they are done.
const WHOLE = 260, MORE = 1000;
let pauseSays = "";
function quietEnds() {
  if (pauseSays === "whole") return Math.min(WHOLE, live.autoStop * 1000);
  return live.autoStop * 1000 + (pauseSays === "open" ? MORE : 0);
}
function endOfSpeech(now) {
  if (!voiceTimes.heard) return now - voiceTimes.start > (voiceTimes.held ? MAX_QUIET : NOBODY);  // pressed, and nobody spoke
  const quiet = now - voiceTimes.last;
  return (live.autoStop > 0 && !voiceTimes.held && quiet > quietEnds()) || quiet > MAX_QUIET || now - voiceTimes.start > MAX_REC;
}
// Is this level a voice? Measured against the room: a quiet microphone never reached a fixed level, so the bar waited for
// a voice it had been hearing all along. levels: the last two seconds; the quietest of them is the room.
let levels = [];
function isVoice(lv, now) {
  levels.push([now, lv]);
  while (levels.length && now - levels[0][0] > 2000) levels.shift();
  const room = Math.min(...levels.map((x) => x[1]));
  return lv > Math.min(Math.max(room * 3, 0.04), 2 * VOICE);
}
const b64Of = (blob) => new Promise((res) => {
  const fr = new FileReader();
  fr.onload = () => res(String(fr.result).split(",")[1]);
  fr.readAsDataURL(blob);
});
// Without the live voice model: speech-to-text starts in the pause, and what it says counts only if nothing but quiet
// follows. early: {at, done} of the pause it was asked in; one request at a time.
let early = null, earlyBusy = false;
function hearEarly() {
  const at = voiceTimes.last;
  const mine = { at, text: "" };
  early = mine;
  earlyBusy = true;
  mine.done = (async () => {
    const all = new Promise((res) => rec.addEventListener("dataavailable", res, { once: true }));
    rec.requestData();
    await all;
    const blob = new Blob(chunks, { type: (rec && rec.mimeType) || "audio/webm" });
    const r = await api("/api/live/pause", { audio: await b64Of(blob), mime: blob.type });
    if (!r || !r.ok || at !== voiceTimes.last) return;  // the user went on talking
    mine.text = r.text || "";
    mine.stt_ms = r.stt_ms;
    pauseSays = r.pause || "";
  })().catch(() => {}).finally(() => { earlyBusy = false; });
}
// wantRec: the user still wants to talk; a key let go while the microphone was still opening stops it right after
let wantRec = false, opening = false;
// what was said so far (#1555): one request at a time, every PARTIAL_EVERY ms while the user talks
const PARTIAL_EVERY = 2000;
let partialBusy = false, lastPartial = 0;
async function sendPartial(now) {
  partialBusy = true;
  lastPartial = now;
  try {
    const blob = new Blob(chunks, { type: (rec && rec.mimeType) || "audio/webm" });
    const r = await api("/api/live/partial", { audio: await b64Of(blob), mime: blob.type });
    if (r && r.ok && r.text && live.listening) { live.partial = r.text; draw(); }
  } finally {
    partialBusy = false;
  }
}
/* the sound itself, to the live voice model while the user talks (alice/app/live_voice.py): 24 kHz PCM16, about ten
   pieces a second, in order. The recording below goes on all the same; it is what is sent when this path is not there
   or fails, so nothing said is lost. */
const VOICE_RATE = 24000, VOICE_PIECE = 2400;
/* Sound at one rate from sound at another, piece after piece without a seam (a windowed sinc). Going down, what the new
   rate can't hold is taken out first, or it would fold into the speech; going up, the samples between are filled in, or
   a headset at 16 kHz would play 1.5 times too fast (#1714). */
function resampler(from, to) {
  if (from === to) return (x) => x;
  const step = from / to, cut = Math.min(1, to / from) * 0.9, half = Math.ceil(12 / cut), SUB = 128;
  const h = new Float32Array(half * SUB + 1);
  for (let i = 0; i < h.length; i++) {
    const d = i / SUB, a = Math.PI * cut * d;
    h[i] = cut * (i ? Math.sin(a) / a : 1) * (0.5 + 0.5 * Math.cos(Math.PI * d / half));
  }
  let kept = new Float32Array(half), at = half;  // at: where the next sample falls, counted in `kept` and what follows it
  return (x) => {
    const all = new Float32Array(kept.length + x.length), out = [];
    all.set(kept);
    all.set(x, kept.length);
    for (; at + half < all.length; at += step) {
      let s = 0;
      for (let i = Math.ceil(at - half); i <= at + half; i++) s += all[i] * h[Math.round(Math.abs(i - at) * SUB)];
      out.push(Math.max(-1, Math.min(1, s)));
    }
    const done = Math.max(0, Math.ceil(at - half));
    kept = all.slice(done);
    at -= done;
    return out;
  };
}
function openVoice(ctx, src, open) {
  const v = { id: "", dead: false, queue: Promise.resolve(), buf: new Int16Array(VOICE_PIECE), n: 0 };
  const push = (pcm) => {
    v.queue = v.queue.then(async () => {
      if (v.dead || !v.id) return;
      let bin = "";
      for (const b of new Uint8Array(pcm.buffer)) bin += String.fromCharCode(b);
      const r = await api("/api/live/voice/mic", { id: v.id, pcm: btoa(bin) });
      if (!r || r.ok === false) v.dead = true;
      else if (typeof r.pause === "string") pauseSays = r.pause;
    });
  };
  v.queue = api("/api/live/voice/start", { ...(open ? { open: true } : {}), mic: micName(src.mediaStream), rate: ctx.sampleRate }).then((r) => {
    if (r && r.live && r.id) v.id = r.id; else v.dead = true;
  });
  // The device's own sample rate: in some WebViews a context at another rate gets silence from the microphone.
  const at24 = resampler(ctx.sampleRate, VOICE_RATE);
  const flush = () => { if (v.n) push(v.buf.slice(0, v.n)); v.n = 0; };
  v.proc = ctx.createScriptProcessor(1024, 1, 1);
  v.proc.onaudioprocess = (e) => {
    if (v.dead) return;
    for (const x of at24(e.inputBuffer.getChannelData(0))) {
      v.buf[v.n++] = Math.max(-1, Math.min(1, x)) * 32767;
      if (v.n === VOICE_PIECE) flush();
    }
  };
  src.connect(v.proc);
  v.proc.connect(ctx.destination);  // it runs only while connected; its output is silent
  // what the user asked for ({text, first}), or null: transcribe the recording
  v.end = async () => {
    v.proc.onaudioprocess = null;
    flush();
    await v.queue;
    if (!v.id) return null;
    if (v.dead) { api("/api/live/voice/cancel", { id: v.id }); return null; }
    const r = await api("/api/live/voice/end", { id: v.id });
    return r && r.ok && (r.text || r.done) ? r : null;
  };
  v.cancel = () => { v.dead = true; v.queue.then(() => { if (v.id) api("/api/live/voice/cancel", { id: v.id }); }); };
  return v;
}

const micName = (stream) => {
  const t = stream && stream.getAudioTracks()[0];
  return t ? t.label.replace(/\s*\([0-9a-f]{4}:[0-9a-f]{4}\)$/i, "").slice(0, 80) : "";
};

/* ------------------------------------------------------------------ one live model (#1590)
   With it on there is one way for the sound, the way Google's own example has it: the microphone as the browser gives it,
   16 kHz PCM16 from the audio thread, straight on to the service, which alone decides what is speech. No speech-to-text,
   no filter, no recording on the side. What goes wrong is said in the card; nothing else quietly takes its place. */
const ONE_RATE = 16000;
// {name, rate, end(), close()}; onPiece(pcm, loudest) for every piece, at `rate`. plain: without the browser's cleaning, and
// taken at the device's own rate, as some WebViews give silence at another one. raw: the wave as it is, also without the gain
async function capture(rate, plain, onPiece, onEnd, raw) {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: plain || raw ? { echoCancellation: false, noiseSuppression: false, autoGainControl: !raw } : true });
  let ctx = null;
  for (const t of stream.getTracks()) t.addEventListener("ended", () => onEnd && onEnd());  // unplugged, or taken back by the system
  const close = () => {
    stream.getTracks().forEach((t) => t.stop());
    if (ctx && ctx.state !== "closed") ctx.close();
  };
  try {
    ctx = plain ? new AudioContext() : new AudioContext({ sampleRate: rate });
    if (ctx.state === "suspended") await Promise.race([ctx.resume(), new Promise((ok) => setTimeout(ok, 500))]);
    await ctx.audioWorklet.addModule("/static/mic-worklet.js");
    const node = new AudioWorkletNode(ctx, "mic-pieces", { channelCount: 1, channelCountMode: "explicit" });
    let ended = () => {};
    const same = ctx.sampleRate === rate, toRate = resampler(ctx.sampleRate, rate);
    const bring = (pcm) => (same ? pcm : Int16Array.from(toRate(Float32Array.from(new Int16Array(pcm), (v) => v / 32768)), (v) => v * 32767).buffer);
    node.port.onmessage = (e) => { if (e.data.end) ended(); else onPiece(bring(e.data.pcm), e.data.loudest); };
    ctx.createMediaStreamSource(stream).connect(node);
    // the last piece, then the microphone goes back
    const end = () => new Promise((ok) => { ended = ok; node.port.postMessage("end"); setTimeout(ok, 300); }).then(close);
    const wake = () => { if (ctx.state !== "running" && ctx.state !== "closed") ctx.resume(); };  // the system can suspend it
    return { name: micName(stream), rate, end, close, wake };
  } catch (e) {
    close();
    throw e;
  }
}
// The pieces in order; those that came while one was on its way go together, so a slow moment never piles them up.
function sender(lost) {
  const s = { id: "", raw: false, dead: false, wait: [], busy: null, since: 0 };  // since: when the piece on its way was sent
  s.go = () => {
    if (s.dead || s.busy || !s.id || !s.wait.length) return;
    let bin = "";
    const raw = s.wait[0].raw, n = s.wait.findIndex((p) => p.raw !== raw);  // each request has one kind of sound
    for (const p of s.wait.splice(0, n < 0 ? s.wait.length : n)) for (const b of new Uint8Array(p.pcm)) bin += String.fromCharCode(b);
    const body = { id: s.id, pcm: btoa(bin), plain: raw };
    const pass = (tries) => api("/api/live/voice/mic", body).then((r) => (
      r && r.error && tries ? new Promise((ok) => setTimeout(ok, 150)).then(() => pass(tries - 1)) : r));  // a request that failed on its way
    s.since = performance.now();
    s.busy = pass(3).then((r) => {
      s.busy = null;
      if (!r || r.ok === false) { s.dead = true; lost(); } else s.go();
    });
  };
  s.push = (pcm) => { s.wait.push({ pcm, raw: s.raw }); s.go(); };
  s.all = async () => { s.go(); while (s.busy) await s.busy; };
  return s;
}
/* An input that also carries what the computer plays (a streaming mixer's mix, "Stereo Mix"): ALICE takes that out of the wave
   (alice/voice/mixed_in.py), which the browser's cleaning would bend. So such an input is opened raw. By its name:
   "mixed", or "room" for one that only seemed to be. `last`: what the microphone was the last time. */
const mixedMics = { of: {}, told: {}, last: "" };
try { Object.assign(mixedMics, JSON.parse(localStorage.getItem("alice.live.mixed") || "{}")); } catch (e) { /* no storage: found out again */ }
const isMixed = (name) => mixedMics.of[name] === "mixed";
function keepMixed() {
  try { localStorage.setItem("alice.live.mixed", JSON.stringify(mixedMics)); } catch (e) { /* the same */ }
}
async function openMic(rate, onPiece, onEnd, out) {
  let raw = isMixed(mixedMics.last);
  let mic = await capture(rate, plainMic, onPiece, onEnd, raw);
  if (mic.name && isMixed(mic.name) !== raw) {  // another microphone than the last time
    mic.close();
    raw = !raw;
    out.wait = [];
    mic = await capture(rate, plainMic, onPiece, onEnd, raw);
  }
  out.raw = raw;
  for (const p of out.wait) p.raw = raw;
  if (mic.name && mixedMics.last !== mic.name) { mixedMics.last = mic.name; keepMixed(); }
  return mic;
}
async function micIs(ev) {  // what ALICE found out about the microphone while it is open
  const o = one;
  if (!o || o.out.id !== ev.ear_id || o.ending) return;
  const name = o.m.name, what = ev.mic;
  if (what === "plain" || (what === "room" && isMixed(name))) {
    if (what === "plain" && mixedMics.of[name] === "room") return;
    mixedMics.of[name] = what === "plain" ? "mixed" : "room";
    keepMixed();
    if (o.out.raw === isMixed(name) || !o.open_again) return;
    await o.open_again(isMixed(name));  // the old one goes on until the new one gives sound: no word is lost
    return;
  }
  const choose = ev.better ? _("Choose {better} in the sound settings.", { better: ev.better }) : _("Choose your own microphone in the sound settings.");
  if (mixedMics.told[name] === what || (what !== "mixed" && what !== "unsure")) return;
  mixedMics.told[name] = what;
  keepMixed();
  live.micNote = { title: _("{mic} also carries what the computer plays", { mic: name }), text: what === "mixed"
    ? _("ALICE leaves that out and hears only you.") : _("ALICE can't tell it from your voice yet, so she may take it for yours.") + " " + choose };
  draw();
}
let one = null, early1 = null;  // one: the microphone while the one live model has it
function heardBy(ev) {  // what the service makes of it (Ear in alice/voice/one_model_bar.py)
  if (!one || one.out.id !== ev.ear_id) { early1 = ev; return; }  // said before the page knew its id
  live.hears = { state: ev.hears, said: ev.said || "" };
  if (ev.said && !live.busy) over();  // it works, and a new request begins: nothing of the last one stays
  draw();
}
const notGemini = (text) => { live.micNote = { title: _("Gemini Live can't hear you now"), text }; };
function micOff() {  // however it ends, the microphone is given back and the bar says so
  const o = one;
  one = null;
  hold(false);
  root.style.removeProperty("--lv-level");
  live.ear = live.listening = false;
  live.deaf = "";
  live.hears = { state: "", said: "" };
  if (live.phase === "listening") live.phase = live.busy ? "acting" : live.steps.length || live.reply ? "done" : "idle";
  return o;
}
function closeOne() {
  const o = micOff();
  if (o) { o.mic.close(); if (o.out.id) api("/api/live/voice/cancel", { id: o.out.id }); }
  draw();
}
/* The bar never says that it listens while it doesn't (#1752): "stopped": the microphone gives no pieces any more;
   "behind": ALICE takes none, as on a computer that is busy. They wait here, in order, and she gets them all. */
const DEAF = 1500;  // ms
function checkDeaf(o) {
  const now = performance.now();
  const is = now - o.m.at > DEAF ? "stopped" : (o.out.busy ? now - o.out.since : o.out.id ? 0 : now - o.m.began) > DEAF ? "behind" : "";
  if (is === "stopped") o.mic.wake();
  if (is === live.deaf || o.ending) return;
  live.deaf = is;
  if (is === "stopped") root.style.setProperty("--lv-level", "0");
  draw();
}
async function endOne() {  // the key was let go, or the button pressed again: what was said is the request
  const o = one;
  if (!o || o.ending) return;
  o.ending = true;
  const waits = !o.open || live.hears.state === "hearing";
  await o.mic.end();
  if (one !== o) return;  // closed meanwhile
  micOff();
  if (live.busy || waits) live.phase = live.busy ? "acting" : "thinking";
  draw();
  await o.out.all();
  const last = o.m.heard ? o.m.last : 0;
  const r = await api("/api/live/voice/end", { id: o.out.id });
  const rest = () => { if (!live.busy && !one && live.phase === "thinking") live.phase = live.steps.length || live.reply ? "done" : "idle"; };
  if (o.open && r && r.ok) setTimeout(() => { rest(); draw(); }, 600);  // the turn it began is on its way here
  else rest();
  if (r && r.ok && r.text) { await send(r.text, r.first, { via: "voice", last, decided_ms: r.decided_ms, ready_ms: r.ready_ms }); return; }
  if (r && r.ok && r.done) giveBack();
  else if (r && r.why) notGemini(r.why);
  else if (r && r.missed === "unanswered") live.micNote = { title: _("No answer came. Say it again"), text: "" };
  else unheard(o.m);
  draw();
}
async function startOne(open) {
  if (one || opening) return;
  opening = true;
  live.hears = { state: "", said: "" };
  live.micNote = null;
  early1 = null;
  const m = { loudest: 0, told: "", name: "", began: performance.now(), heard: 0, last: 0, at: 0 };
  levels = [];
  const out = sender(() => {
    if (!one || one.out !== out) return;
    closeOne();
    if (!live.note && !live.micNote) note(_("Microphone off: ALICE stopped listening. Press it again"));
  });
  let mic = null;
  const again = () => { if (one && one.out === out && checkMic(m, performance.now() - m.began)) { closeOne(); startOne(open); } };
  const pieces = (pcm, loudest) => {
    out.push(pcm);
    const now = performance.now(), lv = Math.min(1, loudest * 2);
    m.at = now;
    if (!one || one.out !== out) return;
    root.style.setProperty("--lv-level", String(lv));
    m.loudest = Math.max(m.loudest, loudest);
    if (isVoice(lv, now)) { m.heard = m.heard || now; m.last = now; }
    again();
  };
  const gone = () => {
    if (!one || one.out !== out) return;
    const name = one.m.name;
    if (one.open) closeOne(); else endOne();  // a held key: what was said until then counts
    live.micNote = { title: _("{mic} is gone", { mic: name }), text: _("Plug it in again, or choose another one in the sound settings, then press the microphone.") };
    draw();
  };
  try {
    mic = await openMic(ONE_RATE, pieces, gone, out);
  } catch (e) {
    opening = false;
    showError(micError(e));
    return;
  }
  opening = false;
  m.name = mic.name || _("The microphone");
  m.began = m.at = performance.now();
  // also when not a single piece comes, as from an audio engine that never started
  const watch = setInterval(() => { if (!one || one.out !== out) { clearInterval(watch); return; } again(); if (one && one.out === out) checkDeaf(one); }, 500);
  one = { open, mic, out, m };
  one.open_again = async (raw) => {
    const o = one, had = o.mic;
    let turn = false;
    let next;
    try {
      next = await capture(ONE_RATE, plainMic, (pcm, loudest) => { if (turn) pieces(pcm, loudest); }, gone, raw);
    } catch (e) { return; }  // it goes on as it was
    if (one !== o || o.ending) { next.close(); return; }
    await had.end();
    out.raw = raw;
    turn = true;
    o.mic = next;
    if (one !== o) next.close();
  };
  live.listening = true;
  live.phase = "listening";
  hold(true);
  draw();
  if (!wantRec && open) { closeOne(); return; }  // pressed again while it was opening
  api("/api/live/prewarm", {});
  const r = await api("/api/live/voice/start", { one: true, open, mic: mic.name, rate: mic.rate });
  if (!one || one.out !== out) { if (r && r.id) api("/api/live/voice/cancel", { id: r.id }); return; }  // closed meanwhile
  if (!r || !r.live) {
    closeOne();
    if (r && r.record && open) {  // no live voice after all: this press makes one recording
      live.opens = false;
      if (wantRec) startRec(true);
      return;
    }
    notGemini((r && (r.why || r.error)) || "");
    draw();
    return;
  }
  out.id = r.id;
  if (live.attached) await attachToVoice(one);  // before the words it goes with
  for (const f of live.files) f.given = false;  // an earlier microphone knew them, not this one
  // so do the files, but a long one is read while the user already speaks
  if (live.files.length) await Promise.race([giveFiles(), new Promise((ok) => setTimeout(ok, 2000))]);
  out.go();
  if (!one || one.out !== out) return;  // closed meanwhile
  if (open) {
    hold(false);  // from here on the service hears for itself when they speak
    live.ear = true;
    if (early1 && early1.ear_id === r.id) heardBy(early1);
    if (live.busy) live.phase = "acting";
    draw();
    giveBack();  // what the user talks about is in their window, not in the bar
  }
  if (!wantRec) endOne();  // let go, or pressed again, while it was opening
}

/* The bar records: nobody else takes the words (#1640), and ALICE, if she works, sends no input (#1582). Said again as long
   as it records, so a bar that is closed in the middle holds nothing up; `words`: they have finished and the words are on their way. */
let holding = 0;
function hold(on, words) {
  if (!on && !holding) return;
  clearInterval(holding);
  holding = 0;
  const tell = () => api("/api/live/listening", { on, words: Boolean(words) });
  tell();
  if (on) holding = setInterval(tell, 1500);
}

// A microphone that gives nothing is said out loud, with its name, so the user knows which one ALICE listens to.
const SILENT = 0.003, FAINT = 0.02;  // the loudest sample, 0..1
let plainMic = false;
// true: nothing but zeros came, so it is to be opened once more, without the browser's cleaning
function checkMic(m, open) {
  if (m.loudest === 0 && open > 1500 && !plainMic) return (plainMic = true);
  const say = open < 4000 ? "" : m.loudest <= SILENT ? "silent" : open > 7000 && m.loudest < FAINT ? "faint" : "";
  if (say && say !== m.told) {
    m.told = say;
    live.micNote = { title: say === "silent" ? _("No sound from {mic}", { mic: m.name }) : _("{mic} is very quiet", { mic: m.name }),
      text: _("Check that it isn't muted and that it is the input chosen in Windows' sound settings.") };
    draw();
  } else if (m.told && m.loudest >= FAINT) {
    m.told = "";
    live.micNote = null;
    draw();
  }
  return false;
}
function unheard(m) {
  live.hears = { state: "", said: "" };
  live.micNote = m.loudest <= SILENT ? { title: _("No sound from {mic}", { mic: m.name }), text: _("Check that it isn't muted and that it is the input chosen in Windows' sound settings.") }
    : { title: _("I made out no words"), text: _("I listened to {mic}. Say it again, a little closer.", { mic: m.name }) };
}
const micError = (e) => (e && e.name === "NotAllowedError"
  ? _("ALICE may not use the microphone. Windows: Settings > Privacy & security > Microphone")
  : e && e.name === "NotFoundError" ? _("No microphone was found. Plug one in, or turn it on in the sound settings.")
  : _("could not open the microphone: {error}", { error: e }));
let dropRec = () => {};  // gives the microphone back without sending anything

async function startRec(open) {
  wantRec = true;
  if (live.privacyOpen) closePrivacy();  // read: what the microphone does or can't do is said in its place
  if (live.one || (open === true && live.opens)) { startOne(open === true); return; }
  if (rec || opening || one) return;
  opening = true;
  live.hears = { state: "", said: "" };
  live.micNote = null;
  let stream = null, ctx = null;
  hold(true);
  live.partial = "";
  lastPartial = performance.now();
  api("/api/live/prewarm", {});  // Live's chat and speech-to-text get ready while the user talks (#1555)
  try {
    // echoCancellation "all" (what other apps play too) is not asked for: with a video or a game playing it can take the
    // user's own voice away as well. plainMic: the browser's cleaning gave nothing but zeros, so the sound is taken as it is.
    const clean = !plainMic;
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: clean, noiseSuppression: clean, autoGainControl: true } });
    // the ring around ALICE follows the voice's level: it moves only while someone speaks
    ctx = new AudioContext();
    if (ctx.state === "suspended") ctx.resume();  // opened with the talk key: no click in the page yet
    const an = ctx.createAnalyser();
    an.fftSize = 32768;
    const src = ctx.createMediaStreamSource(stream);
    src.connect(an);
    let voice = null;
    try { voice = openVoice(ctx, src, open === true); } catch (e) { voice = null; }
    const buf = new Float32Array(an.fftSize);
    const mine = { loudest: 0, told: "", name: micName(stream) || _("The microphone") };
    let looked = performance.now();
    // On a timer, not with the frames: a page that isn't drawn gets none, and then nothing ended the recording (#1714). Such
    // a page's timers are slow, so each look takes in all that came since the last one.
    const level = () => {
      const since = performance.now() - looked, from = buf.length - Math.max(512, Math.min(buf.length, Math.ceil(since * ctx.sampleRate / 1000)));
      looked += since;
      an.getFloatTimeDomainData(buf);
      let peak = 0;
      for (let i = from; i < buf.length; i++) peak = Math.max(peak, Math.abs(buf[i]));
      const lv = Math.min(1, peak * 2);
      root.style.setProperty("--lv-level", String(lv));
      const now = performance.now();
      mine.loudest = Math.max(mine.loudest, peak);
      if (checkMic(mine, now - voiceTimes.start)) { dropRec(); startRec(open); return; }
      if (isVoice(lv, now)) { voiceTimes.heard = voiceTimes.heard || now; voiceTimes.last = now; pauseSays = ""; }
      const direct = voice && voice.id && !voice.dead;  // it hears the user already: no speech-to-text on the side
      if (live.stream && !direct && voiceTimes.heard && !partialBusy && now - lastPartial > PARTIAL_EVERY && chunks.length) sendPartial(now);
      if (live.early && live.autoStop > 0 && !voiceTimes.held && !direct && voiceTimes.heard && !earlyBusy && rec
          && rec.state === "recording" && now - voiceTimes.last > live.early && (!early || early.at !== voiceTimes.last)) hearEarly();
      if (rec && open === true && !live.autoStop && voiceTimes.heard && live.hears.state !== "press" && now - voiceTimes.last > 1500) {
        live.hears = { state: "press", said: "" };  // [live] auto_stop = 0: only the user ends it, so say so
        draw();
      }
      if (rec && rec.state === "recording" && endOfSpeech(now)) { stopRec(); return; }
      meter = setTimeout(level, LOOK);
    };
    Object.assign(voiceTimes, { heard: 0, last: 0, start: performance.now(), stopped: 0, held: open !== true });
    pauseSays = "";
    early = null;
    levels = [];
    rec = new MediaRecorder(stream);
    opening = false;
    dropRec = () => {
      clearTimeout(meter);
      if (voice) voice.cancel();
      if (rec) { rec.onstop = null; if (rec.state === "recording") rec.stop(); }
      stream.getTracks().forEach((t) => t.stop());
      if (ctx.state !== "closed") ctx.close();
      rec = null;
      live.listening = false;
    };
    level();
    chunks = [];
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = async () => {
      clearTimeout(meter);
      root.style.removeProperty("--lv-level");
      const asked = voice ? voice.end() : Promise.resolve(null);  // before the microphone closes
      ctx.close();
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(chunks, { type: rec.mimeType });
      const said = blob.size >= 2000 && mine.loudest > SILENT, held = holding > 0;
      api("/api/live/voice/note", { seconds: (performance.now() - voiceTimes.start) / 1000, loudest: mine.loudest, voice: voiceTimes.heard > 0 });
      hold(false, said);
      const nothing = () => { if (held) api("/api/live/listening", { on: false }); };
      rec = null;
      live.listening = false;
      live.partial = "";
      if (!said) {
        if (voice) voice.cancel();
        live.phase = live.busy ? "acting" : (live.steps.length || live.reply ? "done" : "idle");
        if (blob.size >= 2000) unheard(mine); else note(_("That was too short to hear. Say it again"));
        draw();
        return;
      }
      live.phase = live.busy ? "acting" : "thinking";
      draw();
      const got = await asked;
      if (got && got.done) {  // the job that runs heard it itself (#1582)
        nothing();
        if (!live.busy) live.phase = live.steps.length || live.reply ? "done" : "idle";
        draw();
        giveBack();
        return;
      }
      const last = voiceTimes.heard ? voiceTimes.last : 0;
      if (got) {
        await send(got.text, got.first, { via: "voice", last, decided_ms: got.decided_ms, ready_ms: got.ready_ms });
        return;
      }
      if (early && early.at === voiceTimes.last) await early.done;  // asked in this pause: not a second time
      if (early && early.at === voiceTimes.last && early.text) {
        if (!live.busy && live.phase === "thinking") live.phase = live.steps.length || live.reply ? "done" : "idle";
        send(early.text, "", { via: "stt", last, stt_ms: early.stt_ms });
        return;
      }
      const b64 = await b64Of(blob);
      // how long from the last word to the upload (the silence wait, if any, and the encoding): it goes with the request,
      // so a shorter wait shows in logs/voice-timing.log (#1553)
      const tail = last ? Math.round(performance.now() - last) : 0;
      const r = await api("/api/transcribe", { audio: b64, mime: blob.type, source: "live", tail_ms: tail });
      if (!live.busy && live.phase === "thinking") live.phase = live.steps.length || live.reply ? "done" : "idle";
      if (!r.ok || !r.text) nothing();
      if (!r.ok) { showError(_("not understood: {error}", { error: r.error || "" })); return; }
      if (!r.text) { unheard(mine); draw(); return; }
      send(r.text, "", { via: "stt", last, upload_ms: tail, stt_ms: r.stt_ms });
    };
    // stream on (#1555): the recorder hands over a chunk every second, so what was said so far can be sent
    rec.start(live.stream ? 1000 : undefined);
    live.listening = true;
    live.phase = "listening";
    draw();
    if (!wantRec) stopRec();
  } catch (e) {
    opening = false;
    rec = null;
    hold(false);
    if (stream) stream.getTracks().forEach((t) => t.stop());  // never left open behind an error
    if (ctx) ctx.close();
    showError(micError(e));
  }
}
const stopRec = () => { wantRec = false; if (one && !one.open) { endOne(); return; } if (rec && rec.state === "recording") rec.stop(); };
function pressMic() {
  if (one && one.open) { wantRec = false; if (one.out.id) endOne(); }  // what was said before the press is still answered
  else if (one || rec) stopRec();
  else if (opening) wantRec = false;
  else startRec(true);
}

/* ------------------------------------------------------------------ controls and keys */
// a page that is closed while it listens says so: ALICE would keep the microphone's connection for a while
window.addEventListener("pagehide", () => {
  if (one && one.out.id) fetch("/api/live/voice/cancel", { method: "POST", keepalive: true, body: JSON.stringify({ id: one.out.id }),
    headers: { "X-Alice-Token": TOKEN, "Content-Type": "application/json" } });
});
$("#mode").addEventListener("click", () => openMenu(menu.hidden));
mic.addEventListener("click", pressMic);
$("#stop").addEventListener("click", stop);
$("#close").addEventListener("click", () => {
  const api = winApi();
  if (api && api.hide) api.hide(); else window.close();
});
$("#cardHide").addEventListener("click", () => {
  if (live.privacyOpen) { closePrivacy(); return; }
  if (live.commands) { live.commands = null; draw(); return; }
  if (live.busy || live.plan || live.attached || live.files.length) live.cardHidden = true; else over();
  draw();
});
$("#attWhole").addEventListener("click", () => attach({ whole: true }));
$("#attDrop").addEventListener("click", () => { live.attached = null; draw(); });
$("#pick").addEventListener("change", (e) => { const list = Array.from(e.target.files); e.target.value = ""; addFiles(list); });
// Copied text arrives as text; copied files, and a picture on the clipboard, are attached
document.addEventListener("paste", (e) => {
  const list = attachDropped(e.clipboardData, (msg) => showError(msg));
  if (list.length) { e.preventDefault(); addFiles(list); }
});
let held = 0;  // how many of the page's parts the files are over: each tells of coming and going
const dropping = (n) => { held = Math.max(0, n); if (live.dropping !== held > 0) { live.dropping = held > 0; shell.dataset.drop = String(live.dropping); draw(); } };
document.addEventListener("dragenter", (e) => { if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) dropping(held + 1); });
document.addEventListener("dragleave", () => dropping(held - 1));
document.addEventListener("dragover", (e) => e.preventDefault());
document.addEventListener("drop", (e) => {  // never the browser's own: it would open the file in place of the bar
  e.preventDefault();
  dropping(0);
  addFiles(attachDropped(e.dataTransfer, (msg) => showError(msg)));
});
$("#askYes").addEventListener("click", () => live.ask && answer(live.ask.id, "y"));
$("#askNo").addEventListener("click", () => live.ask && answer(live.ask.id, "n"));
$("#planYes").addEventListener("click", () => { const p = live.plan; live.plan = null; if (p) send(p.run); });
$("#planNo").addEventListener("click", () => { const p = live.plan; live.plan = null; live.steps = []; live.phase = "idle"; draw(); if (p && p.cancel) send(p.cancel); });
q.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); send(); }
});
q.addEventListener("focus", () => { if (live.cardHidden) { live.cardHidden = false; draw(); } });
let lastEsc = 0, spaceHeld = false;
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (!menu.hidden) { openMenu(false); return; }
    // Esc twice stops ALICE, as the kill switch does everywhere (#1378); idle, Esc closes the bar
    const now = Date.now();
    if (live.busy) { if (now - lastEsc < 700) stop(); lastEsc = now; return; }
    $("#close").click();
  } else if (e.ctrlKey && e.shiftKey && e.code === "KeyA") {
    e.preventDefault();
    attachWindow();
  } else if (e.ctrlKey && e.shiftKey && e.code === "KeyS") {
    e.preventDefault();
    attachArea();
  } else if (e.ctrlKey && e.code === "Space" && !spaceHeld) {
    e.preventDefault();
    spaceHeld = true;
    startRec();
  }
});
document.addEventListener("keyup", (e) => {
  if (spaceHeld && (e.code === "Space" || e.key === "Control")) { spaceHeld = false; stopRec(); }
});
// let go in another window, or one came in front: the key's end is never told here, and it went on recording for a minute
window.addEventListener("blur", () => { if (spaceHeld) { spaceHeld = false; stopRec(); } });
document.addEventListener("pointerdown", (e) => {
  if (!menu.hidden && !menu.contains(e.target) && !$("#mode").contains(e.target)) openMenu(false);
});
whenWinApi(fitWindow);

/* ------------------------------------------------------------------ start */
(async function boot() {
  if (!/[?&]win=1\b/.test(location.search)) document.documentElement.classList.add("is-framed");
  if (window.i18nApply) i18nApply();
  draw();
  connect();
  const ls = await api("/api/live/state?bar=1");
  applyState(ls);
  if (ls && ls.privacy_seen) live.privacy = { seen: true };
  // opened by the hold-to-talk key: it is still held, so the bar listens at once (#1554)
  if (ls && ls.talk) startRec();
  // the first time: what Live sends and keeps, before anything is said (#1559)
  else if (ls && ls.privacy_seen === false) openPrivacy();
  if (ls && ls.busy) setBusy(true);
  q.focus();
})();
