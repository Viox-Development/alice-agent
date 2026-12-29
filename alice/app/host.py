"""The application lives inside the core.

Previously, `alice app` set up everything from scratch in its own process on every launch (router, tools, MCP servers,
chat): the app felt like reloading from scratch every time, and was unaware of the background core (closing the core
left the window open). Now:

* The core (`alice core run`) sets up the app server (AppState + AppServer) on startup and keeps it running; writes its
  address to ~/.alice/app.json.
* `alice app`, if the core is running, simply opens the window to that address: opens instantly, chat stays where it was.
  If the core is down, it starts it first. Closing the window does not stop the core (it keeps running in the background).
* When the core shuts down, the window closes too. If the core restarts for an update, the window does not close,
  it switches to the new core's address.

`alice app --standalone` (or config [app] in_core = false) is the legacy behavior: the app in its own process.

One ALICE in Task Manager (#1198): on Windows the window is a child of the core, so the core, the window (and its
WebView2) and the helpers are one process tree, one group. `alice app` (the shortcut) doesn't open the window
itself: it asks the running core (`request_window`), or starts the core with ALICE_OPEN_WINDOW=1 so the core opens it
once the app server is up. The core's `WindowOwner` starts the window (`alice app --child`) or brings an open one
to the front; a core that restarts for an update closes its window and the new core opens a new one.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from alice.config import alice_home
from alice.i18n import _
from alice.keyfile import write_private

RESTART_GRACE = 90.0  # s: the window waits this long for the new address while the core restarts
ATTACH_WAIT = 60.0    # s: timeout waiting for the app server to be ready after launching an inactive core


OPEN_WINDOW_ENV = "ALICE_OPEN_WINDOW"  # set for a core that should open the window as soon as the app is ready
REPLACE_WINDOW_ENV = "ALICE_REPLACE_WINDOW"  # pid of the previous core's window, ended once ours has started
REQUEST_ACK_WAIT = 6.0                # s: how long `alice app` waits for the core to take its request


def info_path() -> Path:
    return alice_home() / "app.json"


def window_request_path() -> Path:
    return alice_home() / "open-window"


def restarting_path() -> Path:
    return alice_home() / "core-restarting"


def _alive(pid: Any) -> bool:
    try:
        import psutil

        from alice.core import service

        return bool(pid) and psutil.pid_exists(int(pid)) and service.is_core(pid)
    except Exception:  # noqa: BLE001 - assume alive if unsure: prevent the window from closing needlessly
        return True


def read_url() -> str:
    """Address of the app server in the core; "" if core is absent or server is not yet ready."""
    try:
        data = json.loads(info_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict) or not _alive(data.get("pid")):
        return ""
    return str(data.get("url") or "")


def mark_restarting() -> None:
    """The core is restarting itself: keep open window alive, wait for the new address."""
    try:
        restarting_path().write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass  # the window then waits for the new address without the marker


def restarting() -> bool:
    try:
        return time.time() - float(restarting_path().read_text(encoding="utf-8").strip()) < RESTART_GRACE
    except (OSError, ValueError):
        return False


REVIVE_WINDOW = 600.0  # s
REVIVE_MAX = 3         # at most this many automatic restarts in this window (prevents crash loops)
_revived: list[float] = []


def revive_crashed(start: Callable[[], bool] | None = None) -> bool:
    """Restart if the core died without a clean shutdown. True if restarted.

    On a clean shutdown (tray Exit, app Stop) the core deletes core-state.json. If the file exists but no process
    is found, the core crashed or was killed externally: previously the window closed too ("ALICE keeps crashing
    and closing"), now the core restarts and the window switches to the new address.
    """
    from alice.core import service

    try:
        data = json.loads(service.state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or _alive(data.get("pid")):
        return False
    now = time.time()
    _revived[:] = [t for t in _revived if now - t < REVIVE_WINDOW]
    if len(_revived) >= REVIVE_MAX:
        return False
    _revived.append(now)
    try:
        service.state_path().unlink()
    except OSError:
        pass  # stale state file; overwritten on the next start
    mark_restarting()
    try:
        return bool((start or service.start_detached)())
    except Exception:  # noqa: BLE001 - if it fails to start, the window closes as before
        return False


def follow(url: str) -> Callable[[], str | None]:
    """Watcher for the window: "" = continue as is, new address = switch to it, None = core stopped, close window."""
    cur = [url]

    def check() -> str | None:
        u = read_url()
        if u == cur[0]:
            return ""
        if u:
            cur[0] = u
            return u
        return "" if restarting() or revive_crashed() else None

    return check


def attach(start: Callable[[], bool] | None = None, wait: float = ATTACH_WAIT) -> str:
    """Address of the app in the core. Starts the core if stopped and waits for readiness. "" on failure."""
    url = read_url()
    if url:
        return url
    from alice.core import service

    if service.read_state().get("running") and _alive(service.read_state().get("pid")):
        # Core is running but address is missing: either still setting up server or an older version without app host.
        wait = min(wait, 20.0)
    elif not (start or service.start_detached)():
        return ""
    end = time.monotonic() + wait
    while time.monotonic() < end:
        time.sleep(0.3)
        url = read_url()
        if url:
            return url
    return ""


def deliver(state: Any, sid: str, text: str) -> str:
    """Deliver PR tracking output as a message to the chat that wrote code. Empty: delivered; else why it failed.
    If the chat is currently busy with another task it is not interrupted ("meşgul"): watcher retries next tick."""
    if state is None:
        return _("the app isn't ready")
    chat = state.find_chat(sid)
    if chat is not None and chat.busy:
        return "meşgul"
    ok, err = state.send(text, sid=sid, background=True)  # ALICE's own job, not the user's message (#1219)
    return "" if ok else (err or _("could not send"))


def working(state: Any) -> bool:
    """Whether a chat is currently running in the app."""
    from alice.tools import workflow

    return bool(state.agent.busy or state._queued or state.chat.working or state.running() or workflow.any_running()
                or any(t.active() and t.status() in ("planning", "running") for t in list(state.teams.values())))


class AppHost:
    """App server inside the core. Setup runs in the background: does not block core startup."""

    def __init__(self, cfg: Any, cwd: Path | None = None, restart: Callable[[], None] | None = None):
        self.cfg = cfg
        self.cwd = cwd
        self.restart = restart
        self.state: Any = None
        self.server: Any = None
        self.error = ""
        self._stopped = False
        self._lock = threading.Lock()

    def start(self, background: bool = True) -> "AppHost":
        if background:
            threading.Thread(target=self._build, daemon=True, name="alice-app-host").start()
        else:
            self._build()
        return self

    def _build(self) -> None:
        from alice.app.server import AppServer, AppState, start_mode

        try:
            if self.cwd is None:
                from alice.cli import default_workspace

                self.cwd = default_workspace()
            state = AppState(self.cfg, Path(self.cwd).resolve(), start_mode(self.cfg))
            state.restart_hook = self.restart  # UI "Update": restarts the core, not just the app
            server = AppServer(state).start()
        except Exception as e:  # noqa: BLE001 - if the app fails to initialize, let the core keep running
            self.error = repr(e)[:300]
            return
        with self._lock:
            if self._stopped:
                server.stop()
                return
            self.state, self.server = state, server
        state.watch_updates(None)
        self._mark_app()
        self.publish()

    @staticmethod
    def _mark_app() -> None:
        """Mark the app as open from the core too (#1263), as a standalone app does, unless a standalone app already
        holds the marker: then the core leaves the update to it."""
        from alice import updater

        if not updater.app_running():
            updater.mark_app()

    def publish(self) -> None:
        """Write address to app.json. Called again when the phone bridge replaces the shared state token with its
        own persistent token; open window switches to the new address."""
        with self._lock:  # stop() sets _stopped under this lock: never write app.json after stop
            if self.server is None or self._stopped:
                return
            try:
                write_private(info_path(), json.dumps({"url": self.server.url, "pid": os.getpid(),
                                                       "window_owner": sys.platform == "win32"}))
                restarting_path().unlink(missing_ok=True)
            except OSError:
                pass  # the window finds the server by port instead

    @property
    def busy(self) -> bool:
        """Whether a chat is currently running in the app (core should not restart for update during this)."""
        return self.state is not None and working(self.state)

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            server = self.server
        try:
            data = json.loads(info_path().read_text(encoding="utf-8"))
            if data.get("pid") == os.getpid():
                info_path().unlink()
        except (OSError, ValueError, AttributeError):
            pass  # already gone or written by another process
        from alice import updater

        updater.clear_app()  # only if the marker is ours
        if server is not None:
            try:
                server.stop()
            except Exception:  # noqa: BLE001 - shutdown errors should not prevent the core from stopping
                pass


# ------------------------------------------------------------------ the window as the core's child (#1198)
def request_window(wait: float = REQUEST_ACK_WAIT) -> bool:
    """Ask the running core to open (or bring forward) the window. True once the core has the window starting; False
    if no core with an app runs, it is one from before #1198, or it couldn't start the window: the caller then opens
    the window itself.

    The core claims the request by renaming it to `open-window.taken` (atomic: a request is either still ours to
    withdraw or the core's), and deletes that once the window process started, or renames it back if it couldn't."""
    if not read_url() or not _owns_windows():
        return False  # no core, or one that would never answer: no wait for nothing
    req, taken = window_request_path(), taken_path()
    failed = failed_path()
    try:
        failed.unlink(missing_ok=True)
        if taken.exists() and time.time() - taken.stat().st_mtime > CLAIMED_WAIT:
            taken.unlink()  # left by a core that died while answering
        req.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        return False

    def answered() -> bool:
        if failed.exists():  # the core claimed it but couldn't start the window
            failed.unlink(missing_ok=True)
            return False
        return True

    deadline, extended = time.monotonic() + wait, False
    while True:
        if not req.exists() and not taken.exists():
            return answered()  # claimed and answered
        if time.monotonic() >= deadline:
            if req.exists():
                try:
                    req.unlink()  # never claimed: withdraw, so a core started later doesn't open a second window
                    return False
                except FileNotFoundError:
                    pass  # claimed just now: wait for its answer below
                except OSError:
                    return False
            if extended:
                return False  # claimed but never answered (the core died in between): open it here
            deadline, extended = time.monotonic() + CLAIMED_WAIT, True
        time.sleep(0.1)


CLAIMED_WAIT = 15.0  # s: a claimed request gets this much longer for the window to start


def taken_path() -> Path:
    return alice_home() / "open-window.taken"


def failed_path() -> Path:
    return alice_home() / "open-window.failed"


def _tree_pids(pid: int) -> set[int]:
    try:
        import psutil

        return {pid, *(c.pid for c in psutil.Process(pid).children(recursive=True))}
    except Exception:  # noqa: BLE001 - gone or unreadable
        return {pid}


def own_url() -> str:
    """The app address only if this process published it (a restarting core must not open a window on the address
    the previous core left behind)."""
    try:
        data = json.loads(info_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("url") or "") if isinstance(data, dict) and data.get("pid") == os.getpid() else ""


def _owns_windows() -> bool:
    """Does the running core open the window itself (it says so in app.json)?"""
    try:
        return bool(json.loads(info_path().read_text(encoding="utf-8")).get("window_owner"))
    except (OSError, ValueError, AttributeError):
        return False


def window_argv() -> list[str]:
    """The command of the window process: the named alice-app.exe when there is one (#1198), else pythonw."""
    from alice import runtime, winlauncher

    return [str(winlauncher.exe("app", runtime.python())), "-m", "alice", "app", "--child"]


def same_home_window(pid: int) -> bool:
    """Is `pid` an ALICE window process of this ALICE home (not another install's, nor a test instance's)?"""
    try:
        import psutil

        p = psutil.Process(pid)
        cmd = [c.lower() for c in p.cmdline()]
        if not ("alice" in cmd and "app" in cmd):
            return False
        return Path(p.environ().get("ALICE_HOME") or Path.home() / ".alice") == alice_home()
    except Exception:  # noqa: BLE001 - unreadable: not ours
        return False


OWNER: "WindowOwner | None" = None  # the core's window owner (tray and toast clicks open the window through it)


def window_open() -> bool:
    """Is the core's desktop window currently open?"""
    owner = OWNER
    return owner is not None and owner.alive()


class WindowOwner:
    """In the core: starts the app window as this process's child, or brings it forward if it is open.

    The window is a plain child, not in the helpers' job (alice.procgroup): if the core crashes, the window stays and
    restarts it (`revive_crashed`), as before. A clean quit closes it through `follow`; ending the ALICE group in
    Task Manager ends the whole tree."""

    POLL = 0.25

    def __init__(self, host: "AppHost", popen: Callable[..., Any] | None = None):
        self.host = host
        self.proc: Any = None
        self._popen = popen
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._want = os.environ.pop(OPEN_WINDOW_ENV, "") == "1"  # not inherited by the window or a later restart
        try:
            self._replace = int(os.environ.pop(REPLACE_WINDOW_ENV, "") or 0)
        except ValueError:
            self._replace = 0

    def start(self) -> "WindowOwner":
        global OWNER
        OWNER = self
        for f in (window_request_path(), taken_path(), failed_path()):
            try:
                f.unlink()  # left by an earlier core: a request from before this core started is not answered
            except OSError:
                pass  # none
        threading.Thread(target=self._run, daemon=True, name="alice-window-owner").start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def alive(self) -> bool:
        proc = self.proc
        return proc is not None and proc.poll() is None

    def open(self) -> bool:
        """Open the window, or bring the open one forward. False if it couldn't be started."""
        with self._lock:
            from alice import winident

            if self._replace:
                return self._open_replacing()
            if self.alive():
                pids = _tree_pids(self.proc.pid)  # pythonw in a venv is a redirector: the window is its child's
                if not winident.focus_window("ALICE", owner=lambda p: p in pids):
                    winident.focus_window("ALICE", owner=same_home_window)  # still starting: nothing to focus yet
                return True
            # A window this core didn't start: one that outlived a crashed core and restarted this one, or the window
            # of an older version. Bring it forward rather than open a second one.
            if winident.focus_window("ALICE", owner=same_home_window):
                return True
            if not read_url():
                self._want = True  # the app isn't up yet: open as soon as it is
                return True
            return self._spawn()

    def _open_replacing(self) -> bool:
        """After an update restart: open our window, then end the previous core's (it followed us here)."""
        if not own_url():
            self._want = True  # our app isn't published yet
            return True
        old, self._replace = self._replace, 0
        ok = self._spawn()
        if ok and same_home_window(old):
            try:
                import psutil

                psutil.Process(old).terminate()
            except Exception:  # noqa: BLE001 - already gone
                pass
        return ok

    def _spawn(self) -> bool:
        """Start the window process: alice-app.exe first; if it can't start (an antivirus took the copy, it was just
        remade), plain pythonw."""
        import subprocess

        from alice import runtime

        popen = self._popen or subprocess.Popen
        for argv in (window_argv(), [str(runtime.python()), "-m", "alice", "app", "--child"]):
            try:
                self.proc = popen(argv, cwd=str(Path.home()), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
                return True
            except OSError:
                continue
        return False

    def close(self) -> bool:
        """End the window (a core restarting for an update; the new core opens a new one). True if one was open."""
        with self._lock:
            if not self.alive():
                return False
            try:
                self.proc.terminate()
            except OSError:
                pass  # already gone
            return True

    def _run(self) -> None:
        while not self._stop.wait(self.POLL):
            try:
                self._step()
            except Exception:  # noqa: BLE001 - one bad step must not end the thread: later requests still get served
                import traceback

                traceback.print_exc()

    def _step(self) -> None:
        req, taken = window_request_path(), taken_path()
        try:
            req.replace(taken)  # claim it; `alice app` waits until we answer
        except OSError:
            if self._want and own_url():
                self._want = False
                self.open()
            return
        self._want = False
        ok = False
        try:
            ok = self.open()
        finally:
            try:
                if ok:
                    taken.unlink()  # the answer: the window is starting
                else:
                    taken.replace(failed_path())  # `alice app` opens it itself
            except OSError:
                pass  # gone already
