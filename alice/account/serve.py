"""`alice server api`: the account server (#1054) on the ALICE server, next to `alice server run`.

The server is a device of every account (it holds the cloud vault's key), so it has device keys like any other
device, kept with ALICE_KEY_FILE. Its account secret (the password pepper and the key of the TOTP secrets) is kept
the same way, never in the database: a copy of the server's data folder alone opens nothing.
"""

from __future__ import annotations

import json
import secrets
import signal
import sys
import threading
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from alice import cloud, hosts
from alice.account import api, device, link, passkeys, settings, store
from alice.config import alice_home
from alice.i18n import _

SECRET_ID = "account-server-secret"


def database(root: Path) -> Path:
    return root / "server" / "accounts.sqlite3"


def _marker() -> Path:
    return device.folder() / "server-secret.json"


def server_secret(keys: device.Store | None = None) -> bytes:
    """The account server's 32-byte secret, made on first use and kept in the device key store. Once made it must
    be there: a missing secret would silently turn every password and authenticator into a wrong one."""
    keys = keys or device.default_store()
    marker = _marker()
    if marker.exists():
        secret = keys.load(SECRET_ID)
        if len(secret) != 32:
            raise device.DeviceKeyError("the account server's secret is damaged")
        return secret
    secret = secrets.token_bytes(32)
    keys.save(SECRET_ID, secret)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"store": keys.name}) + "\n", encoding="utf-8")
    return secret


def vault_limits(root: Path) -> store.VaultLimits:
    """The [server] vault_* limits from the server's config.toml (<ALICE_SERVER_ROOT or root>). A config that doesn't
    read keeps the defaults, and says so, rather than stopping the account server or leaving the vaults unlimited."""
    try:
        return store.VaultLimits.from_table(settings.table(root))
    except ValueError as e:
        print(_("The vault limits are the defaults: {path} doesn't read ({error})", path=settings.path(root), error=e),
              file=sys.stderr, flush=True)
        return store.VaultLimits()


TIDY = 3600.0
HALFWAY = 600.0  # seconds after which a start over that its device didn't finish is finished here


def new_account(account: str, root: Path, conf: settings.Settings) -> None:
    """A new account gets its folder at once; `alice server run` starts its core at its next look. Without
    new_account_tools it can chat but not run commands or code here (hosts.limited_marker)."""
    if not conf.new_account_tools:
        marker = hosts.limited_marker(account, root)
        marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker.touch(mode=0o600)
    cloud.add_account(account, root)


def build(root: Path, keys: device.Store | None = None) -> api.AccountAPI:
    keys = keys or device.default_store()
    conf = settings.load(root)
    for problem in conf.problems:
        print(problem, file=sys.stderr, flush=True)
    accounts = store.AccountStore(database(root), server_secret(keys), limits=vault_limits(root))
    small = accounts.limits.for_new_account()
    accounts.limits_for = lambda account: small if hosts.is_limited(account, root) else accounts.limits
    account_api = api.AccountAPI(accounts, device.this_device(keys).public, settings=conf,
                                 on_signup=lambda account: new_account(account, root, conf),
                                 on_remove=lambda account: cloud.mark_removed(account, root),
                                 on_empty=lambda account: cloud.empty_account(account, root),
                                 on_emptied=lambda account: cloud.reopen_account(account, root))
    passkeys.enable(account_api, root)  # when [server] public_host is set
    account_api.links = link.Links(account_api, conf, account_api.passkeys.host if account_api.passkeys else "")
    account_api.app_root = root
    if conf.web is not None:
        from alice import web_app
        from alice.account import web  # only a server that has it loads it

        if not account_api.links.host:
            print("[server.web] needs [server] public_host beside it", file=sys.stderr, flush=True)
        else:
            account_api.web = web.Web(account_api, replace(conf.web, origin=f"https://{account_api.links.host}"), root)
            if not web_app.CONTROL.exists():
                print("[server.web]: nobody can start ALICE in a browser before the containers are set up (docs/SERVER.md)",
                      file=sys.stderr, flush=True)
    return account_api


def invitation(root: Path, keys: device.Store | None = None) -> str:
    """A new invitation of the server's owner; the running server sees it at once, since it is in the database."""
    accounts = store.AccountStore(database(root), server_secret(keys or device.default_store()))
    try:
        return accounts.make_invite()
    finally:
        accounts.close()


def reports(root: Path, keys: device.Store | None = None) -> str:
    """The answers people reported (reports.py), for the server's owner to read; "" when there is none."""
    accounts = store.AccountStore(database(root), server_secret(keys or device.default_store()))
    try:
        rows = accounts.reports()
    finally:
        accounts.close()
    # One JSON object a line: what a person wrote can't draw anything on the owner's terminal.
    return "\n".join(json.dumps({"account": account, "at": datetime.fromtimestamp(at).isoformat(timespec="seconds"),
                                 "reason": reason, "note": note, "answer": answer}) for account, at, reason, note, answer in rows)


def tidy(account_api: api.AccountAPI) -> None:
    """What nobody needs any more: old rows (store.tidy), accounts nobody finished setting up, and accounts whose start
    over stopped halfway, because the server was restarted or the device didn't ask again."""
    accounts, root = account_api.store, account_api.app_root
    accounts.tidy()
    if account_api.web is not None:
        account_api.web.browsers.tidy()
        account_api.web.apps.clear_up()
    for account in accounts.unused_accounts():
        # It may have chats. An account that is only used in a browser has no vaults and no device, but this folder.
        if root is None or not (any((hosts.account_home(account, root) / "sessions").glob("*"))
                                or (hosts.account_home(account, root) / "web").exists()):
            account_api.drop_account(account)
    begun = accounts.resets_begun()
    for account, device_id, at in begun:
        if accounts._clock() - at > HALFWAY:
            account_api.empty_account(account, device_id)
    if root is not None:
        for account in set(cloud.emptied_accounts(root)) - {a for a, _d, _at in begun}:
            cloud.reopen_account(account, root)


def keep_tidy(account_api: api.AccountAPI, stop: threading.Event, every: float = TIDY) -> threading.Thread:
    """tidy() at the start and once an hour."""
    def run() -> None:
        while True:
            try:
                tidy(account_api)
            except Exception as e:  # noqa: BLE001 - tried again in an hour
                print(f"tidying the account database failed: {type(e).__name__}", file=sys.stderr, flush=True)
            if stop.wait(every):
                return

    thread = threading.Thread(target=run, daemon=True, name="account-tidy")
    thread.start()
    return thread


def start_sync(account_api: api.AccountAPI, root: Path, keys: device.Store | None = None) -> Any:
    """Start the server's end-to-end sync of the accounts' vaults (alice.sync.server), when this build has it.
    Returns what it started (it has stop()), or None."""
    try:
        from alice.sync import server as sync_server
    except ImportError:
        return None
    return sync_server.start(account_api, root, keys or device.default_store())


def run_api(host: str, port: int, cert: str, key: str, trust_proxy: bool) -> int:
    root = alice_home()
    account_api = None
    syncer = notes = None
    stop = threading.Event()
    tidier = None
    try:
        account_api = build(root)
        httpd = api.make_server(account_api, host, port, cert, key, trust_proxy)
    except (device.DeviceKeyError, ValueError, OSError) as e:
        if account_api is not None:
            account_api.store.close()
        print(_("The account server can't start: {error}", error=e), file=sys.stderr)
        return 1
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_a: threading.Thread(target=httpd.shutdown, daemon=True).start())
    print(_("Account server listening on {host}:{port}. Ctrl+C to stop", host=host, port=httpd.server_address[1]),
          flush=True)
    try:
        tidier = keep_tidy(account_api, stop)
        if account_api.web is not None:
            account_api.web.apps.begin()
            account_api.web.push.begin()
        syncer = start_sync(account_api, root)
        if account_api.web is not None and syncer is not None:
            from alice.account.web_notes import WebNotes
            from alice.sync.server import _device_keys

            notes = WebNotes(account_api.store, root, _device_keys(syncer.keys), account_api.web.apps)
            notes.begin()
        if syncer is not None:
            print(_("Account sync running: memory and logins of every account, every {seconds} s",
                    seconds=int(syncer.every)), flush=True)
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass  # Ctrl+C is the normal way to stop; the finally below closes everything
    finally:
        httpd.server_close()
        for part in (notes, syncer):
            if part is not None:
                part.stop()  # before the store closes: they read the vaults
        stop.set()
        if account_api.web is not None:
            account_api.web.push.stop()
            account_api.web.apps.stop()
        if tidier is not None:
            tidier.join(5)
        if account_api.links.mail is not None:
            account_api.links.mail.close()
        account_api.store.close()
    return 0


def api_cmd(argv: list[str]) -> int:
    """alice server api [--host H] [--port P] [--cert FILE --key FILE] [--trust-proxy]"""
    opts = {"--host": "127.0.0.1", "--port": "8445", "--cert": "", "--key": ""}
    trust = False
    i = 0
    while i < len(argv):
        if argv[i] == "--trust-proxy":
            trust, i = True, i + 1
        elif argv[i] in opts and i + 1 < len(argv):
            opts[argv[i]], i = argv[i + 1], i + 2
        else:
            print(_("usage: alice server api [--host HOST] [--port PORT] [--cert FILE --key FILE] [--trust-proxy]"),
                  file=sys.stderr)
            return 2
    if not opts["--port"].isdigit():
        print(_("usage: alice server api [--host HOST] [--port PORT] [--cert FILE --key FILE] [--trust-proxy]"),
              file=sys.stderr)
        return 2
    return run_api(opts["--host"], int(opts["--port"]), opts["--cert"], opts["--key"], trust)
