"""ALICE server (#1050): the headless runtime that keeps the cloud chats of every account.

Usage:
  alice server run [--scan SECONDS]   start one headless core per account and keep them running
  alice server list                   accounts on this server, their size and whether they may run commands
  alice server tools <account> on|off   let an account's cloud chats run commands and code here, or not
  alice server invite                 a code that opens one account without mail or Google sign-in
  alice server reports                answers people reported, one JSON line each
  alice server add <account>          make the folder of a new account (lower-case letters, digits, - and _)
  alice server remove <account> [--yes]   delete an account for good: its core, folder, rows and workspace
  alice server account <account> [--once]   run one account's core (the server starts this itself)
  alice server api [--host H] [--port P] [--cert FILE --key FILE] [--trust-proxy]
                                      the account server: sign-in, devices and vaults (#1054)

The server's own ALICE_HOME holds accounts/<id>/, each a complete ALICE_HOME. `alice server run` starts one process
per account folder with that folder as ALICE_HOME, ALICE_ACCOUNT=<id> and ALICE_HOST=cloud, so one account's data
and caches can never reach another's, and starts or stops processes as folders come and go. A process that dies is
started again after a wait that doubles each time, up to five minutes, and starts at the shortest wait again once a
process has stayed up for a while.

A process gets only a small, fixed set of the server's environment variables, never the server's own keys or
tokens, and its HOME is its account folder. On the server the core watches feeds and runs scheduled jobs, standing
tasks and rules; nothing that needs a PC is started (no HUD, voice, desktop app, phone bridge or sims).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from alice import hosts
from alice.config import alice_home
from alice.i18n import _

FIRST_WAIT = 2.0  # seconds before the first restart of a core that died
MAX_WAIT = 300.0  # restarts never wait longer than this
HEALTHY = 120.0  # a core that stayed up this long counts as healthy again: the next wait is FIRST_WAIT
SCAN = 10.0  # how often the account folders are looked at
IDLE = 1800.0  # an account with nothing that runs by itself keeps its core this long after its last request (#1271)
PENDING = "pending"  # in an accounts-removed or accounts-emptying marker: the folder and the workspace still have to go
DONE = "done"  # in an accounts-emptying marker: they are gone, and the account may be used again once its rows are too
EMPTY_WAIT = 20.0  # seconds the account API waits for that; an app waits 30 for an answer
CLOSE_WAIT = 8.0  # ... and, before that, for a sync pass that is writing into the account's folder
MAX_TURN = 3600.0  # a turn that says it is running for longer than this no longer keeps its core
MAX_CORES = 60  # cores at once ([server] max_cores): an idle one takes about 60 MB
WAKE_NAME = "wake"  # touched in the account folder by the account API on each cloud app request

# The only variables a core inherits from the server. Keys, tokens and anything else the server was started with
# stay with the server.
PASS_ENV = ("PATH", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT",
            "WINDIR", "COMSPEC", "PATHEXT", "PYTHONPATH", "VIRTUAL_ENV", "SSL_CERT_FILE", "SSL_CERT_DIR",
            "REQUESTS_CA_BUNDLE", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")


class Proc(Protocol):
    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> Any: ...


@dataclass
class _Core:
    proc: Proc | None = None
    started: float = 0.0
    fails: int = 0
    next_try: float = 0.0


def child_env(account: str, root: Path, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment of an account's core: the allowed variables of base (os.environ by default), the account's own
    ALICE_HOME, ALICE_ACCOUNT, ALICE_HOST=cloud, and HOME set to the account folder."""
    base = os.environ if base is None else base
    env = {k: base[k] for k in PASS_ENV if k in base}
    env = hosts.account_env(account, root, base=env)
    env["HOME"] = env["USERPROFILE"] = env["ALICE_HOME"]
    # Where the server's own config.toml is: a core reads its [server] settings from there. Nothing secret lives
    # at this path that a core could use; the server's keys stay in ALICE_KEY_FILE and are never handed down.
    env["ALICE_SERVER_ROOT"] = str(root)
    env["PYTHONUNBUFFERED"] = "1"
    return env


def spawn(account: str, root: Path) -> Proc:
    """Start the core of one account; its output goes to core.log in the account folder."""
    home = hosts.account_home(account, root)
    log = home / "core.log"
    try:
        if log.stat().st_size > 2_000_000:
            log.replace(log.with_suffix(".log.1"))
    except OSError:
        pass  # no log yet, or it can't be moved: it is written on
    with open(log, "a", encoding="utf-8") as out:
        return subprocess.Popen([sys.executable, "-m", "alice", "server", "account", account], env=child_env(account, root),
                                cwd=str(home), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                close_fds=True)


def add_account(account: str, root: Path | None = None) -> Path:
    """Make the folder of a new account, readable only by the server's user. Returns it."""
    if account == hosts.LOCAL_ACCOUNT:
        raise ValueError(f"invalid account: {account!r}")
    home = hosts.account_home(account, root)
    home.parent.mkdir(parents=True, exist_ok=True)
    home.mkdir(mode=0o700, exist_ok=True)
    if sys.platform != "win32":
        os.chmod(home, 0o700)
    return home


def _end_pid(pidfile: Path, cmdline_part: str, wait: float) -> None:
    """End the process named in pidfile, only if its command line holds cmdline_part (a pid can be reused), and wait
    until it is gone."""
    import psutil

    try:
        pid = int(pidfile.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return
    try:
        proc = psutil.Process(pid)
        if pid == os.getpid() or cmdline_part not in " ".join(proc.cmdline()):
            return
        proc.terminate()
        try:
            proc.wait(wait)
        except psutil.TimeoutExpired:
            proc.kill()
            proc.wait(5)
    except psutil.Error:
        pass  # gone already


def remove_account(account: str, root: Path | None = None,
                   remove_workspace: Callable[[str], None] | None = None) -> list[str]:
    """Delete an account for good (#1271). Returns what could not be done; the rest is done.

    The order matters, because a running core and the account sync write into the folder again within seconds:
    first the marker (hosts.removed_marker), so the supervisor and the sync leave the account alone; then its rows
    in the account database (its devices can't sign in or sync any more); then its core and that core's CLIProxyAPI
    are ended and waited for; then the folder goes, and last its cloud workspace."""
    from alice.account import serve
    from alice.account import store as st

    if not account or account == hosts.LOCAL_ACCOUNT:
        raise ValueError(f"invalid account: {account!r}")
    root = root if root is not None else alice_home()
    marker = hosts.removed_marker(account, root)
    marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker.touch()
    db = serve.database(root)
    if db.exists():
        # The secret only matters for passwords and authenticators; deleting rows reads neither, so this needs no
        # access to the server's key store.
        accounts = st.AccountStore(db, bytes(32))
        try:
            accounts.remove_account(account)
        finally:
            accounts.close()
    left = _delete_data(account, root, remove_workspace)
    marker.write_text("", encoding="utf-8")
    return left


def mark_removed(account: str, root: Path) -> None:
    """An account was deleted from the app (alice/account/api.py): nothing may start its core or write into its folder
    any more. `alice server run` ends the core and deletes the folder and the workspace (Supervisor.finish_removals);
    the account API itself may not: it runs without the right to use the workspace helper."""
    _close(account, hosts.removed_marker(account, root))


def _close(account: str, marker: Path, must: bool = False) -> bool:
    """Write PENDING into marker, whole or not at all, once no sync pass of this process is writing into the account's
    folder any more; one that comes later sees the marker (hosts.is_closed). must: not while one still is."""
    marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    part = marker.parent.parent / f".{marker.parent.name}-{account}.part"
    part.write_text(PENDING, encoding="utf-8")
    lock = hosts.account_lock(account)
    held = lock.acquire(timeout=CLOSE_WAIT)
    if must and not held:
        part.unlink(missing_ok=True)
        return False
    try:
        os.replace(part, marker)
        return True
    finally:
        if held:
            lock.release()


def empty_account(account: str, root: Path, wait: float = EMPTY_WAIT) -> bool:
    """An account starts over (alice/account/api.py): have `alice server run` delete everything it keeps outside the
    account database, as for a deleted account, and say whether that is done. Asked again, it goes on waiting. The
    account stays closed until reopen_account()."""
    marker = hosts.emptying_marker(account, root)
    if not marker.exists() and not _close(account, marker, must=True):
        return False
    end = time.monotonic() + wait
    while True:
        try:
            if marker.read_text(encoding="utf-8") == DONE:
                return True
        except OSError:
            pass  # not written yet
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)


def reopen_account(account: str, root: Path) -> None:
    """After empty_account(), once the account's rows are gone too: a new, empty folder, and the account works again."""
    if not hosts.is_removed(account, root):
        add_account(account, root)
    hosts.emptying_marker(account, root).unlink(missing_ok=True)


def emptied_accounts(root: Path) -> list[str]:
    """The accounts that empty_account() closed and whose data is gone."""
    try:
        return sorted(m.name for m in (root / "accounts-emptying").iterdir() if m.read_text(encoding="utf-8") == DONE)
    except OSError:
        return []


def _has_workspaces() -> bool:
    """Were cloud workspaces ever set up on this server? Without their helper no account has one."""
    from alice import workspace

    return sys.platform != "linux" or os.path.lexists(workspace.settings().workspace_helper)


def _delete_data(account: str, root: Path, remove_workspace: Callable[[str], None] | None,
                 forget: bool = True) -> list[str]:
    """End the account's core and CLIProxyAPI, delete its folder, then its workspace. What couldn't be done. forget: the
    account itself goes too, so whether it may run commands is forgotten with it."""
    import shutil

    left: list[str] = []
    home = hosts.account_home(account, root)
    _end_pid(home / "core.pid", f"server account {account}", 30)
    _end_pid(home / "cliproxy" / "cliproxy.pid", str(home / "cliproxy" / "config.yaml"), 10)
    shutil.rmtree(home, ignore_errors=True)
    if home.exists():
        left.append(_("The folder {path} is still there.", path=home))
    if forget:
        hosts.limited_marker(account, root).unlink(missing_ok=True)
    try:
        if remove_workspace is None:
            from alice import workspace

            remove_workspace = workspace.remove
        remove_workspace(account)
    except Exception as e:  # noqa: BLE001 - the rest is done; the workspace can be removed by hand
        if not _has_workspaces():
            return left
        left.append(_("The workspace wasn't removed ({error}); as root: alice-ws remove {account}",
                      error=str(e)[:200], account=account))
    return left


def wake(home: Path) -> None:
    """Note a request for the account (the account API calls it): its core is started if it sleeps, and kept."""
    try:
        (home / WAKE_NAME).touch()
    except OSError:
        pass  # no folder: no such account here


def folder_size(folder: Path) -> int:
    """Bytes of the files under folder; links aren't followed."""
    total = 0
    for base, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += os.lstat(os.path.join(base, name)).st_size
            except OSError:
                pass  # gone meanwhile
    return total


def _lines(path: Path) -> bool:
    try:
        return any(line.strip() and not line.lstrip().startswith("#") for line in
                   path.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return False


def _json_items(path: Path) -> bool:
    import json

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True  # can't tell: keep the core
    return any(data.values()) if isinstance(data, dict) else bool(data)


def _standing(path: Path) -> bool:
    import sqlite3

    if not path.exists():
        return False
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2) as db:
            return bool(db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
    except sqlite3.Error:
        return True  # can't tell: keep the core


def _login(path: Path) -> bool:
    """Is this a login CLIProxyAPI can use, by its shape: a JSON object that names its provider and holds a token? An
    empty or broken file answers nobody, so it is no reason to keep a core running."""
    import json

    try:
        if path.stat().st_size > 1_000_000:
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(data, dict) and isinstance(data.get("type"), str) and bool(data["type"]) and any(
        isinstance(v, (str, dict)) and len(v) > 0 and ("token" in k or "key" in k or "cookie" in k) for k, v in data.items())


def _keys(path: Path) -> bool:
    """Does the .env give anything a value?"""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    return any(not line.lstrip().startswith("#") and line.partition("=")[0].strip().isidentifier()
               and line.partition("=")[2].strip().strip("\"'") for line in lines)


def running_turn(home: Path, now: float) -> bool:
    """Is the account's core answering a message right now? Read from its own list of messages
    (alice/account/cloud_chat.py)."""
    import sqlite3

    path = home / "cloud-chats.sqlite3"
    if not path.exists():
        return False
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
        try:
            return db.execute("SELECT 1 FROM turns WHERE state IN ('queued', 'running') AND created > ? LIMIT 1",
                              (now - MAX_TURN,)).fetchone() is not None
        finally:
            db.close()
    except sqlite3.OperationalError as e:
        return "locked" in str(e) or "busy" in str(e)  # it is writing: don't end it now


def runs_by_itself(home: Path) -> bool:
    """Whether the account has anything its core does without being asked (#1271): a model to answer with (a
    subscription login or a key in .env), rules, scheduled or standing tasks, feeds or watched PRs. Such an account
    keeps its core all the time, as before; one with none of these loses nothing while its core sleeps, because
    nothing would run in it."""
    try:
        if any(p.suffix == ".json" and _login(p) for p in (home / "cliproxy" / "auths").iterdir()):
            return True
    except OSError:
        pass  # no auth folder yet: no login
    return (_keys(home / ".env") or _lines(home / "feeds.toml") or _json_items(home / "rules.json")
            or _json_items(home / "tasks.json") or _json_items(home / "prwatch.json")
            or _standing(home / "standing-tasks.db"))


def idle_seconds(root: Path) -> float:
    """[server] core_idle_minutes from the server's config.toml (30 by default; 0 keeps every core running)."""
    import tomllib

    try:
        table = tomllib.loads((root / "config.toml").read_text(encoding="utf-8-sig")).get("server", {})
        minutes = float(table.get("core_idle_minutes", IDLE / 60))
    except FileNotFoundError:
        return IDLE
    except (OSError, ValueError, TypeError, AttributeError, tomllib.TOMLDecodeError):
        return IDLE
    return max(0.0, minutes * 60)


def max_cores(root: Path) -> int:
    """[server] max_cores: how many accounts' cores run at once; the ones used last keep theirs."""
    from alice.account import settings

    try:
        value = settings.table(root).get("max_cores", MAX_CORES)
    except ValueError:
        return MAX_CORES
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else MAX_CORES


class Supervisor:
    """Keeps one core running for each account folder under root/accounts that needs one: an account with nothing
    that runs by itself (runs_by_itself) gets its core on a request and loses it after `idle` seconds without one. So does
    an account that signed up by itself (hosts.is_limited): it can only chat, and what it uploads must not be able to
    keep a process running. A core that is answering a message is never ended for being idle or one too many."""

    def __init__(self, root: Path, spawn: Callable[[str, Path], Proc] = spawn,
                 clock: Callable[[], float] = time.monotonic, log: Callable[[str], None] | None = None,
                 idle: float | None = None, wall: Callable[[], float] = time.time, most: int | None = None):
        self.root = root
        self.spawn = spawn
        self.clock = clock
        self.wall = wall  # the wake file's time is a wall-clock time
        self.idle = idle_seconds(root) if idle is None else idle
        self.most = max_cores(root) if most is None else most
        self._looked = 0.0  # wall-clock time of the last sync()
        self._removals: dict[str, float] = {}  # account: when deleting its data is tried again
        self.log = log or (lambda line: print(line, flush=True))
        self.cores: dict[str, _Core] = {}
        self.stop_event = threading.Event()

    def _needed(self, account: str) -> bool:
        if self.idle <= 0:
            return True
        home = hosts.account_home(account, self.root)
        try:
            if self.wall() - (home / WAKE_NAME).stat().st_mtime < self.idle:
                return True
        except OSError:
            pass  # no wake file: no request since the folder was made
        return not hosts.is_limited(account, self.root) and runs_by_itself(home)

    def _busy(self, account: str) -> bool:
        core = self.cores.get(account)
        return core is not None and core.proc is not None and core.proc.poll() is None \
            and running_turn(hosts.account_home(account, self.root), self.wall())

    def _last_used(self, account: str) -> float:
        try:
            return (hosts.account_home(account, self.root) / WAKE_NAME).stat().st_mtime
        except OSError:
            return 0.0

    def _chosen(self, wanted: set[str]) -> set[str]:
        """The accounts that get a core now: those answering a message, then those that need one, at most self.most, the
        last used first."""
        busy = {a for a in wanted if self._busy(a)}
        need = [a for a in wanted if a not in busy and self._needed(a)]
        return busy | set(sorted(need, key=lambda a: (-self._last_used(a), a))[:max(0, self.most - len(busy))])

    def finish_removals(self, remove_workspace: Callable[[str], None] | None = None) -> None:
        """Delete what is left of accounts that were deleted from the app (mark_removed) or start over (empty_account).
        A deleted account whose folder is back, because something was still writing into it, is deleted once more."""
        now = self.clock()
        for folder, done, why in (("accounts-removed", "", "deleted from the app"), ("accounts-emptying", DONE, "starting over")):
            try:
                markers = list((self.root / folder).iterdir())
            except OSError:
                continue
            for marker in markers:
                account = marker.name
                try:
                    if now < self._removals.get(account, 0):
                        continue
                    said = marker.read_text(encoding="utf-8")
                    if said == DONE if done else (
                            said != PENDING and not hosts.account_home(account, self.root).exists()):
                        continue
                    left = _delete_data(account, self.root, remove_workspace, forget=not done)
                    if not left:
                        marker.write_text(done, encoding="utf-8")
                        self._removals.pop(account, None)
                        self.log(f"[server] {account}: {why}, its data is gone")
                        continue
                except (OSError, ValueError) as e:
                    left = [type(e).__name__]
                # Someone waits for an account that starts over, so that is tried again sooner.
                self._removals[account] = now + (FIRST_WAIT if done else MAX_WAIT)
                self.log(f"[server] {account}: {why}, still left: {'; '.join(left)}")

    def _someone_waits(self) -> bool:
        """Is a person waiting: for a sleeping core that was asked something, or for an account that starts over to be
        empty (empty_account)?"""
        if any(c.proc is None and self.clock() >= c.next_try and self._last_used(a) > self._looked for a, c in self.cores.items()):
            return True
        try:
            return any(m.read_text(encoding="utf-8") != DONE and self.clock() >= self._removals.get(m.name, 0)
                       for m in (self.root / "accounts-emptying").iterdir())
        except OSError:
            return False

    def running(self) -> list[str]:
        return sorted(a for a, c in self.cores.items() if c.proc is not None and c.proc.poll() is None)

    def sync(self) -> None:
        """Start cores for new accounts, stop those whose folder is gone, restart the ones that died when their wait
        is over."""
        now = self.clock()
        self._looked = self.wall()
        wanted = set(hosts.accounts(self.root))
        for account in sorted(set(self.cores) - wanted):
            self._end(account, self.cores.pop(account))
            self.log(f"[server] {account}: folder or account removed, core stopped")
        self.finish_removals()
        chosen = self._chosen(wanted)
        for account in sorted(wanted):
            core = self.cores.setdefault(account, _Core())
            needed = account in chosen
            if core.proc is not None:
                code = core.proc.poll()
                if code is None:
                    if not needed:
                        self._end(account, core)
                        core.fails = 0
                        why = "too many cores at once" if len(chosen) >= self.most else "idle with nothing to run"
                        self.log(f"[server] {account}: {why}, core stopped until a request")
                    continue
                if now - core.started >= HEALTHY:
                    core.fails = 0
                core.fails += 1
                core.proc = None
                core.next_try = now + min(MAX_WAIT, FIRST_WAIT * 2 ** (core.fails - 1))
                self.log(f"[server] {account}: core exited ({code}), starting again in "
                         f"{core.next_try - now:g} s")
                continue
            if now < core.next_try or not needed:
                continue
            try:
                core.proc = self.spawn(account, self.root)
            except (OSError, ValueError) as e:
                core.fails += 1
                core.next_try = now + min(MAX_WAIT, FIRST_WAIT * 2 ** (core.fails - 1))
                self.log(f"[server] {account}: could not start the core: {e}")
                continue
            core.started = now
            self.log(f"[server] {account}: core started")

    def _end(self, account: str, core: _Core) -> None:
        proc = core.proc
        core.proc = None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    def stop(self) -> None:
        self.stop_event.set()
        for account in sorted(self.cores):
            self._end(account, self.cores[account])

    def run_forever(self, scan: float = SCAN) -> None:
        try:
            while not self.stop_event.is_set():
                self.sync()
                end = self.clock() + scan
                while not self.stop_event.wait(min(1.0, scan)) and self.clock() < end:
                    if self._someone_waits():
                        break
        finally:
            self.stop()


# --------------------------------------------------------------------------------------------- one account's core
def check_account_env(account: str) -> None:
    """The account runner runs only as that account, in the cloud, with that account's folder as ALICE_HOME;
    anything else would mix accounts, so it stops."""
    home = Path(os.environ.get("ALICE_HOME", ""))
    ok = (os.environ.get("ALICE_HOST") == hosts.CLOUD and os.environ.get("ALICE_ACCOUNT") == account
          and account != hosts.LOCAL_ACCOUNT and home.name == account and home.parent.name == "accounts")
    try:
        hosts.check_account(account)
    except ValueError:
        ok = False
    if not ok:
        print(_("This runs only as one account on the server; start the server with: alice server run"),
              file=sys.stderr)
        raise SystemExit(2)


def _make_core(cfg: Any) -> Any:
    from alice.core import service
    from alice.decider import Decider
    from alice.providers.router import Router

    router = Router(cfg, background=True)
    return service.Core(cfg, decider=Decider.from_config(cfg, router), run_agent=service.make_agent_runner(cfg),
                        host=hosts.CLOUD)


def run_account(account: str, once: bool = False) -> int:
    check_account_env(account)
    from alice.account import cloud_chat, egress

    with egress.guarded(lambda: cloud_chat.own_proxy_ports(alice_home())):
        return _run_account(account, once)


def _run_account(account: str, once: bool) -> int:
    from alice.config import load_config
    from alice.core import service

    cfg = load_config()
    if not service.acquire_lock():
        print(_("The core of this account is already running."), file=sys.stderr)
        return 1
    proxy = None
    try:
        if not once:
            # The account's own CLIProxyAPI (alice/cloud_proxy.py): its subscription logins answer the cloud chats.
            from alice import cloud_proxy

            proxy = cloud_proxy.for_account(cfg, alice_home())
        core = _make_core(cfg)
        if once:
            core.tick()
            return 0
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, lambda *_a: core.stop())
        if proxy is not None:
            proxy.start()
        from alice.account.cloud_chat import listen

        with listen(account, cfg) as chats:
            if chats is not None:
                core.job_report = chats.report
            core.run_forever()
        return 0
    finally:
        if proxy is not None:
            proxy.stop()
        service.release_lock()


# --------------------------------------------------------------------------------------------- the server itself
def _server_lock(root: Path) -> bool:
    import psutil

    lock = root / "server.pid"
    root.mkdir(parents=True, exist_ok=True)
    try:
        pid = int(lock.read_text().strip())
        if pid != os.getpid() and psutil.pid_exists(pid):
            return False
    except (OSError, ValueError):
        pass  # no lock file, or nothing readable in it: nobody holds it
    lock.write_text(str(os.getpid()))
    return True


def run_server(scan: float = SCAN) -> int:
    root = alice_home()
    if not _server_lock(root):
        print(_("The server is already running."), file=sys.stderr)
        return 1
    sup = Supervisor(root)
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_a: sup.stop_event.set())
    print(_("ALICE server running for {count} accounts. Ctrl+C to stop", count=len(hosts.accounts(root))), flush=True)
    try:
        sup.run_forever(scan)
    except KeyboardInterrupt:
        pass  # Ctrl+C is how it is stopped
    finally:
        sup.stop()
        try:
            if (root / "server.pid").read_text().strip() == str(os.getpid()):
                (root / "server.pid").unlink()
        except OSError:
            pass  # already gone
    return 0


def server_cmd(argv: list[str]) -> int:
    sub = argv[0] if argv else ""
    if sub == "run":
        scan = SCAN
        if "--scan" in argv:
            try:
                scan = max(1.0, float(argv[argv.index("--scan") + 1]))
            except (IndexError, ValueError):
                print(_("usage: alice server run [--scan SECONDS]"), file=sys.stderr)
                return 2
        return run_server(scan)
    if sub == "api":
        from alice.account import serve

        return serve.api_cmd(argv[1:])
    if sub == "account" and len(argv) >= 2:
        return run_account(argv[1], once="--once" in argv[2:])
    if sub == "list":
        from alice import web_app

        root = alice_home()
        try:
            web = {r["account"]: r for r in web_app.known()}
        except (web_app.HelperError, ValueError):
            web = {}  # nobody uses ALICE in the browser here
        for account in hosts.accounts(root):
            size = folder_size(hosts.account_home(account, root)) / 1e6
            row = f"{account}  {size:.0f} MB  " + (_("chat only") if hosts.is_limited(account, root) else _("may run commands"))
            if r := web.get(account):
                row += "  " + _("in the browser: {disk} MB, memory {memory} MB, CPU today {minutes} min",
                                disk=round(r["disk_used"] / 1e6), memory=round(r["memory"] / 1e6), minutes=r.get("cpu_today", 0) // 60)
                if r.get("slowed"):
                    row += " " + _("(slowed down until tomorrow)")
            print(row)
        return 0
    if sub == "tools" and len(argv) == 3 and argv[2] in ("on", "off"):
        try:
            if argv[1] not in hosts.accounts():
                raise ValueError(argv[1])
            marker = hosts.limited_marker(argv[1])
        except ValueError:
            print(_("No such account; see: alice server list"), file=sys.stderr)
            return 2
        if argv[2] == "on":
            marker.unlink(missing_ok=True)
            print(_("{account} may run commands and code in its cloud chats", account=argv[1]))
        else:
            marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            marker.touch(mode=0o600)
            marker.write_text(hosts.REFUSED, encoding="utf-8")
            print(_("{account} can chat in the cloud and in the browser, without commands or code", account=argv[1]))
        return 0
    if sub == "reports" and len(argv) == 1:
        from alice.account import serve

        print(serve.reports(alice_home()) or _("Nobody has reported an answer."))
        return 0
    if sub == "invite" and len(argv) == 1:
        from alice.account import serve

        print(serve.invitation(alice_home()))
        print(_("It opens one account, for 7 days. On the sign-in page: Create an account."))
        return 0
    if sub == "remove" and len(argv) >= 2 and set(argv[2:]) <= {"--yes"}:
        account = argv[1]
        try:
            if not account or account == hosts.LOCAL_ACCOUNT:
                raise ValueError(account)
            hosts.account_home(account)
        except ValueError:
            print(_("Account names are lower-case letters, digits, - and _ (up to 64)."), file=sys.stderr)
            return 2
        if "--yes" not in argv[2:]:
            if not sys.stdin.isatty():
                print(_("usage: alice server remove <account> [--yes]"), file=sys.stderr)
                return 2
            if input(_("Type the account id again to delete it for good: ")).strip() != account:
                print(_("Not removed."))
                return 1
        left = remove_account(account)
        for line in left:
            print(line, file=sys.stderr)
        print(_("account {account} removed", account=account))
        return 1 if left else 0
    if sub == "add" and len(argv) == 2:
        try:
            home = add_account(argv[1])
        except ValueError:
            print(_("Account names are lower-case letters, digits, - and _ (up to 64)."), file=sys.stderr)
            return 2
        print(_("account folder: {path}", path=home))
        return 0
    print((__doc__ or "").split("\n\n")[1], file=sys.stderr)
    return 2
