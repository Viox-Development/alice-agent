"""Does ALICE stay on the monitor where the job is? On a real Windows desktop with two monitors.

    python scripts/screens_check.py [folder for the pictures]

No model and no network: two plain windows, one on each monitor, that say when they are clicked. "What the model answers" is a
point worked out from the picture it was really given: the middle of the job's window if that picture shows it, and where it
would have been if it doesn't. The user's hand is a click of the real mouse, told to the function the mouse hook calls, as
Windows marks every click a program makes.

It changes nothing about the monitors. With one it says so and stops. (#1744)
"""

from __future__ import annotations

import base64
import contextlib
import ctypes
import io
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.temp_folders import script_folder  # noqa: E402

GREEN, ORANGE, BLUE = (20, 160, 60), (230, 120, 10), (30, 60, 200)
W, H = 420, 300
u = ctypes.windll.user32 if sys.platform == "win32" else None

# One window: says "click <title>", closes itself with its button, opens another one elsewhere with the other button
WINDOW = """import ctypes, sys, threading, tkinter as t
ctypes.windll.shcore.SetProcessDpiAwareness(2)
title, x, y, w, h, colour, top, ox, oy = sys.argv[1:]
r = t.Tk(); r.title(title); r.geometry(f'{w}x{h}+{x}+{y}'); r.configure(bg=colour); r.attributes('-topmost', top == '1')
say = lambda what: print(what, flush=True)
r.bind('<Button-1>', lambda e: say('click') if e.widget is r else None)
def other():
    say('other'); n = t.Toplevel(r); n.title('Yeni pencere'); n.geometry(f'300x200+{ox}+{oy}'); n.configure(bg='#1e3cc8'); n.lift(); n.focus_force()
t.Button(r, text='Kapat', command=lambda: (say('closed'), r.destroy())).place(x=20, y=10, width=120, height=40)
t.Button(r, text='Yeni', command=other).place(x=160, y=10, width=120, height=40)
def read():
    for line in sys.stdin:
        r.after(0, r.destroy); break
threading.Thread(target=read, daemon=True).start()
r.after(150, lambda: say(f'up {int(r.wm_frame(), 16)}')); r.mainloop()
"""


class Window:
    def __init__(self, title: str, mon: dict[str, int], colour: tuple[int, int, int], other: dict[str, int], top: bool = False,
                 size: tuple[int, int] = (W, H), at: tuple[float, float] = (0.45, 0.45)):
        self.title, self.colour = title, colour
        x, y = (round(mon["left"] + (mon["width"] - size[0]) * at[0]), round(mon["top"] + (mon["height"] - size[1]) * at[1]))
        there = other["left"] + 60, other["top"] + 60
        args = [title, x, y, *size, "#%02x%02x%02x" % colour, int(top), *there]
        self.p = subprocess.Popen([sys.executable, "-c", WINDOW, *map(str, args)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.said: queue.Queue[str] = queue.Queue()
        threading.Thread(target=lambda: [self.said.put(x.strip()) for x in self.p.stdout], daemon=True).start()  # type: ignore[union-attr]
        self.handle = int(self.said.get(timeout=20).split()[1])

    def rect(self) -> tuple[int, int, int, int]:
        from ctypes import wintypes

        r = wintypes.RECT()
        u.GetWindowRect(self.handle, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    def point(self, part: str = "") -> tuple[float, float]:
        """On the desktop: an empty part of it, or one of its buttons."""
        a, b, c, d = self.rect()
        if not part:
            return (a + c) / 2, (b + d) / 2 + 60
        from ctypes import wintypes

        p = wintypes.POINT({"Kapat": 80, "Yeni": 220}[part], 30)
        u.ClientToScreen(u.GetWindow(self.handle, 5) or self.handle, ctypes.byref(p))  # 5: tk's own window inside the frame
        return p.x, p.y

    def heard(self, wait: float = 0.6) -> list[str]:
        time.sleep(wait)
        out = []
        while not self.said.empty():
            out.append(self.said.get())
        return out

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.p.stdin.write("x\n")  # type: ignore[union-attr]
            self.p.stdin.flush()  # type: ignore[union-attr]
            self.p.wait(5)
        self.p.kill()


def marks(there: list[dict[str, int]], window: Any, chat_of: Any, user_clicks: Any, check: Any, out: Path) -> None:
    """Do a mark and the light round the screen come up on the job's monitor, at the right place, and nothing on the other one?"""
    from PIL import Image, ImageChops

    from alice.hud import client, views
    from alice.tools import drawtool, screens
    from alice.tools.imaging import screen_capture

    def both() -> list[Any]:
        with screen_capture() as sct:
            raws = [sct.grab(m) for m in there[1:]]
        return [Image.frombytes("RGB", r.size, r.bgra, "raw", "BGRX") for r in raws]

    def differs(a: Any, b: Any) -> Any:
        """The box in which two pictures are not the same, without the taskbar and its clock."""
        d = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 24 else 0)
        return d.crop((0, 0, d.width, d.height - 70)).getbbox()

    # The HUD keeps itself out of every screenshot: this one doesn't, and has the port ALICE looks at first
    code = ("from alice.hud import window; window.Win32.exclude_from_capture = lambda s, h: True; "
            f"import sys; sys.exit(window.run({client.PORT}, {{'opacity': 0.95}}))")
    hud = subprocess.Popen([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1])
    time.sleep(6)
    for j in (1, 2):
        o = 3 - j
        screens.SCREENS.__init__()  # type: ignore[misc]
        job = window("Rapor", there[j], GREEN, there[o])
        user_clicks(job)
        chat = chat_of(True)
        chat.asks()
        time.sleep(1.5)
        before = both()
        a, b, c, d = job.rect()
        box = [*chat.at(a + 120, b + 140), *chat.at(a + 260, b + 230)]
        said = chat.do(drawtool.Draw(), marks=[{"shape": "box", "box": box}], seconds=20)
        time.sleep(1.5)
        after = both()
        m, here, away = there[j], differs(before[j - 1], after[j - 1]), differs(before[o - 1], after[o - 1])
        want = a + 120 - m["left"], b + 140 - m["top"], a + 260 - m["left"], b + 230 - m["top"]
        after[j - 1].save(out / f"mark-{j}.png")
        near = here is not None and here[0] <= want[0] + 8 and here[1] <= want[1] + 8 and here[2] >= want[2] - 8 and here[3] >= want[3] - 8
        tight = here is not None and here[2] - here[0] < 500 and here[3] - here[1] < 500
        check(f"a mark on {j} is where it was meant, and only there", near and tight and away is None, f"wanted {want}, seen {here}, on the other one {away} | {said[:160]}")
        chat.do(drawtool.Draw(), clear=True)
        time.sleep(1.5)
        before = both()
        client.pointing()
        views.live_frame("aqua", 20, on=screens.place())
        time.sleep(1.5)
        after = both()
        here, away = differs(before[j - 1], after[j - 1]), differs(before[o - 1], after[o - 1])
        after[j - 1].save(out / f"light-{j}.png")
        wide = here is not None and here[0] < 40 and here[1] < 40 and here[2] > m["width"] - 40
        check(f"her light goes round {j} and not round the other one", wide and away is None, f"seen {here} of {m['width']}x{m['height']}, on the other one {away}")
        views.live_frame_clear()
        time.sleep(1)
        chat.done()
        job.close()
    hud.kill()


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "screens")
    out.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ALICE_HOME", str(script_folder("alice-check-")))
    from PIL import Image

    from alice.config import load_config
    from alice.modes import drive, own
    from alice.reflex import observers
    from alice.tools import computer, desktop, hands, stale
    from alice.tools.base import ToolContext, ToolError, ToolResult
    from alice.tools.computer import _dpi_aware, _pyautogui
    from alice.tools.imaging import screen_capture
    from alice.voice.live import screen_frame

    try:
        from alice.tools import screens
    except ImportError:  # an ALICE from before it: the same questions, to see what was wrong
        screens = None  # type: ignore[assignment]

    _dpi_aware()
    with screen_capture() as sct:
        there = [dict(m) for m in sct.monitors]
    print("monitors:", there[1:], flush=True)
    if len(there) < 3:
        print("only one monitor: nothing to check here")
        return 0
    bad: list[str] = []
    pg = _pyautogui()

    def check(name: str, ok: bool, what: str = "") -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {what}", flush=True)
        if not ok:
            bad.append(name)

    def user_clicks(w: Window) -> None:
        x, y = w.point()
        with own.real():
            pg.click(round(x), round(y))
        drive.monitor.click(at=(round(x), round(y)), sure=True)
        w.heard(0.4)

    class Chat:
        """A live session: a picture, an answer made from it, a step."""

        def __init__(self, own_hand: bool) -> None:
            cfg = load_config()
            cfg.data.setdefault("drive", {})["own_pointer"] = own_hand
            self.ctx = ToolContext(cwd=Path.cwd(), config=cfg, state={"agent": SimpleNamespace(cancel=threading.Event()), "close_looks": []})
            self.seen = self.ctx.state["seen_screen"] = stale.Seen()
            self.picture = ""

        def asks(self) -> None:
            drive.new_turn()
            if screens:
                screens.asked(self.ctx)
            self.look()

        def look(self) -> None:
            self.picture = screen_frame()
            self.seen.picture(self.picture)
            self.seen.ask()

        def of(self) -> int:
            """Which monitor its picture is of: it is compared with both."""
            pic = Image.open(io.BytesIO(base64.b64decode(self.picture.split(",")[-1]))).convert("L")
            best = []
            with screen_capture() as sct:
                for n, m in enumerate(there[1:], 1):
                    raw = sct.grab(m)
                    now = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").convert("L").resize((96, 54))
                    a, b = now.tobytes(), pic.resize((96, 54)).tobytes()
                    best.append((sum(abs(x - y) for x, y in zip(a, b)), n))
            return min(best)[1]

        def at(self, x: float, y: float) -> list[float]:
            """[y, x], 0-1000 of the job's monitor: what a model says that was shown it."""
            m = next(m for m in there[1:] if m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"])
            return [round(1000 * (y - m["top"]) / m["height"], 1), round(1000 * (x - m["left"]) / m["width"], 1)]

        def do(self, tool: Any, **args: Any) -> str:
            note: list[str] = []
            with screens.step(tool.name, args, note) if screens else contextlib.nullcontext():
                try:
                    res = tool.run(self.ctx, **args)
                except ToolError as e:
                    res = ToolResult(str(e), is_error=True)
            text = " | ".join([*res.text.splitlines(), *note])
            time.sleep(0.3)
            self.look()
            return text

        def click(self, w: Window, part: str = "") -> str:
            return self.do(hands.Hands(), steps=[{"do": "click", "points": [self.at(*w.point(part))]}])

        def done(self) -> None:
            drive.turn_over(self.ctx)
            hand = self.ctx.state.get(own.STATE_KEY)
            if hand is not None:
                hand.free()

    def on(rect: tuple[int, int, int, int]) -> int:
        x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        return next((n for n, m in enumerate(there[1:], 1) if m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"]), 0)

    def front() -> int:
        return int(u.GetAncestor(u.GetForegroundWindow(), 2) or 0)

    for own_hand in (True, False):
        for j in (1, 2):  # the job is on each of them once
            o = 3 - j
            how = f"{'her own mouse' if own_hand else 'the real mouse'}, job on {j}"
            if screens:
                screens.SCREENS.__init__()  # type: ignore[misc]
            job, users = Window("Rapor", there[j], GREEN, there[o]), Window("Oyun", there[o], ORANGE, there[j])
            chat = Chat(own_hand)
            try:
                user_clicks(job)
                chat.asks()
                check(f"{how}: the picture is of the job", chat.of() == j, f"of {chat.of()}")
                said = chat.click(job)
                got, other = job.heard(), users.heard(0)
                check(f"{how}: a click reaches it", got == ["click"] and not other, f"{got} {other} | {said[:160]}")
                if own_hand:
                    # what the user told of: they go on on the other monitor while she works
                    user_clicks(users)
                    chat.look()
                    check(f"{how}: the user clicks on the other monitor and she stays", chat.of() == j, f"of {chat.of()}, in front: {front() == users.handle}")
                    if screens:
                        print("     told:", screens.about(), flush=True)
                    said = chat.click(job)
                    got, other = job.heard(), users.heard(0)
                    check(f"{how}: the next click still reaches it", got == ["click"] and not other, f"{got} {other} | {said[:200]}")
                    check(f"{how}: the user keeps their window", front() == users.handle, f"{front()} {users.handle}")
                # the picture was of the job, and before the click the front changed
                chat.look()
                user_clicks(users)
                said = chat.click(job)
                got, other = job.heard(), users.heard(0)
                check(f"{how}: a point chosen before the user went away is still of its picture", not other, f"{got} {other} | {said[:200]}")
                user_clicks(job)
                chat.done()
                chat.asks()
                under = Window("Alttaki", there[o], BLUE, there[j])  # right behind it, on the other monitor
                user_clicks(under)
                user_clicks(job)
                chat.look()
                said = chat.click(job, "Kapat")
                got = job.heard()
                check(f"{how}: she closes a window and the next in front is on the other monitor", "closed" in got and chat.of() == j, f"{got} of {chat.of()} | {said[:200]}")
                under.close()
                job.close()
                job = Window("Rapor", there[j], GREEN, there[o])
                user_clicks(job)
                chat.done()
                chat.asks()
                said = chat.click(job, "Yeni")
                got = job.heard()
                check(f"{how}: what she opens comes up on the other monitor and she goes along, and is told", chat.of() == o and "another screen" in said, f"{got} of {chat.of()} | {said[-260:]}")
                job.close()
                job = Window("Rapor", there[j], GREEN, there[o])
                if screens:
                    user_clicks(job)
                    chat.done()
                    screens.SCREENS.__init__()  # type: ignore[misc]
                    chat.asks()
                    said = chat.do(computer.Look(), screen=o)
                    check(f"{how}: she goes to the other monitor when it is asked for", chat.of() == o, f"of {chat.of()} | {said[:200]}")
                    said = chat.click(users)
                    got, other = users.heard(), job.heard(0)
                    check(f"{how}: and clicks there", got == ["click"] and not other, f"{got} {other} | {said[:160]}")
                    chat.do(computer.Look(), screen=j)
                    check(f"{how}: and back", chat.of() == j, f"of {chat.of()}")
                # the request is over; the user goes to the other monitor and asks for something there
                user_clicks(users)
                chat.done()
                chat.asks()
                check(f"{how}: the next request begins where the user is", chat.of() == o, f"of {chat.of()}")
            finally:
                chat.done()
                job.close()
                users.close()

    # ------------------------------------------------------------------ nobody clicks, and still something takes the front
    def comes(h: int) -> bool:
        """This window takes the front by itself, as a call or a game does."""
        for _ in range(20):
            u.SwitchToThisWindow(h, True)
            time.sleep(0.05)
            if front() == h:
                return True
        return False

    for own_hand in (True, False):
        for j in (1, 2):
            o = 3 - j
            how = f"no click, {'her own mouse' if own_hand else 'the real mouse'}, job on {j}"
            if screens:
                screens.SCREENS.__init__()  # type: ignore[misc]
            game, job = Window("Oyun", there[o], ORANGE, there[j]), Window("Rapor", there[j], GREEN, there[o])
            chat = Chat(own_hand)
            try:
                user_clicks(job)
                time.sleep(3.5)  # their click is long over
                chat.asks()
                came = comes(game.handle)
                chat.look()
                check(f"{how}: a window takes the front between two steps", came and chat.of() == j, f"it came: {came}, of {chat.of()}")
                said = chat.click(job)
                got, other = job.heard(), game.heard(0)
                check(f"{how}: and the next click is not for it", got == ["click"] and not other, f"{got} {other} | {said[-330:]}")
                comes(job.handle)
                chat.do(hands.Hands(), steps=[{"do": "wait", "seconds": 0.2}])
                saw: list[bool] = []
                timer = threading.Timer(0.8, lambda saw=saw, h=game.handle: saw.append(comes(h)))
                timer.start()
                said = chat.do(hands.Hands(), steps=[{"do": "wait", "seconds": 2.0}])
                timer.join()
                check(f"{how}: a window takes the front in the middle of a step", saw == [True] and chat.of() == j, f"it came: {saw}, of {chat.of()} | {said[-330:]}")
                comes(job.handle)
                chat.do(hands.Hands(), steps=[{"do": "wait", "seconds": 0.2}])
                shell = int(u.GetShellWindow())
                came = comes(shell)
                chat.look()
                check(f"{how}: the desktop itself is in front", came and chat.of() == j, f"it came: {came}, of {chat.of()}")
                comes(job.handle)
                chat.do(hands.Hands(), steps=[{"do": "wait", "seconds": 0.2}])
                said = chat.do(hands.Hands(), steps=[{"do": "key", "keys": "win"}, {"do": "wait", "seconds": 1.5}])
                middle, start = chat.of(), front()
                with own.real():  # closed by the user: a key of her own hand goes to her window
                    pg.press("esc")
                time.sleep(1.0)
                said2 = chat.do(hands.Hands(), steps=[{"do": "wait", "seconds": 0.2}])
                print(f"     Start: in front {start != job.handle}, she on {middle} | {said[-260:]}", flush=True)
                check(f"{how}: after the Start menu she is back", chat.of() == j, f"of {chat.of()} | {said2[-260:]}")
                u.ShowWindow(job.handle, 6)  # minimized: what is in front now is on the other monitor
                time.sleep(0.6)
                chat.look()
                check(f"{how}: her window is minimized", chat.of() == j, f"of {chat.of()}, in front: {front()} ({game.handle})")
                chat.done()
            finally:
                chat.done()
                job.close()
                game.close()

    # ------------------------------------------------------------------ the Live bar in front, a small player on top of everything
    for j in (1, 2):
        o = 3 - j
        if screens:
            screens.SCREENS.__init__()  # type: ignore[misc]
        job, player = Window("Rapor", there[j], GREEN, there[o]), Window("Mini oynatici", there[o], BLUE, there[j], top=True, size=(260, 180), at=(0.9, 0.9))
        user_clicks(job)
        bar = Window(observers.BAR_TITLE, there[1], (60, 60, 60), there[o], top=True, size=(320, 90), at=(0.5, 0.02))
        x, y = bar.point()
        pg.click(round(x), round(bar.rect()[3] - 8))
        chat = Chat(True)
        chat.asks()
        check(f"the bar in front, a player on top, job on {j}", chat.of() == j, f"of {chat.of()}, bar in front: {front() == bar.handle}")
        # a program without a place of its own is asked to come up where she is; whatever it does, she knows where it is
        for app, title in (("notepad", "Notepad"), ("charmap", "Character Map"), ("mspaint", "Paint")):
            user_clicks(job)
            chat.done()
            if screens:
                screens.SCREENS.__init__()  # type: ignore[misc]
            chat.asks()
            said = chat.do(desktop.Windows(), action="open", target=app)
            time.sleep(2.5)  # one that takes its time comes up after its step is over: told with the next
            said += " | next: " + chat.do(hands.Hands(), steps=[{"do": "wait", "seconds": 0.1}])
            found = [w for w in observers.user_windows() if title in w.title]
            if not found:
                print(f"     {app}: not here | {said[:200]}", flush=True)
                continue
            at = on(found[0].rect)
            check(f"{app} is opened from {j}, and she is where it is", chat.of() == at and (at == j or "another screen" in said), f"it is on {at}, she on {chat.of()} | {said[:260]}")
            subprocess.run(["taskkill", "/f", "/im", f"{app}.exe"], capture_output=True)
        chat.done()
        for w in (bar, player, job):
            w.close()

    # ------------------------------------------------------------------ her marks and her light
    if screens:
        marks(there, Window, Chat, user_clicks, check, out)

    with screen_capture() as sct:
        raw = sct.grab(sct.monitors[0])
        Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").resize((raw.width // 2, raw.height // 2)).save(out / "both.png")
    print(f"{len(bad)} wrong" + (": " + "; ".join(bad) if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
