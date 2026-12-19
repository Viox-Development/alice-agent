"""`alice server api`: the account server (#1054) on the ALICE server, next to `alice server run`.

The server is a device of every account (it holds the cloud vault's key), so it has device keys like any other
device, kept with ALICE_KEY_FILE. Its account secret (the password pepper and the key of the TOTP secrets) is kept
the same way, never in the database: a copy of the server's data folder alone opens nothing.
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import sys
import threading
import tomllib
from pathlib import Path
from typing import Any

from alice import cloud
from alice.account import api, device, passkeys, store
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
    path = Path(os.environ.get("ALICE_SERVER_ROOT") or root) / "config.toml"
    try:
        table = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("server", {}) if path.exists() else {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        print(_("The vault limits are the defaults: {path} doesn't read ({error})", path=path, error=e),
              file=sys.stderr, flush=True)
        table = {}
    return store.VaultLimits.from_table(table if isinstance(table, dict) else {})


def max_accounts(root: Path) -> int:
    """[server] max_accounts from the server's config.toml: the most accounts sign-up may make, 0 (the default) for
    no limit. A value that doesn't read is no limit, as before (#1271)."""
    path = Path(os.environ.get("ALICE_SERVER_ROOT") or root) / "config.toml"
    try:
        table = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("server", {}) if path.exists() else {}
        return max(0, int(table.get("max_accounts", 0) or 0)) if isinstance(table, dict) else 0
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, TypeError, ValueError):
        return 0


def build(root: Path, keys: device.Store | None = None) -> api.AccountAPI:
    keys = keys or device.default_store()
    accounts = store.AccountStore(database(root), server_secret(keys), limits=vault_limits(root))
    # A new account gets its folder at once; `alice server run` starts its core at its next look.
    account_api = api.AccountAPI(accounts, device.this_device(keys).public,
                                 on_signup=lambda account: cloud.add_account(account, root))
    account_api.max_accounts = max_accounts(root)
    passkeys.enable(account_api, root)  # when [server] public_host is set
    account_api.app_root = root
    return account_api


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
    syncer = None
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
        syncer = start_sync(account_api, root)
        if syncer is not None:
            print(_("Account sync running: memory and logins of every account, every {seconds} s",
                    seconds=int(syncer.every)), flush=True)
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass  # Ctrl+C is the normal way to stop; the finally below closes everything
    finally:
        httpd.server_close()
        if syncer is not None:
            syncer.stop()  # before the store closes: it reads the vaults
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
