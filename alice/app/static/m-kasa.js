"use strict";
/* Memory on the phone: the beyin vault (alice/kasa.py) the desktop Memory page shows.
   A row in the drawer opens it. Search, folders, recent notes; a note reads like the desktop one ([[links]] open
   the linked note, #tags search), with the notes that link to it; Edit saves through the same /api/kasa/save
   (a note changed elsewhere in the meantime is not overwritten). Uses m.js (push/pop/show/api/md) and dm.js. */

P.search = P.search || '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>';
const MK = { notes: null, names: null, q: "", hits: null, open: new Set(), timer: 0 };

// beyin's folder and note names are Turkish; an English UI shows them translated (as kasa.js does on the desktop)
const MK_EN = {
  "850-Companion": "Companion", "Templates": "Templates", "Kurallar": "Rules", "Kurallar-Detay": "Rules (detail)",
  "Kararlar": "Decisions", "Arşiv": "Archive", "notes": "Notes", "kisiler": "People", "hakkimda": "About me",
  "projeler": "Projects", "knowledge": "Knowledge", "concepts": "Concepts", "tasks": "Tasks", "daily": "Daily",
  "Ana Sayfa": "Home", "Kisi": "Person",
};
function mkLabel(name) {
  const base = String(name || "").replace(/\.md$/i, "");
  if ((document.documentElement.lang || "en").startsWith("tr")) return base;
  const m = base.match(/^(\p{Extended_Pictographic}️?\s*)?(.*)$/u);
  return (m && m[1] ? m[1] : "") + (MK_EN[m ? m[2] : base] || (m ? m[2] : base));
}
const mkStem = (p) => String(p || "").split("/").pop().replace(/\.md$/i, "");
const mkDir = (p) => String(p || "").split("/").slice(0, -1).join("/");
const mkWhere = (p) => mkDir(p).split("/").filter(Boolean).map(mkLabel).join(" / ");

async function mkLoad(fresh) {
  if (MK.notes && !fresh) return MK.notes;
  const r = await api("/api/kasa/tree");
  MK.notes = r && r.ok ? r.notes : [];
  MK.asked = (r && r.asked) || null;
  MK.error = r && r.ok === false ? r.error || _("Memory is off") : "";
  MK.names = {};
  for (const n of MK.notes) {
    MK.names[mkStem(n.path).toLowerCase()] = MK.names[mkStem(n.path).toLowerCase()] || n.path;
    MK.names[n.path.replace(/\.md$/i, "").toLowerCase()] = n.path;
  }
  return MK.notes;
}
const mkResolve = (target) => (MK.names || {})[String(target || "").trim().toLowerCase()] || null;

/* ------------------------------------------------------------ the tab, its section and the drawer row */
STACK.mem = [];
(function () {
  const proj = $("#v-proj");
  const v = proj.cloneNode(false);
  v.id = "v-mem";
  v.dataset.tab = "mem";
  v.setAttribute("aria-label", _("Memory"));
  v.hidden = true;
  proj.after(v);
  $("#chMemory").addEventListener("click", () => { haptic(); dmDrawer(false); show("mem"); });
})();

RENDER.mem = function () {
  if (STACK.mem.length) return;
  const v = $("#v-mem");
  v.replaceChildren();
  const x = el("button", "dm-x");
  x.setAttribute("aria-label", _("Close"));
  x.appendChild(svg("x"));
  x.addEventListener("click", () => show("chat"));
  dmHead(v, _("Memory"), x);
  const search = el("div", "mk-search");
  const q = el("input");
  q.type = "search";
  q.placeholder = _("Search memory");
  q.setAttribute("aria-label", _("Search memory"));
  q.value = MK.q;
  q.id = "mkQ";
  search.append(svg("search"), q);
  v.appendChild(search);
  const body = el("div", "scroll dm-scroll mk-list");
  body.id = "mkList";
  v.appendChild(body);
  q.addEventListener("input", () => {
    MK.q = q.value;
    clearTimeout(MK.timer);
    MK.timer = setTimeout(mkSearch, 220);
  });
  mkLoad().then(() => mkDrawList());
  if (MK.q) mkSearch();
};

async function mkSearch() {
  const q = MK.q.trim();
  if (!q) { MK.hits = null; mkDrawList(); return; }
  const r = await api("/api/kasa/search?q=" + encodeURIComponent(q));
  if (q !== MK.q.trim()) return;
  MK.hits = r && r.ok ? r.hits : [];
  mkDrawList();
}

function mkRow(path, sub) {
  const r = el("button", "dm-srow mk-row");
  const t = el("span", "dm-srow-t");
  t.append(el("b", "", mkLabel(mkStem(path))), el("small", "", sub != null ? sub : mkWhere(path)));
  r.append(t, svg("chev", "chev"));
  r.addEventListener("click", () => { haptic(); mkOpen(path); });
  return r;
}

/* Very many notes were about to be deleted at once (alice/sync/memory.py; the desktop's kasaAsked). */
function mkAsked(q) {
  const n = q.n, box = el("div", "mk-asked");
  box.setAttribute("role", "alert");
  box.append(el("b", "", _("Should {n} notes be deleted?", { n })),
    el("p", "", _("They disappeared all at once on one of your devices. I haven't deleted them anywhere else.")));
  const say = async (keep) => {
    if (!keep && !(await confirmDialog(_("Delete {n} notes?", { n }), _("They go from all your devices and stay in each one's trash for 30 days."), _("Delete")))) return;
    const r = await api("/api/kasa/asked", { id: q.id, keep });
    if (!r || !r.ok) { toast((r && r.error) || _("Could not save")); return; }
    MK.asked = null;
    box.remove();
    toast(keep ? _("I'm keeping them. A device that lost them gets them back in a minute.") : _("They will be gone in a minute."));
  };
  const acts = el("div", "mk-asked-a");
  for (const [text, keep] of [[_("Keep them"), true], [_("Delete them"), false]]) {
    const b = el("button", keep ? "dm-btn dm-btn-p" : "dm-btn", text);
    b.addEventListener("click", () => say(keep));
    acts.append(b);
  }
  box.append(acts);
  return box;
}

function mkDrawList() {
  const body = $("#mkList");
  if (!body) return;
  body.replaceChildren();
  if (MK.error) { body.appendChild(el("p", "dm-none", MK.error)); return; }
  if (!MK.notes) { body.appendChild(el("p", "dm-none", "…")); return; }
  if (MK.asked) body.appendChild(mkAsked(MK.asked));
  if (MK.hits) {
    body.appendChild(el("h3", "dm-sub", MK.hits.length === 1 ? _("1 result") : _("{n} results", { n: MK.hits.length })));
    if (!MK.hits.length) body.appendChild(el("p", "dm-none", _("Nothing found")));
    for (const h of MK.hits) body.appendChild(mkRow(h.path, h.line || mkWhere(h.path)));
    return;
  }
  if (!MK.notes.length) { body.appendChild(el("p", "dm-none", _("No notes yet"))); return; }
  body.appendChild(el("h3", "dm-sub", _("Recent")));
  for (const n of MK.notes.slice().sort((a, b) => b.mtime - a.mtime).slice(0, 6)) body.appendChild(mkRow(n.path, rel(n.mtime)));
  // folders: the top level, each one folds open (deeper folders are shown in the row's second line)
  const groups = {};
  for (const n of MK.notes) {
    const top = n.path.includes("/") ? n.path.split("/")[0] : "";
    (groups[top] = groups[top] || []).push(n);
  }
  body.appendChild(el("h3", "dm-sub", _("Folders")));
  for (const top of Object.keys(groups).sort((a, b) => (a === "") - (b === "") || mkLabel(a).localeCompare(mkLabel(b)))) {
    const open = MK.open.has(top);
    const head = el("button", "mk-fold" + (open ? " open" : ""));
    head.setAttribute("aria-expanded", String(open));
    head.append(svg("chev", "chev"), el("span", "mk-fold-t", top ? mkLabel(top) : _("Top level")), el("span", "mk-count", String(groups[top].length)));
    head.addEventListener("click", () => { haptic(); if (open) MK.open.delete(top); else MK.open.add(top); mkDrawList(); });
    body.appendChild(head);
    if (!open) continue;
    const rows = groups[top].slice().sort((a, b) => a.path.localeCompare(b.path));
    for (const n of rows) body.appendChild(mkRow(n.path, mkWhere(n.path).split(" / ").slice(1).join(" / ")));
  }
}

/* ------------------------------------------------------------ a note */
function mkRender(text, path) {
  let src = String(text || "").replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, "");
  src = src.replace(/^#\s+(.+)\r?\n/, (m, t) => (t.trim() === mkStem(path) ? "" : m));
  src = src.replace(/%%[\s\S]*?%%/g, "");
  src = src.replace(/!?\[\[([^\]|#\n]+)(#[^\]|\n]*)?(?:\|([^\]\n]*))?\]\]/g, (_m, target, head, alias) => {
    const p = mkResolve(target);
    const label = (alias || target).trim().replace(/[[\]<>]/g, "");
    return p ? `[${label}](#kasa=${encodeURIComponent(p)})` : `<span class="mk-missing">${label}</span>`;
  });
  src = src.replace(/==([^=\n]+)==/g, "<mark>$1</mark>");
  src = src.replace(/^(\s*[-*+]\s+)\[([ xX/-])\]\s+/gm, (_m, lead, s) => lead + (s === " " ? "☐ " : "☑ "));
  src = src.replace(/(^|[ \t])#([^\W\d_][\w\-/]*)/gmu, (m, pre, t) => `${pre}[#${t}](#kasatag=${encodeURIComponent(t)})`);
  const box = el("div", "mk-doc a dm-a");
  box.innerHTML = md(src);
  for (const a of box.querySelectorAll("a[href]")) {
    const href = a.getAttribute("href") || "";
    if (href.startsWith("#kasa=")) {
      const p = decodeURIComponent(href.slice(6));
      a.classList.add("mk-link");
      a.setAttribute("href", "#");
      a.addEventListener("click", (e) => { e.preventDefault(); haptic(); mkOpen(p); });
    } else if (href.startsWith("#kasatag=")) {
      const t = decodeURIComponent(href.slice(9));
      a.className = "mk-tag";
      a.setAttribute("href", "#");
      a.addEventListener("click", (e) => { e.preventDefault(); popAll("mem"); MK.q = "#" + t; RENDER.mem(); });
    } else if (/^https?:/i.test(href)) { a.target = "_blank"; a.rel = "noopener"; }
  }
  // Charts View blocks are drawn on the computer; here they say so instead of showing YAML
  for (const code of box.querySelectorAll("code.language-chartsview")) {
    const pre = code.closest("pre") || code;
    const note = el("p", "mk-chart-note", ALICE_WEB ? _("Chart: the wide page draws it.") + " " : _("Chart: open this note on the computer to see it."));
    if (ALICE_WEB) { const a = el("a", "", _("Open")); a.href = location.pathname + "?desktop"; note.appendChild(a); }
    pre.replaceWith(note);
  }
  return box;
}

function mkOpen(path) {
  push("mem", mkLabel(mkStem(path)), async (body, entry) => {
    entry.at = "memory\n" + path;  // its address on the web (web-address.js)
    const draw = async () => {
      body.replaceChildren(el("p", "dm-none", "…"));
      if (!MK.names) await mkLoad();
      const r = await api("/api/kasa/note?path=" + encodeURIComponent(path));
      body.replaceChildren();
      if (!r || r.ok === false) { body.appendChild(el("p", "dm-none", (r && r.error) || _("No such note"))); return; }
      entry.note = r;
      const where = mkWhere(path);
      if (where) body.appendChild(el("p", "mk-where", where));
      body.appendChild(mkRender(r.content, path));
      const acts = el("div", "dm-acts mk-acts");
      acts.appendChild(btn("dm-btn", _("Edit"), () => mkEdit(body, entry, path)));
      body.appendChild(acts);
      const back = r.backlinks || [];
      if (back.length) {
        body.appendChild(el("h3", "dm-sub", _("Linked mentions") + " · " + back.length));
        for (const b of back) body.appendChild(mkRow(b.path, b.line || mkWhere(b.path)));
      }
      const out = (r.links || []).filter((l) => l.path && l.path !== path);
      const seen = new Set();
      const uniq = out.filter((l) => (seen.has(l.path) ? false : seen.add(l.path)));
      if (uniq.length) {
        body.appendChild(el("h3", "dm-sub", _("Outgoing links") + " · " + uniq.length));
        for (const l of uniq) body.appendChild(mkRow(l.path));
      }
    };
    entry.refresh = draw;
    draw();
  }, _("Memory"));
}

function mkEdit(body, entry, path) {
  const note = entry.note;
  if (!note) return;
  body.replaceChildren();
  const ta = el("textarea", "mk-edit");
  ta.value = note.content;
  ta.setAttribute("aria-label", _("Edit"));
  const acts = el("div", "dm-acts mk-acts");
  const save = btn("dm-btn dm-btn-p", _("Save"), async () => {
    if (ta.value === note.content) { entry.refresh(); return; }
    save.disabled = true;
    const r = await api("/api/kasa/save", { path, content: ta.value, sha256: note.sha256 });
    save.disabled = false;
    if (r && r.conflict) { toast(_("The note changed since you opened it. Copy your text, reopen the note and edit again.")); return; }
    if (!r || !r.ok) { toast((r && r.error) || _("Could not save")); return; }
    toast(_("Saved"));
    MK.notes = null;
    entry.refresh();
  });
  acts.append(btn("dm-btn", _("Cancel"), () => entry.refresh()), save);
  body.append(ta, acts);
  // start at the top of the note, not with the caret (and the view) at its end
  ta.setSelectionRange(0, 0);
  ta.scrollTop = 0;
  ta.focus({ preventScroll: true });
}

// a change made on the computer (or by ALICE) shows here too
if (typeof handlers === "object") {
  const prev = handlers.kasa;
  handlers.kasa = (e) => {
    if (prev) prev(e);
    MK.notes = null;
    if (S.tab === "mem" && !STACK.mem.length) RENDER.mem();
  };
}
