"use strict";
/* The phone's Create screen (the capsule's third tab), on top of dm.js. One focused box asks ALICE to make something,
   a row of kinds starts it from a shape (a document, a page, a sheet...), and below them the files ALICE made, which
   you can sort, filter, search and see as a list or a grid.

   The screen is built once and then only its list is redrawn: the core sends "work" and "busy" events all the time,
   and redrawing the whole screen on each one wiped the text being typed in the box, jumped the list to the top and
   downloaded every picture again. Pictures are fetched when they scroll into view and kept for the next drawing. */

/* pure:start (tests run this part in node) */
const DMC_KINDS = {
  doc: { label: () => _("Document"), ask: () => _("Make a document"), hint: () => _("A report, a letter or notes, ready to share"), tint: "blue" },
  site: { label: () => _("Web page"), ask: () => _("Make a web page"), hint: () => _("One page that opens in any browser"), tint: "orange" },
  sheet: { label: () => _("Spreadsheets"), ask: () => _("Make a spreadsheet"), hint: () => _("Rows and sums, ready for Excel"), tint: "aqua" },
  deck: { label: () => _("Presentation"), ask: () => _("Make a presentation"), hint: () => _("Slides that tell one story"), tint: "yellow" },
  data: { label: () => _("Data"), ask: () => _("Make a data analysis"), hint: () => _("Charts and findings from your numbers"), tint: "violet" },
  design: { label: () => _("Design"), ask: () => _("Make a design"), hint: () => _("A poster, a logo or a mockup"), tint: "pink" },
};
// a file's type, for its tile, its line and the type filter; the first match wins
// [key, name pattern, the filter's label, tint, one file's label]
const DMC_TYPES = [
  ["image", /\.(png|jpe?g|gif|webp|bmp|svg|avif)$/i, () => _("Images"), "green", () => _("Image")],
  ["pdf", /\.pdf$/i, () => "PDF", "red", () => "PDF"],
  ["page", /\.(html?|xhtml)$/i, () => _("Web page"), "orange", () => _("Web page")],
  ["sheet", /\.(xlsx?|csv|tsv|ods)$/i, () => _("Spreadsheets"), "aqua", () => _("Spreadsheet")],
  ["deck", /\.(pptx?|odp|key)$/i, () => _("Presentation"), "yellow", () => _("Presentation")],
  ["doc", /\.(docx?|odt|rtf|md|markdown|txt)$/i, () => _("Documents"), "blue", () => _("Document")],
  ["media", /\.(mp3|wav|ogg|flac|m4a|mp4|mkv|webm|mov)$/i, () => _("Media"), "pink", () => _("Media")],
  ["archive", /\.(zip|7z|rar|tar|gz|tgz)$/i, () => _("Compressed file"), "gray", () => _("Compressed file")],
];
function dmcType(name) {
  for (const [key, rx] of DMC_TYPES) if (rx.test(name || "")) return key;
  return "other";
}
function dmcTypeLabel(key) {
  const t = DMC_TYPES.find((x) => x[0] === key);
  return t ? t[2]() : _("Other");
}
function dmcFileLabel(key) {
  const t = DMC_TYPES.find((x) => x[0] === key);
  return t ? t[4]() : _("File");
}
function dmcTint(key) {
  const t = DMC_TYPES.find((x) => x[0] === key);
  return t ? t[3] : "gray";
}
function dmcExt(name) {
  const i = String(name || "").lastIndexOf(".");
  return i > 0 ? name.slice(i + 1, i + 5).toUpperCase() : "";
}
// the rows the list shows: filtered by type and by the search words, then sorted
function dmcView(rows, opts) {
  const o = opts || {};
  const words = String(o.q || "").toLowerCase().split(/\s+/).filter(Boolean);
  let out = (rows || []).filter((r) => (!o.type || o.type === "all" || dmcType(r.name) === o.type)
    && words.every((w) => String(r.name || "").toLowerCase().includes(w)));
  if (o.sort === "name") out = out.slice().sort((a, b) => String(a.name).localeCompare(String(b.name), undefined, { numeric: true, sensitivity: "base" }));
  else if (o.sort === "size") out = out.slice().sort((a, b) => (b.size || 0) - (a.size || 0));
  else out = out.slice().sort((a, b) => (b.ts || 0) - (a.ts || 0));
  return out;
}
// the types the filter offers: only the ones there are files of, in DMC_TYPES order
function dmcTypesIn(rows) {
  const have = new Set((rows || []).map((r) => dmcType(r.name)));
  return [...DMC_TYPES.map((t) => t[0]), "other"].filter((k) => have.has(k));
}
/* pure:end */

const DMC = {
  kind: "", draft: "", busy: false, q: "", searching: false, listKey: "",
  sort: "recent", type: "all", view: "list",
  thumbs: new Map(), // "path|ts|size" -> Promise of an object URL
  io: null,
};
try {
  const saved = JSON.parse(localStorage.getItem("alice-create-view") || "{}");
  if (["recent", "name", "size"].includes(saved.sort)) DMC.sort = saved.sort;
  if (["list", "grid"].includes(saved.view)) DMC.view = saved.view;
} catch (e) { /* private window or an old value */ }
function dmcSave() {
  try { localStorage.setItem("alice-create-view", JSON.stringify({ sort: DMC.sort, view: DMC.view })); } catch (e) { /* private window */ }
}

const DMC_IC = {
  up: CDS_ICONS["arrow-up"], x: CDS_ICONS.x, search: CDS_ICONS.search, down: CDS_ICONS["chevron-down"],
  more: '<circle cx="12" cy="5" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="12" cy="19" r="1.2"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  list: '<rect x="4" y="5" width="5" height="5" rx="1.2"/><rect x="4" y="14" width="5" height="5" rx="1.2"/><path d="M12 7.5h8M12 16.5h8"/>',
  doc: CDS_ICONS.file, site: CDS_ICONS.globe, sheet: CDS_ICONS.table, deck: CDS_ICONS.presentation,
  data: CDS_ICONS["chart-line"], design: CDS_ICONS.palette, dl: CDS_ICONS["arrow-down"],
};
function dmcSvg(name, cls) { return svg(DMC_IC[name] || "", cls || "dmc-i"); }

// what each kind's card and the box's picture draw: a few shapes, so they animate cheaply
function dmcArt(kind) {
  const a = el("div", "dmc-art");
  a.setAttribute("aria-hidden", "true");
  a.dataset.kind = kind || "any";
  const sheet = el("div", "dmc-art-sheet");
  const n = kind === "sheet" ? 4 : kind === "data" || kind === "design" ? 0 : 5;
  for (let i = 0; i < n; i++) { const l = el("i"); l.style.setProperty("--i", i); sheet.appendChild(l); }
  if (kind === "data") for (let i = 0; i < 5; i++) { const b = el("b"); b.style.setProperty("--i", i); sheet.appendChild(b); }
  if (kind === "design") sheet.append(el("u"), el("s"));
  a.appendChild(sheet);
  return a;
}

/* ================================================================== the screen */
DM.created = null;
async function dmLoadCreated() {
  const r = await api("/api/created");
  if (!Array.isArray(r)) return DM.created;
  DM.created = r;
  if (S.tab === "proj" && !STACK.proj.length) dmcDrawList();
  return DM.created;
}
// eslint-disable-next-line no-func-assign
renderProjects = function () {
  if (STACK.proj.length) return;
  const v = $("#v-proj");
  // built already: only the list may have changed (the box keeps what is being typed)
  if (v.querySelector(":scope > .dmc")) { dmcDrawList(); if (!DM.created) dmLoadCreated(); return; }
  v.replaceChildren();
  const root = el("div", "dmc");
  v.appendChild(root);
  dmHead(root, _("Create"));
  const body = el("div", "scroll dm-scroll dmc-scroll");
  root.appendChild(body);
  body.append(dmcHero(), dmcKinds(), dmcBar());
  const list = el("div", "dmc-list");
  list.id = "dmcList";
  list.setAttribute("aria-live", "polite");
  body.appendChild(list);
  DMC.listKey = "";
  dmcDrawList();
  dmLoadCreated();
};
// eslint-disable-next-line no-func-assign
drawProjects = function () {
  if (S.tab === "proj" && !STACK.proj.length) renderProjects();
  if (S.tab === "bell" && !STACK.bell.length) renderBell();
};

/* ------------------------------------------------------------------ the box */
function dmcHero() {
  const hero = el("section", "dmc-hero");
  hero.id = "dmcHero";
  hero.dataset.kind = DMC.kind || "any";
  hero.appendChild(dmcArt(DMC.kind));
  hero.appendChild(el("h3", "dmc-hero-t", _("What shall ALICE make?")));
  const box = el("div", "dmc-box");
  const pill = el("span", "dmc-pill");
  pill.id = "dmcPill";
  const pillX = el("button", "dmc-pill-x");
  pillX.setAttribute("aria-label", _("Remove the kind"));
  pillX.appendChild(dmcSvg("x"));
  pillX.addEventListener("click", () => { haptic(); dmcKind(""); $("#dmcInput").focus(); });
  pill.append(el("span", "dmc-pill-ic"), el("span", "dmc-pill-t"), pillX);
  const inp = el("textarea", "dmc-input");
  inp.id = "dmcInput";
  inp.rows = 1;
  inp.value = DMC.draft;
  inp.placeholder = _("A document, a web page, a spreadsheet…");
  inp.setAttribute("aria-label", _("What shall ALICE make?"));
  const go = el("button", "dmc-go");
  go.id = "dmcGo";
  go.setAttribute("aria-label", _("Make it"));
  go.title = _("Make it");
  go.appendChild(dmcSvg("up"));
  const grow = () => { inp.style.height = "auto"; inp.style.height = Math.min(inp.scrollHeight, 132) + "px"; };
  inp.addEventListener("input", () => { DMC.draft = inp.value; grow(); dmcSync(); });
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(pointer: fine)").matches) { e.preventDefault(); dmcGo(); }
    else if (e.key === "Backspace" && !inp.value && DMC.kind) dmcKind("");
  });
  go.addEventListener("click", () => { haptic(); dmcGo(); });
  box.append(pill, inp, go);
  hero.appendChild(box);
  setTimeout(grow, 0);
  setTimeout(() => { dmcKind(DMC.kind, true); dmcSync(); }, 0);
  return hero;
}
function dmcSync() {
  const go = $("#dmcGo"), inp = $("#dmcInput");
  if (!go || !inp) return;
  const ready = !DMC.busy && !!(inp.value.trim() || DMC.kind);
  go.disabled = !ready;
  go.classList.toggle("on", ready);
  $("#dmcHero").classList.toggle("busy", DMC.busy);
}
// picking a kind puts its chip in the box and its picture on top; picking it again takes it off
function dmcKind(kind, quiet) {
  DMC.kind = DMC_KINDS[kind] ? kind : "";
  const k = DMC_KINDS[DMC.kind];
  const hero = $("#dmcHero");
  if (!hero) return;
  if (hero.dataset.kind !== (DMC.kind || "any")) {
    hero.dataset.kind = DMC.kind || "any";
    hero.querySelector(".dmc-art").replaceWith(dmcArt(DMC.kind));
  }
  const pill = $("#dmcPill");
  pill.classList.toggle("on", !!k);
  if (k) {
    pill.dataset.tint = k.tint;
    pill.querySelector(".dmc-pill-ic").replaceChildren(dmcSvg(DMC.kind));
    pill.querySelector(".dmc-pill-t").textContent = k.label();
  }
  for (const c of document.querySelectorAll("#v-proj .dmc-kind")) {
    const on = c.dataset.kind === DMC.kind;
    c.classList.toggle("on", on);
    c.setAttribute("aria-pressed", String(on));
  }
  if (!quiet) dmcSync();
}
async function dmcGo() {
  const inp = $("#dmcInput");
  const v = inp.value.trim();
  const k = DMC_KINDS[DMC.kind];
  if (DMC.busy) return;
  if (!v && !k) { inp.focus(); return; }
  const text = k ? (v ? `${k.ask()}: ${v}` : k.ask()) : v;
  DMC.busy = true;
  dmcSync();
  // Duet: what you ask for in Create starts as a task, followed in Tasks. The text stays until the task exists, so a
  // computer that can't be reached loses nothing, and a second tap while it starts doesn't start it twice.
  const r = await dmWorkAct("start", { text, title: text.split("\n")[0].slice(0, 80) }, _("Started as a task"));
  DMC.busy = false;
  if (!r || !r.id) { dmcSync(); return; }
  inp.value = DMC.draft = "";
  inp.style.height = "auto";
  dmcKind("");
  inp.blur();
  DM.tasksTab = "all";
  show("bell");
  const w = ((DM.work && DM.work.tasks) || []).find((x) => x.id === r.id);
  if (w) dmWorkPage(w);
}

/* ------------------------------------------------------------------ the kinds */
function dmcKinds() {
  const wrap = el("section", "dmc-kinds-wrap");
  wrap.appendChild(el("h3", "dmc-h", _("Start from a kind")));
  const row = el("div", "dmc-kinds");
  let i = 0;
  for (const [key, k] of Object.entries(DMC_KINDS)) {
    const c = el("button", "dmc-kind");
    c.dataset.kind = key;
    c.dataset.tint = k.tint;
    c.style.setProperty("--i", i++);
    c.setAttribute("aria-pressed", String(DMC.kind === key));
    const txt = el("span", "dmc-kind-txt");
    txt.append(el("b", "", k.label()), el("small", "", k.hint()));
    c.append(dmcArt(key), txt);
    c.addEventListener("click", () => {
      haptic();
      dmcKind(DMC.kind === key ? "" : key);
      const inp = $("#dmcInput");
      // the box is at the top: bring it in view and type into it
      $("#dmcHero").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest" });
      if (DMC.kind) inp.focus({ preventScroll: true });
    });
    row.appendChild(c);
  }
  wrap.appendChild(row);
  return wrap;
}

/* ------------------------------------------------------------------ the recent files: sort, type, search, view */
function dmcBar() {
  const wrap = el("section", "dmc-bar-wrap");
  const bar = el("div", "dmc-bar");
  const sort = el("button", "dmc-drop");
  sort.id = "dmcSort";
  sort.addEventListener("click", async () => {
    haptic();
    const v = await pickSheet(_("Sort by"), "", [["recent", _("Recent")], ["name", _("Name")], ["size", _("Size")]], DMC.sort);
    if (!v || v === DMC.sort) return;
    DMC.sort = v;
    dmcSave();
    dmcDrawList(true);
  });
  const type = el("button", "dmc-drop");
  type.id = "dmcType";
  type.addEventListener("click", async () => {
    haptic();
    const opts = [["all", _("All types")], ...dmcTypesIn(DM.created).map((k) => [k, dmcTypeLabel(k)])];
    const v = await pickSheet(_("Which files"), "", opts, DMC.type);
    if (!v || v === DMC.type) return;
    DMC.type = v;
    dmcDrawList(true);
  });
  const sp = el("span", "dmc-grow");
  const find = el("button", "dmc-ib");
  find.id = "dmcFind";
  find.setAttribute("aria-label", _("Search the files"));
  find.title = _("Search the files");
  find.appendChild(dmcSvg("search"));
  find.addEventListener("click", () => {
    haptic();
    DMC.searching = !DMC.searching;
    const q = $("#dmcQ");
    if (DMC.searching) setTimeout(() => q.focus(), 60);
    else if (DMC.q) { DMC.q = q.value = ""; dmcDrawList(true); }
    dmcBarSync();
  });
  const view = el("button", "dmc-ib");
  view.id = "dmcView";
  view.addEventListener("click", () => {
    haptic();
    DMC.view = DMC.view === "grid" ? "list" : "grid";
    dmcSave();
    dmcDrawList(true);
  });
  bar.append(sort, type, sp, find, view);
  const qrow = el("div", "dmc-q");
  qrow.id = "dmcQRow";
  const q = el("input", "dmc-q-in");
  q.id = "dmcQ";
  q.type = "search";
  q.placeholder = _("Search by name");
  q.setAttribute("aria-label", _("Search the files"));
  q.addEventListener("input", () => { DMC.q = q.value; dmcDrawList(true); });
  const qwrap = el("div", "dmc-q-box");
  qwrap.append(dmcSvg("search"), q);
  qrow.appendChild(qwrap);
  wrap.append(bar, qrow);
  setTimeout(dmcBarSync, 0);
  return wrap;
}
function dmcBarSync() {
  const sort = $("#dmcSort"), type = $("#dmcType"), view = $("#dmcView"), find = $("#dmcFind");
  if (!sort) return;
  const sortLabel = { recent: _("Recent"), name: _("Name"), size: _("Size") }[DMC.sort];
  sort.replaceChildren(el("span", "", sortLabel), dmcSvg("down"));
  sort.setAttribute("aria-label", _("Sort by: {how}", { how: sortLabel }));
  const typeLabel = DMC.type === "all" ? _("All types") : dmcTypeLabel(DMC.type);
  type.replaceChildren(el("span", "", typeLabel), dmcSvg("down"));
  type.setAttribute("aria-label", _("Show: {what}", { what: typeLabel }));
  type.classList.toggle("on", DMC.type !== "all");
  const toGrid = DMC.view !== "grid";
  view.replaceChildren(dmcSvg(toGrid ? "grid" : "list"));
  view.setAttribute("aria-label", toGrid ? _("Show as a grid") : _("Show as a list"));
  view.title = view.getAttribute("aria-label");
  find.classList.toggle("on", DMC.searching);
  find.setAttribute("aria-expanded", String(DMC.searching));
  $("#dmcQRow").classList.toggle("open", DMC.searching);
  // nothing to sort or look through yet: the bar waits for the first file
  $("#v-proj .dmc-bar-wrap").hidden = !(DM.created && DM.created.length);
}
// force: the user changed the view (sort, type, search, grid): animate the new list in even if the rows are the same
function dmcDrawList(force) {
  const list = $("#dmcList");
  if (!list) return;
  dmcBarSync();
  if (!DM.created) {
    if (!list.childElementCount) list.appendChild(dmcSkeleton());
    return;
  }
  // a type that has no files left (one archived) goes back to all
  if (DMC.type !== "all" && !dmcTypesIn(DM.created).includes(DMC.type)) DMC.type = "all";
  const rows = dmcView(DM.created, { sort: DMC.sort, type: DMC.type, q: DMC.q });
  const key = [DMC.view, DMC.sort, DMC.type, DMC.q, ...rows.map((r) => `${r.path}|${r.ts}|${r.size}`)].join("\n");
  // the same rows came again: keep the drawing (no flash, no pictures fetched again), only bring the times up to date
  if (!force && key === DMC.listKey) {
    for (const t of list.querySelectorAll(".dmc-ago")) t.textContent = rel(+t.dataset.ts);
    return;
  }
  DMC.listKey = key;
  if (DMC.io) DMC.io.disconnect();
  list.replaceChildren();
  list.dataset.view = DMC.view;
  dmcBarSync();
  if (!DM.created.length) { list.appendChild(dmcEmpty()); return; }
  if (!rows.length) {
    const none = el("div", "dmc-empty dmc-anim");
    none.appendChild(el("p", "", _("No files match.")));
    none.appendChild(btn("dm-btn", _("Show all files"), () => {
      DMC.type = "all"; DMC.q = ""; DMC.searching = false;
      $("#dmcQ").value = "";
      dmcDrawList(true);
    }));
    list.appendChild(none);
    return;
  }
  const ul = el("ul", "dmc-files");
  ul.setAttribute("aria-label", _("Recent"));
  rows.forEach((f, i) => ul.appendChild(dmcItem(f, i)));
  list.appendChild(ul);
  dmcWatchThumbs(list);
}
function dmcSkeleton() {
  const s = el("div", "dmc-skel");
  s.setAttribute("aria-label", _("Loading"));
  for (let i = 0; i < 3; i++) s.appendChild(el("i"));
  return s;
}
function dmcEmpty() {
  const e = el("div", "dmc-empty dmc-anim");
  const art = el("div", "dmc-empty-art");
  art.setAttribute("aria-hidden", "true");
  art.append(el("i"), el("i"), el("i"));
  e.append(art, el("p", "", _("Nothing here yet. The documents, pages and files ALICE makes for you show up here.")));
  return e;
}
function dmcItem(f, i) {
  const li = el("li", "dmc-file dmc-anim");
  li.style.setProperty("--i", Math.min(i, 10));
  const type = dmcType(f.name);
  const open = el("button", "dmc-open");
  open.setAttribute("aria-label", (type === "image" ? _("Preview") : _("Download")) + ": " + f.name);
  const thumb = el("span", "dmc-thumb");
  thumb.dataset.tint = dmcTint(type);
  thumb.appendChild(el("span", "dmc-thumb-ext", dmcExt(f.name) || "·"));
  if (type === "image" && !/\.svg$/i.test(f.name)) {
    thumb.dataset.pic = "1";
    thumb.dataset.key = `${f.path}|${f.ts}|${f.size}`;
    thumb._file = f;
  }
  const meta = el("span", "dmc-meta");
  const line = el("small");
  line.append(document.createTextNode(dmcFileLabel(type) + " · "));
  if (f.ts) {
    const ago = el("span", "dmc-ago", rel(f.ts));
    ago.dataset.ts = f.ts;
    line.append(ago, document.createTextNode(" · "));
  }
  line.append(document.createTextNode(dmSize(f.size || 0)));
  meta.append(el("b", "", f.name), line);
  open.append(thumb, meta);
  open.addEventListener("click", () => { haptic(); if (type === "image") dmcPreview(f); else dmFileSave(f); });
  const more = el("button", "dmc-more");
  more.setAttribute("aria-label", _("More for {name}", { name: f.name }));
  more.appendChild(dmcSvg("more"));
  more.addEventListener("click", () => { haptic(); dmcMenu(f, type); });
  li.append(open, more);
  return li;
}
async function dmcMenu(f, type) {
  const opts = [];
  if (type === "image") opts.push(["preview", _("Preview")]);
  opts.push(["save", _("Download")]);
  if (f.sid) opts.push(["chat", _("Open the chat"), _("Where ALICE made it")]);
  opts.push(["archive", _("Archive"), _("Leaves Create; the file stays on disk")]);
  const v = await pickSheet(f.name, "", opts, null);
  if (v === "preview") dmcPreview(f);
  else if (v === "save") dmFileSave(f);
  else if (v === "chat") dmResume(f.sid);
  else if (v === "archive") {
    const r = await api("/api/work/action", { action: "archive_file", path: f.path });
    if (!r || r.ok === false) { toast((r && r.error) || _("didn't work")); return; }
    toast(_("Archived"));
    dmLoadCreated();
  }
}

/* ------------------------------------------------------------------ pictures: fetched when seen, kept after */
function dmcThumbUrl(f) {
  const key = `${f.path}|${f.ts}|${f.size}`;
  if (!DMC.thumbs.has(key)) {
    const p = dmFileBlob(f).then((b) => URL.createObjectURL(b));
    p.catch(() => DMC.thumbs.delete(key));
    DMC.thumbs.set(key, p);
    // keep the newest few dozen: each one holds a whole picture in memory
    if (DMC.thumbs.size > 48) {
      const [old, op] = DMC.thumbs.entries().next().value;
      DMC.thumbs.delete(old);
      op.then((u) => URL.revokeObjectURL(u), () => {});
    }
  }
  return DMC.thumbs.get(key);
}
function dmcLoadThumb(t) {
  if (t.dataset.loaded) return;
  t.dataset.loaded = "1";
  dmcThumbUrl(t._file).then((url) => {
    const img = el("img");
    img.alt = "";
    img.decoding = "async";
    img.addEventListener("load", () => t.classList.add("has-pic"), { once: true });
    img.src = url;
    t.appendChild(img);
  }, () => {});
}
function dmcWatchThumbs(list) {
  const pics = list.querySelectorAll('.dmc-thumb[data-pic="1"]');
  if (!pics.length) return;
  if (!("IntersectionObserver" in window)) { pics.forEach(dmcLoadThumb); return; }
  DMC.io = new IntersectionObserver((seen) => {
    for (const s of seen) if (s.isIntersecting) { dmcLoadThumb(s.target); DMC.io.unobserve(s.target); }
  }, { root: list.closest(".dmc-scroll"), rootMargin: "200px 0px" });
  pics.forEach((p) => DMC.io.observe(p));
}
// a picture opens over the screen, in the app (a new window from the Android shell opened nothing)
function dmcPreview(f) {
  const v = el("div", "dmc-viewer");
  v.setAttribute("role", "dialog");
  v.setAttribute("aria-label", f.name);
  const top = el("div", "dmc-viewer-top");
  const close = el("button", "dmc-ib");
  close.setAttribute("aria-label", _("Close"));
  close.appendChild(dmcSvg("x"));
  const save = el("button", "dmc-ib");
  save.setAttribute("aria-label", _("Download"));
  save.appendChild(dmcSvg("dl"));
  top.append(close, el("b", "", f.name), save);
  const img = el("img");
  img.alt = f.name;
  v.append(top, img);
  document.body.appendChild(v);
  requestAnimationFrame(() => v.classList.add("open"));
  dmcThumbUrl(f).then((u) => { img.src = u; }, () => { toast(_("could not get the file")); shut(); });
  function shut() {
    v.classList.remove("open");
    document.removeEventListener("keydown", key);
    setTimeout(() => v.remove(), 200);
  }
  function key(e) { if (e.key === "Escape") shut(); }
  document.addEventListener("keydown", key);
  close.addEventListener("click", () => { haptic(); shut(); });
  save.addEventListener("click", () => { haptic(); dmFileSave(f); });
  v.addEventListener("click", (e) => { if (e.target === v || e.target === img) shut(); });
  close.focus();
}
