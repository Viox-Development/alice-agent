// The small things around the light. Every page reads and works without them.
{
  const root = document.documentElement;
  const store = { get: (k) => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* private window */ } } };
  const views = [...document.querySelectorAll(".view")];

  // A first visit goes to the visitor's language; whoever picks one by hand keeps it.
  document.addEventListener("click", (ev) => { const a = ev.target.closest("a[data-lang]"); if (a) store.set("lang", a.dataset.lang); });
  if (!views.length && root.lang === "en" && !store.get("lang") && /^tr\b/i.test(navigator.language || "") && !/bot|crawl|spider/i.test(navigator.userAgent)) {
    const a = document.querySelector('a[data-lang="tr"]');
    if (a) { store.set("lang", "tr"); location.replace(a.href + location.hash); }
  }

  // The visitor's own system stands open on the download page.
  const ua = navigator.userAgent;
  const os = /android/i.test(ua) ? "android" : /windows/i.test(ua) ? "windows" : /mac os|macintosh/i.test(ua) && !/iphone|ipad/i.test(ua) ? "mac" : /linux/i.test(ua) ? "linux" : "";
  for (const d of document.querySelectorAll(`details[data-for="${os || "windows"}"]`)) d.open = true;

  document.addEventListener("click", (ev) => {
    const menu = ev.target.closest(".menu"), head = document.querySelector(".menu-open");
    if (head && (!menu || head.contains(menu)) && !ev.target.closest("nav.all")) { head.classList.remove("menu-open"); head.querySelector(".menu").setAttribute("aria-expanded", "false"); }
    else if (menu) { menu.parentElement.classList.add("menu-open"); menu.setAttribute("aria-expanded", "true"); }
    // on the way the tail goes, the next page comes up from below
    if (ev.target.closest("[data-next]") && !ev.metaKey && !ev.ctrlKey) { if (views.length) root.dataset.go = "next"; else try { sessionStorage.setItem("next", 1); } catch { /* fine */ } }
    // the big button on the download page: without a file for this system it goes to the list
    const list = ev.target.closest("[data-files]"); if (list && list.getAttribute("href").startsWith("#")) { ev.preventDefault(); list.closest(".page").querySelector(".oses").scrollIntoView(); }
  });
  document.addEventListener("click", async (ev) => {
    const b = ev.target.closest(".copy");
    if (!b) return;
    const was = b.textContent;
    try { await navigator.clipboard.writeText(b.parentNode.querySelector("code").textContent); b.textContent = b.dataset.done; setTimeout(() => { b.textContent = was; }, 1600); }
    catch { getSelection().selectAllChildren(b.parentNode.querySelector("code")); }
  });

  // How far you are on this page of Lumiere stands under its name in the menu that stays.
  let asked = 0;
  addEventListener("scroll", () => { asked ||= requestAnimationFrame(() => { asked = 0; const b = document.querySelector(".page:not([hidden]) > .bar"); if (b) b.style.setProperty("--p", Math.min(1, scrollY / Math.max(1, root.scrollHeight - innerHeight)).toFixed(3)); }); }, { passive: true });

  // Only in the draft: which of the three drawings for Lemma shows, on every page at once.
  const idea = (n, go) => {
    root.dataset.idea = n; for (const b of document.querySelectorAll("[data-idea]")) if (b !== root) b.setAttribute("aria-pressed", b.dataset.idea === n);
    if (!go) return; const at = document.querySelector(".page:not([hidden]) :is(.f-noir.wing, .proof, .part.line)"); if (!at) return;
    const r = at.getBoundingClientRect(); if (r.top < -40 || r.bottom > innerHeight + 40) at.scrollIntoView({ block: r.height > innerHeight ? "start" : "center" });
    window.she?.again(at);
  };
  if (document.querySelector(".try")) { idea("1"); document.addEventListener("click", (ev) => { const b = ev.target.closest(".try button"); if (b) idea(b.dataset.idea, true); }); }

  // The private preview holds all pages in one: the address after # says which one shows.
  if (views.length) {
    let end = null;
    const show = () => {
      const now = document.getElementById(location.hash.slice(1)) || views.find((v) => v.id === "tr-home"), calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
      const swap = () => { if (end) end(); for (const v of views) v.hidden = v !== now; root.lang = now.lang; document.querySelector(".menu-open")?.classList.remove("menu-open"); scrollTo({ top: 0, behavior: "instant" }); end = Cat.start(now); };
      if (end && !calm && document.startViewTransition) document.startViewTransition(swap).finished.finally(() => { delete root.dataset.go; }); else { swap(); delete root.dataset.go; }
    };
    addEventListener("hashchange", show); show();
  } else Cat.start(document.querySelector(".page"));
}
