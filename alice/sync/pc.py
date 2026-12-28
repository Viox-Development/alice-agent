"""The PC's side of the account sync, run by the core (alice/core/service.py) while the PC is signed in.

One job, at most one run at a time in a background thread: it writes the chat list (chats.py) when it changed, and
every MEMORY_EVERY seconds syncs the memory (memory.py) when the beyin vault is on and the provider logins and marked
.env keys (logins.py) and the Google connections switched on for it (connections.py), once the user said yes to sending them (migration.py, #1050 step 13). It also sends the account's
devices their vault keys again when a device was let in or removed (AccountClient.share_keys). It uses the account client
the app's Settings → Connections → Cloud and phone page and the gateway bridge use (account_panel.shared()), so the PC
refreshes its sign-in in one place only. Nothing runs when the PC isn't signed in and approved.
"""

from __future__ import annotations

import logging
import platform
import threading
import time
from typing import Any, Callable

from alice.sync import chats, items
from alice.sync import connections as cn
from alice.sync import logins as lg
from alice.sync import memory as mem

log = logging.getLogger(__name__)

EVERY = 15.0  # seconds between two looks; each part keeps its own pace
MEMORY_EVERY = 60.0
_HURRY = threading.Event()  # hurry(): the user just chose what goes up, so the next tick does everything at once


def hurry() -> None:
    """Run the next pass at once, the memory and the sign-ins included."""
    _HURRY.set()


def signed_in_client() -> Any:
    """The PC's signed-in, approved account client, or None."""
    from alice.app import account_panel

    try:
        c = account_panel.shared().client()
    except Exception:  # noqa: BLE001 - no keys or a broken session file: not signed in
        return None
    return c if c is not None and c.state == "approved" else None


def account_pcs(client: Any) -> dict[str, Any]:
    """{device id: public keys} of the account's PCs, from the signed device log (not the server's word): the only
    keys whose signed memory manifests may change this PC's instruction notes (memory.MemorySync.run, #1279). A log
    that doesn't check out raises, and the memory pass waits for the next one."""
    return {device: keys for device, (keys, kind) in client.log_state().approved.items() if kind == "pc"}


def memory_sync() -> mem.MemorySync | None:
    """The PC's memory sync, or None when the memory (beyin vault) is off here."""
    from alice import hosts, kasa
    from alice.config import alice_home, load_config

    host = hosts.this_host()
    if not hosts.is_pc(host) or not kasa.enabled(load_config()) or not kasa.vault_dir().is_dir():
        return None  # an account core on the server: the account API process syncs its memory (alice.sync.server)
    return mem.MemorySync(kasa.vault_dir(), alice_home() / "sync", host)


def login_sync(new: str = "cloud", every_key: bool = False) -> lg.LoginSync | None:
    """The PC's sync of its provider logins (CLIProxyAPI auth files) and of the .env keys marked for the cloud. new: the
    vault for a login the user hasn't decided about. every_key: the user's yes was to every key."""
    from alice import hosts
    from alice.app import cliproxy
    from alice.config import alice_home, read_env

    host = hosts.this_host()
    if not hosts.is_pc(host):
        return None
    return lg.LoginSync(cliproxy.home() / "auths", alice_home() / "sync", host, env=read_env, new=new,
                        every_key=every_key)


def send_connections(client: Any) -> dict[str, Any] | None:
    """The PC's pass over the Google connections switched on for the cloud."""
    from alice import hosts
    from alice.config import alice_home

    host = hosts.this_host()
    if not hosts.is_pc(host):
        return None
    return cn.push(_io(client, "cloud"), alice_home() / "sync", str(getattr(client, "account", "") or ""), host, cn.here())


def upload_ok(client: Any) -> bool:
    """Did the user say yes to sending this PC's memory and sign-ins to this account (alice/sync/migration.py)?"""
    from alice.config import alice_home
    from alice.sync import migration

    return migration.approved(alice_home() / "sync", str(getattr(client, "account", "") or ""))


def upload_choices(client: Any) -> dict[str, Any]:
    """Which parts that yes covers (migration.choices, all_keys)."""
    from alice.config import alice_home
    from alice.sync import migration

    home, account = alice_home() / "sync", str(getattr(client, "account", "") or "")
    return {**migration.choices(home, account), "all_keys": migration.all_keys(home, account)}


def _name() -> str:
    return (platform.node() or "PC")[:60]


def _io(client: Any, vault_name: str) -> items.ClientIO:
    """A vault of this PC's account, with the revisions this PC has seen of its items kept across passes (#1284):
    ALICE_HOME/sync/revs-<vault>.json. Memory blobs are named by their SHA-256 and checked by it, so they need none."""
    from alice.config import alice_home

    book = items.RevBook(alice_home() / "sync" / f"revs-{vault_name}.json", str(getattr(client, "account", "") or ""),
                         untracked=(mem.BLOB,))
    return items.ClientIO(client, vault_name, book)


class PcSync:
    def __init__(self, client: Callable[[], Any] = signed_in_client, clock: Callable[[], float] = time.time,
                 running: Callable[[], list[str]] | None = None,
                 memory: Callable[[], mem.MemorySync | None] = memory_sync,
                 logins: Callable[[], lg.LoginSync | None] | None = None,
                 upload: Callable[[Any], bool] = upload_ok,
                 choices: Callable[[Any], dict[str, Any]] = upload_choices,
                 asks: Callable[[int], None] | None = None,
                 connections: Callable[[Any], dict[str, Any] | None] | None = None):
        """asks: told once when so many notes are about to be deleted at once that the person is asked first."""
        self.asks = asks
        self._asked = ""
        self.client = client
        self.upload = upload
        self.choices = choices
        self.clock = clock
        # the core's job (no clock or running list given) uses the pusher forget() resets; tests get their own
        default = running is None and clock is time.time
        self.chats = PUSHER if default else chats.ChatListPusher(clock, running)
        self.memory = memory
        self._memory_last = self._keys_last = 0.0
        self.logins = logins
        self.connections = connections or send_connections
        self._thread: threading.Thread | None = None
        self._last = 0.0
        self._errors: dict[str, float] = {}

    def run_once(self) -> dict[str, Any]:
        """One pass over every part; returns what each did. A part that fails doesn't stop the others."""
        c = self.client()
        if c is None:
            return {"signed_in": False}
        out: dict[str, Any] = {"signed_in": True}
        try:
            out["chats"] = self.chats.tick(_io(c, "devices"), c.keys.device_id, _name())
        except Exception as e:  # noqa: BLE001 - logged once an hour, tried again next time
            self._error("chats", e)
            out["chats"] = "error"
        now = self.clock()
        share = getattr(c, "share_keys", None)
        if share is not None and (not self._keys_last or not 0 <= now - self._keys_last < MEMORY_EVERY):
            self._keys_last = now
            try:
                out["keys"] = share()
            except Exception as e:  # noqa: BLE001
                self._error("keys", e)
                out["keys"] = "error"
        if not self.upload(c):  # the memory and the sign-ins wait for the user's yes (alice/sync/migration.py)
            out["memory"] = out["logins"] = "waiting"
            return out
        hurried = _HURRY.is_set()
        _HURRY.clear()
        if hurried or not self._memory_last or not 0 <= now - self._memory_last < MEMORY_EVERY:
            self._memory_last = now
            chosen = self.choices(c)
            try:
                sync = self.memory() if chosen["memory"] else None
                out["memory"] = (sync.run(_io(c, "cloud"), scope=getattr(c, "account", None),
                                          pcs=account_pcs(c), signer=getattr(c, "keys", None)).as_dict()
                                 if sync is not None else None)
            except Exception as e:  # noqa: BLE001
                self._error("memory", e)
                out["memory"] = "error"
            else:
                self._tell_asked(sync)
            try:
                ls = self.logins() if self.logins is not None else login_sync(
                    chosen["new_logins"], chosen.get("all_keys") is True)
                out["logins"] = (ls.run({v: _io(c, v) for v in lg.VAULTS},
                                        scope=getattr(c, "account", None)).as_dict() if ls is not None else None)
            except Exception as e:  # noqa: BLE001
                self._error("logins", e)
                out["logins"] = "error"
            try:
                out["connections"] = self.connections(c)
            except Exception as e:  # noqa: BLE001
                self._error("connections", e)
                out["connections"] = "error"
        return out

    def _tell_asked(self, sync: Any) -> None:
        asked = mem.ask(sync.home) if isinstance(sync, mem.MemorySync) else None
        which = asked["id"] if asked else ""
        if asked and which != self._asked and self.asks is not None:
            self.asks(len(asked["notes"]))
        self._asked = which

    def _error(self, part: str, e: Exception) -> None:
        now = self.clock()
        if now - self._errors.get(part, 0.0) > 3600:
            self._errors[part] = now
            log.warning("account sync (%s) failed: %s", part, e)

    def maybe_start(self) -> bool:
        """From the core's tick: start a pass in the background if EVERY has passed and none is running."""
        now = time.monotonic()
        if (self._thread is not None and self._thread.is_alive()) or (0 <= now - self._last < EVERY
                                                                              and not _HURRY.is_set()):
            return False
        self._last = now
        self._thread = threading.Thread(target=self._safe_run, daemon=True, name="alice-account-sync")
        self._thread.start()
        return True

    def _safe_run(self) -> None:
        try:
            self.run_once()
        except Exception as e:  # noqa: BLE001 - a background pass must never take the core down
            self._error("pass", e)


# The pusher the core's sync job uses, shared with forget(): signing out waits for a pass that is writing, and resets
# what the job last wrote, so the list is written again after the next sign-in.
PUSHER = chats.ChatListPusher()


def forget(client: Any) -> None:
    """Before signing out: remove what only this PC keeps up to date (its chat list)."""
    PUSHER.forget(items.ClientIO(client, "devices"))
