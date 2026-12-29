"use strict";
/* The account on the phone page in a browser (place "web", mode.js): who is signed in, their browsers and devices, how they
   sign in, the space used, and signing out here or everywhere. The answers come from the account server itself
   (alice/account/web.py /api/account), the same ones the wide page's Cloud and phone shows. In the Android app and on a
   page the computer served nothing here is reached: the app has its own account screens.

   A browser holds none of the account's keys, so what needs one stays visible and says where it is done. */

const WEBA = { info: null, asked: null };
async function webAccount(action, body) {
  return (await api("/api/account/action", Object.assign({ action }, body || {}))) || { ok: false };
}
// The address the person signed in with, short as the server gives it (a…@example.com), or the name.
function webWho() {
  const w = (WEBA.info && WEBA.info.ways) || {};
  const id = (w.identities || []).find((x) => x.hint);
  return id ? id.hint : w.name || "";
}
// Asked once, for the lines that only name the account; its page asks again.
function webAbout(fresh) {
  if (!ALICE_WEB) return Promise.resolve(null);
  if (!WEBA.asked || fresh) {
    WEBA.asked = webAccount("about").then((r) => {
      if (r.ok) WEBA.info = r.info || {}; else WEBA.asked = null;
      if (r.ok && S.tab === "more" && !STACK.more.length) drawMoreTop();
      return r;
    });
  }
  return WEBA.asked;
}
const webSize = (n) => (n < 1048576 ? Math.max(1, Math.round((n || 0) / 1024)) + " KB" : n < 1073741824 ? decimal((n / 1048576).toFixed(1)) + " MB" : decimal((n / 1073741824).toFixed(1)) + " GB");
const webDay = (ts) => new Date(ts * 1000).toLocaleDateString(ALICE_LOCALE, { day: "numeric", month: "short", year: "numeric" });

/* Ends this browser's session, or with everywhere those of all the account's browsers. Its devices stay signed in: a
   browser has no say over them. What this browser kept goes with it (mode.js aliceLeave). */
async function webSignOut(everywhere) {
  const waiting = AliceBackend.outbox ? (await AliceBackend.outbox.list()).length : 0;
  const lost = waiting ? " " + (waiting === 1 ? _("One message hasn't gone out yet and would be lost.") : _("{n} messages haven't gone out yet and would be lost.", { n: waiting })) : "";
  const ok = await confirmSheet(everywhere ? _("Sign out of every browser?") : _("Sign out?"),
    (everywhere ? _("Every browser that is signed in to this account has to sign in again. Your phone app and your computers stay as they are.")
      : _("ALICE goes on with what she is doing. Sign in again to see it.")) + lost, _("Sign out"), true);
  if (!ok) return;
  const r = await webAccount(everywhere ? "sign_out_everywhere" : "sign_out");
  if (!r.ok) { toast(r.error || _("didn't work")); return; }
  aliceLeave(aliceAt(""));
}

// A line of the page: its words, a smaller line, and one thing to do.
function webItem(parent, title, meta, act, state) {
  const r = mxItem(parent, title, meta, { state });
  if (act) { act.classList.add("mx-act"); r.appendChild(act); }
  return r;
}
function webDevice(sec, d, again) {
  const kind = d.kind === "web" ? _("browser") : d.kind === "phone" ? _("phone") : _("computer");
  const seen = d.this ? _("this browser") : d.state === "pending" ? _("waiting to be let in") : d.last_seen ? _("last used {date}", { date: rel(d.last_seen) }) : "";
  const out = d.kind === "web" && !d.this ? btn("", _("Sign out"), async () => {
    if (!(await confirmSheet(_("Sign out {name}?", { name: d.name || kind }), _("It has to sign in again to see anything."), _("Sign out"), true))) return;
    const r = await webAccount("revoke", { device: d.id });
    if (!r.ok) { toast(r.error || _("didn't work")); return; }
    toast(_("Signed out"));
    again();
  }) : null;
  webItem(sec, d.name || kind, [kind, seen].filter(Boolean).join(" · "), out, d.state === "pending" ? "warn" : "ok");
}
/* The account and, under it, who is signed in: two pages, as their addresses are (/account, /account/devices). */
function openWebDevices() {
  push("more", _("Browsers and devices"), (body, entry) => {
    mxPage(entry);
    entry.at = "/account/devices";
    const draw = async () => {
      const list = await webAccount("devices");
      body.replaceChildren();
      const devs = mxSec(body, "", list.ok ? "" : list.error || _("didn't work"));
      for (const d of list.devices || []) webDevice(devs, d, draw);
    };
    entry.refresh = draw;
    body.appendChild(el("p", "mx-lead", _("Loading…")));
    draw();
  }, _("Account and cloud"));
}
function openWebAccount() {
  push("more", _("Account and cloud"), (body, entry) => {
    mxPage(entry);
    entry.at = "/account";
    const draw = async () => {
      const about = await webAbout(true);
      body.replaceChildren();
      if (!about || !about.ok) {
        mxNote(body, (about && about.error) || _("ALICE can't be reached right now"), btn("mx-btn", _("Try again"), draw));
        return;
      }
      const info = about.info || {}, ways = info.ways || {};
      body.appendChild(el("p", "mx-lead", webWho() ? _("You are signed in as {who}.", { who: webWho() }) : _("You are signed in.")));

      if (info.reset) mxNote(body, _("Someone who signed in to your account asked to empty it on {date}. If that wasn't you, stop it.", { date: webDay(info.reset.at) }), btn("mx-btn", _("Stop it"), async () => {
        const r = await webAccount("reset_stop");
        if (r.ok) draw(); else toast(r.error || _("didn't work"));
      }));

      mxGo(mxSec(body, ""), _("Browsers and devices"), "", openWebDevices);

      const how = mxSec(body, _("How you sign in"), webWaysNote());
      const way = (kind, id, title, meta) => webItem(how, title, meta, btn("", _("Remove"), async () => {
        if (!(await confirmSheet(_("Remove {name}?", { name: title }), _("You can't sign in with it any more. Your devices stay as they are."), _("Remove"), true))) return;
        const r = await webAccount("remove_way", { kind, id });
        if (r.ok) draw(); else toast(r.error || _("didn't work"));
      }));
      for (const i of ways.identities || []) way(i.kind, i.id, i.kind === "google" ? "Google" : _("Code by e-mail"), i.hint);
      for (const k of ways.passkeys || []) way("passkey", k.id, _("Fingerprint, face or screen lock"), _("added {date}", { date: webDay(k.created) }));
      if (ways.password) way("password", "", _("Name and password"), ways.name);
      mxGo(how, _("Add another way to sign in"), "", async () => { const r = await webAddWay(draw); if (!r.ok) toast(r.error); });

      // with the account's keys only: there, off, and where it is done
      const keys = mxSec(body, _("On your own devices"));
      keys.appendChild(needsApp("keys"));
      for (const name of [_("Add a device"), _("Recovery code"), _("Lost every device and the code?"), _("Account fingerprint"), _("Your computers from here"), _("Delete the account")]) {
        mxGo(keys, name, "", () => {}).disabled = true;
      }

      const end = mxSec(body, _("This account"));
      if (info.limited) webItem(end, _("Commands in the cloud"), _("Off for this account: cloud chats can talk, search the web and read the files you attach, but run no commands. Whoever runs the server can turn it on."));
      if (info.notice) mxGo(end, _("What this server keeps, and who can read it"), "", () => openSheet((c) => { const t = el("p", "sub", info.notice); t.style.whiteSpace = "pre-wrap"; c.append(el("h3", "", _("What this server keeps, and who can read it")), t); }));
      if (info.usage) webItem(end, _("Space used"), webSpace(info, webSize));
      mxGo(end, _("Restart ALICE"), "", webRestart);
      mxGo(end, _("Sign out"), "", () => webSignOut());
      mxGo(end, _("Sign out of every browser"), "", () => webSignOut(true));
    };
    entry.refresh = draw;
    body.appendChild(el("p", "mx-lead", _("Loading…")));
    draw();
  }, _("More"));
}
/* The first visit on a phone: without a model ALICE can't answer, so the ways to one are asked for once in this browser, as
   the wide page's setup does (wizard.js). */
async function webFirstVisit() {
  const seen = "alice.wizard", d = await api("/api/features");
  if (!d || d.has_model !== false) return;
  try { if (localStorage.getItem(seen)) return; localStorage.setItem(seen, "1"); } catch (e) { /* storage is off: it asks each time */ }
  const pick = await pickSheet(_("Connect a model"), _("ALICE needs one to think with. One is enough, and it is kept with your ALICE on the server, so the server can read it."), [
    ["openrouter", _("Sign in with OpenRouter"), _("Nothing to copy, and some models are free")],
    ["key", _("Paste an API key"), _("Gemini, Groq and others have free ones")],
    ["", _("Skip for now"), ""]]);
  if (pick === "openrouter") openrouterSignIn(() => api(stateUrl()).then(applyStatus));
  else if (pick === "key") { show("more"); popAll("more"); sxPhoneOpen("apikeys"); }
}
if (ALICE_WEB) { webAbout(); window.addEventListener("load", webFirstVisit); }
