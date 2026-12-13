"use strict";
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
