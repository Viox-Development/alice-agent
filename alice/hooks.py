"""Hooks: run your own command at certain moments (like hooks in Claude Code).

config.toml (or ~/.alice/hooks.toml):

  [[hooks.PostToolUse]]
  matcher = "edit_file|write_file|multi_edit"     # tool name (regex); empty = all
  command = "ruff format \"$ALICE_TOOL_PATH\""
  timeout = 30

Events:
  SessionStart      before the first message; its output (stdout) is added to the first message as context
  UserPromptSubmit  every user message; stdout is added to it; exit code 2 = block the message
                    (stderr = reason)
  PreToolUse        before a tool runs; exit code 2 = block the tool, stderr goes to the model
  PostToolUse       after a tool finishes; exit code 2 = stderr goes back to the model as feedback
                    (e.g. lint error)
  Stop              agent finished its reply; exit code 2 = stderr to the model, agent continues
                    (e.g. broken tests)
Events that only tell you something; ALICE doesn't wait for these hooks and doesn't read what they print:
  TaskEnd           a background command, a standing task or a task in its own chat has ended
  SubagentStop      a subagent has ended
  Watch             a watch (the monitor tool) reports something
  PermissionRequest ALICE is about to ask for permission (matcher: the tool)
  SessionEnd        a chat is closed

`background = true` does the same for a SessionStart or PostToolUse hook: nothing it prints is used. The events that can
block are always waited for.

`type = "http"` with a `url` sends the event there instead of running a command (alice/hook_http.py). It is off until the
user turns it on, and nobody waits for it: it can't block.

If a PreToolUse hook exits 0 and writes JSON to stdout (as in Claude Code), it can do more:
  {"updatedInput": {...}}                              change the tool's arguments (e.g. add a flag to a command)
  {"permissionDecision": "allow" | "deny" | "ask", "reason": "..."}   permission decision (allow runs without asking)
  {"additionalContext": "..."}                         add context to the tool result (also valid in PostToolUse)
A PostToolUse hook that writes {"updatedToolOutput": "..."} replaces the tool's output
sent to the model with it (e.g. hiding secrets).

A hook that is written wrong is left out and named, the others work (alice/hook_file.py); so is a file that can't be read.

If the hook itself breaks (timeout, could not be run, exit code other than 0 or 2), it is ignored by default.
For a checking hook, set `on_failure = "block"`: when it breaks, it counts as a block,
so the tool does not pass unchecked.
A PreToolUse hook also blocks when the values of the call can't be put in its command line safely, or when its program is
only found in the working folder (both Windows).

The command runs in the shell; event info comes on stdin as JSON ({"event", "tool", "args", "result", "prompt",
"cwd"}); the environment has ALICE_EVENT, ALICE_TOOL, ALICE_TOOL_PATH (the tool's path/command/url
argument) and ALICE_CWD. Write them as "$ALICE_TOOL_PATH" on every system, in double quotes: on Windows
alice/hook_shell.py writes them for cmd.exe, so that no file name can run as a command.
A program's name means the one on PATH, also on Windows (alice/hook_programs.py); a script in the working folder is
`.\\lint.cmd`.
Security: hooks are read only from your own config; a file in a cloned repo cannot run commands.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from typing import Any

from alice import hook_file, hook_http, hook_programs, hook_runs
from alice.hook_file import Problem
from alice.hook_shell import for_cmd
from alice.i18n import _, english

log = logging.getLogger(__name__)
CAN_BLOCK = ("UserPromptSubmit", "PreToolUse", "Stop")
TELLS = ("TaskEnd", "SubagentStop", "Watch", "PermissionRequest", "SessionEnd")  # never waited for
EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", *TELLS)
BLOCK = 2  # Same as Claude Code: 2 = block / give feedback
_BAD_PATTERN = (re.error, OverflowError, RecursionError)


@dataclass
class Hook:
    event: str
    command: str
    matcher: str = ""
    timeout: float = 30.0
    # If the hook itself crashes or times out (exit code other than 0 or 2), "ignore" skips it (old behavior),
    # "block" counts it as a block. If a security-checking PreToolUse hook breaks, the tool must not pass unchecked.
    on_failure: str = "ignore"
    background: bool = False
    # An HTTP hook (alice/hook_http.py): command is empty then.
    url: str = ""
    fields: tuple[str, ...] = ()
    format: str = "json"

    @property
    def label(self) -> str:
        """What it does, for people and the model: an address can be a secret, so only its host is in it."""
        return hook_http.label(self.url) if self.url else self.command

    @property
    def waited(self) -> bool:
        if self.url:
            return False
        return self.event in CAN_BLOCK or not (self.background or self.event in TELLS)

    @property
    def key(self) -> str:
        return hook_runs.key(self.event, self.matcher, self.url or self.command)

    def last(self) -> dict[str, Any]:
        return hook_runs.last(self.key)

    def matches(self, tool: str) -> bool:
        if not self.matcher or self.matcher == "*":
            return True
        try:
            return re.fullmatch(self.matcher, tool) is not None
        except _BAD_PATTERN:
            return self.matcher == tool


@dataclass
class HookResult:
    hook: Hook
    code: int
    stdout: str
    stderr: str
    # The values of this call can't be put in the command line safely (alice/hook_shell.py), or
    # its program is only a file of the project (alice/hook_programs.py), so it never ran.
    refused: bool = False

    @property
    def failed(self) -> bool:
        """The hook itself broke (timeout, could not be run, unexpected exit code)."""
        return self.code not in (0, BLOCK)

    @property
    def blocked(self) -> bool:
        # A refused value blocks the tool whatever on_failure says: a hook that checks a call must not be switched off by
        # what it has to check (adding %PATH% to a command would do).
        return (self.code == BLOCK or (self.failed and self.hook.on_failure == "block")
                or (self.refused and self.hook.event == "PreToolUse"))


def hooks_path() -> Path:
    from alice.config import alice_home

    return alice_home() / "hooks.toml"


@dataclass(frozen=True)
class Source:
    """The hooks of one file, and what is wrong in it."""
    hooks: tuple[Hook, ...] = ()
    problems: tuple[Problem, ...] = ()
    broken: bool = False  # the file can't be read: hooks are the ones it had when it last could be
    stamp: tuple[int, int] = (0, 0)

    def text(self) -> str:
        """What is wrong, in the language of the user; "" when all is well."""
        if not self.problems:
            return ""
        found = [p.text() for p in sorted(self.problems, key=lambda p: p.line)]
        if not self.broken:
            return _("Not everything in your hooks can be used as it is written:") + "".join(f"\n- {t}" for t in found)
        if self.hooks:
            return _("Your hooks file can't be read. The hooks it had before ({n}) stay on until ALICE restarts. Correct it: {problem}",
                     n=len(self.hooks), problem=found[0])
        return _("Your hooks file can't be read, so no hook in it is on, also none that checks what ALICE does. Correct it: {problem}",
                 problem=found[0])


_reading = threading.Lock()
_files: dict[str, Source] = {}  # by path: what was read last
_closed: dict[str, tuple[float, Source]] = {}  # a file that can't be opened, and until when it isn't tried again
_had: dict[str, tuple[float, tuple[Hook, ...]]] = {}  # the last hooks that could be read, and until when they still count
GONE = 10.0  # s: an editor may delete or empty the file for a moment before it writes the new one


def read_file() -> Source:
    """~/.alice/hooks.toml as it is now. While it can't be read, the hooks it had before stay: a typo must not switch off
    a hook that checks what ALICE does. After a start there is no "before", and holding back every tool would also stop
    ALICE from repairing the file, so the user is told that no hook is on."""
    path, name = hooks_path(), str(hooks_path())
    with _reading:
        now = monotonic()
        closed_until, closed = _closed.get(name, (0.0, Source()))
        if now < closed_until:
            return closed
        for attempt in (0, 1):  # an editor may be in the middle of writing it
            stamp = (0, 0)
            try:
                st = path.stat()
                stamp = (st.st_mtime_ns, st.st_size)
                if name in _files and _files[name].stamp == stamp:
                    return _files[name]
                data, text = hook_file.load(path)
                if attempt or text.strip() or _had.get(name, (0.0,))[0] != float("inf"):
                    break
            except FileNotFoundError:
                if attempt or name not in _files:
                    _files.pop(name, None)
                    _gone(name, now)
                    return Source()
            except OSError as e:
                if attempt:
                    problem = hook_file.not_opened(path, e)
                    _closed[name] = now + 2, Source(_kept(name, now), (problem,), True, stamp)
                    return _closed[name][1]
            except hook_file.Unreadable as e:
                if attempt:
                    _files[name] = Source(_kept(name, now), (e.problem,), True, stamp)
                    return _files[name]
            sleep(0.05)
        problems: list[Problem] = []
        for n, value in data.items() if "hooks" in data else ():
            event = n if n in EVENTS else hook_file.like(n, EVENTS)
            if not event and isinstance(value, dict):  # [[hook.Stop]]
                event = next((e for e in value if e in EVENTS), "")
            if n != "hooks" and (event or isinstance(value, (dict, list))):
                problems.append(Problem(path.name, hook_file.first_line(text, n, False), lambda n=n, event=event: (
                    _("{name} is not used, write [[hooks.{event}]]", name=n, event=event) if event
                    else _("{name} is not used here", name=n))))
        hooks = tuple(_parse(data.get("hooks", data), problems, path.name, text))
        if hooks:
            _had[name] = float("inf"), hooks
        else:
            _gone(name, now)
        _files[name] = Source(hooks, tuple(problems), False, stamp)
        return _files[name]


def _gone(name: str, now: float) -> None:
    until, hooks = _had.get(name, (0.0, ()))
    if until == float("inf"):
        _had[name] = now + GONE, hooks


def _kept(name: str, now: float) -> tuple[Hook, ...]:
    until, hooks = _had.get(name, (0.0, ()))
    if now >= until:
        return ()
    _had[name] = float("inf"), hooks
    return hooks


def config_hooks(cfg: Any) -> Source:
    """The hooks in config.toml, as this config was loaded."""
    path, problem = getattr(cfg, "path", None), getattr(cfg, "problem", "")
    data = (getattr(cfg, "data", None) or {}).get("hooks")
    problems: list[Problem] = []
    hooks = _parse(data or {}, problems, "config.toml", "")
    if not path or not (problems or problem):
        return Source(tuple(hooks), tuple(problems))
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return Source(tuple(hooks), tuple(problems))  # the lines are only a help
    text = raw.decode("utf-8-sig", "replace").replace("\r\n", "\n")
    if not problem:  # once more with the text, for the lines
        problems = []
        _parse(data, problems, "config.toml", text)
    elif (fixed := hook_file.parses(text)) is not None:
        if fixed.get("hooks"):
            return Source(tuple(hooks), (Problem("config.toml", 0, lambda: _(
                "the file is right again; restart ALICE to turn its hooks on")),))
    elif re.search(r"""^\s*\[?\[?\s*["']?hooks["']?\s*[\].=]""", text, re.M):  # only then is it about hooks
        found = (Problem("config.toml", 0, lambda: _("the file isn't saved as UTF-8")) if "codec can't decode" in problem
                 else hook_file.toml_problem("config.toml", text, problem))
        return Source(tuple(hooks), (found,), True)
    return Source(tuple(hooks), tuple(problems))


_OPTIONS = ("command", "matcher", "timeout", "on_failure", "background", "type", "url", "fields", "format")


def _parse(data: Any, problems: list[Problem] | None = None, file: str = "", text: str = "") -> list[Hook]:
    """The hooks that can be used. What is wrong goes into problems: one bad hook doesn't take the others with it."""
    hooks: list[Hook] = []
    found = problems if problems is not None else []

    def wrong(line: int, what: Callable[[], str]) -> None:
        found.append(Problem(file, line, what))

    if not isinstance(data, dict):  # hooks = 5 in hooks.toml raised on every tool call
        wrong(0, lambda: _("hooks are written as [[hooks.PreToolUse]]"))
        return hooks
    for name, rows in data.items():
        near = "" if name in EVENTS else hook_file.like(name, EVENTS)
        if name not in EVENTS and (near or isinstance(rows, (dict, list))):
            wrong(hook_file.first_line(text, name, True), lambda name=name, near=near: (
                _("there is no event {name}, did you mean {near}?", name=name, near=near) if near
                else _("there is no event {name}", name=name)))
    for event in EVENTS:
        rows = data.get(event) or []
        if isinstance(rows, dict):  # [hooks.Stop] written as one table instead of [[hooks.Stop]]
            rows = [rows]
        if not isinstance(rows, list):  # Stop = 3: skip it, the other events still work
            wrong(0, lambda event=event: _("hooks are written as [[hooks.{event}]]", event=event))
            continue
        for i, h in enumerate(rows):
            line = hook_file.line_of(text, event, i, len(rows))
            notes: list[Callable[[], str]] = []
            hook = _entry(event, h, notes)
            if hook is not None:
                hooks.append(hook)
            for what in notes:
                wrong(line, lambda event=event, what=what, off=hook is None: (
                    _("this {event} hook is off: {what}", event=event, what=what()) if off
                    else _("{event} hook: {what}", event=event, what=what())))
    return hooks


def _entry(event: str, h: Any, notes: list[Callable[[], str]]) -> Hook | None:
    """One hook of a file. None: it can't be used, and notes says why. Otherwise notes says what is not as the user meant."""
    if not isinstance(h, dict):
        notes.append(lambda: _("it has no command"))
        return None
    for key in h:
        if key not in _OPTIONS and (near := hook_file.like(key, _OPTIONS)):  # onfailure = "block" would do nothing
            notes.append(lambda key=key, near=near: _("{name} is not known, did you mean {near}?", name=key, near=near))
    kind = h.get("type") or "command"
    http = kind == "http"
    need = "url" if http else "command"
    if kind not in ("command", "http") and not h.get("command"):
        notes.append(lambda: _("its type is not known (command or http)"))
        return None
    for key in (need, "matcher"):
        if h.get(key) is not None and not isinstance(h[key], str):
            notes.append(lambda key=key: _("{name} must be text in quotes", name=key))
            return None
    if not (h.get(need) or "").strip():
        notes.append(lambda: _("it has no {name}", name=need))
        return None
    matcher = h.get("matcher") or ""
    try:
        re.compile(matcher)
    except _BAD_PATTERN:
        notes.append(lambda: _("matcher is not a valid pattern, so it only fits a tool with exactly that name"))
    on_failure = str(h.get("on_failure") or "ignore").lower()
    if on_failure not in ("ignore", "block"):
        notes.append(lambda: _('on_failure can be "ignore" or "block"; "ignore" is used'))
    try:  # A value like timeout = "30s" must not crash all hooks (and every tool call)
        timeout = float(h.get("timeout", 30))
        if not 0 < timeout < 4_000_000:  # also nan; no more fits into a wait
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        timeout = 30.0
        notes.append(lambda: _("timeout must be a number of seconds; 30 is used"))
    if not isinstance(h.get("background", False), bool):
        notes.append(lambda: _("background can be true or false; false is used"))
    how: dict[str, Any] = {}
    if http:
        fields = h.get("fields")
        how = {"url": h["url"].strip(), "format": str(h.get("format") or "json"),
               "fields": tuple(map(str, fields if isinstance(fields, list) else [fields] if fields else []))}
    return Hook(event, "" if http else h["command"], matcher, timeout, "block" if on_failure == "block" else "ignore",
                h.get("background") is True and event not in CAN_BLOCK, **how)


def file_hooks() -> list[Hook]:
    """Only the hooks in ~/.alice/hooks.toml (the ones that can be added or removed from the UI or chat)."""
    return list(read_file().hooks)


class NotSaved(ValueError):
    """hooks.toml holds something that ALICE can't use. Saving writes the whole file anew, so that would be gone."""

    def __init__(self, source: Source):
        say = lambda: _("Nothing was changed. {problem}", problem=source.text())  # noqa: E731
        super().__init__(say())
        self.english = english(say)


def saveable() -> list[Hook]:
    """The hooks to save a changed list from. Raises NotSaved."""
    source = read_file()
    if source.problems:
        raise NotSaved(source)
    return list(source.hooks)


def _q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)  # A TOML basic string is compatible with JSON escapes


def _save(hooks: list[Hook]) -> None:
    lines = ["# ALICE hook'ları (Otomasyon sayfasından ya da sohbetten yönetilir). Biçim: alice/hooks.py", ""]
    for h in hooks:
        lines.append(f"[[hooks.{h.event}]]")
        if h.url:
            lines += ['type = "http"', f"url = {_q(h.url)}", f"format = {_q(h.format)}",
                      f"fields = [{', '.join(map(_q, h.fields))}]"]
        else:
            lines.append(f"command = {_q(h.command)}")
        if h.matcher:
            lines.append(f"matcher = {_q(h.matcher)}")
        if h.on_failure == "block":
            lines.append('on_failure = "block"')
        if h.background:
            lines.append("background = true")
        lines += [f"timeout = {h.timeout:g}", ""]
    p = hooks_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".toml.tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8")
    with _reading:
        tmp.replace(p)
        _had[str(p)] = float("inf") if hooks else 0.0, tuple(hooks)  # one that was deleted here must not come back


def add_hook(event: str, command: str, matcher: str = "", timeout: float = 30.0, on_failure: str = "ignore",
             at: int | None = None, background: bool = False, url: str = "", fields: tuple[str, ...] = (),
             format: str = "json") -> Hook:
    """at: the place it goes, for a deleted hook put back by Undo (#1151): hooks run in this order."""
    if event not in EVENTS:
        raise ValueError(f"unknown event: {event} (events: {', '.join(EVENTS)})")
    if url:
        hook_http.check(url, fields, format)
        command, background, on_failure = "", False, "ignore"
    elif not command.strip():
        raise ValueError("the command is empty")
    if background and event in CAN_BLOCK:
        raise ValueError(f"{event} can block, so ALICE has to wait for it: background is not possible")
    if matcher:
        try:
            re.compile(matcher)
        except _BAD_PATTERN as e:
            raise ValueError(f"matcher is not a valid regex: {e}") from e
    h = Hook(event, command.strip(), matcher.strip(), max(1.0, min(float(timeout), 600.0)),
             "block" if on_failure == "block" else "ignore", background,
             url.strip(), tuple(fields), format if url else "json")
    rows = saveable()
    i = len(rows) if at is None else max(0, min(int(at), len(rows)))
    _save(rows[:i] + [h] + rows[i:])
    return h


def remove_hook(index: int) -> Hook:
    rows = saveable()
    if not 0 <= index < len(rows):
        raise ValueError(f"no such hook: {index}")
    gone = rows.pop(index)
    _save(rows)
    return gone


# Who else wants to hear of an event, hooks or not (the wakes, alice/app/wake_host.py): (wants it?, gets it). They only hear
# of it: nothing they do changes the turn.
_ears: list[tuple[Callable[[str], bool], Callable[[Any, str, dict[str, Any], str], Any]]] = []


def listen(wants: Callable[[str], bool], fn: Callable[[Any, str, dict[str, Any], str], Any]) -> Callable[[], None]:
    """fn(the chat's ctx, event, payload, tool). Returns what takes the listener off again."""
    ear = (wants, fn)
    _ears.append(ear)
    return lambda: _ears.remove(ear) if ear in _ears else None


def _wanted(wants: Callable[[str], bool], event: str) -> bool:
    try:
        return bool(wants(event))
    except Exception:  # noqa: BLE001 - asked in every turn of every chat: a listener that breaks must not stop them
        log.warning("a listener failed at %s", event, exc_info=True)
        return False


class Hooks:
    ctx: Any = None  # of the chat these belong to

    def __init__(self, hooks: list[Hook], cwd: Path | None = None, cfg: Any = None):
        self.cfg = cfg  # [agent] http_hooks is read from it at each event and again before sending
        self.hooks = hooks
        self.cwd = cwd
        self._cfg_hooks: Source | None = None  # Set up via from_config: refreshed when hooks.toml changes
        self.tell: Callable[[str], Any] | None = None  # says something to the user in this chat
        self._told: set[Any] = set()  # problems in the hooks files that this chat has said
        self.seen: Callable[[], bool] = lambda: True  # does anybody see it now?

    @classmethod
    def from_config(cls, cfg, cwd: Path | None = None) -> "Hooks":
        self = cls([], cwd, cfg)
        self._cfg_hooks = config_hooks(cfg)
        self._reload()
        return self

    def _reload(self) -> None:
        if self._cfg_hooks is None:
            return
        source = read_file()
        self.hooks = [*self._cfg_hooks.hooks, *source.hooks]
        if self.tell is not None:
            for s in (self._cfg_hooks, source):
                if s.problems:
                    self._say_once(s)

    def _say_once(self, source: Source) -> None:
        """Once in each chat after each change of the file, not at each tool. In each, since a chat in the background or
        in another window would use up the one message."""
        key = (source.stamp, source.broken, tuple(english(p.text) for p in source.problems))
        if key in self._told or self.tell is None or not self.seen():
            return
        self._told.add(key)
        try:
            self.tell(source.text())
        except Exception:  # noqa: BLE001 - a chat that was closed
            log.warning("a problem in the hooks could not be told", exc_info=True)

    def has(self, event: str) -> bool:
        self._reload()  # A hook added from the UI or chat takes effect right away in the open chat too
        return any(h.event == event and (not h.url or self.http_on) for h in self.hooks) or any(_wanted(wants, event) for wants, _fn in _ears)

    def waits(self, event: str) -> bool:
        """Is there a hook for it that ALICE waits for?"""
        self._reload()
        return any(h.event == event and h.waited for h in self.hooks)

    def run(self, event: str, payload: dict[str, Any], tool: str = "") -> list[HookResult]:
        """The results of the hooks ALICE waits for. The others start in the background and give none."""
        self._reload()
        out = []
        for h in self.hooks:
            if h.event != event or (tool and not h.matches(tool)):
                continue
            if h.url and not self.http_on:
                continue
            if not h.waited:
                self._run_later(h, payload, tool)
                continue
            out.append(self._run_noted(h, payload, tool))
            if out[-1].blocked and event in ("PreToolUse", "UserPromptSubmit"):
                break  # Blocked: no need to run the next hooks
        for wants, fn in list(_ears):
            try:
                if _wanted(wants, event):
                    fn(self.ctx, event, payload, tool)
            except Exception:  # noqa: BLE001 - whoever only listens must not stop the turn
                log.warning("a listener failed at %s", event, exc_info=True)
        return out

    def _run_noted(self, h: Hook, payload: dict[str, Any], tool: str) -> HookResult:
        start = monotonic()
        r = self._run_one(h, payload, tool)
        self._note(h, r, monotonic() - start)
        return r

    def _note(self, h: Hook, r: HookResult, secs: float) -> None:
        error = (r.stderr or r.stdout or f"exit code {r.code}") if r.failed else ""
        if hook_runs.note(h.key, r.code, secs, error, self.tell is not None) and self.tell is not None:
            try:
                self.tell(_("The hook \"{command}\" ({event}) failed {n} times in a row: {error}", command=h.label[:120],
                            event=h.event, n=hook_runs.FAILS_TO_TELL, error=error[:300]))
            except Exception:  # noqa: BLE001 - a background hook can end after its chat was closed
                pass

    def _run_later(self, h: Hook, payload: dict[str, Any], tool: str) -> None:
        # The turn goes on and may change these objects: the hook gets what they hold now.
        try:
            copy = json.loads(json.dumps(payload, ensure_ascii=False, default=str))
        except (TypeError, ValueError, RecursionError):  # nobody waits for this hook, so it may not break the turn either
            log.warning("an event could not be given to a background hook", exc_info=True)
            return
        if not hook_runs.later.add(h.key, lambda: self._run_noted(h, copy, tool) and None):
            self._note(h, HookResult(h, 1, "", "left out: too many earlier runs of this hook still wait"), 0.0)

    def finish(self, timeout: float) -> bool:
        """Give the hooks nobody waited for time to finish: with ALICE they would end half done or never start."""
        return hook_runs.later.wait({h.key for h in self.hooks if not h.waited}, timeout)

    @property
    def http_on(self) -> bool:
        agent = (getattr(self.cfg, "data", None) or {}).get("agent")
        return isinstance(agent, dict) and agent.get("http_hooks") is True

    def _send(self, h: Hook, payload: dict[str, Any], tool: str) -> HookResult:
        if not self.http_on:
            return HookResult(h, 1, "", "HTTP hooks are turned off")
        data = {"event": h.event, "tool": tool, "cwd": str(self.cwd or ""), **payload}
        error = hook_http.send(h.url, h.fields, h.format, data, h.timeout)
        return HookResult(h, 1 if error else 0, "", error)

    def _run_one(self, h: Hook, payload: dict[str, Any], tool: str) -> HookResult:
        from alice.permissions import primary_arg

        if h.url:
            return self._send(h, payload, tool)
        args = payload.get("args") or {}
        env = {**os.environ, "ALICE_EVENT": h.event, "ALICE_TOOL": tool,
               "ALICE_TOOL_PATH": primary_arg(args) if isinstance(args, dict) else "",
               "ALICE_CWD": str(self.cwd or Path.cwd()),
               # Output is read as UTF-8; on Windows, Python scripts used to write cp1254 to the pipe ("kullan�c�").
               "PYTHONIOENCODING": os.environ.get("PYTHONIOENCODING", "utf-8")}
        data = json.dumps({"event": h.event, "tool": tool, "cwd": str(self.cwd or ""), **payload},
                          ensure_ascii=False, default=str)
        command, folder = h.command, self.cwd or Path.cwd()
        if sys.platform == "win32":  # cmd.exe doesn't know $NAME, and pastes %NAME% in before it reads the line
            if why := hook_programs.blocked(command, folder, env):
                return HookResult(h, 1, "", f"hook could not be run: {why}", refused=True)
            env.update(hook_programs.environment(env))
            try:
                command, extra = for_cmd(command, env)
            except ValueError as e:
                return HookResult(h, 1, "", f"hook could not be run: {e}", refused=True)
            env.update(extra)
        try:
            p = subprocess.Popen(command, shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                 cwd=str(self.cwd) if self.cwd else None, env=env,
                                 creationflags=0x08000000 if sys.platform == "win32" else 0)
        except ValueError as e:  # a NUL character, which no environment variable can hold
            return HookResult(h, 1, "", f"hook could not be run: {e}", refused=True)
        except OSError as e:
            return HookResult(h, 1, "", f"hook could not be run: {e}")
        try:
            out, err = p.communicate(data, timeout=h.timeout)
            out, err = (out or "").strip()[:4000], (err or "").strip()[:4000]
            if p.returncode and sys.platform == "win32" and (why := hook_programs.not_found(f"{err}\n{out}", folder, env)):
                err = f"{err}\n{why}".strip()
            return HookResult(h, p.returncode, out, err)
        except subprocess.TimeoutExpired:
            # On timeout, subprocess.run killed only the shell and waited forever for the pipes to close:
            # if the program the shell started (cmd /c python ...) held the pipes, the hook agent locked up forever.
            _kill(p)
            return HookResult(h, 1, "", f"hook did not finish within {h.timeout:.0f}s")
        except OSError as e:
            _kill(p)
            return HookResult(h, 1, "", f"hook could not be run: {e}")


def _kill(p: subprocess.Popen) -> None:
    """Kill the hook process and its child processes, then wait briefly (let the pipes close, leave no zombies)."""
    try:
        from alice.tools.shell import kill_tree

        kill_tree(p.pid)
    except Exception:  # noqa: BLE001 - if psutil is missing, at least kill the shell
        try:
            p.kill()
        except OSError:
            pass  # already exited
    try:
        p.communicate(timeout=5)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass  # the process is already gone or its pipes are closed


def decision(results: list[HookResult]) -> dict[str, Any]:
    """Merge the JSON decisions in the stdout of successful (exit 0) hooks (a later hook overrides an earlier one):
      updatedInput        PreToolUse: replace the tool's arguments with this (object)
      permissionDecision  PreToolUse: "allow" (run without asking; forbidden rules still apply), "deny", "ask"
      reason              reason for the decision (on deny it goes to the model)
      additionalContext   context text to add to the tool result
      updatedToolOutput   PostToolUse: replace the tool's output sent to the model with this (text)
    Non-JSON stdout is ignored (old hooks keep working as they are)."""
    out: dict[str, Any] = {}
    notes: list[str] = []
    for r in results:
        if r.code != 0 or not r.stdout.lstrip().startswith("{"):
            continue
        try:
            data = json.loads(r.stdout)
        except ValueError:
            continue  # stdout starts with "{", so whatever parses is a JSON object
        data = data.get("hookSpecificOutput", data) if isinstance(data.get("hookSpecificOutput"), dict) else data
        if isinstance(data.get("updatedInput"), dict):
            out["updatedInput"] = data["updatedInput"]
        if data.get("permissionDecision") in ("allow", "deny", "ask"):
            out["permissionDecision"] = data["permissionDecision"]
            out["reason"] = str(data.get("permissionDecisionReason") or data.get("reason") or "")[:1000]
        if isinstance(data.get("updatedToolOutput"), str):
            out["updatedToolOutput"] = data["updatedToolOutput"]
        if data.get("additionalContext"):
            notes.append(str(data["additionalContext"])[:2000])
    if notes:
        out["additionalContext"] = "\n".join(notes)
    return out


def feedback(results: list[HookResult]) -> str:
    """stderr of blocking hooks (text sent to the model): exit code 2, a broken hook with on_failure="block", or a
    PreToolUse hook that could not check this call."""
    def why(r: HookResult) -> str:
        if not r.failed:
            return ""
        return ("hook could not check this call, blocked for safety: " if r.refused
                else "hook failed, blocked for safety (on_failure=block): ")

    return "\n".join(why(r) + (r.stderr or r.stdout or f"hook blocked: {r.hook.command}") for r in results if r.blocked)


def context(results: list[HookResult]) -> str:
    """stdout of successful hooks (context to add to the message)."""
    return "\n".join(r.stdout for r in results if r.code == 0 and r.stdout)


def sample(event: str) -> tuple[dict[str, Any], str]:
    """A made-up event to try a hook with: (payload, tool)."""
    edit: dict[str, Any] = {"args": {"path": "ornek.py"}, "result": "", "prompt": "deneme"}
    extra = {"TaskEnd": {"kind": "command", "name": "pytest -q", "ok": True, "code": 0, "secs": 90, "result": "3 passed"},
             "SubagentStop": {"id": "a1", "name": "review", "status": "done", "secs": 90, "result": "no bugs found"},
             "Watch": {"id": 1, "kind": "file", "name": "train.log", "note": "", "level": "problem", "ended": False,
                       "result": "[Watch #1] file train.log: PROBLEM: no new output for 8 min."},
             "PermissionRequest": {"summary": "ornek.py", "risk": "write"}, "SessionEnd": {"messages": 4}}
    return extra.get(event, edit), "edit_file" if event not in TELLS or event == "PermissionRequest" else ""


def part(text: str, limit: int, end: bool = False) -> str:
    """The first (end: the last) characters of a text, cut between words: half a key would get past what masks keys."""
    if len(text) <= limit:
        return text
    words = re.split(r"(\s+)", text[-limit - 1:] if end else text[:limit + 1])
    kept = words[1:] if end else words[:-1]
    return "".join(kept).strip() or "…"


def watched(report: Any, ctx: Any) -> None:
    """A report of a watch (alice/tools/monitor.py, observe) for the chat of this context."""
    tell(ctx, "Watch", lambda: {"id": report.watch, "kind": report.kind, "name": part(report.target, 300), "note": report.note,
                                "level": report.level, "ended": report.ended, "result": part(report.text, 3000)})


def asking(ui: Any, name: str, summary: str, risk: str) -> None:
    """The user gets a permission question in this interface (not one that a parent agent or a task answers itself)."""
    ctx = getattr(getattr(ui, "agent", None), "ctx", None)
    if ctx is not None:
        tell(ctx, "PermissionRequest", lambda: {"summary": summary, "risk": risk}, name)


def tell(ctx: Any, event: str, payload: Callable[[], dict[str, Any]], tool: str = "") -> None:
    """Start the hooks of an event that is only told, for the chat of this context; payload is made only if there are any.
    Never raises: the event itself (a command that ended, a question) must go on."""
    try:
        hooks = getattr(ctx.state.get("agent"), "hooks", None)
        if isinstance(hooks, Hooks) and hooks.has(event):
            hooks.run(event, payload(), tool)
    except Exception:  # noqa: BLE001
        log.warning("the %s hooks could not be started", event, exc_info=True)
