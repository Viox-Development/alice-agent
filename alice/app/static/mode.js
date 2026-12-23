"use strict";
/* Runs in <head>, before anything is drawn: which page this screen gets, and light or dark. */

/* In a browser away from home (place "web", alice/account/web.py) a cookie that no script can read says who asks, so an
   address never carries the page's key. On the computer itself there is no cookie, and an address that the browser asks for
   by itself (the events, another page) has it. */
const ALICE_WEB = document.documentElement.dataset.place === "web";
// On the web everything of hers lies under one path of the address (/lumiere): her pages, her files and what a page asks.
const ALICE_BASE = document.documentElement.dataset.base || "";
const aliceAt = (path) => ALICE_BASE + path;
function aliceKeyed(path, key) {
  return ALICE_WEB ? aliceAt(path) : path + (path.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(key);
}
// Whose page this is on the web, and whether they said that this browser is their own. What is kept here is kept by account.
const ALICE_WHO = (() => {
  const m = document.querySelector('meta[name="alice-account"]');
  return { account: m ? m.content : "", own: !!m && m.dataset.own === "1" };
})();
/* The session in the browser is over (signed out here or from another device, or unused for long): the sign-in page, and
   nothing of the account's stays in this browser. answer: the response, when there is one: a page that stayed open while
   someone else signed in here ("foreign") loads again, as theirs. */
function aliceSignedOut(status, answer) {
  if (!ALICE_WEB) return;
  if (status === 401) aliceLeave();
  else if (status === 403 && answer) answer.clone().json().then((j) => { if (j && j.code === "foreign") aliceAgain(); }, () => { /* not ours */ });
}
let aliceLeaving = false;
function aliceLeave(there) {
  if (aliceLeaving) return;
  aliceLeaving = true;
  document.documentElement.style.visibility = "hidden";  // the browser may show this page once more on its way back
  aliceForget().finally(() => location.replace(there || aliceAt("/signin?to=" + encodeURIComponent(location.pathname))));
}
function aliceAgain() {
  const at = Number(sessionStorage.getItem("alice.again") || 0);
  if (aliceLeaving || Date.now() - at < 30000) return;  // it didn't help a moment ago
  aliceLeaving = true;
  sessionStorage.setItem("alice.again", String(Date.now()));
  location.reload();
}
/* Everything the pages keep in this browser. The server asks the browser for the same (Clear-Site-Data), which not every
   browser does. */
async function aliceForget() {
  for (const name of ["localStorage", "sessionStorage"]) { try { window[name].clear(); } catch (e) { /* a private window */ } }
  if (!window.indexedDB) return;
  const gone = (name) => new Promise((done) => { const r = indexedDB.deleteDatabase(name); r.onsuccess = r.onerror = r.onblocked = () => done(); });
  const all = async () => {
    await gone("alice-backend");  // the phone page's (backend.js); asked for before anything here can open it
    for (const d of await indexedDB.databases()) await gone(d.name);
  };
  await Promise.race([all().catch(() => { /* an older browser can't list them */ }), new Promise((done) => setTimeout(done, 1000))]);
}
if (ALICE_WEB && ALICE_WHO.account) {
  try {  // someone else was signed in here, and their session ended without this browser clearing up
    if ((localStorage.getItem("alice.who") || ALICE_WHO.account) !== ALICE_WHO.account) aliceForget();
    localStorage.setItem("alice.who", ALICE_WHO.account);
  } catch (e) { /* a private window */ }
  window.addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });  // back to a page from before: whose is it now?
}

/* A phone that opens the desktop address goes to the phone app (#983). `/` is the PC page: the rail, the side pane and
   the message box's chips are laid out for a wide screen. `/m` is built for the phone, so a narrow touch screen is sent
   there with the page's token. A mouse, or a narrow PC window, keeps the PC page; "?desktop" in the address keeps it on
   a phone too, for anyone who wants the PC layout there. */
(function toPhone() {
  if (!ALICE_WEB && location.pathname !== "/") return;
  if (ALICE_WEB && document.querySelector('link[rel="manifest"]') !== null) return;  // the phone's page already
  const q = new URLSearchParams(location.search);
  if (q.has("desktop")) return;
  // a touch screen with no hover, narrow in portrait or short in landscape: a phone, not a tablet or a PC
  const touch = "(hover: none) and (pointer: coarse)";
  if (!window.matchMedia(`${touch} and (max-width: 760px), ${touch} and (max-height: 500px)`).matches) return;
  if (ALICE_WEB) return location.replace(location.pathname + "?phone");  // one address there: the server sends the other page
  const meta = document.querySelector('meta[name="alice-token"]');
  location.replace(aliceKeyed("/m", meta ? meta.content : q.get("t") || ""));
})();

/* The user's choice is <html data-theme> ("dark" / "light", none = follow the system). The styles read <html data-mode>,
   which is always one of the two: set here before the first paint and kept in step. */
(function () {
  const root = document.documentElement;
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  function apply() {
    const t = root.dataset.theme;
    root.dataset.mode = t === "dark" || t === "light" ? t : (media.matches ? "dark" : "light");
  }
  apply();
  media.addEventListener("change", apply);
  new MutationObserver(apply).observe(root, { attributes: true, attributeFilter: ["data-theme"] });
})();
