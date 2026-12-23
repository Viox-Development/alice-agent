"""The second step of signing in to ALICE on the web, and who may have it there (link.py is the page it happens on).

A new computer or phone waits until another device of the account lets it in, so there a mailed code or Google alone is
enough to ask. A browser has nobody to wait for, and whoever has the mailbox has both. So in a browser they are the first
step only, and one of these comes after it:

* a passkey (fingerprint, face or screen lock); it is enough by itself
* the account's name and password with its authenticator; enough by itself too
* one of the backup codes, for somebody who lost the others. It works once, and the page then offers a new passkey

An account that is made in a browser gets its passkey (or a password with an authenticator) and its backup codes before
it exists. For every other account the browser is closed until one of its devices opens it (Access.set).

The first computer or phone of an account that was made in a browser has nobody to wait for either. It takes both steps on the page
and is let in at once; the app then makes the device log, the vaults and the recovery code, as for a new account.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from alice.account import store

if TYPE_CHECKING:
    from alice.account.link import Link, Links, Proof

CODES, CODE_LENGTH = 10, 10  # ten codes of 50 bits
TRIES, TRIES_WINDOW = 10, 24 * 3600.0  # wrong backup codes for one account, whoever types them
CLOSED = "ALICE in the browser is off for this account. Turn it on in ALICE on your computer: Settings, Cloud and phone."
NOTHING = "Add your fingerprint or a password to your account first, in ALICE on your computer: Settings, Cloud and phone."
OTHER = "That opens another account than the one you began with. Start again."


def new_codes() -> list[str]:
    made = ("".join(secrets.choice(store.APPROVAL_ALPHABET) for _ in range(CODE_LENGTH)) for _ in range(CODES))
    return [f"{c[:5]}-{c[5:]}" for c in made]


class Access:
    """The rows about it. A backup code is kept as a keyed hash, like an address."""

    def __init__(self, accounts: store.AccountStore):
        self.store = accounts

    def open(self, account: str) -> bool:
        return self.store._row("SELECT 1 FROM web_access WHERE account = ?", (account,)) is not None

    def no_device_yet(self, account: str) -> bool:
        """Made in a browser, and never had a device: nothing signed the device log so far."""
        return self.open(account) and self.store._row(
            "SELECT (SELECT COUNT(*) FROM devices WHERE account = a.id AND state != 'pending')"
            " + (SELECT COUNT(*) FROM device_log WHERE account = a.id) + (SELECT COUNT(*) FROM vaults WHERE account = a.id)"
            " FROM accounts a WHERE a.id = ?", (account,))[0] == 0

    def set(self, account: str, on: bool) -> None:
        with self.store._tx() as db:
            if on:
                self.let(db, account)
            else:
                db.execute("DELETE FROM web_access WHERE account = ?", (account,))

    def let(self, db: Any, account: str) -> None:
        db.execute("INSERT OR IGNORE INTO web_access (account, since) VALUES (?, ?)", (account, self.store._clock()))

    def ways(self, account: str) -> dict[str, bool]:
        """What the account can take the second step with."""
        ways = self.store.ways(account)
        return {"passkey": bool(ways["passkeys"]), "password": ways["password"], "backup": self.left(account) > 0}

    def _hash(self, account: str, code: str) -> bytes:
        return self.store.subject("web-code", f"{account}\0{store.normalize_code(code)}")

    def left(self, account: str) -> int:
        return int(self.store._row("SELECT COUNT(*) FROM web_codes WHERE account = ?", (account,))[0])

    def replace(self, db: Any, account: str, codes: Iterable[str]) -> None:
        now = self.store._clock()
        db.execute("DELETE FROM web_codes WHERE account = ?", (account,))
        db.executemany("INSERT INTO web_codes (hash, account, made) VALUES (?, ?, ?)",
                       [(self._hash(account, c), account, now) for c in codes])

    def spend(self, account: str, code: str) -> bool:
        with self.store._tx() as db:
            return db.execute("DELETE FROM web_codes WHERE hash = ? AND account = ?", (self._hash(account, code), account)).rowcount == 1


class SecondStep:
    """What the sign-in page does for a browser once it is known who the user is. Links holds the page's state."""

    def __init__(self, links: Links):
        self.links, self.store, self.access = links, links.store, Access(links.store)

    def routes(self) -> dict[str, Any]:
        return {"backup": self._backup, "later": self._later, "codes": self._codes}

    def settle(self, link: Link, proof: Proof) -> dict[str, Any]:
        """Under the lock. Somebody proved something: is it enough, and what comes next?"""
        links = self.links
        if not proof.account:
            return self._new(link, proof)
        if link.first is not None and link.first.account != proof.account:
            raise links.fail(400, OTHER)
        if not self.access.open(proof.account):
            raise links.fail(403, CLOSED, "web_off")
        if proof.method in ("email", "google"):
            ways = self.access.ways(proof.account)
            if not any(ways.values()):
                raise links.fail(403, NOTHING, "web_off")
            link.first, link.proven = proof, None
            return {"next": "second", "ways": ways}
        link.starts = link.back != "web"
        if link.first is not None:  # what the first step brings: a Google account that wasn't known
            proof.new, proof.tell = link.first.new, link.first.tell
        return self._finish(link, proof)

    def _new(self, link: Link, proof: Proof) -> dict[str, Any]:
        """Nobody we know: the account comes with its second step, or not at all."""
        links = self.links
        links._new_here(link)
        links._room(invited=bool(link.invite))
        if proof.passkey is None and proof.password is None:
            if not any(x.kind == "email" for x in proof.new):
                raise links.fail(400, "An account needs a mail address you have proven.")
            link.proven, link.first, link.joins = proof, None, False
            return {"next": "create", "address": link.mail_to}
        if link.proven is not None:
            proof.new, proof.tell = link.proven.new, link.proven.tell
        return self._with_codes(link, proof)

    def _with_codes(self, link: Link, proof: Proof) -> dict[str, Any]:
        """The page shows them before anything is made, so nobody has an account without them."""
        proof.codes, link.made = new_codes(), proof
        return self.shown(link)

    @staticmethod
    def shown(link: Link) -> dict[str, Any]:
        return {"next": "codes", "codes": link.made.codes if link.made else []}

    def _finish(self, link: Link, proof: Proof) -> dict[str, Any]:
        link.done, link.first, link.proven, link.made, link.lost = proof, None, None, None, None
        return self.links._way_back(link)

    def state(self, link: Link) -> dict[str, Any]:
        """The page was loaded again."""
        if link.made is not None:
            return self.shown(link)
        if link.lost is not None:
            return {"next": "renew"}
        if link.first is not None:
            return {"next": "second", "ways": self.access.ways(link.first.account)}
        return {"next": "new"} if link.joins else {}

    @staticmethod
    def forget(link: Link) -> None:
        """Another address, or Google again: what was known so far is over."""
        link.first = link.made = link.lost = None
        link.joins = False

    # The page's buttons -------------------------------------------------------------------------------------------
    def _backup(self, link: Link, data, headers, address) -> dict[str, Any]:
        """One of the backup codes, after the first step: alone it would open the account to whoever finds the list."""
        links, first = self.links, link.first
        if first is None:
            raise links.fail(400, "Sign in with your e-mail or Google first.")
        code = data.get("code")
        if not self.store.attempt("web-code", first.account, TRIES, TRIES_WINDOW, count=False):
            raise store.LimitError()
        if not isinstance(code, str) or len(code) > 40 or not self.access.spend(first.account, code):
            self.store.attempt("web-code", first.account, TRIES, TRIES_WINDOW)
            self.store._failed(first.account, link.keys.device_id, address, links.api._clock(), "backup-code")
            links._refused(link)
            raise links.fail(400, "That code isn't right, or it was already used.", "code")
        with links._lock:
            links._still(link)
            first.method = "backup-code"
            if link.back != "web":
                link.starts = True
                return self._finish(link, first)
            link.lost = first
            return {"next": "renew"}

    def renewed(self, link: Link, made: store.Passkey) -> dict[str, Any]:
        """Under the lock: whoever used a backup code has a new passkey, and gets new codes."""
        assert link.lost is not None
        link.lost.passkey = made
        return self._with_codes(link, link.lost)

    def _later(self, link: Link, data, headers, address) -> dict[str, Any]:
        """No new passkey now. Or, for an account's first device: whoever has none of these left waits with it, as any
        other device does, and can ask to start over (store.ask_reset)."""
        with self.links._lock:
            self.links._still(link)
            if link.back != "web" and link.first is not None:
                return self._finish(link, link.first)
            if link.lost is None:
                raise self.links.fail(400, "Bad request.")
            return self._finish(link, link.lost)

    def _codes(self, link: Link, data, headers, address) -> dict[str, Any]:
        """The user has kept the codes."""
        with self.links._lock:
            self.links._still(link)
            if link.made is None:
                raise self.links.fail(400, "Bad request.")
            return self._finish(link, link.made)
