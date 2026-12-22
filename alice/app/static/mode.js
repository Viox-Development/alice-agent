"use strict";
/* Runs in <head>, before anything is drawn: which page this screen gets, and light or dark. */

/* In a browser away from home (place "web", alice/account/web.py) a cookie that no script can read says who asks, so an
   address never carries the page's key. On the computer itself there is no cookie, and an address that the browser asks for
   by itself (the events, another page) has it. */
const ALICE_WEB = document.documentElement.dataset.place === "web";
function aliceKeyed(path, key) {
  return ALICE_WEB ? path : path + (path.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(key);
}
/* The session in the browser is over (signed out here or from another device, or unused for long): the sign-in page. */
function aliceSignedOut(status) {
  if (ALICE_WEB && status === 401) location.replace("/");
}

/* A phone that opens the desktop address goes to the phone app (#983). `/` is the PC page: the rail, the side pane and
   the message box's chips are laid out for a wide screen. `/m` is built for the phone, so a narrow touch screen is sent
   there with the page's token. A mouse, or a narrow PC window, keeps the PC page; "?desktop" in the address keeps it on
   a phone too, for anyone who wants the PC layout there. */
(function toPhone() {
  if (location.pathname !== "/") return;
  const q = new URLSearchParams(location.search);
  if (q.has("desktop")) return;
  // a touch screen with no hover, narrow in portrait or short in landscape: a phone, not a tablet or a PC
  const touch = "(hover: none) and (pointer: coarse)";
  if (!window.matchMedia(`${touch} and (max-width: 760px), ${touch} and (max-height: 500px)`).matches) return;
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
