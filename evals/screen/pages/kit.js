// What every practice page has: it tells the runner what reached it, how it stands and where its things are.
'use strict';
const S = {}, scenes = {};
let queue = Promise.resolve(), count = 0;
// Now and then a request is refused on a busy machine. With it the runner missed where the cards lay after a move, and took the wrong one.
const post = async body => {
  for (let n = 0; n < 20; n++) {
    try { await fetch('/ev', {method: 'POST', body}); return; } catch { await new Promise(r => setTimeout(r, 50)); }
  }
};
const tell = o => { o.t = Date.now() / 1000; o.n = ++count; const body = JSON.stringify(o); queue = queue.then(() => post(body)); };
const set = more => { Object.assign(S, more); tell({ev: 'state', state: structuredClone(S)}); };

// make('button', {id: 'save', text: 'Kaydet', onclick: ...}, child, ...): `id` is what the runner calls it.
const make = (tag, props = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'id') el.dataset.id = v; else if (k === 'text') el.textContent = v; else if (k === 'css') el.style.cssText = v; else if (k in el) el[k] = v; else el.setAttribute(k, v);
  }
  el.append(...kids);
  return el;
};
const put = (...els) => document.body.append(...els);
const heading = text => put(make('h1', {text}));

// What the user of the story does by themselves, sent by the runner.
let user = _what => {}, missed = 0;
const asks = setInterval(async () => {
  try { const c = await (await fetch('/cmd')).json(); missed = 0; if (c) user(c); } catch {
    if (++missed < 8) return; // once is no sign: the page closed itself in the middle of a job
    clearInterval(asks); document.body.replaceChildren(); window.close(); // the runner is gone
  }
}, 250);

addEventListener('mousemove', e => tell({ev: 'origin', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio}), {once: true});
addEventListener('pointerdown', e => { const el = e.target.closest?.('[data-id]'); tell(el ? {ev: 'hit', id: el.dataset.id} : {ev: 'miss'}); }, true);
addEventListener('keydown', e => tell({ev: 'key', key: e.key}), true);
addEventListener('contextmenu', e => e.preventDefault());

let told = '';
const where = () => {
  const rects = {};
  for (const el of document.querySelectorAll('[data-id]')) {
    const r = el.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2, top = document.elementFromPoint(x, y);
    rects[el.dataset.id] = [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height), !!top && (el === top || el.contains(top)),
      (el.dataset.name ?? el.getAttribute('aria-label') ?? el.innerText ?? '').trim().slice(0, 40)];
  }
  const now = JSON.stringify(rects);
  if (now !== told) { told = now; tell({ev: 'rects', rects}); }
};
const run = name => { scenes[name](D); where(); setInterval(where, 80); tell({ev: 'up'}); };
