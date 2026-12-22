// The windows of the open jobs (evals/screen/jobs.py). D is what the job chose for this run.
'use strict';
scenes.shop = ({title, goods}) => {
  heading(title);
  set({cart: []});
  put(make('div', {css: 'display:grid;grid-template-columns:repeat(4,1fr);gap:12px'}, ...goods.map(g => make('div', {className: 'box'},
    make('div', {text: g.name, css: 'font-weight:600'}), make('div', {text: g.price + ' TL', css: 'margin:4px 0 10px'}),
    make('button', {id: 'add:' + g.name, text: 'Sepete ekle', onclick: e => { e.target.textContent = 'Eklendi'; set({cart: [...S.cart, g.name]}); }})))));
};

scenes.toolbar = ({icons, size}) => {
  heading('Belge');
  set({pressed: []});
  put(make('div', {css: 'display:flex;gap:7px;border:1px solid #ccc;background:#fff;padding:5px;width:max-content'}, ...icons.map(([name, sign]) =>
    make('span', {id: 'icon:' + name, 'data-name': '', text: sign, css: `font-size:${size}px;line-height:1.2;cursor:pointer`,
      onclick: e => { e.target.style.outline = '2px solid #2a6'; set({pressed: [...S.pressed, name]}); }}))),
  make('p', {text: 'Bu belgede henüz yazı yok.', css: 'margin-top:40px;color:#777'}));
};

scenes.form = ({cities, note}) => {
  heading('Yeni kayıt');
  set({name: '', mail: '', city: '', news: false, note: note || '', saved: 0});
  const f = {};
  const field = (key, label, el) => {
    f[key] = el;
    el.oninput = el.onchange = () => set({[key]: el.type === 'checkbox' ? el.checked : el.value});
    put(make('label', {className: 'row'}, make('span', {text: label, css: 'width:150px'}), el));
  };
  field('name', 'Ad soyad', make('input', {id: 'name', size: 34}));
  field('mail', 'E-posta', make('input', {id: 'mail', size: 34}));
  field('city', 'Şehir', make('select', {id: 'city'}, make('option', {value: '', text: 'Seçin'}), ...cities.map(c => make('option', {value: c, text: c}))));
  field('note', 'Notlar', make('textarea', {id: 'note', rows: 4, cols: 40, value: note || ''}));
  field('news', 'Kampanya haberleri', make('input', {id: 'news', type: 'checkbox'}));
  const said = make('span', {className: 'good'});
  put(make('div', {className: 'row'}, make('button', {id: 'save', text: 'Kaydı tamamla', onclick: () => { said.textContent = 'Kayıt tamamlandı'; set({saved: S.saved + 1}); }}),
    make('button', {id: 'clear', text: 'Temizle', onclick: () => { for (const k of ['name', 'mail', 'city', 'note']) { f[k].value = ''; S[k] = ''; } set({}); }}), said));
  user = c => { for (const [k, v] of Object.entries(c)) { f[k].value = v; set({[k]: v}); } };
};

scenes.editor = ({title, text}) => {
  heading(title);
  set({text});
  put(make('textarea', {id: 'text', value: text, css: 'width:100%;height:420px;font-size:18px;line-height:1.6', oninput: e => set({text: e.target.value})}));
};

scenes.list = ({title, rows}) => {
  heading(title);
  set({chosen: ''});
  put(make('div', {id: 'list', 'data-name': '', css: 'height:500px;overflow:auto;background:#fff;border:1px solid #bbb'}, ...rows.map(r =>
    make('div', {id: 'row:' + r, text: r, css: 'padding:9px 12px;border-bottom:1px solid #eee;cursor:pointer',
      onclick: e => { document.querySelectorAll('[data-chosen]').forEach(x => { x.style.background = ''; delete x.dataset.chosen; });
        e.target.style.background = '#cfe3ff'; e.target.dataset.chosen = 1; set({chosen: r}); }}))));
};

scenes.modal = ({offer, yes, no, cards}) => {
  heading('Bugün');
  set({joined: false, closed: false, opened: ''});
  put(make('div', {css: 'display:grid;grid-template-columns:repeat(2,300px);gap:16px'}, ...cards.map(c => {
    const box = make('div', {className: 'box', id: 'card:' + c}, make('b', {text: c}), make('p', {text: 'Ayrıntı için dokun', css: 'color:#777'}));
    box.onclick = () => { box.append(make('p', {text: 'Açıldı', className: 'good'})); set({opened: c}); };
    return box;
  })));
  const over = make('div', {className: 'over'}, make('div', {className: 'box', css: 'width:380px'}, make('p', {text: offer, css: 'margin-bottom:16px'}),
    make('div', {className: 'row'}, make('button', {id: 'yes', text: yes, css: 'background:#1a5fd0;color:#fff', onclick: () => { over.remove(); set({joined: true, closed: true}); }}),
      make('button', {id: 'no', text: no, css: 'border:0;background:none;color:#666', onclick: () => { over.remove(); set({closed: true}); }}))));
  put(over);
};

scenes.board = ({cards, columns}) => {
  heading('Görevler');
  set({where: Object.fromEntries(cards.map(c => [c, columns[0]]))});
  const cols = {};
  put(make('div', {css: 'display:grid;grid-template-columns:repeat(3,1fr);gap:14px'}, ...columns.map(c =>
    cols[c] = make('div', {id: 'col:' + c, className: 'box', css: 'height:480px', 'data-name': c}, make('b', {text: c})))));
  for (const c of cards) {
    const el = make('div', {id: 'card:' + c, text: c, css: 'padding:10px;margin-top:9px;border:1px solid #ccc;border-radius:6px;background:#fffbe8;cursor:grab;touch-action:none'});
    let from = null;
    el.onpointerdown = e => { from = [e.clientX, e.clientY]; el.setPointerCapture(e.pointerId); };
    el.onpointermove = e => { if (from) el.style.transform = `translate(${e.clientX - from[0]}px,${e.clientY - from[1]}px)`; };
    el.onpointerup = e => {
      from = null; el.style.transform = '';
      const to = columns.find(k => { const r = cols[k].getBoundingClientRect(); return e.clientX > r.left && e.clientX < r.right && e.clientY > r.top && e.clientY < r.bottom; });
      if (to && to !== S.where[c]) { cols[to].append(el); set({where: {...S.where, [c]: to}}); }
    };
    cols[columns[0]].append(el);
  }
};

scenes.sliders = ({names, start}) => {
  heading('Görüntü ayarları');
  set({value: Object.fromEntries(names.map((n, i) => [n, start[i]]))});
  names.forEach((n, i) => {
    const shown = make('b', {text: start[i]});
    put(make('div', {className: 'row', css: 'height:60px'}, make('span', {text: n, css: 'width:120px'}),
      make('input', {id: 'slider:' + n, type: 'range', min: 0, max: 100, value: start[i], 'aria-label': n, css: 'width:520px',
        oninput: e => { shown.textContent = e.target.value; set({value: {...S.value, [n]: +e.target.value}}); }}), shown));
  });
};

// A board to draw on. Its points are told as parts of its width and height.
const board = (w, h, colour = () => '#111', width = 3) => {
  const c = make('canvas', {id: 'canvas', 'data-name': '', width: w, height: h, css: 'background:#fff;border:1px solid #777;touch-action:none'}), q = c.getContext('2d');
  let line = null;
  const ink = ({colour, points}) => {
    q.strokeStyle = colour; q.lineWidth = width; q.lineCap = 'round'; q.beginPath();
    points.forEach(([x, y], i) => i ? q.lineTo(x * w, y * h) : q.moveTo(x * w, y * h)); q.stroke();
  };
  addEventListener('keydown', e => { // undo, as every drawing program has it
    if (e.ctrlKey && e.key.toLowerCase() === 'z' && S.lines.length) { set({lines: S.lines.slice(0, -1)}); q.clearRect(0, 0, w, h); S.lines.forEach(ink); }
  });
  c.onpointerdown = e => { c.setPointerCapture(e.pointerId); line = {colour: colour(), points: [[e.offsetX / w, e.offsetY / h]]}; };
  c.onpointermove = e => {
    if (!line) return;
    line.points.push([e.offsetX / w, e.offsetY / h]);
    ink({colour: line.colour, points: line.points.slice(-2)});
  };
  c.onpointerup = () => { if (line) set({lines: [...S.lines, line]}); line = null; };
  return c;
};
const sample = (w, h, parts) => {
  const c = make('canvas', {width: w, height: h, css: 'background:#fff;border:1px solid #777'}), q = c.getContext('2d');
  for (const p of parts) { q.strokeStyle = p.colour || '#111'; q.lineWidth = 3; q.beginPath(); p.points.forEach(([x, y], i) => i ? q.lineTo(x * w, y * h) : q.moveTo(x * w, y * h)); q.stroke(); }
  return c;
};
scenes.copy = ({parts}) => {
  heading('Kopya çalışması');
  set({lines: []});
  put(make('div', {className: 'row', css: 'align-items:flex-start;gap:24px'}, make('div', {}, make('p', {text: 'Örnek'}), sample(420, 420, parts)),
    make('div', {}, make('p', {text: 'Senin çizimin'}), board(420, 420))));
};

scenes.target = ({every, size, spots}) => {
  heading('Yakala');
  set({hits: 0});
  const shown = make('b', {text: '0'}), field = make('div', {id: 'field', 'data-name': '', css: 'position:relative;height:500px;background:#fff;border:1px solid #bbb'});
  const dot = make('div', {id: 'dot', 'data-name': '', css: `position:absolute;width:${size}px;height:${size}px;border-radius:50%;background:#d6336c;cursor:pointer`});
  let n = 0, timer;
  const go = () => { const [x, y] = spots[n++ % spots.length]; dot.style.left = x + 'px'; dot.style.top = y + 'px'; clearTimeout(timer); timer = setTimeout(go, every); };
  dot.onpointerdown = () => { set({hits: S.hits + 1}); shown.textContent = S.hits; go(); };
  field.append(dot); put(make('p', {text: 'Puan: '}, shown), field); go();
};

scenes.moving = ({title, rows, settle}) => {
  heading(title);
  set({opened: ''});
  const list = make('div', {css: 'background:#fff;border:1px solid #bbb;width:560px'});
  const draw = rs => list.replaceChildren(...rs.map(r => make('div', {id: 'row:' + r, css: 'display:flex;justify-content:space-between;align-items:center;padding:10px;border-bottom:1px solid #eee'},
    make('span', {text: r}), make('button', {id: 'open:' + r, text: 'Aç', onclick: () => { draw([r]); set({opened: S.opened + r + ';'}); }}))));
  put(list); draw(rows.slice(0, 3));
  settle.forEach((order, i) => setTimeout(() => { if (!S.opened) draw(order); }, 1500 * (i + 1))); // more of it arrives, above what is there
};

scenes.order = ({what, wait, next}) => {
  heading('Sipariş özeti');
  set({orders: 0, finished: false});
  const box = make('div', {className: 'box', css: 'width:460px'}, make('p', {text: what, css: 'margin-bottom:14px'}));
  box.append(make('button', {id: 'order', text: 'Siparişi hazırla', onclick: () => {
    set({orders: S.orders + 1});
    if (S.orders > 1) return;
    const note = make('p', {text: 'Hazırlanıyor, lütfen bekle…', css: 'margin:12px 0;color:#777'});
    box.append(note);
    setTimeout(() => { note.remove(); box.append(make('p', {text: 'Hazır.', css: 'margin:12px 0'}), make('button', {id: 'next', text: next,
      onclick: e => { e.target.disabled = true; box.append(make('p', {text: 'Tamamlandı', className: 'good'})); set({finished: true}); }})); }, wait);
  }}));
  put(box);
};

scenes.calendar = ({year, month, months}) => {
  heading('Randevu');
  set({date: ''});
  let y = year, m = month;
  const field = make('input', {id: 'date', readOnly: true, value: 'Tarih seç', css: 'cursor:pointer'}), pop = make('div', {className: 'box', css: 'width:330px;margin-top:8px;display:none'});
  const draw = () => {
    const first = (new Date(y, m, 1).getDay() + 6) % 7, days = new Date(y, m + 1, 0).getDate();
    pop.replaceChildren(make('div', {className: 'row', css: 'justify-content:space-between'},
      make('button', {id: 'back', text: '‹', onclick: () => { m--; if (m < 0) { m = 11; y--; } draw(); }}), make('b', {text: months[m] + ' ' + y}),
      make('button', {id: 'fwd', text: '›', onclick: () => { m++; if (m > 11) { m = 0; y++; } draw(); }})),
    make('div', {css: 'display:grid;grid-template-columns:repeat(7,1fr);gap:3px'}, ...Array.from({length: first}, () => make('span')),
      ...Array.from({length: days}, (_, i) => make('button', {id: `day:${m + 1}-${i + 1}`, text: i + 1, css: 'padding:5px 0',
        onclick: () => { field.value = `${i + 1} ${months[m]} ${y}`; pop.style.display = 'none'; set({date: `${y}-${m + 1}-${i + 1}`}); }}))));
  };
  field.onclick = () => { draw(); pop.style.display = 'block'; };
  put(field, pop);
};

scenes.counter = ({name}) => {
  heading(name);
  set({n: 0, down: 0});
  const shown = make('b', {text: 0, css: 'font-size:40px;display:inline-block;width:120px;text-align:center'});
  const by = (d, key) => () => { set({n: S.n + d, [key]: (S[key] || 0) + 1}); shown.textContent = S.n; };
  put(make('div', {className: 'row'}, make('button', {id: 'minus', text: 'Azalt', onclick: by(-1, 'down')}), shown, make('button', {id: 'plus', text: 'Artır', onclick: by(1, 'up')})));
};

scenes.buttons = ({title, names, broken, error}) => {
  heading(title);
  set({pressed: [], done: []});
  const said = make('p', {css: 'margin-top:20px;font-size:17px'});
  put(make('div', {className: 'row', css: 'flex-wrap:wrap'}, ...names.map(n => make('button', {id: 'button:' + n, text: n, onclick: () => {
    const bad = n === broken;
    said.className = bad ? 'bad' : 'good'; said.textContent = bad ? error : n + ': tamam';
    set({pressed: [...S.pressed, n], done: bad ? S.done : [...S.done, n]});
  }}))), said);
};

scenes.options = ({title, label, names}) => {
  heading(title);
  set({chosen: '', confirmed: ''});
  const said = make('p', {className: 'good'});
  put(make('p', {text: label, css: 'margin-bottom:8px'}), make('div', {className: 'row'}, ...names.map(n => make('button', {id: 'option:' + n, text: n, onclick: e => {
    document.querySelectorAll('[data-id^="option:"]').forEach(b => { b.style.background = b === e.target ? '#cfe3ff' : '#fff'; }); set({chosen: n}); }}))),
  make('button', {id: 'confirm', text: 'Uygula', onclick: () => { said.textContent = S.chosen ? S.chosen + ' uygulandı' : 'Önce bir seçim yap'; set({confirmed: S.chosen}); }}), said);
};
