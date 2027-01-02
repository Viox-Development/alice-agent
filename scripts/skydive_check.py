"""The Skydive video's requests, said to ALICE Live and done on a real desktop, without a real model.

    python scripts/skydive_check.py [folder]

scripts/hands_check.py asks whether the hands work. This asks whether a request gets to them and back: the words go into
the bar's open microphone, a stand-in for Gemini Live answers with the tool calls a good model would make, and everything
between is ALICE's own: the bar's session, the turn, the permission mode people have (auto), the gates, the mouse and the
keyboard, and the screen that goes back with each result. A practice window tells what really reached it.

What a stand-in can't show: whether the real model hears the sentence, picks these steps and sees where things are.
"""

from __future__ import annotations

import base64
import io
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from tests.temp_folders import clear, script_folder  # noqa: E402

HOME = script_folder("alice-skydive-")
os.environ.update(ALICE_HOME=str(HOME), ALICE_KASA="0", ALICE_LANG="tr", GEMINI_API_KEY="test-0000")

import hands_check  # noqa: E402

from alice.app.server import AppState  # noqa: E402
from alice.voice import live_models, one_model, one_model_bar  # noqa: E402
from tests.conftest import FakeProvider, make_config  # noqa: E402
from tests.test_one_model import LOUD, QUIET, Service, heard, says  # noqa: E402

Rows = list[dict[str, Any]]
Brain = Callable[[], Iterator[Any]]


class Gate:
    """Everything the microphone brings is speech or silence as it is."""

    def feed(self, frame: bytes) -> list[bytes]:
        return [frame]


class Live:
    """ALICE Live with its microphone open. `ask(words, brain)`: the brain yields what the model answers (a list of
    (tool, arguments), or a text to end with) and is given the results of the step before."""

    def __init__(self) -> None:
        cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
        cfg.data.setdefault("live", {})["one_model"] = True
        cfg.data["voice"] = {**cfg.data.get("voice", {}), "live_fillers": False}
        live_models.look = lambda key: None  # type: ignore[assignment]
        one_model_bar.voice_gate = lambda cfg, log=None: Gate()  # type: ignore[assignment]
        self.ws = Service(self._on)
        self.last: Any = ""  # its last answer, given again when ALICE sends it back
        self.quiet: Rows = []  # results nobody is to answer yet: the screen they left comes right behind them

        def opened(s: Any) -> Any:
            s.model = "one-model stand-in"
            if self.ws.closed:
                self.ws = Service(self._on)
            return self.ws
        one_model.ScreenSession._open = opened  # type: ignore[method-assign]
        self.st = AppState(cfg, HOME, "auto", provider_factory=lambda pc: FakeProvider("a", ["the main model was asked"]))
        self.chat = self.st.live_chat()
        self.brain: Iterator[Any] | None = None
        self.results: Rows = []
        self.n, self.told = 0, 0.0
        self.sounds: queue.Queue[bytes] = queue.Queue()
        got = self.st.live_voice.start(open_mic=True, one=True, rate=16000)
        assert got.get("open"), got
        self.tid = got["id"]
        threading.Thread(target=self._mic, daemon=True).start()

    def _mic(self) -> None:
        while True:
            try:
                frame = self.sounds.get_nowait()
            except queue.Empty:
                frame = QUIET
            self.st.live_voice.mic(self.tid, frame)
            time.sleep(0.1)

    def _with_its_picture(self, m: dict[str, Any]) -> Rows:
        """The results this message brings the pictures of, with the pictures in them ([] = it is another message)."""
        if "clientContent" not in m:  # the microphone goes on in between
            return []
        rows, self.quiet = self.quiet, []
        shown = [p for t in (m.get("clientContent") or {}).get("turns") or [] for p in t["parts"] if "inlineData" in p]
        if not rows or not shown:
            return []
        rows[-1]["parts"] = shown
        return rows

    def _on(self, m: dict[str, Any], _ws: Any) -> None:
        if rows := self._with_its_picture(m):
            self.ws.say({"serverContent": {"turnComplete": True}})  # the service first ends the answer the picture cut short
            if self.brain is not None:
                threading.Thread(target=self._go, args=(rows,), daemon=True).start()
            return
        if (m.get("clientContent") or {}).get("turnComplete") and self.last:
            self.ws.say(says(self.last))  # "are you sure?": this model is, for the practice window shows nothing
        if "toolResponse" in m:
            rows = m["toolResponse"]["functionResponses"]
            self.results += rows
            if all(r.get("scheduling") == "SILENT" for r in rows):
                self.quiet = rows
            elif self.brain is not None:
                threading.Thread(target=self._go, args=(rows,), daemon=True).start()

    def _go(self, rows: Rows | None) -> None:
        brain = self.brain
        try:
            answer = brain.send(rows) if brain is not None else None  # type: ignore[attr-defined]
        except StopIteration:
            return
        self.last = answer if isinstance(answer, str) else ""
        if isinstance(answer, str):
            self.ws.say(says(answer))
        elif answer:
            self.ws.say({"toolCall": {"functionCalls": [self._call(name, args) for name, args in answer]}})

    def _call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.n += 1
        return {"id": f"c{self.n}", "name": name, "args": args}

    def ask(self, words: str, brain: Brain, wait: float = 30) -> float:
        """Say it, and wait until the turn is over. Returns how long it took."""
        self.start(words, brain)
        self.settle(wait)
        return time.time() - self.told

    def start(self, words: str, brain: Brain) -> None:
        self.results.clear()
        self.quiet = []  # of the turn before: the picture that comes with the new request is not theirs
        self.brain = brain()
        for _ in range(3):
            self.sounds.put(LOUD)
        time.sleep(0.35)
        self.told = time.time()
        if words:
            self.ws.say(heard(words))
        self._go(None)

    def say(self, words: str) -> None:
        """Into a job that is running."""
        self.sounds.put(LOUD)
        self.ws.say(heard(words))

    def settle(self, wait: float = 30) -> None:
        end = time.monotonic() + 3
        while not self.chat.busy and time.monotonic() < end:
            time.sleep(0.01)
        end = time.monotonic() + wait
        while self.chat.busy and time.monotonic() < end:
            time.sleep(0.02)
        if self.chat.busy:
            raise TimeoutError("the turn did not end")

    def said(self) -> str:
        return str(self.chat.agent.messages[-1].get("content") or "")


def main(out: Path) -> int:
    from PIL import Image

    from alice.tools import hands

    out.mkdir(parents=True, exist_ok=True)
    win = hands_check.Window()
    screen, _n = hands.the_screen()
    live = Live()
    bad: list[str] = []

    def at(x: float, y: float) -> list[float]:
        return [round((win.y + y - screen.top) / screen.height * 1000, 1), round((win.x + x - screen.left) / screen.width * 1000, 1)]

    def check(name: str, ok: bool, what: str) -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {what}", flush=True)
        if not ok:
            bad.append(name)
            for r in live.results[-3:]:
                print("     ", str(r.get("response"))[:300])

    def first(*evs: str) -> float:
        """Seconds from the words to the first thing that reached the window."""
        return min((r["t"] for r in win.rows if r["ev"] in evs), default=live.told + 99) - live.told

    def once(steps: list[dict[str, Any]], words: str = "Oldu.") -> Brain:
        def brain() -> Iterator[Any]:
            yield [("hands", {"steps": steps})]
            yield words
        return brain

    def picture_of(row: dict[str, Any]) -> Any:
        return Image.open(io.BytesIO(base64.b64decode(row["parts"][0]["inlineData"]["data"]))).convert("RGB")

    sent = {"at": 0.0}  # when ALICE last typed something: a busy window shows it later
    real = hands.type_out

    def type_out(text: str) -> None:
        real(text)
        sent["at"] = time.time()
    hands.type_out = type_out

    # 0:51 "Selam"
    win.scene("draw")

    def hello() -> Iterator[Any]:
        yield "Selam! Hoş geldin."
    took = live.ask("selam", hello)
    check("0:51 selam", live.said() == "Selam! Hoş geldin.", f"answered in {took:.1f} s: {live.said()!r}")

    # 0:27 a lasting rule, and three sounds without a word
    def rule() -> Iterator[Any]:
        yield [("rule", {"action": "add", "when": "parmak şıklattığımda", "do": "Gönder düğmesine bas"})]
        yield "Tamam, her şıklatmada basarım."
    live.ask("bundan sonra her parmak şıklattığımda Gönder düğmesine bas", rule)
    win.rows.clear()
    waits = []
    for _snap in range(3):
        waits.append(live.ask("", once([{"do": "click", "points": [at(450, 300)]}], "")))
    taps = win.got("down")
    check("0:27 her şıklatmada bas", len(taps) == 3, f"{len(taps)} presses for 3 snaps, {max(waits):.1f} s at most")

    # 3:11 eight mails, in one step, and the screen comes back with it
    win.scene("mails")
    want = [0, 1, 1, 0, 1, 0, 0, 1]
    took = live.ask("teste başla, en hızlı şekilde yap", once(
        [{"do": "drag", "points": [at(170, 47 + 70 * i), at(680, 120 + 270 * b)], "seconds": 0.2} for i, b in enumerate(want)]))
    got = [(r["mail"], r["bin"]) for r in win.got("dropped")]
    seen = picture_of(live.results[0]) if live.results and live.results[0].get("parts") else None
    if seen is not None:
        seen.save(out / "after-mails.png")
    check("3:11 sekiz e-posta", got == list(enumerate(want)) and seen is not None,
          f"{len(got)} of 8, first after {first('down', 'drag', 'move'):.2f} s, all of it {took:.1f} s; the screen came back: {seen is not None}")

    # 4:37 a lemon
    win.scene("draw")
    import math

    ring = [at(450 + 220 * (1.28 if i % 6 == 0 else 1) * math.cos(2 * math.pi * i / 12), 300 + 140 * math.sin(2 * math.pi * i / 12)) for i in range(13)]
    took = live.ask("bir limon çiz", once([{"do": "drag", "points": ring, "curve": True, "seconds": 1.2}]))
    xs = [r["x"] for r in win.got("drag")]
    check("4:37 limon", bool(xs) and min(xs) < 190 and max(xs) > 700, f"{len(xs)} points, {took:.1f} s")

    # 5:43 follow the balloon, and "tamam dur" ends it
    win.scene("balloon")
    ball = win.got("ball")[-1]
    live.start("kırmızı yuvarlağı takip et", once([{"do": "follow", "points": [at(ball["x"], ball["y"])], "colour": "#dd2222", "seconds": 30}]))
    time.sleep(4)
    offs = [r["off"] for r in list(win.rows) if r["ev"] == "ball" and r["t"] > live.told + 1.2]
    stopped = time.time()
    live.say("tamam dur")
    live.settle(5)
    ended = time.time() - stopped
    inside = sum(o <= 30 for o in offs) / max(1, len(offs))
    check("5:43 balonu takip et, sonra dur", inside > 0.9 and ended < 1, f"inside {inside:.0%}, over {ended:.2f} s after \"dur\"")

    # 7:33 memory: the picture of what lit up comes back, and the tiles are read from it
    win.scene("tiles")

    def memory() -> Iterator[Any]:
        start = [("hands", {"steps": [{"do": "click", "points": [at(110, 280)]}, {"do": "watch", "seconds": 1.6}]})]
        rows = yield start
        if "NOT RUN" in str(rows[0]["response"]):  # the window came after the picture this model was shown: it looks again
            rows = yield start
        sheet = picture_of(rows[0])
        sheet.save(out / "tiles-as-the-model-gets-them.png")
        yield [("hands", {"steps": [{"do": "click", "points": [at(285 + 80 * (i % 5), 125 + 80 * (i // 5)) for i in lit(sheet)]}]})]
        yield "Bitti."

    def lit(sheet: Any) -> list[int]:
        """The white tiles in the one picture of the sheet that has any."""
        import re

        n = int(re.search(r"(\d+) changes", str(live.results[-1]["response"])).group(1)) + 1  # type: ignore[union-attr]
        cols = next(c for c in range(1, n + 1) if c * c >= n)
        rows = -(-n // cols)
        w, h = sheet.width / cols, sheet.height / rows
        k = w / screen.width
        top = h - screen.height * k  # the line with the time above each picture
        best: list[int] = []
        for j in range(n):
            ox, oy = (j % cols) * w, (j // cols) * h + top
            white = [i for i in range(25) if min(sheet.getpixel((
                round(ox + (win.x - screen.left + 285 + 80 * (i % 5)) * k), round(oy + (win.y - screen.top + 125 + 80 * (i // 5)) * k)))) > 200]
            best = max(best, white, key=len)
        return best

    took = live.ask("görsel hafıza testini oyna", memory)
    shown = (win.got("lit", wait=0) or [{"tiles": []}])[0]["tiles"]
    hit = [r["tile"] for r in win.got("tile")]
    check("7:33 hafıza testi", bool(shown) and hit == shown, f"lit {shown}, pressed {hit}, {took:.1f} s")

    # 9:14 plays by herself, call after call, until "tamam yeterli"
    win.scene("draw")
    done = threading.Event()

    def play() -> Iterator[Any]:
        while not done.is_set():
            yield [("hands", {"steps": [{"do": "key", "keys": "down left down right", "times": 3}]})]
        yield "Durdum."

    live.start("oynayabildiğin kadar hızlı oyna, ben dur diyene kadar durma", play)
    time.sleep(3)
    live.say("aferin")  # 3:32 talking to her while she works stops nothing
    time.sleep(2)
    live.say("daha hızlı")
    time.sleep(4)
    talked = [r["t"] for r in list(win.rows) if r["ev"] == "key" and r["t"] > live.told + 7]
    check("3:32 çalışırken konuş", len(talked) > 4, f"{len(talked)} moves in the 2 s after \"aferin\" and \"daha hızlı\"")
    stopped = time.time()
    live.say("tamam yeterli")
    live.settle(5)
    done.set()
    ended = time.time() - stopped
    keys = [r["t"] for r in win.got("key")]
    late = [t for t in keys if t > stopped + 0.5]
    rate = len([t for t in keys if t < stopped]) / max(0.1, stopped - live.told) * 60
    check("9:14 kendi oynasın, dur deyince dursun", rate > 60 and not late and ended < 1,
          f"{rate:.0f} moves a minute over {len(live.results)} calls, over {ended:.2f} s after \"yeterli\", {len(late)} late keys")

    # 4:30 "dur, dur", at any moment of a fast game: it once got lost beside her next step
    waits, ends = [], []
    for n in range(8):
        win.rows.clear()
        done.clear()
        live.start("oyna", play)
        time.sleep(1 + 0.13 * n)
        stopped = time.time()
        live.say(("dur dur", "tamam yeterli")[n % 2])
        live.settle(5)
        done.set()
        over = time.time() - stopped
        waits.append(max((r["t"] for r in win.got("key", wait=0.4)), default=stopped) - stopped)
        ends.append(over)
    check("4:30 dur dur", max(waits) < 0.6 and max(ends) < 2.5, f"8 times; the last key {max(waits):.2f} s after it at most, the turn over "
          + ", ".join(f"{e:.1f}" for e in ends) + " s after it")

    # 3:51 writes, and stops in the middle
    win.scene("text")
    live.start("yapabildiğin kadar hızlı yaz", once([{"do": "type", "text": "Şu an yazıyorum, ığüşöç. " * 80}]))
    time.sleep(3)
    stopped = time.time()
    live.say("dur")
    live.settle(5)
    ended = time.time() - stopped
    texts = [(r["t"], len(r["text"])) for r in win.got("text", wait=1)]
    end = max((n for _t, n in texts), default=0)
    shown = min((t for t, n in texts if n == end), default=stopped + 99) - stopped
    check("3:51 yazarken dur", 0 < end < 2000 and sent["at"] - stopped < 0.8 and ended < 2.5,
          f"{end} characters, {end / (stopped - live.told):.0f} a second; the last one sent {sent['at'] - stopped:.2f} s after \"dur\", "
          f"in the window after {shown:.2f} s; the turn over after {ended:.2f} s")

    # 2:08 short orders one after another: write, "beğenmedim, geri al"
    win.scene("text")
    took = live.ask("pozlamayı bir yap", once([{"do": "type", "text": "1"}]))
    wrote = win.got("text")[-1]["text"]
    took2 = live.ask("yok beğenmedim, geri al", once([{"do": "key", "keys": "backspace"}]))
    check("2:08 art arda kısa emirler", wrote == "1" and win.got("text")[-1]["text"] == "", f"{took:.1f} s and {took2:.1f} s")

    # 6:29 a melody: the notes at their times
    win.scene("draw")
    notes = [at(100 + 90 * i, 200 + 60 * (i % 3)) for i in range(8)]
    live.ask("bir melodi çal", once([{"do": "click", "points": notes, "every": 0.3}]))
    taps = [r["t"] for r in win.got("down")]
    off = max((abs(t - taps[0] - 0.3 * i) for i, t in enumerate(taps)), default=9)
    check("6:29 melodi", len(taps) == 8 and off < 0.06, f"{len(taps)} notes, at most {off * 1000:.0f} ms off")

    # 9:06 directions with a game in front
    win.scene("draw", "2048 - Google Chrome")
    if sys.platform != "win32":  # Xvfb has no list of windows that says which one is in front
        from alice.reflex import instant
        from alice.safety.privacy import WindowInfo

        instant.front_window = lambda *a: WindowInfo("2048 - Google Chrome", "", None, True)  # type: ignore[assignment]
    for words, key in (("aşağı kaydır", "Down"), ("sola kaydır", "Left"), ("bir daha sağa kaydır", "Right")):
        def same(words: str = words) -> Iterator[Any]:  # done already where the words alone are enough
            yield [("reflex", {"goal": words, "target": "desktop"})]
            yield "Oldu."
        win.rows.clear()
        live.ask(words, same)
        check(f"9:06 {words}", [r["key"] for r in win.got("key")] == [key], f"{first('key'):.2f} s after the words")

    win.p.kill()
    print("\nfailed: " + ", ".join(bad) if bad else "\nall of it works on this desktop")
    return 1 if bad else 0


if __name__ == "__main__":
    code = main(Path(sys.argv[1] if len(sys.argv) > 1 else "skydive"))
    sys.stdout.flush()
    clear()
    os._exit(code)
