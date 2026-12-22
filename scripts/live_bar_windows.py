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

Pictures of the whole screen go to OUT_FOLDER, and the measurements to OUT_FOLDER/report.txt. Exits with 1 when a check fails."""

from __future__ import annotations

import array
import base64
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import wave
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HOME = Path(tempfile.mkdtemp(prefix="alice-live-bar-"))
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
        self.words, self.reply = WORDS, "Tamam, açtım."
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
        code = (f"import sys, webview; webview.settings['REMOTE_DEBUGGING_PORT'] = {args!r}; "
                "from alice.app.live import window_main; sys.exit(window_main(sys.argv[1]))")
        self.proc = subprocess.Popen([sys.executable, "-c", code, self.url], cwd=ROOT)  # noqa: S603
        page = Page()
        until(lambda: page.run("typeof live === 'object' && live.one === true"), 20, "the page does not know the live model is on")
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

    def hear(self, page: Page, name: str, said: bytes, words: str = WORDS, reply: str = "Tamam, açtım.") -> None:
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
        until(lambda: len(self.sound) > 32000 * 8, 20, "the sound stopped")
        got = alike(bytes(self.sound), said)
        top = max(loudness(bytes(self.sound)))
        self.say(f"     {len(self.sound) / 32000:.1f} s arrived, loudest 20 ms {top:.4f}")
        self.expect(not page.run("plainMic"), f"{name}: the first way of opening the microphone worked")
        self.expect(got["same"] > 0.8 and got["level"] > 0.3, f"{name}: Gemini got the sentence {got}")
        seen = until(lambda: page.run("(!document.querySelector('#card').hidden && document.querySelector('#reply').innerText.trim()) || ''"), 10,
                     "no answer in the bar")
        self.expect(seen == reply, f"{name}: the answer to \"{words}\" is in the bar: {seen}")
        self.shot(f"answer-{name}")
        page.run("document.querySelector('#mic').click()")
        until(lambda: not page.run("live.listening || live.ear"), 5, "the microphone stayed on")
        self.expect(self.stt == 0, f"{name}: speech-to-text was never asked")

    def hear_in_a_hurry(self, page: Page, said: bytes) -> None:
        self.words, self.reply, self.hurry, self.answered = "merhaba", "Merhaba, buradayım.", True, False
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
                    self.hear(page, f"{rate}-{channels}", said, "merhaba", "Merhaba, buradayım.")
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
    threading.Timer(600, lambda: os._exit(3)).start()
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
    os._exit(1 if c.failed else 0)


if __name__ == "__main__":
    main()
