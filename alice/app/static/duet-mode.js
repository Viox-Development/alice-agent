"use strict";
/* A phone that opens the desktop address goes to the phone app (#983). `/` is the PC page: its Create has the paper
   shortcuts laid out for a wide screen, the sidebar and the model / thinking / permissions pills, and none of it has a
   phone layout. `/m` is built for the phone (a lean Create, computer controls on Sessions and the computer), so a
   narrow touch screen is sent there before this page draws, with the page's token. This file runs in <head> on both
   pages, so only the desktop address does it. A mouse, or a narrow PC window, keeps the PC page; "?desktop" in the
   address keeps it on a phone too, for anyone who wants the PC layout there. */
(function toPhone() {
  if (location.pathname !== "/") return;
  const q = new URLSearchParams(location.search);
  if (q.has("desktop")) return;
  // a touch screen with no hover, narrow in portrait or short in landscape: a phone, not a tablet or a PC
  const touch = "(hover: none) and (pointer: coarse)";
  if (!window.matchMedia(`${touch} and (max-width: 760px), ${touch} and (max-height: 500px)`).matches) return;
  const meta = document.querySelector('meta[name="alice-token"]');
  location.replace("/m?t=" + encodeURIComponent(meta ? meta.content : q.get("t") || ""));
})();

/* The Duet interface styles light/dark from a data-mode attribute; ALICE keeps the user's choice in data-theme
   ("dark" / "light", none = follow the system). Mirror it onto <html data-mode> before the first paint and keep it in step. */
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

/* ================================================================== Duet's wait bubble and send flight (desktop + phone)
   ALICE's own loader (Hayat's dots animation, static/loader*.webp) takes the place of Duet's orange dot and its grey dots.
   Measured on Duet itself: an orange 9px dot pops in (scale .4 -> 1, a soft overshoot), the pill opens to its words, each
   word rises 7px and fades in a little after the one before, the dot breathes (1 -> .7, 1.1s). When the answer comes the
   dot turns grey, the words go, the pill fills grey and shrinks to three bouncing dots (1s, .16s apart); then the bubble
   grows into the reply and the text opens from the top. A sent message flies up out of the composer into its bubble. */
window.DWait = (function () {
  const SPRING = "cubic-bezier(.34, 1.56, .64, 1)";
  const OUT = "cubic-bezier(.165, .84, .44, 1)";
  const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function mk(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function words(shape, label) {
    const old = shape.querySelector(".d-wait-words");
    const box = mk("span", "d-wait-words");
    label.split(/\s+/).filter(Boolean).forEach((w, i) => {
      const s = mk("span", "d-wait-word", w);
      s.style.animationDelay = 120 + i * 110 + "ms";
      box.append(s, document.createTextNode(" "));
    });
    if (old) old.replaceWith(box); else shape.appendChild(box);
  }
  function fit(shape) {
    // the pill's width follows its words, animated. The width stays "auto" (only the animation runs in px): a width
    // frozen in px was measured 0 when the pill was out of the page for a moment (a step card drawn over it, a hidden
    // window), so the next label ("Thinking") sat clipped to "Th" in a 44px pill.
    const from = shape.getBoundingClientRect().width;
    shape.style.width = "auto";
    const to = shape.getBoundingClientRect().width;
    if (from && to && Math.abs(from - to) > 1 && !reduced()) shape.animate([{ width: from + "px" }, { width: to + "px" }], { duration: 520, easing: SPRING });
  }
  function create(label) {
    const w = mk("div", "d-wait");
    w.setAttribute("role", "status");
    w.setAttribute("aria-label", label);
    const shape = mk("div", "d-wait-shape");
    shape.appendChild(mk("span", "d-wait-flood"));
    for (let i = 0; i < 3; i++) shape.appendChild(mk("span", "d-wait-dot"));
    shape.appendChild(mk("span", "d-wait-gif d-loader"));
    words(shape, label);
    w.appendChild(shape);
    w._label = label;
    requestAnimationFrame(() => {
      shape.style.width = "auto";
      const to = shape.getBoundingClientRect().width;
      if (reduced() || !to) return;
      shape.animate([{ width: "44px" }, { width: to + "px" }], { duration: 640, easing: SPRING, delay: 60, fill: "backwards" });
      w.animate([{ transform: "scale(.4)", opacity: 0 }, { transform: "scale(1)", opacity: 1 }], { duration: 560, easing: SPRING });
    });
    return w;
  }
  function label(w, text) {
    if (!w || w._label === text || w.classList.contains("is-dots")) return;
    w._label = text;
    w.setAttribute("aria-label", text);
    const shape = w.querySelector(".d-wait-shape");
    words(shape, text);
    fit(shape);
  }
  // the answer is on its way: grey dots; resolves when the dots have settled
  function dots(w) {
    if (!w || w.classList.contains("is-dots")) return Promise.resolve();
    const shape = w.querySelector(".d-wait-shape");
    const from = shape.getBoundingClientRect().width;
    w.classList.add("is-dots");
    shape.style.width = "44px";
    if (reduced()) return Promise.resolve();
    shape.animate([{ width: from + "px" }, { width: "44px" }], { duration: 380, easing: OUT });
    return new Promise((r) => setTimeout(r, 300));
  }
  // the reply's bubble grows out of the wait bubble's place, then its text opens from the top
  function land(sheet, text, rect) {
    if (!sheet || reduced()) return;
    const r = sheet.getBoundingClientRect();
    const w0 = rect ? rect.width : 44, h0 = rect ? rect.height : 44;
    const right = Math.max(0, r.width - w0), bottom = Math.max(0, r.height - h0);
    sheet.animate([{ clipPath: `inset(0 ${right}px ${bottom}px 0 round 24px)` }, { clipPath: "inset(0 0 0 0 round 24px)" }],
      { duration: 700, easing: SPRING });
    if (text) text.animate([
      { opacity: 0, WebkitMaskSize: "100% 36px", maskSize: "100% 36px" },
      { opacity: 1, WebkitMaskSize: "100% calc(100% + 48px)", maskSize: "100% calc(100% + 48px)" },
    ], { duration: 650, delay: 120, easing: OUT, fill: "backwards" });
  }
  // a sent message flies up from the composer into its bubble
  function fly(bubble, composer) {
    if (!bubble || !composer || reduced()) return;
    const b = bubble.getBoundingClientRect(), c = composer.getBoundingClientRect();
    if (!b.width || !c.width || c.top <= b.top) return;
    const cs = getComputedStyle(composer);
    const bg = getComputedStyle(bubble).backgroundColor;
    bubble.animate([
      { transform: `translate(${c.right - b.right}px, ${c.top - b.top}px)`, width: c.width + "px", minHeight: c.height + "px",
        backgroundColor: cs.backgroundColor === "rgba(0, 0, 0, 0)" ? "#fff" : cs.backgroundColor, borderRadius: "14px" },
      { borderRadius: "24px", offset: .55 },
      { transform: "none", width: b.width + "px", minHeight: b.height + "px", backgroundColor: bg },
    ], { duration: 320, easing: "cubic-bezier(.23, 1, .32, 1)" });
    const inner = bubble.firstElementChild;
    if (inner) inner.animate([{ transform: "translateX(-28px) scale(1.07)", transformOrigin: "100% 50%" }, { transform: "none", transformOrigin: "100% 50%" }],
      { duration: 320, easing: "cubic-bezier(.23, 1, .32, 1)" });
  }
  return { create, label, dots, land, fly };
})();
