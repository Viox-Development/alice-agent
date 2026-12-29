"use strict";
/* Files attached to a chat message, shared by the desktop page (ui.js), the phone page (m.js), the quick bar (quick.js)
   and ALICE Live's bar (live.js). Any kind of file can be attached (#1722):
   - an image the browser can show goes its own way (scaled to PNG/JPEG) and the model sees it;
   - a small text or source file is read here and goes with the message: {name, text};
   - everything else goes up first, in pieces (/api/upload), and the message names it by its id: {id, name}. ALICE reads
     what is inside on the computer (alice/app/attachments.py).
   Windows often gives text files an empty or odd MIME type, so the extension decides as well. */

const ATTACH_TEXT_EXT = new Set([
  "txt", "text", "md", "markdown", "rst", "adoc", "org", "tex", "log", "csv", "tsv", "json", "jsonl", "ndjson",
  "yaml", "yml", "toml", "ini", "cfg", "conf", "env", "properties", "xml", "svg", "html", "htm", "css", "scss",
  "sass", "less", "js", "mjs", "cjs", "jsx", "ts", "tsx", "vue", "svelte", "py", "pyi", "ipynb", "rb", "php", "pl",
  "lua", "r", "jl", "go", "rs", "c", "h", "cc", "cpp", "cxx", "hpp", "hh", "cs", "java", "kt", "kts", "scala",
  "groovy", "gradle", "swift", "m", "mm", "dart", "sh", "bash", "zsh", "fish", "ps1", "psm1", "bat", "cmd", "sql",
  "graphql", "proto", "dockerfile", "makefile", "cmake", "diff", "patch", "srt", "vtt", "lst", "nfo", "gitignore",
]);
// On the web (mode.js, which the quick bar's window does without) the files go to ALICE on the server.
const ATTACH_WEB = typeof ALICE_WEB !== "undefined" && ALICE_WEB;
// Extensionless files known by name (Makefile, Dockerfile, LICENSE...).
const ATTACH_TEXT_NAMES = new Set(["makefile", "dockerfile", "license", "readme", "changelog", "procfile", "gemfile"]);
const ATTACH_TEXT_MIME = /^(text\/|application\/(json|ld\+json|xml|x-yaml|yaml|toml|x-sh|x-python|javascript|x-javascript|sql|x-ndjson))/;
// Same limits as the server (alice/app/attachments.py): checked here so the user hears at once, not after the upload.
const ATTACH_TEXT_MAX = 200000;
const ATTACH_MAX = 512000000;
const ATTACH_FILES_MAX = 20;
const ATTACH_IMAGES_MAX = 6;
// One piece: with base64 twice over it still fits an envelope of the ALICE account (4 MB), the narrowest way to the PC.
const ATTACH_PIECE = 700000;  // through the ALICE account it is wrapped twice, and an envelope there takes about 840 KB
const ATTACH_TRIES = 5;
// A cloud chat (#1725): the account's server takes smaller files and pieces, and fewer pictures (alice/account/cloud_app.py).
const ATTACH_CLOUD_MAX = 100000000;
const ATTACH_CLOUD_PIECE = 700000;
const ATTACH_CLOUD_IMAGES = 4;
// Pictures no browser here shows; the computer reads some of them (TIFF) and keeps the others as files.
const ATTACH_NO_SHOW = /^image\/(hei[cf]|tiff?|x-|vnd)/;

function attachExt(name) {
  const base = String(name || "").split(/[\\/]/).pop().toLowerCase();
  const dot = base.lastIndexOf(".");
  return dot < 0 ? base : base.slice(dot + 1);
}
function attachIsImage(file) {
  const type = String((file && file.type) || "");
  return type.startsWith("image/") && !ATTACH_NO_SHOW.test(type);
}
function attachIsText(file) {
  if (!file) return false;
  const base = String(file.name || "").split(/[\\/]/).pop().toLowerCase();
  return ATTACH_TEXT_MIME.test(String(file.type || "")) || ATTACH_TEXT_EXT.has(attachExt(base)) || ATTACH_TEXT_NAMES.has(base);
}
function attachSize(n) {
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1000 && i < units.length - 1) { n /= 1000; i++; }
  return (i && n < 10 ? n.toFixed(1) : String(Math.round(n))) + " " + units[i];
}
// A small text file's text, or null: too large, not UTF-8 (an old Turkish .txt or .csv) or not text at all. Those go up
// as they are, and the computer finds out what they are.
async function attachReadText(file) {
  if (!attachIsText(file) || file.size > ATTACH_TEXT_MAX) return null;
  const text = await file.text();
  return text.includes("\u0000") || text.includes("\ufffd") ? null : text;
}

// Where the open chat's files go: "cloud", the ALICE account's server, or "pc".
function attachHome() {
  if (typeof AliceBackend !== "undefined") return AliceBackend.kind === "cloud" ? "cloud" : "pc";
  const project = typeof S !== "undefined" && S.proj;  // a project is the PC's, also when a cloud chat is open behind it
  return typeof isCloud === "function" && isCloud() && !project ? "cloud" : "pc";
}

// A picture as every provider takes it: PNG, base64, at most 1600 px. other(): the browser can't show it after all.
function attachPicture(file, ok, other) {
  const reader = new FileReader();
  reader.onload = () => {
    const img = new Image();
    img.onload = () => {
      const scale = Math.min(1, 1600 / Math.max(img.width, img.height));
      const c = document.createElement("canvas");
      c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      ok(c.toDataURL("image/png").split(",")[1]);
    };
    img.onerror = () => other && other();
    img.src = reader.result;
  };
  reader.onerror = () => other && other();
  reader.readAsDataURL(file);
}

/* ---- the upload */
function attachB64(blob) {
  return new Promise((ok, no) => {
    const r = new FileReader();
    r.onload = () => ok(String(r.result).split(",")[1] || "");
    r.onerror = () => no(r.error || new Error("read"));
    r.readAsDataURL(blob);
  });
}
// {status, body}: the phone goes through its backend (the PC at home, or the way to it from outside), a page of the
// computer straight to it. status 0: no way through just now.
async function attachPost(body, home) {
  const path = home === "cloud" && typeof AliceBackend === "undefined" ? "/api/cloud/upload" : "/api/upload";
  const phone = typeof AliceBackend !== "undefined";
  const headers = { "Content-Type": "application/json" };
  if (phone) headers["X-Alice-Client"] = "phone"; else headers["X-Alice-Token"] = TOKEN;
  let r;
  try {
    const opts = { method: "POST", headers, body: JSON.stringify(body) };
    r = await (phone ? AliceBackend.fetch(path, opts) : fetch(typeof aliceAt === "function" ? aliceAt(path) : path, opts));
    if (ATTACH_WEB && !phone) aliceSignedOut(r.status);
  } catch (e) { return { status: 0, body: {} }; }
  let j = {};
  try { j = await r.json(); } catch (e) { /* an answer that isn't ALICE's own */ }
  return { status: r.status, body: j && typeof j === "object" ? j : {} };
}
async function attachUpload(f, file, wait) {
  const home = f.home, cloud = home === "cloud", piece = cloud ? ATTACH_CLOUD_PIECE : ATTACH_PIECE, most = cloud ? ATTACH_CLOUD_MAX : ATTACH_MAX;
  if (file.size > most) throw new Error(_("{name} is too large to attach (at most {mb} MB)", { name: f.name, mb: most / 1000000 }));
  let at = 0, tries = 0, id;
  for (;;) {
    let data;
    try { data = await attachB64(file.slice(at, at + piece)); } catch (e) {
      throw new Error(_("{name} could not be read. A folder can't be attached, but a zip of it can.", { name: f.name }));
    }
    const { status, body } = await attachPost(id ? { id, offset: at, data } : { name: f.name, size: file.size, data }, home);
    if (body.id) id = body.id;
    if (f.gone) { if (id) attachPost({ id, cancel: true }, home); return; }
    if (status === 200 && body.ok) {
      at = body.got;
      tries = 0;
      f.sent = at;
      if (f.draw) f.draw();
      if (body.done) { f.id = id; return; }
      continue;
    }
    if (typeof body.got === "number" && ++tries < ATTACH_TRIES) { at = body.got; continue; }  // a piece's answer was lost
    const down = status === 0 || status === 502 || status === 503 || status === 504;
    if (down && ++tries < ATTACH_TRIES) { await wait(500 * 2 ** tries); continue; }
    if (cloud && status === 404 && body.code === "not_found") throw new Error(_("The cloud has to be updated before it can take files"));
    throw new Error(body.error || (ATTACH_WEB ? _("{name} could not be sent to ALICE", { name: f.name }) : status === 404 ? _("Update ALICE on the computer to attach this kind of file")
      : _("{name} could not be sent to the computer", { name: f.name })));
  }
}

/* Sort picked, dropped or pasted files. to: {image(file, other), add(f), drop(f), fail(message)} and, for a message that
   doesn't go to the open chat, home(): where its files go. have: {files, images}
   already there. image() calls other() when the browser can't show the picture after all: it then goes as a file. A
   file shows at once and fills up while it goes; one that fails is dropped with a message. Nothing goes without a word. */
async function attachFiles(files, to, have) {
  let n = (have && have.files) || 0, pics = (have && have.images) || 0;
  const homeOf = to.home || attachHome;
  const wait = to.wait || ((ms) => new Promise((r) => setTimeout(r, ms)));
  const asFile = async (file) => {
    const name = String(file.name || "file");
    if (n >= ATTACH_FILES_MAX) return to.fail(_("at most {n} files can be attached to one message", { n: ATTACH_FILES_MAX }));
    const home = homeOf(), most = home === "cloud" ? ATTACH_CLOUD_MAX : ATTACH_MAX;
    if (file.size > most) return to.fail(_("{name} is too large to attach (at most {mb} MB)", { name, mb: most / 1000000 }));
    n++;
    const f = { name, size: file.size, sent: 0, home };
    f.go = () => {  // up to where the open chat's files go; again when that has changed (attachRehome)
      Object.assign(f, { home: homeOf(), sent: 0, id: undefined });
      delete f.text;
      f.up = attachUpload(f, file, wait).then(() => { f.up = null; if (f.draw) f.draw(); }, (e) => {
        f.up = null; f.failed = true; n--;
        to.drop(f);
        if (!f.gone) to.fail(e.message || String(e));
      });
      if (f.draw) f.draw();
    };
    let text = null;
    try { text = home === "cloud" ? null : await attachReadText(file); } catch (e) { /* not readable: the upload says so */ }
    if (text !== null) f.text = text; else f.go();
    to.add(f);
  };
  const most = homeOf() === "cloud" ? ATTACH_CLOUD_IMAGES : ATTACH_IMAGES_MAX;
  for (const file of Array.from(files || [])) {
    if (attachIsImage(file) && pics < most) { pics++; to.image(file, () => asFile(file)); } else await asFile(file);
  }
}
// The files of a drop or a paste. A dropped folder has no bytes of its own: it is named instead of attached empty.
function attachDropped(data, fail) {
  const out = [];
  for (const it of Array.from((data && data.items) || [])) {
    if (it.kind !== "file") continue;
    const entry = it.webkitGetAsEntry && it.webkitGetAsEntry();
    if (entry && entry.isDirectory) {
      fail(_("{name} could not be read. A folder can't be attached, but a zip of it can.", { name: entry.name }));
      continue;
    }
    const f = it.getAsFile();
    if (f) out.push(f);
  }
  return data && data.items && data.items.length ? out : Array.from((data && data.files) || []);
}
// The composer's files belong to the chat they are sent in, not the one they were attached in: from the PC's to the
// cloud's or back they go up again.
function attachRehome(list) {
  const home = attachHome();
  for (const f of list) {
    if (!f.go || f.home === home || f.failed) continue;
    const old = f.id, was = f.home;
    if (f.up) f.up.then(() => { if (f.home !== attachHome() && !f.failed) f.go(); }); else f.go();
    if (old) attachPost({ id: old, cancel: true }, was);
  }
}
const attachBusy = (list) => list.some((f) => f.up);
// Waits for the uploads. False when one of them failed: what was to be sent is not all there.
async function attachSettled(list) {
  const all = list.slice();
  while (all.some((f) => f.up)) await Promise.all(all.map((f) => f.up));  // one may go up again (attachRehome)
  return !all.some((f) => f.failed);
}
const attachPayload = (list) => list.map((f) => (f.text !== undefined ? { name: f.name, text: f.text } : { id: f.id, name: f.name }));
function attachForget(f) {
  f.gone = true;
  if (f.id) attachPost({ id: f.id, cancel: true }, f.home);
}

/* ---- how one looks above the message box (.at-file, atelier.css) */
const ATTACH_TINTS = [
  [/^pdf$/, "red"], [/^(docx?|docm|odt|rtf|epub|pages)$/, "blue"], [/^(xls[xmb]?|ods|csv|tsv|numbers)$/, "green"],
  [/^(pptx?|pptm|ppsx|odp|key)$/, "orange"], [/^(zip|rar|7z|tar|gz|tgz|bz2|xz|zst)$/, "yellow"],
  [/^(mp3|m4a|wav|ogg|opus|flac|aac|wma)$/, "pink"], [/^(mp4|mov|mkv|avi|webm|m4v|wmv)$/, "violet"],
];
function attachChip(f, remove) {
  const ext = attachExt(f.name), known = String(f.name).includes(".") && /^[a-z0-9]{1,5}$/.test(ext);
  const a = el("div", "at-file");
  a.title = f.name;
  a.dataset.tint = (ATTACH_TINTS.find(([re]) => re.test(ext)) || [0, "gray"])[1];
  const t = el("span", "at-file-t"), sub = el("small"), bar = el("i", "at-file-p");
  t.append(el("b", "", f.name), sub);
  const x = el("button", "at-file-x");
  x.type = "button";
  x.title = _("Remove");
  x.setAttribute("aria-label", _("Remove {name}", { name: f.name }));
  x.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  x.addEventListener("click", () => { attachForget(f); remove(); });
  const kind = el("span", "at-file-k", f.image ? "" : known ? ext.toUpperCase() : "?");
  if (f.image) {  // a picture that has no other place on the page (live.js)
    const pic = el("img");
    pic.alt = "";
    pic.src = "data:image/png;base64," + f.image;
    kind.append(pic);
  }
  a.append(kind, t, x, bar);
  f.draw = () => {
    const part = f.up ? Math.min(99, Math.floor(100 * f.sent / Math.max(1, f.size))) : 100;
    sub.textContent = f.up ? part + "% · " + attachSize(f.size) : attachSize(f.size);
    bar.style.width = part + "%";
    a.classList.toggle("is-up", !!f.up);
  };
  f.draw();
  return a;
}
