/* The Memory page: ALICE's beyin vault (alice/kasa.py) shown like Obsidian.
   Left: search and the folder tree. Middle: the note, rendered (with [[links]] that open notes) or edited.
   Right: the notes that link here, the links out, the tags. A graph of every note and link; "Ask ALICE" puts the note
   in the chat box. Saving goes through beyin's note-edit: a note that changed since it was opened is not overwritten. */
"use strict";

const KASA = { notes: [], open: "", note: null, editing: false, graph: false, query: "", hits: null, folded: new Set(),
  loaded: false };

// beyin's folder and note names are Turkish and fixed in its code; an English UI shows them translated.
const KASA_EN = {
  "850-Companion": "Companion", "Templates": "Templates", "Kurallar": "Rules", "Kurallar-Detay": "Rules (detail)",
  "Kararlar": "Decisions", "Arşiv": "Archive", "notes": "Notes", "kisiler": "People", "hakkimda": "About me",
  "projeler": "Projects", "knowledge": "Knowledge", "concepts": "Concepts", "tasks": "Tasks", "daily": "Daily",
  "Ana Sayfa": "Home", "Kisi": "Person", "000-Inbox": "Inbox", "100-Command-Center": "Command center",
  "300-Projects": "Projects", "500-Knowledge": "Knowledge", "600-Arsenal": "Arsenal", "900-Archive": "Archive",
};
function kasaLabel(name) {
  const base = name.replace(/\.md$/i, "");
  if ((document.documentElement.lang || "en").startsWith("tr")) return base;
  const m = base.match(/^(\p{Extended_Pictographic}️?\s*)?(.*)$/u);
  const icon = m && m[1] ? m[1] : "";
  const rest = m ? m[2] : base;
  return icon + (KASA_EN[rest] || rest);
}

async function kasaLoad() {
  const r = await api("/api/kasa/tree");
  if (!r || !r.ok) { KASA.error = (r && r.error) || _("Memory is off"); KASA.notes = []; return; }
  KASA.error = "";
  KASA.vault = r.vault;
  KASA.notes = r.notes || [];
  KASA.loaded = true;
}

function showKasa(path) {
  markSection("kasa");
  const page = $("#pageView");
  page.replaceChildren();
  const root = el("div", "kasa");
  root.id = "kasaPage";
  page.appendChild(root);
  kasaDraw();
  kasaLoad().then(() => {
    const first = path || KASA.open || (KASA.notes.find((n) => /850-Companion\/Core\.md$/.test(n.path)) || KASA.notes[0] || {}).path;
    kasaDraw();
    if (first) kasaOpen(first);
  });
}

function kasaDraw() {
  const root = $("#kasaPage");
  if (!root) return;
  root.replaceChildren(kasaSide(), kasaMain(), kasaRight());
}

/* ------------------------------------------------------------------ left: search + tree */
function kasaSide() {
  const side = el("aside", "kasa-side");
  const head = el("div", "kasa-side-head");
  head.append(el("h2", "", _("Memory")));
  const nb = el("button", "kasa-icon-btn");
  nb.title = _("New note");
  nb.setAttribute("aria-label", _("New note"));
  nb.append(svg(IC.plus));
  nb.addEventListener("click", kasaNewNote);
  head.append(nb);
  const sb = el("label", "kasa-search");
  sb.append(svg('<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.3-4.3"/>'));
  const q = el("input");
  q.type = "search";
  q.id = "kasaQuery";
  q.placeholder = _("Search memory");
  q.setAttribute("aria-label", _("Search memory"));
  q.value = KASA.query;
  let t = 0;
  q.addEventListener("input", () => {
    KASA.query = q.value;
    clearTimeout(t);
    t = setTimeout(kasaSearch, 200);
  });
  sb.append(q);
  side.append(head, sb);
  const list = el("div", "kasa-tree");
  list.id = "kasaTree";
  side.append(list);
  kasaDrawTree(list);
  return side;
}

async function kasaSearch() {
  if (!KASA.query.trim()) { KASA.hits = null; kasaDrawTree(); return; }
  const r = await api("/api/kasa/search?q=" + encodeURIComponent(KASA.query));
  KASA.hits = (r && r.hits) || [];
  kasaDrawTree();
}

function kasaDrawTree(list) {
  list = list || $("#kasaTree");
  if (!list) return;
  list.replaceChildren();
  if (KASA.error) { list.append(el("p", "kasa-empty", KASA.error)); return; }
  if (!KASA.loaded) { list.append(el("p", "kasa-empty", _("Loading…"))); return; }
  if (KASA.hits) {
    if (!KASA.hits.length) list.append(el("p", "kasa-empty", _("Nothing found")));
    for (const h of KASA.hits) {
      const b = el("button", "kasa-hit" + (h.path === KASA.open ? " on" : ""));
      b.append(el("span", "kasa-hit-name", kasaLabel(h.path.split("/").pop())),
        el("span", "kasa-hit-path", h.path.split("/").slice(0, -1).map(kasaLabel).join(" / ")));
      if (h.line) b.append(el("span", "kasa-hit-line", h.line));
      b.addEventListener("click", () => kasaOpen(h.path));
      list.append(b);
    }
    return;
  }
  // build the folder tree from the paths
  const tree = { dirs: {}, files: [] };
  for (const n of KASA.notes) {
    const parts = n.path.split("/");
    let node = tree;
    for (const p of parts.slice(0, -1)) node = node.dirs[p] = node.dirs[p] || { dirs: {}, files: [] };
    node.files.push(n.path);
  }
  const walk = (node, prefix, depth, box) => {
    for (const name of Object.keys(node.dirs).sort((a, b) => a.localeCompare(b))) {
      const full = prefix + name;
      const open = !KASA.folded.has(full);
      const row = el("button", "kasa-dir");
      row.style.paddingInlineStart = (8 + depth * 14) + "px";
      row.setAttribute("aria-expanded", String(open));
      row.append(el("span", "kasa-caret", open ? "▾" : "▸"), el("span", "kasa-dir-name", kasaLabel(name)));
      row.addEventListener("click", () => {
        if (open) KASA.folded.add(full); else KASA.folded.delete(full);
        kasaDrawTree();
      });
      box.append(row);
      if (open) walk(node.dirs[name], full + "/", depth + 1, box);
    }
    for (const path of node.files.sort((a, b) => a.localeCompare(b))) {
      const b = el("button", "kasa-file" + (path === KASA.open ? " on" : ""));
      b.style.paddingInlineStart = (22 + depth * 14) + "px";
      b.textContent = kasaLabel(path.split("/").pop());
      b.title = path;
      b.addEventListener("click", () => kasaOpen(path));
      box.append(b);
    }
  };
  walk(tree, "", 0, list);
  if (!KASA.notes.length) list.append(el("p", "kasa-empty", _("No notes yet")));
}

/* ------------------------------------------------------------------ middle: the note */
function kasaMain() {
  const main = el("section", "kasa-main");
  main.id = "kasaMain";
  kasaDrawMain(main);
  return main;
}

function kasaToolbar() {
  const bar = el("div", "kasa-bar");
  const crumbs = el("div", "kasa-crumbs");
  if (KASA.graph) crumbs.append(el("span", "kasa-crumb-last", _("Graph")));
  else if (KASA.note) {
    const parts = KASA.note.path.split("/");
    parts.forEach((p, i) => {
      if (i) crumbs.append(el("span", "kasa-sep", "/"));
      crumbs.append(el("span", i === parts.length - 1 ? "kasa-crumb-last" : "kasa-crumb", kasaLabel(p)));
    });
  }
  bar.append(crumbs, el("span", "grow"));
  const btn = (label, icon, fn, cls) => {
    const b = el("button", "kasa-btn" + (cls ? " " + cls : ""));
    if (icon) b.append(svg(icon));
    b.append(document.createTextNode(label));
    b.addEventListener("click", fn);
    bar.append(b);
    return b;
  };
  if (KASA.editing) {
    btn(_("Cancel"), "", () => { KASA.editing = false; kasaDrawMain(); });
    btn(_("Save"), "", kasaSave, "primary").id = "kasaSave";
  } else {
    if (KASA.note && !KASA.graph) {
      btn(_("Ask ALICE"), IC.chat, kasaAsk);
      btn(_("Edit"), '<path d="M4 20h4L19 9l-4-4L4 16z"/>', () => { KASA.editing = true; kasaDrawMain(); }).id = "kasaEdit";
    }
    btn(KASA.graph ? _("Note") : _("Graph"), '<circle cx="6" cy="6" r="2"/><circle cx="18" cy="8" r="2"/><circle cx="10" cy="18" r="2"/><path d="M8 7l8 1M7 8l2 8M17 10l-6 7"/>',
      () => { KASA.graph = !KASA.graph; kasaDrawMain(); kasaDrawRight(); }).id = "kasaGraphBtn";
  }
  return bar;
}

function kasaDrawMain(main) {
  main = main || $("#kasaMain");
  if (!main) return;
  const root = $("#kasaPage");
  if (root) root.classList.toggle("kasa-wide", KASA.graph);
  main.replaceChildren(kasaToolbar());
  const body = el("div", "kasa-body");
  main.append(body);
  if (KASA.graph) { kasaGraph(body); return; }
  const n = KASA.note;
  if (!n) { body.append(el("p", "kasa-empty", KASA.error || _("Choose a note on the left"))); return; }
  if (KASA.editing) {
    const ta = el("textarea", "kasa-editor");
    ta.id = "kasaEditor";
    ta.value = n.content;
    ta.spellcheck = false;
    ta.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); kasaSave(); }
      if (e.key === "Escape") { KASA.editing = false; kasaDrawMain(); }
    });
    body.append(ta);
    setTimeout(() => ta.focus(), 0);
    return;
  }
  const doc = el("article", "kasa-doc md");
  doc.id = "kasaDoc";
  doc.append(kasaRender(n.content));
  body.append(doc);
}

// Markdown with [[links]]: a link to an existing note opens it, a missing one is shown faint (Obsidian's look).
function kasaRender(text) {
  let src = text.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, "");  // front matter is metadata, not the note
  const names = {};
  for (const n of KASA.notes) {
    names[n.path.replace(/\.md$/i, "").toLowerCase()] = n.path;
    names[n.path.split("/").pop().replace(/\.md$/i, "").toLowerCase()] = names[n.path.split("/").pop().replace(/\.md$/i, "").toLowerCase()] || n.path;
  }
  src = src.replace(/\[\[([^\]|#\n]+)(#[^\]|\n]*)?(?:\|([^\]\n]*))?\]\]/g, (_m, target, _h, alias) => {
    const key = target.trim().replace(/\.md$/i, "").toLowerCase();
    const path = names[key] || names[key.split("/").pop()] || "";
    const label = (alias || target).trim().replace(/[[\]<>]/g, "");
    return path ? `[${label}](#kasa=${encodeURIComponent(path)})` : `<span class="kasa-missing">${label}</span>`;
  });
  const frag = renderMd(src);
  const box = el("div");
  box.append(frag);
  for (const a of box.querySelectorAll("a[href]")) {
    const href = a.getAttribute("href") || "";
    if (href.startsWith("#kasa=")) {  // DOMPurify drops unknown URL schemes, so the note rides in the fragment
      a.classList.add("kasa-link");
      const path = decodeURIComponent(href.slice(6));
      a.setAttribute("href", "#");
      a.addEventListener("click", (e) => { e.preventDefault(); kasaOpen(path); });
    }
  }
  return box;
}

async function kasaOpen(path) {
  if (KASA.editing && KASA.note && $("#kasaEditor") && $("#kasaEditor").value !== KASA.note.content
      && !confirm(_("Leave without saving?"))) return;
  KASA.editing = false;
  KASA.graph = false;
  KASA.open = path;
  const r = await api("/api/kasa/note?path=" + encodeURIComponent(path));
  if (!r || !r.ok) { toast((r && r.error) || _("Could not open the note")); return; }
  KASA.note = r;
  kasaDrawTree();
  kasaDrawMain();
  kasaDrawRight();
}

async function kasaSave() {
  const ta = $("#kasaEditor");
  if (!ta || !KASA.note) return;
  const btn = $("#kasaSave");
  if (btn) btn.disabled = true;
  const r = await api("/api/kasa/save", { path: KASA.note.path, content: ta.value, sha256: KASA.note.isNew ? null : KASA.note.sha256 });
  if (btn) btn.disabled = false;
  if (r && r.conflict) { toast(_("The note changed since you opened it. Copy your text, reopen the note and edit again.")); return; }
  if (!r || !r.ok) { toast((r && r.error) || _("Could not save")); return; }
  toast(_("Saved"));
  KASA.editing = false;
  if (KASA.note.isNew) await kasaLoad();
  await kasaOpen(KASA.note.path);
  kasaDrawTree();
}

function kasaNewNote() {
  const name = prompt(_("New note (folder/name):"), "notes/");
  if (!name || !name.trim()) return;
  let path = name.trim().replace(/\\/g, "/").replace(/^\/+/, "");
  if (!/\.md$/i.test(path)) path += ".md";
  if (KASA.notes.some((n) => n.path.toLowerCase() === path.toLowerCase())) { kasaOpen(path); return; }
  KASA.open = path;
  KASA.graph = false;
  KASA.note = { path, content: "# " + path.split("/").pop().replace(/\.md$/i, "") + "\n\n", isNew: true, links: [], backlinks: [], tags: [] };
  KASA.editing = true;
  kasaDrawMain();
  kasaDrawRight();
}

function kasaAsk() {
  const n = KASA.note;
  if (!n) return;
  goSection("chat");
  const inp = $("#input");
  if (!inp) return;
  inp.value = _("About my memory note \"{path}\": ", { path: n.path });
  inp.dispatchEvent(new Event("input"));
  inp.focus();
  inp.setSelectionRange(inp.value.length, inp.value.length);
}

/* ------------------------------------------------------------------ right: backlinks, links, tags */
function kasaRight() {
  const side = el("aside", "kasa-right");
  side.id = "kasaRight";
  kasaDrawRight(side);
  return side;
}

function kasaDrawRight(side) {
  side = side || $("#kasaRight");
  if (!side) return;
  side.replaceChildren();
  const n = KASA.note;
  if (!n || KASA.graph) return;
  const sec = (title, items, make) => {
    const box = el("section", "kasa-panel");
    box.append(el("h3", "", title + (items.length ? " · " + items.length : "")));
    if (!items.length) box.append(el("p", "kasa-empty", _("None")));
    for (const it of items) box.append(make(it));
    side.append(box);
  };
  sec(_("Linked here"), n.backlinks || [], (b) => {
    const a = el("button", "kasa-ref");
    a.append(el("span", "kasa-ref-name", kasaLabel(b.path.split("/").pop())));
    if (b.line) a.append(el("span", "kasa-ref-line", b.line));
    a.addEventListener("click", () => kasaOpen(b.path));
    return a;
  });
  const out = [];
  const seen = new Set();
  for (const l of n.links || []) { const k = l.path || l.target; if (!seen.has(k)) { seen.add(k); out.push(l); } }
  sec(_("Links"), out, (l) => {
    const a = el("button", "kasa-ref" + (l.path ? "" : " missing"));
    a.append(el("span", "kasa-ref-name", l.path ? kasaLabel(l.path.split("/").pop()) : l.target));
    if (l.path) a.addEventListener("click", () => kasaOpen(l.path));
    else a.disabled = true;
    return a;
  });
  sec(_("Tags"), n.tags || [], (t) => {
    const a = el("button", "kasa-tag", "#" + t);
    a.addEventListener("click", () => { KASA.query = "#" + t; const q = $("#kasaQuery"); if (q) q.value = KASA.query; kasaSearch(); });
    return a;
  });
  if (n.mtime) side.append(el("p", "kasa-meta", _("Changed {when}", { when: new Date(n.mtime * 1000).toLocaleString() })));
}

/* ------------------------------------------------------------------ graph */
async function kasaGraph(body) {
  const wrap = el("div", "kasa-graph");
  const cv = el("canvas");
  cv.id = "kasaGraph";
  wrap.append(cv);
  body.append(wrap);
  const r = await api("/api/kasa/graph");
  if (!r || !r.ok || !document.body.contains(cv)) return;
  const W = wrap.clientWidth || 800, H = wrap.clientHeight || 600, dpr = window.devicePixelRatio || 1;
  cv.width = W * dpr; cv.height = H * dpr; cv.style.width = W + "px"; cv.style.height = H + "px";
  const ctx = cv.getContext("2d");
  ctx.scale(dpr, dpr);
  const nodes = r.nodes.map((n, i) => ({ ...n, x: W / 2 + Math.cos(i) * (40 + i * 3), y: H / 2 + Math.sin(i) * (40 + i * 3), vx: 0, vy: 0, deg: 0 }));
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
  const edges = r.edges.map((e) => [byId[e.from], byId[e.to]]).filter((e) => e[0] && e[1]);
  for (const [a, b] of edges) { a.deg++; b.deg++; }
  const folders = [...new Set(nodes.map((n) => n.folder))];
  const color = (f) => `hsl(${(folders.indexOf(f) * 67) % 360} 55% 55%)`;
  const style = getComputedStyle(document.body);
  const ink = style.getPropertyValue("--cds-text-secondary").trim() || "#888";
  let hover = null;
  // Fruchterman-Reingold, computed before the first frame: links pull, every pair pushes, the step cools down.
  const k = Math.sqrt((W * H) / Math.max(1, nodes.length)) * 0.75;
  let seed = 7;
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  for (const n of nodes) { n.x = W / 2 + (rnd() - 0.5) * W * 0.6; n.y = H / 2 + (rnd() - 0.5) * H * 0.6; }
  const ITER = 260;
  for (let it = 0; it < ITER; it++) {
    const temp = (Math.min(W, H) / 8) * (1 - it / ITER) + 0.5;
    for (const n of nodes) { n.vx = 0; n.vy = 0; }
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {
        const c = nodes[j];
        let dx = a.x - c.x, dy = a.y - c.y;
        const d = Math.sqrt(dx * dx + dy * dy) || 0.01, f = (k * k) / d;
        dx /= d; dy /= d;
        a.vx += dx * f; a.vy += dy * f; c.vx -= dx * f; c.vy -= dy * f;
      }
    }
    for (const [a, c] of edges) {
      let dx = a.x - c.x, dy = a.y - c.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 0.01, f = (d * d) / k;
      dx /= d; dy /= d;
      a.vx -= dx * f; a.vy -= dy * f; c.vx += dx * f; c.vy += dy * f;
    }
    for (const n of nodes) {
      n.vx += (W / 2 - n.x) * 0.02 * k / 10; n.vy += (H / 2 - n.y) * 0.02 * k / 10;  // gravity: loners stay in view
      const d = Math.sqrt(n.vx * n.vx + n.vy * n.vy) || 1, m = Math.min(d, temp);
      n.x = Math.max(16, Math.min(W - 16, n.x + n.vx / d * m));
      n.y = Math.max(16, Math.min(H - 16, n.y + n.vy / d * m));
    }
  }
  const draw = () => {
    ctx.clearRect(0, 0, W, H);
    ctx.lineWidth = 1;
    ctx.strokeStyle = ink;
    ctx.globalAlpha = 0.35;
    for (const [a, b] of edges) {
      ctx.globalAlpha = hover && (a === hover || b === hover) ? 0.9 : 0.3;
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
    }
    ctx.globalAlpha = 1;
    ctx.font = "11px system-ui, sans-serif";
    for (const n of nodes) {
      const rad = 3 + Math.min(9, Math.sqrt(n.deg) * 2);
      ctx.fillStyle = n.id === KASA.open ? "#e8833a" : color(n.folder);
      ctx.beginPath(); ctx.arc(n.x, n.y, rad, 0, Math.PI * 2); ctx.fill();
      if (n.deg > 6 || n === hover || n.id === KASA.open) {  // only hubs are named; hovering names the rest
        ctx.fillStyle = ink;
        ctx.fillText(kasaLabel(n.name), n.x + rad + 3, n.y + 4);
      }
    }
  };
  draw();
  const at = (e) => {
    const b = cv.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top;
    let best = null, bd = 144;
    for (const n of nodes) { const d = (n.x - x) ** 2 + (n.y - y) ** 2; if (d < bd) { bd = d; best = n; } }
    return best;
  };
  cv.addEventListener("mousemove", (e) => { const h = at(e); if (h !== hover) { hover = h; cv.style.cursor = h ? "pointer" : ""; cv.title = h ? h.id : ""; draw(); } });
  cv.addEventListener("click", (e) => { const h = at(e); if (h) kasaOpen(h.id); });
}

/* ------------------------------------------------------------------ wiring */
document.addEventListener("DOMContentLoaded", () => {
  // the rail: a "Memory" row under Create, built from Create's row so it looks the same
  const create = document.querySelector('[data-sec="projects"][data-part="page-row"]');
  if (create && !document.querySelector('[data-sec="kasa"]')) {
    const li = create.closest("li").cloneNode(true);
    const a = li.querySelector("[data-sec]");
    a.dataset.sec = "kasa";
    a.id = "railKasa";
    const label = a.querySelector("[data-i18n]");
    if (label) label.textContent = _("Memory");
    const dot = a.querySelector("[data-part=new-dot]");
    if (dot) dot.remove();
    const icon = a.querySelector("[data-cds=Icon]");
    if (icon) icon.replaceChildren(svg(IC.brain, "kasa-rail-ic"));
    a.addEventListener("click", () => goSection("kasa"));
    create.closest("li").after(li);
  }
  if (typeof handlers === "object" && handlers) {
    const prev = handlers.kasa;
    handlers.kasa = (ev) => {
      if (prev) prev(ev);
      if (app.dataset.sec === "kasa" && !KASA.editing) kasaLoad().then(() => { kasaDrawTree(); if (KASA.open) kasaOpen(KASA.open); });
    };
  }
});
