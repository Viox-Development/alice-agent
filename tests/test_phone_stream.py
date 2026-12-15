"""The phone draws a streaming reply at most once a frame: m.js's renderCur, run in node with a fake page.

Each draw runs marked and DOMPurify over the whole reply so far, so one draw per delta grew with the square of the
reply's length and fell behind on a phone."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from alice.app.server import STATIC


def _part(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i) + len(end)]


def _run(script: str, with_dm: bool = False) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node yok")
    m = (STATIC / "m.js").read_text(encoding="utf-8")
    render = _part(m, "function renderCur(c) {", "\n}\n")
    events = m[m.index("  stream_start:"):m.index("  tool_start:")]
    dm = ""
    if with_dm:
        d = (STATIC / "dm.js").read_text(encoding="utf-8")
        dm = _part(d, "const _dmRenderCur = renderCur;", "\n};\n")
    js = (
        "const frames = new Map(); let nextId = 1, draws = 0, sticks = 0, reveals = 0;"
        "global.requestAnimationFrame = (f) => { const id = nextId++; frames.set(id, f); return id; };"
        "global.cancelAnimationFrame = (id) => { frames.delete(id); };"
        "const flush = () => { const fs = [...frames.values()]; frames.clear(); fs.forEach((f) => f()); };"
        "const S = {chatBuilt: true, cur: null, busy: false};"
        "const md = (t) => { draws++; return '<p>' + t + '</p>'; };"
        "const stick = () => { sticks++; };"
        "const showTyping = () => {}; const closeSteps = () => {};"
        "const removed = [];"
        "const el = () => { const n = {innerHTML: '', classList: {remove() {}}}; n.remove = () => removed.push(n); return n; };"
        "const addNode = (n) => n;"
        "const dmRevealWords = () => { reveals++; };"
        f"{render}\n{dm}\n"
        f"const handlers = {{\n{events}}};\n"
        f"{script}"
    )
    p = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert p.returncode == 0, p.stderr[-800:]
    return json.loads(p.stdout)


def test_deltas_of_one_frame_share_one_draw_and_the_first_words_show_at_once():
    out = _run(
        "handlers.delta({text: 'Hel'});"
        "const first = {draws, html: S.cur.el.innerHTML};"
        "for (const w of ['lo', ' wor', 'ld', '!']) handlers.delta({text: w});"
        "const before = draws; flush();"
        "process.stdout.write(JSON.stringify({first, before, after: draws, html: S.cur.el.innerHTML, sticks}));"
    )
    assert out["first"] == {"draws": 1, "html": "<p>Hel</p>"}
    assert out["before"] == 1 and out["after"] == 2 and out["html"] == "<p>Hello world!</p>" and out["sticks"] == 2


def test_stream_end_draws_the_final_text_and_drops_the_pending_frame():
    out = _run(
        "handlers.delta({text: 'a'}); handlers.delta({text: 'b'}); const c = S.cur;"
        "handlers.stream_end({text: 'ab final'}); const atEnd = draws; flush();"
        "process.stdout.write(JSON.stringify({atEnd, after: draws, html: c.el.innerHTML, cur: S.cur}));"
    )
    assert out == {"atEnd": 2, "after": 2, "html": "<p>ab final</p>", "cur": None}


def test_stream_reset_removes_the_reply_and_its_pending_frame():
    out = _run(
        "handlers.delta({text: 'a'}); handlers.delta({text: 'b'}); handlers.stream_reset(); flush();"
        "process.stdout.write(JSON.stringify({draws, removed: removed.length, cur: S.cur}));"
    )
    assert out == {"draws": 1, "removed": 1, "cur": None}


def test_phone_skin_fades_new_words_in_after_each_draw():
    out = _run(
        "handlers.delta({text: 'a'}); handlers.delta({text: 'b'}); handlers.delta({text: 'c'}); flush();"
        "process.stdout.write(JSON.stringify({draws, reveals, born: S.cur.born instanceof Map}));",
        with_dm=True,
    )
    assert out == {"draws": 2, "reveals": 2, "born": True}
