"""In-app call: voice conversation with the ALICE mobile app.

The user calls ALICE or ALICE calls the user (phone_call tool: "call me in half an hour", a reminder,
an important alert). The conversation takes place in its own chat, and all of ALICE's tools are available.

Live path (default, same as the voice assistant on the computer): the phone's microphone arrives in 16 kHz PCM chunks
via POST /api/call/mic and flows into a ChatGPT Realtime session; ALICE's voice goes to the phone chunk-by-chunk via the
call_pcm event and is played there using WebAudio. Latency ~1-2 s (legacy path ~10 s). If Realtime is unavailable, fallback:

Legacy path (half-duplex):
  phone: speech recognition (on-device, live transcription)  ->  POST /api/call/say {text}
  computer: agent turn; while the reply streams, it is converted to audio sentence-by-sentence (TTS)  ->  event call_audio {n, text}
  phone: plays via GET /api/call/audio?n=, and listens again when done. If touched while ALICE is speaking, silences and listens.
If audio cannot be generated (no key/quota), the event is sent with text only, and the phone reads it with its own voice.
"""

from __future__ import annotations

import array
import base64
import queue
import random
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from alice.i18n import _, speech_language
from alice.voice.errors import describe, limited

RING_SECONDS = 45.0
END_MARK = "[kapat]"
GREETINGS = ("Efendim?", "Alo, söyle.", "Söyle bakalım, dinliyorum.")
CALL_PROMPT = """# Phone call
You are now talking with the user on the phone through the ALICE app; what you say is read aloud. Speak {language}.
- Speak short and natural: usually 1-2 sentences. No lists, code, links, tables or emoji.
- If a job is asked for, call the relevant tool right away. If it will take a while, first say what you are doing in
  one short sentence.
- If the user wants to end the call ({farewells}), say a short goodbye and
  write [kapat] at the very end of your answer.
- If you made the call, you said why in your first sentence; carry on according to the user's answer."""
LIVE_CALL_PROMPT = """# Phone call
You are now talking with the user on the phone through the ALICE app, by live voice. Speak {language}.
- Speak short and natural: usually 1-2 sentences. Don't read out lists, code or links.
- If a job is asked for, call the relevant tool right away; if it will take a while, first say what you are doing in
  one short sentence.
- If the user wants to end the call, say a short goodbye; the app hangs up."""
PCM_FRAME = 960  # 16 kHz PCM16, 30 ms: same as the voice assistant's microphone frame
_BYE = re.compile(
    r"^\s*(kapat(ıyorum|abilirsin)?|görüşürüz|hoşça ?kal|bay ?bay|güle ?güle"
    r"|tamam,? (bu kadar|kapat)|bye|good ?bye|talk to you later|hang ?up|that'?s all)\W*$",
    re.I,
)

# Spoken phrases follow the speech language, not the interface `_()` catalogue.
_GREETINGS = {
    "en": ("Hello?", "Hi, I'm listening.", "Yes, go ahead."),
    "tr": GREETINGS,
}
_GOODBYES = {
    "en": ("Goodbye.", "Talk to you later.", "Bye for now."),
    "tr": ("Tamam, görüşürüz.", "Görüşürüz.", "Tamamdır, kapatıyorum."),
}
_FAREWELL_EXAMPLES = {
    "en": ("bye", "goodbye", "talk to you later", "hang up", "that's all"),
    "tr": ("kapat", "görüşürüz", "hoşça kal", "tamam bu kadar"),
}
_LANG_NAMES = {"en": "English", "tr": "Turkish"}


def _speech_lang() -> str:
    try:
        return (speech_language() or "en").split("-")[0].lower()
    except Exception:
        return "en"


def _speech_name() -> str:
    lang = _speech_lang()
    return _LANG_NAMES.get(lang, lang)


def greetings(lang: str | None = None) -> tuple[str, ...]:
    """Short spoken greetings in `lang` (or the configured speech language)."""
    key = (lang or _speech_lang()).split("-")[0].lower()
    return _GREETINGS.get(key, _GREETINGS["en"])


def goodbyes(lang: str | None = None) -> tuple[str, ...]:
    """Short spoken goodbyes in `lang` (or the configured speech language)."""
    key = (lang or _speech_lang()).split("-")[0].lower()
    return _GOODBYES.get(key, _GOODBYES["en"])


def call_prompt(live: bool) -> str:
    """The call system prompt for the current speech language."""
    template = LIVE_CALL_PROMPT if live else CALL_PROMPT
    examples = ", ".join('"%s"' % e for e in _FAREWELL_EXAMPLES.get(_speech_lang(), _FAREWELL_EXAMPLES["en"]))
    return template.format(language=_speech_name(), farewells=examples)

_current: "CallManager | None" = None


def current() -> "CallManager | None":
    """Call manager that provides the phone bridge in this process (used by the phone_call tool)."""
    return _current


def register(mgr: "CallManager | None") -> None:
    global _current
    _current = mgr


@dataclass
class Call:
    id: str
    outbound: bool  # ALICE initiated the call
    reason: str = ""
    opening: str = ""
    state: str = "ringing"  # ringing | active | ended
    end_reason: str = ""
    started: float = field(default_factory=time.time)
    answered: float = 0.0
    turn: int = 0
    seg: int = 0
    audio: dict[int, bytes] = field(default_factory=dict)
    lines: list[dict[str, str]] = field(default_factory=list)
    live_said: list[tuple[str, str]] = field(default_factory=list)  # (role, words) of the live voice that the chat hasn't got yet
    chat: Any = None
    hang_after_turn: bool = False
    live: bool = False
    rt: Any = None  # RealtimeSession (live path)
    mic: "queue.Queue[bytes]" = field(default_factory=lambda: queue.Queue(maxsize=400))
    stop: threading.Event = field(default_factory=threading.Event)
    mic_bytes: int = 0  # microphone audio coming from the phone (for diagnostics)
    mic_peak: int = 0
    heard_elsewhere: bool = False  # the ALICE Live bar listens: what is said now is for it (alice/voice/floor.py)

    def view(self) -> dict[str, Any]:
        return {"id": self.id, "state": self.state, "outbound": self.outbound, "reason": self.reason,
                "started": self.started, "answered": self.answered, "end_reason": self.end_reason,
                "turn": self.turn, "lines": self.lines[-30:], "sid": self.chat.sid if self.chat is not None else "",
                "live": self.live}


class CallManager:
    def __init__(self, app: Any, tts_factory: Callable[[], Any] | None = None,
                 publish: Callable[[dict[str, Any]], None] | None = None,
                 live_factory: Callable[[Any, Any], Any] | None = None):
        self.app = app
        self.publish = publish or app.bus.publish
        self._tts_factory = tts_factory
        self._tts: Any = None
        self._tts_for: Any = None  # the language and voice it was made for
        self._live_factory = live_factory
        self.call: Call | None = None
        self._lock = threading.Lock()
        self._speech: "queue.Queue[tuple[Call, int, int, str] | None]" = queue.Queue()
        threading.Thread(target=self._speaker, daemon=True, name="alice-call-tts").start()

    # ------------------------------------------------------------------------------------ helpers
    def _get(self, cid: str) -> Call:
        c = self.call
        if c is None or c.id != cid:
            raise KeyError(_("no such call"))
        return c

    def active(self) -> Call | None:
        c = self.call
        return c if c is not None and c.state != "ended" else None

    def _state(self, c: Call) -> None:
        self.publish({"type": "call_state", **c.view()})

    def _new_chat(self, c: Call, note: str) -> None:
        from alice.app.server import Chat
        from alice.voice.assistant import voice_prompt

        # a call is a new chat: the default mode for new chats, not the computer's front chat's (#1207)
        chat = Chat(self.app, self.app.ctx.cwd, self.app.new_mode())
        prompt = call_prompt(c.live)
        chat.agent.messages[0]["content"] += "\n\n" + voice_prompt() + "\n\n" + prompt
        if "voice" in self.app.cfg.roles:
            chat.agent.role = "voice"
        splitter_box: dict[str, Any] = {}
        orig_delta, orig_reset = chat.ui.stream_delta, chat.ui.stream_reset

        def delta(text: str) -> None:
            orig_delta(text)
            sp = splitter_box.get("s")
            if sp is not None:
                # Tag with the turn whose answer is streaming: after a barge-in the old answer can still stream for a
                # moment, and c.turn is already the new turn, so its sentences would otherwise be spoken.
                turn = splitter_box.get("turn")
                for piece in sp.feed(text):
                    self._say(c, piece, turn)

        def reset() -> None:
            orig_reset()
            sp = splitter_box.get("s")
            if sp is not None:
                sp.buf = ""  # model changed, incomplete sentence is discarded (what was spoken was spoken)

        chat.ui.stream_delta = delta
        chat.ui.stream_reset = reset
        chat._call_splitter = splitter_box  # type: ignore[attr-defined]
        chat.agent.messages.append({"role": "user", "content": note})
        c.chat = chat
        self._has_floor(c)

    def _speech_engine(self) -> Any:
        from alice.i18n import language

        voice = (getattr(self.app.cfg, "data", None) or {}).get("voice", {})
        made_for = (language(), repr(sorted((k, str(v)) for k, v in voice.items() if k.startswith(("tts", "live_voice", "language")))))
        if self._tts is None or self._tts_for != made_for:
            self._tts_for = made_for
            if self._tts_factory is not None:
                self._tts = self._tts_factory()
            else:
                from alice.voice.tts import make_tts

                self._tts = make_tts(self.app.cfg)
        return self._tts

    def _say(self, c: Call, text: str, turn: int | None = None) -> None:
        """Enqueue sentence for TTS (order is preserved, played as soon as the first sentence is ready)."""
        text = text.replace(END_MARK, "").strip()
        if not text or c.state == "ended":
            return
        c.seg += 1
        self._speech.put((c, c.seg, c.turn if turn is None else turn, text))

    def _speaker(self) -> None:
        while True:
            item = self._speech.get()
            if item is None:
                return
            c, n, turn, text = item
            if c.state == "ended" or turn < c.turn:
                continue  # user barged in or hung up: older sentences are not spoken
            wav = None
            try:
                wav = self._speech_engine().synth(text, "calm").to_wav()
            except Exception:  # noqa: BLE001 - if no audio, phone speaks the text with its own voice
                wav = None
            if wav:
                c.audio[n] = wav
                for old in [k for k in c.audio if k < n - 40]:
                    c.audio.pop(old, None)
            self.publish({"type": "call_audio", "id": c.id, "n": n, "turn": turn, "text": text, "audio": bool(wav)})

    # ------------------------------------------------------------------------------------- flow
    def ring(self, reason: str, message: str) -> dict[str, Any]:
        """ALICE calls the user: incoming call screen opens on the phone. If not answered, remains as a missed call."""
        with self._lock:
            if self.active():
                return {"ok": False, "error": _("there is already a call")}
            c = Call(id=secrets.token_hex(6), outbound=True, reason=reason.strip()[:120],
                     opening=message.strip() or reason.strip())
            self.call = c
        self.publish({"type": "call", "id": c.id, "reason": c.reason, "text": c.opening, "from": "alice"})
        self._state(c)

        def timeout() -> None:
            time.sleep(RING_SECONDS)
            if c.state == "ringing":
                self._end(c, "missed")
                self.publish({"type": "info", "text": _("ALICE called you; you didn't pick up: {reason}", reason=c.reason or c.opening)})

        threading.Thread(target=timeout, daemon=True).start()
        return {"ok": True, "id": c.id}

    def start(self) -> dict[str, Any]:
        """User calls ALICE: answered immediately, ALICE greets with a short greeting."""
        with self._lock:
            if self.active():
                old = self.call
                assert old is not None
                if old.outbound and old.state == "ringing":  # both called simultaneously: answer incoming call
                    return self.answer(old.id)
                return {"ok": False, "error": _("there is already a call")}
            c = Call(id=secrets.token_hex(6), outbound=False, state="active", answered=time.time())
            self.call = c
        c.live = self._live_ok()
        if c.live:
            self._new_chat(c, "[The user called you from the ALICE app and you picked up.]")
            self._state(c)
            self._run_live(c, "[The user called you from the ALICE app and you picked up. Give a short, natural greeting "
                              f"in {_speech_name()}, such as \"{greetings()[0]}\" or \"{greetings()[1]}\".]")
            return {"ok": True, **c.view()}
        greet = random.choice(greetings())
        self._new_chat(c, "[The user called you from the ALICE app and you picked up.]")
        c.chat.agent.messages.append({"role": "assistant", "content": greet})
        c.lines.append({"who": "alice", "text": greet})
        self._state(c)
        self._say(c, greet)
        return {"ok": True, **c.view()}

    def answer(self, cid: str) -> dict[str, Any]:
        c = self._get(cid)
        if c.state != "ringing":
            return {"ok": c.state == "active", **c.view()}
        c.state, c.answered = "active", time.time()
        c.live = self._live_ok()
        note = f"[You called the user's phone ({c.reason or 'no reason given'}). The user picked up.]"
        if c.live:
            self._new_chat(c, note)
            c.lines.append({"who": "alice", "text": c.opening})
            self._state(c)
            self._run_live(c, f"{note} Make your first sentence exactly this, then listen to the user: {c.opening}")
            return {"ok": True, **c.view()}
        self._new_chat(c, note)
        c.chat.agent.messages.append({"role": "assistant", "content": c.opening})
        c.lines.append({"who": "alice", "text": c.opening})
        self._state(c)
        self._say(c, c.opening)
        return {"ok": True, **c.view()}

    def decline(self, cid: str) -> dict[str, Any]:
        c = self._get(cid)
        if c.state == "ringing":
            self._end(c, "declined")
        return {"ok": True}

    def say(self, cid: str, text: str, typed: bool = False) -> dict[str, Any]:
        """User's utterance: ALICE voices her reply sentence-by-sentence. If received while ALICE is working (barge-in),
        previous work is stopped, and older sentences are not spoken."""
        from alice.voice.assistant import with_clock
        from alice.voice.tone import SentenceSplitter

        c = self._get(cid)
        text = text.strip()
        if c.state != "active":
            return {"ok": False, "error": _("no call is open")}
        if not text:
            return {"ok": False, "error": _("empty")}
        if c.heard_elsewhere and not typed:  # the bar at the computer heard the same words (#1640)
            return {"ok": False, "error": _("ALICE Live at the computer is listening now")}
        if c.live:  # in call "Type" or phone's own speech recognition (if microphone couldn't be opened)
            if c.rt is None or not c.rt.inject(text):
                return {"ok": False, "error": _("ALICE isn't ready yet; try again in a second")}
            c.lines.append({"who": "user", "text": text})
            self.publish({"type": "call_text", "id": c.id, "who": "user", "text": text})
            return {"ok": True, "turn": c.turn}
        self._tell_stop(text)
        chat = c.chat
        if chat.busy:
            chat.agent.stop()
        c.turn += 1
        turn = c.turn
        c.lines.append({"who": "user", "text": text})
        if _BYE.match(text):  # explicit farewell: hang up without going to the model
            bye = random.choice(goodbyes())
            chat.agent.messages += [{"role": "user", "content": text}, {"role": "assistant", "content": bye}]
            c.lines.append({"who": "alice", "text": bye})
            c.hang_after_turn = True
            self._say(c, bye, turn)
            self.publish({"type": "call_turn_done", "id": c.id, "turn": turn, "end": True})
            return {"ok": True, "turn": turn}
        chat.queued = True

        def run() -> None:
            box = chat._call_splitter
            box["s"] = SentenceSplitter()
            box["turn"] = turn
            reply = ""
            try:
                reply = chat.agent.run_turn(with_clock(text)) or ""
            except Exception as e:  # noqa: BLE001 - keep call from dropping
                reply = ""
                self._say(c, _("Something went wrong, could you say that again?"), turn)
                self._log_error("turn", e)
                self.publish({"type": "info", "level": "err", "text": _("Call: ALICE could not answer: {reason}", reason=describe(e))})
            finally:
                chat.queued = False
            sp = box.pop("s", None)
            box.pop("turn", None)
            if turn != c.turn or c.state == "ended":
                return
            for piece in sp.flush() if sp else []:
                self._say(c, piece, turn)
            end = END_MARK in reply
            clean = reply.replace(END_MARK, "").strip()
            if clean:
                c.lines.append({"who": "alice", "text": clean})
            c.hang_after_turn = end
            try:
                chat.save()
            except OSError:
                pass  # the chat is saved again at the end of the call
            self.publish({"type": "call_turn_done", "id": c.id, "turn": turn, "end": end})

        chat.run(run)
        return {"ok": True, "turn": turn}

    def hangup(self, cid: str, why: str = "hangup") -> dict[str, Any]:
        c = self._get(cid)
        if c.state != "ended":
            self._end(c, why)
        return {"ok": True}

    def _end(self, c: Call, why: str) -> None:
        c.state, c.end_reason = "ended", why
        c.stop.set()
        chat = c.chat
        if chat is not None:
            if chat.busy:
                chat.agent.stop()
            self._keep_live(c)
            try:
                chat.save()
            except OSError:
                pass  # the chat is saved again at the end of the call
            chat.close()
        self.publish({"type": "call_end", "id": c.id, "reason": why, "outbound": c.outbound,
                      "text": c.reason or c.opening})
        self._state(c)

    @staticmethod
    def _keep_live(c: Call) -> None:
        """What the live voice heard and said goes into the call's chat: the model behind it kept that to itself, so the chat stayed
        empty, and the voice that takes over when the connection is lost knew none of it."""
        chat = c.chat
        end = time.monotonic() + 2.0
        while chat.busy and time.monotonic() < end:  # not into the middle of a turn
            time.sleep(0.05)
        if chat.busy or not c.live_said:
            return
        said, c.live_said = c.live_said, []
        for role, text in said:
            last = chat.agent.messages[-1] if chat.agent.messages else {}
            if last.get("role") == role and isinstance(last.get("content"), str) and last.get("_call"):
                last["content"] += " " + text
            else:
                chat.agent.messages.append({"role": role, "content": text, "_call": True})

    # ------------------------------------------------------------------------------------- live path
    def _live_ok(self) -> bool:
        if self._live_factory is not None:
            return True
        if not self.app.cfg.data.get("voice", {}).get("call_live", True):
            return False
        if self._gemini():
            return True
        try:
            from alice.voice.live_chatgpt import RealtimeSession

            return bool(RealtimeSession(self.app.cfg, None).available)
        except Exception:  # noqa: BLE001
            return False

    def _gemini(self) -> bool:
        """On the web a call has the person's own Gemini key: the other live voice needs the proxy on their computer."""
        from alice import hosts

        if hosts.place() != hosts.WEB:
            return False
        try:
            from alice.app.call_gemini import GeminiCall

            return bool(GeminiCall(self.app.cfg, None).available)
        except Exception:  # noqa: BLE001 - without it the call goes sentence by sentence
            return False

    def _make_session(self, c: Call) -> Any:
        mgr = self

        class PhoneOut:
            """Streams Realtime audio to the phone. Playback duration is estimated here (24 kHz PCM16 = 48,000 B/s)."""

            def __init__(self) -> None:
                self.until = 0.0

            @property
            def playing(self) -> bool:
                return time.monotonic() < self.until

            def put(self, pcm: bytes) -> None:
                if not pcm or c.state == "ended":
                    return
                self.until = max(time.monotonic(), self.until) + len(pcm) / 48000.0
                mgr.publish({"type": "call_pcm", "id": c.id, "pcm": base64.b64encode(pcm).decode()})

            def clear(self) -> None:
                self.until = 0.0
                mgr.publish({"type": "call_pcm_clear", "id": c.id})

            def drain(self, timeout: float = 60.0, stopped: Callable[[], bool] = lambda: False) -> None:
                end = time.monotonic() + timeout
                while self.playing and time.monotonic() < end and not stopped():
                    time.sleep(0.05)

            def close(self) -> None:
                pass

        if self._live_factory is not None:
            rt = self._live_factory(c.chat.agent, PhoneOut)
        else:
            from alice.voice.assistant import voice_log

            if self._gemini():
                from alice.app.call_gemini import GeminiCall as RealtimeSession
            else:
                from alice.voice.live_chatgpt import RealtimeSession

            rt = RealtimeSession(self.app.cfg, c.chat.agent, log=lambda line: voice_log(f"call: {line}"),
                                 out_factory=PhoneOut)
        rt.idle = 3600.0  # call is hung up by user, not silence
        rt.hud_on = False
        rt.prewarm = False
        # Phone's echo cancellation removes ALICE's voice from the microphone: barge-in is possible while speaking.
        rt.echo_guard = bool(self.app.cfg.data.get("voice", {}).get("call_echo_guard", False))

        def heard(text: str) -> None:
            c.lines.append({"who": "user", "text": text})
            c.live_said.append(("user", text))
            self.publish({"type": "call_text", "id": c.id, "who": "user", "text": text})
            self._tell_stop(text)
            if _BYE.match(text):
                c.hang_after_turn = True

        def said(text: str) -> None:
            c.lines.append({"who": "alice", "text": text})
            c.live_said.append(("assistant", text))
            self.publish({"type": "call_text", "id": c.id, "who": "alice", "text": text})
            if c.hang_after_turn:  # farewell exchanged: hang up once ALICE's reply finishes playing
                out = rt._out

                def later() -> None:
                    if out is not None:
                        out.drain(15.0)
                    time.sleep(0.6)
                    if c.state != "ended":
                        self._end(c, "hangup")

                threading.Thread(target=later, daemon=True).start()

        def announce(text: str) -> None:  # a call has no island and no speaker: it is shown on the call, and said in it
            tell = getattr(rt, "tell", None)
            if callable(tell):
                tell(text)
            else:
                said(text)

        rt.on_heard, rt.on_said, rt.announce = heard, said, announce
        return rt

    def _has_floor(self, c: Call) -> None:
        """For as long as the call lasts, "Hey Alice" at the computer doesn't take what is said here (#1640), and a stop said
        to the bar is for this voice too."""
        from alice.voice import floor

        stops = floor.Stops(floor.CALL)

        def run() -> None:
            n = 0
            while c.state == "active":
                if n % 10 == 0:
                    c.heard_elsewhere = not floor.take(floor.CALL)
                n += 1
                if stops.new():
                    self._silence(c)
                c.stop.wait(0.1)
            floor.free(floor.CALL)

        threading.Thread(target=run, daemon=True, name="alice-call-floor").start()

    @staticmethod
    def _tell_stop(text: str) -> None:
        """"Dur", said in the call, is for work begun at the computer too."""
        from alice.modes.interject import stop_words
        from alice.voice import floor
        from alice.voice.listen import is_hush

        if is_hush(text) or stop_words(text):
            floor.stop_all(floor.CALL)

    def _silence(self, c: Call) -> None:
        if c.rt is not None:
            c.rt.interrupt()
        elif not c.live:  # sentences are waiting on the phone
            self.publish({"type": "call_pcm_clear", "id": c.id})
        if c.chat is not None:
            c.chat.agent.stop()

    def _run_live(self, c: Call, opening: str) -> None:
        c.rt = self._make_session(c)

        def run() -> None:
            first, fails = opening, 0
            while c.state == "active" and not c.stop.is_set():
                try:
                    c.rt.converse(first, c.mic, c.stop)
                    first, fails = "", 0
                    if c.hang_after_turn and getattr(c.rt, "goodbye", False) is True and c.state == "active":
                        self._end(c, "hangup")  # Gemini's session goes quiet on a goodbye instead of answering it
                except Exception as e:  # noqa: BLE001 - connection lost: reconnect, if fails fall back to legacy path
                    fails += 1
                    self._log_error("live", e)
                    # The phone shows what happened and what comes next; the exception text stays in voice.log.
                    if fails >= 3 or limited(e):
                        self.publish({"type": "info", "level": "warn", "text": _("Live call voice stopped: {reason} The call goes on "
                                                                "with the normal voice.", reason=describe(e))})
                        self._fallback(c)
                        return
                    self.publish({"type": "info", "level": "warn", "text": _("Live call voice: {reason} Reconnecting…",
                                                            reason=describe(e))})
                    time.sleep(0.5)
            try:
                c.chat.save()
            except (OSError, AttributeError):
                pass  # saving is best effort when the call ends

        threading.Thread(target=run, daemon=True, name="alice-call-live").start()
        threading.Thread(target=self._mic_check, args=(c,), daemon=True, name="alice-call-mic").start()

    def _log_error(self, where: str, e: BaseException) -> None:
        """The raw error, whole, for voice.log (the phone gets a sentence from describe() instead)."""
        from alice.voice.assistant import voice_log

        voice_log(f"call: {where} error: {type(e).__name__}: {e}")

    def _mic_check(self, c: Call, wait: float = 6.0) -> None:
        """Is microphone audio coming from the phone? If not, ALICE won't hear user: log and notify phone."""
        if c.stop.wait(wait) or c.state != "active" or not c.live:
            return
        if self._live_factory is None:
            from alice.voice.assistant import voice_log

            voice_log(f"call: phone microphone {c.mic_bytes // 1024} kB, peak level {c.mic_peak * 100 // 32767}%")
        if c.mic_bytes == 0:
            self.publish({"type": "call_mic_missing", "id": c.id})

    def _fallback(self, c: Call) -> None:
        """Live audio not working: prevent call drop, switch phone to speech recognition + audio file path."""
        if c.state != "active":
            return
        c.live, c.rt = False, None
        self._keep_live(c)
        msg = c.chat.agent.messages[0]
        msg["content"] = str(msg["content"]).replace(call_prompt(True), call_prompt(False))
        self._state(c)
        self._say(c, _("The live connection dropped, I switched to a normal call. Go ahead."))
        self.publish({"type": "call_turn_done", "id": c.id, "turn": c.turn, "end": False})

    def mic(self, cid: str, pcm: bytes) -> dict[str, Any]:
        """Microphone chunk from phone (16 kHz PCM16)."""
        c = self._get(cid)
        if c.state != "active" or not c.live:
            return {"ok": False, "live": c.live}
        even = len(pcm) - len(pcm) % 2
        c.mic_bytes += even
        if even:
            c.mic_peak = max(c.mic_peak, max(abs(v) for v in array.array("h", pcm[:even])))
        if c.heard_elsewhere:
            pcm = bytes(even)
        for i in range(0, even, PCM_FRAME):
            frame = pcm[i:i + PCM_FRAME]
            try:
                c.mic.put_nowait(frame)
            except queue.Full:  # session reconnecting: drop the oldest frame so stale audio doesn't pile up
                try:
                    c.mic.get_nowait()
                except queue.Empty:
                    pass  # already drained by the reader
                try:
                    c.mic.put_nowait(frame)  # keep the newest frame: it is what the user is saying now
                except queue.Full:
                    pass  # another request refilled the queue meanwhile
        return {"ok": True}

    def interrupt(self, cid: str) -> dict[str, Any]:
        c = self._get(cid)
        if c.rt is not None:
            c.rt.interrupt()
        return {"ok": True}

    def audio(self, cid: str, n: int) -> bytes | None:
        c = self.call
        if c is None or c.id != cid:
            return None
        return c.audio.get(n)

    def view(self) -> dict[str, Any]:
        c = self.call
        return c.view() if c is not None else {}
