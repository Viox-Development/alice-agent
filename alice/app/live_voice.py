"""The ALICE Live bar's microphone, straight to the live voice model.

The bar opens a talk when it starts recording and sends the sound as it comes (24 kHz PCM16, about ten pieces a second);
`alice.voice.live_command.CommandSession` passes it on and, once the user has finished, says what they asked for and what
the first step is. The bar then sends the words like a typed message, with `first` naming that step, which stays here:
the page never says what to run. The bar keeps recording as before all the while, so whenever this path is not there or
fails, the recording goes to speech-to-text and nothing the user said is lost.

With `[live] one_model` on (#1590) and ALICE using the computer (Drive), the one live model takes the talk instead: it sees
the screen too and stays for the whole job (alice/voice/one_model_bar.py). If it fails while the user still talks, the same
sound goes on to the path above; later than that, the recording is transcribed. Pressing the microphone then opens it until
it is pressed again; `Ear` listens, and what it understands starts a turn here.
"""

from __future__ import annotations

import queue
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from alice.app.live import auto_stop
from alice.i18n import _
from alice.voice.complete import verdict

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
    one: bool = False  # the one live model has it
    pauses: bool = False  # a pause ends it (no key is held): the bar is told whether the words are a whole command
    joins: Any = None  # the session at work that hears it: more words for a running job
    kept: list[bytes] = field(default_factory=list)  # the sound so far, for the path that takes over
    lock: threading.Lock = field(default_factory=threading.Lock)


class LiveVoice:
    def __init__(self, state: Any, factory: Callable[[Any, Any], Any] | None = None):
        self.state = state
        self._factory = factory
        self._talk: Talk | None = None
        self._first: dict[str, tuple[float, str, dict[str, Any]]] = {}
        self._pilots: dict[str, Any] = {}  # the session that goes on after a kept first step
        self.ear: Any = None  # the open microphone
        from alice.voice import one_model
        from alice.voice.kept_line import Line

        # A connection of the one live model between two requests; the two ways of listening set it up differently
        self._lines = {way: Line(lambda: one_model.enabled(state.cfg), self._log) for way in (False, True)}
        self._ear_id = ""
        self._floor_at = 0.0
        self._rest_until = self._one_rest = 0.0
        self._lock = threading.Lock()

    def _log(self, line: str) -> None:
        if self._factory is None:
            from alice.voice.assistant import voice_log

            voice_log(line)

    def _session(self) -> Any:
        agent = self.state.live_chat().agent
        if self._factory is not None:
            return self._factory(self.state.cfg, agent)
        from alice.app import live
        from alice.voice.live_command import CommandSession

        session = CommandSession(self.state.cfg, agent, log=self._log)
        session.look = lambda: live.read_ahead(self.state)
        return session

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

    # ------------------------------------------------------------------ one live model (#1590)
    def one_model(self) -> bool:
        """Would the one live model take what is said now?"""
        from alice.voice import live_models, one_model

        if time.monotonic() < self._one_rest or not one_model.ready(self.state.cfg) or live_models.unpaid(self.state.cfg):
            return False
        try:
            import websockets.sync.client  # noqa: F401

            from alice.app.live import _mode

            # Guide, Preview and Background don't use the screen the way it does: the chat model has their rules.
            return _mode(self.state, getattr(self.state, "live", None)) == "drive"
        except Exception:  # noqa: BLE001 - not here: the path of before
            return False

    def _bar_session(self, open_mic: bool = False) -> Any:
        from alice.voice.one_model_bar import BarSession

        s = BarSession(self.state.cfg, self.state.live_chat().agent, log=self._log, open_mic=open_mic, line=self._lines[open_mic])
        s.on_words, s.on_said, s.on_stop = self._words, self._said, self._stop_said
        if open_mic:
            s.on_step = lambda step: self._heard(s, step)
            s.on_speech = self._at_work
        return s

    def _publish(self, ev: dict[str, Any]) -> None:
        self.state.live_chat().ui.publish(ev)

    def _words(self, text: str) -> None:
        self._publish({"type": "user", "text": text, "mi": None, "images": [], "steer": True})

    def _said(self, text: str) -> None:
        self._publish({"type": "live_said", "text": text})

    def _stop_said(self) -> None:
        from alice import session as sess
        from alice.voice import floor

        floor.stop_all(floor.BAR)
        self.state.stop(sess.LIVE_SID)

    def _at_work(self) -> bool:
        """The user speaks into the open microphone: a job that runs sends no input until the words are here (#1582)."""
        from alice.app import live

        live.listening(self.state, True)
        return bool(self.state.live_chat().busy)

    def _stop_if_said(self, words: str, session: Any) -> bool:
        """"Dur" to a bar that does nothing now: it is for ALICE's voice, or for work begun elsewhere. No model is asked."""
        from alice.modes.interject import stop_words

        if not stop_words(words):
            return False
        if session is not None:
            session.leave()
        self._stop_said()
        self._publish({"type": "live_said", "text": _("Stopped")})
        return True

    def _mine(self) -> None:
        """The bar's microphone sends: "Hey Alice" and a call leave the words to it (#1640)."""
        from alice.voice import floor

        if time.monotonic() - self._floor_at > 1:
            self._floor_at = time.monotonic()
            floor.take(floor.BAR)

    def _listens_no_more(self) -> None:
        from alice.voice import floor

        self._floor_at = 0.0
        floor.free(floor.BAR)

    def _heard(self, session: Any, step: Any) -> None:
        """The open microphone heard a request while no turn of its own runs: it goes the way of a typed one."""
        from alice import session as sess
        from alice.app import live
        from alice.voice.live import LiveError

        try:
            got = session.first(step)
        except LiveError:  # an answer to nobody: a cough, the end of a stopped job
            session.leave()
            live.listening(self.state, False)
            return
        if self._stop_if_said(got.words, session):
            return
        if self.state.live_chat().busy:  # a typed request is being worked on: the words join it
            session.leave()
            self.state.send(got.words, sid=sess.LIVE_SID)
            return
        ok, error = self.state.send(got.words.strip(), sid=sess.LIVE_SID, first=self._keep(got),
                                    timing={"via": "one-model", "since_ms": got.times.get("ready_ms"), **got.times})
        if not ok:
            session.leave()
            self._log(f"live bar: the request could not start: {error}")

    def _by_text(self, pcm: bytes) -> None:
        """One sentence of the open microphone while the live model can't be used: speech-to-text and the chat model."""
        from alice import session as sess
        from alice.app import live
        from alice.voice.audio import Audio

        began = time.monotonic()
        try:
            text = live._stt(self.state).transcribe_file(Audio(pcm, 16000).to_wav(), "speech.wav").strip()
        except Exception as e:  # noqa: BLE001 - said in the bar: the user is waiting for something to happen
            self._log(f"live bar: speech-to-text failed too ({type(e).__name__}: {e})")
            self._publish({"type": "info", "level": "err", "text": _("not understood: {error}", error=str(e)[:200])})
            return
        if text:
            took = round((time.monotonic() - began) * 1000)
            self.state.send(text, sid=sess.LIVE_SID, timing={"via": "stt", "since_ms": took, "stt_ms": took})

    def _open_ear(self) -> dict[str, Any]:
        from alice.voice import one_model
        from alice.voice.one_model_bar import Ear, voice_gate

        self.state.live_chat()
        tid = secrets.token_hex(8)

        def closed(why: str) -> None:
            with self._lock:
                if self._ear_id == tid:
                    self.ear, self._ear_id = None, ""
                    self._listens_no_more()
            self.state.bus.publish({"type": "live", "ear": False})

        ear = Ear(lambda: self._bar_session(open_mic=True), self._by_text, closed, voice_gate(self.state.cfg, self._log), self._log,
                  on=lambda: one_model.enabled(self.state.cfg))
        with self._lock:
            old, self.ear, self._ear_id = self.ear, ear, tid
        if old is not None:
            old.close("opened again")
        self.state.bus.publish({"type": "live", "ear": True})
        return {"ok": True, "live": True, "open": True, "id": tid}

    # ------------------------------------------------------------------ a talk
    def start(self, open_mic: bool = False) -> dict[str, Any]:
        """The bar started listening. {"live": False}: it only records, as before. `open_mic`: the user pressed the
        microphone and will talk until they press it again; {"open": True} says that this is how it listens now."""
        one = self.one_model()
        if not one and not self.available():
            return {"ok": True, "live": False}
        chat = self.state.live_chat()
        if one and not chat.busy:
            from alice.safety.killswitch import global_kill_switch

            global_kill_switch.reset()  # as a typed request does: the stop belonged to an earlier one, and blocks the pictures
        if one and open_mic:
            return self._open_ear()
        pilot = getattr(chat.agent, "pilot", None) if chat.busy else None
        if chat.busy and not (pilot is not None and pilot.usable):  # what is said while ALICE works joins that work as text
            return {"ok": True, "live": False}
        talk = Talk(id=secrets.token_hex(8), session=pilot or (self._bar_session() if one else self._session()), one=one,
                    joins=pilot)
        if open_mic and not one and pilot is None and auto_stop(self.state.cfg) > 0:
            talk.pauses = True
            self._early(talk.session)
        with self._lock:
            old, self._talk = self._talk, talk
        if old is not None:
            old.stop.set()
        threading.Thread(target=self._run, args=(talk,), daemon=True, name="alice-live-voice").start()
        return {"ok": True, "live": True, "id": talk.id}

    @staticmethod
    def _early(session: Any) -> None:
        tell = getattr(session, "tell_early", None)
        if callable(tell):
            tell()

    def _run(self, talk: Talk) -> None:
        from alice.voice import live_models
        from alice.voice.live import LiveError
        from alice.voice.live_command import NothingHeard
        from alice.voice.one_model import rest_after

        try:
            while True:
                try:
                    if talk.joins is not None:
                        talk.joins.listen(talk.frames, talk.ended, talk.stop)
                    else:
                        talk.decision = talk.session.decide(talk.frames, talk.ended, talk.stop)
                    return
                except Exception as e:  # noqa: BLE001 - the bar falls back to speech-to-text, whatever it was
                    talk.error = f"{type(e).__name__}: {e}"
                    if talk.stop.is_set():
                        return
                    who = "the one live model" if talk.one else "the live voice model"
                    self._log(f"live bar: {who} did not answer ({talk.error[:200]})")
                    if not isinstance(e, NothingHeard):
                        limited = isinstance(e, LiveError) and e.limited
                        until = time.monotonic() + (LIMIT_REST if limited else FAIL_REST)
                        if talk.one and limited and talk.joins is None and live_models.fresh(self.state.cfg):
                            self._start_over(talk, one=True)  # the next model hears the same words
                            continue
                        if talk.one:
                            self._one_rest = time.monotonic() + rest_after(self.state.cfg, limited)
                        else:
                            self._rest_until = until
                    if not talk.one or talk.joins is not None or talk.ended.is_set() or not self.available():
                        return
                    self._start_over(talk)
        finally:
            talk.done.set()

    def _start_over(self, talk: Talk, one: bool = False) -> None:
        """The one live model failed: another one (`one`), or today's while the user is still talking, hears it all from
        the beginning."""
        frames: queue.Queue[bytes] = queue.Queue(maxsize=FRAMES_MAX)
        with talk.lock:
            for pcm in talk.kept[-FRAMES_MAX:]:
                frames.put_nowait(pcm)
            if not one:
                talk.kept = []
            talk.frames, talk.one, talk.error = frames, one, ""
        talk.session = self._bar_session() if one else self._session()

    def _get(self, tid: str) -> Talk | None:
        with self._lock:
            talk = self._talk
        return talk if talk is not None and secrets.compare_digest(talk.id, str(tid)) else None

    def _ear(self, tid: str) -> Any:
        with self._lock:
            return self.ear if self._ear_id and secrets.compare_digest(self._ear_id, str(tid)) else None

    def mic(self, tid: str, pcm: bytes) -> dict[str, Any]:
        pcm = pcm[:len(pcm) - len(pcm) % 2]
        ear = self._ear(tid)
        if ear is not None:
            self._mine()
            return {"ok": ear.feed(pcm)}
        talk = self._get(tid)
        if talk is None or talk.done.is_set():
            return {"ok": False, "live": False}
        try:
            with talk.lock:
                talk.frames.put_nowait(pcm)
                if talk.one and len(talk.kept) < FRAMES_MAX:
                    talk.kept.append(pcm)
        except queue.Full:  # a gap in the sentence would change it: the recording has all of it
            talk.error = "the sound piled up"
            talk.stop.set()
            return {"ok": False, "live": False}
        if talk.pauses:
            return {"ok": True, "pause": verdict(getattr(talk.session, "so_far", ""))}
        return {"ok": True}

    def end(self, tid: str) -> dict[str, Any]:
        """The user finished. {"ok", "text", "first"}: what they said and the key of the first step ("" = none)."""
        ear = self._ear(tid)
        if ear is not None:
            ear.close()
            return {"ok": True, "live": True, "done": True}
        talk = self._get(tid)
        if talk is None:
            return {"ok": False, "live": False}
        talk.ended.set()
        talk.done.wait(getattr(talk.session, "DECIDE_WAIT", 4.0) + 1.0)
        talk.stop.set()
        self._listens_no_more()
        got = talk.decision
        with self._lock:
            if self._talk is talk:
                self._talk = None
        if talk.joins is not None and not talk.error:  # the job that runs heard it: nothing to send
            return {"ok": True, "live": True, "done": True}
        if got is None or not got.words.strip():
            return {"ok": False, "live": False}
        if not self.state.live_chat().busy and self._stop_if_said(got.words, got.pilot):
            return {"ok": True, "live": True, "done": True}
        first = self._keep(got)
        return {"ok": True, "live": True, "text": got.words.strip(), "first": first, **got.times}

    def cancel(self, tid: str) -> dict[str, Any]:
        ear = self._ear(tid)
        if ear is not None:
            ear.close()
        talk = self._get(tid)
        if talk is not None:
            talk.stop.set()
        return {"ok": True}

    # ------------------------------------------------------------------ the first step
    def _keep(self, got: Any) -> str:
        if got.call is not None:
            step: dict[str, Any] = {"content": "", "tool_calls": list(got.calls) or [got.call]}
        elif got.text:
            step = {"content": got.text}
        else:
            return ""
        key = secrets.token_hex(8)
        now = time.monotonic()
        with self._lock:
            self._first = {k: v for k, v in self._first.items() if now - v[0] < FIRST_FOR}
            self._first[key] = (now, got.words.strip(), step)
            if got.pilot is not None:
                self._pilots[key] = got.pilot
        if got.pilot is not None:
            late = threading.Timer(FIRST_FOR, self._drop_pilot, (key,))
            late.daemon = True
            late.start()
        return key

    def _drop_pilot(self, key: str) -> None:
        with self._lock:
            pilot = self._pilots.pop(key, None)
        if pilot is not None:
            pilot.leave()

    def begin(self, chat: Any, text: str, key: str) -> None:
        """A message starts a turn: with its first step, and with the live model that goes on after it."""
        from alice.voice import floor

        began = time.monotonic()
        floor.watch(floor.BAR, lambda: getattr(chat, "busy", False) or time.monotonic() - began < 2, lambda: self.state.stop(chat.sid))
        step = self.take_first(key, text) if key else None
        chat.agent.first = first_step(chat, text, step)
        with self._lock:
            pilot = self._pilots.pop(key, None)
        if pilot is None:
            return
        if step is not None and chat.agent.first is not None and pilot.usable:
            pilot.enter()
            chat.agent.pilot = pilot
        else:
            pilot.leave()

    def take_first(self, key: str, text: str) -> dict[str, Any] | None:
        """The step decided for exactly this message, once."""
        with self._lock:
            got = self._first.pop(str(key), None)
        if got is None or time.monotonic() - got[0] > FIRST_FOR or got[1] != text.strip():
            return None
        return got[2]


def first_step(chat: Any, text: str, step: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The assistant message a Live turn starts with, or None for the chat model to start it. A plain command
    ("aşağı kaydır", alice/reflex/instant.py) and one plain click on something the user sees (alice/reflex/target.py)
    need no model, however they reached the bar; `_close`: once that is done, neither does the end of the turn."""
    from alice.modes.policy import current_mode
    from alice.reflex import instant
    from alice.reflex.target import on_screen_request
    from alice.voice.live_command import _call
    from alice.voice import clock
    from alice.voice.on_screen import plain_args, reflex_args

    if step is None:
        told = clock.answer(text)  # "saat kaç?": this computer knows, no model has to
        if told:
            instant.forget()
            return {"role": "assistant", "content": told}
    tools = getattr(chat.agent, "tools", None) or {}
    if current_mode(chat.ctx) == "dry_run":
        return None  # a Preview's plan is the chat model's work
    args = plain_args(text, chat.ctx, getattr(chat.ctx, "config", None)) if "reflex" in tools else None
    if args is None:
        instant.forget()  # "tekrar" after this is about this request, not about a scroll before it
        if "reflex" in tools and on_screen_request(text):
            args = reflex_args(" ".join(text.split()))
    if step is None and args is not None:
        step = {"content": "", "tool_calls": [_call("reflex", args)]}
    if step is None:
        return None
    calls = step.get("tool_calls") or []
    if any(c["function"]["name"] not in tools for c in calls):
        return None
    return {"role": "assistant", **step, **({"_close": True, "_at": time.monotonic()} if args is not None and calls else {})}
