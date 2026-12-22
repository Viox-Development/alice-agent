"""How long the Live bar takes to show an answer, from the user's last word on. No key, no network, no screen, half a minute.

    python -m evals.screen.talk

A stand-in for Gemini Live hears the open microphone, notices the end of speech and answers in words at the pace of speech, as
the service does: it has no written answers. So the numbers are those of ALICE's own part: how long after the words arrive they
are in the bar, and how soon a promise with no step behind it goes back. What the network and the model take is only set here
(`SILENCE`, `THINKS`, `WORD`); a real number comes from a real PC, with `alice voice latency`.
"""

from __future__ import annotations

import argparse
import base64
import json
import queue
import statistics
import threading
import time
from pathlib import Path
from typing import Any

SILENCE = 0.5  # s of quiet that end a sentence (SILENCE_MS in alice/voice/one_model.py)
THINKS = 0.65  # s from there to the first word or step
WORD = 0.33  # s from one word of an answer to the next
LOUD, QUIET = b"\1\0" * 1600, b"\0\0" * 1600  # 100 ms

# what the user says, what the model says to it, and the step it takes only when it is told that nothing was done
TALKS = {
    "a question": ("gökyüzü neden mavi", "Güneş ışığı havada dağılır ve en çok dağılan renk mavi olduğu için gökyüzünü öyle görürüz.", False),
    "a short question": ("nasılsın bugün", "İyiyim, teşekkür ederim, sen nasılsın?", False),
    "a promise, and no step": ("ayarları aç", "Tamam, hemen açıyorum. Ayarlar penceresinde istediğin her şeyi kolayca bulabilirsin.", True),
}


class Speaker:
    """The connection: it hears, and speaks at the pace of speech."""

    def __init__(self) -> None:
        self.inbox: queue.Queue[dict[str, Any]] = queue.Queue()
        self.closed = False
        self.says: tuple[str, str, bool] = ("", "", False)
        self.last_loud = 0.0
        self.waits = False  # it has heard speech and not its end
        self.turn = 0

    def send(self, raw: str) -> None:
        if self.closed:
            raise ConnectionError("closed")
        m = json.loads(raw)
        audio = (m.get("realtimeInput") or {}).get("audio")
        if audio:
            if any(base64.b64decode(audio["data"])):
                self.last_loud, self.waits = time.monotonic(), True
            elif self.waits and time.monotonic() - self.last_loud >= SILENCE:
                self.waits = False
                self._start(self._talk)
        elif (m.get("clientContent") or {}).get("turnComplete"):
            self.turn += 1  # it stops speaking
            self.inbox.put({"serverContent": {"interrupted": True}})
            self.inbox.put({"serverContent": {"turnComplete": True}})
            self._start(self._act)
        elif any(r.get("scheduling") != "SILENT" for r in (m.get("toolResponse") or {}).get("functionResponses") or []):
            self._start(self._over)

    def _start(self, what: Any) -> None:
        self.turn += 1
        threading.Thread(target=what, args=(self.turn,), daemon=True).start()

    def _talk(self, turn: int) -> None:
        heard, answer, _acts = self.says
        self.inbox.put({"serverContent": {"inputTranscription": {"text": heard}}})
        time.sleep(THINKS)
        for word in answer.split():
            if turn != self.turn:
                return
            self.inbox.put({"serverContent": {"outputTranscription": {"text": word + " "}}})
            time.sleep(WORD)
        if turn == self.turn:
            self.inbox.put({"serverContent": {"generationComplete": True}})
            self.inbox.put({"serverContent": {"turnComplete": True}})

    def _act(self, turn: int) -> None:
        time.sleep(THINKS)
        if turn == self.turn:
            self.inbox.put({"toolCall": {"functionCalls": [{"id": f"t{turn}", "name": "windows", "args": {"action": "list"}}]}})

    def _over(self, turn: int) -> None:
        time.sleep(THINKS)
        if turn == self.turn:
            self.inbox.put({"serverContent": {"outputTranscription": {"text": "Oldu."}, "turnComplete": True}})

    def recv(self, timeout: float | None = None) -> str:
        end = time.monotonic() + (60 if timeout is None else timeout)
        while True:
            try:
                return json.dumps(self.inbox.get(timeout=0.01))
            except queue.Empty:
                if self.closed:
                    raise ConnectionError("closed") from None
                if time.monotonic() > end:
                    raise TimeoutError from None

    def close(self) -> None:
        self.closed = True


class Gate:
    """Speech detection that is never wrong."""

    quiet = 1.0

    def feed(self, frame: bytes) -> list[bytes]:
        self.quiet = 0.0 if any(frame) else 1.0
        return [frame]


def run(times: int = 3) -> list[dict[str, Any]]:
    from evals.screen.live import Nobody, config, own_home

    cfg, home = config(False), own_home()
    from alice.app.server import AppState
    from alice.tools.base import ToolResult
    from alice.voice import live_models, one_model, one_model_bar

    line = Speaker()

    def opened(session: Any) -> Any:
        session.model = one_model.MARK + "stand-in"
        return line
    one_model.ScreenSession._open = opened  # type: ignore[method-assign]
    one_model.screen_frame = lambda *a, **kw: None  # type: ignore[assignment]
    live_models.look = lambda key, get=None: None  # type: ignore[assignment]
    one_model_bar.voice_gate = lambda cfg, log=None: Gate()  # type: ignore[assignment]
    app = AppState(cfg, home, "auto", provider_factory=lambda pc: Nobody())
    chat = app.live_chat()
    events: list[tuple[float, dict[str, Any]]] = []
    publish = chat.ui.publish

    def told(ev: dict[str, Any]) -> Any:
        events.append((time.monotonic(), ev))
        return publish(ev)
    chat.ui.publish = told  # type: ignore[method-assign]
    chat.agent.tools["windows"].run = lambda ctx, *a, **kw: ToolResult("RESULT: the screen changed.")  # type: ignore[method-assign]
    mic = app.live_voice.start(open_mic=True, one=True, rate=16000)["id"]
    rows = []

    def quiet_until(done: Any, limit: float) -> bool:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            app.live_voice.mic(mic, QUIET)
            time.sleep(0.1)
            if done():
                return True
        return False
    quiet_until(lambda: app.live_voice.ear.session is not None, 10)
    for _n in range(times):
        for name, says in TALKS.items():
            line.says = says
            events.clear()
            for _i in range(8):
                app.live_voice.mic(mic, LOUD)
                time.sleep(0.1)
            begun = time.monotonic() - 0.1  # the end of the last word
            asked = len(chat.agent.messages)
            quiet_until(lambda asked=asked: len(chat.agent.messages) > asked and not chat.busy, 25)
            first = next((t for t, e in events if e.get("type") in ("delta", "stream_end", "live_said") and str(e.get("text") or "").strip()), None)
            step = next((t for t, e in events if e.get("type") == "tool_start"), None)
            rows.append({"what": name, "words": first and first - begun, "step": step and step - begun, "end": time.monotonic() - begun,
                         "reply": str(chat.agent.messages[-1].get("content") or "")})
    app.live_voice.cancel(mic)
    from alice.voice.latency import live_summary

    print(live_summary() + "\n")
    return rows


def report(rows: list[dict[str, Any]]) -> str:
    out = ["| Said | First words in the bar, s | First step, s | End, s |", "|---|---|---|---|"]

    def mid(some: list[dict[str, Any]], key: str) -> str:
        have = [r[key] for r in some if r[key] is not None]
        return f"{statistics.median(have):.1f}" if have else "-"
    for name in TALKS:
        some = [r for r in rows if r["what"] == name]
        out.append(f"| {name} | {mid(some, 'words')} | {mid(some, 'step')} | {mid(some, 'end')} |")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.screen.talk", description=__doc__)
    ap.add_argument("--times", type=int, default=3)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    rows = run(a.times)
    text = report(rows)
    print(text)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
