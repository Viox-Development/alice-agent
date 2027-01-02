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
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any

from alice import hook_http, hook_programs, hook_runs
from alice.hook_shell import for_cmd
from alice.i18n import _

log = logging.getLogger(__name__)
CAN_BLOCK = ("UserPromptSubmit", "PreToolUse", "Stop")
TELLS = ("TaskEnd", "SubagentStop", "Watch", "PermissionRequest", "SessionEnd")  # never waited for
EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", *TELLS)
BLOCK = 2  # Same as Claude Code: 2 = block / give feedback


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
        except re.error:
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


def _read_hooks_file() -> dict[str, Any]:
    from alice.config import alice_home

    path = alice_home() / "hooks.toml"
    if not path.is_file():
        return {}
    try:
        import tomllib

        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001 - a broken file must not stop ALICE
        return {}
    return data.get("hooks", data) if isinstance(data, dict) else {}


def hooks_path() -> Path:
    from alice.config import alice_home

    return alice_home() / "hooks.toml"


def _stamp() -> tuple[float, int]:
    try:
        st = hooks_path().stat()
        return st.st_mtime, st.st_size
    except OSError:
        return 0.0, 0


def _parse(data: Any) -> list[Hook]:
    hooks: list[Hook] = []
    if not isinstance(data, dict):  # hooks = 5 in hooks.toml raised on every tool call
        return hooks
    for event in EVENTS:
        rows = data.get(event) or []
        if isinstance(rows, dict):  # [hooks.Stop] written as one table instead of [[hooks.Stop]]
            rows = [rows]
        if not isinstance(rows, list):  # Stop = 3: skip it, the other events still work
            continue
        for h in rows:
            http = isinstance(h, dict) and h.get("type") == "http"
            if isinstance(h, dict) and str(h.get("url" if http else "command", "")).strip():
                on_failure = "block" if str(h.get("on_failure", "")).lower() == "block" else "ignore"
                try:  # A value like timeout = "30s" must not crash all hooks (and every tool call)
                    timeout = float(h.get("timeout", 30))
                except (TypeError, ValueError):
                    timeout = 30.0
                fields = h.get("fields")
                how = {"url": str(h["url"]).strip(), "format": str(h.get("format") or "json"),
                       "fields": tuple(map(str, fields if isinstance(fields, list) else [fields] if fields else []))
                       } if http else {}
                hooks.append(Hook(event, "" if http else str(h["command"]), str(h.get("matcher", "") or ""), timeout, on_failure,
                                  h.get("background") is True and event not in CAN_BLOCK, **how))
    return hooks


def file_hooks() -> list[Hook]:
    """Only the hooks in ~/.alice/hooks.toml (the ones that can be added or removed from the UI or chat)."""
    return _parse(_read_hooks_file())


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
    tmp.replace(p)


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
        except re.error as e:
            raise ValueError(f"matcher is not a valid regex: {e}") from e
    h = Hook(event, command.strip(), matcher.strip(), max(1.0, min(float(timeout), 600.0)),
             "block" if on_failure == "block" else "ignore", background,
             url.strip(), tuple(fields), format if url else "json")
    rows = file_hooks()
    i = len(rows) if at is None else max(0, min(int(at), len(rows)))
    _save(rows[:i] + [h] + rows[i:])
    return h


def remove_hook(index: int) -> Hook:
    rows = file_hooks()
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
        self._cfg_hooks: list[Hook] | None = None  # Set up via from_config: refreshed when hooks.toml changes
        self._stamp = (0.0, 0)
        self.tell: Callable[[str], Any] | None = None  # says something to the user in this chat

    @classmethod
    def from_config(cls, cfg, cwd: Path | None = None) -> "Hooks":
        self = cls([], cwd, cfg)
        self._cfg_hooks = _parse((getattr(cfg, "data", None) or {}).get("hooks") or {})
        self._reload()
        return self

    def _reload(self) -> None:
        if self._cfg_hooks is None:
            return
        stamp = _stamp()
        if stamp == self._stamp and self.hooks:
            return
        self._stamp = stamp
        self.hooks = self._cfg_hooks + file_hooks()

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
