/* The Memory page: ALICE's beyin vault (alice/kasa.py), made to work like Obsidian.

   Left: file explorer (folders fold, drag a note onto a folder to move it, right-click for actions, F2 renames) and
   search (words, "path:", "tag:"). Middle: tabs; a note opens in reading view or in the editor (autosaves through
   beyin's note-edit, which refuses to overwrite a note changed elsewhere; [[ suggests notes), a graph view tab with
   zoom, pan, draggable nodes, live physics, filters, groups and forces. Right: backlinks with unlinked mentions
   (one click links them), outgoing links, outline, tags, the local graph, and ALICE's night care with Undo.
   Ctrl+O quick switcher, Ctrl+P commands, Ctrl+N new note, Ctrl+E reading/editing, Ctrl+W close tab, Ctrl+G graph,
   Alt+Left/Right back and forward. Hovering a link shows the note. */
"use strict";

const KASA = {
  notes: [], loaded: false, error: "", tabs: [], active: -1, query: "", hits: null, folded: new Set(),
  right: "links", rightOpen: true, leftOpen: true, cache: new Map(), graphData: null, care: null,
  gset: { filter: "", tags: false, orphans: true, groups: true, arrows: false, labels: 1.1, size: 1, line: 1,
          center: 0.5, repel: 1, link: 1, dist: 60, depth: 1 },
};
try {
  const saved = JSON.parse(localStorage.getItem("kasa.graph") || "{}");
  // v3: folder colours are on by default (v2 had turned them off for everyone; Hayat wanted them back)
  if (saved.v !== 3) delete saved.groups;
  Object.assign(KASA.gset, saved, { v: 3 });
} catch { /* defaults */ }
try { (JSON.parse(localStorage.getItem("kasa.folded") || "[]")).forEach((f) => KASA.folded.add(f)); } catch { /* none */ }

const KI = {  // icons, Lucide-like (Obsidian's set)
  note: '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5"/>',
  newNote: '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5M12 11v6M9 14h6"/>',
  fold: '<path d="M7 15l5 5 5-5M7 9l5-5 5 5"/>',
  chev: '<path d="M9 6l6 6-6 6"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  graph: '<circle cx="5" cy="6" r="2"/><circle cx="19" cy="6" r="2"/><circle cx="12" cy="18" r="2"/><circle cx="12" cy="10" r="1.6"/><path d="M6.7 6.9l4 2.3M17.3 6.9l-4 2.3M12 11.6V16"/>',
  links: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  back: '<path d="M15 18l-6-6 6-6"/>', fwd: '<path d="M9 18l6-6-6-6"/>',
  outline: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  tag: '<path d="M20 12l-8 8-9-9V3h8z"/><circle cx="7.5" cy="7.5" r="1.2"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
  read: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>', plus: '<path d="M12 5v14M5 12h14"/>',
  side: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
  sideR: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
  fit: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  expand: '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
  zoomIn: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5M11 8v6M8 11h6"/>',
  zoomOut: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5M8 11h6"/>',
  play: '<path d="M7 5l12 7-12 7z"/>', chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>', rename: '<path d="M4 20h16M6 16l9-9 3 3-9 9H6z"/>',
  care: '<path d="M12 3l1.8 4.6L18 9l-4.2 1.4L12 15l-1.8-4.6L6 9l4.2-1.4z"/><path d="M19 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
  undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>', copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
  newTab: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M12 9v6M9 12h6"/>',
  jot: '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
};
const kic = (name, cls) => svg(KI[name] || "", "kasa-ic" + (cls ? " " + cls : ""));

// beyin's folder and note names are Turkish and fixed in its code; an English UI shows them translated.
const KASA_EN = {
  "850-Companion": "Companion", "Templates": "Templates", "Kurallar": "Rules", "Kurallar-Detay": "Rules (detail)",
  "Kararlar": "Decisions", "Arşiv": "Archive", "notes": "Notes", "kisiler": "People", "hakkimda": "About me",
  "projeler": "Projects", "knowledge": "Knowledge", "concepts": "Concepts", "tasks": "Tasks", "daily": "Daily",
  "Ana Sayfa": "Home", "Kisi": "Person", "000-Inbox": "Inbox", "100-Command-Center": "Command center",
  "300-Projects": "Projects", "500-Knowledge": "Knowledge", "600-Arsenal": "Arsenal", "900-Archive": "Archive",
};
const kasaTr = () => (document.documentElement.lang || "en").startsWith("tr");
function kasaLabel(name) {
  const base = String(name || "").replace(/\.md$/i, "");
  if (kasaTr()) return base;
  const m = base.match(/^(\p{Extended_Pictographic}️?\s*)?(.*)$/u);
  const icon = m && m[1] ? m[1] : "";
  const rest = m ? m[2] : base;
  return icon + (KASA_EN[rest] || rest);
}
const kasaStem = (path) => String(path || "").split("/").pop().replace(/\.md$/i, "");
const kasaDirOf = (path) => String(path || "").split("/").slice(0, -1).join("/");
const kasaTab = () => KASA.tabs[KASA.active] || null;
const kasaPage = () => $("#kasaPage");

/* ================================================================== data */
async function kasaLoad() {
  const r = await api("/api/kasa/tree");
  if (!r || !r.ok) { KASA.error = (r && r.error) || _("Memory is off"); KASA.notes = []; KASA.loaded = true; return; }
  KASA.error = "";
  KASA.notes = r.notes || [];
  KASA.asked = r.asked || null;
  KASA.loaded = true;
  KASA.graphData = null;
}

/* Very many notes were about to be deleted at once, on every device (alice/sync/memory.py): nothing is until they say so. */
function kasaAsked(q) {
  const n = q.n, box = el("div", "kasa-asked");
  box.setAttribute("role", "alert");
  const t = el("div", "kasa-asked-t");
  t.append(el("b", "", _("Should {n} notes be deleted?", { n })),
    el("p", "", _("They disappeared all at once on one of your devices. I haven't deleted them anywhere else.")));
  const say = async (keep) => {
    if (!keep && !(await confirmDialog(_("Delete {n} notes?", { n }), _("They go from all your devices and stay in each one's trash for 30 days."), _("Delete")))) return;
    const r = await api("/api/kasa/asked", { id: q.id, keep });
    if (!r || !r.ok) { toast((r && r.error) || _("Could not save")); return; }
    box.remove();
    toast(keep ? _("I'm keeping them. A device that lost them gets them back in a minute.") : _("They will be gone in a minute."));
  };
  const yes = el("button", "sx-btn is-p", _("Keep them")), no = el("button", "sx-btn", _("Delete them"));
  yes.addEventListener("click", () => say(true));
  no.addEventListener("click", () => say(false));
  const b = el("div", "kasa-asked-a");
  b.append(yes, no);
  box.append(t, b);
  return box;
}

async function kasaFetch(path, fresh) {
  if (!fresh && KASA.cache.has(path)) return KASA.cache.get(path);
  const r = await api("/api/kasa/note?path=" + encodeURIComponent(path));
  if (r && r.ok) KASA.cache.set(path, r);
  return r;
}

async function kasaGraphData(fresh) {
  if (!fresh && KASA.graphData) return KASA.graphData;
  const r = await api("/api/kasa/graph");
  KASA.graphData = r && r.ok ? r : { nodes: [], edges: [] };
  return KASA.graphData;
}

function kasaResolve(target) {
  const key = String(target || "").trim().replace(/\\/g, "/").replace(/\.md$/i, "").toLowerCase();
  if (!key) return "";
  let byName = "";
  for (const n of KASA.notes) {
    const p = n.path.replace(/\.md$/i, "").toLowerCase();
    if (p === key) return n.path;
    if (!byName && p.split("/").pop() === key.split("/").pop()) byName = n.path;
  }
  return byName;
}

/* ================================================================== page */
function showKasa(path) {
  if (S.proj) closeProject();  // an open project would stay on the page above it
  markSection("kasa");
  const page = $("#pageView");
  page.replaceChildren();
  const root = el("div", "kasa");
  root.id = "kasaPage";
  page.appendChild(root);
  // the explorer slides in from its side, the note rises beside it (lumiere.css, motion)
  atEnter(root, undefined, "fade");
  kasaDraw();
  kasaLoad().then(() => {
    kasaDrawSide();
    const first = path || (kasaTab() && kasaTab().path)
      || (KASA.notes.find((n) => /850-Companion\/Core\.md$/.test(n.path)) || KASA.notes[0] || {}).path;
    if (path || !KASA.tabs.length) { if (first) kasaOpen(first); else kasaDraw(); }
    else kasaDraw();
  });
}

function kasaDraw() {
  const root = kasaPage();
  if (!root) return;
  root.classList.toggle("no-left", !KASA.leftOpen);
  root.classList.toggle("no-right", !KASA.rightOpen);
  const side = el("aside", "kasa-side"); side.id = "kasaSide";
  const main = el("section", "kasa-main"); main.id = "kasaMain";
  const right = el("aside", "kasa-right"); right.id = "kasaRight";
  root.replaceChildren(side, main, right);
  kasaDrawSide(); kasaDrawMain(); kasaDrawRight();
}

/* ================================================================== left: explorer + search */
function kasaDrawSide() {
  const side = $("#kasaSide");
  if (!side) return;
  side.replaceChildren();
  const head = el("div", "kasa-side-head");
  head.append(el("h2", "", _("Memory")));
  const act = (icon, label, fn, id) => {
    const b = el("button", "kasa-icon-btn");
    b.title = label; b.setAttribute("aria-label", label);
    if (id) b.id = id;
    b.append(kic(icon));
    b.addEventListener("click", fn);
    head.append(b);
  };
  act("newNote", _("New note") + ` (${kasaKey("Ctrl+N")})`, () => kasaNewNote(), "kasaNewBtn");
  act("fold", _("Collapse all"), () => {
    const all = new Set();
    for (const n of KASA.notes) { const parts = n.path.split("/"); for (let i = 1; i < parts.length; i++) all.add(parts.slice(0, i).join("/")); }
    const allFolded = [...all].every((f) => KASA.folded.has(f));
    KASA.folded = allFolded ? new Set() : all;
    kasaSaveFolded(); kasaDrawTree();
  });
  act("graph", _("Open graph view") + " (Ctrl+G)", () => kasaOpenGraph(), "kasaGraphBtn");
  act("jot", _("Quick notes"), () => kasaOpenNotes(), "kasaNotesBtn");
  side.append(head);
  const sb = el("label", "kasa-search");
  sb.append(kic("search"));
  const q = el("input");
  q.type = "search"; q.id = "kasaQuery";
  q.placeholder = _("Search memory"); q.setAttribute("aria-label", _("Search memory"));
  q.title = _("Words, path:folder or tag:name");
  q.value = KASA.query;
  let t = 0;
  q.addEventListener("input", () => { KASA.query = q.value; clearTimeout(t); t = setTimeout(kasaSearch, 180); });
  q.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { q.value = ""; KASA.query = ""; kasaSearch(); }
    if (e.key === "Enter" && KASA.hits && KASA.hits[0]) kasaOpen(KASA.hits[0].path, { newTab: e.ctrlKey || e.metaKey });
  });
  sb.append(q);
  side.append(sb);
  const list = el("div", "kasa-tree");
  list.id = "kasaTree";
  list.setAttribute("role", "tree");
  side.append(list);
  // dropping on the empty part of the tree moves a note to the vault's top level
  list.addEventListener("dragover", (e) => { if (KASA.drag) { e.preventDefault(); } });
  list.addEventListener("drop", (e) => { if (KASA.drag && e.target === list) { e.preventDefault(); kasaMove(KASA.drag, ""); } });
  const foot = el("div", "kasa-side-foot", "");
  foot.id = "kasaCount";
  side.append(foot);
  kasaDrawTree();
}

function kasaSaveFolded() { try { localStorage.setItem("kasa.folded", JSON.stringify([...KASA.folded])); } catch { /* private mode */ } }

async function kasaSearch() {
  const q = KASA.query.trim();
  const stale = () => KASA.query.trim() !== q;  // they typed on: a slow answer to the older words must not cover the newer
  if (!q) { KASA.hits = null; kasaDrawTree(); return; }
  const tag = q.match(/^tag:#?(\S+)$/i) || q.match(/^#(\S+)$/);
  const path = q.match(/^path:(\S+)$/i);
  if (tag || path) {  // tag: and path: are answered here, from the graph data and the tree
    const want = (tag ? tag[1] : path[1]).toLowerCase();
    if (tag) {
      const g = await kasaGraphData();
      if (stale()) return;
      KASA.hits = g.nodes.filter((n) => (n.tags || []).some((t) => t.toLowerCase() === want || t.toLowerCase().startsWith(want + "/")))
        .map((n) => ({ path: n.id, line: "#" + (n.tags || []).join(" #") }));
    } else KASA.hits = KASA.notes.filter((n) => n.path.toLowerCase().includes(want)).map((n) => ({ path: n.path, line: "" }));
  } else {
    const r = await api("/api/kasa/search?q=" + encodeURIComponent(q));
    if (stale()) return;
    KASA.hits = (r && r.hits) || [];
  }
  kasaDrawTree();
}

function kasaMark(text, words) {
  const box = el("span");
  if (!words.length) { box.textContent = text; return box; }
  const re = new RegExp("(" + words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")", "gi");
  let last = 0;
  String(text).replace(re, (m, _g, i) => {
    box.append(document.createTextNode(text.slice(last, i)), el("mark", "", m));
    last = i + m.length;
    return m;
  });
  box.append(document.createTextNode(text.slice(last)));
  return box;
}

function kasaDrawTree() {
  const list = $("#kasaTree");
  if (!list) return;
  list.replaceChildren();
  const cnt = $("#kasaCount");
  if (cnt) cnt.textContent = KASA.loaded && !KASA.error ? (KASA.notes.length === 1 ? _("1 note") : _("{n} notes", { n: KASA.notes.length })) : "";
  if (KASA.error) { list.append(webMissing("memory") ? needsPc(webMissing("memory")) : el("p", "kasa-empty", KASA.error)); return; }
  if (!KASA.loaded) { list.append(el("p", "kasa-empty", _("Loading…"))); return; }
  const cur = kasaTab() && kasaTab().path;
  if (KASA.hits) {
    const words = KASA.query.replace(/^(tag|path):/i, "").split(/\s+/).filter(Boolean);
    list.append(el("div", "kasa-hits-count", (KASA.hits.length === 1 ? _("1 result") : _("{n} results", { n: KASA.hits.length }))));
    if (!KASA.hits.length) list.append(el("p", "kasa-empty", _("Nothing found")));
    for (const h of KASA.hits) {
      const b = el("button", "kasa-hit" + (h.path === cur ? " on" : ""));
      const name = el("span", "kasa-hit-name"); name.append(kasaMark(kasaLabel(kasaStem(h.path)), words));
      b.append(name, el("span", "kasa-hit-path", kasaDirOf(h.path).split("/").filter(Boolean).map(kasaLabel).join(" / ")));
      if (h.line) { const l = el("span", "kasa-hit-line"); l.append(kasaMark(h.line, words)); b.append(l); }
      b.addEventListener("click", (e) => kasaOpen(h.path, { newTab: e.ctrlKey || e.metaKey }));
      b.addEventListener("auxclick", (e) => { if (e.button === 1) kasaOpen(h.path, { newTab: true }); });
      b.addEventListener("contextmenu", (e) => kasaFileMenu(e, h.path));
      list.append(b);
    }
    return;
  }
  const tree = { dirs: {}, files: [] };
  for (const n of KASA.notes) {
    const parts = n.path.split("/");
    let node = tree;
    for (const p of parts.slice(0, -1)) node = node.dirs[p] = node.dirs[p] || { dirs: {}, files: [] };
    node.files.push(n.path);
  }
  const walk = (node, prefix, depth, box) => {
    for (const name of Object.keys(node.dirs).sort((a, b) => kasaLabel(a).localeCompare(kasaLabel(b)))) {
      const full = prefix + name;
      const open = !KASA.folded.has(full);
      const row = el("div", "kasa-row kasa-dir");
      row.setAttribute("role", "treeitem");
      row.setAttribute("aria-expanded", String(open));
      row.tabIndex = 0;
      row.style.setProperty("--d", depth);
      row.dataset.dir = full;
      row.append(kic("chev", "kasa-chev" + (open ? " open" : "")), el("span", "kasa-row-name", kasaLabel(name)));
      const toggle = () => { if (open) KASA.folded.add(full); else KASA.folded.delete(full); kasaSaveFolded(); kasaDrawTree(); };
      row.addEventListener("click", toggle);
      row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
      row.addEventListener("contextmenu", (e) => kasaFolderMenu(e, full));
      kasaDropTarget(row, full);
      box.append(row);
      if (open) {
        const kids = el("div", "kasa-kids");
        kids.style.setProperty("--d", depth);
        walk(node.dirs[name], full + "/", depth + 1, kids);
        box.append(kids);
      }
    }
    for (const path of node.files.sort((a, b) => kasaLabel(kasaStem(a)).localeCompare(kasaLabel(kasaStem(b))))) {
      const row = el("div", "kasa-row kasa-file" + (path === cur ? " on" : ""));
      row.setAttribute("role", "treeitem");
      row.tabIndex = 0;
      row.style.setProperty("--d", depth);
      row.dataset.path = path;
      row.title = path;
      row.draggable = true;
      row.append(el("span", "kasa-row-name", kasaLabel(kasaStem(path))));
      row.addEventListener("click", (e) => kasaOpen(path, { newTab: e.ctrlKey || e.metaKey }));
      row.addEventListener("auxclick", (e) => { if (e.button === 1) { e.preventDefault(); kasaOpen(path, { newTab: true }); } });
      row.addEventListener("keydown", (e) => {
        if (e.key === "Enter") kasaOpen(path, { newTab: e.ctrlKey || e.metaKey });
        if (e.key === "F2") { e.preventDefault(); kasaRenameInline(row, path); }
        if (e.key === "Delete") kasaDelete(path);
      });
      row.addEventListener("dblclick", (e) => { e.preventDefault(); kasaRenameInline(row, path); });
      row.addEventListener("contextmenu", (e) => kasaFileMenu(e, path));
      row.addEventListener("dragstart", (e) => { KASA.drag = path; e.dataTransfer.setData("text/plain", "[[" + kasaStem(path) + "]]"); e.dataTransfer.effectAllowed = "copyMove"; });
      row.addEventListener("dragend", () => { KASA.drag = null; document.querySelectorAll(".kasa-drop").forEach((x) => x.classList.remove("kasa-drop")); });
      box.append(row);
    }
  };
  walk(tree, "", 0, list);
  if (!KASA.notes.length) list.append(el("p", "kasa-empty", _("No notes yet")));
  const on = list.querySelector(".kasa-file.on");
  if (on && !KASA._treeScrolled) { on.scrollIntoView({ block: "nearest" }); KASA._treeScrolled = true; }
}

function kasaDropTarget(row, folder) {
  row.addEventListener("dragover", (e) => { if (KASA.drag && kasaDirOf(KASA.drag) !== folder) { e.preventDefault(); row.classList.add("kasa-drop"); } });
  row.addEventListener("dragleave", () => row.classList.remove("kasa-drop"));
  row.addEventListener("drop", (e) => { if (!KASA.drag) return; e.preventDefault(); row.classList.remove("kasa-drop"); kasaMove(KASA.drag, folder); });
}

/* ================================================================== file actions */
async function kasaRename(path, to) {
  to = to.trim().replace(/\\/g, "/").replace(/^\/+/, "");
  if (!to || to === path) return null;
  if (!/\.md$/i.test(to)) to += ".md";
  const r = await api("/api/kasa/rename", { path, to });
  if (!r || !r.ok) { toast((r && r.error) || _("Could not rename")); return null; }
  KASA.cache.clear();
  for (const t of KASA.tabs) if (t.path === path) { t.path = r.path; t.title = kasaStem(r.path); t.note = null; }
  await kasaLoad();
  const n = (r.updated_links || []).length;
  toast(n ? _("Renamed; links updated in {n} notes", { n }) : _("Renamed"));
  kasaDrawSide();
  const tab = kasaTab();
  if (tab && tab.path === r.path) await kasaShowTab();
  else kasaDrawTabs();
  return r.path;
}

function kasaMove(path, folder) {
  KASA.drag = null;
  const name = path.split("/").pop();
  return kasaRename(path, folder ? folder + "/" + name : name);
}

function kasaRenameInline(row, path) {
  const name = row.querySelector(".kasa-row-name");
  const inp = el("input", "kasa-rename");
  inp.setAttribute("aria-label", _("Rename"));
  inp.value = kasaStem(path);
  name.replaceWith(inp);
  inp.focus(); inp.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const v = inp.value.trim();
    if (save && v && v !== kasaStem(path)) await kasaRename(path, (kasaDirOf(path) ? kasaDirOf(path) + "/" : "") + v);
    else kasaDrawTree();
  };
  inp.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") finish(true); if (e.key === "Escape") finish(false); });
  inp.addEventListener("blur", () => finish(true));
  inp.addEventListener("click", (e) => e.stopPropagation());
}

async function kasaDelete(path) {
  if (!confirm(_("Move \"{name}\" to the memory trash? You can get it back from {where}.", { name: kasaStem(path), where: "~/.alice/backups/kasa-trash" }))) return;
  const r = await api("/api/kasa/delete", { path });
  if (!r || !r.ok) { toast((r && r.error) || _("Could not delete")); return; }
  KASA.cache.delete(path);
  KASA.tabs.forEach((t, i) => { if (t.path === path) kasaCloseTab(i, true); });
  await kasaLoad();
  toast(_("Moved to the memory trash"));
  kasaDrawSide();
  kasaShowTab();
}

function kasaMenu(e, items) {
  e.preventDefault();
  e.stopPropagation();
  document.querySelectorAll(".kasa-menu").forEach((m) => m.remove());
  const m = el("div", "kasa-menu");
  m.setAttribute("role", "menu");
  for (const it of items) {
    if (!it) { m.append(el("div", "kasa-menu-sep")); continue; }
    const b = el("button", "kasa-menu-item" + (it.danger ? " danger" : ""));
    b.setAttribute("role", "menuitem");
    if (it.icon) b.append(kic(it.icon));
    b.append(el("span", "", it.label));
    b.addEventListener("click", () => { m.remove(); it.fn(); });
    m.append(b);
  }
  document.body.append(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(e.clientX, innerWidth - r.width - 8) + "px";
  m.style.top = Math.min(e.clientY, innerHeight - r.height - 8) + "px";
  const off = (ev) => { if (!m.contains(ev.target)) { m.remove(); document.removeEventListener("mousedown", off, true); } };
  setTimeout(() => document.addEventListener("mousedown", off, true), 0);
  m.addEventListener("keydown", (ev) => { if (ev.key === "Escape") m.remove(); });
  const first = m.querySelector("button");
  if (first) first.focus();
}

function kasaFileMenu(e, path) {
  kasaMenu(e, [
    { icon: "newTab", label: _("Open in new tab"), fn: () => kasaOpen(path, { newTab: true }) },
    { icon: "chat", label: _("Ask ALICE about it"), fn: () => kasaAsk(path) },
    { icon: "graph", label: _("Show in graph"), fn: () => kasaOpenGraph(path) },
    null,
    { icon: "copy", label: _("Copy link"), fn: () => { copyText("[[" + kasaStem(path) + "]]"); toast(_("Link copied")); } },
    { icon: "rename", label: _("Rename") + "  F2", fn: () => { const row = document.querySelector(`.kasa-file[data-path="${CSS.escape(path)}"]`); if (row) kasaRenameInline(row, path); else { const v = prompt(_("New name:"), kasaStem(path)); if (v) kasaRename(path, (kasaDirOf(path) ? kasaDirOf(path) + "/" : "") + v); } } },
    { icon: "trash", label: _("Delete"), danger: true, fn: () => kasaDelete(path) },
  ]);
}

function kasaFolderMenu(e, folder) {
  kasaMenu(e, [{ icon: "newNote", label: _("New note here"), fn: () => kasaNewNote(folder) }]);
}

/* ================================================================== tabs */
function kasaOpen(path, opts) {
  opts = opts || {};
  const tab = kasaTab();
  if (opts.newTab || !tab) {
    KASA.tabs.push({ kind: "note", path, title: kasaStem(path), mode: opts.mode || "read", back: [], fwd: [] });
    KASA.active = KASA.tabs.length - 1;
  } else if ((tab.kind === "graph" || tab.kind === "quicknotes") && !opts.replace) {
    const i = KASA.tabs.findIndex((t) => t.kind === "note" && t.path === path);
    if (i >= 0) KASA.active = i;
    else { KASA.tabs.push({ kind: "note", path, title: kasaStem(path), mode: "read", back: [], fwd: [] }); KASA.active = KASA.tabs.length - 1; }
  } else if (tab.path !== path || tab.kind !== "note") {
    kasaFlush(tab);
    if (tab.path && !opts.history) { tab.back.push(tab.path); tab.fwd = []; }
    Object.assign(tab, { kind: "note", path, title: kasaStem(path), note: null, mode: opts.mode || "read", scroll: 0, heading: opts.heading || "" });
  }
  if (opts.heading) kasaTab().heading = opts.heading;
  KASA._treeScrolled = false;
  return kasaShowTab();
}

function kasaOpenGraph(focus) {
  let i = KASA.tabs.findIndex((t) => t.kind === "graph");
  if (i < 0) { KASA.tabs.push({ kind: "graph", title: _("Graph view"), back: [], fwd: [] }); i = KASA.tabs.length - 1; }
  KASA.active = i;
  KASA.tabs[i].focus = focus || "";
  kasaShowTab();
}

/* Quick notes: what you told ALICE with "take a note: ..." (alice/extras/notes.py), not notes of the vault. They were a
   Settings page; they are what ALICE remembers for you, so they are a tab here (#1154, item 29 of #1158). */
function showKasaNotes() {
  if (!kasaPage()) showKasa();
  kasaOpenNotes();
}
function kasaOpenNotes() {
  let i = KASA.tabs.findIndex((t) => t.kind === "quicknotes");
  if (i < 0) { KASA.tabs.push({ kind: "quicknotes", title: _("Quick notes"), back: [], fwd: [] }); i = KASA.tabs.length - 1; }
  KASA.active = i;
  kasaShowTab();
}
function kasaNotesTab(main) {
  const body = el("div", "kasa-body");
  main.append(body);
  const page = el("div", "kasa-page kasa-quick");
  body.append(page);
  page.append(el("h1", "kasa-title", _("Quick notes")),
    el("p", "kasa-empty", _("What you told ALICE with \"take a note: ...\" is here. You can also ask by voice \"what did I note yesterday\".")));
  const field = sxField(_("Type a new note or search your notes"), "");
  const list = el("div");
  let timer = 0, asked = 0;
  const load = async () => {
    const q = field.value.trim(), run = ++asked;
    const d = await api("/api/notes?q=" + encodeURIComponent(q));
    if (!d || run !== asked) return;  // a slower, older answer must not be drawn over a newer one
    list.replaceChildren(sxText("h2", "sx-sec-t", q ? _("Matching ({n})", { n: d.notes.length }) : _("Notes ({n})", { n: d.total })));
    if (!d.notes.length) list.appendChild(sxEmpty(q ? _("No matching notes; add one with \"Take a note\".") : _("No notes yet.")));
    for (const n of d.notes) {
      const it = sxItem(n.text, n.when, [sxBtn(_("Delete"), () => api("/api/notes/action", { action: "remove", ts: n.ts })
        .then((r) => {
          if (r && r.ok) sxGone(_("note deleted"), "/api/notes/action", r.undo, load);
          else toast((r && r.error) || _("could not delete"));
          load();
        }), "d")]);
      it.classList.add("is-note");
      list.appendChild(it);
    }
  };
  const add = sxBtn(_("Take a note"), async () => {
    const text = field.value.trim();
    if (!text) return;
    const r = await api("/api/notes/action", { action: "add", text });
    if (!r || !r.ok) { toast((r && r.error) || _("could not save")); return; }
    field.value = "";
    toast(_("note saved"));
    load();
  }, "p");
  field.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 250); });
  field.addEventListener("keydown", (e) => { if (e.key === "Enter") add.click(); });
  page.append(sxEntry(field, add), list);
  load();
}

function kasaCloseTab(i, quiet) {
  const t = KASA.tabs[i];
  if (!t) return;
  if (!quiet) kasaFlush(t);
  KASA.tabs.splice(i, 1);
  if (KASA.active >= KASA.tabs.length) KASA.active = KASA.tabs.length - 1;
  else if (i < KASA.active) KASA.active--;
  if (!quiet) kasaShowTab();
}

async function kasaShowTab() {
  const tab = kasaTab();
  if (tab && tab.kind === "note" && !tab.note) {
    const r = await kasaFetch(tab.path, true);
    if (!r || !r.ok) { toast((r && r.error) || _("Could not open the note")); tab.note = { path: tab.path, missing: true, content: "", links: [], backlinks: [], mentions: [], tags: [] }; }
    else tab.note = r;
  }
  kasaDrawMain();
  kasaDrawTree();
  kasaDrawRight();
}

function kasaDrawTabs() {
  const bar = $("#kasaTabs");
  if (!bar) return;
  bar.replaceChildren();
  const toggleL = el("button", "kasa-icon-btn kasa-collapse");
  toggleL.title = KASA.leftOpen ? _("Hide the file list") : _("Show the file list");
  toggleL.setAttribute("aria-label", toggleL.title);
  toggleL.append(kic("side"));
  toggleL.addEventListener("click", () => { KASA.leftOpen = !KASA.leftOpen; kasaPage().classList.toggle("no-left", !KASA.leftOpen); kasaDrawTabs(); kasaRelayout(); });
  bar.append(toggleL);
  const strip = el("div", "kasa-tabstrip");
  strip.setAttribute("role", "tablist");
  KASA.tabs.forEach((t, i) => {
    const b = el("div", "kasa-tab" + (i === KASA.active ? " on" : ""));
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(i === KASA.active));
    b.tabIndex = 0;
    b.title = t.path || t.title;
    b.append(kic(t.kind === "graph" ? "graph" : t.kind === "quicknotes" ? "jot" : "note"),
      el("span", "kasa-tab-name", t.kind === "graph" ? _("Graph view") : t.kind === "quicknotes" ? _("Quick notes") : kasaLabel(t.title)));
    if (t.dirty) b.append(el("span", "kasa-dirty", "●"));
    const x = el("button", "kasa-tab-x");
    x.title = _("Close") + ` (${kasaKey("Ctrl+W")})`;
    x.setAttribute("aria-label", _("Close"));
    x.append(kic("close"));
    x.addEventListener("click", (e) => { e.stopPropagation(); kasaCloseTab(i); });
    b.append(x);
    b.addEventListener("click", () => { if (KASA.active !== i) { kasaFlush(kasaTab()); KASA.active = i; kasaShowTab(); } });
    b.addEventListener("auxclick", (e) => { if (e.button === 1) kasaCloseTab(i); });
    b.addEventListener("keydown", (e) => { if (e.key === "Enter") b.click(); });
    // drag to reorder, like Obsidian's tab bar
    b.draggable = true;
    b.addEventListener("dragstart", (e) => { KASA.dragTab = i; e.dataTransfer.effectAllowed = "move"; });
    b.addEventListener("dragover", (e) => { if (KASA.dragTab != null) e.preventDefault(); });
    b.addEventListener("drop", (e) => {
      e.preventDefault();
      const from = KASA.dragTab; KASA.dragTab = null;
      if (from == null || from === i) return;
      const act = KASA.tabs[KASA.active];
      const [moved] = KASA.tabs.splice(from, 1);
      KASA.tabs.splice(i, 0, moved);
      KASA.active = KASA.tabs.indexOf(act);
      kasaDrawTabs();
    });
    strip.append(b);
  });
  const nb = el("button", "kasa-icon-btn kasa-newtab");
  nb.title = _("New tab") + " (Ctrl+O)";
  nb.setAttribute("aria-label", _("New tab"));
  nb.append(kic("plus"));
  nb.addEventListener("click", () => kasaSwitcher({ newTab: true }));
  strip.append(nb);
  bar.append(strip);
  const toggleR = el("button", "kasa-icon-btn kasa-collapse");
  toggleR.title = KASA.rightOpen ? _("Hide the side panel") : _("Show the side panel");
  toggleR.setAttribute("aria-label", toggleR.title);
  toggleR.append(kic("sideR"));
  toggleR.addEventListener("click", () => { KASA.rightOpen = !KASA.rightOpen; kasaPage().classList.toggle("no-right", !KASA.rightOpen); kasaDrawTabs(); kasaRelayout(); });
  bar.append(toggleR);
  const on = strip.querySelector(".kasa-tab.on");
  if (on) on.scrollIntoView({ block: "nearest", inline: "nearest" });
}

function kasaRelayout() { if (KASA.view && KASA.view.resize) setTimeout(() => KASA.view.resize(), 50); if (KASA.local && KASA.local.resize) setTimeout(() => KASA.local.resize(), 50); }

/* ================================================================== middle */
function kasaDrawMain() {
  const main = $("#kasaMain");
  if (!main) return;
  if (KASA.view) { KASA.view.stop(); KASA.view = null; }
  for (const c of KASA.charts || []) { try { c.destroy(); } catch { /* already gone */ } }
  KASA.charts = [];
  main.replaceChildren();
  const tabs = el("div", "kasa-tabs"); tabs.id = "kasaTabs";
  main.append(tabs);
  if (KASA.asked) main.append(kasaAsked(KASA.asked));
  kasaDrawTabs();
  const tab = kasaTab();
  if (!tab) {
    const empty = el("div", "kasa-blank");
    empty.append(el("h3", "", _("No note is open")));
    const opts = [[_("Create a new note"), kasaKey("Ctrl+N"), () => kasaNewNote()], [_("Go to a note"), "Ctrl+O", () => kasaSwitcher()],
      [_("Open graph view"), "Ctrl+G", () => kasaOpenGraph()], [_("Commands"), "Ctrl+P", () => kasaPalette()]];
    for (const [label, key, fn] of opts) {
      const b = el("button", "kasa-blank-link");
      b.append(el("span", "", label), el("kbd", "", key));
      b.addEventListener("click", fn);
      empty.append(b);
    }
    main.append(empty);
    return;
  }
  if (tab.kind === "graph") { kasaGraphTab(main, tab); return; }
  if (tab.kind === "quicknotes") { kasaNotesTab(main); return; }
  main.append(kasaNoteBar(tab));
  const body = el("div", "kasa-body");
  body.id = "kasaBody";
  main.append(body);
  const n = tab.note;
  if (!n) { body.append(el("p", "kasa-empty", _("Loading…"))); return; }
  if (n.missing) { body.append(el("p", "kasa-empty", _("Could not open the note"))); return; }
  const page = el("div", "kasa-page" + (tab.mode === "edit" ? " editing" : ""));
  body.append(page);
  page.append(kasaInlineTitle(tab));
  if (n.tags && n.tags.length && tab.mode !== "edit") {
    const props = el("div", "kasa-props");
    for (const t of n.tags) { const b = el("button", "kasa-tag", "#" + t); b.addEventListener("click", () => kasaSearchTag(t)); props.append(b); }
    page.append(props);
  }
  if (tab.mode === "edit") page.append(kasaEditor(tab));
  else {
    const doc = el("article", "kasa-doc");
    doc.id = "kasaDoc";
    doc.append(kasaRender(n.content, n.path));
    page.append(doc);
    kasaBacklinksFooter(page, n);
  }
  body.scrollTop = tab.scroll || 0;
  body.addEventListener("scroll", () => { tab.scroll = body.scrollTop; });
  if (tab.heading) { kasaScrollToHeading(tab.heading); tab.heading = ""; }
}

function kasaNoteBar(tab) {
  const bar = el("div", "kasa-bar");
  const nav = (icon, label, list, other) => {
    const b = el("button", "kasa-icon-btn");
    b.title = label; b.setAttribute("aria-label", label);
    b.disabled = !tab[list].length;
    b.append(kic(icon));
    b.addEventListener("click", () => kasaHistory(list, other));
    bar.append(b);
  };
  nav("back", _("Back") + " (Alt+←)", "back", "fwd");
  nav("fwd", _("Forward") + " (Alt+→)", "fwd", "back");
  const crumbs = el("div", "kasa-crumbs");
  const parts = tab.path.split("/");
  parts.forEach((p, i) => {
    if (i) crumbs.append(el("span", "kasa-sep", "/"));
    if (i === parts.length - 1) crumbs.append(el("span", "kasa-crumb-last", kasaLabel(p)));
    else {
      const c = el("button", "kasa-crumb", kasaLabel(p));
      const folder = parts.slice(0, i + 1).join("/");
      c.addEventListener("click", () => { KASA.query = "path:" + folder; const q = $("#kasaQuery"); if (q) q.value = KASA.query; KASA.leftOpen = true; kasaPage().classList.remove("no-left"); kasaSearch(); });
      crumbs.append(c);
    }
  });
  bar.append(crumbs, el("span", "grow"));
  if (tab.saving) bar.append(el("span", "kasa-status", _("Saving…")));
  else if (tab.savedAt) bar.append(el("span", "kasa-status", _("Saved")));
  const btn = (icon, label, fn, id, text) => {
    const b = el("button", text ? "kasa-btn" : "kasa-icon-btn");
    b.title = label; b.setAttribute("aria-label", label);
    if (id) b.id = id;
    b.append(kic(icon));
    if (text) b.append(el("span", "", text));
    b.addEventListener("click", fn);
    bar.append(b);
    return b;
  };
  btn("chat", _("Ask ALICE about this note"), () => kasaAsk(tab.path), "kasaAsk", _("Ask ALICE"));
  btn(tab.mode === "edit" ? "read" : "edit", tab.mode === "edit" ? _("Reading view") + " (Ctrl+E)" : _("Edit") + " (Ctrl+E)", () => kasaToggleMode(), "kasaEdit");
  btn("more", _("More"), (e) => kasaMenu(e, [
    { icon: "newTab", label: _("Open in new tab"), fn: () => kasaOpen(tab.path, { newTab: true }) },
    { icon: "graph", label: _("Show in graph"), fn: () => kasaOpenGraph(tab.path) },
    { icon: "copy", label: _("Copy link"), fn: () => { copyText("[[" + kasaStem(tab.path) + "]]"); toast(_("Link copied")); } },
    null,
    { icon: "rename", label: _("Rename"), fn: () => { const t = $("#kasaTitle"); if (t) { t.focus(); document.getSelection().selectAllChildren(t); } } },
    { icon: "trash", label: _("Delete"), danger: true, fn: () => kasaDelete(tab.path) },
  ]), "kasaMore");
  return bar;
}

function kasaHistory(list, other) {
  const tab = kasaTab();
  if (!tab || !tab[list].length) return;
  const to = tab[list].pop();
  tab[other].push(tab.path);
  kasaFlush(tab);
  Object.assign(tab, { path: to, title: kasaStem(to), note: null, mode: "read", scroll: 0 });
  kasaShowTab();
}

function kasaInlineTitle(tab) {
  const h = el("h1", "kasa-title");
  h.id = "kasaTitle";
  h.contentEditable = "true";
  h.spellcheck = false;
  h.textContent = kasaStem(tab.path);
  h.title = _("Click to rename");
  const commit = async () => {
    const v = h.textContent.replace(/[\\/:*?"<>|#^[\]]/g, "").trim();
    if (!v || v === kasaStem(tab.path)) { h.textContent = kasaStem(tab.path); return; }
    await kasaFlush(tab);
    await kasaRename(tab.path, (kasaDirOf(tab.path) ? kasaDirOf(tab.path) + "/" : "") + v);
  };
  h.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); h.blur(); const ed = $("#kasaEditor"); if (ed) ed.focus(); }
    if (e.key === "Escape") { h.textContent = kasaStem(tab.path); h.blur(); }
  });
  h.addEventListener("blur", commit);
  return h;
}

/* ------------------------------------------------------------------ reading view */
// Runs `change` over the note without its code: a [[link]] or a #tag inside a code block is code.
function kasaOutsideCode(src, change) {
  const kept = [];
  const bare = src.replace(/^(\s*)(```+|~~~+)[^\n]*\n[\s\S]*?(?:^\s*\2[`~]*[ \t]*$|$(?![\s\S]))|(`+)(?!`)[^\n]*?[^`\n]\3(?!`)/gm, (m) => `\uE000${kept.push(m) - 1}\uE001`);
  return change(bare).replace(/\uE000(\d+)\uE001/g, (_m, i) => kept[+i]);
}
// The part of a note under one heading, up to the next one of its rank.
function kasaPart(text, heading) {
  const lines = text.split("\n"), want = heading.trim().toLowerCase();
  const rank = (l) => { const m = l.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/); return m ? [m[1].length, m[2].trim().toLowerCase()] : null; };
  const from = lines.findIndex((l) => { const h = rank(l); return h && h[1] === want; });
  if (from < 0) return text;
  const level = rank(lines[from])[0];
  const to = lines.findIndex((l, i) => { const h = i > from && rank(l); return h && h[0] <= level; });
  return lines.slice(from, to < 0 ? undefined : to).join("\n");
}
// inside: the notes this one is shown in. One that shows itself (![[A]] in A) would go on for ever.
function kasaRender(text, path, inside = []) {
  let src = String(text || "").replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, "");  // front matter: shown as tags above
  if (path) src = src.replace(/^#\s+(.+)\r?\n/, (m, t) => (t.trim() === kasaStem(path) ? "" : m));  // the inline title shows it
  // Obsidian syntax: ![[embeds]], [[links]], ==highlights==, %%comments%%, - [ ] tasks, #tags, > [!callouts]
  src = src.replace(/%%[\s\S]*?%%/g, "");
  src = kasaOutsideCode(src, (src) => {
  src = src.replace(/!\[\[([^\]|#\n]+)(#[^\]|\n]*)?(?:\|[^\]\n]*)?\]\]/g, (_m, target, head) => {
    const p = kasaResolve(target);
    return p ? `\n\n<div class="kasa-embed" data-embed="${encodeURIComponent(p)}" data-part="${encodeURIComponent((head || "").slice(1))}"></div>\n\n` : `<span class="kasa-missing">${target.replace(/[<>]/g, "")}</span>`;
  });
  src = src.replace(/\[\[([^\]|#\n]+)(#[^\]|\n]*)?(?:\|([^\]\n]*))?\]\]/g, (_m, target, head, alias) => {
    const p = kasaResolve(target);
    const label = (alias || (target + (head ? " › " + head.slice(1) : ""))).trim().replace(/[[\]<>]/g, "");
    if (!p) return `<span class="kasa-missing" title="${_("Not created yet")}">${label}</span>`;
    return `[${label}](#kasa=${encodeURIComponent(p)}${head ? "&h=" + encodeURIComponent(head.slice(1)) : ""})`;
  });
  src = src.replace(/==([^=\n]+)==/g, "<mark>$1</mark>");
  src = src.replace(/^(\s*[-*+]\s+)\[([ xX/-])\]\s+/gm, (_m, lead, s) => lead + (s === " " ? "☐ " : s === "/" ? "◐ " : s === "-" ? "⊘ " : "☑ "));
  src = src.replace(/(^|[ \t])#(\p{L}[\p{L}\p{N}_\-/]*)/gmu, (m, pre, t) => `${pre}[#${t}](#kasatag=${encodeURIComponent(t)})`);
  return src;
  });
  const box = el("div");
  box.append(renderMd(src));
  for (const a of box.querySelectorAll("a[href]")) {
    const href = a.getAttribute("href") || "";
    if (href.startsWith("#kasa=")) {  // DOMPurify drops unknown URL schemes, so the note rides in the fragment
      const m = href.slice(6).split("&h=");
      const p = decodeURIComponent(m[0]), heading = m[1] ? decodeURIComponent(m[1]) : "";
      a.classList.add("kasa-link");
      a.dataset.path = p;
      a.setAttribute("href", "#");
      a.addEventListener("click", (e) => { e.preventDefault(); kasaOpen(p, { newTab: e.ctrlKey || e.metaKey, heading }); });
      a.addEventListener("auxclick", (e) => { if (e.button === 1) { e.preventDefault(); kasaOpen(p, { newTab: true, heading }); } });
      kasaHoverPreview(a, p);
    } else if (href.startsWith("#kasatag=")) {
      const t = decodeURIComponent(href.slice(9));
      a.className = "kasa-tag inline";
      a.setAttribute("href", "#");
      a.addEventListener("click", (e) => { e.preventDefault(); kasaSearchTag(t); });
    } else if (/^https?:/i.test(href)) { a.target = "_blank"; a.rel = "noopener"; a.classList.add("kasa-ext"); }
  }
  for (const bq of box.querySelectorAll("blockquote")) {  // > [!note] Title  ->  a callout box
    const first = bq.querySelector("p");
    const m = first && first.firstChild && first.firstChild.nodeType === 3 && first.firstChild.textContent.match(/^\[!(\w+)\][+-]?\s*(.*)/);
    if (!m) continue;
    bq.classList.add("kasa-callout");
    bq.dataset.type = m[1].toLowerCase();
    const title = el("div", "kasa-callout-title", m[2] || m[1][0].toUpperCase() + m[1].slice(1));
    first.firstChild.textContent = "";
    if (first.firstChild.nextSibling && first.firstChild.nextSibling.nodeName === "BR") first.firstChild.nextSibling.remove();
    if (!first.textContent.trim()) first.remove();
    bq.prepend(title);
  }
  let hi = 0;
  for (const h of box.querySelectorAll("h1,h2,h3,h4,h5,h6")) h.id = "kasa-h-" + (hi++);
  for (const code of box.querySelectorAll("code.language-chartsview")) {  // Charts View blocks become charts
    const block = code.closest(".codeblock") || code.closest("pre");
    const holder = el("div", "kasa-chart");
    block.replaceWith(holder);
    kasaChart(holder, code.textContent, path || "");
  }
  for (const e of box.querySelectorAll(".kasa-embed")) {
    const p = decodeURIComponent(e.dataset.embed);
    const head = el("button", "kasa-embed-title", kasaLabel(kasaStem(p)));
    head.addEventListener("click", () => kasaOpen(p));
    e.append(head);
    const around = path ? [...inside, path] : inside, part = decodeURIComponent(e.dataset.part || "");
    if (around.includes(p) || around.length > 4) continue;  // its title alone, to open it
    kasaFetch(p).then((r) => {
      if (!r || !r.ok) return;
      const inner = el("div", "kasa-embed-body");
      inner.append(kasaRender((part ? kasaPart(r.content, part) : r.content).slice(0, 4000), p, around));
      e.append(inner);
    });
  }
  return box;
}

function kasaScrollToHeading(text) {
  const doc = $("#kasaDoc");
  if (!doc) return;
  const want = text.trim().toLowerCase();
  const h = [...doc.querySelectorAll("h1,h2,h3,h4,h5,h6")].find((x) => x.textContent.trim().toLowerCase() === want);
  if (h) { h.scrollIntoView({ block: "start" }); h.classList.add("kasa-flash"); setTimeout(() => h.classList.remove("kasa-flash"), 1200); }
}

function kasaHoverPreview(a, path) {
  let timer = 0;
  a.addEventListener("mouseenter", () => {
    timer = setTimeout(async () => {
      const r = await kasaFetch(path);
      if (!r || !r.ok || !a.isConnected) return;
      document.querySelectorAll(".kasa-pop").forEach((x) => x.remove());
      const pop = el("div", "kasa-pop");
      const head = el("div", "kasa-pop-head", kasaLabel(kasaStem(path)));
      const body = el("div", "kasa-pop-body kasa-doc");
      body.append(kasaRender(r.content.slice(0, 6000), path));
      pop.append(head, body);
      document.body.append(pop);
      const b = a.getBoundingClientRect(), pr = pop.getBoundingClientRect();
      pop.style.left = Math.max(8, Math.min(b.left, innerWidth - pr.width - 8)) + "px";
      pop.style.top = (b.bottom + 6 + pr.height > innerHeight ? Math.max(8, b.top - pr.height - 6) : b.bottom + 6) + "px";
      let inside = false;
      pop.addEventListener("mouseenter", () => { inside = true; });
      pop.addEventListener("mouseleave", () => pop.remove());
      a.addEventListener("mouseleave", () => setTimeout(() => { if (!inside) pop.remove(); }, 250), { once: true });
    }, 450);
  });
  a.addEventListener("mouseleave", () => clearTimeout(timer));
  a.addEventListener("mousedown", () => { clearTimeout(timer); document.querySelectorAll(".kasa-pop").forEach((x) => x.remove()); });
}

function kasaBacklinksFooter(page, n) {  // Obsidian's "Backlinks in document"
  if (!(n.backlinks || []).length) return;
  const box = el("section", "kasa-foot-links");
  box.append(el("h4", "", _("Linked mentions") + " · " + n.backlinks.length));
  for (const b of n.backlinks) box.append(kasaRef(b.path, b.line));
  page.append(box);
}

function kasaSearchTag(t) {
  KASA.query = "tag:" + t;
  const q = $("#kasaQuery");
  if (q) q.value = KASA.query;
  if (!KASA.leftOpen) { KASA.leftOpen = true; kasaPage().classList.remove("no-left"); }
  kasaSearch();
}

/* ------------------------------------------------------------------ editor */
function kasaEditor(tab) {
  const wrap = el("div", "kasa-edit-wrap");
  const ta = el("textarea", "kasa-editor");
  ta.id = "kasaEditor";
  ta.value = tab.draft != null ? tab.draft : tab.note.content;
  ta.spellcheck = false;
  ta.setAttribute("aria-label", _("Note text"));
  const grow = () => { ta.style.height = "auto"; ta.style.height = Math.max(320, ta.scrollHeight + 4) + "px"; };
  ta.addEventListener("input", () => {
    tab.draft = ta.value;
    const dirty = tab.draft !== tab.note.content;
    if (dirty !== !!tab.dirty) { tab.dirty = dirty; kasaDrawTabs(); }
    grow();
    clearTimeout(tab.timer);
    if (dirty) tab.timer = setTimeout(() => kasaSave(tab), 1200);  // Obsidian saves as you type
    kasaSuggest(ta);
  });
  ta.addEventListener("keydown", (e) => {
    if (kasaSuggestKey(e, ta)) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); kasaSave(tab); }
    if (e.key === "Tab" && !e.ctrlKey) {  // indent / outdent list items instead of leaving the editor
      e.preventDefault();
      const s = ta.selectionStart, v = ta.value, ls = v.lastIndexOf("\n", s - 1) + 1;
      if (e.shiftKey) { if (v.slice(ls, ls + 2) === "  ") { ta.setRangeText("", ls, ls + 2, "preserve"); } }
      else ta.setRangeText("  ", ls, ls, "preserve");
      ta.dispatchEvent(new Event("input"));
    }
    if (e.key === "Enter" && !e.shiftKey) {  // continue a list
      const s = ta.selectionStart, v = ta.value, ls = v.lastIndexOf("\n", s - 1) + 1, line = v.slice(ls, s);
      const m = line.match(/^(\s*)([-*+]|\d+[.)])(\s+\[[ xX]\])?\s+/);
      if (m) {
        e.preventDefault();
        if (line.trim() === m[0].trim()) { ta.setRangeText("", ls, s, "end"); }
        else {
          const num = /\d/.test(m[2]) ? (parseInt(m[2], 10) + 1) + m[2].slice(-1) : m[2];
          ta.setRangeText("\n" + m[1] + num + (m[3] ? " [ ]" : "") + " ", s, ta.selectionEnd, "end");
        }
        ta.dispatchEvent(new Event("input"));
      }
    }
  });
  ta.addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== ta) kasaSuggestClose(); }, 150));
  wrap.append(ta);
  setTimeout(() => { grow(); if (!document.activeElement || document.activeElement === document.body || document.activeElement.id === "kasaEdit") ta.focus(); }, 0);
  return wrap;
}

function kasaToggleMode() {
  const tab = kasaTab();
  if (!tab || tab.kind !== "note") return;
  if (tab.mode === "edit") { kasaFlush(tab).then(() => { tab.mode = "read"; kasaDrawMain(); kasaDrawRight(); }); }
  else { tab.mode = "edit"; kasaDrawMain(); }
}

async function kasaFlush(tab) {
  if (tab && tab.kind === "note" && tab.dirty) { clearTimeout(tab.timer); await kasaSave(tab); }
}

async function kasaSave(tab) {
  if (!tab || !tab.note || tab.draft == null) return;
  if (tab.saving) { tab.again = true; return; }  // what is typed meanwhile is saved right after
  const text = tab.draft;
  if (text === tab.note.content) { tab.dirty = false; return; }
  tab.saving = true;
  kasaBarStatus(tab);
  const r = await api("/api/kasa/save", { path: tab.path, content: text, sha256: tab.note.isNew ? null : tab.note.sha256 });
  tab.saving = false;
  if (r && r.conflict) {
    toast(_("The note changed since you opened it. Copy your text, reopen the note and edit again."));
    kasaBarStatus(tab);
    return;
  }
  if (!r || !r.ok) { toast((r && r.error) || _("Could not save")); kasaBarStatus(tab); return; }
  const fresh = await kasaFetch(tab.path, true);
  if (fresh && fresh.ok) { tab.note = fresh; }
  tab.dirty = tab.draft !== tab.note.content;
  if (!tab.dirty) tab.draft = null;
  else if (tab.again) { clearTimeout(tab.timer); tab.timer = setTimeout(() => kasaSave(tab), 300); }
  tab.again = false;
  tab.savedAt = Date.now();
  if (r.created || tab.note.isNew) await kasaLoad();
  KASA.graphData = null;
  kasaDrawTabs();
  kasaBarStatus(tab);
  if (kasaTab() === tab) { kasaDrawRight(); if (tab.mode !== "edit") kasaDrawMain(); }
}

function kasaBarStatus(tab) {
  if (kasaTab() !== tab) return;
  const bar = document.querySelector(".kasa-bar");
  if (!bar) return;
  const old = bar.querySelector(".kasa-status");
  const s = el("span", "kasa-status", tab.saving ? _("Saving…") : tab.dirty ? _("Not saved") : _("Saved"));
  if (old) old.replaceWith(s);
  else bar.insertBefore(s, bar.querySelector("#kasaAsk"));
}

/* [[ suggestions while typing */
function kasaCaret(ta) {  // pixel position of the caret: a mirror div with the same text up to it
  const m = el("div");
  const cs = getComputedStyle(ta);
  for (const p of ["fontFamily", "fontSize", "fontWeight", "lineHeight", "letterSpacing", "padding", "border", "boxSizing", "whiteSpace", "wordWrap", "tabSize"]) m.style[p] = cs[p];
  m.style.position = "absolute"; m.style.visibility = "hidden"; m.style.whiteSpace = "pre-wrap"; m.style.width = ta.clientWidth + "px";
  m.textContent = ta.value.slice(0, ta.selectionStart);
  const mark = el("span", "", "|");
  m.append(mark);
  document.body.append(m);
  const r = ta.getBoundingClientRect();
  const x = r.left + mark.offsetLeft - ta.scrollLeft, y = r.top + mark.offsetTop - ta.scrollTop;
  m.remove();
  return { x, y, h: parseFloat(cs.lineHeight) || 20 };
}

function kasaSuggest(ta) {
  const before = ta.value.slice(0, ta.selectionStart);
  const m = before.match(/\[\[([^\]\n|]*)$/);
  if (!m) { kasaSuggestClose(); return; }
  const q = m[1].toLowerCase();
  const items = KASA.notes.map((n) => ({ path: n.path, s: kasaScore(n.path, q) })).filter((x) => x.s > 0)
    .sort((a, b) => b.s - a.s).slice(0, 8);
  if (q && !items.some((x) => kasaStem(x.path).toLowerCase() === q)) items.push({ path: "", create: m[1] });
  if (!items.length) { kasaSuggestClose(); return; }
  let box = $("#kasaSuggest");
  if (!box) { box = el("div", "kasa-suggest"); box.id = "kasaSuggest"; box.setAttribute("role", "listbox"); document.body.append(box); }
  KASA.sugg = { items, i: 0, start: before.length - m[1].length };
  box.replaceChildren();
  items.forEach((it, i) => {
    const b = el("div", "kasa-sugg-item" + (i === 0 ? " on" : ""));
    b.setAttribute("role", "option");
    if (it.create) b.append(el("span", "kasa-sugg-name", _("Link to a new note: {name}", { name: it.create })));
    else b.append(el("span", "kasa-sugg-name", kasaLabel(kasaStem(it.path))), el("span", "kasa-sugg-path", kasaDirOf(it.path)));
    b.addEventListener("mousedown", (e) => { e.preventDefault(); KASA.sugg.i = i; kasaSuggestPick(ta); });
    box.append(b);
  });
  const c = kasaCaret(ta);
  box.style.left = Math.min(c.x, innerWidth - 340) + "px";
  box.style.top = (c.y + c.h + 4 + 260 > innerHeight ? c.y - 4 - Math.min(260, items.length * 40) : c.y + c.h + 4) + "px";
}

function kasaSuggestKey(e, ta) {
  const box = $("#kasaSuggest");
  if (!box || !KASA.sugg) return false;
  const n = KASA.sugg.items.length;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    KASA.sugg.i = (KASA.sugg.i + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
    [...box.children].forEach((c, i) => c.classList.toggle("on", i === KASA.sugg.i));
    return true;
  }
  if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); kasaSuggestPick(ta); return true; }
  if (e.key === "Escape") { e.preventDefault(); kasaSuggestClose(); return true; }
  return false;
}

function kasaSuggestPick(ta) {
  const it = KASA.sugg.items[KASA.sugg.i];
  const name = it.create || kasaStem(it.path);
  const after = ta.value.slice(ta.selectionStart);
  const close = after.startsWith("]]") ? "" : "]]";
  ta.setRangeText(name + close, KASA.sugg.start, ta.selectionStart, "end");
  if (!close) ta.selectionStart = ta.selectionEnd = ta.selectionStart + 2;
  kasaSuggestClose();
  ta.dispatchEvent(new Event("input"));
  kasaSuggestClose();
}

function kasaSuggestClose() { const b = $("#kasaSuggest"); if (b) b.remove(); KASA.sugg = null; }

function kasaScore(path, q) {  // fuzzy: every letter in order; name hits and early hits score higher
  if (!q) return 1;
  const name = kasaLabel(kasaStem(path)).toLowerCase() + " " + kasaStem(path).toLowerCase(), full = path.toLowerCase();
  if (name.includes(q)) return 100 - name.indexOf(q);
  if (full.includes(q)) return 50 - Math.min(40, full.indexOf(q) / 4);
  let i = 0, score = 10;
  for (const ch of q) { const j = full.indexOf(ch, i); if (j < 0) return 0; score -= Math.min(2, (j - i) / 10); i = j + 1; }
  return Math.max(0.5, score);
}


/* ================================================================== charts (Charts View blocks)
   The ```chartsview block format of caronchen/obsidian-chartsview-plugin (MIT): YAML with `type` (an AntV G2Plot
   chart), `data` (rows, a data file in the vault, or "wordcount:Note,Folder/") and `options`; Mix/MultiView take
   `data.<view>` / `options.<view>` pairs. Drawn by AntV G2Plot, loaded on first use. Unlike the plugin, option
   strings that look like functions are not run: a note is data, and ALICE or an import may have written it. */
const KASA_LIBS = {};
function kasaScript(src) {
  if (!KASA_LIBS[src]) KASA_LIBS[src] = new Promise((ok, fail) => {
    const s = document.createElement("script");
    s.src = src;
    s.onload = ok;
    s.onerror = () => { delete KASA_LIBS[src]; fail(new Error("could not load " + src)); };
    document.head.append(s);
  });
  return KASA_LIBS[src];
}

const KASA_FN = /^\s*function\s*.*\(.*\)\s*\{[\w\W]*\}\s*$/i;
function kasaNoFunctions(v, dropped) {  // option strings that look like JS functions are dropped, never evaluated
  if (typeof v === "string") { if (KASA_FN.test(v)) { dropped.push(v.slice(0, 40)); return undefined; } return v; }
  if (Array.isArray(v)) return v.map((x) => kasaNoFunctions(x, dropped));
  if (v && typeof v === "object") { const o = {}; for (const k in v) { const x = kasaNoFunctions(v[k], dropped); if (x !== undefined) o[k] = x; } return o; }
  return v;
}

const KASA_WORDS = /(?:[0-9]+(?:[.,][0-9]+)*|[-\p{L}\p{M}])+/gu;
function kasaWordCount(text, min) {
  const words = {};
  const body = String(text).replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, "").replace(/```[\s\S]*?```/g, " ")
    .replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_m, t, a) => a || t).replace(/https?:\/\/\S+/g, " ");
  for (const m of body.match(KASA_WORDS) || []) {
    const w = m.toLowerCase().replace(/^-+|-+$/g, "");
    if (w.length < 2 || /^\d/.test(w)) continue;
    words[w] = (words[w] || 0) + 1;
  }
  return Object.entries(words).map(([word, count]) => ({ word, count })).filter((x) => x.count >= (min || 1))
    .sort((a, b) => b.count - a.count).slice(0, 400);
}

async function kasaChartData(data, path, options) {
  if (typeof data !== "string") return data;
  if (data.startsWith("wordcount:")) {
    const want = data.slice(10).split(",").map((x) => x.trim()).filter(Boolean);
    const paths = !want.length ? [path] : KASA.notes.map((n) => n.path).filter((p) => want.some((w) =>
      (w.endsWith("/") && (p.startsWith(w) || p.includes("/" + w))) || kasaStem(p).toLowerCase() === w.toLowerCase()));
    if (!paths.length) throw new Error(_("No notes found for {what}", { what: data }));
    const texts = await Promise.all(paths.slice(0, 300).map((p) => kasaFetch(p).then((r) => (r && r.ok ? r.content : ""))));
    const min = typeof options.minWordCount === "number" ? options.minWordCount : 1;
    delete options.minWordCount;
    return kasaWordCount(texts.join("\n"), min);
  }
  if (data.startsWith("dataviewjs:")) throw new Error(_("Dataview queries are not supported here; put the rows or a CSV file in data."));
  const files = data.split(",").map((x) => x.trim()).filter(Boolean);
  const out = [];
  for (const f of files) {
    const r = await api("/api/kasa/data?path=" + encodeURIComponent(f));
    if (!r || !r.ok) throw new Error((r && r.error) || _("Could not read {file}", { file: f }));
    if (/\.json$/i.test(r.path)) out.push(JSON.parse(r.text));
    else out.push(Papa.parse(r.text, { header: true, skipEmptyLines: true, comments: false, dynamicTyping: true }).data);
  }
  return out.length === 1 ? out[0] : out;
}

function kasaDark() {
  const c = getComputedStyle(document.body).backgroundColor.match(/\d+/g);
  return !!c && (0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]) < 128;
}

async function kasaChart(holder, text, path) {
  holder.replaceChildren(el("div", "kasa-chart-wait", _("Drawing the chart…")));
  const fail = (msg) => { holder.replaceChildren(el("div", "kasa-chart-error", _("Chart: {error}", { error: msg }))); };
  holder._kasaChart = { text, path };
  try {
    await Promise.all([kasaScript(aliceAt("/static/js-yaml.min.js")), kasaScript(aliceAt("/static/papaparse.min.js")), kasaScript(aliceAt("/static/g2plot.min.js"))]);
    const spec = jsyaml.load(text) || {};
    const type = String(spec.type || "").trim();
    const Plot = window.G2Plot && G2Plot[type];
    if (!type || typeof Plot !== "function" || /^[a-z]/.test(type)) {
      throw new Error(_("Unsupported chart type {type}", { type: type || "?" }));
    }
    const dropped = [];
    let options = kasaNoFunctions(spec.options || {}, dropped);
    let config;
    if (type === "Mix" || type === "MultiView") {
      const views = {};
      for (const key of Object.keys(spec)) {
        const m = key.match(/^(data|options)\.(.+)$/);
        if (m) (views[m[2]] = views[m[2]] || {})[m[1]] = spec[key];
      }
      const list = [];
      for (const v of Object.values(views)) {
        const vo = kasaNoFunctions(v.options || {}, dropped);
        list.push({ data: v.data !== undefined ? await kasaChartData(v.data, path, vo) : spec.data, ...vo });
      }
      config = { views: list, ...options };
    } else {
      config = { data: await kasaChartData(spec.data, path, options), ...options };
    }
    if (type === "Stock" && config.xField && Array.isArray(config.data)
        && config.data.some((r) => typeof r[config.xField] === "string" && /T|\d{1,2}:\d{2}/.test(r[config.xField]))) {
      config.meta = config.meta || {};
      config.meta[config.xField] = Object.assign({ mask: "YYYY-MM-DD HH:mm" }, config.meta[config.xField]);
    }
    const dark = kasaDark();
    config.theme = config.theme || (dark ? "dark" : "default");
    // The theme's own background would sit as a box on the note: keep the note's. (The UMD build has getTheme on G2.)
    const getTheme = G2Plot.getTheme || (G2Plot.G2 && G2Plot.G2.getTheme);
    if (typeof config.theme === "string" && typeof getTheme === "function") config.theme = { ...getTheme(config.theme), background: "transparent" };
    config.autoFit = config.autoFit !== false;
    config.appendPadding = config.appendPadding || [10, 10, 10, 10];
    holder.replaceChildren();
    const box = el("div", "kasa-chart-box");
    if (config.height) box.style.height = config.height + "px";
    holder.append(box);
    const plot = new Plot(box, config);
    plot.render();
    (KASA.charts = KASA.charts || []).push(plot);
    holder._kasaChart.plot = plot;
    const bar = el("div", "kasa-chart-bar");
    if (dropped.length) bar.append(el("span", "kasa-chart-note", _("Functions in the options are not run here.")));
    const save = el("button", "kasa-mini", _("Save as PNG"));
    save.addEventListener("click", () => {
      const canvas = box.querySelector("canvas");
      if (!canvas) return;
      // Like the other downloads in the app: a blob: URL on a link that is in the page. A data: URL on a
      // detached link did nothing in the desktop window.
      canvas.toBlob((blob) => {
        if (!blob) return;
        const url = URL.createObjectURL(blob);
        const a = el("a");
        a.href = url;
        a.download = (kasaStem(path) || "chart") + "-" + type + ".png";
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
      }, "image/png");
    });
    bar.append(save);
    holder.append(bar);
  } catch (e) {
    fail(String((e && e.message) || e).slice(0, 300));
  }
}

// Light/dark switched (mode.js sets <html data-mode>): draw the charts on screen again in the new colours.
new MutationObserver(() => {
  for (const holder of document.querySelectorAll(".kasa-chart")) {
    const c = holder._kasaChart;
    if (!c) continue;
    if (c.plot) {
      try { c.plot.destroy(); } catch { /* already gone */ }
      KASA.charts = (KASA.charts || []).filter((p) => p !== c.plot);
    }
    kasaChart(holder, c.text, c.path);
  }
}).observe(document.documentElement, { attributes: true, attributeFilter: ["data-mode"] });

const KASA_CHART_TEMPLATES = {
  Pie: "type: Pie\n\ndata:\n  - type: \"A\"\n    value: 27\n  - type: \"B\"\n    value: 25\n  - type: \"C\"\n    value: 18\n\noptions:\n  angleField: \"value\"\n  colorField: \"type\"\n  radius: 0.8\n",
  Column: "type: Column\n\ndata:\n  - month: \"Jan\"\n    value: 12\n  - month: \"Feb\"\n    value: 18\n  - month: \"Mar\"\n    value: 9\n\noptions:\n  xField: \"month\"\n  yField: \"value\"\n",
  Line: "type: Line\n\ndata:\n  - day: \"Mon\"\n    value: 3\n  - day: \"Tue\"\n    value: 5\n  - day: \"Wed\"\n    value: 4\n\noptions:\n  xField: \"day\"\n  yField: \"value\"\n  smooth: true\n",
  WordCloud: "type: WordCloud\n\ndata: \"wordcount:\"\n\noptions:\n  wordField: \"word\"\n  weightField: \"count\"\n  colorField: \"count\"\n  minWordCount: 2\n",
  Radar: "type: Radar\n\ndata:\n  - item: \"Speed\"\n    score: 70\n  - item: \"Range\"\n    score: 60\n  - item: \"Agility\"\n    score: 85\n\noptions:\n  xField: \"item\"\n  yField: \"score\"\n  area: {}\n",
};

function kasaInsertChart(type) {
  const tab = kasaTab();
  if (!tab || tab.kind !== "note") return;
  const go = () => {
    const ta = $("#kasaEditor");
    if (!ta) return;
    const block = "\n```chartsview\n" + KASA_CHART_TEMPLATES[type] + "```\n";
    ta.focus();
    ta.setRangeText(block, ta.selectionStart, ta.selectionEnd, "end");
    ta.dispatchEvent(new Event("input"));
  };
  if (tab.mode !== "edit") { tab.mode = "edit"; kasaDrawMain(); setTimeout(go, 30); } else go();
}

/* ================================================================== quick switcher + commands */
function kasaModal(placeholder, source, onPick, footer) {
  document.querySelectorAll(".kasa-modal-bg").forEach((m) => m.remove());
  const bg = el("div", "kasa-modal-bg");
  const box = el("div", "kasa-modal");
  box.setAttribute("role", "dialog");
  const inp = el("input", "kasa-modal-input");
  inp.placeholder = placeholder;
  inp.setAttribute("aria-label", placeholder);
  const list = el("div", "kasa-modal-list");
  list.setAttribute("role", "listbox");
  box.append(inp, list);
  if (footer) box.append(el("div", "kasa-modal-foot", footer));
  bg.append(box);
  document.body.append(bg);
  let items = [], i = 0;
  const draw = () => {
    items = source(inp.value);
    i = Math.min(i, Math.max(0, items.length - 1));
    list.replaceChildren();
    items.forEach((it, k) => {
      const row = el("div", "kasa-modal-item" + (k === i ? " on" : ""));
      row.setAttribute("role", "option");
      row.append(el("span", "kasa-modal-name", it.label));
      if (it.hint) row.append(el("span", "kasa-modal-hint", it.hint));
      row.addEventListener("mousemove", () => { if (i !== k) { i = k; [...list.children].forEach((c, j) => c.classList.toggle("on", j === i)); } });
      row.addEventListener("click", (e) => { bg.remove(); onPick(it, e); });
      list.append(row);
    });
    if (!items.length) list.append(el("div", "kasa-empty", _("Nothing found")));
  };
  inp.addEventListener("input", () => { i = 0; draw(); });
  inp.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!items.length) return;
      i = (i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
      [...list.children].forEach((c, j) => c.classList.toggle("on", j === i));
      list.children[i].scrollIntoView({ block: "nearest" });
    }
    if (e.key === "Enter") { e.preventDefault(); const it = items[i]; bg.remove(); if (it) onPick(it, e); else onPick({ text: inp.value }, e); }
    if (e.key === "Escape") bg.remove();
  });
  bg.addEventListener("mousedown", (e) => { if (e.target === bg) bg.remove(); });
  draw();
  inp.focus();
}

function kasaSwitcher(opts) {
  opts = opts || {};
  kasaModal(_("Find or create a note…"), (q) => {
    const s = q.trim().toLowerCase();
    const recent = KASA.tabs.filter((t) => t.kind === "note").map((t) => t.path);
    const items = KASA.notes.map((n) => ({ path: n.path, s: kasaScore(n.path, s) + (recent.includes(n.path) ? 5 : 0) }))
      .filter((x) => x.s > 0).sort((a, b) => b.s - a.s).slice(0, 40)
      .map((x) => ({ path: x.path, label: kasaLabel(kasaStem(x.path)), hint: kasaDirOf(x.path) }));
    if (s && !KASA.notes.some((n) => kasaStem(n.path).toLowerCase() === s)) items.push({ create: q.trim(), label: _("Create note: {name}", { name: q.trim() }), hint: "Shift+Enter" });
    return items;
  }, (it, e) => {
    if (it.create || (e && e.shiftKey && it.text)) return kasaNewNote("", it.create || it.text);
    if (it.path) kasaOpen(it.path, { newTab: opts.newTab || (e && (e.ctrlKey || e.metaKey)) });
  }, _("↑↓ choose · Enter open · Ctrl+Enter new tab · Shift+Enter create"));
}

function kasaCommands() {
  const tab = kasaTab();
  const c = [
    [_("New note"), kasaKey("Ctrl+N"), () => kasaNewNote()],
    [_("Go to a note"), "Ctrl+O", () => kasaSwitcher()],
    [_("Open graph view"), "Ctrl+G", () => kasaOpenGraph()],
    [_("Search memory"), "Ctrl+Shift+F", () => { KASA.leftOpen = true; kasaPage().classList.remove("no-left"); const q = $("#kasaQuery"); if (q) q.focus(); }],
    [_("Toggle the file list"), "", () => { KASA.leftOpen = !KASA.leftOpen; kasaDraw(); }],
    [_("Toggle the side panel"), "", () => { KASA.rightOpen = !KASA.rightOpen; kasaDraw(); }],
    [_("Memory care: tidy now"), "", () => kasaCareRun()],
    [_("Memory care: show runs"), "", () => kasaRightTab("care")],
  ];
  if (tab && tab.kind === "note") c.splice(1, 0,
    [_("Toggle reading / editing"), "Ctrl+E", kasaToggleMode],
    [_("Ask ALICE about this note"), "", () => kasaAsk(tab.path)],
    [_("Show this note in the graph"), "", () => kasaOpenGraph(tab.path)],
    [_("Show the local graph"), "", () => kasaRightTab("local")],
    [_("Show the outline"), "", () => kasaRightTab("outline")],
    [_("Copy link to this note"), "", () => { copyText("[[" + kasaStem(tab.path) + "]]"); toast(_("Link copied")); }],
    [_("Rename this note"), "", () => { const t = $("#kasaTitle"); if (t) { t.focus(); document.getSelection().selectAllChildren(t); } }],
    [_("Delete this note"), "", () => kasaDelete(tab.path)],
    [_("Close this tab"), kasaKey("Ctrl+W"), () => kasaCloseTab(KASA.active)],
    ...Object.keys(KASA_CHART_TEMPLATES).map((t) => [_("Insert chart: {type}", { type: t }), "", () => kasaInsertChart(t)]));
  return c;
}

function kasaPalette() {
  kasaModal(_("Type a command…"), (q) => {
    const s = q.trim().toLowerCase();
    return kasaCommands().filter(([l]) => !s || l.toLowerCase().includes(s)).map(([label, key, fn]) => ({ label, hint: key, fn }));
  }, (it) => { if (it.fn) it.fn(); });
}

/* ================================================================== new note, Ask ALICE */
async function kasaNewNote(folder, name) {
  const tab = kasaTab();
  // like Obsidian's "default location for new notes": notes/, unless made from a folder's menu
  folder = folder != null && folder !== "" ? folder : "notes";
  let base = (name || _("Untitled")).replace(/[\\:*?"<>|#^[\]]/g, "").trim() || _("Untitled");
  if (base.includes("/")) { folder = kasaDirOf(base); base = base.split("/").pop(); }
  let path = (folder ? folder + "/" : "") + base + ".md", k = 1;
  while (KASA.notes.some((n) => n.path.toLowerCase() === path.toLowerCase())) path = (folder ? folder + "/" : "") + base + " " + (k++) + ".md";
  const r = await api("/api/kasa/save", { path, content: "", sha256: null });
  if (!r || !r.ok) { toast((r && r.error) || _("Could not create the note")); return; }
  await kasaLoad();
  kasaDrawSide();
  await kasaOpen(path, { newTab: !!(tab && tab.kind === "note" && tab.dirty), mode: "edit" });
  if (!name) { const t = $("#kasaTitle"); if (t) { t.focus(); document.getSelection().selectAllChildren(t); } }
}

function kasaAsk(path) {
  if (!path) return;
  goSection("chat");
  const inp = $("#input");
  if (!inp) return;
  inp.value = _("About my memory note \"{path}\": ", { path });
  inp.dispatchEvent(new Event("input"));
  inp.focus();
  inp.setSelectionRange(inp.value.length, inp.value.length);
}

/* ================================================================== right panel */
function kasaRightTab(name) {
  KASA.right = name;
  if (!KASA.rightOpen) { KASA.rightOpen = true; kasaPage().classList.remove("no-right"); kasaDrawTabs(); }
  kasaDrawRight();
}

function kasaRef(path, line, extra) {
  const a = el("div", "kasa-ref");
  a.tabIndex = 0;
  const name = el("span", "kasa-ref-name", kasaLabel(kasaStem(path)));
  a.append(name);
  if (line) a.append(el("span", "kasa-ref-line", line.replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_m, t, al) => al || t)));
  if (extra) a.append(extra);
  a.addEventListener("click", (e) => { if (e.target.closest("button")) return; kasaOpen(path, { newTab: e.ctrlKey || e.metaKey }); });
  a.addEventListener("keydown", (e) => { if (e.key === "Enter") kasaOpen(path); });
  a.addEventListener("contextmenu", (e) => kasaFileMenu(e, path));
  return a;
}

function kasaDrawRight() {
  const side = $("#kasaRight");
  if (!side) return;
  if (KASA.local) { KASA.local.stop(); KASA.local = null; }
  side.replaceChildren();
  const tabs = el("div", "kasa-rtabs");
  tabs.setAttribute("role", "tablist");
  const list = [["links", "links", _("Links")], ["outline", "outline", _("Outline")], ["tags", "tag", _("Tags")],
    ["local", "graph", _("Local graph")], ["care", "care", _("Memory care")]];
  for (const [id, icon, label] of list) {
    const b = el("button", "kasa-icon-btn" + (KASA.right === id ? " on" : ""));
    b.title = label; b.setAttribute("aria-label", label);
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(KASA.right === id));
    b.id = "kasaR-" + id;
    b.append(kic(icon));
    b.addEventListener("click", () => kasaRightTab(id));
    tabs.append(b);
  }
  side.append(tabs);
  const body = el("div", "kasa-rbody");
  side.append(body);
  const tab = kasaTab();
  const n = tab && tab.kind === "note" ? tab.note : null;
  const title = (t) => body.append(el("h3", "kasa-rtitle", t));
  if (KASA.right === "care") { kasaCarePanel(body); return; }
  if (KASA.right === "tags") { kasaTagsPanel(body); return; }
  if (!n || n.missing) { body.append(el("p", "kasa-empty", _("Open a note to see its links."))); return; }
  if (KASA.right === "links") {
    const sec = (label, items, make, empty) => {
      const box = el("details", "kasa-panel");
      box.open = true;
      box.append(el("summary", "", label + " · " + items.length));
      if (!items.length) box.append(el("p", "kasa-empty", empty));
      for (const it of items) box.append(make(it));
      body.append(box);
    };
    sec(_("Linked mentions"), n.backlinks || [], (b) => kasaRef(b.path, b.line), _("No backlinks found."));
    sec(_("Unlinked mentions"), n.mentions || [], (m) => {
      const link = el("button", "kasa-mini", _("Link"));
      link.title = _("Turn this mention into a [[link]]");
      link.addEventListener("click", () => kasaLinkMention(m.path, n.path));
      return kasaRef(m.path, m.line, link);
    }, _("No unlinked mentions found."));
    const out = [], seen = new Set();
    for (const l of n.links || []) { const k = l.path || l.target; if (!seen.has(k)) { seen.add(k); out.push(l); } }
    sec(_("Outgoing links"), out, (l) => {
      if (l.path) return kasaRef(l.path, "");
      const a = el("div", "kasa-ref missing");
      a.append(el("span", "kasa-ref-name", l.target), el("span", "kasa-ref-line", _("Not created yet — click to create")));
      a.addEventListener("click", () => kasaNewNote("", l.target));
      return a;
    }, _("No outgoing links."));
    if (n.mtime) body.append(el("p", "kasa-meta", _("Changed {when}", { when: new Date(n.mtime * 1000).toLocaleString() }) + " · " + _("{n} words", { n: (n.content.match(/\S+/g) || []).length })));
    return;
  }
  if (KASA.right === "outline") {
    title(_("Outline"));
    const hs = [];
    let fence = false;
    for (const line of String(n.content).replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, "").split("\n")) {
      if (/^\s*```/.test(line)) fence = !fence;
      const m = !fence && line.match(/^(#{1,6})\s+(.+?)\s*#*\s*$/);
      if (m) hs.push({ level: m[1].length, text: m[2].replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_x, t, al) => al || t) });
    }
    if (!hs.length) body.append(el("p", "kasa-empty", _("No headings in this note.")));
    const min = Math.min(...hs.map((h) => h.level));
    for (const h of hs) {
      const b = el("button", "kasa-outline-item", h.text);
      b.style.paddingInlineStart = (8 + (h.level - min) * 14) + "px";
      b.addEventListener("click", () => { if (tab.mode === "edit") { tab.heading = h.text; kasaToggleMode(); } else kasaScrollToHeading(h.text); });
      body.append(b);
    }
    return;
  }
  if (KASA.right === "local") {
    const head = el("div", "kasa-rhead");
    head.append(el("h3", "kasa-rtitle", _("Local graph")));
    const seg = el("div", "kasa-seg");
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", _("Depth"));
    for (const d of [1, 2, 3]) {
      const b = el("button", "kasa-seg-btn" + (KASA.gset.depth === d ? " on" : ""), String(d));
      b.title = _("Depth {n}", { n: d });
      b.setAttribute("aria-pressed", String(KASA.gset.depth === d));
      b.addEventListener("click", () => { KASA.gset.depth = d; kasaSaveGset(); kasaDrawRight(); });
      seg.append(b);
    }
    head.append(seg);
    body.append(head);
    const box = el("div", "kasa-local");
    body.append(box);
    const tools = el("div", "kasa-local-tools");
    const tool = (icon, label, fn, id) => { const b = el("button", "kasa-icon-btn"); b.title = label; b.setAttribute("aria-label", label); b.id = id; b.append(kic(icon)); b.addEventListener("click", fn); tools.append(b); };
    tool("fit", _("Fit to screen"), () => KASA.local && KASA.local.fit(true), "kasaLocalFit");
    tool("expand", _("Open in graph view"), () => kasaOpenGraph(n.path), "kasaLocalExpand");
    box.append(tools);
    kasaGraphData().then((g) => { if (box.isConnected) KASA.local = kasaGraphView(box, g, { local: n.path, depth: KASA.gset.depth, compact: true }); });
  }
}

async function kasaLinkMention(other, target) {
  const r = await kasaFetch(other, true);
  if (!r || !r.ok) return;
  const stem = kasaStem(target);
  const re = new RegExp("(?<![\\p{L}\\p{N}_\\[|/])(" + stem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")(?![\\p{L}\\p{N}_\\]])", "iu");
  // only outside existing [[links]]: split on them and change the first plain hit
  const parts = r.content.split(/(\[\[[^\]]*\]\])/);
  let done = false;
  const out = parts.map((p) => {
    if (done || p.startsWith("[[")) return p;
    return p.replace(re, (m) => { done = true; return m === stem ? "[[" + stem + "]]" : "[[" + stem + "|" + m + "]]"; });
  }).join("");
  if (!done) { toast(_("The mention is gone")); return; }
  const s = await api("/api/kasa/save", { path: other, content: out, sha256: r.sha256 });
  if (!s || !s.ok) { toast((s && s.error) || _("Could not save")); return; }
  toast(_("Linked"));
  KASA.cache.delete(other);
  KASA.graphData = null;
  const tab = kasaTab();
  if (tab && tab.kind === "note") { tab.note = null; kasaShowTab(); }
}

async function kasaTagsPanel(body) {
  body.append(el("h3", "kasa-rtitle", _("Tags")));
  const g = await kasaGraphData();
  const counts = {};
  for (const n of g.nodes) for (const t of n.tags || []) counts[t] = (counts[t] || 0) + 1;
  const tags = Object.entries(counts).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  if (!tags.length) body.append(el("p", "kasa-empty", _("No tags yet.")));
  for (const [t, c] of tags) {
    const b = el("button", "kasa-tagrow");
    b.append(el("span", "", "#" + t), el("span", "kasa-count", String(c)));
    b.addEventListener("click", () => kasaSearchTag(t));
    body.append(b);
  }
}

/* ------------------------------------------------------------------ memory care (night maintenance) */
async function kasaCarePanel(body) {
  const head = el("div", "kasa-rhead");
  head.append(el("h3", "kasa-rtitle", _("Memory care")));
  const run = el("button", "kasa-mini", _("Tidy now"));
  run.id = "kasaCareRun";
  run.title = _("ALICE checks the vault and fixes what is clearly safe; everything can be undone.");
  run.addEventListener("click", kasaCareRun);
  head.append(run);
  body.append(head);
  body.append(el("p", "kasa-care-note", _("Every night ALICE checks its memory: broken links, duplicates, stale items. It saves a full copy first, changes at most a few notes, and asks you about anything it should not decide.")));
  if (KASA.careRunning) body.append(el("p", "kasa-empty", _("ALICE is tidying the memory…")));
  const r = await api("/api/kasa/care");
  const runs = (r && r.runs) || [];
  if (!runs.length) { body.append(el("p", "kasa-empty", _("No care runs yet."))); return; }
  const label = { clean: _("All in order"), changed: _("Fixed"), nothing_changed: _("Nothing changed"), rolled_back: _("Rolled back") };
  for (const run of runs) {
    const card = el("div", "kasa-care" + (run.undone ? " undone" : ""));
    const top = el("div", "kasa-care-top");
    top.append(el("span", "kasa-care-when", new Date(run.at * 1000).toLocaleString()),
      el("span", "kasa-care-state " + run.status, run.undone ? _("Undone") : label[run.status] || run.status));
    card.append(top);
    if (run.summary) card.append(el("p", "kasa-care-sum", run.summary));
    if (run.reason) card.append(el("p", "kasa-care-sum", run.reason));
    for (const c of run.changes || []) {
      const row = el("button", "kasa-care-file");
      row.append(el("span", "kasa-care-kind " + c.kind, c.kind === "created" ? "+" : "~"), el("span", "", kasaLabel(kasaStem(c.path))));
      row.title = c.path;
      row.addEventListener("click", () => kasaOpen(c.path));
      card.append(row);
    }
    for (const q of run.questions || []) {
      const qb = el("div", "kasa-care-q");
      qb.append(el("span", "", "? " + q));
      const ans = el("button", "kasa-mini", _("Answer"));
      ans.addEventListener("click", () => { goSection("chat"); const inp = $("#input"); if (inp) { inp.value = _("About the memory care question \"{q}\": ", { q }); inp.dispatchEvent(new Event("input")); inp.focus(); } });
      qb.append(ans);
      card.append(qb);
    }
    if ((run.changes || []).length && !run.undone) {
      const u = el("button", "kasa-mini danger");
      u.append(kic("undo"), el("span", "", _("Undo this run")));
      u.addEventListener("click", async () => {
        if (!confirm(_("Put back the {n} notes this run changed? Notes edited since then are left as they are.", { n: run.changes.length }))) return;
        const x = await api("/api/kasa/care/undo", { id: run.id });
        if (!x || !x.ok) { toast((x && x.error) || _("Could not undo")); return; }
        toast(x.skipped && x.skipped.length ? _("Undone; {n} notes were edited since and stay as they are", { n: x.skipped.length }) : _("Undone"));
        KASA.cache.clear(); KASA.graphData = null;
        await kasaLoad(); kasaDrawSide();
        const tab = kasaTab(); if (tab && tab.kind === "note") tab.note = null;
        kasaShowTab();
      });
      card.append(u);
    }
    body.append(card);
  }
}

async function kasaCareRun() {
  KASA.careRunning = true;
  const r = await api("/api/kasa/care/run", {});
  if (!r || !r.ok) { KASA.careRunning = false; toast((r && r.error) || _("Could not start")); return; }
  toast(_("ALICE is tidying the memory…"));
  kasaRightTab("care");
}

/* ================================================================== graph */
function kasaSaveGset() { try { localStorage.setItem("kasa.graph", JSON.stringify(KASA.gset)); } catch { /* private mode */ } }

// Folder colours in the app's quiet register: its orange, blue, green and yellow first, then softer neighbours.
const KASA_PALETTE = ["#d97757", "#257de0", "#3a9a5b", "#c08a1e", "#8b6fcb", "#c4566d", "#2e9aa6", "#7d8794", "#a9744f", "#5f8f3a"];

function kasaGraphTab(main, tab) {
  const wrap = el("div", "kasa-graph");
  main.append(wrap);
  const box = el("div", "kasa-graph-canvas");
  wrap.append(box);
  kasaGraphData(true).then((g) => {
    if (!box.isConnected) return;
    KASA.view = kasaGraphView(box, g, { focus: tab.focus });
    tab.focus = "";
    wrap.append(kasaGraphControls(wrap));
  });
}

function kasaGraphControls(wrap) {
  const s = KASA.gset;
  const panel = el("div", "kasa-gctl" + (KASA.gctlOpen ? " open" : ""));
  const top = el("div", "kasa-gctl-top");
  const tog = el("button", "kasa-icon-btn");
  tog.title = _("Graph settings");
  tog.setAttribute("aria-label", _("Graph settings"));
  tog.id = "kasaGctl";
  tog.append(kic("gear"));
  tog.addEventListener("click", () => { KASA.gctlOpen = !KASA.gctlOpen; panel.classList.toggle("open", KASA.gctlOpen); });
  const tool = (icon, label, fn, id) => { const b = el("button", "kasa-icon-btn"); b.title = label; b.setAttribute("aria-label", label); if (id) b.id = id; b.append(kic(icon)); b.addEventListener("click", fn); top.append(b); };
  tool("zoomIn", _("Zoom in"), () => KASA.view && KASA.view.zoomBy(1.3), "kasaZoomIn");
  tool("zoomOut", _("Zoom out"), () => KASA.view && KASA.view.zoomBy(1 / 1.3), "kasaZoomOut");
  tool("fit", _("Fit to screen"), () => KASA.view && KASA.view.fit(true), "kasaFit");
  tool("play", _("Animate"), () => KASA.view && KASA.view.animate(), "kasaAnimate");
  top.append(tog);
  panel.append(top);
  const body = el("div", "kasa-gctl-body");
  const group = (name) => { const d = el("details", "kasa-gsec"); d.open = true; d.append(el("summary", "", name)); body.append(d); return d; };
  const apply = (rebuild) => { kasaSaveGset(); if (KASA.view) KASA.view.update(rebuild); };
  const f = group(_("Filters"));
  const q = el("input", "kasa-gsearch");
  q.type = "search"; q.placeholder = _("Search notes…"); q.value = s.filter;
  q.addEventListener("input", () => { s.filter = q.value; apply(true); });
  f.append(q);
  const check = (sec, key, label) => {
    const l = el("label", "kasa-gcheck");
    const c = el("input"); c.type = "checkbox"; c.checked = !!s[key];
    c.addEventListener("change", () => { s[key] = c.checked; apply(true); });
    l.append(el("span", "", label), c);
    sec.append(l);
  };
  check(f, "tags", _("Tags"));
  check(f, "orphans", _("Orphans"));
  const gr = group(_("Groups"));
  check(gr, "groups", _("Color by folder"));
  const legend = el("div", "kasa-legend");
  legend.id = "kasaLegend";
  gr.append(legend);
  const slider = (sec, key, label, min, max, step, rebuild) => {
    const l = el("label", "kasa-gslider");
    const r = el("input"); r.type = "range"; r.min = min; r.max = max; r.step = step; r.value = s[key];
    r.addEventListener("input", () => { s[key] = +r.value; apply(rebuild); });
    l.append(el("span", "", label), r);
    sec.append(l);
  };
  const d = group(_("Display"));
  check(d, "arrows", _("Arrows"));
  slider(d, "labels", _("Text fade threshold"), 0.2, 3, 0.05);
  slider(d, "size", _("Node size"), 0.4, 3, 0.05);
  slider(d, "line", _("Link thickness"), 0.2, 4, 0.1);
  const fo = group(_("Forces"));
  slider(fo, "center", _("Center force"), 0, 1, 0.01);
  slider(fo, "repel", _("Repel force"), 0, 4, 0.05);
  slider(fo, "link", _("Link force"), 0, 2, 0.02);
  slider(fo, "dist", _("Link distance"), 20, 300, 1);
  panel.append(body);
  setTimeout(() => KASA.view && KASA.view.legend(), 0);
  return panel;
}

/* A force-directed graph on a canvas, in the manner of d3-force (many-body repulsion, link springs, centering,
   velocity decay, cooling alpha). Zoom with the wheel or pinch, pan by dragging the background, drag nodes (they
   stay where dropped until double-clicked), hover to light up a note's neighbours, click to open. */
function kasaGraphView(box, data, opts) {
  opts = opts || {};
  const S = KASA.gset;
  const cv = el("canvas");
  cv.className = "kasa-cv";
  cv.tabIndex = 0;
  cv.setAttribute("aria-label", _("Graph of the notes and their links"));
  box.append(cv);
  const ctx = cv.getContext("2d");
  const tip = el("div", "kasa-gtip");
  tip.hidden = true;  // shown on hover only (it used to sit as an empty dark bar in the corner)
  box.append(tip);
  let W = 1, H = 1, dpr = 1;
  let nodes = [], edges = [], byId = {}, folders = [];
  const T = { k: 1, x: 0, y: 0 };
  let alpha = 1, alphaTarget = 0, raf = 0, hover = null, drag = null, pan = null, dirty = true, stopped = false, fitted = false;
  let userView = false;  // until the user zooms or pans, the view keeps following the layout as it settles
  let byDeg = [];
  const posMemo = KASA.posMemo || (KASA.posMemo = new Map());

  // the app's own tokens (atelier.css), so the graph reads like the rest of the app in light and dark.
  const css = (v, d) => (getComputedStyle(box).getPropertyValue(v).trim() || d);
  const colors = () => {
    const dark = kasaDark();
    return {
      ink: css("--at-text-2", dark ? "rgba(255,255,255,.57)" : "rgba(0,0,0,.6)"),
      node: dark ? "#8a8a8a" : "#9b9b9b",
      line: dark ? "rgba(255,255,255,.16)" : "rgba(0,0,0,.14)",
      text: css("--at-text", dark ? "rgba(255,255,255,.93)" : "rgba(0,0,0,.9)"),
      bg: css("--at-surface", dark ? "#191919" : "#fff"),
      accent: css("--at-primary", dark ? "#efefef" : "#191919"),
      font: getComputedStyle(document.body).fontFamily || "system-ui, sans-serif",
    };
  };
  let C = colors();

  function build() {
    const old = Object.fromEntries(nodes.map((n) => [n.id, n]));
    const filt = (opts.compact ? "" : S.filter || "").trim().toLowerCase();
    let ns = data.nodes.map((n) => ({ id: n.id, name: n.name, folder: n.folder || "", tags: n.tags || [], kind: "note" }));
    let es = data.edges.map((e) => [e.from, e.to]);
    if (S.tags && !opts.compact) {
      const tags = new Set();
      for (const n of ns) for (const t of n.tags) { tags.add(t); es.push([n.id, "#" + t]); }
      for (const t of tags) ns.push({ id: "#" + t, name: "#" + t, folder: "#", tags: [], kind: "tag" });
    }
    if (opts.local) {  // the neighbourhood of one note, up to depth
      const adj = {};
      for (const [a, b] of es) { (adj[a] = adj[a] || []).push(b); (adj[b] = adj[b] || []).push(a); }
      const keep = new Set([opts.local]);
      let ring = [opts.local];
      for (let d = 0; d < (opts.depth || 1); d++) {
        const next = [];
        for (const x of ring) for (const y of adj[x] || []) if (!keep.has(y)) { keep.add(y); next.push(y); }
        ring = next;
      }
      ns = ns.filter((n) => keep.has(n.id));
    }
    if (filt) {
      const keep = new Set(ns.filter((n) => (n.name + " " + n.id).toLowerCase().includes(filt)).map((n) => n.id));
      ns = ns.filter((n) => keep.has(n.id));
    }
    const ids = new Set(ns.map((n) => n.id));
    es = es.filter(([a, b]) => ids.has(a) && ids.has(b) && a !== b);
    const deg = {};
    for (const [a, b] of es) { deg[a] = (deg[a] || 0) + 1; deg[b] = (deg[b] || 0) + 1; }
    if (!S.orphans && !opts.local) ns = ns.filter((n) => deg[n.id]);
    folders = [...new Set(ns.filter((n) => n.kind === "note").map((n) => n.folder))].sort();
    nodes = ns.map((n, i) => {
      const was = old[n.id] || posMemo.get((opts.local ? "L:" : "") + n.id);
      const r = 10 * Math.sqrt(0.5 + i), a = i * Math.PI * (3 - Math.sqrt(5));  // phyllotaxis, as d3 seeds it
      return Object.assign(n, { deg: deg[n.id] || 0, x: was ? was.x : r * Math.cos(a), y: was ? was.y : r * Math.sin(a), vx: 0, vy: 0, fx: was && was.fx != null ? was.fx : null, fy: was && was.fy != null ? was.fy : null });
    });
    byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
    edges = es.map(([a, b]) => [byId[a], byId[b]]);
    for (const n of nodes) n.nb = new Set();
    for (const [a, b] of edges) { a.nb.add(b); b.nb.add(a); }
    const count = {};
    for (const [a, b] of edges) { count[a.id] = (count[a.id] || 0) + 1; count[b.id] = (count[b.id] || 0) + 1; }
    for (const e of edges) { e.bias = count[e[0].id] / (count[e[0].id] + count[e[1].id]); e.str = 1 / Math.min(count[e[0].id], count[e[1].id]); }
    byDeg = nodes.slice().sort((a, b) => b.deg - a.deg);  // labels are placed hubs first
    byDeg.forEach((n, i) => { n.rank = i; });
  }

  // nodes grow slower than the zoom, as in Obsidian: zoomed in they do not swallow the screen
  const radius = (n) => (n.kind === "tag" ? 3 : (2.5 + Math.sqrt(n.deg) * 1.6)) * S.size * (opts.compact ? 0.9 : 1) / Math.pow(Math.max(T.k, 0.2), 0.55);
  const color = (n) => {
    if (n.kind === "tag") return "#9aa0a6";
    if (opts.local && n.id === opts.local) return C.accent;
    if (!S.groups) return C.node;
    return KASA_PALETTE[folders.indexOf(n.folder) % KASA_PALETTE.length];
  };

  function tick() {
    alpha += (alphaTarget - alpha) * 0.0228;
    const a = alpha;
    // links: springs toward the link distance
    const dist = S.dist * (opts.compact ? 0.6 : 1);
    for (const e of edges) {
      const s = e[0], t = e[1];
      let x = t.x + t.vx - s.x - s.vx, y = t.y + t.vy - s.y - s.vy;
      let l = Math.sqrt(x * x + y * y) || 1e-6;
      l = (l - dist) / l * a * e.str * S.link;
      x *= l; y *= l;
      t.vx -= x * e.bias; t.vy -= y * e.bias;
      s.vx += x * (1 - e.bias); s.vy += y * (1 - e.bias);
    }
    // many-body repulsion (every pair; a vault of a few thousand notes is still fine)
    const str = -30 * S.repel * (opts.compact ? 0.6 : 1);
    for (let i = 0; i < nodes.length; i++) {
      const p = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {
        const q = nodes[j];
        let x = q.x - p.x, y = q.y - p.y, l = x * x + y * y;
        if (l > 122500) continue;  // distanceMax 350: far islands are not pushed further out
        if (l < 1) { x = (Math.random() - 0.5) * 1e-3; y = (Math.random() - 0.5) * 1e-3; l = 1; }
        const w = str * a / l;
        p.vx += x * w; p.vy += y * w; q.vx -= x * w; q.vy -= y * w;
      }
    }
    // centering: a soft pull to the middle, so islands do not drift away; loose notes (few links) are pulled harder,
    // otherwise they float off to the edges and the graph looks scattered
    const cs = 0.02 + S.center * 0.12;
    for (const n of nodes) { const w = cs * a * (n.deg <= 1 ? 2.2 : 1); n.vx -= n.x * w; n.vy -= n.y * w; }
    // collision, as d3's forceCollide: two notes never sit on top of each other
    const gap = 3 / Math.max(T.k, 0.2);
    for (let i = 0; i < nodes.length; i++) {
      const p = nodes[i], rp = radius(p) + gap;
      for (let j = i + 1; j < nodes.length; j++) {
        const q = nodes[j], min = rp + radius(q);
        let x = (q.x + q.vx) - (p.x + p.vx), y = (q.y + q.vy) - (p.y + p.vy), l = x * x + y * y;
        if (l >= min * min) continue;
        l = Math.sqrt(l) || 1e-3;
        if (l < 1e-3) { x = Math.random() - 0.5; y = Math.random() - 0.5; }
        const push = (min - l) / l * 0.7, rq = radius(q) ** 2, rr = rp * rp, wq = rr / (rr + rq);
        x *= push; y *= push;
        if (q.fx == null) { q.vx += x * wq; q.vy += y * wq; }
        if (p.fx == null) { p.vx -= x * (1 - wq); p.vy -= y * (1 - wq); }
      }
    }
    for (const n of nodes) {
      if (n.fx != null) { n.x = n.fx; n.y = n.fy; n.vx = n.vy = 0; continue; }
      n.vx *= 0.6; n.vy *= 0.6;
      n.x += n.vx; n.y += n.vy;
    }
    dirty = true;
  }

  // after a zoom the drawn sizes change; check now and then that no two notes ended up on each other
  let lastCheck = 0;
  function overlapping() {
    const now = performance.now();
    if (now - lastCheck < 400 || nodes.length > 1500) return false;
    lastCheck = now;
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const p = nodes[i], q = nodes[j], m = radius(p) + radius(q);
      if ((p.x - q.x) ** 2 + (p.y - q.y) ** 2 < m * m * 0.8) return true;
    }
    return false;
  }

  function draw() {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.translate(T.x, T.y);
    ctx.scale(T.k, T.k);
    const lit = hover || drag && drag.node;
    const near = lit ? lit.nb : null;
    ctx.lineWidth = Math.max(0.3, S.line) / T.k;
    for (const e of edges) {
      const on = lit && (e[0] === lit || e[1] === lit);
      ctx.strokeStyle = on ? C.accent : C.line;
      ctx.globalAlpha = lit ? (on ? 0.7 : 0.25) : 1;
      ctx.beginPath(); ctx.moveTo(e[0].x, e[0].y); ctx.lineTo(e[1].x, e[1].y); ctx.stroke();
      if (S.arrows && !opts.compact) {
        const dx = e[1].x - e[0].x, dy = e[1].y - e[0].y, l = Math.sqrt(dx * dx + dy * dy) || 1, r = radius(e[1]) + 1;
        const tx = e[1].x - dx / l * r, ty = e[1].y - dy / l * r, s = 5 / Math.sqrt(T.k);
        ctx.fillStyle = ctx.strokeStyle;
        ctx.beginPath(); ctx.moveTo(tx, ty);
        ctx.lineTo(tx - dx / l * s - dy / l * s * 0.5, ty - dy / l * s + dx / l * s * 0.5);
        ctx.lineTo(tx - dx / l * s + dy / l * s * 0.5, ty - dy / l * s - dx / l * s * 0.5);
        ctx.fill();
      }
    }
    const open = (kasaTab() && kasaTab().path) || "";
    for (const n of nodes) {
      const on = !lit || n === lit || near.has(n);
      ctx.globalAlpha = on ? 1 : 0.18;
      ctx.fillStyle = n === lit ? C.accent : color(n);
      const r = radius(n);
      ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, Math.PI * 2); ctx.fill();
      if (n.id === open && !opts.local) { ctx.strokeStyle = C.accent; ctx.lineWidth = 2 / T.k; ctx.beginPath(); ctx.arc(n.x, n.y, r + 3 / T.k, 0, Math.PI * 2); ctx.stroke(); ctx.lineWidth = Math.max(0.3, S.line) / T.k; }
    }
    // labels fade in as you zoom (Obsidian's "text fade threshold"); a lit note and its neighbours are always named
    // Labels never sit on top of each other: hubs are named first and a label that would overlap one already
    // placed is left out (it shows on hover or when zoomed in further).
    const fade = Math.max(0, Math.min(1, (T.k - S.labels) / 0.4 + (opts.compact ? 1 : 0)));
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    const fs = (opts.compact ? 11.5 : 12) / T.k;
    ctx.font = `${fs}px ${C.font}`;
    const placed = [];
    const free = (x0, y0, x1, y1) => placed.every((b) => x1 < b[0] || x0 > b[2] || y1 < b[1] || y0 > b[3]);
    const dots = nodes.map((n) => { const r = radius(n); return [n.x - r, n.y - r, n.x + r, n.y + r, n]; });
    const clear = (b, own) => dots.every((d) => d[4] === own || b[2] < d[0] || b[0] > d[2] || b[3] < d[1] || b[1] > d[3]);
    // the visible world rectangle: a label that would be cut by the edge is not drawn
    const vx0 = -T.x / T.k, vy0 = -T.y / T.k, vx1 = (W - T.x) / T.k, vy1 = (H - T.y) / T.k;
    const order = lit ? [lit, ...byDeg.filter((n) => n !== lit && near.has(n))] : byDeg;
    const hubs = opts.compact ? 8 : 14;  // zoomed out, only the main notes are named (Obsidian names none)
    for (const n of order) {
      const own = opts.local && n.id === opts.local;
      const big = n.rank < hubs || own;
      const al = lit ? 1 : fade * (big ? 1 : 0.8);
      if (al <= 0.02 && !(big && !lit && T.k > 0.3)) continue;
      const name = n.kind === "tag" ? n.name : kasaLabel(n.name);
      const ty = n.y + radius(n) + 4 / T.k;
      const w = ctx.measureText(name).width, pad = 3 / T.k;
      const box_ = [n.x - w / 2 - pad, ty - pad, n.x + w / 2 + pad, ty + fs + pad];
      if (box_[0] < vx0 || box_[2] > vx1 || box_[1] < vy0 || box_[3] > vy1) { if (n !== lit) continue; }
      if (n !== lit && !own && (!free(...box_) || !clear(box_, n))) continue;
      placed.push(box_);
      ctx.globalAlpha = Math.max(al, big && !lit ? 0.9 : 0);
      ctx.fillStyle = n === lit || (opts.local && n.id === opts.local) ? C.text : C.ink;
      ctx.fillText(name, n.x, ty);
    }
    ctx.globalAlpha = 1;
    dirty = false;
  }

  function loop() {
    if (stopped) return;
    if (alpha > 0.002 || alphaTarget > 0) tick();
    else if (overlapping()) { alpha = 0.05; tick(); }
    if (!fitted && (alpha < 0.3 || opts.compact) && nodes.length) { fit(false); fitted = true; }
    else if (!userView && !drag && alpha > 0.01 && nodes.length) follow();
    if (dirty) draw();
    raf = requestAnimationFrame(loop);
  }

  function resize() {
    const r = box.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const cx = W / 2, cy = H / 2;
    W = r.width; H = r.height; dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    cv.style.width = W + "px"; cv.style.height = H + "px";
    if (fitted) { T.x += W / 2 - cx; T.y += H / 2 - cy; } else { T.x = W / 2; T.y = H / 2; }
    dirty = true;
  }

  function target() {
    if (!nodes.length) return null;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const n of nodes) { x0 = Math.min(x0, n.x); y0 = Math.min(y0, n.y); x1 = Math.max(x1, n.x); y1 = Math.max(y1, n.y); }
    const pad = opts.compact ? 36 : 70;
    // one lone note is not blown up to fill the panel
    const cap = nodes.length <= 2 ? 1.4 : nodes.length < 8 ? 2.5 : 6;
    const k = Math.max(0.1, Math.min(cap, Math.min((W - pad * 2) / Math.max(1, x1 - x0), (H - pad * 2) / Math.max(1, y1 - y0))));
    return { k, x: W / 2 - (x0 + x1) / 2 * k, y: H / 2 - (y0 + y1) / 2 * k };
  }

  function fit(animated) {
    const to = target();
    if (!to) return;
    if (animated) userView = false;
    if (!animated) { Object.assign(T, to); dirty = true; return; }
    const from = { ...T }, t0 = performance.now();
    const step = (now) => {
      const p = Math.min(1, (now - t0) / 350), e = 1 - Math.pow(1 - p, 3);
      T.k = from.k + (to.k - from.k) * e; T.x = from.x + (to.x - from.x) * e; T.y = from.y + (to.y - from.y) * e;
      dirty = true;
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  // ease the view toward the fitted one while the layout is still moving (it drifted off-centre before)
  function follow() {
    const to = target();
    if (!to) return;
    T.k += (to.k - T.k) * 0.12; T.x += (to.x - T.x) * 0.12; T.y += (to.y - T.y) * 0.12;
    dirty = true;
  }

  function zoomAt(f, sx, sy) {
    userView = true;
    const k = Math.max(0.05, Math.min(8, T.k * f));
    const wx = (sx - T.x) / T.k, wy = (sy - T.y) / T.k;
    T.k = k; T.x = sx - wx * k; T.y = sy - wy * k;
    dirty = true;
  }

  const world = (e) => { const r = cv.getBoundingClientRect(); return { sx: e.clientX - r.left, sy: e.clientY - r.top, x: (e.clientX - r.left - T.x) / T.k, y: (e.clientY - r.top - T.y) / T.k }; };
  const pick = (p) => {
    let best = null, bd = Infinity;
    for (const n of nodes) {
      const d = (n.x - p.x) ** 2 + (n.y - p.y) ** 2, r = radius(n) + 4 / T.k;
      if (d < r * r && d < bd) { bd = d; best = n; }
    }
    return best;
  };

  cv.addEventListener("wheel", (e) => {
    e.preventDefault();
    const p = world(e);
    zoomAt(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0018)), p.sx, p.sy);  // ctrlKey: a touchpad pinch
  }, { passive: false });
  cv.addEventListener("pointerdown", (e) => {
    cv.setPointerCapture(e.pointerId);
    const p = world(e);
    const n = pick(p);
    if (n) { drag = { node: n, moved: false, sx: p.sx, sy: p.sy }; n.fx = n.x; n.fy = n.y; alphaTarget = 0.3; }
    else { pan = { sx: p.sx, sy: p.sy, x: T.x, y: T.y, moved: false }; userView = true; }
    tip.hidden = true;
  });
  cv.addEventListener("pointermove", (e) => {
    const p = world(e);
    if (drag) {
      if (Math.abs(p.sx - drag.sx) + Math.abs(p.sy - drag.sy) > 3) drag.moved = true;
      drag.node.fx = p.x; drag.node.fy = p.y;
      dirty = true;
      return;
    }
    if (pan) {
      if (Math.abs(p.sx - pan.sx) + Math.abs(p.sy - pan.sy) > 3) pan.moved = true;
      T.x = pan.x + p.sx - pan.sx; T.y = pan.y + p.sy - pan.sy;
      cv.style.cursor = "grabbing";
      dirty = true;
      return;
    }
    const h = pick(p);
    if (h !== hover) {
      hover = h;
      cv.style.cursor = h ? "pointer" : "grab";
      dirty = true;
      if (h && !opts.compact) {
        tip.textContent = h.kind === "tag" ? h.name : h.id;
        tip.hidden = false;
      } else tip.hidden = true;
    }
    if (h && !tip.hidden) { tip.style.left = (p.sx + 14) + "px"; tip.style.top = (p.sy + 14) + "px"; }
  });
  const end = (e) => {
    if (drag) {
      const n = drag.node;
      alphaTarget = 0;
      if (!drag.moved) {  // a click
        n.fx = n.fy = null;
        if (n.kind === "tag") kasaSearchTag(n.name.slice(1));
        else kasaOpen(n.id, { newTab: e.ctrlKey || e.metaKey });
      } else if (!e.shiftKey) { n.fx = n.fy = null; }  // Shift+drop pins it where it is
      drag = null;
      dirty = true;
    }
    if (pan) { cv.style.cursor = "grab"; pan = null; }
  };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", end);
  cv.addEventListener("mouseleave", () => { if (!drag && !pan) { hover = null; tip.hidden = true; dirty = true; } });
  cv.addEventListener("dblclick", (e) => { const n = pick(world(e)); if (n) { n.fx = n.fy = null; alpha = Math.max(alpha, 0.3); } else zoomAt(1.6, world(e).sx, world(e).sy); });
  cv.addEventListener("keydown", (e) => {
    if (e.key === "+" || e.key === "=") zoomAt(1.2, W / 2, H / 2);
    if (e.key === "-") zoomAt(1 / 1.2, W / 2, H / 2);
    if (e.key === "0") fit(true);
    if (e.key.startsWith("Arrow")) userView = true;
    const step = 40;
    if (e.key === "ArrowLeft") T.x += step; if (e.key === "ArrowRight") T.x -= step;
    if (e.key === "ArrowUp") T.y += step; if (e.key === "ArrowDown") T.y -= step;
    dirty = true;
  });
  const ro = new ResizeObserver(() => resize());
  ro.observe(box);
  const themeObs = new MutationObserver(() => { C = colors(); dirty = true; });
  themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ["class", "data-theme", "data-mode", "style"] });
  themeObs.observe(document.body, { attributes: true, attributeFilter: ["class", "data-theme"] });

  build();
  resize();
  // a settled layout before the first frame when nothing is remembered; it keeps moving gently afterwards
  if (!nodes.some((n) => posMemo.has((opts.local ? "L:" : "") + n.id))) { for (let i = 0; i < 120; i++) tick(); }
  else alpha = 0.3;
  fit(false);
  fitted = true;
  if (opts.focus && byId[opts.focus]) {
    const n = byId[opts.focus];
    hover = n;
    setTimeout(() => { T.k = Math.max(T.k, 1.6); T.x = W / 2 - n.x * T.k; T.y = H / 2 - n.y * T.k; dirty = true; setTimeout(() => { if (hover === n) { hover = null; dirty = true; } }, 1800); }, 50);
  }
  cv.style.cursor = "grab";
  raf = requestAnimationFrame(loop);

  const api_ = {
    stop() {
      stopped = true; cancelAnimationFrame(raf); ro.disconnect(); themeObs.disconnect();
      for (const n of nodes) posMemo.set((opts.local ? "L:" : "") + n.id, { x: n.x, y: n.y, fx: n.fx, fy: n.fy });
    },
    resize, fit,
    zoomBy(f) { zoomAt(f, W / 2, H / 2); },
    animate() { for (const n of nodes) { n.fx = n.fy = null; const r = 10 * Math.sqrt(Math.random() * nodes.length), a = Math.random() * 6.283; n.x = r * Math.cos(a); n.y = r * Math.sin(a); } alpha = 1; fitted = false; },
    update(rebuild) { if (rebuild) { build(); api_.legend(); } alpha = Math.max(alpha, 0.5); dirty = true; },
    legend() {
      const lg = $("#kasaLegend");
      if (!lg) return;
      lg.replaceChildren();
      if (!S.groups) return;
      folders.forEach((f, i) => {
        const row = el("div", "kasa-legend-row");
        const dot = el("span", "kasa-dot");
        dot.style.background = KASA_PALETTE[i % KASA_PALETTE.length];
        row.append(dot, el("span", "", f ? kasaLabel(f) : _("Top level")));
        lg.append(row);
      });
    },
  };
  return api_;
}

/* ================================================================== keys + wiring */
/* A browser keeps Ctrl+N, Ctrl+W and Ctrl+Tab for itself: no page gets them. On the web the same things are on Alt+N,
   Alt+W and Alt+T (Settings > Shortcuts lists them). e.code: with Alt the key's character is another one on a Mac. */
const kasaKey = (k) => (ALICE_WEB && { "Ctrl+N": "Alt+N", "Ctrl+W": "Alt+W" }[k] || k).replace("Alt+", IS_MAC ? "⌥" : "Alt+");
const kasaNextTab = (back) => { kasaFlush(kasaTab()); KASA.active = (KASA.active + (back ? KASA.tabs.length - 1 : 1)) % KASA.tabs.length; kasaShowTab(); };
document.addEventListener("keydown", (e) => {
  if (typeof app === "undefined" || app.dataset.sec !== "kasa") return;
  const mod = e.ctrlKey || e.metaKey;
  const k = e.key.toLowerCase();
  const inField = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
  if (ALICE_WEB && e.altKey && !mod && /^Key[NWT]$/.test(e.code) && !(IS_MAC && inField)) {  // on a Mac Option types letters
    e.preventDefault();
    if (e.code === "KeyN") kasaNewNote();
    else if (KASA.tabs.length && e.code === "KeyW") kasaCloseTab(KASA.active);
    else if (KASA.tabs.length > 1 && e.code === "KeyT") kasaNextTab(e.shiftKey);
  } else if (mod && k === "o") { e.preventDefault(); kasaSwitcher(); }
  else if (mod && k === "p") { e.preventDefault(); kasaPalette(); }
  else if (mod && k === "n") { e.preventDefault(); kasaNewNote(); }
  else if (mod && k === "e") { e.preventDefault(); kasaToggleMode(); }
  else if (mod && k === "g") { e.preventDefault(); kasaOpenGraph(kasaTab() && kasaTab().path); }
  else if (mod && k === "w") { if (KASA.tabs.length) { e.preventDefault(); kasaCloseTab(KASA.active); } }
  else if (mod && e.shiftKey && k === "f") { e.preventDefault(); KASA.leftOpen = true; kasaPage().classList.remove("no-left"); const q = $("#kasaQuery"); if (q) q.focus(); }
  else if (mod && e.key === "Tab" && KASA.tabs.length > 1) { e.preventDefault(); kasaNextTab(e.shiftKey); }
  else if (e.altKey && (e.key === "ArrowLeft" || e.key === "ArrowRight") && !inField) { e.preventDefault(); if (e.key === "ArrowLeft") kasaHistory("back", "fwd"); else kasaHistory("fwd", "back"); }
});

window.addEventListener("beforeunload", () => { for (const t of KASA.tabs) if (t.dirty) kasaSave(t); });

document.addEventListener("DOMContentLoaded", () => {
  // the rail: the "Memory" row, under Prism
  const rail = $("#rail");
  if (rail && !document.querySelector('[data-sec="kasa"]')) {
    const li = el("li"), b = el("button", "lu-nav-b");
    b.type = "button";
    b.id = "railKasa";
    b.dataset.sec = "kasa";
    b.append(atIc("brain"), el("span", "lu-cut", _("Memory")));
    b.addEventListener("click", () => goSection("kasa"));
    li.appendChild(b);
    rail.appendChild(li);
  }
  if (typeof handlers === "object" && handlers) {
    const prev = handlers.kasa;
    handlers.kasa = (ev) => {  // the vault changed (ALICE wrote, care ran, another window saved)
      if (prev) prev(ev);
      KASA.careRunning = false;
      KASA.cache.clear();
      KASA.graphData = null;
      if (app.dataset.sec !== "kasa") return;
      kasaLoad().then(() => {
        kasaDrawTree();
        const tab = kasaTab();
        if (tab && tab.kind === "note" && !tab.dirty && tab.mode !== "edit") { tab.note = null; kasaShowTab(); }
        else kasaDrawRight();
      });
    };
  }
});
