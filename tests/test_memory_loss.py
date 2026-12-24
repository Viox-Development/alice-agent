"""Nothing that happens on one device may empty the memory of the others: the night care (alice/kasa_care.py) and the
sync (alice/sync/memory.py) when notes are on their way, a folder is lost, or a great many notes are deleted at once."""

from __future__ import annotations

import json
import os
import shutil
import time

import pytest

from alice import kasa, kasa_care
from alice.sync import items
from alice.sync import memory as mem

A, B = "pc:aaaaaaaaaaaa", "pc:bbbbbbbbbbbb"


class World:
    """An account's vault, and its sides with a clock that a test can move."""

    def __init__(self, tmp_path):
        self.root, self.io, self.sides, self.now = tmp_path, items.MemoryIO("cloud"), {}, time.time()

    def side(self, name, folder=None, **kw):
        home = self.root / name.replace(":", "-")
        self.sides[name] = (folder or home / "kasa", home / "sync", kw)
        return self.sides[name][0]

    def run(self, name):
        folder, home, kw = self.sides[name]  # a new object each time, as the server and the browser's ALICE do it
        self.now += 1
        return mem.MemorySync(folder, home, name, clock=lambda: self.now, private=name == "cloud", **kw).run(self.io, scope="acc")

    def turns(self, *names, n=3):
        for _ in range(n):
            for name in names or list(self.sides):
                self.run(name)

    def answer(self, name, keep):
        home = self.sides[name][1]
        asked = mem.ask(home)
        assert asked and mem.answer(home, asked["id"], keep)

    def notes(self, name):
        folder = self.sides[name][0]
        return {p.relative_to(folder).as_posix() for p in folder.rglob("*.md")}


def fill(folder, n, at=None, start=0):
    for i in range(start, start + n):
        p = folder / f"people/{i:03}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"note {i}", encoding="utf-8")
        if at:
            os.utime(p, (at, at))


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """The browser's ALICE: her vault, with an engine that needs no program."""
    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "web"))
    monkeypatch.setattr(kasa, "enabled", lambda cfg=None: True)
    monkeypatch.setattr(kasa, "cli", lambda *a, **k: (0, "{}"))
    monkeypatch.setattr(kasa_care, "findings", lambda: {"orphans": ["x"]})
    kasa.vault_dir().mkdir(parents=True)
    return kasa.vault_dir()


# --------------------------------------------------------------------------------------------------- the night care
@pytest.mark.parametrize("at_once", [1, 9, 40, 263])
def test_notes_that_come_in_during_the_care_stay(world, vault, at_once):
    """The first copy of a full memory arrives while the care of an empty one is at work, in pieces of any size."""
    fill(world.side(A), 263, at=time.time() - 9000)
    world.side("cloud")
    world.side("web", vault, max_pass_download=at_once * 9)
    world.turns(A, "cloud")
    rounds = 263 // at_once + 3

    def works(prompt, memory):
        for _ in range(rounds):
            world.run("web")
        return "{}"

    rec = kasa_care.run(None, agent=works, force=True)
    assert rec["changes"] == [] and len(world.notes("web")) == 263
    world.turns()
    assert all(len(world.notes(s)) == 263 for s in world.sides)


def test_what_others_write_during_the_care_is_theirs(vault):
    fill(vault, 30)

    def works(prompt, memory):
        fill(vault, 3, start=900)  # a chat, the person, another device
        (vault / "people/001.md").write_text("changed by hand", encoding="utf-8")
        for i in range(10, 25):
            (vault / f"people/{i:03}.md").unlink()
        return "{}"

    rec = kasa_care.run(None, agent=works, force=True)
    now = {p.name for p in vault.rglob("*.md")}
    assert rec["changes"] == [] and {"900.md", "901.md", "902.md"} <= now and "012.md" not in now
    assert (vault / "people/001.md").read_text() == "changed by hand"
    kasa_care.undo(rec["id"])
    assert {p.name for p in vault.rglob("*.md")} == now


def test_undoing_a_run_of_an_earlier_version_takes_nobodys_note(vault):
    fill(vault, 2)
    sha = kasa_care._sha(vault / "people/001.md")
    snap = kasa_care.snapshot("20261223-030000")
    kasa_care._save([{"id": snap.name, "at": time.time(), "changes": [
        {"path": "people/001.md", "kind": "created", "before": None, "after": sha}]}])
    assert kasa_care.undo(snap.name)["skipped"] == ["people/001.md"] and (vault / "people/001.md").exists()


def test_the_care_waits_until_the_memory_is_all_here(world, vault, tmp_path):
    now = time.time()
    (vault / ".beyin-version").write_text("1")
    assert not kasa_care.due(now) and kasa_care.due(now + 2 * 86400)  # a new vault, and one that nothing comes to
    fill(world.side(A), 30)
    world.side("web", vault, max_pass_download=9 * 20)
    shutil.rmtree(tmp_path / "web/sync", ignore_errors=True)
    world.turns(A, n=2)
    world.run("web")
    assert not kasa_care.due(world.now)  # the first look
    world.run("web")
    assert not kasa_care.due(world.now + 3600)  # some are still to come
    world.turns("web", n=2)
    assert not kasa_care.due(world.now + 60) and kasa_care.due(world.now + 3600)


# --------------------------------------------------------------------------------------------------------- the sync
@pytest.mark.parametrize("left", [0, 3, 130])
def test_a_side_that_lost_its_folder_takes_nothing_from_the_others(world, left):
    for s in (A, "cloud", "web", B):
        world.side(s)
    fill(world.sides[A][0], 263, at=time.time() - 9000)
    world.turns()
    for p in sorted(world.sides["web"][0].rglob("*.md"))[left:]:
        p.unlink()
    world.turns(n=4)
    assert all(len(world.notes(s)) == 263 for s in (A, "cloud", B)) and len(world.notes("web")) == left
    asked = mem.ask(world.sides["web"][1])
    assert len(asked["notes"]) == 263 - left and mem.ask(world.sides[A][1]) is None
    assert not mem.answer(world.sides["web"][1], "another", True)
    world.answer("web", keep=True)
    world.turns()
    assert all(len(world.notes(s)) == 263 for s in world.sides) and mem.ask(world.sides["web"][1]) is None


def test_a_person_can_delete_very_many(world):
    for s in (A, "cloud", "web", B):
        world.side(s)
    fill(world.sides[A][0], 100)
    world.turns()
    shutil.rmtree(world.sides[A][0] / "people")
    world.turns()
    assert len(world.notes("cloud")) == 100
    world.answer(A, keep=False)
    world.turns()  # said once, and no other side asks again
    assert all(not world.notes(s) and mem.ask(world.sides[s][1]) is None for s in world.sides)
    assert len(list((world.sides[B][1] / "memory-trash").rglob("*.md"))) == 100


def test_an_empty_side_that_begins_again_is_no_deletion(world):
    for s in (A, "cloud", "web"):
        world.side(s)
    fill(world.sides[A][0], 12)
    world.turns()
    folder, home, _kw = world.sides["web"]
    shutil.rmtree(folder)
    shutil.rmtree(home)
    world.side("web", max_pass_download=7)  # and it gets them back one by one
    world.turns(n=20)
    assert all(len(world.notes(s)) == 12 for s in world.sides)


def test_a_folder_that_isnt_there_or_cant_be_read_is_no_deletion(world, monkeypatch):
    for s in (A, B):
        world.side(s)
    fill(world.sides[A][0], 4)
    world.turns()
    folder = world.sides[A][0]
    folder.rename(folder.with_name("moved"))
    world.turns()
    assert len(world.notes(B)) == 4 and mem.ask(world.sides[A][1]) is None
    folder.with_name("moved").rename(folder)
    walk = os.walk

    def broken(top, onerror=None, **kw):
        for here, dirs, names in walk(top, **kw):
            if here.endswith("people"):
                onerror(PermissionError(13, "no", here))
                continue
            yield here, dirs, names

    monkeypatch.setattr(mem.os, "walk", broken)
    world.run(A)
    monkeypatch.undo()
    world.run(B)
    assert len(world.notes(B)) == 4


def old_version_deletes(world, side, rels):
    """What a side on an earlier version does with a lost folder: it tells the others at once."""
    folder, home, _ = world.sides[side]
    state = json.loads((home / "memory.json").read_text())
    value = {"v": 1, "side": side, "updated": world.now, "hist": {},
             "files": {k: v for k, v in state["own"].items() if k not in rels},
             "gone": {k: [state["own"][k][0], world.now] for k in rels}}
    items.write_json(world.io, mem.MANIFEST + side, value, world.io.list())


def test_many_deletions_from_another_side_wait_here(world):
    for s in (A, "cloud", "web"):
        world.side(s)
    fill(world.sides[A][0], 60, at=time.time() - 9000)
    world.turns()
    rels = sorted(world.notes("web"))[:50]
    old_version_deletes(world, "web", rels)
    world.turns(A, "cloud")
    assert len(world.notes(A)) == len(world.notes("cloud")) == 60 and mem.ask(world.sides[A][1])["notes"] == rels
    world.answer(A, keep=True)
    world.turns(A, "cloud")
    world.now += 30 * 86400  # not later either, on the server or here
    world.turns(A, "cloud")
    assert len(world.notes(A)) == len(world.notes("cloud")) == 60 and mem.ask(world.sides[A][1]) is None


def test_the_server_lets_them_through_after_a_week(world):
    for s in ("web", "cloud"):
        world.side(s)
    fill(world.sides["web"][0], 60, at=time.time() - 9000)
    world.turns()
    old_version_deletes(world, "web", sorted(world.notes("web"))[:50])
    world.turns("cloud")
    world.now += 6 * 86400
    world.turns("cloud")
    assert len(world.notes("cloud")) == 60
    world.now += 2 * 86400
    world.turns("cloud")
    assert len(world.notes("cloud")) == 10


def test_a_few_deletions_and_a_large_move_need_no_answer(world):
    for s in (A, "cloud"):
        world.side(s)
    fill(world.sides[A][0], 60)
    world.turns()
    folder = world.sides[A][0]
    (folder / "people").rename(folder / "friends")
    (folder / "friends/001.md").unlink()
    world.turns()
    assert world.notes("cloud") == world.notes(A) and len(world.notes("cloud")) == 59
    for i in range(2, 40):  # but not one after the other either
        (folder / f"friends/{i:03}.md").unlink()
        world.turns(n=1)
    assert len(world.notes("cloud")) >= 59 - mem.STOP - 1 and mem.ask(world.sides[A][1])


def test_notes_put_back_from_a_copy_stay_everywhere(world, tmp_path):
    """After a loss that every side took over: a side that slept, and lists its deletions still, takes them back too."""
    for s in (A, "cloud", "web"):
        world.side(s)
    folder = world.sides[A][0]
    fill(folder, 15, at=time.time() - 9000)
    world.turns()
    shutil.copytree(folder, tmp_path / "copy")
    for i in range(15):
        (world.sides["web"][0] / f"people/{i:03}.md").unlink()
        world.run("web")  # it goes to sleep without seeing what the others make of it
    world.answer("web", keep=False)
    world.run("web")
    world.turns(A, "cloud")
    assert not world.notes(A) and not world.notes("cloud")
    world.now += 500
    for p in (tmp_path / "copy").rglob("*.md"):
        to = folder / p.relative_to(tmp_path / "copy")
        to.parent.mkdir(exist_ok=True)
        shutil.copyfile(p, to)
        os.utime(to, (world.now, world.now))
    world.turns(A, "cloud")
    assert len(world.notes(A)) == len(world.notes("cloud")) == 15
    world.turns()
    assert all(len(world.notes(s)) == 15 for s in world.sides)


# --------------------------------------------------------------------------------------------- alice memory restore
def test_restore_puts_back_what_is_missing_and_overwrites_nothing(vault, tmp_path, monkeypatch, capsys):
    from alice import kasa_restore

    monkeypatch.setattr(kasa, "ensure", lambda: True)
    begun = b"an engine's own empty note"
    monkeypatch.setattr(mem, "STARTING", frozenset({mem._sha(begun)}))
    copy = tmp_path / "copy"
    fill(copy, 5, at=time.time() - 9000)
    (copy / "Core.md").write_bytes(b"call her Ada")
    (copy / ".claude").mkdir()
    (copy / ".claude/x.md").write_text("engine")
    fill(vault, 1)
    (vault / "Core.md").write_bytes(begun)
    (vault / "people/001.md").write_text("written since")
    (vault / "new.md").write_text("new")
    before = {p: p.read_bytes() for p in vault.rglob("*.md")}
    assert kasa_restore.memory_cmd(["restore", str(copy)]) == 0
    assert "3  " in capsys.readouterr().out and {p: p.read_bytes() for p in vault.rglob("*.md")} == before
    assert kasa_restore.memory_cmd(["restore", str(copy), "--apply"]) == 0
    now = {p.relative_to(vault).as_posix(): p.read_text() for p in vault.rglob("*.md")}
    beside = [k for k in now if ".conflict-copy-" in k]
    assert len(beside) == 1 and now[beside[0]] == "note 1" and now["people/001.md"] == "written since" and now["new.md"] == "new"
    assert now["Core.md"] == "call her Ada" and {f"people/{i:03}.md" for i in range(5)} <= set(now) and len(now) == 8
    assert (vault / "people/004.md").stat().st_mtime > time.time() - 60
    kept = next((tmp_path / "web/backups").glob("before-restore-*"))
    assert (kept / "memory/Core.md").read_bytes() == begun and len(list((kept / "folder").rglob("*.md"))) == 6
    assert kasa_restore.plan(copy)["back"] == []


def test_restore_stops_before_it_writes(vault, tmp_path, monkeypatch):
    from alice import kasa_restore

    monkeypatch.setattr(kasa, "ensure", lambda: True)
    copy = tmp_path / "copy"
    fill(copy, 5)
    for bad in (tmp_path / "none", vault, vault.parent, tmp_path / "web/kasa/people"):
        assert kasa_restore.memory_cmd(["restore", str(bad), "--apply"]) == 1
    (tmp_path / "empty").mkdir()
    assert kasa_restore.memory_cmd(["restore", str(tmp_path / "empty")]) == 1 and kasa_restore.memory_cmd(["restore"]) == 2

    def full(*a):
        raise OSError(28, "no space left")

    with monkeypatch.context() as m:
        m.setattr(kasa_restore.shutil, "copyfile", full)
        assert kasa_restore.memory_cmd(["restore", str(copy), "--apply"]) == 1
    home = tmp_path / "web/sync"
    home.mkdir()
    (home / "memory.json").write_text(json.dumps({"stopped": {"id": "x", "out": {"a.md": ["0" * 64, 1, 1.0]}}}))
    assert kasa_restore.memory_cmd(["restore", str(copy), "--apply"]) == 1
    assert not list(vault.rglob("*.md"))


def test_the_computer_says_once_that_it_asks(world):
    from alice.sync import pc as pcsync

    for s in (A, "cloud"):
        world.side(s)
    fill(world.sides[A][0], 40)
    world.turns()
    shutil.rmtree(world.sides[A][0] / "people")
    folder, home, _kw = world.sides[A]
    told = []
    client = type("Client", (), {"account": "acc", "keys": None})()
    job = pcsync.PcSync(client=lambda: client, clock=lambda: world.now, running=lambda: [], asks=told.append,
                        memory=lambda: mem.MemorySync(folder, home, A, clock=lambda: world.now), logins=lambda: None,
                        upload=lambda c: True, choices=lambda c: {"memory": True, "new_logins": "devices"})
    job.chats = type("Chats", (), {"tick": lambda *a: None})()
    with pytest.MonkeyPatch.context() as m:
        m.setattr(pcsync, "_io", lambda c, name: world.io)
        m.setattr(pcsync, "account_pcs", lambda c: None)
        for _ in range(3):
            world.now += 61
            assert job.run_once()["memory"]["stopped"]
    assert told == [40]


def test_a_side_that_got_a_note_late_doesnt_bring_it_back(world):
    for s in (A, "cloud", "web"):
        world.side(s)
    fill(world.sides[A][0], 8, at=time.time() - 9000)
    world.turns(A, "cloud")
    (world.sides[A][0] / "people/003.md").unlink()
    world.turns("web", n=2)  # takes all eight, and lists them after the note was deleted on the computer
    world.turns()
    assert all(len(world.notes(s)) == 7 for s in world.sides)


def test_a_side_that_begins_again_gets_what_only_its_last_list_named(world):
    world.side(A)
    fill(world.sides[A][0], 8)
    world.turns()
    folder, home, _kw = world.sides[A]
    shutil.rmtree(folder)
    shutil.rmtree(home)
    world.turns()
    assert len(world.notes(A)) == 8
