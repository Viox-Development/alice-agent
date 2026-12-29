"""Scheduled tasks.

A sentence like "Her pazar gece Unity projelerimi yedekle" ("back up my Unity projects every Sunday night") is
turned by the fast model into a cron expression and a task for ALICE, shown to the user, and saved once approved
(~/.alice/tasks.json). The service runs the tasks that are due on every turn. A task missed while the computer
was off is caught up once at startup if catch_up is on.

Cron: "minute hour day month weekday"; *, a-b, a,b, */n are supported. Weekday
is 0-6 (0 = Sunday, 7 is also Sunday). If both day and weekday are restricted, matching either one is enough.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from alice.i18n import _
from alice.config import alice_home

_SAVE_LOCK = threading.Lock()

RETRY_AFTER = (300, 1800, 7200)  # s: a one-time job no model could answer is tried again after each of these


class JobFailed(Exception):
    """An unattended job that no model answered. started: it had already done something, so it is not done over."""

    def __init__(self, reason: str, started: bool = False):
        super().__init__(reason)
        self.started = started



def project_failure(reason: str) -> str:
    return _("could not start the project: {reason}", reason=reason)


def is_project_failure(text: str) -> bool:
    """True for a project_failure() result in any language (older builds wrote "proje başlatılamadı")."""
    head = project_failure("").rstrip()
    return text.startswith((head, "could not start the project:", "proje başlatılamadı"))

def write_json_atomic(path: Path, data: Any) -> None:
    """Write to a temporary file first, then replace the target: a crash, power cut, or two threads writing at
    the same time must not leave half-written (corrupt) JSON; a corrupt file used to crash the core on every startup."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _SAVE_LOCK:
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def read_json_list(path: Path) -> list[Any] | None:
    """Read a JSON list; None if the file is corrupt (the caller keeps what it has so the core doesn't crash)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig") or "[]")
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) else None

PASSED_DAYS = 30  # a one-off date this recent was meant for this year, not for the next one
_RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


# The names are read when they are shown, not at import, so they follow the interface language (#1167): the field
# names in cron errors, the weekdays and the months in the "When" line.
def _field_names() -> list[str]:
    return [_("minute"), _("hour"), _("day of the month"), _("month"), _("day of the week")]


def _weekdays() -> list[str]:
    return [_("Sunday"), _("Monday"), _("Tuesday"), _("Wednesday"), _("Thursday"), _("Friday"), _("Saturday")]


def _months() -> list[str]:
    return [_("January"), _("February"), _("March"), _("April"), _("May"), _("June"), _("July"), _("August"),
            _("September"), _("October"), _("November"), _("December")]


class Cron:
    def __init__(self, expr: str):
        parts = expr.split()
        if len(parts) != 5:
            raise ValueError(_("cron must have 5 fields (minute hour day month day_of_week): {expr}", expr=repr(expr)))
        self.expr = " ".join(parts)
        self.fields = [self._parse(p, lo, hi, name) for p, (lo, hi), name in zip(parts, _RANGES, _field_names())]
        self.fields[4] = {d % 7 for d in self.fields[4]}
        self.dom_any = parts[2] == "*"
        self.dow_any = parts[4] == "*"

    @staticmethod
    def _parse(part: str, lo: int, hi: int, name: str) -> set[int]:
        out: set[int] = set()
        for item in part.split(","):
            step = 1
            if "/" in item:
                item, s = item.split("/", 1)
                step = int(s)
                if step <= 0:
                    raise ValueError(_("{name}: the step must be positive", name=name))
            if item == "*":
                a, b = lo, hi
            elif "-" in item:
                a, b = (int(x) for x in item.split("-", 1))
            else:
                a = b = int(item)
                if step > 1:
                    b = hi
            if a < lo or b > hi or a > b:
                raise ValueError(_("the {name} field must be in {lo}-{hi}: {part}", name=name, lo=lo, hi=hi, part=repr(part)))
            out.update(range(a, b + 1, step))
        return out

    def matches(self, dt: datetime) -> bool:
        mi, h, dom, mon, dow = self.fields
        if dt.minute not in mi or dt.hour not in h or dt.month not in mon:
            return False
        dom_ok = dt.day in dom
        dow_ok = (dt.isoweekday() % 7) in dow
        if self.dom_any or self.dow_any:
            return dom_ok and dow_ok
        return dom_ok or dow_ok

    def next_after(self, dt: datetime) -> datetime:
        """The first matching minute after dt."""
        t = dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = t + timedelta(days=366 * 5)
        while t < limit:
            if t.month not in self.fields[3]:
                t = (t.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
                continue
            if not self._day_ok(t):
                t = t.replace(hour=0, minute=0) + timedelta(days=1)
                continue
            if t.hour not in self.fields[1]:
                t = t.replace(minute=0) + timedelta(hours=1)
                continue
            if t.minute in self.fields[0]:
                # dt is in the hour that comes a second time when summer time ends: the same clock time without fold is the
                # first pass, an hour before dt, and the job would be due at every look
                if dt.fold and t.timestamp() <= dt.timestamp():
                    t = t.replace(fold=1)
                return self._second_pass(dt, t)
            t += timedelta(minutes=1)
        raise ValueError(_("the cron never matches: {expr}", expr=self.expr))

    def _second_pass(self, dt: datetime, t: datetime) -> datetime:
        """t, or an earlier time in the hour that the clock is about to show again. From the first pass the next wall-clock
        match of "every 15 minutes" lies past that hour, and the job stood still for it."""
        again = dt.replace(fold=1).timestamp() - dt.timestamp()  # over 0 only in the first pass of such an hour
        if dt.fold or again <= 0 or self.expr.split()[1:] != ["*"] * 4:  # a set time of day runs once, not twice
            return t
        u = dt.replace(second=0, microsecond=0) - timedelta(seconds=again)
        while u <= dt:
            u += timedelta(minutes=1)
            v = u.replace(fold=1)
            if v.minute in self.fields[0] and dt.timestamp() < v.timestamp() < t.timestamp():
                return v
        return t

    def _day_ok(self, t: datetime) -> bool:
        dom_ok = t.day in self.fields[2]
        dow_ok = (t.isoweekday() % 7) in self.fields[4]
        if self.dom_any or self.dow_any:
            return dom_ok and dow_ok
        return dom_ok or dow_ok

    def describe(self) -> str:
        """A short description in the interface language, for the "When" line and the confirmation screen."""
        mi, h, dom, mon, dow = self.expr.split()
        days = []
        if dow != "*":
            names = _weekdays()
            days.append(", ".join(names[d] for d in sorted(self.fields[4])))
        if dom != "*":
            days.append(_("day {n} of the month", n=dom))
        if mon != "*":
            months = _months()
            days.append(_("in {months}", months=", ".join(months[m - 1] for m in sorted(self.fields[3]))))
        when = self._when(mi, h)
        if not days:
            # "every 15 minutes" says how often by itself; a plain time needs the "every day" in front
            return when if not (mi.isdigit() and h.isdigit()) else f"{_('every day')} {when}"
        return f"{' / '.join(days)} {when}"

    @staticmethod
    def _when(mi: str, h: str) -> str:
        """The time of day part: 09:00, or how often for a cron that isn't one time a day."""
        if mi.isdigit() and h.isdigit():
            return f"{int(h):02d}:{int(mi):02d}"
        if mi.startswith("*/") and mi[2:].isdigit() and h == "*":
            return _("every {n} minutes", n=mi[2:])
        if mi == "*" and h == "*":
            return _("every minute")
        if mi.isdigit() and h == "*":
            return _("every hour at minute {m}", m=int(mi))
        if mi.isdigit() and h.startswith("*/") and h[2:].isdigit():
            return _("every {n} hours at minute {m}", n=h[2:], m=int(mi))
        return _("minute {minute}, hour {hour}", minute=mi, hour=h)


def _is_time(v: Any) -> bool:
    """A usable epoch timestamp: a real number (not a bool) that datetime can turn into a local time."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        datetime.fromtimestamp(v)
    except (ValueError, OverflowError, OSError):
        return False
    return True


@dataclass
class ScheduledTask:
    cron: str
    prompt: str                     # task given to ALICE
    description: str = ""           # the user's own words
    catch_up: bool = True           # if missed while the computer was off, run it once at startup
    notify: bool = True
    once: bool = False              # one-time ("yarın 17:00", "5 dakika sonra" = "in 5 minutes"): deleted once it runs
    enabled: bool = True
    created: float = field(default_factory=time.time)
    last_run: float | None = None
    last_result: str = ""
    pending: bool = False           # "run now" was requested
    project: str = ""               # if set: start this project template as an autonomous project, not the prompt
    cwd: str = ""                   # project: working folder (empty: the template's)
    host: str = ""                  # host that runs it, "pc:<id>" or "cloud" (#1050); empty: the one holding it
    account: str = ""               # account it belongs to; empty: the one holding it
    chat: str = ""                  # the chat it was made in: a cloud core puts the result there
    remind: bool = False            # it is there to tell the user something at that time: no mode holds it back
    tries: int = 0                  # one-time: how often it failed because no model answered
    retry_at: float | None = None   # and when it is tried again
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def __post_init__(self) -> None:
        from alice.hosts import check_account, check_host

        check_host(self.host)
        check_account(self.account)
        # Times read back from a hand-edited tasks.json: a word or null here used to raise TypeError in due() on
        # every turn and stop all the other tasks; fall back to "created now" / "never ran" instead.
        if not _is_time(self.created):
            self.created = time.time()
        if self.last_run is not None and not _is_time(self.last_run):
            self.last_run = None
        if self.retry_at is not None and not _is_time(self.retry_at):
            self.retry_at = None
        # Fail right away if invalid. A date that never comes, like "30 Şubat" (30 February), is rejected before
        # it is saved; otherwise due() would blow up every turn and stop all the other tasks.
        Cron(self.cron).next_after(datetime.now())

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ScheduledTask":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})

    def next_run(self, after: float | None = None) -> datetime:
        if self.retry_at is not None:
            return datetime.fromtimestamp(self.retry_at)
        base = after if after is not None else (self.last_run or self.created)
        if after is None and base > (now := time.time()) + 86400:
            base = now  # the clock was ahead when it ran last; it would wait until that day comes
        return Cron(self.cron).next_after(datetime.fromtimestamp(base))

    def passed(self, now: datetime | None = None) -> datetime | None:
        """The time a one-off task was meant for, if it has just passed. The cron has no year, so instead of being missed
        it would wait for the same day next year. A date that is most of a year ahead counts as passed only when it came
        within the last PASSED_DAYS: "5 January" written in December is a date to come."""
        now = now or datetime.now()
        if not self.once or self.next_run(now.timestamp()) <= now + timedelta(days=365 - PASSED_DAYS):
            return None
        last = Cron(self.cron).next_after(now - timedelta(days=PASSED_DAYS))
        return last if last <= now else None

    def summary(self) -> str:
        try:
            nxt = self.next_run(time.time()).strftime("%d.%m %H:%M") if self.enabled else _("off")
        except ValueError:
            nxt = _("never comes")
        last = datetime.fromtimestamp(self.last_run).strftime("%d.%m %H:%M") if self.last_run else _("never")
        kind = _("one-off, deletes itself after it runs; ") if self.once else ""
        what = _("project template '{name}'", name=self.project) if self.project else (self.description or self.prompt[:60])
        return (f"{self.id}: [{self.cron}] {Cron(self.cron).describe()} -> {what} "
                f"({kind}sonraki: {nxt}, son: {last})")


def start_project(task: ScheduledTask, starter: Any) -> str:
    """Start a due project task: an autonomous project with the template's goal, settings and agents. starter: the
    app's create_project (wired up in the app so the project appears on the Projects page). Returns a result line."""
    from alice.team_store import list_templates

    if starter is None:
        return project_failure(_("the app isn't open in the core"))
    tpl = next((t for t in list_templates() if str(t.get("name", "")).lower() == task.project.lower()), None)
    if tpl is None:
        return project_failure(_("there is no template called '{name}'", name=task.project))
    goal = str(tpl.get("goal") or "") + ("\n\n" + task.prompt if task.prompt.strip() else "")
    try:
        pid = starter({**tpl, "goal": goal, "cwd": task.cwd or tpl.get("cwd") or ""})
    except Exception as e:  # noqa: BLE001 - folder missing, PR branch failed, etc.: reported as the result
        return project_failure(str(e)[:300])
    if not pid:
        return project_failure(_("the app isn't ready"))
    return _("project started from the '{name}' template ({pid}); it can be followed on the Projects page", name=task.project, pid=pid)


class TaskStore:
    def __init__(self, path: Path | None = None):
        self.path = path or alice_home() / "tasks.json"
        self.tasks: list[ScheduledTask] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.tasks = []
            return
        data = read_json_list(self.path)
        if data is None:  # corrupt file: keep what we have
            return
        tasks = []
        for d in data:
            try:
                tasks.append(ScheduledTask.from_dict(d))
            except (TypeError, ValueError, AttributeError):
                continue
        self.tasks = tasks

    def save(self) -> None:
        write_json_atomic(self.path, [asdict(t) for t in self.tasks])

    def add(self, task: ScheduledTask, at: int | None = None) -> ScheduledTask:
        """at: the place it goes, for a deleted task put back by Undo (#1151); otherwise at the end."""
        from alice.hosts import account_id, this_host

        task.host = task.host or this_host()
        task.account = task.account or account_id()
        rest = [t for t in self.tasks if t.id != task.id]
        i = len(rest) if at is None else max(0, min(int(at), len(rest)))
        self.tasks = rest[:i] + [task] + rest[i:]
        self.save()
        return task

    def get(self, task_id: str) -> ScheduledTask | None:
        return next((t for t in self.tasks if t.id == task_id), None)

    def replace(self, task_id: str, task: ScheduledTask) -> ScheduledTask | None:
        """An edited task (#1158): it takes the old one's place, id, owner and on/off. Its last run and answer belonged
        to the old schedule, so the new one starts from now and waits for its own time. None if the old one is gone."""
        i = next((i for i, t in enumerate(self.tasks) if t.id == task_id), None)
        if i is None:
            return None
        old = self.tasks[i]
        task.id, task.enabled, task.host, task.account = old.id, old.enabled, old.host, old.account
        task.chat, task.remind = old.chat, task.remind or old.remind
        task.created, task.last_run, task.last_result, task.pending = time.time(), None, "", False
        self.tasks[i] = task
        self.save()
        return task

    def remove(self, task_id: str) -> bool:
        before = len(self.tasks)
        self.tasks = [t for t in self.tasks if t.id != task_id]
        if len(self.tasks) != before:
            self.save()
            return True
        return False

    def due(self, now: float | None = None, grace: float = 600) -> list[tuple[ScheduledTask, bool]]:
        """Due tasks as (task, is_catch_up). The last_run of missed tasks with catch_up off is quietly moved
        forward so they wait for their next time."""
        now = time.time() if now is None else now
        out = []
        changed = False
        self.gone: list[ScheduledTask] = []  # the same, for the core to tell of
        missed: list[str] = []  # missed one-time tasks that won't be caught up: deleted
        for t in self.tasks:
            # A time written while the clock was ahead: counted from "now" at every look, the job would never be due
            ahead = max(now, time.time()) + 86400
            if (t.last_run or t.created) > ahead:
                if t.last_run:
                    t.last_run = now
                else:
                    t.created = now
                changed = True
            if t.pending:
                out.append((t, False))
                continue
            if not t.enabled:
                continue
            try:
                nxt = t.next_run().timestamp()
            except ValueError:  # a date that never comes: skip this task, don't stop the others
                continue
            if nxt > now:
                continue
            late = now - nxt > grace
            if late and not t.catch_up:
                if t.once:
                    # If it stays in the list, cron regenerates the same day next year and the one-time task runs then.
                    missed.append(t.id)
                    self.gone.append(t)
                else:
                    t.last_run = now
                changed = True
                continue
            out.append((t, late))
        if missed:
            self.tasks = [t for t in self.tasks if t.id not in missed]
        if changed:
            self.save()
        return out

    def mark_run(self, task: ScheduledTask, result: str, now: float | None = None) -> None:
        task.last_run = time.time() if now is None else now
        task.last_result = result[:2000]
        task.pending = False
        task.retry_at = None
        self.save()

    def failed(self, task: ScheduledTask, result: str, again: bool, now: float | None = None) -> bool:
        """A one-time job that did not get done: it stays in the list. again: try it by itself later (True if it will
        be); otherwise, and after the last try, it is switched off and waits there for the user's "run now"."""
        self.mark_run(task, result, task.last_run)
        again = again and task.tries < len(RETRY_AFTER)
        if again:
            task.retry_at = (time.time() if now is None else now) + RETRY_AFTER[task.tries]
            task.tries += 1
        else:
            task.enabled = False
        self.save()
        return again

    def pick_up(self) -> None:
        """One-time jobs that were running when the core ended: their time has passed, so they would wait a year."""
        cut_off = [t for t in self.tasks if t.once and t.last_result in (_("(running)"), "(running)")]
        for t in cut_off:
            t.pending = True
        if cut_off:
            self.save()


# ------------------------------------------------------- natural language -> task
PARSE_PROMPT = """Convert the user's request into a scheduled task for a desktop assistant (ALICE) that can run
shell commands, edit files, browse the web and use the computer. Now: {now}.
Reply ONLY with JSON:
{{"cron": "<5-field cron: minute hour day-of-month month day-of-week (0=Sunday)>",
  "prompt": "<complete, self-contained instruction, in the user's language, that ALICE will execute unattended at that time; include paths/details the user gave>",
  "catch_up": <true if it should still run once after the computer was off at the scheduled time>,
  "once": <true for a one-time request ("yarın", "5 dakika sonra", a specific date); false if it repeats ("her gün")>,
  "remind": <true if the point is to tell the user something at that time (a reminder, an alarm); false for work whose result can wait>}}
For a one-time request put the exact minute, hour, day and month in the cron.
"Gece" without an hour means 23:00, "sabah" means 08:00, "akşam" means 19:00.
User request: {text}"""


def parse_task(text: str, router) -> ScheduledTask:
    from alice.decider import extract_json

    msgs = [{"role": "user", "content": PARSE_PROMPT.format(now=datetime.now().strftime("%Y-%m-%d %A %H:%M"),
                                                             text=text)}]
    res = router.chat("fast", msgs, temperature=0, max_tokens=600)
    data = extract_json(res.text)
    if not isinstance(data, dict) or "cron" not in data or "prompt" not in data:
        raise ValueError(_("the model returned no task: {text}", text=res.text[:200]))
    task = ScheduledTask(cron=str(data["cron"]), prompt=str(data["prompt"]), description=text,
                         catch_up=bool(data.get("catch_up", True)), once=bool(data.get("once", False)),
                         remind=bool(data.get("remind", False)))
    if passed := task.passed():
        raise ValueError(_("that time has passed: {when}", when=passed.strftime("%d.%m.%Y %H:%M")))
    return task
