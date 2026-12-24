"""Each account's own CLIProxyAPI on the server (#1050 step 9).

Cloud chats and jobs answer with the user's subscription models while every PC is off. The account API process
writes the account's provider logins into accounts/<id>/cliproxy/auths (alice/sync/server.py); the account's core
(alice/cloud.py run_account) runs a CLIProxyAPI of its own on them, headless:

- The program: the release for this platform, downloaded and SHA-256 checked by alice/app/cliproxy_setup.py, once per
  server into <ALICE_SERVER_ROOT>/bin/cliproxy-<version>/ (every core runs as the user alice, so each can write it;
  without a server root, into the account's cliproxy/bin).
- accounts/<id>/cliproxy/config.yaml (0600), written again on every start: 127.0.0.1 only, a port of the account's
  own kept across restarts, the account's auth folder and a random client key (keys.txt, read the same way as on a
  PC). The flat layout keeps `port: N` on a line of its own, where alice/account/cloud_chat.py looks for it.
  CLIProxyAPI never rewrites the file: the management key reaches it in the environment (MANAGEMENT_PASSWORD).
- The process is a child of the core, looked after by a thread of the core (a download must not hold up the core's
  ticks): started once the account has a login in the auth folder (an account with none runs no proxy, #1271), started again after a wait that doubles up to five minutes when it dies, and stopped
  with the core. Its output goes to cliproxy.log, rotated at 2 MB.
- CLIProxyAPI watches the auth folder and loads new, changed and removed logins by itself; if the folder itself is
  replaced (the watch is lost with it), the proxy is started again.
- The account's `cliproxy` providers point at it (http://127.0.0.1:<port>/v1), so the router lists the subscription
  models once a login is there, as on a PC.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from alice.app import cliproxy

FIRST_WAIT = 2.0  # seconds before the first restart of a proxy that died
MAX_WAIT = 300.0
HEALTHY = 120.0  # a proxy that stayed up this long counts as healthy again
LOG_MAX = 2_000_000  # bytes of cliproxy.log before it is rotated
LOOK = 5.0  # seconds between two looks at the process
PORT_RX = re.compile(r"(?m)^port:\s*(\d{1,5})\s*$")  # the same line alice/account/cloud_chat.py reads
LOOPBACK = ("127.0.0.1", "localhost", "::1")
PROXY_ENV = ("PATH", "LANG", "LC_ALL", "TZ", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTPS_PROXY", "HTTP_PROXY",
             "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "SYSTEMROOT")  # what the proxy inherits


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        os.chmod(path, 0o700)


def _write_private(path: Path, text: str) -> None:
    from alice.app.cliproxy_setup import _write_private as write

    write(path, text)


def _free(port: int) -> bool:
    """Can a server listen on this port now? SO_REUSEADDR like the proxy's own listener, so connections of a proxy that
    just ended (TIME_WAIT) don't count as taken."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if sys.platform != "win32":  # on Windows the flag would let two servers share a port
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _new_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _yaml(value: str) -> str:
    return '"' + value.replace("\\", "/").replace('"', "") + '"'


def config_text(port: int, auth_dir: Path, api_key: str) -> str:
    return f"""# CLIProxyAPI of this account's cloud chats. ALICE writes this file on every start (alice/cloud_proxy.py).
host: "127.0.0.1"
port: {port}
auth-dir: {_yaml(str(auth_dir))}
api-keys:
  - {_yaml(api_key)}
remote-management:
  allow-remote: false
  disable-control-panel: true
routing:
  strategy: "round-robin"
  session-affinity: true
  session-affinity-rebind-on: "any"
  retry:
    request-retry: 8
    max-retry-credentials: 0
    max-retry-interval: 10
"""


def point_providers(cfg: Any, port: int) -> list[str]:
    """Point the account's cliproxy providers (cliproxy, cliproxy-*) on loopback at this port. Returns their names."""
    done = []
    for name, p in (cfg.data.get("providers") or {}).items():
        if not (name == "cliproxy" or name.startswith("cliproxy-")) or not isinstance(p, dict):
            continue
        parts = urlsplit(str(p.get("base_url") or ""))
        if parts.hostname not in LOOPBACK:
            continue  # an address the user chose elsewhere stays theirs (cloud_chat.py decides if it may be used)
        p["base_url"] = urlunsplit(("http", f"127.0.0.1:{port}", parts.path, "", ""))
        done.append(name)
    return done


def _popen(args: list[str], cwd: Path, log: Path, env: dict[str, str]) -> Any:
    from alice import procgroup

    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "ab") as out:
        return procgroup.popen(args, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=out,
                               stderr=subprocess.STDOUT, close_fds=True)


class AccountProxy:
    """The CLIProxyAPI of one account: prepare(cfg) before the core is built, start() to keep it running (check() is
    one look), stop() at the end."""

    def __init__(self, home: Path, version: str = "", bin_root: Path | None = None,
                 spawn: Callable[[list[str], Path, Path, dict[str, str]], Any] = _popen,
                 install: Callable[[str, Path], dict[str, Any]] | None = None, auto_install: bool = True,
                 clock: Callable[[], float] = time.monotonic, log: Callable[[str], None] | None = None):
        from alice.app import cliproxy_setup

        self.home = Path(home)
        self.dir = self.home / "cliproxy"
        self.auths = self.dir / "auths"
        root = os.environ.get("ALICE_SERVER_ROOT", "").strip()
        self.bin_root = bin_root or (Path(root) / "bin" if root else self.dir / "bin")
        v = (version or "").strip()
        self.version = cliproxy_setup.PINNED_VERSION if v.lower() in ("", "latest") else v
        self.spawn = spawn
        self.auto_install = auto_install
        self.install = install or (lambda ver, dest: cliproxy_setup.install(ver, dest=dest))
        self.clock = clock
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        self.proc: Any = None
        self.port = 0
        self.started = 0.0
        self.fails = 0
        self.next_try = 0.0
        self._watched: tuple[int, int] | None = None
        self._said = ""
        self._answers = False  # the model list was asked again once the proxy listened
        self._stop = threading.Event()
        self._lock = threading.Lock()  # a start and the end of the proxy never overlap: no child outlives the core
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ files
    @property
    def config_path(self) -> Path:
        return self.dir / "config.yaml"

    @property
    def log_path(self) -> Path:
        return self.dir / "cliproxy.log"

    def binary(self) -> Path:
        return self.bin_root / f"cliproxy-{self.version}" / cliproxy.binary_name()

    def keys(self) -> dict[str, str]:
        """api_key (the client key, as on a PC) and management_key from keys.txt; made once."""
        path = self.dir / "keys.txt"
        keys: dict[str, str] = {}
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                k, sep, v = line.partition("=")
                if sep:
                    keys[k.strip()] = v.strip()
        except OSError:
            pass  # no keys yet: made below
        if not keys.get("api_key") or not keys.get("management_key"):
            keys = {"api_key": "alice-" + secrets.token_urlsafe(24), "management_key": secrets.token_urlsafe(32)}
            _write_private(path, "".join(f"{k}={v}\n" for k, v in keys.items()))
        return keys

    def prepare(self, cfg: Any) -> int:
        """Folders, keys, a port and config.yaml; points the account's cliproxy providers at the port."""
        _private_dir(self.dir)
        _private_dir(self.auths)
        self._end_stale()
        keys = self.keys()
        port = 0
        try:
            m = PORT_RX.search(self.config_path.read_text(encoding="utf-8"))
            port = int(m.group(1)) if m else 0
        except OSError:
            pass  # no config yet: a free port is chosen below
        if 1024 <= port <= 65535 and not _free(port):
            # a proxy ended just now (a killed core's, ended above) may hold it for a moment while it closes
            end = time.monotonic() + 5
            while time.monotonic() < end and not _free(port):
                time.sleep(0.1)
        if not (1024 <= port <= 65535 and _free(port)):
            port = _new_port()
        self.port = port
        _write_private(self.config_path, config_text(port, self.auths, keys["api_key"]))
        point_providers(cfg, port)
        return port

    # ---------------------------------------------------------------- process
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _auth_id(self) -> tuple[int, int] | None:
        try:
            st = os.stat(self.auths)
        except OSError:
            return None
        return (st.st_dev, st.st_ino)

    def _start(self) -> None:
        exe = self.binary()
        if not exe.exists():
            if not self.auto_install:
                raise RuntimeError("CLIProxyAPI is not installed and [cliproxy] auto_install is off")
            self._install(exe.parent)
        _private_dir(self.auths)
        self._rotate()
        # Only what the program needs: never the account's provider keys (.env) or anything else the core holds.
        env = {k: os.environ[k] for k in PROXY_ENV if k in os.environ}
        env["HOME"] = str(self.dir)
        env["MANAGEMENT_PASSWORD"] = self.keys()["management_key"]
        with self._lock:
            if self._stop.is_set():  # the core ended while the download ran
                return
            self.proc = self.spawn([str(exe), "-config", str(self.config_path)], self.dir, self.log_path, env)
        self.started = self.clock()
        self._watched = self._auth_id()
        self._answers = False
        try:
            (self.dir / "cliproxy.pid").write_text(str(self.proc.pid), encoding="utf-8")
        except (OSError, AttributeError):
            pass  # without it only a leftover proxy isn't ended at the next start
        self.log(f"[cliproxy] started on 127.0.0.1:{self.port}")

    def _install(self, folder: Path) -> None:
        """Install into a folder of this process first, then move it in place whole: another account's core may be
        installing the same version at the same moment, and a download that stops halfway leaves no program behind
        that looks installed."""
        folder.parent.mkdir(parents=True, exist_ok=True)
        tmp = folder.parent / f".{folder.name}.{os.getpid()}"
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            res = self.install(self.version, tmp)
            if not res.get("ok"):
                raise RuntimeError(str(res.get("error") or "install failed"))
            try:
                os.rename(tmp, folder)
            except OSError:
                if not (folder / cliproxy.binary_name()).exists():
                    raise
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _listening(self) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                return True
        except OSError:
            return False

    def has_logins(self) -> bool:
        """Whether the auth folder holds a login (a CLIProxyAPI auth file, *.json): without one the proxy answers
        nothing, so it isn't run (#1271)."""
        try:
            return any(p.suffix == ".json" and not p.name.startswith(".") and p.is_file() for p in self.auths.iterdir())
        except OSError:
            return False

    def check(self) -> None:
        """One look: start it once the account has a login, start it again after a crash when its wait is over,
        restart it when the auth folder was replaced, end it when the last login is gone, rotate its log."""
        now = self.clock()
        if not self.has_logins():
            # An account with no subscription login doesn't pay for a proxy (about 55 MB each, #1271); the next look
            # after the sync writes a login starts it.
            if self.proc is not None:
                self.log("[cliproxy] no logins left: stopped")
                self._end()
            return
        if self.running():
            if self._auth_id() != self._watched:
                self.log("[cliproxy] the auth folder changed: starting again")
                self._end()
            else:
                self._rotate()
                if not self._answers and self._listening():
                    self._answers = True
                    cliproxy.refresh_models()  # the router asks for the models it offers again
                return
        if self.proc is not None:  # it died
            code = self.proc.poll()
            self.proc = None
            if now - self.started >= HEALTHY:
                self.fails = 0
            self.fails += 1
            self.next_try = now + min(MAX_WAIT, FIRST_WAIT * 2 ** (self.fails - 1))
            self.log(f"[cliproxy] exited ({code}), starting again in {self.next_try - now:g} s")
        if now < self.next_try:
            return
        try:
            self._start()
            self._said = ""
        except Exception as e:  # noqa: BLE001 - no proxy for now: tried again after the wait
            self.proc = None
            self.fails += 1
            self.next_try = now + min(MAX_WAIT, FIRST_WAIT * 2 ** (self.fails - 1))
            said = f"{type(e).__name__}: {e}"[:300]
            if said != self._said:  # the same failure is said once
                self._said = said
                self.log(f"[cliproxy] could not start: {said}")

    def start(self) -> "AccountProxy":
        def loop() -> None:
            while not self._stop.is_set():
                self.check()
                self._stop.wait(LOOK)

        self._thread = threading.Thread(target=loop, daemon=True, name="alice-cliproxy-account")
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(10)
        self._end()

    def _end(self) -> None:
        with self._lock:
            proc, self.proc = self.proc, None
        self._end_proc(proc)

    def _end_proc(self, proc: Any) -> None:
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        try:
            (self.dir / "cliproxy.pid").unlink()
        except OSError:
            pass  # already gone

    def _rotate(self) -> None:
        """Copy and empty a log over LOG_MAX: the running proxy keeps appending to the same file."""
        log = self.log_path
        try:
            if log.stat().st_size <= LOG_MAX:
                return
            old = log.with_suffix(".log.1")
            old.unlink(missing_ok=True)
            fd = os.open(old, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as dst, open(log, "rb") as src:
                shutil.copyfileobj(src, dst)
            with open(log, "r+b") as f:
                f.truncate(0)
        except OSError:
            pass  # the log is left as it is; the next look tries again

    def _end_stale(self) -> None:
        """A proxy left by a core that was killed outright still holds the port: end it (only if it is ours, the
        program running this account's config.yaml)."""
        pidfile = self.dir / "cliproxy.pid"
        try:
            pid = int(pidfile.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return
        try:
            import psutil

            p = psutil.Process(pid)
            if pid != os.getpid() and str(self.config_path) in p.cmdline():
                p.terminate()
                try:
                    p.wait(5)
                except psutil.TimeoutExpired:
                    p.kill()
        except Exception:  # noqa: BLE001 - gone already, or not ours
            pass
        try:
            pidfile.unlink()
        except OSError:
            pass  # already gone


def for_account(cfg: Any, home: Path) -> AccountProxy | None:
    """The account's proxy, prepared ([cliproxy] auto_start = false: none)."""
    c = cfg.data.get("cliproxy") or {}
    if not c.get("auto_start", True):
        return None
    proxy = AccountProxy(home, version=str(c.get("version") or ""), auto_install=bool(c.get("auto_install", True)))
    try:
        proxy.prepare(cfg)
    except OSError as e:
        print(f"[cliproxy] off: {e}", file=sys.stderr, flush=True)
        return None
    return proxy
