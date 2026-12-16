/* ALICE Atelier's design language, the part a stylesheet can't do (atelier.css is the rest; docs/DESIGN.md, Motion,
   says when to use what). Loaded on the desktop (index.html) and the phone (m.html) before the screens' scripts.

   atEnter(node, key, how): a page or view opening rises in (.at-enter; with .at-stagger its rows follow one another),
   or, with how = "slide", "grow" or "fade", moves that way instead (the is-* modifier). With a key it plays only when
   the key changes, so a list that redraws every few seconds doesn't jump again; give the key
   whatever means "a new opening" (the tab opened, the chat shown, the data arrived for the first time).
   atLeave(node, done): the way out (.is-leaving), then done(). atStay(node) calls a way out off, for something that
   opens again before it has gone. With reduced motion asked for, nothing plays and done() runs at once. */
const AT_REDUCED = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
const AT_KEYS = new WeakMap();
// the longest entrance: --at-slow and eleven stagger steps, with room to spare
const AT_ENTER_MS = 900;
// the longest way out (--at-out) with room to spare, for when animationend never comes (a hidden parent)
const AT_LEAVE_MS = 320;

function atQuiet() { return !!(AT_REDUCED && AT_REDUCED.matches); }

const AT_HOWS = ["slide", "grow", "fade"];

function atEnter(node, key, how) {
  if (!node) return false;
  if (how !== undefined) for (const h of AT_HOWS) node.classList.toggle("is-" + h, h === how);
  if (key !== undefined) {
    if (AT_KEYS.has(node) && AT_KEYS.get(node) === key) return false;
    AT_KEYS.set(node, key);
  }
  if (atQuiet()) return false;
  if (node.classList.contains("at-enter")) {
    // the class is still on from the last opening: take it off and let the browser see that, or nothing replays
    node.classList.remove("at-enter");
    void node.offsetWidth;
  }
  node.classList.add("at-enter");
  clearTimeout(node._atEnterT);
  node._atEnterT = setTimeout(() => node.classList.remove("at-enter"), AT_ENTER_MS);
  return true;
}

function atLeave(node, done) {
  const finish = () => { if (done) done(); };
  if (!node || !node.isConnected || node.hidden || atQuiet()) { atStay(node); finish(); return; }
  atStay(node);
  let over = false;
  const end = (e) => {
    if (over || node._atLeaveEnd !== end || (e && e.target !== node && e.target.parentNode !== node)) return;
    over = true;
    clearTimeout(node._atLeaveT);
    node.removeEventListener("animationend", end);
    node._atLeaveEnd = null;
    finish();
    node.classList.remove("is-leaving");
  };
  node._atLeaveEnd = end;
  node.addEventListener("animationend", end);
  node._atLeaveT = setTimeout(end, AT_LEAVE_MS);
  node.classList.add("is-leaving");
}

function atStay(node) {
  if (!node) return;
  clearTimeout(node._atLeaveT);
  if (node._atLeaveEnd) node.removeEventListener("animationend", node._atLeaveEnd);
  node._atLeaveEnd = null;
  node.classList.remove("is-leaving");
}

// A page whose parts rise in (.at-in) is often drawn again: data arrives, a step folds open, a new message lands.
// Call this after each draw with the page's key (a task's id, a chat's id). A new key lets the parts rise; the same key
// keeps them still. A redraw that comes while they are still rising picks the rise up where it was, so nothing jumps
// back to its start or snaps into place. atPartsForget(host) lets the next draw rise again (the page closed).
const AT_PARTS = new WeakMap();
function atParts(host, key) {
  if (!host) return false;
  const now = performance.now();
  const last = AT_PARTS.get(host);
  if (!last || last.key !== key) { AT_PARTS.set(host, { key, t: now }); return true; }
  const gone = Math.round(now - last.t);
  for (const x of host.querySelectorAll(".at-in")) {
    if (gone >= AT_ENTER_MS) x.classList.remove("at-in");
    else x.style.animationDelay = `calc(var(--i, 0) * var(--at-step) - ${gone}ms)`;
  }
  return false;
}
function atPartsForget(host) { if (host) AT_PARTS.delete(host); }
