"""ALICE's own pointer as somebody who talks to you: her words beside it, and what she draws.

Whoever has something for the user to read calls `say` with the whole text so far, as often as it grows; the pointer comes to
the user's own if it isn't on the screen, and the words stand beside it for as long as they take to read. `heard` shows that
she heard the user and is thinking. `wipe` takes the words and every drawing off the screen at once: "sil", "dur", the Stop
button and Esc twice all end here.

None of these ever waits. The HUD may have to be opened first (alice/hud/ondemand.py), so everything goes through one thread
of its own, and of the words that came meanwhile only the newest are sent.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable

from alice.hud import client
from alice.hud.follow import Follower
from alice.hud.model import read_seconds
from alice.hud.ondemand import SLOW

SAY_ID = "say"
MOST = 1200  # characters; the whole answer is in the bar
SUM = 280  # characters of an answer that was written, not said: its beginning, as a longer one is read in the bar
STREAM_TTL = 20.0  # s: words that stop coming and are never finished go away after this
HEARD_TTL = 12.0  # s: the longest she is seen thinking
ONE_BUBBLE = 150  # characters: what she says over several steps goes on in one bubble as long as it is short enough to be seen at once
OPEN_AGAIN = 30.0  # s: a HUD that could not open is not tried at every word

_MARKUP = re.compile(r"[*_`#]+")
_WIPE = re.compile(
    r"(alice )?((tamam|ok|okay|hadi|şimdi) )?("
    r"((şu |bu )?(çizim\w*|çizdiklerin\w*|çizgi\w*|işaret\w*|ok(u|ları)|daire\w*|not(u|ları)|ekran[ıi]|hepsini|bunlar[ıi]|bunu|onlar[ıi]) )?"
    r"(sil|temizle|kaldır|sil(er|ebilir) misin|temizle(r|yebilir) misin|kaldır(ır|abilir) mısın)( hepsini)?|"
    r"(clear|erase|remove|delete|wipe)( (it|them|that|this|all|everything|(all )?(of )?(the |your |these |those )?"
    r"(drawings?|marks?|notes?|arrows?|circles?|lines?|annotations?|screen)))?"
    r")( (artık|lütfen|please|now|alice))*", re.I)


def wipe_words(text: str) -> bool:
    """"Sil", "çizimleri temizle", "clear the marks": the whole of what was said. Only asked while something is drawn."""
    low = (text or "").replace("İ", "i").replace("I", "ı" if re.search(r"[çğışöüÇĞŞÖÜ]", text or "") else "i").lower()
    return bool(_WIPE.fullmatch(" ".join(re.findall(r"\w+", low))))


def _setting(cfg: Any) -> dict[str, Any]:
    hud = (getattr(cfg, "data", None) or {}).get("hud", {})
    return hud if isinstance(hud, dict) else {}


MODE_TINTS = {"guide": "aqua", "dry_run": "yellow", "background": "violet"}  # ALICE Live's; Drive is blue


def tint_of(ctx: Any) -> str:
    """The colour of the mode she works in, so her pointer and the bar are one."""
    from alice.modes.policy import current_mode

    try:
        return MODE_TINTS.get(current_mode(ctx), "blue")
    except Exception:  # noqa: BLE001 - no mode: the usual one
        return "blue"


class Companion:
    def __init__(self, send: Callable[[dict[str, Any]], Any] = lambda msg: client.send(msg), ensure: Callable[[Any], str] | None = None,
                 clock: Callable[[], float] = time.monotonic, thread: bool = True, follower: Follower | None = None):
        self._send, self._ensure, self.clock = send, ensure or _open, clock
        self.follower = follower or Follower(self._send)
        self._threaded = thread
        self._wake = threading.Condition()
        self._next: tuple[Any, dict[str, Any] | None] | None = None  # what goes out next; None in it: only open the HUD
        self._running = False
        self._turn = 0
        self._began = 0.0
        self._open = False  # an answer is being said
        self._shut_until = 0.0
        self._said = ""  # the last whole answer
        self._lead, self._until = "", 0.0  # what stands in the bubble from the steps before, and until when it is read
        self._look: dict[str, Any] = {}
        self._hooked = False
        self._words = False  # something of hers may be beside the pointer

    # -------------------------------------------------------------- her words
    @staticmethod
    def on(cfg: Any) -> bool:
        return _setting(cfg).get("pointer_text", True) is not False

    def warm(self, cfg: Any) -> None:
        """The user is about to talk to her: have the HUD open by the time there is something to show."""
        if self.on(cfg) or _setting(cfg).get("start_for_guide", True) is not False:
            self._later(cfg, None)

    def say(self, cfg: Any, text: str, final: bool = False, tint: str = "blue") -> None:
        """The answer so far; `final`: this is all of it, up to the next step. What she says after that step goes on behind it: each
        step wiped the words of the one before, after a second or two, in the middle of a sentence."""
        from alice.voice import endings

        text = " ".join(_MARKUP.sub("", text or "").split())
        if not text or not self.on(cfg):
            return
        now = self.clock()
        if not self._open:
            self._began, self._open = now, True
            if not self._lead or now >= self._until or len(self._lead) + len(text) > ONE_BUBBLE:
                self._turn, self._lead = self._turn + 1, ""
        if len(text) > MOST:
            text = text[:MOST].rsplit(" ", 1)[0] + "…"
        whole = endings.joined(self._lead + " ", text) if self._lead else text
        self._look = {"tint": tint}
        ttl = STREAM_TTL
        if final:
            self._open, self._said = False, text
            # some of it has been read while it came, after what stood there before
            self._until = max(now + 2.0, max(self._began, self._until if self._lead else 0.0) + read_seconds(text))
            self._lead, ttl = whole, self._until - now
        self._show(cfg, {"text": whole, "state": "say", "ttl": ttl, "tint": tint})

    def answered(self, cfg: Any, text: str, tint: str = "blue") -> None:
        """The answer a request in the bar ended with, whoever gave it. The live model's own is beside the pointer already."""
        text = " ".join(_MARKUP.sub("", text or "").split())
        if not text or text == self._said or (self._said and text.startswith(self._said.rstrip("…"))):
            return
        if len(text) > SUM:
            end = max(text.rfind(mark, 0, SUM) for mark in (". ", "! ", "? "))
            text = text[:end + 1] if end > SUM // 3 else text[:SUM].rsplit(" ", 1)[0] + "…"
        self._open, self._lead = False, ""
        self.say(cfg, text, final=True, tint=tint)

    def heard(self, cfg: Any, tint: str = "blue") -> None:
        """The user said something, and the answer is on its way."""
        if self.on(cfg):
            self._open, self._said, self._lead = False, "", ""
            self._turn += 1
            self._show(cfg, {"text": "", "state": "heard", "ttl": HEARD_TTL, "tint": tint})

    def _show(self, cfg: Any, fields: dict[str, Any]) -> None:
        from alice.hud import ondemand

        self.hook()
        self._words = True
        self._later(cfg, {"kind": "say", "id": SAY_ID, "turn": self._turn, **ondemand.guide_label(cfg), **fields})

    def step(self, cfg: Any) -> None:
        """A step without words, or words that are taken back: what she said before it stays for as long as it takes to read."""
        left, self._open = self._until - self.clock(), False
        if self._lead and left > 0.2 and self._words:
            self._show(cfg, {"text": self._lead, "state": "say", "ttl": left, **self._look})
        else:
            self.quiet()

    def quiet(self) -> None:
        """Her words go; the drawings stay."""
        self._open, self._lead = False, ""
        with self._wake:
            if self._next is not None and self._next[1] is not None:
                self._next = None
        if self._words:
            self._words = False
            self._send({"kind": "clear", "id": SAY_ID})

    # -------------------------------------------------------------- everything of hers
    def hook(self) -> None:
        """Esc twice takes everything of hers off the screen too."""
        if self._hooked:
            return
        self._hooked = True
        try:
            from alice.safety.killswitch import global_kill_switch

            global_kill_switch.register_callback(self.wipe)
        except Exception:  # noqa: BLE001 - no kill switch here: the time and `wipe` still end them
            pass

    @property
    def drawn(self) -> bool:
        return self.follower.any

    def wipe(self) -> None:
        """Nothing of hers is on the screen any more."""
        from alice.hud.guide_overlay import PREFIX

        self.quiet()
        self._send({"kind": "clear", "prefix": PREFIX})
        self.follower.forget()

    # -------------------------------------------------------------- the thread
    def _later(self, cfg: Any, msg: dict[str, Any] | None) -> None:
        if not self._threaded:
            self._go(cfg, msg)
            return
        with self._wake:
            if msg is None and self._next is not None:
                return
            self._next = (cfg, msg)
            if not self._running:
                self._running = True
                threading.Thread(target=self._run, daemon=True, name="alice-pointer").start()
            self._wake.notify()

    def _run(self) -> None:
        while True:
            with self._wake:
                while self._next is None:
                    if not self._wake.wait(30) and self._next is None:
                        self._running = False
                        return
                (cfg, msg), self._next = self._next, None
            try:
                self._go(cfg, msg)
            except Exception:  # noqa: BLE001 - a picture that could not be shown
                pass
            time.sleep(0.03)  # words come in small pieces: at most thirty pictures a second

    def _go(self, cfg: Any, msg: dict[str, Any] | None, tries: int = 1) -> None:
        now = self.clock()
        if now < self._shut_until:
            return
        why = self._ensure(cfg)
        if why == SLOW and self._threaded and tries < 3:  # a computer under load: it is still opening, the words wait for it
            with self._wake:
                newer = self._next
            if newer is None or newer[1] is None:
                self._go(cfg, msg, tries + 1)
            return
        if why:
            self._shut_until = now + OPEN_AGAIN
            return
        if msg is not None and (self._words or not self._threaded):  # not after `quiet`
            self._send(msg)


def _open(cfg: Any) -> str:
    from alice.hud import ondemand

    return ondemand.ensure(cfg)


ALICE = Companion()
