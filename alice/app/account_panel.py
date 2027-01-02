"""Settings → Connections → Cloud and phone: this PC's side of the ALICE account (#1054).

Signing in works like a command-line program's: "connect" opens the account server's own page in the user's browser
(alice/account/link.py), and the browser comes back to this app's own address on this machine (/account/linked, linked()
below) with a one-time code. A new account gets its vaults and its recovery code here, on this PC.

The page lists the account's devices, approves a new device with the code
and fingerprint it shows, removes one (moving the vaults to new keys), and handles the recovery code. All of the crypto
is in alice/account/client.py; this file only turns the page's actions into client calls and errors into text.

Only the desktop app's own server answers these routes: the phone server refuses them (server.py), so a phone that
holds the app token can't sign this PC out, read a recovery code or approve devices through it.
"""

from __future__ import annotations

import logging
import platform
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alice import state_file
from alice.account import client as cl
from alice.account import device
from alice.i18n import _

log = logging.getLogger(__name__)

KIND = "pc"  # this PC runs PC chats: the "hands" of #1050
INVITE_TTL = 300  # seconds a QR code for a new phone is good (alice/account/api.py)
# What the server says when a device was taken out of an account, or belongs to another one: its keys are used up.
_USED_UP = "This device's keys can't be used for this account."
# Actions that only read, or only touch the sign-in going on in the browser: they don't wait for another one's calls.
_FREE = ("connect", "invite_state", "server", "about", "check", "approval_code", "devices", "passkeys", "signins", "gateway",
         "chats", "secrets", "upload", "offer", "recovery_seen")


def _name() -> str:
    return (platform.node() or "PC")[:60]


def _kind(e: cl.AccountClientError) -> str:
    """What kind of failure this is, for a page that shows a state rather than only the words."""
    if e.status in (502, 504) or (e.status == 0 and str(e).startswith("Can't reach")):
        return "unreachable"
    return "signed_out" if e.status == 401 else ""


def _saved_url() -> str:
    """The server this PC last signed in to (from its session file), or ""."""
    import json

    try:
        data = json.loads(cl.session_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    url = data.get("url") if isinstance(data, dict) else None
    return url if isinstance(url, str) else ""


class _Link:
    """One sign-in in the browser."""

    def __init__(self, client: cl.AccountClient, begun: dict[str, Any], mode: str):
        self.client, self.mode = client, mode
        self.id, self.url, self.ends = str(begun["link"]), str(begun["url"]), float(begun["ends"])
        self.lock = threading.Lock()  # one finish at a time: the browser's, a typed code's, a retry's
        self.busy = False  # finishing now: the server has already let go of the link
        self.code = ""  # the browser's code while the server couldn't be reached with it
        self.result: dict[str, Any] | None = None  # what finish() came to


def _unseen() -> Path:
    """While this file is there, the user hasn't said yet that they wrote the recovery code down."""
    return cl.folder() / "recovery-unseen"


class _Holder:
    """The panel's state. Panels without a test transport in one ALICE_HOME share one (shared()), so the app's page,
    the gateway bridge and the core's sync job (alice/sync/pc.py) use one AccountClient: a refresh token works once,
    and two clients refreshing it would end the PC's sign-in."""

    def __init__(self) -> None:
        self.lock = threading.Lock()  # for this object's own fields, never held during a call to the server
        self.doing = threading.Lock()  # one change to the account at a time (not in _FREE)
        self.client: cl.AccountClient | None = None
        self.link: _Link | None = None  # a sign-in going on in the browser
        self.came: str = ""  # the last link that worked: its page may come back twice
        self.invite: dict[str, Any] | None = None  # the QR code shown for a new phone: {"key", "ends"}


_holders: dict[str, _Holder] = {}
_holders_lock = threading.Lock()


def _shared_holder() -> _Holder:
    key = str(cl.session_file())
    with _holders_lock:
        return _holders.setdefault(key, _Holder())


def shared() -> "AccountPanel":
    """The panel this process's app page uses, for code outside the app (the core's sync job)."""
    return AccountPanel()


class AccountPanel:
    port = 0  # this app's own server on this machine: where the browser comes back to (server.py sets it)
    open_url: Callable[[str], Any] = staticmethod(webbrowser.open)

    def __init__(self, transport: Any = None, clock: Any = None):
        self._transport = transport  # tests: url -> a callable that stands in for HTTP (see client.Transport)
        self._clock = clock
        self._h = _Holder() if transport is not None or clock is not None else _shared_holder()

    @property
    def _lock(self) -> threading.Lock:
        return self._h.lock

    @property
    def _client(self) -> cl.AccountClient | None:
        return self._h.client

    @_client.setter
    def _client(self, value: cl.AccountClient | None) -> None:
        self._h.client = value

    # ---------------------------------------------------------------------------------------------------- helpers
    def _make(self, url: str) -> cl.AccountClient:
        keys = device.this_device()
        transport = self._transport(url) if self._transport else None
        if self._clock is not None:
            return cl.AccountClient(url, keys, KIND, _name(), transport=transport, clock=self._clock)
        return cl.AccountClient(url, keys, KIND, _name(), transport=transport)

    @staticmethod
    def _named(d: dict[str, Any]) -> str:
        """The server an action is about: the one the user typed, else the usual one."""
        url = str(d.get("url") or "").strip()
        return cl.typed(url) if url else cl.default_server()

    def _current(self) -> cl.AccountClient | None:
        if self._client is None:
            url = _saved_url()
            if url:
                try:
                    self._client = self._make(url)
                except (cl.AccountClientError, device.DeviceKeyError):
                    return None
        return self._client

    def client(self) -> cl.AccountClient | None:
        """The signed-in account client, for the gateway bridge (gatewaybridge.py), or None. Makes no network call:
        the bridge and this page share the one client, so a token is never refreshed twice."""
        with self._lock:
            c = self._current()
        return c if c is not None and c.signed_in else None

    def _need(self) -> cl.AccountClient:
        with self._lock:
            c = self._current()
        if c is None or not c.signed_in:
            raise cl.AccountClientError(_("This PC isn't signed in to an ALICE account."))
        return c

    # ------------------------------------------------------------------------------------------------------- view
    def view(self) -> dict[str, Any]:
        """What the page shows first. Makes no network call."""
        with self._lock:
            try:
                keys = device.public()
                c = self._current()
            except device.DeviceKeyError as e:
                return {"ok": False, "error": str(e)}
            out: dict[str, Any] = {"ok": True, "signed_in": bool(c and c.signed_in), "url": c.url if c else "",
                                   "account": c.account if c else "", "state": c.state if c else "",
                                   "device": keys.device_id if keys else "", "name": _name(),
                                   "fingerprint": cl.fingerprint(keys) if keys else "",
                                   "own_server": bool(c) and c.url != cl.default_server(),
                                   "recovery_unseen": _unseen().exists()}
            return out

    # ----------------------------------------------------------------------------------------------------- action
    def action(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        """One of the page's actions. A slow server holds up only what asked it: reading and the browser's sign-in go on
        beside a change that is under way (_FREE), and view() and client() never wait for the network."""
        free = action in _FREE or action.startswith("connect_")
        if not free:
            self._h.doing.acquire()
        try:
            return {"ok": True, **self._act(action, d)}
        except cl.AccountClientError as e:
            out: dict[str, Any] = {"ok": False, "error": _(str(e)), "code": e.code or _kind(e)}
            if e.recovery_code:  # a rotation stopped halfway, but the new recovery code is already in force
                self._made(e.recovery_code)
                out["recovery_code"] = e.recovery_code
            if e.code == "old" and action == "connect":
                out["server"] = self._named(d)
            return out
        except device.DeviceKeyError as e:
            return {"ok": False, "error": _("This PC's keys can't be read: {error}", error=e)}
        except state_file.Closed as e:
            return {"ok": False, "error": str(e)}
        finally:
            if not free:
                self._h.doing.release()

    # Signing in through the browser --------------------------------------------------------------------------------
    def linked(self, link: str, code: str) -> bool:
        """The browser came back (GET /account/linked). True when this PC is signed in now, or its account proved. The
        page may come back twice (its button and its own timer, a reload): the second time changes nothing."""
        with self._lock:
            waiting = self._h.link
            if link and link == self._h.came:
                return True
        if waiting is None or not link or waiting.id != link:
            return False  # no sign-in was started here, or another one: nobody can send a PC into their account
        result = self._finish(waiting, code)
        return result["ok"] or result.get("code") == "unreachable"  # then connect_state goes on trying

    def _finish(self, waiting: _Link, code: str) -> dict[str, Any]:
        with waiting.lock:
            if waiting.result is not None:
                return waiting.result
            waiting.busy = True
            try:
                waiting.result, answer = self._finished(waiting, code)
            finally:
                waiting.busy = False
            if answer["ok"]:
                with self._lock:
                    self._h.came = waiting.id
            return answer

    def _finished(self, waiting: _Link, code: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """(the outcome of the sign-in, or None while it goes on; the answer to this try)."""
        try:
            out = waiting.client.finish_link(waiting.id, code)
        except cl.AccountClientError as e:
            answer = {"ok": False, "error": _(str(e)), "code": e.code or _kind(e)}
            if answer["code"] == "unreachable":
                waiting.code = code
                return None, answer
            if e.code in ("code", "not_yet"):
                return None, answer  # a slip in the typed code, or typed too early: the sign-in goes on
            if _USED_UP in str(e):
                answer = self._new_keys()
            return answer, answer
        if "added" not in out:
            self._client = waiting.client
            if out["state"] == "approved":
                try:
                    out["recovery_code"] = self._made(waiting.client.set_up())
                except cl.AccountClientError:
                    pass  # signed in all the same: "about" finishes it when the page is drawn
        answer = {"ok": True, **out}
        return answer, answer

    def _new_keys(self) -> dict[str, Any]:
        """This PC was taken out of the account, or was in another one: its keys can't come back in. It gets new ones, as
        a PC that signs in for the first time."""
        old = device.public()
        device.info_file().unlink(missing_ok=True)
        if old is not None:
            device.default_store().delete(old.device_id)
        device.forget_cache()
        cl.session_file().unlink(missing_ok=True)
        self._client = None
        return {"ok": False, "code": "again",
                "error": _("This PC was taken out of the account before. It has new keys now: sign in once more.")}

    @staticmethod
    def _made(code: str) -> str:
        """Remember that a new recovery code is waiting to be written down."""
        if code:
            _unseen().parent.mkdir(parents=True, exist_ok=True)
            _unseen().touch()
        return code

    def _connect(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        h = self._h
        if action == "connect":
            mode = str(d.get("mode") or "signin")
            if mode == "signin":
                client = self._make(self._named(d))
            else:
                client = self._need()
            link = _Link(client, client.begin_link(self.port or "", mode), mode)
            with self._lock:
                h.link = link
            self.open_url(link.url)
            return {"url": link.url, "ends": link.ends, "server": client.url}
        with self._lock:
            waiting = h.link
            if action == "connect_cancel":
                h.link = None
                return {}
        if waiting is None:
            return {"state": "none"}
        if action == "connect_open":
            self.open_url(waiting.url)
            return {}
        if action == "connect_code":
            result = self._finish(waiting, str(d.get("code") or ""))
            if not result["ok"] and waiting.result is None:
                raise cl.AccountClientError(result["error"], code=result["code"])
        elif waiting.busy:
            return {"state": "done"}
        elif waiting.code and waiting.result is None:
            code, waiting.code = waiting.code, ""
            self._finish(waiting, code)
        state = ""
        if waiting.result is None:
            try:
                state = waiting.client.link_state(waiting.id)
            except cl.AccountClientError as e:
                if e.code != "gone":
                    raise
                state = "done" if waiting.busy else "gone"
        if waiting.result is None and state != "gone":
            return {"state": state}
        with self._lock:
            if h.link is waiting:
                h.link = None
        return {"state": "finished", "result": waiting.result} if waiting.result is not None else {"state": "gone"}

    def _add_phone(self, action: str) -> dict[str, Any]:
        """A QR code for a new phone, and who scanned it."""
        c = self._need()
        if action == "invite":
            shown = c.invite()
            self._h.invite = {"key": shown["key"], "ends": shown["ends"], "shown": shown["ends"] - INVITE_TTL}
            from alice import qr

            return {"qr": qr.svg(shown["text"]), "ends": shown["ends"]}
        invite = self._h.invite
        if invite is None:
            return {"found": None}
        found = c.joined(invite["key"], invite.get("shown", 0.0))
        if action == "invite_accept":
            if found is None or found.get("known"):
                raise cl.AccountClientError(_("The phone isn't waiting any more. Show a new code."))
            c.approve(found["id"], found["code"], found["fingerprint"])
            self._h.invite = None
            return {}
        if found is None:
            return {"found": None}
        return {"found": {k: found[k] for k in ("name", "kind", "known") if k in found}}

    def _give(self, d: dict[str, Any]) -> dict[str, Any]:
        """The user's yes to what ALICE in the cloud may use: the sign-ins and keys they ticked, and the notes when they
        ticked those. Every other sign-in goes to the user's own devices only. all: the yes to the one question instead
        (_offer)."""
        from alice.app import cliproxy
        from alice.config import alice_home, read_env
        from alice.sync import logins as lg
        from alice.sync import migration

        c = self._need()
        if c.state != "approved":
            raise cl.AccountClientError(_("This PC isn't approved in the account yet."))
        home = alice_home() / "sync"
        if d.get("all") is True:
            return self._give_all(c, home)
        ticked = {str(x) for x in d.get("logins") or []}
        every = migration.all_keys(home, c.account)
        try:
            for name in lg.AuthDir(cliproxy.home() / "auths").list():
                lg.set_where(home, name, "cloud" if name in ticked else "devices")
            keys = {str(x) for x in d.get("keys") or []}
            prefs = lg.read_prefs(home)
            # on, and not ticked now: goes off. When choices were lost, each one that isn't ticked: nobody knows which were off
            shown = {n for n in read_env() if lg.env_name_ok(n)} if prefs.get("lost") else set()
            for name in keys | shown | set(lg.marked(prefs, read_env(), every)):
                lg.set_env(home, name, name in keys)
            lg.chosen(home)
        except ValueError as e:
            raise cl.AccountClientError(str(e)) from None
        # after a yes to every key, taking some back leaves the word for later ones; taking all back ends it
        migration.start(home, c.account, memory=d.get("memory") is True, new_logins="devices", every_key=every and bool(keys))
        migration.set_asked(home, c.account)
        from alice.sync import pc as pcsync

        out = {"state": "on", **(self._forget() if d.get("forget") is True and d.get("memory") is not True else {})}
        pcsync.hurry()
        return out

    @staticmethod
    def _give_all(c: cl.AccountClient, home: Path) -> dict[str, Any]:
        """The yes to the one question: every API key of this PC, the ones added later too, and the notes when the memory
        is on. The AI accounts aren't part of it: each stays in the vault it is in, and one that is in none goes to the
        user's own devices, as after _give."""
        from alice.sync import logins as lg
        from alice.sync import migration
        from alice.sync import pc as pcsync

        state = migration.state(home, c.account)
        memory = pcsync.memory_sync() is not None or (state == "on" and migration.choices(home, c.account)["memory"])
        lg.take_every_key(home, new_account=state == "ask")
        migration.start(home, c.account, memory=memory, new_logins="devices", every_key=True)
        migration.set_asked(home, c.account)
        pcsync.hurry()
        return {"state": "on"}

    def _offer(self, again: bool = False) -> dict[str, Any]:
        """What the one question ("Should it all work in the cloud too?") would say, read on this PC alone. show: "all"
        while it is still to be asked, "list" when there is no key and no note to ask about and nothing was chosen yet,
        else "". again: they ask for it themselves, whatever they answered before."""
        from alice import hosts
        from alice.app import cliproxy
        from alice.config import alice_home, read_env
        from alice.sync import logins as lg
        from alice.sync import migration
        from alice.sync import pc as pcsync

        c, home = self.client(), alice_home() / "sync"
        if c is None or c.state != "approved" or not hosts.is_pc(hosts.this_host()) \
                or not again and migration.asked(home, c.account):
            return {"show": ""}
        keys = sorted(n for n in read_env() if lg.env_name_ok(n))
        memory = pcsync.memory_sync()
        notes = len(memory.scan()[0]) if memory is not None else 0
        state = migration.state(home, c.account)
        if not keys and not notes:
            return {"show": "list" if state == "ask" else ""}
        if not again and state == "on" and (memory is None or migration.choices(home, c.account)["memory"]) \
                and set(keys) <= set(lg.marked(lg.read_prefs(home), keys, migration.all_keys(home, c.account))):
            return {"show": ""}  # everything was given already
        return {"show": "all", "keys": keys, "memory": memory is not None, "notes": notes,
                "logins": len(lg.AuthDir(cliproxy.home() / "auths").list())}

    def _forget(self) -> dict[str, Any]:
        """Delete the notes that are in the cloud already. {"kept_by": [names]} while other PCs still send theirs."""
        from alice import hosts
        from alice.config import alice_home
        from alice.sync import items, migration

        c = self._need()
        if not c.server_info().get("link"):
            raise cl.AccountClientError("This server is older than your ALICE and can't delete the notes yet.", code="old")
        try:
            others = migration.forget_memory(c, alice_home() / "sync", hosts.this_host())
        except items.SyncError as e:
            raise cl.AccountClientError(_("Couldn't read the account's vault: {error}", error=e)) from None
        if not others:
            return {}
        names = {x["id"]: str(x.get("name") or "") for x in c.devices()}
        return {"kept_by": [names.get(i) or i[:8] for i in others]}

    def _act(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        text = lambda k: str(d.get(k) or "").strip()  # noqa: E731
        if action.startswith("connect"):
            return self._connect(action, d)
        if action.startswith("invite"):
            return self._add_phone(action)
        if action == "offer":
            return self._offer(d.get("again") is True)
        if action == "offer_seen":  # answered with "Not now" or "Let me choose": not asked again for this account
            from alice.config import alice_home
            from alice.sync import migration

            migration.set_asked(alice_home() / "sync", self._need().account)
            return {}
        if action == "give":
            return self._give(d)
        if action == "give_memory":
            from alice.config import alice_home
            from alice.sync import migration

            c = self._need()
            home = alice_home() / "sync"
            if migration.state(home, c.account) != "on":
                raise cl.AccountClientError(_("Choose what the cloud may use first."))
            migration.start(home, c.account, memory=d.get("on") is True,
                            new_logins=migration.choices(home, c.account)["new_logins"],
                            every_key=migration.all_keys(home, c.account))
            return self._forget() if d.get("forget") is True and d.get("on") is not True else {}
        if action == "recovery_seen":
            _unseen().unlink(missing_ok=True)
            return {}
        if action == "server":
            with self._lock:
                c = self._current()
            info = (c or self._make(self._named(d))).server_info()
            return {"release": str(info.get("release") or ""), "signup": str(info.get("signup") or "open"),
                    "old": not info.get("link")}
        if action == "about":
            c = self._need()
            try:
                info = c.account_info()
            except cl.AccountClientError as e:
                if e.status != 404:
                    raise
                return {"old": True, "info": {}}  # a server from before the account page
            code = ""
            if info.get("vaults") is False and c.state == "approved":  # a new account whose set-up was cut off
                with self._h.doing:
                    code = self._made(c.set_up())
                info = c.account_info()
            if info.get("reset"):
                info["reset"]["mine"] = info["reset"]["device"] == c.keys.device_id
            return {"info": info, **({"recovery_code": code} if code else {})}
        if action == "remove_way":
            return {"ways": self._need().remove_way(text("kind"), text("id"))}
        if action == "web_access":
            self._need().web_access(d.get("on") is True)
            return {}
        if action == "delete_account":
            self._need().delete_account()
            self._client = None
            _unseen().unlink(missing_ok=True)
            return {}
        if action == "reset_ask":
            return {"at": self._need().ask_reset()}
        if action == "reset_stop":
            self._need().stop_reset()
            return {}
        if action == "reset_start":
            return {"recovery_code": self._made(self._need().start_over())}
        if action == "sign_in":
            c = self._make(self._named(d))
            try:
                state = c.sign_in(text("name"), str(d.get("password") or ""), text("totp"))
            except cl.AccountClientError as e:
                if _USED_UP not in str(e):
                    raise
                raise cl.AccountClientError(self._new_keys()["error"], code="again") from None
            self._client = c
            out: dict[str, Any] = {"state": state}
            if state == "pending":
                out["code"], out["fingerprint"] = c.approval_code()
            return out
        if action == "approval_code":
            c = self._need()
            shown = c.approval_text()
            from alice import qr

            return {"code": shown["code"], "fingerprint": shown["fingerprint"], "qr": qr.svg(shown["text"])}
        if action == "check":
            c = self._need()
            state = c.refresh_state()
            return {"state": state, **({"account_fingerprint": c.account_fingerprint()} if state == "approved" else {})}
        if action == "recover":
            c = self._need()
            c.recover(text("recovery_code"))
            return {"state": c.state}
        if action == "devices":
            c = self._need()
            own = c.keys.device_id
            rows = [{"id": x["id"], "name": x.get("name", ""), "kind": x.get("kind", ""), "state": x.get("state", ""),
                     "fingerprint": x.get("fingerprint", ""), "last_seen": x.get("last_seen"),
                     "this": x["id"] == own} for x in c.devices()]
            due = c.state == "approved" and bool(c.rotation_due())
            return {"devices": rows, "account_fingerprint": c.account_fingerprint(), "rotate": due}
        if action == "passkeys":
            c = self._need()
            keys = c.passkeys()
            return {"available": keys is not None, "passkeys": keys or []}
        if action == "remove_passkey":
            self._need().remove_passkey(text("id"))
            return {}
        if action == "signins":
            return {"signins": self._need().sign_ins()}
        if action == "approve":
            c = self._need()
            c.approve(text("device"), text("code"), text("fingerprint"))
            return {"account_fingerprint": c.account_fingerprint()}
        if action == "revoke":
            c = self._need()
            out = {"recovery_code": self._made(c.revoke(text("device"), text("recovery_code")))}
            try:
                from alice.sync import chats, items

                chats.forget_device(items.ClientIO(c, "devices"), text("device"))
            except Exception:  # noqa: BLE001 - the device is out; its list of chats is only what it left behind
                log.warning("the removed device's chat list could not be removed", exc_info=True)
            return out
        if action == "rotate":  # what a removal that stopped halfway still owes
            return {"recovery_code": self._made(self._need().rotate(text("recovery_code")))}
        if action == "new_recovery":
            return {"recovery_code": self._made(self._need().new_recovery_code())}
        if action == "gateway":
            from alice.app import gatewaybridge

            bridge = gatewaybridge.current
            return {"enabled": gatewaybridge.enabled(), "connected": bool(bridge and bridge.connected),
                    "running": bridge is not None, "recent": gatewaybridge.recent(20)}
        if action == "gateway_set":
            from alice.app import gatewaybridge

            gatewaybridge.set_enabled(d.get("on") is True)
            return {"enabled": gatewaybridge.enabled()}
        if action == "chats":
            from alice.sync import chats, items

            lists = chats.read_all(items.ClientIO(self._need(), "devices"))
            return {"pcs": [{k: p[k] for k in ("host", "name", "updated")} | {"count": len(p["chats"])} for p in lists],
                    "chats": chats.merged(lists)}
        if action in ("secrets", "secret_where", "secret_env", "secret_conn"):
            return self._secrets(action, d)
        if action in ("upload", "upload_start", "upload_stop"):
            return self._upload(action, d)
        if action == "sign_out":
            c = self._need()
            try:  # this PC's chat list goes with it (alice/sync/chats.py)
                from alice.sync import pc

                pc.forget(c)
            except Exception:  # noqa: BLE001 - signing out must work even when the server can't be reached
                pass
            c.sign_out()
            self._h.invite = None
            return {}
        raise cl.AccountClientError(_("Unknown action."))

    def _upload(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        """Bringing this PC's data into the account (alice/sync/migration.py, #1050 step 13): whether the sync may
        send it ("on", "ask" or "stopped"), what would go up and what stays (preview: true), the yes and the stop."""
        from alice.config import alice_home
        from alice.sync import migration
        from alice.sync import pc as pcsync

        c = self._need()
        if c.state != "approved":
            raise cl.AccountClientError(_("This PC isn't approved in the account yet."))
        home = alice_home() / "sync"
        if action == "upload_start":
            migration.start(home, c.account, every_key=migration.all_keys(home, c.account))
        elif action == "upload_stop":
            if migration.all_keys(home, c.account):  # the list goes on showing what is in the cloud by now
                from alice.config import read_env
                from alice.sync import logins as lg

                try:
                    for name in lg.marked(lg.read_prefs(home), read_env(), True):
                        lg.set_env(home, name, True)
                except state_file.Closed:
                    pass  # stopping matters more than what the list shows
            migration.stop(home, c.account)
        out: dict[str, Any] = {"state": migration.state(home, c.account)}
        if out["state"] == "on":
            out.update(migration.choices(home, c.account))
            from alice.sync import logins as lg

            if migration.all_keys(home, c.account) and not lg.read_prefs(home).get("lost"):
                out["all_keys"] = True
        if action == "upload" and d.get("preview") is True:
            from alice.sync import items

            try:
                out["preview"] = migration.preview(c, pcsync.memory_sync(), self._secrets("secrets", {}))
            except (items.SyncError, OSError) as e:
                raise cl.AccountClientError(_("Couldn't read the account's vault: {error}", error=e)) from None
        return out

    def _secrets(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        """The provider logins, .env keys and Google connections (connections.py) the account sync carries (alice/sync/logins.py): where each one is, and the
        user's choices. Never the secrets themselves."""
        from alice.app import cliproxy
        from alice.config import alice_home, read_env
        from alice.sync import connections as cn
        from alice.sync import items, migration
        from alice.sync import logins as lg
        from alice.sync.pc import hurry

        home = alice_home() / "sync"
        try:
            if action == "secret_where":
                lg.set_where(home, str(d.get("name") or ""), "devices" if d.get("devices_only") is True else "cloud")
                hurry()
            elif action == "secret_env":
                lg.set_env(home, str(d.get("name") or ""), d.get("on") is True)
                hurry()
            elif action == "secret_conn":
                cn.choose(home, self._need().account, str(d.get("name") or ""), d.get("on") is True)
                hurry()
        except ValueError as e:
            raise cl.AccountClientError(str(e)) from None
        c = self._need()
        ios = {v: items.ClientIO(c, v) for v in lg.VAULTS}
        out = lg.overview(ios, cliproxy.home() / "auths", home, read_env(), migration.all_keys(home, c.account))
        out["connections"] = cn.overview(ios["cloud"], home, c.account, cn.here())
        return out
