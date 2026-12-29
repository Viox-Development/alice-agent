"use strict";
/* ALICE — the account's cloud chats on the desktop (#1050 step 11).

   A PC signed in to an ALICE account (Settings → Connections → Cloud and phone) lists its cloud chats in Sessions
   beside its own, marked with a cloud, and opens, writes to and stops them here. A cloud chat runs on the account's
   server, not on this PC: it goes on with the PC off, and the phone sees the same chat.

   The page never talks to the account server: it asks this PC's server (/api/cloud/<op>, alice/app/cloud_chats.py),
   which signs each request with the PC's own keys. While a cloud chat is open:
   - CLOUD.sid is its id, S.status.session too, and #app has the class cloud-chat;
   - its events come over a second event stream (/api/cloud/events) and are drawn by the same handlers as the PC's;
     the PC's own events only say when one of its chats finished or waits (onBackground);
   - history, state, send and stop go to /api/cloud/...; the PC's folder, mode and commands don't apply to it;
   - its model is the chat's own, from what the account can use in the cloud (cloudModelMenu).
   Opening any of the PC's chats (or a new one) leaves the cloud chat (leaveCloud).
   A chat can move between the two (#1055, moveChat): the PC's server does it (/api/session/move, alice/app/chat_move.py),
   and the chat it left can only be read. */

const CLOUD = { sid: "", es: null, retry: 0, rows: [], on: false, listedAt: 0, listing: null, stateAt: 0, state: "", model: true, zoneSaid: false, sending: false };
const CLOUD_IMAGE = 700 * 1024;  // bytes of one picture the cloud takes (alice/account/cloud_app.py MAX_IMAGE)
const CLOUD_IMAGES = 4;  // pictures with one message (MAX_IMAGES)
const CLOUD_LIST_EVERY = 20000;  // ms between two reads of the cloud's chat list, unless a turn just ended
// Fields of a cloud chat's state that describe the cloud's ALICE, not this PC's: the top bar keeps the PC's.
const CLOUD_NOT_SHOWN = ["main", "version", "update", "update_mode", "user", "team", "language", "default_model", "default_mode"];

function isCloud() { return !!CLOUD.sid; }
function cloudStatus(s) {
  const out = { ...(s || {}) };
  if ("model_ready" in out && out.model_ready !== CLOUD.model) { CLOUD.model = !!out.model_ready; drawCloudLine(); }
  if ("model_menu" in out) app.classList.toggle("cloud-model", !!out.model_menu && !!out.model_ready);  // an older server has none
  if ("session" in out) out.moved_to = out.moved_to || null;  // an older server doesn't say; the chat shown before may have
  for (const k of CLOUD_NOT_SHOWN) delete out[k];
  delete out.type;
  return out;
}

/* ------------------------------------------------------------------ the list */
// The PC's chats and the cloud's in one list, newest first (Sessions puts pinned ones on top itself).
function withCloudSessions(pcRows) {
  const rows = [...(pcRows || []), ...CLOUD.rows];
  return CLOUD.rows.length ? rows.sort((a, b) => (b.updated || 0) - (a.updated || 0)) : rows;
}
function cloudRow(id) { return CLOUD.rows.find((r) => r.id === id); }
// Reads whether this PC is signed in and the cloud's chats, at most every CLOUD_LIST_EVERY unless forced. A cloud that
// can't be reached keeps the last list rather than emptying it.
function refreshCloudSessions(force) {
  if (CLOUD.listing) return CLOUD.listing;
  if (!force && Date.now() - CLOUD.listedAt < CLOUD_LIST_EVERY) return Promise.resolve();
  CLOUD.listedAt = Date.now();
  CLOUD.listing = (async () => {
    const acc = await api("/api/cloud/status");
    const on = !!(acc && acc.signed_in);
    if (acc && "signed_in" in acc && acc.state !== CLOUD.state) { CLOUD.on = on; CLOUD.state = acc.state || ""; drawCloudRow(); }
    const rows = on ? await api("/api/cloud/sessions") : [];
    // The cloud's clock is the server's until a page says where the person is. An older server doesn't know the call.
    if (on && Array.isArray(rows) && !CLOUD.zoneSaid) {
      CLOUD.zoneSaid = true;
      api("/api/cloud/here", { time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone });
    }
    const next = Array.isArray(rows) ? rows : CLOUD.rows;
    if (JSON.stringify(next) === JSON.stringify(CLOUD.rows)) return;
    CLOUD.rows = next;
    S.sessions = withCloudSessions(S.pcSessions);
    drawSessions();
  })().finally(() => { CLOUD.listing = null; });
  return CLOUD.listing;
}

// Sessions' header gets a second button beside New chat, New cloud chat. It is there without an account too: then it
// opens the page that says what the cloud is and signs in (newCloudChat).
function drawCloudButton() {
  if ($("#newCloudChat")) return;
  const plus = $("#newChat");
  if (!plus) return;
  const b = luIconBtn("cloud", _("New cloud chat"), newCloudChat);
  b.id = "newCloudChat";
  b.classList.add("is-sm");
  b.title = ALICE_WEB ? _("New cloud chat: your phone and your computer show it too") : _("New cloud chat: runs on your ALICE account, even with this PC off");
  plus.before(b);
}
// Under Prism in the rail: Cloud, the way in, with where it stands beside it. It opens Settings → Cloud and phone.
function drawCloudRow() {
  let b = $("#cloudRow");
  if (!b) {
    const rail = $("#rail");
    if (!rail) return;
    const li = el("li");
    b = el("button", "lu-nav-b");
    b.type = "button";
    b.id = "cloudRow";
    b.append(atIc("cloud"), el("span", "lu-cut", _("Cloud")), el("small", "lu-cloud-state"));
    b.addEventListener("click", () => showSettings("account"));
    li.appendChild(b);
    rail.appendChild(li);
  }
  b.querySelector(".lu-cloud-state").textContent = ALICE_WEB || CLOUD.state === "approved" ? "" : CLOUD.state === "pending" ? _("waiting") : _("sign in");
}
// Over the composer while a cloud chat is open: where this chat runs, and what it still needs.
function drawCloudLine() {
  let l = $("#cloudLine");
  if (!CLOUD.sid) { if (l) l.remove(); return; }
  if (!l) {
    l = el("div", "lu-cloud-line");
    l.id = "cloudLine";
    l.setAttribute("role", "status");
    $("#composer").before(l);
  }
  l.classList.toggle("is-warn", !CLOUD.model);
  l.replaceChildren(atIc("cloud"), el("span", "", CLOUD.model ? (ALICE_WEB ? _("Cloud chat: your phone and your computer show it too.") : _("Cloud chat: it goes on while your PC is off."))
    : ALICE_WEB ? _("Cloud chats have no model yet: ALICE on your computer gives them one. New chat starts one here.") : _("ALICE in the cloud has no model yet, so it can't answer.")));
  if (!CLOUD.model && !ALICE_WEB) {
    const b = el("button", "at-btn is-sm", _("Choose one"));
    b.type = "button";
    b.addEventListener("click", () => showSettings("account"));
    l.appendChild(b);
  }
}
// The open cloud chat's model: what the account's keys and sign-ins have in the cloud. The pick stays with the chat, on every device.
async function cloudModelMenu(anchor, full) {
  const sid = CLOUD.sid;
  const all = await api("/api/cloud/models?sid=" + encodeURIComponent(sid));
  if (CLOUD.sid !== sid) return;
  if (!all || !all.ok) return toast((all && all.error) || _("Could not get the model list"));
  const pick = async (ref) => {
    const r = await api("/api/cloud/model", { sid, ref });
    if (!r || !r.ok) return toast((r && r.error) || _("could not change"));
    if (CLOUD.sid === sid) applyStatus(cloudStatus(r));
    toast(ref ? _("This chat's model: {model}", { model: prettyModel(ref) }) : _("This chat uses your default model"));
  };
  openMenu(anchor instanceof Element ? anchor : $("#modelBtn"), (m) => {
    m.appendChild(el("div", "menu-title", _("This chat's model")));
    menuItem(m, IC.spark, _("Default"), all.default ? prettyModel(all.default) : "", () => pick(""), !all.picked);
    let rest = 0;
    for (const p of all.providers) {
      const rows = p.models.filter((x) => full === true || x.main || x.ref === all.picked);
      rest += p.models.length - rows.length;
      if (!rows.length) continue;
      m.appendChild(el("div", "menu-title", provLabel(p)));
      for (const x of rows) menuItem(m, null, full === true ? x.model : prettyModel(x.ref), x.ok ? "" : x.status, () => pick(x.ref), all.picked === x.ref);
    }
    if (!rest) return;
    m.appendChild(el("div", "menu-sep"));
    menuItem(m, null, _("More models ({n})", { n: rest }), "", () => cloudModelMenu(anchor, true));
  }, "right", anchor instanceof Element);
}
/* ------------------------------------------------------------------ moving a chat */
// In a chat's menu: where it can go on, or where it went. ALICE's main chat, scenes and tasks stay on the PC.
function moveItems(m, s) {
  if (ALICE_WEB) return;  // the PC does it, and there is none behind this page
  const cloud = s.host === "cloud", stays = s.main || s.channel || s.task;
  if (s.moved_to) menuItem(m, cloud ? IC.laptop : IC.cloud, _("Open where it continues"), _("Here it can only be read"), () => moveChat(s));
  else if (cloud) menuItem(m, IC.laptop, _("Continue on this PC"), _("The messages come over; the files stay in the cloud"), () => moveChat(s));
  else if (CLOUD.state === "approved" && !stays) menuItem(m, IC.cloud, _("Continue in the cloud"), _("It goes on with this PC off; the files stay here"), () => moveChat(s));
  const from = s.moved_from;
  if (from) menuItem(m, IC.chat, _("Open the chat it came from"), "", () => (from.host === "cloud" ? openCloud : resume)(from.sid));
}
// Asked again, a move opens the chat it made before (alice/app/chat_move.py), so this is the link to it too.
async function moveChat(s) {
  const cloud = s.host === "cloud", to = cloud ? "pc" : "cloud";
  let r = await api("/api/session/move", { id: s.id, to });
  if (r && r.code === "ask") {
    if (!(await confirmDialog(_("Continue this chat in the cloud?"), r.error, _("Continue in the cloud")))) return;
    toast(_("Moving the chat…"));
    r = await api("/api/session/move", { id: s.id, to, agree: true });
  }
  if (!r || !r.ok) return toast((r && r.error) || _("Could not move the chat"));
  await (cloud ? resume(r.sid) : openCloud(r.sid));
  refreshCloudSessions(true);
  loadSessions();
}
// A chat that went on elsewhere: one line with the way there takes the composer's place.
function drawMovedLine() {
  const to = S.status.moved_to;
  app.classList.toggle("chat-moved", !!to);
  let l = $("#movedLine");
  if (!to) { if (l) l.remove(); return; }
  if (!l) {
    l = el("div", "lu-cloud-line");
    l.id = "movedLine";
    l.setAttribute("role", "status");
    $("#composer").before(l);
  }
  const cloud = to.host === "cloud", id = S.status.session;
  l.replaceChildren(atIc(cloud ? "cloud" : "laptop"), el("span", "", cloud ? _("This chat continues in the cloud. Here it can only be read.")
    : _("This chat continues on {name}. Here it can only be read.", { name: to.name || _("your computer") })));
  if (ALICE_WEB) return;
  const b = el("button", "at-btn is-sm", _("Open it there"));
  b.type = "button";
  b.addEventListener("click", () => moveChat({ id, host: cloud ? "" : "cloud" }));
  l.appendChild(b);
}
function cloudMenu(anchor, s) {
  openMenu(anchor, (m) => {
    moveItems(m, s);
    menuItem(m, IC.trash, _("Delete"), _("From your account, on every device"), async () => {
      if (!(await confirmDialog(_("Delete the chat?"), _("\"{title}\" will be deleted from your account permanently.", { title: s.title || _("(empty)") }), _("Delete")))) return;
      const r = await api("/api/cloud/session/delete", { id: s.id });
      if (!r || r.ok === false) return toast((r && r.error) || _("Could not delete"));
      if (s.id === CLOUD.sid) newChat();
      refreshCloudSessions(true);
    });
  }, "right", true);
}

/* ------------------------------------------------------------------ open, leave */
async function openCloud(id) {
  if (app.dataset.sec !== "chat") markSection("chat");
  if (S.proj) { closeProject(); drawSessions(); }
  const mine = opening();
  if (id === CLOUD.sid) { mine.late(); closeSideOnMobile(); return; }  // still a click: an earlier one is dropped
  const r = await api("/api/cloud/resume", { id, detached: true });
  if (mine.late()) return;
  if (!r || !r.ok) return toast((r && r.error) || _("Could not open the cloud chat"));
  enterCloud(r.sid || id, Array.isArray(r.history) ? r.history : null, r, mine.from);
  closeSideOnMobile();
}
async function newCloudChat() {
  if (CLOUD.state !== "approved") { await refreshCloudSessions(true); if (CLOUD.state !== "approved") return showSettings("account"); }
  if (S.proj) closeProject();
  markSection("chat");
  const mine = opening();
  const r = await api("/api/cloud/new", { detached: true });
  if (mine.late()) return;
  if (!r || !r.ok) return toast((r && r.error) || _("Could not open a new cloud chat"));
  enterCloud(r.sid, [], r, mine.from);
  input.focus();
}
function enterCloud(sid, history, state, from) {
  leaveChat(from);
  leaveCloud();
  CLOUD.sid = sid;
  app.classList.add("cloud-chat");
  drawCloudLine();
  S.status.session = sid;  // not the PC chat's: its pictures were drawn into this one
  renderHistory(history || []);
  applyStatus(cloudStatus(state));
  takeDraft();
  if (!history) loadCloudHistory();  // an open that brought no history
  cloudEvents();
}
// Back to the PC's chats: the caller draws the PC chat it opened.
function leaveCloud() {
  if (!CLOUD.sid) return;
  CLOUD.sid = "";
  clearTimeout(CLOUD.retry);
  if (CLOUD.es) { CLOUD.es.close(); CLOUD.es = null; }
  app.classList.remove("cloud-chat", "cloud-model");
  drawCloudLine();
  drawChatTitle();  // the composer's placeholder goes back to the PC's
}

/* ------------------------------------------------------------------ the chat */
function cloudEvents() {
  const sid = CLOUD.sid;
  const es = new EventSource(aliceKeyed("/api/cloud/events?sid=" + encodeURIComponent(sid), TOKEN));
  CLOUD.es = es;
  let opened = false;
  es.onopen = () => {
    // Back after a drop: what was said meanwhile is only in the history.
    if (opened && CLOUD.es === es) loadCloudHistory();
    opened = true;
  };
  es.onerror = () => {
    if (CLOUD.es !== es || es.readyState !== EventSource.CLOSED) return;  // the browser tries again by itself
    if (ALICE_WEB) api("/api/hello");  // signed out meanwhile: this leads to the sign-in page
    // Closed for good (the PC signed out, the cloud is down): try again while the chat is open.
    CLOUD.es = null;
    CLOUD.retry = setTimeout(() => { if (CLOUD.sid === sid && !CLOUD.es) cloudEvents(); }, 5000);
  };
  es.onmessage = (m) => {
    if (CLOUD.es !== es) return;
    let ev;
    try { ev = JSON.parse(m.data); } catch { return; }
    if (ev.sid && ev.sid !== CLOUD.sid) return;
    if (ev.type === "status") return applyStatus(cloudStatus(ev));
    const h = handlers[ev.type];
    if (h) h(ev);
    if (ev.type === "busy" && !ev.value) refreshCloudSessions(true);  // a new title, a new time
  };
}
async function loadCloudHistory() {
  const sid = CLOUD.sid;
  const items = await api("/api/cloud/history?sid=" + encodeURIComponent(sid));
  if (CLOUD.sid !== sid) return;
  if (!Array.isArray(items)) return toast((items && items.error) || _("Could not load the cloud chat"));
  renderHistory(items);
  if (S.busy) showWorking(_("Working"));
}
async function refreshCloudStatus() {
  // The event stream keeps the state; this only puts right a missed busy, so it asks the cloud less often.
  if (Date.now() - CLOUD.stateAt < 30000) return;
  CLOUD.stateAt = Date.now();
  const sid = CLOUD.sid;
  const s = await api("/api/cloud/state?sid=" + encodeURIComponent(sid));
  if (CLOUD.sid === sid && s && s.session === sid) applyStatus(cloudStatus(s));
}
function cloudMessageId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
// A picture of the composer (PNG, base64) made small enough for the cloud: JPEG, smaller and plainer until it fits.
async function fitCloudImage(b64) {
  if (b64.length * 3 / 4 <= CLOUD_IMAGE) return b64;
  const img = await new Promise((ok) => {
    const i = new Image();
    i.onload = () => ok(i);
    i.onerror = () => ok(null);
    i.src = "data:image/png;base64," + b64;
  });
  if (!img) return "";
  for (const [side, q] of [[1600, 0.85], [1280, 0.8], [1024, 0.75], [800, 0.7], [640, 0.6]]) {
    const scale = Math.min(1, side / Math.max(img.width, img.height));
    const c = document.createElement("canvas");
    c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    const out = c.toDataURL("image/jpeg", q).split(",")[1];
    if (out.length * 3 / 4 <= CLOUD_IMAGE) return out;
  }
  return "";
}
// Sends what the composer holds to the open cloud chat. true: sent; false: it said why.
async function cloudSubmit(text, images, files) {
  if (CLOUD.sending) return false;  // a second Enter while the first is on its way
  CLOUD.sending = true;
  try { return await cloudSend(CLOUD.sid, text, images, files); } finally { CLOUD.sending = false; }
}
// sid: the chat that was open when Send was pressed; shrinking a picture takes long enough to open another.
async function cloudSend(sid, text, images, files) {
  if (text.startsWith("/")) { toast(ALICE_WEB ? _("Commands work in the other chats, not in a cloud chat") : _("Commands work in this PC's chats, not in a cloud chat")); return false; }
  if (images.length > CLOUD_IMAGES) { toast(_("At most {n} pictures in one cloud message", { n: CLOUD_IMAGES })); return false; }
  const pictures = [];
  for (const b64 of images) {
    const fit = await fitCloudImage(b64);
    if (!fit) { toast(_("A picture is too large for the cloud")); return false; }
    pictures.push(fit);
  }
  const body = { sid, text, client_message_id: cloudMessageId() };
  if (pictures.length) body.images = pictures;
  if (files.length) body.files = files;
  const r = await api("/api/cloud/send", body);
  if (!r || !r.ok) { toast((r && r.error) || _("Could not send")); return false; }
  return true;
}
function cloudStop() { api("/api/cloud/stop", { sid: CLOUD.sid }); }
drawCloudButton();
drawCloudRow();
if (sessionStorage.getItem("acctContinue")) {  // the setup changed the language and loaded the page again on the way to the account
  sessionStorage.removeItem("acctContinue");
  acctContinue();
}
