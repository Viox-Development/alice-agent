"""Bringing an existing PC into an account (#1050 step 13, alice/sync/migration.py): nothing but the chat list goes up
before the user saw what would and said Upload; Stop takes it back; a PC that already synced keeps syncing."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

from alice.config import alice_home
from alice.sync import memory as mem
from alice.sync import migration
from alice.sync import pc as pcsync
from tests.test_account_panel import fast_argon, key_file, panel, server, sign_up  # noqa: F401 - the fixtures

ACCOUNT = "acc-1"


def test_the_yes_the_stop_and_another_account(tmp_path):
    home = tmp_path / "sync"
    assert migration.state(home, ACCOUNT) == "ask" and not migration.approved(home, ACCOUNT)
    assert not migration.approved(home, "")
    migration.start(home, ACCOUNT, now=10.0)
    assert migration.state(home, ACCOUNT) == "on" and migration.approved(home, ACCOUNT)
    if os.name == "posix":  # private, like the rest of the sync state (Windows has no mode bits for it)
        assert (home / "upload.json").stat().st_mode & 0o077 == 0
    assert migration.state(home, "acc-2") == "ask"  # signed in to another account: asked again
    migration.stop(home, ACCOUNT)
    assert migration.state(home, ACCOUNT) == "stopped" and not migration.approved(home, ACCOUNT)
    migration.start(home, ACCOUNT)
    assert migration.state(home, ACCOUNT) == "on"


def test_a_pc_that_already_synced_keeps_syncing(tmp_path):
    home = tmp_path / "sync"
    home.mkdir()
    state = {"v": 1, "side": "pc:a", "dry_run": 5.0, "scope": ACCOUNT, "own": {"a.md": ["x", 1, 1.0]}}
    (home / "memory.json").write_text(json.dumps(state), encoding="utf-8")
    assert migration.approved(home, ACCOUNT)
    assert not migration.approved(home, "acc-2")  # its memory synced with another account
    # only a dry run, nothing sent yet: still asks
    (home / "memory.json").write_text(json.dumps({**state, "own": None}), encoding="utf-8")
    assert not migration.approved(home, ACCOUNT)
    # a stop given on this account wins over the old sync
    (home / "memory.json").write_text(json.dumps(state), encoding="utf-8")
    migration.stop(home, ACCOUNT)
    assert not migration.approved(home, ACCOUNT)


def test_the_memory_and_the_sign_ins_wait_for_the_yes():
    calls = []

    class Memory:
        def run(self, *a, **k):
            calls.append("memory")
            return SimpleNamespace(as_dict=lambda: {})

    client = SimpleNamespace(keys=SimpleNamespace(device_id="d"), account=ACCOUNT, state="approved",
                             log_state=lambda: SimpleNamespace(approved={}))
    yes = {"v": False}
    job = pcsync.PcSync(client=lambda: client, clock=lambda: 1000.0, running=lambda: [],
                        memory=lambda: calls.append("memory sync") or Memory(),
                        logins=lambda: calls.append("logins") or None, upload=lambda c: yes["v"])
    job.chats = SimpleNamespace(tick=lambda io, device, name: True)
    out = job.run_once()
    assert out == {"signed_in": True, "chats": True, "memory": "waiting", "logins": "waiting"} and calls == []
    yes["v"] = True
    job.run_once()
    assert calls == ["memory sync", "memory", "logins"]


def test_the_account_page_shows_what_goes_up_then_uploads(server, tmp_path, monkeypatch):  # noqa: F811
    p = panel(server)
    assert p.action("upload", {})["ok"] is False  # not signed in
    sign_up(server, p)
    notes = tmp_path / "kasa"
    (notes / "people").mkdir(parents=True)
    (notes / "people" / "ada.md").write_text("Ada likes tea.\n", encoding="utf-8")
    (notes / "plan.md").write_text("Week plan\n", encoding="utf-8")
    (notes / "big.md").write_bytes(b"x" * (mem.MAX_FILE + 1))
    monkeypatch.setattr(pcsync, "memory_sync", lambda: mem.MemorySync(notes, alice_home() / "sync", "pc:0123456789ab"))
    asked = p.action("upload", {})
    assert asked == {"ok": True, "state": "ask"}
    shown = p.action("upload", {"preview": True})
    assert shown["ok"] and shown["state"] == "ask"
    memory = shown["preview"]["memory"]
    assert memory["on"] and memory["files"] == 2 and memory["new"] == 2
    assert memory["names"] == ["people/ada.md", "plan.md"] and memory["too_large"] == ["big.md"]
    assert shown["preview"]["logins"] == [] and shown["preview"]["keys"] == []
    assert "Ada likes tea" not in json.dumps(shown)  # names and sizes, never what the notes say
    on = p.action("upload_start", {})
    assert on == {"ok": True, "state": "on", "memory": True, "new_logins": "cloud"}
    assert pcsync.upload_ok(p.client())
    off = p.action("upload_stop", {})
    assert off == {"ok": True, "state": "stopped"} and not pcsync.upload_ok(p.client())


def test_the_preview_with_the_memory_off(server, monkeypatch):  # noqa: F811
    p = panel(server)
    sign_up(server, p)
    monkeypatch.setattr(pcsync, "memory_sync", lambda: None)
    shown = p.action("upload", {"preview": True})
    assert shown["ok"] and shown["preview"]["memory"] == {"on": False}


def test_the_preview_names_where_each_sign_in_and_key_goes():
    overview = {"logins": [{"name": "claude-a.json", "provider": "claude", "where": "local", "moving_to": "", "here": True},
                           {"name": "codex-b.json", "provider": "codex", "where": "devices", "moving_to": "", "here": True},
                           {"name": "other.json", "provider": "gemini", "where": "cloud", "moving_to": "", "here": False}],
                "env": [{"name": "GROQ_API_KEY", "marked": True, "in_cloud": False},
                        {"name": "OPENAI_API_KEY", "marked": False, "in_cloud": False}]}
    out = migration.preview(None, None, overview)
    assert out["logins"] == [{"name": "claude-a.json", "provider": "claude", "where": "cloud"},
                             {"name": "codex-b.json", "provider": "codex", "where": "devices"}]
    assert out["keys"] == ["GROQ_API_KEY"] and out["keys_left"] == ["OPENAI_API_KEY"]


# Taking the notes back out of the cloud -------------------------------------------------------------------------------
from alice.sync import items  # noqa: E402
from tests.test_account_client import add  # noqa: E402
from tests.test_account_client import sign_up as sign_up_client  # noqa: E402


def synced(server, tmp_path, name="pc"):  # noqa: F811
    """A PC and the server's copy (as alice/sync/server.py keeps it) after a few passes with the same two notes."""
    c, secret, _ = sign_up_client(server, tmp_path)
    side = "pc:" + c.keys.device_id[4:16]
    io = items.ClientIO(c, "cloud")
    pc = mem.MemorySync(tmp_path / name / "kasa", tmp_path / name / "sync", side)
    pc.folder.mkdir(parents=True)
    (pc.folder / "people").mkdir()
    (pc.folder / "people" / "ada.md").write_text("Ada likes tea.\n", encoding="utf-8")
    (pc.folder / "plan.md").write_text("Week plan\n", encoding="utf-8")
    home = tmp_path / "accounts" / c.account
    cloud = mem.MemorySync(home / "kasa", home / "sync", "cloud")
    for _ in range(3):
        pc.run(io, scope=c.account, signer=c.keys), cloud.run(io, scope=c.account)
    assert (home / "kasa" / "people" / "ada.md").exists() and migration.cloud_notes(io.list()) == 2
    return SimpleNamespace(client=c, secret=secret, side=side, io=io, pc=pc, home=home, cloud=cloud)


def test_the_notes_leave_the_cloud_and_stay_on_the_pc(server, tmp_path):  # noqa: F811
    s = synced(server, tmp_path)
    (s.home / "kasa" / "beyin.py").write_text("the server's own engine", encoding="utf-8")
    items.write(s.io, "login.keep", b"x")
    assert migration.forget_memory(s.client, s.pc.home, s.side) == []
    assert migration.cloud_notes(s.io.list()) == 0  # said at once, though the server deletes them with its next pass
    assert migration.clear_memory(s.io, s.home) >= 2
    assert list(s.io.list()) == ["login.keep"]
    kept = [p.name for p in (s.home / "kasa").rglob("*")]
    assert kept == ["beyin.py"] and not (s.home / "sync" / "memory-trash").exists()
    assert (s.pc.folder / "people" / "ada.md").exists()
    assert migration.clear_memory(s.io, s.home) == 0
    # the server's sync runs on, and the PC's notes come through a later yes unharmed
    account = s.client.account
    mem.MemorySync(s.home / "kasa", s.home / "sync", "cloud").run(s.io, scope=account)
    again = mem.MemorySync(s.pc.folder, s.pc.home, s.side)
    for _ in range(3):
        again.run(s.io, scope=account, signer=s.client.keys)
        mem.MemorySync(s.home / "kasa", s.home / "sync", "cloud").run(s.io, scope=account)
    assert (s.pc.folder / "plan.md").read_text(encoding="utf-8") == "Week plan\n"
    assert (s.home / "kasa" / "plan.md").read_text(encoding="utf-8") == "Week plan\n"


def test_a_clearing_that_was_cut_off_goes_on(server, tmp_path, monkeypatch):  # noqa: F811
    s = synced(server, tmp_path)
    migration.forget_memory(s.client, s.pc.home, s.side)
    real, calls = items.remove, []

    def cut(io, name, listing):
        calls.append(name)
        if len(calls) == 2:
            raise OSError("cut off")
        return real(io, name, listing)

    monkeypatch.setattr(items, "remove", cut)
    try:
        migration.clear_memory(s.io, s.home)
    except OSError:
        pass  # cut off in the middle, which is the point
    monkeypatch.setattr(items, "remove", real)
    assert migration.FORGET in s.io.list()
    migration.clear_memory(s.io, s.home)
    assert [n for n in s.io.list() if n.startswith("mem.")] == []


def test_the_notes_stay_while_another_pc_sends_its_own(server, tmp_path):  # noqa: F811
    s = synced(server, tmp_path)
    laptop = add(server, tmp_path, s.client, s.secret, "laptop", "pc")
    io = items.ClientIO(laptop, "cloud")
    second = mem.MemorySync(tmp_path / "laptop" / "kasa", tmp_path / "laptop" / "sync", "pc:" + laptop.keys.device_id[4:16])
    second.folder.mkdir(parents=True)
    (second.folder / "own.md").write_text("mine", encoding="utf-8")
    for _ in range(2):
        second.run(io, scope=laptop.account, signer=laptop.keys)
    others = migration.forget_memory(s.client, s.pc.home, s.side)
    assert others == [laptop.keys.device_id]
    listing = s.io.list()
    assert migration.FORGET not in listing and mem.MANIFEST + s.side not in listing and migration.cloud_notes(listing) > 0
    assert migration.clear_memory(s.io, s.home) == 0


def test_the_sync_gives_the_devices_their_keys_again_also_before_the_yes():
    calls, now = [], {"t": 1000.0}
    client = SimpleNamespace(keys=SimpleNamespace(device_id="d"), account=ACCOUNT, state="approved",
                             log_state=lambda: SimpleNamespace(approved={}), share_keys=lambda: calls.append("keys") or 2)
    job = pcsync.PcSync(client=lambda: client, clock=lambda: now["t"], running=lambda: [], memory=lambda: None,
                        logins=lambda: None, upload=lambda c: False)
    job.chats = SimpleNamespace(tick=lambda io, device, name: True)
    out = job.run_once()
    assert out["keys"] == 2 and out["memory"] == "waiting"
    assert "keys" not in job.run_once()  # not with every pass
    now["t"] += pcsync.MEMORY_EVERY
    client.share_keys = lambda: 1 / 0
    assert job.run_once()["keys"] == "error"  # the rest goes on


def test_a_yes_to_every_key_belongs_to_the_account_and_ends_with_a_stop(tmp_path):
    home = tmp_path / "sync"
    migration.start(home, ACCOUNT)
    assert not migration.all_keys(home, ACCOUNT)
    migration.start(home, ACCOUNT, every_key=True)
    assert migration.all_keys(home, ACCOUNT) and not migration.all_keys(home, "acc-2")
    migration.stop(home, ACCOUNT)
    assert not migration.all_keys(home, ACCOUNT)
    migration.start(home, ACCOUNT)  # a later yes to a list isn't one to every key
    assert not migration.all_keys(home, ACCOUNT)


def test_the_question_is_remembered_for_each_account_and_gives_nothing(tmp_path):
    home = tmp_path / "sync"
    assert not migration.asked(home, ACCOUNT)
    migration.set_asked(home, "")
    migration.set_asked(home, ACCOUNT)
    migration.set_asked(home, "acc-2")
    assert migration.asked(home, ACCOUNT) and migration.asked(home, "acc-2") and not migration.asked(home, "acc-3")
    assert migration.state(home, ACCOUNT) == "ask"
    (home / migration.ASKED).write_text("[1", encoding="utf-8")
    assert not migration.asked(home, ACCOUNT)
