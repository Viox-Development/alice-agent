"""Does a press of ALICE's land on the thing it was meant for, when the moment is a bad one? On a real Windows desktop.

    python scripts/aim_check.py [folder] [pointer|slide] [how many of each]

`pointer`: her own mouse presses a button while the user's real pointer rests, or moves, over an empty part of the same window:
one that has opened this very moment, and windows of four toolkits. Does the button hear of it, once, and nothing else?

`slide`: a list whose rows all have the same button gets a row more, or one less, above the one she presses, in the quarter of
a second round the press. Which row was pressed, and if it was another one: was that said?

AIM_BUSY=1: while two other threads of the same Python are at work, as in the app. No model and no network. ALICE_FROM: the
folder of another version of ALICE, to put the two beside each other.
"""

from __future__ import annotations

import collections
import ctypes
import json
import os
import queue
import random
import statistics
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.temp_folders import script_folder  # noqa: E402

if os.environ.get("ALICE_FROM"):  # another ALICE, which may be from before tests/temp_folders.py
    sys.path.insert(0, os.environ["ALICE_FROM"])

NAMES = ("Mart özeti", "Ders programı", "Uçuş bilgisi", "Kargo takibi", "Doğum günü", "Tamir randevusu", "Kitap listesi", "Kira", "Yedek parça",
         "Fotoğraflar", "Bilet", "Sigorta", "Alışveriş", "Toplantı")

# Says "hit" for its button and "surface" for everything else. "new" on its input: closes, and opens a new one at the same place
TK = """import ctypes, sys, threading, tkinter as t
ctypes.windll.shcore.SetProcessDpiAwareness(2)
r = t.Tk(); r.withdraw(); now = []
say = lambda *a: print(*a, flush=True)
def new():
    for w in now: w.destroy()
    w = t.Toplevel(r); now[:] = [w]; w.title('Yeni'); w.geometry('420x300+300+220'); w.configure(bg='#14a03c')
    w.bind('<Button-1>', lambda e: say('surface') if e.widget is w else None)
    b = t.Button(w, text='Kaydet', command=lambda: say('hit')); b.place(x=20, y=10, width=120, height=40)
    w.update(); say('up', b.winfo_rootx() + 60, b.winfo_rooty() + 20, w.winfo_rootx() + 210, w.winfo_rooty() + 200)
def read():
    for line in sys.stdin: r.after(0, new)
threading.Thread(target=read, daemon=True).start(); r.after(0, new); r.mainloop()
"""
QT = """import sys, threading
from PySide6 import QtCore, QtWidgets
a = QtWidgets.QApplication([])
class W(QtWidgets.QWidget):
    def mousePressEvent(self, e): print('surface', flush=True)
w = W(); w.setWindowTitle('Qt'); w.setGeometry(300, 220, 420, 300)
b = QtWidgets.QPushButton('Kaydet', w); b.setGeometry(20, 10, 120, 40); b.clicked.connect(lambda: print('hit', flush=True)); w.show()
def up():
    p, q = b.mapToGlobal(QtCore.QPoint(60, 20)), w.mapToGlobal(QtCore.QPoint(210, 200)); print('up', p.x(), p.y(), q.x(), q.y(), flush=True)
QtCore.QTimer.singleShot(500, up); a.exec()
"""
FORMS = """Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$f = New-Object System.Windows.Forms.Form; $f.Text = 'Forms'; $f.StartPosition = 'Manual'; $f.Location = New-Object System.Drawing.Point 300, 220
$f.ClientSize = New-Object System.Drawing.Size 420, 300; $b = New-Object System.Windows.Forms.Button; $b.Text = 'Kaydet'
$b.Location = New-Object System.Drawing.Point 20, 10; $b.Size = New-Object System.Drawing.Size 120, 40; $f.Controls.Add($b)
$b.Add_Click({[Console]::Out.WriteLine('hit'); [Console]::Out.Flush()}); $f.Add_MouseDown({[Console]::Out.WriteLine('surface'); [Console]::Out.Flush()})
$f.Add_Shown({$p = $b.PointToScreen((New-Object System.Drawing.Point 60, 20)); $q = $f.PointToScreen((New-Object System.Drawing.Point 210, 200))
  [Console]::Out.WriteLine("up $($p.X) $($p.Y) $($q.X) $($q.Y)"); [Console]::Out.Flush()})
[System.Windows.Forms.Application]::Run($f)
"""
NOTE = ("import tkinter as t; r = t.Tk(); r.overrideredirect(True); r.geometry('250x230+715+70'); r.attributes('-topmost', True); r.configure(bg='#fffbe0')\n"
        "for x in ('Bu sayfa çevrilsin mi?', 'Türkçe', 'İngilizce', 'Şimdi değil', 'Bir daha sorma', 'Ayarlar', 'Yardım'): t.Label(r, text=x, bg='#fffbe0', font=('Segoe UI', 11)).pack(anchor='w', padx=8, pady=3)\n"
        "r.mainloop()")
# A list in tkinter: a line of JSON on its input draws it, or changes it after so many ms
TK_LIST = """import ctypes, json, sys, threading, time, tkinter as t
ctypes.windll.shcore.SetProcessDpiAwareness(2)
r = t.Tk(); r.title('Liste'); r.geometry('700x640+120+60'); r.configure(bg='white'); box = t.Frame(r, bg='white'); box.pack(fill='x'); done = []
say = lambda **o: print(json.dumps(o), flush=True)
def draw(rows, first=False):
    for w in box.winfo_children(): w.destroy()
    at = []
    for n in rows:
        f = t.Frame(box, bg='white', highlightthickness=1, highlightbackground='#ddd'); f.pack(fill='x')
        t.Label(f, text=n, bg='white', font=('Segoe UI', 12)).pack(side='left', padx=10, pady=9)
        b = t.Button(f, text='✓ açıldı' if n in done else 'Aç', width=9); b.pack(side='right', padx=10); at.append(b)
        b.bind('<Button-1>', lambda e, n=n: say(ev='down', row=n, t=time.time())); b.configure(command=lambda n=n, b=b: (say(ev='press', row=n, t=time.time()), done.append(n), b.configure(text='✓ açıldı')))
    r.update_idletasks(); r.update()
    if first: say(ev='rows', at=[[b.winfo_rootx() + b.winfo_width() // 2, b.winfo_rooty() + b.winfo_height() // 2] for b in at])
def do(o):
    if 'ms' in o: r.after(max(1, round(o['ms'] - (time.time() - o['t']) * 1000)), lambda: (draw(o['rows']), say(ev='slid', t=time.time())))
    else: done.clear(); draw(o['rows'], True)
def read():
    for line in sys.stdin: r.after(0, do, json.loads(line))
threading.Thread(target=read, daemon=True).start(); r.after(300, lambda: say(ev='up')); r.mainloop()
"""
PAGE = """<!doctype html><meta charset=utf-8><title>Deneme</title><style>*{margin:0;box-sizing:border-box;font:15px sans-serif}
body{width:900px;height:600px;background:#fafafa}.r{display:flex;justify-content:space-between;align-items:center;width:640px;height:44px;padding:0 12px;
background:#fff;border:1px solid #ddd;border-top:0}button{width:110px;height:30px}</style><div id=s></div><script>
let no = 0; const S = document.getElementById('s'), now = () => (performance.timeOrigin + performance.now()) / 1000;
const tell = o => fetch('/ev', {method: 'POST', keepalive: true, body: JSON.stringify({t: now(), ...o, no: ++no})});
const mk = (tag, text, up) => { const e = document.createElement(tag); e.textContent = text; up && up.append(e); return e; };
let opens = false, done = [];
const draw = rows => { S.replaceChildren(...rows.map(n => { const d = mk('div', ''); d.className = 'r'; mk('span', n, d); const b = mk('button', done.includes(n) ? '✓ açıldı' : 'Aç', d);
  b.onpointerdown = () => tell({ev: 'down', row: n}); b.onclick = () => { tell({ev: 'press', row: n}); done.push(n); if (opens) S.replaceChildren(mk('h2', n), mk('p', 'Bu kayıt açıldı.')); else b.textContent = '✓ açıldı'; }; return d; })); };
const mid = e => { const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; };
new EventSource('/go').onmessage = m => { const o = JSON.parse(m.data);
  if (o.button) { const b = mk('button', 'Kaydet'); b.onclick = () => tell({ev: 'hit'}); S.replaceChildren(b); tell({ev: 'rows', at: [mid(b), [300, 300]]}); }
  else if ('ms' in o) setTimeout(() => { if (S.querySelector('.r')) { draw(o.rows); tell({ev: 'slid'}); } }, Math.max(0, o.ms - (now() - o.t) * 1000));
  else { opens = !!o.opens; done = []; draw(o.rows); requestAnimationFrame(() => tell({ev: 'rows', at: [...S.querySelectorAll('button')].map(mid)})); } };
addEventListener('pointerdown', e => { if (e.target.tagName != 'BUTTON') tell({ev: 'surface'}); });
addEventListener('mousemove', e => tell({ev: 'at', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio}));
tell({ev: 'up'});
</script>"""


class App:
    """A practice window: what it says, and what it is told."""

    def __init__(self) -> None:
        self.said: queue.Queue[dict[str, Any]] = queue.Queue()

    def heard(self, wait: float = 0.0) -> list[dict[str, Any]]:
        time.sleep(wait)
        out = []
        while not self.said.empty():
            out.append(self.said.get())
        return out

    def until(self, ev: str, wait: float = 20.0) -> dict[str, Any]:
        end = time.monotonic() + wait
        while (left := end - time.monotonic()) > 0:
            try:
                if (o := self.said.get(timeout=left))["ev"] == ev:
                    return o
            except queue.Empty:
                break
        raise RuntimeError(f"the practice window said no '{ev}'")

    def tell(self, **o: Any) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self.p.kill()  # type: ignore[attr-defined]


class Process(App):
    def __init__(self, args: list[str]):
        super().__init__()
        self.p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")

        def read() -> None:
            for line in self.p.stdout or ():
                if line.startswith("{"):
                    self.said.put(json.loads(line))
                elif line.strip():
                    word, *rest = line.split()
                    self.said.put({"ev": word, "at": [int(v) for v in rest]})
        threading.Thread(target=read, daemon=True).start()

    def tell(self, **o: Any) -> None:
        assert self.p.stdin
        self.p.stdin.write(json.dumps(o) + "\n")
        self.p.stdin.flush()


class Browser(App):
    def __init__(self, pg: Any) -> None:
        super().__init__()
        mine = self
        self.lines: queue.Queue[str] = queue.Queue()
        self.corner: dict[str, Any] | None = None

        class Site(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                if self.path != "/go":
                    body = PAGE.encode()
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b": hello\n\n")
                self.wfile.flush()
                while True:
                    self.wfile.write(f"data: {mine.lines.get()}\n\n".encode())
                    self.wfile.flush()

            def do_POST(self) -> None:
                o = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if o["ev"] == "at":
                    mine.corner = o
                else:
                    mine.said.put(o)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_a: Any) -> None:
                pass

        site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        site.daemon_threads = True
        threading.Thread(target=site.serve_forever, daemon=True).start()
        exe = next(p for v in ("ProgramFiles", "ProgramFiles(x86)") for q in (("Google", "Chrome", "Application", "chrome.exe"), ("Microsoft", "Edge", "Application", "msedge.exe"))
                   if (p := Path(os.environ.get(v, "C:/"), *q)).exists())
        self.p = subprocess.Popen([str(exe), f"--app=http://127.0.0.1:{site.server_port}/", f"--user-data-dir={script_folder('alice-check-')}", "--no-first-run",
                                   "--no-default-browser-check", "--window-position=60,30", "--window-size=940,680"])
        self.until("up", 40)
        time.sleep(2)
        for n in range(20):
            pg.moveTo(400 + n * 5, 300)
            time.sleep(0.2)
            if self.corner:
                break

    def tell(self, **o: Any) -> None:
        self.lines.put(json.dumps(o))

    def on_screen(self, p: list[float]) -> tuple[int, int]:
        assert self.corner
        return round((self.corner["x"] + p[0]) * self.corner["k"]), round((self.corner["y"] + p[1]) * self.corner["k"])


def pointer(out: Path, count: int) -> dict[str, Any]:
    from alice.modes import own
    from alice.tools.computer import _pyautogui

    pg, found = _pyautogui(), {}
    hand = own.hand_for(context(True))
    hand.borrow = None  # nothing may fall back to the real mouse here
    ps = script_folder("alice-check-") / "form.ps1"
    ps.write_text(FORMS, encoding="utf-8-sig")

    def run(name: str, app: App, fresh: bool, moves: bool, start: Any = None) -> App:
        got: collections.Counter[str] = collections.Counter()
        took, odd = [], []
        at = [0, 0, 0, 0]
        over = threading.Event()

        def user() -> None:
            n = 0
            while not over.is_set():
                n += 1
                if at[2]:
                    ctypes.windll.user32.SetCursorPos(at[2] + n % 7 - 3, at[3] + n % 5 - 2)
                time.sleep(0.008)

        if moves:
            threading.Thread(target=user, daemon=True).start()
        for n in range(count):
            if fresh or start or not n:
                if n and start:
                    at[2] = 0
                    app.close()
                    app = start()
                elif n:
                    app.tell(new=1)
                if isinstance(app, Browser):
                    app.tell(button=1)
                    p, q = app.until("rows")["at"]
                    at[:] = [*app.on_screen(p), *app.on_screen(q)]
                else:
                    at[:] = app.until("up", 40)["at"]
                if "pinned" in name:
                    pin(at[0], at[1])
                pg.moveTo(at[2], at[3], _pause=False)
                if start or not n:
                    time.sleep(0.15 if n else 1)
                    pg.click(at[2], at[3], _pause=False)  # the user is in this window
                    time.sleep(0.4)
            app.heard()
            time.sleep(random.uniform(0, 0.35))
            t = time.perf_counter()
            hand.stands = (lambda: time.sleep(0.03) or True) if "pinned" in name or "held" in name else None  # as long as a look takes
            hand.click(at[0], at[1])
            took.append(time.perf_counter() - t)
            hand.verdict(True)
            heard = [e["ev"] for e in app.heard(0.15)]
            got[" + ".join(heard) or "nothing"] += 1
            if heard != ["hit"]:
                odd.append(n)
        over.set()
        found[name] = {"right": got["hit"], "of": count, "heard": dict(got), "ms": round(1000 * statistics.median(took), 1)}
        print(name, json.dumps(found[name], ensure_ascii=False), "odd ones:", odd[:20], flush=True)
        return app

    tk, forms = lambda: Process([sys.executable, "-c", TK]), lambda: Process(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps)])
    qt = lambda: Process([sys.executable, "-c", QT])  # noqa: E731
    kinds = [("tkinter, just started", tk, False, True), ("WinForms, just started", forms, False, True), ("Qt, just started", qt, False, True),
             ("tkinter, a new window", tk, True, False), ("tkinter", tk, False, False), ("WinForms", forms, False, False), ("Qt", qt, False, False),
             ("a browser", lambda: Browser(pg), False, False)]
    kinds.append(("a browser, held", lambda: Browser(pg), False, False))
    kinds += [(f"{name}, pinned", start, False, False) for name, start, fresh, again in kinds if not fresh and not again]
    only = os.environ.get("AIM_ONLY", "")
    for name, start, fresh, again in kinds:
        if only not in name:
            continue
        for moves in (False, True):
            app = start()
            try:
                app = run(f"{name}, the user's pointer {'moves' if moves else 'rests'}", app, fresh, moves, start if again else None)
            except Exception as e:  # noqa: BLE001 - the next kind says something too
                print("FAIL", name, repr(e), flush=True)
                found[name] = {"right": 0, "of": count, "heard": repr(e)}
            finally:
                app.close()
                time.sleep(0.5)
    return found


def busy() -> None:
    while True:
        sum(range(20000))


def pin(x: int, y: int) -> None:
    """The window there stays before all others from now on."""
    from ctypes import wintypes as t

    u = ctypes.windll.user32  # type: ignore[attr-defined]
    u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [t.POINT], t.HWND
    u.GetAncestor.argtypes, u.GetAncestor.restype = [t.HWND, t.UINT], t.HWND
    u.SetWindowPos(t.HWND(u.GetAncestor(u.WindowFromPoint(t.POINT(x, y)), 2)), t.HWND(-1), 0, 0, 0, 0, 0x13)


def context(own_hand: bool) -> Any:
    from alice.config import load_config
    from alice.tools import stale
    from alice.tools.base import ToolContext

    cfg = load_config()
    cfg.data.setdefault("drive", {})["own_pointer"] = own_hand
    ctx = ToolContext(cwd=Path.cwd(), config=cfg, state={"agent": SimpleNamespace(cancel=threading.Event()), "close_looks": []})
    ctx.state["seen_screen"] = stale.Seen()
    return ctx


def slide(out: Path, count: int) -> dict[str, Any]:
    from alice.modes import drive, own
    from alice.tools import hands, pointed, stale
    from alice.tools.base import ToolError
    from alice.tools.computer import _pyautogui
    from alice.voice.live import screen_frame

    pg, found = _pyautogui(), {}

    def run(name: str, app: App, own_hand: bool, by_name: bool, opens: bool, lively: bool = False, beside: bool = False, users: bool = False, pinned: bool = False) -> None:
        ctx = context(own_hand)
        r = random.Random(7)
        lead: list[float] = []  # s from the call to the press, when nothing moves
        got: collections.Counter[str] = collections.Counter()
        lines, took, late = [], [], []
        note = subprocess.Popen([sys.executable, "-c", NOTE]) if beside else None
        time.sleep(2 if beside else 0)
        for n in range(-8, count):
            rows = r.sample(NAMES, 10)
            shown, row = rows[:7], r.randint(1, 4)
            app.heard()
            for left in (3, 2, 1, 0):  # a page can miss a word
                app.tell(rows=shown, opens=opens)
                try:
                    places = app.until("rows", 5)["at"]
                    break
                except RuntimeError:
                    print("     told again", flush=True)
                    if not left:
                        raise
            x, y = app.on_screen(places[row]) if isinstance(app, Browser) else places[row]
            with own.real():
                if users:  # below the rows, on the same window
                    x0, y0 = app.on_screen(places[0]) if isinstance(app, Browser) else places[0]
                    pg.moveTo(x0, y0 + 480, _pause=False)
                else:
                    pg.moveTo(1000, 740, _pause=False)
            if pinned:
                pin(x, y)
            time.sleep(0.25)
            drive.new_turn()
            ctx.state["seen_screen"].refused = None  # each is a request of its own
            if not lively:  # else the rows were others in each of the last pictures: a list that never stands still
                ctx.state["seen_screen"] = stale.Seen()
            seen = ctx.state["seen_screen"]
            seen.picture(screen_frame())
            seen.ask()
            screen, _m = hands.the_screen()
            at = [round(1000 * (y - screen.top) / screen.height, 1), round(1000 * (x - screen.left) / screen.width, 1)]
            began = time.time()
            if n >= 0:
                usual = 1000 * statistics.median(lead)
                after = r.sample((shown[1:], [rows[7], *shown], [rows[8], rows[7], *shown]), 1)[0]
                app.tell(rows=after, ms=r.uniform(usual - 180, usual + 70), t=began)
            t = time.perf_counter()
            try:
                text = (pointed.run(ctx, f"{shown[row]} satırındaki Aç düğmesine bas", at) if by_name
                        else hands.Hands().run(ctx, steps=[{"do": "click", "points": [at]}])).text
            except ToolError as e:
                text = str(e)
            took.append(time.perf_counter() - t)
            events = app.heard(0.3)
            press, down, slid = ([e for e in events if e["ev"] == ev] for ev in ("press", "down", "slid"))
            if n < 0:
                if press:
                    lead.append(press[0]["t"] - began)
                elif n == -1 and not lead:
                    raise RuntimeError("nothing was pressed: " + text[:300])
                continue
            told = "slid away in the moment" in text
            kind = ("right" if press and press[0]["row"] == shown[row] else "WRONG" if press else "nothing") + (", told" if told else "")
            if not press:
                kind += ", refused" if "NOT RUN" in text else "" if told else ", said to be done" if "NOT CONFIRMED" not in text and "not run" not in text.lower() else ", seen"
            got[kind] += 1
            gap = f"{1000 * ((press or down)[0]['t'] - slid[0]['t']):+.0f} ms after the slide" if (press or down) and slid else ""
            if press and slid and press[0]["row"] != shown[row]:
                late.append(round(1000 * (press[0]["t"] - slid[0]["t"])))
            if "right" not in kind or told:
                lines.append(f"  {kind}: {shown[row]} at {row}, {len(after) - 7:+d} rows, pressed {press[0]['row'] if press else '-'} {gap} | {text[:330]!r}")
        found[name] = {"of": count, **dict(got), "ms": round(1000 * statistics.median(took))}
        print(name, json.dumps(found[name], ensure_ascii=False), f"press after {1000 * statistics.median(lead):.0f} ms; wrong so many ms after the slide: {sorted(late)}", flush=True)
        print("\n".join(lines[:8]), flush=True)
        if (hand := ctx.state.get(own.STATE_KEY)) is not None:
            hand.free()
        if note is not None:
            note.kill()

    only = os.environ.get("AIM_ONLY", "")
    for app_name, start in (("a browser", lambda: Browser(pg)), ("tkinter", lambda: Process([sys.executable, "-c", TK_LIST]))):
        if only not in app_name:
            continue
        app = start()
        if isinstance(app, Process):
            app.until("up", 30)
        try:
            for own_hand in (True, False):
                for by_name in (False, True):
                    on_it = ", the user's pointer on it", ", the user's pointer on it, pinned"
                    for more in ("", *((", and it opens", ", a lively list", ", a small window beside it") if app_name == "a browser" else ()), *on_it) if own_hand else ("",):
                        if os.environ.get("AIM_MODE", "") not in more:
                            continue
                        run(f"{app_name}, {'her own mouse' if own_hand else 'the real mouse'}, {'by name' if by_name else 'by the point'}{more}",
                            app, own_hand, by_name, "opens" in more, "lively" in more, "beside" in more, "pointer" in more, "pinned" in more)
        except Exception as e:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            found[app_name] = repr(e)
        finally:
            app.close()
    return found


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "aim")
    out.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ALICE_HOME", str(script_folder("alice-check-")))
    what, count = sys.argv[2] if len(sys.argv) > 2 else "pointer", int(sys.argv[3]) if len(sys.argv) > 3 else 40
    import alice
    from alice.tools.computer import _dpi_aware

    _dpi_aware()
    print("ALICE from", Path(alice.__file__).parent, flush=True)
    if os.environ.get("AIM_BUSY"):
        for _ in range(2):
            threading.Thread(target=busy, daemon=True).start()
    found = (pointer if what == "pointer" else slide)(out, count)
    (out / f"{what}.txt").write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
