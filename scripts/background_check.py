"""Background mode in the user's own browser on a real Windows desktop (#1828), with a user who works in another window meanwhile.

    python scripts/background_check.py [folder for the pictures] [--only Firefox] [--times 5]

For each of Chrome, Edge and Firefox that is there: the browser stands open on some page, and in a window beside it a user types
without a pause and moves the mouse. ALICE opens a site (`windows`), fills in its form (`hands`: Turkish letters, an e-mail
address, several lines, a check box, a button), scrolls to its end and presses what is there. Checked:

- the page has what she was to do, each text in its own field, and nothing twice;
- every letter of the user's is in the user's window, in order, and none of hers is;
- the user's window is in front all the while, looked at about every millisecond;
- the pointer is only ever where the user put it.

No model and no account is used; the places on the page come from the page itself. Exits with 1 when a check fails."""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.temp_folders import clear, script_folder  # noqa: E402

HOME = script_folder("alice-background-")
os.environ.update(ALICE_HOME=str(HOME / "alice"), ALICE_KASA="0", ALICE_LANG="tr")

NAME, MAIL, NOTE = "Işıl Öğünç Çağrı", "isil.ogunc+42@ornek.test", "Salı günü 14:30'da geliyorum.\nYanımda iki kişi var, teşekkürler!"
START = "<!doctype html><meta charset=utf-8><title>Haberler</title><h1>Haberler</h1><p>Kullanıcının açık bıraktığı sayfa.</p>"
FORM = """<!doctype html><meta charset=utf-8><title>Kayıt formu</title><style>body{margin:0;font:18px sans-serif;height:4200px;position:relative}
input,textarea,button{font:18px sans-serif;position:absolute;left:40px;width:420px}</style>
<input data-id=name style=top:40px><input data-id=mail style=top:100px><textarea data-id=note rows=4 style=top:160px></textarea>
<input data-id=news type=checkbox style="top:300px;width:24px;height:24px"><button data-id=save style=top:350px>Kaydet</button>
<button data-id=end style=top:4100px>Sayfanın sonu</button>"""
# Where the page lies on the screen is known from the first move of a real pointer over it
SCRIPT = """<script>
const S = {name: '', mail: '', note: '', news: false, saved: 0, end: 0}; let no = 0;
const tell = o => fetch('/ev', {method: 'POST', body: JSON.stringify({...o, no: ++no, page: document.title})});
const where = () => {const at = {}; for (const e of document.querySelectorAll('[data-id]')) {const r = e.getBoundingClientRect();
  at[e.dataset.id] = [r.x + r.width / 2, r.y + r.height / 2]} return at};
const now = () => tell({ev: 'now', state: S, at: where(), y: Math.round(scrollY), h: innerHeight});
addEventListener('mousemove', e => tell({ev: 'origin', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio}), {once: true});
addEventListener('input', e => {const t = e.target; S[t.dataset.id] = t.type == 'checkbox' ? t.checked : t.value; now()});
addEventListener('click', e => {const i = e.target.dataset?.id; if (i == 'save') S.saved++; if (i == 'end') S.end++; now()});
let rests; addEventListener('scroll', () => {clearTimeout(rests); rests = setTimeout(now, 120)}); addEventListener('load', now)
</script>"""
USER = r"""
import json, sys, tkinter as tk
r = tk.Tk(); r.title("Kullanıcının belgesi"); r.geometry("560x700+1300+60")
t = tk.Text(r, font=("Consolas", 12), wrap="char"); t.pack(fill="both", expand=True); t.focus_force()
def tell():
    print(json.dumps(t.get("1.0", "end-1c")), flush=True); r.after(100, tell)
r.after(300, tell); r.mainloop()
"""


def programs() -> list[tuple[str, Path]]:
    roots = [Path(os.environ[v]) for v in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(v)]
    ways = {"Chrome": "Google/Chrome/Application/chrome.exe", "Edge": "Microsoft/Edge/Application/msedge.exe", "Firefox": "Mozilla Firefox/firefox.exe"}
    return [(name, exe) for name, way in ways.items() for exe in [next((r / way for r in roots if (r / way).exists()), None)] if exe]


class Site:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        rows = self.rows

        class Answer(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                page = (FORM if self.path.startswith("/form") else START) + SCRIPT
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(page.encode())

            def do_POST(self) -> None:  # noqa: N802
                rows.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_a: Any) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def last(self, ev: str, page: str = "") -> dict[str, Any] | None:
        got = [r for r in list(self.rows) if r["ev"] == ev and page in r["page"]]
        return max(got, key=lambda r: r["no"]) if got else None


class User:
    """Somebody at work in a window of their own: real key presses, one about every 40 ms, and a pointer that never rests."""

    def __init__(self) -> None:
        import win32gui

        self.gui, self.text, self.typed, self.on = win32gui, "", "", threading.Event()
        self.p = subprocess.Popen([sys.executable, "-X", "utf8", "-c", USER], stdout=subprocess.PIPE, text=True, encoding="utf-8")  # noqa: S603
        threading.Thread(target=self._hear, daemon=True).start()
        self.window = until(lambda: win32gui.FindWindow(None, "Kullanıcının belgesi"), 30, "the user's window did not open")
        self.put: deque[tuple[int, int]] = deque(maxlen=40)
        self.away: dict[str, int] = {}
        self.looks = self.elsewhere = 0
        self.over = threading.Event()

    def _hear(self) -> None:
        for line in self.p.stdout or ():
            self.text = json.loads(line)

    def comes(self) -> None:
        """A click into their own window, as a person begins."""
        import win32api

        x, y = 1500, 300
        win32api.SetCursorPos((x, y))
        win32api.mouse_event(2, 0, 0)
        win32api.mouse_event(4, 0, 0)
        until(lambda: self.gui.GetForegroundWindow() == self.window, 5, "the user's window did not come to the front")
        for vk, up in ((0x11, 0), (0x23, 0), (0x23, 2), (0x11, 2)):  # Ctrl+End: they go on where they were
            win32api.keybd_event(vk, 0, up | (1 if vk == 0x23 else 0), 0)
        time.sleep(0.2)
        self.put.append((x, y))

    def works(self) -> None:
        self.over.clear()
        self.away, self.looks, self.elsewhere, self.typed = {}, 0, 0, ""
        self.before = self.text
        self.threads = [threading.Thread(target=t, daemon=True) for t in (self._type, self._watch)]
        for t in self.threads:
            t.start()

    def rests(self) -> None:
        self.over.set()
        for t in self.threads:
            t.join()
        time.sleep(0.6)

    def _type(self) -> None:
        import win32api

        for n, c in enumerate(itertools.cycle("abcdefghijklmnopqrstuvwxyz ")):
            if self.over.is_set():
                return
            vk = 0x20 if c == " " else ord(c.upper())
            win32api.keybd_event(vk, 0, 0, 0)
            win32api.keybd_event(vk, 0, 2, 0)
            self.typed += c
            if n % 3 == 0:
                at = (1400 + n * 7 % 300, 200 + n * 5 % 400)
                self.put.append(at)
                win32api.SetCursorPos(at)
            time.sleep(0.04)

    def _watch(self) -> None:
        import win32api

        while not self.over.is_set():
            front, at = self.gui.GetForegroundWindow(), win32api.GetCursorPos()
            self.looks += 1
            if front != self.window:
                name = self.gui.GetWindowText(front) if front else "(none)"
                self.away[name] = self.away.get(name, 0) + 1
            self.elsewhere += at not in list(self.put)
            time.sleep(0.001)


def until(what: Callable[[], Any], seconds: float, why: str) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := what():
            return got
        time.sleep(0.02)
    raise TimeoutError(why)


class Check:
    def __init__(self, out: Path) -> None:
        self.out, self.lines, self.failed, self.noticed = out, [], False, False

    def say(self, line: str) -> None:
        print(line, flush=True)
        self.lines.append(line)

    def expect(self, ok: Any, line: str) -> None:
        self.failed |= not ok
        self.say(("ok   " if ok else "FAIL ") + line)

    def shot(self, name: str) -> None:
        import mss
        import mss.tools

        with mss.mss() as s:
            pic = s.grab(s.monitors[1])
            mss.tools.to_png(pic.rgb, pic.size, output=str(self.out / f"{name}.png"))

    def run(self, only: str | None = None, times: int = 1) -> None:
        import win32api
        import win32con

        from alice.tools.computer import _dpi_aware

        _dpi_aware()
        mode = win32api.EnumDisplaySettings(None, win32con.ENUM_CURRENT_SETTINGS)
        mode.PelsWidth, mode.PelsHeight, mode.Fields = 1920, 1080, win32con.DM_PELSWIDTH | win32con.DM_PELSHEIGHT
        win32api.ChangeDisplaySettings(mode, 0)
        time.sleep(1)
        from alice.config import init_home, load_config

        init_home()
        cfg = Path(os.environ["ALICE_HOME"]) / "config.toml"
        cfg.write_text(re.sub(r"(?m)^background_mode = false", "background_mode = true", cfg.read_text(encoding="utf-8")), encoding="utf-8")
        self.config = load_config()
        found = [(n, exe) for n, exe in programs() if only in (None, n)] * times
        self.expect(found, f"browsers: {', '.join(dict.fromkeys(n for n, _ in found)) or 'none'}")
        site, user = Site(), User()
        try:
            for name, exe in found:
                try:
                    self.browser(name, exe, site, user)
                except Exception:  # noqa: BLE001 - the next browser is tried all the same
                    self.failed = True
                    self.say(f"FAIL {name}: {traceback.format_exc()}")
                    self.shot(f"{name}-error")
        finally:
            user.over.set()
            user.p.kill()

    def browser(self, name: str, exe: Path, site: Site, user: User) -> None:
        import win32gui

        from alice.modes import drive, policy
        from alice.tools import desktop, hands
        from alice.tools.base import ToolContext

        site.rows.clear()
        profile = Path(tempfile.mkdtemp(prefix=name, dir=HOME))
        if name == "Firefox":
            (profile / "user.js").write_text("".join(f'user_pref("{k}", {v});\n' for k, v in {
                "browser.aboutwelcome.enabled": "false", "browser.shell.checkDefaultBrowser": "false", "datareporting.policy.dataSubmissionEnabled": "false",
                "browser.startup.homepage_override.mstone": '"ignore"', "termsofuse.bypassNotification": "true", "browser.newtabpage.enabled": "false"}.items()))
            args = ["-profile", str(profile), "-no-remote", site.url]
        else:
            args = [f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", "--disable-features=msEdgeFirstRun", site.url]
        p = subprocess.Popen([str(exe), *args])  # noqa: S603
        try:
            def window() -> int:
                got: list[int] = []
                win32gui.EnumWindows(lambda h, _: got.append(h) if win32gui.IsWindowVisible(h) and "Haberler" in win32gui.GetWindowText(h) else None, None)
                return got[0] if got else 0
            its = until(window, 60, f"{name} did not open")
            win32gui.ShowWindow(its, 1)
            win32gui.MoveWindow(its, 20, 20, 1200, 900, True)
            time.sleep(2)
            import win32api

            for d in range(400):  # the user goes over the page and looks at it, as soon as it is there
                if site.last("origin"):
                    break
                win32api.SetCursorPos((400 + d % 60 * 5, 500 + d % 60))
                time.sleep(0.05)
            zero = until(lambda: site.last("origin"), 1, f"where {name}'s page lies is not known")
            time.sleep(1)
            user.comes()
            ctx = ToolContext(cwd=Path.cwd(), config=self.config, state={"agent": SimpleNamespace(cancel=threading.Event(), interjection=None, session=None)})
            policy.set_mode(ctx, "background")

            def at(thing: str) -> list[float]:
                x, y = until(lambda: site.last("now", "Kayıt"), 5, "the form says nothing")["at"][thing]
                s, _m = hands.the_screen()
                return [1000 * ((zero["y"] + y) * zero["k"] - s.top) / s.height, 1000 * ((zero["x"] + x) * zero["k"] - s.left) / s.width]

            def step(what: str, tool: Any, **args: Any) -> None:
                began = time.monotonic()
                try:
                    said = str(tool.run(ctx, **args).text)
                except Exception as e:  # noqa: BLE001 - what she is told is part of the result
                    said = f"{type(e).__name__}: {e}"
                self.say(f"     {name}, {what}: {time.monotonic() - began:.1f} s, {' '.join(said.split())[:260]}")
                time.sleep(0.4)

            def state(key: str) -> Any:
                return ((site.last("now", "Kayıt") or {}).get("state") or {}).get(key)

            def click(*things: str) -> list[dict[str, Any]]:
                return [{"do": "click", "points": [at(t)]} for t in things]

            if not self.noticed:  # would it be seen at all if the browser came to the front?
                user.works()
                time.sleep(0.5)
                win32gui.SetForegroundWindow(its)
                time.sleep(0.2)
                user.rests()
                self.noticed = bool(user.away)
                self.expect(self.noticed, f"a window that comes to the front is noticed ({user.away})")
                user.comes()
            user.works()
            try:
                step("open the site", desktop.Windows(), action="navigate", target=f"{site.url}/form", title=name)
                self.expect(site.last("now", "Kayıt"), f"{name}: the site is open in the user's browser")
                hand = hands.Hands()
                step("fill in the form", hand, steps=[*click("name"), {"do": "type", "text": NAME}, *click("mail"), {"do": "type", "text": MAIL}])
                step("write a note", hand, steps=[*click("note"), {"do": "type", "text": NOTE}])
                step("tick and send", hand, steps=click("news", "save"))
                self.shot(f"{name}-form")
                form = {k: state(k) for k in ("name", "mail", "note", "news", "saved")}
                self.expect(form == {"name": NAME, "mail": MAIL, "note": NOTE, "news": True, "saved": 1}, f"{name}: the form is filled in and sent once ({form})")
                middle = [500.0, at("name")[1]]
                for _ in range(6):
                    row = site.last("now", "Kayıt") or {}
                    if row["at"]["end"][1] < row["h"] - 30:
                        break
                    step("scroll", hand, steps=[{"do": "scroll", "points": [middle], "amount": 12}])
                step("press what is at the end", hand, steps=click("end"))
                self.expect(state("end") == 1, f"{name}: scrolled to the end and pressed there (at {(site.last('now', 'Kayıt') or {}).get('y')} px)")
                self.shot(f"{name}-end")
            finally:
                user.rests()
                drive.turn_over(ctx)
            got = user.text[len(user.before):]
            self.expect(got == user.typed, f"{name}: the user typed {len(user.typed)} letters and {len(got)} are in their window"
                        + ("" if got == user.typed else f": {got[-80:]!r} for {user.typed[-80:]!r}"))
            self.expect(not user.away, f"{name}: the user's window was in front in all of {user.looks} looks" + (f", but for {user.away}" if user.away else ""))
            self.expect(not user.elsewhere, f"{name}: the pointer was where the user put it ({user.elsewhere} looks elsewhere)")
        finally:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)  # noqa: S603, S607
            time.sleep(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="background")
    ap.add_argument("--only", help="one browser")
    ap.add_argument("--times", type=int, default=1, help="each browser so often, each time new")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    threading.Timer(600, lambda: os._exit(3)).start()
    c = Check(out)
    try:
        c.run(args.only, args.times)
    except Exception:  # noqa: BLE001
        c.failed = True
        c.say(traceback.format_exc())
    (out / "report.txt").write_text("\n".join(c.lines), encoding="utf-8")
    sys.stdout.flush()
    clear()
    os._exit(1 if c.failed else 0)


if __name__ == "__main__":
    main()
