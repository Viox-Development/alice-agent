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
