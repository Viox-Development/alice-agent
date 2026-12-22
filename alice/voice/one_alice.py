"""The ALICE Live bar and "Hey Alice" as one ALICE (#1643), `[live] one_alice`.

Without it they are two: the bar works in ALICE Live's own chat, "Hey Alice" with an agent and a memory of its own, so what
was done in one is unknown to the other. With it "Hey Alice" is a second way into the same chat. The bar is opened by
somebody who looks at the screen: it says nothing and writes. "Hey Alice" is called by somebody who may not (a game, the
other side of the room): no window opens, and ALICE says in a sentence what came of it.

The voice session (`one_model.OneModelSession`) takes the chat's agent for as long as a conversation lasts: its tools, mode,
permissions and "ask before each step", on the chat's own thread, where its browser lives. What is said and done goes into
the chat like a typed request. The one live model of #1590 does both, so this setting turns that on as well.

One at a time has the chat. A request to the bar ends the voice conversation first, with everything it did already in the
chat. Words said to "Hey Alice" while the bar's job runs join that job, as if typed there, and its end is told by voice.

The voice assistant and the app live in one process (alice/core/cli.py). With the app on its own (`alice app --standalone`)
there is nobody to attach to, and "Hey Alice" stays as it was.
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from typing import Any, Callable

from alice.i18n import _
from alice.providers.router import NOT_ANSWERED
from alice.tools.base import ToolResult
from alice.voice.live import LiveUI

PROMPT = """
# Called by name
The user called you by voice and may not be looking at the screen; no window opens for this. After each request say in ONE
short sentence what came of it, also after a single click, and never describe the screen unless they ask. A step that failed or
waits for them is said the same way. The conversation is one with the ALICE Live bar's: what was asked and done there is above
or comes as a note, so "the other one" or "go on" may be about it."""

RECENT = 8  # messages of the chat a voice conversation begins with


def on(cfg: Any) -> bool:
    from alice.voice import one_model

    return one_model.setting(cfg, "one_alice") and one_model.has_key(cfg)


def words_of(m: dict[str, Any]) -> Any:
    """What a message says to a live model. A provider's error is for the user's eyes, but that the request came to nothing
    has to be known: without that line the next words were read as one more to an open one (router.clean_messages)."""
    return NOT_ANSWERED if m.get("_error") and m.get("role") == "assistant" else m.get("_display") or m.get("content")


def recent(messages: Any, limit: int = 6, width: int = 200) -> str:
    """The last few lines of a chat, for a live model that wasn't there."""
    rows = []
    for m in list(messages or [])[1:]:
        text = words_of(m)
        if m.get("role") in ("user", "assistant") and isinstance(text, str) and text.strip() and not m.get("_nudge"):
            rows.append(f"{'User' if m['role'] == 'user' else 'ALICE'}: {' '.join(text.split())[:width]}")
    return "\n".join(rows[-limit:])


def request(heard: str) -> str:
    """What was asked, without the name ALICE was called by: "Hey Alice, sesi kıs" reads "sesi kıs" in the chat."""
    from alice.voice.listen import strip_wake

    return (strip_wake(heard) or heard).strip()


def in_short(text: str) -> str:
    """The first two sentences of a written answer, to be said. Lists and code are for the eye."""
    text = re.split(r"\n\s*\n|\n\s*[*\-#|]|```", (text or "").strip(), maxsplit=1)[0]
    return " ".join(re.split(r"(?<=[.!?…])\s+", " ".join(re.sub(r"[*`#]", "", text).split()))[:2])[:300]


class SharedUI(LiveUI):
    """The chat's interface during a voice conversation: the steps are shown where the chat is, and questions are asked
    aloud, as nobody can be expected to press a card."""

    def __init__(self, inner: Any, before_step: Callable[[], None] = lambda: None):
        super().__init__(inner)
        self._before_step = before_step

    def tool_start(self, call_id: str, name: str, summary: str) -> None:
        super().tool_start(call_id, name, summary)
        self._before_step()
        self.inner.tool_start(call_id, name, summary)

    def tool_end(self, *a: Any) -> None:
        self.inner.tool_end(*a)

    def ask_confirm(self, summary: str, seconds: float, target: dict[str, Any] | None = None) -> str:
        """"Ask before each step" is asked and answered by voice. Something that can't be undone is not done on a word that
        may have been misheard: as without the bar, ALICE says what she was about to do."""
        if not (target or {}).get("step"):
            return "unavailable"
        return "now" if self.ask_permission("step", summary, "normal") == "y" else "aloud"


class OneAlice:
    """What joins the two: held by the voice session, by the voice assistant and by the app."""

    def __init__(self, cfg: Any, state: Any, say: Callable[[str], None] = lambda text: None,
                 log: Callable[[str], None] = lambda s: None):
        self.cfg, self.state, self.log = cfg, state, log
        self._say = say
        self._lock = threading.Lock()
        self._session: Any = None  # the voice session that has the chat
        self._told = False  # somebody waits to tell the end of the bar's job

    @property
    def on(self) -> bool:
        return on(self.cfg)

    def chat(self) -> Any:
        return self.state.live_chat()

    # ------------------------------------------------------------------ who has the chat
    def begin(self, session: Any) -> Any:
        """A voice conversation starts: the chat, or None when the setting is off or a request of the bar runs in it."""
        if not self.on:
            return None
        chat = self.chat()
        with self._lock:
            if chat.busy or self._session not in (None, session):
                return None
            self._session = session
        return chat

    def ended(self, session: Any) -> None:
        with self._lock:
            if self._session is session:
                self._session = None

    def step_aside(self, wait: float = 3.0) -> None:
        """The bar has a request: the voice conversation ends now, and what it did is in the chat before the request is."""
        session = self._session
        if session is None:
            return
        self.log("live: the bar goes on with it, the voice conversation ends")
        session.step_aside()
        end = time.monotonic() + wait
        while self._session is session and time.monotonic() < end:
            time.sleep(0.01)

    def hold(self, seconds: float) -> None:
        """The bar listens: ALICE's voice and hands wait. If nothing is said there, she goes on."""
        session = self._session
        if session is not None:
            session.wait_for_user(seconds)

    # ------------------------------------------------------------------ the bar is at work, and the user calls "Hey Alice"
    @property
    def busy(self) -> bool:
        live = getattr(self.state, "live", None)
        return bool(live is not None and live.busy and self._session is None and self.on)

    def join(self, text: str) -> None:
        """The words go to the job that runs, like typed ones; its end is told by voice."""
        from alice import session as sess

        ok, why = self.state.send(text, sid=sess.LIVE_SID)
        end = time.monotonic() + 3
        while not ok and self.busy and time.monotonic() < end:  # its turn is just starting or ending
            time.sleep(0.05)
            ok, why = self.state.send(text, sid=sess.LIVE_SID)
        if not ok:
            self._say(str(why or ""))
            return
        self._wait_for_the_end()

    def join_sound(self, sound: Any) -> None:
        """What was said to "Hey Alice", for the job that runs: the live model hears it, not speech-to-text."""
        got = self.state.live_voice.sentence(sound)
        if got.get("done"):
            self._wait_for_the_end()
        elif got.get("text"):
            self.join(request(got["text"]))
        else:
            self._say(got.get("why") or _("I made out no words. Say it again"))

    def _wait_for_the_end(self) -> None:
        with self._lock:
            if self._told:
                return
            self._told = True
        threading.Thread(target=self._tell_the_end, args=(self.chat(),), daemon=True, name="alice-one-tell").start()

    def _tell_the_end(self, chat: Any, patience: float = 900.0) -> None:
        end = time.monotonic() + patience
        try:
            while chat.busy and time.monotonic() < end:
                time.sleep(0.1)
        finally:
            with self._lock:
                self._told = False
        if not chat.busy and chat.outcome != "stopped" and self._session is None:
            done = _("Done.") if chat.outcome == "done" else _("Something went wrong, I put it on the screen.")
            self._say(in_short(chat.last_final) or done)

    # ------------------------------------------------------------------ the chat's hands and its history
    def run(self, chat: Any, fn: Callable[[], ToolResult], timeout: float, grace: float = 5.0) -> ToolResult | None:
        """On the chat's own thread. None: it hangs; the chat goes on with a new thread, as after its own Stop."""
        box: dict[str, ToolResult] = {}
        done = threading.Event()

        def job() -> None:
            try:
                box["res"] = fn()
            except Exception as e:  # noqa: BLE001 - the model reads what went wrong
                box["res"] = ToolResult(f"{type(e).__name__}: {e}", is_error=True)
            finally:
                done.set()

        chat.run(job)
        if done.wait(timeout):
            return box["res"]
        chat.agent.stop()
        if not done.wait(grace):
            self.state._abandon(chat)
        return None

    def write(self, chat: Any, heard: str, steps: list[tuple[dict[str, Any], str]], said: str) -> None:
        """A turn of the voice conversation, as the chat keeps its own."""
        rows: list[dict[str, Any]] = []
        if heard:
            rows.append({"role": "user", "content": heard, "_voice": True})
        for call, result in steps:
            cid = "voice_" + uuid.uuid4().hex[:12]
            rows.append({"role": "assistant", "content": "", "_voice": True,
                         "tool_calls": [{"id": cid, "type": "function", "function": dict(call["function"])}]})
            rows.append({"role": "tool", "tool_call_id": cid, "name": call["function"]["name"], "content": result[:6000],
                         "_voice": True})
        if said:
            rows.append({"role": "assistant", "content": said, "_voice": True})
        if not rows:
            return

        def job() -> None:
            chat.agent.messages.extend(rows)
            for counts in ("_call_counts", "_fail_counts"):  # the same words again are a new request, not a loop
                getattr(chat.agent, counts, {}).clear()
            chat.agent._release_desktop()  # another chat may have the screen now
            chat.save()

        chat.run(job)

    def elsewhere(self) -> int:
        """How many messages did not come from a voice conversation: more than last time means the model has to be told."""
        live = getattr(self.state, "live", None)
        return sum(1 for m in list(live.agent.messages if live is not None else ()) if not m.get("_voice"))

    def history(self) -> list[tuple[float, str, str]]:
        """The chat's last exchanges as today's voice sessions keep theirs, for when one of them has to answer."""
        out: list[tuple[float, str, str]] = []
        now = time.time()
        for m in list(self.chat().agent.messages)[1:]:
            text = words_of(m)
            if not isinstance(text, str) or not text.strip() or m.get("_nudge"):
                continue
            if m.get("role") == "user":
                out.append((now, text.strip(), ""))
            elif m.get("role") == "assistant" and out:
                out[-1] = (now, out[-1][1], f"{out[-1][2]} {text.strip()}".strip())
        return out[-RECENT:]


def attach(cfg: Any, voice: Any, state: Any, log: Callable[[str], None] = lambda s: None) -> OneAlice | None:
    """Join the core's voice assistant to the app in the same process. The setting is read at every request, so this is
    done whether it is on or not."""
    from alice.voice.one_model import OneModelSwitch

    live = getattr(voice, "live", None)
    if state is None or not isinstance(live, OneModelSwitch):
        return None
    shared = OneAlice(cfg, state, say=voice._announce, log=log)
    live.one.shared = voice.shared = state.hey_alice = shared
    return shared
