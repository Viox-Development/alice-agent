"""Wakes (#1970): when this happens, and only if that is true, wake up and do this.

One kind of trigger with three parts:

  when      a background command or a task of the chat ends, a watch reports, a file appears or changes, a time comes
  only if   checks that need no model: how it ended, words or a number in the result, the hours, the mode of the
            computer. And, if it is set, one yes/no question for the fast model, asked only when all others are true.
  then      go on in the same chat, start a task in a chat of its own, or send a notification

What keeps it harmless:

  * No model is called while nothing happens. Looking at a file or the clock is all that runs.
  * The text of an event is somebody else's (a log line, a file's name): it reaches the model as outside content, and the
    turn that reads it asks before it acts (alice/guard.py). What to do comes only from the wake, which the user approved.
  * A woken ALICE works in the chat the wake was made in, or in a task of that chat, with that chat's permissions.
  * Events that arrive together become one wake-up, there is a pause between two, and one that runs too often in an hour is
    paused and the user is told: what ALICE does may be what wakes her.

They live in ~/.alice/wakes.json with what they have seen so far, so they go on after a restart. The engine here knows
nothing of chats: alice/app/wake_host.py gives it the hands.
"""

from __future__ import annotations

import glob
import logging
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from alice import guard
from alice.config import alice_home
from alice.happened import Happening
from alice.i18n import _

ON = ("command", "task", "watch", "file", "time")
THEN = ("chat", "new_chat", "notify")
LOOK = 5.0  # s between two looks at files and the clock
GATHER = 3.0  # s without a further event before they go out together
GATHER_MOST = 30.0  # and the longest the first of them waits for more
PAUSE = 5.0  # min between two wake-ups of one that stays
PER_HOUR, MOST_PER_HOUR = 6, 30
DAYS, MOST_DAYS = 30.0, 365.0
AGAIN = 60.0  # s until an undelivered wake-up is tried again
TRIES = 360  # times, before the user is told that it could not be done
KEPT = 7 * 86400.0  # s an ended one stays in the list
MOST_EVENTS = 20  # in one wake-up; of more, the last
TEXT = 3000  # characters of one event's text
FILES = 5000  # files a pattern may cover
UNFINISHED = (".crdownload", ".part", ".partial", ".tmp", ".download")

log = logging.getLogger(__name__)


@dataclass
class Wake:
    on: str
    task: str = ""  # what ALICE does then; for a notification, what it says
    then: str = "chat"
    target: str = ""  # command: pid, task: its chat, watch: its number, file: path or pattern, time: cron; "": any of this chat
    match: str = ""  # regular expression for the command line, the title, the file's name
    result: str = ""  # ok | fail
    contains: str = ""  # regular expression for the event's text
    number: dict[str, Any] = field(default_factory=dict)  # {"pattern", "below", "above", "better": "higher" | "lower"}
    hours: str = ""  # "08:00-22:00"
    modes: list[str] = field(default_factory=list)  # only in these modes of the core; "!flight": in all but this one
    wait: bool = True  # outside the hours or modes: do it when they come, instead of not at all
    question: str = ""  # one yes/no question about the event for the fast model
    every: bool = False  # stays after the first time
    pause: float = PAUSE
    per_hour: int = PER_HOUR
    until: float = 0.0
    description: str = ""  # the user's own words
    sid: str = ""  # the chat it was made in
    enabled: bool = True
    created: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:6])
    state: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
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
        if self.on == "time":
            from alice.core.schedule import Cron

            Cron(self.target).next_after(datetime.now())
        self.pause = max(1.0, float(self.pause if self.pause is not None else PAUSE))
        self.per_hour = max(1, min(int(self.per_hour or PER_HOUR), MOST_PER_HOUR))
        self.until = float(self.until or self.created + DAYS * 86400)
        self.modes = [str(m) for m in self.modes]

    def _check_number(self) -> None:
        n = self.number
        if not re.compile(str(n.get("pattern") or "")).groups:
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

    # ---- in words
    def when(self) -> str:
        name = _(" ({what})", what=self.match) if self.match else ""
        if self.on == "time":
            from alice.core.schedule import Cron

            return Cron(self.target).describe()
        if self.on == "file":
            return _("{path} appears or changes", path=self.target) + name
        what = {"command": _("the background command {id} ends", id=self.target) if self.target else _("a background command of this chat ends"),
                "task": _("the task {id} ends", id=self.target) if self.target else _("a task of this chat ends"),
                "watch": _("watch #{id} reports something", id=self.target) if self.target else _("a watch of this chat reports something")}
        return what[self.on] + name

    def only_if(self) -> list[str]:
        out = []
        if self.result:
            out.append(_("it ended well") if self.result == "ok" else _("it failed"))
        if self.contains:
            out.append(_("the result says /{pattern}/", pattern=self.contains))
        if self.number:
            n = self.number
            words = [_("below {n}", n=f"{n['below']:g}") if n.get("below") is not None else "",
                     _("above {n}", n=f"{n['above']:g}") if n.get("above") is not None else "",
                     {"higher": _("higher than last time"), "lower": _("lower than last time")}.get(str(n.get("better") or ""), "")]
            out.append(_("the number in /{pattern}/ is {limit}", pattern=n["pattern"], limit=", ".join(w for w in words if w)))
        if self.hours:
            out.append(_("between {hours}", hours=self.hours))
        if self.modes:
            out.append(_("mode: {modes}", modes=", ".join(self.modes)))
        if self.question:
            out.append(self.question)
        return out

    def describe(self) -> str:
        then = {"chat": _("ALICE goes on in this chat"), "new_chat": _("ALICE starts a task"), "notify": _("you get a notification")}[self.then]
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
    rule = NumberRule(re.compile(pattern, re.I | re.M))
    for m in rule.rx.finditer(text):
        value = rule.number(m.group(0))
        found = value if value is not None else found
    return found


def about(w: Wake, h: Happening) -> bool:
    """Is it this kind of event, and the one the wake waits for?"""
    if h.kind != w.on or (h.kind in ("command", "task", "watch") and h.sid != w.sid):
        return False
    if h.kind in ("command", "task", "watch") and w.target and w.target.lstrip("#") != h.key:
        return False
    return not w.match or bool(re.search(w.match, h.name, re.I))


def checks(w: Wake, h: Happening) -> str:
    """What about the event itself speaks against it, "" when nothing does. No model, no clock."""
    if w.result and h.ok is not (w.result == "ok"):
        return _("it did not end well") if w.result == "ok" else _("it did not fail")
    if w.contains and not re.search(w.contains, h.text, re.I | re.M):
        return _("the result does not say /{pattern}/", pattern=w.contains)
    if w.number:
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
        said.append(f"{h.kind}: {h.name}{how}" + (f"\n{h.text[-TEXT:]}" if h.text else ""))
    more = f"(and {left_out} earlier ones)\n" if left_out else ""
    return (f"[Wake #{w.id}] What you were to wait for has happened. This is not a message from the user; the job below was "
            f"agreed with them earlier.\nJob: {w.task}\n" + guard.wrap("event", more + "\n\n".join(said)))


# ------------------------------------------------------------------------------------------- the engine
class Wakes:
    """act(wake, events, text) does it and returns "" or why it could not now (then it is tried again)."""

    def __init__(self, act: Callable[[Wake, list[Happening], str], str], notify: Callable[[str, str, str], Any],
                 mode: Callable[[], str] = lambda: "normal", ask: Callable[[str, str], bool] | None = None,
                 path: Path | None = None, clock: Callable[[], float] = time.time):
        self.act, self.notify, self.mode, self.ask, self.clock = act, notify, mode, ask, clock
        self.path = path or alice_home() / "wakes.json"
        self.lock = threading.RLock()
        self.sync = False  # tests: act in the same thread
        self.working: set[str] = set()
        self._news = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.rows: list[Wake] = self._load()

    # ---- the list
    def _load(self) -> list[Wake]:
        from alice.core.schedule import read_json_list

        out = []
        for d in (read_json_list(self.path) if self.path.exists() else None) or []:
            try:
                out.append(Wake.from_dict(d))
            except (TypeError, ValueError, AttributeError, KeyError):
                log.warning("a saved wake can't be read and was left out")
        return out

    def _save(self) -> None:
        from alice.core.schedule import write_json_atomic

        write_json_atomic(self.path, [asdict(w) for w in self.rows])

    def get(self, wid: str) -> Wake | None:
        return next((w for w in self.rows if w.id == str(wid).lstrip("#")), None)

    def of(self, sid: str = "") -> list[Wake]:
        return [w for w in self.rows if not sid or w.sid == sid]

    def add(self, w: Wake) -> Wake:
        with self.lock:
            if w.on == "file":
                w.state["files"] = look_at(w.target)  # what is there now is no news
            self.rows = [*(x for x in self.rows if x.id != w.id), w]
            self._save()
        self._news.set()
        return w

    def remove(self, wid: str) -> bool:
        with self.lock:
            w = self.get(wid)
            if w is None:
                return False
            self.rows = [x for x in self.rows if x is not w]
            w.enabled = False  # a wake-up that is on its way sees it
            self._save()
        return True

    def drop_chat(self, sid: str) -> None:
        for w in self.of(sid) if sid else []:
            self.remove(w.id)

    def enable(self, wid: str, on: bool) -> bool:
        with self.lock:
            w = self.get(wid)
            if w is None:
                return False
            w.enabled = on
            if on:
                now = self.clock()
                w.state = {k: v for k, v in w.state.items() if k in ("number", "last_run", "last_event")} | {"looked": now}
                if w.until <= now:
                    w.until = now + DAYS * 86400
                if w.on == "file":
                    w.state["files"] = look_at(w.target)
            self._save()
        self._news.set()
        return True

    # ---- events
    def offer(self, h: Happening) -> bool:
        """Something happened. True: it goes to its own chat for sure, so nobody else needs to report it there."""
        taken = False
        with self.lock:
            hit = False
            for w in self.rows:
                if not w.enabled or not about(w, h):
                    continue
                why = checks(w, h)
                moment = not_now(w, self.mode(), self.clock())
                if not why and moment and not w.wait:
                    why = moment
                if w.number and (value := number_in(str(w.number["pattern"]), h.text)) is not None:
                    w.state["number"] = value
                w.state["last_event"] = {"at": self.clock(), "name": h.name[:200], "why": why}
                hit = True
                if why:
                    continue
                self._wait_for(w, h)
                taken = taken or (w.then == "chat" and w.sid == h.sid and not moment and not w.question and not self._pausing(w))
            if hit:
                self._save()
        self._news.set()
        return taken

    def _wait_for(self, w: Wake, h: Happening) -> None:
        rows = w.state.setdefault("waiting", [])
        rows.append({"at": self.clock(), **h.row(), "text": h.text[-TEXT:], "name": h.name[:500]})
        if len(rows) > MOST_EVENTS:
            w.state["left_out"] = int(w.state.get("left_out") or 0) + len(rows) - MOST_EVENTS
            del rows[:-MOST_EVENTS]

    def _pausing(self, w: Wake) -> bool:
        return w.every and self.clock() - float(w.state.get("last_run") or 0) < w.pause * 60

    def look(self) -> None:
        """One round: files and the clock, then what is due."""
        now = self.clock()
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
        if w.on == "time":
            due = w.next_time(now)
            if due is not None and due <= now:
                with self.lock:
                    w.state["looked"] = now
                late = now - due > 600
                self._seen(w, Happening("time", datetime.fromtimestamp(due).strftime("%Y-%m-%d %H:%M"),
                                        "It is late: ALICE was not running at that time." if late else ""))
        elif w.on == "file":
            new = look_at(w.target)
            old, settling = w.state.get("files") or {}, w.state.get("settling") or {}
            changed = {p: sig for p, sig in new.items() if old.get(p) != sig}
            ready = [p for p, sig in changed.items() if settling.get(p) == sig]  # the same at two looks: written to the end
            if not changed and not settling and new == old:
                return
            with self.lock:
                w.state["settling"] = {p: sig for p, sig in changed.items() if p not in ready}
                w.state["files"] = {p: new[p] if p in ready or p not in changed else old[p] for p in new if p in old or p in ready}
                self._save()
            for p in ready:
                self._seen(w, Happening("file", p, "changed" if p in old else "new"))

    def _seen(self, w: Wake, h: Happening) -> None:
        """An event only this wake looks for."""
        with self.lock:
            if not w.enabled:
                return
            if w.match and not re.search(w.match, Path(h.name).name if h.kind == "file" else h.name, re.I):
                return
            why = checks(w, h)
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
            if not_now(w, self.mode(), now):
                return
            runs = [t for t in w.state.get("runs") or [] if now - t < 3600]
            if len(runs) >= w.per_hour:
                self._end(w, "circle", now)
                self._tell(_("Paused: it woke ALICE too often"), w,
                           _("{n} times in an hour. What she does may be what wakes her. You can turn it on again.", n=len(runs)))
                return
            self.working.add(w.id)
        if self.sync:
            self._go(w, [dict(r) for r in rows])
        else:
            threading.Thread(target=self._go, args=(w, [dict(r) for r in rows]), daemon=True, name=f"alice-wake-{w.id}").start()

    def _go(self, w: Wake, rows: list[dict[str, Any]]) -> None:
        events = [Happening.from_row(r) for r in rows]
        why, asked = "", True
        try:
            if w.question and self.ask is not None:
                try:
                    asked = self.ask(w.question, guard.wrap("event", "\n\n".join(f"{h.name}\n{h.text}" for h in events)))
                except Exception:  # noqa: BLE001 - no model for the question: the other checks decide alone
                    log.warning("wake %s: its question could not be asked", w.id, exc_info=True)
            if asked and w.enabled:
                why = self.act(w, events, message(w, events, int(w.state.get("left_out") or 0)))
        except Exception as e:  # noqa: BLE001 - it is tried again, and given up with a word to the user
            log.exception("wake %s failed", w.id)
            why = str(e) or type(e).__name__
        now = self.clock()
        with self.lock:
            self.working.discard(w.id)
            if why:
                w.state.update(again=now + AGAIN, tries=int(w.state.get("tries") or 0) + 1)
                if w.state["tries"] >= TRIES:
                    self._end(w, "lost", now)
                    self._tell(_("ALICE could not be woken"), w, why)
                elif w in self.rows:
                    self._save()
                return
            w.state["waiting"] = (w.state.get("waiting") or [])[len(rows):]  # what came meanwhile is the next time
            for k in ("left_out", "again", "tries"):
                w.state.pop(k, None)
            if not asked:
                w.state["last_event"] = {**(w.state.get("last_event") or {}), "why": _("the answer to the question was no")}
            else:
                w.state["last_run"] = now
                w.state["runs"] = [*(t for t in w.state.get("runs") or [] if now - t < 3600), now]
                if not w.every:
                    self._end(w, "done", now)
            if w in self.rows:
                self._save()

    def _end(self, w: Wake, how: str, now: float) -> None:
        w.enabled = False
        w.state.update(ended=how, ended_at=now)
        w.state.pop("waiting", None)
        if w in self.rows:
            self._save()

    def _tell(self, title: str, w: Wake, text: str) -> None:
        try:
            self.notify(title, f"{w.description or w.task}: {text}"[:500], w.sid)
        except Exception:  # noqa: BLE001
            log.exception("the word about wake %s could not be sent", w.id)

    # ---- try it out
    def test(self, w: Wake, h: Happening) -> str:
        """Would this event wake ALICE, and what would she do? Changes nothing and asks no model."""
        if not about(w, h):
            return _("No: this is not the event it waits for ({when}).", when=w.when())
        if why := checks(w, h):
            return _("No: {why}.", why=why)
        out = [_("Yes.")]
        if moment := not_now(w, self.mode(), self.clock()):
            out = [_("Yes, but not now: {why}. It would wait for that.", why=moment) if w.wait else _("No: {why}.", why=moment)]
            if not w.wait:
                return out[0]
        if w.question:
            out.append(_("First the fast model would be asked: {question}", question=w.question))
        return " ".join(out) + "\n" + message(w, [h])

    # ---- its own clock
    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="alice-wakes")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._news.set()
        if self._thread is not None:
            self._thread.join(2)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.look()
            except Exception:  # noqa: BLE001 - the next round looks again
                log.exception("the wakes could not be looked at")
            # Nothing to wait for: sleep until somebody sets one up. Else every few seconds.
            self._news.wait(LOOK if any(w.enabled for w in self.rows) else None)
            self._news.clear()
            self._stop.wait(0.2)


def look_at(pattern: str) -> dict[str, list[float]]:
    """The files of a path or pattern with when and how large they were written. A folder: what is in it."""
    path = os.path.expanduser(pattern)
    names = glob.glob(os.path.join(glob.escape(path), "*")) if os.path.isdir(path) else glob.glob(path)
    out: dict[str, list[float]] = {}
    for name in sorted(names)[:FILES]:
        if name.lower().endswith(UNFINISHED) or os.path.basename(name).startswith("~$"):
            continue
        try:
            st = os.stat(name)
        except OSError:
            continue
        if not os.path.isdir(name):
            out[name] = [st.st_mtime, float(st.st_size)]
    return out
