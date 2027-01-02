"""ALICE's hands (alice/tools/hands.py) on a real desktop: a real mouse, a real keyboard and real pictures of the screen.

    python scripts/hands_check.py [folder for the pictures]

A practice window (a process of its own, tkinter) shows one scene after another, each like something in the Skydive video
that ALICE is measured by: draw a lemon, sort eight mails, play 2048, tap a beat, drag a puppet, follow a balloon, remember
tiles that lit up, write Turkish. It reports what really reached it, and this script compares. It also stops in the
middle of each long step and checks that nothing is sent afterwards. No model and no network: the points are given here.
"""

from __future__ import annotations

import json
import math
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.temp_folders import script_folder  # noqa: E402

W, H = 900, 600
TEXT = "Şu an klavyeyle yazıyorum: ığüşöç İĞÜŞÖÇ, 1234*5678=; \"tırnak\" @ve# işaretler.\nİkinci satır da geldi mi? Çok hızlı."


# ------------------------------------------------------------------ the practice window
def practice() -> None:
    import tkinter as tk

    root = tk.Tk()
    root.title("Practice")
    root.geometry(f"{W}x{H}+60+40")
    root.attributes("-topmost", True)
    inbox: queue.Queue[list[str]] = queue.Queue()
    threading.Thread(target=lambda: [inbox.put(line.split()) for line in sys.stdin], daemon=True).start()
    state: dict[str, Any] = {"after": None}

    def tell(**row: Any) -> None:
        print(json.dumps({"t": time.time(), **row}), flush=True)

    def scene(name: str) -> None:
        if state["after"] is not None:
            root.after_cancel(state["after"])
            state["after"] = None
        for w in root.winfo_children():
            w.destroy()
        for seq in ("<Key>", "<KeyRelease>"):
            root.unbind(seq)
        c = tk.Canvas(root, width=W, height=H, bg="white", highlightthickness=0)
        c.pack()
        for seq, what in (("<ButtonPress-1>", "down"), ("<B1-Motion>", "drag"), ("<ButtonRelease-1>", "up"), ("<Motion>", "move")):
            c.bind(seq, lambda e, what=what: tell(ev=what, x=e.x, y=e.y))
        root.bind("<Key>", lambda e: tell(ev="key", key=e.keysym))
        root.bind("<KeyRelease>", lambda e: tell(ev="keyup", key=e.keysym))
        if name == "draw":
            last: list[tuple[int, int]] = []

            def line(e: Any) -> None:
                if last:
                    c.create_line(*last[-1], e.x, e.y, width=4, fill="goldenrod")
                last.append((e.x, e.y))
                tell(ev="drag", x=e.x, y=e.y)

            c.bind("<B1-Motion>", line)
            c.bind("<ButtonRelease-1>", lambda e: (last.clear(), tell(ev="up", x=e.x, y=e.y)))
        elif name == "mails":
            for i, colour in enumerate(("#cfe8ff", "#ffe0cc")):
                c.create_rectangle(500, 40 + 270 * i, 860, 290 + 270 * i, fill=colour)
            held: dict[str, Any] = {}
            for i in range(8):
                tag = f"m{i}"
                c.create_rectangle(40, 20 + 70 * i, 300, 74 + 70 * i, fill="#eeeeee", tags=tag)
                c.create_text(170, 47 + 70 * i, text=f"Mail {i + 1}", tags=tag)
                c.tag_bind(tag, "<ButtonPress-1>", lambda e, tag=tag: held.update(tag=tag, x=e.x, y=e.y))

            def carry(e: Any) -> None:
                if held:
                    c.move(held["tag"], e.x - held["x"], e.y - held["y"])
                    held.update(x=e.x, y=e.y)

            def drop(e: Any) -> None:
                if held:
                    tell(ev="dropped", mail=int(held["tag"][1:]), bin=0 if e.y < 300 else 1, inside=e.x > 500)
                    held.clear()

            c.bind("<B1-Motion>", carry)
            c.bind("<ButtonRelease-1>", drop)
        elif name == "tiles":
            import random

            lit = sorted(random.sample(range(25), 7))
            tiles = [c.create_rectangle(250 + 80 * (i % 5), 90 + 80 * (i // 5), 320 + 80 * (i % 5), 160 + 80 * (i // 5),
                                        fill="#2b87d1", outline="") for i in range(25)]
            c.create_rectangle(40, 250, 180, 310, fill="black", tags="start")

            def show(_e: Any) -> None:
                tell(ev="lit", tiles=lit)
                root.after(700, lambda: [c.itemconfig(tiles[i], fill="white") for i in lit])
                root.after(1200, lambda: [c.itemconfig(tiles[i], fill="#2b87d1") for i in lit])

            c.tag_bind("start", "<ButtonPress-1>", show)
            for i, t in enumerate(tiles):
                c.tag_bind(t, "<ButtonPress-1>", lambda _e, i=i: tell(ev="tile", tile=i))
        elif name == "balloon":
            ball = c.create_oval(0, 0, 60, 60, fill="#e02020", outline="")
            c.create_oval(700, 60, 790, 150, fill="#20a040", outline="")
            c.create_oval(120, 430, 160, 470, fill="#e02020", outline="")  # another red one, which stays
            t0 = time.time()

            def tick() -> None:
                t = time.time() - t0
                x, y = 450 + 260 * math.sin(t * 0.9), 270 + 150 * math.sin(t * 1.4)
                c.coords(ball, x - 30, y - 30, x + 30, y + 30)
                px, py = c.winfo_pointerx() - c.winfo_rootx(), c.winfo_pointery() - c.winfo_rooty()
                tell(ev="ball", x=round(x), y=round(y), off=round(math.hypot(px - x, py - y), 1))
                state["after"] = root.after(16, tick)

            tick()
        elif name == "text":
            c.destroy()
            t = tk.Text(root, font=("Segoe UI", 14), wrap="word", undo=False)
            t.pack(fill="both", expand=True)
            t.focus_force()

            def report() -> None:
                tell(ev="text", text=t.get("1.0", "end-1c"))
                state["after"] = root.after(30, report)

            report()
        root.lift()
        root.focus_force()
        if name == "text":
            t.focus_force()
        root.update()
        box = root if name == "text" else c
        tell(ev="scene", name=name, x=box.winfo_rootx(), y=box.winfo_rooty())

    def poll() -> None:
        try:
            while True:
                word = inbox.get_nowait()
                if word == ["quit"]:
                    root.destroy()
                    return
                root.title(" ".join(word[1:]) or "Practice")
                scene(word[0])
        except queue.Empty:
            pass
        root.after(20, poll)

    poll()
    root.mainloop()


# ------------------------------------------------------------------ the checks
class Window:
    def __init__(self) -> None:
        self.p = subprocess.Popen([sys.executable, __file__, "--practice"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, encoding="utf-8")
        self.rows: list[dict[str, Any]] = []
        self.x = self.y = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.p.stdout or ():
            self.rows.append(json.loads(line))

    def scene(self, name: str, title: str = "") -> None:
        self.rows.clear()
        self.p.stdin.write(f"{name} {title}\n")  # type: ignore[union-attr]
        self.p.stdin.flush()  # type: ignore[union-attr]
        end = time.monotonic() + 15
        while time.monotonic() < end:
            for r in list(self.rows):
                if r["ev"] == "scene" and r["name"] == name:
                    self.x, self.y = r["x"], r["y"]
                    time.sleep(0.5)
                    self.rows.clear()
                    return
            time.sleep(0.02)
        raise SystemExit("the practice window did not come up")

    def got(self, *evs: str, wait: float = 0.3) -> list[dict[str, Any]]:
        time.sleep(wait)
        return [r for r in list(self.rows) if r["ev"] in evs]


# A page as the web has them: cards with the browser's own drag and drop, a canvas, a slider, and keys.
PAGE = """<!doctype html><meta charset=utf-8><title>Practice page</title>
<style>*{margin:0;box-sizing:border-box;user-select:none;font:15px sans-serif}body{width:900px;height:560px;position:relative;overflow:hidden}
.c,.b,canvas,input,textarea{position:absolute}.c{left:20px;width:220px;height:50px;background:#eee;border:1px solid #888;padding:14px}
.b{left:300px;width:200px;height:250px;background:#cfe6ff}canvas{left:540px;top:20px;border:1px solid #888}input{left:540px;top:440px;width:320px}textarea{left:540px;top:470px;width:320px;height:80px}</style>
<script>
let lazy = 0;  // ms until a box says that it takes a card
let busy = [];  // cards at which the page has something else to do for a moment
addEventListener('keydown', e => {if (e.key == 'b') busy = [2, 5]; if (e.key == 'f') busy = [0]; if (e.key == 'g') lazy = 100});
const tell = o => fetch('/ev', {method: 'POST', body: JSON.stringify(o)});
addEventListener('mousemove', e => tell({ev: 'at', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio}), {once: true});
addEventListener('keydown', e => tell({ev: 'key', key: e.key}));
onload = () => {
  for (let i = 0; i < 8; i++) {
    const c = document.createElement('div'); c.className = 'c'; c.draggable = true; c.textContent = 'Mail ' + (i + 1);
    c.style.top = 10 + 62 * i + 'px'; c.ondragstart = e => e.dataTransfer.setData('text', i); document.body.append(c);
    c.onmousedown = () => {if (busy.includes(i)) for (const t = performance.now(); performance.now() - t < 600;);};
  }
  for (let i = 0; i < 2; i++) {
    const b = document.createElement('div'); b.className = 'b'; b.style.top = 10 + 270 * i + 'px'; b.textContent = 'Kutu ' + (i + 1);
    b.ondragover = e => e.preventDefault(); b.ondragenter = () => {for (const t = performance.now(); performance.now() - t < lazy;);}; b.ondrop = e => {e.preventDefault(); tell({ev: 'drop', card: +e.dataTransfer.getData('text'), box: i})};
    document.body.append(b);
  }
  const v = document.createElement('canvas'); v.width = 320; v.height = 380; document.body.append(v);
  const g = v.getContext('2d'); let on = null; g.lineWidth = 4;
  v.onpointerdown = e => {v.setPointerCapture(e.pointerId); on = [[e.offsetX, e.offsetY]]};
  v.onpointermove = e => {if (on) {const p = on.at(-1); g.beginPath(); g.moveTo(...p); g.lineTo(e.offsetX, e.offsetY); g.stroke(); on.push([e.offsetX, e.offsetY])}};
  v.onpointerup = () => {tell({ev: 'line', points: on}); on = null};
  const s = document.createElement('input'); s.type = 'range'; s.value = 0; s.onchange = () => tell({ev: 'slider', value: +s.value}); document.body.append(s);
  const t = document.createElement('textarea'); t.oninput = () => tell({ev: 'text', text: t.value}); document.body.append(t);
  tell({ev: 'up'});
};
</script>"""


def page(check: Any, do: Any, screen: Any, out: Path) -> None:
    """The same hands in a real browser."""
    import os
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from alice.tools.computer import _pyautogui
    from alice.tools.imaging import screen_capture

    rows: list[dict[str, Any]] = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(PAGE.encode())

        def do_POST(self) -> None:
            rows.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_a: Any) -> None:
            pass

    def got(ev: str, n: int = 1, wait: float = 5) -> list[dict[str, Any]]:
        end = time.monotonic() + wait
        while len(found := [r for r in rows if r["ev"] == ev]) < n and time.monotonic() < end:
            time.sleep(0.05)
        return found

    places = [Path(os.environ.get(v, "C:/"), *p) for v in ("ProgramFiles", "ProgramFiles(x86)")
              for p in (("Google", "Chrome", "Application", "chrome.exe"), ("Microsoft", "Edge", "Application", "msedge.exe"))]
    exe = next((p for p in places if p.exists()), None)
    if exe is None:
        check("a real browser", False, "no Chrome or Edge here")
        return
    site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    p = subprocess.Popen([str(exe), f"--app=http://127.0.0.1:{site.server_port}/", f"--user-data-dir={script_folder('alice-check-')}", "--no-first-run",
                          "--no-default-browser-check", "--window-position=40,30", "--window-size=930,620"])
    try:
        if not got("up", wait=40):
            check("a real browser", False, "the page did not open")
            return
        time.sleep(2)
        for _try in range(5):
            _pyautogui().moveTo(400 + _try * 5, 300)
            if got("at", wait=1):
                break
        where = got("at", wait=1)
        if not where:
            check("a real browser", False, "the page does not see the mouse")
            return
        left, top, k = where[0]["x"], where[0]["y"], where[0]["k"]

        def at(x: float, y: float) -> list[float]:
            return [((top + y) * k - screen.top) / screen.height * 1000, ((left + x) * k - screen.left) / screen.width * 1000]

        want = [0, 1, 1, 0, 1, 0, 0, 1]
        took, text, _ = do([{"do": "drag", "points": [at(130, 35 + 62 * i), at(400, 135 + 270 * b)], "seconds": 0.2} for i, b in enumerate(want)])
        drops = [(r["card"], r["box"]) for r in got("drop", 8, 2)]
        check("browser: eight cards", drops == list(enumerate(want)), f"{len(drops)} of 8 in {took:.1f} s: {drops} | {text[:140]}")

        rows.clear()
        do([{"do": "click", "points": [at(270, 500)]}, {"do": "key", "keys": "b"}])
        took, text, _ = do([{"do": "drag", "points": [at(130, 35 + 62 * i), at(400, 135 + 270 * b)], "seconds": 0.2} for i, b in enumerate(want)])
        drops = [(r["card"], r["box"]) for r in got("drop", 8, 2)]
        check("browser: eight cards on a page that is busy now and then", drops == list(enumerate(want)),
              f"{len(drops)} of 8 in {took:.1f} s: {drops} | {text[-300:]}")

        rows.clear()
        do([{"do": "click", "points": [at(270, 500)]}, {"do": "key", "keys": "f"}])
        took, text, _ = do([{"do": "drag", "points": [at(130, 35 + 62 * i), at(400, 135 + 270 * b)], "seconds": 0.2} for i, b in enumerate(want)])
        drops = [(r["card"], r["box"]) for r in got("drop", 8, 2)]
        check("browser: eight cards on a page that is busy at the first", drops == list(enumerate(want)),
              f"{len(drops)} of 8 in {took:.1f} s: {drops} | {text[-300:]}")

        rows.clear()
        do([{"do": "click", "points": [at(270, 500)]}, {"do": "key", "keys": "g"}])
        took, text, _ = do([{"do": "drag", "points": [at(130, 35 + 62 * i), at(400, 135 + 270 * b)], "seconds": 0.2} for i, b in enumerate(want)])
        drops = [(r["card"], r["box"]) for r in got("drop", 8, 2)]
        check("browser: eight cards on a page that is slow to take them", drops == list(enumerate(want)),
              f"{len(drops)} of 8 in {took:.1f} s: {drops} | {text[-300:]}")

        ring = [at(700 + 110 * math.cos(2 * math.pi * i / 12), 200 + 120 * math.sin(2 * math.pi * i / 12)) for i in range(13)]
        took, text, _ = do([{"do": "drag", "points": ring, "curve": True, "seconds": 1}])
        line = (got("line", wait=2) or [{"points": [[0, 0]]}])[0]["points"]
        far = max(abs(math.hypot((x - 160) / 110, (y - 180) / 120) - 1) for x, y in line)
        check("browser: a ring on a canvas", len(line) > 30 and far < 0.06, f"{len(line)} points in {took:.1f} s, at most {far:.1%} off | {text[:100]}")

        took, text, _ = do([{"do": "drag", "points": [at(549, 448), at(700, 448)], "seconds": 0.4}])
        value = [r["value"] for r in got("slider", wait=2)]
        check("browser: a slider to its middle", bool(value) and 45 <= value[-1] <= 55, f"{value} | {text[:100]}")

        rows.clear()
        took, text, _ = do([{"do": "click", "points": [at(700, 510)]}, {"do": "type", "text": TEXT * 4}])
        time.sleep(1)
        wrote = max((r["text"] for r in rows if r["ev"] == "text"), key=len, default="")
        check("browser: typing", wrote == TEXT * 4, f"{len(TEXT) * 4} characters in {took:.1f} s, {len(wrote)} there | {text[:100]}")

        _pyautogui().click(round(left * k + 420 * k), round(top * k + 270 * k))  # out of the text field
        rows.clear()
        took, text, _ = do([{"do": "key", "keys": "down left down right", "times": 10}])
        keys = [r["key"] for r in got("key", 40, 2)]
        check("browser: keys", keys == ["ArrowDown", "ArrowLeft", "ArrowDown", "ArrowRight"] * 10, f"{len(keys)} in {took:.1f} s | {text[:100]}")
        with screen_capture() as sct:
            from PIL import Image

            raw = sct.grab({"left": screen.left, "top": screen.top, "width": screen.width, "height": screen.height})
            Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").save(out / "browser.png")
    finally:
        p.kill()
        site.shutdown()


# Two real buttons, whose names Windows tells: one that sends and one that doesn't.
FORM = """
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$f = New-Object System.Windows.Forms.Form
$f.Text = 'Buttons'; $f.TopMost = $true; $f.StartPosition = 'Manual'; $f.Location = '100,100'; $f.Size = '500,300'
$n = 0
foreach ($t in @(('G' + [char]246 + 'nder'), 'Kart')) {
  $b = New-Object System.Windows.Forms.Button
  $b.Text = $t; $b.Size = '160,80'; $b.Location = New-Object System.Drawing.Point((40 + 220 * $n), 80); $n++
  $b.Add_Click({ $f.Text = $f.Text + ' pressed:' + $this.Text })
  $f.Controls.Add($b)
}
$f.ShowDialog()
"""


def directions(check: Any, ctx: Any, win: Window, do: Any) -> None:
    """What the user says while a game is in front (alice/reflex/play.py), through the tool that ALICE Live calls."""
    from alice.reflex import play
    from alice.tools.meta import Reflex

    def say(words: str) -> tuple[list[str], float, str]:
        win.rows.clear()
        t = time.monotonic()
        text = Reflex().run(ctx(), goal=words, target="desktop").text
        took = time.monotonic() - t
        return [r["key"] for r in win.got("key")], took, text.splitlines()[0]

    win.scene("draw", "2048 - Google Chrome")
    for words, want in (("Aşağı kaydır.", ["Down"]), ("sola", ["Left"]), ("Bir daha sağa kaydır.", ["Right"]),
                        ("sola, sonra iki kere yukarı", ["Left", "Up", "Up"]), ("bir daha", ["Left", "Up", "Up"])):
        keys, took, text = say(words)
        check(f"said in a game: {words}", keys == want, f"{keys} in {took * 1000:.0f} ms | {text}")
    play.forget()
    win.scene("draw", "Gelen Kutusu")
    keys, took, text = say("aşağı kaydır")
    check("the same words elsewhere", not keys and "scroll" in text, f"{keys} | {text}")
    do([{"do": "key", "keys": "down left down right"}])  # she plays here, so now it is a game
    keys, took, text = say("aşağı kaydır")
    check("said where ALICE has played", keys == ["Down"], f"{keys} in {took * 1000:.0f} ms | {text}")


def buttons(check: Any, do: Any, screen: Any) -> None:
    import ctypes

    import pygetwindow as gw

    from alice.tools import hands

    p = subprocess.Popen(["powershell", "-NoProfile", "-Command", FORM])
    try:
        end = time.monotonic() + 30
        while not (found := [w for w in gw.getAllWindows() if w.title.startswith("Buttons")]) and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(1)
        w = found[0]
        k = ctypes.windll.user32.GetDpiForWindow(w._hWnd) / 96
        spots = [(round(w.left + (8 + 120 + 220 * i) * k), round(w.top + (31 + 120) * k)) for i in range(2)]
        t = time.monotonic()
        names = [hands.under(*s) for s in spots]
        took = (time.monotonic() - t) / 2
        points = [[(y - screen.top) / screen.height * 1000, (x - screen.left) / screen.width * 1000] for x, y in spots]
        _took, text, _c = do([{"do": "click", "points": points[1:]}, {"do": "click", "points": points[:1]}])
        time.sleep(0.5)
        title = next(w.title for w in gw.getAllWindows() if w.title.startswith("Buttons"))
        check("a send button waits for a yes", names == [("Gönder", "Button"), ("Kart", "Button")] and title == "Buttons pressed:Kart"
              and "safety gate" in text, f"{names} in {took * 1000:.0f} ms each, then {title!r} | {text[:140]}")
    finally:
        p.kill()


FILM = """
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$f = New-Object System.Windows.Forms.Form
$f.Text = 'Film'; $f.TopMost = $true; $f.StartPosition = 'Manual'; $f.Location = '100,100'; $f.Size = '760,460'
$v = New-Object System.Windows.Forms.Panel
$v.Location = '20,20'; $v.Size = '360,360'; $v.BackColor = 'White'; $f.Controls.Add($v)
$b = New-Object System.Windows.Forms.Panel
$b.Size = '90,360'; $b.BackColor = 'Black'; $v.Controls.Add($b)
$t = New-Object System.Windows.Forms.Timer
$t.Interval = 40; $t.Add_Tick({ $b.Left = ($b.Left + 14) % 270 }); $t.Start()
$n = 0
foreach ($w in @('Kaydet', 'Boya', 'Beklet')) {
  $l = New-Object System.Windows.Forms.Button
  $l.Text = $w; $l.Size = '160,60'; $l.FlatStyle = 'Flat'; $l.TabStop = $false; $l.BackColor = 'Gainsboro'
  $l.FlatAppearance.BorderSize = 0; $l.FlatAppearance.MouseOverBackColor = 'Gainsboro'; $l.FlatAppearance.MouseDownBackColor = 'Gainsboro'
  $l.Location = New-Object System.Drawing.Point(480, (30 + 110 * $n)); $n++
  $l.Add_Click({ [Console]::Out.WriteLine($this.Text); [Console]::Out.Flush()
    if ($this.Text -eq 'Boya') { $f.BackColor = 'Green' }
    if ($this.Text -eq 'Beklet') { $t.Stop() } })
  $f.Controls.Add($l)
}
$f.ShowDialog()
"""


def film(check: Any, ctx: Any) -> None:
    """A click in a window where a video plays: is "it worked" said only when it did? Nobody but the rules picks the target."""
    import pygetwindow as gw

    from alice.reflex.agent import ScreenAgent
    from alice.reflex.observers import DesktopObserver

    class Nobody:
        supports_images = False

        def decide(self, *_a: Any, **_k: Any) -> Any:
            raise RuntimeError("a model was asked")

    p = subprocess.Popen(["powershell", "-NoProfile", "-Command", FILM], stdout=subprocess.PIPE, text=True)
    hits: list[str] = []
    threading.Thread(target=lambda: hits.extend(iter(lambda: p.stdout.readline().strip() or "", "")), daemon=True).start()  # type: ignore[union-attr]
    try:
        end = time.monotonic() + 30
        while not any(w.title == "Film" for w in gw.getAllWindows()) and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(1)
        for word, worked in (("Kaydet", False), ("Boya", True), ("Beklet", True)):
            hits.clear()
            t = time.monotonic()
            obs = DesktopObserver(ctx(), "Film", word)
            agent = ScreenAgent(obs, Nobody(), emit=lambda line: print("     ", line, flush=True))
            try:
                res = agent.run(f"{word}'e tıkla")
            except RuntimeError as e:
                read = agent.last
                check(f"a click beside a video: {word}", False, f"{e}; {hits}; read: "
                      + "; ".join(i.describe() for i in (read.items if read is not None else [])[:12]))
                continue
            took = time.monotonic() - t
            time.sleep(0.3)
            check(f"a click beside a video: {word}", (res.status == "done") is worked and hits[:1] == [word] and (not worked or len(hits) == 1),
                  f"{res.status}, {len(hits)} clicks, {took:.1f} s | {res.reason[:120]}")
    finally:
        p.kill()


def main(out: Path) -> int:
    from alice.config import Config
    from alice.modes import drive, policy
    from alice.safety.killswitch import global_kill_switch, held_tracker
    from alice.tools import hands
    from alice.tools.base import ToolContext, ToolError
    from alice.tools.imaging import screen_capture

    out.mkdir(parents=True, exist_ok=True)
    win = Window()
    bad: list[str] = []
    tool = hands.Hands()

    class Agent:
        cancel = threading.Event()
        ui = None

    def ctx(**state: Any) -> ToolContext:
        Agent.cancel.clear()
        global_kill_switch.reset()
        drive.new_turn()
        return ToolContext(cwd=Path("."), config=cfg, state={"agent": Agent, **state})

    import copy
    import tomllib

    from alice.config import DEFAULT_CONFIG_TOML

    cfg = Config(copy.deepcopy(tomllib.loads(DEFAULT_CONFIG_TOML)), Path("config.toml"))
    screen, _n = hands.the_screen()

    def at(x: float, y: float) -> list[float]:
        """A point of the window as the model gives it: [y, x], 0-1000 of the picture."""
        return [round((win.y + y - screen.top) / screen.height * 1000, 1), round((win.x + x - screen.left) / screen.width * 1000, 1)]

    def check(name: str, ok: bool, what: str) -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {what}", flush=True)
        if not ok:
            bad.append(name)

    def do(steps: list[dict[str, Any]], **state: Any) -> tuple[float, str, ToolContext]:
        c = ctx(**state)
        t = time.monotonic()
        try:
            text = tool.run(c, steps=steps).text
        except ToolError as e:
            text = f"ERROR {type(e).__name__}: {e}"
        return time.monotonic() - t, text, c

    def picture(name: str) -> None:
        from PIL import Image

        with screen_capture() as sct:
            raw = sct.grab({"left": win.x, "top": win.y, "width": W, "height": H})
            Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").save(out / f"{name}.png")

    # 1. A lemon: one line through many points
    win.scene("draw")
    lemon = []
    for i in range(13):
        a = 2 * math.pi * i / 12
        r = 1.28 if i % 6 == 0 else 1
        lemon.append(at(450 + 220 * r * math.cos(a), 300 + 140 * math.sin(a)))
    took, text, _ = do([{"do": "drag", "points": lemon, "seconds": 1.5, "curve": True},
                        {"do": "drag", "points": [at(690, 210), at(740, 150), at(800, 150), at(760, 200), at(690, 210)], "seconds": 0.6}])
    rows = win.got("drag", "up")
    xs, ys = [r["x"] for r in rows if r["ev"] == "drag"], [r["y"] for r in rows if r["ev"] == "drag"]
    picture("lemon")
    first = [(r["x"], r["y"]) for r in rows[:next((i for i, r in enumerate(rows) if r["ev"] == "up"), 0)]]
    gap = max((math.dist(a, b) for a, b in zip(first, first[1:])), default=999)  # how many points there are is up to the machine
    check("draw", gap < 120 and abs(min(xs) - 168) < 20 and abs(max(ys) - 440) < 8 and sum(r["ev"] == "up" for r in rows) == 2,
          f"{len(xs)} points in {took:.1f} s, at most {gap:.0f} px apart, x {min(xs, default=0)}..{max(xs, default=0)}, y {min(ys, default=0)}..{max(ys, default=0)} | {text}")

    # 2. Eight mails into two boxes, in one call
    win.scene("mails")
    want = [0, 1, 1, 0, 1, 0, 0, 1]
    took, text, _ = do([{"do": "drag", "points": [at(170, 47 + 70 * i), at(680, 120 + 270 * b)], "seconds": 0.2} for i, b in enumerate(want)])
    rows = win.got("dropped")
    picture("mails")
    check("mails", [(r["mail"], r["bin"], r["inside"]) for r in rows] == [(i, b, True) for i, b in enumerate(want)],
          f"{len(rows)} of 8 in {took:.1f} s | {text}")

    # 3. 2048: keys as fast as they go
    win.scene("draw")
    took, text, _ = do([{"do": "key", "keys": "down left down right", "times": 15}])
    keys = [r["key"] for r in win.got("key")]
    check("2048", keys == ["Down", "Left", "Down", "Right"] * 15, f"{len(keys)} moves in {took:.1f} s, {len(keys) / took * 60:.0f} a minute | {text}")

    # 4. A beat: sixteen taps, a quarter of a second apart
    win.scene("draw")
    do([{"do": "click", "points": [at(200, 200)], "times": 16, "every": 0.25}])
    taps = [r["t"] for r in win.got("down")]
    off = [abs((b - taps[0]) - 0.25 * n) for n, b in enumerate(taps)]
    check("beat", len(taps) == 16 and max(off) < 0.05, f"{len(taps)} taps, at most {max(off, default=9) * 1000:.0f} ms off the beat")

    # 5. A puppet: picked up, moved slowly, let go
    win.scene("draw")
    took, text, _ = do([{"do": "drag", "points": [at(300, 400), at(300, 100), at(360, 250)], "seconds": 2}])
    rows = win.got("down", "drag", "up")
    check("puppet", rows[0]["ev"] == "down" and rows[-1]["ev"] == "up" and 1.8 < took < 3.5 and abs(min(r["y"] for r in rows) - 100) < 6,
          f"{len(rows)} events in {took:.1f} s | {text}")

    # 6. The balloon: the pointer stays on it
    win.scene("balloon")
    ball = win.got("ball")[-1]
    started = time.time()
    took, text, _ = do([{"do": "follow", "points": [at(ball["x"], ball["y"])], "seconds": 8}])
    offs = [r["off"] for r in win.got("ball", wait=0) if started + 0.4 < r["t"] < started + took - 0.8]
    inside = sum(o <= 30 for o in offs) / max(1, len(offs))
    check("follow", inside > 0.95, f"inside {inside:.0%} of {len(offs)} looks, at most {max(offs, default=999):.0f} px off its middle | {text}")

    # 7. Tiles that light up for half a second
    win.scene("tiles")
    c = ctx(close_looks=[])
    frames: list[Any] = []
    real = hands.sheet

    def keep(seen: list[Any]) -> str:
        frames.extend(seen)
        return real(seen)

    hands.sheet = keep
    text = tool.run(c, steps=[{"do": "click", "points": [at(110, 280)]}, {"do": "watch", "seconds": 2}]).text
    hands.sheet = real
    lit = win.got("lit", wait=0)[0]["tiles"]
    import base64

    (out / "tiles.jpg").write_bytes(base64.b64decode(c.state["close_looks"][0]))

    def is_lit(img: Any, i: int) -> bool:
        k = img.width / screen.width
        px = img.convert("RGB").getpixel((round((win.x - screen.left + 285 + 80 * (i % 5)) * k), round((win.y - screen.top + 125 + 80 * (i // 5)) * k)))
        return min(px) > 200

    seen = max(([i for i in range(25) if is_lit(img, i)] for _t, img in frames), key=len)
    win.rows.clear()
    took, _t, _ = do([{"do": "click", "points": [at(285 + 80 * (i % 5), 125 + 80 * (i // 5)) for i in seen]}])
    hit = [r["tile"] for r in win.got("tile")]
    check("memory", seen == lit and hit == lit, f"lit {lit}, seen {seen}, pressed {hit} in {took:.1f} s | {text}")

    # 8. Turkish, and the clipboard stays what it was (Windows; elsewhere such letters can only be pasted)
    import pyperclip

    win.scene("text")
    pyperclip.copy("mine")
    took, text, _ = do([{"do": "type", "text": TEXT}])
    got = win.got("text")[-1]["text"]
    picture("text")
    check("type", got == TEXT and pyperclip.paste() == "mine", f"{len(TEXT)} characters in {took:.1f} s, clipboard {pyperclip.paste()!r} | {text}"
          + ("" if got == TEXT else f"\n     got  {got!r}\n     want {TEXT!r}"))

    # 9. Stop, and double Esc, in the middle: nothing is sent afterwards, nothing stays pressed
    long: dict[str, tuple[str, list[dict[str, Any]]]] = {
        "drag": ("draw", [{"do": "drag", "points": [at(100, 100), at(800, 100), at(800, 500), at(100, 500)], "seconds": 8}]),
        "keys": ("draw", [{"do": "key", "keys": "left right", "times": 50, "every": 0.1}]),
        "held key": ("draw", [{"do": "key", "keys": "right", "seconds": 8}]),
        "held button": ("draw", [{"do": "click", "points": [at(400, 300)], "seconds": 8}]),
        "typing": ("text", [{"do": "type", "text": "bir iki üç dört " * 60}]),
        "follow": ("balloon", []),
    }
    for how in ("stop", "esc esc"):
        for name, (scene, steps) in long.items():
            win.scene(scene)
            if name == "follow":
                b = win.got("ball")[-1]
                steps = [{"do": "follow", "points": [at(b["x"], b["y"])], "seconds": 8}]
            cut: list[float] = []

            def pull(cut: list[float] = cut, how: str = how) -> None:
                cut.append(time.time())
                if how == "stop":
                    Agent.cancel.set()
                else:
                    global_kill_switch.trigger_abort("double Esc")

            threading.Timer(1.0, pull).start()
            took, text, _ = do(steps)
            ended = time.time()
            rows = win.got("drag", "move", "key", "keyup", "up", "down", "text", wait=0.5)
            grown = {r["text"] for r in rows if r["ev"] == "text" and r["t"] > cut[0] + 0.4}
            late = [r for r in rows if r["t"] > cut[0] + 0.3 and r["ev"] in ("drag", "move", "key", "down")]
            downs, ups = sum(r["ev"] == "down" for r in rows), sum(r["ev"] == "up" for r in rows)
            held = bool(held_tracker.held_keys or held_tracker.held_mouse_buttons) or downs != ups
            if name == "held key":
                held = held or not any(r["ev"] == "keyup" for r in rows)
            check(f"{how}: {name}", ended - cut[0] < 0.5 and not late and len(grown) <= 1 and not held and text.startswith("ERROR"),
                  f"ended {ended - cut[0]:.2f} s after it, {len(late)} late inputs, still held: {held} | {text[:110]!r}")

    # 10. Preview sends nothing; "ask before each step" with nobody to ask sends nothing
    every = [{"do": "click", "points": [at(200, 200)]}, {"do": "drag", "points": [at(200, 200), at(500, 400)]}, {"do": "move", "points": [at(600, 300)]},
             {"do": "scroll", "points": [at(300, 300)]}, {"do": "key", "keys": "left"}, {"do": "type", "text": "abc"},
             {"do": "follow", "points": [at(200, 200)], "seconds": 1}, {"do": "wait", "seconds": 1}, {"do": "watch", "seconds": 1}]
    for name, state in (("preview", {policy.STATE_KEY: "dry_run"}), ("ask first", {"confirm_each": True})):
        win.scene("draw")
        took, text, _ = do(every, **state)
        rows = win.got("down", "drag", "up", "key", "move")
        check(name, not rows, f"{len(rows)} inputs | {text.splitlines()[0][:100] if text else ''}")

    if sys.platform == "win32":
        directions(check, ctx, win, do)
        buttons(check, do, screen)
        film(check, ctx)
    win.p.stdin.write("quit\n")  # type: ignore[union-attr]
    win.p.stdin.flush()  # type: ignore[union-attr]
    if sys.platform == "win32":
        page(check, do, screen, out)
    print("\nfailed: " + ", ".join(bad) if bad else "\nall of it works on this desktop")
    return 1 if bad else 0


if __name__ == "__main__":
    if "--practice" in sys.argv:
        practice()
    else:
        sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "hands")))
