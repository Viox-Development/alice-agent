"""The server's account database (#1054 step 2): sign-up, sign-in, tokens, device approval and revoking."""

from __future__ import annotations

import sqlite3

import pytest

from alice.account import crypto
from alice.account import devicelog as dl
from alice.account import passwords as pw
from alice.account import store as st

SECRET = b"s" * 32
TOTP = b"t" * 20
PASSWORD = "correct horse battery"


class Clock:
    def __init__(self, now: float = 1_800_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float = pw.TOTP_STEP) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def fast_argon(monkeypatch):
    monkeypatch.setattr(pw, "MEMORY_KIB", 64)
    monkeypatch.setattr(pw, "ITERATIONS", 1)
    monkeypatch.setattr(pw, "LANES", 1)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    s = st.AccountStore(tmp_path / "server" / "accounts.sqlite3", SECRET, clock=clock)
    yield s
    s.close()


def code(clock: Clock) -> str:
    return pw.totp_at(TOTP, int(clock.now // pw.TOTP_STEP))


def sign_up(store, clock, keys=None, name="hayat"):
    keys = keys or crypto.DeviceKeys.generate()
    account, tokens = store.create_account(name, PASSWORD, TOTP, code(clock), keys.public, "Phone", "phone", "1.2.3.4")
    store.start_log(account, keys.device_id, dl.root(account, keys, "phone"))
    clock.tick()
    return account, keys, tokens


def sign_in(store, clock, keys, password=PASSWORD, totp=None, address="5.6.7.8", name="hayat"):
    result = store.sign_in(name, password, totp or code(clock), keys.public, "Laptop", "desktop", address)
    clock.tick()
    return result


def test_sign_up_makes_an_approved_first_device_and_working_tokens(store, clock):
    account, keys, tokens = sign_up(store, clock)
    assert account.startswith("acc_")
    [device] = store.devices(account)
    assert device.id == keys.device_id and device.state == "approved" and device.kind == "phone"
    assert store.check_access(tokens.access) == (account, keys.device_id)
    assert store.check_access(tokens.refresh) is None  # a refresh token isn't an access token
    assert [s.method for s in store.sign_ins(account)] == ["sign-up"]


def test_sign_up_needs_a_good_name_password_and_authenticator_code(store, clock):
    keys = crypto.DeviceKeys.generate()
    with pytest.raises(st.AccountError, match="name"):
        store.create_account("x", PASSWORD, TOTP, code(clock), keys.public, "Phone", "phone", "a")
    with pytest.raises(pw.PasswordError):
        store.create_account("hayat", "short", TOTP, code(clock), keys.public, "Phone", "phone", "a")
    with pytest.raises(st.AccountError, match="authenticator code"):
        store.create_account("hayat", PASSWORD, TOTP, "000000", keys.public, "Phone", "phone", "a")
    with pytest.raises(st.AccountError, match="kind"):
        store.create_account("hayat", PASSWORD, TOTP, code(clock), keys.public, "Phone", "toaster", "a")
    assert store.account_id("hayat") is None


def test_names_are_unique_whatever_the_case(store, clock):
    sign_up(store, clock)
    with pytest.raises(st.AccountError, match="taken"):
        sign_up(store, clock, name="HAYAT")


def test_one_device_key_cant_start_two_accounts(store, clock):
    _, keys, _ = sign_up(store, clock)
    with pytest.raises(st.AccountError, match="already belongs to an ALICE account"):
        sign_up(store, clock, keys=keys, name="other")


def test_nothing_secret_is_in_the_database_in_the_clear(store, clock, tmp_path):
    _, _, tokens = sign_up(store, clock)
    raw = (tmp_path / "server" / "accounts.sqlite3").read_bytes()
    for wal in (tmp_path / "server").glob("*-wal"):
        raw += wal.read_bytes()
    for secret in (PASSWORD.encode(), TOTP, tokens.access.encode(), tokens.refresh.encode()):
        assert secret not in raw


def test_the_database_file_is_for_the_owner_only(store, tmp_path):
    import os
    if os.name == "nt":
        pytest.skip("POSIX modes")
    assert (tmp_path / "server" / "accounts.sqlite3").stat().st_mode & 0o077 == 0


def test_the_server_secret_is_needed_to_sign_in(tmp_path, clock):
    path = tmp_path / "accounts.sqlite3"
    first = st.AccountStore(path, SECRET, clock=clock)
    _, keys, _ = sign_up(first, clock)
    first.close()
    other = st.AccountStore(path, b"x" * 32, clock=clock)
    with pytest.raises(st.SignInError):
        sign_in(other, clock, keys)
    other.close()
    with pytest.raises(ValueError):
        st.AccountStore(path, b"short", clock=clock)


def test_a_new_device_signs_in_as_pending(store, clock):
    account, _, _ = sign_up(store, clock)
    laptop = crypto.DeviceKeys.generate()
    got, device, tokens = sign_in(store, clock, laptop)
    assert got == account and device.state == "pending" and device.kind == "desktop"
    assert store.check_access(tokens.access) == (account, laptop.device_id)
    assert [s.ok for s in store.sign_ins(account)] == [True, True]


def test_every_wrong_part_gives_the_same_error(store, clock):
    sign_up(store, clock)
    keys = crypto.DeviceKeys.generate()
    messages = set()
    for kwargs in ({"password": "wrong password here"}, {"totp": "123456"}, {"name": "nobody"}):
        with pytest.raises(st.SignInError) as e:
            sign_in(store, clock, keys, **kwargs)
        messages.add(str(e.value))
    assert len(messages) == 1


def test_a_totp_code_works_once(store, clock):
    account, _, _ = sign_up(store, clock)
    laptop = crypto.DeviceKeys.generate()
    used = code(clock)
    store.sign_in("hayat", PASSWORD, used, laptop.public, "Laptop", "desktop", "a")
    with pytest.raises(st.SignInError):
        store.sign_in("hayat", PASSWORD, used, laptop.public, "Laptop", "desktop", "a")
    assert [s.ok for s in store.sign_ins(account)][:2] == [False, True]


def test_wrong_passwords_never_lock_the_owner_out(store, clock):
    _, keys, _ = sign_up(store, clock)
    for _ in range(st.NAME_LIMIT):
        with pytest.raises(st.SignInError):
            sign_in(store, clock, keys, password="wrong password here", address="6.6.6.6")
    with pytest.raises(st.LimitError):  # that address waits, also with the right password
        sign_in(store, clock, keys, address="6.6.6.6")
    sign_in(store, clock, keys, address="1.2.3.4")  # the owner, from anywhere else, doesn't
    clock.tick(st.ADDRESS_WINDOW + 1)
    sign_in(store, clock, keys, address="6.6.6.6")


def at_once(store, clock, monkeypatch, tries):
    """The answers to sign-ins that all arrive before the first password is checked: "wrong", "wait" or "in"."""
    import threading

    totp, real, go, lock = code(clock), pw.verify_password, threading.Event(), threading.Lock()
    monkeypatch.setattr(st, "_HASHING", threading.BoundedSemaphore(len(tries)))
    got = []

    def slow(*args):
        assert go.wait(10)
        return real(*args)

    def one(name, address, password):
        try:
            store.sign_in(name, password, totp, crypto.DeviceKeys.generate().public, "Laptop", "desktop", address)
            answer = "in"
        except st.LimitError:
            answer = "wait"
        except st.SignInError:
            answer = "wrong"
        with lock:
            got.append(answer)

    monkeypatch.setattr(pw, "verify_password", slow)
    threads = [threading.Thread(target=one, args=t, daemon=True) for t in tries]
    for t in threads:
        t.start()
    for t in threads:  # those that have to wait are told so while the others are still being checked
        t.join(0.3)
    go.set()
    for t in threads:
        t.join(10)
    monkeypatch.setattr(pw, "verify_password", real)
    assert len(got) == len(tries) and not store._checking
    return got


def test_wrong_passwords_sent_all_at_once_count_like_those_sent_one_by_one(store, clock, monkeypatch):
    _, keys, _ = sign_up(store, clock)
    bad = "wrong password here"
    got = at_once(store, clock, monkeypatch, [("hayat", "6.6.6.6", bad)] * (st.NAME_LIMIT + 3))
    assert got.count("wrong") == st.NAME_LIMIT and got.count("wait") == 3
    got = at_once(store, clock, monkeypatch, [(f"guess{n}", "9.9.9.9", bad) for n in range(st.ADDRESS_LIMIT + 3)])
    assert got.count("wrong") == st.ADDRESS_LIMIT and got.count("wait") == 3
    sign_in(store, clock, keys, address="1.2.3.4")  # nobody else waits because of them


def test_a_try_counts_only_while_its_password_is_checked(store, clock, monkeypatch):
    _, keys, _ = sign_up(store, clock)
    with monkeypatch.context() as m:
        m.setattr(st, "HASH_WAIT", 0.0)
        with st._hashing(), st._hashing():
            for _ in range(st.NAME_LIMIT + 1):  # turned away by the busy server, not by a limit
                with pytest.raises(st.LimitError, match="busy"):
                    sign_in(store, clock, keys)
    assert not store._checking
    for _ in range(st.NAME_LIMIT - 1):
        with pytest.raises(st.SignInError):
            sign_in(store, clock, keys, password="wrong password here")
    sign_in(store, clock, keys)


def test_after_a_hundred_wrong_passwords_an_unknown_device_gets_a_few_tries_a_day(store, clock):
    account, keys, _ = sign_up(store, clock)
    for n in range(st.PASSWORD_STOP):
        with pytest.raises(st.SignInError):
            sign_in(store, clock, crypto.DeviceKeys.generate(), password="wrong password here", address=f"6.6.{n}.6")
    for _ in range(st.STOPPED_TRIES):
        with pytest.raises(st.SignInError):
            sign_in(store, clock, crypto.DeviceKeys.generate(), password="wrong password here", address="7.7.7.7")
    with pytest.raises(st.SignInError):  # right, but this network's tries for today are used up
        sign_in(store, clock, crypto.DeviceKeys.generate(), address="7.7.7.7")
    failures = store._row("SELECT failures FROM accounts")[0]
    clock.tick(24 * 3600)
    assert sign_in(store, clock, crypto.DeviceKeys.generate(), address="7.7.7.7")  # not for ever
    assert failures > st.PASSWORD_STOP and store._row("SELECT failures FROM accounts")[0] == 0
    assert store.account_name(account) == "hayat"


def test_a_stranger_cannot_stop_the_password_on_the_owners_own_device(store, clock):
    _, keys, _ = sign_up(store, clock)
    store._db.execute("UPDATE accounts SET failures = ?", (st.PASSWORD_STOP,))
    for n in range(st.STOPPED_TRIES_ALL + 1):
        with pytest.raises(st.SignInError):
            sign_in(store, clock, crypto.DeviceKeys.generate(), password="wrong password here", address=f"6.6.{n}.6")
    with pytest.raises(st.SignInError):  # guessing from ever more networks doesn't help either
        sign_in(store, clock, crypto.DeviceKeys.generate(), address="8.8.8.8")
    sign_in(store, clock, keys, address="1.2.3.4")
    sign_in(store, clock, crypto.DeviceKeys.generate(), address="8.8.8.8")


def test_neighbours_behind_one_address_dont_lock_out_a_device_that_is_known(store, clock):
    _, keys, _ = sign_up(store, clock)
    for i in range(st.ADDRESS_LIMIT):
        with pytest.raises(st.SignInError):
            sign_in(store, clock, crypto.DeviceKeys.generate(), name=f"guess{i}", address="9.9.9.9")
    with pytest.raises(st.LimitError):
        sign_in(store, clock, crypto.DeviceKeys.generate(), address="9.9.9.9")
    sign_in(store, clock, keys, address="9.9.9.9")


def test_one_address_is_limited_across_accounts(store, clock):
    sign_up(store, clock)
    keys = crypto.DeviceKeys.generate()
    for i in range(st.ADDRESS_LIMIT):
        with pytest.raises(st.SignInError):
            sign_in(store, clock, keys, name=f"guess{i}", address="9.9.9.9")
    with pytest.raises(st.LimitError):
        sign_in(store, clock, keys, address="9.9.9.9")
    sign_in(store, clock, keys, address="8.8.8.8")


def test_an_old_hash_is_upgraded_at_a_good_sign_in(store, clock, monkeypatch, tmp_path):
    account, keys, _ = sign_up(store, clock)
    monkeypatch.setattr(pw, "ITERATIONS", 2)
    sign_in(store, clock, keys)
    db = sqlite3.connect(tmp_path / "server" / "accounts.sqlite3")
    assert ",t=2," in db.execute("SELECT password FROM accounts WHERE id = ?", (account,)).fetchone()[0]
    db.close()
    sign_in(store, clock, keys)


def refresh(store, keys, tokens):
    proof = keys.sign("token-refresh", store.refresh_message(tokens.refresh))
    return store.refresh(tokens.refresh, keys.device_id, proof)


def test_refresh_needs_the_device_key_and_rotates(store, clock):
    account, keys, tokens = sign_up(store, clock)
    thief = crypto.DeviceKeys.generate()
    with pytest.raises(st.AccountError):
        store.refresh(tokens.refresh, keys.device_id, thief.sign("token-refresh", store.refresh_message(tokens.refresh)))
    with pytest.raises(st.AccountError):
        store.refresh(tokens.refresh, thief.device_id, thief.sign("token-refresh", store.refresh_message(tokens.refresh)))
    new = refresh(store, keys, tokens)
    assert new.refresh != tokens.refresh
    assert store.check_access(tokens.access) is None  # the old access token ends with the rotation
    assert store.check_access(new.access) == (account, keys.device_id)


def test_a_reused_refresh_token_ends_the_whole_family(store, clock):
    account, keys, tokens = sign_up(store, clock)
    new = refresh(store, keys, tokens)
    clock.tick(st.REFRESH_GRACE + 1)
    with pytest.raises(st.AccountError):
        refresh(store, keys, tokens)
    assert store.check_access(new.access) is None
    with pytest.raises(st.AccountError):
        refresh(store, keys, new)
    assert store.sign_ins(account)[0].method == "refresh-reuse"


def test_a_refresh_whose_answer_got_lost_can_be_asked_again(store, clock):
    account, keys, tokens = sign_up(store, clock)
    lost = refresh(store, keys, tokens)
    clock.tick(5)
    new = refresh(store, keys, tokens)
    assert store.check_access(new.access) == (account, keys.device_id)
    assert store.check_access(lost.access) is None  # the pair nobody received is over
    with pytest.raises(st.AccountError):
        refresh(store, keys, lost)


def test_a_sign_in_ends_after_a_year_however_often_it_is_refreshed(store, clock):
    _, keys, tokens = sign_up(store, clock)
    start = clock.now
    while clock.now - start < st.REFRESH_MOST - st.REFRESH_TTL:
        clock.tick(st.REFRESH_TTL - 3600)
        tokens = refresh(store, keys, tokens)
    assert tokens.refresh_expires <= start + st.REFRESH_MOST
    clock.tick(st.REFRESH_TTL)
    with pytest.raises(st.AccountError):
        refresh(store, keys, tokens)


def test_tokens_expire(store, clock):
    _, keys, tokens = sign_up(store, clock)
    clock.tick(st.ACCESS_TTL)
    assert store.check_access(tokens.access) is None
    tokens = refresh(store, keys, tokens)
    clock.tick(st.REFRESH_TTL)
    with pytest.raises(st.AccountError):
        refresh(store, keys, tokens)


def entry(store, account, signer, action, device="", keys=None, kind="", by=None):
    state = dl.replay(account, store.device_log(account))
    return dl.sign(state, signer, by or signer.device_id, action, device, keys, kind)


def approve(store, account, approver, new, code, kind="desktop"):
    record = entry(store, account, approver, "add", new.device_id, new.public, kind)
    return store.approve(account, approver.device_id, new.device_id, code, record)


def test_an_approved_device_approves_a_new_one_with_the_code(store, clock):
    account, phone, _ = sign_up(store, clock)
    laptop = crypto.DeviceKeys.generate()
    sign_in(store, clock, laptop)
    shown = store.request_approval(account, laptop.device_id)
    assert len(shown) == st.APPROVAL_LENGTH
    typed = "-".join([shown[:4], shown[4:]]).lower()
    device = approve(store, account, phone, laptop, typed)
    assert device.state == "approved" and device.approved_by == phone.device_id
    with pytest.raises(st.AccountError):  # the code is used up
        approve(store, account, phone, laptop, shown)


def test_approval_needs_the_right_code_signature_and_approver(store, clock):
    account, phone, _ = sign_up(store, clock)
    laptop, other = crypto.DeviceKeys.generate(), crypto.DeviceKeys.generate()
    sign_in(store, clock, laptop)
    sign_in(store, clock, other)
    shown = store.request_approval(account, laptop.device_id)
    with pytest.raises(st.AccountError, match="wrong"):
        approve(store, account, phone, laptop, "AAAAAAAA")
    with pytest.raises(st.AccountError, match="signature"):  # an entry for other keys
        store.approve(account, phone.device_id, laptop.device_id, shown,
                      entry(store, account, phone, "add", other.device_id, other.public, "desktop"))
    with pytest.raises(st.AccountError, match="signature"):  # the right keys, the wrong kind
        store.approve(account, phone.device_id, laptop.device_id, shown,
                      entry(store, account, phone, "add", laptop.device_id, laptop.public, "pc"))
    with pytest.raises(st.AccountError, match="signature"):  # no entry at all
        store.approve(account, phone.device_id, laptop.device_id, shown, None)
    with pytest.raises(st.AccountError, match="isn't possible"):  # a pending device can't approve
        approve(store, account, other, laptop, shown)
    assert approve(store, account, phone, laptop, shown).state == "approved"


def test_the_code_runs_out_after_five_minutes_or_five_tries(store, clock):
    account, phone, _ = sign_up(store, clock)
    laptop = crypto.DeviceKeys.generate()
    sign_in(store, clock, laptop)
    shown = store.request_approval(account, laptop.device_id)
    clock.tick(st.APPROVAL_TTL)
    with pytest.raises(st.AccountError, match="ran out"):
        approve(store, account, phone, laptop, shown)
    shown = store.request_approval(account, laptop.device_id)
    for _ in range(st.APPROVAL_TRIES):
        with pytest.raises(st.AccountError, match="wrong"):
            approve(store, account, phone, laptop, "AAAAAAAA")
    with pytest.raises(st.AccountError, match="ran out"):
        approve(store, account, phone, laptop, shown)


def test_only_a_pending_device_asks_for_a_code(store, clock):
    account, phone, _ = sign_up(store, clock)
    with pytest.raises(st.AccountError):
        store.request_approval(account, phone.device_id)


def test_a_revoked_device_loses_its_tokens_and_cant_come_back(store, clock):
    account, phone, _ = sign_up(store, clock)
    laptop = crypto.DeviceKeys.generate()
    _, _, tokens = sign_in(store, clock, laptop)
    store.revoke(account, phone.device_id, laptop.device_id)
    assert store.check_access(tokens.access) is None
    with pytest.raises(st.AccountError):
        refresh(store, laptop, tokens)
    with pytest.raises(st.SignInError, match="keys"):
        sign_in(store, clock, laptop)
    assert store.device(account, laptop.device_id).state == "revoked"
    with pytest.raises(st.AccountError):  # a revoked or pending device can't remove others
        store.revoke(account, laptop.device_id, phone.device_id)


def test_devices_of_another_account_are_out_of_reach(store, clock):
    account, phone, _ = sign_up(store, clock)
    other, stranger, _ = sign_up(store, clock, name="other")
    assert store.device(account, stranger.device_id) is None
    with pytest.raises(st.AccountError):
        store.revoke(other, stranger.device_id, phone.device_id)
    with pytest.raises(st.SignInError, match="keys"):  # one account's device key can't sign in to another
        sign_in(store, clock, stranger)


def test_sign_out_ends_the_device_tokens(store, clock):
    _, keys, tokens = sign_up(store, clock)
    store.sign_out(keys.device_id)
    assert store.check_access(tokens.access) is None
    with pytest.raises(st.AccountError):
        refresh(store, keys, tokens)


def test_the_approval_code_reads_like_people_type_it():
    assert st.normalize_code("ab0c-1d2e f") == "ABOCID2EF"


def test_reads_from_other_threads_wait_for_a_write_to_finish(tmp_path):
    """The server answers each request on its own thread over one database connection (#1050 step 6)."""
    import threading

    s = st.AccountStore(tmp_path / "a.sqlite3", b"k" * 32)
    errors: list[Exception] = []

    def read():
        try:
            for _ in range(300):
                s.account_id("nobody")
                s.devices("acc_none")
        except Exception as e:  # noqa: BLE001 - collected for the assert below
            errors.append(e)

    threads = [threading.Thread(target=read) for _ in range(4)]
    for t in threads:
        t.start()
    for _ in range(300):
        with s._tx() as db:
            db.execute("SELECT 1").fetchone()
    for t in threads:
        t.join()
    s.close()
    assert errors == []


def test_a_browser_stops_a_request_to_start_over(store, clock):
    account, _, _ = sign_up(store, clock)
    laptop = crypto.DeviceKeys.generate()
    sign_in(store, clock, laptop)
    with pytest.raises(st.AccountError):
        store.stop_resets(account, "web:1")  # nothing was asked
    store.ask_reset(account, laptop.device_id)
    store.stop_resets(account, "web:1")
    assert store.reset_asked(account) is None
    store.ask_reset(account, laptop.device_id)
    clock.now += st.RESET_WAIT + 60
    with store._tx() as db:  # the devices weren't used for the whole wait
        db.execute("UPDATE devices SET last_seen = 0")
    store.begin_start_over(account, laptop.device_id)
    with pytest.raises(st.AccountError):
        store.stop_resets(account, "web:1")  # begun: too late


def test_starting_over_leaves_no_history_and_no_reports_to_read(store, clock):
    account, _, _ = sign_up(store, clock)
    laptop = crypto.DeviceKeys.generate()
    sign_in(store, clock, laptop)
    store.add_report(account, "wrong", "a note", "an answer")
    store.ask_reset(account, laptop.device_id)
    clock.now += st.RESET_WAIT + 60
    with store._tx() as db:
        db.execute("UPDATE devices SET last_seen = 0")
    store.begin_start_over(account, laptop.device_id)
    store.start_over(account, laptop.device_id)
    assert {s.device for s in store.sign_ins(account)} == {laptop.device_id}
    assert store.reports() == []
