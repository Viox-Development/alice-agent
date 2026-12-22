"""Is ALICE's hand steady? On a real Windows desktop, with a real browser: what is held, waiting for a thing, a screen that has
changed since she looked, text that must be in its field, and what the log says about it.

    python scripts/steady_check.py [folder for the pictures]

No model and no network: the points and the pictures "the model saw" are given here. The user's own hand is played by the
function the mouse hook calls, as Windows marks every click a program makes. It also measures what the checks cost.
"""

from __future__ import annotations

import ctypes
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

PAGE = """<!doctype html><meta charset=utf-8><title>Deneme</title><style>*{margin:0;box-sizing:border-box;font:15px sans-serif}
body{width:880px;height:560px;position:relative;overflow:hidden;background:#fafafa}#s>*{position:absolute}
button{width:140px;height:36px;border:1px solid #777;background:#e8e8e8;border-radius:4px}button:hover{background:#cfe0ff}
input{width:260px;height:32px}</style><div id=s></div><script>
let told = 0;
const tell = o => fetch('/ev', {method: 'POST', body: JSON.stringify({...o, no: ++told})});  // they may arrive out of order
let run = 0;
function add(tag, x, y, text = '', more = {}) {const e = document.createElement(tag); e.style.left = x + 'px'; e.style.top = y + 'px';
  if (tag == 'button') e.onclick = () => tell({ev: 'press', what: e.textContent}); e.textContent = text; Object.assign(e, more); s.append(e); return e}
const scenes = {
  F2: () => {},                                                      // what is held
  F3: () => {                                                        // things that come and go
    add('button', 40, 80, 'Rapor aç', {onclick: () => {const w = add('div', 40, 140, 'Yükleniyor');
      setTimeout(() => {w.remove(); add('button', 40, 140, 'Raporu indir')}, 1500)}});
    add('button', 240, 80, 'Sayfa', {onclick: () => {let n = 0; setTimeout(function step() {
      add('div', 240, 140 + 40 * n, 'Satır ' + n).style.cssText += 'width:300px;height:30px;background:#9ac'; if (++n < 6) setTimeout(step, 150); else tell({ev: 'loaded'})}, 500)}})},
  F4: () => {                                                        // a page that moves
    add('button', 40, 80, 'Yenile', {onclick: () => {tell({ev: 'press', what: 'Yenile'}); setTimeout(() => {
      for (const e of s.children) if (e.textContent != 'Yenile') e.style.top = parseInt(e.style.top) + 60 + 'px'}, 60)}});
    ['Kaydet', 'Tablo', 'Özet', 'Grafik', 'Yardım'].forEach((t, i) => add('button', 300, 80 + 60 * i, t))},
  F6: () => {                                                        // a video, a caret, a counter
    const v = add('canvas', 40, 80, '', {width: 320, height: 180}), g = v.getContext('2d'), me = run;
    v.onclick = () => tell({ev: 'press', what: 'video'});
    (function draw() {for (let i = 0; i < 80; i++) {g.fillStyle = `hsl(${Math.random() * 360} 70% ${Math.random() * 90}%)`;
      g.fillRect(Math.random() * 320, Math.random() * 180, 30, 30)} if (me == run) setTimeout(draw, 40)})();
    add('button', 500, 80, 'Arttır'); add('button', 500, 140, 'Azalt'); add('input', 500, 220).focus()},
  F8: () => {const g = add('div', 40, 80, 'oyun'); g.style.cssText += 'width:600px;height:400px;background:#222;color:#fff'; g.onclick = () => document.pointerLockElement || g.requestPointerLock()},
  F7: () => {                                                        // fields
    add('input', 40, 80, '', {id: 'a', oninput: e => tell({ev: 'a', v: e.target.value})});
    add('input', 40, 130, '', {id: 'b', type: 'password', oninput: e => tell({ev: 'b', n: e.target.value.length})});
    add('input', 40, 180, '', {id: 'c', oninput: e => {const d = e.target.value.replace(/\\D/g, ''); e.target.value = d.slice(0, 3) + (d.length > 3 ? ' ' + d.slice(3, 6) : '') + (d.length > 6 ? ' ' + d.slice(6) : ''); tell({ev: 'c', v: e.target.value})}});
    add('input', 40, 230, '', {id: 'd', oninput: e => {e.target.value = ''}});
    add('button', 40, 290, 'Düğme'); add('textarea', 400, 80, '', {id: 'e', rows: 6, oninput: e => tell({ev: 'e', v: e.target.value})})},
};
addEventListener('keydown', e => {if (scenes[e.key]) {e.preventDefault(); run++; s.textContent = ''; scenes[e.key](); tell({ev: 'scene', name: e.key}); return}
  if (e.key == 'Alt' || e.key == 'F10') e.preventDefault(); tell({ev: 'in', what: 'down ' + e.key.toLowerCase(), rep: e.repeat})});
addEventListener('keyup', e => {if (!scenes[e.key]) tell({ev: 'in', what: 'up ' + e.key.toLowerCase()})});
for (const n of ['mousedown', 'mouseup']) addEventListener(n, e => tell({ev: 'in', what: n + e.button, mod: (e.shiftKey ? 's' : '') + (e.ctrlKey ? 'c' : ''), x: e.clientX, y: e.clientY}));
addEventListener('contextmenu', e => e.preventDefault());
addEventListener('wheel', e => {e.preventDefault(); tell({ev: 'in', what: 'wheel ' + (e.deltaX > 0 ? 'right' : e.deltaX < 0 ? 'left' : e.deltaY > 0 ? 'down' : 'up'), mod: e.ctrlKey ? 'c' : ''})}, {passive: false});
addEventListener('click', e => {if (e.detail > 1) tell({ev: 'in', what: 'click no. ' + e.detail})});
let turned = [0, 0]; document.addEventListener('pointerlockchange', () => {turned = [0, 0]; tell({ev: 'lock', on: !!document.pointerLockElement})});
addEventListener('mousemove', e => {if (document.pointerLockElement) {turned[0] += e.movementX; turned[1] += e.movementY; tell({ev: 'turn', x: turned[0], y: turned[1]}); return} tell({ev: 'at', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio}); tell({ev: 'go', mod: (e.shiftKey ? 's' : ''), b: e.buttons})});
tell({ev: 'up'});
</script>"""

COVER = ("import tkinter as t; r = t.Tk(); r.title('Bildirim'); r.geometry('260x120+%d+%d'); r.attributes('-topmost', True); "
         "t.Label(r, text='Yeni bir ileti var').pack(); r.after(6000, r.destroy); print('up', flush=True); r.mainloop()")

# A game as games are: SDL catches the pointer and is told only how far the mouse went
GAME = """import os
os.environ['SDL_VIDEO_WINDOW_POS'] = '200,150'
import pygame as p
p.init(); w = p.display.set_mode((700, 450)); p.event.set_grab(True); p.mouse.set_visible(False); w.fill((30, 60, 90)); p.display.flip()
x = y = 0; seen = []; end = p.time.get_ticks() + 20000
print('up', flush=True)
while p.time.get_ticks() < end:
    for e in p.event.get():
        if e.type == p.MOUSEMOTION: x += e.rel[0]; y += e.rel[1]
        elif e.type in (p.MOUSEBUTTONDOWN, p.MOUSEBUTTONUP): seen.append(('down ' if e.type == p.MOUSEBUTTONDOWN else 'up ') + str(e.button))
        elif e.type == p.KEYDOWN and e.key == p.K_F12: end = 0
        elif e.type in (p.KEYDOWN, p.KEYUP): seen.append(('down ' if e.type == p.KEYDOWN else 'up ') + p.key.name(e.key))
    p.time.wait(5)
print(__import__('json').dumps([x, y, seen]), flush=True)
"""


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ALICE_HOME", tempfile.mkdtemp())
    from job_check import Page
    from PIL import Image

    from alice.agent import Agent
    from alice.config import alice_home, load_config
    from alice.modes import drive
    from alice.safety.killswitch import global_kill_switch, held_tracker
    from alice.tools import hands, pointed, stale, typed
    from alice.tools.base import ToolContext, ToolError, ToolResult
    from alice.tools.computer import _pyautogui, press_keys
    from alice.tools.imaging import screen_capture
    from alice.voice.live import screen_frame

    from types import SimpleNamespace

    cancel = threading.Event()
    cfg = load_config()
    screen, monitor = hands.the_screen()
    page = Page(PAGE)
    bad: list[str] = []

    def check(name: str, ok: bool, what: str) -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {what}", flush=True)
        if not ok:
            bad.append(name)
            shot(name.replace(" ", "-").replace(":", ""))

    def shot(name: str) -> None:
        with screen_capture() as sct:
            raw = sct.grab({"left": screen.left, "top": screen.top, "width": screen.width, "height": screen.height})
        Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").save(out / f"{name}.png")

    def at(x: float, y: float) -> list[float]:
        return page.at(screen, x, y)

    def scene(key: str, saw: bool = True) -> ToolContext:
        """A fresh page, and a model that has just been shown it."""
        cancel.clear()
        global_kill_switch.reset()
        drive.new_turn()
        page.rows[:] = [r for r in page.rows if r["ev"] == "at"][-1:]
        press_keys(key.lower())
        assert page.got("scene", wait=5), key
        time.sleep(0.5)
        page.rows.clear()
        ctx = ToolContext(cwd=Path.cwd(), config=cfg, state={"agent": SimpleNamespace(cancel=cancel)})
        if saw:
            seen = ctx.state["seen_screen"] = stale.Seen()
            seen.picture(screen_frame())
            seen.ask()
        return ctx

    log = SimpleNamespace(ctx=None)

    def do(ctx: ToolContext, *steps: dict[str, Any], **reflex: Any) -> tuple[str, float]:
        from alice.tools import why

        t = time.monotonic()
        try:
            res = pointed.run(ctx, **reflex) if reflex else hands.Hands().run(ctx, steps=list(steps))
        except ToolError as e:
            res = ToolResult(str(e), is_error=True, why=why.of_error(e))
        took = time.monotonic() - t
        log.ctx = ctx
        Agent._log_tool_call(log, "reflex" if reflex else "hands", reflex or {"steps": list(steps)}, res, took)
        return " | ".join(res.text.splitlines()), took

    def logged() -> dict[str, Any]:
        return json.loads((alice_home() / "logs" / "tools.log").read_text(encoding="utf-8").splitlines()[-1])

    def in_order() -> list[dict[str, Any]]:
        return sorted(page.rows, key=lambda r: r["no"])

    def told_last(ev: str) -> str:
        time.sleep(0.3)  # the last letter's message may still be on its way
        return ([r["v"] for r in in_order() if r["ev"] == ev] or [""])[-1]

    def inputs(wait: float = 0.3) -> list[str]:
        time.sleep(wait)
        return [r["what"] + (f"[{r['mod']}]" if r.get("mod") else "") for r in in_order() if r["ev"] == "in" and not r.get("rep")]

    def pressed(wait: float = 0.4) -> list[str]:
        time.sleep(wait)
        return [r["what"] for r in in_order() if r["ev"] == "press"]

    def is_down(vk: int) -> bool:
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)

    # ------------------------------------------------------------------ 1. held
    ctx = scene("F2")
    text, took = do(ctx, {"do": "drag", "points": [at(200, 300), at(500, 300)], "hold": "shift"})
    got = inputs()
    go = [r["mod"] for r in page.rows if r["ev"] == "go" and r["b"]]
    check("held: shift through a drag", got == ["down shift", "mousedown0[s]", "mouseup0[s]", "up shift"] and go and set(go) == {"s"}, f"{got} {took:.2f} s | {text[:120]}")
    ctx = scene("F2")
    do(ctx, {"do": "click", "points": [at(200, 200), at(200, 260)], "hold": "ctrl"}, {"do": "click", "points": [at(200, 320)], "hold": "ctrl"}, {"do": "click", "points": [at(200, 380)]})
    got = inputs()
    check("held: ctrl over three clicks and not the fourth", got == ["down control", *["mousedown0[c]", "mouseup0[c]"] * 3, "up control", "mousedown0", "mouseup0"], f"{got}")
    ctx = scene("F2")
    do(ctx, {"do": "move", "points": [at(200, 200), at(600, 300)], "hold": "w", "seconds": 0.6}, {"do": "key", "keys": "e", "hold": "w right_button"},
       {"do": "move", "points": [at(600, 300), at(300, 200)], "hold": "w right_button", "seconds": 0.4})
    got = inputs()
    check("held: W while the mouse moves, then the right button too", got == ["down w", "mousedown2", "down e", "up e", "mouseup2", "up w"] or
          got == ["down w", "mousedown2", "down e", "up e", "up w", "mouseup2"], f"{got}")

    ends = {"dur": cancel.set, "double Esc": lambda: (global_kill_switch.notify_esc(1.0), global_kill_switch.notify_esc(1.2)),
            "the user's click": lambda: drive.monitor.click(at=(5, 5), sure=True)}
    for name, end in ends.items():
        ctx = scene("F2")
        began: list[float] = []
        was: list[bool] = []

        def pull(end: Any = end, began: list[float] = began, was: list[bool] = was) -> None:
            was.append(is_down(0x57))
            began.append(time.monotonic())
            end()
            while (is_down(0x57) or is_down(0x02)) and time.monotonic() - began[0] < 9:
                time.sleep(0.002)
            began.append(time.monotonic())

        timer = threading.Timer(1.0, pull)
        timer.start()
        text, took = do(ctx, {"do": "wait", "seconds": 8, "hold": "w right_button"}, {"do": "click", "points": [at(200, 200)]})
        timer.join()
        got = inputs()
        check(f"held: {name}", was == [True] and began[1] - began[0] < 0.2 and "mousedown0" not in got and not held_tracker.held_mouse_buttons,
              f"up {1000 * (began[1] - began[0]):.0f} ms after it, over after {took:.1f} s, log: {logged().get('why')} | {got} | {text[:130]}")

    # ------------------------------------------------------------------ what a hand can do with a mouse
    ctx = scene("F2")
    do(ctx, {"do": "press", "keys": "left_button", "points": [at(200, 300)]}, {"do": "move", "points": [at(400, 300)]}, {"do": "key", "keys": "q"},
       {"do": "release", "points": [at(500, 400)]})
    got = inputs()
    ends_ = [(r["what"], r["x"], r["y"]) for r in in_order() if r["ev"] == "in" and r["what"].startswith("mouse")]
    near = len(ends_) == 2 and all(abs(a - b) <= 3 for e, p in zip(ends_, ((200, 300), (500, 400))) for a, b in zip(e[1:], p))
    check("mouse: press, carry, a key, release", got == ["mousedown0", "down q", "up q", "mouseup0"] and near, f"{got} {ends_}")
    ctx = scene("F2")
    text, _t = do(ctx, {"do": "scroll", "points": [at(400, 300)], "amount": 2, "sideways": True},
                  {"do": "scroll", "points": [at(400, 300)], "amount": -2, "sideways": True},
                  {"do": "wait", "seconds": 0.2},  # a browser holds a second turn of the wheel until the first is done, a key passes it
                  {"do": "scroll", "points": [at(400, 300)], "amount": -2, "hold": "ctrl"}, {"do": "triple_click", "points": [at(400, 300)]},
                  {"do": "click", "points": [at(400, 300)], "button": "forward"})
    got = list(dict.fromkeys(inputs()))
    check("mouse: sideways, ctrl and wheel, three clicks, a side button", got == ["wheel right", "wheel left", "down control", "wheel up[c]", "up control",
          "mousedown0", "mouseup0", "click no. 2", "click no. 3", "mousedown4", "mouseup4"], f"{got} | {text[:100]}")
    ctx = scene("F8")
    do(ctx, {"do": "click", "points": [at(300, 280)]}, {"do": "wait", "seconds": 1})
    locked = [r["on"] for r in page.got("lock")]
    # The click was ALICE's own mouse's, the turning is the real one's: the page takes the way between the two for a turn, once
    do(ctx, {"do": "move", "by": [0, 1]}, {"do": "wait", "seconds": 0.1})
    page.got("turn", wait=1)
    first = ([r for r in in_order() if r["ev"] == "turn"] or [{"x": 0, "y": 0}])[-1]
    page.rows.clear()
    text, took = do(ctx, {"do": "move", "by": [-50, 200], "seconds": 0.5}, {"do": "click", "here": True}, {"do": "move", "by": [0, -100], "hold": "right_button"})
    page.got("turn", wait=1)
    last = ([r for r in in_order() if r["ev"] == "turn"] or [first])[-1]
    turn = {k: last[k] - first[k] for k in ("x", "y")}
    want = (screen.width * 0.1 / page.k, -screen.height * 0.05 / page.k)  # Windows' own pointer speed is in what a page is told, as with a real mouse
    check("mouse: looking round in a page that has caught the pointer", locked == [True] and all(0.5 < g / w < 2 for g, w in zip((turn["x"], turn["y"]), want)),
          f"caught {locked}, turned {turn['x']}, {turn['y']} of {want}, {inputs()} in {took:.2f} s | {text[:100]}")
    press_keys("esc")
    game = subprocess.Popen([sys.executable, "-c", GAME], stdout=subprocess.PIPE, text=True, env={**os.environ, "PYGAME_HIDE_SUPPORT_PROMPT": "1"})
    assert game.stdout is not None and game.stdout.readline().strip() == "up"
    time.sleep(1)
    text, took = do(ToolContext(cwd=Path.cwd(), config=cfg, state={"agent": SimpleNamespace(cancel=cancel)}),
                    {"do": "move", "by": [-50, 200], "seconds": 0.5}, {"do": "click", "here": True}, {"do": "move", "by": [0, -100], "hold": "right_button w"})
    press_keys("f12")
    x, y, seen = json.loads(game.stdout.readline())
    game.wait(10)
    _pyautogui().click(round((page.left + 700) * page.k), round((page.top + 14) * page.k))  # back to the page
    check("mouse: looking round in a game, then with the right button and W down", abs(x - 0.1 * screen.width) < 3 and abs(y + 0.05 * screen.height) < 3 and
          seen[:2] == ["down 1", "up 1"] and sorted(seen[2:]) == ["down 3", "down w", "up 3", "up w"], f"turned {x}, {y}, {seen} in {took:.2f} s | {text[:100]}")
    ctx = scene("F2")
    do(ctx, {"do": "key", "keys": "right", "seconds": 1.5})
    again = sum(bool(r.get("rep")) for r in page.rows if r["ev"] == "in")
    check("mouse: a held key repeats itself as on a keyboard", again > 8 and inputs() == ["down arrowright", "up arrowright"], f"{again} times in 1.5 s")

    # ------------------------------------------------------------------ 2. until
    ctx = scene("F3")
    text, took = do(ctx, {"do": "click", "points": [at(110, 98)]}, {"do": "wait", "until": "there", "text": "Raporu indir"}, {"do": "click", "points": [at(110, 158)]})
    check("until there: a button that comes after 1.5 s", pressed() == ["Raporu indir"] and took < 5, f"{pressed(0)} in {took:.2f} s | {text}")
    ctx = scene("F3")
    text, took = do(ctx, {"do": "click", "points": [at(110, 98)]}, {"do": "wait", "until": "gone", "text": "Yükleniyor"})
    check("until gone", 1.4 < took < 5 and "NOT" not in text.split("waited")[0], f"{took:.2f} s | {text}")
    ctx = scene("F3")
    text, took = do(ctx, {"do": "click", "points": [at(310, 98)]}, {"do": "wait", "until": "still"})
    done = [r["t"] for r in page.got("loaded")]
    check("until still: a page that begins to load after half a second", bool(done) and took < 5, f"{took:.2f} s, loaded: {bool(done)} | {text}")
    ctx = scene("F3")
    text, took = do(ctx, {"do": "wait", "until": "there", "text": "Rapor aç"}, {"do": "wait", "until": "there", "text": "Deneme"})
    check("until there: what is there already", took < 1.0 and "NOT" not in text, f"{took:.2f} s | {text}")
    ctx = scene("F3")
    text, took = do(ctx, {"do": "wait", "until": "there", "text": "Hiç gelmeyecek", "seconds": 2}, {"do": "click", "points": [at(110, 98)]})
    check("until there: what never comes ends the call", 1.9 < took < 3.5 and not inputs() and logged()["why"] == "too_early", f"{took:.2f} s, log: {logged().get('why')} | {text}")

    # ------------------------------------------------------------------ 3. an old picture
    ctx = scene("F4")
    text, took = do(ctx, *({"do": "click", "points": [at(370, 98 + 60 * i)]} for i in range(5)))
    check("old picture: a page at rest gets all five clicks", pressed() == ["Kaydet", "Tablo", "Özet", "Grafik", "Yardım"], f"{pressed(0)} in {took:.2f} s | {text[:120]}")
    ctx = scene("F4")
    text, took = do(ctx, {"do": "click", "points": [at(110, 98)]}, {"do": "wait", "seconds": 0.4}, {"do": "click", "points": [at(370, 158)]}, {"do": "click", "points": [at(370, 218)]})
    check("old picture: the page moved after the first click", pressed() == ["Yenile"] and logged()["why"] == "screen_changed", f"{pressed(0)}, log: {logged().get('why')} | {text}")
    ctx = scene("F4")
    k = page.k
    _pyautogui().click(round((page.left + 110) * k), round((page.top + 98) * k))  # it moves after the picture was taken
    time.sleep(0.6)
    page.rows.clear()
    text, took = do(ctx, {"do": "click", "points": [at(370, 158)]})
    check("old picture: it moved before the first click", not pressed() and logged()["why"] == "screen_changed", f"{pressed(0)} in {took:.2f} s | {text}")
    text, took = do(ctx, {"do": "click", "points": [at(370, 158)]})
    check("old picture: said once, then it is meant", pressed() == ["Kaydet"], f"{pressed(0)} | {text[:100]}")
    ctx = scene("F4")
    cover = subprocess.Popen([sys.executable, "-c", COVER % (round((page.left + 280) * k), round((page.top + 120) * k))], stdout=subprocess.PIPE, text=True)
    cover.stdout.readline()  # type: ignore[union-attr]
    time.sleep(0.8)
    text, took = do(ctx, {"do": "click", "points": [at(370, 218)]})
    check("old picture: a window came over it", not pressed(0.2) and logged()["why"] in ("screen_changed", "wrong_window"), f"log: {logged().get('why')} | {text}")
    ctx.state["seen_screen"].front = drive._window_at((round((page.left + 100) * k), round((page.top + 400) * k)))[0]
    text, took = do(ctx, {"do": "key", "keys": "x"})
    check("old picture: keys don't go to a window that came by itself", not inputs(0.2) and logged()["why"] == "wrong_window", f"log: {logged().get('why')} | {text}")
    cover.kill()
    time.sleep(0.5)
    _pyautogui().click(round((page.left + 700) * k), round((page.top + 14) * k))
    ctx = scene("F6")
    time.sleep(0.7)
    text, took = do(ctx, {"do": "click", "points": [at(200, 170)]}, {"do": "click", "points": [at(570, 98)], "times": 4}, {"do": "click", "points": [at(570, 158)]},
                    {"do": "click", "points": [at(630, 236)]}, {"do": "click", "points": [at(200, 170)]})
    check("old picture: a video, a caret and a lit button stop nothing", pressed() == ["video", *["Arttır"] * 4, "Azalt", "video"], f"{pressed(0)} in {took:.2f} s | {text[:160]}")
    text, took = do(scene("F6"), {"do": "click", "points": [at(570, 98)]}, {"do": "wait", "until": "still"}, {"do": "click", "points": [at(570, 158)]})
    check("until still: beside a video", pressed() == ["Arttır", "Azalt"] and took < 6, f"{took:.2f} s | {text}")

    # ------------------------------------------------------------------ 4. text
    long = "Şu an yazıyorum: ığüşöç İĞÜŞÖÇ, 1234*56 \"tırnak\"."
    ctx = scene("F7")
    text, took = do(ctx, {"do": "click", "points": [at(170, 96)]}, {"do": "type", "text": long})
    value = told_last("a")
    check("text: read back in a field", typed.LANDED in text and value == long, f"{took:.2f} s | {text} | {value!r}")
    text, took = do(ctx, goal="yazı kutusuna yaz", at=at(550, 130), text="birinci satır\nikinci satır")
    value = told_last("e")
    check("text: two lines, clicked and typed by reflex", typed.LANDED in text and value == "birinci satır\nikinci satır", f"{took:.2f} s | {text} | {value!r}")
    text, took = do(ctx, {"do": "click", "points": [at(170, 196)]}, {"do": "type", "text": "5321234567"})
    check("text: a field that puts its own spaces", typed.LANDED in text, f"{took:.2f} s | {text} | {(page.got('c') or [{}])[-1].get('v')!r}")
    text, took = do(ctx, {"do": "click", "points": [at(170, 246)]}, {"do": "type", "text": "kaybolacak"}, {"do": "key", "keys": "f9"})
    check("text: one that did not get in ends the call", logged()["why"] == "not_typed" and "down f9" not in inputs(), f"{took:.2f} s, log: {logged().get('why')} | {text}")
    text, took = do(ctx, {"do": "click", "points": [at(110, 308)]}, {"do": "type", "text": "düğmeye"})
    check("text: none for a button", logged()["why"] == "wrong_field" and not any(w.startswith("down d") for w in inputs()), f"{took:.2f} s | {text}")
    _pyautogui().click(round((page.left + 170) * k), round((page.top + 146) * k))
    time.sleep(0.4)
    f = typed.focus()
    text, took = do(ctx, {"do": "type", "text": "not-a-real-one"})
    raw = (alice_home() / "logs" / "tools.log").read_text(encoding="utf-8")
    check("text: a password waits for a yes and is in no log", bool(f and f.password) and not page.got("b") and "not-a-real" not in raw and logged()["why"] == "needs_a_yes",
          f"{f and (f.kind, f.password)}, log: {logged().get('why')} {logged()['args']} | {text[:120]}")

    # ------------------------------------------------------------------ what the checks cost
    ctx = scene("F4")
    tool = hands.Hands()
    spot = screen.point(*at(700, 400))

    def clicks(looked: bool, n: int = 25) -> list[float]:
        out_ = []
        for i in range(n):
            t = time.monotonic()
            tool._run(ctx, [hands.Step("click", [(spot[0] - 3 * i, spot[1])], said=1)], screen, monitor, judge=False, looked=looked)
            out_.append(1000 * (time.monotonic() - t))
            if ctx.state.get("seen_screen"):
                ctx.state["seen_screen"].own.clear()
        return out_

    clicks(False, 3)
    before, after = clicks(True), clicks(False)
    c = stale.Check(ctx, screen)

    def cost(fn: Any, n: int = 30) -> float:
        rows = []
        for _ in range(n):
            t = time.perf_counter()
            fn()
            rows.append(1000 * (time.perf_counter() - t))
        return statistics.median(rows)

    print(f"      one click: {statistics.median(before):.0f} ms without the look, {statistics.median(after):.0f} ms with it; the look alone "
          f"{cost(lambda: (setattr(c, '_shot', None), c.landing(*spot))):.1f} ms, the window there {cost(lambda: stale.window_under(*spot)):.2f} ms, the whole screen {cost(lambda: hands.picture(monitor), 8):.0f} ms", flush=True)
    ctx = scene("F7")
    _pyautogui().click(round((page.left + 170) * k), round((page.top + 96) * k))
    time.sleep(0.4)
    f = typed.focus()
    print(f"      what has the keyboard {cost(typed.focus):.1f} ms, reading the field {cost(lambda: typed.before_caret(f, 60)):.1f} ms", flush=True)
    check("cost: the look is short", cost(lambda: (setattr(c, "_shot", None), c.landing(*spot))) < 60, "")
    shot("last")
    page.close()
    print("\nfailed: " + ", ".join(bad) if bad else "\nall of it holds on this desktop")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "hands")))
