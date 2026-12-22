"""One spoken request from the ALICE Live bar, heard by the live voice model itself.

The bar used to record the whole request, upload it to speech-to-text, and only then ask the chat model what to do: three
waits in a row after the last word. Here the microphone streams to ChatGPT Realtime while the user talks, and when they
finish the same model has already heard everything and answers with the first step: a tool call, a short reply, or
"the chat model should do this".

`CommandSession.decide` only listens and decides. It runs nothing: the step goes to ALICE Live's own chat as the first
step of an ordinary turn (`Agent.run_turn(first=...)`), so the mode, "ask before each step", the safety gate, Stop and the
history work exactly as for a typed request. That also makes a failure harmless: nothing has happened yet, and the bar
sends its recording the old way.
"""

from __future__ import annotations

import base64
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from alice.reflex.target import about_the_screen
from alice.voice import clock, on_screen
from alice.voice.live import LiveError
from alice.voice.live_chatgpt import RealtimeSession

COMMAND_PROMPT = """You are ALICE. The user holds a key and says one request to a small bar on their computer screen, usually
in {language}. Answer with ONE tool call, at once, without any text before it.
{on_screen}
- One step you have a tool for (open an app or a site, play or pause, a video that is not on the screen, the weather, a
note): that tool.
- Everything else (several steps, a question that needs knowledge or a search, files, mail, code, a request you are not
sure about): `hand_over`. It is not a failure, another model does it.
- Only for a greeting, a thank-you or small talk: no tool, one short sentence in {language}.
Names may be in another language; take them as they sound. Never say that something is done."""

HAND_OVER = {
    "type": "function",
    "name": "hand_over",
    "description": "Give the request to ALICE's main model, which has every tool. Use it for anything but one simple step.",
    "parameters": {"type": "object", "properties": {
        "request": {"type": "string", "description": "What the user said, word for word, in their language."}},
        "required": ["request"]},
}


@dataclass
class Decision:
    words: str = ""  # what the user said
    call: dict[str, Any] | None = None  # the first step, as an ordinary tool call of the chat's agent
    text: str = ""  # a short answer that needs no tool
    times: dict[str, int] = field(default_factory=dict)  # ms after the user finished: heard, decided
    calls: list[dict[str, Any]] = field(default_factory=list)  # several steps at once; `call` is the first of them
    pilot: Any = None  # the session that goes on after the first step (alice/voice/one_model_bar.py)


class NothingHeard(LiveError):
    """The server found no speech in what was sent."""


class CommandSession(RealtimeSession):
    DECIDE_WAIT = 4.0  # s after the user finished; then the recording goes the old way
    GRACE = 0.35  # s: how long after the end the server may still report speech it hasn't processed yet
    WORDS_GRACE = 0.6  # s: how long a finished decision waits for the transcript of what was said
    # A backend that refuses written answers from a voice model gets spoken ones asked; the sound is dropped and its
    # transcript is used. Learned once per run.
    text_only = True

    def __init__(self, cfg: Any, agent: Any, log: Callable[[str], None] = lambda s: None,
                 connect: Callable[..., Any] | None = None):
        super().__init__(cfg, agent, log=log, connect=connect)
        self.think = False  # hand_over takes its place
        self.so_far = ""  # what was said, once the user is quiet and all of it has been transcribed
        self.look: Callable[[], None] | None = None  # reads the user's window for the step to come (#1587)

    # ------------------------------------------------------------------ setup
    def _instructions(self) -> str:
        from alice.i18n import LANGUAGE_NAMES

        text = (COMMAND_PROMPT.replace("{on_screen}", on_screen.RULE.replace("hand it to `think`", "`hand_over` it"))
                .replace("{language}", LANGUAGE_NAMES.get(self.language, self.language)))
        recent = self._recent()
        return text + ("\n\n# Before this (read \"it\", \"the other one\" in its light)\n" + recent if recent else "")

    def _recent(self, limit: int = 6) -> str:
        """The last few lines of Live's own chat."""
        rows = []
        for m in list(getattr(self.agent, "messages", None) or [])[1:]:
            text = m.get("_display") or m.get("content")
            if m.get("role") in ("user", "assistant") and isinstance(text, str) and text.strip() and not (
                    m.get("_nudge") or m.get("_error")):
                rows.append(f"{'User' if m['role'] == 'user' else 'ALICE'}: {' '.join(text.split())[:200]}")
        return "\n".join(rows[-limit:])

    def _tool_specs(self) -> list[dict[str, Any]]:
        # press_key belongs to the voice conversation: Live's chat has no such tool, `computer` does it there
        return [HAND_OVER] + [t for t in super()._tool_specs() if t["name"] != "press_key"]

    def _session_config(self) -> dict[str, Any]:
        cfg = super()._session_config()
        session = cfg["session"]
        if type(self).text_only:
            session["output_modalities"] = ["text"]
            session["audio"].pop("output", None)
        # The user says when they are done (the key, the button, the bar's own pause), so a pause to think never makes
        # the model answer half a sentence.
        session["audio"]["input"]["turn_detection"].update(create_response=False, interrupt_response=False)
        return cfg

    # ------------------------------------------------------------------ one request
    EARLY_MS = 250  # of silence after which the words are transcribed when a pause ends the request (#1595)

    def tell_early(self) -> None:
        """The bar ends this request by itself after a pause: have the words soon enough to say whether they are a whole
        command (alice/voice/complete.py). A pause still never makes the model answer."""
        self.silence_ms = min(self.silence_ms, self.EARLY_MS)

    def decide(self, frames: "queue.Queue[bytes]", ended: threading.Event, stop: threading.Event) -> Decision:
        """Stream `frames` (24 kHz PCM16) until `ended` is set and return what to do. Raises LiveError."""
        ws, warm = self._take()
        try:
            return self._decide(ws, warm, frames, ended, stop)
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001 - it is over either way
                pass

    def _decide(self, ws: Any, warm: bool, frames: "queue.Queue[bytes]", ended: threading.Event,
                stop: threading.Event) -> Decision:
        def send(obj: dict[str, Any]) -> None:
            try:
                ws.send(json.dumps(obj, ensure_ascii=False))
            except Exception as e:  # noqa: BLE001
                raise LiveError(f"realtime could not send: {e}") from e

        def append(pcm: bytes) -> None:
            send({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()})

        if not warm:
            ws.recv(timeout=10)  # session.created
            send({"type": "session.update", "session": self._session_config()["session"]})
        spoke = talking = False
        closed = asked = decided = 0.0
        waiting: set[str] = set()  # sentences sent whose words haven't come back
        words: dict[str, str] = {}
        out = Decision()
        said = looked = ""
        look = self.look
        while not stop.is_set():
            try:
                while True:
                    append(frames.get_nowait())
            except queue.Empty:
                pass
            now = time.monotonic()
            if ended.is_set() and not closed and frames.empty():
                # The server counts silence in audio time: sent at once, it ends the last sentence without the wait.
                append(b"\0\0" * (24 * (self.silence_ms + 200)))
                closed = now
            if closed and not asked:
                if spoke and not talking and now - closed > self.GRACE:
                    asked = now
                elif not spoke and now - closed > 1.5:
                    raise NothingHeard("no speech was heard")
                if asked:
                    send({"type": "response.create"})
            if closed and now - closed > self.DECIDE_WAIT:
                raise LiveError("realtime did not decide in time")
            heard = " ".join(w for w in words.values() if w).strip()
            if closed and heard and look is not None and about_the_screen(heard):
                look()  # once, beside the model's choice
                look = None
            if closed and heard and heard != looked and not waiting and not talking and not decided:
                # The words alone may say it: the time, a plain command, or a click on something in sight. Then nobody
                # has to wait for the model's choice.
                looked = heard
                out.text = clock.answer(heard)
                if out.text:
                    decided = now
                args = None
                if not out.text and self._can_click():
                    args = on_screen.plain_args(heard, getattr(self.agent, "ctx", None), self.cfg) or (
                        on_screen.reflex_args(heard) if on_screen.on_screen_request(heard) else None)
                if args is not None:
                    out.call, decided = _call("reflex", args), now
            self.so_far = "" if waiting or talking else heard
            if decided and (not waiting or now - decided > self.WORDS_GRACE):
                return self._finish(out, heard, closed, decided)
            try:
                raw = ws.recv(timeout=0.02)
            except TimeoutError:
                continue
            except Exception as e:  # noqa: BLE001 - the connection dropped
                raise LiveError(f"realtime connection dropped: {e}") from e
            ev = self._decode(raw)
            kind = str(ev.get("type") or "")
            if kind == "input_audio_buffer.speech_started":
                spoke = talking = True
            elif kind == "input_audio_buffer.committed":
                talking = False
                if self.transcribe:
                    waiting.add(str(ev.get("item_id") or ""))
                    words.setdefault(str(ev.get("item_id") or ""), "")
                if closed and not asked:
                    asked = time.monotonic()
                    send({"type": "response.create"})
            elif kind == "conversation.item.input_audio_transcription.completed":
                item = str(ev.get("item_id") or "")
                words[item] = str(ev.get("transcript") or "").strip()
                waiting.discard(item)
            elif kind == "conversation.item.input_audio_transcription.failed":
                waiting.discard(str(ev.get("item_id") or ""))
            elif kind in ("response.output_text.delta", "response.text.delta", "response.output_audio_transcript.delta",
                          "response.audio_transcript.delta"):
                said += str(ev.get("delta") or "")
            elif kind == "response.function_call_arguments.done" and not decided:
                out.call, decided = _call(str(ev.get("name") or ""), _args(ev.get("arguments"))), time.monotonic()
            elif kind == "response.done" and not decided:
                resp = ev.get("response")
                status = str(resp.get("status") or "") if isinstance(resp, dict) else ""
                if status in ("failed", "incomplete", "cancelled") or not said.strip():
                    raise LiveError(f"realtime gave no answer ({status or 'empty'})")
                out.text, decided = said.strip(), time.monotonic()
            elif kind == "error":
                info = ev.get("error")
                msg = json.dumps(info if info is not None else ev, ensure_ascii=False)[:300]
                if "modalit" in msg.lower() and type(self).text_only:
                    type(self).text_only = False
                raise LiveError(f"realtime error: {msg}")
        raise LiveError("stopped")

    def _finish(self, out: Decision, heard: str, closed: float, decided: float) -> Decision:
        name = str(out.call["function"]["name"]) if out.call else ""
        args = _args(out.call["function"]["arguments"]) if out.call else {}
        out.words = heard or str(args.get("request") or (args.get("goal") if name in ("on_screen", "reflex") else "") or "")
        if out.call is not None:
            swap = on_screen.reroute(name, args, out.words) if self._can_click() else None
            if name == "hand_over":
                out.call = None
            if swap is not None:
                out.call = _call("reflex", swap)
            elif name == "on_screen":
                goal = " ".join(str(args.get("goal") or "").split())
                out.call = _call("reflex", on_screen.reflex_args(goal, str(args.get("text") or ""))) if goal else None
        if not out.words.strip():
            raise LiveError("the words of the request did not arrive")
        out.times = {"decided_ms": round((decided - closed) * 1000), "ready_ms": round((time.monotonic() - closed) * 1000)}
        self.log(f"live bar: {name or ('answer' if out.text else 'words')} {out.times['ready_ms'] / 1000:.2f} s after the "
                 "user finished")
        return out


def _args(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}") if isinstance(raw, str) else raw
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"id": "live_" + format(time.monotonic_ns() & 0xFFFFFFFF, "x"), "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
