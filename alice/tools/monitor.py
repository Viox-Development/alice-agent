"""monitor: watch something in the background; when an event happens, return to the chat (Claude Code's Monitor).

process_wait blocks the turn: the user cannot type meanwhile. Here the watch runs in a separate thread; when the
wanted pattern is seen (or the process ends, or time runs out), a "[Watch]" message lands in the chat. If the
chat is busy, the message goes to the running task; if idle, it starts a new turn. The delivery hook is
supplied by the chat side of the app as ctx.state["deliver"]; without it (terminal) only an info line is written.
"""

from __future__ import annotations

import itertools
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from alice.tools.base import DANGER, EXEC, READ, Tool, ToolContext, ToolError, ToolResult, obj

MAX_MINUTES = 360
CHUNK = 1_000_000  # bytes read from a log at a time
CHUNKS = 10  # and so often in a round for a process, whose log is read from its start
TIMEOUTS = 3  # a command that times out this often in a row is reported
_ids = itertools.count(1)


@dataclass
class Watcher:
    id: int
    kind: str
    target: str
    pattern: str
    note: str
    deadline: float
    every: float = 5.0
    once: bool = True
    stop: threading.Event = field(default_factory=threading.Event)
    hits: int = 0
    state: str = "watching"
    problem: str = ""  # why the command gives no output to look at; told to the chat once
    gives_back: Callable[[], None] | None = None  # a process: from now on it tells the chat itself when it ends

    def give_back(self) -> None:
        done, self.gives_back = self.gives_back, None
        if done:
            done()

    def describe(self) -> str:
        left = max(0, int((self.deadline - time.time()) / 60))
        return f"#{self.id} {self.kind} {self.target[:60]} /{self.pattern}/ [{self.state}, {self.hits} matches, {left} min left]"


def _registry(ctx: ToolContext) -> dict[int, Watcher]:
    return ctx.state.setdefault("monitors", {})


def _deliver(ctx: ToolContext) -> Callable[[str], Any]:
    fn = ctx.state.get("deliver")
    return fn if callable(fn) else ctx.emit


class Monitor(Tool):
    name = "monitor"
    description = (
        "Starts a background watch: you keep working, and each event arrives in this chat as a "
        "message starting with '[Watch #id]'. It is not a reply from the user.\n"
        "- One notification when a command ends: run_command background=true already does that. A set"
        " time: schedule. A result your next step needs now: process_wait.\n"
        "- start: kind=process (a pid's output or end), file (lines added to a log), command (run "
        "every `every` seconds until its output matches; 30 or more for remote APIs). once=false: one"
        " message per match.\n"
        "- Silence is not success: the pattern must match every way it can end, not only the good one"
        " ('passed|FAILED|Error|Traceback|Killed'). Otherwise a crash looks the same as still "
        "running.\n"
        "- list, stop (id)."
    )
    parameters = obj({
        "action": {"type": "string", "enum": ["start", "list", "stop"], "description": "What to do."},
        "kind": {"type": "string", "enum": ["process", "file", "command"], "description": "start: what to watch."},
        "target": {"type": "string", "description": "start: the pid for process, the file path for file, the command "
                                                    "for command."},
        "pattern": {"type": "string", "description": "start: regular expression to look for (case-insensitive). For "
                                                     "process, if left empty, notifies when the process ends."},
        "note": {"type": "string", "description": "start: a short note reminding you what to do when the event "
                                                  "happens (it comes back to you in the message), e.g. 'summarize the "
                                                  "results when the tests finish'."},
        "minutes": {"type": "integer", "description": "start: maximum minutes to watch. Default 30, at most 360."},
        "every": {"type": "integer", "description": "command: how many seconds between runs. Default 30."},
        "once": {"type": "boolean", "description": "start: stop at the first match (default true)."},
        "id": {"type": "integer", "description": "stop: the watch number."},
    }, ["action"])
    risk = READ

    def risk_for(self, args: dict[str, Any]) -> str:
        if args.get("action") != "start" or args.get("kind") != "command":
            return READ
        from alice.tools.shell import is_dangerous

        return DANGER if is_dangerous(str(args.get("target") or "")) else EXEC  # as run_command would rate it

    def summary(self, args: dict[str, Any]) -> str:
        return f"{args.get('action')} {args.get('kind') or ''} {str(args.get('target') or '')[:60]}".strip()

    def run(self, ctx: ToolContext, action: str, kind: str = "", target: str = "", pattern: str = "", note: str = "",
            minutes: int = 30, every: int = 30, once: bool = True, id: int = 0) -> ToolResult:  # noqa: A002
        reg = _registry(ctx)
        if action == "list":
            live = [w for w in reg.values() if not w.stop.is_set()]
            return ToolResult("\n".join(w.describe() for w in live) or "no watches running")
        if action == "stop":
            w = reg.get(int(id or 0))
            if w is None:
                raise ToolError(f"no watch #{id}")
            w.stop.set()
            w.state = "stopped"
            return ToolResult(f"#{w.id} stopped")
        if action != "start":
            raise ToolError(f"unknown action: {action}")
        if kind not in ("process", "file", "command"):
            raise ToolError("kind: process | file | command")
        try:
            rx = re.compile(pattern, re.I | re.M) if pattern else None
        except re.error as e:
            raise ToolError(f"invalid pattern: {e}") from e
        if rx is None and kind != "process":
            raise ToolError("file and command need pattern")
        minutes = max(1, min(int(minutes or 30), MAX_MINUTES))
        w = Watcher(next(_ids), kind, str(target), pattern, note, time.time() + minutes * 60,
                    every=max(5.0, float(every or 30)), once=bool(once))
        src = self._source(ctx, w)
        reg[w.id] = w
        threading.Thread(target=_loop, args=(w, src, rx, _deliver(ctx)), daemon=True,
                         name=f"alice-monitor-{w.id}").start()
        what = f"when /{pattern}/ shows up" if pattern else "when the process ends"
        return ToolResult(f"Watch #{w.id} started: {kind} {target[:80]} — a message comes to this chat {what} "
                          f"(at most {minutes} min). You can move on to other work without waiting.")

    @staticmethod
    def _source(ctx: ToolContext, w: Watcher) -> Callable[[], tuple[str, bool]]:
        """Reader that returns (new text, whether the source has ended)."""
        if w.kind == "process":
            try:
                proc = ctx.state.get("bg_procs", {})[int(w.target)]
            except (KeyError, ValueError) as e:
                raise ToolError(f"there is no background process {w.target} (start it with run_command background=true)") from e
            if proc.notify:
                w.gives_back = lambda: setattr(proc, "notify", True)
            proc.notify = False  # this watch tells the chat when the process ends
            # From the start of the log: a quick process has written, and may have ended, before the watch begins. One
            # that was moved to the background has its stderr in a file of its own.
            logs: list[tuple[Path, list[int]]] = [(p, [0]) for p in (proc.log, proc.err) if p]

            def read_proc() -> tuple[str, bool]:
                ended = proc.popen.poll() is not None  # before the read: what is written up to the end is then in it
                before = [pos[0] for _log, pos in logs]
                text = "".join(_tail(log, pos) for log, pos in logs for _n in range(CHUNKS))
                return text, ended and all(pos[0] - b < CHUNK * CHUNKS for (_log, pos), b in zip(logs, before, strict=True))

            return read_proc
        if w.kind == "file":
            path = ctx.resolve(w.target)
            if not path.parent.exists():
                raise ToolError(f"folder not found: {path.parent}")
            pos = [path.stat().st_size if path.exists() else 0]  # only what is written from now on

            def read_file() -> tuple[str, bool]:
                return _tail(path, pos), False

            return read_file
        from alice import sandbox
        from alice.tools.shell import shell_argv

        cwd = str(ctx.cwd)
        argv, env = sandbox.prepared(shell_argv(w.target), Path(cwd), ctx, dict(os.environ))
        last = [0.0]
        timeouts = [0]
        before: list[set[str]] = [set()]  # the lines of the last run

        def run_cmd() -> tuple[str, bool]:
            if time.monotonic() - last[0] < w.every:
                return "", False
            last[0] = time.monotonic()
            try:
                r = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, timeout=min(120, w.every * 4),
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as e:
                w.problem = f"the command could not be started: {e}"
                return "", False
            except subprocess.TimeoutExpired as e:
                timeouts[0] += 1
                if timeouts[0] >= TIMEOUTS:
                    w.problem = f"the command did not finish within {e.timeout:.0f} s, {timeouts[0]} times in a row"
                return "", False
            timeouts[0] = 0
            if r.returncode in (126, 127) or b"CommandNotFoundException" in r.stderr:  # the shell didn't find or run it
                why = r.stderr.decode("utf-8", errors="replace").strip()[-300:]
                w.problem = f"the command could not be started: {why or f'exit code {r.returncode}'}"
            text = (r.stdout + r.stderr).decode("utf-8", errors="replace")
            if w.once:
                return text, False
            lines = text.splitlines(keepends=True)  # the same answer in every round is no news
            fresh = "".join(ln for ln in lines if ln not in before[0])
            before[0] = set(lines)
            return fresh, False

        return run_cmd


def _tail(path: Path, pos: list[int]) -> str:
    try:
        size = path.stat().st_size
    except OSError:
        return ""
    if size < pos[0]:  # file was rewritten from the beginning
        pos[0] = 0
    if size == pos[0]:
        return ""
    with open(path, "rb") as f:
        f.seek(pos[0])
        data = f.read(min(size - pos[0], CHUNK))
    pos[0] += len(data)
    return data.decode("utf-8", errors="replace")


def _loop(w: Watcher, read: Callable[[], tuple[str, bool]], rx: re.Pattern[str] | None,
          deliver: Callable[[str], Any]) -> None:
    head = f"[Watch #{w.id}] {w.kind} {w.target[:80]}"
    tail = f"\nNote: {w.note}" if w.note else ""
    buffer = ""
    last_sent = 0.0
    pending: list[str] = []
    told = False
    while not w.stop.is_set():
        text, ended = read()
        if text:
            buffer += text
            if rx is not None:
                lines = [ln for ln in buffer.splitlines() if rx.search(ln)]
                if lines:
                    w.hits += len(lines)
                    pending += lines[-10:]
                    buffer = ""
            buffer = buffer[-20_000:]  # after the search: a match in a lot of output at once must not be lost
        timed_out = time.time() > w.deadline
        # Frequent matches are batched together; whatever is still waiting goes out before the watch ends.
        # A watch that ends is marked ended before its last message goes out, so whoever reacts to that message
        # (the model, a list call) never sees it still running (#1534).
        if pending and (w.once or ended or timed_out or time.monotonic() - last_sent > 30):
            if w.once:
                w.state = "matched"
                w.stop.set()
                w.give_back()
            deliver(f"{head}: /{w.pattern}/ seen.\n" + "\n".join(pending[-10:]) + tail)
            pending, last_sent = [], time.monotonic()
            if w.once:
                return
        if w.problem and not w.hits and not told:
            told = True
            deliver(f"{head}: {w.problem}. The watch goes on; if the command is wrong, stop it (id={w.id}).{tail}")
        if ended:
            w.state = "process ended"
            w.stop.set()
            out = "\n".join(buffer.splitlines()[-15:])
            missed = rx is not None and not w.hits
            deliver(f"{head}: process ended" + (" (pattern not seen)" if missed else "") + f".\n{out}{tail}")
            return
        if timed_out:
            w.state = "time ran out"
            w.stop.set()
            w.give_back()
            seen = f"{w.hits} matches" if w.hits else f"/{w.pattern}/ not seen"
            deliver(f"{head}: time ran out, {seen}.{tail}")
            return
        w.stop.wait(1.0)
    w.give_back()  # stopped by the user or the model


TOOLS: list[Tool] = [Monitor()]
