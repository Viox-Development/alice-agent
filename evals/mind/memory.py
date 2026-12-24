"""What the live model can still know after some minutes of work. No key, no network, no screen, about a minute.

    python -m evals.mind.memory

A stand-in for Gemini Live keeps the session the way the service does: everything that ALICE sends counts as tokens, and past
the number that she sets (`contextWindowCompression`) the oldest part is dropped. The user asks for ordinary things on a busy
screen, one after another, and later refers back to them. For each time they do, the question is only whether what they mean is
still in front of the model. Whether a real model then uses it is another matter: `python -m evals.mind --gemini`.
"""

from __future__ import annotations

import argparse
import base64
import json
import queue
import re
import threading
import time
from typing import Any

SILENCE = 0.5  # s of quiet that end a sentence
STEP = 0.7  # s the model takes for an answer
LOUD, QUIET = b"\1\0" * 1600, b"\0\0" * 1600  # 100 ms
STILL, FRAME, SECOND, WORDS = 1120, 280, 32, 4  # tokens of a still picture, a picture of the stream, a second of sound; letters of a token


def click(name: str) -> dict[str, Any]:
    return {"name": "reflex", "args": {"goal": f'"{name}" öğesine tıkla', "at": [400, 500]}}


def write(text: str) -> dict[str, Any]:
    return {"name": "reflex", "args": {"goal": "alana yaz", "text": text}}


# What the user says, the steps the model takes for it, what it says, and what it has to know for that: (what, how it shows)
TALK: list[tuple[str, list[dict[str, Any]], str, list[tuple[str, str]]]] = [
    ("bana bundan sonra kaptan de, bir de kısa konuş", [], "Tamam kaptan.", []),
    ("Fatura dosyasını aç, toplamı kaç", [click("Fatura_Kasım.xlsx"), click("Toplam")], "Kasım toplamı 1.840 lira.", []),
    ("başlığı turuncu yap, kalın olsun", [click("Başlık"), click("Yazı rengi"), click("Turuncu"), click("Kalın")], "Oldu.",
     [("what they want to be called", r"kaptan")]),
    ("formu doldur, adım Derin, şehir Rize, telefonu boş bırak, sonra kaydet",
     [click("Ad"), write("Derin"), click("Şehir"), write("Rize"), click("İleri"), click("Onay kutusu"), click("Kaydet")], "Kaydettim.",
     [("the request itself, after seven steps", r"telefonu boş bırak"), ("the first steps of this job, after seven", r"\"?Ad\"? öğesine tıkla")]),
    ("saat kaç oldu", [], "Söyledim.", [("the time", r"\b{hour}:\d\d\b")]),
    ("aynı rengi buna da ver", [click("Alt başlık"), click("Yazı rengi"), click("Turuncu")], "Verdim.", [("which colour it was", r"[Tt]uruncu")]),
    ("soldaki listeden bitenleri kaldır", [click(f"Madde {n}") for n in range(1, 9)], "Kaldırdım.", [("the request itself, after eight steps", r"bitenleri kaldır")]),
    ("ilk açtığım dosya neydi, onu geri getir", [click("Fatura_Kasım.xlsx")], "Getirdim.", [("the file from the beginning", r"Fatura_Kasım")]),
    ("faturanın toplamı kaçtı", [], "1.840 lira.", [("the number it had read out", r"1\.840")]),
]


class Service:
    """The connection: it hears, answers as `TALK` says, and forgets as the service does."""

    def __init__(self) -> None:
        self.inbox: queue.Queue[dict[str, Any]] = queue.Queue()
        self.closed = False
        self.fixed = self.trigger = self.target = 0
        self.system = ""
        self.session: list[tuple[float, str]] = []  # (tokens, what can be read in it)
        self.dropped = 0
        self.at = -1
        self.left: list[dict[str, Any]] = []
        self.known: list[tuple[str, bool]] = []
        self.reads: list[float] = []  # tokens each answer was made from
        self._loud, self._waits, self._n = 0.0, False, 0
        self._lock = threading.Lock()

    def set_up(self, setup: dict[str, Any]) -> None:
        text = json.dumps([setup["systemInstruction"], setup["tools"]], ensure_ascii=False)
        window = setup["contextWindowCompression"]
        self.fixed, self.system = len(text) // WORDS, setup["systemInstruction"]["parts"][0]["text"]
        self.trigger, self.target = window["triggerTokens"], window["slidingWindow"]["targetTokens"]

    def _keep(self, tokens: float, text: str = "") -> None:
        with self._lock:
            self.session.append((tokens, text))
            total = self.fixed + sum(t for t, _x in self.session)
            if total > self.trigger:
                while self.session and total > self.target:
                    total -= self.session.pop(0)[0]
                self.dropped += 1

    def _parts(self, parts: list[dict[str, Any]]) -> None:
        for p in parts:
            self._keep(STILL if "inlineData" in p else len(p.get("text") or "") / WORDS, p.get("text") or "")

    def send(self, raw: str) -> None:
        if self.closed:
            raise ConnectionError("closed")
        m = json.loads(raw)
        sound = m.get("realtimeInput") or {}
        if "video" in sound:
            self._keep(FRAME)
        if "audio" in sound:
            pcm = base64.b64decode(sound["audio"]["data"])
            self._keep(len(pcm) / 32000 * SECOND)
            if any(pcm):
                self._loud, self._waits = time.monotonic(), True
            elif self._waits and time.monotonic() - self._loud >= SILENCE:
                self._waits = False
                self._start()
        if "clientContent" in m:
            for turn in m["clientContent"].get("turns") or []:
                self._parts(turn["parts"])
            if m["clientContent"].get("turnComplete"):
                self._soon()
        for row in (m.get("toolResponse") or {}).get("functionResponses") or []:
            self._keep(0)
            self._parts([{"text": json.dumps(row["response"], ensure_ascii=False)}, *row.get("parts", [])])
            if row.get("scheduling") != "SILENT":
                self._soon()

    def _start(self) -> None:
        self.at += 1
        said, steps, _reply, _needs = TALK[self.at]
        self.left = list(steps)
        self._keep(len(said) / WORDS, said)
        self.inbox.put({"serverContent": {"inputTranscription": {"text": said}}})
        self._soon()

    def _soon(self) -> None:
        self._n += 1
        timer = threading.Timer(STEP, self._next, (self._n,))
        timer.daemon = True
        timer.start()

    def _next(self, n: int) -> None:
        if n != self._n or self.at < 0:
            return
        _said, _steps, reply, needs = TALK[self.at]
        with self._lock:
            sees = self.system + "\n" + "\n".join(x for _t, x in self.session)
            tokens = self.fixed + sum(t for t, _x in self.session)
        self.reads.append(tokens)
        use = {"usageMetadata": {"promptTokenCount": round(tokens), "responseTokenCount": 20, "totalTokenCount": round(tokens) + 20}}
        if self.left:
            call = self.left.pop(0)
            self._keep(40, json.dumps(call, ensure_ascii=False))
            self.inbox.put({"toolCall": {"functionCalls": [{"id": f"c{len(self.reads)}", **call}]}, **use})
            return
        for what, rx in needs:
            if (self.at, what) not in [k[2] for k in self.known if len(k) > 2]:
                self.known.append((what, re.search(rx.replace("{hour}", f"{time.localtime().tm_hour:02d}"), sees.replace("\\", "")) is not None, (self.at, what)))  # type: ignore[arg-type]
        self._keep(len(reply) / WORDS, reply)
        self.inbox.put({"serverContent": {"outputTranscription": {"text": reply}}})
        self.inbox.put({"serverContent": {"generationComplete": True}})
        self.inbox.put({"serverContent": {"turnComplete": True}, **use})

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


def picture() -> str:
    """Never the same twice: a busy screen."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.effect_noise((320, 180), 80).convert("RGB").save(buf, "JPEG")
    return base64.b64encode(buf.getvalue()).decode()


def run() -> dict[str, Any]:
    from evals.screen.live import Nobody, config, own_home
    from evals.screen.talk import Gate

    cfg, home = config(False), own_home()
    from alice.app.server import AppState
    from alice.tools.base import ToolResult
    from alice.voice import live_models, one_model, one_model_bar

    line = Service()

    def opened(session: Any) -> Any:
        session.model = one_model.MARK + "stand-in"
        line.set_up(session._setup("gemini-live-1")["setup"])
        return line
    one_model.ScreenSession._open = opened  # type: ignore[method-assign]
    one_model.screen_frame = lambda *a, **kw: picture()  # type: ignore[assignment]
    live_models.look = lambda key, get=None: None  # type: ignore[assignment]
    one_model_bar.voice_gate = lambda cfg, log=None: Gate()  # type: ignore[assignment]
    app = AppState(cfg, home, "auto", provider_factory=lambda pc: Nobody())
    chat = app.live_chat()
    chat.agent.tools["reflex"].run = lambda ctx, *a, **kw: ToolResult("RESULT: done, the screen changed.")  # type: ignore[method-assign]
    mic = app.live_voice.start(open_mic=True, one=True, rate=16000)["id"]

    def quiet_until(done: Any, limit: float) -> bool:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            app.live_voice.mic(mic, QUIET)
            time.sleep(0.1)
            if done():
                return True
        return False
    quiet_until(lambda: app.live_voice.ear.session is not None, 10)
    began = time.monotonic()
    for i, (said, *_rest) in enumerate(TALK):
        for _i in range(5):
            app.live_voice.mic(mic, LOUD)
            time.sleep(0.1)
        if not quiet_until(lambda i=i: line.at == i and not line.left and not chat.busy and not line._waits, 40):
            print(f"(not finished in time: {said})")
        quiet_until(lambda: False, 1.2)
    app.live_voice.cancel(mic)
    return {"known": [(k[0], k[1]) for k in line.known], "seconds": time.monotonic() - began, "fixed": line.fixed, "forgot": line.dropped,
            "most": max(line.reads), "middle": sorted(line.reads)[len(line.reads) // 2], "answers": len(line.reads)}


def report(got: dict[str, Any]) -> str:
    known = got["known"]
    out = [f"{sum(ok for _w, ok in known)} of {len(known)} things they refer to are still in front of the model "
           f"({got['seconds']:.0f} s of work, {got['answers']} answers, the oldest part dropped {got['forgot']} times)"]
    out += [f"  {'yes' if ok else 'NO '}  {what}" for what, ok in known]
    out.append(f"instructions and tools: {got['fixed']} tokens; an answer reads {got['middle']:.0f} in the middle, {got['most']:.0f} at most")
    return "\n".join(out)


def main() -> int:
    argparse.ArgumentParser(prog="python -m evals.mind.memory", description=__doc__).parse_args()
    print(report(run()))
    return 0


if __name__ == "__main__":
    from alice import leave

    code = main()
    leave.at_once(code)  # ALICE's own threads need no goodbye here
