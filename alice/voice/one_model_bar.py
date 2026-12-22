"""The ALICE Live bar's requests, heard, seen and done by the one live model (#1590).

`BarSession` listens like alice/voice/live_command.py's CommandSession, but it is shown the screen as well and stays for
the whole job: after the first step it takes the chat model's place in the turn (`Agent.pilot`). Every step is still an
ordinary tool call of ALICE Live's own chat, so the mode, "ask before each step", the safety gate, Stop, the card and the
history work as for a typed request. When it fails, or says the job needs the main model, the turn goes on with the chat
model, which finds the request and everything done so far in the conversation.

It listens in one of two ways:

- while the key is held, one request at a time (`decide`, and `listen` for more words while it works);
- with an open microphone (`Ear`, #1589): the service decides when the user has finished, and what they say while ALICE
  works counts at once (#1582). While they speak she sends no input. If they want something else, the step that is running
  ends and the same turn goes on with the new one; "dur" or "stop" ends the job without asking a model.

`Ear` passes on all of the open microphone's sound, from the press on; the service alone decides what is speech. The filters
in front of it (speech detection, the voiceprint) used to throw the user's own words away without a sign. The speech
detection on this computer now only helps: it lets ALICE's hands wait early and stops the pictures while nobody talks. There
is no second way for the sound: when no live model can be used the microphone is closed and the bar says why. What it hears
and what becomes of it is shown in the bar (`tell`) and counted in voice.log (`Ear.facts`, never the words).
"""

from __future__ import annotations

import base64
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from alice.i18n import _
from alice.providers.openai_compat import ChatResult
from alice.voice import live_models, on_screen
from alice.voice.audio import Audio
from alice.voice.live import LiveError, declarations
from alice.voice.live_command import HAND_OVER, Decision, NothingHeard, _call
from alice.voice.kept_line import shut
from alice.voice.one_alice import recent
from alice.voice.one_model import MARK, ONE_MODEL_PROMPT, TOOLS, WIPED, ScreenSession, enabled, finished, left_a_picture, stop_words

BAR_PROMPT = """
# The bar
The user talks to a small bar on their screen, usually in {language}. Do what they ask, step by step, until it is done.
While there is something to do, answer with a tool call and no words; when it is done, or nothing needs doing, one short
sentence in {language}. Say that something is done only when a picture or a tool result shows it.
If they say something while you work: when they want something else, do that from now on and don't repeat steps that are
already done; when it changes nothing, go on.
Give the request to `hand_over` when it is not about the screen or a tool you have here: files, mail, code, research, a long
text to write, or anything you are not sure about. It is not a failure, ALICE's main model does it with every tool she has.
{on_screen}
"""
MODES_PROMPT = """
# How you may use the computer
The bar is in one of four modes, and the tools refuse what a mode doesn't allow. You begin in Drive; a note tells you when
the user has chosen another one.
- Drive: click and type for them with `reflex`.
- Guide: never act. Show them where: `draw` a circle or an arrow with a short label on the thing you see, numbers when there
  are several steps, and say in one short sentence what to do.
- Preview: call `reflex` as in Drive. Nothing runs: the steps are shown as a plan, and the user decides.
- Background: never the mouse or the screen in front. `browser` for sites, `ui_act` for apps.
"""
MODE_NAMES = {"drive": "Drive", "guide": "Guide", "dry_run": "Preview", "background": "Background"}
OPEN_PROMPT = """The user opened the microphone by hand, so what you hear is them talking to you. Answer everything they say: a greeting, a
question, half a thought. When there is nothing to do, one short sentence is the answer; never leave them without one.
It stays open while they work, so a video, a call or other people may be heard too. Only what is plainly not said to you
gets no answer and no tool call.
"""


class HandOver(LiveError):
    """The model gave the request to the chat model."""


@dataclass
class Step:
    """One answer of the model: tool calls, or a sentence. `heard`: what the user had said for it."""

    calls: list[dict[str, Any]] = field(default_factory=list)
    text: str = ""
    heard: str = ""
    at: float = 0.0
    usage: dict[str, int] = field(default_factory=dict)
    plain: bool = False  # read from the words, not chosen by the model


class BarSession(ScreenSession):
    DECIDE_WAIT = 6.0  # s after the user finished, to the first step
    STEP_WAIT = 20.0  # s for each step after that
    SETTLED = 0.15  # s without a new piece of transcript after they finished: these are all their words
    REFUSE = 3.0  # s after "dur": a step the model had still on its way is not taken
    WORDS_GRACE = 0.3  # s: how long a decided step waits for the transcript of what was said
    LATE_WORDS = 2.0  # s: how long a request waits for its words before it goes on without them
    TAIL = 0.3  # s after the model has said it is done, in which the rest of its words may still come
    HOLD = 1.5  # s: no input is sent this long after the user's last word, until the model has answered it

    def __init__(self, cfg: Any, agent: Any, log: Callable[[str], None] = lambda s: None,
                 connect: Callable[..., Any] | None = None, open_mic: bool = False, line: Any = None):
        super().__init__(cfg, agent, log=log, connect=connect)
        self.think = False
        self.open_mic = open_mic
        self.line = line  # kept_line.Line: the connection of the last use waits there for the next
        # What the bar does about it (alice/app/live_voice.py); each is called on a thread of this session.
        self.on_step: Callable[[Step], None] | None = None  # open microphone: a step while no turn runs
        self.on_words: Callable[[str], None] = lambda text: None  # words said while ALICE works
        self.on_said: Callable[[str], None] = lambda text: None  # her answer to words that change nothing
        self.on_stop: Callable[[], None] = lambda: None  # "dur"
        # Open microphone, while no turn of its own runs: the user speaks. True: ALICE is at work on a typed request.
        self.on_speech: Callable[[], bool] = lambda: False
        self.on_heard: Callable[[str], None] = lambda text: None  # the service understood these words
        self.ear: Any = None  # the `Ear` it listens for
        self.in_turn = False
        self.leaving = False
        self.lost = ""  # why the connection is no longer usable
        self.sound = bytearray()  # what the user said and has no answer yet (16 kHz)
        self._steps: queue.Queue[Step] = queue.Queue()
        self._now = Step()  # the answer that is coming in
        self._late: Step | None = None  # a finished one whose words are still on the way
        self._awaited: Step | None = None  # ...and somebody waits for them
        self._asked = False  # held key: the request is out, and nothing has come of it yet
        self._done = False  # this answer was taken at generationComplete; the turnComplete that follows is not another one
        self._calls: dict[str, tuple[str, str]] = {}  # our id -> the service's id and name, waiting for a result
        self._carry: list[str] = []  # results of steps the service no longer waits for
        self._words = ""
        self._single = ""  # the words of a request that has had one step
        self._unmet = ""  # the words of a step that was not done, for the one that takes its place
        self._heard_at = 0.0
        self._stopped = self._left = -1e9  # "dur", and the end of the last turn
        self._ran: set[str] = set()
        self._stream: Any = None
        self._ending: threading.Timer | None = None
        self._closed = False
        self.typed = False  # the turn begins with something typed: connected when it is asked for its first step
        self._mode = "drive"  # what the service knows of the bar's mode

    # ------------------------------------------------------------------ setup
    def _setup(self, model: str, extras: bool = False) -> dict[str, Any]:
        from alice.i18n import speech_language_name, speech_tag

        voice = self.cfg.data.get("voice", {})
        have = getattr(self.agent, "tools", None) or {}
        tools = declarations([have[n].spec() for n in TOOLS if n in have] + [HAND_OVER])
        for t in tools:  # their default goes on without the result; here the next step depends on it
            t["behavior"] = "NON_BLOCKING" if t["name"] == "hand_over" else "BLOCKING"
        rule = on_screen.RULE.replace("`on_screen`", "`reflex`").replace("hand it to `think`", "`hand_over` it")
        system = (self.agent.messages[0]["content"] + "\n" + ONE_MODEL_PROMPT + MODES_PROMPT + (BAR_PROMPT + (OPEN_PROMPT if self.open_mic else ""))
                  .replace("{on_screen}", rule).replace("{language}", speech_language_name(voice.get("language", "auto"))))
        before = self._recent()
        if before:
            system += "\n# Before this (read \"it\", \"the other one\" in its light)\n" + before
        hearing = ({"startOfSpeechSensitivity": "START_SENSITIVITY_HIGH", "prefixPaddingMs": 200,  # a quiet voice, "dur"
                    "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH", "silenceDurationMs": self.silence_ms}
                   if self.open_mic else {"disabled": True})  # the key says when they are done: no guess from silence
        return {"setup": self._shape({
            "model": f"models/{model}",
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {  # it has no written answers
                "languageCode": speech_tag(voice.get("language", "auto"))}},
            "systemInstruction": {"parts": [{"text": system}]},
            "tools": [{"functionDeclarations": tools}],
            "inputAudioTranscription": {}, "outputAudioTranscription": {},
            "realtimeInputConfig": {"automaticActivityDetection": hearing}})}

    def _recent(self, limit: int = 6) -> str:
        """The last few lines of Live's own chat."""
        return recent(getattr(self.agent, "messages", None), limit)

    # ------------------------------------------------------------------ the connection
    def connect(self) -> None:
        from alice.safety.killswitch import global_kill_switch

        wire = self._watch(self._again() or self._open(), self._saw, self._ended)
        wire.keep = self._park if self.line is not None else None
        global_kill_switch.register_callback(self._kill)
        self._tell_mode()
        threading.Thread(target=self._read, daemon=True, name="alice-live-bar-in").start()

    def _tell_mode(self) -> None:
        """The user chose another mode in the bar: said before what they say next."""
        from alice.modes.policy import current_mode

        mode = current_mode(getattr(self.agent, "ctx", None))
        if mode == self._mode or self.wire is None:
            return
        self._mode = mode
        self.wire.ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [
            {"text": f"[A note, not the user: the bar is in {MODE_NAMES.get(mode, mode)} mode now]"}]}], "turnComplete": False}}))

    def _again(self) -> Any:
        """The connection of the last use, told what was said since."""
        row = self.line.take(lambda r: r.model == MARK + live_models.models(self.cfg)[0]) if self.line is not None else None
        if row is None:
            return None
        self.model, self._mode = row.model, row.facts.get("mode", "drive")
        before = self._recent()
        if before and len(self.agent.messages) != row.facts["said"]:
            try:
                row.ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [
                    {"text": "[A note, not the user. The conversation so far:\n" + before + "]"}]}], "turnComplete": False}},
                    ensure_ascii=False))
            except Exception:  # noqa: BLE001 - it has just ended
                shut(row.ws)
                return None
        self.log(f"live bar: the connection was ready ({time.time() - row.at:.0f} s old)")
        return row.ws

    def _park(self, wire: Any) -> bool:
        if self.lost or self.killed or not enabled(self.cfg) or not wire.quiet():
            return False
        self.line.put(wire.ws, self.model, owed=wire.owed, calls=list(wire.calls.items()), said=len(self.agent.messages),
                      mode=self._mode)
        return True

    def look(self) -> None:
        """The user speaks again after a quiet while: show the screen as it is now, before their words."""
        if self.wire is not None:
            try:
                self._look(self.wire.ws)
            except Exception as e:  # noqa: BLE001
                self._ended(f"could not send: {e}")

    @property
    def usable(self) -> bool:
        return self.wire is not None and not (self._closed or self.lost or self.killed)

    def _read(self) -> None:
        wire = self.wire
        try:
            while wire is not None and not self._closed:
                wire.recv()  # what it brings goes to _saw
        except Exception as e:  # noqa: BLE001 - the end of the connection, on purpose or not
            self._ended(f"{type(e).__name__}: {e}")

    def _ended(self, why: str) -> None:
        if not self._closed and not self.killed:
            self.lost = self.lost or f"the connection ended: {why}"
            self._trouble(why)

    def _send(self, obj: dict[str, Any]) -> None:
        if self.wire is None:
            raise LiveError("not connected")
        try:
            self.wire.send(json.dumps(obj, ensure_ascii=False))
        except Exception as e:  # noqa: BLE001
            self._ended(f"could not send: {e}")
            raise LiveError(self.lost or "closed") from e

    def close(self) -> None:
        """Nothing more is heard, seen or said. Safe to call twice."""
        from alice.safety.killswitch import global_kill_switch

        if self._closed:
            return
        self._closed = True
        self.moment.drop()
        self._let_go()
        global_kill_switch.unregister_callback(self._kill)
        wire = self.wire
        if wire is not None:
            wire.on_close()  # the pictures stop now; saying goodbye may take the service a while
            threading.Thread(target=self._bye, args=(wire,), daemon=True, name="alice-live-bar-bye").start()

    @staticmethod
    def _bye(wire: Any) -> None:
        try:
            wire.close()
        except Exception:  # noqa: BLE001 - it is over either way
            pass

    # ------------------------------------------------------------------ what comes in
    def _saw(self, ev: dict[str, Any]) -> None:
        sc = ev.get("serverContent") or {}
        now = self._now
        use = ev.get("usageMetadata") or {}
        if use:
            now.usage = {"prompt_tokens": int(use.get("promptTokenCount") or 0),
                         "completion_tokens": int(use.get("responseTokenCount") or 0)}
        for i in (ev.get("toolCallCancellation") or {}).get("ids") or []:
            self.gone.add(str(i))
        heard = str((sc.get("inputTranscription") or {}).get("text") or "")
        if heard:
            self._heard_at = time.monotonic()
            late = self._late
            if late is not None and (late is self._awaited or time.monotonic() - late.at < self.WORDS_GRACE):
                late.heard += heard
            else:
                now.heard += heard
                self._pointer("heard")
                self.on_heard(now.heard)
                if self.in_turn:
                    self.hold(self.HOLD)
                    self._end_soon()
                elif self.open_mic and self.on_speech():
                    self._end_soon()
        piece = str((sc.get("outputTranscription") or {}).get("text") or "")
        if piece:
            now.text += piece
            if not self._done:  # what still comes after its end belongs to an answer that is shown already
                self._pointer("say", now.text)
            if self._stream is not None and not self._calls:
                self._stream.on_delta(piece)
        for fc in (ev.get("toolCall") or {}).get("functionCalls") or []:
            if fc.get("id") and str(fc["id"]) in self._ran:
                continue  # the same call twice is one step
            self._ran.add(str(fc.get("id")))
            now.calls.append(fc)
        if now.calls:
            self._done = False
            self._finish()
        elif sc.get("turnComplete"):
            done, self._done = self._done, False
            if done:
                now.text = ""  # the very end of an answer that is shown already
            else:
                self._finish()
        elif sc.get("generationComplete") and now.text and not self._done:
            # Written answers need no more than this. turnComplete comes only when the answer would have been spoken to its
            # end, and an answer longer than the wait for it was thrown away.
            tail = threading.Timer(self.TAIL, self._generated, (now,))
            tail.daemon = True
            tail.start()
        if "goAway" in ev:
            self.leaving = True  # it says so a few minutes before

    def _generated(self, step: Step) -> None:
        if step is self._now and not self._closed:
            self._done = True
            self._finish()

    def _finish(self) -> None:
        step, self._now = self._now, Step()
        asked, self._asked = self._asked, False
        self.hold(0)
        self.sound.clear()
        if self._unmet and not step.heard:
            step.heard = self._unmet
        self._unmet = ""
        self._pointer("said" if step.text.strip() else "quiet", step.text)
        if self._wipes(step.heard) and step.calls:
            self._answer(step.calls, WIPED)
            step.calls, step.text = [], step.text or _("Done.")
        if not step.calls and not step.text.strip():
            if asked and not self.in_turn:  # a request, and the model has nothing to say to it: known now, not after the wait
                step.at = time.monotonic()
                self._late = None if step.heard else step
                self._steps.put(step)
            return  # not meant for ALICE, or nothing to say: a job that runs goes on
        if self._stops(step.heard):
            # Her next step, or her "tamam", came before `_end_soon` was sure of the "dur": while she plays fast that is the
            # rule, and she played on.
            self._stopped = time.monotonic()
            self._answer(step.calls, "not done: the user said stop. Wait for the user.")
            threading.Thread(target=self._halt, daemon=True, name="alice-live-bar-stop").start()
            return
        if not step.heard and time.monotonic() - self._stopped < self.REFUSE and self._voice_at < self._stopped:
            # Nobody has spoken since "dur", so this belongs to what was stopped. Her "tamam" to it is no request either: it
            # began a turn that waited for words, took those of the next request, and that one was then refused.
            self._answer(step.calls, "not done: the user said stop. Wait for the user.")
            return
        if self.open_mic and not self.in_turn and not (step.calls or step.heard) and self._voice_at < self._left:
            return  # the same after a job: "Oldu." to a step that needed no words is no request, and nobody has spoken since
        if not step.calls:
            self.moment.drop()
        step.at = time.monotonic()
        self._late = None if step.heard else step
        if self.in_turn and self._calls and step.heard and not step.calls:
            self.on_said(step.text.strip())
        elif not self.in_turn and self.on_step is not None:
            threading.Thread(target=self._start_with, args=(step,), daemon=True, name="alice-live-bar-step").start()
        else:
            if self.in_turn and self._calls and step.heard:
                self.redirect = True  # the step that runs is no longer wanted
            self._steps.put(step)

    def _start_with(self, step: Step) -> None:
        """A request the open microphone heard while no turn runs."""
        if self._meant(step) and self.on_step is not None:
            self.on_step(step)

    def _meant(self, step: Step) -> bool:
        """Is this step for what the user pointed at? If not, the model is told, and its next answer takes its place."""
        if not self.moment.kept or not step.calls or step.plain:
            return True
        words, fc = self.words_of(step), step.calls[0]
        why = self._not_meant(str(fc.get("name") or ""), fc.get("args") or {}, words)
        if not why:
            return True
        self._unmet = words
        self._answer(step.calls, why, aloud=True)
        return False

    def _talking(self) -> bool:
        return bool(self.in_turn or self._now.text)

    def _stops(self, words: str) -> bool:
        return stop_words(words) and bool(self.in_turn or self.on_speech())

    def _halt(self) -> None:
        self.log("live bar: stopped by voice")
        self._stopped = time.monotonic()
        self.on_stop()

    def _end_soon(self) -> None:
        """"dur", said while ALICE works: a moment after the last piece, as "kes" may still become "kesinlikle"."""
        if self._ending is not None:
            self._ending.cancel()
        now = self._now

        def check() -> None:
            if now is self._now and self._stops(now.heard):
                self._now, self._unmet = Step(), ""
                self._halt()

        self._ending = threading.Timer(0.35, check)
        self._ending.daemon = True
        self._ending.start()

    def _plain(self) -> Step | None:
        """"Aşağı kaydır", "yeni sekme aç": the words say the whole step, so nobody has to think about it."""
        from alice.feature_flags import enabled as flag
        from alice.reflex.instant import match_instant_command, resolvable

        words = " ".join(self._now.heard.split())
        if not words or not self._can_click() or time.monotonic() - self._heard_at < self.SETTLED \
                or not flag("instant_commands", self.cfg):
            return None
        plan = match_instant_command(words)
        if plan is None or not resolvable(plan):
            return None
        return Step(calls=[{"name": "reflex", "args": on_screen.reflex_args(words)}], heard=words, at=time.monotonic(), plain=True)

    def _next(self, wait: float, stopped: Callable[[], bool], plain: bool = False) -> Step:
        """The model's next answer, with the words it was given for."""
        end = time.monotonic() + wait
        while True:
            try:
                step = self._steps.get(timeout=0.03)
                if self._meant(step):
                    break
            except queue.Empty:
                pass
            if plain and (step := self._plain()) is not None:
                break
            if stopped() or self.killed or self._closed:
                raise LiveError("stopped")
            if self.lost:
                raise LiveError(self.lost)
            if time.monotonic() > end:
                raise LiveError("the model did not answer in time")
        return step

    def words_of(self, step: Step) -> str:
        """What the user said for this step; its transcript may come a moment after it."""
        args = (step.calls[0].get("args") or {}) if step.calls else {}
        meant = str(args.get("request") or args.get("goal") or "")  # good enough not to keep the step waiting
        self._awaited = step
        while not step.heard and step is self._late and self.usable \
                and time.monotonic() - step.at < (self.WORDS_GRACE if meant else self.LATE_WORDS):
            time.sleep(0.02)
        if step.heard and time.monotonic() - step.at > self.WORDS_GRACE:
            time.sleep(self.SETTLED)  # the rest of them
        self._awaited = None
        return " ".join((step.heard or meant).split())

    # ------------------------------------------------------------------ listening
    def hear(self, pcm: bytes, speech: bool = True) -> None:
        """16 kHz PCM16 from the microphone. `speech`: somebody seems to be speaking in it."""
        if self.open_mic and speech and any(pcm):
            if self.wire is not None and not (self.in_turn or self.wire.owed):  # a message of its own would cut an answer off
                self._tell_mode()
            self._speaking()
        self.sound += pcm
        del self.sound[:-20 * 32000]
        self._send({"realtimeInput": {"audio": {"data": base64.b64encode(pcm).decode(), "mimeType": "audio/pcm;rate=16000"}}})

    def no_more(self) -> None:
        """The microphone was turned off: what was said is all there is."""
        self._send({"realtimeInput": {"audioStreamEnd": True}})

    def _one_request(self, frames: "queue.Queue[bytes]", ended: threading.Event, stop: threading.Event) -> float:
        """Pass on what is said until the user is done; when that was."""
        self._send({"realtimeInput": {"activityStart": {}}})
        spoke = False
        while not stop.is_set():
            try:
                pcm = frames.get(timeout=0.02)
            except queue.Empty:
                if ended.is_set():
                    break
                if not self.usable:  # known now, not when they finish
                    raise LiveError(self.lost or "closed") from None
                continue
            spoke = spoke or any(pcm)
            self.hear(pcm)
        if stop.is_set():
            raise LiveError("stopped")
        self._asked = True
        self._send({"realtimeInput": {"activityEnd": {}}})
        if not spoke:
            raise NothingHeard("no speech was heard")
        return time.monotonic()

    def decide(self, frames: "queue.Queue[bytes]", ended: threading.Event, stop: threading.Event) -> Decision:
        """Pass `frames` (16 kHz PCM16) on until `ended` is set and return the first step. The session stays open as the
        decision's `pilot` when there is more to do; otherwise it is closed. Raises LiveError."""
        try:
            self.connect()
            closed = self._one_request(frames, ended, stop)
            got = self.first(self._next(self.DECIDE_WAIT, stop.is_set, plain=True), closed)
        except BaseException:
            self.close()
            raise
        if got.pilot is None:
            self.close()
        return got

    def listen(self, frames: "queue.Queue[bytes]", ended: threading.Event, stop: threading.Event) -> None:
        """The key is held again while ALICE works: she sends no input meanwhile, and what is said reaches the job."""
        from alice.modes import drive

        drive.new_turn()  # reaching for the key is not taking the mouse and keyboard back
        self.hold(60)
        try:
            self._one_request(frames, ended, stop)
        finally:
            self.hold(self.DECIDE_WAIT)

    def first(self, step: Step, closed: float | None = None) -> Decision:
        """The turn a step starts with. Raises LiveError when the words it answers are unknown."""
        words = self.words_of(step)
        if not words and (step.calls or step.text.strip()):
            words = _("(said aloud)")  # what came of it is worth more than its words
        if not words:
            raise LiveError("the words of the request did not arrive")
        out = Decision(words)
        calls = step.calls
        name = str(calls[0].get("name") or "") if calls else ""
        if name == "hand_over":
            self._answer(calls, "the main model does it now")
        elif calls:
            swap = on_screen.reroute(name, calls[0].get("args") or {}, words) if self._can_click() and not step.plain else None
            if swap is not None:
                calls = [{**calls[0], "run": ("reflex", swap)}]
            out.calls = [self._as_call(c) for c in calls]
            self._single = words if len(calls) == 1 else ""
            out.call, out.pilot = out.calls[0], None if step.plain else self
        else:
            out.text = step.text.strip()
        now = time.monotonic()
        if closed is not None:
            out.times = {"decided_ms": round((step.at - closed) * 1000), "ready_ms": round((now - closed) * 1000)}
        self.log(f"live bar [{self.model}]: {name or 'answer'}"
                 + (f" {now - closed:.2f} s after the user finished" if closed is not None else ""))
        return out

    def _as_call(self, fc: dict[str, Any]) -> dict[str, Any]:
        name, args = fc.get("run") or (str(fc.get("name") or ""), fc.get("args") or {})
        call = _call(name, args)
        call["id"] = f"{call['id']}_{len(self._calls)}"
        self._calls[call["id"]] = (str(fc.get("id") or ""), str(fc.get("name") or ""))
        return call

    def _answer(self, calls: list[dict[str, Any]], text: str, aloud: bool = False) -> None:
        """A result nothing has to be said about. `aloud`: the model answers it."""
        rows = [{"id": str(c.get("id") or ""), "name": str(c.get("name") or ""), "response": {"result": text},
                 **({} if aloud else {"scheduling": "SILENT"})} for c in calls if str(c.get("id") or "") not in self.gone]
        if rows and self.usable:
            try:
                self._send({"toolResponse": {"functionResponses": rows}})
            except LiveError:
                pass  # known by `lost`

    # ------------------------------------------------------------------ in the chat model's place (Agent.pilot)
    def enter(self) -> None:
        """A turn starts with this session's step."""
        self.in_turn = True
        self._listen_in()

    def leave(self) -> None:
        """The turn is over, or goes on without this session. An open microphone stays open."""
        self.in_turn = False
        self._left = time.monotonic()
        self._let_go()
        calls, self._calls = self._calls, {}
        if not self.open_mic:
            self.close()
            return
        self._answer([{"id": gid, "name": name} for gid, name in calls.values()],
                     "it ended; the newest picture shows how. Wait for the user.")
        while not self._steps.empty():  # asked for just as the turn ended
            step = self._steps.get_nowait()
            if step.heard:
                self._start_with(step)

    def take_words(self) -> str:
        """What the user said while ALICE worked, for the conversation. Once."""
        words, self._words = self._words, ""
        return words

    def chat(self, messages: list[dict[str, Any]], stream: Any = None, cancel: Any = None) -> ChatResult:
        """The next step, from the results of the last one. Raises when it can't go on; the chat model does then."""
        if not enabled(self.cfg):
            raise LiveError("turned off")
        t0 = time.monotonic()
        if self.typed and self.wire is None:
            self.connect()
        tail: list[dict[str, Any]] = []
        for m in reversed(messages):  # what came since the model's last step
            if m.get("role") == "assistant":
                break
            tail.insert(0, m)
        results = {str(m.get("tool_call_id")): _text(m) for m in tail if m.get("role") == "tool"}
        notes = [t[:6000] for m in tail if m.get("role") == "user" and (t := _text(m).strip())]  # typed meanwhile
        calls, self._calls = self._calls, {}
        self.redirect = False
        if set(calls) - set(results) or not (calls or notes):
            raise LiveError("the conversation went on without it")
        rows: list[dict[str, Any]] = []
        shots: list[dict[str, Any]] = []  # the screen, with a note that takes a result's place
        for cid, (gid, name) in calls.items():
            if gid in self.gone:  # the service dropped the call when the user spoke, but it was made
                notes.append(f"[what came of {name}, the step that ran while the user spoke] {results[cid][:3000]}")
            else:
                rows.append({"id": gid, "name": name, "response": {"result": results[cid][:6000]}})
        self._stream = stream
        if (len(rows) == 1 and rows[0]["name"] == "reflex" and self._single and not notes and self._steps.empty()
                and finished(self._single, rows[0]["response"]["result"])):
            self._show(rows[0])
            self._send({"toolResponse": {"functionResponses": [{**rows[0], "scheduling": "SILENT"}]}})
            self._stream = None
            return ChatResult({"role": "assistant", "content": _("Done.")}, "gemini", self.model, {}, time.monotonic() - t0)
        self._single = ""
        try:
            if not self._steps.empty():  # the user asked for something else meanwhile, and the step for it is here
                self._carry += notes
                if rows:
                    self._send({"toolResponse": {"functionResponses": [
                        {**r, "scheduling": "SILENT"} for r in rows]}})
            else:
                notes, self._carry = self._carry + notes, []
                if calls:  # the screen the last step left, with its result
                    last = rows[-1] if rows else {}
                    for row in rows[:-1]:
                        if left_a_picture(row["name"], row["response"]["result"]):  # each close-up with its own result
                            self._show(row)
                    self._show(last)
                    shots = [] if rows else last.get("parts", [])
                if notes:
                    text = "\n\n".join(notes) + ("" if rows or not calls else "\n\nGo on with what the user wants, if anything is left.")
                    self._send({"clientContent": {"turns": [{"role": "user", "parts": [{"text": text}, *shots]}],
                                                  "turnComplete": not rows}})
                if rows:
                    self._send({"toolResponse": {"functionResponses": rows}})
            step = self._next(self.STEP_WAIT, lambda: cancel is not None and cancel.is_set())
        finally:
            self._stream = None
        if step.heard:
            self._words = " ".join(step.heard.split())
            self.on_words(self._words)
        if any(c.get("name") == "hand_over" for c in step.calls):
            self._answer(step.calls, "the main model does it now")
            raise HandOver("the job needs the main model")
        msg: dict[str, Any] = {"role": "assistant", "content": step.text.strip()}
        if step.calls:
            msg["tool_calls"] = [self._as_call(c) for c in step.calls]
        return ChatResult(msg, "gemini", self.model, step.usage, time.monotonic() - t0)


def _text(m: dict[str, Any]) -> str:
    c = m.get("content")
    if isinstance(c, list):
        return "\n".join(str(p.get("text") or "") for p in c if isinstance(p, dict) and p.get("type") == "text")
    return str(c or "")


class Ear:
    """The bar's open microphone, from one press to the next. All of its sound goes to the service.

    `make()` gives a session that is not connected yet."""

    SLEEP = 15.0  # s without speech or work before no more pictures are sent
    AWAY = 60.0  # s without speech or work before the microphone is closed
    REPLY = 5.0  # s after the user's last word in which an answer or a step is expected
    TRIES = 3  # connections that end or don't open, one after the other, before it gives up
    STEADY = 30.0  # s: one that lived this long doesn't count as such a failure
    LATE = 3.0  # s after the last press in which words that nobody noticed here may still be answered
    GONE = 4.0  # s without sound from the page: the bar was closed
    FRAME = 960  # bytes: 30 ms at 16 kHz
    PIECE = 3200  # bytes sent at a time: 100 ms
    KEEP = 20 * 32000  # bytes said while a connection opens
    BEGAN = 1.0  # s that her hands wait once speech has begun, said again while it goes on

    def __init__(self, make: Callable[[], BarSession], on_close: Callable[[str], None], gate: Any,
                 log: Callable[[str], None] = lambda s: None, on: Callable[[], bool] = lambda: True,
                 tell: Callable[..., None] = lambda state, **more: None):
        self._make, self._on_close, self.gate, self.log = make, on_close, gate, log
        self._on = on  # still turned on in Settings
        # What the bar shows: "hearing" (with the words understood so far), "listening", "unheard" (speech, but no words
        # came back), "unanswered" (words, but no answer)
        self._tell, self._told = tell, "listening"
        self.session: BarSession | None = None
        self.closed = threading.Event()
        self._q: queue.Queue[tuple[bytes, int]] = queue.Queue(maxsize=600)
        self._wait = bytearray()  # not sent yet
        self._opening = False
        self._failures = 0
        self._since = 0.0  # when the connection opened
        self._spoke = time.monotonic()
        self._due = 0.0  # when an answer to what was said is overdue; 0 = nothing was said
        self._words = ""  # what the service understood last
        self._ending = threading.Event()  # pressed again: no more sound comes, and what was said still gets its answer
        self._ended = False  # ...and the service knows it
        self._until = 0.0  # when the session is let go of after that
        self.missed = ""  # "unheard" or "unanswered": what became of the last words, when no answer did
        self.why = ""  # why it closed
        self.over = threading.Event()  # what was said last has its answer, or never gets one
        self.facts = {"open": self._spoke, "sound": 0.0, "loudest": 0.0, "speech": 0.0, "odds": 0.0, "sent": 0.0, "letters": 0.0}
        self._open()  # at the press: the first word must not wait for anything here to notice it
        threading.Thread(target=self._run, daemon=True, name="alice-live-ear").start()

    def feed(self, pcm: bytes, rate: int = 16000) -> bool:
        if self.closed.is_set():
            return False
        try:
            self._q.put_nowait((pcm, rate))
        except queue.Full:
            self.close("the sound piled up")
            return False
        return True

    def finish(self) -> bool:
        """Pressed again: the microphone is off. True: something was said that has no answer yet. It still gets one, and a
        job this session does goes on to its end; then it closes by itself."""
        end = time.monotonic() + 0.3
        while not self._q.empty() and time.monotonic() < end:  # the last words may be in there
            time.sleep(0.01)
        waits = bool(self._due) and not self.closed.is_set()
        if not waits:
            self.over.set()
        self._until = time.monotonic() + (self.REPLY if waits else self.LATE)
        self._ending.set()
        return waits

    def close(self, why: str = "") -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        self.why = why
        self.over.set()
        s, f = self.session, self.facts
        if s is not None:
            s.close()
        # Every link of the chain, without a word of what was said: the next "it doesn't hear me" is answered by this line.
        self.log(f"live bar: microphone closed ({why or 'pressed again'}): open {time.monotonic() - f['open']:.1f} s, sound "
                 f"{f['sound']:.1f} s, loudest {f['loudest']:.3f}, speech {f['speech']:.1f} s (odds {f['odds']:.2f}, "
                 f"{type(getattr(self.gate, 'vad', self.gate)).__name__}), sent {f['sent']:.1f} s to "
                 f"{getattr(s, 'model', '') or 'nobody'}, {f['letters']:.0f} letters understood")
        self._on_close(why)

    # ------------------------------------------------------------------ what the bar is told
    def _say(self, state: str, **more: Any) -> None:
        if state != self._told or more:
            self._told = state
            self._tell(state, **more)

    def understood(self, text: str) -> None:
        """The service made out words: a surer sign that somebody spoke than anything measured here."""
        self.facts["letters"] = max(self.facts["letters"], len(text))
        self._spoke = time.monotonic()
        self._due, self._words = self._spoke + self.REPLY, text
        self._until = max(self._until, self._due)
        s = self.session
        if s is not None and s.asleep:
            s.asleep = False
            s.look()
        self._say("hearing", text=text.strip()[-200:])

    def answered(self) -> None:
        """A step or a sentence came for what was said."""
        self._due, self._words = 0.0, ""
        self._until = time.monotonic() + self.LATE  # its turn is about to begin
        self._say("listening")
        self.missed = ""
        if self._ending.is_set():
            self.over.set()

    # ------------------------------------------------------------------ the sound
    def _run(self) -> None:
        rest, last = b"", time.monotonic()
        while not self.closed.is_set():
            try:
                pcm, rate = self._q.get(timeout=0.25)
            except queue.Empty:
                if self._ending.is_set():
                    self._end()
                elif time.monotonic() - last > self.GONE:
                    self.close("the bar is gone")
                self._pass_on(b"", False)  # what came before the connection was there
                self._tick()
                continue
            last = time.monotonic()
            if not self._on():
                self.close("turned off")
                return
            self.facts["sound"] += len(pcm) / 2 / rate
            self.facts["loudest"] = max(self.facts["loudest"], loudest(pcm))
            raw = pcm if rate == 16000 else Audio(pcm, rate).resample(16000).pcm
            try:
                rest, speech = self._listen(rest + raw)
            except Exception as e:  # noqa: BLE001 - the help on this computer; the service hears without it
                self.log(f"live bar: speech detection failed ({type(e).__name__}: {e})")
                rest, speech = b"", True
            self._pass_on(raw, speech)
            self._tick()

    def _end(self) -> None:
        """All of the sound is here. The service is told that no more comes, so it doesn't wait for a pause that it can't hear."""
        s, now = self.session, time.monotonic()
        if s is not None and s.usable and not self._ended:
            self._ended = True
            self._wait += bytes(-len(self._wait) % self.PIECE + 10 * self.PIECE)  # a second of quiet, as after any sentence
            self._pass_on(b"", False)
            self._until = max(self._until, now + (self.LATE if self.over.is_set() else self.REPLY))
            try:
                s.no_more()
            except LiveError:
                self._ended = False  # the next connection hears it again
        if now > self._until and not self._opening and not (s is not None and s.in_turn):
            self.close()

    def _listen(self, pcm: bytes) -> tuple[bytes, bool]:
        """Does somebody seem to speak? Never decides what is sent."""
        speech = False
        while len(pcm) >= self.FRAME:
            frame, pcm = pcm[:self.FRAME], pcm[self.FRAME:]
            speech = any(any(f) for f in self.gate.feed(frame)) or speech
            self.facts["odds"] = max(self.facts["odds"], getattr(getattr(self.gate, "vad", None), "prob", 0.0))
            s = self.session
            if s is not None and s.in_turn and s.usable and getattr(self.gate, "starting", False):
                s.hold(self.BEGAN)  # her hands wait from the first 0.15 s of speech (#1635), before the service has words
        return pcm, speech

    def _pass_on(self, pcm: bytes, speech: bool) -> None:
        if speech:
            self._spoke = time.monotonic()
            self.facts["speech"] += len(pcm) / 32000
            self._due = self._spoke + self.REPLY
            if self._told != "hearing":
                self._say("hearing")
        self._wait += pcm
        s = self.session
        if s is None or not s.usable:
            del self._wait[:-self.KEEP]
            return
        if s.asleep and speech:
            s.asleep = False
            s.look()
        while len(self._wait) >= self.PIECE:
            piece = bytes(self._wait[:self.PIECE])
            try:
                s.hear(piece, speech)
            except LiveError:
                return  # `_tick` sees that it is lost, and the piece goes to the next one
            del self._wait[:self.PIECE]
            self.facts["sent"] += len(piece) / 32000

    # ------------------------------------------------------------------ the connection
    def _open(self) -> None:
        self._opening = True
        threading.Thread(target=self._wake, daemon=True, name="alice-live-ear-wake").start()

    def _wake(self) -> None:
        s: BarSession | None = None
        try:
            s = self._make()
            s.on_heard, s.ear = self.understood, self
            s.connect()
        except Exception as e:  # noqa: BLE001 - whatever it was: tried again, or said
            self._opening = False
            if s is not None:
                s.close()
            self._failed(f"{type(e).__name__}: {e}" if not isinstance(e, LiveError) else str(e), s)
            return
        self.session, self._since = s, time.monotonic()
        if self._due:  # what was said meanwhile reaches it only now
            self._due = max(self._due, self._since + self.REPLY)
        self._opening = False
        self.log(f"live bar: listening through {getattr(s, 'model', '')}")
        if self.closed.is_set():
            s.close()

    def _failed(self, why: str, s: BarSession | None) -> None:
        """A connection ended, or didn't open. Another one hears what had no answer yet; after TRIES the microphone closes."""
        if self.closed.is_set():
            return
        self._failures += 1
        limited = LiveError(why).limited
        hopeless = s is None or live_models.unpaid(s.cfg) or (limited and not live_models.fresh(s.cfg))
        if hopeless or self._failures >= self.TRIES:
            self.log(f"live bar: the live model can't be used ({why[:300]})")
            self.close(FAILED + why)
            return
        self.log(f"live bar: the connection ended ({why[:200]}), opening another")
        if s is not None:
            self._wait[:0] = s.sound
        self._ended = False
        self._open()

    def _tick(self) -> None:
        now, s = time.monotonic(), self.session
        if self._due and s is not None and s.in_turn:
            self._due = 0.0
        elif self._due and now > self._due and not self._opening:
            self._due = 0.0
            got, self._words = self._words, ""
            self.log("live bar: speech was heard and " + ("no answer came" if got else "no words were understood"))
            self.missed = "unanswered" if got else "unheard"
            self._say(self.missed)
            if self._ending.is_set():
                self.over.set()
        if s is None:
            return
        if s.killed:
            self.close("stopped")
        elif s.lost:
            if now - self._since > self.STEADY:
                self._failures = 0
            self.session = None
            s.close()
            self._failed(s.lost, s)
        elif s.in_turn:
            self._spoke = max(self._spoke, now - self.SLEEP / 2)
        elif s.leaving and now - self._spoke > 2:
            self.session = None
            s.close()  # the service is about to end it
            self._open()
        elif now - self._spoke > self.AWAY:
            self.close("nobody spoke for a while")
        elif now - self._spoke > self.SLEEP:
            s.asleep = True  # its pictures stop; the sound goes on, or the next word would be lost


FAILED = "failed: "  # in front of the reason in `on_close`


def loudest(pcm: bytes) -> float:
    """The highest sample of PCM16 sound, 0..1."""
    import array

    a = array.array("h", pcm[:len(pcm) // 2 * 2])
    return max(max(a), -min(a)) / 32768 if a else 0.0


def voice_gate(cfg: Any, log: Callable[[str], None] = lambda s: None) -> Any:
    """What the open microphone lets through: speech, whoever's it is (see the top of this file)."""
    from alice.voice.listen import SpeechGate

    return SpeechGate()
