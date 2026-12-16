"use strict";
/* The desktop side pane, written from scratch in ALICE Atelier's design language (atelier.css, docs/DESIGN.md), #1094.

   "This chat" reads like a page in a notebook, not a stack of cards: the kind of chat and when it last changed, its
   title in the serif, one sentence on what it is doing now (from its state, never from its last reply), then the
   chat's parts one under the other, separated by hairlines. Each part shows what it holds right there (the files that
   changed, how full the context is, the browser's tab, the pull requests, the subagents) and opens its own page.
   No part is a card in a card, no row carries a coloured icon tile.

   Each part's page is drawn here too, the same way: a back link, the part's name in the serif, a sentence with its
   numbers, then its content (a diff per file, the context meter, the live browser, each pull request and what ALICE
   does with it on its own, each subagent and the custom agents).

   A task in the Tasks list opens as the same kind of page: "3 of 18" with arrows to walk the list, the task's title,
   its state, its request, what it did, its answer and files. The reply box under it keeps talking to the task's chat
   (duet.js).

   The rules (titles, the state sentence, states, folding, order) live in workview.js, shared with the phone. Loaded
   after duet.js, ui.js and atelier.js; it takes over the pane's drawing (renderPanel and the three live views). */

const LD = { planOpen: false, taskOpen: {}, hist: {}, files: {}, prFold: {}, prHist: {},
  peek: { prs: null, subs: null, tabs: null, at: 0, busy: false }, peekTimer: 0, prTimer: 0, prBusy: false };
const LD_PARTS = ["changes", "context", "browser", "prs", "agents"];
const LD_TINT = { run: "blue", needs: "yellow", review: "green", stopped: "red", wait: "orange", done: "green",
  idle: "gray", paused: "orange", suggested: "violet", scheduled: "aqua", off: "gray" };

/* ================================================================== small pieces */
function ldIcon(paths) { return svg(paths, "at-i"); }
function ldIn(node, i) { node.classList.add("at-in"); node.style.setProperty("--i", String(i)); return node; }
function ldBtn(label, cls, fn) {
  const b = el("button", "at-btn " + (cls || ""));
  b.type = "button";
  b.textContent = label;
  b.addEventListener("click", fn);
  return b;
}
// A quiet act inside a line of text ("Undo", "Stop watching"): words, no box.
function ldLink(label, fn, cls) {
  const b = el("button", "ld-link" + (cls ? " " + cls : ""));
  b.type = "button";
  b.textContent = label;
  b.addEventListener("click", fn);
  return b;
}
function ldSwitch(on, label, fn) {
  const b = el("button", "at-switch");
  b.type = "button";
  b.setAttribute("role", "switch");
  b.setAttribute("aria-checked", on ? "true" : "false");
  b.setAttribute("aria-label", label);
  b.addEventListener("click", () => fn(!on));
  return b;
}
function ldLabel(state) { return state === "scheduled" ? _("Scheduled") : state === "off" ? _("Not running") : wvStateLabel(state); }
// The line under a title: a dot in the state's colour, then a sentence. The dot breathes while the work runs.
function ldState(state, text) {
  const p = el("p", "ld-state");
  p.dataset.state = state;
  p.dataset.tint = LD_TINT[state] || "gray";
  p.appendChild(el("span", "ld-dot"));
  p.appendChild(el("span", "", text));
  return p;
}
// A page's head: the small line over the title, the serif title, the state line, and an optional sentence.
function ldHead(kicker, title, state, line, lede) {
  const h = el("header", "ld-head");
  if (kicker) h.appendChild(el("p", "ld-kicker", kicker));
  h.appendChild(el("h2", "at-display ld-title", title));
  if (state) h.appendChild(ldState(state, line));
  if (lede) h.appendChild(el("p", "ld-lede", lede));
  return h;
}
function ldPlusMinus(a, d) {
  const s = el("span", "ld-pm");
  s.append(el("span", "ld-add", `+${a}`), el("span", "ld-del", `−${d}`));
  return s;
}
// A path as its folder (faded) and its name.
function ldPath(path) {
  const s = el("span", "ld-path");
  const slash = path.lastIndexOf("/");
  if (slash >= 0) s.appendChild(el("span", "ld-dir", path.slice(0, slash + 1)));
  s.appendChild(document.createTextNode(path.slice(slash + 1)));
  return s;
}
const LD_ST = { added: "A", deleted: "D", modified: "M" };
function ldSt(status) {
  const s = el("span", "ld-st", LD_ST[status] || "M");
  s.dataset.st = status;
  s.title = { added: _("added"), deleted: _("deleted"), modified: _("modified") }[status] || status;
  return s;
}

// The timeline: the steps one under the other on a thin rail, the current one in the ink, the earlier finished ones
// folded behind one line.
function ldTimeline(steps, open, onToggle) {
  const v = wvSteps(steps, open);
  const closed = open ? wvSteps(steps, false).folded : v.folded;
  const box = el("div", "ld-tl");
  if (closed > 0 && onToggle) {
    const fold = el("button", "ld-fold");
    fold.type = "button";
    fold.setAttribute("aria-expanded", String(!!open));
    fold.textContent = open ? _("Hide earlier steps") : closed === 1 ? _("1 earlier step") : _("{n} earlier steps", { n: closed });
    fold.addEventListener("click", onToggle);
    box.appendChild(fold);
  }
  const ol = el("ol", "ld-steps");
  for (const s of v.shown) {
    const li = el("li", "ld-step");
    li.dataset.state = s.state || "todo";
    if (s.current) li.setAttribute("aria-current", "step");
    const mark = el("span", "ld-mark");
    if (s.state === "done") mark.appendChild(ldIcon(IC.check));
    else if (s.state === "error") mark.appendChild(ldIcon(IC.x));
    li.append(mark, el("span", "ld-step-t", s.text));
    const said = s.state === "done" ? _("Done") : s.state === "error" ? _("Failed") : s.state === "doing" ? _("Working") : _("To do");
    li.setAttribute("aria-label", said + ": " + s.text);
    ol.appendChild(li);
  }
  box.appendChild(ol);
  return box;
}

/* ================================================================== what the chat's page shows of each part */
// Pull requests, subagents and browser tabs come from the server; the page keeps the last answer and asks again at
// most every 30 seconds, so the page that redraws on every message never waits for them.
async function ldPeek(force) {
  const P = LD.peek;
  if (P.busy || (!force && Date.now() - P.at < 30000)) return;
  P.busy = true;
  try {
    const [prs, subs, tabs] = await Promise.all([api("/api/prs"), api("/api/subagents"), api("/api/browser/tabs")]);
    P.prs = prs || null; P.subs = subs || null; P.tabs = tabs || null; P.at = Date.now();
  } finally { P.busy = false; }
  if (PREFS.panel && PREFS.tab === "plan") dChatPage();
}
function ldPeekLoop() {
  clearInterval(LD.peekTimer);
  LD.peekTimer = setInterval(() => {
    if (!(PREFS.panel && PREFS.tab === "plan")) { clearInterval(LD.peekTimer); LD.peekTimer = 0; return; }
    if (!document.hidden) ldPeek(false);
  }, 30000);
}
// The chat's page only points the way: one row for each part, its name and one short value, and the part's own
// page opens from it. Nothing of what a part holds is shown here.
const LD_DOOR_IC = {
  changes: IC.diff, context: IC.gauge, browser: IC.globe, prs: IC.branch,
  agents: '<circle cx="9" cy="8" r="3"/><path d="M3 20a6 6 0 0 1 12 0M16 4a3 3 0 0 1 0 6M21 20a6 6 0 0 0-4-5.6"/>',
};
function ldDoor(part, title, value, tone) {
  const b = el("button", "ld-door");
  b.type = "button";
  b.dataset.part = part;
  b.appendChild(svg(LD_DOOR_IC[part], "at-i ld-door-i"));
  b.appendChild(el("span", "ld-door-t", title));
  const v = el("span", "ld-door-v", value || "");
  if (tone) v.dataset.tone = tone;
  b.appendChild(v);
  b.appendChild(svg(IC.fwd, "at-i ld-door-go"));
  b.setAttribute("aria-label", value ? `${title}, ${value}` : title);
  b.addEventListener("click", () => openPanel(part));
  return b;
}
function ldCtx() {
  const st = S.status;
  const win = st.ctx_window || st.ctx_limit || 0;
  const used = st.ctx_tokens || 0;
  return { win, used, pct: win ? Math.min(100, (100 * used) / win) : 0, limit: st.ctx_limit || 0 };
}
// the context meter, on the Context page: a thin line, and the mark where the chat is summarized
function ldMeter(c, big) {
  const m = el("span", "ld-meter" + (big ? " is-big" : ""));
  m.setAttribute("role", "meter");
  m.setAttribute("aria-valuemin", "0");
  m.setAttribute("aria-valuemax", "100");
  m.setAttribute("aria-valuenow", String(Math.round(c.pct)));
  m.setAttribute("aria-label", _("Context used"));
  if (c.pct > 75) m.classList.add("is-hot");
  const fill = el("span", "ld-fill");
  fill.style.transform = `scaleX(${c.pct / 100})`;
  m.appendChild(fill);
  if (c.limit && c.win && c.limit < c.win) {
    const mark = el("span", "ld-limit");
    mark.style.insetInlineStart = (100 * c.limit) / c.win + "%";
    mark.title = _("Summarized at {limit} tokens", { limit: fmtTok(c.limit) });
    m.appendChild(mark);
  }
  return m;
}
function ldHost(url) { try { return new URL(url).host || url; } catch { return url || ""; } }
function ldCi(w) {
  const s = el("span", "ld-ci");
  s.dataset.ci = w.state === "merged" ? "merged" : w.state === "closed" ? "closed" : w.mergeable === false ? "failure" : (w.ci || "none");
  return s;
}
const ldRunFirst = (subs) => subs.filter((s) => s.status === "running").concat(subs.filter((s) => s.status !== "running"));
function ldAgentWord(s) { return { running: _("Working"), done: _("Done"), failed: _("Failed"), stopped: _("Stopped") }[s.status] || String(s.status || ""); }
function ldDoors() {
  const nav = el("nav", "ld-doors");
  nav.setAttribute("aria-label", _("In this chat"));
  const h = el("div", "ld-doors-h");
  h.appendChild(el("h3", "", _("In this chat")));
  nav.appendChild(h);
  const { n } = changeTotals();
  nav.appendChild(ldDoor("changes", _("Changes"), n === 1 ? _("1 file") : n ? _("{n} files", { n }) : _("None")));
  const c = ldCtx();
  nav.appendChild(ldDoor("context", _("Context"), c.win ? Math.round(c.pct) + "%" : "", c.pct > 75 ? "hot" : ""));
  const t = LD.peek.tabs;
  const tabs = t && t.ok ? t.tabs || [] : [];
  nav.appendChild(ldDoor("browser", _("Browser"), tabs.length ? (tabs.length === 1 ? _("1 tab") : _("{n} tabs", { n: tabs.length })) : t ? _("Closed") : ""));
  const r = LD.peek.prs;
  const rows = (r && r.watching) || [];
  const red = rows.filter((w) => w.state === "open" && (w.ci === "failure" || w.mergeable === false)).length;
  nav.appendChild(ldDoor("prs", _("Pull requests"), red ? _("{n} failing", { n: red }) : rows.length ? String(rows.length) : r ? _("None") : "", red ? "bad" : ""));
  const subs = (LD.peek.subs && LD.peek.subs.subs) || [];
  const run = subs.filter((s) => s.status === "running").length;
  nav.appendChild(ldDoor("agents", _("Subagents"), run ? _("{n} working", { n: run }) : subs.length ? String(subs.length) : LD.peek.subs ? _("None") : "", run ? "live" : ""));
  return nav;
}

/* ================================================================== This chat */
// The open chat's row: the session list leaves the main chat out (it is Everything), so it is made up here.
function ldChatRow() {
  const id = S.status.session;
  if (!id) return null;
  if (id === DUET.main || id === S.status.main) return { id, main: true };
  const row = (S.sessions || []).find((x) => x.id === id);
  if (row) return row;
  return { id, title: S.status.title || "" };
}
function dChatPage() {
  const body = $("#panelBody");
  if (!body) return;
  const keep = body.scrollTop;
  const row = ldChatRow();
  const name = wvChatTitle(row, DUET.main);
  const items = parseTodo(S.todo);
  const needs = S.perms ? S.perms.size : 0;
  const state = wvChatState({ busy: S.busy, needs, items });
  const kicker = [name.kicker, row && row.updated ? _("updated {ago}", { ago: dAgo(row.updated) }) : ""].filter(Boolean).join(" · ");
  const page = el("div", "ld-page ld-chat");
  page.appendChild(ldIn(ldHead(kicker, name.title, state, wvChatLine(state, items, needs)), 0));
  if (items.length) {
    const plan = el("section", "ld-plan");
    const h = el("div", "ld-plan-h");
    h.append(el("h3", "", _("Plan")), el("span", "ld-plan-v", wvPlanCount(items)));
    plan.append(h, ldTimeline(items, LD.planOpen, () => { LD.planOpen = !LD.planOpen; dChatPage(); }));
    page.appendChild(ldIn(plan, 1));
  }
  page.appendChild(ldIn(ldDoors(), 2));
  body.replaceChildren(page);
  body.scrollTop = keep;
  // it is drawn again for every new message and every step: it rises in once, when the pane opens on this chat
  atParts(body, "chat:" + (row ? row.id : ""));
  ldPeek(false);
  if (!LD.peekTimer) ldPeekLoop();
}

/* ================================================================== a part's page */
// Every part's page opens the same way: back to the chat's page, the part's name, its sentence.
function ldDetail(part, title, lede) {
  const page = el("div", "ld-page ld-detail");
  page.dataset.part = part;
  const back = el("button", "ld-back");
  back.type = "button";
  back.append(ldIcon(IC.back), document.createTextNode(_("This chat")));
  back.addEventListener("click", () => openPanel("plan"));
  page.appendChild(back);
  const h = el("header", "ld-head");
  h.appendChild(el("h2", "at-display ld-title", title));
  if (lede) h.appendChild(typeof lede === "string" ? el("p", "ld-lede", lede) : lede);
  page.appendChild(h);
  return page;
}
// A heading inside a part's page, with room for one act at its end.
function ldH(title, act) {
  const h = el("div", "ld-h");
  h.appendChild(el("h3", "", title));
  if (act) h.appendChild(act);
  return h;
}
function ldPaint(page, key) {
  const body = $("#panelBody");
  const keep = body.scrollTop;
  body.replaceChildren(page);
  body.scrollTop = keep;
  atParts(body, key);
}

/* ---------------------------------------------------------- Changes */
function ldChangesPage() {
  const { a, d, n } = changeTotals();
  const lede = el("p", "ld-lede");
  if (n) {
    lede.append(document.createTextNode(n === 1 ? _("1 file changed, ") : _("{n} files changed, ", { n })), ldPlusMinus(a, d),
      document.createTextNode(_(". Each one can be undone on its own.")));
  } else lede.textContent = _("ALICE hasn't changed a file in this chat yet. When it does, each file shows here with what changed in it, and you can undo it.");
  const page = ldDetail("changes", _("Changes"), lede);
  if (n) {
    const open = (c, i) => (c.path in LD.files ? LD.files[c.path] : n <= 3 || i === 0);
    const anyOpen = S.changes.some(open);
    page.appendChild(ldIn(ldH(_("Files"), ldLink(anyOpen ? _("Fold all") : _("Show all"), () => {
      for (const c of S.changes) LD.files[c.path] = !anyOpen;
      ldChangesPage();
    })), 1));
    const list = el("div", "ld-files");
    S.changes.forEach((c, i) => {
      const f = el("div", "ld-file");
      const isOpen = open(c, i);
      f.classList.toggle("is-open", isOpen);
      const h = el("button", "ld-file-h");
      h.type = "button";
      h.setAttribute("aria-expanded", String(isOpen));
      h.append(ldSt(c.status), ldPath(c.path), ldPlusMinus(c.added, c.removed));
      h.addEventListener("click", () => { LD.files[c.path] = !isOpen; ldChangesPage(); });
      const undo = ldLink(_("Undo"), () => revertFile(c), "is-undo");
      undo.title = _("Undo this file");
      const top = el("div", "ld-file-top");
      top.append(h, undo);
      f.appendChild(top);
      if (isOpen) {
        const diff = el("div", "ld-diff");
        if (c.binary) diff.appendChild(el("p", "ld-quiet", _("A binary file: there is no text to compare.")));
        else if (c.diff) diff.appendChild(renderDiff(c.diff, c.path).box);
        else diff.appendChild(el("p", "ld-quiet", _("No difference to show.")));
        f.appendChild(diff);
      }
      list.appendChild(f);
    });
    page.appendChild(ldIn(list, 2));
  }
  ldPaint(page, "changes");
}

/* ---------------------------------------------------------- Context */
function ldContextPage() {
  const c = ldCtx();
  const st = S.status;
  const page = ldDetail("context", _("Context"), c.win
    ? _("This chat uses {used} of the {all} tokens the model can hold at once.", { used: fmtTok(c.used), all: fmtTok(c.win) })
    : _("No request has gone to the model yet, so nothing is counted."));
  if (c.win) {
    const big = el("div", "ld-gauge");
    const num = el("p", "ld-big");
    num.append(el("span", "", String(Math.round(c.pct))), el("small", "", "%"));
    big.append(num, ldMeter(c, true));
    const scale = el("div", "ld-scale");
    scale.append(el("span", "", "0"), el("span", "", fmtTok(c.win)));
    big.appendChild(scale);
    page.appendChild(ldIn(big, 1));
    const why = el("p", "ld-prose", c.limit
      ? _("At {limit} tokens ALICE summarizes the older part of the chat by itself and goes on. The count is what the provider reported for the last request, tool definitions included.", { limit: fmtTok(c.limit) })
      : _("The count is what the provider reported for the last request, tool definitions included."));
    const acts = el("div", "ld-acts");
    acts.appendChild(ldBtn(_("Summarize now"), "is-sm", () => runCommand("/compact")));
    page.append(ldIn(why, 2), ldIn(acts, 3));
  }
  const mins = Math.floor((Date.now() - S.started) / 60000);
  const { a, d, n } = changeTotals();
  const dl = el("dl", "ld-facts");
  for (const [k, v, mono] of [[_("Model"), st.model || _("none"), !!st.model], [_("Effort"), (THINK[st.thinking] || [st.thinking || "?"])[0]],
    [_("Permission mode"), (MODES[st.mode] || [st.mode])[0]], [_("Decider"), st.decider || _("none")], [_("Folder"), st.cwd || "", true],
    [_("Git branch"), st.branch || _("none"), true], [_("Session"), st.session || "", true],
    [_("Open for"), mins < 1 ? _("under 1 min") : _("{m} min", { m: mins })],
    [_("Today"), _("{n} requests", { n: st.today_requests || 0 })], [_("Changes"), n ? _("{n} files", { n }) + ` +${a} −${d}` : _("none")]]) {
    dl.append(el("dt", "", k), el("dd", mono ? "is-mono" : "", v));
  }
  const about = el("section", "ld-sec");
  about.append(ldH(_("About this chat")), dl);
  page.appendChild(ldIn(about, 4));
  ldPaint(page, "context");
}

/* ---------------------------------------------------------- Browser */
// The live view keeps ui.js's loop (bbTick, browserLoop, bbSend, bbTabsMenu): this page only gives it its elements.
function ldBrowserPage() {
  const body = $("#panelBody");
  const drawn = body.querySelector(".ld-bb");
  if (drawn) { ldBbIdle(drawn); return; }  // already drawn: only the picture changes, and what the empty view says
  const page = ldDetail("browser", _("Browser"), "");
  page.classList.add("ld-bb");
  const bar = el("div", "ld-bb-bar");
  const ib = (icon, label, fn) => {
    const b = el("button", "at-ib");
    b.type = "button";
    b.title = label;
    b.setAttribute("aria-label", label);
    b.appendChild(ldIcon(icon));
    b.addEventListener("click", fn);
    return b;
  };
  const url = el("input", "at-field ld-url");
  url.placeholder = _("Address or search");
  url.setAttribute("aria-label", url.placeholder);
  url.spellcheck = false;
  url.addEventListener("keydown", (e) => { if (e.key === "Enter") { bbSend({ type: "navigate", url: url.value }); url.blur(); } });
  url.addEventListener("focus", () => url.select());
  const tabs = ib(IC.list, _("Tabs"), () => bbTabsMenu(tabs));
  bar.append(ib(IC.back, _("Back"), () => bbSend({ type: "back" })), ib(IC.fwd, _("Forward"), () => bbSend({ type: "forward" })),
    ib(IC.reload, _("Reload"), () => bbSend({ type: "reload" })), url, tabs);
  const view = el("div", "ld-bb-view");
  view.tabIndex = 0;
  view.setAttribute("aria-label", _("The browser's page"));
  const img = el("img", "ld-bb-img");
  img.alt = "";
  img.draggable = false;
  img.hidden = true;
  const idle = el("div", "ld-bb-idle");
  const start = ldBtn(_("Start the browser"), "is-p", async () => {
    start.disabled = true;
    start.textContent = _("Opening…");
    const r = await api("/api/browser/input", { type: "start" });
    if (!r || !r.ok) { toast((r && r.error) || _("could not open")); start.disabled = false; start.textContent = _("Start the browser"); }
  });
  idle.append(el("p", "at-display ld-bb-say"),
    el("p", "ld-prose", _("When ALICE works on the web you watch it here as it happens, and you can take over at any moment by clicking and typing. Sites you sign in to stay signed in.")),
    start);
  start.classList.add("ld-bb-start");
  view.append(img, idle);
  const pos = (e) => {
    const f = BB.frame, r = img.getBoundingClientRect();
    return f ? { x: ((e.clientX - r.left) / r.width) * f.w, y: ((e.clientY - r.top) / r.height) * f.h } : null;
  };
  img.addEventListener("click", (e) => { const p = pos(e); if (p) { view.focus(); bbSend({ type: "click", ...p }); } });
  img.addEventListener("dblclick", (e) => { const p = pos(e); if (p) bbSend({ type: "click", ...p, count: 2 }); });
  img.addEventListener("contextmenu", (e) => { e.preventDefault(); const p = pos(e); if (p) bbSend({ type: "click", ...p, button: "right" }); });
  view.addEventListener("wheel", (e) => {
    e.preventDefault();
    const p = pos(e) || { x: 0, y: 0 };
    bbSend({ type: "scroll", ...p, dy: e.deltaY });
  }, { passive: false });
  const SPECIAL = new Set(["Enter", "Backspace", "Tab", "Escape", "Delete", "ArrowLeft", "ArrowUp", "ArrowRight",
    "ArrowDown", "Home", "End", "PageUp", "PageDown"]);
  view.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;  // shortcuts stay in the app (paste arrives as a paste event)
    if (SPECIAL.has(e.key)) { e.preventDefault(); bbSend({ type: "key", key: e.key }); }
    else if (e.key.length === 1) { e.preventDefault(); bbSend({ type: "text", text: e.key }); }
  });
  view.addEventListener("paste", (e) => {
    const t = e.clipboardData && e.clipboardData.getData("text");
    if (t) { e.preventDefault(); bbSend({ type: "text", text: t }); }
  });
  const foot = el("p", "ld-bb-foot");
  page.append(bar, view, foot);
  body.replaceChildren(page);
  atParts(body, "browser");
  BB.url = url; BB.img = img; BB.idle = idle; BB.foot = foot;
  ldBbIdle(page);
  browserLoop();
}
// The empty view goes by the tabs list the door reads: with a tab open the browser is running and only its first
// picture is on the way, so it says so and offers no Start, rather than "closed" beside a door that says "1 tab".
function ldBbIdle(page) {
  const t = LD.peek.tabs;
  const open = !!(t && t.ok && !t.idle && (t.tabs || []).length);
  const say = page.querySelector(".ld-bb-say"), start = page.querySelector(".ld-bb-start");
  if (say) say.textContent = open ? _("Connecting to the browser…") : _("The browser is closed.");
  if (start) start.hidden = open;
}

/* ---------------------------------------------------------- Pull requests */
async function ldPrsPage(force) {
  clearInterval(LD.prTimer);
  LD.prTimer = setInterval(() => {
    if (!(PREFS.panel && PREFS.tab === "prs")) { clearInterval(LD.prTimer); return; }
    if (!document.hidden) ldPrsPage(false);
  }, 30000);
  if (LD.prBusy) return;
  const body = $("#panelBody");
  if (!body.querySelector('.ld-detail[data-part="prs"]')) {
    const wait = ldDetail("prs", _("Pull requests"), _("Asking GitHub…"));
    wait.appendChild(el("span", "at-skel"));
    ldPaint(wait, "prs");
  }
  LD.prBusy = true;
  let r;
  try { r = await api("/api/prs" + (force ? "?force=1" : "")); } finally { LD.prBusy = false; }
  if (!(PREFS.panel && PREFS.tab === "prs")) return;
  if (r) LD.peek.prs = r;
  const rows = (r && r.watching) || [];
  const lede = rows.length
    ? (rows.length === 1 ? _("ALICE watches one pull request. When its checks turn red, or a review comment or a conflict arrives, it can fix it by itself.")
      : _("ALICE watches {n} pull requests. When their checks turn red, or a review comment or a conflict arrives, it can fix them by itself.", { n: rows.length }))
    : _("ALICE watches the pull requests it opens, or one you name in a chat (\"follow this PR\"). When checks turn red, or a review comment or a conflict arrives, it can fix it by itself.");
  const page = ldDetail("prs", _("Pull requests"), lede);
  const tools = el("div", "ld-acts");
  tools.appendChild(ldLink(_("Check again now"), () => ldPrsPage(true)));
  page.appendChild(ldIn(tools, 1));
  if (!r || (!r.ok && !rows.length)) page.appendChild(ldIn(el("p", "ld-warn", (r && r.error) || _("GitHub could not be reached.")), 2));
  if (r && r.suggest) {
    const s = r.suggest;
    const box = el("div", "ld-offer");
    box.append(el("p", "", _("The open pull request of this branch ({branch}) isn't watched yet.", { branch: s.head })),
      el("p", "ld-strong", `#${s.number} ${s.title}`));
    const b = ldBtn(_("Watch it"), "is-p is-sm", () => { b.disabled = true; ldPrAct("watch", { repo: s.repo, number: s.number }); });
    box.appendChild(b);
    page.appendChild(ldIn(box, 2));
  }
  const list = el("div", "ld-prs");
  for (const w of rows) list.appendChild(ldPr(w));
  if (rows.length) page.appendChild(ldIn(list, 3));
  if (rows.length) page.appendChild(ldIn(el("p", "ld-quiet", _("ALICE's core looks every few minutes. A fix arrives in the chat that opened the pull request.")), 4));
  ldPaint(page, "prs");
}
async function ldPrAct(path, body) {
  const r = await api("/api/prs/" + path, body);
  if (!r || !r.ok) toast((r && r.error) || _("didn't work"));
  else if (r.note && path !== "flag") toast(r.note);
  ldPrsPage(true);
}
function ldPr(w) {
  const key = w.repo + "#" + w.number;
  const a = el("article", "ld-pr");
  const top = el("p", "ld-pr-top");
  const t = el("a", "ld-pr-t");
  t.append(el("span", "ld-num", `#${w.number}`), document.createTextNode(" " + (w.title || "")));
  if (w.url) { t.href = w.url; t.target = "_blank"; t.rel = "noopener"; }
  top.append(ldCi(w), t);
  a.appendChild(top);
  const say = [w.error || "", wvPrSay(w)].filter(Boolean).join(" ");
  a.appendChild(el("p", "ld-pr-say", say));
  if (w.status) a.appendChild(el("p", "ld-pr-now", w.status));
  const bits = [w.repo];
  if (w.head) bits.push(`${w.head} → ${w.base}`);
  if (w.sha) bits.push(w.sha);
  if (w.draft) bits.push(_("draft"));
  a.appendChild(el("p", "ld-pr-meta", bits.join(" · ")));
  const acts = el("div", "ld-acts");
  if (!w.finished && w.state !== "merged" && w.state !== "closed") {
    const on = PR_FLAGS.filter(([k]) => w[k]).length;
    const fold = el("details", "ld-own");
    fold.open = !!LD.prFold[key];
    fold.addEventListener("toggle", () => { LD.prFold[key] = fold.open; });
    const sum = el("summary", "");
    sum.append(el("span", "", _("What ALICE does on its own")), el("span", "ld-own-n", on ? _("{n} of {all} on", { n: on, all: PR_FLAGS.length }) : _("all off")));
    fold.appendChild(sum);
    for (const [k, label] of PR_FLAGS) {
      const row = el("label", "ld-own-row");
      row.append(el("span", "", label), ldSwitch(!!w[k], label, async (v) => {
        let confirmed = false;
        if (k === "auto_merge" && v) {
          confirmed = await confirmDialog(_("Automatic merge"),
            _("#{n}: ALICE will merge the PR itself when CI is green and there are no open comments or conflicts.", { n: w.number }), _("Turn on"));
          if (!confirmed) return;
        }
        ldPrAct("flag", { repo: w.repo, number: w.number, flag: k, value: v, confirmed });
      }));
      fold.appendChild(row);
    }
    a.appendChild(fold);
    if (w.ci === "failure") {
      const b = ldLink(_("Run the red jobs again"), () => { b.disabled = true; ldPrAct("rerun", { repo: w.repo, number: w.number }); });
      acts.appendChild(b);
    }
  }
  if (w.history && w.history.length) {
    acts.appendChild(ldLink(LD.prHist[key] ? _("Hide what happened") : _("What happened"), () => { LD.prHist[key] = !LD.prHist[key]; ldPrsPage(false); }));
  }
  acts.appendChild(ldLink(w.finished ? _("Remove") : _("Stop watching"), () => ldPrAct("unwatch", { repo: w.repo, number: w.number }), "is-quiet"));
  a.appendChild(acts);
  if (LD.prHist[key] && w.history && w.history.length) {
    const ol = el("ol", "ld-hist");
    for (const h of w.history) ol.appendChild(el("li", "", h));
    a.appendChild(ol);
  }
  return a;
}

/* ---------------------------------------------------------- Subagents */
async function ldAgentsPage() {
  if (AGP.busy) { AGP.again = true; return; }
  AGP.busy = true;
  let r;
  try { r = await api("/api/subagents"); } finally { AGP.busy = false; }
  if (AGP.again) { AGP.again = false; setTimeout(ldAgentsPage, 50); }
  if (!(PREFS.panel && PREFS.tab === "agents") || !r) return;
  LD.peek.subs = r;
  const subs = ldRunFirst(r.subs || []);
  const run = subs.filter((s) => s.status === "running").length;
  const lede = subs.length
    ? (run === 1 ? _("1 of the {n} agents this chat handed work to is working now. Stop it, or send a finished one a follow-up.", { n: subs.length })
      : run ? _("{run} of the {n} agents this chat handed work to are working now. Stop one, or send a finished one a follow-up.", { run, n: subs.length })
      : _("This chat handed work to {n} agents. Send a finished one a follow-up to go on where it stopped.", { n: subs.length }))
    : _("When ALICE hands a job to a subagent (\"research this in the background\", \"review the three modules in parallel\") you watch it here: what it is doing and how far it got.");
  const page = ldDetail("agents", _("Subagents"), lede);
  const wf = el("div", "ld-wf");
  page.appendChild(wf);
  const rest = el("div", "ld-agents-rest");
  if (subs.length) {
    const list = el("div", "ld-agents");
    for (const s of subs) list.appendChild(ldAgent(s));
    rest.appendChild(list);
  }
  const defs = el("section", "ld-sec");
  const box = el("div", "ld-defs");
  defs.append(ldH(_("Custom agents"), ldLink(_("New agent"), () => { AGP.editing = {}; ldDefs(box, r.defs || []); })), box);
  ldDefs(box, r.defs || []);
  rest.appendChild(defs);
  const body = $("#panelBody");
  const keep = body.scrollTop;
  body.replaceChildren(page);
  wfMount(wf, rest);
  body.scrollTop = keep;
  atParts(body, "agents");
}
function ldAgent(s) {
  const a = el("article", "ld-agent");
  const top = el("p", "ld-pr-top");
  const dot = el("span", "ld-ci");
  dot.dataset.ci = { running: "pending", done: "success", failed: "failure" }[s.status] || "none";
  top.append(dot, el("b", "ld-agent-t", s.label || s.id), el("span", "ld-agent-id", s.id));
  a.appendChild(top);
  const bits = [ldAgentWord(s), s.steps === 1 ? _("1 step") : _("{n} steps", { n: s.steps }), fmtSecs(s.secs || 0)];
  if (s.kind) bits.push(s.kind);
  if (s.background) bits.push(_("in the background"));
  if (s.turns > 1) bits.push(_("turn {n}", { n: s.turns }));
  a.appendChild(el("p", "ld-pr-meta", bits.join(" · ")));
  if (s.status === "running" && s.last) a.appendChild(el("p", "ld-pr-now", s.last));
  if (s.result) a.appendChild(el("p", "ld-agent-r", s.result));
  if (s.status === "running") {
    const acts = el("div", "ld-acts");
    const b = ldLink(_("Stop it"), () => { b.disabled = true; agAct("/api/subagents/stop", { id: s.id }); });
    acts.appendChild(b);
    a.appendChild(acts);
  } else {
    const form = el("div", "ld-follow");
    const inp = el("input", "at-field agp-send");
    inp.type = "text";
    inp.placeholder = _("A follow-up for this agent…");
    inp.setAttribute("aria-label", inp.placeholder);
    const go = ldBtn(_("Send"), "is-sm", () => send());
    const send = () => {
      const t = inp.value.trim();
      if (!t || go.disabled) return;
      go.disabled = true;
      agAct("/api/subagents/send", { id: s.id, text: t });
    };
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
    inp.addEventListener("blur", () => { if (!inp.value && AGP.stale) { AGP.stale = false; renderAgentsPane(); } });
    form.append(inp, go);
    a.appendChild(form);
  }
  return a;
}
function ldDefs(box, defs) {
  box.replaceChildren();
  if (AGP.editing) box.appendChild(ldAgentForm(AGP.editing, box, defs));
  if (!defs.length && !AGP.editing) {
    box.appendChild(el("p", "ld-quiet", _("None yet. Give a role a name and instructions (a reviewer that only reads, a test writer) and ALICE calls it when a job fits. You can also ask for one in a chat: \"define a test-writer agent for me\".")));
  }
  for (const a of defs) {
    const d = el("article", "ld-def");
    const top = el("p", "ld-pr-top");
    top.append(el("b", "ld-agent-t", a.name), el("span", "ld-word", a.where === "project" ? _("this project") : _("every project")));
    d.append(top, el("p", "ld-pr-say", a.description || ""),
      el("p", "ld-pr-meta", [_("tools: {tools}", { tools: a.tools.length ? a.tools.join(", ") : _("all") }),
        _("model: {model}", { model: a.model || _("the main agent") }), _("{n} steps", { n: a.max_steps })].join(" · ")));
    const acts = el("div", "ld-acts");
    acts.append(ldLink(_("Edit"), () => { AGP.editing = { ...a, editing: true }; ldDefs(box, defs); }),
      ldLink(_("Delete"), async () => {
        if (await confirmDialog(_("Delete the agent"), _("The definition of {name} will be deleted ({path}).", { name: a.name, path: a.path }), _("Delete"))) {
          agAct("/api/agents/delete", { name: a.name });
        }
      }, "is-bad"));
    d.appendChild(acts);
    box.appendChild(d);
  }
}
function ldAgentForm(a, box, defs) {
  const f = el("form", "ld-form");
  f.addEventListener("submit", (e) => e.preventDefault());
  const field = (label, node) => {
    const w = el("label", "ld-field");
    w.append(el("span", "ld-field-l", label), node);
    return w;
  };
  const input = (v, ph) => { const i = el("input", "at-field"); i.type = "text"; i.value = v || ""; i.placeholder = ph; return i; };
  const name = input(a.name, "test-writer");
  if (a.editing) name.disabled = true;
  const desc = input(a.description, _("Writes unit tests for changed code; doesn't change the application code"));
  const prompt = el("textarea", "at-field");
  prompt.rows = 7;
  prompt.value = a.prompt || "";
  prompt.placeholder = _("You are a meticulous test writer. Read the given files, write tests for the missing cases, run them and report briefly…");
  const tools = input((a.tools || []).join(", "), _("empty: all · e.g. read_file, grep, glob, list_dir, git"));
  const model = input(a.model, _("empty: the main agent · brain, fast or provider:model"));
  const steps = el("input", "at-field");
  steps.type = "number"; steps.min = 1; steps.max = 200; steps.value = a.max_steps || 40;
  const where = el("select", "at-field");
  for (const [v, t] of [["user", _("In every project (~/.alice/agents)")], ["project", _("Only in this project (.alice/agents)")]]) {
    const o = el("option", "", t); o.value = v; where.appendChild(o);
  }
  where.value = a.where || "user";
  const err = el("p", "ld-warn");
  err.hidden = true;
  const save = ldBtn(a.editing ? _("Save") : _("Add"), "is-p is-sm", async () => {
    save.disabled = true;
    const r = await api("/api/agents/save", { name: name.value, description: desc.value, prompt: prompt.value,
      tools: tools.value.split(",").map((t) => t.trim()).filter(Boolean), model: model.value,
      max_steps: Number(steps.value) || 40, where: where.value });
    save.disabled = false;
    if (!r || !r.ok) { err.textContent = (r && r.error) || _("could not save"); err.hidden = false; return; }
    AGP.editing = null;
    toast(r.note || _("saved"));
    renderAgentsPane();
  });
  const cancel = ldLink(_("Cancel"), () => { AGP.editing = null; ldDefs(box, defs); });
  const acts = el("div", "ld-acts");
  acts.append(save, cancel);
  const two = el("div", "ld-two");
  two.append(field(_("Model"), model), field(_("Most steps"), steps));
  f.append(el("p", "ld-form-t", a.editing ? _("Edit {name}", { name: a.name }) : _("A new agent")),
    field(_("Name"), name), field(_("When to use it"), desc), field(_("Instructions"), prompt),
    field(_("Tools"), tools), two, field(_("Where"), where), err, acts);
  return f;
}

/* ================================================================== the pane draws through this page */
{
  // eslint-disable-next-line no-func-assign
  renderPanel = function () {
    if (!PREFS.panel) return;
    if (!LD_PARTS.includes(PREFS.tab)) PREFS.tab = "plan";
    app.classList.remove("d-chat-detail");
    app.classList.add("ld-on");
    app.classList.toggle("panel-browser", PREFS.tab === "browser");
    if (typeof dChatBack === "function") dChatBack(null);
    const tab = PREFS.tab;
    if (tab === "plan") dChatPage();
    else if (tab === "changes") ldChangesPage();
    else if (tab === "context") ldContextPage();
    else if (tab === "browser") ldBrowserPage();
    else if (tab === "prs") ldPrsPage(false);
    else if (tab === "agents") { loadWorkflows(); ldAgentsPage(); }
  };
  // ui.js and duet.js call these by name (a status, a flag, a new subagent): they draw this page's views now
  // eslint-disable-next-line no-func-assign
  renderPrPane = function (force) { return ldPrsPage(force); };
  // eslint-disable-next-line no-func-assign
  renderAgentsPane = function () { return ldAgentsPage(); };
  // eslint-disable-next-line no-func-assign
  renderBrowserPane = function () { return ldBrowserPage(); };
}
// opened with the pane already on (ui.js drew its old tab before this file ran): start on the chat's page
if (PREFS.panel) { PREFS.tab = "plan"; renderPanel(); }

/* ================================================================== a task's page */
// The rows in the order the list shows them, for "3 of 18" and the arrows.
// the order the arrows walk: the list's own order, group by group (the Tasks list below)
function ldListKeys() {
  const rows = ltRowsFor(PANE.tab).map((r) => ({ r, st: ltState(r) }));
  const out = [];
  for (const [gid] of LT_GROUPS[PANE.tab] || LT_GROUPS.all) for (const x of rows) if (ltGroup(x.r, x.st) === gid) out.push(x.r.key);
  return out;
}
function ldNav(r) {
  const nav = wvNav(ldListKeys(), r.key);
  const bar = el("div", "ld-nav");
  // a task that the chosen tab leaves out has no place to count from: no "0 of 3", no dead arrows
  if (!nav.index) { bar.hidden = true; return bar; }
  const go = (key) => { const x = key && paneRows().find((y) => y.key === key); if (x) taskPage(x); };
  const mk = (cls, icon, label, to) => {
    const b = el("button", "at-ib " + cls);
    b.type = "button";
    b.setAttribute("aria-label", label);
    b.title = label;
    b.appendChild(ldIcon(icon));
    b.disabled = !to;
    b.addEventListener("click", () => go(to));
    return b;
  };
  bar.append(mk("ld-prev", IC.back, _("Previous task"), nav.prev),
    el("span", "ld-pos", _("{i} of {n}", { i: nav.index, n: nav.total })),
    mk("ld-next", IC.fwd, _("Next task"), nav.next));
  return bar;
}
function ldTaskHost() {
  let host = $("#svTask");
  if (!host) {
    host = el("div", "ld-page ld-task");
    host.id = "svTask";
    const old = $('#taskPage [data-part="task-overview"]');
    old.parentElement.prepend(host);
  }
  // the page's old overview is drawn by duet.js underneath; this page takes its place
  $('#taskPage [data-part="task-overview"]').hidden = true;
  $("#tpExtra").hidden = true;
  return host;
}
// An answer reads as prose on the page, with a rule down its side, not as a box.
function ldAnswer(md) {
  const q = el("div", "ld-answer");
  q.appendChild(renderMd(String(md)));
  return q;
}
function ldSection(title, node, i) {
  const s = el("section", "ld-sec");
  s.append(ldH(title), node);
  return ldIn(s, i);
}
function ldActs(acts) {
  const row = el("div", "ld-acts");
  row.append(...acts);
  return row;
}
function ldWorkPage(r, host) {
  const w = r.work;
  const state = r.done ? "done" : wvTaskState(w);
  const h = LD.hist[w.id];
  const items = h && h.updated === w.updated ? h.items : null;
  if (!items) {
    api("/api/history?sid=" + encodeURIComponent(w.id)).then((x) => {
      LD.hist[w.id] = { updated: w.updated, items: Array.isArray(x) ? x : (x && x.messages) || [] };
      if (DUET.pageTask === r.key) ldTaskPage(r);
    });
  }
  const said = wvFromHistory(items || []);
  const kicker = [_("Task"), w.updated ? _("updated {ago}", { ago: dAgo(w.updated) }) : ""].filter(Boolean).join(" · ");
  host.appendChild(ldIn(ldHead(kicker, r.title, state, ldLabel(state), wvSummary(said.ask || w.summary || "", 260)), 1));
  const acts = [ldBtn(_("Open the chat"), "is-sm", () => { closeTaskPage(); resume(w.id); })];
  if (w.state === "running") acts.push(ldBtn(_("Stop"), "is-sm", () => api("/api/stop", { sid: w.id }).then(dWorkSoon)));
  else if (r.done) acts.push(ldBtn(_("Mark as not done"), "is-sm", () => dWorkReopen(w)));
  else acts.push(ldBtn(_("Mark as done"), "is-p is-sm", () => dWorkDone(w).then(() => closeTaskPage())));
  host.appendChild(ldIn(ldActs(acts), 2));
  if (!items) { host.appendChild(ldIn(el("span", "at-skel"), 3)); return; }
  const steps = wvTaskSteps(items, w.state === "running", (it) => verbFor(it.name)[0]);
  if (steps.length) {
    const open = !!LD.taskOpen[w.id];
    host.appendChild(ldSection(_("What ALICE did"), ldTimeline(steps, open, () => { LD.taskOpen[w.id] = !open; ldTaskPage(r); }), 3));
  }
  if (said.answer) host.appendChild(ldSection(_("The answer"), ldAnswer(said.answer), 4));
  const files = items.filter((it) => it.type === "tool").flatMap((it) => it.files || []);
  if (files.length) host.appendChild(ldSection(_("Files"), fileCards(files), 5));
}
function ldSuggestPage(r, host) {
  const g = r.suggestion;
  const kicker = [_("Suggestion"), g.ts ? _("added {ago}", { ago: dAgo(g.ts) }) : ""].filter(Boolean).join(" · ");
  host.appendChild(ldIn(ldHead(kicker, r.title, "suggested", _("Waiting for you to start it, or to set it aside."), wvSummary(g.why || "", 260)), 1));
  host.appendChild(ldIn(ldActs([ldBtn(_("Start"), "is-p is-sm", () => dSuggestion(g, "accept")),
    ldBtn(_("Not now"), "is-sm", () => dSuggestion(g, "dismiss").then(() => closeTaskPage()))]), 2));
  if (g.prompt) host.appendChild(ldSection(_("What ALICE would do"), ldAnswer(g.prompt), 3));
}
function ldSchedulePage(r, host) {
  const x = r.task;
  const state = x.enabled ? "scheduled" : "off";
  const line = x.enabled ? [x.when || "", x.next_run ? _("Next run: {when}", { when: dWhen(x.next_run) }) : ""].filter(Boolean).join(" · ")
    : _("Paused. It runs again when you resume it.");
  host.appendChild(ldIn(ldHead(_("Scheduled task"), x.name || r.title, state, line || ldLabel(state), wvSummary(x.responsibility || x.description || "", 260)), 1));
  host.appendChild(ldIn(ldActs([ldBtn(_("Run now"), "is-p is-sm", () => taskCall("run", { id: x.id }).then(taskAfter(_("started")))),
    ldBtn(x.enabled ? _("Pause") : _("Resume"), "is-sm",
      () => taskCall("enable", { id: x.id, enabled: !x.enabled }).then(taskAfter(x.enabled ? _("paused") : _("running again")))),
    ldBtn(_("View history"), "is-sm", () => taskLog(x.id))]), 2));
  if (x.last_result) host.appendChild(ldSection(x.last_run ? _("Last run: {when}", { when: dWhen(x.last_run) }) : _("Last run"), ldAnswer(x.last_result), 3));
}
function ldProjectPage(r, host) {
  const p = r.project;
  const state = { needs: "needs", err: "stopped", ready: "review", off: "paused", run: "run" }[r.kind] || "idle";
  const n = (p.members || []).length;
  const kicker = [_("Team"), p.updated ? _("updated {ago}", { ago: dAgo(p.updated) }) : ""].filter(Boolean).join(" · ");
  const line = [ldLabel(state), n ? _("{n} agents", { n }) : ""].filter(Boolean).join(" · ");
  host.appendChild(ldIn(ldHead(kicker, r.title, state, line, wvSummary(p.goal || "", 260)), 1));
  host.appendChild(ldIn(ldActs([ldBtn(_("Open the team"), "is-sm", () => { closeTaskPage(); openProject(p.id); })]), 2));
  if (n) {
    const st = (s) => ({ done: "done", stopped: "error", failed: "error", running: "doing", review: "done" }[s] || "");
    const steps = p.members.map((m) => ({ text: [m.name || m.role || _("Agent"), m.task || ""].filter(Boolean).join(" · "), state: st(m.status) }));
    host.appendChild(ldSection(_("The team"), ldTimeline(steps, true, null), 3));
  }
  if (p.summary || p.result) host.appendChild(ldSection(_("The answer"), ldAnswer(p.summary || p.result), 4));
}
function ldApprovalPage(r, host) {
  const a = r.approval;
  const kicker = [_("Waiting for you"), r.ago ? _("updated {ago}", { ago: dAgo(r.ago) }) : ""].filter(Boolean).join(" · ");
  host.appendChild(ldIn(ldHead(kicker, r.title, "needs", _("ALICE stopped here and goes on once you answer."), wvSummary(a.body || "", 260)), 1));
  host.appendChild(ldSection(_("Your answer"), decisionCard(a), 2));
}
function ldTaskPage(r) {
  const host = ldTaskHost();
  // a redraw keeps the reader where they were
  const scroller = host.closest('[data-part="thread-scroller"]');
  const top = scroller && host.dataset.key === r.key ? scroller.scrollTop : 0;
  host.dataset.key = r.key;
  host.replaceChildren(ldIn(ldNav(r), 0));
  if (r.work) ldWorkPage(r, host);
  else if (r.suggestion) ldSuggestPage(r, host);
  else if (r.task) ldSchedulePage(r, host);
  else if (r.project) ldProjectPage(r, host);
  else if (r.approval) ldApprovalPage(r, host);
  else host.appendChild(ldIn(ldHead(_("Task"), r.title, "idle", ldLabel("idle")), 1));
  // nothing rises in again on a redraw of the same task (atelier.js)
  atParts(host, r.key);
  if (scroller && top) scroller.scrollTop = top;
}
{
  // a page that closes rises in again when it opens next, the same task or chat included
  const ldCloseTaskBase = closeTaskPage;
  // eslint-disable-next-line no-func-assign
  closeTaskPage = function (...a) { atPartsForget($("#svTask")); return ldCloseTaskBase.apply(this, a); };
  const ldClosePanelBase = closePanel;
  // eslint-disable-next-line no-func-assign
  closePanel = function (...a) { atPartsForget($("#panelBody")); return ldClosePanelBase.apply(this, a); };
}
{
  const ldTaskPageBase = taskPage;
  // eslint-disable-next-line no-func-assign
  taskPage = function (r) {
    const out = ldTaskPageBase(r);
    if (r) ldTaskPage(r);
    return out;
  };
}

/* ================================================================== the Tasks list, #1094 (round 3) */
// The list the Tasks tab (and the full Tasks page) shows, drawn here from scratch: Duet's tabs, quick-add bar,
// sections and rows are hidden and this takes their place. The page reads like the rest of the pane: a serif title
// with one sentence on where the work stands, three words to pick what to see (with their counts), a line to add a
// task, then the tasks grouped by what they ask of you. A row is the task's state mark (which also does the row's
// one quick act), its title, when it last changed, and one line in the state's colour with what it is doing.
const LT_GROUPS = {
  all: [["you", () => _("Needs you")], ["run", () => _("Working")], ["done", () => _("Done")]],
  needs: [["sug", () => _("Suggested")]],
  scheduled: [["on", () => _("Scheduled")], ["off", () => _("Not running")]],
  wait: [["ask", () => _("Questions")], ["rev", () => _("To review")], ["stop", () => _("Stopped")]],
};
// What waits on you, as on the phone's Waiting tab: the tasks that need an answer, a look or a restart, and the
// questions ALICE is asking in the open chat (those are answered in the chat, so their row takes you there).
const LT_WAIT = new Set(["needs", "review", "stopped", "paused"]);
function ltPermRows() {
  const out = [];
  for (const card of (S.perms ? S.perms.values() : [])) {
    if (card.classList.contains("answered")) continue;
    const b = card.querySelector(".perm-qt b"), sm = card.querySelector(".perm-qt small");
    out.push({ key: "perm:" + card._id, perm: card, title: b ? b.textContent : _("ALICE asks for permission"),
      meta: ["", (sm ? sm.textContent : "") || _("Answer it in this chat.")] });
  }
  return out;
}
// a row's state: the keys workview.js and the task page use, so a row and its page never disagree
function ltState(r) {
  if (r.work) return r.done ? "done" : wvTaskState(r.work);
  if (r.suggestion) return "suggested";
  if (r.task) {
    if (!r.task.enabled) return "off";
    if (r.task.running) return "run";
    if (r.task.last_ok === false) return "stopped";
    return "scheduled";
  }
  if (r.approval || r.perm) return "needs";
  if (r.project) return { needs: "needs", err: "stopped", ready: "review", off: "paused", run: "run" }[r.kind] || "idle";
  return "idle";
}
function ltGroup(r, st) {
  if (PANE.tab === "needs") return "sug";
  if (PANE.tab === "scheduled") return r.task && r.task.enabled ? "on" : "off";
  if (PANE.tab === "wait") return st === "needs" ? "ask" : st === "review" ? "rev" : "stop";
  if (st === "run") return "run";
  if (st === "done" || st === "idle") return "done";
  return "you";
}
function ltRowsFor(tab) {
  const rows = paneRows();
  if (tab === "needs") return rows.filter((r) => r.suggestion);
  if (tab === "scheduled") return rows.filter((r) => r.task);
  if (tab === "wait") return ltPermRows().concat(rows.filter((r) => !r.task && !r.suggestion && LT_WAIT.has(ltState(r))));
  return rows.filter((r) => !r.task && !r.suggestion);
}
// the sentence under the title: what runs, what waits for you, or that nothing does
function ltSays(rows) {
  const st = rows.map(ltState);
  const run = st.filter((s) => s === "run").length;
  const you = st.filter((s) => !["run", "done", "idle"].includes(s)).length;
  if (!rows.length) return { state: "idle", text: _("Nothing yet") };
  if (you && run) return { state: "needs", text: _("{n} working, {m} waiting for you", { n: run, m: you }) };
  if (you) return { state: "needs", text: you === 1 ? _("1 task is waiting for you") : _("{n} tasks are waiting for you", { n: you }) };
  if (run) return { state: "run", text: run === 1 ? _("1 task is working") : _("{n} tasks are working", { n: run }) };
  return { state: "done", text: _("Nothing needs you") };
}
// The row's quick act: done / not done for a task chat, start for a suggestion, run now for a scheduled task.
function ltTick(r) {
  if (r.work) return r.done ? [_("Mark as not done, {title}", { title: r.title }), () => dWorkReopen(r.work), IC.check]
    : [_("Mark as done, {title}", { title: r.title }), () => dWorkDone(r.work), IC.check];
  if (r.suggestion) return [_("Start, {title}", { title: r.title }), () => dSuggestion(r.suggestion, "accept"), IC.bolt];
  if (r.task && r.task.enabled === false) return [_("Turn on, {title}", { title: r.title }), () => taskCall("enable", { id: r.task.id, enabled: true }).then(taskAfter(_("running again"))), '<path d="M8 5v14l11-7z"/>'];
  if (r.task) return [_("Run now, {title}", { title: r.title }), () => taskCall("run", { id: r.task.id }).then(taskAfter(_("started"))), IC.reload];
  return null;
}
function ltMark(st, tick) {
  const m = el(tick ? "button" : "span", "lt-mark");
  m.dataset.state = st;
  m.dataset.tint = LD_TINT[st] || "gray";
  // the mark says the state; over a quick act it shows that act's icon on hover
  const ic = st === "done" ? IC.check : st === "stopped" ? IC.x : st === "scheduled" ? IC.clock : st === "suggested" ? IC.bolt : "";
  if (ic) m.appendChild(ldIcon(ic));
  if (tick && tick[2] && tick[2] !== ic) { const h = ldIcon(tick[2]); h.classList.add("lt-act"); m.appendChild(h); }
  if (tick) {
    m.type = "button";
    m.setAttribute("aria-label", tick[0]);
    m.title = tick[0];
    m.addEventListener("click", (e) => { e.stopPropagation(); tick[1](); });
  } else m.setAttribute("aria-hidden", "true");
  return m;
}
function ltRow(r) {
  const st = ltState(r);
  const li = el("li", "lt-row");
  li.dataset.key = r.key;
  li.dataset.state = st;
  li.dataset.tint = LD_TINT[st] || "gray";
  const word = st === "scheduled" ? (r.task.when || _("Scheduled")) : ldLabel(st);
  const line = String((r.meta && r.meta[1]) || "");
  const open = el("button", "lt-open");
  open.type = "button";
  open.dataset.part = "line-open";
  open.setAttribute("aria-label", [r.title || _("(untitled)"), word, line].filter(Boolean).join(", "));
  if (DUET.pageTask === r.key) open.setAttribute("aria-current", "page");
  const top = el("span", "lt-top");
  top.append(el("span", "lt-title", r.title || _("(untitled)")), el("span", "lt-ago", r.ago ? dShort(r.ago) : ""));
  const sub = el("span", "lt-sub");
  sub.appendChild(el("span", "lt-word", word));
  if (line && line !== word) sub.appendChild(el("span", "lt-line", wvSummary(line, 140)));
  open.append(top, sub);
  open.addEventListener("click", () => (r.perm ? ltShowPerm(r.perm) : taskPage(r)));
  if (r.perm) { li.append(ltMark(st, null), open); return li; }
  const more = el("button", "at-ib lt-more");
  more.type = "button";
  more.setAttribute("aria-label", _("More, {title}", { title: r.title || _("(untitled)") }));
  more.title = _("More");
  more.appendChild(ldIcon(IC.more));
  more.addEventListener("click", (e) => { e.stopPropagation(); dTaskMenu(more, r); });
  li.append(ltMark(st, ltTick(r)), open, more);
  return li;
}
// a question from the open chat: back to the chat, the question in view and its first button under the keyboard
function ltShowPerm(card) {
  if (DUET.pageTask) closeTaskPage();
  if (app.dataset.sec !== "chat" && typeof goSection === "function") goSection("chat");
  requestAnimationFrame(() => {
    card.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    const first = card.querySelector(".perm-actions button");
    if (first) first.focus({ preventScroll: true });
  });
}
function ltTabs() {
  const nav = el("div", "lt-tabs");
  nav.setAttribute("role", "tablist");
  nav.setAttribute("aria-label", _("Tasks to show"));
  for (const [id, label] of [["all", _("All")], ["needs", _("Suggested")], ["scheduled", _("Scheduled")], ["wait", _("Waiting")]]) {
    const n = ltRowsFor(id).length;
    const b = el("button", "lt-tab");
    b.type = "button";
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(PANE.tab === id));
    b.dataset.tab = id;
    if (id === "wait" && n) b.dataset.hot = "1";
    b.append(el("span", "", label), el("span", "lt-n", n ? String(n) : ""));
    b.addEventListener("click", () => { if (PANE.tab !== id) { PANE.tab = id; drawPane(); } });
    nav.appendChild(b);
  }
  return nav;
}
function ltAdd() {
  const form = el("form", "lt-add");
  form.appendChild(ldIcon(IC.plus));
  const inp = el("input", "lt-add-in");
  inp.type = "text";
  inp.id = "tpAdd";
  inp.placeholder = _("Add a task, ALICE handles it");
  inp.setAttribute("aria-label", inp.placeholder);
  inp.autocomplete = "off";
  const go = el("button", "lt-add-go");
  go.type = "submit";
  go.textContent = _("Add");
  go.disabled = true;
  inp.addEventListener("input", () => { go.disabled = !inp.value.trim(); });
  form.append(inp, go);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const v = inp.value.trim();
    if (!v) return;
    inp.value = "";
    go.disabled = true;
    dQuickTask(v);
  });
  return form;
}
function ltEmpty() {
  const box = el("div", "lt-empty");
  const [head, body] = PANE.tab === "needs"
    ? [_("No suggestions"), _("ALICE adds jobs she could do for you here as she finds them.")]
    : PANE.tab === "wait" ? [_("Nothing waiting"), _("Questions ALICE asks you, work to review and stopped tasks show here.")]
    : PANE.tab === "scheduled" ? [_("No scheduled tasks"), _("Write one above with a time in it, like \"every morning at 9, read my mail\".")]
      : [_("No tasks yet"), _("Give ALICE a job; work that takes more than one answer shows up here.")];
  box.append(el("p", "lt-empty-t at-display", head), el("p", "lt-empty-b", body));
  return box;
}
function ltHost() {
  let host = $("#ltTasks");
  if (host) return host;
  const pane = $("#tasksPane");
  if (!pane) return null;
  // Duet's own body (its tabs, quick add and list) stays in the page, unseen and without the ids the code looks up
  const body = pane.querySelector('[data-part="tasks-pane-body"]');
  if (body) {
    body.hidden = true;
    for (const id of ["tpList", "tpAdd"]) { const n = body.querySelector("#" + id); if (n) n.id = id + "Duet"; }
  }
  host = el("div", "lt ld-page");
  host.id = "ltTasks";
  pane.prepend(host);
  return host;
}
function ltDraw() {
  const host = ltHost();
  if (!host) return;
  // keep the text being typed, and its focus, across a redraw
  const was = $("#tpAdd");
  const typed = was ? was.value : "";
  const focused = was && document.activeElement === was;
  const all = paneRows().filter((r) => !r.task && !r.suggestion);
  const says = ltSays(all);
  const head = el("header", "ld-head lt-head");
  head.append(el("h2", "at-display ld-title", _("Tasks")), ldState(says.state, says.text));
  const list = el("ul", "lt-list at-stagger");
  list.id = "tpList";
  const rows = ltRowsFor(PANE.tab).map((r) => ({ r, st: ltState(r) }));
  for (const [gid, title] of LT_GROUPS[PANE.tab] || LT_GROUPS.all) {
    const part = rows.filter((x) => ltGroup(x.r, x.st) === gid);
    if (!part.length) continue;
    const open = !PANE.closed["lt:" + gid];
    const li = el("li", "lt-group");
    const h = el("button", "lt-gh");
    h.type = "button";
    h.setAttribute("aria-expanded", String(open));
    h.append(el("span", "lt-gt", title()), el("span", "lt-gn", String(part.length)), ldIcon(IC.chev));
    h.addEventListener("click", () => { PANE.closed["lt:" + gid] = open; drawPane(); });
    li.appendChild(h);
    if (open) {
      const ul = el("ul", "lt-rows");
      for (const x of part) ul.appendChild(ltRow(x.r));
      li.appendChild(ul);
    }
    list.appendChild(li);
  }
  host.replaceChildren(ldIn(head, 0), ldIn(ltTabs(), 1), ldIn(ltAdd(), 2), rows.length ? list : ldIn(ltEmpty(), 3));
  if (!rows.length) host.appendChild(list);  // the id stays in the page for the code that looks for it
  const inp = $("#tpAdd");
  if (typed) { inp.value = typed; inp.nextSibling.disabled = !typed.trim(); }
  if (focused) inp.focus();
}
// eslint-disable-next-line no-func-assign
drawPane = function () {
  if (!$("#tasksPane")) return;
  ltDraw();
  // the rows rise in when the list opens or shows another tab, and when its rows first arrive; never on the refresh
  const list = $("#tpList");
  const open = app.classList.contains("tasks-open") || app.dataset.sec === "tasks";
  if (open && !DUET.tasksShown) DUET.tasksOpens = (DUET.tasksOpens || 0) + 1;
  DUET.tasksShown = open;
  if (open && list) atEnter(list, [DUET.tasksOpens || 0, PANE.tab, !!list.querySelector(".lt-row")].join(":"));
  if (DUET.pageTask) {
    const r = paneRows().find((x) => x.key === DUET.pageTask);
    if (r) taskPage(r); else closeTaskPage();
  }
};
// the row whose task is open is marked in the list
// eslint-disable-next-line no-func-assign
drawPaneMarks = function () {
  for (const o of $$("#tpList .lt-row")) {
    const b = o.querySelector(".lt-open");
    if (o.dataset.key === DUET.pageTask) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
};
