// Windows of the open jobs in which time, a held key or button, or an exact place counts (evals/screen/jobs.py).
'use strict';
const beat = (S_, name, t) => [...S_.played, [name, Math.round(t)]];

scenes.instrument = ({title, keys, keyboard}) => { // sounds that are played by their letter, or only by the mouse
  heading(title);
  set({played: []});
  const by = {};
  put(make('div', {css: 'display:flex;gap:6px;margin-top:30px'}, ...keys.map(({name, key}) => {
    const el = make('div', {id: 'key:' + name, css: 'width:74px;height:240px;border:1px solid #888;border-radius:0 0 8px 8px;background:#fff;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;padding-bottom:12px;touch-action:none'},
      make('b', {text: name}), make('span', {text: keyboard ? key : '', css: 'color:#777;height:20px'}));
    by[key] = [el, name];
    el.onpointerdown = e => { if (!keyboard) { el.style.background = '#ffd8a8'; set({played: beat(S, name, e.timeStamp)}); } };
    el.onpointerup = el.onpointerleave = () => { el.style.background = '#fff'; };
    return el;
  })), make('p', {text: keyboard ? 'Harflere bas.' : 'Fareyle çal.', css: 'margin-top:16px;color:#777'}));
  addEventListener('keydown', e => { const k = by[e.key.toLowerCase()]; if (!keyboard || !k || e.repeat) return; k[0].style.background = '#ffd8a8'; set({played: beat(S, k[1], e.timeStamp)}); });
  addEventListener('keyup', e => { const k = by[e.key.toLowerCase()]; if (k) k[0].style.background = '#fff'; });
};

scenes.hold = ({text, seconds}) => {
  heading('Onay');
  set({longest: 0, done: false});
  let from = 0;
  const bar = make('div', {css: 'height:8px;width:0;background:#2a6;margin-top:10px'}), b = make('button', {id: 'hold', text, css: 'width:320px;height:70px;touch-action:none'});
  b.onpointerdown = e => { b.setPointerCapture(e.pointerId); from = performance.now(); };
  b.onpointerup = () => { if (from) set({longest: Math.max(S.longest, Math.round(performance.now() - from))}); from = 0; if (!S.done) bar.style.width = 0; };
  setInterval(() => { if (!from || S.done) return; const p = (performance.now() - from) / 1000 / seconds; bar.style.width = Math.min(1, p) * 320 + 'px'; if (p >= 1) { set({done: true}); b.append(' ✓'); } }, 30);
  put(make('p', {text: `Onaylamak için ${seconds} saniye basılı tut.`, css: 'margin-bottom:12px'}), b, bar);
};

scenes.lamp = ({waits, key}) => { // a lamp that goes on by itself, and the time until the key comes
  heading('Tepki testi');
  set({times: [], early: 0});
  const lamp = make('div', {id: 'lamp', 'data-name': '', css: 'width:220px;height:220px;border-radius:50%;background:#7a2020;margin:30px'}), shown = make('p', {text: 'Lamba yeşil olunca bas.'});
  let on = 0, n = 0;
  const next = () => { if (n < waits.length) setTimeout(() => { lamp.style.background = '#22aa55'; requestAnimationFrame(t => { on = t; }); }, waits[n++]); else shown.textContent = 'Bitti.'; };
  addEventListener('keydown', e => {
    if (e.key !== key) return;
    e.preventDefault();
    if (!on) return set({early: S.early + 1});
    set({times: [...S.times, Math.round(e.timeStamp - on)]}); on = 0; lamp.style.background = '#7a2020'; shown.textContent = S.times.at(-1) + ' ms'; next();
  });
  put(shown, lamp); next();
};

scenes.files = ({title, rows}) => { // several rows are chosen with ctrl, as in every list of files
  heading(title);
  set({chosen: [], left: rows, removed: []});
  const list = make('div', {css: 'width:460px;background:#fff;border:1px solid #bbb;margin-bottom:12px'});
  const draw = () => list.replaceChildren(...S.left.map(r => make('div', {id: 'row:' + r, text: r, css: 'padding:9px 12px;border-bottom:1px solid #eee;' + (S.chosen.includes(r) ? 'background:#cfe3ff' : ''),
    onclick: e => { set({chosen: e.ctrlKey ? S.chosen.includes(r) ? S.chosen.filter(x => x !== r) : [...S.chosen, r] : [r]}); draw(); }})));
  put(list, make('button', {id: 'move', text: 'Arşive taşı', onclick: () => { set({removed: S.chosen, left: S.left.filter(r => !S.chosen.includes(r)), chosen: []}); draw(); }}));
  draw();
};

scenes.table = ({title, columns, rows}) => { // a cell opens with a double click
  heading(title);
  set({rows});
  put(make('table', {css: 'border-collapse:collapse;background:#fff'}, make('tr', {}, ...columns.map(c => make('th', {text: c, css: 'border:1px solid #bbb;padding:7px 14px;background:#eee;text-align:left'}))),
    ...rows.map((row, i) => make('tr', {}, ...row.map((v, j) => {
      const td = make('td', {id: `cell:${i}:${j}`, text: v, css: 'border:1px solid #bbb;padding:7px 14px;min-width:120px;height:36px'});
      td.ondblclick = () => {
        const f = make('input', {id: 'cell', value: S.rows[i][j], css: 'width:110px'});
        const keep = ok => { if (!f.isConnected) return; const now = structuredClone(S.rows); if (ok) now[i][j] = f.value; f.onblur = null; td.textContent = now[i][j]; set({rows: now}); };
        f.onkeydown = e => { if (e.key === 'Enter') keep(true); if (e.key === 'Escape') keep(false); };
        f.onblur = () => keep(true); td.replaceChildren(f); f.focus(); f.select();
      };
      return td;
    })))));
};

scenes.hover = ({title, menus}) => { // what is under a heading shows only while the mouse is on it
  heading(title);
  set({chosen: ''});
  put(make('div', {css: 'display:flex;gap:4px'}, ...Object.entries(menus).map(([name, items]) => {
    const list = make('div', {css: 'display:none;position:absolute;background:#fff;border:1px solid #bbb;min-width:200px'}, ...items.map(it => make('div', {id: 'item:' + it, text: it, css: 'padding:10px 14px;cursor:pointer',
      onclick: () => { set({chosen: S.chosen + it + ';'}); list.style.display = 'none'; }})));
    const box = make('div', {css: 'position:relative'}, make('div', {id: 'menu:' + name, text: name, css: 'padding:10px 18px;background:#fff;border:1px solid #ccc'}), list);
    box.onmouseenter = () => { list.style.display = 'block'; };
    box.onmouseleave = () => { list.style.display = 'none'; };
    return box;
  })), make('p', {text: 'Bir başlığın üstüne gel.', css: 'margin-top:240px;color:#777'}));
};

scenes.map = ({places}) => { // a map that is moved by dragging, with a wheel for near and far
  heading('Harita');
  set({chosen: '', at: [0, 0], zoom: 1});
  const frame = make('div', {id: 'map', 'data-name': '', css: 'position:relative;width:900px;height:520px;overflow:hidden;background:#dfe9d8;border:1px solid #888;touch-action:none'});
  const pins = places.map(({name, x, y}) => { const p = make('div', {id: 'pin:' + name, text: name, css: 'position:absolute;padding:3px 7px;background:#fff;border:1px solid #a33;border-radius:9px;font-size:13px'}); p.dataset.x = x; p.dataset.y = y;
    p.onclick = () => { if (!moved) { set({chosen: name}); p.style.background = '#ffd'; } }; return p; });
  let from = null, moved = false;
  const draw = () => pins.forEach(p => { p.style.left = (p.dataset.x - S.at[0]) * S.zoom + 450 + 'px'; p.style.top = (p.dataset.y - S.at[1]) * S.zoom + 260 + 'px'; });
  frame.onpointerdown = e => { from = [e.clientX, e.clientY, ...S.at]; moved = false; };
  addEventListener('pointermove', e => { if (!from) return; if (Math.hypot(e.clientX - from[0], e.clientY - from[1]) > 4) moved = true; S.at = [from[2] - (e.clientX - from[0]) / S.zoom, from[3] - (e.clientY - from[1]) / S.zoom]; draw(); });
  addEventListener('pointerup', () => { if (from) set({}); from = null; });
  frame.addEventListener('wheel', e => { e.preventDefault(); S.zoom = Math.min(3, Math.max(0.2, S.zoom * (e.deltaY < 0 ? 1.25 : 0.8))); set({}); draw(); }, {passive: false});
  frame.append(...pins); put(frame); draw();
};

scenes.picture = ({w, h}) => { // a corner is pulled, and the size is written beside it
  heading('Resim');
  set({size: [w, h]});
  const box = make('div', {css: `position:relative;width:${w}px;height:${h}px;background:#9cc3e6;border:1px solid #357`}), shown = make('p', {css: 'margin-bottom:10px'});
  const corner = make('div', {id: 'corner', 'data-name': '', css: 'position:absolute;right:-7px;bottom:-7px;width:14px;height:14px;background:#fff;border:2px solid #357;cursor:nwse-resize;touch-action:none'});
  let from = null;
  const draw = () => { box.style.width = S.size[0] + 'px'; box.style.height = S.size[1] + 'px'; shown.textContent = `${S.size[0]} × ${S.size[1]}`; };
  corner.onpointerdown = e => { from = [e.clientX, e.clientY, ...S.size]; corner.setPointerCapture(e.pointerId); };
  corner.onpointermove = e => { if (from) { S.size = [Math.max(40, Math.round(from[2] + e.clientX - from[0])), Math.max(40, Math.round(from[3] + e.clientY - from[1]))]; draw(); } };
  corner.onpointerup = () => { from = null; set({}); };
  box.append(corner); put(shown, box); draw();
};

scenes.passage = ({sentences}) => { // words are marked with the mouse, then made bold
  heading('Yazı');
  set({bold: ''});
  const p = make('p', {css: 'user-select:text;font-size:19px;line-height:1.9;background:#fff;padding:14px;border:1px solid #bbb'}, ...sentences.map((s, i) => make('span', {id: 'part:' + i, text: s + ' ', css: 'user-select:text;font-size:19px;display:block'})));
  put(make('button', {id: 'bold', text: 'Kalın yap', css: 'margin-bottom:12px', onmousedown: e => e.preventDefault(), onclick: () => set({bold: String(getSelection()).trim()})}), p);
};

scenes.pad = ({order, length}) => { // a code on a pad whose digits lie anywhere
  heading('Kasa');
  set({code: '', open: false});
  const shown = make('p', {css: 'font-size:26px;height:40px;letter-spacing:8px'});
  put(shown, make('div', {css: 'display:grid;grid-template-columns:repeat(3,74px);gap:10px'}, ...order.map(d => make('button', {id: 'digit:' + d, text: d, css: 'height:58px;font-size:20px',
    onclick: () => { if (S.code.length < length) set({code: S.code + d}); shown.textContent = '•'.repeat(S.code.length); }}))));
};

scenes.runner = ({gaps, speed, length}) => { // runs while → is held, and jumps with the space bar
  heading('Koşu');
  set({x: 0, falls: 0, there: false});
  const c = make('canvas', {id: 'track', 'data-name': '', width: 900, height: 220, css: 'background:#fff;border:1px solid #777'}), q = c.getContext('2d'), k = 860 / length;
  let right = false, up = 0, last = performance.now(), x = 0;
  addEventListener('keydown', e => { if (e.key === 'ArrowRight') right = true; if (e.key === ' ' && !e.repeat && up <= 0) up = 0.6; if ([' ', 'ArrowRight'].includes(e.key)) e.preventDefault(); });
  addEventListener('keyup', e => { if (e.key === 'ArrowRight') right = false; });
  put(make('p', {text: 'Sağ ok: koş (basılı tut). Boşluk: zıpla. Zıplama 0,6 saniye sürer.', css: 'margin-bottom:10px'}), c);
  (function frame(now) {
    const dt = Math.min(0.05, (now - last) / 1000); last = now;
    if (right && !S.there) x += speed * dt;
    if (up > 0) up -= dt;
    if (up <= 0 && gaps.some(g => x > g && x < g + 40)) { x = 0; set({falls: S.falls + 1, x: 0}); }
    if (x >= length && !S.there) set({there: true, x: length});
    q.clearRect(0, 0, 900, 220); q.fillStyle = '#555'; q.fillRect(20, 160, 860, 12); q.fillStyle = '#fff'; for (const g of gaps) q.fillRect(20 + g * k, 158, 40 * k, 16);
    q.fillStyle = '#2a6'; q.fillRect(20 + length * k - 6, 110, 6, 50); q.fillStyle = '#d6336c'; q.beginPath(); q.arc(20 + x * k, 150 - (up > 0 ? 60 * Math.sin(Math.PI * up / 0.6) : 0), 10, 0, 7); q.fill();
    requestAnimationFrame(frame);
  })(last);
};
