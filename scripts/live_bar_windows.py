"""ALICE Live's bar in its real window on Windows, with a microphone that plays a recorded Turkish sentence and a Gemini Live
that writes down what it hears (.github/workflows/live-bar-windows.yml). Nothing here reaches a real account or model.

    python scripts/live_bar_windows.py OUT_FOLDER

It opens the bar the way ALICE does (its own process, WebView2, no permission granted beforehand), presses the microphone in
it and checks, for a microphone of 48 kHz stereo, 44.1 kHz stereo and 16 kHz mono and in each of the bar's modes:

- nobody is asked for permission, and the sound flows;
- what Gemini gets is the sentence: the same length, loudness and shape as the recording, with no hole in it;
- speech-to-text is never asked;
- a press right after the last word, before any answer, does not throw the words away;
- a second press gives the microphone back, and the line in voice.log says what it was like.

Then the window itself, at 100 % and, where the display allows it, a larger scale, low and high on the screen, light and dark:

- the bar, the card and the menu are whole in every state: laid out inside the window, and inside the shape it is cut to;
- the bar's bottom edge never moves while the card opens and closes, and its height is the one it asked for;
- the keyboard goes back to the window the user is in now, not to the one the bar was opened over.

Pictures of the whole screen, and of every state side by side, go to OUT_FOLDER, and the measurements to OUT_FOLDER/report.txt. Exits with 1 when a check fails."""

from __future__ import annotations

import array
import base64
import json
import math
import os
import random
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import wave
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.temp_folders import clear, script_folder  # noqa: E402

HOME = script_folder("alice-live-bar-")
os.environ.update(ALICE_HOME=str(HOME), ALICE_KASA="0", ALICE_LANG=os.environ.get("SHOTS_LANG", "en"), GEMINI_API_KEY="test-0000")

from alice import feature_flags  # noqa: E402
from alice.app import live  # noqa: E402
from alice.app.server import AppServer, AppState  # noqa: E402
from alice.config import alice_home  # noqa: E402
from alice.voice import one_model  # noqa: E402
from tests.conftest import FakeProvider, make_config  # noqa: E402
from tests.test_one_model import Service, heard, picture  # noqa: E402

VOICE = ROOT / "tests" / "fixtures" / "voice" / "alisveris.wav"
WORDS = "alışveriş listesini aç"
PORT = 9333


# ---------------------------------------------------------------------------------------------- the microphone
def microphone(rate: int, channels: int) -> Path:
    """A recording of a second of quiet, the sentence, and quiet: what the browser plays as its microphone, once."""
    with wave.open(str(VOICE)) as w:
        src = array.array("h", w.readframes(w.getnframes()))
    n = int(len(src) * rate / 16000)
    out = array.array("h")
    for i in range(n):  # straight lines between the samples
        x = i * 16000 / rate
        j = int(x)
        v = src[j] + (src[min(j + 1, len(src) - 1)] - src[j]) * (x - j)
        out.extend([int(v)] * channels)
    path = HOME / f"mic-{rate}-{channels}.wav"
    with wave.open(str(path), "wb") as w:
        w.setparams((channels, 2, rate, 0, "NONE", ""))
        noise = random.Random(1)  # noqa: S311 - a room is never quite silent; nothing but zeros is a broken microphone
        room = array.array("h", [noise.randint(-60, 60) for _ in range(channels * rate)]).tobytes()
        w.writeframes(room * 3 + out.tobytes() + room * 40)
    return path


def loudness(pcm: bytes, step: int = 320) -> list[float]:
    """The sound's level every 20 ms (16 kHz)."""
    a = array.array("h", pcm[:len(pcm) // 2 * 2])
    return [math.sqrt(sum(v * v for v in a[i:i + step]) / step) / 32768 for i in range(0, len(a) - step, step)]


def alike(got: bytes, said: bytes) -> dict[str, float]:
    """Where in `got` the sentence is, how much its rise and fall is the same (1 = the same), and how loud it is."""
    a, b = loudness(got), loudness(said)
    best = {"same": 0.0, "at": 0.0, "level": 0.0}
    mb = sum(b) / len(b)
    db = [v - mb for v in b]
    nb = math.sqrt(sum(v * v for v in db))
    for i in range(0, max(1, len(a) - len(b) + 1)):
        part = a[i:i + len(b)]
        if len(part) < len(b):
            break
        ma = sum(part) / len(part)
        da = [v - ma for v in part]
        na = math.sqrt(sum(v * v for v in da))
        c = sum(x * y for x, y in zip(da, db)) / (na * nb) if na else 0.0
        if c > best["same"]:
            best = {"same": round(c, 3), "at": round(i * 0.02, 2), "level": round(ma / mb, 2)}
    return best


# ---------------------------------------------------------------------------------------------- the bar's page
class Page:
    """The bar's own page over the browser's debugging port."""

    def __init__(self) -> None:
        from websockets.sync.client import connect

        end, seen = time.monotonic() + 45, ""
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=2) as r:  # noqa: S310 - this computer
                    all_of = json.load(r)
                seen = json.dumps([(p.get("type"), p.get("url", "").split("?")[0]) for p in all_of])
                pages = [p for p in all_of if "/live" in p.get("url", "") and p.get("webSocketDebuggerUrl")]
                if pages:
                    break
            except OSError as e:
                seen = f"{type(e).__name__}: {e}"
            if time.monotonic() > end:
                raise TimeoutError(f"the bar's page did not open ({seen})")
            time.sleep(0.3)
        self.ws, self.n = connect(pages[0]["webSocketDebuggerUrl"], max_size=None, proxy=None), 0

    def run(self, js: str, timeout: float = 20) -> Any:
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": "Runtime.evaluate", "params": {
            "expression": js, "awaitPromise": True, "returnByValue": True, "userGesture": True}}))
        end = time.monotonic() + timeout
        while True:
            m = json.loads(self.ws.recv(timeout=max(0.1, end - time.monotonic())))
            if m.get("id") == self.n:
                got = m.get("result", {})
                if "exceptionDetails" in got:
                    raise RuntimeError(json.dumps(got["exceptionDetails"])[:600])
                return got.get("result", {}).get("value")


def until(what: Any, seconds: float, why: str) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(0.1)
    raise TimeoutError(why)


# ---------------------------------------------------------------------------------------------- the checks
class Check:
    def __init__(self, out: Path) -> None:
        self.out, self.lines, self.failed = out, [], False
        self.sound = bytearray()
        self.stt = 0

        def service(m: dict[str, Any], ws: Service) -> None:
            data = m.get("realtimeInput", {}).get("audio", {}).get("data")
            if data:
                self.sound += base64.b64decode(data)
            if data or m.get("realtimeInput", {}).get("audioStreamEnd"):
                if not self.answered and (len(self.sound) > 32000 * 7 if not self.hurry else not data):
                    self.answered = True
                    # a greeting is answered too, and a written answer counts before the service would have spoken it to its end
                    ws.say(heard(self.words), {"serverContent": {"outputTranscription": {"text": self.reply}}},
                           {"serverContent": {"generationComplete": True}})

        self.answered, self.hurry = False, False  # hurry: it answers only what the user has pressed the button after
        self.words, self.reply = WORDS, "Tamam, seni duydum."
        one_model.ScreenSession._open = lambda s: (setattr(s, "model", "one-model fake"), Service(service))[1]  # type: ignore[method-assign]
        one_model.ScreenSession.grab = staticmethod(picture)  # type: ignore[assignment]
        real = feature_flags.enabled
        feature_flags.enabled = lambda name, *a, **k: name == "background_mode" or real(name, *a, **k)  # type: ignore[assignment]
        cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
        cfg.data.setdefault("live", {})["one_model"] = True
        self.state = AppState(cfg, HOME, "auto", provider_factory=lambda pc: FakeProvider("a", []))

        def transcribe(data: bytes, filename: str) -> str:
            self.stt += 1
            return "speech-to-text was asked"

        self.state.transcribe = transcribe  # type: ignore[method-assign]
        self.srv = AppServer(self.state, port=0).start()
        token, port = self.state.token, int(self.srv.url.split(":")[2].split("/")[0])
        self.url = f"http://127.0.0.1:{port}/live?t={token}"
        self.proc: subprocess.Popen[bytes] | None = None

    def say(self, line: str) -> None:
        print(line, flush=True)
        self.lines.append(line)

    def expect(self, ok: Any, line: str) -> None:
        self.failed |= not ok
        self.say(("ok   " if ok else "FAIL ") + line)

    def open(self, mic: Path) -> Page:
        # pywebview writes this setting at the end of the browser's arguments; WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS does not
        # count beside its own ones
        args = (f"{PORT} --remote-allow-origins=* --use-fake-device-for-media-stream "
                "--disable-features=ElasticOverscroll,AudioServiceSandbox,AudioServiceOutOfProcess --no-sandbox "
                f"--use-file-for-fake-audio-capture={mic}%noloop")
        # The bar's own process, as live.window_command starts it
        code = (f"import sys, traceback, webview\nwebview.settings['REMOTE_DEBUGGING_PORT'] = {args!r}\n"
                "from alice.app import live as L\nreal, under = L.WindowApi._to_the_users_window, L._window_under\n"
                "def told(self):\n"  # give_back never raises: what went wrong is said here
                "    try:\n        got = real(self)\n"
                "        print('     the bar: under it', under(int(self._window.native.Handle.ToInt64())), 'gave back', got, flush=True)\n"
                "        return got\n"
                "    except Exception:\n        traceback.print_exc()\n        raise\n"
                "L.WindowApi._to_the_users_window = told\nsys.exit(L.window_main(sys.argv[1]))")
        self.proc = subprocess.Popen([sys.executable, "-c", code, self.url], cwd=ROOT)  # noqa: S603
        page = Page()
        until(lambda: page.run("typeof live === 'object' && live.one === true"), 20, "the page does not know the live model is on")
        # one file that is turned away, and there is no picture, or no answer is ever drawn (#1696)
        gone = page.run("""[['marked', typeof marked], ['DOMPurify', typeof DOMPurify], ['i18n', typeof i18nApply], ['window-api', typeof winApi]].filter((x) => x[1] === 'undefined').map((x) => x[0])
          .concat([...document.images].filter((i) => i.src && i.complete && !i.naturalWidth).map((i) => i.src.split('?')[0]))""")
        if gone:
            self.expect(False, f"every file of the page arrived: {gone} did not")
        return page

    def close(self) -> None:
        if self.proc is not None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True)  # noqa: S603, S607
            self.proc.wait(10)
            self.proc = None
            time.sleep(1)

    def shot(self, name: str) -> None:
        from PIL import ImageGrab

        ImageGrab.grab().save(self.out / f"{name}.png")

    def hear(self, page: Page, name: str, said: bytes, words: str = WORDS, reply: str = "Tamam, seni duydum.") -> None:
        self.words, self.reply = words, reply
        self.sound.clear()
        self.answered = False
        page.run("document.querySelector('#mic').click()")
        try:
            until(lambda: page.run("live.ear"), 10, "")
        except TimeoutError:
            self.expect(False, f"{name}: the microphone opened ({page.run('JSON.stringify([live.listening, live.micNote, live.note, live.phase])')})")
            self.shot(f"failed-{name}")
            return
        self.expect(True, f"{name}: the microphone opened and nobody was asked")
        time.sleep(1)
        self.shot(f"listening-{name}")
        seen = until(lambda: page.run("(!document.querySelector('#card').hidden && document.querySelector('#reply').innerText.trim()) || ''"), 25,
                     "no answer in the bar")  # looked for first: a short answer leaves after five seconds
        self.shot(f"answer-{name}")
        until(lambda: len(self.sound) > 32000 * 8, 20, "the sound stopped")
        got = alike(bytes(self.sound), said)
        top = max(loudness(bytes(self.sound)))
        self.say(f"     {len(self.sound) / 32000:.1f} s arrived, loudest 20 ms {top:.4f}")
        self.expect(not page.run("plainMic"), f"{name}: the first way of opening the microphone worked")
        self.expect(got["same"] > 0.8 and got["level"] > 0.3, f"{name}: Gemini got the sentence {got}")
        self.expect(seen == reply, f"{name}: the answer to \"{words}\" is in the bar: {seen}")
        page.run("document.querySelector('#mic').click()")
        until(lambda: not page.run("live.listening || live.ear"), 5, "the microphone stayed on")
        self.expect(self.stt == 0, f"{name}: speech-to-text was never asked")

    def hear_in_a_hurry(self, page: Page, said: bytes) -> None:
        self.words, self.reply, self.hurry, self.answered = "merhaba", "Merhaba, hoş geldin.", True, False
        self.sound.clear()
        page.run("document.querySelector('#mic').click()")
        until(lambda: len(self.sound) > 32000 and page.run("live.hears.state === 'hearing'"), 15, "nobody was heard")
        time.sleep(len(said) / 32000)
        page.run("document.querySelector('#mic').click()")
        until(lambda: not page.run("live.listening || live.ear"), 5, "the microphone stayed on")
        self.shot("pressed-again")
        seen = until(lambda: page.run("(!document.querySelector('#card').hidden && document.querySelector('#reply').innerText.trim()) || ''"), 10,
                     "what was said before the press got no answer")
        self.expect(seen == self.reply, f"pressed again right after the words: they are answered: {seen}")
        self.expect(alike(bytes(self.sound), said)["same"] > 0.8, "pressed again right after the words: Gemini got the sentence")
        self.hurry = False

    # -------------------------------------------------------------------------------------- the window and its parts
    # state -> what the page is told; the same words as scripts/ui_shots.mjs, in the language most of its users read
    SCENES = {
        "idle": "",
        "menu": "document.querySelector('#mode').click();",
        "listening": "L.ear = L.listening = true; L.phase = 'listening';",
        "hearing": "L.ear = L.listening = true; L.phase = 'listening'; L.hears = { state: 'hearing', said: 'merhaba, alışveriş listesini aç' };",
        "deaf": "L.ear = L.listening = true; L.phase = 'listening'; L.deaf = 'stopped';",
        "behind": "L.ear = L.listening = true; L.phase = 'listening'; L.deaf = 'behind';",
        "acting": "h.user({}); L.busy = true; h.tool_start({ id: 't', name: 'reflex', summary: '{\"goal\": \"alışveriş listesini aç\"}' });",
        "asking": "h.user({}); L.busy = true; h.permission({ id: 'p' + performance.now(), name: 'safety_gate', summary: 'Mail: iletiyi selin@example.com adresine gönder', seconds: 10, pill: true });",
        "answer": "h.stream_end({ text: 'Merhaba, buradayım.' }); L.phase = 'done';",
        "long": "h.stream_end({ text: '**Yarın:**\\n\\n* 09:30 Ekip toplantısı\\n* 11:00 Diş hekimi\\n* 14:00 Selin ile bütçe görüşmesi\\n* 16:30 Paketi al\\n\\n' + 'Aradaki zaman öğle yemeğine yeter. '.repeat(14) }); L.phase = 'done';",
        "plan": "L.mode = 'dry_run'; h.tool_end({ id: 't', name: 'reflex', card: { kind: 'next_step', recap: 'x\\n1. Spotify uygulamasını aç\\n2. lofi ara\\n3. İlk listeyi çal', options: ['Run live', 'Cancel'] } });",
        "taken": "h.user({}); L.busy = L.taken = L.paused = true; L.phase = 'taken';",
        "microphone": "L.micNote = { title: 'Mikrofon (Realtek(R) Audio) ses vermiyor', text: 'Kapalı olmadığına ve Windows ses ayarlarında seçili giriş olduğuna bak.' };",
        "error": "h.info({ level: 'err', text: 'Gemini Live: bağlantı reddedildi' });",
    }
    RESET = """const { handlers: h, live: L, draw } = window.LIVE;
      Object.assign(L, { mode: 'drive', phase: 'idle', busy: false, taken: false, paused: false, steps: [], reply: '', replyErr: false, ask: null,
        choice: null, plan: null, cardHidden: false, listening: false, ear: false, hears: { state: '', said: '' }, micNote: null, deaf: '', note: '',
        privacyOpen: false, commands: null, attached: null });
      if (!document.querySelector('#menu').hidden) document.querySelector('#mode').click();"""

    @staticmethod
    def window() -> int:
        import ctypes

        return int(ctypes.windll.user32.FindWindowW(None, "ALICE Live") or 0)  # type: ignore[attr-defined]

    @staticmethod
    def rect(hwnd: int) -> tuple[int, int, int, int]:
        import ctypes
        from ctypes import wintypes

        r = wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))  # type: ignore[attr-defined]
        return r.left, r.top, r.right, r.bottom

    def scene(self, page: Page, name: str, theme: str, where: str) -> Any:
        """Draw one state, check that all of it can be seen, and give its picture."""
        import ctypes

        from PIL import ImageGrab

        from alice.app import live

        live.set_live_mode(self.state, "dry_run" if name == "plan" else "drive")  # the bar reads the mode again as it shows it
        page.run(f"(() => {{ document.documentElement.dataset.theme = '{theme}'; {self.RESET}; draw(); {self.SCENES[name]} draw(); }})()")
        time.sleep(0.9)
        hwnd = self.window()
        left, top, right, bottom = self.rect(hwnd)
        got = page.run("""(() => { const all = ['shell', 'bar', 'card', 'menu'].map((id) => document.getElementById(id)).filter((n) => n.offsetHeight);
          return { inner: [innerWidth, innerHeight], ratio: devicePixelRatio, over: all.map((n) => n.scrollHeight - n.clientHeight), soft, tall, down: root.dataset.down,
            parts: all.map((n) => { const r = n.getBoundingClientRect(); return [n.id, r.left, r.top, r.right, r.bottom]; }) }; })()""")
        w, h = got["inner"]
        bad = [p for p in got["parts"] if p[1] < 0 or p[2] < 0 or p[3] > w + 0.5 or p[4] > h + 0.5]
        shell, bar, *up = got["parts"]
        for p in up:  # one surface: as wide as the bar, and nothing of the desktop between them
            if abs(p[1] - bar[1]) > 0.5 or abs(p[3] - bar[3]) > 0.5 or min(abs(p[4] - bar[2]), abs(bar[4] - p[2])) > 0.5:
                bad.append([p[0], "apart from the bar"])
        if abs((shell[4] - shell[2]) - sum(p[4] - p[2] for p in got["parts"][1:])) > 1:
            bad.append(["shell", "taller than what is in it"])
        # and the shape the window is cut to, if it is, has the middle of each edge of each part
        rgn = ctypes.windll.gdi32.CreateRectRgn(0, 0, 0, 0)  # type: ignore[attr-defined]
        whole = not ctypes.windll.user32.GetWindowRgn(hwnd, rgn)  # type: ignore[attr-defined]
        k = got["ratio"]
        for pid, x0, y0, x1, y1 in got["parts"]:
            for x, y in (((x0 + x1) / 2, y0 + 2), ((x0 + x1) / 2, y1 - 2), (x0 + 2, (y0 + y1) / 2), (x1 - 2, (y0 + y1) / 2)):
                if not whole and not ctypes.windll.gdi32.PtInRegion(rgn, int(x * k), int(y * k)):  # type: ignore[attr-defined]
                    bad.append([pid, "cut at", round(x), round(y)])
        ctypes.windll.gdi32.DeleteObject(rgn)  # type: ignore[attr-defined]
        self.bottoms.add(round(top + bar[4] * k))
        self.expect(not bad, f"{where} {theme} {name}: whole ({right - left}x{bottom - top} at {left},{top}, page {w}x{h}"
                             f"{', see-through' if got['soft'] else ', cut'}{', opens down' if got.get('down') == 'true' and up else ''}"
                             f"{', scrolls ' + str(got['over']) if any(v > 2 for v in got['over']) else ''}){' ' + json.dumps(bad) if bad else ''}")
        return ImageGrab.grab((max(0, left - 16), max(0, top - 16), right + 16, bottom + 16))

    def looks(self, where: str, themes: tuple[str, ...] = ("dark",), high: bool = False) -> None:
        """Every state in one window, one after the other."""
        import ctypes

        from PIL import Image

        page = self.open(microphone(48000, 2))
        try:
            time.sleep(1)
            if high:
                left, _top, _right, _bottom = self.rect(self.window())
                ctypes.windll.user32.SetWindowPos(self.window(), None, left, 260, 0, 0, 0x0001 | 0x0004 | 0x0010)  # type: ignore[attr-defined]
                time.sleep(0.3)
            self.bottoms: set[int] = set()
            for theme in themes:
                shots = [(name, self.scene(page, name, theme, where)) for name in self.SCENES]
                half = [shots[:3], shots[3:9], shots[9:]]
                sheet = Image.new("RGB", (sum(max(i.width for _, i in c) for c in half), max(sum(i.height for _, i in c) for c in half)), "#888")
                x = 0
                for column in half:
                    y = 0
                    for _name, img in column:
                        sheet.paste(img, (x, y))
                        y += img.height
                    x += max(i.width for _, i in column)
                sheet.save(self.out / f"looks-{where}-{theme}.png")
            if where == "low":
                self.backdrop()
                self.taken_anywhere(page)
                self.moving(page)
            self.expect(len(self.bottoms) == 1, f"{where}: the bar stays where it is ({sorted(self.bottoms)})")
        finally:
            self.close()

    def backdrop(self) -> None:
        """Windows is dark here (the workflow sets it): no square round the bar, also after a Windows setting has changed."""
        import ctypes

        def kind() -> int:
            v = ctypes.c_int()
            ctypes.windll.dwmapi.DwmGetWindowAttribute(self.window(), 38, ctypes.byref(v), 4)  # type: ignore[attr-defined]
            return v.value

        before = kind()
        ctypes.windll.user32.SendNotifyMessageW(0xFFFF, 0x001A, 0, "ImmersiveColorSet")  # type: ignore[attr-defined]  # WM_SETTINGCHANGE
        time.sleep(1.5)
        self.expect(before == kind() == 1, f"no backdrop behind the bar on a dark Windows ({before}, after a change {kind()})")

    def taken_anywhere(self, page: Page) -> None:
        """The real mouse takes the bar at its parts, with either button, and it goes along; a button taken is not pressed."""
        import ctypes

        user = ctypes.windll.user32  # type: ignore[attr-defined]
        page.run(f"(() => {{ {self.RESET}; draw(); }})()")
        time.sleep(0.5)
        for name, spot, right in (("her picture", "#mode", True), ("the line", "#q", True), ("the microphone", "#mic", True), ("the microphone", "#mic", False),
                                  ("the bar", "#bar", False), ("an open menu", ".lv-it", True)):
            if name == "an open menu":
                page.run("document.querySelector('#mode').click()")
                time.sleep(0.7)
            x, y, k = page.run(f"(() => {{ const r = document.querySelector('{spot}').getBoundingClientRect(); return ["
                               + ("r.left + 52" if spot == "#bar" else "r.left + r.width / 2") + ", r.top + r.height / 2, devicePixelRatio]; })()")
            left, top, _r, _b = self.rect(self.window())
            at = [round(left + x * k), round(top + y * k)]
            down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
            for back in (1, -1):  # there, and back to where it was
                user.SetCursorPos(*at)
                time.sleep(0.1)
                user.mouse_event(down, 0, 0, 0, 0)
                for _ in range(10):
                    at = [at[0] - 9 * back, at[1] - 6 * back]
                    user.SetCursorPos(*at)
                    time.sleep(0.03)
                time.sleep(0.2)
                user.mouse_event(up, 0, 0, 0, 0)
                time.sleep(0.4)
                if back == 1:
                    gone = [a - b for a, b in zip(self.rect(self.window())[:2], (left, top))]
            pressed = page.run("[L.listening, L.ear, !document.querySelector('#menu').hidden]".replace("L.", "window.LIVE.live."))
            want = [False, False, name == "an open menu"]
            ok = abs(gone[0] + 90) <= 2 and abs(gone[1] + 60) <= 2 and [bool(p) for p in pressed] == want
            self.expect(ok, f"taken at {name} with the {'right' if right else 'left'} button: it moved by {gone}, pressed {pressed}")
        page.run(f"(() => {{ {self.RESET}; draw(); }})()")
        time.sleep(0.5)

    def moving(self, page: Page) -> None:
        """The menu while it opens and while it closes, picture by picture: does the bar stay, is anything there for a moment?"""
        from PIL import Image, ImageGrab

        less = page.run("matchMedia('(prefers-reduced-motion: reduce)').matches")
        self.say(f"     less motion asked for: {less}")
        page.run(f"(() => {{ {self.RESET}; draw(); }})()")
        time.sleep(0.6)
        left, _top, right, bottom = self.rect(self.window())
        frames = []
        for _ in range(2):
            t0 = time.monotonic()
            page.run("document.querySelector('#mode').click()")
            while time.monotonic() - t0 < 0.45:
                frames.append((time.monotonic() - t0, ImageGrab.grab((left - 8, bottom - 610, right + 8, bottom + 8))))
        self.say("     opening and closing, pictures at " + " ".join(f"{t * 1000:.0f}" for t, _ in frames) + " ms")
        small = [f.resize((f.width // 3, f.height // 3), Image.LANCZOS) for _, f in frames[:32]]
        sheet = Image.new("RGB", (8 * small[0].width, -(-len(small) // 8) * small[0].height), "#888")
        for i, f in enumerate(small):
            sheet.paste(f, (i % 8 * f.width, i // 8 * f.height))
        sheet.save(self.out / "moving.png")
        page.run("document.querySelector('#mode').click()")
        time.sleep(0.5)
        tall, text = page.run("""(async () => { document.querySelector('#mode').click(); await new Promise((r) => setTimeout(r, 80));
          return [topBox.offsetHeight, topBox.innerText.length]; })()""")
        self.expect(less or (tall > 0 and text > 0), f"the menu goes back into the bar with its rows on it ({tall} px, {text} letters)")

    def keyboard(self) -> None:
        """Opened over one window, used over another: the keyboard goes to the second."""
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        code = "import sys, tkinter as tk; r = tk.Tk(); r.title(sys.argv[1]); r.geometry(sys.argv[2]); r.after(60000, r.destroy); r.mainloop()"
        rows = [subprocess.Popen([sys.executable, "-c", code, t, g]) for t, g in (("First window", "500x300+20+20"), ("Second window", "500x300+90+90"))]  # noqa: S603

        def bring(title: str) -> int:
            hwnd = int(until(lambda: user32.FindWindowW(None, title), 15, f"{title} did not open"))
            user32.keybd_event(0x12, 0, 0, 0)  # a key press by the user lets the next program take the front
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.5)
            return hwnd

        try:
            bring("First window")
            page = self.open(microphone(48000, 2))
            second = bring("Second window")
            bring("ALICE Live")
            from alice.app import live_attach

            under = live_attach.front_window()
            self.say(f"     in front before: {user32.GetForegroundWindow() == self.window()}, under it: {under.title if under else None!r}")
            t0 = time.monotonic()
            got = page.run("winApi().give_back()")
            took, front = time.monotonic() - t0, int(user32.GetForegroundWindow() or 0)
            name = ctypes.create_unicode_buffer(200)
            user32.GetWindowTextW(front, name, 200)
            self.say(f"     gave back: {got} in {took:.2f} s, now in front: {name.value!r}")
            self.expect(front == second, "after a request the window the user is in comes to the front, not the one the bar was opened over")
        finally:
            self.close()
            for p in rows:
                p.kill()

    def larger(self) -> int:
        """The display's scale one or two steps up, without signing out (what Settings > Display does); 0 = it can't."""
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        paths, modes = ctypes.c_uint32(), ctypes.c_uint32()
        if user32.GetDisplayConfigBufferSizes(2, ctypes.byref(paths), ctypes.byref(modes)):
            return 0
        path, mode = (ctypes.c_byte * (72 * paths.value))(), (ctypes.c_byte * (64 * modes.value))()
        if user32.QueryDisplayConfig(2, ctypes.byref(paths), path, ctypes.byref(modes), mode, None):
            return 0
        low, high, source = (int.from_bytes(bytes(path)[i:i + 4], "little") for i in (0, 4, 8))
        have = (ctypes.c_int32 * 8)(-3, 32, 0, 0, 0, 0, 0, 0)
        for box in (have,):
            ctypes.memmove(ctypes.byref(box, 8), (ctypes.c_uint32 * 3)(low, high, source), 12)
        if user32.DisplayConfigGetDeviceInfo(have):
            return 0
        least, now, most = have[5], have[6], have[7]
        self.say(f"     display scale steps: from {least} to {most}, now {now}")
        if most <= now:
            return 0
        want = (ctypes.c_int32 * 6)(-4, 24, 0, 0, 0, min(most, now + 2))
        ctypes.memmove(ctypes.byref(want, 8), (ctypes.c_uint32 * 3)(low, high, source), 12)
        if user32.DisplayConfigSetDeviceInfo(want):
            return 0
        time.sleep(3)
        return int(user32.GetDpiForSystem())

    def windows(self) -> None:
        import ctypes

        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # type: ignore[attr-defined]
        os.environ["ALICE_LANG"] = "tr"  # the longer words
        # a Windows server has its animations off, and what opens is then simply there
        ctypes.windll.user32.SystemParametersInfoW(0x1043, 0, ctypes.c_void_p(1), 3)  # type: ignore[attr-defined]
        self.say(f"     screen {ctypes.windll.user32.GetSystemMetrics(0)}x{ctypes.windll.user32.GetSystemMetrics(1)}")  # type: ignore[attr-defined]
        self.looks("low")
        self.looks("high", ("light",), high=True)
        try:
            self.keyboard()
        except TimeoutError as e:
            self.expect(False, f"keyboard: {e}")
        if self.larger():
            self.looks("scaled", ("dark",))
        else:
            self.say("     a larger scale could not be set on this display")

    # What the browser's own cleaning does to the voice: the settings the bar used to ask for beside today's
    CLEANING = """(async (audio) => {
      const s = await navigator.mediaDevices.getUserMedia({ audio }), c = new AudioContext({ sampleRate: 16000 });
      await c.audioWorklet.addModule("/static/mic-worklet.js");
      const n = new AudioWorkletNode(c, "mic-pieces"), got = [];
      n.port.onmessage = (e) => { if (e.data.pcm) got.push(new Uint8Array(e.data.pcm)); };
      c.createMediaStreamSource(s).connect(n);
      await new Promise((r) => setTimeout(r, 7000));
      const set = s.getAudioTracks()[0].getSettings();
      s.getTracks().forEach((t) => t.stop()); c.close();
      let bin = ""; for (const p of got) for (const b of p) bin += String.fromCharCode(b);
      return { pcm: btoa(bin), set };
    })"""

    def run(self) -> None:
        with wave.open(str(VOICE)) as w:
            said = w.readframes(w.getnframes())
        self.say(f"the sentence: {len(said) / 32000:.2f} s")
        for rate, channels in ((48000, 2), (44100, 2), (16000, 1)):
            page = self.open(microphone(rate, channels))
            try:
                if rate == 48000:
                    self.hear(page, f"{rate}-{channels}", said, "merhaba", "Merhaba, hoş geldin.")
                else:
                    self.hear(page, f"{rate}-{channels}", said)
            finally:
                self.close()
        for mode in ("guide", "dry_run", "background"):
            live.set_live_mode(self.state, mode)
            page = self.open(microphone(48000, 2))
            try:
                self.hear(page, mode, said)
            finally:
                self.close()
        live.set_live_mode(self.state, "drive")
        page = self.open(microphone(48000, 2))
        try:
            self.hear_in_a_hurry(page, said)
        finally:
            self.close()
        self.windows()
        for name, want in (("today", "true"), ("before", '{ echoCancellation: { ideal: "all" }, noiseSuppression: true, autoGainControl: true }')):
            page = self.open(microphone(48000, 2))
            try:
                got = page.run(f"{self.CLEANING}({want})", 30)
                self.say(f"     cleaning {name}: {alike(base64.b64decode(got['pcm']), said)} {json.dumps(got['set'])}")
            except Exception as e:  # noqa: BLE001 - only a measurement
                self.say(f"     cleaning {name}: {type(e).__name__}: {str(e)[:300]}")
            finally:
                self.close()


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "live-bar")
    out.mkdir(parents=True, exist_ok=True)
    threading.Timer(900, lambda: os._exit(3)).start()
    c = Check(out)
    try:
        c.run()
    except Exception:  # noqa: BLE001
        c.failed = True
        c.say(traceback.format_exc())
        try:
            c.shot("error")
        except Exception:  # noqa: BLE001
            pass
    finally:
        c.close()
        log = alice_home() / "voice.log"
        c.say("voice.log:\n" + (log.read_text(encoding="utf-8")[-6000:] if log.exists() else "(none)"))
        (out / "report.txt").write_text("\n".join(c.lines), encoding="utf-8")
    sys.stdout.flush()
    clear()
    os._exit(1 if c.failed else 0)


if __name__ == "__main__":
    main()
