"use strict";
/* The phone's Prism screen, on top of dm.js; prism.js holds what it shares with the desktop. One box asks ALICE to make
   something, six panes of glass start it from a kind, and below them stand the files ALICE made, which you can sort,
   filter, search and see as cards or as a list.

   The screen is built once and then only its list is redrawn: the core sends "work" and "busy" events all the time,
   and redrawing the whole screen on each one wiped the text being typed in the box, jumped the list to the top and
   downloaded every picture again. A look into a file is fetched when its card scrolls into view, and kept. */
const DMC = { kind: "", draft: "", busy: false, q: "", searching: false, listKey: "", type: "all", thumbs: new Map() };  // thumbs: "path|ts|size" -> Promise of an object URL
const dmcSvg = (name) => atIc(name, "dmc-i");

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
  const body = el("div", "scroll dm-scroll dmc-scroll");
  root.appendChild(body);
  body.append(dmcHero(), dmcBar());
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

/* ------------------------------------------------------------------ the box and the six kinds */
function dmcHero() {
  const hero = el("section", "pr-open dmc-hero");
  hero.id = "dmcHero";
  const title = el("h2", "", _("What shall ALICE make?"));
  title.id = "dmcTitle";
  const box = el("div", "pr-ask");
  box.id = "dmcAsk";
  const pill = el("span", "pr-pill");
  pill.id = "dmcPill";
  const pillX = el("button");
  pillX.setAttribute("aria-label", _("Remove the kind"));
  pillX.appendChild(dmcSvg("x"));
  pillX.addEventListener("click", () => { haptic(); dmcKind(""); $("#dmcInput").focus(); });
  pill.append(el("i"), el("span"), pillX);
  const inp = el("textarea");
  inp.id = "dmcInput";
  inp.rows = 1;
  inp.value = DMC.draft;
  inp.setAttribute("aria-labelledby", "dmcTitle");
  const mic = el("button", "lu-ib");
  mic.setAttribute("aria-label", _("Dictate"));
  mic.appendChild(dmcSvg("mic"));
  // what is said goes into this box, not to the chat; it can still be changed before it is sent
  mic.addEventListener("click", () => { haptic(); voiceSheet((said) => { inp.value = (inp.value.trim() + " " + said).trim(); inp.dispatchEvent(new Event("input")); }); });
  const go = el("button", "lu-go");
  go.id = "dmcGo";
  go.setAttribute("aria-label", _("Make it"));
  go.title = _("Make it");
  go.appendChild(dmcSvg("arrow-up"));
  const grow = DMC.grow = () => { inp.style.height = ""; if (inp.scrollHeight > inp.clientHeight) inp.style.height = Math.min(inp.scrollHeight, 132) + "px"; };
  inp.addEventListener("input", () => { DMC.draft = inp.value; grow(); dmcSync(); });
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(pointer: fine)").matches) { e.preventDefault(); dmcGo(); }
    else if (e.key === "Backspace" && !inp.value && DMC.kind) dmcKind("");
  });
  go.addEventListener("click", () => { haptic(); dmcGo(); });
  box.append(pill, inp, mic, go);
  const kinds = el("div", "pr-kinds");
  kinds.id = "dmcKinds";
  kinds.setAttribute("role", "group");
  kinds.setAttribute("aria-label", _("Start from a kind"));
  prKindsRow(kinds, (kind) => {
    haptic();
    dmcKind(DMC.kind === kind ? "" : kind);
    if (DMC.kind) inp.focus({ preventScroll: true });
  });
  hero.append(title, box, kinds);
  setTimeout(() => { dmcKind(DMC.kind, true); dmcSync(); }, 0);
  atEnter(hero);
  return hero;
}
function dmcSync() {
  const go = $("#dmcGo"), inp = $("#dmcInput");
  if (!go || !inp) return;
  go.disabled = DMC.busy || !(inp.value.trim() || DMC.kind);
  $("#dmcHero").classList.toggle("busy", DMC.busy);
}
// picking a kind puts its chip in the box and the light on its pane; picking it again takes it off
function dmcKind(kind, quiet) {
  const k = PR_KINDS[kind];
  DMC.kind = k ? kind : "";
  const pill = $("#dmcPill"), box = $("#dmcAsk");
  if (!pill) return;
  pill.hidden = !k;
  $("#dmcInput").placeholder = prExample(DMC.kind, true);
  prMarkKind($("#dmcKinds"), DMC.kind);
  if (k) {
    box.dataset.tint = k.tint;
    pill.children[0].replaceChildren(dmcSvg(k.icon));
    pill.children[1].textContent = k.label();
  } else delete box.dataset.tint;
  DMC.grow();
  if (!quiet) dmcSync();
}
async function dmcGo() {
  const inp = $("#dmcInput");
  const v = inp.value.trim();
  const k = PR_KINDS[DMC.kind];
  if (DMC.busy) return;
  if (!v && !k) { inp.focus(); return; }
  const text = k ? (v ? `${k.ask()}: ${v}` : k.ask()) : v;
  DMC.busy = true;
  dmcSync();
  // What you ask for in Prism starts as a task, followed in Focus. The text stays until the task exists, so a
  // computer that can't be reached loses nothing, and a second tap while it starts doesn't start it twice.
  const r = await dmWorkAct("start", { text, title: text.split("\n")[0].slice(0, 80) }, _("Started as a task"));
  DMC.busy = false;
  if (!r || !r.id) { dmcSync(); return; }
  inp.value = DMC.draft = "";
  inp.style.height = "";
  dmcKind("");
  inp.blur();
  DM.tasksTab = "all";
  show("bell");
  const w = ((DM.work && DM.work.tasks) || []).find((x) => x.id === r.id);
  if (w) dmWorkPage(w);
}

/* ------------------------------------------------------------------ the recent files: sort, type, search, view */
function dmcBar() {
  const wrap = el("section", "dmc-bar-wrap");
  const bar = el("div", "dmc-bar");
  const sort = el("button", "dmc-drop is-title");
  sort.id = "dmcSort";
  sort.addEventListener("click", async () => {
    haptic();
    const v = await pickSheet(_("Sort by"), "", [["recent", _("Recent")], ["name", _("Name")], ["size", _("Size")]], PR_VIEW.sort);
    if (!v || v === PR_VIEW.sort) return;
    PR_VIEW.sort = v;
    prKeepView();
    dmcDrawList(true);
  });
  const type = el("button", "dmc-drop");
  type.id = "dmcType";
  type.addEventListener("click", async () => {
    haptic();
    const opts = [["all", _("All types")], ...prTypesIn(DM.created).map((k) => [k, prTypeLabel(k)])];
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
    PR_VIEW.view = PR_VIEW.view === "grid" ? "list" : "grid";
    prKeepView();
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
  const sortLabel = { recent: _("Recent"), name: _("Name"), size: _("Size") }[PR_VIEW.sort];
  // it is the list's title too: the newest first are "Your latest files"
  sort.replaceChildren(el("span", "lu-cut", PR_VIEW.sort === "recent" ? _("Your latest files") : sortLabel), dmcSvg("chevron-down"));
  sort.setAttribute("aria-label", _("Sort by: {how}", { how: sortLabel }));
  const typeLabel = DMC.type === "all" ? _("All types") : prTypeLabel(DMC.type);
  type.replaceChildren(el("span", "", typeLabel), dmcSvg("chevron-down"));
  type.setAttribute("aria-label", _("Show: {what}", { what: typeLabel }));
  type.classList.toggle("on", DMC.type !== "all");
  const toGrid = PR_VIEW.view !== "grid";
  view.replaceChildren(dmcSvg(toGrid ? "layout-grid" : "list"));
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
  if (DMC.type !== "all" && !prTypesIn(DM.created).includes(DMC.type)) DMC.type = "all";
  const rows = prView(DM.created, { sort: PR_VIEW.sort, type: DMC.type, q: DMC.q });
  const key = [PR_VIEW.view, PR_VIEW.sort, DMC.type, DMC.q, ...rows.map((r) => `${r.path}|${r.ts}|${r.size}`)].join("\n");
  // the same rows came again: keep the drawing (no flash, no pictures fetched again), only bring the times up to date
  if (!force && key === DMC.listKey) {
    for (const t of list.querySelectorAll(".pr-ago")) t.textContent = rel(+t.dataset.ts);
    return;
  }
  DMC.listKey = key;
  list.replaceChildren();
  list.dataset.view = PR_VIEW.view;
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
  ul.setAttribute("aria-label", _("Your latest files"));
  rows.forEach((f, i) => ul.appendChild(dmcItem(f, i)));
  list.appendChild(ul);
  // a list shows each file's type only; the cards look into the file
  if (PR_VIEW.view === "grid") prWatch(ul, list.closest(".dmc-scroll"));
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
  const type = prType(f.name);
  const open = el("button", "dmc-open");
  open.setAttribute("aria-label", (type === "image" ? _("Preview") : _("Download")) + ": " + f.name);
  const meta = el("span", "dmc-meta");
  meta.append(el("b", "lu-cut", f.name), prLine(f, rel, dmSize));
  open.append(prLook(f), meta);
  open.addEventListener("click", () => { haptic(); if (type === "image") dmcPreview(f); else dmFileSave(f); });
  const more = el("button", "dmc-more");
  more.setAttribute("aria-label", _("More for {name}", { name: f.name }));
  more.appendChild(dmcSvg("ellipsis"));
  more.addEventListener("click", () => { haptic(); dmcMenu(f, type); });
  li.append(open, more);
  return li;
}
async function dmcMenu(f, type) {
  const opts = [];
  if (type === "image") opts.push(["preview", _("Preview")]);
  opts.push(["save", _("Download")]);
  if (f.sid) opts.push(["chat", _("Open the chat"), _("Where ALICE made it")]);
  opts.push(["archive", _("Archive"), _("Leaves Prism; the file stays on disk")]);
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

/* ------------------------------------------------------------------ a picture, whole */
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
  save.appendChild(dmcSvg("arrow-down"));
  top.append(close, el("b", "", f.name), save);
  const img = el("img");
  img.alt = f.name;
  v.append(top, img);
  document.body.appendChild(v);
  requestAnimationFrame(() => v.classList.add("open"));
  dmcThumbUrl(f).then((u) => { img.src = u; }, () => { toast(_("could not get the file")); shut(); });
  const closed = openOver(shut);  // the phone's Back closes the picture first
  function shut() {
    closed();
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
