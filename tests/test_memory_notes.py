"""Applying the model's note answer (apply_notes), the old one-sentence update interface (update) and resuming the
indexing once the embedding quota reopens (_index_later), in alice/memory.py."""

from __future__ import annotations

import threading
import time

import pytest

from alice import memvec
from alice.memdir import MemoryFull, NoteBook
from alice.memory import LongMemory


@pytest.fixture
def m(tmp_path):
    mem = LongMemory(":memory:", {}, notes_root=tmp_path / "notes")
    yield mem
    mem.close()


def names(mem: LongMemory) -> set[str]:
    return {n.name for n in mem.notes.scan()}


# ------------------------------------------------------------------------------------------ apply_notes
def test_apply_notes_saves_a_new_note(m):
    done = m.apply_notes({"save": [{"name": "kahve", "description": "Drinks coffee without sugar",
                                    "content": "No sugar, ever.", "title": "Coffee", "category": "you"}]})
    assert done == ["added genel:kahve"]
    n = m.notes.get("kahve")
    assert n.body == "No sugar, ever." and n.title == "Coffee" and n.source == "otomatik"


def test_apply_notes_updates_an_existing_note_and_keeps_its_source(m):
    m.save_note("kahve", "Drinks coffee", "user", "With sugar.", source="kullanıcı")
    done = m.apply_notes({"save": [{"name": "kahve", "description": "Drinks coffee without sugar",
                                    "content": "No sugar now."}]})
    assert done == ["updated genel:kahve"]
    n = m.notes.get("kahve")
    assert n.body == "No sugar now." and n.source == "kullanıcı"  # who asked for it first still counts


def test_apply_notes_maps_an_old_type_to_a_category_and_reads_aliases(m):
    m.apply_notes({"save": [{"name": "alice-repo", "type": "project", "description": "Works on the ALICE repo",
                             "content": "Python agent."},
                            {"name": "efe", "category": "people", "description": "Close friend",
                             "content": "Plays games together.", "aliases": "gravity, gravityy"}]})
    assert m.notes.get("alice-repo").category == "areas"
    efe = m.notes.get("efe")
    assert efe.category == "people" and efe.alias_list == ("gravity", "gravityy")


def test_apply_notes_uses_body_when_content_is_missing_and_saves_at_most_max_save(m):
    save = [{"name": f"n{i}", "category": "topics", "description": f"topic number {i}", "body": f"body {i}"}
            for i in range(5)]
    done = m.apply_notes({"save": save}, max_save=2)
    assert len(done) == 2 and names(m) == {"n0", "n1"}
    assert m.notes.get("n0").body == "body 0"


def test_apply_notes_project_scope_without_a_repository_falls_back_to_the_general_book(m, tmp_path):
    done = m.apply_notes({"save": [{"name": "build", "scope": "proje", "category": "areas",
                                    "description": "Builds with make", "content": "make all"}]}, cwd=tmp_path)
    assert done == ["added genel:build"]


def test_apply_notes_into_a_given_book(m, tmp_path):
    other = NoteBook(tmp_path / "other", scope="proje")
    m.apply_notes({"save": [{"name": "deploy", "category": "areas", "description": "Deploys on Fridays",
                             "content": "Friday."}], "delete": []}, book=other)
    assert other.get("deploy") is not None and m.notes.get("deploy") is None


def test_apply_notes_deletes_and_counts_the_deletion(m):
    m.save_note("old-plan", "An old plan", "project", "Plan A.", source="otomatik")
    done = m.apply_notes({"delete": ["genel:old-plan"]})
    assert done == ["silindi genel:old-plan"]
    assert m.notes.get("old-plan") is None
    assert list((m.notes.root / ".trash").glob("*old-plan.md"))  # moved to the trash, not lost


def test_apply_notes_never_deletes_a_note_the_user_asked_for(m):
    m.save_note("name", "The user's name is Hayat", "user", "Hayat.", source="kullanıcı")
    assert m.apply_notes({"delete": ["name"]}) == []
    assert m.notes.get("name") is not None
    # Only with protect=False (the user's own edit) can it go.
    assert m.apply_notes({"delete": ["name"]}, protect=False) == ["silindi genel:name"]


def test_apply_notes_deletes_at_most_max_delete_and_skips_unknown_keys(m):
    for i in range(4):
        m.save_note(f"d{i}", f"note {i}", "reference", f"body {i}", source="otomatik")
    done = m.apply_notes({"delete": ["missing", "d0", "d1", "d2", "d3"]}, max_delete=2)
    assert done == ["silindi genel:d0", "silindi genel:d1"]
    assert names(m) == {"d2", "d3"}


def test_apply_notes_delete_from_a_given_book(m, tmp_path):
    other = NoteBook(tmp_path / "other", scope="proje")
    other.save("tmp", "temporary note", "", "x", source="otomatik")
    m.save_note("tmp", "general note with the same name", "", "y", source="otomatik")
    assert m.apply_notes({"delete": ["tmp"]}, book=other) == ["silindi proje:tmp"]
    assert other.get("tmp") is None and m.notes.get("tmp") is not None


@pytest.mark.parametrize("data", [
    {},
    {"save": None, "delete": None},
    {"save": "not a list of notes"},
    {"save": [None, 7, ["a"], "text"]},
    {"save": [{"name": "empty"}]},  # no content or description
    {"save": [{"name": "huge", "description": "big", "content": "x" * 6001}]},
    {"save": [{"name": "secret", "type": "secret", "description": "made-up type", "content": "y"}]},
    {"save": [{"name": "path", "type": "user", "description": r"Opened C:\Users\x\Desktop\Deneme", "content": "z"}]},
])
def test_apply_notes_ignores_a_malformed_answer(m, data):
    assert m.apply_notes(data) == []
    assert names(m) == set()


def test_apply_notes_one_bad_item_does_not_stop_the_good_ones(m):
    done = m.apply_notes({"save": ["junk", {"name": "ok", "category": "topics", "description": "Likes jets",
                                            "content": "Rafale."}], "delete": [None, 3]})
    assert done == ["added genel:ok"]


def test_apply_notes_reports_a_full_notebook_instead_of_failing(m, monkeypatch):
    def full(self, *a, **k):
        raise MemoryFull("the index is full")

    monkeypatch.setattr(NoteBook, "save", full)
    done = m.apply_notes({"save": [{"name": "x", "category": "topics", "description": "d", "content": "c"}]})
    assert done == ["could not save (the index is full)"]


def test_apply_notes_automatic_save_skips_what_the_user_deleted(m):
    m.save_note("job", "Works as a night guard", "user", "Night shifts at the depot.", source="otomatik")
    m.delete_note("job")
    again = {"save": [{"name": "work", "type": "user", "description": "Works as a night guard",
                       "content": "Night shifts at the depot."}]}
    done = m.apply_notes(again, source="otomatik")
    assert len(done) == 1 and done[0].startswith("skipped (the user had deleted it)")
    assert m.notes.get("work") is None
    assert m.apply_notes(again, source="kullanıcı") == ["added genel:work"]  # the user's own request goes through


def test_apply_notes_bumps_the_memory_only_when_something_changed(m, monkeypatch):
    bumps = []
    monkeypatch.setattr(m, "_bump", lambda: bumps.append(1))
    m.apply_notes({"save": [{"name": "empty"}]})
    assert bumps == []
    m.apply_notes({"save": [{"name": "real", "category": "topics", "description": "d", "content": "c"}]})
    assert bumps == [1]


# ------------------------------------------------------------------------------------------ update
def test_update_replaces_description_and_body_of_an_existing_note(m):
    m.save_note("city", "Lives in Izmir", "user", "Izmir, Turkey.", title="City", source="kullanıcı")
    assert m.update("genel:city", "  Lives in\n Ankara   now ") is True
    n = m.notes.get("city")
    assert n.description == "Lives in Ankara now" and n.body == "Lives in Ankara now"
    assert n.title == "City" and n.source == "kullanıcı" and n.type == "user"  # the rest is kept


def test_update_a_missing_note_or_empty_text_changes_nothing(m):
    assert m.update("nobody", "some text") is False
    assert names(m) == set()
    m.save_note("city", "Lives in Izmir", "user", "Izmir.")
    assert m.update("city", "   ") is False
    assert m.notes.get("city").body == "Izmir."


# ------------------------------------------------------------------------------------------ _index_later
class FakeEmbedder:
    """Fails with a quota error while closed; embeds every text into a tiny vector once open."""

    available = True

    def __init__(self):
        self.open = False
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        if not self.open:
            raise RuntimeError("429 quota exhausted")
        return [[float(len(t)), 1.0] for t in texts]

    def query(self, text):
        return [1.0, 1.0]


class FakeTimer:
    """Stands in for threading.Timer: records the delay and lets the test fire it (the clock moving on)."""

    made: list["FakeTimer"] = []

    def __init__(self, interval, fn):
        self.interval, self.fn = interval, fn
        self.daemon = False
        self.started = self.alive = False
        FakeTimer.made.append(self)

    def start(self):
        self.started = self.alive = True

    def is_alive(self):
        return self.alive

    def fire(self):
        self.alive = False
        self.fn()


@pytest.fixture
def disk_mem(tmp_path, monkeypatch):
    FakeTimer.made = []
    monkeypatch.setattr(threading, "Timer", FakeTimer)
    mem = LongMemory(tmp_path / "memory.db", {}, notes_root=tmp_path / "notes")  # embedder None: no indexing yet
    for i in range(3):
        mem.record(f"how do I fly the jet number {i}", f"answer {i}")
    mem.embedder = FakeEmbedder()
    yield mem
    mem.close()


def vectors(mem: LongMemory) -> int:
    return mem.db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]


def wait_for(cond, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def test_index_later_resumes_pending_records_after_the_quota_window(disk_mem):
    assert disk_mem.index_pending() == 0  # quota closed: nothing indexed...
    assert vectors(disk_mem) == 0
    assert len(FakeTimer.made) == 1  # ...and a retry is scheduled
    timer = FakeTimer.made[0]
    assert timer.interval == memvec.RATE_WAIT + 5 and timer.daemon and timer.started
    disk_mem.embedder.open = True  # the quota window passed
    timer.fire()
    assert wait_for(lambda: vectors(disk_mem) == 3)  # the background run picked up every pending record
    assert disk_mem._index_timer is None
    assert len(FakeTimer.made) == 1  # nothing left: no further retry


def test_index_later_does_not_stack_timers(disk_mem):
    disk_mem.index_pending()
    disk_mem.index_pending()
    disk_mem._index_later()
    assert len(FakeTimer.made) == 1  # one waiting retry is enough


def test_index_later_schedules_again_when_the_quota_is_still_closed(disk_mem):
    disk_mem.index_pending()
    FakeTimer.made[0].fire()  # quota still closed
    assert wait_for(lambda: len(FakeTimer.made) == 2)
    assert vectors(disk_mem) == 0


def test_index_later_runs_for_what_did_not_fit_in_one_call(disk_mem):
    disk_mem.embedder.open = True
    assert disk_mem.index_pending(limit=2) == 2  # more records than the limit
    assert vectors(disk_mem) == 2 and len(FakeTimer.made) == 1
    FakeTimer.made[0].fire()
    assert wait_for(lambda: vectors(disk_mem) == 3)


def test_index_later_is_not_used_by_a_temporary_memory(tmp_path, monkeypatch):
    FakeTimer.made = []
    monkeypatch.setattr(threading, "Timer", FakeTimer)
    mem = LongMemory(":memory:", {}, notes_root=tmp_path / "notes")
    try:
        mem.record("how do I fly the jet", "answer")
        mem.embedder = FakeEmbedder()
        assert mem.index_pending() == 0
        assert FakeTimer.made == []
    finally:
        mem.close()
