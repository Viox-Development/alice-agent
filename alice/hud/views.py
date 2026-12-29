"""What and how things appear in the HUD: notification cards, written summaries of conversation, target frames before clicking,
frames of items worked on in the browser or shown to the user.

Callers (notifications, voice, computer use, browser) only call these. If the HUD is not active, none of them do
anything or wait.
"""

from __future__ import annotations

import re
import time
from typing import Any

from alice.hud import client
from alice.i18n import _

CARD_TTL = {"critical": 12.0, "warn": 9.0, "info": 7.0}
_LIST = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.+)$")


def notification(n) -> bool:
    """ALICE's card instead of Windows balloon. Flight announcements already come via voice and arrow: no card opened."""
    if not client.active or n.kind == "flight" or n.topic == "flight":
        return False
    sev = n.severity if n.severity in CARD_TTL else "info"
    body = " ".join((n.body or "").split())
    return client.show("card", title=n.title[:60], text=body[:240], severity=sev, ttl=CARD_TTL[sev],
                       id=f"note:{n.title[:40]}")


def summarize(text: str, limit: int = 260) -> str | None:
    """Short written version of the voice response shown in the corner; short one-sentence answers don't need a card (None).
    List items and numbers are preserved: voice response does not read long lists, it shows them."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    items = [m.group(1) for ln in lines if (m := _LIST.match(ln))]
    if len(items) >= 2:
        out = " · ".join(items)
    else:
        flat = " ".join(lines)
        sentences = [x for x in re.split(r"(?<=[.!?])\s+", flat) if x]
        if len(flat) < 120 and len(sentences) <= 1 and not re.search(r"\d", flat):
            return None
        out = flat
    out = re.sub(r"[*_`#]+", "", out)
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


def speech(text: str) -> bool:
    if not client.active:
        return False
    short = summarize(text)
    if short is None:
        return False
    return client.show("card", title="ALICE", text=short, severity="info", ttl=min(15.0, max(5.0, len(short) / 18)),
                       id="speech")


def _doing(action: str) -> str:
    return {"double_click": _("double-clicking"), "right_click": _("right-clicking"), "drag": _("dragging"),
            "move": _("moving here"), "scroll": _("scrolling"), "type": _("typing")}.get(action) or _("clicking")


def _pointer(x: float, y: float, action: str, label: str, ttl: float = 1.5, tint: str = "blue") -> bool:
    return client.show("cursor", x=round(x), y=round(y), action=action, text=label, severity="info", ttl=ttl,
                       id="computer", tint=tint, name="ALICE")


def click_target(x: float, y: float, action: str = "click", tint: str = "blue") -> bool:
    """During computer use, ALICE's cursor slides to the click target, ring spreads on click (physical pixel); it does
    not wait (see `Aim`). The pointer has ALICE Live's tint and a small tag with her name, so it is never taken for the
    user's own (#1538)."""
    return client.pointing() and _pointer(x, y, action, _doing(action), tint=tint)


def pointer_at(x: float, y: float) -> bool:
    """ALICE's pointer goes along with a drag of her own mouse (alice/modes/own/)."""
    return client.pointing() and _pointer(x, y, "move", _doing("drag"))


def rest(since: float | None, pause: float) -> None:
    """Wait for what is still missing of a preview that has been on the screen since `since` (monotonic); None: nothing
    is shown, so there is nothing to wait for. The kill switch ends the wait, and the input with it."""
    from alice.safety.killswitch import abortable_sleep
    from alice.tools.base import ToolError

    if since is None:
        return
    missing = pause - (time.monotonic() - since)
    if missing > 0 and abortable_sleep(missing, time.sleep, time.monotonic):
        raise ToolError("aborted by the kill switch")


class Aim:
    """ALICE's pointer goes to the target as soon as the target is known, while the checks before the input still run
    (#1597). `settle` waits only for what is missing of the preview. If the input is not sent after all (a check
    refuses it, the user skips it or speaks), the pointer is taken off the screen again.

        with Aim(x, y, "click") as aim:
            checks()
            aim.settle(pause)
            click()
    """

    HOLD = 35.0  # s: the pointer stays while the user reads a question about the step (step_confirm.STEP_SECONDS)

    def __init__(self, x: float, y: float, action: str = "click", on: bool = True) -> None:
        self.x, self.y, self.action = x, y, action
        self.on, self.settled = on, False
        self.at: float | None = None  # when it was first shown

    def __enter__(self) -> "Aim":
        if self.on and client.pointing() and _pointer(self.x, self.y, "move", _doing(self.action), self.HOLD):
            self.at = time.monotonic()
        return self

    def settle(self, pause: float) -> None:
        """Right before the input: the rest of the preview, then the ring that spreads at the click."""
        rest(self.at if client.active else None, pause)  # a HUD that is only there for the pointer delays nothing
        self.settled = True
        if self.at is not None:
            click_target(self.x, self.y, self.action)

    def __exit__(self, kind: Any, *_exc: Any) -> None:
        if self.at is not None and (kind is not None or not self.settled):
            client.clear("computer")


TASK_TTL = 45.0  # sec: screen task refreshes on each step; if task hangs and dies, status clears automatically


def task_step(step: int) -> bool:
    """Status in Island while screen task is running: model thinks 5-15s between steps, don't leave HUD empty."""
    if not client.active:
        return False
    text = _("Screen task · step {n}", n=step) if step else _("Screen task · starting")
    return client.show("label", text=text, icon="cursor", severity="info", ttl=TASK_TTL, id="task")


def task_end() -> bool:
    return client.clear("task") if client.active else False


# Labels are English keys, shown in the interface language.
VOICE = {"listen": ("I'm listening", "wave"), "think": ("I'm thinking", "sparkle"), "speak": ("I'm speaking", "wave"),
         "work": ("I'm working", "sparkle")}
VOICE_TTL, VOICE_REFRESH = 30.0, 20.0  # fades out automatically if stuck; refreshed on long listening
_voice: dict = {"state": None, "detail": "", "at": 0.0}


def voice_state(state: str | None, detail: str = "") -> bool:
    """State of ALICE's voice session in Island: listening (wave + blue glow), thinking, speaking, doing work.
    Does not resend if the same state comes again (can be called every loop)."""
    if not client.active:
        return False
    now = time.monotonic()
    if state == _voice["state"] and detail == _voice["detail"] and (state is None or now - _voice["at"] < VOICE_REFRESH):
        return False
    _voice.update(state=state, detail=detail, at=now)
    if state not in VOICE:
        return client.clear("voice")
    text, icon = VOICE[state]
    text = _(text)
    return client.show("label", text=f"{text} · {detail}" if detail else text, icon=icon, severity="info",
                       ttl=VOICE_TTL, id="voice")


MUSIC_TTL = 5.0


def now_playing(n: dict) -> bool:
    """When track changes, short song · artist in Island for a short time (invisible when in-game due to game info)."""
    if not client.active or not n.get("title"):
        return False
    text = f"{n['title'][:40]} · {n['artist'][:30]}" if n.get("artist") else n["title"][:60]
    return client.show("label", text=text, icon="music", severity="info", ttl=MUSIC_TTL, id="music")


def game_context(in_game: bool) -> bool:
    """When in-game, HUD shows only threats and warnings (setting: [hud] mode)."""
    return client.send({"kind": "context", "game": bool(in_game)}) if client.active else False


def system_gauge(name: str, value: float, limit: float, unit: str, warn: float | None = None,
                 ttl: float = 25.0) -> bool:
    """Computer value approaching critical limit shown as small corner bar: "GPU 89°C". Sends nothing below limit (default
    90%); stops sending when value normalizes and bar disappears automatically with short ttl.
    Same name always goes with same ID: HUD doesn't open new bar every turn, updates existing one."""
    if not client.active or limit <= 0:
        return False
    warn = 0.9 * limit if warn is None else warn
    if value < warn:
        return False
    sev = "critical" if value >= limit else "warn"
    text = f"{name} %{value:.0f}" if unit == "%" else f"{name} {value:.0f}{unit}"
    return client.show("progress", value=round(min(1.0, value / limit), 3), text=text, severity=sev, ttl=ttl,
                       id=f"sys:{name}")


PAGE_LONG = 3000  # characters of page text: a shorter page is read at a glance, so it gets no summary card
PAGE_CARD_TTL = 12.0  # sec: the summary card stays while ALICE answers about the page
PAGE_SUMMARY = 240  # characters: about 2-4 lines on the card
_SENTENCE_END = re.compile(r"[.!?…:]$")


def page_lead(text: str, limit: int = PAGE_SUMMARY) -> str:
    """The opening of a page's article text: menus, buttons and headings are short lines without a full stop, so only
    lines that read as sentences are kept."""
    out = ""
    for line in (text or "").splitlines():
        line = " ".join(line.split())
        if len(line) < 60 or " " not in line or not _SENTENCE_END.search(line):
            continue
        out = f"{out} {line}".strip()
        if len(out) >= limit:
            break
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


def page_summary(title: str, text: str, summary: str = "") -> bool:
    """A long page ALICE read for the user: a small card at the side with its title and a 2-4 line summary. The summary
    is one already written (the page's own description); without one, the opening sentences of the page. No model call.
    Short pages get no card. An info card: in game mode (games, flights) the HUD itself keeps it hidden."""
    if not client.active or len(" ".join((text or "").split())) < PAGE_LONG:
        return False
    short = " ".join((summary or "").split())
    if len(short) < 40:  # a one-word description says nothing
        short = page_lead(text)
    if not short:
        return False
    if len(short) > PAGE_SUMMARY:
        short = short[: PAGE_SUMMARY - 1].rstrip() + "…"
    head = " ".join((title or "").split()) or "ALICE"
    ok = client.show("card", title=head[:60], text=short, severity="info", ttl=PAGE_CARD_TTL, id="page")
    if ok:
        _page_card.update(title=head[:60], at=time.monotonic())
    return ok


_page_card: dict[str, object] = {}  # the last page card: its title and when it went up, until ALICE's answer replaces it


def page_answer(text: str, since: float) -> bool:
    """ALICE's own answer about the page it read in this turn (`since`: when the turn started, time.monotonic()) takes
    the place of the page's description on the card: the summary the model already wrote, with no extra model call.
    No page card in this turn, or a one-line answer, leaves the card as it is."""
    card = dict(_page_card)
    if not card or float(card.get("at", 0.0)) < since or not client.active:
        return False
    _page_card.clear()
    short = re.sub(r"[*_`#]+", "", " ".join((text or "").split()))
    if len(short) < 40:
        return False
    if len(short) > PAGE_SUMMARY:
        short = short[: PAGE_SUMMARY - 1].rstrip() + "…"
    return client.show("card", title=card["title"], text=short, severity="info", ttl=PAGE_CARD_TTL, id="page")


PAGE_TTL = 1.5  # sec: frame of clicked/typed element in browser
SHOW_TTL = 6.0  # sec: element shown to user (browser action=highlight) stays longer


def page_target(x: float, y: float, w: float, h: float, label: str = "", ttl: float = PAGE_TTL) -> bool:
    """Frame an element on the page on screen (physical screen pixel, x/y top-left corner)."""
    if not client.active or w < 2 or h < 2:
        return False
    return client.show("box", x=x, y=y, w=w, h=h, text=label[:40], severity="info", ttl=ttl, id="browser")


PILL_ID = "confirm"


def confirm_pill(summary: str, seconds_left: float, target: dict | None = None) -> bool:
    """The safety gate's confirmation pill (#1379): what ALICE is about to do and the countdown, with the target
    framed. The HUD lets clicks through, so Cancel and Now are on ALICE's own confirmation card; when the countdown
    runs out the action is cancelled. Sent again every second with the same id: the HUD updates the one pill."""
    if not client.active:
        return False
    left = max(0, round(seconds_left))
    from alice.tools import screens

    # on the monitor she works on: without a place it went to the main one, away from what it is about
    live_frame("orange", max(1.5, seconds_left + 1.0), **({"on": there} if (there := screens.place()) else {}))  # a question waits for the user: ALICE Live's orange (#1538)
    ok = client.show("card", title=_("Confirm: {action}", action=" ".join((summary or "").split())[:80]),
                     text=_("Cancels in {n} s unless you press Now in ALICE", n=left), severity="warn",
                     ttl=max(1.5, seconds_left + 1.0), id=PILL_ID)
    t = target or {}
    if all(k in t for k in ("x", "y", "w", "h")):
        page_target(float(t["x"]), float(t["y"]), float(t["w"]), float(t["h"]), _("about to act here"),
                    ttl=max(1.5, seconds_left + 1.0))
    return ok


def confirm_pill_clear() -> bool:
    if not client.active:
        return False
    client.clear("browser")  # the box round what it was about, and the orange light: they stayed up to 11 s after the answer
    client.clear(FRAME_ID)
    return client.clear(PILL_ID)


# ALICE Live (#1538): a soft light of the mode's tint round the screen's edge while ALICE works on it. Drive blue while
# she uses the mouse and keyboard, green while the user has taken them back, orange while a question waits.
FRAME_ID = "live-frame"


def live_frame(tint: str, ttl: float = 6.0, on: tuple[int, int, int, int] | None = None) -> bool:
    """Show (or recolour) the frame; it fades by itself `ttl` seconds after the last call, so a stopped job leaves
    nothing on the screen. on: the monitor (left, top, width, height) she works on; None: the main one."""
    if not client.pointing():
        return False
    area = dict(zip("xywh", on)) if on is not None else {}
    return client.show("frame", tint=tint, severity="info", ttl=ttl, id=FRAME_ID, **area)


def live_frame_clear() -> bool:
    return client.clear(FRAME_ID) if client.pointing() else False
