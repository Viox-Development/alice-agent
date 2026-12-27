"use strict";
/* ALICE's own window, a while in the taskbar (window.py WindowRest): its browser is closed to give the memory back, and
   opens again with the window. This page says whether anything would be lost by that, and goes back to where it was. */

// "" = this page must stay; else what the next one needs, as JSON
function aliceRest() {
  const typed = (e) => (e.isContentEditable ? e.textContent.trim() !== ""
    : !["hidden", "file", "checkbox", "radio", "button", "submit", "range"].includes(e.type) && e.value !== e.defaultValue);
  const seen = (e) => e && !e.hidden && e.getClientRects().length > 0;
  if (S.busy || S.queue.length || S.attachments.length || S.textFiles.length || LUM.replyFiles.length) return "";
  if (DICT.rec || DICT.writing) return "";  // what they dictate is only here until it is text in the box
  if ([...S.perms.values()].some((c) => c.isConnected && !c.classList.contains("answered"))) return "";  // a question waits here
  if (Object.values(LUM.drafts).some((d) => d.text || (d.files || []).length)) return "";
  if (KASA.tabs.some((t) => t.dirty || t.draft != null || t.saving)) return "";
  if (typeof isCloud === "function" && isCloud()) return "";
  if (seen($("#setLayer")) || $$("dialog[open], [aria-modal=true]").some(seen)) return "";
  if ($$("textarea, input, [contenteditable]").some(typed)) return "";
  if ($$("audio, video").some((m) => !m.paused)) return "";
  const note = app.dataset.sec === "kasa" && kasaTab();
  const keep = (from) => Object.fromEntries(Object.keys(from).map((k) => [k, from.getItem(k)]));
  return JSON.stringify({
    sec: app.dataset.sec, proj: (S.proj && S.proj.id) || "", note: (note && note.path) || "",
    local: keep(localStorage), session: keep(sessionStorage),
  });
}

// /free: the window needn't wait for its idle time (window.py WindowPage.rest). In a browser there is no window to ask.
function aliceRestSoon() { const w = winApi(); if (w && w.rest) w.rest(); }

// window.aliceWas: what aliceRest() said before the browser was closed (window.py puts it here before any script runs)
((was) => was && window.addEventListener("load", () => {
  let left = 60, pressed = false;
  for (const kind of ["pointerdown", "keydown"]) window.addEventListener(kind, () => { pressed = true; }, { capture: true, once: true });
  const t = setInterval(() => {
    if (!(S.status && S.status.session && Array.isArray(S.sessions)) && --left > 0) return;
    clearInterval(t);
    if (pressed) return;  // they have gone somewhere already
    if (was.proj) openProject(was.proj);
    else if (was.sec === "kasa") showKasa(was.note || undefined);
    else if (was.sec === "scenes") showScenes();
    else if (was.sec === "tasks" || was.sec === "projects") goSection(was.sec);
  }, 100);
}, { once: true }))(window.aliceWas);
