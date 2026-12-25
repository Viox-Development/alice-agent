"""Cloud workspaces (#1052): where a cloud chat's commands and files live on the server.

Every account gets one workspace: a folder under the workspace root (<root>/<account>, 3 GB project quota) and one
container that sees only that folder, at /ws. A chat is a folder /ws/<chat_id> in it, its default working folder. The
container starts on the first command and stops when the account has been idle (gc, every 5 minutes from a timer);
an account's container stops after workspace_idle without a command; a chat's folder is kept until the chat is deleted
or for workspace_keep after its last use (#1277).

Resources are shared, not allocated (the owner's policy): each workspace is capped at workspace_cpus cores (cpu.max)
with the same CPU weight as every other, workspace_memory RAM, workspace_pids processes and workspace_disk of disk;
nothing is reserved. When the whole pool uses more than workspace_pool_memory or workspace_max_running workspaces are
running commands, a new command waits its turn (shown as "sırada", queued) instead of failing.

Backends (one Sandbox interface):
  * LinuxPodman: the server. Every operation goes through the root helper (scripts/server/alice-ws, installed with
    workspace-setup.sh), run with `sudo -n`; the helper runs rootless Podman as the dedicated user alice-ws. The
    ALICE server user never runs a container itself and the helper never passes a user string through a shell.
  * WindowsStub: the design for a Windows server; not built yet (see its docstring).

Settings: the [server] table of the server's root config. Account cores run with their own ALICE_HOME, so the server
passes its root in ALICE_SERVER_ROOT and the settings come from <ALICE_SERVER_ROOT>/config.toml (else this process's
own config.toml, else the defaults below). The helper itself reads /etc/alice-ws/alice-ws.conf, which
workspace-setup.sh writes from the same table: limits can't be raised from inside an account.

On a PC none of this is used: `active()` is false and the tools behave as before.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Protocol, Sequence

from alice import hosts
from alice.config import alice_home

ACCOUNT_RX = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
CHAT_RX = re.compile(r"[A-Za-z0-9_-]{1,80}")
# The marker lines the helper writes to stderr around a wait for a slot (see the helper's header).
QUEUED_PREFIX = "[alice-ws] queued"
STARTED_RX = re.compile(r"^\[alice-ws\] started after (\d+) s\s*$")


@dataclass(frozen=True)
class Settings:
    """[server] workspace_* settings, with the defaults of the owner's resource policy."""
    workspace_root: str = "/srv/alice-ws"
    workspace_helper: str = "/usr/local/sbin/alice-ws"
    workspace_memory: str = "3g"
    workspace_cpus: float = 1
    workspace_disk: str = "3g"
    workspace_pids: int = 512
    workspace_idle: int = 1800  # the account's container stops after this long without a command
    workspace_keep: int = 259200  # a chat folder's life after its last use (3 days), unless the chat is deleted first
    workspace_image: str = "localhost/alice-ws:latest"
    workspace_pool_memory: str = "9g"
    workspace_max_running: int = 4
    workspace_pool_disk: str = "100g"
    workspace_backend: str = "auto"  # auto (by platform), podman, windows

    @classmethod
    def from_table(cls, table: dict[str, Any]) -> "Settings":
        """Known keys of a [server] table; values of the wrong type keep the default."""
        out: dict[str, Any] = {}
        for f in fields(cls):
            v = table.get(f.name)
            default = f.default
            if v is None or isinstance(v, bool):
                continue
            if isinstance(default, str) and isinstance(v, str) and v.strip():
                out[f.name] = v.strip()
            elif isinstance(default, int) and isinstance(v, int):
                out[f.name] = v
            elif isinstance(default, (int, float)) and isinstance(v, (int, float)) and f.name == "workspace_cpus":
                out[f.name] = float(v)
        return cls(**out)


_settings_cache: dict[str, tuple[tuple[int, int], Settings]] = {}
_settings_lock = threading.Lock()


def server_config_path() -> Path:
    """The config that holds the server-wide [server] table: the server root's, else this process's own."""
    root = os.environ.get("ALICE_SERVER_ROOT", "").strip()
    if root:
        return Path(root) / "config.toml"
    if active():
        raise WorkspaceError("cloud core requires ALICE_SERVER_ROOT")
    return alice_home() / "config.toml"


def settings() -> Settings:
    """The current settings, read again when the config file changes."""
    path = server_config_path()
    try:
        st = path.stat()
    except OSError:
        return Settings()
    # the size too, in nanoseconds: two writes inside one tick of a coarse clock (Windows) kept the same st_mtime, and
    # the second config was never read (#1569)
    mtime = (st.st_mtime_ns, st.st_size)
    with _settings_lock:
        hit = _settings_cache.get(str(path))
        if hit and hit[0] == mtime:
            return hit[1]
    try:
        table = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("server", {})
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        table = {}
    s = Settings.from_table(table if isinstance(table, dict) else {})
    with _settings_lock:
        _settings_cache[str(path)] = (mtime, s)
    return s


def check_account(account: str) -> str:
    if not isinstance(account, str) or not ACCOUNT_RX.fullmatch(account) or account == hosts.LOCAL_ACCOUNT:
        raise ValueError(f"invalid workspace account: {account!r}")
    return account


def check_chat(chat_id: str) -> str:
    if not isinstance(chat_id, str) or not CHAT_RX.fullmatch(chat_id):
        raise ValueError(f"invalid chat id for a workspace: {chat_id!r} (letters, digits, '-' and '_', up to 80)")
    return chat_id


class WorkspaceError(RuntimeError):
    """The helper failed (not installed, sudo refused, podman error)."""


# ------------------------------------------------------------------------------------------------- the interface
class Sandbox(Protocol):
    def root(self) -> Path: ...
    def account_dir(self, account: str) -> Path: ...
    def chat_dir(self, account: str, chat_id: str) -> Path: ...
    def wrap(self, argv: Sequence[str], cwd: Path | str, account: str) -> list[str]: ...
    def touch(self, account: str, chat_id: str) -> None: ...
    def release(self, account: str, chat_id: str) -> None: ...
    def gc(self, idle_seconds: int | None = None, keep_seconds: int | None = None) -> str: ...
    def stop(self, account: str) -> None: ...
    def remove(self, account: str) -> None: ...
    def status(self, account: str | None = None) -> list[dict[str, Any]]: ...


class LinuxPodman:
    """The server backend: rootless Podman driven by the root helper (see scripts/server/alice-ws)."""

    def __init__(self, conf: Settings | None = None, run: Any = None) -> None:
        self.conf = conf or settings()
        self._run = run or subprocess.run

    def _sudo(self) -> list[str]:
        return ["/usr/bin/sudo", "-n", self.conf.workspace_helper]

    def _helper(self, *args: str, timeout: float = 120) -> str:
        try:
            r = self._run([*self._sudo(), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, stdin=subprocess.DEVNULL, cwd="/", env=HELPER_ENV)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise WorkspaceError(f"workspace helper {args[0]}: {e}") from e
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip()[-800:]
            raise WorkspaceError(f"workspace helper {args[0]} failed (exit {r.returncode}): {err}")
        return r.stdout or ""

    def root(self) -> Path:
        return Path(self.conf.workspace_root)

    def account_dir(self, account: str) -> Path:
        d = self.root() / check_account(account)
        if not d.is_dir():
            self._helper("prepare", account)
        return d

    def chat_dir(self, account: str, chat_id: str) -> Path:
        self.touch(account, chat_id)
        return self.root() / account / chat_id  # opaque routing key, NOT a host working directory

    def inside(self, account: str, path: Path | str) -> Path:
        """path with links resolved, if it is inside the account's folder; PermissionError otherwise."""
        base = Path(os.path.realpath(self.account_dir(account)))
        real = Path(os.path.realpath(path))
        if real != base and base not in real.parents:
            raise PermissionError(f"{path} is outside this account's workspace ({base})")
        return real

    def wrap(self, argv: Sequence[str], cwd: Path | str, account: str) -> list[str]:
        """argv run inside the account's container, in the folder that cwd (a folder of a chat) is mapped to."""
        if not argv:
            raise ValueError("no command")
        # No host traversal (even realpath/stat) of user-controlled workspace contents.
        base = self.root() / check_account(account)
        try:
            rel = Path(cwd).relative_to(base)
        except ValueError as e:
            raise PermissionError("cwd outside account workspace") from e
        if ".." in rel.parts:
            raise PermissionError("cwd outside chat")
        if not rel.parts:
            raise PermissionError(f"commands run inside a chat's folder ({base}/<chat>), not in {base} itself")
        chat = check_chat(rel.parts[0])
        sub = "/".join(rel.parts[1:])
        out = [*self._sudo(), "exec", account, chat]
        if sub:
            out += ["--cwd", sub]
        return [*out, "--", *[str(a) for a in argv]]

    def touch(self, account: str, chat_id: str) -> None:
        self._helper("touch", check_account(account), check_chat(chat_id))

    def release(self, account: str, chat_id: str) -> None:
        self._helper("release", check_account(account), check_chat(chat_id))

    def gc(self, idle_seconds: int | None = None, keep_seconds: int | None = None) -> str:
        idle = self.conf.workspace_idle if idle_seconds is None else int(idle_seconds)
        keep = self.conf.workspace_keep if keep_seconds is None else int(keep_seconds)
        if idle < 0 or keep < 0:
            raise ValueError("idle and keep seconds must be >= 0")
        return self._helper("gc", str(idle), str(keep), timeout=600)

    def stop(self, account: str) -> None:
        self._helper("stop", check_account(account), timeout=60)

    def remove(self, account: str) -> None:
        self._helper("remove", check_account(account), timeout=300)

    def status(self, account: str | None = None) -> list[dict[str, Any]]:
        out = self._helper("status", *([check_account(account)] if account else []))
        rows = []
        for line in out.splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows

class WindowsStub:
    r"""Design of the Windows backend (a Windows server, e.g. a VDS); not built yet, every method raises.

    Isolation without containers, one workspace per account:
      * A local, non-admin user per account (ALICE-ws-<account>, random password kept by the service in DPAPI,
        "Deny log on locally/through RDP", not in Users/Remote Desktop Users), created by a setup script like
        workspace-setup.sh. Commands start with CreateProcessWithLogonW/CreateProcessAsUser as that user, so NTFS
        permissions confine them: the account folder D:\alice-ws\<account> grants Full control to that user and to
        the service user only (inheritance broken), the service's own data denies the workspace users.
      * A Job Object per account (JOB_OBJECT_LIMIT_JOB_MEMORY = workspace_memory, CPU rate control hard cap at
        workspace_cpus cores with equal weight, ACTIVE_PROCESS limit = workspace_pids, KILL_ON_JOB_CLOSE), so a
        command and its children share one budget and die together on stop/gc.
      * Disk: NTFS per-user quota on the workspace volume (fsutil quota modify) = workspace_disk, enforced.
      * Egress: Windows Firewall outbound block rules scoped to each workspace user's SID (169.254.0.0/16, RFC 1918,
        100.64.0.0/10, the host's addresses, loopback).
      * Admission: the same pool rules as Linux, with a named mutex + a slot file in the workspace root.
      * wrap() returns argv for a small runner (python -m alice.workspace_win) that logs on as the user, assigns the
        Job, sets the cwd to <account>\<chat>\<rel> and relays stdout/stderr and the queued/started markers.
    """

    def __init__(self, conf: Settings | None = None) -> None:
        self.conf = conf or settings()

    def _no(self) -> Any:
        raise NotImplementedError("cloud workspaces on a Windows server are not built yet (see WindowsStub)")

    def root(self) -> Path:
        return self._no()

    def account_dir(self, account: str) -> Path:
        return self._no()

    def chat_dir(self, account: str, chat_id: str) -> Path:
        return self._no()

    def inside(self, account: str, path: Path | str) -> Path:
        return self._no()

    def wrap(self, argv: Sequence[str], cwd: Path | str, account: str) -> list[str]:
        return self._no()

    def touch(self, account: str, chat_id: str) -> None:
        self._no()

    def release(self, account: str, chat_id: str) -> None:
        self._no()

    def gc(self, idle_seconds: int | None = None, keep_seconds: int | None = None) -> str:
        return self._no()

    def stop(self, account: str) -> None:
        self._no()

    def remove(self, account: str) -> None:
        self._no()

    def status(self, account: str | None = None) -> list[dict[str, Any]]:
        return self._no()

# ------------------------------------------------------------------------------------------- module-level helpers
def backend(conf: Settings | None = None) -> LinuxPodman | WindowsStub:
    """The backend for this server: workspace_backend, or by platform when it is "auto"."""
    conf = conf or settings()
    kind = conf.workspace_backend.lower()
    if kind == "auto":
        kind = "podman" if sys.platform == "linux" else "windows"
    if kind == "podman":
        return LinuxPodman(conf)
    if kind == "windows":
        return WindowsStub(conf)
    raise ValueError(f"unknown workspace_backend: {conf.workspace_backend!r} (auto, podman or windows)")


def active() -> bool:
    """True in a cloud chat process (the server's account cores): commands and files go through the workspace."""
    return bool(os.environ.get("ALICE_HOST") or os.environ.get("ALICE_SERVER_ROOT"))


def account() -> str:
    """The account this process works for."""
    if os.environ.get("ALICE_HOST") != hosts.CLOUD:
        raise WorkspaceError("cloud account host not configured")
    return check_account(hosts.account_id())


_process_account = account  # for functions whose `account` parameter hides this one


# The contract of the cloud chat runtime (#1050): chat_dir() gives a chat its cwd, touch() marks it used, release()
# ends its session when the chat is deleted (the folder goes with the next gc), stop() stops the account's container. The returned path is a
# routing key for the tools (they map it to /ws/<chat> inside the container), never a folder the server process opens.
def chat_dir(account: str, chat_id: str) -> Path:
    """The working folder of a chat of account (made on first use): set it as the chat's ToolContext.cwd."""
    return backend().chat_dir(check_account(account), check_chat(chat_id))


def touch(account: str, chat_id: str) -> None:
    """The chat was used now: keeps its folder and the account's container from the idle cleanup."""
    backend().touch(check_account(account), check_chat(chat_id))


def release(account: str, chat_id: str) -> None:
    """The chat was deleted: its folder is removed by the next gc, without waiting for workspace_keep."""
    backend().release(check_account(account), check_chat(chat_id))


def stop(account: str | None = None) -> None:
    """Stop the account's container now (this process's account by default); it starts again with the next command."""
    backend().stop(check_account(account) if account is not None else _process_account())


def remove(account: str) -> None:
    """Delete the account's whole workspace (container, every chat folder, its quota): when the account is deleted."""
    backend().remove(check_account(account))


def chat_kept(account: str, chat_id: str) -> bool:
    """Does the chat's folder still exist? Read from the helper's status, which never touches the chat, so asking
    doesn't move its clock (#1277)."""
    account, chat_id = check_account(account), check_chat(chat_id)
    for row in backend().status(account):
        if row.get("account") == account:
            return any(isinstance(c, dict) and c.get("id") == chat_id for c in row.get("chats") or [])
    return False


def idle_words(seconds: int) -> str:
    """A workspace time in words for the model: "30 minutes", "2 hours", "3 days"."""
    if seconds >= 2 * 86400 and seconds % 86400 == 0:
        return f"{seconds // 86400} days"
    if seconds >= 7200 and seconds % 3600 == 0:
        return f"{seconds // 3600} hours"
    if seconds >= 120:
        return f"{round(seconds / 60)} minutes"
    return f"{seconds} seconds"


def chat_cwd(chat_id: str) -> Path:
    """chat_dir() for the account of this process (an account core)."""
    return chat_dir(account(), chat_id)


def end_chat(chat_id: str) -> None:
    """release() for the account of this process: the chat was deleted."""
    release(account(), chat_id)


def confine(path: Path | str) -> Path:
    """In a cloud chat, the real path (links resolved) if it is inside this account's workspace, else PermissionError.
    On a PC the path is returned as it is."""
    if not active():
        return Path(path)
    return backend().inside(account(), path)


def wrap_command(argv: Sequence[str], cwd: Path | str) -> list[str]:
    """argv to start a cloud chat's command in its workspace."""
    return backend().wrap(argv, cwd, account())


def marker(line: str) -> tuple[str, str] | None:
    """A helper marker on stderr: ("queued", reason), ("started", seconds waited), or None for ordinary output."""
    text = line.strip()
    if text.startswith(QUEUED_PREFIX):
        return "queued", text.partition(":")[2].strip()
    m = STARTED_RX.match(text)
    if m:
        return "started", m.group(1)
    return None


def split_markers(err: str) -> tuple[str, str]:
    """stderr without the helper's queued/started lines, and a note for the tool result ("" if it didn't wait)."""
    keep, reason, waited = [], "", None
    for line in err.splitlines(keepends=True):
        m = marker(line)
        if m is None:
            keep.append(line)
        elif m[0] == "queued":
            reason = m[1]
        else:
            waited = int(m[1])
    if not reason and waited is None:
        return err, ""
    if waited is None:
        return "".join(keep), f"[workspace: queued (sırada): {reason}; the command did not get a slot]"
    return "".join(keep), f"[workspace: queued (sırada) {waited} s before it started ({reason}); this is not an error]"


def cloud_argv(command: str = "", python: bool = False) -> list[str]:
    """The command line inside the workspace container (Linux, bash), before wrap()."""
    if python:
        return ["python3", "-X", "utf8", "-"]
    return ["/bin/bash", "-lc", command]


HELPER_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}
WORKER = ["/opt/worker/bin/python", "-I", "-m", "alice.workspace_worker"]
MAX_BYTES = 4 * 1024 * 1024
QUEUE_MAX = 1800  # longest wait for a slot (seconds) before the command gives up


def _exchange(ctx, argv, data, timeout):
    """Bound both directions. Never spool unlimited command output onto the host. data: bytes, or a file to send whole.

    The helper emits a ready delimiter BEFORE starting any untrusted process;
    only the preamble can suspend the execution timeout or emit progress.
    """
    from alice.tools.shell import track_foreground

    if not isinstance(data, Path) and len(data) > MAX_BYTES:
        raise WorkspaceError("workspace input too large")
    out, err = bytearray(), bytearray()
    started = threading.Event()
    queued = threading.Event()
    overflow = threading.Event()
    note = []

    def drain(pipe, buf):
        with pipe:
            if buf is err:
                for _ in range(16):
                    line = pipe.readline(1024)
                    if not line:
                        return
                    if line == b"[alice-ws] ready\n":
                        started.set()
                        break
                    m = marker(line.decode(errors="replace"))
                    if m and m[0] == "queued":
                        queued.set()
                        ctx.emit(f"sırada (queued): {m[1]}")
                    if m and m[0] == "started":
                        note.append(f"[workspace: queued (sırada) {m[1]} s]")
                        ctx.emit(f"başladı (started) after {m[1]} s")
                else:
                    overflow.set()
                    return
            while chunk := pipe.read1(65536):
                if len(buf) + len(chunk) > MAX_BYTES:
                    overflow.set()
                    return
                buf.extend(chunk)

    def feed(pipe):
        try:
            with pipe:
                if isinstance(data, Path):  # an attached file (put())
                    with data.open("rb") as f:
                        shutil.copyfileobj(f, pipe, 1 << 20)
                else:
                    pipe.write(data)
        except BrokenPipeError:
            pass  # the program ended without reading all of it

    pop = subprocess.Popen(argv, cwd="/", env=HELPER_ENV, stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with track_foreground(ctx, pop):
        threads = [threading.Thread(target=fn, args=args, daemon=True) for fn, args in
                   [(drain, (pop.stdout, out)), (drain, (pop.stderr, err)), (feed, (pop.stdin,))]]
        try:
            for thread in threads:
                thread.start()
            deadline = time.monotonic() + 120
            queue_deadline = time.monotonic() + QUEUE_MAX
            executing = False
            while pop.poll() is None:
                if ctx.cancelled() or overflow.is_set():
                    raise WorkspaceError("workspace cancelled or output limit exceeded")
                if not executing and started.is_set():
                    executing = True
                    deadline = time.monotonic() + timeout
                if (executing or not queued.is_set()) and time.monotonic() > deadline:
                    raise WorkspaceError("workspace timeout" if executing else "the workspace helper did not start")
                if not executing and queued.is_set() and time.monotonic() > queue_deadline:
                    raise WorkspaceError(f"no workspace slot after {QUEUE_MAX} s in the queue (sırada); try again later")
                try:
                    pop.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    pass  # still running: look at the limits again
            for thread in threads:
                thread.join(2)
            if overflow.is_set() or any(t.is_alive() for t in threads):
                raise WorkspaceError("workspace incomplete or excessive output")
            if not started.is_set():
                raise WorkspaceError(f"workspace helper refused execution (exit {pop.returncode})")
            return pop.returncode, bytes(out), err.decode(errors="replace"), "".join(note)
        finally:
            if pop.poll() is None:
                pop.terminate()
                try:
                    pop.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    pop.kill()
                    pop.wait()



MAX_IMAGES = 8
MAX_IMAGE_B64 = 8 * 1024 * 1024  # characters of base64 per picture


def _checked_images(images: Any) -> list[str]:
    """Pictures a workspace tool sends back: only inline base64 PNG/JPEG/GIF/WebP data, at most MAX_IMAGES and
    MAX_IMAGE_B64 each. The worker runs in the container, so anything else (a path, a URL) is refused instead of
    being opened on the server."""
    import base64
    import binascii

    if not isinstance(images, list) or len(images) > MAX_IMAGES:
        raise WorkspaceError("invalid workspace images")
    for s in images:
        if not isinstance(s, str) or not s or len(s) > MAX_IMAGE_B64:
            raise WorkspaceError("invalid workspace images")
        try:
            head = base64.b64decode(s[:64] + "=" * (-len(s[:64]) % 4), validate=True)
        except (binascii.Error, ValueError):
            raise WorkspaceError("invalid workspace images") from None
        if not (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8\xff") or head.startswith(b"GIF8")
                or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")):
            raise WorkspaceError("invalid workspace images")
    return images


ATTACHED = "attachments"  # the folder in a chat's workspace that the files of its messages go to
PUT_SECONDS = 300


def put(ctx, src: Path, name: str) -> dict[str, Any]:
    """An attached file goes into the chat's folder and is read there, in the account's container (#1725): {"path"
    (relative to the chat's folder), "doc" (alice/docread.py)}. The server process only passes its bytes on."""
    from alice.docread import Doc

    argv = wrap_command([*WORKER, "put", name, str(src.stat().st_size)], Path(ctx.cwd))
    rc, out, _err, _note = _exchange(ctx, argv, src, PUT_SECONDS)
    ctx.state["workspace_used"] = time.time()
    try:
        reply = json.loads(out) if rc == 0 else None
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        raise WorkspaceError(f"workspace worker failed (exit {rc})")
    if reply.get("error"):
        raise WorkspaceError(str(reply.get("text"))[:300])
    path, doc = reply.get("path"), reply.get("doc")
    if not isinstance(path, str) or Path(path).parts[:1] != (ATTACHED,) or len(Path(path).parts) != 2 or not isinstance(doc, dict):
        raise WorkspaceError("invalid workspace result")
    pages = doc.get("pages")
    return {"path": path, "doc": Doc(str(doc.get("kind") or "file")[:80], str(doc.get("text") or ""), bool(doc.get("cut")),
                                     str(doc.get("note") or "")[:500], pages if type(pages) is int else 0,
                                     _checked_images(doc.get("images") or []))}


def _reads_attached(name: str, args: dict[str, Any], cwd: Path) -> bool:
    if name != "read_file":
        return False
    path = os.path.normpath(str(args.get("path") or "")).replace("\\", "/")
    return path.removeprefix(f"/ws/{cwd.name}/").startswith(ATTACHED + "/")


def invoke(ctx, name: str, args: dict[str, Any]):
    """Only command argv or a narrow JSON request crosses into the account container.
    Replies are data: no file cards, host paths, arbitrary state, pickle or callbacks.
    """
    from alice.tools.base import ToolError, ToolResult
    from alice.tools.files import READ_PARTS
    from alice.tools.placement import WORKER_TOOLS

    try:
        if not active() or (name != "run_command" and name not in WORKER_TOOLS):
            raise WorkspaceError(f"{name} is not available in a cloud workspace")
        cwd = Path(ctx.cwd)
        limit = max(1000, min(100000, int(ctx.config.agent.get("tool_output_chars", 12000))))
        timeout = max(1, min(1800, int(args.get("timeout", 120))))
        if name == "run_command":
            if args.get("unsandboxed") or args.get("background"):
                raise WorkspaceError("unsandboxed and background commands are disabled in cloud")
            command, python = args.get("command") or "", args.get("python") or ""
            if bool(command.strip()) == bool(python) or (python and args.get("stdin")):
                raise WorkspaceError("give either a command with optional stdin, or python")
            if args.get("cwd"):
                sub = Path(args["cwd"])
                if sub.is_absolute() or sub.drive or ".." in sub.parts:
                    raise WorkspaceError("cwd outside chat")
                cwd /= sub
            argv = cloud_argv(command, bool(python))
            data = (python or args.get("stdin") or "").encode()
        else:
            argv = WORKER
            reads = ctx.state.setdefault("workspace_reads", {})
            data = json.dumps({"name": name, "args": args, "limit": limit,
                               "reads": dict(reads)}).encode()
        rc, out, err, note = _exchange(ctx, wrap_command(argv, cwd), data, timeout)
        # The helper stamps the chat's last use when an exec ends: the cloud chat compares this with workspace_keep to
        # see whether the cleanup may have removed the chat's folder before the next turn (#1277).
        ctx.state["workspace_used"] = time.time()
        if name == "run_command":
            body = (out.decode(errors="replace") + ("\n" + err if err else ""))[:limit]
            if rc in (137, -9):
                body += (f"\n[workspace: the command was killed (signal 9); the usual cause is the workspace memory "
                         f"limit ({settings().workspace_memory})]")
            return ToolResult(f"exit code {rc}\n{body}\n{note}".rstrip(), is_error=rc != 0)
        if rc:
            raise WorkspaceError(f"workspace worker failed (exit {rc})")
        reply = json.loads(out)
        if not isinstance(reply, dict) or not isinstance(reply.get("text"), str):
            raise WorkspaceError("invalid workspace result")
        if reply.get("error"):
            raise ToolError(reply["text"][:limit])
        for path, stamp in reply.get("reads", {}).items():
            if (len(path) <= 1024 and path.startswith("/ws/") and isinstance(stamp, list)
                    and 2 <= len(stamp) <= 2 + 2 * READ_PARTS and len(stamp) % 2 == 0
                    and all(type(n) is int and abs(n) < 2**64 for n in stamp)):
                reads[path] = stamp
        while len(reads) > 512:
            reads.pop(next(iter(reads)), None)
        images = _checked_images(reply.get("images", []))
        text = reply["text"][:limit]
        if _reads_attached(name, args, cwd):  # outside content each time it is read, as on the PC (tools/files.py)
            from alice import guard

            if guard.enabled(ctx):
                guard.mark(ctx, "attached file")
                text = guard.wrap("attached file", text)
        return ToolResult((text + "\n" + note).rstrip(), images=images,
                          diff=str(reply.get("diff", ""))[:limit], is_error=bool(reply.get("failed")))
    except (ValueError, OSError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError) as e:
        raise ToolError(f"cloud workspace: {e}") from e
