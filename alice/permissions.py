"""Permission modes.

plan : read/research only; anything that changes files, runs commands or touches the screen is denied
ask  : everything except reading asks for confirmation
auto : dangerous commands (rm -r, format, registry, shutdown...), writes to system folders and messages
       sent to others (send: Discord/WhatsApp/e-mail) ask for confirmation; everything else
       (file editing, commands, mouse/keyboard) is allowed
yolo : never asks

Permanent rules (like allow/deny in Claude Code), in config.toml and in the project's .alice/permissions.toml:
  [permissions]
  allow = ["run_command(git status*)", "run_command(npm test*)", "edit_file(src/*)"]
  ask   = ["run_command(git push*)"]
  deny  = ["run_command(*rm -rf*)", "write_file(*.env)", "mcp__github__delete_*"]
Format: "tool" or "tool(pattern)". The tool name may contain *. The pattern (case-insensitive, fnmatch) is checked
against the tool's main argument: command, path, url, target, app, action or query (the first one found). deny and ask
rules are also checked against every other path the call names ("paths", "destination", the files in a patch), so
"*(secrets/*)" also stops apply_patch, a multi-file file_ops and a move into the folder. deny applies in every mode (yolo included); ask always asks except in yolo; allow grants permission without asking (it does not
override plan mode). A dangerous action is only allowed by a rule with a pattern: a bare "run_command" does not let
rm -r through by itself. And when external content has been read in the current turn, a rule without a pattern does not
pass command execution, writes outside the project or sending messages without asking either.
An allow rule for a command covers that command alone, or a chain whose other parts are allowed too or only read:
"run_command(git status*)" is no yes to "git status; rm x". A relative path in a project's own rules means that project.
deny and ask rules for run_command also hold for the other tools that start a command (preview, test_run, monitor).
"""

from __future__ import annotations

import fnmatch
import json
import math
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alice import permission_file
from alice.toml_file import NotSaved
from alice.tools.base import DANGER, EXEC, NETWORK, READ, SEND, WRITE, Tool, ToolContext

MODES = ("plan", "ask", "auto", "yolo")

SYSTEM_DIRS_WIN = [r"c:\windows", r"c:\program files", r"c:\program files (x86)", r"c:\programdata\microsoft"]
# macOS: /etc and /var are links into /private, and callers check resolved paths, so "/etc/hosts" arrives as
# "/private/etc/hosts" there (it was not recognized as a system path and auto mode allowed writing it).
SYSTEM_DIRS_POSIX = ["/etc", "/usr", "/bin", "/sbin", "/boot", "/lib", "/lib64", "/var/lib", "/System", "/Library",
                     "/private/etc", "/private/var/db", "/var/db"]


def is_system_path(p: Path) -> bool:
    s = str(p)
    if sys.platform == "win32":
        low = s.lower()
        return any(low == d or low.startswith(d + "\\") for d in SYSTEM_DIRS_WIN)
    return any(s == d or s.startswith(d + "/") for d in SYSTEM_DIRS_POSIX)


def _confirm_outward(ctx: ToolContext) -> bool:
    cfg = getattr(ctx, "config", None)
    agent = getattr(cfg, "agent", None) or {}
    return bool(agent.get("confirm_outward", True)) if isinstance(agent, dict) else True


PRIMARY_ARGS = ("command", "path", "url", "target", "app", "action", "query")
_project_cache = permission_file.projects


def primary_arg(args: dict[str, Any]) -> str:
    for k in PRIMARY_ARGS:
        v = args.get(k)
        if v not in (None, ""):
            return str(v)
    return ""


def parse_rule(rule: str) -> tuple[str, str | None]:
    rule = rule.strip()
    if rule.endswith(")") and "(" in rule:
        name, spec = rule[:-1].split("(", 1)
        return name.strip(), spec.strip()
    return rule, None


def _path_forms(raw: str, cwd: Path | None) -> list[str]:
    """Forms of a path argument to compare against a rule: the resolved absolute path and (if inside the project)
    the path relative to the project. The raw text is added only if it does not contain "..". Previously only the raw
    text was checked: the "edit_file(gizli/*)" ban was bypassed with "./gizli/a" or an absolute path, and the
    "edit_file(src/*)" allow permitted writing to "src/../../dışarı"; a relative rule written with "bu projede hep
    izin ver" (always allow in this project) also never matched a call that came with an absolute path."""
    out = []
    if ".." not in Path(raw).parts:
        out.append(raw)
    if cwd is not None:
        try:
            base = Path(cwd).resolve()
            p = Path(raw).expanduser()
            full = (p if p.is_absolute() else base / p).resolve()
            out.append(str(full))
            if full != base and _inside(full, base):
                out.append(str(full.relative_to(base)))
        except (OSError, ValueError, RuntimeError):
            pass  # a path that can't be resolved is skipped
    return out


def _in_project(raw: str, cwd: Path | None) -> list[str]:
    """The path relative to the project; [] when it is outside."""
    if cwd is None:
        return []
    try:
        base = Path(cwd).resolve()
        full = (base / Path(raw).expanduser()).resolve()
        return [str(full.relative_to(base))] if full != base and _inside(full, base) else []
    except (OSError, ValueError, RuntimeError):
        return []


def _other_paths(args: dict[str, Any]) -> list[str]:
    """Paths a call names besides "path": the "paths" list, a move/copy "destination" and the files in a patch text.
    Only the main argument used to be checked, so a deny rule like "*(secrets/*)" did not stop apply_patch (it has no
    "path"), file_ops with a "paths" list, or a move whose destination was in the folder."""
    if args.get("command") not in (None, ""):
        return []
    out: list[str] = []
    paths = args.get("paths")
    if isinstance(paths, list):
        out += [p for p in paths if isinstance(p, str) and p]
    dest = args.get("destination")
    if isinstance(dest, str) and dest:
        out.append(dest)
    if isinstance(args.get("patch"), str) and args["patch"]:
        out += _write_targets({"patch": args["patch"]})
    return list(dict.fromkeys(out))


_HARMLESS_REDIRECT = re.compile(r"(?i)(?<!\S)(?:[12*]?>&[12]|[12*&]?>\s*(?:/dev/null|\$null|nul)(?=[\s;&|)]|$))")


def command_parts(command: str) -> list[str] | None:
    """The commands of a chain (&& || ; | & and new lines, outside quotes). None when they can't be told apart for sure:
    a command inside a command, a redirect into a file, quotes that the shells read differently."""
    text = _HARMLESS_REDIRECT.sub(" ", command)
    parts, now, quote, i = [], "", "", 0
    while i < len(text):
        ch = text[i]
        if ch in "\"'" and i and text[i - 1] in "\\`":
            return None  # an escaped quote ends the text in one shell and not in the other
        if quote:
            if ch == quote:
                quote = ""
            elif quote == '"' and (ch == "`" or text.startswith("$(", i)):
                return None
            now += ch
        elif ch in "\"'":
            quote = ch
            now += ch
        elif ch in ";|&\n\r":
            parts.append(now)
            now = ""
        elif ch in "`<>(){}":
            return None
        else:
            now += ch
        i += 1
    if quote:
        return None
    return [p.strip() for p in (*parts, now) if p.strip()]


def _command_allowed(command: str, patterns: list[str]) -> bool:
    """Do these allow patterns cover the whole command? One that starts with "*", or names it word for word, is taken as
    it is; else every part of the chain is covered by one of them, or only reads (and no key file), and at least one is."""
    low = command.replace("\\", "/").lower()
    pats = [p.replace("\\", "/").lower() for p in patterns]
    if any(fnmatch.fnmatchcase(low, p) for p in pats if p.startswith("*") or low == p):
        return True
    parts = command_parts(command)
    if not parts:
        return False
    from alice.tools.shell import read_only_parts

    covered = [any(fnmatch.fnmatchcase(x.replace("\\", "/").lower(), p) for p in pats) for x in parts]
    return any(covered) and all(ok or (read_only_parts(x) is not None and not _SECRET_NAMES_RX.search(x))
                                for ok, x in zip(covered, parts))


def rule_matches(rule: str, tool_name: str, args: dict[str, Any], cwd: Path | None = None,
                 every_path: bool = False) -> bool:
    """every_path: also match when any other path the call names fits the pattern (deny and ask rules). allow rules
    keep checking the main argument alone, so this never widens what they let through."""
    name, spec = parse_rule(rule)
    if not fnmatch.fnmatchcase(tool_name, name):
        return False
    if spec is None:
        return True
    raw = primary_arg(args)
    is_path = args.get("command") in (None, "") and args.get("path") not in (None, "")  # is the main argument a path?
    if args.get("command") not in (None, "") and not every_path:
        return _command_allowed(raw, [spec])
    values = _path_forms(raw, cwd) if is_path else [raw]
    if args.get("command") not in (None, ""):
        values += command_parts(raw) or []  # "cd x && rm y" is stopped by "rm *" too
    pattern = spec.replace("\\", "/").lower()
    if pattern.startswith("./"):  # inside the project, whatever way the call names the file
        pattern = pattern[2:]
        if is_path:
            values = _in_project(raw, cwd)
    if any(fnmatch.fnmatchcase(v.replace("\\", "/").lower(), pattern) for v in values):
        return True
    if not every_path:
        return False
    return any(fnmatch.fnmatchcase(v.replace("\\", "/").lower(), pattern)
               for p in _other_paths(args) for v in _path_forms(p, cwd))


def _trust_path() -> Path:
    from alice.config import alice_home

    return alice_home() / "trusted-permissions.json"


def _digest(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _trusted(path: Path, text: str) -> bool:
    try:
        data = json.loads(_trust_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get(str(path.resolve())) == _digest(text)


def _trust(path: Path, text: str) -> None:
    """This content was written by ALICE itself (with the user's approval): its allow rules are valid."""
    tp = _trust_path()
    try:
        data = json.loads(tp.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[str(path.resolve())] = _digest(text)
    try:
        tp.parent.mkdir(parents=True, exist_ok=True)
        tp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    except OSError:
        pass  # trust is asked again next time


def project_rules(cwd: Path | None, include_untrusted: bool = False) -> dict[str, list[str]]:
    """<project>/.alice/permissions.toml (allow/ask/deny, with or without a [permissions] header).

    The file lives inside the project: a cloned repo, or a command in the sandbox, could write `allow = ["*(*)"]`
    and bypass all confirmations. So allow rules are valid only while the file is in the form ALICE wrote it (the one
    the user approved with "bu projede hep izin ver" (always allow in this project)). A digest of the content is kept
    in ~/.alice/trusted-permissions.json. The allow rules of a file changed by hand or from outside are ignored
    (listed with include_untrusted). ask and deny are always valid since they only tighten. What holds when something in
    the file can't be read: alice/permission_file.py."""
    got = permission_file.project(cwd)
    if not got.rules and not got.stamp[0]:
        return {}
    allow = got.rules.allow if got.rules.trusted or include_untrusted else ()
    return {"allow": list(allow), "ask": list(got.rules.ask), "deny": list(got.rules.deny)}


def project_rules_trusted(cwd: Path | None) -> bool:
    """Are the allow rules in the project valid? (True if there is no file, or if ALICE wrote it.)"""
    rules = project_rules(cwd, include_untrusted=True)
    return not rules.get("allow") or project_rules(cwd).get("allow") == rules.get("allow")


_WRITING = threading.RLock()


def _change_project_rules(cwd: Path, change: Callable[[], dict[str, list[str]] | None]) -> Path | None:
    """Write what change() makes of the rules in the file, None: nothing. Raises NotSaved when the file holds something
    that couldn't be read, since it is written anew as a whole."""
    def arr(items: list[str]) -> str:  # DEL is the one character that JSON leaves as it is and TOML forbids
        return "[" + ", ".join(json.dumps(i, ensure_ascii=False).replace("\x7f", "\\u007f") for i in items) + "]"

    path = Path(cwd) / ".alice" / "permissions.toml"
    with _WRITING:
        for _attempt in range(5):
            got = permission_file.project(cwd)
            if got.problems:
                raise NotSaved(got.text)
            rules = change()
            if rules is None:
                return None
            lists = [list(rules.get(k) or []) for k in permission_file.KINDS]
            text = ("# ALICE izin kuralları (bu proje). Biçim: alice/permissions.py\n"
                    "# Elle değiştirilirse allow kuralları ALICE'te tekrar onaylanana kadar yok sayılır.\n[permissions]\n"
                    + "".join(f"{k} = {arr(items)}\n" for k, items in zip(permission_file.KINDS, lists)))
            path.parent.mkdir(parents=True, exist_ok=True)

            def put(text: str = text) -> None:
                _atomic_write(path, text)
                _trust(path, text)

            value = permission_file.Rules(*map(tuple, lists), trusted=True)
            if _project_cache.write(path, value, put, got.stamp):
                return path
    raise OSError(f"{path} keeps changing")


def trust_project_rules(cwd: Path) -> bool:
    """The user approved the rules in the project (written by hand or from outside): treat them as valid as they are."""
    return _change_project_rules(cwd, lambda: project_rules(cwd, include_untrusted=True) or None) is not None


_INTERPRETERS = frozenset({"python", "python3", "py", "node", "deno", "bun", "ruby", "perl", "php", "bash", "sh", "zsh", "cmd",
                           "powershell", "pwsh", "wsl", "npx", "uvx", "env", "sudo", "xargs"})


def suggest_rule(tool: Tool, args: dict[str, Any], cwd: Path | None = None) -> str:
    """The rule written when the user picks "bu projede hep izin ver" (always allow in this project): narrow but useful.
    For a command, the first two words ("git status*"); for file tools, the file's folder;
    for others, the tool's name."""
    name = tool.name
    if "command" in args and args.get("command"):
        words = str(args["command"]).split()
        if re.split(r"[\\/]", words[0].strip("\"'").lower())[-1].removesuffix(".exe") in _INTERPRETERS and len(words) > 1:
            # "python*" would be every program there is: this script, or this very line
            return f"{name}({' '.join(words[:2])}*)" if re.search(r"\.\w+$", words[1]) else f"{name}({args['command']})"
        head = " ".join(words[:2]) if len(words) > 1 and not words[1].startswith(("-", "/", "\\", ".")) else words[0]
        return f"{name}({head}*)"
    if args.get("path"):
        p = Path(str(args["path"]))
        try:
            base = cwd.resolve() if cwd else None
            full = (base / p).resolve() if base and not p.is_absolute() else p.resolve()
        except (ValueError, OSError):
            return f"{name}({str(p).replace(chr(92), '/')})"
        if base is None or not _inside(full, base):
            return f"{name}({str(full).replace(chr(92), '/')})"  # outside the project: that file, not its folder
        folder = str(full.parent.relative_to(base)).replace("\\", "/")
        return f"{name}({'./' if folder in ('', '.') else folder.rstrip('/') + '/'}*)"
    return name


def persist_allow(cwd: Path, rule: str) -> Path:
    """Add the rule to the allow list of <project>/.alice/permissions.toml (not added again if already there)."""
    def add() -> dict[str, list[str]]:
        # Unapproved (external) allow rules are dropped here too: a single user approval must not launder them.
        rules = dict(project_rules(cwd))
        rules["allow"] = list(dict.fromkeys([*rules.get("allow", []), rule]))
        return rules

    return _change_project_rules(cwd, add) or Path(cwd)


HISTORY_MAX = 2000  # lines: the permission-answer history is capped at this many
_HISTORY_LOCK = threading.Lock()


def history_path() -> Path:
    from alice.config import alice_home

    return alice_home() / "permission-history.jsonl"


def record_answer(tool: Tool, args: dict[str, Any], cwd: Path | None, risk: str, answer: str) -> None:
    """Record the permission asked and the answer: the "artık sorma" (stop asking) suggestion
    for always-approved tasks comes from this."""
    import time

    row = {"ts": round(time.time()), "tool": tool.name, "rule": suggest_rule(tool, args, cwd), "risk": risk,
           "answer": answer, "cwd": str(cwd or "")}
    p = history_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    # When two chats wrote answers at the same time, read-modify-write deleted one of the lines: lock + os.replace
    # from a temp file (a half-written file is never read).
    with _HISTORY_LOCK:
        try:
            lines = p.read_text(encoding="utf-8").splitlines()[-(HISTORY_MAX - 1):]
        except OSError:
            lines = []
        _atomic_write(p, "\n".join(lines + [json.dumps(row, ensure_ascii=False)]) + "\n")


def _atomic_write(path: Path, text: str) -> None:
    import os
    import tempfile
    import time

    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows: the target is open in another process at that moment
                if attempt == 4:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def suggestions(cwd: Path | None = None, min_yes: int = 3) -> list[dict[str, Any]]:
    """Suggestions from the history: rules approved at least min_yes times, never rejected, not dangerous or sent to
    others, and not yet allowed. If cwd is given, only those asked in that project."""
    try:
        text = history_path().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    stats: dict[str, dict[str, Any]] = {}
    for ln in text.splitlines():
        # A broken or half-written line, or a record without a "rule": skip it, don't drop all suggestions.
        try:
            r = json.loads(ln) if ln.strip() else None
            if not isinstance(r, dict) or not isinstance(r.get("rule"), str) or not r["rule"]:
                continue
            if cwd is not None and r.get("cwd") and Path(str(r["cwd"])) != Path(cwd):
                continue
            ts = int(r.get("ts") or 0)
        except (ValueError, TypeError):
            continue
        s = stats.setdefault(r["rule"], {"rule": r["rule"], "tool": str(r.get("tool") or ""), "yes": 0, "no": 0,
                                         "risky": False, "last": 0})
        s["yes" if r.get("answer") in ("y", "a", "p") else "no"] += 1
        s["risky"] = s["risky"] or r.get("risk") in (DANGER, SEND)
        s["last"] = max(s["last"], ts)
    have = set(project_rules(cwd).get("allow", [])) if cwd is not None else set()
    out = [s for s in stats.values() if s["yes"] >= min_yes and not s["no"] and not s["risky"] and s["rule"] not in have]
    return sorted(out, key=lambda s: (-s["yes"], -s["last"]))


def remove_project_rule(cwd: Path, kind: str, rule: str) -> bool:
    """Delete a rule from the project's .alice/permissions.toml (the "Asistan" tab in the app)."""
    def without() -> dict[str, list[str]] | None:
        trusted = project_rules_trusted(cwd)
        rules = dict(project_rules(cwd, include_untrusted=True))
        if kind not in ("allow", "ask", "deny") or rule not in (rules.get(kind) or []):
            return None
        rules[kind] = [r for r in rules[kind] if r != rule]
        if not trusted:
            rules["allow"] = []  # deleting must not make unapproved allow rules valid
        return rules

    return _change_project_rules(cwd, without) is not None


def _project_scoped(rule: str) -> str:
    """An allow rule of a project as it holds there: "write_file(*)", which "always in this project" wrote for a file in
    the project's top folder, let the tool write anywhere on the computer."""
    name, spec = parse_rule(rule)
    if spec is None or spec.startswith(("./", "/", "~")) or re.match(r"[A-Za-z]:|\\\\", spec) or "://" in spec:
        return rule
    return f"{name}(./{spec})" if spec.startswith("*") and not fnmatch.fnmatchcase("run_command", name) else rule


class Permissions:
    def __init__(self, mode: str = "auto", rules: dict[str, list[str]] | None = None):
        if mode not in MODES:
            raise ValueError(f"invalid permission mode: {mode}")
        self.before_plan: str | None = None  # the mode before plan mode: exit_plan_mode returns to it after approval
        self._mode = mode
        self.always_allow: set[str] = set()
        self.in_doubt: set[tuple[str, Any]] = set()  # tools with "Always allow in this session" on a question of doubt(), and for which file
        self.read_only = False  # a background task that may only read: like plan mode, nothing at all is written
        self.rules = rules  # None: config.toml [permissions] + the project's .alice/permissions.toml

    @property
    def mode(self) -> str:
        return self._mode

    @mode.setter
    def mode(self, value: str) -> None:
        if value == "plan" and self._mode != "plan":
            self.before_plan = self._mode
        self._mode = value

    def rules_for(self, ctx: ToolContext) -> dict[str, list[str]]:
        if self.rules is not None:
            return self.rules
        base = permission_file.config(getattr(ctx, "config", None)).rules._asdict()
        from alice import workspace

        proj = {} if workspace.active() else dict(project_rules(getattr(ctx, "cwd", None)))
        proj["allow"] = [_project_scoped(r) for r in proj.get("allow", [])]
        return {k: [*base[k], *proj.get(k, [])] for k in ("allow", "ask", "deny")}

    def files(self, ctx: ToolContext) -> list[permission_file.RuleFile]:
        """The files the rules come from, with what is wrong in them."""
        from alice import workspace

        if self.rules is not None:
            return []
        project = [] if workspace.active() else [permission_file.project(getattr(ctx, "cwd", None))]
        return [permission_file.config(getattr(ctx, "config", None)), *project]

    def doubt(self, tool: Tool, args: dict[str, Any], ctx: ToolContext) -> bool:
        """May a rule that can't be read be about this call? Then the user is asked, and nobody else (only_user)."""
        if callable(lost := getattr(tool, "limits_lost", None)) and lost():
            return True  # a tool ALICE wrote, whose limits are in a damaged file (alice/selftools.py)
        try:
            risk = tool.risk_for(args)
            files = self.files(ctx)
            if (tool.name, self._stamps(files)) in self.in_doubt and risk != DANGER:
                return False
            if any(f.unsure and (risk != READ or _changes(tool, args) or not f.readable and primary_arg(args)) for f in files):
                return True
            unclear = [rule for f in files for rule in f.rules.unclear]
            return any(rule_matches(rule, name, a, getattr(ctx, "cwd", None), every_path=True)
                       for name, a in self._calls(tool, args, ctx) for rule in unclear) if unclear else False
        except Exception:  # noqa: BLE001 - a weird argument: with a file that can't be read, rather one question more
            return any(f.unsure or f.rules.unclear for f in self.files(ctx))

    @staticmethod
    def _stamps(files: list[permission_file.RuleFile]) -> Any:
        return tuple(f.stamp for f in files)

    def files_now(self, ctx: ToolContext) -> Any:
        """Which version of the files a question is about."""
        return self._stamps(self.files(ctx))

    def allow_in_doubt(self, name: str, version: Any) -> None:
        """"Always allow in this session" on such a question holds until one of the files changes."""
        self.in_doubt.add((name, version))

    @staticmethod
    def _calls(tool: Tool, args: dict[str, Any], ctx: ToolContext) -> list[tuple[str, dict[str, Any]]]:
        """The call, and the shell command it starts: a limit for run_command holds for that too."""
        calls = [(tool.name, args)]
        if tool.name in _SHELL_ARG or tool.name == "wake":
            shell = _shell_call(tool.name, args, EXEC, ctx)
            if shell and shell["command"]:
                calls.append(("run_command", shell))
        return calls

    @staticmethod
    def _risky_after_untrusted(tool: Tool, args: dict[str, Any], risk: str, ctx: ToolContext) -> bool:
        """Actions that need confirmation in a turn where external content was read: sending messages, running
        commands outside the sandbox, opening programs that may have come with it, writing outside the working folder."""
        shell = _shell_call(tool.name, args, risk, ctx)
        if shell is not None and tool.name == "wake":
            return True  # it runs later, outside the sandbox
        if shell is not None:
            from alice import sandbox

            # sandboxed: cannot write outside the project, but its network is open; read-only (git status, Get-Content a
            # file): nothing to stop
            if sandbox.usable(ctx, shell):
                return _sends_from_sandbox(f"{shell.get('command') or ''}\n{shell.get('python') or ''}", ctx)
            return not _read_only_run(shell, ctx)
        if _on_far_server(args):
            return True
        if risk == SEND or tool.name == "process_kill" or "command" in args:
            return True
        if risk != READ and any(args.get(k) for k in ("code", "script", "script_path", "js")):
            return True  # code it writes runs outside the sandbox (make_tool, blender, workflow)
        if risk == EXEC and not _starts_nothing_new(tool.name, args):
            return True  # by what the call does, not by how its argument is called: "target" can be a command as well
        if _opens_program(tool.name, args, ctx):
            return True  # a program or script that may have come with what was read
        if tool.name == "browser" and args.get("action") in ("eval", "download"):
            return True  # script in the user's own browser (their sign-ins), or a file from the web onto the disk
        if (tool.name == "git" and args.get("action") == "push") or (tool.name == "github" and risk != READ):
            return True  # the code, comments and issues go out to GitHub
        if (tool.name.startswith("mcp__") and risk in (WRITE, EXEC) and not _mcp_page_action(tool.name)) or (
                type(tool).__name__ == "ConnectTool" and risk == WRITE):
            return True  # acts on an outside service (an issue, a message, a file there)
        if tool.name == "generate_image" and args.get("images"):
            return True  # local pictures would go to an image provider: ask when the request may be external content's
        if tool.name == "http_request" and (str(args.get("method") or "GET").upper() not in ("GET", "HEAD")
                                            or _ENV_TEMPLATE.search(json.dumps(args, default=str))
                                            or _request_carries_data(args)):
            return True  # a body, or a key put in by ${env:..}, would go to a host external content may have named
        links = ("url", "urls", "target") if tool.name == "windows" else ("url", "urls")
        if any(_carries_data(str(v)) for k, v in args.items() if k in links and v):
            return True  # data packed into a link (query, path or subdomain) is a way out for what was read
        if risk == WRITE and _writes_what_runs_later(args, ctx):
            return True  # hooks and .git/config run later: `git commit` or `git status` would run what was put there
        if tool.name == "http_request" and risk == WRITE and _plain_download(args, ctx):
            return False
        if risk == WRITE:
            # Every path the call writes to (_write_targets), whatever its argument is called.
            # A prefix comparison counted C:\proje2 as inside C:\proje; the check now uses the folder boundary.
            try:
                roots = _work_roots(ctx)
                return any(not any(_inside(ctx.resolve(p), r) for r in roots) for p in _write_targets(args))
            except (OSError, ValueError, AttributeError, TypeError):
                return True
        return False

    def matching_rule(self, tool: Tool, args: dict[str, Any], ctx: ToolContext, kind: str) -> str | None:
        rules, cwd = self.rules_for(ctx).get(kind, []), getattr(ctx, "cwd", None)
        calls = [(tool.name, args)] if kind == "allow" else self._calls(tool, args, ctx)
        for rule in rules:
            try:
                if any(rule_matches(rule, name, a, cwd, every_path=kind != "allow") for name, a in calls):
                    return rule
            except Exception:  # noqa: BLE001 - a weird argument must not break the rule
                continue
        if kind == "allow" and isinstance(args.get("command"), str) and args["command"]:
            # "npm run lint && npm test", each allowed by its own rule
            mine = [(r, spec) for r in rules for name, spec in [parse_rule(r)]
                    if spec is not None and fnmatch.fnmatchcase(tool.name, name)]
            if len(mine) > 1 and _command_allowed(args["command"], [spec for _r, spec in mine]):
                return mine[0][0]
        return None

    def decide(self, tool: Tool, args: dict[str, Any], ctx: ToolContext) -> str:
        """Returns 'allow', 'ask' or 'deny'."""
        verdict = self._decide(tool, args, ctx)
        return "ask" if verdict == "allow" and self.doubt(tool, args, ctx) else verdict

    def _decide(self, tool: Tool, args: dict[str, Any], ctx: ToolContext) -> str:
        from alice import guard

        if self.matching_rule(tool, args, ctx, "deny"):
            return "deny"
        if self.mode == "yolo":
            return "allow"
        if self.matching_rule(tool, args, ctx, "ask"):
            return "ask"
        risk = tool.risk_for(args)
        if risk == READ and guard.tainted(ctx) and (_on_far_server(args) or _reads_secret(args, ctx)):
            return "ask"  # a key file read after external content is the first half of sending it away
        if risk == READ:
            return "deny" if (self.mode == "plan" or self.read_only) and _changes(tool, args) else "allow"
        if self.mode == "plan":
            return "allow" if risk == NETWORK else "deny"

        allowed = self.matching_rule(tool, args, ctx, "allow")
        if allowed and (risk != DANGER or parse_rule(allowed)[1] is not None):
            # A rule without a pattern ("run_command" alone) does not let command execution, writing outside the
            # project or sending messages through without asking in a tainted turn: an instruction from external content
            # would have opened every use of that tool. Rules with a pattern ("run_command(git status*)") stay valid
            # because they are narrow.
            if parse_rule(allowed)[1] is not None or not (
                    guard.tainted(ctx) and self._risky_after_untrusted(tool, args, risk, ctx)):
                return "allow"
        # External content was read in this turn: the instruction may have come from there. A session-long
        # "hep izin ver" (always_allow) does not override this: the user did not give that approval with injection in
        # mind (pattern allow rules above stay valid).
        if guard.tainted(ctx) and self._risky_after_untrusted(tool, args, risk, ctx):
            return "ask"
        if _own_safety(tool, args, ctx):  # her own settings are the user's: a narrow rule of theirs opens them, nothing else
            return "ask"
        if tool.name in self.always_allow and risk != DANGER:
            return "allow"
        if self.mode == "ask":
            return "ask"
        # auto
        if risk == DANGER and _generated_cleanup(tool, args, ctx):
            return "allow"  # rm -rf build dist / node_modules inside a project: the next build makes them again
        if risk == DANGER:
            return "ask"
        if risk == SEND and _confirm_outward(ctx):
            return "ask"
        if risk == WRITE:
            try:
                if any(is_system_path(ctx.resolve(p)) for p in _write_targets(args)):
                    return "ask"
            except (OSError, ValueError):
                return "ask"
        return "allow"


# What a sandboxed command can carry out of the computer with: a program made for copying, or one that fetches given
# something to send. A plain `curl https://...`, `pip install` or a test run is none.
_COPIES_OUT = re.compile(r"(?i)(?<![\w./-])(scp|sftp|ssh|rsync|ftp|telnet|nc|ncat|netcat|socat|nslookup|dig|git\s+push|twine\s+upload|"
                         r"(npm|yarn|pnpm)\s+publish|gh\s+\w+\s+(create|upload|edit|comment))(?![\w.-])|\bimport\s+socket\b|smtplib|ftplib")
_FETCHES = re.compile(r"(?i)(?<![\w./-])(curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|start-bitstransfer|bitsadmin)(\.exe)?(?![\w.-])|"
                      r"webclient|httpclient|\burllib\b|\bhttp\.client\b|\bhttpx\b|\baiohttp\b|\bimport\s+requests\b|\brequests\.\w+\(|\bfetch\(")
_WITH_DATA = re.compile(r"(?i)(?<!\w)(-d|-F|-T|--data\S*|--form\S*|--json|--upload-file|--post-\w+|--body-\w+|-body|-infile|-method|-form|-X|"
                        r"--request|-headers?|-H)(?![\w-])|uploadstring|uploadfile|uploaddata|postasync|putasync|\bpost\(|\bput\(|data\s*=|"
                        r"json\s*=|files\s*=|\$\(|`|\$\{?\w|%\w+%|\|\s*(curl|wget)|\bf[\"']http|\bopen\(|read_text|\+")


def _sends_from_sandbox(text: str, ctx: Any) -> bool:
    from alice import sandbox

    if sys.platform != "win32" and not sandbox.network(ctx):
        return False
    return bool(_COPIES_OUT.search(text) or _FETCHES.search(text) and _WITH_DATA.search(text))


def _changes(tool: Any, args: dict[str, Any]) -> bool:
    changes = getattr(tool, "changes", None)
    try:
        return bool(changes(args)) if callable(changes) else False
    except Exception:  # noqa: BLE001 - arguments that make no sense: the tool itself says so
        return True


# What decides what ALICE may do: her settings and keys, her hooks, a project's rules.
_SAFETY_FILES = frozenset({"config.toml", ".env", "hooks.json", "hooks.toml", "permissions.toml", "trusted.json", "watches.json", "wakes.json"})
_SETS_IN_CODE = re.compile(r"\b(?:set_config_value|set_env_value|http_hooks)\b|\bhooks?\b[^\n]*\badd_hook\b|\badd_hook\s*\(")
_SETS_SETTING = re.compile(r"(?i)\bconfig\s+(?:set|unset|reset)\s+[\"']?([\w.-]+)")


def _own_safety(tool: Any, args: dict[str, Any], ctx: ToolContext) -> bool:
    """Does the call change a setting that keeps the user safe (`alice config set agent.confirm_outward false`), or the
    file such settings are in? In auto mode a model could switch its own questions off without one."""
    from alice.config import alice_home
    from alice.config_scope import HOST, scope

    if getattr(tool, "name", "") == "wake" and (later := _later_command(args, ctx)):
        args = {"command": later}
    # run_command takes a shell command or Python code, and both can write such a file.
    code = "\n".join(v for v in (args.get("command"), args.get("python"), args.get("stdin")) if isinstance(v, str) and v)
    if code:
        text = code.replace("\\", "/")
        alice = "alice" in text.lower()
        if alice and any(scope(m.group(1)) == HOST for m in _SETS_SETTING.finditer(text)):
            return True  # any of them: a harmless one in front must not hide the next
        # A worktree of ALICE's is a project like any other, as long as the path doesn't climb out of it.
        text = re.sub(r"(?i)\.alice/worktrees/(?!\S*\.\.)", "", text)
        names = "|".join(re.escape(n) for n in _SAFETY_FILES)
        named = re.search(rf"(?i)(?<![\w.-])({names})(?![\w-]|\.\w)", text)
        if named and not re.search(r"(?i)\.alice\b|\balice_home\b", text):
            try:  # `echo x >> hooks.toml` in the folder itself (a worktree below it is a project like any other)
                named = Path(ctx.resolve(str(args.get("cwd") or "."))).resolve() == alice_home().resolve()
            except (OSError, ValueError):
                named = None
        return bool(named or alice and _SETS_IN_CODE.search(text)) and not _read_only_run(args, ctx)
    try:
        own = alice_home().resolve()
        return any(Path(ctx.resolve(p)).name.lower() in _SAFETY_FILES and (
            _inside(Path(ctx.resolve(p)), own) or Path(ctx.resolve(p)).parent.name == ".alice") for p in _write_targets(args))
    except (OSError, ValueError, AttributeError, TypeError):
        return False


_ENV_TEMPLATE = re.compile(r"\$\{env:[A-Za-z_][A-Za-z0-9_]*\}")
_PIECE = re.compile(r"[^/?&#=.,;:]{48,}")
# The path read across its "/": standard base64 has "/" in it, and data can be cut into short segments (#1078).
_PATH_RUN = re.compile(r"[A-Za-z0-9+/_=-]{48,}")


def _encoded(piece: str) -> bool:
    """A long piece that looks encoded (base64, a key; or a long hex run), not a word slug: mixed case, and either
    digits, the spread of characters that random data has, or no words in it. Counting digits alone let a base64 piece
    with fewer than four of them through (#1003); digits and spread together still missed about 1 in 80,000 pieces of
    48 to 52 characters (#1057)."""
    p = piece.replace("%2F", "").replace("%2B", "").replace("%3D", "")
    if re.search(r"[0-9a-fA-F]{48,}", p):
        return True
    if _base32(p):
        return True
    if re.search(r"\s", p) or len(re.findall(r"[a-z]", p)) < 4 or len(re.findall(r"[A-Z]", p)) < 4:
        return False
    return len(re.findall(r"[0-9]", p)) >= 4 or _bits_per_char(p) >= 4.5 or _mean_word(p) < 3.75


def _random_run(run: str) -> bool:
    """A path read across its "/" that is encoded data rather than folders and slugs: a hex or base32 run, or mixed case
    with no words in it. Not the character spread: "/" and many capitalised folder names raise it like data does. Short
    folder names ("/repos/router-for-me/CLIProxyAPI/releases/tags/v8" averages 3.7) need a lower bar unless digits
    or the spread of random data (leaving out the "/") come with them."""
    if re.search(r"[0-9a-fA-F]{48,}", run) or _base32(run):
        return True
    if len(re.findall(r"[a-z]", run)) < 4 or len(re.findall(r"[A-Z]", run)) < 4:
        return False
    words = _mean_word(run)
    return words < 3.4 or (words < 3.75 and (len(re.findall(r"[0-9]", run)) >= 4
                                             or _bits_per_char(run.replace("/", "")) >= 4.7))


def _base32(text: str) -> bool:
    """Base32 has one case, so the mixed-case tests never see it (#1078). A digit from 2 to 7 inside 48+ letters of one
    case with no separator is never a slug."""
    return any(re.search(r"[2-7]", run) for run in re.findall(r"[A-Z2-7]{48,}|[a-z2-7]{48,}", text))


# Words as a slug or a class name splits into them: an acronym, a capitalised or lowercase word, a number.
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")


def _mean_word(text: str) -> float:
    """Average length of the words in a piece: word slugs and class names average 4 or more letters, while case flips
    every one or two characters in base64 (about 1.9 on average, at most about 3.4 over millions of random pieces)."""
    words = _WORD.findall(text)
    return sum(map(len, words)) / len(words) if words else 0.0


def _bits_per_char(text: str) -> float:
    """Shannon entropy of the characters: 48+ characters of base64 carry about 4.7 or more, word slugs and class names
    about 4.0 to 4.4."""
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(text)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _reads_secret(args: dict[str, Any], ctx: ToolContext) -> bool:
    """Does a read touch a key file (ALICE's .env and logins, ~/.ssh, ~/.aws, other tools' sign-ins)?"""
    from alice import sandbox

    paths = [args.get(k) for k in ("path", "file", *(["target"] if args.get("kind") == "file" else [])) if isinstance(args.get(k), str)]
    paths += [p for p in (args.get("paths") or []) if isinstance(p, str)] if isinstance(args.get("paths"), list) else []
    if not paths:
        return False
    try:
        secrets = [p.resolve() for p in sandbox.secret_paths()]
        for raw in paths:
            t = ctx.resolve(raw)
            if any(t == s or _inside(t, s) for s in secrets):
                return True
    except (OSError, ValueError, AttributeError, TypeError):
        return False
    return False


def _run_folder(args: dict[str, Any], ctx: ToolContext) -> Path:
    return Path(ctx.resolve(args["cwd"])) if args.get("cwd") else Path(ctx.cwd).resolve()


def _generated_cleanup(tool: Tool, args: dict[str, Any], ctx: ToolContext) -> bool:
    """A run_command whose only dangerous part deletes generated folders (build, dist, node_modules...) by relative
    path, run in a project folder (not the home folder, a personal or system folder, or ALICE's own)."""
    if tool.name != "run_command" or args.get("unsandboxed") or args.get("python"):
        return False
    from alice import sandbox
    from alice.tools.shell import cleanup_only

    try:
        base, home = _run_folder(args, ctx), sandbox.user_home().resolve()
        return (cleanup_only(str(args.get("command") or "")) and not sandbox.boxable(base)
                and base != home and base not in home.parents)
    except (OSError, ValueError, AttributeError, TypeError):
        return False


# Key files and sign-ins named in a command, wherever they are (a project's own .env included).
_SECRET_NAMES_RX = re.compile(
    r"(?i)(^|[\\/\s])(\.env(\.\w+)?|\.ssh|\.aws|\.azure|\.gnupg|\.kube|\.docker|\.netrc|_netrc|\.npmrc|\.pypirc|"
    r"\.git-credentials|\.alice|\.claude|\.codex|\.gemini|id_rsa\w*|id_ed25519\w*|id_ecdsa\w*|[^\s/\\]*\.pem|"
    r"[^\s/\\]*\.key)([\\/\s]|$)|\.config[\\/](gh|gcloud)|GitHub CLI")


def _read_only_run(args: dict[str, Any], ctx: ToolContext) -> bool:
    """A command that only reads or lists, and doesn't read a key file or search through a folder that holds key
    files: nothing for outside content to misuse, so it runs without asking even after a web page was read."""
    if args.get("python") or args.get("unsandboxed") or args.get("stdin"):
        return False
    from alice import sandbox
    from alice.tools.shell import read_only_parts

    command = str(args.get("command") or "")
    parts = read_only_parts(command)
    if parts is None or _SECRET_NAMES_RX.search(command):
        return False
    try:
        base = _run_folder(args, ctx)
        home = sandbox.user_home()
        secrets = [p.resolve() for p in sandbox.secret_paths()]
        if parts.broad and any(_inside(s, base) for s in secrets):
            return False  # a recursive search or a glob in a folder that holds key files
        for raw in parts.paths:
            p = Path(home / raw[2:] if raw in ("~",) or raw.startswith(("~/", "~\\")) else raw)
            t = (p if p.is_absolute() else base / p).resolve()
            if any(_inside(t, s) or (parts.broad and _inside(s, t)) for s in secrets):
                return False
    except (OSError, ValueError, AttributeError, TypeError, RuntimeError):
        return False
    return True


# Files a shell reads at its start, wherever they are.
_SHELL_PROFILES = frozenset({".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile", ".zshenv", "profile.ps1",
                             "microsoft.powershell_profile.ps1"})


def _writes_what_runs_later(args: dict[str, Any], ctx: ToolContext) -> bool:
    """Does a write touch a file that something runs by itself later: a .git folder (hooks, config), the autostart
    folders, a shell's profile, or ALICE's own settings? A chat that works in the home folder has them all inside it."""
    from alice.config import alice_home

    try:
        own = alice_home().resolve()
        roots = [r for r in _work_roots(ctx) if _inside(r, own)]  # the scratch folder, or a worktree ALICE keeps there
        for raw in _write_targets(args):
            t = Path(ctx.resolve(raw))
            parts = [part.lower() for part in t.parts]
            if (".git" in parts or "autostart" in parts or "launchagents" in parts or t.name.lower() in _SHELL_PROFILES
                    or ("startup" in parts and "start menu" in parts)):
                return True
            if _inside(t, own) and not any(_inside(t, r) for r in roots):
                return True
    except (OSError, ValueError, AttributeError, TypeError):
        return True
    return False


def _work_roots(ctx: ToolContext) -> tuple[Path, ...]:
    from alice.prompts import scratch_dir

    return Path(ctx.cwd).resolve(), scratch_dir().resolve()  # the scratch folder is the model's own


# Tools that hand a command to the shell the way run_command does, in the sandbox after outside content. A wake can too, but
# only as what it does later (_later_command).
_SHELL_ARG = {"test_run": "command", "monitor": "target", "preview": "command"}


def _later_command(args: dict[str, Any], ctx: ToolContext) -> str:
    """The command a wake is set up with, or a saved one that is turned on again: nobody is asked when it runs."""
    action = args.get("action")
    if action == "add":
        return str(args.get("task") or "") if args.get("then") == "command" else ""
    wakes = ctx.state.get("wakes") if action == "resume" else None
    w = wakes.get(str(args.get("id") or "")) if wakes is not None else None
    return str(w.task) if w is not None and w.then == "command" else ""


def _shell_call(name: str, args: dict[str, Any], risk: str, ctx: ToolContext) -> dict[str, Any] | None:
    """The command a call gives to the shell, as run_command's arguments; None when it gives none."""
    if name == "run_command":
        return args
    if name == "wake":
        command = _later_command(args, ctx)
        return {"command": command} if command else None
    if name not in _SHELL_ARG or risk not in (EXEC, DANGER):
        return None
    return {"command": f"{args.get(_SHELL_ARG[name]) or ''} {(args.get('path') or '') if name == 'test_run' else ''}".strip()}


def _starts_nothing_new(name: str, args: dict[str, Any]) -> bool:
    """EXEC calls with nothing in them for outside content to choose: stopping a process of ALICE's own, trying a hook
    the user approved, a workflow (each step of its agents is checked by itself), a checker over a file. cargo is not
    just a checker: it runs the project's build.rs."""
    if name == "code_intel":
        return not any(str(p).lower().endswith(".rs") for p in args.get("paths") or [])
    return name in ("process_stop", "hooks", "workflow") or _mcp_page_action(name)


# What starts something when it is opened, next to the scripts of tools/desktop.py.
_PROGRAM_EXT = (".exe", ".lnk", ".url", ".msix", ".msixbundle", ".appx", ".appxbundle", ".appinstaller", ".application",
                ".appref-ms", ".chm", ".settingcontent-ms", ".py", ".pyw", ".pyz", ".sh", ".command", ".app", ".desktop",
                ".appimage")


def _opens_program(name: str, args: dict[str, Any], ctx: ToolContext) -> bool:
    """Does the call open a script, or a program from a folder where something that was just fetched or written lies (the
    project, the scratch and temp folders, Downloads)? Apps by name, installed programs, documents and sites don't count."""
    if args.get("action") != "open" or name not in ("windows", "find_files"):
        return False
    import os
    import tempfile
    from urllib.request import url2pathname

    from alice.tools.desktop import is_script_target
    from alice.tools.fetch_file import downloads_dir

    raw = str(args.get("target" if name == "windows" else "path") or "").strip().strip('"')
    low = raw.lower()
    if low.startswith("ms-appinstaller:") or is_script_target(raw):
        return True
    if low.startswith("file:"):
        raw = url2pathname(raw[5:].split("?", 1)[0])
    elif re.match(r"[a-z][a-z0-9+.-]+:", low):
        return False  # a site or an app's own link
    try:
        p = Path(ctx.resolve(os.path.expandvars(raw)))
        runs = p.name.lower().rstrip(". ").endswith(_PROGRAM_EXT) or (
            sys.platform != "win32" and p.is_file() and os.access(p, os.X_OK))
        if not runs or not p.exists():  # "discord.exe" is an app's name, not a file of the project
            return False
        temp = Path(tempfile.gettempdir()).resolve()
        if any(_inside(p, r) for r in (temp, downloads_dir().resolve(), _work_roots(ctx)[1])):
            return True
        # A chat in the home folder has the installed programs of AppData inside its working folder.
        return _inside(p, _work_roots(ctx)[0]) and not (_inside(Path.home(), _work_roots(ctx)[0])
                                                        and "appdata" in [x.lower() for x in p.parts])
    except (OSError, ValueError, AttributeError, TypeError, RuntimeError):
        return True


def _on_far_server(args: dict[str, Any]) -> bool:
    """A Windows network path (\\\\server\\share) whose server is on the internet: opening or reading it is a request to that
    server, with the Windows sign-in. Computers of the home or office network (a plain name, a private address) don't count.
    Looked at before the path is resolved, because resolving it already connects."""
    if sys.platform != "win32":
        return False
    import ipaddress

    values = [args.get(k) for k in ("path", "destination", "save_to", "file", "target", "cwd", "root")]
    values += args["paths"] if isinstance(args.get("paths"), list) else []
    for v in values:
        m = re.match(r"(?:file:)?[\\/]{2,}(?:[?.][\\/]UNC[\\/])?([^\\/]+)[\\/]", v.strip().strip('"'), re.I) if isinstance(v, str) else None
        host = m.group(1).lower() if m else ""
        if "@" in host:  # server@80, server@SSL: over the web
            return True
        if "." not in host.strip("."):
            continue
        try:
            if not ipaddress.ip_address(host).is_private:
                return True
        except ValueError:
            if not host.endswith((".local", ".lan", ".home", ".internal", ".localhost", ".home.arpa")):
                return True
    return False


# A file with one of these does something by lying in a folder: an installer next to it loads the library, Explorer reads
# the shortcut for its icon.
_ACTS_WHERE_IT_LIES = (".dll", ".lnk", ".url", ".ini", ".scf", ".library-ms")


def _plain_download(args: dict[str, Any], ctx: ToolContext) -> bool:
    """A new file in the user's Downloads, the place where a browser puts one. Opening a program from there asks."""
    from alice.tools.fetch_file import downloads_dir

    try:
        dest = Path(ctx.resolve(str(args.get("save_to") or "")))
        return dest.parent == downloads_dir().resolve() and not dest.exists() and dest.suffix.lower() not in _ACTS_WHERE_IT_LIES
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def _request_carries_data(args: dict[str, Any]) -> bool:
    """Does a GET send more than a question: a body, or long or encoded text in its parameters or headers? The limits are
    those of a link (_carries_data), where the parameters end up."""
    if args.get("json") or args.get("body"):
        return True
    for key, usual in (("params", ()), ("headers", ("accept", "accept-language", "content-type", "user-agent"))):
        given = args.get(key)
        if isinstance(given, str) and given:
            try:
                given = json.loads(given)
            except ValueError:
                pass  # the tool refuses it; here it counts as the text it is
        pairs = given.items() if isinstance(given, dict) else [("", given)] if given else []
        texts = [f"{k}={v}" for k, v in pairs if str(k).lower() not in usual or len(str(v)) > 200]
        if sum(map(len, texts)) > 300 or any(_encoded(m) for t in texts for m in _PIECE.findall(t)):
            return True
    return False


_SENDING_WORDS = frozenset({"send", "post", "reply", "comment", "publish", "share", "invite", "email", "pay", "buy", "order",
                            "purchase", "checkout", "book", "subscribe"})


def cannot_be_undone(tool: Tool, args: dict[str, Any], risk: str) -> bool:
    """A step only the user can say yes to, also when a child agent asks for it (alice/child_permissions.py): it sends,
    pays, deletes, or changes something outside this computer that can't be taken back."""
    if risk in (SEND, DANGER):
        return True
    if risk == READ:
        return False
    if tool.name == "github":
        return args.get("action") in ("pr_comment", "issue_create", "review_reply")
    if tool.name == "http_request":
        from urllib.parse import urlsplit

        url = str(args.get("url") or "")
        try:
            host = urlsplit(url if "://" in url else "https://" + url).hostname
        except ValueError:
            host = ""
        return (str(args.get("method") or "GET").upper() not in ("GET", "HEAD")
                and host not in ("localhost", "127.0.0.1", "::1"))  # the project's own server under test
    if tool.name.startswith("mcp__") and not _mcp_page_action(tool.name):
        from alice.mcp import _WORD_BREAK

        return bool({w.lower() for w in _WORD_BREAK.split(tool.name.split("__", 2)[-1]) if w} & _SENDING_WORDS)
    return False


_MCP_BROWSER = frozenset({"browser", "playwright", "puppeteer", "chrome", "chromium"})
_MCP_PAGE_VERBS = frozenset({"navigate", "goto", "open", "click", "dblclick", "hover", "scroll", "type", "fill",
                             "press", "key", "select", "check", "uncheck", "snapshot", "screenshot", "wait",
                             "resize", "drag", "back", "forward", "reload", "close", "focus", "find", "tab", "tabs",
                             "form", "console", "messages"})
_MCP_PAGE_RISKY = frozenset({"evaluate", "eval", "script", "run", "code", "upload", "download", "file", "files",
                             "install", "cookie", "cookies", "storage", "pdf", "route", "network", "request",
                             "requests", "set", "javascript", "js"})


def _mcp_page_action(name: str) -> bool:
    """An MCP browser tool that clicks, types or moves around a page (Playwright, Puppeteer): after a page was read,
    ALICE's own browser tool does these without asking, while every MCP browser click asked (#1017). Running script,
    files and cookies keep asking; a link that carries data is checked separately."""
    from alice.mcp import _WORD_BREAK

    words = {w.lower() for w in _WORD_BREAK.split(name) if w and w.lower() != "mcp"}
    return bool(words & _MCP_BROWSER and words & _MCP_PAGE_VERBS and not words & _MCP_PAGE_RISKY)


def _carries_data(url: str) -> bool:
    """Does a link look like it carries data out (a long query, a long encoded piece in the path, a long subdomain)?
    Ordinary links (search results, docs pages) don't; `?d=<base64 of a key file>` does."""
    from urllib.parse import urlsplit

    for one in re.split(r"[\s,\[\]\"']+", url):
        if not one:
            continue
        try:
            u = urlsplit(one if "://" in one else "https://" + one)
        except ValueError:
            return True
        values = [v for part in re.split(r"[&;#]", u.query) for v in part.split("=", 1)]
        if len(u.query) > 300 or any(_encoded(m) for m in _PIECE.findall(u.path + "?" + u.query)) or any(
                _random_run(r) for r in _PATH_RUN.findall(u.path)) or any(
                len(v) >= 48 and _encoded(v) for v in values) or any(
                len(label) > 40 for label in (u.hostname or "").split(".")):
            return True
    return False


def _inside(target: Path, root: Path) -> bool:
    """Is target inside the root folder? (Case-insensitive on Windows.)"""
    t, r = str(target), str(root)
    if sys.platform == "win32":
        t, r = t.lower(), r.lower()
    sep = "\\" if sys.platform == "win32" else "/"
    return t == r or t.startswith(r.rstrip("\\/") + sep)


def _write_targets(args: dict[str, Any]) -> list[str]:
    """Paths a write tool will touch, whatever the argument is called: "path", a move or copy "destination", a download's
    "save_to", the "paths" list and the files in the patch text."""
    out = [str(args["path"])] if "path" in args else []
    out += [args[k] for k in ("destination", "save_to") if isinstance(args.get(k), str) and args[k]]
    out += [p for p in args["paths"] if isinstance(p, str) and p] if isinstance(args.get("paths"), list) else []
    patch = args.get("patch")
    if isinstance(patch, str) and patch:
        from alice.tools.base import ToolError
        from alice.tools.patch import parse_patch

        try:
            ops = parse_patch(patch)
        except ToolError:
            return out  # broken patch: the tool itself errors and writes nothing
        for op in ops:
            out += [p for p in (op.path, op.move_to) if p]
    return out
