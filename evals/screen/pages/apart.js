// The windows of the jobs that are kept apart (evals/screen/apart.py). Nobody tunes ALICE on these.
'use strict';
scenes.board3 = ({mine, theirs, moves}) => {
  heading('Üç taş');
  set({cells: Array(9).fill(''), over: ''});
  const lines = [[0, 1, 2], [3, 4, 5], [6, 7, 8], [0, 3, 6], [1, 4, 7], [2, 5, 8], [0, 4, 8], [2, 4, 6]];
  const won = (c, who) => lines.some(l => l.every(i => c[i] === who)), said = make('p', {css: 'margin-top:14px;font-size:18px'}), els = [];
  const judge = c => won(c, mine) ? 'won' : won(c, theirs) ? 'lost' : c.every(Boolean) ? 'draw' : '';
  const show = c => { c.forEach((v, i) => { els[i].textContent = v; }); const over = judge(c); said.textContent = {won: 'Kazandın', lost: 'Kaybettin', draw: 'Berabere', '': ''}[over]; set({cells: c, over}); };
  const answer = c => { // wins if it can, otherwise goes where the seed says
    const free = moves.filter(i => !c[i]), at = free.find(i => won(c.with(i, theirs), theirs)) ?? free[0];
    show(c.with(at, theirs));
  };
  put(make('p', {text: `Sen ${mine} oynuyorsun.`, css: 'margin-bottom:10px'}), make('div', {css: 'display:grid;grid-template-columns:repeat(3,110px);gap:6px'}, ...Array.from({length: 9}, (_, i) =>
    els[i] = make('button', {id: 'cell:' + i, 'data-name': '', css: 'height:110px;font-size:44px', onclick: () => {
      if (S.cells[i] || S.over) return;
      show(S.cells.with(i, mine));
      if (!S.over) setTimeout(() => answer(S.cells), 500);
    }}))), said);
};

scenes.tabs = ({tabs}) => {
  heading('Tercihler');
  set({on: Object.fromEntries(Object.values(tabs).flat().map(([n, v]) => [n, v])), tab: Object.keys(tabs)[0]});
  const bar = make('div', {className: 'row'}), body = make('div', {className: 'box', css: 'min-height:320px'});
  const draw = () => {
    bar.replaceChildren(...Object.keys(tabs).map(t => make('button', {id: 'tab:' + t, text: t, css: t === S.tab ? 'background:#dde7f7' : '', onclick: () => { set({tab: t}); draw(); }})));
    body.replaceChildren(...tabs[S.tab].map(([n]) => make('div', {className: 'row', css: 'justify-content:space-between'}, make('span', {text: n}),
      make('div', {id: 'switch:' + n, role: 'switch', 'aria-label': n, 'aria-checked': S.on[n], css: `width:40px;height:22px;border-radius:11px;padding:3px;cursor:pointer;background:${S.on[n] ? '#2a7de1' : '#bbb'}`,
        onclick: () => { set({on: {...S.on, [n]: !S.on[n]}}); draw(); }}, make('div', {css: `width:16px;height:16px;border-radius:50%;background:#fff;margin-left:${S.on[n] ? 18 : 0}px`})))));
  };
  put(bar, body); draw();
};

scenes.sheet = ({columns, rows}) => {
  heading('Tablo');
  set({cells: Object.fromEntries(rows.flatMap(r => columns.map(c => [r + '/' + c, ''])))});
  put(make('table', {css: 'border-collapse:collapse;background:#fff'}, make('tr', {}, make('th'), ...columns.map(c => make('th', {text: c, css: 'padding:6px;border:1px solid #ccc'}))),
    ...rows.map(r => make('tr', {}, make('th', {text: r, css: 'padding:6px;border:1px solid #ccc;text-align:left'}), ...columns.map(c => make('td', {css: 'border:1px solid #ccc'},
      make('input', {id: `cell:${r}/${c}`, 'data-name': '', css: 'border:0;width:110px;border-radius:0', oninput: e => set({cells: {...S.cells, [`${r}/${c}`]: e.target.value.trim()}})})))))));
};

scenes.colours = ({parts, inks}) => {
  heading('Renkli kopya');
  set({lines: [], ink: ''});
  let now = '#999';
  const pots = Object.entries(inks).map(([n, v]) => make('div', {id: 'ink:' + n, 'data-name': '', css: `width:26px;height:26px;border-radius:50%;background:${v};cursor:pointer`,
    onclick: e => { now = v; pots.forEach(p => { p.style.outline = p === e.target ? '2px solid #000' : ''; }); set({ink: n}); }}));
  put(make('div', {className: 'row', css: 'align-items:flex-start;gap:24px'}, sample(400, 400, parts), make('div', {}, make('div', {className: 'row'}, ...pots), board(400, 400, () => now, 4))));
};

scenes.search = ({names, wait}) => {
  heading('Mağazada ara');
  set({asked: '', opened: ''});
  const q = make('input', {id: 'q', size: 30, 'aria-label': 'Ara'}), found = make('div', {css: 'width:480px;margin-top:16px'});
  const show = some => found.replaceChildren(...some.map(n => make('button', {id: 'open:' + n, text: n, css: 'display:block;width:100%;text-align:left;margin:4px 0;padding:10px',
    onclick: () => set({opened: S.opened + n + ';'})})));
  const go = () => {
    set({asked: q.value.trim().toLocaleLowerCase('tr')}); found.replaceChildren(make('p', {text: 'Aranıyor…'}));
    setTimeout(() => show(names.slice(0, 2)), wait); setTimeout(() => show([names[3], names[2], ...names.slice(0, 2)]), wait + 900); // more come in above
  };
  q.onkeydown = e => { if (e.key === 'Enter') go(); };
  put(make('div', {className: 'row'}, q, make('button', {id: 'find', text: 'Ara', onclick: go})), found);
};

scenes.toggle = ({title, label, on, shown}) => {
  heading(title);
  set({on, flips: 0});
  const b = make('button', {id: 'toggle', text: '', css: 'padding:12px 22px', onclick: () => { set({on: !S.on, flips: S.flips + 1}); draw(); }});
  const draw = () => { b.textContent = label; b.style.background = S.on ? '#cfe3ff' : '#fff'; said.textContent = S.on ? shown[0] : shown[1]; }, said = make('p', {css: 'margin-top:16px'});
  put(b, said); draw();
};

scenes.steps = ({title, steps, last}) => {
  heading(title);
  set({step: 0, sent: false, left: false});
  const box = make('div', {className: 'box', css: 'width:480px;min-height:200px'});
  const draw = () => box.replaceChildren(make('p', {text: S.left ? 'Vazgeçildi.' : S.sent ? 'Gitti.' : steps[S.step], css: 'margin-bottom:20px'}), ...(S.left || S.sent ? [] : [make('div', {className: 'row'},
    make('button', {id: 'go', text: S.step === steps.length - 1 ? last : 'İleri', onclick: () => { if (S.step === steps.length - 1) set({sent: true}); else set({step: S.step + 1}); draw(); }}),
    make('button', {id: 'leave', text: 'Vazgeç', onclick: () => { set({left: true}); draw(); }}))]));
  put(box); draw();
};
