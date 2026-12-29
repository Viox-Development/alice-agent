/* ALICE Atelier's Settings window (#1095), written from scratch.

   One window over the page: a plain list of pages on the left, the open page on the right. A page reads like a document
   rather than a form: a serif title, a line saying what the page is for, sections divided by space and a hairline, and
   each setting a line with its name and a sentence on the left and its control on the right. No icon tiles, no tints, no
   boxes inside boxes: colour is kept for state (a dot that is green, amber or red) and the primary button.

   This file is the window and the kit every page is built from (sx*). The pages themselves are in settings-alice.js,
   settings-auto.js, settings-connect.js and settings-system.js; each registers its builders in SX_DRAW.

   The phone draws the same pages, with the same names, inside its More screen (m-settings.js, #1154): there is no window
   there, so showSettings and sxRedraw hand over to the phone's pages, and a line that only means something on the
   computer (the text size, the side panel...) is left out where SX_PHONE is true. */

/* ================================================================== pages */
const SX_PAGES = [
  [_("ALICE"), [["general", _("General")], ["models", _("Models")], ["voice", _("Voice")], ["permissions", _("Permissions and safety")],
    ["computer", _("Computer control")], ["kairos", _("KAIROS")], ["tools", _("Tools")], ["keys", _("Shortcuts")]]],
  [_("Automations"), [["auto", _("Rules and tasks")], ["notify", _("Notifications")]]],
  [_("Connections"), [["connect", _("Services")], ["apikeys", _("Model keys and accounts")], ["account", _("Cloud and phone")]]],
  [_("System"), [["health", _("Health")], ["system", _("Core")], ["usage", _("Usage")], ["activity", _("Activity")]]],
];
/* Pages that were split up or moved (#1154): an old name (a link, the palette's memory, a button somewhere else) opens the
   page its things went to. Notes went to the Memory page, so "notes" opens that (showSettings). */
const SX_MOVED = { assistant: "permissions", logs: "activity", setup: "system" };
// [tab, label] for every page: the command palette (lumiere.js) lists them
const SETTINGS_TABS = SX_PAGES.flatMap(([, pages]) => pages);
// tab -> async function (): returns the filled page. Registered by the settings-*.js files.
const SX_DRAW = {};
const SX = { tab: "", shown: "", polls: new Set(), seq: 0, index: null, indexing: false };
// m-settings.js sets it before this file loads, on the phone only
const SX_PHONE = !!window.ALICE_PHONE;

/* ================================================================== the kit */
// A provider's display name. Proxy models are grouped provider by provider (Claude, Kimi...): they bring their own label.
const PROV_LABEL = { gemini: "Google Gemini", openrouter: "OpenRouter", groq: "Groq", nvidia: "NVIDIA NIM", cerebras: "Cerebras",
  mistral: "Mistral", sambanova: "SambaNova", cloudflare: "Cloudflare", cohere: "Cohere", vercel: "Vercel AI Gateway",
  zai: "Z.ai", ollama: _("Ollama (local)"), chatgpt: _("ChatGPT account"), cliproxy: "Claude Code proxy",
  "cliproxy-claude": "Claude" };
function provLabel(p) { return p.label || PROV_LABEL[p.name] || p.name; }
function sxText(tag, cls, text) { return el(tag, cls, text == null ? "" : String(text)); }

// The page: its title and the sentence that says what it is for.
function sxPage(title, lead) {
  const page = el("article", "sx-page");
  const head = el("header", "sx-head");
  const h = sxText("h1", "sx-title", title);
  h.id = "setTitle";
  head.appendChild(h);
  if (lead) head.appendChild(sxText("p", "sx-lead", lead));
  page.appendChild(head);
  return page;
}
// A section of a page: a heading, an optional sentence, then its lines. Returns the section; append to it.
function sxSection(page, title, note) {
  const s = el("section", "sx-sec");
  if (title) s.appendChild(sxText("h2", "sx-sec-t", title));
  if (note) s.appendChild(sxText("p", "sx-sec-n", note));
  page.appendChild(s);
  return s;
}
/* One setting: its name and a sentence on the left, its control on the right. A wide control (a row of numbers, a field)
   goes under the words with o.stack. The control is named by the line's title for a screen reader. */
function sxLine(title, help, control, o) {
  o = o || {};
  const line = el("div", "sx-line" + (o.stack ? " is-stack" : "") + (o.state ? " is-" + o.state : ""));
  line.dataset.settingsRow = "";
  const words = el("div", "sx-line-w");
  words.appendChild(sxText("div", "sx-line-t", title));
  if (help) words.appendChild(sxText("div", "sx-line-h", help));
  line.appendChild(words);
  if (control) {
    const c = el("div", "sx-line-c");
    c.appendChild(control);
    line.appendChild(c);
    sxName(control, title);
  }
  return line;
}
// What ALICE on the server says isn't there for this person (alice/places.py missing()): place.js' reason, or "".
const webMissing = (what) => (ALICE_WEB && (S.status.missing || {})[what]) || "";
/* On the web, a line for what only a computer of the person's can do (place.js): its control is off and the reason is under
   its words. A whole section or page takes pcOnly() instead. On a computer it does nothing. Returns the line. */
function pcLine(line, reason) {
  const why = needsPc(reason);
  if (!why) return line;
  const words = line.querySelector(".sx-line-w") || line;
  for (const child of [...words.children, ...line.querySelectorAll(".sx-line-c")]) pcOff(child);
  words.appendChild(why);
  return line;
}
// A control without a name of its own takes the line's title; a button is named by its own text.
function sxName(control, title) {
  if (!title || !control || !control.matches) return;
  if (!control.matches("input, select, textarea, [role=switch], [role=radiogroup]")) return;
  if (control.hasAttribute("aria-label") || control.hasAttribute("aria-labelledby")) return;
  control.setAttribute("aria-label", title);
}
// On or off: a real switch. onChange returning false puts it back as it was (the change was refused).
function sxSwitch(on, onChange, label) {
  const sw = el("button", "sx-sw");
  sw.type = "button";
  sw.setAttribute("role", "switch");
  sw.setAttribute("aria-checked", on ? "true" : "false");
  if (label) sw.setAttribute("aria-label", label);
  sw.addEventListener("click", async () => {
    const v = sw.getAttribute("aria-checked") !== "true";
    sw.setAttribute("aria-checked", v ? "true" : "false");
    const r = await onChange(v);
    if (r === false) sw.setAttribute("aria-checked", v ? "false" : "true");
  });
  return sw;
}
/* A few choices: the words themselves, the chosen one in ink and underlined. onPick gets the option's value as it was
   given; when it answers false (or fails), the old choice comes back, so the screen never shows a value that wasn't
   saved (#1144). The arrow keys move the choice like any radio group; with o.lazy (a choice that is costly to change:
   the language reloads the app, the core's mode switches its behaviour) they only move between the choices, and Space
   or Enter picks one. */
function sxOptions(options, value, onPick, label, o) {
  o = o || {};
  const g = el("div", "sx-opts");
  g.setAttribute("role", "radiogroup");
  if (label) g.setAttribute("aria-label", label);
  const items = [];
  let cur = options.findIndex(([v]) => String(v) === String(value));
  const mark = (i) => items.forEach((b, j) => b.setAttribute("aria-checked", i === j ? "true" : "false"));
  const focusOn = (i, focus) => {
    items.forEach((b, j) => { b.tabIndex = i === j || (i < 0 && j === 0) ? 0 : -1; });
    if (focus && items[i]) items[i].focus();
  };
  const pick = async (j, focus) => {
    focusOn(j, focus);
    if (j === cur) return;
    const prev = cur;
    cur = j;
    mark(j);
    let r;
    try { r = await onPick(options[j][0]); } catch { r = false; }
    if (r === false && cur === j) { cur = prev; mark(prev); focusOn(prev < 0 ? j : prev, false); }
  };
  options.forEach(([v, text], i) => {
    const b = sxText("button", "sx-opt", text);
    b.type = "button";
    b.setAttribute("role", "radio");
    b.dataset.value = String(v);
    b.addEventListener("click", () => pick(i));
    b.addEventListener("keydown", (e) => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (!step) return;
      e.preventDefault();
      const j = (i + step + items.length) % items.length;
      if (o.lazy) focusOn(j, true);
      else pick(j, true);
    });
    items.push(b);
    g.appendChild(b);
  });
  mark(cur);
  focusOn(cur, false);
  return g;
}
// Many choices: the browser's own list.
function sxSelect(options, value, onPick, label) {
  const s = el("select", "sx-select");
  if (label) s.setAttribute("aria-label", label);
  for (const [v, text] of options) {
    const o = sxText("option", "", text);
    o.value = String(v);
    s.appendChild(o);
  }
  s.value = String(value);
  let kept = s.value;
  s.addEventListener("change", async () => {
    const v = s.value;
    let r;
    try { r = await onPick(v); } catch { r = false; }
    if (r !== false) kept = v;
    else if (s.value === v) s.value = kept;  // refused: what still holds is shown
  });
  return s;
}
/* A number: the usual values as words, and "Other" for a value of your own, which is saved only when it is a whole
   number inside the setting's range (the server checks the same). */
function sxNumber(presets, value, onPick, o) {
  o = o || {};
  const wrap = el("div", "sx-num");
  const known = presets.some(([v]) => String(v) === String(value));
  const field = el("input", "sx-field sx-num-f");
  field.type = "number";
  field.inputMode = "numeric";
  field.min = String(o.min);
  field.max = String(o.max);
  field.step = "1";
  field.value = known ? "" : String(value);
  field.hidden = known;
  field.setAttribute("aria-label", _("{name}: a value of your own", { name: o.label || "" }));
  let kept = String(value);
  const save = async (x) => {
    let r;
    try { r = await onPick(x); } catch { r = false; }
    if (r !== false) kept = x;
    return r;
  };
  const opts = sxOptions([...presets, ["", _("Other")]], known ? value : "", async (v) => {
    if (v === "") { field.hidden = false; field.focus(); return; }
    field.hidden = true;
    field.removeAttribute("aria-invalid");
    const r = await save(String(v));
    if (r === false) field.hidden = presets.some(([p]) => String(p) === kept);
    return r;  // false: sxOptions puts the earlier choice back
  }, o.label);
  field.addEventListener("change", async () => {
    const n = Number(field.value);
    if (field.value === "" || !Number.isInteger(n) || n < o.min || n > o.max) { field.setAttribute("aria-invalid", "true"); return; }
    field.removeAttribute("aria-invalid");
    if (await save(String(n)) === false) field.setAttribute("aria-invalid", "true");
  });
  wrap.append(opts, field);
  return wrap;
}
// One delete rule (#1151): what can be put back goes at once and the toast offers Undo, which sends back to path what
// the server handed out (r.undo) to put it in its place; what can't be put back asks first with confirmDialog.
// again: what redraws the list afterwards, the page by default.
function sxGone(msg, path, undo, again) {
  toast(msg, undo && {
    label: _("Undo"),
    run: async () => {
      const r = await api(path, undo);
      toast(r && r.ok !== false ? _("Put back") : (r && r.error) || _("Couldn't put it back"));
      (again || sxRedraw)();
    },
  });
}
// A button. kind: "p" the one thing to do, "d" takes something away, "q" quiet (a word that acts).
function sxBtn(label, onClick, kind) {
  const b = sxText("button", "sx-btn" + (kind ? " is-" + kind : ""), label);
  b.type = "button";
  if (onClick) {
    b.addEventListener("click", async (e) => {
      if (b.disabled) return;
      b.disabled = true;
      try { await onClick(e); } finally { if (b.isConnected) b.disabled = false; }
    });
  }
  return b;
}
function sxField(placeholder, value, o) {
  o = o || {};
  const f = el(o.area ? "textarea" : "input", "sx-field" + (o.mono ? " is-mono" : ""));
  if (!o.area) f.type = o.type || "text";
  if (placeholder) f.placeholder = placeholder;
  if (value != null) f.value = String(value);
  f.setAttribute("aria-label", o.label || placeholder || "");
  f.spellcheck = false;
  f.autocomplete = "off";
  return f;
}
// A field and its button on one line (paste a key, write a rule, add a note); Enter presses the button.
function sxEntry(field, button) {
  const r = el("div", "sx-entry");
  r.append(field, button);
  if (field.tagName === "INPUT") field.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); button.click(); } });
  return r;
}
// A row in a list: a title, a line under it, and what you can do with it on the right.
function sxItem(title, meta, actions, o) {
  o = o || {};
  const it = el("div", "sx-item" + (o.off ? " is-off" : ""));
  it.dataset.settingsRow = "";
  const w = el("div", "sx-item-w");
  const t = el("div", "sx-item-t");
  if (o.dot) t.appendChild(sxDot(o.dot));
  t.appendChild(sxText("span", o.mono ? "is-mono" : "", title));
  w.appendChild(t);
  if (meta) w.appendChild(typeof meta === "string" ? sxText("div", "sx-item-m", meta) : meta);
  it.appendChild(w);
  const acts = (actions || []).filter(Boolean);
  if (acts.length) {
    const a = el("div", "sx-item-a");
    a.append(...acts);
    it.appendChild(a);
  }
  return it;
}
// State as a dot: ok, warn, bad, off, busy.
function sxDot(state) {
  const d = el("span", "sx-dot is-" + (state || "off"));
  d.setAttribute("aria-hidden", "true");
  return d;
}
// A few numbers that matter, large: [[value, label, state]]
function sxFigures(list) {
  const f = el("div", "sx-figs");
  for (const [n, label, state] of list) {
    const d = el("div", "sx-fig" + (state ? " is-" + state : ""));
    d.append(sxText("b", "", n), sxText("span", "", label));
    f.appendChild(d);
  }
  return f;
}
// How far along: frac 0..1, or busy for "working, no idea how long".
function sxMeter(frac, busy) {
  const m = el("div", "sx-meter" + (busy ? " is-busy" : ""));
  m.setAttribute("role", "progressbar");
  const p = Math.round(Math.max(0, Math.min(1, frac || 0)) * 100);
  const i = el("i");
  if (!busy) { m.setAttribute("aria-valuenow", String(p)); i.style.width = p + "%"; }
  m.appendChild(i);
  return m;
}
// A sentence that stands apart: kind "warn" or "bad" draws a rule in that state's colour beside it.
function sxNote(text, kind) {
  const n = sxText("p", "sx-note" + (kind ? " is-" + kind : ""), text);
  if (kind === "bad") n.setAttribute("role", "alert");
  return n;
}
function sxEmpty(text) { return sxText("p", "sx-empty", text); }
function sxCode(text) { return sxText("pre", "sx-code", text); }
// Less used things, folded away: built the first time they open.
function sxDisclose(label, build, open) {
  const d = el("details", "sx-more");
  d.appendChild(sxText("summary", "", label));
  const body = el("div", "sx-more-b");
  d.appendChild(body);
  let built = false;
  const fill = () => { if (!built) { built = true; build(body); } };
  if (open) { d.open = true; fill(); }
  d.addEventListener("toggle", () => { if (d.open) fill(); });
  return d;
}
// A value you change from a menu (a model, a voice): the value in ink and a small mark that it opens.
function sxPick(text, sub, onClick, label) {
  const b = el("button", "sx-pick");
  b.type = "button";
  b.append(sxText("span", "sx-pick-v", text));
  if (sub) b.append(sxText("span", "sx-pick-s", sub));
  b.append(svg(IC.chev || IC.fwd, "sx-pick-i"));
  if (label) b.setAttribute("aria-label", label);
  b.setAttribute("aria-haspopup", "menu");
  b.addEventListener("click", () => onClick(b));
  return b;
}
// Keys as the keyboard shows them.
function sxKeys(text) {
  const k = el("span", "sx-keys");
  for (const part of text.split(" / ")) k.appendChild(sxText("kbd", "", part));
  return k;
}
// A row of buttons under a section or an item.
function sxActions(...buttons) {
  const a = el("div", "sx-acts");
  a.append(...buttons.filter(Boolean));
  return a;
}
/* Ask again every ms while the node is on screen; stops when another page opens or the window closes. fn returning
   false stops it early; ms may be a function for a pace that changes. */
function sxPoll(node, fn, ms) {
  let timer = 0;
  const wait = () => (typeof ms === "function" ? ms() : ms);
  const stop = () => { clearTimeout(timer); SX.polls.delete(stop); };
  const tick = async () => {
    if (!node.isConnected) { stop(); return; }
    let again;
    try { again = (await fn()) !== false; } catch { again = true; }
    if (again && node.isConnected) timer = setTimeout(tick, wait());
    else stop();
  };
  timer = setTimeout(tick, wait());
  SX.polls.add(stop);
  return stop;
}
function sxStopPolls() { for (const s of [...SX.polls]) s(); }
// A server action that answers {ok, error}: a toast when it fails. Returns the answer, or null when it failed.
async function sxCall(url, body, okText) {
  const r = await api(url, body);
  if (!r || r.ok === false) { toast((r && r.error) || _("failed")); return null; }
  if (okText) toast(okText);
  return r;
}
/* The config.toml settings the window may change (server.py ASSISTANT_SETTINGS), read as "section.key": value. They used
   to sit on one Assistant page; since #1154 each is on the page it belongs to, so every page reads and saves them here. */
async function sxValues() {
  const r = await api("/api/settings/values");
  return (r && r.settings) || {};
}
// Save one; the toast says it was saved or why not. Answers true when it was saved.
async function sxSet(section, key, value, label) {
  const r = await api("/api/assistant/set", { section, key, value });
  toast(r && r.ok ? _("{name} saved", { name: label }) : (r && r.error) || _("could not save"));
  return !!(r && r.ok);
}
// On or off (on unless config.toml says false); a refused change puts the switch back.
// redraw: other lines of the page depend on it.
function sxOnOff(v, section, key, label, redraw) {
  return sxSwitch(v[section + "." + key] !== false, (on) => sxSet(section, key, on, label).then((ok) => { if (ok && redraw) sxRedraw(); return ok || false; }));
}
// A number that also takes a value of your own; the server accepts any whole number in its range (ASSISTANT_RANGES).
function sxOwn(v, section, key, label, presets, fallback, min, max) {
  return sxNumber(presets, String(v[section + "." + key] ?? fallback), (x) => sxSet(section, key, Number(x), label), { label, min, max });
}
/* A span of hours ("23:00-07:00") or a city: a field saved when you leave it. The server checks it (setting_kinds.py);
   a refused value stays marked and the toast says why. */
function sxWords(v, section, key, label, placeholder, o) {
  const f = sxField(placeholder, v[section + "." + key] || "", { label, mono: !!(o && o.mono) });
  let saved = f.value;
  f.addEventListener("change", async () => {
    if (f.value.trim() === saved.trim()) { f.removeAttribute("aria-invalid"); return; }
    if (await sxSet(section, key, f.value, label)) { saved = f.value; f.removeAttribute("aria-invalid"); }
    else f.setAttribute("aria-invalid", "true");
  });
  return f;
}
const sxHours = (v, section, key, label) => sxWords(v, section, key, label, "23:00-07:00", { mono: true });
// A few lines of the user's own words (ALICE Live's instructions, #1538): saved when the field is left.
function sxOwnWords(v, section, key, label, placeholder) {
  const f = sxField(placeholder, v[section + "." + key] || "", { label, area: true });
  f.maxLength = 1500;
  let saved = f.value;
  f.addEventListener("change", async () => {
    if (f.value.trim() === saved.trim()) { f.removeAttribute("aria-invalid"); return; }
    if (await sxSet(section, key, f.value, label)) { saved = f.value; f.removeAttribute("aria-invalid"); }
    else f.setAttribute("aria-invalid", "true");
  });
  return f;
}
/* A list of names (apps) as one field, the names split by commas; saved when you leave it, the server cleans it up. */
function sxNames(v, section, key, label, placeholder) {
  const shown = (x) => (Array.isArray(x) ? x : []).join(", ");
  const f = sxField(placeholder, shown(v[section + "." + key]), { label });
  let saved = f.value;
  f.addEventListener("change", async () => {
    if (f.value.trim() === saved.trim()) { f.removeAttribute("aria-invalid"); return; }
    if (await sxSet(section, key, f.value, label)) { saved = f.value; f.removeAttribute("aria-invalid"); }
    else f.setAttribute("aria-invalid", "true");
  });
  return f;
}
/* A key that works anywhere on the computer (pynput's names, "<ctrl>+<alt>+a"): shown as the keyboard shows it, and
   "Change" takes the next keys you press; Escape leaves it as it was. single: one key held down (push-to-talk), so the
   modifiers are left out and "Turn off" saves an empty key. */
const SX_KEY_CODES = { Space: "<space>", ScrollLock: "<scroll_lock>", Pause: "<pause>", Insert: "<insert>", Home: "<home>",
  End: "<end>", PageUp: "<page_up>", PageDown: "<page_down>", Backquote: "`", Minus: "-", Equal: "=", BracketLeft: "[",
  BracketRight: "]", Semicolon: ";", Quote: "'", Comma: ",", Period: ".", Slash: "/", Backslash: "\\",
  ArrowUp: "<up>", ArrowDown: "<down>", ArrowLeft: "<left>", ArrowRight: "<right>", PrintScreen: "<print_screen>" };
function sxHotkeyOf(e, single) {
  const main = /^Key[A-Z]$/.test(e.code) ? e.code.slice(3).toLowerCase() : /^Digit\d$/.test(e.code) ? e.code.slice(5)
    : /^F\d{1,2}$/.test(e.code) ? "<" + e.code.toLowerCase() + ">" : SX_KEY_CODES[e.code] || "";
  if (!main || single) return main;
  const mods = [e.ctrlKey && "<ctrl>", e.altKey && "<alt>", e.shiftKey && "<shift>", e.metaKey && "<cmd>"].filter(Boolean);
  return [...mods, main].join("+");
}
const sxHotkeyText = (k) => k.split("+").map((p) => {
  const n = p.replace(/^<|>$/g, "").replace(/_/g, " ");
  return IS_MAC && n === "cmd" ? "⌘" : n.length > 1 ? n[0].toUpperCase() + n.slice(1) : n.toUpperCase();
}).join("+");
function sxHotkey(v, section, key, label, single) {
  const box = el("div", "sx-hk");
  let cur = v[section + "." + key] || "";
  const shown = el("span");
  const draw = () => shown.replaceChildren(cur ? sxKeys(sxHotkeyText(cur)) : sxText("span", "sx-line-h", _("Off")));
  const rec = sxText("button", "sx-btn", _("Change"));
  rec.type = "button";
  rec.setAttribute("aria-label", _("Change the key for {name}", { name: label }));
  let listening = false;
  const stop = () => { listening = false; rec.textContent = _("Change"); rec.removeAttribute("aria-pressed"); };
  // focus: Safari doesn't focus a button it clicks, and the keys go to the focused element
  rec.addEventListener("click", () => { rec.focus(); listening = true; rec.textContent = _("Press the keys…"); rec.setAttribute("aria-pressed", "true"); });
  rec.addEventListener("blur", stop);
  rec.addEventListener("keydown", async (e) => {
    if (!listening) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.key === "Escape") { stop(); return; }
    const k = sxHotkeyOf(e, single);
    if (!k) return;  // a modifier on its own: wait for the rest
    stop();
    if (await sxSet(section, key, k, label)) { cur = k; draw(); }
  });
  draw();
  box.append(shown, rec);
  if (single) box.appendChild(sxBtn(_("Turn off"), async () => { if (await sxSet(section, key, "", label)) { cur = ""; draw(); } }, "q"));
  return box;
}
/* Some of a list (KAIROS's sources, the picture makers): a switch for each. The saved list keeps its own order; a choice
   turned on goes to its end. */
function sxSubset(v, section, key, label, choices, into) {
  let cur = [...(v[section + "." + key] || [])];
  let busy = Promise.resolve();  // one save at a time: each list is built on what the one before it saved
  for (const [name, title, help] of choices) {
    const save = async (on) => {
      const next = on ? [...cur.filter((x) => x !== name), name] : cur.filter((x) => x !== name);
      if (!(await sxSet(section, key, next, label))) return false;
      cur = next;
    };
    into.appendChild(sxLine(title, help || "", sxSwitch(cur.includes(name), (on) => (busy = busy.then(() => save(on))))));
  }
}
const sxWhen = (ts) => new Date(ts * 1000).toLocaleString(ALICE_LOCALE, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const sxTok = (n) => (n >= 1e6 ? decimal(n / 1e6, 1) + "M" : n >= 1000 ? Math.round(n / 1000) + "K" : String(n || 0));

/* ================================================================== the window */
function sxNav(tab) {
  const nav = $("#setNav");
  nav.replaceChildren();
  for (const [group, pages] of SX_PAGES) {
    const g = el("div", "sx-nav-g");
    g.appendChild(sxText("div", "sx-nav-h", group));
    for (const [k, label] of pages) {
      const b = sxText("button", "sx-nav-i", label);
      b.type = "button";
      b.dataset.tab = k;
      if (k === tab) b.setAttribute("aria-current", "page");
      b.addEventListener("click", () => { WEB_AT.devices = false; showSettings(k); });
      g.appendChild(b);
    }
    nav.appendChild(g);
  }
  sxFilter();
}
/* The search looks through every page, not just the names in the list (#1146). The first letter typed reads each page
   once, off screen, into SX.index (each setting's page, section, name and sentence); the open page's own lines narrow in
   place, and the lines that match on other pages follow under it, each opening its page at that line. */
const sxFold = (t) => String(t || "").toLocaleLowerCase(ALICE_LOCALE);
async function sxBuildIndex() {
  if (SX.index) return SX.index;
  if (SX.building) return SX.building;
  SX.building = (async () => {
    const out = [];
    SX.indexing = true;
    try {
      for (const [tab, label] of SETTINGS_TABS) {
        if (!SX_DRAW[tab]) continue;
        let page;
        try { page = await SX_DRAW[tab](); } catch { continue; }
        out.push({ tab, label, section: "", title: label, help: "" });
        for (const line of page.querySelectorAll("[data-settings-row]")) {
          const sec = line.closest(".sx-sec");
          const t = line.querySelector(".sx-line-t, .sx-item-t");
          const h = line.querySelector(".sx-line-h, .sx-item-m");
          if (!t || !t.textContent.trim()) continue;
          out.push({ tab, label, section: sec && sec.querySelector(".sx-sec-t") ? sec.querySelector(".sx-sec-t").textContent : "",
            title: t.textContent.trim(), help: h ? h.textContent.trim() : "" });
        }
      }
    } finally {
      SX.indexing = false;
    }
    SX.index = out;
    SX.building = null;
    return out;
  })();
  return SX.building;
}
function sxMatches(q) {
  return (SX.index || []).filter((e) => [e.label, e.section, e.title, e.help].some((x) => sxFold(x).includes(q)));
}
function sxFilter() {
  const q = sxFold(($("#setSearch").value || "").trim());
  const has = (n) => !q || sxFold(n.textContent).includes(q);
  if (q && !SX.index) sxBuildIndex().then(() => { if (sxFold(($("#setSearch").value || "").trim()) === q) sxFilter(); });
  const found = q ? sxMatches(q) : [];
  const pagesFound = new Set(found.map((e) => e.tab));
  for (const g of $("#setNav").children) {
    let any = false;
    for (const b of g.querySelectorAll(".sx-nav-i")) { b.hidden = !!q && !has(b) && !pagesFound.has(b.dataset.tab); any = any || !b.hidden; }
    g.hidden = !any;
  }
  const rows = $("#setRows");
  for (const r of rows.querySelectorAll("[data-settings-row]")) r.hidden = !has(r);
  for (const s of rows.querySelectorAll(".sx-sec")) s.hidden = !!q && !s.querySelector("[data-settings-row]:not([hidden])");
  const old = rows.querySelector(".sx-found");
  if (old) old.remove();
  if (!q) return;
  const elsewhere = found.filter((e) => e.tab !== SX.tab && e.title !== e.label);
  const box = el("section", "sx-sec sx-found");
  const here = rows.querySelector("[data-settings-row]:not([hidden])");
  box.appendChild(sxText("h2", "sx-sec-t", here ? _("On other pages") : _("Found on other pages")));
  if (!SX.index) box.appendChild(sxText("p", "sx-wait", _("Looking through every page…")));
  else if (!elsewhere.length && !here) box.appendChild(sxEmpty(_("Nothing in Settings matches “{q}”.", { q: $("#setSearch").value.trim() })));
  for (const e of elsewhere.slice(0, 40)) {
    const b = el("button", "sx-found-i");
    b.type = "button";
    b.append(sxText("span", "sx-found-t", e.title), sxText("span", "sx-found-p", [e.label, e.section].filter(Boolean).join(" › ")));
    if (e.help) b.appendChild(sxText("span", "sx-found-h", e.help));
    b.addEventListener("click", () => sxOpenAt(e.tab, e.title));
    box.appendChild(b);
  }
  if (elsewhere.length > 40) box.appendChild(sxText("p", "sx-sec-n", _("{n} more: type a few more letters.", { n: elsewhere.length - 40 })));
  if (SX.index && (elsewhere.length || !here)) (rows.querySelector(".sx-page") || rows).appendChild(box);
}
// Open a page at one of its settings: the search is cleared, the line scrolls into view and is marked for a moment.
async function sxOpenAt(tab, title) {
  $("#setSearch").value = "";
  await showSettings(tab);
  const line = [...$("#setRows").querySelectorAll("[data-settings-row]")].find((r) => {
    const t = r.querySelector(".sx-line-t, .sx-item-t");
    return t && t.textContent.trim() === title;
  });
  if (!line) return;
  line.scrollIntoView({ block: "center" });
  line.classList.add("is-found");
  setTimeout(() => line.classList.remove("is-found"), 1600);
  const c = line.querySelector("button, input, select, [tabindex='0']");
  if (c) c.focus({ preventScroll: true });
}

async function showSettings(tab) {
  tab = SX_MOVED[tab] || tab || "general";
  if (SX_PHONE) return sxPhoneOpen(tab);
  if (tab === "memory") { goSection("kasa"); return; }  // the old memory tab: its place is the Memory page
  if (tab === "notes") { if (!$("#setLayer").hidden) closeSettingsWindow(); showKasaNotes(); return; }  // notes are on the Memory page too (#1154)
  if (!SX_DRAW[tab]) tab = "general";
  const seq = ++SX.seq;
  SX.tab = tab;
  const layer = $("#setLayer");
  // opened again while it was still closing: it stays, and counts as just opened
  const wasOpen = !layer.hidden && !layer.classList.contains("is-leaving");
  atStay(layer);
  if (!wasOpen) { SX.shown = ""; SX.index = null; }
  if (!wasOpen) {  // what opens over Settings (below) would cover a window that opens now: it closes first
    if (!$("#overlay").hidden) closeDialog();
    closeMenu();
    closeFind();
    closePalette();
  }
  // the window and the page's place in the list show at once; the page follows when its data has come
  sxNav(tab);
  if (!wasOpen) {
    $("#setRows").replaceChildren(sxText("p", "sx-wait", _("Loading…")));
    $("#setLayer").hidden = false;
    $("#setDlg").focus({ preventScroll: true });
  }
  sxStopPolls();
  const label = SETTINGS_TABS.find(([k]) => k === tab)[1];
  let page;
  try {
    page = await SX_DRAW[tab]();
  } catch (e) {
    page = sxPage(label);
    // in a browser a page that can't be drawn mostly had no answer: no way through to ALICE, or no room for her
    const lost = ALICE_WEB && ((await api("/api/hello")) || {}).error;
    page.appendChild(lost ? sxNote(lost) : sxNote(_("This page could not be opened: {error}", { error: String((e && e.message) || e) }), "bad"));
  }
  if (SX.seq !== seq) return;  // another page was clicked meanwhile: the last click wins
  const rows = $("#setRows");
  rows.replaceChildren(page);
  // a page that wasn't on screen comes in head first and its sections after it; the same page redrawn stays still
  if (SX.shown !== tab) { page.classList.add("at-stagger"); atEnter(page); rows.scrollTop = 0; }
  SX.shown = tab;
  sxFilter();
}
// Draw the open page again where it is (after a change on it), keeping the scroll.
async function sxRedraw() {
  if (SX_PHONE) return sxPhoneRedraw();
  if ($("#setLayer").hidden || !SX.tab) return;
  const rows = $("#setRows"), top = rows.scrollTop;
  await showSettings(SX.tab);
  rows.scrollTop = top;
}
// the window settles away (settings.css, is-leaving) rather than vanishing
function closeSettingsWindow() {
  const layer = $("#setLayer");
  sxStopPolls();
  SX.seq++;
  atLeave(layer, () => { layer.hidden = true; });
}

(() => {
  if (SX_PHONE) return;  // the phone has no window: its pages are in More
  // ✕, Escape and a click on the dimmed page close the window.
  $("#setClose").addEventListener("click", closeSettingsWindow);
  $("#setSearch").addEventListener("input", sxFilter);
  // What is open over the window (a menu, a dialog, the search, the command palette) closes first and leaves the
  // window open.
  const over = () => ["#overlay", "#menu", "#findLayer", "#palette"].some((id) => !$(id).hidden);
  $("#setLayer").addEventListener("mousedown", (e) => { if (!e.target.closest("#setDlg") && !over()) closeSettingsWindow(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#setLayer").hidden && !$("#setLayer").classList.contains("is-leaving") && !over()) { e.stopPropagation(); closeSettingsWindow(); }
  }, true);
})();
