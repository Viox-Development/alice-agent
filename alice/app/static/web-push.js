"use strict";
/* Notifications in a browser while no page of ALICE's is open (place "web"). Both pages load it; Settings, Notifications
   draws webPushSection(). Permission is asked for only from the switch. The account server keeps where this browser gets
   them, for as long as it is signed in (alice/account/push.py). */

const PUSH_WORKER = aliceAt("/static/push-worker.js");  // its scope is /lumiere/static/: it can never stand between a page and the server
const PUSH_KEPT = "alice.push";  // "1": switched on in this browser, so a new sign-in here switches it on again

const pushCan = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
// An iPad says it is a Mac, and no Mac has a touch screen.
const pushApple = () => /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);

async function pushHash(endpoint) {
  const sum = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(endpoint));
  return [...new Uint8Array(sum)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
async function pushMine() {
  if (!pushCan()) return null;
  const reg = await navigator.serviceWorker.getRegistration(PUSH_WORKER);
  return reg ? reg.pushManager.getSubscription() : null;
}
async function pushWorker() {
  const reg = await navigator.serviceWorker.register(PUSH_WORKER, { updateViaCache: "none" });
  const next = reg.installing || reg.waiting;
  if (!reg.active && next) await new Promise((done) => { next.addEventListener("statechange", () => { if (next.state === "activated" || next.state === "redundant") done(); }); });
  return reg;
}
const pushSame = (sub, key) => {
  const has = sub.options && sub.options.applicationServerKey;
  if (!has) return true;
  return btoa(String.fromCharCode(...new Uint8Array(has))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "") === key;
};
// true, or a sentence that says why not
async function pushOn(key) {
  const reg = await pushWorker();
  let sub = await reg.pushManager.getSubscription();
  if (sub && !pushSame(sub, key)) { await sub.unsubscribe(); sub = null; }  // of a server with another key
  const raw = Uint8Array.from(atob(key.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
  sub = sub || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: raw });
  const r = await api("/api/push", { action: "on", subscription: sub.toJSON() });
  if (r && r.ok) { localStorage.setItem(PUSH_KEPT, "1"); return true; }
  await sub.unsubscribe();
  return (r && r.error) || _("didn't work");
}
async function pushOff() {
  localStorage.removeItem(PUSH_KEPT);
  const sub = await pushMine();
  if (sub) await sub.unsubscribe();
  const r = await api("/api/push", { action: "off" });
  return !!(r && r.ok);
}

async function webPushSection(page) {
  const s = sxSection(page, _("In this browser"), _("While no page of ALICE's is in front: a finished answer, a question, a call or a warning."));
  const no = (text) => s.appendChild(sxNote(text));
  if (!pushCan()) return no(pushApple()
    ? _("On an iPhone or iPad this works once ALICE is on the Home Screen: press Share, then Add to Home Screen, and open her from there.")
    : _("This browser can't show notifications."));
  const about = await api("/api/push");
  if (!about || !about.ok) return no((about && about.error) || _("Could not read the status."));
  if (!about.own) return no(_("Notifications are for your own computer or phone. If this is one, sign out and say so when you sign in."));
  const sub = await pushMine();
  const on = !!sub && Notification.permission === "granted" && about.on === await pushHash(sub.endpoint);
  s.appendChild(sxLine(_("Notifications"), Notification.permission === "denied"
    ? _("This browser blocks them for this page. Allow them in its settings for this site, then switch them on here.")
    : _("They also show on a locked screen."), sxSwitch(on, async (want) => {
    if (!want) return pushOff();
    // first thing in the press: a browser asks only then
    const allowed = await Notification.requestPermission();
    if (allowed !== "granted") { toast(_("The browser didn't allow notifications.")); return false; }
    let done;
    try { done = await pushOn(about.key); } catch (e) { done = _("didn't work") + " (" + ((e && e.name) || e) + ")"; }
    if (done === true) return true;
    toast(done);
    return false;
  }, _("Notifications"))));
}

/* ------------------------------------------------------------------ a press on one of them */
function pushGo(go) {
  if (go.startsWith("chat:")) {
    const id = go.slice(5);
    if (typeof dmResume === "function") return dmResume(id);
    if (typeof resume === "function") return resume(id);
  } else if (go === "focus") {
    if (typeof show === "function" && document.getElementById("v-bell")) return show("bell");
    if (typeof goSection === "function") return goSection("tasks");
  } else if (go === "call" && typeof window.aliceCallIntent === "function") return window.aliceCallIntent({ action: "open" });
}

(() => {
  if (!ALICE_WEB) return;
  // The page's own start comes first: until it knows its chat, there is nothing to go from.
  const later = (go) => {
    let left = 40;
    const t = setInterval(() => {
      if (typeof S === "undefined" || !S.status || !(S.status.session || S.sid)) { if (--left > 0) return; }
      clearInterval(t);
      pushGo(go);
    }, 250);
  };
  const m = /^#go=([^&]{1,120})$/.exec(location.hash);
  if (m) {
    history.replaceState(null, "", location.pathname + location.search);
    let go = "";
    try { go = decodeURIComponent(m[1]); } catch { /* not one of ours */ }
    window.addEventListener("load", () => later(go));
  }
  if (!pushCan()) return;
  navigator.serviceWorker.addEventListener("message", (e) => { if (e.data && typeof e.data.go === "string") pushGo(e.data.go); });
  // What the page shows needs no notification any more.
  const seen = async () => {
    if (document.hidden) return;
    const reg = await navigator.serviceWorker.getRegistration(PUSH_WORKER);
    if (reg) for (const n of await reg.getNotifications()) n.close();
  };
  document.addEventListener("visibilitychange", seen);
  window.addEventListener("load", async () => {
    seen();
    if (Notification.permission !== "granted" || localStorage.getItem(PUSH_KEPT) !== "1") return;
    const about = await api("/api/push"), sub = await pushMine();  // signed in again, or the browser changed its address
    if (about && about.ok && about.own && !(sub && about.on === await pushHash(sub.endpoint))) pushOn(about.key).catch(() => {});
  });
})();
