"use strict";
/* Phone page: "kb" on <body> while the keyboard is up (the tab bar is hidden and its room given back, dm.css).
   m.js / dm.js add it when a box gets focus and remove it on blur. But Android closes the keyboard with Back or the
   keyboard's own hide key without blurring the box, so "kb" stayed and the tab bar never came back (#1026). With
   adjustResize (and interactive-widget=resizes-content) the page grows back when the keyboard goes: if a text field
   still has focus then, blur it, so its blur handler takes "kb" off and the next tap opens the keyboard again. */
(function (root) {
  // smaller than any keyboard, larger than the URL bar / suggestion strip a browser may add or drop
  const KB_MIN = 120;

  function watch(win) {
    const doc = win.document;
    const vv = win.visualViewport || null;
    const height = () => (vv ? vv.height : win.innerHeight);
    let tall = height(), wide = win.innerWidth, open = false;
    function onResize() {
      const h = height();
      // turning the phone changes what "full height" means: start over
      if (win.innerWidth !== wide) { wide = win.innerWidth; tall = h; open = false; return; }
      if (h > tall) tall = h;
      if (h < tall - KB_MIN) { open = true; return; }
      if (!open) return;
      open = false;
      const a = doc.activeElement;
      if (a && (a.tagName === "TEXTAREA" || a.tagName === "INPUT") && doc.body.classList.contains("kb")) a.blur();
    }
    (vv || win).addEventListener("resize", onResize);
    return onResize;
  }

  root.AliceKb = { watch, KB_MIN };
  if (root.document && root.addEventListener) watch(root);
})(typeof window !== "undefined" ? window : globalThis);
