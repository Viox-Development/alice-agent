"""ALICE's memory: a beyin vault (alice/beyin/upstream, MIT, copied unchanged from its release).

The vault is plain Markdown in ~/.alice/kasa (state outside it, in ~/.alice/kasa-state). ALICE installs the engine
there with beyin's own installer and then plays the part Claude Code's hooks play for it:

  chat start      SessionStart hook       -> the companion notes (Core, Kurallar, Last-Session, Threads, Journal)
  every message   UserPromptSubmit hook   -> context the hook adds (corrections, goals, reminders)
  vault edit      PostToolUse hook        -> the edit opens the session's "write a receipt" window
  end of turn     Stop hook               -> no receipt for the edits yet: the agent is reminded and goes on

The agent itself runs beyin's commands (note-read, note-edit, receipt, context, ...) with the `memory` tool, following
the vault's AGENTS.md protocol, which goes into the system prompt. Beyin never calls a model; ALICE's models do the
judging and writing, exactly like Claude Code does.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from alice.config import alice_home

log = logging.getLogger(__name__)

UPSTREAM = Path(__file__).resolve().parent / "beyin" / "upstream"
# Adapters for other coding clients (Codex, OpenCode, Pi, Antigravity...) and the user-wide `beyin` launcher are
# not ALICE's business: only the engine, the skills and the companion protocol are installed.
EXCLUDE = ("adapters", "harnesses/antigravity", "launchers")
# Beyin knows its clients by name. ALICE delivers Claude Code's hook events with Claude Code's payloads, so it is
# the "claude" client to beyin (receipts carry --harness claude).
HARNESS = "claude"
# Commands the agent may run. Left out: installer/update plumbing ALICE does itself, network servers, other
# clients' bridges, and commands that pull in other programs' data.
DENIED = frozenset({"init", "skill-sync", "skill-import", "hook-reconcile", "ingest-server", "bridge", "devices",
                    "workspace", "selftest", "recover-views", "chat-trace", "mutation-queue"})
# What the agent may run: a command that is in neither set is refused too. beyin's entry script has more of them than its
# own parser shows (update, rollback, recover, web, kapi, bagla, yakala, launcher), and a new version can bring others.
COMMANDS = frozenset({
    "sync", "doctor", "parts", "scheduled-check", "recap", "journey", "triage", "audit", "preferences",
    "companion-compact", "state-compact", "ingest", "note-create", "note-read", "note-edit", "homepage-create",
    "task-create", "feedback", "goal", "checkpoint", "context", "jev-review", "jev-memory", "jev", "jev-audit",
    "jev-answer", "receipt-forget-preview", "receipt-forget", "receipt", "task-update", "history", "session-writes",
    "session-undo", "project-scope", "observation", "learn", "lint", "moc", "--help", "-h", "--version"})
HOOK_TIMEOUT = 60.0
CLI_TIMEOUT = 180.0
OUTPUT_LIMIT = 60_000
# ToolContext.state key of the beyin session for a chat that has no app chat id ("session_id"): terminal, voice.
SESSION_KEY = "kasa_session"

_install_lock = threading.Lock()


def vault_dir() -> Path:
    return alice_home() / "kasa"


def state_dir() -> Path:
    return alice_home() / "kasa-state"


def supported() -> bool:
    """Beyin ships with its upstream installer; ALICE itself already requires Python 3.11 or newer."""
    return (UPSTREAM / "scripts" / "install_v3.py").is_file()


def _memory_table(config: Any) -> Any:
    """config.toml's [memory] table. A Config keeps its tables in .data, it has no .memory: reading the attribute
    alone never saw `enabled = false` (#1792)."""
    if config is None:
        return None
    data = getattr(config, "data", None)
    if isinstance(data, dict):
        return data.get("memory")
    if isinstance(config, dict):
        return config.get("memory")
    return getattr(config, "memory", None)


def switched_off(config: Any) -> bool:
    """Did the person turn the memory off ([memory] enabled = false)?"""
    mem = _memory_table(config)
    return isinstance(mem, dict) and not mem.get("enabled", True)


def enabled(config: Any) -> bool:
    """config: what holds the [memory] table. Without it the person's own switch would go unseen, so it has no default."""
    if os.environ.get("ALICE_KASA") == "0":  # the test suite: only tests/test_kasa.py installs a vault
        return False
    from alice import places

    return not switched_off(config) and supported() and not places.is_limited()  # the vault's own engine is a program


def upstream_version() -> str:
    try:
        return (UPSTREAM / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def installed_version() -> str:
    try:
        return (vault_dir() / ".beyin-version").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _python() -> str:
    """The interpreter for beyin's scripts: python.exe next to pythonw.exe, so the pipes behave the same (#1073)."""
    from alice import runtime

    return str(runtime.console_python())


def _env(session_id: str = "") -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # Beyin can read Claude Code's own transcripts (chat backfill) from CLAUDE_CONFIG_DIR. ALICE's vault must not
    # pick up the user's Claude Code chats, so it points at an empty folder of its own.
    env["CLAUDE_CONFIG_DIR"] = str(state_dir() / "no-claude-config")
    # ALICE bundles the engine and ensure() installs that copy. Beyin's own release check looks up the newest upstream
    # release and puts "Beyin X hazir ... beynimi guncelle" in front of the first message of a chat, in place of the
    # companion notes (CI broke the day upstream 3.29.0 came out over the bundled 3.26.0). Updates come with ALICE.
    env["BEYIN_UPDATES_OFF"] = "1"
    env["BEYIN_V3_NO_SPAWN"] = "1"
    for key in ("CLAUDE_PROJECT_DIR", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ATTENDED"):
        env.pop(key, None)
    if session_id:
        env["CLAUDE_CODE_SESSION_ID"] = session_id  # ties a note written with beyin.py to this chat (receipt window)
    else:
        env.pop("CLAUDE_CODE_SESSION_ID", None)
    return env


def _run(argv: list[str], *, stdin: str = "", timeout: float, session_id: str = "",
         cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, cwd=str(cwd or vault_dir()), env=_env(session_id),
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def ensure() -> bool:
    """Install (or update) the engine in ALICE's vault when its version differs from the bundled one.

    Beyin's installer is idempotent and keeps the user's notes; it only writes its own managed files."""
    if not supported():
        return False
    if installed_version() == upstream_version() and (vault_dir() / "beyin.py").is_file():
        return True
    with _install_lock:
        if installed_version() == upstream_version() and (vault_dir() / "beyin.py").is_file():
            return True
        vault, state = vault_dir(), state_dir()
        vault.mkdir(parents=True, exist_ok=True)
        argv = [_python(), str(UPSTREAM / "scripts" / "install_v3.py"), "--vault", str(vault), "--state", str(state)]
        for item in EXCLUDE:
            argv += ["--exclude-component", item]
        try:
            res = _run(argv, timeout=300, cwd=UPSTREAM)
        except (OSError, subprocess.SubprocessError):
            log.warning("could not install the memory vault", exc_info=True)
            return False
        if res.returncode != 0:
            log.warning("memory vault install failed (%s): %s", res.returncode, (res.stderr or res.stdout)[-2000:])
            return False
        log.info("memory vault ready: beyin %s in %s", upstream_version(), vault)
        return True


def _last_json(text: str) -> dict[str, Any]:
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def hook(event: str, session_id: str, **fields: Any) -> dict[str, Any]:
    """Deliver one lifecycle event to beyin's hook, with Claude Code's payload shape. {} when there is nothing."""
    if not session_id or not ensure():
        return {}
    vault = vault_dir()
    payload = {"session_id": session_id, "hook_event_name": event, "cwd": str(vault), **fields}
    argv = [_python(), str(vault / ".claude" / "scripts" / "beyin_v3_hook.py"), "--vault", str(vault),
            "--state", str(state_dir()), "--harness", HARNESS]
    try:
        res = _run(argv, stdin=json.dumps(payload, ensure_ascii=False), timeout=HOOK_TIMEOUT, session_id=session_id)
    except (OSError, subprocess.SubprocessError):
        log.debug("memory hook %s failed", event, exc_info=True)
        return {}
    return _last_json(res.stdout)


# Runs beyin's own receipt_reminder for an edit outside the vault, the way its global bridge (beyin_v3_bridge.py) does
# for a Claude Code session in another project: bridge_cli set means "every edit belongs to the external project", so
# the edit opens the session's receipt window. The vault's hook drops such edits (_edits_only_outside_vault).
# The scripts folder goes last on sys.path, so nothing in it can stand in for the standard library.
_BRIDGE_EDIT = """
import json, os, sys
vault, state, cli = sys.argv[1:4]
sys.path.append(os.path.join(vault, ".claude", "scripts"))
from beyin_v3_hook import receipt_reminder
receipt_reminder(json.loads(sys.stdin.read()), state, "claude", "PostToolUse", vault=vault, bridge_cli=cli)
"""


def edit_window(session_id: str, tool_name: str, file_path: str = "") -> None:
    """An edit outside the vault opens beyin's "write a receipt" window for the session, as in Claude Code with
    beyin's bridge; the turn's Stop hook then sends the agent back once if no receipt follows. ALICE's own work (code
    in a project, files the user asked for) is all outside the vault, so without this the reminder never came."""
    if not session_id or not ensure():
        return
    vault = vault_dir()
    payload = {"session_id": session_id, "hook_event_name": "PostToolUse", "cwd": str(vault),
               "tool_name": "Write" if tool_name == "write_file" else "Edit",
               "tool_input": {"file_path": file_path} if file_path else {}}
    argv = [_python(), "-I", "-c", _BRIDGE_EDIT, str(vault), str(state_dir()),
            f'"{_python()}" "{vault / "beyin.py"}"']
    try:
        res = _run(argv, stdin=json.dumps(payload, ensure_ascii=False), timeout=HOOK_TIMEOUT, session_id=session_id)
    except (OSError, subprocess.SubprocessError):
        log.debug("memory edit window failed", exc_info=True)
        return
    if res.returncode != 0:
        log.debug("memory edit window failed (%s): %s", res.returncode, (res.stderr or "")[-2000:])


# A shell command counts as an edit the way beyin counts one in the vault (beyin_v3_shell_edits.py, #212): a file the
# command names (a plain or quoted word, or a glob in its last part) that was modified while the command ran. The
# command text alone proves nothing, so `git status` or `pytest` opens no window; a variable or computed path, a
# background write, a rename or a deletion stays unseen, as in beyin. Bounded, so a huge command costs little.
_QUOTED = re.compile(r'"((?:[^"\\\n]|\\.)*)"|\'([^\'\n]*)\'')
_WORD = re.compile(r'(?:\\.|[^\s\'"`;|&<>(),=\\])+')
_CHANGE_DIR = re.compile(r'(?:^|[;&|(\n])[^\S\n]*(?:cd|pushd|Set-Location|sl)\s+("[^"\n]+"|\'[^\'\n]+\'|[^\s;&|()<>]+)',
                         re.I)
_GLOB = re.compile(r'[*?\[]')
SHELL_TOKENS, SHELL_STATS, SHELL_DIRS, SHELL_LISTED = 64, 256, 4, 512
# File systems with whole or two-second timestamps (HFS+, FAT) date a write slightly off.
SHELL_SLACK = 2.0


def _shell_words(text: str) -> list[str]:
    words: list[str] = []

    def add(word: str) -> None:
        word = word.strip()
        if (word and len(word) <= 4096 and "://" not in word and word not in words
                and not any(mark in word for mark in ("$", "`", "\0", "\n", "{", "}"))):
            words.append(word)

    rest, last = [], 0
    for m in _QUOTED.finditer(text):
        add(m.group(1) if m.group(1) is not None else m.group(2))
        rest.append(text[last:m.start()])
        last = m.end()
    rest.append(text[last:])
    for m in _WORD.finditer(" ".join(rest)):
        add(m.group(0))
    return words[:SHELL_TOKENS]


def shell_changes(command: str, cwd: Path, since: float, until: float) -> list[Path]:
    """The files a shell command (or run_command's python code) names that were modified while it ran."""
    bases = [Path(cwd)]
    for m in _CHANGE_DIR.finditer(command):
        folder = m.group(1).strip("'\"")
        if folder and "$" not in folder and "`" not in folder and len(bases) <= SHELL_DIRS:
            bases.append(Path(os.path.expanduser(folder)) if folder.startswith("~") else bases[0] / folder)
    found: list[Path] = []
    seen: set[Path] = set()
    stats = 0
    for word in _shell_words(command):
        path = Path(os.path.expanduser(word)) if word.startswith("~") else Path(word)
        for base in ([path] if path.is_absolute() else [b / path for b in bases]):
            candidates = [base]
            if _GLOB.search(base.name):
                candidates = []
                if _GLOB.search(str(base.parent)) or stats >= SHELL_STATS:
                    continue
                stats += 1
                import fnmatch

                try:
                    with os.scandir(base.parent) as entries:
                        for n, entry in enumerate(entries):
                            if n >= SHELL_LISTED:
                                break
                            if fnmatch.fnmatchcase(entry.name, base.name):
                                candidates.append(base.parent / entry.name)
                except (OSError, ValueError):
                    continue
            for cand in candidates:
                if cand in seen or stats >= SHELL_STATS:
                    continue
                seen.add(cand)
                stats += 1
                try:
                    info = cand.stat()
                except (OSError, ValueError):
                    continue
                if stat.S_ISREG(info.st_mode) and since - SHELL_SLACK <= info.st_mtime <= until + SHELL_SLACK:
                    found.append(cand)
    return found


def turn_transcript(session_id: str, commands: list[tuple[str, str, str, float, float, bool]]) -> Path | None:
    """This turn's shell commands, (id, command, cwd, started, finished, powershell), as a Claude Code transcript.

    beyin's Stop reads it (transcript_path) to see vault notes written through the shell, as it does for Claude Code.
    Only the commands go in, not the conversation; the caller deletes the file after the Stop."""
    if not commands:
        return None
    from datetime import datetime, timezone

    def stamp(t: float) -> str:
        return datetime.fromtimestamp(t, timezone.utc).isoformat()

    lines = [{"type": "user", "message": {"role": "user", "content": "turn"}}]
    for cid, command, cwd, started, finished, powershell in commands:
        lines.append({"type": "assistant", "timestamp": stamp(started), "cwd": cwd, "message": {"role": "assistant",
                      "content": [{"type": "tool_use", "id": cid, "name": "PowerShell" if powershell else "Bash",
                                   "input": {"command": command}}]}})
        lines.append({"type": "user", "timestamp": stamp(finished), "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": cid, "content": ""}]}})
    folder = state_dir() / "alice-turns"
    path = folder / (hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:24] + ".jsonl")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n", encoding="utf-8")
    except OSError:
        log.debug("memory turn transcript failed", exc_info=True)
        return None
    return path


def hook_context(out: dict[str, Any]) -> str:
    spec = out.get("hookSpecificOutput")
    if isinstance(spec, dict):
        return str(spec.get("additionalContext") or "")
    return str(out.get("additionalContext") or "")


STOP_RETRY_DELAYS = (0.5, 1.0, 2.0)


def window_unanswered(session_id: str) -> bool:
    """True when beyin holds an open receipt window for the session that its Stop has not answered yet.

    beyin's Stop reads the receipts with a one-second sqlite timeout and fails open on any error, leaving the
    window's marker (.edited) in place and writing no .done: a receipt closes the window (marker removed), a
    reminder writes .done. Edited without done after a Stop therefore means the read missed (#1541)."""
    folder = state_dir() / "receipt-reminders"
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    return (folder / (digest + ".edited")).is_file() and not (folder / (digest + ".done")).is_file()


def stop(session_id: str, **fields: Any) -> dict[str, Any]:
    """beyin's Stop, asked again a few times when its index read was missed (a busy or locked index, notably on
    Windows). The Stop is idempotent while the window is open and unanswered: no reminder was given and no state
    changed, so asking again only repeats the read."""
    out = hook("Stop", session_id, **fields)
    for delay in STOP_RETRY_DELAYS:
        if stop_reminder(out)[0] or fields.get("stop_hook_active") or not window_unanswered(session_id):
            break
        time.sleep(delay)
        out = hook("Stop", session_id, **fields)
    return out


def stop_reminder(out: dict[str, Any]) -> tuple[str, str]:
    """(text for the agent, note for the user) from a Stop answer; empty when the turn may end."""
    if out.get("decision") == "block" and out.get("reason"):
        return str(out["reason"]), str(out.get("systemMessage") or "")
    return "", ""


def cli(args: list[str], stdin: str = "", session_id: str = "") -> tuple[int, str]:
    """Run the vault's beyin.py with these arguments; (exit code, output)."""
    if not args:
        raise ValueError("no command")
    if args[0] not in COMMANDS:
        raise ValueError(f"`{args[0]}` is not available to ALICE")
    if not ensure():
        raise RuntimeError("the memory vault is not available (beyin needs Python 3.11+)")
    try:
        res = _run([_python(), str(vault_dir() / "beyin.py"), *args], stdin=stdin, timeout=CLI_TIMEOUT,
                   session_id=session_id)
    except subprocess.TimeoutExpired:
        return 124, f"beyin {args[0]} timed out after {int(CLI_TIMEOUT)} s"
    out = (res.stdout or "") + (("\n" + res.stderr) if res.stderr and res.stderr.strip() else "")
    if len(out) > OUTPUT_LIMIT:
        out = out[:OUTPUT_LIMIT] + f"\n... ({len(out) - OUTPUT_LIMIT} more characters)"
    return res.returncode, out.strip()


PREFACE = """# Your memory: the beyin vault
Your long-term memory is a beyin vault: plain Markdown files in {vault}. Paths in the protocol below are relative to
that folder. ALICE runs beyin's lifecycle hooks for you: at the start of a chat (the companion notes arrive with the
first message as "V3 source-backed context"), on every message, after you edit a file in the vault, and at the end
of each turn (if you changed the vault and wrote no receipt, you are reminded and must write it before you finish).
Run beyin's commands with the `memory` tool: where the protocol or the beyin skill says `python3 beyin.py X ...`
or `py -3 beyin.py X ...`, call `memory` with args ["X", ...] (JSON for note-create/note-edit/task-create goes in
`input`). Your receipt client is `--harness claude`. Read and change existing notes only with note-read and
note-edit (they check that nobody changed the note in between). For the full recipes, load the `beyin` skill.
The protocol is written in Turkish; follow it, and talk to the user in their own language. The vault is yours to
keep: nobody else writes the companion notes for you.
To show numbers as a chart in a note, write a ```chartsview block (Charts View's format, AntV G2Plot types such as
Pie, Column, Bar, Line, Area, WordCloud, Treemap, Radar, DualAxes): `type:`, then `data:` as a YAML list of rows or
a data file in the vault (`data: "file.csv"`) or `"wordcount:NoteName"`, then `options:` (xField, yField, angleField,
colorField, ...). The user's Memory page draws it.
"""


def protocol() -> str:
    """The system prompt section: how ALICE uses its vault, then the vault's own AGENTS.md protocol."""
    if not ensure():
        return ""
    vault = vault_dir()
    try:
        agents = (vault / "AGENTS.md").read_text(encoding="utf-8").strip()
    except OSError:
        agents = ""
    return PREFACE.format(vault=vault) + ("\n" + agents if agents else "")


def skills_dir() -> Path:
    return vault_dir() / ".agents" / "skills"


def inside(path: str | Path) -> bool:
    try:
        return Path(path).resolve().is_relative_to(vault_dir().resolve())
    except (OSError, ValueError):
        return False


def session_of(state: dict[str, Any]) -> str:
    """The beyin session of a chat: the app's chat id, else the one attach() gave a chat that has none."""
    return str(state.get("session_id") or state.get(SESSION_KEY) or "")


def attach(agent: Any, channel: str) -> bool:
    """Make the vault the memory of an interactive agent: its protocol goes into the system prompt and ALICE delivers
    beyin's lifecycle hooks for the chat (agent._kasa_*). Replaces the retired alice.memory engine."""
    agent.memory_channel = channel
    if getattr(agent, "is_child", False) or not enabled(getattr(agent, "config", None)):
        return False
    try:
        text = protocol()
    except Exception:  # noqa: BLE001 - a broken vault must not stop ALICE from starting
        log.warning("memory vault unavailable", exc_info=True)
        return False
    if not text:
        return False
    state = getattr(getattr(agent, "ctx", None), "state", None)
    if isinstance(state, dict) and not session_of(state):
        # Every hook needs a session. Only the app's chats had one (its chat id), so the terminal and the voice
        # assistant got no companion notes, no per-message context and no receipt reminder at all.
        import uuid

        state[SESSION_KEY] = "kasa-" + uuid.uuid4().hex[:16]
    agent.kasa = True
    agent.refresh_memory(force=True)
    return True


# ------------------------------------------------------------------------------------------- the Memory page
# Read-side helpers for the app's Obsidian-like Memory page. Reading goes straight to the Markdown files; writing goes
# through beyin's note-edit (its writer lock, the sha256 check against a parallel edit, the index update).

WIKILINK = re.compile(r"\[\[([^\]\|#\n]+)(?:#[^\]\|\n]*)?(?:\|([^\]\n]*))?\]\]")
TAG = re.compile(r"(?<![\w/#&])#([^\W\d_][\w\-/]*)")  # a tag starts with a letter: #32 is a PR number, not a tag
NOTE_LIMIT = 2_000_000


def _visible(rel: Path) -> bool:
    return bool(rel.parts) and not any(p.startswith(".") for p in rel.parts)


def note_path(rel: str) -> Path:
    """The vault file for a vault-relative path; refuses anything outside the vault or in its hidden folders."""
    rel = (rel or "").replace("\\", "/").strip().lstrip("/")
    if not rel:
        raise ValueError("no path")
    root = os.path.realpath(vault_dir())
    full = os.path.realpath(os.path.join(root, rel))
    if not full.startswith(root + os.sep):  # links are followed first, so one that leads out of the vault is refused too
        raise ValueError("not a vault note")
    inside = Path(full).relative_to(root)
    if not _visible(inside):
        raise ValueError("not a vault note")
    return vault_dir() / inside  # as _notes() names it, also when the home is reached through a link


def _notes() -> list[Path]:
    vault = vault_dir()
    if not vault.is_dir():
        return []
    out = []
    for p in vault.rglob("*.md"):
        rel = p.relative_to(vault)
        if _visible(rel) and p.is_file() and not p.is_symlink():
            out.append(p)
    return sorted(out, key=lambda p: p.relative_to(vault).as_posix().lower())


def _rel(p: Path) -> str:
    return p.relative_to(vault_dir()).as_posix()


def tree() -> list[dict[str, Any]]:
    """Every note: path, size, modified time (the page builds the folder tree from the paths)."""
    rows = []
    for p in _notes():
        st = p.stat()
        rows.append({"path": _rel(p), "size": st.st_size, "mtime": st.st_mtime})
    return rows


def _read(p: Path) -> str:
    return p.read_bytes()[:NOTE_LIMIT].decode("utf-8", errors="replace")


def _resolver() -> dict[str, str]:
    """[[link]] target -> note path: by vault path without .md and by file name, case-insensitive."""
    names: dict[str, str] = {}
    for p in _notes():
        rel = _rel(p)
        names.setdefault(rel[:-3].lower(), rel)
        names.setdefault(p.stem.lower(), rel)
    return names


def resolve_link(target: str, names: dict[str, str] | None = None) -> str:
    names = names if names is not None else _resolver()
    key = target.strip().replace("\\", "/").lower()
    if key.endswith(".md"):
        key = key[:-3]
    return names.get(key) or names.get(key.rsplit("/", 1)[-1], "")


def tags_of(text: str) -> list[str]:
    found = set(TAG.findall(re.sub(r"`[^`]*`", "", text)))
    m = re.match(r"---\r?\n(.*?)\r?\n---", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            if line.lower().startswith("tags:"):
                found.update(t.strip(" '\"#") for t in re.split(r"[,\[\]]", line[5:]) if t.strip(" '\"#"))
    return sorted(found)


def graph() -> dict[str, Any]:
    """Notes and the [[links]] between them (each edge once, from -> to)."""
    names = _resolver()
    nodes, edges = [], set()
    for p in _notes():
        rel = _rel(p)
        text = _read(p)
        nodes.append({"id": rel, "name": p.stem, "folder": rel.split("/", 1)[0] if "/" in rel else "",
                      "tags": tags_of(text), "mtime": p.stat().st_mtime})
        for target, _alias in WIKILINK.findall(text):
            to = resolve_link(target, names)
            if to and to != rel:
                edges.add((rel, to))
    return {"nodes": nodes, "edges": [{"from": a, "to": b} for a, b in sorted(edges)]}


def _line_at(text: str, i: int) -> str:
    start = text.rfind("\n", 0, max(0, i)) + 1
    end = text.find("\n", i)
    return text[start: end if end >= 0 else None].strip()[:240]


def read_note(rel: str) -> dict[str, Any]:
    """One note: content, sha256 (for saving), its links out, the notes linking to it, its tags."""
    path = note_path(rel)
    if not path.is_file():
        raise FileNotFoundError(rel)
    raw = path.read_bytes()
    text = raw[:NOTE_LIMIT].decode("utf-8", errors="replace")
    names = _resolver()
    me = _rel(path)
    links = []
    for target, alias in WIKILINK.findall(text):
        to = resolve_link(target, names)
        links.append({"target": target.strip(), "alias": alias.strip(), "path": to})
    backlinks, mentions = [], []
    stem = path.stem
    mention = re.compile(r"(?<![\w\[|/])" + re.escape(stem) + r"(?![\w\]])", re.I) if len(stem) >= 4 else None
    for p in _notes():
        other = _rel(p)
        if other == me:
            continue
        body = _read(p)
        linked = False
        for target, _alias in WIKILINK.findall(body):
            if resolve_link(target, names) == me:
                i = body.find("[[" + target)
                backlinks.append({"path": other, "line": _line_at(body, i)})
                linked = True
                break
        if not linked and mention is not None and len(mentions) < 30:
            m = mention.search(WIKILINK.sub(" ", body))
            if m:  # Obsidian's "unlinked mentions": the name in plain text, not yet a link
                plain = WIKILINK.sub(" ", body)
                mentions.append({"path": other, "line": _line_at(plain, m.start())})
    st = path.stat()
    return {"path": me, "content": text, "sha256": hashlib.sha256(raw).hexdigest(), "size": st.st_size,
            "mtime": st.st_mtime, "links": links, "backlinks": backlinks, "mentions": mentions, "tags": tags_of(text),
            "truncated": len(raw) > NOTE_LIMIT}


def save_note(rel: str, content: str, expected_sha256: str | None) -> dict[str, Any]:
    """Save a note from the Memory page through beyin's note-edit. expected_sha256=None creates a new note.

    A note changed by someone else (ALICE, Obsidian) since it was opened is a conflict: nothing is written."""
    path = note_path(rel)
    if path.suffix.lower() != ".md":
        raise ValueError("only Markdown notes")
    me = _rel(path)
    if expected_sha256 is None:
        if path.exists():
            raise ValueError("a note with this name already exists")
        req: dict[str, Any] = {"source": me, "expected_sha256": None, "content": content}
    else:
        old = path.read_bytes().decode("utf-8", errors="replace")
        if old == content:
            return {"status": "unchanged", "sha256": expected_sha256}
        if not old:  # beyin edits need a non-empty old text: an empty note is written here, with the same sha check
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha256:
                return {"status": "conflict", "message": "the note changed"}
            path.write_bytes(content.encode("utf-8"))  # as typed: no \r\n added on Windows
            cli(["sync"])
            return {"status": "written", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        req = {"source": me, "expected_sha256": expected_sha256, "edits": [{"old": old, "new": content}]}
    code, out = cli(["note-edit", "--file", "-"], stdin=json.dumps(req, ensure_ascii=False))
    data = _last_json(out)
    if code == 2 or data.get("status") == "conflict":
        return {"status": "conflict", "message": data.get("message") or out[-300:]}
    if code != 0:
        raise RuntimeError(data.get("message") or out[-400:])
    return {"status": data.get("status", "written"), "sha256": data.get("sha256", "")}


def search(query: str, limit: int = 60) -> list[dict[str, Any]]:
    """Plain text search over the notes: names first, then lines that contain every word."""
    from alice.textkit import plain

    words = [w for w in plain(query).split() if w]
    if not words:
        return []
    hits: list[tuple[int, dict[str, Any]]] = []
    for p in _notes():
        rel = _rel(p)
        name = plain(rel)
        text = _read(p)
        low = plain(text)
        if not all(w in name or w in low for w in words):
            continue
        line = ""
        body = re.sub(r"^---\r?\n.*?\r?\n---\r?\n", "", text, count=1, flags=re.S)
        for ln in body.splitlines():
            if ln.lstrip().startswith(('"', "{", "}", "[", "]")):  # JSON blocks: not a readable line to show
                continue
            if any(w in plain(ln) for w in words):
                line = ln.strip()[:200]
                break
        score = sum(3 for w in words if w in plain(p.stem)) + sum(low.count(w) for w in words)
        hits.append((score, {"path": rel, "line": line}))
    hits.sort(key=lambda h: -h[0])
    return [h for _s, h in hits[:limit]]


def _link_text(rel: str, names: dict[str, str]) -> str:
    """How a [[link]] to this note is written: the bare name when it is unique, else the path without .md."""
    stem = rel.rsplit("/", 1)[-1][:-3]
    return stem if names.get(stem.lower()) == rel else rel[:-3]


def rename_note(old: str, new: str) -> dict[str, Any]:
    """Rename or move a note and rewrite the [[links]] that pointed to it (as Obsidian does). Refuses to overwrite."""
    src, dst = note_path(old), note_path(new if new.lower().endswith(".md") else new + ".md")
    if not src.is_file():
        raise FileNotFoundError(old)
    if dst.exists():
        # Windows and macOS find "plan.md" under "Plan.md" too: only the capitals change, and that is a rename.
        name = new.replace("\\", "/").strip().rsplit("/", 1)[-1]
        name = name if name.lower().endswith(".md") else name + ".md"
        if not (dst.samefile(src) and name != src.name and name.lower() == src.name.lower()):
            raise ValueError("a note with this name already exists")
        dst = dst.with_name(name)
    names = _resolver()
    me = _rel(src)
    linked = []
    for p in _notes():
        if p == src:
            continue
        body = _read(p)
        if any(resolve_link(t, names) == me for t, _a in WIKILINK.findall(body)):
            linked.append(p)
    names_before = names
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)
    to = _link_text(_rel(dst), _resolver())

    def fix(m: re.Match) -> str:
        target, alias = m.group(1), m.group(2)
        if resolve_link(target, names_before) != me:
            return m.group(0)
        head = m.group(0)[2 + len(target):-2]  # keeps a #heading and the |alias as written
        return "[[" + to + head + "]]" if alias is not None or "#" in head else "[[" + to + "]]"

    changed = []
    for p in linked:
        body = p.read_bytes().decode("utf-8", errors="replace")
        new_body = WIKILINK.sub(fix, body)
        if new_body != body:
            p.write_bytes(new_body.encode("utf-8"))
            changed.append(_rel(p))
    cli(["sync"])
    return {"path": _rel(dst), "updated_links": changed}


def trash_dir() -> Path:
    return alice_home() / "backups" / "kasa-trash"


def delete_note(rel: str) -> dict[str, Any]:
    """Not deleted: moved out of the vault to ~/.alice/backups/kasa-trash/<time>/ (Obsidian's .trash, kept apart so
    beyin does not index it)."""
    import time

    path = note_path(rel)
    if not path.is_file():
        raise FileNotFoundError(rel)
    me = _rel(path)
    dest = trash_dir() / time.strftime("%Y%m%d-%H%M%S") / me
    dest.parent.mkdir(parents=True, exist_ok=True)
    path.rename(dest)
    cli(["sync"])
    return {"path": me, "trash": str(dest)}


DATA_SUFFIXES = (".csv", ".tsv", ".json", ".txt")
DATA_LIMIT = 5_000_000


def read_data(name: str) -> dict[str, Any]:
    """A data file for a chart (Charts View's `data: file.csv`): by vault path, else the first file with that name."""
    name = (name or "").strip().replace("\\", "/").lstrip("/")
    if not name.lower().endswith(DATA_SUFFIXES):
        raise ValueError("only .csv, .tsv, .json or .txt data files")
    path = note_path(name)
    if not path.is_file():
        vault = vault_dir()
        want = name.rsplit("/", 1)[-1].lower()
        found = sorted(p for p in vault.rglob("*") if p.is_file() and p.name.lower() == want
                       and _visible(p.relative_to(vault)) and not p.is_symlink())
        if not found:
            raise FileNotFoundError(name)
        path = found[0]
    if path.stat().st_size > DATA_LIMIT:
        raise ValueError("the data file is over 5 MB")
    return {"path": _rel(path), "text": path.read_bytes().decode("utf-8-sig", errors="replace")}
