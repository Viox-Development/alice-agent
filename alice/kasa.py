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

import json
import logging
import os
import subprocess
import sys
import threading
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
HOOK_TIMEOUT = 60.0
CLI_TIMEOUT = 180.0
OUTPUT_LIMIT = 60_000

_install_lock = threading.Lock()


def vault_dir() -> Path:
    return alice_home() / "kasa"


def state_dir() -> Path:
    return alice_home() / "kasa-state"


def supported() -> bool:
    """Beyin needs Python 3.11 or newer."""
    return sys.version_info >= (3, 11) and (UPSTREAM / "scripts" / "install_v3.py").is_file()


def enabled(config: Any = None) -> bool:
    if os.environ.get("ALICE_KASA") == "0":  # the test suite: only tests/test_kasa.py installs a vault
        return False
    mem = getattr(config, "memory", None) if config is not None else None
    on = True
    if isinstance(mem, dict):
        on = bool(mem.get("enabled", True))
    return on and supported()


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
    """The interpreter for beyin's scripts: python.exe next to pythonw.exe, so the pipes behave the same."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").is_file():
        return str(exe.parent / "python.exe")
    return str(exe)


def _env(session_id: str = "") -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # Beyin can read Claude Code's own transcripts (chat backfill) from CLAUDE_CONFIG_DIR. ALICE's vault must not
    # pick up the user's Claude Code chats, so it points at an empty folder of its own.
    env["CLAUDE_CONFIG_DIR"] = str(state_dir() / "no-claude-config")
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


def hook_context(out: dict[str, Any]) -> str:
    spec = out.get("hookSpecificOutput")
    if isinstance(spec, dict):
        return str(spec.get("additionalContext") or "")
    return str(out.get("additionalContext") or "")


def stop_reminder(out: dict[str, Any]) -> tuple[str, str]:
    """(text for the agent, note for the user) from a Stop answer; empty when the turn may end."""
    if out.get("decision") == "block" and out.get("reason"):
        return str(out["reason"]), str(out.get("systemMessage") or "")
    return "", ""


def cli(args: list[str], stdin: str = "", session_id: str = "") -> tuple[int, str]:
    """Run the vault's beyin.py with these arguments; (exit code, output)."""
    if not args:
        raise ValueError("no command")
    if args[0] in DENIED:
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


def attach(agent: Any, channel: str) -> bool:
    """Make the vault the memory of an interactive agent: its protocol goes into the system prompt and ALICE delivers
    beyin's lifecycle hooks for the chat (agent._kasa_*). Replaces the retired alice.memory engine."""
    agent.memory, agent.memory_channel = None, channel
    if getattr(agent, "is_child", False) or not enabled(getattr(agent, "config", None)):
        return False
    try:
        text = protocol()
    except Exception:  # noqa: BLE001 - a broken vault must not stop ALICE from starting
        log.warning("memory vault unavailable", exc_info=True)
        return False
    if not text:
        return False
    agent.kasa = True
    agent.refresh_memory(force=True)
    return True


def prepare_soon() -> None:
    """Install or update the vault in the background (the first install takes a few seconds)."""
    if supported():
        threading.Thread(target=ensure, name="kasa-install", daemon=True).start()


# Beyin's own files and the generated views it rebuilds from its state: an import never copies these.
IMPORT_SKIP_ROOT = frozenset({"AGENTS.md", "CLAUDE.md", "beyin.py", "Beyni Guncelle.cmd", "receipts"})
IMPORT_SKIP_PATHS = ("daily/v3/", "knowledge/v3/", "📋 Templates/")


def _importable(rel: Path) -> bool:
    parts = rel.parts
    if not parts or any(p.startswith(".") for p in parts):  # .claude, .agents, .obsidian, .beyin-*, lock files
        return False
    if parts[0] in IMPORT_SKIP_ROOT:
        return False
    text = rel.as_posix()
    return not any(text.startswith(p) for p in IMPORT_SKIP_PATHS)


def import_vault(src: str | Path) -> dict[str, Any]:
    """Copy the user's notes from another beyin (or Obsidian) vault into ALICE's, once.

    Only the person's notes come over: beyin's managed files, other clients' folders and the generated receipt views
    stay behind (ALICE's vault has its own). A note that already exists here and differs is backed up first, under
    ~/.alice/backups/kasa-import-<time>/, then replaced. Nothing is deleted. Then the vault is synced."""
    import shutil
    import time

    src = Path(src).expanduser().resolve()
    vault = vault_dir().resolve()
    if not src.is_dir():
        raise ValueError(f"not a folder: {src}")
    if src == vault or src.is_relative_to(vault) or vault.is_relative_to(src):
        raise ValueError("the source must be a separate vault")
    if not ensure():
        raise RuntimeError("the memory vault is not available")
    backup = alice_home() / "backups" / time.strftime("kasa-import-%Y%m%d-%H%M%S")
    copied: list[str] = []
    replaced: list[str] = []
    same = 0
    for path in sorted(src.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(src)
        if not _importable(rel):
            continue
        dest = vault / rel
        if dest.is_file():
            if dest.read_bytes() == path.read_bytes():
                same += 1
                continue
            keep = backup / rel
            keep.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, keep)
            replaced.append(rel.as_posix())
        else:
            copied.append(rel.as_posix())
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
    code, out = cli(["sync"])
    return {"source": str(src), "copied": copied, "replaced": replaced, "unchanged": same,
            "backup": str(backup) if replaced else "", "sync_ok": code == 0, "sync": out[-2000:]}
