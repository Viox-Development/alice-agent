/* For a browser too old for the page's own scripts (#1837): they fail before they start, and nobody said why. So this one
   keeps to words every browser knows, and shows the page's own notice when another script can't be read. */
(function () {
  var failed = false;
  function show() {
    var note = document.getElementById("old");
    if (note) note.hidden = false;
  }
  window.addEventListener("error", function (e) {
    if (failed || String(e.message).indexOf("SyntaxError") < 0) return;
    failed = true;
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", show);
    else show();
  });
})();
