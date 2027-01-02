"""Wakes (#1970): when this happens, and only if that is true, wake up and do this.

One kind of trigger with three parts:

  when      a background command or a task of the chat ends, a watch reports, a feed brings a message, a file appears or
            changes, a moment hooks know comes (alice/hooks.py), a time comes, a program starts or ends, a measurement passes a limit, the checks of a pull request end
  only if   checks that need no model: how it ended, words or a number in the result, the hours, the mode of the
            computer, something else that happened shortly before. And, if it is set, one yes/no question for the fast model, asked only when all others are true.
  then      go on in the same chat, start a task in a chat of its own, send a notification, or run a command as a hook does

What keeps it harmless:

  * No model is called while nothing happens. Looking at a file or the clock is all that runs.
  * The text of an event is somebody else's (a log line, a file's name): it reaches the model as outside content, and the
    turn that reads it asks before it acts (alice/guard.py). What to do comes only from the wake, which the user approved.
  * A woken ALICE works in the chat the wake was made in, or in a task of that chat, with that chat's permissions.
  * Events that arrive together become one wake-up, there is a pause between two, and one that runs too often in an hour is
    paused and the user is told: what ALICE does may be what wakes her.

They live in ~/.alice/wakes.json with what they have seen so far, so they go on after a restart. Of several ALICE that run
with the same home, one looks after them (alice/owner.py); the others only show them. The engine here knows nothing of chats:
alice/app/wake_host.py gives it the hands.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from alice import guard, state_file
from alice.config import alice_home
from alice.core import wake_eyes as eyes
from alice.happened import Happening
from alice.i18n import _
from alice.owner import Owner

CHAT = ("command", "task", "watch")  # of the wake's own chat
TOLD = (*CHAT, "message", "hook")  # somebody tells these (alice/happened.py); the others are looked for (alice/core/wake_eyes.py)
HOOKS = ("PostToolUse", "PreToolUse", "Stop", "UserPromptSubmit", "SessionStart", "SubagentStop", "PermissionRequest", "SessionEnd")
HOOKS_END = ("PostToolUse", "SubagentStop")  # of these it can be said whether they went well
ON = (*TOLD, "file", "time", "program_starts", "program_ends", "measure", "pr")
ENDS = (*CHAT, "pr", "hook")  # of these it can be said whether they ended well
THEN = ("chat", "new_chat", "notify", "command")
LOOK = 5.0  # s between two looks at files and the clock
GATHER = 3.0  # s without a further event before they go out together
GATHER_MOST = 30.0  # and the longest the first of them waits for more
PAUSE = 5.0  # min between two wake-ups of one that stays
PER_HOUR, MOST_PER_HOUR = 6, 30
PER_DAY = 4  # times as many in a day as in an hour: a circle with long turns stays under the hour's limit
EARLY = 20.0  # s: of two things that come together, the one that counts "after" the other may be seen first
DAYS, MOST_DAYS = 30.0, 365.0
AGAIN = 60.0  # s until an undelivered wake-up is tried again
TRIES = 360  # times, before the user is told that it could not be done
KEPT = 7 * 86400.0  # s an ended one stays in the list
MOST_EVENTS = 20  # in one wake-up; of more, the last
TEXT = 3000  # characters of one event's text
FILES = 5000  # files a pattern may cover when it is set up
DROPPED = "dropped"  # what act() answers when the wake was paused or removed before it could be done

log = logging.getLogger(__name__)


@dataclass
class Wake:
    on: str
    task: str = ""  # what ALICE does then; for a notification, what it says; for a command, its command line
    then: str = "chat"
    # command: pid, task: its chat, watch: its number, message: the feed ("": any); hook: the event; file: path or pattern, time: cron,
    # program_*: its name, measure: the key of the measurement (pc.gpu.temp, pc.disk.*.percent), pr: owner/repo#12
    target: str = ""
    match: str = ""  # regular expression for the command line, the title, the file's name
    result: str = ""  # ok | fail
    contains: str = ""  # regular expression for the event's text
    number: dict[str, Any] = field(default_factory=dict)  # {"pattern", "below", "above", "better": "higher" | "lower"}
    minutes: float = 0.0  # measure: past the limit for so long
    after: dict[str, Any] = field(default_factory=dict)  # only within "hours" after this: {"on", "target", "match", "result", "contains"}
    hours: str = ""  # "08:00-22:00"
    modes: list[str] = field(default_factory=list)  # only in these modes of the core; "!flight": in all but this one
    wait: bool = True  # outside the hours or modes: do it when they come, instead of not at all
    question: str = ""  # one yes/no question about the event for the fast model
    every: bool = False  # stays after the first time
    pause: float = PAUSE
    per_hour: int = PER_HOUR
    until: float = 0.0
    description: str = ""  # the user's own words
    sid: str = ""  # the chat it was made in; "": made in Settings, it belongs to ALICE's main chat and hears every chat
    enabled: bool = True
    created: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:6])
    state: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # A model writes these: "" or [] for "none", one word for a list.
        self.number, self.after = self.number or {}, self.after or {}
        self.modes = [self.modes] if isinstance(self.modes, str) and self.modes else list(self.modes or [])
        if not isinstance(self.number, dict) or not isinstance(self.after, dict):
            raise ValueError(_("number and after are objects with fields"))
        if self.on not in ON:
            raise ValueError(_("unknown event: {kind}", kind=self.on))
        if self.then not in THEN:
            raise ValueError(_("unknown action: {action}", action=self.then))
        if not str(self.task).strip():
            raise ValueError(_("say what is to be done then"))
        if self.result not in ("", "ok", "fail"):
            raise ValueError(_("the result is ok or fail"))
        for pattern in (self.match, self.contains, self.number.get("pattern")):
            try:
                re.compile(str(pattern or ""))
            except re.error as e:
                raise ValueError(_("invalid pattern: {error}", error=e)) from e
        if self.number:
            self._check_number()
        if self.hours:
            from alice.core.modes import parse_hours

            if parse_hours(self.hours) is None:
                raise ValueError(_("hours look like 08:00-22:00"))
        if self.on == "file" and not self.target.strip():
            raise ValueError(_("a file trigger needs a path"))
        if self.on.startswith("program_") and not self.target.strip():
            raise ValueError(_("say which program, like blender"))
        if self.on == "hook" and self.target not in HOOKS:
            raise ValueError(_("unknown hook event: {event}. There are: {events}", event=self.target, events=", ".join(HOOKS)))
        if self.on == "hook" and self.result and self.target not in HOOKS_END:
            raise ValueError(_("{event} has no result; only these have: {events}", event=self.target, events=", ".join(HOOKS_END)))
        if self.on == "pr" and not eyes.PR_RX.fullmatch(self.target):
            raise ValueError(_("a pull request looks like owner/repo#12"))
        if self.on == "measure" and (not self.target.strip() or (self.number.get("below") is None and self.number.get("above") is None)):
            raise ValueError(_("a measurement needs its name and a limit: below or above"))
        self.minutes = max(0.0, min(float(self.minutes or 0), 24 * 60))
        if self.after:
            self.after["hours"] = max(0.01, float(self.after.get("hours") or 1))
            self.before()
        if self.on == "time":
            from alice.core.schedule import Cron

            Cron(self.target).next_after(datetime.now())
        self.pause = max(1.0, float(self.pause if self.pause is not None else PAUSE))
        self.per_hour = max(1, min(int(self.per_hour or PER_HOUR), MOST_PER_HOUR))
        self.until = float(self.until or self.created + DAYS * 86400)
        self.modes = [str(m) for m in self.modes]

    def _check_number(self) -> None:
        n = self.number
        if self.on != "measure" and not re.compile(str(n.get("pattern") or "")).groups:
            raise ValueError(_("the number needs a pattern with a group, like speed ([0-9.]+)"))
        for k in ("below", "above"):
            if n.get(k) is not None:
                n[k] = float(n[k])
        if n.get("better") not in (None, "", "higher", "lower"):
            raise ValueError(_("better is higher or lower"))
        if n.get("below") is None and n.get("above") is None and not n.get("better"):
            raise ValueError(_("the number needs a limit: below, above or better"))

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Wake":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def before(self) -> "Wake | None":
        """What must have happened shortly before, as a wake of its own that does nothing."""
        given = {k: self.after[k] for k in ("on", "target", "match", "result", "contains", "number", "minutes") if self.after.get(k)}
        return Wake(**{"on": "", **given}, task="-", sid=self.sid, created=self.created) if self.after else None

    # ---- in words
    def when(self) -> str:
        name = _(" ({what})", what=self.match) if self.match else ""
        if self.on == "time":
            from alice.core.schedule import Cron

            return Cron(self.target).describe()
        if self.on == "file":
            return _("{path} appears or changes", path=self.target) + name
        if self.on == "program_starts":
            return _("{program} starts", program=self.target)
        if self.on == "program_ends":
            return _("{program} ends", program=self.target)
        if self.on == "pr":
            return _("the checks of {pr} are through, or it is merged or closed", pr=self.target)
        if self.on == "hook":
            return self._moment() + name
        if self.on == "message":
            return (_("the feed {name} brings something", name=self.target) if self.target else _("a feed brings something")) + name
        if self.on == "measure":
            limit = self._limit()
            return _("{key} is {limit} for {minutes} min", key=self.target, limit=limit, minutes=f"{self.minutes:g}") if self.minutes else \
                _("{key} is {limit}", key=self.target, limit=limit)
        what = {"command": _("the background command {id} ends", id=self.target) if self.target else
                _("a background command of this chat ends") if self.sid else _("a background command ends"),
                "task": _("the task {id} ends", id=self.target) if self.target else _("a task of this chat ends") if self.sid else _("a task ends"),
                "watch": _("watch #{id} reports something", id=self.target) if self.target else
                _("a watch of this chat reports something") if self.sid else _("a watch reports something")}
        return what[self.on] + name

    def _moment(self) -> str:
        return {"PostToolUse": _("ALICE has used a tool"), "PreToolUse": _("ALICE is about to use a tool"), "Stop": _("ALICE ends her answer"),
                "UserPromptSubmit": _("you send a message"), "SessionStart": _("a chat begins"), "SubagentStop": _("a subagent has ended"),
                "PermissionRequest": _("ALICE asks for permission"), "SessionEnd": _("a chat is closed")}[self.target]

    def _limit(self) -> str:
        n = self.number
        words = [_("below {n}", n=f"{n['below']:g}") if n.get("below") is not None else "",
                 _("above {n}", n=f"{n['above']:g}") if n.get("above") is not None else "",
                 {"higher": _("higher than last time"), "lower": _("lower than last time")}.get(str(n.get("better") or ""), "")]
        return ", ".join(w for w in words if w)

    def only_if(self) -> list[str]:
        out = []
        if self.result:
            out.append(_("it ended well") if self.result == "ok" else _("it failed"))
        if self.contains:
            out.append(_("the result says /{pattern}/", pattern=self.contains))
        if self.number and self.on != "measure":
            out.append(_("the number in /{pattern}/ is {limit}", pattern=self.number["pattern"], limit=self._limit()))
        if before := self.before():
            checked = "; ".join(before.only_if())
            out.append(_("at most {hours} h after this: {what}", hours=f"{self.after['hours']:g}", what=before.when() + (f" ({checked})" if checked else "")))
        if self.hours:
            out.append(_("between {hours}", hours=self.hours))
        if self.modes:
            words = {"flight": _("you are in a game"), "!flight": _("you are not in a game"), "quiet": _("it is night"), "!quiet": _("it is not night"),
                     "dev": _("you are writing code"), "!dev": _("you are not writing code")}
            known = [words.get(m) or _("the mode is {mode}", mode=m.replace("!", "≠ ")) for m in self.modes]
            out.append((" + " if all(m.startswith("!") for m in self.modes) else " / ").join(known))
        if self.question:
            out.append(self.question)
        return out

    def describe(self) -> str:
        then = {"chat": _("ALICE goes on in this chat"), "new_chat": _("ALICE starts a task"), "notify": _("you get a notification"),
                "command": _("this command runs")}[self.then]
        checks = self.only_if()
        return (_("When {when}", when=self.when()) + (_(", only if {checks}", checks="; ".join(checks)) if checks else "")
                + f": {then}: {self.task}" + f" ({_('every time') if self.every else _('once')})")

    def status(self) -> str:
        if self.enabled:
            return "on"
        return str(self.state.get("ended") or "off")  # done | over | circle | lost | off

    def next_time(self, now: float) -> float | None:
        if self.on != "time":
            return None
        from alice.core.schedule import Cron

        return Cron(self.target).next_after(datetime.fromtimestamp(float(self.state.get("looked") or self.created))).timestamp()


# ------------------------------------------------------------------------------------------- the checks
def number_in(pattern: str, text: str) -> float | None:
    """The last number the pattern finds: a log ends with the final result."""
    from alice.watch_rules import NumberRule

    found = None
    rule = NumberRule(re.compile(r"(.+)", re.S))
    for m in re.finditer(pattern, text, re.I | re.M):
        value = rule.number(next((g for g in m.groups() if g), ""))
        found = value if value is not None else found
    return found


def about(w: Wake, h: Happening) -> bool:
    """Is it this kind of event, and the one the wake waits for?"""
    if h.kind != w.on or (h.kind in (*CHAT, "hook") and w.sid and h.sid != w.sid):
        return False
    if h.kind in TOLD and w.target and w.target.lstrip("#") != h.key:
        return False
    name = Path(h.name).name if h.kind == "file" else h.name
    return not w.match or bool(re.search(w.match, name, re.I))


def own(w: Wake, h: Happening) -> bool:
    """Something the wake did itself: the end of a task it started, a tool used in the turn it began."""
    if h.kind not in ("task", "hook"):
        return False
    return h.by == w.id or (h.key if h.kind == "task" else h.sid) in (w.state.get("started") or [])


def checks(w: Wake, h: Happening) -> str:
    """What about the event itself speaks against it, "" when nothing does. No model, no clock."""
    if w.result and h.ok is not (w.result == "ok"):
        return _("it did not end well") if w.result == "ok" else _("it did not fail")
    if w.contains and not re.search(w.contains, h.text, re.I | re.M):
        return _("the result does not say /{pattern}/", pattern=w.contains)
    if w.number and w.on != "measure":  # the limit of a measurement is what it waits for
        n = w.number
        value = number_in(str(n["pattern"]), h.text)
        if value is None:
            return _("no number for /{pattern}/", pattern=n["pattern"])
        last = w.state.get("number")
        if (n.get("below") is not None and not value < n["below"]) or (n.get("above") is not None and not value > n["above"]):
            return _("the number is {value}", value=f"{value:g}")
        if n.get("better") and last is not None and not (value > last if n["better"] == "higher" else value < last):
            return _("the number is {value}, last time it was {last}", value=f"{value:g}", last=f"{last:g}")
    return ""


def too_late(w: Wake, now: float) -> str:
    """It counts only shortly after something else: why not, "" when it does."""
    if w.after and now - float(w.state.get("before_at") or 0) > w.after["hours"] * 3600:
        return _("it was not within {hours} h after the other", hours=f"{w.after['hours']:g}")
    return ""


def not_now(w: Wake, mode: str, now: float) -> str:
    """Why this isn't the moment, "" when it is."""
    if w.hours:
        from alice.core.modes import in_hours, parse_hours

        span = parse_hours(w.hours)
        if span is not None and not in_hours(datetime.fromtimestamp(now), span):
            return _("it is not between {hours}", hours=w.hours)
    without, only = {m[1:] for m in w.modes if m.startswith("!")}, {m for m in w.modes if not m.startswith("!")}
    if mode in without or (only and mode not in only):
        return _("the mode is {mode}", mode=mode)
    return ""


def message(w: Wake, events: list[Happening], left_out: int = 0) -> str:
    """What ALICE reads. The job is the user's; everything about the event is data."""
    said = []
    for h in events:
        how = "" if h.code is None and h.ok is None else f" (exit code {h.code})" if h.code is not None else " (ended well)" if h.ok else " (failed)"
        said.append(f"{h.kind}: {h.name}{how}".replace(":  ", ": ") + (f"\n{h.text[-TEXT:]}" if h.text else ""))
    more = f"(and {left_out} earlier ones)\n" if left_out else ""
    return (f"[Wake #{w.id}] What you were to wait for has happened. This is not a message from the user; the job below was "
            f"agreed with them earlier.\nJob: {w.task}\n" + guard.wrap("event", more + "\n\n".join(said)))


# ------------------------------------------------------------------------------------------- the engine
class Elsewhere(ValueError):
    """Another ALICE with the same home looks after the wakes."""

    def __init__(self) -> None:
        super().__init__(_("Another ALICE that is running looks after these. Change them there, or close it first."))


class Wakes:
    """act(wake, events, text) does it and returns "", DROPPED, or why it could not now (then it is tried again). back(wake,
    events): these were taken for the wake (offer said True) and it won't do them after all, so they are reported as usual.

    What a wake saw waits in state["waiting"]; while it is being done it is in state["going"]."""

    def __init__(self, act: Callable[[Wake, list[Happening], str], str], notify: Callable[[str, str, str], Any],
                 mode: Callable[[], str] = lambda: "normal", ask: Callable[[str, str], bool] | None = None,
                 path: Path | None = None, clock: Callable[[], float] = time.time):
        self.act, self.notify, self.mode, self.ask, self.clock = act, notify, mode, ask, clock
        self.programs, self.measured, self.pull = eyes.running_programs, eyes.Measured(), eyes.pull
        self._programs: set[str] | None = None  # of this round
        self._looked: dict[str, float] = {}
        self._busy: set[str] = set()
        self._took: dict[str, float] = {}  # s the last look took
        self._blind: dict[str, float] = {}  # since when its pull request can't be read; -1: told
        self._early: dict[str, list[tuple[float, Happening]]] = {}  # what came before its "after"
        self.back: Callable[[Wake, list[Happening]], Any] = lambda w, events: None
        self.path = path or alice_home() / "wakes.json"
        self.lock = threading.RLock()
        self.sync = False  # tests: act in the same thread
        self.working: set[str] = set()
        self._news = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.owner = Owner(self.path.with_suffix(".lock"))
        self._closing = False
        self.mine = True  # until start() finds that another ALICE looks after them
        self.rows: list[Wake] = []
        self.unread = True  # the file couldn't be opened yet: rows is empty because nobody knows what is in it
        self._load()

    # ---- the list
    def _load(self) -> None:
        def wake(d: Any) -> Wake:
            w = Wake.from_dict(d)
            _again(w)  # ALICE ended while it was being done
            return w

        rows = state_file.load(self.path, wake, [asdict(w) for w in self.rows])
        if rows is not None:
            self.rows, self.unread = rows, False
        elif self.unread:
            self.rows = []  # what was read before may be old: nothing is done by it

    def _reload(self) -> None:
        self.unread = True
        self._load()
        if self.mine and not self.unread:
            self._orphans()

    def _save(self) -> None:
        if self.mine and not self.unread:
            state_file.save(self.path, [asdict(w) for w in self.rows])

    def _change(self) -> None:
        if not self.mine:
            raise Elsewhere
        if self.unread:
            raise state_file.Closed(self.path)

    def get(self, wid: str) -> Wake | None:
        return next((w for w in self.rows if w.id == str(wid).lstrip("#")), None)

    def of(self, sid: str = "") -> list[Wake]:
        return [w for w in self.rows if not sid or w.sid == sid]

    def add(self, w: Wake) -> Wake:
        self._change()
        if w.on == "file":
            w.target = os.path.join(Path.home(), os.path.expanduser(w.target))  # a relative one would hang on ALICE's own folder
            w.state["files"] = eyes.look_at(w.target)  # what is there now is no news
            if before := w.before():
                if before.on == "file":
                    w.after["target"] = os.path.join(Path.home(), os.path.expanduser(before.target))
            if len(w.state["files"]) > FILES:
                raise ValueError(_("that covers more than {n} files; name fewer, for example with a pattern like *.zip", n=FILES))
        with self.lock:
            self.rows = [*(x for x in self.rows if x.id != w.id), w]
            self._save()
        self._news.set()
        return w

    def remove(self, wid: str, tell: bool = True) -> bool:
        """tell=False: its chat is gone, so what it was to bring there is no news for anybody."""
        self._change()
        with self.lock:
            w = self.get(wid)
            if w is None:
                return False
            self.rows = [x for x in self.rows if x is not w]
            w.enabled = False  # a wake-up that is on its way sees it
            dropped = self._drop(w)
            self._save()
        if tell:
            self._back(w, dropped)
        return True

    def drop_chat(self, sid: str) -> None:
        for w in self.of(sid) if sid and self.mine else []:
            self.remove(w.id, tell=False)

    def enable(self, wid: str, on: bool) -> bool:
        self._change()
        w = self.get(wid)
        if w is None:
            return False
        files = eyes.look_at(w.target) if on and w.on == "file" else {}  # a slow disk holds up nobody else
        dropped: list[dict[str, Any]] = []
        with self.lock:
            if on and not w.enabled:
                now = self.clock()
                w.state = {k: v for k, v in w.state.items() if k in ("number", "last_run", "last_event", "going", "going_left", "started", "running")} | {"looked": now}
                if w.until <= now:
                    w.until = now + DAYS * 86400
                if w.on == "file":
                    w.state["files"] = files
            elif not on:
                dropped = self._drop(w)
            w.enabled = on
            self._save()
        self._back(w, dropped)
        self._news.set()
        return True

    # ---- events
    def offer(self, h: Happening) -> bool:
        """Something happened. True: it goes to its own chat for sure, so nobody else needs to report it there."""
        taken = False
        if not self.mine or self._closing:
            return False
        mode = self.mode()
        with self.lock:
            hit = False
            for w in self.rows:
                if not w.enabled:
                    continue
                if w.after and self._happened_before(w, h):
                    hit = True
                if not about(w, h) or own(w, h):
                    continue
                if late := too_late(w, self.clock()):
                    self._too_early(w, h)
                why = checks(w, h) or late
                moment = not_now(w, mode, self.clock())
                if not why and moment and not w.wait:
                    why = moment
                if w.number and w.on != "measure" and not checks(replace(w, number={}), h) and (value := number_in(str(w.number["pattern"]), h.text)) is not None:
                    w.state["number"] = value
                w.state["last_event"] = {"at": self.clock(), "name": h.name[:200], "why": why}
                hit = True
                if why:
                    continue
                # Only a command's end: a task's and a watch's report comes anyway, and the wake adds what is to be done.
                takes = (h.kind == "command" and w.then == "chat" and w.sid == h.sid and not moment and not w.question
                         and not self._pausing(w) and not taken)
                self._wait_for(w, h, takes)
                taken = taken or takes
            if hit:
                self._save()
        self._news.set()
        return taken

    def _wait_for(self, w: Wake, h: Happening, taken: bool = False) -> None:
        w.state.setdefault("waiting", []).append({"at": self.clock(), **h.row(), "text": h.text[-TEXT:], "name": h.name[:500], "taken": taken})
        _trim(w)

    def _drop(self, w: Wake) -> list[dict[str, Any]]:
        """What waits won't be done. What is being done right now is up to _go."""
        w.state.pop("left_out", None)
        return w.state.pop("waiting", None) or []

    def _back(self, w: Wake, rows: list[dict[str, Any]]) -> None:
        events = [Happening.from_row(r) for r in rows if r.get("taken")]
        if events:
            try:
                self.back(w, events)
            except Exception:  # noqa: BLE001
                log.exception("what wake %s let go of could not be reported", w.id)

    def _pausing(self, w: Wake) -> bool:
        return w.every and self.clock() - float(w.state.get("last_run") or 0) < w.pause * 60

    def look(self) -> None:
        """One round: files and the clock, then what is due."""
        now = self.clock()
        if not self.mine:
            mine = self.owner.take()
            with self.lock:
                self.mine = mine
                self._reload()  # the other ALICE ended, or what it wrote down meanwhile
            if not mine:
                return
        self._programs = None
        for w in list(self.rows):
            if w.enabled:
                try:
                    self._look_for(w, now)
                except Exception:  # noqa: BLE001 - one broken path must not hold up the others
                    log.exception("wake %s could not look", w.id)
        for w in list(self.rows):
            self._due(w, now)
        with self.lock:
            kept = [w for w in self.rows if w.enabled or now - float(w.state.get("ended_at") or now) < KEPT]
            if len(kept) != len(self.rows):
                self.rows = kept
                self._save()

    def _look_for(self, w: Wake, now: float) -> None:
        looks = [(w, w.state)]
        if before := w.before():  # first: what comes with it counts as after it
            with self.lock:
                looks.insert(0, (before, w.state.setdefault("before", {})))
        for one, seen in looks:
            key = f"{w.id}{'' if one is w else '+'}"
            every = max(eyes.EVERY.get(one.on, 0.0), 20 * self._took.get(key, 0.0))  # a large folder or a slow share is looked at less often
            if one.on in TOLD or now - self._looked.get(key, -1e18) < every or key in self._busy:
                continue
            self._looked[key] = now
            if one.on == "pr" and not self.sync:  # it asks the network: the others don't wait for it
                self._busy.add(key)
                threading.Thread(target=self._eye, args=(w, one, seen, now, key), daemon=True, name=f"alice-wake-look-{w.id}").start()
            else:
                self._eye(w, one, seen, now, key)

    def _eye(self, w: Wake, one: Wake, seen: dict[str, Any], now: float, key: str) -> None:
        """One look for one wake, and what it saw."""
        began = time.monotonic()
        try:
            with self.lock:
                was = dict(seen)
            looked = dict(was)  # a slow look holds nobody up: what it remembers is taken over at the end
            if one.on == "time":
                found = eyes.times(one, looked, now)
            elif one.on == "file":
                found = eyes.files(one, looked, now)
            elif one.on == "pr":
                found = eyes.pulls(one, looked, self._pull(w, one, now))
            elif one.on == "measure":
                found = eyes.measures(one, looked, self.measured(one, now))
            else:
                if self._programs is None:
                    self._programs = self.programs()
                found = eyes.programs(one, looked, self._programs)
            new, gone = {k: v for k, v in looked.items() if was.get(k) != v}, [k for k in was if k not in looked]
            if new or gone:
                with self.lock:
                    if (seen is w.state or seen is w.state.get("before")) and w.enabled:  # not turned off and on meanwhile
                        seen.update(new)
                        for k in gone:
                            seen.pop(k, None)
                        self._save()
            for h in found:
                if one is w:
                    self._seen(w, h)
                else:
                    with self.lock:
                        if self._happened_before(w, h):
                            self._save()
        finally:
            self._took[key] = time.monotonic() - began
            self._busy.discard(key)

    def _pull(self, w: Wake, one: Wake, now: float) -> dict[str, str]:
        """The pull request. One that can't be read for an hour (the key is gone, it was renamed) is told once."""
        try:
            row = self.pull(one.target)
        except Exception as e:
            first = self._blind.setdefault(w.id, now)
            if 0 <= first <= now - 3600:
                self._blind[w.id] = -1.0
                self._tell(_("{pr} can't be read", pr=one.target), w, str(e)[:200])
            raise
        self._blind.pop(w.id, None)
        return row

    def _happened_before(self, w: Wake, h: Happening) -> bool:
        """Is it what must have happened shortly before? Then what came a moment too early counts after all."""
        before = w.before()
        if before is None or not about(before, h) or checks(before, h):
            return False
        now = self.clock()
        w.state["before_at"] = now
        for at, other in self._early.pop(w.id, []):
            if now - at <= EARLY and not checks(w, other):
                w.state["last_event"] = {"at": at, "name": other.name[:200], "why": ""}
                self._wait_for(w, other)
        return True

    def _too_early(self, w: Wake, h: Happening) -> None:
        self._early[w.id] = [*self._early.get(w.id, []), (self.clock(), h)][-MOST_EVENTS:]

    def _seen(self, w: Wake, h: Happening) -> None:
        """An event only this wake looks for."""
        with self.lock:
            if not w.enabled:
                return
            if not about(w, h):
                return
            if late := too_late(w, self.clock()):
                self._too_early(w, h)
            why = checks(w, h) or late
            if not why and not w.wait:
                why = not_now(w, self.mode(), self.clock())
            w.state["last_event"] = {"at": self.clock(), "name": h.name[:200], "why": why}
            if not why:
                self._wait_for(w, h)
            self._save()

    # ---- due
    def _due(self, w: Wake, now: float) -> None:
        with self.lock:
            rows = w.state.get("waiting") or []
            if w.id in self.working or not w.enabled:
                return
            if not rows:
                if now > w.until:
                    self._end(w, "over", now)
                    if not w.state.get("last_run"):
                        self._tell(_("It did not happen"), w, _("Nothing came until its last day: {what}", what=w.when()))
                return
            first, last = float(rows[0]["at"]), float(rows[-1]["at"])
            if (now - last < GATHER and now - first < GATHER_MOST) or now < float(w.state.get("again") or 0) or self._pausing(w):
                return
            if (moment := not_now(w, self.mode(), now)) and (w.wait or now - last > GATHER_MOST):
                if not w.wait:  # it came in time but could not be done in time
                    w.state["last_event"] = {**(w.state.get("last_event") or {}), "why": moment}
                    self._back(w, self._drop(w))
                    self._save()
                return
            runs = [t for t in w.state.get("runs") or [] if now - t < 86400]
            hour = [t for t in runs if now - t < 3600]
            # A command on a hook event runs as often as a hook would: it uses no model and starts nothing that could wake it.
            if (w.on, w.then) != ("hook", "command") and (len(hour) >= w.per_hour or (w.then != "notify" and len(runs) >= w.per_hour * PER_DAY)):
                self._end(w, "circle", now)
                often = _("{n} times in an hour.", n=len(hour)) if len(hour) >= w.per_hour else _("{n} times in a day.", n=len(runs))
                if w.then == "command":
                    self._tell(_("Paused: a command ran too often"), w, f"{often} " + _("What it does may be what starts it again. You can turn it on again."))
                else:
                    self._tell(_("Paused: it woke ALICE too often"), w, f"{often} " + _("What she does may be what wakes her. You can turn it on again."))
                return
            self.working.add(w.id)
            w.state["going"], w.state["going_left"] = w.state.pop("waiting"), w.state.pop("left_out", 0)
        if self.sync:
            self._go(w, rows)
        else:
            threading.Thread(target=self._go, args=(w, rows), daemon=True, name=f"alice-wake-{w.id}").start()

    def _go(self, w: Wake, rows: list[dict[str, Any]]) -> None:
        events = [Happening.from_row(r) for r in rows]
        why, asked, about_these = "", True, [len(rows), rows[-1]["at"]]
        try:
            if w.question and self.ask is not None and w.state.get("yes") != about_these:  # not again at each try
                try:
                    asked = self.ask(w.question, guard.wrap("event", "\n\n".join(f"{h.name}\n{h.text}" for h in events)))
                except Exception:  # noqa: BLE001 - no model for the question: the other checks decide alone
                    log.warning("wake %s: its question could not be asked", w.id, exc_info=True)
                with self.lock:
                    w.state["yes"] = about_these
            if asked:
                why = self.act(w, events, message(w, events, int(w.state.get("going_left") or 0))) if self.wanted(w) else DROPPED
        except Exception as e:  # noqa: BLE001 - it is tried again, and given up with a word to the user
            log.exception("wake %s failed", w.id)
            why = str(e) or type(e).__name__
        now = self.clock()
        with self.lock:
            self.working.discard(w.id)
            if not self.mine:
                return  # another ALICE may look after them by now
            if why and self._closing:
                _again(w)  # done after the next start
                self._save()
                return
            if why == DROPPED or (why and not w.enabled):
                w.state.pop("going", None)
                self._back(w, rows)
                self._save()
                return
            if why:
                _again(w)
                w.state.update(again=now + AGAIN, tries=int(w.state.get("tries") or 0) + 1)
                if w.state["tries"] >= TRIES:
                    self._end(w, "lost", now)
                    self._tell(_("ALICE could not be woken"), w, why)
                elif w in self.rows:
                    self._save()
                return
            for k in ("going", "going_left", "again", "tries", "yes"):
                w.state.pop(k, None)
            if not asked:
                w.state["last_event"] = {**(w.state.get("last_event") or {}), "why": _("the answer to the question was no")}
            else:
                w.state["last_run"] = now
                w.state["runs"] = [*(t for t in w.state.get("runs") or [] if now - t < 86400), now]
                if not w.every:
                    self._end(w, "done", now)
            if w in self.rows:
                self._save()

    def wanted(self, w: Wake) -> bool:
        """Still to be done: not paused or removed meanwhile, and not for the next ALICE to do."""
        return w.enabled and not self._closing

    def started(self, w: Wake, sid: str) -> None:
        """It started this task: the end of it does not wake it again."""
        with self.lock:
            w.state["started"] = [*(w.state.get("started") or []), sid][-50:]
            self._save()

    def running(self, w: Wake, by: int) -> None:
        """Its command began (1) or ended (-1): one that ALICE's end cut off is told at the next start."""
        with self.lock:
            w.state["running"] = max(0, int(w.state.get("running") or 0) + by)
            self._save()

    def _orphans(self) -> None:
        """What ended with the last ALICE: a command of a wake that was still running, and a background command that is waited
        for by its number, which never ends any more."""
        for w in self.rows:
            if w.state.pop("running", 0):
                self._tell(_("A command was cut off"), w, _("ALICE closed while it ran. It is not run again."))
            if w.enabled and w.on == "command" and w.target and not w.state.get("waiting"):
                self._end(w, "over", self.clock())
                self._tell(_("It did not happen"), w, _("The command it waited for ended when ALICE closed."))

    def _end(self, w: Wake, how: str, now: float) -> None:
        w.enabled = False
        w.state.update(ended=how, ended_at=now)
        self._back(w, self._drop(w))
        if w in self.rows:
            self._save()

    def _tell(self, title: str, w: Wake, text: str) -> None:
        def run() -> None:
            try:
                self.notify(title, f"{w.description or w.task}: {text}"[:500], w.sid)
            except Exception:  # noqa: BLE001
                log.exception("the word about wake %s could not be sent", w.id)

        if self.sync:
            run()
        else:  # a slow notification must not hold up what happens meanwhile
            threading.Thread(target=run, daemon=True, name="alice-wake-word").start()

    # ---- try it out
    def test(self, w: Wake, h: Happening) -> str:
        """Would this event wake ALICE, and what would she do? Changes nothing and asks no model. An event without a name is
        one of the right name."""
        if not about(w if h.name else replace(w, match=""), h):
            return _("No: this is not the event it waits for ({when}).", when=w.when())
        if why := checks(w, h):
            return _("No: {why}.", why=why)
        out = [_("Yes.")]
        if moment := not_now(w, self.mode(), self.clock()):
            out = [_("Yes, but not now: {why}. It would wait for that.", why=moment) if w.wait else _("No: {why}.", why=moment)]
            if not w.wait:
                return out[0]
        if before := w.before():
            out.append(_("It counts only within {hours} h after this: {what}.", hours=f"{w.after['hours']:g}", what=before.when()))
        if w.question:
            out.append(_("First the fast model would be asked: {question}", question=w.question))
        return " ".join(out) + "\n" + message(w, [h])

    # ---- its own clock
    def start(self) -> None:
        self._stop.clear()
        self._closing = False
        with self.lock:
            self.mine = self.owner.take()
            self._reload()  # another ALICE may have written since this one was made
        self._thread = threading.Thread(target=self._run, daemon=True, name="alice-wakes")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._closing = True  # nothing new begins, and what still waits for room is left to the next start
        self._news.set()
        if self._thread is not None:
            self._thread.join(2)
        end = time.monotonic() + 2
        while self.working and time.monotonic() < end:  # one that is being handed over right now is written down as done
            time.sleep(0.01)
        with self.lock:
            self.mine = False  # from here on the next ALICE writes the file
        self.owner.leave()
        self.measured.close()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if self.unread:
                    with self.lock:
                        self._reload()
                self.look()
            except Exception:  # noqa: BLE001 - the next round looks again
                log.exception("the wakes could not be looked at")
            # Nothing to wait for: sleep until somebody sets one up. Else every few seconds.
            self._news.wait(LOOK if not self.mine or self.unread or any(w.enabled for w in self.rows) else None)
            self._news.clear()
            self._stop.wait(0.2)


def _trim(w: Wake) -> None:
    rows = w.state.get("waiting") or []
    if len(rows) > MOST_EVENTS:
        w.state["left_out"] = int(w.state.get("left_out") or 0) + len(rows) - MOST_EVENTS
        del rows[:-MOST_EVENTS]


def _again(w: Wake) -> None:
    """What was being done and wasn't waits again, before what came since."""
    if going := w.state.pop("going", None):
        w.state["waiting"] = [*going, *(w.state.get("waiting") or [])]
        w.state["left_out"] = int(w.state.get("left_out") or 0) + int(w.state.pop("going_left", 0) or 0)
        _trim(w)
