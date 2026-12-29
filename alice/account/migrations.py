"""The account database's schema, in numbered steps (PRAGMA user_version).

A database made before there were numbers is version 0: step 1 makes every table it already has "if not exists", so it
passes through unchanged, and the later steps bring it up to date. Each step runs in one transaction with the version
it leads to: a crash or an error leaves the database exactly as it was. Before the first step on a database that holds
accounts, a copy goes beside it (accounts.sqlite3.v<old>.bak, made with SQLite's online backup), so an update can be
taken back. A database from a newer ALICE is refused rather than guessed at.

A new step is added at the end of STEPS; a step that has shipped is never changed.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

_V1 = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, password TEXT NOT NULL, totp BLOB NOT NULL,
    totp_last INTEGER NOT NULL DEFAULT -1, failures INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY, account TEXT NOT NULL REFERENCES accounts(id), name TEXT NOT NULL, kind TEXT NOT NULL,
    sign BLOB NOT NULL, box BLOB NOT NULL, state TEXT NOT NULL, approved_by TEXT, added REAL NOT NULL,
    last_seen REAL NOT NULL, revoked REAL
);
CREATE TABLE IF NOT EXISTS tokens (
    hash BLOB PRIMARY KEY, kind TEXT NOT NULL, account TEXT NOT NULL, device TEXT NOT NULL, family TEXT NOT NULL,
    expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS approvals (
    device TEXT PRIMARY KEY, account TEXT NOT NULL, code BLOB NOT NULL, expires REAL NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS signins (
    at REAL NOT NULL, account TEXT, device TEXT, method TEXT NOT NULL, ok INTEGER NOT NULL, address TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vaults (
    account TEXT NOT NULL REFERENCES accounts(id), vault TEXT NOT NULL, generation INTEGER NOT NULL,
    rotate INTEGER NOT NULL DEFAULT 0, recovery BLOB, PRIMARY KEY (account, vault)
);
CREATE TABLE IF NOT EXISTS vault_keys (
    account TEXT NOT NULL, vault TEXT NOT NULL, generation INTEGER NOT NULL, device TEXT NOT NULL,
    wrapped BLOB NOT NULL, PRIMARY KEY (account, vault, generation, device)
);
CREATE TABLE IF NOT EXISTS vault_items (
    account TEXT NOT NULL, vault TEXT NOT NULL, name TEXT NOT NULL, data BLOB NOT NULL, updated REAL NOT NULL,
    by TEXT NOT NULL, PRIMARY KEY (account, vault, name)
);
CREATE TABLE IF NOT EXISTS recovery (account TEXT PRIMARY KEY REFERENCES accounts(id), verifier BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS device_log (
    account TEXT NOT NULL REFERENCES accounts(id), seq INTEGER NOT NULL, record TEXT NOT NULL,
    PRIMARY KEY (account, seq)
);
CREATE TABLE IF NOT EXISTS used_proofs (digest BLOB PRIMARY KEY, at REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS passkeys (
    id TEXT PRIMARY KEY, rp TEXT NOT NULL, account TEXT NOT NULL REFERENCES accounts(id), public_key BLOB NOT NULL,
    sign_count INTEGER NOT NULL, transports TEXT NOT NULL, multi_device INTEGER NOT NULL, added_by TEXT NOT NULL,
    created REAL NOT NULL, last_used REAL
);
"""

# Step 2: every table strict, with the checks and the foreign keys it lacked, and every row of an account going with it.
# {name: (columns, table constraints, the old table's columns in the new order, a filter for rows nothing owns)}
_KIND = "CHECK (kind IN ('phone', 'desktop', 'pc', 'server'))"
_VAULT = "CHECK (vault IN ('devices', 'cloud'))"
_OWNER = "TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE"
_ORPHAN = "account IN (SELECT id FROM accounts)"
_V2: dict[str, tuple[str, str, str]] = {
    "accounts": (
        "id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE CHECK (length(name) BETWEEN 3 AND 32), password TEXT NOT NULL,"
        " totp BLOB NOT NULL, totp_last INTEGER NOT NULL DEFAULT -1,"
        " failures INTEGER NOT NULL DEFAULT 0 CHECK (failures >= 0), locked_until REAL NOT NULL DEFAULT 0,"
        " created REAL NOT NULL",
        "id, name, password, totp, totp_last, failures, locked_until, created", "1"),
    "devices": (
        f"id TEXT PRIMARY KEY, account {_OWNER}, name TEXT NOT NULL, kind TEXT NOT NULL {_KIND},"
        " sign BLOB NOT NULL CHECK (length(sign) = 32), box BLOB NOT NULL CHECK (length(box) = 32),"
        " state TEXT NOT NULL CHECK (state IN ('approved', 'pending', 'revoked')), approved_by TEXT, added REAL NOT NULL,"
        " last_seen REAL NOT NULL, revoked REAL, note BLOB",
        "id, account, name, kind, sign, box, state, approved_by, added, last_seen, revoked, NULL", _ORPHAN),
    "tokens": (
        f"hash BLOB PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('access', 'refresh')), account {_OWNER},"
        " device TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE, family TEXT NOT NULL, expires REAL NOT NULL,"
        " used INTEGER NOT NULL DEFAULT 0, born REAL NOT NULL",
        "hash, kind, account, device, family, expires, used, unixepoch()",
        f"{_ORPHAN} AND device IN (SELECT id FROM devices)"),
    "approvals": (
        f"device TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE, account {_OWNER}, code BLOB NOT NULL,"
        " expires REAL NOT NULL, tries INTEGER NOT NULL DEFAULT 0",
        "device, account, code, expires, tries", f"{_ORPHAN} AND device IN (SELECT id FROM devices)"),
    "signins": (
        "at REAL NOT NULL, account TEXT REFERENCES accounts(id) ON DELETE CASCADE, device TEXT, method TEXT NOT NULL,"
        " ok INTEGER NOT NULL CHECK (ok IN (0, 1)), address TEXT NOT NULL",
        "at, account, device, method, ok, address", f"account IS NULL OR {_ORPHAN}"),
    "vaults": (
        f"account {_OWNER}, vault TEXT NOT NULL {_VAULT}, generation INTEGER NOT NULL CHECK (generation >= 1),"
        " rotate INTEGER NOT NULL DEFAULT 0, recovery BLOB, items INTEGER NOT NULL DEFAULT 0 CHECK (items >= 0),"
        " bytes INTEGER NOT NULL DEFAULT 0 CHECK (bytes >= 0), PRIMARY KEY (account, vault)",
        "account, vault, generation, rotate, recovery, 0, 0", _ORPHAN),
    "vault_keys": (
        f"account {_OWNER}, vault TEXT NOT NULL {_VAULT}, generation INTEGER NOT NULL, device TEXT NOT NULL,"
        " wrapped BLOB NOT NULL, by TEXT NOT NULL DEFAULT '', proof BLOB,"
        " PRIMARY KEY (account, vault, generation, device)",
        "account, vault, generation, device, wrapped, '', NULL", _ORPHAN),
    "vault_items": (
        f"account {_OWNER}, vault TEXT NOT NULL {_VAULT}, name TEXT NOT NULL, data BLOB NOT NULL, updated REAL NOT NULL,"
        " by TEXT NOT NULL, PRIMARY KEY (account, vault, name)",
        "account, vault, name, data, updated, by", _ORPHAN),
    "recovery": (
        "account TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,"
        " verifier BLOB NOT NULL CHECK (length(verifier) = 32)",
        "account, verifier", _ORPHAN),
    "device_log": (
        f"account {_OWNER}, seq INTEGER NOT NULL CHECK (seq >= 0), record TEXT NOT NULL, PRIMARY KEY (account, seq)",
        "account, seq, record", _ORPHAN),
    "passkeys": (
        f"id TEXT PRIMARY KEY, rp TEXT NOT NULL, account {_OWNER}, public_key BLOB NOT NULL, sign_count INTEGER NOT NULL,"
        " transports TEXT NOT NULL, multi_device INTEGER NOT NULL, added_by TEXT NOT NULL, created REAL NOT NULL,"
        " last_used REAL",
        "id, rp, account, public_key, sign_count, transports, multi_device, added_by, created, last_used", _ORPHAN),
}
_V2_NEW = f"""
CREATE INDEX devices_account ON devices(account);
CREATE INDEX tokens_device ON tokens(device);
CREATE INDEX tokens_family ON tokens(family);
CREATE INDEX tokens_account ON tokens(account);
CREATE INDEX tokens_expires ON tokens(expires);
CREATE INDEX approvals_account ON approvals(account);
CREATE INDEX signins_account ON signins(account, at);
CREATE INDEX signins_address ON signins(address, at);
CREATE INDEX signins_at ON signins(at);
CREATE INDEX passkeys_account ON passkeys(account, rp);
CREATE INDEX IF NOT EXISTS used_proofs_at ON used_proofs(at);
UPDATE vaults SET
    items = (SELECT COUNT(*) FROM vault_items i WHERE i.account = vaults.account AND i.vault = vaults.vault),
    bytes = (SELECT COALESCE(SUM(length(data)), 0) FROM vault_items i
             WHERE i.account = vaults.account AND i.vault = vaults.vault);
CREATE TRIGGER vault_items_add AFTER INSERT ON vault_items BEGIN
    UPDATE vaults SET items = items + 1, bytes = bytes + length(new.data)
    WHERE account = new.account AND vault = new.vault;
END;
CREATE TRIGGER vault_items_change AFTER UPDATE OF data ON vault_items BEGIN
    UPDATE vaults SET bytes = bytes + length(new.data) - length(old.data)
    WHERE account = new.account AND vault = new.vault;
END;
CREATE TRIGGER vault_items_drop AFTER DELETE ON vault_items BEGIN
    UPDATE vaults SET items = items - 1, bytes = bytes - length(old.data)
    WHERE account = old.account AND vault = old.vault;
END;
CREATE TABLE vault_next (
    account {_OWNER}, vault TEXT NOT NULL {_VAULT}, name TEXT NOT NULL, data BLOB NOT NULL, by TEXT NOT NULL,
    base BLOB NOT NULL, at REAL NOT NULL, PRIMARY KEY (account, vault, name)
) STRICT;
CREATE TABLE identities (
    kind TEXT NOT NULL CHECK (kind IN ('email', 'google')), subject BLOB NOT NULL CHECK (length(subject) = 32),
    account {_OWNER}, hint TEXT NOT NULL, added REAL NOT NULL, last_used REAL, PRIMARY KEY (kind, subject)
) STRICT;
CREATE INDEX identities_account ON identities(account);
CREATE TABLE attempts (scope TEXT NOT NULL, key BLOB NOT NULL, at REAL NOT NULL) STRICT;
CREATE INDEX attempts_key ON attempts(scope, key, at);
CREATE INDEX attempts_at ON attempts(at);
CREATE TABLE server_invites (hash BLOB PRIMARY KEY CHECK (length(hash) = 32), ends REAL NOT NULL) STRICT;
CREATE TABLE resets (
    account {_OWNER}, device TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE, at REAL NOT NULL,
    started REAL NOT NULL DEFAULT 0
) STRICT;
CREATE INDEX resets_account ON resets(account);
"""


def _script(db: sqlite3.Connection, text: str) -> None:
    """executescript() commits first; this runs the statements inside the open transaction."""
    statement = ""
    for line in text.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("an unfinished SQL statement in a migration")


def _first(db: sqlite3.Connection) -> None:
    _script(db, _V1)


def _strict(db: sqlite3.Connection) -> None:
    # SQLite's own recipe for changing a table (sqlite.org/lang_altertable.html, "making other kinds of table schema
    # changes"): make the new one, copy, drop the old one, rename. accounts and devices come first in the dict, so the
    # filters of the others see the rows that stay.
    for name, (columns, source, keep) in _V2.items():
        db.execute(f"CREATE TABLE new_{name} ({columns}) STRICT")  # noqa: S608 - names from the table above
        db.execute(f"INSERT INTO new_{name} SELECT {source} FROM {name} WHERE {keep}")  # noqa: S608
        db.execute(f"DROP TABLE {name}")  # noqa: S608
        db.execute(f"ALTER TABLE new_{name} RENAME TO {name}")  # noqa: S608
    _script(db, _V2_NEW)


# Step 3: the browsers signed in to ALICE on the web (browsers.py). Not in devices: a browser has no keys, opens no
# vault and must never pass for one of the devices that the signed device log lists.
#   web_access  the accounts that a browser may sign in to although they have a computer or phone (second.py). used: when
#               a browser whose session is over was last used, which puts off starting over (store._reset_ends)
#   web_codes   the hashes of their one-time backup codes
#   web_plans   when an account's stopped ALICE has something to do again, and when she was last started for it (plans.py)
_V3 = f"""
CREATE TABLE browsers (
    id TEXT PRIMARY KEY, hash BLOB NOT NULL UNIQUE CHECK (length(hash) = 32), account {_OWNER}, name TEXT NOT NULL,
    own INTEGER NOT NULL CHECK (own IN (0, 1)), lang TEXT NOT NULL, born REAL NOT NULL, used REAL NOT NULL
) STRICT;
CREATE INDEX browsers_account ON browsers(account);
CREATE TABLE web_access (
    account TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE, since REAL NOT NULL, used REAL NOT NULL DEFAULT 0
) STRICT;
CREATE TRIGGER browsers_gone AFTER DELETE ON browsers BEGIN
    UPDATE web_access SET used = MAX(used, OLD.used) WHERE account = OLD.account;
END;
CREATE TABLE web_codes (
    hash BLOB PRIMARY KEY CHECK (length(hash) = 32), account {_OWNER}, made REAL NOT NULL
) STRICT;
CREATE INDEX web_codes_account ON web_codes(account);
CREATE TABLE web_plans (
    account TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE, due REAL, woken REAL NOT NULL DEFAULT 0
) STRICT;
CREATE INDEX web_plans_due ON web_plans(due);
"""


def _browsers(db: sqlite3.Connection) -> None:
    _script(db, _V3)


# Step 4: where a browser gets its notifications (push.py). It goes with the browser's session.
_V4 = """
CREATE TABLE pushes (
    browser TEXT PRIMARY KEY REFERENCES browsers(id) ON DELETE CASCADE, endpoint TEXT NOT NULL UNIQUE,
    key BLOB NOT NULL CHECK (length(key) = 65), auth BLOB NOT NULL CHECK (length(auth) = 16)
) STRICT;
"""


def _pushes(db: sqlite3.Connection) -> None:
    _script(db, _V4)


# Step 5: answers a person reported (reports.py), for whoever runs the server. They go with the account.
_V5 = """
CREATE TABLE reports (
    id INTEGER PRIMARY KEY, account TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, at REAL NOT NULL,
    reason TEXT NOT NULL, note TEXT NOT NULL, answer TEXT NOT NULL
) STRICT;
"""


def _reports(db: sqlite3.Connection) -> None:
    _script(db, _V5)


STEPS: tuple[Callable[[sqlite3.Connection], None], ...] = (_first, _strict, _browsers, _pushes, _reports)
LATEST = len(STEPS)


class SchemaError(RuntimeError):
    """The database can't be brought to this version; the message says why."""


def version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


def _keep_copy(db: sqlite3.Connection, path: Path, old: int) -> None:
    try:
        used = db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone()
    except sqlite3.OperationalError:
        return  # a new, empty database
    if not used:
        return
    copy = path.with_name(f"{path.name}.v{old}.bak")
    if copy.exists():
        return  # the first copy is the one from before; a second try must not write over it
    part = copy.with_name(copy.name + ".part")
    part.unlink(missing_ok=True)
    part.touch(mode=0o600)
    target = sqlite3.connect(str(part))
    try:
        db.backup(target)
    finally:
        target.close()
    part.replace(copy)


def migrate(db: sqlite3.Connection, path: Path) -> int:
    """Bring db (autocommit mode) to LATEST. Returns the version it had."""
    old = version(db)
    if old > LATEST:
        raise SchemaError(f"The account database is version {old}, made by a newer ALICE; this one knows {LATEST}. "
                          "Update ALICE instead of going back.")
    if old == LATEST:
        return old
    _keep_copy(db, path, old)
    db.execute("PRAGMA foreign_keys = OFF")  # has no effect inside a transaction, so before it
    db.execute("PRAGMA legacy_alter_table = ON")  # a rename must not rewrite the references of the other tables
    try:
        for number in range(old + 1, LATEST + 1):
            db.execute("BEGIN IMMEDIATE")
            try:
                if version(db) < number:  # another process may have done it while this one waited for the lock
                    STEPS[number - 1](db)
                    broken = db.execute("PRAGMA foreign_key_check").fetchall()
                    if broken:
                        raise SchemaError(f"Step {number} of the account database left rows nothing owns: {broken[:3]}")
                    db.execute(f"PRAGMA user_version = {number}")
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
    finally:
        db.execute("PRAGMA legacy_alter_table = OFF")
        db.execute("PRAGMA foreign_keys = ON")
    return old
