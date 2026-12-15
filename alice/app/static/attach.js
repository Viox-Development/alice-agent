"use strict";
/* Files attached to a chat message, shared by the desktop page (ui.js) and the phone page (m.js). Images go their own
   way (scaled to PNG/JPEG); text and source files are read here as text and sent as files: [{name, text}]. Windows
   often gives these files an empty or odd MIME type, so the extension decides as well. */

const ATTACH_TEXT_EXT = new Set([
  "txt", "text", "md", "markdown", "rst", "adoc", "org", "tex", "log", "csv", "tsv", "json", "jsonl", "ndjson",
  "yaml", "yml", "toml", "ini", "cfg", "conf", "env", "properties", "xml", "svg", "html", "htm", "css", "scss",
  "sass", "less", "js", "mjs", "cjs", "jsx", "ts", "tsx", "vue", "svelte", "py", "pyi", "ipynb", "rb", "php", "pl",
  "lua", "r", "jl", "go", "rs", "c", "h", "cc", "cpp", "cxx", "hpp", "hh", "cs", "java", "kt", "kts", "scala",
  "groovy", "gradle", "swift", "m", "mm", "dart", "sh", "bash", "zsh", "fish", "ps1", "psm1", "bat", "cmd", "sql",
  "graphql", "proto", "dockerfile", "makefile", "cmake", "diff", "patch", "srt", "vtt", "lst", "nfo", "gitignore",
]);
// Extensionless files known by name (Makefile, Dockerfile, LICENSE...).
const ATTACH_TEXT_NAMES = new Set(["makefile", "dockerfile", "license", "readme", "changelog", "procfile", "gemfile"]);
const ATTACH_TEXT_MIME = /^(text\/|application\/(json|ld\+json|xml|x-yaml|yaml|toml|x-sh|x-python|javascript|x-javascript|sql|x-ndjson))/;
// Same limits as the server (alice/app/attachments.py): checked here so the user hears at once, not after the upload.
const ATTACH_TEXT_MAX = 200000;
const ATTACH_FILES_MAX = 5;

function attachExt(name) {
  const base = String(name || "").split(/[\\/]/).pop().toLowerCase();
  const dot = base.lastIndexOf(".");
  return dot < 0 ? base : base.slice(dot + 1);
}
function attachIsImage(file) { return !!file && String(file.type || "").startsWith("image/"); }
function attachIsText(file) {
  if (!file) return false;
  const base = String(file.name || "").split(/[\\/]/).pop().toLowerCase();
  return ATTACH_TEXT_MIME.test(String(file.type || "")) || ATTACH_TEXT_EXT.has(attachExt(base)) || ATTACH_TEXT_NAMES.has(base);
}
// The file as {name, text}; a rejected file throws an Error whose message is for the user.
async function attachReadText(file) {
  const name = String(file.name || "file.txt");
  if (!attachIsText(file)) throw new Error(_("{name}: this kind of file can't be attached; images and text files can", { name }));
  if (file.size > ATTACH_TEXT_MAX) throw new Error(_("{name} is too large to attach (at most {kb} KB)", { name, kb: ATTACH_TEXT_MAX / 1000 }));
  const text = await file.text();
  if (text.includes("\u0000")) throw new Error(_("{name} is not a text file", { name }));
  return { name, text };
}
// Sort picked or dropped files: images to addImage, text files read and handed to addText, the rest as one message
// each to fail. Nothing is dropped without a word.
async function attachFiles(files, addImage, addText, fail, haveTexts) {
  let n = haveTexts || 0;
  for (const f of Array.from(files || [])) {
    if (attachIsImage(f)) { addImage(f); continue; }
    if (attachIsText(f) && n >= ATTACH_FILES_MAX) { fail(_("at most {n} files can be attached to one message", { n: ATTACH_FILES_MAX })); continue; }
    try { addText(await attachReadText(f)); n++; } catch (e) { fail(e.message || String(e)); }
  }
}
