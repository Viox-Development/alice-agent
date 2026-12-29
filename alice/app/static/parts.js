"use strict";

/* Pieces the desktop and the phone draw the same way: an icon button, a lit tile, a line of work in Focus, a scene's
   colour, the day's cards, words fading in as they arrive, and the ring round ALICE's portrait. index.html and m.html
   both load it before their own scripts; parts.css draws it. el(), svg() and _() come from the page's first script. */

// what the tool of the day is, as one line: its title may end with its own full stop
const luToolText = (card) => [card.title, ALICE_WEB && card.go === "phone"
  ? _("The same chats, tasks and files: open this page in the phone's browser, or get the ALICE app there and continue with this account.") : card.body]
  .filter(Boolean).join(/\.$/.test(card.title || "") ? " " : ". ");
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
// The small lit square an icon sits in; k is its colour ([data-k] in atelier.css).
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
// What a state looks like: its icon and its colour. A row's kind is one of these.
const LU_STATE = { needs: ["hand", "orange"], err: ["triangle-alert", "red"], run: ["loader-circle", "blue"], wait: ["clock", "blue"], ready: ["check", "green"],
  idle: ["clock", "gray"], off: ["circle-pause", "gray"], done: ["check", "gray"], idea: ["lightbulb", "violet"], timed: ["calendar-clock", "blue"] };
// The line under a row. Its lot already says the state and the end of the row the time, so a task says only what is new:
// what it asks or why it stopped, otherwise what ALICE last did.
function luSays(r) {
  const w = r.work;
  if (!w || r.done) return [r.meta[0], r.meta[1]].filter(Boolean).join(" · ");
  const last = (w.activity && w.activity.text) || w.summary || "";
  const own = w.reason && !(w.outcome === "needs_user" && last) ? w.reason : "";
  return own || last || r.meta[1] || r.meta[0];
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
// A scene is a chat with a name, a purpose and a colour (the core keeps them with the chat, as a "channel", and puts the
// purpose in its prompt). It is listed under Scenes, not under Sessions, and opens with its own head line.
// The keys are what is stored; the values its colour here ([data-k]) and that colour's name.
// A scene's colour: the name it is stored under, the ink it is drawn in, what it is called.
const LU_TINTS = {
  heather: ["violet", _("Violet")], cornflower: ["blue", _("Blue")], mineral: ["aqua", _("Turquoise")], cactus: ["green", _("Green")],
  ochre: ["yellow", _("Yellow")], jade: ["peach", _("Peach")], clay: ["orange", _("Orange")], clover: ["red", _("Red")],
  rose: ["pink", _("Pink")], plum: ["gray", _("Gray")],
};
function luSceneTile(tint) { return luTile("clapperboard", (LU_TINTS[tint] || LU_TINTS.heather)[0]); }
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
function luFace(state, says) {
  const f = $("#face");
  f.dataset.state = state;
  $("#faceSays").textContent = says || "";
}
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
    const b = el("button", primary ? "lu-btn is-main" : "lu-btn", label);
    b.addEventListener("click", () => { row.querySelectorAll("button").forEach((x) => { x.disabled = true; }); fn(b); });
    row.appendChild(b);
  });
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
function luWhen(ts) {
  const d = new Date((ts > 1e12 ? ts : ts * 1000));
  if (isNaN(d)) return String(ts);
  const today = new Date();
  const day = d.toDateString() === today.toDateString() ? _("today")
    : d.toDateString() === new Date(today.getTime() + 864e5).toDateString() ? _("tomorrow") : d.toLocaleDateString(ALICE_LOCALE);
  return day + " " + d.toLocaleTimeString(ALICE_LOCALE, { hour: "2-digit", minute: "2-digit" });
}

// Name shown in the menu and on the button: claude-opus-5-5 -> Opus 5.5, gpt-6.1-terra -> GPT-6.1 Terra, kimi-k3.1-pro -> Kimi K3.1 Pro
function prettyModel(ref) {
  if (!ref) return _("no model");
  const id = (ref.includes(":") ? ref.split(":").slice(1).join(":") : ref).split("/").pop().replace(/:free$/, "") || ref;
  if (!/^[a-z]/.test(id)) return id;
  const parts = [];
  for (const w of id.split("-").filter(Boolean)) {
    const last = parts[parts.length - 1];
    if (/^\d{1,2}$/.test(w) && last && /^\d{1,2}$/.test(last)) parts[parts.length - 1] = last + "." + w;
    else parts.push(w);
  }
  if (parts[0] === "claude" && parts.length > 1) parts.shift();
  const up = { gpt: "GPT", glm: "GLM", oss: "OSS", vl: "VL" };
  const named = parts.map((w) => up[w] || w[0].toUpperCase() + w.slice(1));
  return named[0] === "GPT" && named.length > 1 ? "GPT-" + named.slice(1).join(" ") : named.join(" ");
}

/* ------------------------------------------------------------------ reporting an answer (alice/account/reports.py)
   Google Play asks for this of an app that shows what a model wrote. Nothing leaves by itself: the box shows what will be
   sent, and only its Send button sends it. A sheet on the phone, a dialog on the computer. */
const REPORT_FLAG = '<path d="M5 21V4M5 4h13l-3 4 3 4H5"/>';
const REPORT_MOST = 16000;  // characters of the answer that go (reports.MAX_ANSWER)
function reportForm(box, text, close) {
  const answer = String(text || "").slice(0, REPORT_MOST);
  const reasons = [["offensive", _("Offensive")], ["sexual", _("Sexual")], ["dangerous", _("Dangerous")],
    ["wrong", _("Wrong")], ["other", _("Something else")]];
  const why = el("fieldset", "rp-why");
  why.appendChild(el("legend", "", _("Why?")));
  for (const [value, label] of reasons) {
    const line = el("label", "rp-line"), radio = el("input");
    radio.type = "radio";
    radio.name = "rp-reason";
    radio.value = value;
    line.append(radio, el("span", "", label));
    why.appendChild(line);
  }
  const noteLabel = el("label", "rp-note"), note = el("textarea", "at-field");
  note.rows = 2;
  note.maxLength = 1000;
  noteLabel.append(el("span", "", _("Note (optional)")), note);
  const withLine = el("label", "rp-line"), withText = el("input");
  withText.type = "checkbox";
  withText.checked = true;
  withLine.append(withText, el("span", "", _("Send the answer's text too")));
  const preview = el("div", "rp-preview");
  preview.tabIndex = 0;
  preview.setAttribute("role", "group");
  preview.setAttribute("aria-label", _("This will be sent"));
  const status = el("p", "at-note");
  status.setAttribute("role", "status");
  const cancel = el("button", "at-btn", _("Cancel")), send = el("button", "at-btn is-p", _("Send report"));
  cancel.type = send.type = "button";
  cancel.addEventListener("click", close);
  const picked = () => why.querySelector("input:checked");
  let sending = false;
  const draw = () => {
    const rows = [[_("Reason"), picked() ? picked().parentElement.textContent : "—"]];
    if (note.value.trim()) rows.push([_("Note"), note.value.trim()]);
    rows.push([_("Answer text"), withText.checked ? answer : _("not sent")]);
    preview.replaceChildren(...rows.map(([name, value]) => {
      const p = el("p");
      p.append(el("b", "", name + ": "), el("span", "", value));
      return p;
    }));
    send.disabled = sending || !picked();
  };
  for (const n of [why, note, withText]) n.addEventListener(n === note ? "input" : "change", draw);
  send.addEventListener("click", async () => {
    send.disabled = sending = true;
    status.textContent = _("Sending…");
    const r = await api("/api/report", { reason: picked().value, note: note.value.trim(), answer: withText.checked ? answer : "" });
    if (r && r.ok && r.sent) { close(); toast(_("Report sent. Thank you.")); return; }
    if (r && r.ok && r.saved) {
      status.textContent = _("It wasn't sent to anyone: there is no account server that takes reports. It is only saved on the computer, in {path}.", { path: r.saved });
      cancel.textContent = _("Close");
      send.hidden = true;
      return;
    }
    status.textContent = r && r.error ? r.error : _("The report wasn't sent.");
    send.disabled = sending = false;
  });
  const acts = el("div", "rp-acts");
  acts.append(cancel, send);
  box.append(el("h3", "", _("Report this answer")), why, noteLabel, withLine,
    el("p", "at-note", _("This will be sent, with your account and the time, to whoever runs your account server:")),
    preview, status, acts);
  draw();
}
function reportAnswer(text) {
  if (typeof openSheet === "function") {  // the phone: its own sheet, which Back knows
    openSheet((c) => { c.classList.add("is-kept", "rp-box"); reportForm(c, text, () => closeSheet(null)); });
    return;
  }
  const dialog = el("dialog", "rp-box rp-dialog");
  dialog.setAttribute("aria-label", _("Report this answer"));
  // Escape closes this box only, not also what the page does with it
  dialog.addEventListener("keydown", (e) => { if (e.key === "Escape") e.stopPropagation(); });
  dialog.addEventListener("close", () => dialog.remove());
  reportForm(dialog, text, () => dialog.close());
  document.body.appendChild(dialog);
  dialog.showModal();
}

/* ------------------------------------------------------------------ the pictures of a message of an opened chat
   The history says which message has some left (app/chat_pictures.py); each is fetched with the key, as data. lost()
   puts the "1 picture" line back when one can't be had. */
function luPictures(sid, pictures, lost) {
  const box = el("div", "thumbs");
  for (let n = 0; n < pictures.n; n++) {
    const img = el("img");
    img.alt = _("Picture you sent");
    if (typeof showImage === "function") {  // the computer opens it large
      const open = () => { if (img.src) showImage(img.src); };
      img.tabIndex = 0;
      img.setAttribute("role", "button");
      img.addEventListener("click", open);
      img.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
    }
    box.appendChild(img);
    api(`/api/picture?sid=${encodeURIComponent(sid || "")}&at=${pictures.at}&n=${n}`).then((r) => {
      if (r && r.ok && r.url) { img.src = r.url; return; }
      img.remove();
      lost();
    });
  }
  return box;
}
const luPictureCount = (n) => el("small", "lu-mine-pics", n === 1 ? _("1 picture") : _("{n} pictures", { n }));
