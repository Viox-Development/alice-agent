"use strict";
/* What a page may ask of its own window (pywebview's js_api: live.py WindowApi, window.py WindowPage).

   On macOS pywebview builds these functions with `new Function` and hands their answers back through eval, and the
   pages' Content Security Policy allows neither: window.pywebview.api stays empty there and the "ready" event never
   comes. The message under them does work, so it is sent directly. Nothing comes back that way: a method that has an
   answer for the page calls the page. */
function winApi() {
  const p = window.pywebview;
  if (!p || !p.api) return null;
  if (p.platform !== "cocoa") return p.api;
  return new Proxy({}, { get: (_o, name) => (typeof name === "string" && name !== "then"
    ? (...args) => { p._jsApiCallback(name, args, String(Math.random()).slice(2)); } : undefined) });
}
// fn once the window can be asked; never in a browser
function whenWinApi(fn) {
  let done = false, tries = 0;
  const go = () => {
    const p = window.pywebview;
    if (done || !p || !p.api || (p.platform !== "cocoa" && !Object.keys(p.api).length)) return;
    done = true;
    clearInterval(timer);
    fn();
  };
  const timer = setInterval(() => { go(); if (++tries > 60) clearInterval(timer); }, 250);  // macOS sends no event
  window.addEventListener("pywebviewready", go);
  go();
}
