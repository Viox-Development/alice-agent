"use strict";

/* The jobs ALICE keeps an eye on for this chat (the monitor tool, alice/app/watches.py): a card over the message box, on the
   desktop and the phone. What is watched, its last output, the time left, and a button that ends the watch; the job goes on.
   Every line of a log is somebody else's text and only goes into textContent. */
const WT = { rows: [], sid: null, fresh: true, timer: 0, box: null };
const wtSid = () => S.sid || (S.status && S.status.session) || "";

async function wtRefresh() {
  clearTimeout(WT.timer);
  const sid = wtSid(), cloud = typeof isCloud === "function" && isCloud();
  if (sid !== WT.sid) { WT.sid = sid; WT.rows = []; wtDraw(); WT.fresh = true; }
  // A watch begins while ALICE works, or goes on after a restart: otherwise there is nothing new to ask for.
  if (sid && !cloud && !document.hidden && (WT.fresh || S.busy || WT.rows.length)) {
    const r = await api("/api/watches?sid=" + encodeURIComponent(sid)).catch(() => null);
    if (r && sid === wtSid()) WT.fresh = false;  // also when an older ALICE doesn't know the question
    if (r && Array.isArray(r.watches) && sid === wtSid()) { WT.rows = r.watches; wtDraw(); }
  }
  clearTimeout(WT.timer);
  WT.timer = setTimeout(wtRefresh, 3000);
}
function wtSpan(s) {
  if (s < 3600) return _("{n} m", { n: Math.max(1, Math.round(s / 60)) });
  return s < 2 * 86400 ? _("{n} h", { n: Math.round(s / 3600) }) : _("{n} d", { n: Math.round(s / 86400) });
}
function wtState(w) {
  const now = Date.now() / 1000;
  if (w.state === "silent") return _("No new output for {time}", { time: wtSpan(now - w.last_at) });
  if (w.state === "problem") return w.said || _("There was a problem");
  return w.last_at ? _("Last output: {when}", { when: luAgo(w.last_at) }) : _("No output yet");
}
function wtRow(w) {
  const row = el("div", "at-row wt-row"), t = el("div", "at-row-t"), c = el("div", "at-row-c");
  row.dataset.state = w.state;
  const head = el("b", "");
  head.append(el("i", "wt-dot"), el("span", "lu-cut", w.name));
  head.title = w.target;
  t.append(head, el("small", "wt-state", wtState(w) + " · " + _("{n} left", { n: wtSpan(w.ends - Date.now() / 1000) })));
  if (w.last) { const last = el("small", "at-mono lu-cut", w.last); last.title = w.last; t.appendChild(last); }
  const stop = el("button", "at-btn is-sm", _("Stop watching"));
  stop.type = "button";
  stop.setAttribute("aria-label", _("Stop watching") + ": " + w.name);
  stop.addEventListener("click", async () => {
    stop.disabled = true;
    const r = await api("/api/watches/stop", { id: w.id, sid: WT.sid });
    if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); stop.disabled = false; }
    WT.fresh = true;
    wtRefresh();
  });
  c.appendChild(stop);
  row.append(t, c);
  return row;
}
function wtDraw() {
  if (!WT.box) {
    const before = $("#planbar") || $("#chips");  // the desktop's dock, the phone's
    if (!WT.rows.length || !before) return;
    WT.box = el("div", "at-group wt-box");
    WT.box.setAttribute("role", "group");
    WT.box.setAttribute("aria-label", _("Jobs ALICE watches"));
    before.before(WT.box);
  }
  const was = WT.box.hidden || !WT.box.childElementCount;
  WT.box.hidden = !WT.rows.length;
  // Drawn again every few seconds: the button under the finger or the keyboard stays the same one.
  const held = WT.box.contains(document.activeElement) ? [...WT.box.children].indexOf(document.activeElement.closest(".wt-row")) : -1;
  WT.box.replaceChildren(...WT.rows.map(wtRow));
  if (held >= 0 && WT.box.children[held]) $("button", WT.box.children[held]).focus();
  if (was && WT.rows.length) atEnter(WT.box);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) { WT.fresh = true; wtRefresh(); } });
wtRefresh();
