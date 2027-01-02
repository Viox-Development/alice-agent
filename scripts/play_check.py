"""Does ALICE play in time? On a real Windows desktop, with a real browser: a piano by its keys and by the mouse, two hands,
a fast run, a rhythm game, a reaction test, and "dur" and the user's own hand in the middle of a tune.

    python scripts/play_check.py [folder for the pictures]

No model and no network: the calls are what a model would write. The page tells what reached it and when, by the browser's own clock.
The machines of GitHub have no speakers, so what is heard is not tried here (tests/test_play.py does that with sounds made there).
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tests.temp_folders import script_folder  # noqa: E402

# A piano of two octaves, C4 to B5: white keys 60 wide from x = 20, black ones between them. Letters as web pianos have them.
PAGE = """<!doctype html><meta charset=utf-8><title>Piyano</title><style>*{margin:0;box-sizing:border-box;font:15px sans-serif;user-select:none}
body{width:880px;height:560px;position:relative;overflow:hidden;background:#23252b}#s>*{position:absolute}
.w{width:59px;height:230px;top:260px;background:#f4f2ec;border-radius:0 0 6px 6px;display:flex;align-items:end;justify-content:center;padding-bottom:10px;color:#777}
.b{width:36px;height:140px;top:260px;background:#111;border-radius:0 0 5px 5px;z-index:1;display:flex;align-items:end;justify-content:center;padding-bottom:8px;color:#aaa}
.on{background:#ff9d3c!important}h1{color:#e8e6df;font-size:22px;left:20px;top:24px}
.lane{width:80px;height:470px;top:20px;background:#15161a}.hit{width:80px;height:6px;background:#777;top:430px}
.n{width:60px;background:#48c774;border-radius:6px}</style><div id=s></div><script>
let told = 0, run = 0; const down = {};
const tell = o => fetch('/ev', {method: 'POST', body: JSON.stringify({...o, no: ++told})});
function add(cls, x, text = '', y = null) {const e = document.createElement(cls == 'h1' ? 'h1' : 'div'); e.className = cls; if (cls != 'h1') e.style.left = x + 'px';
  if (y !== null) e.style.top = y + 'px'; e.textContent = text; s.append(e); return e}
const LETTERS = {a: 'C4', w: 'C#4', s: 'D4', e: 'D#4', d: 'E4', f: 'F4', t: 'F#4', g: 'G4', y: 'G#4', h: 'A4', u: 'A#4', j: 'B4',
  k: 'C5', o: 'C#5', l: 'D5', p: 'D#5', z: 'E5', x: 'F5', c: 'G5', v: 'A5', b: 'B5'};
const WHITE = ['C4','D4','E4','F4','G4','A4','B4','C5','D5','E5','F5','G5','A5','B5'], keys = {};
function piano() {add('h1', 0, 'Piyano'); const by = Object.fromEntries(Object.entries(LETTERS).map(([k, n]) => [n, k]));
  WHITE.forEach((n, i) => {keys[n] = add('w', 20 + 60 * i, by[n] || '');
    if ('CDFGA'.includes(n[0])) {const b = n[0] + '#' + n[1]; keys[b] = add('b', 20 + 60 * i + 42, by[b] || '')}});
  for (const n in keys) keys[n].dataset.n = n}
const note = (n, on, t, how) => {if (!keys[n]) return; keys[n].classList.toggle('on', on); tell({ev: 'note', n, on, ms: t, how, got: Date.now() / 1000})};
let mouse = '';
const lanes = {}, falling = [];
const scenes = {
  F2: piano,
  F3: () => {add('h1', 0, 'Bu sayfa hiçbir tuşa cevap vermiyor')},
  F4: () => {const me = run; let n = 0; const box = add('w', 300, 'bekle', 100); box.style.cssText += 'width:240px;height:240px;background:#8b2f2f'; box.id = 'box';
    (function next() {if (me != run || n >= 10) return; setTimeout(() => {if (me != run) return; box.style.background = '#2f9e5b';
      requestAnimationFrame(() => {box.dataset.t = performance.now()}); box.dataset.open = 1}, 500 + 900 * Math.random())})();
    box.again = () => {n++; box.style.background = '#8b2f2f'; const me = run; if (n < 10) setTimeout(() => {if (me != run) return; box.style.background = '#2f9e5b';
      box.dataset.open = 1; requestAnimationFrame(() => {box.dataset.t = performance.now()})}, 500 + 900 * Math.random())};
    box.onmousedown = e => {if (box.dataset.open) {delete box.dataset.open; tell({ev: 'react', ms: e.timeStamp - box.dataset.t}); box.again()} else tell({ev: 'early'})}},
  F6: () => {const me = run; ['d', 'f', 'j', 'k'].forEach((k, i) => {add('lane', 200 + 100 * i); add('hit', 200 + 100 * i); lanes[k] = i}); falling.length = 0;
    const t0 = performance.now() + 900; let at = 0;
    for (let i = 0; i < 40; i++) {at += [250, 250, 375, 125, 500][i * 7 % 5]; falling.push({lane: (i * 5 + (i >> 2)) % 4, t: t0 + at, e: null, done: false})}
    (function frame() {if (me != run) return; const now = performance.now();
      for (const n of falling) {const y = 430 - (n.t - now) * 0.35; if (!n.e && y > -20 && !n.done) {n.e = add('n', 210 + 100 * n.lane, '', 0); n.e.style.height = '26px'}
        if (n.e) {n.e.style.top = (y - 13 + 20 * 0) + 'px'; if (y > 520) {n.e.remove(); n.e = null; if (!n.done) {n.done = true; tell({ev: 'miss', lane: n.lane})}}}}
      if (falling.every(n => n.done)) tell({ev: 'over'}); else requestAnimationFrame(frame)})()},
};
addEventListener('keydown', e => {if (scenes[e.key]) {e.preventDefault(); run++; s.textContent = ''; for (const k in keys) delete keys[k]; for (const k in lanes) delete lanes[k];
    scenes[e.key](); tell({ev: 'scene', name: e.key}); return}
  if (e.repeat) return; const k = e.key.toLowerCase();
  if (k in lanes) {const n = falling.filter(n => !n.done && n.lane == lanes[k]).sort((a, b) => a.t - b.t)[0];
    if (n && Math.abs(e.timeStamp - n.t) < 130) {n.done = true; if (n.e) {n.e.remove(); n.e = null} tell({ev: 'hit', off: e.timeStamp - n.t})} else tell({ev: 'empty'}); return}
  tell({ev: 'key', k, on: true, t: e.timeStamp}); note(LETTERS[k], true, e.timeStamp, 'key')});
addEventListener('keyup', e => {const k = e.key.toLowerCase(); if (scenes[e.key] || k in lanes) return; tell({ev: 'key', k, on: false, t: e.timeStamp}); note(LETTERS[k], false, e.timeStamp, 'key')});
addEventListener('mousedown', e => {const n = e.target.dataset?.n; if (n) {mouse = n; note(n, true, e.timeStamp, 'mouse')}});
addEventListener('mouseup', e => {if (mouse) note(mouse, false, e.timeStamp, 'mouse'); mouse = ''});
addEventListener('mousemove', e => {tell({ev: 'at', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio})}, {passive: true});
tell({ev: 'up'});
</script>"""

# The last movement's theme of Beethoven's ninth symphony (1824), and a left hand under it
ODE = ("E4:1 E4 F4 G4 G4 F4 E4 D4 C4 C4 D4 E4 E4:1.5 D4:0.5 D4:2 E4 E4 F4 G4 G4 F4 E4 D4 C4 C4 D4 E4 D4:1.5 C4:0.5 C4:2")
LEFT = "C5+E5:4 B4+D5:4 C5+E5:4 B4+D5:4 C5+E5:4 B4+D5:4 C5+E5:4 B4+D5:2 C5+E5:2"
KEYS = [f"{n} = {k}" for k, n in {"a": "C4", "w": "C#4", "s": "D4", "e": "D#4", "d": "E4", "f": "F4", "t": "F#4", "g": "G4", "y": "G#4", "h": "A4",
                                  "u": "A#4", "j": "B4", "k": "C5", "o": "C#5", "l": "D5", "p": "D#5", "z": "E5", "x": "F5", "c": "G5"}.items()]

COVER = ("import tkinter as t; r = t.Tk(); r.title('Notlarim'); r.geometry('700x420+260+160'); e = t.Text(r); e.pack(); r.after(200, r.lift); "
         "r.after(300, e.focus_force); r.after(400, lambda: print('up', flush=True)); r.after(25000, r.destroy); r.mainloop()\n")


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ALICE_HOME", str(script_folder("alice-check-")))
    from job_check import Page
    from PIL import Image

    from alice.config import load_config
    from alice.modes import drive
    from alice.safety.killswitch import global_kill_switch, held_tracker
    from alice.tools import hands, play
    from alice.tools.base import ToolContext, ToolError
    from alice.tools.computer import press_keys
    from alice.tools.imaging import screen_capture

    cancel = threading.Event()
    cfg = load_config()
    screen, _monitor = hands.the_screen()
    page = Page(PAGE)
    bad: list[str] = []

    def grab() -> Any:
        with screen_capture() as sct:
            raw = sct.grab({"left": screen.left, "top": screen.top, "width": screen.width, "height": screen.height})
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    def check(name: str, ok: bool, what: str) -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {what}", flush=True)
        if not ok:
            bad.append(name)
            grab().save(out / f"{name.replace(' ', '-')}.png")

    def at(x: float, y: float) -> list[float]:
        return page.at(screen, x, y)

    def scene(key: str) -> ToolContext:
        cancel.clear()
        global_kill_switch.reset()
        drive.new_turn()
        page.rows.clear()
        press_keys(key.lower())
        assert page.got("scene", wait=5), key
        time.sleep(0.5)
        page.rows.clear()
        return ToolContext(cwd=Path.cwd(), config=cfg, state={"agent": SimpleNamespace(cancel=cancel)})

    def do(ctx: ToolContext, **args: Any) -> tuple[str, float]:
        t = time.perf_counter()
        try:
            text = play.Play().run(ctx, **args).text
        except ToolError as e:
            text = f"ERROR {e}"
        return " | ".join(text.splitlines()), time.perf_counter() - t

    def notes(how: str = "") -> list[dict[str, Any]]:
        time.sleep(0.4)
        return sorted((r for r in page.rows if r["ev"] == "note" and r["on"] and (not how or r["how"] == how)), key=lambda r: r["ms"])

    def in_time(name: str, score: play.Score, text: str, took: float, how: str, most: float = 30.0) -> None:
        """Every note there, the right one, at its time?"""
        got = notes(how)
        want = sorted((e.at * 1000, e.key or "") for e in score.events if e.down and e.note >= 0)
        if len(got) != len(want):
            check(name, False, f"{len(got)} of {len(want)} notes came; {text}")
            return
        shift = statistics.median(g["ms"] - w for g, (w, _k) in zip(got, want))
        off = [abs(g["ms"] - w - shift) for g, (w, _k) in zip(got, want)]
        check(name, max(off) <= most and text.startswith("done:"), f"{len(got)} notes, off by {statistics.median(off):.1f} ms (median), {max(off):.1f} ms at most; "
              f"{score.seconds:.1f} s of music in {took:.1f} s; {text[:200]}")

    def scored(parts: list[str], tempo: float, **known: Any) -> play.Score:
        places = play.Places(known.get("places"), known.get("keys"), screen)
        return play.compose([play.read_part(p, n, places, screen) for n, p in enumerate(parts, 1)], 60 / tempo)

    def filmed(path: Path, over: threading.Event) -> None:
        """The page while it is played, some ten pictures a second, small enough for the log."""
        box = {"left": round(page.left * page.k), "top": round(page.top * page.k), "width": round(880 * page.k), "height": round(510 * page.k)}
        shots, times = [], []
        with screen_capture() as sct:
            while not over.wait(0.07):
                raw = sct.grab(box)
                times.append(time.time())
                shots.append(Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").resize((660, 382)))
        lasts = [round((b - a) * 1000) for a, b in zip(times, times[1:])] + [100]
        shots[0].save(path, save_all=True, append_images=shots[1:], duration=lasts, quality=45)
        print(f"film {path.name}: {len(shots)} pictures, {sum(lasts) / 1000:.1f} s", flush=True)

    # ---------------------------------------------------------------- the keyboard, two hands, filmed
    ctx, over = scene("F2"), threading.Event()
    film = threading.Thread(target=filmed, args=(out / "ode.webp", over))
    film.start()
    text, took = do(ctx, parts=[ODE, LEFT], keys=KEYS, tempo=120)
    over.set()
    film.join()
    in_time("two hands on the keyboard", scored([ODE, LEFT], 120, keys=KEYS), text, took, "key")
    print("EVENTS " + json.dumps([[r["n"], r["on"], round(r["ms"])] for r in sorted((r for r in page.rows if r["ev"] == "note"), key=lambda r: r["no"])]), flush=True)

    # ---------------------------------------------------------------- a fast run, and a held chord under it
    run = "a:0.25 s:0.25 d:0.25 f:0.25 g:0.25 h:0.25 j:0.25 k:0.25 " * 4
    ctx = scene("F2")
    text, took = do(ctx, parts=[run, "z+c:8"], tempo=180)
    in_time("twelve notes a second over a held chord", scored([run, "z+c:8"], 180), text, took, "key")

    # ---------------------------------------------------------------- the mouse: three keys were pointed at
    places = [f"{n} = {', '.join(map(str, at(x, y)))}" for n, x, y in (("C4", 50, 450), ("B5", 830, 450), ("F#4", 260, 330))]
    ctx = scene("F2")
    line = "C4:0.5 D4:0.5 E4:0.5 F4:0.5 F#4:0.5 G#4:0.5 A#4:0.5 B4:0.5 C5 A4 F5 B5 C#5:0.5 D#5:0.5 C4+E4+G4:2"
    text, took = do(ctx, parts=[line], places=places, tempo=120)
    names = [r["n"] for r in notes("mouse")]
    check("the right keys by the mouse", names == "C4 D4 E4 F4 F#4 G#4 A#4 B4 C5 A4 F5 B5 C#5 D#5 C4 E4 G4".split(), " ".join(names))
    in_time("the mouse in time", scored([line], 120, places=places), text, took, "mouse")

    # ---------------------------------------------------------------- the user is in another window, and hers is behind it
    ctx = scene("F2")
    hands.Hands().run(ctx, steps=[{"do": "click", "points": [at(600, 100)]}])
    cover = subprocess.Popen([sys.executable, "-c", COVER], stdout=subprocess.PIPE, text=True)
    cover.stdout.readline()  # type: ignore[union-attr]
    time.sleep(0.5)
    hands.Hands().run(ctx, steps=[{"do": "click", "points": [at(100, 100)]}])  # what still shows of hers beside the other window
    page.rows.clear()
    fronts: list[str] = []

    def look(over: threading.Event) -> None:
        while not over.wait(0.05):
            t = str((drive._window_at(None) or (0, "?"))[1])
            if not fronts or fronts[-1] != t:
                fronts.append(t)

    over = threading.Event()
    threading.Thread(target=look, args=(over,)).start()
    hand = ctx.state.get("own_hand")
    print("hers:", hand and (hand.window, hand.api.title(hand.window), hand.keyboard_window()), flush=True)
    text, took = do(ctx, parts=["a s d f g"], tempo=240)
    over.set()
    print("in front:", fronts, "keys:", [r["k"] for r in page.rows if r["ev"] == "key"], flush=True)
    check("behind the user's window", [r["n"] for r in notes("key")] == ["C4", "D4", "E4", "F4", "G4"], f"{len(notes('key'))} of 5 notes; {text[:200]}")
    cover.kill()
    time.sleep(0.5)
    from alice.tools.computer import _pyautogui

    _pyautogui().click(round((page.left + 700) * page.k), round((page.top + 14) * page.k))  # the user is back in the page
    time.sleep(0.3)

    # ---------------------------------------------------------------- "dur", and the user's own key, in the middle
    for name, stop, says in (("dur", cancel.set, "stopped ALICE"), ("the user's own key", lambda: drive.monitor.key("x", sure=True), "user_resumed")):
        ctx, when = scene("F2"), [0.0]

        def later(when: list[float] = when, stop: Any = stop) -> None:
            page.got("note", 12, wait=10)
            when[0] = time.time()
            stop()

        threading.Thread(target=later).start()
        text, took = do(ctx, parts=[ODE, LEFT], keys=KEYS, tempo=240)
        time.sleep(0.5)
        late = [r for r in page.rows if r["ev"] == "note" and r["on"]]
        up = {}
        for r in sorted((r for r in page.rows if r["ev"] == "note"), key=lambda r: r["no"]):
            up[r["n"]] = r["on"]
        after = [r for r in late if r["got"] > when[0] + 0.1]
        check(f"{name} ends it", says in text and not any(up.values()) and not held_tracker.held_keys and len(late) < 25 and not after,
              f"{len(late)} notes, all up: {not any(up.values())}; {text[:160]}")

    # ---------------------------------------------------------------- a page that does not listen
    ctx = scene("F3")
    text, took = do(ctx, parts=["a s d f"], tempo=240)
    check("nothing came of it", "NOT CONFIRMED" in text, text[:260])

    # ---------------------------------------------------------------- as soon as it shows
    ctx = scene("F4")
    text, took = do(ctx, catch=[{"at": at(420, 220), "press": "click", "colour": "#2f9e5b"}], seconds=30, most=10)
    time.sleep(0.4)
    ms = [r["ms"] for r in page.rows if r["ev"] == "react"]
    check("a reaction test", len(ms) == 10 and not page.got("early") and statistics.median(ms) < 80,
          f"{len(ms)} of 10, {statistics.median(ms or [0]):.0f} ms (median), {max(ms or [0]):.0f} at most, {len(page.got('early'))} too early; {text[:120]}")

    ctx = scene("F6")
    watch = [{"at": at(240 + 100 * i, 425), "press": k, "colour": "#48c774"} for i, k in enumerate("dfjk")]
    text, took = do(ctx, catch=watch, seconds=16)
    page.got("over", wait=3)
    hits, miss, empty = page.got("hit"), page.got("miss"), page.got("empty")
    offs = [r["off"] for r in hits]
    check("a rhythm game", len(hits) >= 38 and len(empty) <= 2, f"{len(hits)} of 40 caught, {len(miss)} missed, {len(empty)} into nothing, "
          f"off by {statistics.median(offs or [0]):.0f} ms (median); {text[:120]}")
    grab().save(out / "end.png")
    page.close()
    print("all of it worked" if not bad else "NOT RIGHT: " + ", ".join(bad), flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("hands")))
