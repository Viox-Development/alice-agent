"""The account's two encrypted vaults (#1054 step 3): keys per device, items, rotation and the recovery key."""

from __future__ import annotations

import sqlite3

import pytest

from alice.account import crypto
from alice.account import devicelog as dl
from alice.account import passwords as pw
from alice.account import store as st
from alice.account import vault as vt

SECRET = b"s" * 32
TOTP = b"t" * 20
PASSWORD = "correct horse battery"
ACCOUNT = "acc_test"


@pytest.fixture(autouse=True)
def fast_argon(monkeypatch):
    monkeypatch.setattr(pw, "MEMORY_KIB", 64)
    monkeypatch.setattr(pw, "ITERATIONS", 1)
    monkeypatch.setattr(pw, "LANES", 1)


# The part every device runs -----------------------------------------------------------------------------------

def test_an_item_opens_only_with_its_key_account_and_name():
    key = vt.new_key("devices")
    data = vt.seal_item(key, ACCOUNT, "openai", b"sk-secret")
    assert b"sk-secret" not in data
    assert vt.open_item(key, ACCOUNT, "openai", data) == b"sk-secret"
    for account, name, k in ((ACCOUNT, "claude", key), ("acc_other", "openai", key),
                             (ACCOUNT, "openai", vt.new_key("devices"))):
        with pytest.raises(vt.VaultError):
            vt.open_item(k, account, name, data)
    with pytest.raises(vt.VaultError):  # the same key bytes as the other vault don't open it either
        vt.open_item(vt.VaultKey("cloud", 1, key.key), ACCOUNT, "openai", data)


def test_a_key_is_wrapped_for_one_device_and_generation():
    phone, laptop = crypto.DeviceKeys.generate(), crypto.DeviceKeys.generate()
    key = vt.new_key("devices")
    wrapped = vt.wrap_for(key, ACCOUNT, phone.public, "phone")
    assert vt.unwrap(phone, ACCOUNT, "devices", 1, wrapped).key == key.key
    for keys, account, name, generation in ((laptop, ACCOUNT, "devices", 1), (phone, "acc_other", "devices", 1),
                                           (phone, ACCOUNT, "cloud", 1), (phone, ACCOUNT, "devices", 2)):
        with pytest.raises(vt.VaultError):
            vt.unwrap(keys, account, name, generation, wrapped)


def test_the_server_never_gets_the_devices_vault():
    server = crypto.DeviceKeys.generate()
    assert vt.may_hold("cloud", "server") and not vt.may_hold("devices", "server")
    with pytest.raises(vt.VaultError):
        vt.wrap_for(vt.new_key("devices"), ACCOUNT, server.public, "server")
    vt.wrap_for(vt.new_key("cloud"), ACCOUNT, server.public, "server")


def test_rotation_reseals_every_item_under_the_next_generation():
    old = vt.new_key("cloud")
    items = {n: vt.seal_item(old, ACCOUNT, n, n.encode()) for n in ("a", "b")}
    new = vt.next_key(old)
    resealed = vt.reseal(old, new, ACCOUNT, items)
    assert {vt.item_generation(d) for d in resealed.values()} == {2}
    assert vt.open_item(new, ACCOUNT, "a", resealed["a"]) == b"a"
    with pytest.raises(vt.VaultError):
        vt.open_item(old, ACCOUNT, "a", resealed["a"])
    with pytest.raises(vt.VaultError):
        vt.reseal(old, vt.next_key(new), ACCOUNT, items)


def test_the_recovery_key_opens_the_vault_key():
    recovery = crypto.new_key()
    key = vt.new_key("devices")
    wrapped = vt.recovery_wrap(key, ACCOUNT, recovery)
    assert vt.recovery_unwrap(recovery, ACCOUNT, "devices", 1, wrapped).key == key.key
    with pytest.raises(vt.VaultError):
        vt.recovery_unwrap(crypto.new_key(), ACCOUNT, "devices", 1, wrapped)
    assert vt.recovery_verifier(recovery) != recovery and len(vt.recovery_verifier(recovery)) == 32


def test_a_vault_key_never_prints_its_bytes():
    key = vt.new_key("cloud")
    assert key.key.hex() not in repr(key) and str(key.key) not in repr(key)


# What the server keeps --------------------------------------------------------------------------------------------

class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


class World:
    """An account with an approved phone, a server key pair and both vaults made by the phone."""

    def __init__(self, tmp_path):
        self.clock = Clock()
        self.store = st.AccountStore(tmp_path / "accounts.sqlite3", SECRET, clock=self.clock)
        self.server = crypto.DeviceKeys.generate()
        self.phone = crypto.DeviceKeys.generate()
        code = pw.totp_at(TOTP, int(self.clock.now // pw.TOTP_STEP))
        self.account, _ = self.store.create_account("hayat", PASSWORD, TOTP, code, self.phone.public, "Phone",
                                                    "phone", "a")
        self.store.start_log(self.account, self.phone.device_id, dl.root(self.account, self.phone, "phone"))
        self.recovery = crypto.new_key()
        self.keys = {n: vt.new_key(n) for n in vt.VAULTS}
        wrapped = {"devices": {self.phone.device_id: self.wrap("devices", self.phone, "phone")},
                   "cloud": {self.phone.device_id: self.wrap("cloud", self.phone, "phone"),
                             st.SERVER: self.wrap("cloud", self.server, "server")}}
        self.store.create_vaults(self.account, self.phone.device_id, wrapped,
                                 {n: vt.recovery_wrap(k, self.account, self.recovery) for n, k in self.keys.items()},
                                 vt.recovery_verifier(self.recovery), self.recovery_entry(self.recovery))

    def entry(self, signer, action, device="", keys=None, kind="", by=None):
        state = dl.replay(self.account, self.store.device_log(self.account))
        return dl.sign(state, signer, by or signer.device_id, action, device, keys, kind)

    def recovery_entry(self, recovery):
        return self.entry(self.phone, "recovery", keys=crypto.recovery_signer(recovery).public)

    def recovered(self, keys, recovery, kind="desktop"):
        return self.entry(crypto.recovery_signer(recovery), "add", keys.device_id, keys.public, kind, by=dl.RECOVERY)

    def wrap(self, name, keys, kind, key=None):
        return vt.wrap_for(key or self.keys[name], self.account, keys.public, kind)

    def new_device(self, kind="desktop"):
        keys = crypto.DeviceKeys.generate()
        self.clock.now += pw.TOTP_STEP
        code = pw.totp_at(TOTP, int(self.clock.now // pw.TOTP_STEP))
        self.store.sign_in("hayat", PASSWORD, code, keys.public, "Laptop", kind, "a")
        return keys

    def approve(self, keys):
        shown = self.store.request_approval(self.account, keys.device_id)
        self.store.approve(self.account, self.phone.device_id, keys.device_id, shown,
                           self.entry(self.phone, "add", keys.device_id, keys.public, "desktop"))
        self.store.add_vault_keys(self.account, self.phone.device_id, keys.device_id,
                                  {n: self.wrap(n, keys, "desktop") for n in vt.VAULTS})

    def open(self, keys, name, item):
        generation, wrapped = self.store.vault_keys(self.account, keys.device_id)[name]
        key = vt.unwrap(keys, self.account, name, generation, wrapped)
        return vt.open_item(key, self.account, item, self.store.items(self.account, name)[item])


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.store.close()


def test_items_written_by_one_device_open_on_another_after_approval(world):
    world.store.put_item(world.account, world.phone.device_id, "devices", "openai",
                         vt.seal_item(world.keys["devices"], world.account, "openai", b"sk-1"))
    laptop = world.new_device()
    assert world.store.vault_keys(world.account, laptop.device_id) == {}  # pending: nothing yet
    world.approve(laptop)
    opened = world.open(laptop, "devices", "openai")
    assert opened == b"sk-1"


def test_the_server_holds_only_the_cloud_vault(world):
    held = world.store.vault_keys(world.account, st.SERVER)
    assert set(held) == {"cloud"}
    generation, wrapped = held["cloud"]
    assert vt.unwrap(world.server, world.account, "cloud", generation, wrapped).key == world.keys["cloud"].key
    with pytest.raises(st.AccountError):
        world.store.put_item(world.account, st.SERVER, "devices", "x",
                             vt.seal_item(world.keys["devices"], world.account, "x", b"x"))
    world.store.put_item(world.account, st.SERVER, "cloud", "claude",
                         vt.seal_item(world.keys["cloud"], world.account, "claude", b"refreshed"))
    opened = world.open(world.phone, "cloud", "claude")
    assert opened == b"refreshed"


def test_the_vaults_need_exactly_their_holders(tmp_path):
    w = World.__new__(World)
    w.clock = Clock()
    w.store = st.AccountStore(tmp_path / "a.sqlite3", SECRET, clock=w.clock)
    w.server, w.phone = crypto.DeviceKeys.generate(), crypto.DeviceKeys.generate()
    code = pw.totp_at(TOTP, int(w.clock.now // pw.TOTP_STEP))
    w.account, _ = w.store.create_account("hayat", PASSWORD, TOTP, code, w.phone.public, "Phone", "phone", "a")
    w.store.start_log(w.account, w.phone.device_id, dl.root(w.account, w.phone, "phone"))
    w.keys = {n: vt.new_key(n) for n in vt.VAULTS}
    recovery = {n: b"r" for n in vt.VAULTS}
    record = w.recovery_entry(crypto.new_key())
    with pytest.raises(st.AccountError, match="cloud"):  # the server missing from the cloud vault
        w.store.create_vaults(w.account, w.phone.device_id, {
            "devices": {w.phone.device_id: w.wrap("devices", w.phone, "phone")},
            "cloud": {w.phone.device_id: w.wrap("cloud", w.phone, "phone")}}, recovery, bytes(32), record)
    with pytest.raises(st.AccountError, match="devices"):  # the server given the devices vault
        w.store.create_vaults(w.account, w.phone.device_id, {
            "devices": {w.phone.device_id: b"x", st.SERVER: b"x"},
            "cloud": {w.phone.device_id: b"x", st.SERVER: b"x"}}, recovery, bytes(32), record)
    assert w.store.vault_generations(w.account) == {}
    w.store.close()


def test_a_server_device_never_gets_the_devices_vault_key(world):
    box = world.new_device(kind="server")
    shown = world.store.request_approval(world.account, box.device_id)
    world.store.approve(world.account, world.phone.device_id, box.device_id, shown,
                        world.entry(world.phone, "add", box.device_id, box.public, "server"))
    with pytest.raises(st.AccountError):
        world.store.add_vault_keys(world.account, world.phone.device_id, box.device_id, {"devices": b"x"})


def test_removing_a_device_forces_a_rotation_it_cant_follow(world):
    world.store.put_item(world.account, world.phone.device_id, "devices", "openai",
                         vt.seal_item(world.keys["devices"], world.account, "openai", b"sk-1"))
    laptop = world.new_device()
    world.approve(laptop)
    world.store.revoke(world.account, world.phone.device_id, laptop.device_id,
                       world.entry(world.phone, "revoke", laptop.device_id))
    assert world.store.vault_generations(world.account)["devices"] == (1, True)
    with pytest.raises(st.AccountError, match="change first"):
        world.store.put_item(world.account, world.phone.device_id, "devices", "openai",
                             vt.seal_item(world.keys["devices"], world.account, "openai", b"sk-2"))
    new = vt.next_key(world.keys["devices"])
    items = vt.reseal(world.keys["devices"], new, world.account, world.store.items(world.account, "devices"))
    with pytest.raises(st.AccountError, match="exactly"):  # the removed laptop can't be among the holders
        world.store.rotate(world.account, world.phone.device_id, "devices", 2,
                           {world.phone.device_id: world.wrap("devices", world.phone, "phone", new),
                            laptop.device_id: world.wrap("devices", laptop, "desktop", new)},
                           items, vt.recovery_wrap(new, world.account, world.recovery))
    world.store.rotate(world.account, world.phone.device_id, "devices", 2,
                       {world.phone.device_id: world.wrap("devices", world.phone, "phone", new)},
                       items, vt.recovery_wrap(new, world.account, world.recovery))
    world.keys["devices"] = new
    assert world.store.vault_generations(world.account)["devices"] == (2, False)
    opened = world.open(world.phone, "devices", "openai")
    assert opened == b"sk-1"
    assert world.store.vault_keys(world.account, laptop.device_id) == {}
    with pytest.raises(st.AccountError, match="old key"):  # an item sealed with the old key is refused now
        world.store.put_item(world.account, world.phone.device_id, "devices", "x",
                             vt.seal_item(vt.VaultKey("devices", 1, new.key), world.account, "x", b"x"))


def test_a_rotation_must_reseal_every_item(world):
    for n in ("a", "b"):
        world.store.put_item(world.account, world.phone.device_id, "cloud", n,
                             vt.seal_item(world.keys["cloud"], world.account, n, b"v"))
    new = vt.next_key(world.keys["cloud"])
    items = vt.reseal(world.keys["cloud"], new, world.account, world.store.items(world.account, "cloud"))
    holders = {world.phone.device_id: world.wrap("cloud", world.phone, "phone", new),
               st.SERVER: world.wrap("cloud", world.server, "server", new)}
    recovery = vt.recovery_wrap(new, world.account, world.recovery)
    with pytest.raises(st.AccountError, match="Every item"):
        world.store.rotate(world.account, world.phone.device_id, "cloud", 2, holders, {"a": items["a"]}, recovery)
    with pytest.raises(st.AccountError, match="changed meanwhile"):
        world.store.rotate(world.account, world.phone.device_id, "cloud", 3, holders, items, recovery)
    world.store.rotate(world.account, st.SERVER, "cloud", 2, holders, items, recovery)  # the server may do this one
    assert world.store.vault_generations(world.account)["cloud"] == (2, False)


def test_the_recovery_key_approves_a_new_device_and_opens_the_vaults(world):
    world.store.put_item(world.account, world.phone.device_id, "devices", "openai",
                         vt.seal_item(world.keys["devices"], world.account, "openai", b"sk-1"))
    laptop = world.new_device()
    with pytest.raises(st.AccountError, match="wrong"):
        world.store.recovery_keys(world.account, laptop.device_id, vt.recovery_verifier(crypto.new_key()),
                                  world.recovered(laptop, world.recovery))
    with pytest.raises(st.AccountError, match="wrong"):  # the right verifier, but an entry not signed by the code
        world.store.recovery_keys(world.account, laptop.device_id, vt.recovery_verifier(world.recovery),
                                  world.entry(laptop, "add", laptop.device_id, laptop.public, "desktop",
                                              by=dl.RECOVERY))
    held = world.store.recovery_keys(world.account, laptop.device_id, vt.recovery_verifier(world.recovery),
                                     world.recovered(laptop, world.recovery))
    assert world.store.device(world.account, laptop.device_id).approved_by == "recovery"
    keys = {n: vt.recovery_unwrap(world.recovery, world.account, n, g, w) for n, (g, w) in held.items()}
    world.store.add_vault_keys(world.account, laptop.device_id, laptop.device_id,
                               {n: world.wrap(n, laptop, "desktop", k) for n, k in keys.items()})
    opened = world.open(laptop, "devices", "openai")
    assert opened == b"sk-1"


def test_wrong_recovery_keys_are_limited(world):
    laptop = world.new_device()
    for _ in range(st.APPROVAL_TRIES):
        with pytest.raises(st.AccountError, match="wrong"):
            world.store.recovery_keys(world.account, laptop.device_id, vt.recovery_verifier(crypto.new_key()))
    with pytest.raises(st.AccountError, match="tomorrow"):
        world.store.recovery_keys(world.account, laptop.device_id, vt.recovery_verifier(world.recovery),
                                  world.recovered(laptop, world.recovery))


def test_the_server_keeps_only_a_hash_of_the_recovery_verifier(world, tmp_path):
    db = sqlite3.connect(tmp_path / "accounts.sqlite3")
    stored = db.execute("SELECT verifier FROM recovery").fetchone()[0]
    db.close()
    assert stored != vt.recovery_verifier(world.recovery) and world.recovery not in stored


def test_a_new_recovery_key_replaces_the_old_one(world):
    fresh = crypto.new_key()
    world.store.replace_recovery(world.account, world.phone.device_id,
                                 {n: vt.recovery_wrap(k, world.account, fresh) for n, k in world.keys.items()},
                                 vt.recovery_verifier(fresh), world.recovery_entry(fresh))
    laptop = world.new_device()
    with pytest.raises(st.AccountError, match="wrong"):
        world.store.recovery_keys(world.account, laptop.device_id, vt.recovery_verifier(world.recovery),
                                  world.recovered(laptop, world.recovery))
    world.store.recovery_keys(world.account, laptop.device_id, vt.recovery_verifier(fresh),
                              world.recovered(laptop, fresh))


# Limits (#1278) -----------------------------------------------------------------------------------------------------

def put(world, name, item, value=b"x", by=None):
    world.store.put_item(world.account, by or world.phone.device_id, name, item,
                         vt.seal_item(world.keys[name], world.account, item, value))


def test_an_account_keeps_at_most_its_item_count_in_both_vaults_together(world):
    world.store.limits = st.VaultLimits(vault_max_items=2)
    put(world, "devices", "a")
    put(world, "cloud", "b", by=st.SERVER)
    with pytest.raises(st.QuotaError):
        put(world, "cloud", "c")
    assert set(world.store.items(world.account, "cloud")) == {"b"}  # the refused write left nothing
    put(world, "devices", "a", b"rewritten")  # a full account can still change what it has
    got = world.open(world.phone, "devices", "a")
    assert got == b"rewritten"
    world.store.delete_item(world.account, world.phone.device_id, "devices", "a")
    put(world, "cloud", "c")


def test_an_account_keeps_at_most_its_bytes_in_both_vaults_together(world):
    one = len(vt.seal_item(world.keys["cloud"], world.account, "a", b"x" * 100))
    world.store.limits = st.VaultLimits(vault_max_bytes=2 * one + 10)
    put(world, "devices", "a", b"x" * 100)
    put(world, "cloud", "b", b"x" * 100)
    with pytest.raises(st.QuotaError):
        put(world, "cloud", "b", b"x" * 200)  # a rewrite counts only what it adds
    with pytest.raises(st.QuotaError):
        put(world, "cloud", "c", b"x" * 100, by=st.SERVER)  # the server's own writes count for the account too
    put(world, "cloud", "b", b"x" * 105)
    got = world.open(world.phone, "cloud", "b")
    assert got == b"x" * 105


def test_one_account_full_doesnt_stop_another(world, tmp_path):
    world.store.limits = st.VaultLimits(vault_max_items=1)
    put(world, "devices", "a")
    with pytest.raises(st.QuotaError):
        put(world, "devices", "b")
    other = crypto.DeviceKeys.generate()
    world.clock.now += pw.TOTP_STEP
    code = pw.totp_at(TOTP, int(world.clock.now // pw.TOTP_STEP))
    account, _ = world.store.create_account("other", PASSWORD, TOTP, code, other.public, "Phone", "phone", "a")
    world.store.start_log(account, other.device_id, dl.root(account, other, "phone"))
    recovery = crypto.new_key()
    keys = {n: vt.new_key(n) for n in vt.VAULTS}
    world.store.create_vaults(
        account, other.device_id,
        {"devices": {other.device_id: vt.wrap_for(keys["devices"], account, other.public, "phone")},
         "cloud": {other.device_id: vt.wrap_for(keys["cloud"], account, other.public, "phone"),
                   st.SERVER: vt.wrap_for(keys["cloud"], account, world.server.public, "server")}},
        {n: vt.recovery_wrap(k, account, recovery) for n, k in keys.items()}, vt.recovery_verifier(recovery),
        dl.sign(dl.replay(account, world.store.device_log(account)), other, other.device_id, "recovery",
                keys=crypto.recovery_signer(recovery).public))
    world.store.put_item(account, other.device_id, "devices", "a", vt.seal_item(keys["devices"], account, "a", b"x"))


def test_limits_come_from_the_server_table_and_a_bad_value_keeps_the_default():
    default = st.VaultLimits()
    limits = st.VaultLimits.from_table({"vault_max_bytes": 1000, "vault_max_items": 0, "vault_writes_per_minute": True,
                                        "vault_write_bytes_per_hour": "lots", "workspace_disk": "3g"})
    assert limits.vault_max_bytes == 1000
    assert limits.vault_max_items == default.vault_max_items  # 0 never means "no limit"
    assert limits.vault_writes_per_minute == default.vault_writes_per_minute
    assert limits.vault_write_bytes_per_hour == default.vault_write_bytes_per_hour


def test_parts_whose_head_never_came_are_collected_once_they_are_old(world):
    put(world, "cloud", "memory/blob/a~1234.0")  # a write that broke off before its head
    put(world, "devices", "logins/x~ab.0")
    put(world, "devices", "logins/x~ab.1")
    put(world, "cloud", "chats~ff.0")  # a whole value with its head
    put(world, "cloud", "chats")
    put(world, "cloud", "plain")
    world.clock.now += st.ORPHAN_PART_AGE - 60
    put(world, "cloud", "memory/blob/b~99.0")  # a write still going on
    assert world.store.collect_orphan_parts() == 0  # nothing is old enough yet
    world.clock.now += 120
    assert world.store.collect_orphan_parts() == 3
    assert set(world.store.items(world.account, "cloud")) == {"chats~ff.0", "chats", "plain", "memory/blob/b~99.0"}
    assert world.store.items(world.account, "devices") == {}
    world.clock.now += st.ORPHAN_PART_AGE
    assert world.store.collect_orphan_parts() == 1
    assert set(world.store.items(world.account, "cloud")) == {"chats~ff.0", "chats", "plain"}


def test_the_recovery_key_lets_a_device_in_when_the_account_is_full_of_devices(world, monkeypatch):
    monkeypatch.setattr(st, "MAX_DEVICES", 1)  # the phone, which its owner no longer has
    laptop = world.new_device()
    world.store.recovery_keys(world.account, laptop.device_id, vt.recovery_verifier(world.recovery),
                              world.recovered(laptop, world.recovery))
    assert world.store.device(world.account, laptop.device_id).state == "approved"
