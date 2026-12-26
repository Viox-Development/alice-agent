"""The bar's open microphone with ChatGPT's live voice model: pressed once, it hears one request after the other.

A held key makes one request of all that is said (alice/voice/live_command.py). Here the user presses once and talks whenever
they like, as with the one live model of alice/voice/one_model_bar.py, whose `Ear` this shares: the sound, the speech
detection, what the computer plays taken out of it, a lost connection, a minute without a word. `OpenCommands` is what `Ear`
talks to. One connection stays open, and every sentence in it is decided as a request of its own:

* The server says when somebody speaks and writes the words down. What ends a request is the bar's own pause ([live]
  auto_stop, alice/voice/complete.py), not the server's: a pause to think never makes half a sentence a request.
* The model chooses the first step, as for a held key. It may also say that the words were not meant for ALICE (`not_for_me`):
  a call, a video, somebody in the room. Then nothing happens.
* Afterwards the sentence is taken out of the connection. What happened stands in the chat, and the model is told its last
  lines when the user speaks again: old sound is not paid for, and does not mix with what is new.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from typing import Any, Callable

from alice.reflex.target import about_the_screen
from alice.voice import clock, on_screen
from alice.voice.complete import verdict
from alice.voice.live import LiveError
from alice.voice.live_chatgpt import resample_16_to_24
from alice.voice.live_command import CommandSession, Decision, _args, _call
from alice.voice.one_model_bar import Ear

OPENED = """You are ALICE. The user opened the microphone of a small bar on their computer screen and talks to you, usually
in {language}. Answer each request with ONE tool call, at once, without any text before it.
- The microphone stays open, so you also hear what is not for you: they talk with friends in a call, answer somebody, or a
video plays. For that: `not_for_me`. Your name, a wish for the computer, a question about the screen or about what you did
is always for you, and so is what they say when you can't tell.
"""

_NAME = re.compile(r"^\s*(?:(?:hey|hay|hei|ok|okay)[\s,]+)?alice\b[\s,.!:]*", re.IGNORECASE)
NOT_FOR_ME = {
    "type": "function", "name": "not_for_me",
    "description": "What was said is plainly not meant for you: a call, a video, somebody else in the room. Nothing happens.",
    "parameters": {"type": "object", "properties": {}},
}


class OpenCommands(CommandSession):
    MORE = 1.0  # s longer after half a sentence
    WORDS_LATE = 2.0  # s after the pause in which the words may still come; then the model decides by the sound alone
    KEEP = 20 * 32000  # bytes of a sentence without an answer, for the next connection

    def __init__(self, cfg: Any, agent: Any, log: Callable[[str], None] = lambda s: None,
                 connect: Callable[..., Any] | None = None, pause: float = 1.2, busy: Callable[[], bool] = lambda: False):
        super().__init__(cfg, agent, log=log, connect=connect)
        self.pause, self._busy = pause, busy
        self.tell_early()
        # what Ear reads and sets
        self.ear: Any = None
        self.on_heard: Callable[[str], None] = lambda text: None
        self.asleep = self.killed = self.leaving = self.mending = False
        self.lost, self.sound = "", b""
        # what the bar gives
        self.on_step: Callable[[Any], None] = lambda step: None
        self.on_speech: Callable[[], Any] = lambda: None  # somebody speaks: a job that runs waits for the words
        self.on_nothing: Callable[[], None] = lambda: None  # ...and there were none for it
        self.along: Any = None  # what the user attached to what they say next
        self._ws: Any = None
        self._over = threading.Event()
        self._all_said = False  # the microphone is off: nothing more comes, so no pause is waited for
        self._first = True  # nothing was said since the press: those words are for ALICE
        self._calls: list[str] = []  # items of the model's own in the connection
        self._skip = 0  # answers that were taken back before they began
        self._new()

    def _new(self) -> None:
        """The next sentence."""
        self._talking = False
        self._quiet_at = 0.0  # when the last word ended
        self._waiting: set[str] = set()
        self._words: dict[str, str] = {}
        self._undo()

    def _undo(self) -> None:
        self._asked = self._decided = 0.0
        self._answer, self._said, self._out = "", "", Decision()

    # ------------------------------------------------------------------ setup
    def _instructions(self) -> str:
        text = super()._instructions()
        return OPENED.replace("{language}", self._language()) + text[text.index("\n", text.index("without any text before it.")) + 1:]

    def _language(self) -> str:
        from alice.i18n import LANGUAGE_NAMES

        return LANGUAGE_NAMES.get(self.language, self.language)

    def _tool_specs(self) -> list[dict[str, Any]]:
        return [NOT_FOR_ME, *super()._tool_specs()]

    # ------------------------------------------------------------------ what Ear asks for
    @property
    def usable(self) -> bool:
        return self._ws is not None and not self.lost and not self._over.is_set()

    @property
    def in_turn(self) -> bool:
        return bool(self._busy())

    def connect(self) -> None:
        ws = self._open()
        try:
            ws.recv(timeout=10)  # session.created
            ws.send(json.dumps({"type": "session.update", "session": self._session_config()["session"]}, ensure_ascii=False))
        except Exception as e:  # noqa: BLE001
            ws.close()
            raise LiveError(f"realtime did not begin: {e}") from e
        self._ws = ws
        threading.Thread(target=self._read, daemon=True, name="alice-live-open").start()

    def hear(self, pcm: bytes, speech: bool) -> None:
        busy = speech or self._talking or bool(self._words)
        self.sound = (self.sound + pcm)[-(self.KEEP if busy else 32000):]
        self._send({"type": "input_audio_buffer.append", "audio": base64.b64encode(resample_16_to_24(pcm)).decode()})

    def show(self, att: Any) -> None:
        if not (isinstance(att, dict) and att.get("kind") == "files"):  # the files go with the request anyway
            self.along = att

    def look(self) -> None:
        """No pictures go to this model."""

    def pause_hands(self, _seconds: float) -> None:
        self.on_speech()

    def no_more(self) -> None:
        self._all_said = True

    def first(self, step: Any) -> Any:
        return step

    def leave(self) -> None:
        """Nothing of the turn goes on here."""

    def close(self) -> None:
        self._over.set()
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001 - it is over either way
                pass

    # ------------------------------------------------------------------ the connection
    def _send(self, obj: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            raise LiveError("the connection is closed")
        try:
            ws.send(json.dumps(obj, ensure_ascii=False))
        except Exception as e:  # noqa: BLE001
            self.lost = self.lost or f"realtime could not send: {e}"
            raise LiveError(self.lost) from e

    def _read(self) -> None:
        ws = self._ws
        while self.usable:
            try:
                raw = ws.recv(timeout=0.03)
            except TimeoutError:
                raw = None
            except Exception as e:  # noqa: BLE001 - the connection dropped
                self.lost = self.lost or f"realtime connection dropped: {e}"
                return
            try:
                if raw is not None:
                    self._event(self._decode(raw))
                self._go_on()
            except LiveError as e:
                self.lost = self.lost or str(e)
            except Exception as e:  # noqa: BLE001 - one sentence is lost, the microphone is not
                self.log(f"live bar: a sentence could not be answered ({type(e).__name__}: {e})")
                self._done()

    def _event(self, ev: dict[str, Any]) -> None:
        kind, item = str(ev.get("type") or ""), str(ev.get("item_id") or "")
        if kind == "input_audio_buffer.speech_started":
            if not self._words:
                self._send({"type": "session.update", "session": {"type": "realtime", "instructions": self._instructions()}})
            self._talking = True
            if self._asked and not self._decided:  # they go on: it was half of what they want
                if self._answer:
                    self._send({"type": "response.cancel", "event_id": "drop"})
                else:
                    self._skip += 1
                self._undo()
            if self.in_turn:
                self.on_speech()
        elif kind == "input_audio_buffer.speech_stopped":
            self._talking, self._quiet_at = False, time.monotonic() - self.silence_ms / 1000
        elif kind == "input_audio_buffer.committed":
            self._talking = False
            self._quiet_at = self._quiet_at or time.monotonic() - self.silence_ms / 1000
            self._words.setdefault(item, "")
            if self.transcribe:
                self._waiting.add(item)
        elif kind == "conversation.item.input_audio_transcription.completed" and item in self._words:
            self._waiting.discard(item)
            self._words[item] = _real(str(ev.get("transcript") or ""))
            if self._heard:
                self.on_heard(self._heard)
        elif kind == "conversation.item.input_audio_transcription.failed":
            self._waiting.discard(item)
        elif kind == "error":
            info = ev.get("error")
            if isinstance(info, dict) and info.get("event_id") == "drop":
                return  # it was gone already
            msg = json.dumps(info if info is not None else ev, ensure_ascii=False)[:300]
            if "modalit" in msg.lower() and CommandSession.text_only:
                CommandSession.text_only = False
            raise LiveError(f"realtime error: {msg}")
        elif kind.startswith("response."):
            self._response(kind, ev)

    def _response(self, kind: str, ev: dict[str, Any]) -> None:
        resp = ev.get("response") if isinstance(ev.get("response"), dict) else {}
        rid = str(ev.get("response_id") or resp.get("id") or "")
        if kind == "response.created":
            if self._skip:
                self._skip -= 1
                self._send({"type": "response.cancel", "event_id": "drop"})
            else:
                self._answer = rid
            return
        made = ev.get("item")
        if kind == "response.output_item.done" and isinstance(made, dict) and made.get("id"):
            if self._asked:
                self._calls.append(str(made["id"]))
            else:  # its sentence is over
                self._drop([str(made["id"])])
        if not self._asked or self._decided or rid != self._answer:
            return
        if kind in ("response.output_text.delta", "response.text.delta", "response.output_audio_transcript.delta",
                    "response.audio_transcript.delta"):
            self._said += str(ev.get("delta") or "")
        elif kind == "response.function_call_arguments.done":
            self._out.call, self._decided = _call(str(ev.get("name") or ""), _args(ev.get("arguments"))), time.monotonic()
        elif kind == "response.done":
            status = str(resp.get("status") or "")
            if status in ("failed", "incomplete", "cancelled") or not self._said.strip():
                raise LiveError(f"realtime gave no answer ({status or 'empty'})")
            self._out.text, self._decided = self._said.strip(), time.monotonic()

    # ------------------------------------------------------------------ one sentence
    @property
    def _heard(self) -> str:
        return " ".join(w for w in self._words.values() if w).strip()

    def _go_on(self) -> None:
        if not self._words or self._talking:
            return
        now, heard = time.monotonic(), self._heard
        if not self._asked:
            if self._waiting and now - self._quiet_at < self.pause + self.WORDS_LATE:
                return
            if not self._waiting and not heard:  # a cough, a door, or what is made up in silence
                self._nothing()
                return
            says = "whole" if self._all_said else verdict(heard)
            if says != "whole" and now - self._quiet_at < self.pause + (self.MORE if says == "open" else 0):
                return
            self._ask(heard, now)
        elif self._decided:
            if not self._waiting or now - self._decided > self.WORDS_GRACE:
                self._decide_now(heard)
        elif now - self._asked > self.DECIDE_WAIT:
            raise LiveError("realtime did not decide in time")

    def _ask(self, heard: str, now: float) -> None:
        self._asked = now
        if self.look_ahead is not None and heard and about_the_screen(heard):
            self.look_ahead()  # once, beside the model's choice
        # The words alone may say it (`CommandSession`). Not later on, unless they name ALICE: a video says "click there" too.
        named = _NAME.sub("", heard, count=1).strip()
        if heard and (self._first or named != heard):
            heard = named or heard
            self._out.text = clock.answer(heard)
            args = None
            if not self._out.text and self._can_click():
                args = on_screen.plain_args(heard, getattr(self.agent, "ctx", None), self.cfg) or (
                    on_screen.reflex_args(heard) if on_screen.on_screen_request(heard) else None)
            if args is not None:
                self._out.call = _call("reflex", args)
            if self._out.text or args is not None:
                self._decided = now
                return
        self._send({"type": "response.create"})

    look_ahead: Callable[[], None] | None = None  # reads the user's window for the step to come (#1587)

    def _decide_now(self, heard: str) -> None:
        out = self._out
        if out.call is not None and out.call["function"]["name"] == "not_for_me":
            self.log("live bar: not said to ALICE")
            self._nothing()
            return
        try:
            step = self._finish(out, heard, self._quiet_at, self._decided)
        except LiveError:  # no words came, and the model named none
            self._nothing()
            return
        step.along, self.along = self.along, None
        self._first = False
        self._done()
        self.on_step(step)

    def _nothing(self) -> None:
        self._done()
        if self.ear is not None:
            self.ear.answered(kept=True)
        self.on_nothing()

    def _done(self) -> None:
        old = [i for i in (*self._words, *self._calls) if i]
        self._new()
        self._calls, self.sound = [], b""
        self._drop(old)

    def _drop(self, items: list[str]) -> None:
        for i in items:
            try:
                self._send({"type": "conversation.item.delete", "item_id": i, "event_id": "drop"})
            except LiveError:
                return  # `lost` says so


def _real(text: str) -> str:
    from alice.voice.stt import nothing_said

    text = text.strip()
    return "" if nothing_said(text) else text


class OpenEar(Ear):
    """`Ear` for `OpenCommands`: another service, so the state of the Gemini account says nothing about it."""

    def _hopeless(self, why: str, s: Any) -> bool:
        return s is None or LiveError(why).limited
