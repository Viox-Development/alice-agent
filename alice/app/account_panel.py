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

import platform
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alice.account import client as cl
from alice.account import device
from alice.account import passwords
from alice.i18n import _

KIND = "pc"  # this PC runs PC chats: the "hands" of #1050


def _name() -> str:
    return (platform.node() or "PC")[:60]


def _kind(e: cl.AccountClientError) -> str:
    """What kind of failure this is, for a page that shows a state rather than only the words."""
    return "unreachable" if e.status == 0 and str(e).startswith("Can't reach") else "signed_out" if e.status == 401 else ""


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
        self.result: dict[str, Any] | None = None  # what finish() came to


def _unseen() -> Path:
    """While this file is there, the user hasn't said yet that they wrote the recovery code down."""
    return cl.folder() / "recovery-unseen"


class _Holder:
    """The panel's state. Panels without a test transport in one ALICE_HOME share one (shared()), so the app's page,
    the gateway bridge and the core's sync job (alice/sync/pc.py) use one AccountClient: a refresh token works once,
    and two clients refreshing it would end the PC's sign-in."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.client: cl.AccountClient | None = None
        self.signup: tuple[str, bytes] | None = None  # (server URL, TOTP secret) between "totp" and "sign_up"
        self.link: _Link | None = None  # a sign-in going on in the browser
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

    @property
    def _signup(self) -> tuple[str, bytes] | None:
        return self._h.signup

    @_signup.setter
    def _signup(self, value: tuple[str, bytes] | None) -> None:
        self._h.signup = value

    # ---------------------------------------------------------------------------------------------------- helpers
    def _make(self, url: str) -> cl.AccountClient:
        keys = device.this_device()
        transport = self._transport(url) if self._transport else None
        if self._clock is not None:
            return cl.AccountClient(url, keys, KIND, _name(), transport=transport, clock=self._clock)
        return cl.AccountClient(url, keys, KIND, _name(), transport=transport)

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
        with self._lock:
            try:
                return {"ok": True, **self._act(action, d)}
            except cl.AccountClientError as e:
                out: dict[str, Any] = {"ok": False, "error": _(str(e)), "code": e.code or _kind(e)}
                if e.recovery_code:  # a rotation stopped halfway, but the new recovery code is already in force
                    out["recovery_code"] = e.recovery_code
                return out
            except device.DeviceKeyError as e:
                return {"ok": False, "error": _("This PC's keys can't be read: {error}", error=e)}

    # Signing in through the browser --------------------------------------------------------------------------------
    def linked(self, link: str, code: str) -> bool:
        """The browser came back (GET /account/linked). True when this PC is signed in now, or its account proved."""
        with self._lock:
            waiting = self._h.link
            if waiting is None or not link or waiting.id != link:
                return False  # no sign-in was started here, or another one: nobody can send a PC into their account
            return self._finish(waiting, code)["ok"]

    def _finish(self, waiting: _Link, code: str) -> dict[str, Any]:
        try:
            out = waiting.client.finish_link(waiting.id, code)
            if "added" not in out:
                self._client = waiting.client
                if out["state"] == "approved":
                    out["recovery_code"] = self._made(waiting.client.set_up())
            waiting.result = {"ok": True, **out}
        except cl.AccountClientError as e:
            result = {"ok": False, "error": _(str(e)), "code": e.code or _kind(e)}
            if e.code == "code":
                return result  # a slip in the typed code: the sign-in goes on
            waiting.result = result
        return waiting.result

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
                client = self._make(str(d.get("url") or "").strip() or cl.default_server())
            else:
                client = self._need()
            h.link = _Link(client, client.begin_link(self.port or "", mode), mode)
            self.open_url(h.link.url)
            return {"url": h.link.url, "ends": h.link.ends, "server": client.url}
        if action == "connect_cancel":
            h.link = None
            return {}
        if h.link is None:
            return {"state": "none"}
        if action == "connect_open":
            self.open_url(h.link.url)
            return {}
        if action == "connect_code":
            result = self._finish(h.link, str(d.get("code") or ""))
            if not result["ok"]:
                raise cl.AccountClientError(result["error"], code=result["code"])
        if h.link.result is not None:
            result, h.link = h.link.result, None
            return {"state": "finished", "result": result}
        try:
            return {"state": h.link.client.link_state(h.link.id)}
        except cl.AccountClientError as e:
            if e.code != "gone":
                raise
            h.link = None
            return {"state": "gone"}

    def _add_phone(self, action: str) -> dict[str, Any]:
        """A QR code for a new phone, and who scanned it."""
        c = self._need()
        if action == "invite":
            shown = c.invite()
            self._h.invite = {"key": shown["key"], "ends": shown["ends"]}
            from alice import qr

            return {"qr": qr.svg(shown["text"]), "ends": shown["ends"]}
        if self._h.invite is None:
            return {"found": None}
        found = c.joined(self._h.invite["key"])
        if action == "invite_accept":
            if found is None:
                raise cl.AccountClientError(_("The phone isn't waiting any more. Show a new code."))
            c.approve(found["id"], found["code"], found["fingerprint"])
            self._h.invite = None
            return {}
        return {"found": {"name": found["name"], "kind": found["kind"]} if found else None}

    def _give(self, d: dict[str, Any]) -> dict[str, Any]:
        """The user's yes to what ALICE in the cloud may use: the sign-ins and keys they ticked, and the notes when they
        ticked those. Every other sign-in goes to the user's own devices only."""
        from alice.app import cliproxy
        from alice.config import alice_home
        from alice.sync import logins as lg
        from alice.sync import migration

        c = self._need()
        if c.state != "approved":
            raise cl.AccountClientError(_("This PC isn't approved in the account yet."))
        home = alice_home() / "sync"
        ticked = {str(x) for x in d.get("logins") or []}
        try:
            for name in lg.AuthDir(cliproxy.home() / "auths").list():
                lg.set_where(home, name, "cloud" if name in ticked else "devices")
            keys = {str(x) for x in d.get("keys") or []}
            for name in keys | set(lg.read_prefs(home)["env"]):  # one that was on and isn't ticked now goes off
                lg.set_env(home, name, name in keys)
        except ValueError as e:
            raise cl.AccountClientError(str(e)) from None
        migration.start(home, c.account, memory=d.get("memory") is True, new_logins="devices")
        from alice.sync import pc as pcsync

        pcsync.hurry()
        return {"state": "on"}

    def _act(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        text = lambda k: str(d.get(k) or "").strip()  # noqa: E731
        if action.startswith("connect"):
            return self._connect(action, d)
        if action.startswith("invite"):
            return self._add_phone(action)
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
                            new_logins=migration.choices(home, c.account)["new_logins"])
            return {}
        if action == "recovery_seen":
            _unseen().unlink(missing_ok=True)
            return {}
        if action == "server":
            c = self._current()
            info = (c or self._make(text("url") or cl.default_server())).server_info()
            return {"release": str(info.get("release") or ""), "signup": str(info.get("signup") or "open"),
                    "old": not info.get("link")}
        if action == "about":
            c = self._need()
            info = c.account_info()
            if info.get("reset"):
                info["reset"]["mine"] = info["reset"]["device"] == c.keys.device_id
            return {"info": info}
        if action == "remove_way":
            return {"ways": self._need().remove_way(text("kind"), text("id"))}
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
        if action == "totp":
            c = self._make(text("url") or cl.default_server())
            secret, typed = c.new_totp()
            self._signup = (c.url, secret)
            from alice import qr

            return {"secret": typed, "qr": qr.svg(passwords.totp_uri(secret, text("name") or "ALICE", "ALICE Lumière"))}
        if action == "sign_up":
            if self._signup is None or self._signup[0] != cl.check_url(text("url") or cl.default_server()):
                raise cl.AccountClientError(_("Start again: get a new authenticator code first."))
            c = self._make(self._signup[0])
            code = c.sign_up(text("name"), str(d.get("password") or ""), self._signup[1], text("totp"))
            self._signup, self._client = None, c
            return {"recovery_code": self._made(code), "state": c.state}
        if action == "sign_in":
            c = self._make(text("url") or cl.default_server())
            state = c.sign_in(text("name"), str(d.get("password") or ""), text("totp"))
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
            return {"state": self._need().refresh_state()}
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
            return {"devices": rows, "account_fingerprint": c.account_fingerprint()}
        if action == "passkeys":
            c = self._need()
            keys = c.passkeys()
            return {"available": keys is not None, "passkeys": keys or [], "page": c.url.rstrip("/") + "/passkeys"}
        if action == "remove_passkey":
            self._need().remove_passkey(text("id"))
            return {}
        if action == "signins":
            return {"signins": self._need().sign_ins()}
        if action == "approve":
            c = self._need()
            c.approve(text("device"), text("code"), text("fingerprint"))
            return {}
        if action == "revoke":
            c = self._need()
            return {"recovery_code": self._made(c.revoke(text("device"), text("recovery_code")))}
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
        if action in ("secrets", "secret_where", "secret_env"):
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
            migration.start(home, c.account)
        elif action == "upload_stop":
            migration.stop(home, c.account)
        out: dict[str, Any] = {"state": migration.state(home, c.account)}
        if out["state"] == "on":
            out.update(migration.choices(home, c.account))
        if action == "upload" and d.get("preview") is True:
            from alice.sync import items

            try:
                out["preview"] = migration.preview(c, pcsync.memory_sync(), self._secrets("secrets", {}))
            except (items.SyncError, OSError) as e:
                raise cl.AccountClientError(_("Couldn't read the account's vault: {error}", error=e)) from None
        return out

    def _secrets(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        """The provider logins and .env keys the account sync carries (alice/sync/logins.py): where each one is, and the
        user's choices. Never the secrets themselves."""
        from alice.app import cliproxy
        from alice.config import alice_home, read_env
        from alice.sync import items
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
        except ValueError as e:
            raise cl.AccountClientError(str(e)) from None
        c = self._need()
        return lg.overview({v: items.ClientIO(c, v) for v in lg.VAULTS}, cliproxy.home() / "auths", home, read_env())
