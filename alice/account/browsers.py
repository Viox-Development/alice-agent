"""The browsers signed in to ALICE on the web: the account database's `browsers` table (web.py is what they talk to).

A browser is no device. The server sends its page, so it gets nothing the server couldn't have: no key, no vault, no say
over the account's devices. It has a session: a random secret in a cookie that no script can read, of which the database
keeps only the hash.

A session ends when it isn't used for a while and, used or not, after a longer time: soon on a computer that others use
too, later on the person's own (they say which at sign-in). It also ends when it is signed out here or from another
browser or device of the account, and with the account.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, replace

from alice.account import store
from alice.account.second import CLOSED, Access

SHARED = 30 * 60.0, 8 * 3600.0  # unused for this long, and altogether (OWASP: 15 to 30 minutes, 4 to 8 hours)
OWN = 7 * 24 * 3600.0, 30 * 24 * 3600.0
MOST = 20  # of one account; one more ends the one unused longest
NOTE_USE = 30.0  # "used" is written at most this often
_COLUMNS = "id, account, name, own, lang, born, used"


@dataclass(frozen=True)
class Browser:
    id: str
    account: str
    name: str
    own: bool
    lang: str
    born: float
    used: float

    @property
    def ends(self) -> float:
        unused, altogether = OWN if self.own else SHARED
        return min(self.used + unused, self.born + altogether)


def csrf(secret: str) -> str:
    """The page's X-Alice-Token: made from the session's secret, so every tab has the same and it says nothing of it."""
    return hmac.new(secret.encode(), b"alice-web-csrf", hashlib.sha256).hexdigest()


def name_of(agent: str) -> str:
    """What the list of devices calls this browser: "Firefox, Windows"."""
    browser = next((n for mark, n in (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"),
                                      ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari")) if mark in agent), "")
    system = next((n for mark, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                     ("Mac OS", "Mac"), ("CrOS", "ChromeOS"), ("Linux", "Linux")) if mark in agent), "")
    return ", ".join(x for x in (browser, system) if x) or "Browser"


def is_phone(agent: str) -> bool:
    return bool(re.search(r"iPhone|iPod|Android.*Mobile|Mobile.*Firefox", agent))


def _hash(secret: str) -> bytes:
    return hashlib.sha256(secret.encode()).digest()


class Browsers:
    def __init__(self, accounts: store.AccountStore):
        self.store, self.access = accounts, Access(accounts)

    def sign_in(self, account: str, method: str, name: str, own: bool, lang: str, address: str,
                via: store.Identity | str | bytes | None = None, new: Iterable[store.Identity] = (), first: bool = False,
                passkey: store.Passkey | None = None, codes: Iterable[str] = ()) -> tuple[Browser, str]:
        """A session for someone who has just proven that the account is theirs (store.admit says what via and new are; the
        browser that has just made the account needs neither: first). passkey: a new one for an account that exists.
        codes: its new backup codes. Returns the session with its secret, which exists nowhere else."""
        now, secret = self.store._clock(), secrets.token_urlsafe(32)
        made = Browser("web:" + secrets.token_hex(8), account, name[:64], own, lang, now, now)
        with self.store._tx() as db:
            self.store.accept_proof(db, account, made.id, address, via, new)
            if first:
                self.access.let(db, account)
            elif not db.execute("SELECT 1 FROM web_access WHERE account = ?", (account,)).fetchone():
                raise store.AccountError(CLOSED)  # turned off on a device while this sign-in was under way
            if passkey is not None:
                self.store._add_passkey(db, account, made.id, passkey, now)
                self.store._log(db, now, account, made.id, "passkey-register", True, address)
            if codes:
                self.access.replace(db, account, codes)
            db.execute("DELETE FROM browsers WHERE id IN (SELECT id FROM browsers WHERE account = ? ORDER BY used DESC"
                       " LIMIT -1 OFFSET ?)", (account, MOST - 1))
            db.execute("INSERT INTO browsers (hash, id, account, name, own, lang, born, used) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (_hash(secret), made.id, account, made.name, int(own), lang, now, now))
            self.store._log(db, now, account, made.id, method, True, address)
        return made, secret

    def check(self, secret: str, used: bool = False) -> Browser | None:
        """The session of a cookie, or None when there is none or it is over. used: its person is doing something."""
        row = self.store._row(f"SELECT {_COLUMNS} FROM browsers WHERE hash = ?", (_hash(secret),))  # noqa: S608
        if row is None:
            return None
        found, now = Browser(row[0], row[1], row[2], bool(row[3]), *row[4:]), self.store._clock()
        if found.ends <= now:
            self.end(found.account, found.id)
            return None
        if used and now - found.used >= NOTE_USE:
            with self.store._tx() as db:
                db.execute("UPDATE browsers SET used = ? WHERE id = ?", (now, found.id))
        return found

    def live(self, browser: Browser) -> bool:
        """Is this session still going on? For an answer that takes long."""
        row = self.store._row("SELECT own, used FROM browsers WHERE id = ?", (browser.id,))
        return row is not None and replace(browser, own=bool(row[0]), used=row[1]).ends > self.store._clock()

    def speaks(self, browser: str, lang: str) -> None:
        with self.store._tx() as db:
            db.execute("UPDATE browsers SET lang = ? WHERE id = ?", (lang, browser))

    def of(self, account: str) -> list[Browser]:
        rows = self.store._rows(f"SELECT {_COLUMNS} FROM browsers WHERE account = ? ORDER BY used DESC", (account,))  # noqa: S608
        now = self.store._clock()
        return [b for b in (Browser(r[0], r[1], r[2], bool(r[3]), *r[4:]) for r in rows) if b.ends > now]

    def end(self, account: str, browser: str = "") -> None:
        """Sign one browser of the account out, or all of them."""
        with self.store._tx() as db:
            db.execute("DELETE FROM browsers WHERE account = ? AND (? = '' OR id = ?)", (account, browser, browser))

    def tidy(self) -> None:
        now = self.store._clock()
        with self.store._tx() as db:
            for own, (unused, altogether) in ((0, SHARED), (1, OWN)):
                db.execute("DELETE FROM browsers WHERE own = ? AND (used <= ? OR born <= ?)", (own, now - unused, now - altogether))
