"""Settings → Connections → Phone and devices: this PC's side of the ALICE account (#1054).

The page signs this PC up or in to an ALICE server, lists the account's devices, approves a new device with the code
and fingerprint it shows, removes one (moving the vaults to new keys), and handles the recovery code. All of the crypto
is in alice/account/client.py; this file only turns the page's actions into client calls and errors into text.

Only the desktop app's own server answers these routes: the phone server refuses them (server.py), so a phone that
holds the app token can't sign this PC out, read a recovery code or approve devices through it.
"""

from __future__ import annotations

import platform
import threading
from typing import Any

from alice.account import client as cl
from alice.account import device
from alice.account import passwords
from alice.i18n import _

KIND = "pc"  # this PC runs PC chats: the "hands" of #1050


def _name() -> str:
    return (platform.node() or "PC")[:60]


def _saved_url() -> str:
    """The server this PC last signed in to (from its session file), or ""."""
    import json

    try:
        data = json.loads(cl.session_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    url = data.get("url") if isinstance(data, dict) else None
    return url if isinstance(url, str) else ""


class _Holder:
    """The panel's state. Panels without a test transport in one ALICE_HOME share one (shared()), so the app's page,
    the gateway bridge and the core's sync job (alice/sync/pc.py) use one AccountClient: a refresh token works once,
    and two clients refreshing it would end the PC's sign-in."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.client: cl.AccountClient | None = None
        self.signup: tuple[str, bytes] | None = None  # (server URL, TOTP secret) between "totp" and "sign_up"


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
                                   "fingerprint": cl.fingerprint(keys) if keys else ""}
            return out

    # ----------------------------------------------------------------------------------------------------- action
    def action(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            try:
                return {"ok": True, **self._act(action, d)}
            except cl.AccountClientError as e:
                out: dict[str, Any] = {"ok": False, "error": str(e)}
                if e.recovery_code:  # a rotation stopped halfway, but the new recovery code is already in force
                    out["recovery_code"] = e.recovery_code
                return out
            except device.DeviceKeyError as e:
                return {"ok": False, "error": _("This PC's keys can't be read: {error}", error=e)}

    def _act(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        text = lambda k: str(d.get(k) or "").strip()  # noqa: E731
        if action == "totp":
            c = self._make(text("url"))
            secret, typed = c.new_totp()
            self._signup = (c.url, secret)
            from alice.app.setup_panel import qr_svg

            uri = passwords.totp_uri(secret, text("name") or "ALICE")
            return {"secret": typed, "qr": qr_svg(uri)}
        if action == "sign_up":
            if self._signup is None or self._signup[0] != cl.check_url(text("url")):
                raise cl.AccountClientError(_("Start again: get a new authenticator code first."))
            c = self._make(self._signup[0])
            code = c.sign_up(text("name"), str(d.get("password") or ""), self._signup[1], text("totp"))
            self._signup, self._client = None, c
            return {"recovery_code": code, "state": c.state}
        if action == "sign_in":
            c = self._make(text("url"))
            state = c.sign_in(text("name"), str(d.get("password") or ""), text("totp"))
            self._client = c
            out: dict[str, Any] = {"state": state}
            if state == "pending":
                out["code"], out["fingerprint"] = c.approval_code()
            return out
        if action == "approval_code":
            c = self._need()
            code, fp = c.approval_code()
            return {"code": code, "fingerprint": fp}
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
            return {"recovery_code": c.revoke(text("device"), text("recovery_code"))}
        if action == "new_recovery":
            return {"recovery_code": self._need().new_recovery_code()}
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

        home = alice_home() / "sync"
        try:
            if action == "secret_where":
                lg.set_where(home, str(d.get("name") or ""), "devices" if d.get("devices_only") is True else "cloud")
            elif action == "secret_env":
                lg.set_env(home, str(d.get("name") or ""), d.get("on") is True)
        except ValueError as e:
            raise cl.AccountClientError(str(e)) from None
        c = self._need()
        return lg.overview({v: items.ClientIO(c, v) for v in lg.VAULTS}, cliproxy.home() / "auths", home, read_env())
