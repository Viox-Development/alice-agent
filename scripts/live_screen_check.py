"""Does the one live model really use the pictures it gets? Asks Google's service itself; run by hand (#1601).

    python scripts/live_screen_check.py                      says how many sessions it would use
    python scripts/live_screen_check.py --yes                the two newest models, once each way
    python scripts/live_screen_check.py --yes --models gemini-live-1 --times 4 --how typed

It needs GEMINI_API_KEY in the environment. Nothing of your screen is sent and nothing is clicked: the pictures are drawn
here, a small window with two cards that look alike, and "clicking" one draws the next picture. Everything else is ALICE's
own live session, so what goes over the line is what goes over it in use. Each run is one session (a free key has a daily
number of them for gemini-live-1), and a paid key pays for it; the end says how much it used. The ways of asking:

  typed    the picture goes inside a message before the words, as ALICE sends it
  video    typed as well, but every picture goes as realtime video, also the one after the step: ALICE's way round for a
           model that refuses the others. Only to compare: it may well be ignored
  spoken   the sentence is read by Edge's free voice, or give your own recording with --wav
  quiet    a plain step whose result asks the model to say nothing (#1603)

What the table says, per model:
  right card      it picked the card that was asked for, which only the picture tells apart (one in two by luck)
  sees the step   it named the word that only the picture after the step shows
  in the result   the picture after the step: "yes" = taken inside the tool's result, "refused" = the service ended the
                  session over it, "as video" = it went that way instead, "-" = no step was made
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

    return EdgeTTS().synth(text).resample(16000).pcm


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
    refused = one_model.ScreenSession.refused.setdefault(model, set())  # ALICE's own note of what this model doesn't take
    known = "parts" not in refused
    video_only = {"parts", "still"} - refused if how == "video" else set()
    refused |= video_only
    kind = one_model.OneModelSession if how != "spoken" else one_model_bar.BarSession
    s = kind(cfg, agent, log=log.append, connect=connect, **({"out_factory": Silent} if how != "spoken" else {}))
    s.grab, s.still = window.picture, lambda: window.picture(one_model.STILL_WIDTH)
    s.moment = Moment(None)  # the names of the real window are not read
    opened, setup = [], s._setup
    s._setup = lambda *a, **k: (opened.append(1), setup(*a, **k))[1]  # once for each connection
    began, error = time.monotonic(), ""
    try:
        if how != "spoken":
            saw = s._saw
            s._saw = lambda msg: (said.append(str(((msg.get("serverContent") or {}).get("outputTranscription") or {}).get("text") or "")),
                                  saw(msg))[1]
            s.converse(SCROLL if how == "quiet" else ASK, queue.Queue(), threading.Event())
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
        error = s.lost or error
        if how == "spoken":
            s.leave()
            s.close()
        else:
            s.line.drop()  # it would wait for the next "Alice"
        parts = ("-" if not window.clicked else "as video" if how == "video" or not known else
                 "refused" if "parts" in refused else "yes" if "parts" in s._used else "-")
        refused -= video_only
    text = " ".join("".join(said).split())
    quiet = how == "quiet"
    return {"model": model, "how": how, "right": bool(window.clicked) if quiet else window.clicked == window.cards[0],
            "seen": not text if quiet else _folded(window.word) in _folded(text),
            "parts": parts, "sessions": len(opened), "first": window.at - began if window.at else None,
            "said": text, "error": error.replace(s.key, "...") if s.key else error, "log": log}


def table(rows: list[dict[str, Any]]) -> str:
    out = ["| Model | Asked | Runs | Right card | Sees the step (quiet: says nothing) | In the result | First step |", "|---|---|---|---|---|---|---|"]
    for model, how in dict.fromkeys((r["model"], r["how"]) for r in rows):
        mine = [r for r in rows if (r["model"], r["how"]) == (model, how)]
        ran = [r for r in mine if not r["error"]]  # one that broke off says nothing about what the model sees
        times = sorted(r["first"] for r in ran if r["first"] is not None)
        n, failed = len(ran), len(mine) - len(ran)
        of = lambda key: f"{sum(r[key] for r in ran)}/{n}" if n else "-"  # noqa: B023, E731
        parts = ", ".join(dict.fromkeys(r["parts"] for r in mine if r["parts"] != "-")) or "-"
        out.append(f"| {model} | {how} | {n}{f' ({failed} failed)' if failed else ''} | {of('right')} | {of('seen')} | {parts} | "
                   f"{f'{times[len(times) // 2]:.1f} s' if times else '-'} |")
    return "\n".join(out)


def main() -> int:
    from alice.voice import live_models, live_usage, one_model
    from alice.voice.audio import Audio
    from alice.voice.live import LiveError

    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    ap.add_argument("--models", nargs="*", help="default: the two newest your key has")
    ap.add_argument("--how", choices=["typed", "video", "spoken", "quiet", "all"], default="all")
    ap.add_argument("--times", type=int, default=1)
    ap.add_argument("--wav", help=f"your own recording of: {ASK}")
    ap.add_argument("--yes", action="store_true", help="start; without it nothing is opened")
    a = ap.parse_args()
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        print("GEMINI_API_KEY is not set.")
        return 2
    live_models.look(key)
    models = a.models or live_models.models(None)[:2]
    ways = ["typed", "video", "spoken", "quiet"] if a.how == "all" else [a.how]
    print(f"{len(models) * len(ways) * a.times} sessions: {', '.join(models)}; {', '.join(ways)}. A few more if a model refuses "
          "something.\nThey count for your key like ALICE's own: a free one has about 20 a day for gemini-live-1, a paid one pays.")
    if not a.yes:
        print("Nothing was opened. Add --yes to start.")
        return 2
    pcm = b""
    if "spoken" in ways:
        try:
            pcm = Audio.from_wav(Path(a.wav).read_bytes()).resample(16000).pcm if a.wav else spoken(ASK)
        except Exception as e:  # noqa: BLE001 - without the voice extra, or offline
            ways.remove("spoken")
            print(f"Not spoken, there is no recording ({type(e).__name__}: {e}). Give one with --wav.")
    before, rows, counted = live_usage.today(), [], []
    for model, how in [(m, h) for m in models for h in ways for _i in range(a.times)]:
        last = rows[-1] if rows else None
        if last and last["model"] == model and last["error"] and LiveError(last["error"]).limited:
            continue  # its sessions are used up
        for _try in range(2):
            r = run(model, how, pcm)
            rows.append(r)
            print(f"  {model} {how}: right card {r['right']}, sees the step {r['seen']}. {r['error'] or r['said']}"[:240])
            if "1007" not in r["error"]:
                break  # else once more: from now on this model goes on without what it refused
        counted.append(rows[-1])
    after = live_usage.today()
    print("\n" + table(rows))
    names = {"parts": "a picture in a step's result", "still": "a picture inside a message", "fine": "fine pictures"}
    for model in models:
        if refused := one_model.ScreenSession.refused.get(model):
            print(f"{model} refused {', '.join(names[x] for x in sorted(refused))}.")
    print(f"\n{sum(r['sessions'] for r in rows)} sessions used, {after['tokens'] - before['tokens']} tokens, about "
          f"${after['usd'] - before['usd']:.3f} with a paid key.")
    return 0 if all(r["right"] and r["seen"] and not r["error"] for r in counted if r["how"] != "video") else 1


if __name__ == "__main__":
    sys.exit(main())
