"""The account server's side of the sync: for every account, the server copy of the memory (accounts/<id>/kasa,
memory.py) and of the provider logins and marked API keys (accounts/<id>/cliproxy/auths and accounts/<id>/.env,
logins.py) are synced through the account's CLOUD vault.

It runs in the account API process (`alice server api`), the only process with the server's device keys: the account
cores see neither the keys nor the store. serve.run_api starts it:

    from alice.sync import server as sync_server
    syncer = sync_server.start(account_api, root, keys)   # keys: crypto.DeviceKeys or device.Store
    ...
    if syncer: syncer.stop()

An account is synced once the server holds a key of its cloud vault (a device of the account has wrapped one for it);
accounts without a folder under root are skipped (alice/cloud.py makes the folder). Each account is visited every
EVERY seconds; a failure is logged at most once an hour per account and retried on the next visit.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from alice.sync import connections as cn
from alice.sync import items
from alice.sync import logins as lg
from alice.sync import memory as mem

log = logging.getLogger(__name__)

EVERY = 30.0
SIDE = "cloud"


def _device_keys(keys: Any) -> Any:
    from alice.account import crypto

    if isinstance(keys, crypto.DeviceKeys):
        return keys
    from alice.account import device

    return device.this_device(keys)


def _updated(store: Any, account: str) -> dict[str, float]:
    index = getattr(store, "item_index", None)
    if index is None:
        return {}
    out = {}
    for name, v in index(account, "cloud").items():
        try:
            out[name] = float(v[1])
        except (TypeError, ValueError, IndexError):
            pass  # an entry without a readable time is left out
    return out


def has_cloud_key(store: Any, account: str) -> bool:
    from alice.account import store as st

    try:
        return "cloud" in store.vault_keys(account, st.SERVER)
    except Exception:  # noqa: BLE001 - an unknown account: nothing to sync
        return False


def _what(e: Exception) -> str:
    """The kind of an error, for the server's log: its text can hold the name of a note or the address of a login."""
    number = getattr(e, "errno", None)
    return type(e).__name__ + (f" {number}" if number else "")


class _NoNames(logging.Filter):
    """On the server, the login sync's warnings without the login's name (often an e-mail address) and the error's text."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            errors = [_what(a) for a in record.args if isinstance(a, Exception)] if isinstance(record.args, tuple) else []
            record.msg, record.args = "login sync: a login wasn't synced" + (f" ({errors[0]})" if errors else ""), ()
        return True


def run_account(store: Any, root: Path, keys: Any, account: str, clock: Callable[[], float] = time.time,
                collect: bool = False) -> dict[str, Any]:
    """One pass for one account. Returns what each part did. Whoever deletes the account or empties it waits for the pass
    to end (hosts.account_lock), so nothing is written into its folder afterwards."""
    from alice import hosts

    with hosts.account_lock(account):
        if hosts.is_closed(account, root):
            return {"skipped": True}
        return _run_account(store, root, keys, account, clock, collect)


def _run_account(store: Any, root: Path, keys: Any, account: str, clock: Callable[[], float],
                 collect: bool) -> dict[str, Any]:
    from alice import hosts
    from alice.sync import migration

    home = hosts.account_home(account, root)
    if not home.is_dir() or not has_cloud_key(store, account):
        return {"skipped": True}
    io = items.StoreIO(store, account, _device_keys(keys), "cloud")
    out: dict[str, Any] = {}
    errors = []
    try:
        migration.clear_memory(io, home)  # the user asked for the notes in the cloud to be deleted: before they sync again
        report = mem.MemorySync(home / "kasa", home / "sync", SIDE, clock=clock, private=True).run(io, scope=account)
        out["memory"] = report.as_dict()
    except Exception as e:  # noqa: BLE001 - one part's trouble mustn't stop the other
        errors.append(f"memory: {_what(e)}")
    try:
        # The account's core runs a CLIProxyAPI of its own on this folder (alice/cloud_proxy.py); it loads new and
        # changed logins by itself, so nothing here has to tell it.
        sync = lg.LoginSync(home / "cliproxy" / "auths", home / "sync", SIDE, clock=clock, server=True,
                            env_file=home / ".env")
        out["logins"] = sync.run({"cloud": io}, scope=account).as_dict()
    except Exception as e:  # noqa: BLE001
        errors.append(f"logins: {_what(e)}")
    try:
        out["connections"] = cn.pull(io, home)
    except Exception as e:  # noqa: BLE001
        errors.append(f"connections: {_what(e)}")
    if collect:
        out["garbage"] = mem.collect_garbage(io, _updated(store, account), clock())
    if errors:
        raise items.SyncError("; ".join(errors))
    return out


class ServerSync:
    def __init__(self, store: Any, root: Path, keys: Any, every: float = EVERY,
                 clock: Callable[[], float] = time.time):
        self.store, self.root, self.keys, self.every, self.clock = store, Path(root), keys, every, clock
        self._stop = threading.Event()
        self._errors: dict[str, float] = {}
        self._collected: dict[str, float] = {}
        self._orphans_collected = 0.0
        self._thread = threading.Thread(target=self._loop, daemon=True, name="alice-sync-server")

    def start(self) -> "ServerSync":
        self._thread.start()
        return self

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout)

    def run_once(self) -> dict[str, dict[str, Any]]:
        from alice import hosts

        self._collect_orphan_parts()
        done = {}
        for account in hosts.accounts(self.root):
            if self._stop.is_set():
                break
            now = self.clock()
            collect = now - self._collected.get(account, 0.0) > 3600
            try:
                done[account] = run_account(self.store, self.root, self.keys, account, self.clock, collect)
                if collect:
                    self._collected[account] = now
            except Exception as e:  # noqa: BLE001 - one account's trouble mustn't stop the others
                if now - self._errors.get(account, 0.0) > 3600:
                    self._errors[account] = now
                    log.warning("sync for account %s failed: %s", account, e)
                done[account] = {"error": str(e)[:200]}
        return done

    def _collect_orphan_parts(self) -> None:
        """Once an hour, the parts of multi-part items whose head never came, in every account and both vaults
        (AccountStore.collect_orphan_parts): here because this is the account server's only loop."""
        collect = getattr(self.store, "collect_orphan_parts", None)
        now = self.clock()
        if collect is None or now - self._orphans_collected <= 3600:
            return
        self._orphans_collected = now
        try:
            gone = collect()
        except Exception as e:  # noqa: BLE001 - the sync goes on; the next hour tries again
            log.warning("deleting orphan vault parts failed: %s", e)
            return
        if gone:
            log.info("deleted %d orphan vault parts", gone)

    def _loop(self) -> None:
        while not self._stop.wait(self.every):
            try:
                self.run_once()
            except Exception as e:  # noqa: BLE001 - the loop must keep going
                log.warning("sync pass failed: %s", e)


def start(account_api: Any, root: Path, keys: Any) -> ServerSync | None:
    """Start the server side for the account API's store. None when it can't run (no store, no keys)."""
    store = getattr(account_api, "store", None)
    if store is None or keys is None:
        return None
    try:
        _device_keys(keys)
    except Exception as e:  # noqa: BLE001 - no device keys: the API still runs, without sync
        log.warning("account sync is off: no server keys (%s)", e)
        return None
    logger = logging.getLogger("alice.sync.logins")
    if not any(isinstance(f, _NoNames) for f in logger.filters):
        logger.addFilter(_NoNames())
    return ServerSync(store, root, keys).start()
