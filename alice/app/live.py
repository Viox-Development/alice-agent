"""ALICE Live (#1538): one small bar to start, watch and stop ALICE while she works on the computer.

The bar is a capsule that stays on top of every window at the bottom of the screen: a field to type in (or the
microphone to talk), the mode ALICE works in, and Stop. Above it a card opens when there is something to see: the
steps ALICE is taking, her short answer, a question that waits for the user (the safety gate's confirmation,
#1379) or the plan of a Preview with Run live / Cancel.

The four modes are the execution modes of `alice.modes.policy` (#1366, #1374, #1375, #1510):

- ``drive``: ALICE uses the real mouse and keyboard; the user takes over by moving the mouse;
- ``guide``: ALICE only shows the steps on the screen and never acts;
- ``dry_run`` (Preview): ALICE plans and shows the steps; nothing runs until the user presses Run live;
- ``background``: ALICE works without taking the screen, the pointer or the focus (#1511); the bar only shows status.

What the bar sends runs in ALICE Live's own chat (``sess.LIVE_SID``, `AppState.live_chat`, #1546), never in the
chat in front: it has its own small system prompt and tools (#1552), its mode (``ctx.state["execution_mode"]``) is
its own and kept for the next start, and the bar draws only that chat's events (#1547). The page is static/live.html;
it reads the same event stream as the other screens and asks `live_state` for what the stream doesn't carry (the
mode, what is allowed, a takeover).

The window: on Windows and macOS a frameless pywebview window that stays on top (`python -m alice.app.live URL`, its
own process, so it never shares a GUI loop with the main window); on Windows its shape follows the capsule and the card
(SetWindowRgn), on macOS the window is transparent. Elsewhere, or without pywebview, an Edge/Chrome app window.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
import threading
import time
import webbrowser
from typing import Any, Callable

from alice.config import alice_home

LIVE_MODES = ("drive", "guide", "dry_run", "background")
DEFAULT_HOTKEY = "<ctrl>+<alt>+<space>"

# The window: the capsule is 56 px high with 8 px around it; the card above it grows the window up to MAX_H.
WIDTH = 400
BAR_H = 72
MAX_H = 460
MENU_H = 640  # the mode menu lists more than a card shows: a window as tall as the card cut its first rows off
BOTTOM_GAP = 72  # px between the bar and the bottom of the screen (above a taskbar or the Dock)


def hotkey(cfg: Any) -> str:
    """The shortcut that opens the bar ([live] hotkey)."""
    data = getattr(cfg, "data", None) or {}
    value = str((data.get("live", {}) or {}).get("hotkey", "") or "").strip()
    return value or DEFAULT_HOTKEY


def _one(cfg: Any) -> bool:
    from alice.voice import one_model

    return one_model.enabled(cfg)


def _one_key(cfg: Any) -> bool:
    from alice.voice import one_model

    return one_model.has_key(cfg)


def set_engine(state: Any, on: bool) -> dict[str, Any]:
    """The bar's own switch for the one live model (#1590), the same one as in Settings. "Hey Alice" and the bar as one
    (`one_alice`) needs it, so turning it off turns that off too."""
    from alice.voice import one_model

    if on and not _one_key(state.cfg):
        return {**live_state(state), "ok": False}
    state.assistant_set("live", "one_model", on)
    if not on and one_model.setting(state.cfg, "one_alice"):
        state.assistant_set("live", "one_alice", False)
    snap = live_state(state)
    state.bus.publish({"type": "live", **snap})
    return {**snap, "ok": True}


def _live_chat(state: Any, make: bool = False) -> Any:
    """Live's own chat: opened (made) only when asked to, so a page that only reads the state doesn't start it."""
    if make:
        return state.live_chat()
    return getattr(state, "live", None)


def _mode(state: Any, chat: Any) -> str:
    from alice import session as sess
    from alice.modes.policy import DEFAULT_MODE, MODES, current_mode

    if chat is not None:
        return current_mode(chat.ctx)
    saved = str((sess.load_meta().get(sess.LIVE_SID) or {}).get("live_mode") or "")
    return saved if saved in MODES else DEFAULT_MODE


def _theme() -> str:
    from alice import session as sess

    saved = str((sess.load_meta().get(sess.LIVE_SID) or {}).get("theme") or "")
    return saved if saved in THEMES else "system"


THEMES = ("system", "light", "dark")


def set_theme(state: Any, theme: str) -> bool:
    """The look chosen in ALICE's window, which keeps it in its own browser storage: the bar is another browser, and was light
    beside a dark ALICE."""
    from alice import session as sess

    if theme not in THEMES:
        return False
    if theme != _theme():
        sess.set_meta(sess.LIVE_SID, theme=theme)
        state.bus.publish({"type": "live", "theme": theme})
    return True


def live_state(state: Any) -> dict[str, Any]:
    """What the bar shows besides the event stream: Live's own chat (its id, mode and whether it works), which modes
    may be chosen now, and whether the user has taken the mouse and keyboard back (#1375)."""
    from alice import feature_flags
    from alice import session as sess
    from alice.modes import drive

    cfg = getattr(state, "cfg", None)
    mon = drive.monitor
    try:
        background = feature_flags.enabled("background_mode", cfg)
    except Exception:  # noqa: BLE001 - an unreadable config: Background stays off, as by default
        background = False
    chat = _live_chat(state)
    return {
        "sid": sess.LIVE_SID,
        "mode": _mode(state, chat),
        "allowed": {"drive": drive.drive_allowed(cfg), "guide": True, "dry_run": True, "background": background},
        "taken": bool(mon.taken),
        "paused": bool(mon.paused),  # she waits for the user to let go and goes on (on_takeover = "pause")
        "why": mon.why,
        "busy": bool(chat is not None and chat.busy),
        "hotkey": hotkey(cfg),
        "keep_focus": keep_focus(cfg),
        "auto_stop": auto_stop(cfg),
        "early": early_ms(cfg),  # transcribe in a pause, to end a whole command sooner (#1595)
        "confirm_each": _confirm_each(chat),  # ask before each step (#1560)
        "privacy_seen": _privacy_seen(cfg),  # the bar shows what it sends and keeps the first time (#1559)
        "talk": talking(),  # the talk key is down now (#1554): a bar that has just opened starts listening
        "one_key": _one_key(cfg),  # ...and there is a key for it: it can be chosen in the bar's menu
        "one": _one(cfg),  # the one live model hears and answers (#1590): the page sends it the sound itself
        "opens": _opens(state),  # pressed once, the microphone stays open for ChatGPT's live voice too
        "stream": stream_on(cfg),  # start while the user is still talking (#1555)
        "talk_key": talk_key(cfg),
        # the step Live's chat is on (the phone shows it; the bar reads the event stream itself)
        "step": _step(chat),
        "beside": _beside(cfg),  # characters of an answer that stand beside ALICE's own pointer too; 0 = it says nothing
        "theme": _theme(),
        "input": str((((getattr(cfg, "data", None) or {}).get("voice") or {}).get("input_device")) or ""),  # the chosen microphone
        "guide": _guide_step(chat),  # the step-by-step guide's step now, None without one
        "pending": _pending(chat),  # questions that wait: a bar opened after they were asked shows them too
    }


# ---------------------------------------------------------------------------------------------------- hold to talk
# #1554: a key held in any app opens the bar (if it is closed) and makes it listen until the key is let go. The bar
# says it is open by reading /api/live/state?bar=1 every few seconds; the phone's reads don't count.
SEEN_FOR = 6.0  # s: a bar that read the state this recently is open
_bar: dict[str, Any] = {"seen": 0.0, "talk": False, "window": None}  # window: the bar's own process, once it was started
_bar_lock = threading.Lock()


def mark_seen() -> None:
    with _bar_lock:
        _bar["seen"] = time.monotonic()


def bar_open() -> bool:
    with _bar_lock:
        window = _bar["window"]
        if window is not None:  # known for certain: open at once, so a second press opens no second bar; closed at once
            if window.poll() is None:
                return True
            _bar.update(window=None, seen=0.0)
            return False
        return bool(_bar["seen"]) and time.monotonic() - _bar["seen"] < SEEN_FOR


def come_here(publish: Callable[[dict[str, Any]], None]) -> None:
    if sys.platform == "win32":  # only the program the shortcut went to may hand the keyboard on
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # type: ignore[attr-defined]
    publish({"type": "live", "focus": True})


def talking() -> bool:
    with _bar_lock:
        return bool(_bar["talk"])


def talk_key(cfg: Any) -> str:
    """[live] talk_key: the single key to hold (pynput name, as "<f9>"), "" = off."""
    data = getattr(cfg, "data", None) or {}
    return str((data.get("live", {}) or {}).get("talk_key", "") or "").strip()


def talk(on: bool, publish: Callable[[dict[str, Any]], None], open_bar: Callable[[], None]) -> None:
    """The talk key went down (on) or up: the bar listens or stops; a closed bar is opened first, and reads
    `talking()` when it starts, so a key still held then starts the recording."""
    with _bar_lock:
        _bar["talk"] = on
    publish({"type": "live", "talk": on})
    if on and not bar_open():
        open_bar()


class TalkKey:
    """The held key, without a keyboard hook on Windows (alice.hotkeys.KeyPoller polls its state, as voice mode's
    push-to-talk does) and with pynput elsewhere. on_change(True) when it goes down, on_change(False) when it is up."""

    def __init__(self, key: str, on_change: Callable[[bool], None]):
        from alice.hotkeys import IS_WIN, KeyPoller

        self.on_change = on_change
        self.down = False
        if IS_WIN:
            self._listener: Any = KeyPoller(key, lambda: self._set(True), lambda: self._set(False))
            return
        from pynput import keyboard  # type: ignore[import-not-found]

        name = key.strip().strip("<>").lower()
        target = getattr(keyboard.Key, name, None)
        if target is None:
            if len(name) != 1:  # never the first letter of a name pynput doesn't know: every "s" would listen
                raise ValueError(f"could not understand the key: {key}")
            target = keyboard.KeyCode.from_char(name)
        self._listener = keyboard.Listener(on_press=lambda k: k == target and self._set(True),
                                           on_release=lambda k: k == target and self._set(False))
        self._listener.daemon = True

    def _set(self, down: bool) -> None:
        if down == self.down:
            return  # a held key repeats its press: one start, one stop
        self.down = down
        try:
            self.on_change(down)
        except Exception:  # noqa: BLE001 - one bad press must not leave the key dead
            pass

    def start(self) -> None:
        self._listener.start()

    def stop(self) -> None:
        self._listener.stop()


AUTO_STOP = 1.2  # s: the default
AUTO_STOP_MAX = 5.0  # s; a longer pause is the user thinking, and the bar would cut them off mid-sentence


def auto_stop(cfg: Any) -> float:
    """[live] auto_stop (#1553): seconds of silence after the user has spoken that end the recording; 0 = off (the
    recording ends when Ctrl+Space is let go or the microphone is pressed again)."""
    data = getattr(cfg, "data", None) or {}
    try:
        value = float((data.get("live", {}) or {}).get("auto_stop", AUTO_STOP) or 0)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if value <= 0 else min(value, AUTO_STOP_MAX)


def keep_focus(cfg: Any) -> bool:
    """[live] keep_focus: after a message is sent the keyboard stays in the bar (true) or goes back to the window the
    user was in, where ALICE works (false, the default)."""
    data = getattr(cfg, "data", None) or {}
    value = (data.get("live", {}) or {}).get("keep_focus", False)
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


def _beside(cfg: Any) -> int:
    from alice.hud.companion import SUM, Companion

    try:
        return SUM if Companion.on(cfg) else 0
    except Exception:  # noqa: BLE001 - no pointer here: the bar is the only place
        return 0


GUIDE_NOTE = """[The bar is in Guide mode: never act, the user does it themselves and tools that click or type are refused. For something that
takes steps: guide action=steps with all of them, each with the control's name as written on the screen (ui_elements or look
first when you don't see it), then one short sentence; it moves on by itself when they have done a step. For one place: guide circle.]"""
_NEXT = frozenset("next|next step|next one|skip|skip it|done|i did it|did it|sonraki|sonraki adim|siradaki|siradaki adim|gec|atla|bunu atla|bu adimi gec|"
                  "bu adimi atla|yaptim|bunu yaptim|tamam yaptim|oldu|tamam oldu".split("|"))


def _guide(chat: Any) -> Any:
    """The step-by-step guide that runs in Live's own chat, None without one."""
    from alice.tools.guidetool import RUN_KEY

    state = getattr(getattr(chat, "ctx", None), "state", None)
    run = state.get(RUN_KEY) if isinstance(state, dict) else None
    return run.session if run is not None and not run.session.done else None


def _guide_step(chat: Any) -> dict[str, Any] | None:
    session = _guide(chat)
    return session.snapshot() if session is not None else None


def guide_control(chat: Any, action: str) -> bool:
    """Next and Stop in the bar. False: no guide runs."""
    session = _guide(chat)
    if session is None or action not in ("next", "stop"):
        return False
    session.next() if action == "next" else session.stop("stopped by the user")
    return True


def guide_word(chat: Any, text: str) -> bool:
    """"Sonraki", "yaptım" while a guide runs: the next step, without a model."""
    from alice.reflex.target import norm

    return _guide(chat) is not None and " ".join(norm(text).strip(" .!,").split()) in _NEXT and guide_control(chat, "next")


def insert(state: Any, text: str) -> None:
    """The answer goes where the user was writing before they turned to the bar: their own press, in Drive only."""
    from alice.tools import selection
    from alice.tools.base import ToolError

    chat = _live_chat(state, make=True)
    if not text.strip():
        raise ToolError("there is nothing to insert")
    selection.insert(chat.ctx, text)


def _pending(chat: Any) -> list[dict[str, Any]]:
    now = time.monotonic()
    rows = [dict(r) for r in list((getattr(getattr(chat, "ui", None), "pending", None) or {}).values())]
    for r in rows:
        if "until" in r:
            r["seconds"] = max(1.0, round(r.pop("until") - now, 1))  # what is left of the countdown
    return rows


def _step(chat: Any) -> str:
    if chat is None:
        return ""
    try:
        act = chat.ui.activity or {}
    except Exception:  # noqa: BLE001 - a chat still being made
        return ""
    return str(act.get("text") or "")[:160] if act.get("kind") == "tool" and chat.agent.busy else ""


def _confirm_each(chat: Any) -> bool:
    from alice import session as sess
    from alice.modes import step_confirm

    if chat is not None:
        return bool(chat.ctx.state.get(step_confirm.STATE_KEY))
    return bool((sess.load_meta().get(sess.LIVE_SID) or {}).get("confirm_each"))


def set_confirm_each(state: Any, on: bool) -> dict[str, Any]:
    """Ask before each step (#1560) for Live's own chat, kept for the next start. It works in Drive and Background;
    Guide and Preview never act, so there is nothing to ask there."""
    from alice import session as sess
    from alice.modes import step_confirm

    chat = _live_chat(state, make=True)
    chat.ctx.state[step_confirm.STATE_KEY] = bool(on)
    sess.set_meta(sess.LIVE_SID, confirm_each=bool(on))
    snap = live_state(state)
    state.bus.publish({"type": "live", **snap})
    return snap


# ---------------------------------------------------------------------------------------------------- while talking
# #1555: ALICE gets ready while the user still talks. When the bar starts listening, Live's chat is opened and the
# speech-to-text engines that can load ahead do so. With [live] stream on, the bar also sends what was said so far
# every couple of seconds: the words show in the bar, and the tool groups they point to are opened in Live's chat,
# so the turn starts with them. Nothing acts before the user finishes: the turn itself starts only then.
def stream_on(cfg: Any) -> bool:
    data = getattr(cfg, "data", None) or {}
    value = (data.get("live", {}) or {}).get("stream", False)
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


def _stt(state: Any) -> Any:
    if getattr(state, "_stt", None) is None:
        from alice.voice.stt import make_stt

        state._stt = make_stt(state.cfg)
    return state._stt


def warm_models(state: Any) -> None:
    """Live's chat, and the connections the request will need, opened while the user talks or their words are being
    understood (#1600)."""
    def run() -> None:
        try:
            state.live_chat().agent.warm_up()
        except Exception:  # noqa: BLE001 - the request opens its own, as before
            pass

    threading.Thread(target=run, daemon=True, name="alice-live-models").start()


def reads_while_talking(cfg: Any) -> bool:
    """[voice] live_prepare: the user agreed to their screen being read on this computer while they speak."""
    data = getattr(cfg, "data", None) or {}
    return bool((data.get("voice", {}) or {}).get("live_prepare", False))


def read_ahead(state: Any) -> None:
    """Read the window the user is in now, on the thread Live's tools run on, for the step that is about to come (#1587).
    A turn that has begun reads the screen itself."""
    from alice.tools.meta import prepare_screen

    chat = state.live_chat()
    if not chat.busy and "reflex" in (getattr(chat.agent, "tools", None) or {}):
        chat.run(lambda: None if chat.busy else prepare_screen(chat.ctx))


def heard(state: Any, text: str) -> None:
    """The words are known, a moment before the bar sends them: a plain click on the screen starts with reading it."""
    from alice.reflex.target import on_screen_request

    try:
        if on_screen_request(text):
            read_ahead(state)
    except Exception:  # noqa: BLE001 - the click reads the screen itself
        pass


def spoken(state: Any) -> None:
    """The user has finished talking and their words are being understood: what the request needs is made ready."""
    warm_models(state)
    try:
        if reads_while_talking(getattr(state, "cfg", None)):
            read_ahead(state)
    except Exception:  # noqa: BLE001 - the request reads the screen itself
        pass


def prewarm(state: Any) -> None:
    """Open Live's chat, the models' connections, and let speech-to-text engines that load a model do it now (in the
    background)."""
    def run() -> None:
        try:
            spoken(state)
            stt = _stt(state)
            for engine in list(getattr(stt, "engines", []) or []):
                warm = getattr(engine, "warm_up", None)
                if callable(warm):
                    warm()
            from alice.tools.desktop import start_apps

            start_apps()  # so "open Spotify" is known to be an app without asking a model (alice/reflex/instant.py)
        except Exception:  # noqa: BLE001 - a warm-up that fails leaves the first request as it was, never broken
            pass

    threading.Thread(target=run, daemon=True, name="alice-live-prewarm").start()


def listening(state: Any, on: bool, words: bool = False) -> None:
    """The bar records. While ALICE works she sends no input until the words are here (#1582). `words`: the user has
    finished and speech-to-text has them. A bar that says neither again holds her up for a few seconds at most."""
    from alice.modes import drive
    from alice.voice import floor

    if on:
        floor.take(floor.BAR)  # "Hey Alice" and a call don't hear it as well
    elif getattr(getattr(state, "live_voice", None), "ear", None) is None:  # its microphone stays open otherwise
        floor.free(floor.BAR)
    if on and getattr(state, "hey_alice", None) is not None:
        state.hey_alice.hold(4.0)  # a voice conversation in this chat waits for what is said here
    chat = _live_chat(state)
    if chat is None or not chat.busy:
        return
    chat.agent.interjection.listen(on, words)
    if on:
        drive.listening()


def partial(state: Any, data: bytes, filename: str) -> str:
    """The words of the recording so far; the tool groups they point to are opened in Live's chat."""
    from alice.reflex.target import about_the_screen
    from alice.voice.stt import nothing_said

    text = _stt(state).transcribe_file(data, filename)
    if nothing_said(text):
        return ""
    if text.strip():
        try:
            chat = state.live_chat()
            if not chat.busy:
                chat.agent._enable_groups_for(text)
                if about_the_screen(text):
                    read_ahead(state)
        except Exception:  # noqa: BLE001 - getting ready is a bonus; the words still go back to the bar
            pass
    return text


def early_ms(cfg: Any) -> int:
    """[ms of quiet] after which a bar that ends a request by itself has what was said so far transcribed (#1595); 0 =
    only once the recording has ended. Speech-to-text on this computer costs nothing; a cloud one is asked twice for
    one request only when the user turned that on ([live] stream), and then not at every breath."""
    if _speech_to_text(cfg)[:1] == ["local"]:
        return 150
    return 400 if stream_on(cfg) else 0


def pause(state: Any, data: bytes, filename: str) -> dict[str, Any]:
    """The user is quiet: what they said, and whether it is a whole command (alice/voice/complete.py)."""
    from alice.voice.complete import verdict
    from alice.voice.stt import nothing_said

    warm_models(state)  # these may be the last words
    began = time.monotonic()
    text = _stt(state).transcribe_file(data, filename).strip()
    text = "" if nothing_said(text) else text
    heard(state, text)
    return {"text": text, "pause": verdict(text), "stt_ms": round((time.monotonic() - began) * 1000)}


# ---------------------------------------------------------------------------------------------------- privacy
# #1559: what ALICE Live sends where and what stays on this computer, said plainly in the bar and in Settings. Every
# line is read from this computer's setup (the models, the speech-to-text chain, the OS permissions), not a promise.
PERMISSIONS = ("screen_recording", "accessibility", "microphone", "elevation", "uia", "at_spi", "display")


def _first_model(state: Any, role: str) -> str:
    try:
        chain = state.router.chain(role)
    except Exception:  # noqa: BLE001 - a role that can't be resolved now is left out, never guessed
        return ""
    return str(chain[0]) if chain else ""


def _eye_model(state: Any, cfg: Any) -> str:
    from alice.reflex import eye

    router = getattr(state, "router", None)
    return eye.model_for(router, ((getattr(cfg, "data", None) or {}).get("reflex", {}) or {}).get("eye", "auto")) if router is not None else ""


def _speech_to_text(cfg: Any) -> list[str]:
    import os

    data = getattr(cfg, "data", None) or {}
    v = data.get("voice", {}) or {}
    out: list[str] = []
    for ref in v.get("stt", ["groq:whisper-large-v3-turbo", "local:large-v3-turbo"]) or []:
        kind = str(ref).partition(":")[0]
        if kind == "groq":
            env = (data.get("providers", {}) or {}).get("groq", {}).get("api_key_env", "GROQ_API_KEY")
            if os.environ.get(str(env)):
                out.append("Groq")
        elif kind == "local":
            out.append("local")
    if os.environ.get(str(v.get("eleven_api_key_env", "ELEVENLABS_API_KEY"))) and v.get("stt_eleven", "scribe_v2"):
        out.append("ElevenLabs")
    return list(dict.fromkeys(out))


def privacy(state: Any) -> dict[str, Any]:
    """What Live sends and keeps (#1559), and the OS permissions it needs with how each stands now."""
    cfg = getattr(state, "cfg", None)
    models = [m for m in dict.fromkeys(_first_model(state, r) for r in ("brain", "fast")) if m]
    vision = _first_model(state, "vision")
    if (looks := _eye_model(state, cfg)) and looks not in (*models, vision):  # it gets a picture of the window too
        vision = ", ".join(m for m in (vision if vision not in models else "", looks) if m)
    perms: list[dict[str, str]] = []
    try:
        from alice.safety.readiness import check_computer_use_readiness

        report = check_computer_use_readiness(cfg, getattr(state, "router", None), voice=True)
        perms = [{"name": c.name, "label": c.label, "status": c.status, "detail": c.detail, "fix": c.fix}
                 for c in report.checks if c.name in PERMISSIONS and c.status != "skip"]
    except Exception:  # noqa: BLE001 - the list shows without the permissions it couldn't read
        perms = []
    return {
        "models": models,  # what gets your words and, unless a vision model reads them first, screenshots
        "vision": vision if vision and vision not in models else "",
        "opens": _opens(state),
        "voice": _direct_voice(state),  # the live voice model that hears you first; "" = none
        "one_model": one_model_info(cfg),  # the one live model that hears you and watches the screen (#1590)
        "speech": _speech_to_text(cfg),  # what gets your voice when you talk ("local": Whisper on this computer)
        "seen": _privacy_seen(cfg),
        "permissions": perms,
    }


def one_model_info(cfg: Any) -> dict[str, Any]:
    """[live] one_model as the bar and Settings say it: on, its key there, who gets the screen, and which model."""
    from alice.voice import live_models, live_usage, one_model

    key = one_model.has_key(cfg)
    if key:
        live_models.refresh(cfg)
    return {"on": one_model.enabled(cfg), "one_alice": one_model.setting(cfg, "one_alice"), "key": key, "provider": one_model.PROVIDER, "model": live_models.models(cfg)[0],
            "today": live_usage.today(), "unpaid": live_models.unpaid(cfg, now=False) if key else ""}


def _direct_voice(state: Any) -> str:
    """The live voice model the microphone goes to, when that path is on and set up here."""
    try:
        return "ChatGPT" if state.live_voice.available() else ""
    except Exception:  # noqa: BLE001 - said only when it is sure
        return ""


def _opens(state: Any) -> bool:
    try:
        return bool(state.live_voice.opens())
    except Exception:  # noqa: BLE001 - the microphone then takes one request at a time
        return False


def _privacy_seen(cfg: Any = None) -> bool:
    """Read, as it is now: with the one live model on, the screen goes out continuously, which is news to someone who
    read the panel before turning it on."""
    from alice import session as sess
    from alice.voice import one_model

    meta = sess.load_meta().get(sess.LIVE_SID) or {}
    return bool(meta.get("privacy_seen") and (meta.get("privacy_seen_one_model") or not one_model.ready(cfg)))


def privacy_seen(cfg: Any = None) -> None:
    """The user read the panel once: the bar no longer opens it by itself."""
    from alice import session as sess
    from alice.voice import one_model

    sess.set_meta(sess.LIVE_SID, privacy_seen=True, **({"privacy_seen_one_model": True} if one_model.ready(cfg) else {}))


class LiveModeError(ValueError):
    """A mode the bar may not switch to now; `reason` says why (unknown, drive_off, background_off)."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def drive_allowed(state: Any) -> bool:
    return bool(live_state(state)["allowed"].get("drive"))


def set_live_mode(state: Any, mode: str) -> dict[str, Any]:
    """Switch Live's own chat to `mode` (kept for the next start). Drive needs [drive] allow_drive_mode, Background the
    background_mode switch (Settings > Computer control): a mode that is off is refused, never switched to silently."""
    from alice import session as sess
    from alice.modes.policy import set_mode

    mode = str(mode or "").strip().lower().replace("-", "_")
    if mode not in LIVE_MODES:
        raise LiveModeError("unknown")
    allowed = live_state(state)["allowed"]
    if not allowed[mode]:
        raise LiveModeError("drive_off" if mode == "drive" else "background_off")
    chat = _live_chat(state, make=True)
    if mode != "guide":
        guide_control(chat, "stop")  # she does it now, or shows a plan: the steps for the user are over
    set_mode(chat.ctx, mode)
    sess.set_meta(sess.LIVE_SID, live_mode=mode)
    snap = live_state(state)
    state.bus.publish({"type": "live", **snap})
    return snap


# ---------------------------------------------------------------------------------------------------- the window
def monitor_in_use(hwnd: int) -> tuple[int, int, int, int] | None:
    """Windows: the monitor with this window on it (left, top, width, height in the same units as the main one), when it is
    another than the main one. None too when its scale differs: the bar then opens on the main one, as pywebview counts a new
    window's place in the main one's units."""
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("whole", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

    try:
        user, core = ctypes.windll.user32, ctypes.windll.shcore  # type: ignore[attr-defined]
        user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        before = user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels; otherwise every scale reads 100 %
    except Exception:  # noqa: BLE001 - before Windows 10 1607
        return None
    try:
        user.MonitorFromWindow.restype = user.MonitorFromPoint.restype = wintypes.HMONITOR
        theirs = user.MonitorFromWindow(wintypes.HWND(hwnd), 2)  # the nearest one
        main = user.MonitorFromPoint(wintypes.POINT(0, 0), 1)
        info = Info(size=ctypes.sizeof(Info))
        if not hwnd or theirs == main or not user.GetMonitorInfoW(wintypes.HMONITOR(theirs), ctypes.byref(info)):
            return None
        dots = []
        for m in (theirs, main):
            x, y = wintypes.UINT(), wintypes.UINT()
            core.GetDpiForMonitor(wintypes.HMONITOR(m), 0, ctypes.byref(x), ctypes.byref(y))
            dots.append(x.value)
        if dots[0] != dots[1]:
            return None
        r, k = info.whole, dots[0] / 96
        return tuple(round(v / k) for v in (r.left, r.top, r.right - r.left, r.bottom - r.top))  # type: ignore[return-value]
    except Exception:  # noqa: BLE001 - the main one then
        return None
    finally:
        user.SetThreadDpiAwarenessContext(ctypes.c_void_p(before))


def window_position(screen_w: int, screen_h: int, height: int = BAR_H, width: int = WIDTH) -> tuple[int, int]:
    """Bottom centre, BOTTOM_GAP above the screen's bottom edge; never off the top."""
    x = max(0, (screen_w - width) // 2)
    y = max(0, screen_h - BOTTOM_GAP - height)
    return x, y


def window_command(python: str | None = None) -> list[str]:
    """The bar's own process. It reads its address, which has the server's key in it, from its standard input: other
    programs can read a command line, and on a Mac the environment too."""
    return [python or sys.executable, "-m", "alice.app.live"]


def _tell(window: Any, url: str) -> None:
    try:
        with window.stdin as pipe:
            pipe.write(url.encode("utf-8") + b"\n")
    except OSError:
        pass  # it ended already: _opened sees that


def has_webview() -> bool:
    if sys.platform not in ("win32", "darwin"):
        return False
    import importlib.util

    return importlib.util.find_spec("webview") is not None


def launch(url: str) -> None:
    """Open the bar, if it isn't: its own pywebview process where pywebview runs, otherwise an app window of Edge/Chrome."""
    if bar_open():
        return
    if has_webview():
        with _bar_log() as log:
            window = subprocess.Popen(window_command(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
        _tell(window, url)
        with _bar_lock:
            _bar["window"] = window
        threading.Thread(target=_opened, args=(window, url), daemon=True, name="alice-live-bar-opened").start()
        return
    _browser_window(url)


def _bar_log() -> Any:
    """What the bar's own process says when it can't open."""
    try:
        path = alice_home() / "logs" / "live-bar.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        return open(path, "wb")
    except OSError:
        return open(os.devnull, "wb")


FIRST = 8.0  # s in which a bar that can't be shown ends


def _opened(window: Any, url: str) -> None:
    """The bar's process that ends at once with an error opened nothing (no WebView2, a broken pywebview): then a browser
    window does, instead of a shortcut that seems dead."""
    try:
        code = window.wait(FIRST)
    except subprocess.TimeoutExpired:
        return
    if code:
        _browser_window(url)


def _browser_window(url: str) -> None:
    from alice.app import once
    from alice.app.quick import screen_size
    from alice.app.window import _browser_candidates, hide_history

    url = once.address(url)
    sw, sh = screen_size()
    x, y = window_position(sw, sh, BAR_H + 40)  # the browser's title bar sits above the page
    profile = alice_home() / "live-window"
    for exe in _browser_candidates():
        profile.mkdir(parents=True, exist_ok=True)
        hide_history()
        subprocess.Popen([exe, f"--app={url}", f"--window-size={WIDTH},{BAR_H + 40}", f"--window-position={x},{y}",
                          f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    webbrowser.open(url)


def region_rects(rects: Any, width: int, height: int) -> list[tuple[int, int, int, int, int]]:
    """The page's shapes (x, y, w, h, radius in CSS px, from live-view.js) clipped to the window and made whole numbers;
    anything malformed is dropped, so a bad message can't shape the window into nothing."""
    out: list[tuple[int, int, int, int, int]] = []
    for r in rects if isinstance(rects, list) else []:
        if not isinstance(r, (list, tuple)) or len(r) != 5:
            continue
        try:
            x, y, w, h, rad = (int(round(float(v))) for v in r)
        except (TypeError, ValueError):
            continue
        x, y = max(0, x), max(0, y)
        w, h = min(w, width - x), min(h, height - y)
        if w > 0 and h > 0:
            out.append((x, y, w, h, max(0, min(rad, w // 2, h // 2))))
    return out[:4]


def _shape_windows(hwnd: int, rects: list[tuple[int, int, int, int, int]], scale: float) -> None:
    """Windows: cut the window to the capsule and the card (rounded rectangles), so nothing square shows around
    them. pywebview can't make a window transparent there."""
    import ctypes

    gdi, user = ctypes.windll.gdi32, ctypes.windll.user32  # type: ignore[attr-defined]
    region = None
    for x, y, w, h, r in rects:
        px = [int(round(v * scale)) for v in (x, y, x + w + 1, y + h + 1, 2 * r, 2 * r)]
        part = gdi.CreateRoundRectRgn(*px)
        if region is None:
            region = part
        else:
            gdi.CombineRgn(region, region, part, 2)  # RGN_OR
            gdi.DeleteObject(part)
    if region is not None:
        user.SetWindowRgn(hwnd, region, True)  # the system owns the region from here


ASIDE_SECONDS = 100  # a little longer than an area may take to pick (live_attach.PICK_SECONDS)


class WindowApi:
    """What live.js may ask of its window: fit it to the page's shapes, hide it, move it while dragged."""

    def __init__(self, screen: tuple[int, int]):
        # Private: pywebview walks everything public here to build the page's API, and through a window it reached
        # thousands of .NET properties each time the bar opened.
        self._window: Any = None
        self.screen = screen
        self.top = 0  # where that screen begins
        self.height = BAR_H
        self.previous = 0  # Windows: the window the user was in last, the bar and ALICE's own drawings aside
        self._down = False  # what opens is below the bar
        self._soft: bool | None = None  # Windows: is the window see-through where the page draws nothing? None = not tried
        self._rects: list[Any] = []  # the shapes the page drew last, in a window of self.height
        self._back: threading.Timer | None = None  # brings the bar back when it stepped aside

    TASKBAR = 48  # px at the bottom of the screen that a menu does not open over

    def side(self, height: Any, menu: Any = False) -> str:
        """Where a menu or a card that makes the window `height` opens: above the bar, or below it when the bar was moved up so
        far that it has more room there (also a little over its upper edge). Asked while only the bar is there."""
        try:
            need, y = min(int(height), MENU_H if menu else MAX_H), int(getattr(self._window, "y", 0) or 0) - self.top
        except (TypeError, ValueError):
            return "up"
        above, below = y + BAR_H, self.screen[1] - y - self.TASKBAR
        if self.height == BAR_H:
            self._down = y > -BAR_H // 2 and above < need and below > above
        return "down" if self._down else "up"

    def fit(self, height: Any, menu: Any = False) -> int:
        """Grow or shrink the window to `height`, away from the bar, which stays where it is; no further than the screen has
        room (the page scrolls then). Gives the height it has now, 0 = there is no window."""
        if self._window is None:
            return 0
        try:
            h = max(BAR_H, min(MENU_H if menu else MAX_H, int(height)))
        except (TypeError, ValueError):
            return self.height
        y = int(getattr(self._window, "y", 0) or 0) - self.top
        if self._down:
            h = max(BAR_H, min(h, (self.screen[1] - y - self.TASKBAR) // 4 * 4))  # (in fours, as live.js asks: whole pixels)
        elif y >= 0:  # (below 0: it was moved to a screen above this one)
            h = max(BAR_H, min(h, (y + self.height) // 4 * 4))
        if h == self.height:
            return h
        from webview.window import FixPoint  # type: ignore[import-not-found]

        # In one step, with the bar's edge where it is: resized and moved one after the other, the bar jumped each time.
        self._window.resize(WIDTH, h, (FixPoint.NORTH if self._down else FixPoint.SOUTH) | FixPoint.WEST)
        by, self.height = 0 if self._down else h - self.height, h
        if self._rects:  # what was drawn keeps its distance to the bar; the page sends the new shapes a moment later
            self.shape([[x, y + by, w, tall, r] for x, y, w, tall, r in self._rects])
        return h

    def shape(self, rects: Any) -> Any:
        """Windows: cut the window to the shapes the page draws (live.js sends them once the window has its height). "soft": the
        window is see-through around them, so nothing has to be cut."""
        if self._window is None or sys.platform != "win32":
            return "soft" if self._window is not None and sys.platform == "darwin" else False
        if self._soft is None:
            self._soft = _see_through(self._window)
        if self._soft:
            return "soft"
        try:
            hwnd = int(self._window.native.Handle.ToInt64())
            scale = ctypes_dpi_scale(hwnd)
            # By the size the window has, not the one that was asked for: they differed once, and the bar was cut in half.
            cut = region_rects(rects, *(_window_size(hwnd, scale) or (WIDTH, self.height)))
            _shape_windows(hwnd, cut, scale)
            self._rects = [list(r) for r in cut]
        except Exception:  # noqa: BLE001 - an unshaped window is square, never broken
            return False
        return True

    def give_back(self) -> bool:
        """The keyboard goes back to the window the user was in before the bar (where ALICE works)."""
        try:
            if sys.platform == "win32":
                return self._to_the_users_window()
            if sys.platform == "darwin":
                from AppKit import NSApplication  # type: ignore[import-not-found]

                NSApplication.sharedApplication().hide_(None)  # the app in front before takes the keyboard back
                return True
        except Exception:  # noqa: BLE001 - the keyboard stays in the bar
            return False
        return False

    def _to_the_users_window(self) -> bool:
        """The one they are in now, not the one the bar was opened over: opened over Discord and used over a browser, every
        request brought Discord to the front, and ALICE worked there."""
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        own, front = int(self._window.native.Handle.ToInt64()), int(user32.GetForegroundWindow() or 0)
        if front and front != own:
            return True  # they are in it already
        target = _window_under(own) or self.previous
        if not target:
            return False
        self.previous = target
        return _bring(target)

    def focus(self) -> bool:
        """The shortcut was pressed with the bar open: the keyboard comes to it."""
        if self._window is None or sys.platform != "win32":
            return False
        try:
            return _bring(int(self._window.native.Handle.ToInt64()))
        except Exception:  # noqa: BLE001 - a click does it
            return False

    def unseen(self, on: Any) -> bool:
        """While ALICE works the bar is left out of pictures of the screen: she read the words in it as if they were in the
        user's window, and clicked them. Only then, so that the user can take a picture of it at any other time."""
        if self._window is None or sys.platform != "win32":
            return False
        try:
            import ctypes

            hwnd = int(self._window.native.Handle.ToInt64())
            return bool(ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 0x11 if on else 0))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - before Windows 10 2004 it can't be left out
            return False

    def aside(self, on: Any) -> bool:
        """Out of the way while the user picks a part of the screen, and back after it (#1588)."""
        if self._window is None:
            return False
        if self._back is not None:
            self._back.cancel()
            self._back = None
        if on:
            self._window.hide()
            # comes back by itself if the page never says so (it was reloaded, ALICE stopped)
            self._back = threading.Timer(ASIDE_SECONDS, self._window.show)
            self._back.daemon = True
            self._back.start()
        else:
            self._window.show()
        return True

    def hide(self) -> bool:
        if self._window is not None:
            self._window.destroy()
        return True


def _see_through(window: Any) -> bool:
    """Windows: let the desktop be seen where the page draws nothing, so the bar has smooth round corners and a shadow. A window
    cut to shape (`_shape_windows`) has corners in steps, as a pixel is in it or not.

    pywebview's own `transparent` can't do it for a window like this one. Windows blends a window by its transparency once blur
    behind is asked for with nothing to blur, and plain black, as the form paints it, counts as nothing there. WebView2 leaves
    out what the page does not draw. False: it did not work here, and the window is cut to shape."""
    try:
        import ctypes
        from ctypes import wintypes

        from System import Action  # type: ignore[import-not-found]
        from System.Drawing import Color  # type: ignore[import-not-found]

        form = window.native
        hwnd = int(form.Handle.ToInt64())

        class Blur(ctypes.Structure):
            _fields_ = [("flags", wintypes.DWORD), ("on", wintypes.BOOL), ("region", wintypes.HANDLE), ("maximized", wintypes.BOOL)]

        gdi, user, dwm = ctypes.windll.gdi32, ctypes.windll.user32, ctypes.windll.dwmapi  # type: ignore[attr-defined]
        gdi.CreateRectRgn.restype = wintypes.HANDLE
        none = gdi.CreateRectRgn(0, 0, -1, -1)
        try:
            if dwm.DwmEnableBlurBehindWindow(wintypes.HWND(hwnd), ctypes.byref(Blur(3, True, none, False))):
                return False
        finally:
            gdi.DeleteObject(wintypes.HANDLE(none))

        def on_its_thread() -> None:
            form.BackColor = Color.Black
            form.webview.DefaultBackgroundColor = Color.Transparent
            form.Refresh()

        form.Invoke(Action(on_its_thread))
        _no_backdrop(hwnd)
        user.SetWindowRgn(wintypes.HWND(hwnd), None, True)
        time.sleep(0.15)  # it is drawn
        if _black_corners(hwnd):  # a black square round the bar, or a black desktop: then a cut window looks the same
            form.Invoke(Action(lambda: _opaque(form)))
            return False
        return True
    except Exception:  # noqa: BLE001 - another pywebview, an old Windows
        return False


def _opaque(form: Any) -> None:
    from System.Drawing import Color  # type: ignore[import-not-found]

    form.BackColor = form.webview.DefaultBackgroundColor = Color.White


def _no_backdrop(hwnd: int) -> None:
    """On a dark Windows pywebview gives each window Mica (DWMWA_SYSTEMBACKDROP_TYPE 38), and again at every change of a Windows
    setting: a lighter square round the see-through bar. The bar's process has this one window, so pywebview's is always off."""
    forms = sys.modules.get("webview.platforms.winforms")
    real = getattr(forms, "DwmSetWindowAttribute", None)
    if real is None:
        return
    if not getattr(real, "no_backdrop", False):
        def plain(hwnd: int, attr: int, value: int, size: int = 4) -> Any:
            return real(hwnd, attr, 1 if attr == 38 else value, size)  # 1: none

        plain.no_backdrop = True  # type: ignore[attr-defined]
        forms.DwmSetWindowAttribute = plain  # type: ignore[union-attr]
    forms.DwmSetWindowAttribute(hwnd, 38, 1)  # type: ignore[union-attr]


def _black_corners(hwnd: int) -> bool:
    """Windows: are the four corners of this window plain black on the screen?"""
    import ctypes
    from ctypes import wintypes

    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32  # type: ignore[attr-defined]
    r = wintypes.RECT()
    user.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    user.GetDC.restype = wintypes.HDC
    dc = user.GetDC(None)
    try:
        return all(gdi.GetPixel(wintypes.HDC(dc), x, y) == 0 for x in (r.left + 1, r.right - 2) for y in (r.top + 1, r.bottom - 2))
    finally:
        user.ReleaseDC(None, wintypes.HDC(dc))


def ctypes_dpi_scale(hwnd: int) -> float:
    """The window's DPI scale on Windows (1.0 elsewhere or when unknown)."""
    if sys.platform != "win32":
        return 1.0
    import ctypes

    try:
        return ctypes.windll.user32.GetDpiForWindow(hwnd) / 96.0  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return 1.0


def _bring(hwnd: int) -> bool:
    """Windows: this window to the front, with the keyboard. Windows refuses a plain request at times, as when a key is held
    or a menu was open; asked for by the thread that has the keyboard now, it does it."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    if user32.SetForegroundWindow(wintypes.HWND(hwnd)) and int(user32.GetForegroundWindow() or 0) == hwnd:
        return True
    front = user32.GetWindowThreadProcessId(wintypes.HWND(int(user32.GetForegroundWindow() or 0)), None)
    me = ctypes.windll.kernel32.GetCurrentThreadId()  # type: ignore[attr-defined]
    joined = bool(front and front != me and user32.AttachThreadInput(me, front, True))
    try:
        user32.BringWindowToTop(wintypes.HWND(hwnd))
        user32.SetForegroundWindow(wintypes.HWND(hwnd))
        if int(user32.GetForegroundWindow() or 0) != hwnd:
            user32.SwitchToThisWindow(wintypes.HWND(hwnd), True)  # as Alt+Tab does
    finally:
        if joined:
            user32.AttachThreadInput(me, front, False)
    return int(user32.GetForegroundWindow() or 0) == hwnd


def _window_under(hwnd: int) -> int:
    """Windows: the first window below this one that a user works in; 0 = none. By the order on the screen alone, without
    the names and programs live_attach.front_window reads: this runs after every request."""
    import ctypes
    from ctypes import wintypes

    from alice.app import live_attach

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    user32.GetWindow.restype = wintypes.HWND
    under = int(user32.GetWindow(wintypes.HWND(hwnd), 2) or 0)  # GW_HWNDNEXT
    while under:
        title, r = ctypes.create_unicode_buffer(80), wintypes.RECT()
        user32.GetWindowTextW(wintypes.HWND(under), title, 80)
        user32.GetWindowRect(wintypes.HWND(under), ctypes.byref(r))
        if (user32.IsWindowVisible(wintypes.HWND(under)) and not user32.IsIconic(wintypes.HWND(under))
                and title.value.strip() not in ("", live_attach.BAR_TITLE, "Program Manager")
                and min(r.right - r.left, r.bottom - r.top) >= live_attach.MIN_SIZE and live_attach._on_the_desktop(under)):
            return under
        under = int(user32.GetWindow(wintypes.HWND(under), 2) or 0)
    return 0


def _window_size(hwnd: int, scale: float) -> tuple[int, int] | None:
    """Windows: the window's real size in CSS px."""
    import ctypes
    from ctypes import wintypes

    r = wintypes.RECT()
    if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r)):  # type: ignore[attr-defined]
        return None
    return math.ceil((r.right - r.left) / scale), math.ceil((r.bottom - r.top) / scale)


def window_main(url: str) -> int:
    """The bar's own process: one frameless pywebview window, on top, bottom centre."""
    if not url.startswith("http://127.0.0.1:"):
        return 2  # only ALICE's own local server; the URL carries its token
    import webview  # type: ignore[import-not-found]

    from alice.app.quick import screen_size
    from alice.app.window import allow_microphone

    settings = getattr(webview, "settings", {})
    if "DRAG_REGION_DIRECT_TARGET_ONLY" in settings:  # selecting words in the field moved the bar
        settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True

    sw, sh = screen_size()
    api, left, top = WindowApi((sw, sh)), 0, 0
    if sys.platform == "win32":
        try:
            import ctypes

            api.previous = int(ctypes.windll.user32.GetForegroundWindow() or 0)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            api.previous = 0
        there = monitor_in_use(api.previous)  # where the user works, not always the main one
        if there:
            left, top, sw, sh = there
            api.screen, api.top = (sw, sh), top
    x, y = window_position(sw, sh)
    win = webview.create_window("ALICE Live", url + "&win=1", js_api=api, width=WIDTH, height=BAR_H, x=left + x, y=top + y, resizable=False,
                                # pywebview's own least height is 100: the bar's window stayed 28 px taller than it thought
                                min_size=(WIDTH, BAR_H),
                                frameless=True, easy_drag=False, on_top=True, transparent=sys.platform == "darwin",
                                # Windows draws the shadow's frame around the whole square, also where the shape is cut away
                                shadow=sys.platform != "win32",
                                background_color="#000000" if sys.platform == "darwin" else "#FFFFFF")
    api._window = win
    allow_microphone(win, lambda: url)
    webview.start()
    return 0


def main(argv: list[str]) -> int:
    """python -m alice.app.live, with the address on standard input. One on the command line works too: a core that has
    been running since before an update starts the bar that way."""
    url = argv[0] if argv else (sys.stdin.readline().strip() if sys.stdin is not None else "")
    return window_main(url)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
