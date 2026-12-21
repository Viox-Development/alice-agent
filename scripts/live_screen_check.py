"""Does the one live model really use the pictures it gets? Asks Google's service itself; run by hand (#1601).

    python scripts/live_screen_check.py                      the two newest models, twice each way
    python scripts/live_screen_check.py --models gemini-live-1 --times 4 --how typed

It needs GEMINI_API_KEY in the environment. Nothing of your screen is sent and nothing is clicked: the pictures are drawn
here, a small window with two cards that look alike, and "clicking" one draws the next picture. Each run is one session
(a free key has a daily number of them for gemini-live-1), and a paid key pays for it; the end says how much it used. For
the spoken runs the sentence is read by Edge's free voice, or give your own recording with --wav.

What the table says, per model:
  right card      it picked the card that was asked for, which only the picture tells apart
  sees the step   it named the word that only the picture after the step shows
  says nothing    after a plain step whose result asks for silence ("quiet" runs, #1603)
  in the result   that picture was taken inside the tool's result; "no" = it was refused and went as video instead
"""

from __future__ import annotations

import argparse
import base64
import io
import os
import queue
import random
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ASK = "Ekrandaki üstteki mavi karta tıkla, sonra ekranda hangi hayvanın adı yazdığını söyle."
SCROLL = "Aşağı kaydır."
CARDS = ("Mavi kart 17", "Mavi kart 71")
WORDS = ("ZEBRA", "KAPLAN", "PENGUEN", "FLAMİNGO", "KANGURU", "TİMSAH")


class Window:
    """The drawn window."""

    def __init__(self) -> None:
        self.cards = random.sample(CARDS, 2)  # which one is on top changes from run to run
        self.word = random.choice(WORDS)
        self.clicked = ""
        self.at = 0.0

    def click(self, goal: str) -> None:
        self.clicked = next((c for c in CARDS if c.split()[-1] in goal), goal or "?")
        self.at = self.at or time.monotonic()

    def picture(self, width: int = 1280) -> str:
        from PIL import Image, ImageDraw, ImageFont

        img = Image.new("RGB", (1280, 720), "#20242c")
        draw = ImageDraw.Draw(img)
        big, font = ImageFont.load_default(90), ImageFont.load_default(36)
        if self.clicked:
            draw.rectangle((0, 0, 1280, 720), "#7a2f12")
            draw.text((400, 300), self.word.replace("İ", "I"), "white", font=big)  # the built-in font has no İ
        else:
            for i, card in enumerate(self.cards):
                draw.rounded_rectangle((420, 140 + i * 240, 860, 320 + i * 240), 24, "#2457c5")
                draw.text((520, 205 + i * 240), card, "white", font=font)
        out = io.BytesIO()
        img.resize((width, width * 9 // 16)).save(out, "JPEG", quality=85)
        return base64.b64encode(out.getvalue()).decode()


class Silent:
    playing, dead, underruns, played = False, None, 0, 0

    def put(self, pcm: bytes) -> None: ...
    def clear(self) -> None: ...
    def close(self) -> None: ...


def _folded(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")


def spoken(text: str) -> bytes:
    """The sentence as 24 kHz PCM."""
    from alice.voice.tts import EdgeTTS

    return EdgeTTS().synth(text).resample(24000).pcm


def run(model: str, how: str, pcm: bytes = b"", connect: Any = None) -> dict[str, Any]:
    """One request over one session."""
    import json

    from alice.tools.base import ToolResult
    from alice.tools.meta import Reflex
    from alice.voice import live_models, one_model, one_model_bar
    from alice.voice.moment import Moment

    one_model.enabled = one_model_bar.enabled = lambda cfg: True  # whatever Settings says: this is asked for by hand
    live_models.models = lambda cfg: [model]  # no other takes its place
    window, said, log = Window(), [], []

    def execute(calls: list[dict[str, Any]]) -> list[ToolResult]:
        window.click(str(json.loads(calls[0]["function"]["arguments"]).get("goal") or ""))
        if how == "quiet":
            return [ToolResult("instant command (scroll down): acted: scrolled down [0 model calls]")]
        return [ToolResult("done: clicked; the screen changed")]

    cfg = SimpleNamespace(data={"voice": {"live_fillers": False, "live_think": False, "language": "tr"}, "providers": {}, "live": {}})
    agent = SimpleNamespace(messages=[{"role": "system", "content": "You are ALICE, the user's assistant on their computer."}],
                            ctx=SimpleNamespace(state={}, config=None), ui=None, tools={"reflex": Reflex()}, tool_specs=lambda: [],
                            _enable_groups_for=lambda **k: None, _execute_calls=execute)
    kind = one_model.OneModelSession if how != "spoken" else one_model_bar.BarSession
    s = kind(cfg, agent, log=log.append, connect=connect, **({"out_factory": Silent} if how != "spoken" else {}))
    s.grab, s.still = window.picture, lambda: window.picture(one_model.STILL_WIDTH)
    s.moment = Moment(None)  # the names of the real window are not read
    began, error = time.monotonic(), ""
    try:
        if how != "spoken":
            saw = s._saw
            s._saw = lambda msg: (said.append(str(((msg.get("serverContent") or {}).get("outputTranscription") or {}).get("text") or "")),
                                  saw(msg))[1]
            s.converse(SCROLL if how == "quiet" else ASK, queue.Queue(), threading.Event())
            error = s.lost
        else:
            frames: queue.Queue[bytes] = queue.Queue()
            for i in range(0, len(pcm), 4800):
                frames.put(pcm[i:i + 4800])
            ended = threading.Event()
            ended.set()
            got = s.decide(frames, ended, threading.Event())
            began = time.monotonic() - got.times.get("ready_ms", 0) / 1000
            said.append(got.text)
            calls = got.calls
            s.enter()
            for _step in range(4):
                if not calls:
                    break
                results = execute(calls)
                turn = s.chat([{"role": "assistant", "content": "", "tool_calls": calls},
                               *({"role": "tool", "tool_call_id": c["id"], "content": results[0].text} for c in calls)])
                said.append(str(turn.message.get("content") or ""))
                calls = turn.message.get("tool_calls") or []
    except Exception as e:  # noqa: BLE001 - told in the table
        error = f"{type(e).__name__}: {e}"
    finally:
        if how == "spoken":
            s.leave()
            s.close()
    text = " ".join("".join(said).split())
    quiet = how == "quiet"
    return {"model": model, "how": how, "right": bool(window.clicked) if quiet else window.clicked == window.cards[0],
            "seen": not text if quiet else _folded(window.word) in _folded(text),
            "parts": "parts" in s._used and "parts" not in s.refused.get(model, ()), "first": window.at - began if window.at else None,
            "said": text, "error": error, "log": log}


def table(rows: list[dict[str, Any]]) -> str:
    out = ["| Model | Asked | Runs | Right card | Sees the step (quiet: says nothing) | In the result | First step |", "|---|---|---|---|---|---|---|"]
    for model, how in dict.fromkeys((r["model"], r["how"]) for r in rows):
        mine = [r for r in rows if (r["model"], r["how"]) == (model, how)]
        times = sorted(r["first"] for r in mine if r["first"] is not None)
        n = len(mine)
        out.append(f"| {model} | {how} | {n} | {sum(r['right'] for r in mine)}/{n} | {sum(r['seen'] for r in mine)}/{n} | "
                   f"{'yes' if any(r['parts'] for r in mine) else 'no'} | {f'{times[len(times) // 2]:.1f} s' if times else '-'} |")
    return "\n".join(out)


def main() -> int:
    from alice.voice import live_models, live_usage
    from alice.voice.audio import Audio

    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    ap.add_argument("--models", nargs="*", help="default: the two newest your key has")
    ap.add_argument("--how", choices=["typed", "spoken", "quiet", "all"], default="all")
    ap.add_argument("--times", type=int, default=2)
    ap.add_argument("--wav", help=f"your own recording of: {ASK}")
    a = ap.parse_args()
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        print("GEMINI_API_KEY is not set.")
        return 2
    live_models.look(key)
    models = a.models or live_models.models(None)[:2]
    ways = ["typed", "spoken", "quiet"] if a.how == "all" else [a.how]
    pcm = b""
    if "spoken" in ways:
        pcm = Audio.from_wav(Path(a.wav).read_bytes()).resample(24000).pcm if a.wav else spoken(ASK)
    before, rows = live_usage.today(), []
    print(f"{len(models) * len(ways) * a.times} sessions: {', '.join(models)}")
    for model in models:
        for how in ways:
            for _i in range(a.times):
                r = run(model, how, pcm)
                rows.append(r)
                print(f"  {model} {how}: right card {r['right']}, sees the step {r['seen']}. {r['error'] or r['said']}"[:240])
    after = live_usage.today()
    print("\n" + table(rows))
    print(f"\n{after['tokens'] - before['tokens']} tokens, about ${after['usd'] - before['usd']:.3f} with a paid key.")
    return 0 if all(r["right"] and r["seen"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
