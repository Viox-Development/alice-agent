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

  // The visitor's own system comes first on the download page.
  const ua = navigator.userAgent;
  const os = /android/i.test(ua) ? "android" : /windows/i.test(ua) ? "windows" : /mac os|macintosh/i.test(ua) && !/iphone|ipad/i.test(ua) ? "mac" : /linux/i.test(ua) ? "linux" : "";
  for (const box of document.querySelectorAll(".oses")) {
    const mine = os && box.querySelector(`[data-for="${os}"]`), first = box.querySelector('.os:not([data-for="web"])');
    if (mine && first && mine !== first) box.insertBefore(mine, first);
  }

  document.addEventListener("click", async (ev) => {
    // a pane that starts a download also goes to what you see when you open the file
    const to = ev.target.closest("[data-to]"), page = to && to.closest(".page"), part = page && page.querySelector(`[data-for="${to.dataset.to}"]`);
    if (part) { if (!to.dataset.file) ev.preventDefault(); part.scrollIntoView({ block: "start" }); }
    const b = ev.target.closest(".copy");
    if (!b) return;
    const was = b.textContent;
    try { await navigator.clipboard.writeText(b.parentNode.querySelector("code").textContent); b.textContent = b.dataset.done; setTimeout(() => { b.textContent = was; }, 1600); }
    catch { getSelection().selectAllChildren(b.parentNode.querySelector("code")); }
  });

  // The private preview holds all pages in one: the address after # says which one shows.
  if (views.length) {
    let end = null;
    const show = () => {
      const now = document.getElementById(location.hash.slice(1)) || views.find((v) => v.id === "tr-home");
      if (end) end();
      for (const v of views) v.hidden = v !== now;
      root.lang = now.lang; scrollTo({ top: 0, behavior: "instant" }); end = Light.start(now);
    };
    addEventListener("hashchange", show); show();
  } else Light.start(document.querySelector(".page"));
}
