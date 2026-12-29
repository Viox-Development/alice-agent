/* The phone's Settings (#1154, #1158 item 41): the same pages as the computer's Settings window, with the same names,
   drawn by the same builders (settings.js and settings-*.js) inside the More screen. Building them twice would let the
   two drift apart, so this file only gives those builders what the computer's app.js and ui.js give them there, made of
   the phone's own pieces: a sheet where the computer opens a dialog or a menu, the phone's chat for the model, the mode
   and the effort. The lines that only mean something on the computer itself (the text size, the side panel, the
   working folder, the features window) the pages leave out where SX_PHONE is true.

   Loaded before settings.js, which reads ALICE_PHONE when it loads. */
window.ALICE_PHONE = true;

/* ------------------------------------------------------------------ what the pages call on the computer */
// The pages' chevrons: the phone's svg() takes an icon's name, the computer's IC table its paths.
const IC = { chev: "chev" };
const MX_DECIMAL = (1.5).toLocaleString(ALICE_LOCALE).replace(/\d/g, "") || ".";
function decimal(text) { return MX_DECIMAL === "." ? text : String(text).replace(".", MX_DECIMAL); }

function confirmDialog(title, text, okLabel) { return confirmSheet(title, text, okLabel).then((ok) => ok === true); }
// A dialog's own buttons close it with closeDialog; on the phone the dialog is a sheet.
function showDialog(build) { openSheet(build); }
function closeDialog() { closeSheet(null); }
// A menu of choices (a model for a job): a sheet of the same lines; a tap closes it and picks.
function openMenu(anchor, build) { openSheet((c) => { c.classList.add("mx-menu"); build(c); }); }
function menuItem(m, icon, title, sub, onClick, checked) {
  const o = el("button", "opt mi");
  o.type = "button";
  const l = el("span", "l");
  l.appendChild(el("b", "", title));
  if (sub) l.appendChild(el("small", "", sub));
  o.appendChild(l);
  if (checked) o.appendChild(svg("check", "ck"));
  o.addEventListener("click", () => { haptic(); closeSheet(null); onClick(); });
  m.appendChild(o);
  return o;
}

// The effort levels the chosen model takes, in the shape the computer's pages read: [level, [name, sentence]].
function thinkOptions() { return thinkOpts().map(([k, name, about]) => [k, [name, about]]); }
function thinkLabel() {
  const table = S.status.thinking_kind === "binary" ? THINK_BINARY : THINK;
  const k = S.status.thinking_effective || S.status.thinking;
  return table[k] || THINK[k] || null;
}
// The mode, the effort and the model are the open chat's, as the phone's own sheets set them (sid).
async function setThinking(level) {
  const r = await api("/api/thinking", { level, sid: S.sid });
  if (!r || r.ok === false) return toast((r && r.error) || _("Could not save"));
  applyStatus(r);
  toast(_("Effort: {level}", { level: (thinkLabel() || [level])[0] }));
}
async function setMode(mode) {
  const r = await api("/api/mode", { mode, sid: S.sid });
  if (!r || r.ok === false) return toast((r && r.error) || _("Could not save"));  // the old mode still holds
  applyStatus(r);
}
async function pinModel(ref, role = "brain") {
  const r = await api("/api/model", { role, ref, sid: S.sid });
  if (!r || r.ok === false) return toast((r && r.error) || _("Could not save"));
  applyStatus(await api(stateUrl()));
  toast(ref === "reset" ? _("Automatic model choice") : _("Model pinned: {model}", { model: shortModel(ref) }));
}
async function hideModel(name, hidden, label) {
  const r = await api("/api/models/hide", { name, hidden });
  if (!r || r.ok === false) return toast((r && r.error) || _("Could not save"));
  applyStatus(r);
  toast(hidden ? _("Hidden: {name}", { name: label || name }) : _("Shown: {name}", { name: label || name }));
}
// The computer shows a new version in its own banner; the phone says what it found.
async function checkUpdate() {
  if (ALICE_WEB) return toast(_("Whoever runs this server keeps ALICE up to date."));
  toast(_("Checking for updates…"));
  const u = await api("/api/update/check", {});
  if (!u) return toast(_("Could not check"));
  toast(u.error || (u.available ? _("A new version is out. Update it on the computer.") : _("ALICE is up to date")));
}

/* ------------------------------------------------------------------ the pages */
// More → Settings: the computer's groups and pages, in its order and with its names.
function openSettings() {
  push("more", _("Settings"), (body, entry) => {
    mxPage(entry);
    body.appendChild(el("p", "mx-lead", ALICE_WEB ? _("A change here counts in every browser you sign in to.") : _("The same settings as on the computer. A change here is a change there.")));
    for (const [group, pages] of SX_PAGES) {
      const sec = mxSec(body, group);
      for (const [tab, label] of pages) if (tab !== "keys") mxGo(sec, label, "", () => sxPhoneOpen(tab));
    }
  }, _("More"));
}
/* One page, drawn by its builder (SX_DRAW). The phone's header already has the page's name, so the page's own title is
   hidden (m-settings.css); its sentence stays. sxRedraw draws it again where it is. */
function sxPhoneOpen(tab) {
  if (tab === "memory" || tab === "notes") return openNotes();  // their place on the phone is More → Notes
  if (ALICE_WEB && tab === "account") return openWebAccount();  // the computer's page is about its own cloud and phone bridge
  if (!SX_DRAW[tab]) tab = "general";
  const label = SETTINGS_TABS.find(([k]) => k === tab)[1];
  return push("more", label, (body, entry) => {
    mxPage(entry);
    entry.pg.classList.add("mx-sx");
    entry.sxTab = tab;
    let seq = 0;
    const draw = async () => {
      const mine = ++seq, top = body.scrollTop;
      let page;
      try {
        page = await SX_DRAW[tab]();
      } catch (e) {
        page = sxPage(label);
        page.appendChild(sxNote(_("This page could not be opened: {error}", { error: String((e && e.message) || e) }), "bad"));
      }
      if (mine !== seq) return;  // drawn again meanwhile: the last one wins
      body.replaceChildren(page);
      body.scrollTop = top;
    };
    entry.refresh = draw;
    body.appendChild(sxText("p", "sx-wait", _("Loading…")));
    draw();
  }, _("Settings"));
}
// The page on top, if it is a settings page: a change on it draws it again.
function sxPhoneRedraw() {
  const top = STACK.more[STACK.more.length - 1];
  if (top && top.sxTab && top.refresh) return top.refresh();
}
