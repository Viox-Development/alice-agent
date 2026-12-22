// Small helpers. Every page reads and works without them.
{
  const root = document.documentElement, body = document.body;
  const store = { get: (k) => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* private window */ } } };
  const views = [...document.querySelectorAll(".view")];

  // A first visit goes to the visitor's language; whoever picks one by hand keeps it.
  document.addEventListener("click", (ev) => { const a = ev.target.closest("a[data-lang]"); if (a) store.set("lang", a.dataset.lang); });
  if (!views.length && root.lang === "en" && !store.get("lang") && /^tr\b/i.test(navigator.language || "") && !/bot|crawl|spider/i.test(navigator.userAgent)) {
    const a = document.querySelector('a[data-lang="tr"]');
    if (a) { store.set("lang", "tr"); location.replace(a.href + location.hash); }
  }

  // The visitor's own system comes first on the download page.
  const ua = navigator.userAgent;
  const os = /android/i.test(ua) ? "android" : /windows/i.test(ua) ? "windows" : /mac os|macintosh/i.test(ua) && !/iphone|ipad/i.test(ua) ? "mac" : /linux/i.test(ua) ? "linux" : "";
  for (const box of document.querySelectorAll(".oses")) {
    const mine = os && box.querySelector(`[data-for="${os}"]`), first = box.querySelector('.os:not([data-for="web"])');
    if (mine && first && mine !== first) box.insertBefore(mine, first);
  }

  document.addEventListener("click", async (ev) => {
    const b = ev.target.closest(".copy");
    if (!b) return;
    const was = b.textContent;
    try { await navigator.clipboard.writeText(b.parentNode.querySelector("code").textContent); b.textContent = b.dataset.done; setTimeout(() => { b.textContent = was; }, 1600); }
    catch { getSelection().selectAllChildren(b.parentNode.querySelector("code")); }
  });

  // The film plays by itself while it is on the screen, unless the visitor asked for less motion.
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches && "IntersectionObserver" in window) {
    const eye = new IntersectionObserver((rows) => { for (const r of rows) r.isIntersecting ? r.target.play().catch(() => {}) : r.target.pause(); }, { threshold: .4 });
    document.querySelectorAll("video[data-play]").forEach((v) => eye.observe(v));
  }

  // The private preview holds all pages in one: the address after # says which one shows.
  if (views.length) {
    const show = () => {
      const now = document.getElementById(location.hash.slice(1)) || views.find((v) => v.id === "tr-home");
      for (const v of views) v.hidden = v !== now;
      root.lang = now.lang; scrollTo(0, 0);
    };
    addEventListener("hashchange", show); show();
  }
}
