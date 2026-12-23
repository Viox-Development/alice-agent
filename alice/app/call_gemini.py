"""A live voice call with Gemini Live and the person's own Gemini key, for ALICE on the web (call.py).

A call's live path is ChatGPT's realtime voice through the proxy on a computer (RealtimeSession), which a server can't
offer. LiveSession is the voice "Hey Alice" has with Gemini; here it gets what call.py asks of a session: `inject`,
`interrupt`, and `on_heard` and `on_said` for the lines on the call's screen."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from alice.voice.live import LiveSession


class GeminiCall(LiveSession):
    hud_on = prewarm = echo_guard = False  # call.py sets these on the other kind of session

    def __init__(self, cfg: Any, agent: Any, **kw: Any):
        super().__init__(cfg, agent, **kw)
        self.screen, self.prepare = "off", False  # there is no screen here
        self.gated = False  # the browser sends everything; its echo canceller keeps ALICE's own voice out
        self.on_heard: Callable[[str], None] | None = None
        self.on_said: Callable[[str], None] | None = None
        self._opening, self._quiet = "", False

    def _sound(self, out: Any) -> Any:
        """The page's player. After a tap on ALICE's face the rest of that answer isn't played."""
        out, self._quiet = super()._sound(out), False
        play = out.put
        out.put = lambda pcm: None if self._quiet else play(pcm)
        return out

    def _flush_log(self, state: dict[str, Any], ui: Any) -> None:
        """The end of a turn: its words go to the call's screen."""
        heard, said = "".join(state["heard"]).strip(), "".join(state["said"]).strip()
        if self._opening and heard.startswith(self._opening):
            heard = heard[len(self._opening):].strip()
        self._opening, self._quiet = "", False
        super()._flush_log(state, ui)
        if heard and self.on_heard is not None:
            self.on_heard(heard)
        if said and self.on_said is not None:
            self.on_said(said)

    def converse(self, first_text: str, frames: Any, stop: Any, **kw: Any) -> None:
        self._opening = first_text.strip()  # call.py's note to the model, not something the user said
        super().converse(first_text, frames, stop, **kw)

    def inject(self, text: str) -> bool:
        """Something typed during the call. False while nobody listens yet."""
        ws = self._ws
        if ws is None or not text.strip():
            return False
        try:
            ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": text}]}], "turnComplete": True}}))
            self._turn["user"] = text
            return True
        except Exception:  # noqa: BLE001 - the connection just closed: call.py says so
            return False

    def interrupt(self) -> None:
        """Quiet now, until the next answer. The service stops by itself once the user speaks."""
        out = self._out
        if out is not None:
            self._quiet = True
            out.clear()
