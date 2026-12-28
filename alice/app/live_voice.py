"""The ALICE Live bar's microphone, straight to the live voice model.

The bar opens a talk when it starts recording and sends the sound as it comes (PCM16, about ten pieces a second);
`alice.voice.live_command.CommandSession` passes it on and, once the user has finished, says what they asked for and what
the first step is. The bar then sends the words like a typed message, with `first` naming that step, which stays here:
the page never says what to run. The bar keeps recording as before all the while, so whenever this path is not there or
fails, the recording goes to speech-to-text and nothing the user said is lost.

With `[live] one_model` on (#1590) none of that applies: the one live model takes every word, in every mode, and nothing else
quietly takes its place, no speech-to-text and no other voice model. It sees the screen too and stays for the whole job
(alice/voice/one_model_bar.py). Pressing the microphone opens it until it is pressed again (`Ear`); while a key is held it is
one request (`Talk`). When it can't be used, the bar says why.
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
from alice.voice.audio import Audio
from alice.voice.complete import verdict

FRAMES_MAX = 1200  # about two minutes of sound waiting for a connection
FIRST_FOR = 30.0  # s: how long a decided first step waits for the bar's message
FAIL_REST = 60.0  # s: after a failed connection the bar goes straight to speech-to-text
LIMIT_REST = 3600.0  # s: the same after a usage limit, as in "Hey Alice"


def on(cfg: Any) -> bool:
    """[live] direct_voice: the bar's microphone goes straight to ChatGPT's live voice when there is one. Not when
    [voice] live_backend says that only Gemini may hear the user."""
    data = getattr(cfg, "data", None) or {}
    if str((data.get("voice", {}) or {}).get("live_backend", "auto")).strip().lower() == "gemini":
        return False
    value = (data.get("live", {}) or {}).get("direct_voice", True)
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


def _along(got: Any) -> dict[str, Any]:
    """What the user attached to the words of `got` (a window, a part of the screen, a selection), as the chat takes it."""
    from alice.app import attachments

    att = getattr(got, "along", None)
    if not isinstance(att, dict):
        return {}
    name = str(att.get("title") or att.get("app") or "window")[:60]
    if att.get("kind") == "selection":
        name = "Selected text - " + name
    files, _bad = attachments.clean_files([{"name": name + ".txt", "text": str(att["text"])}] if att.get("text") else [])
    return {**({"images": [str(att["image"])]} if att.get("image") else {}), **({"files": files} if files else {})}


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
    late: bool = False  # nothing had come of it when the user had waited long enough
    one: bool = False  # the one live model has it
    pauses: bool = False  # a pause ends it (no key is held): the bar is told whether the words are a whole command
    joins: Any = None  # the session at work that hears it: more words for a running job
    kept: list[bytes] = field(default_factory=list)  # the sound so far, for the model that takes over
    lock: threading.Lock = field(default_factory=threading.Lock)
    mic: str = ""  # what it listens with
    mixed: Any = None  # takes out what the computer plays, where that is in it too (alice/voice/mixed_in.py)


# What is said of a microphone that also carries what the computer plays: "plain" and "room" are for the page alone
MIXED = ("plain", "room", "mixed", "unsure")


def _closed_text(why: str, chatgpt: bool = False) -> str:
    """Why the open microphone was closed when it wasn't the user who did it."""
    if chatgpt and why == "turned off":
        return _("Microphone off: the settings changed. Press it again")
    if chatgpt and why.startswith("failed: "):
        return _("Microphone off: ChatGPT's live voice doesn't answer. Press it again, and speech-to-text hears you")
    return {
        "nobody spoke for a while": _("Microphone off: nobody spoke for a minute"),
        "turned off": _("Microphone off: the one live model was turned off in Settings"),
        "stopped": _("Microphone off: stopped"),
        "the bar is gone": _("Microphone off: no sound came from it. Press it again"),
        "the sound piled up": _("Microphone off: this computer couldn't keep up. Press it again"),
    }.get(why, "")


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
        from alice.voice.one_model_bar import Jobs, Rules

        self.jobs = Jobs()  # what they asked for and nobody has begun
        self.rules = Rules()  # the user's lasting rules; a new connection is told them

        # A connection of the one live model between two requests; the two ways of listening set it up differently
        self._lines = {way: Line(lambda: one_model.enabled(state.cfg), self._log) for way in (False, True)}
        self._ear_id = ""
        self._floor_at = 0.0
        self._rest_until = 0.0
        self._rate = 24000  # of the sound that comes in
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

    def opens(self) -> bool:
        """Does the microphone stay open after a press, with ChatGPT's live voice? Not where only the user ends what they say
        ([live] auto_stop = 0). With the one live model it always does."""
        return not self.one_model() and auto_stop(self.state.cfg) > 0 and self.available()

    def _open_session(self) -> Any:
        """What hears the open microphone when it isn't the one live model."""
        from alice.app import live
        from alice.voice.live_open import OpenCommands

        s = OpenCommands(self.state.cfg, self.state.live_chat().agent, log=self._log, pause=auto_stop(self.state.cfg),
                         busy=lambda: bool(self.state.live_chat().busy))
        s.on_step = lambda step: self._heard(s, step)
        s.on_speech = self._at_work
        s.on_nothing = lambda: live.listening(self.state, False)
        s.look_ahead = lambda: live.read_ahead(self.state)
        return s

    # ------------------------------------------------------------------ one live model (#1590)
    def one_model(self) -> bool:
        """Does the one live model take what is said to the bar? Whether it can is found out by asking it."""
        from alice.voice import one_model

        return one_model.enabled(self.state.cfg)

    def _bar_session(self, open_mic: bool = False) -> Any:
        from alice.voice.one_model_bar import BarSession

        s = BarSession(self.state.cfg, self.state.live_chat().agent, log=self._log, open_mic=open_mic, line=self._lines[open_mic])
        s.on_words, s.on_said, s.on_stop = self._words, self._said, self._stop_said
        s.rules = self.rules
        s.jobs = self.jobs
        if open_mic:
            s.on_step = lambda step: self._heard(s, step)
            s.on_answer = lambda step: self._answers(s, step)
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

        self.jobs.clear()
        self.rules.rest()  # "dur" ends everything that would go on by itself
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

        ear = getattr(session, "ear", None) or self.ear  # one that was pressed again is no longer `self.ear`
        if ear is not None:
            ear.answered()
        try:
            got = session.first(step)
        except LiveError:  # an answer to nobody: a cough, the end of a stopped job
            session.leave()
            live.listening(self.state, False)
            return
        if self._stop_if_said(got.words, session):
            return
        chat = self.state.live_chat()
        if chat.busy and not self.state._turn_ends(chat):  # a typed request is being worked on: the words join it
            session.leave()
            ok, error = self.state.send(got.words, sid=sess.LIVE_SID, **_along(got))
            if not ok:
                self._not_begun(error)
            return
        ok, error = self._begins(got, ear)
        if not ok:
            session.leave()
            self._not_begun(error)

    def _begins(self, got: Any, ear: Any) -> tuple[bool, str | None]:
        """The turn of what the open microphone heard."""
        from alice import session as sess

        # The files given with these words: the live model has seen them, the chat keeps them (for a hand-over, and later)
        given = ear.files if ear is not None else None
        more = {"files": given["files"], "images": given["sent"]} if given else {}
        for key, extra in _along(got).items():
            more[key] = [*more.get(key, []), *extra]
        ok, error = self.state.send(got.words.strip(), sid=sess.LIVE_SID, first=self._keep(got),
                                    timing={"via": "one-model" if self.one_model() else "voice", "since_ms": got.times.get("ready_ms"), **got.times}, **more)
        if ok and given:
            self.took_files(ear)
        return ok, error

    def _answers(self, session: Any, step: Any) -> bool | None:
        """The open microphone heard a question, and its answer has begun: the bar shows it from the first words on. False: it
        is shown when it is whole, by `_heard`, which also says why when it can't be. None: another turn runs, not yet."""
        from alice.commands import match_phrase

        chat = self.state.live_chat()
        if chat.busy:
            return None
        if match_phrase(step.heard.strip()) is not None:
            return False
        got = session.begin_answer(step)
        if got is None:
            return False
        ear = getattr(session, "ear", None) or self.ear
        if ear is not None:
            ear.answered()
        ok, _error = self._begins(got, ear)
        if not ok:
            session.drop_answer(step)
        return ok

    def _not_begun(self, error: str | None) -> None:
        """The page knows nothing of a request that the open microphone made: it is told what became of it."""
        self._log(f"live bar: the request could not start: {error}")
        self._publish({"type": "info", "level": "err", "text": error or _("could not send")})

    def _open_ear(self, name: str = "", chatgpt: bool = False) -> dict[str, Any]:
        """`chatgpt`: its live voice hears the user, not the one live model."""
        from alice.voice import one_model
        from alice.voice.live import LiveError
        from alice.voice.live_open import OpenEar
        from alice.voice.one_model_bar import FAILED, Ear, voice_gate

        self.state.live_chat()
        tid = secrets.token_hex(8)

        def closed(why: str) -> None:
            with self._lock:
                if self._ear_id == tid:
                    self.ear, self._ear_id = None, ""
                    self._listens_no_more()
            lost = why.startswith(FAILED)
            if lost and chatgpt:  # the next press goes the way of a recording
                self._rest_until = time.monotonic() + (LIMIT_REST if LiveError(why).limited else FAIL_REST)
            failed = one_model.why_text(self.state.cfg, why[len(FAILED):]) if lost and not chatgpt else ""
            self.state.bus.publish({"type": "live", "ear": False, "ear_id": tid, "closed": _closed_text(why, chatgpt), "why": failed})

        def tell(state: str, text: str = "", better: str = "") -> None:
            if state in MIXED:
                self.state.bus.publish({"type": "live", "ear_id": tid, "mic": state, "better": better})
                return
            if state in ("waiting", "waited"):  # a line in the bar for a few seconds, over the words it is about
                self._publish({"type": "info", "level": "live", "text":
                               "" if state == "waited" else _("Still waiting for ChatGPT…") if chatgpt else _("Still waiting for Gemini…")})
                return
            self.state.bus.publish({"type": "live", "ear_id": tid, "hears": state, "said": text})

        gate = voice_gate(self.state.cfg, self._log)
        if chatgpt:
            ear: Any = OpenEar(self._open_session, closed, gate, self._log, on=self.opens, tell=tell, name=name)
        else:
            ear = Ear(lambda: self._bar_session(open_mic=True), closed, gate, self._log,
                      on=lambda: one_model.enabled(self.state.cfg), tell=tell, name=name)
        with self._lock:
            old, self.ear, self._ear_id = self.ear, ear, tid
        if old is not None:
            old.close("opened again")
        self.state.bus.publish({"type": "live", "ear": True, "ear_id": tid})
        return {"ok": True, "live": True, "open": True, "id": tid}

    # ------------------------------------------------------------------ a talk
    def note(self, d: dict[str, Any]) -> dict[str, Any]:
        """What a recording was like, for voice.log: numbers only."""
        try:
            seconds, top = float(d.get("seconds") or 0), float(d.get("loudest") or 0)
        except (TypeError, ValueError):
            return {"ok": False}
        self._log(f"live bar: recording ended after {seconds:.1f} s, loudest {top:.3f}, "
                  f"{'a voice was heard' if d.get('voice') is True else 'no voice was heard'}")
        return {"ok": True}

    def start(self, open_mic: bool = False, one: bool = False, mic: str = "", rate: Any = None) -> dict[str, Any]:
        """The bar started listening. {"live": False}: it only records, as before. `open_mic`: the user pressed the
        microphone and will talk until they press it again; {"open": True} says that this is how it listens now. `one`:
        the page has the one live model's way (no recording; sound at `rate`). `mic`: what it listens with, for voice.log."""
        from alice.voice import one_model

        page, one = one, self.one_model()
        try:
            self._rate = max(8000, min(192000, int(rate))) if page else 24000
        except (TypeError, ValueError):
            self._rate = 16000
        self._log(f"live bar: microphone \"{mic[:80]}\" at {rate} Hz, to "
                  + ("the one live model" if one else "the live voice model" if self.available() else "speech-to-text"))
        if one and not one_model.has_key(self.state.cfg):
            return {"ok": True, "live": False, "why": _("There is no Gemini API key. Add one in Settings > Model keys and accounts.")}
        if page and not one and open_mic and self.opens():
            return self._open_ear(mic, chatgpt=True)
        if page and not one:
            return {"ok": True, "live": False, "record": True, "why": _("The one live model was just turned off in Settings. Press the microphone again.")}
        if not one and not self.available():
            return {"ok": True, "live": False}
        chat = self.state.live_chat()
        if one and not chat.busy:
            from alice.safety.killswitch import global_kill_switch

            global_kill_switch.reset()  # as a typed request does: the stop belonged to an earlier one, and blocks the pictures
        if page and open_mic:
            return self._open_ear(mic)
        pilot = getattr(chat.agent, "pilot", None) if chat.busy else None
        pilot = pilot if pilot is not None and pilot.usable else None
        if chat.busy and pilot is None and not one:  # what is said while ALICE works joins that work as text
            return {"ok": True, "live": False}
        talk = Talk(id=secrets.token_hex(8), session=pilot or (self._bar_session() if one else self._session()), one=one,
                    joins=pilot, mic=mic)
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
                    if isinstance(e, NothingHeard):
                        return
                    limited = isinstance(e, LiveError) and e.limited
                    if talk.one:
                        if limited and talk.joins is None and live_models.fresh(self.state.cfg):
                            self._start_over(talk)  # the next model hears the same words
                            continue
                        return
                    self._rest_until = time.monotonic() + (LIMIT_REST if limited else FAIL_REST)
                    return
        finally:
            talk.done.set()
            if talk.mixed is not None:
                talk.mixed.close()

    def _start_over(self, talk: Talk) -> None:
        """Another model hears it all from the beginning."""
        frames: queue.Queue[bytes] = queue.Queue(maxsize=FRAMES_MAX)
        with talk.lock:
            for pcm in talk.kept[-FRAMES_MAX:]:
                frames.put_nowait(pcm)
            talk.frames, talk.error = frames, ""
        talk.session = self._bar_session()

    def _get(self, tid: str) -> Talk | None:
        with self._lock:
            talk = self._talk
        return talk if talk is not None and secrets.compare_digest(talk.id, str(tid)) else None

    def _ear(self, tid: str) -> Any:
        with self._lock:
            return self.ear if self._ear_id and secrets.compare_digest(self._ear_id, str(tid)) else None

    def mic(self, tid: str, pcm: bytes, plain: bool = False) -> dict[str, Any]:
        """`plain`: the sound is as the microphone gives it, without the browser's cleaning."""
        pcm = pcm[:len(pcm) - len(pcm) % 2]
        ear = self._ear(tid)
        if ear is not None:
            self._mine()
            return {"ok": ear.feed(pcm, self._rate, plain)}
        talk = self._get(tid)
        if talk is None or talk.done.is_set():
            return {"ok": False, "live": False}
        takes = 16000 if talk.one or talk.joins is not None else 24000
        if self._rate != takes:
            pcm = Audio(pcm, self._rate).resample(takes).pcm
        if talk.mic and takes == 16000:
            pcm = self._unmixed(talk, plain, pcm)
            if not pcm:
                return {"ok": True}
        return self._put(talk, pcm)

    def _unmixed(self, talk: Talk, plain: bool, pcm: bytes) -> bytes:
        """A held key's sound without what the computer plays, as `Ear` does it for an open microphone."""
        from alice.voice.mixed_in import MixedIn

        before = b""
        if talk.mixed is None or talk.mixed.plain != plain:
            if talk.mixed is not None:
                before = talk.mixed.clean(b"", last=True)
                talk.mixed.close()

            def tell(what: str) -> None:
                better = talk.mixed.better() if what == "unsure" else ""
                self.state.bus.publish({"type": "live", "ear_id": talk.id, "mic": what, "better": better})

            talk.mixed = MixedIn(talk.mic, plain, tell, lambda line: self._log(f"live bar: microphone \"{talk.mic[:80]}\": {line}"))
        return before + talk.mixed.clean(pcm)

    def _put(self, talk: Talk, pcm: bytes) -> dict[str, Any]:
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

    def attach(self, tid: str, att: Any) -> dict[str, Any]:
        """What the user attached in the bar goes with what they say: the live model has it before their next word."""
        ear, talk = self._ear(tid), self._get(tid)
        if ear is not None:
            ear.attach(att)
        elif hasattr(getattr(talk, "session", None), "show"):
            talk.session.show(att)
        else:
            return {"ok": False}
        return {"ok": True}

    FILES_ROOM = 24000  # characters of attached files that the live model gets; the chat model has them whole
    FILES_PICTURES = 3

    def attach_files(self, tid: str, raw: Any, images: Any) -> dict[str, Any]:
        """The files in the bar, all of them each time (none: they were taken out). What is in them is read here."""
        from alice.app import attachments

        files, bad = attachments.clean_files(raw)
        if bad:
            return {"ok": False, "error": bad}
        shots = [str(i) for i in (images if isinstance(images, list) else [])][:attachments.MAX_IMAGES]
        text, read = attachments.render(files, self.FILES_ROOM, self.FILES_PICTURES) if files else ("", [])
        return self.attach(tid, {"kind": "files", "files": files, "sent": shots, "text": text,
                                 "images": (shots + read)[:self.FILES_PICTURES]})

    def took_files(self, ear: Any = None) -> None:
        """A message went out with the files: they are not given a second time, and the bar lets go of them."""
        ear = ear or self.ear
        if ear is not None and ear.files is not None:
            ear.files = None
            self._publish({"type": "live_files"})

    def end(self, tid: str) -> dict[str, Any]:
        """The user finished. {"ok", "text", "first"}: what they said and the key of the first step ("" = none)."""
        ear = self._ear(tid)
        if ear is not None:
            return self._end_ear(ear)
        talk = self._get(tid)
        if talk is None:
            return {"ok": False, "live": False}
        if talk.mixed is not None:
            self._put(talk, talk.mixed.clean(b"", last=True))
            talk.mixed.close()
        talk.ended.set()
        if not talk.done.wait(getattr(talk.session, "DECIDE_WAIT", 4.0) + 1.0):
            talk.late = True  # still connecting, or the service said nothing at all
        talk.stop.set()
        self._listens_no_more()
        got = talk.decision
        with self._lock:
            if self._talk is talk:
                self._talk = None
        if talk.joins is not None and not talk.error:  # the job that runs heard it: nothing to send
            return {"ok": True, "live": True, "done": True}
        if got is None or not got.words.strip():
            return {"ok": False, "live": False, **({"why": self._why_nothing(talk)} if talk.one else {})}
        if not self.state.live_chat().busy and self._stop_if_said(got.words, got.pilot):
            return {"ok": True, "live": True, "done": True}
        if self.state.live_chat().busy:  # the chat model is at work: the words join its job, the step is not for it
            if got.pilot is not None:
                got.pilot.leave()
            return {"ok": True, "live": True, "text": got.words.strip(), "first": ""}
        first = self._keep(got)
        return {"ok": True, "live": True, "text": got.words.strip(), "first": first, **got.times}

    def _end_ear(self, ear: Any) -> dict[str, Any]:
        """The open microphone was pressed again. Whoever says a sentence and presses is done with it, not taking it back:
        it is answered, though nothing more is heard."""
        from alice.voice import one_model
        from alice.voice.one_model_bar import FAILED

        waits = ear.finish()
        with self._lock:
            if self.ear is ear:
                self.ear, self._ear_id = None, ""
        self._listens_no_more()
        if waits:
            ear.over.wait(ear.CONNECT + ear.ANSWER + 3)  # a connection that is still opening counts too
        if ear.why.startswith(FAILED) and self.one_model():
            return {"ok": False, "live": False, "why": one_model.why_text(self.state.cfg, ear.why[len(FAILED):])}
        return {"ok": not (waits and ear.missed), "live": True, "done": True, "missed": ear.missed if waits else ""}

    def _why_nothing(self, talk: Talk) -> str:
        """Nothing came of what was said to the one live model: why, "" = no words were heard."""
        from alice.voice import one_model

        if talk.late:
            return one_model.why_text(self.state.cfg, "the model did not answer in time")
        if not talk.error or "NothingHeard" in talk.error or "words of the request did not arrive" in talk.error:
            return ""
        return one_model.why_text(self.state.cfg, talk.error)

    def sentence(self, sound: Audio) -> dict[str, Any]:
        """A whole sentence said to "Hey Alice" while the bar's job runs: heard as if a key had been held for it."""
        got = self.start(one=True)
        if not got.get("live"):
            return got
        pcm = sound.resample(16000).pcm
        for i in range(0, len(pcm), 3200):
            self.mic(got["id"], pcm[i:i + 3200])
        return self.end(got["id"])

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
        elif got.going:
            step = {"content": "", "_going": True}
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

    READS = 8000  # characters: a longer text, as of a whole document, is read by the chat model, which can keep it

    def begin(self, chat: Any, text: str, key: str) -> None:
        """A message starts a turn: with its first step, and with the live model that goes on after it. `text` "": more than
        its words belongs to it, so no step follows from them alone."""
        from alice.voice import floor

        began = time.monotonic()
        floor.watch(floor.BAR, lambda: getattr(chat, "busy", False) or time.monotonic() - began < 2, lambda: self.state.stop(chat.sid))
        step = self.take_first(key, text) if key else None
        router = getattr(chat, "router", None)
        if router is not None and self.one_model():
            # The model picked by hand only gets what the live model hands over; one that is down must not end the job there
            router.task_fallback = True
        with self._lock:
            pilot = self._pilots.pop(key, None)
        if pilot is not None and step is not None and step.get("_going"):
            chat.agent.first, chat.agent.pilot = None, pilot  # it has the rest of the answer
            return
        chat.agent.first = first_step(chat, text, step, one=self.one_model()) if text else None
        if pilot is None:
            if chat.agent.first is None and self.one_model():
                self._typed(chat)
            return
        if step is not None and chat.agent.first is not None and pilot.usable:
            pilot.enter()
            chat.agent.pilot = pilot
        else:
            pilot.leave()

    def _typed(self, chat: Any) -> None:
        """What was typed goes to the one live model as well: it answers, not the model chosen for the chat. The chat model
        goes on only when it hands the job over or can't be reached."""
        from alice.voice import one_model

        if not one_model.ready(self.state.cfg):
            return
        ear = self.ear
        s = ear.session if ear is not None and ear.session is not None and ear.session.usable else None
        if s is None:
            s = self._bar_session()
            s.typed = True
        s.enter()
        chat.agent.pilot = s

    def knows(self, key: str, text: str) -> bool:
        """There is a first step for exactly this message, which take_first() will give."""
        with self._lock:
            got = self._first.get(str(key))
        return got is not None and time.monotonic() - got[0] <= FIRST_FOR and got[1] == text.strip()

    def take_first(self, key: str, text: str) -> dict[str, Any] | None:
        """The step decided for exactly this message, once."""
        with self._lock:
            got = self._first.pop(str(key), None)
        if got is None or time.monotonic() - got[0] > FIRST_FOR or got[1] != text.strip():
            return None
        return got[2]


ANYWHERE = ("open", "volume", "media", "lock")  # plain commands that don't depend on the window in front


def plain_first(chat: Any, text: str) -> dict[str, Any] | None:
    """The first step of an ordinary chat's turn, where the words alone say it: "downloads klasörünü aç", "sesi 30 yap". ALICE's own
    window is in front there, so what goes to the window in front ("aşağı kaydır") is for the model."""
    from alice.reflex.instant import match_instant_command
    from alice.voice.live_command import _call
    from alice.voice.on_screen import plain_args

    plan = match_instant_command(text)
    if plan is None or plan.kind not in ANYWHERE or "reflex" not in (getattr(chat.agent, "tools", None) or {}):
        return None
    args = plain_args(text, chat.ctx, getattr(chat.ctx, "config", None))
    return {"role": "assistant", "content": "", "tool_calls": [_call("reflex", args)], "_close": True, "_at": time.monotonic()} if args else None


def first_step(chat: Any, text: str, step: dict[str, Any] | None = None, one: bool = False) -> dict[str, Any] | None:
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
        return {"role": "assistant", **step} if one and step is not None else None  # else the chat model plans the Preview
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
