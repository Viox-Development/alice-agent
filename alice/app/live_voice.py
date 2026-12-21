"""The ALICE Live bar's microphone, straight to the live voice model.

The bar opens a talk when it starts recording and sends the sound as it comes (24 kHz PCM16, about ten pieces a second);
`alice.voice.live_command.CommandSession` passes it on and, once the user has finished, says what they asked for and what
the first step is. The bar then sends the words like a typed message, with `first` naming that step, which stays here:
the page never says what to run. The bar keeps recording as before all the while, so whenever this path is not there or
fails, the recording goes to speech-to-text and nothing the user said is lost.
"""

from __future__ import annotations

import queue
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

FRAMES_MAX = 1200  # about two minutes of sound waiting for a connection
FIRST_FOR = 30.0  # s: how long a decided first step waits for the bar's message
FAIL_REST = 60.0  # s: after a failed connection the bar goes straight to speech-to-text
LIMIT_REST = 3600.0  # s: the same after a usage limit, as in "Hey Alice"


def on(cfg: Any) -> bool:
    """[live] direct_voice: the bar's microphone goes straight to the live voice model when there is one."""
    data = getattr(cfg, "data", None) or {}
    value = (data.get("live", {}) or {}).get("direct_voice", True)
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Talk:
    id: str
    session: Any
    frames: "queue.Queue[bytes]" = field(default_factory=lambda: queue.Queue(maxsize=FRAMES_MAX))
    ended: threading.Event = field(default_factory=threading.Event)
    stop: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    decision: Any = None
    error: str = ""


class LiveVoice:
    def __init__(self, state: Any, factory: Callable[[Any, Any], Any] | None = None):
        self.state = state
        self._factory = factory
        self._talk: Talk | None = None
        self._first: dict[str, tuple[float, str, dict[str, Any]]] = {}
        self._rest_until = 0.0
        self._lock = threading.Lock()

    def _log(self, line: str) -> None:
        if self._factory is None:
            from alice.voice.assistant import voice_log

            voice_log(line)

    def _session(self) -> Any:
        agent = self.state.live_chat().agent
        if self._factory is not None:
            return self._factory(self.state.cfg, agent)
        from alice.voice.live_command import CommandSession

        return CommandSession(self.state.cfg, agent, log=self._log)

    def available(self) -> bool:
        """Would the bar's voice go to the live model now? (No connection is made.)"""
        if not on(self.state.cfg) or time.monotonic() < self._rest_until:
            return False
        if self._factory is not None:
            return True
        try:
            from alice.voice.live_command import CommandSession

            return bool(CommandSession(self.state.cfg, None).available)
        except Exception:  # noqa: BLE001 - no live voice model: the recording is transcribed
            return False

    # ------------------------------------------------------------------ a talk
    def start(self) -> dict[str, Any]:
        """The bar started listening. {"live": False}: it only records, as before."""
        if not self.available():
            return {"ok": True, "live": False}
        chat = self.state.live_chat()
        if chat.busy:  # what is said while ALICE works joins that work as text
            return {"ok": True, "live": False}
        talk = Talk(id=secrets.token_hex(8), session=self._session())
        with self._lock:
            old, self._talk = self._talk, talk
        if old is not None:
            old.stop.set()
        threading.Thread(target=self._run, args=(talk,), daemon=True, name="alice-live-voice").start()
        return {"ok": True, "live": True, "id": talk.id}

    def _run(self, talk: Talk) -> None:
        from alice.voice.live import LiveError
        from alice.voice.live_command import NothingHeard

        try:
            talk.decision = talk.session.decide(talk.frames, talk.ended, talk.stop)
        except Exception as e:  # noqa: BLE001 - the bar falls back to speech-to-text, whatever it was
            talk.error = f"{type(e).__name__}: {e}"
            if not talk.stop.is_set():
                self._log(f"live bar: the live voice model did not answer ({talk.error[:200]}); using speech-to-text")
                if not isinstance(e, NothingHeard):
                    limited = isinstance(e, LiveError) and e.limited
                    self._rest_until = time.monotonic() + (LIMIT_REST if limited else FAIL_REST)
        finally:
            talk.done.set()

    def _get(self, tid: str) -> Talk | None:
        with self._lock:
            talk = self._talk
        return talk if talk is not None and secrets.compare_digest(talk.id, str(tid)) else None

    def mic(self, tid: str, pcm: bytes) -> dict[str, Any]:
        talk = self._get(tid)
        if talk is None or talk.done.is_set():
            return {"ok": False, "live": False}
        try:
            talk.frames.put_nowait(pcm[:len(pcm) - len(pcm) % 2])
        except queue.Full:  # a gap in the sentence would change it: the recording has all of it
            talk.error = "the sound piled up"
            talk.stop.set()
            return {"ok": False, "live": False}
        return {"ok": True}

    def end(self, tid: str) -> dict[str, Any]:
        """The user finished. {"ok", "text", "first"}: what they said and the key of the first step ("" = none)."""
        talk = self._get(tid)
        if talk is None:
            return {"ok": False, "live": False}
        talk.ended.set()
        talk.done.wait(getattr(talk.session, "DECIDE_WAIT", 4.0) + 1.0)
        talk.stop.set()
        got = talk.decision
        with self._lock:
            if self._talk is talk:
                self._talk = None
        if got is None or not got.words.strip():
            return {"ok": False, "live": False}
        first = self._keep(got)
        return {"ok": True, "live": True, "text": got.words.strip(), "first": first, **got.times}

    def cancel(self, tid: str) -> dict[str, Any]:
        talk = self._get(tid)
        if talk is not None:
            talk.stop.set()
        return {"ok": True}

    # ------------------------------------------------------------------ the first step
    def _keep(self, got: Any) -> str:
        if got.call is not None:
            step: dict[str, Any] = {"content": "", "tool_calls": [got.call]}
        elif got.text:
            step = {"content": got.text}
        else:
            return ""
        key = secrets.token_hex(8)
        now = time.monotonic()
        with self._lock:
            self._first = {k: v for k, v in self._first.items() if now - v[0] < FIRST_FOR}
            self._first[key] = (now, got.words.strip(), step)
        return key

    def take_first(self, key: str, text: str) -> dict[str, Any] | None:
        """The step decided for exactly this message, once."""
        with self._lock:
            got = self._first.pop(str(key), None)
        if got is None or time.monotonic() - got[0] > FIRST_FOR or got[1] != text.strip():
            return None
        return got[2]


def first_step(chat: Any, text: str, step: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The assistant message a Live turn starts with, or None for the chat model to start it. One plain click on
    something the user sees needs no model, however it reached the bar (alice/reflex/target.py)."""
    from alice.modes.policy import current_mode
    from alice.reflex.target import on_screen_request
    from alice.voice.on_screen import reflex_args

    tools = getattr(chat.agent, "tools", None) or {}
    if current_mode(chat.ctx) == "dry_run":
        return None  # a Preview's plan is the chat model's work
    click = "reflex" in tools and on_screen_request(text)
    if step is None and click:
        from alice.voice.live_command import _call

        step = {"content": "", "tool_calls": [_call("reflex", reflex_args(" ".join(text.split())))]}
    if step is None:
        return None
    calls = step.get("tool_calls") or []
    if any(c["function"]["name"] not in tools for c in calls):
        return None
    return {"role": "assistant", **step, **({"_close": True} if click and calls else {})}
