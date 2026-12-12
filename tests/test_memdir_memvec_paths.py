"""Edge paths of alice/memdir.py and alice/memvec.py that the older tests do not reach."""

from __future__ import annotations

import builtins
import subprocess
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import memdir, memvec
from alice.memdir import NoteBook, parse_note_text
from alice.memvec import Embedder, RateLimited, pack, top
from tests.conftest import make_config


# ------------------------------------------------------------------------ memvec
def test_top_with_nothing_to_compare():
    assert top([], [("a", pack([1.0]))]) == []
    assert top([1.0, 0.0], []) == []
    assert top([1.0, 0.0], [("old", pack([1.0, 0.0, 0.0]))]) == []  # vector of another model's size


def test_top_without_numpy(monkeypatch):
    real = builtins.__import__

    def no_numpy(name, *a, **kw):
        if name == "numpy":
            raise ImportError("no numpy")
        return real(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_numpy)
    out = top([1.0, 0.0], [("x", pack([0.0, 1.0])), ("y", pack([1.0, 0.0]))], k=1)
    assert out == [("y", pytest.approx(1.0))]


def test_from_config_cases(monkeypatch):
    assert Embedder.from_config(None) is None
    cfg = make_config({"fast": []}, providers={
        "gemini": {"base_url": "http://g/", "api_key_env": "GEM_TEST_KEY", "max_input_tokens": 1000},
        "nokey": {"base_url": "http://n", "api_key_env": "", "max_input_tokens": 1000},
    })
    assert Embedder.from_config(cfg, {"embed_provider": "off"}) is None
    assert Embedder.from_config(cfg, {"embed_provider": "missing"}) is None
    assert Embedder.from_config(cfg, {"embed_provider": "nokey"}) is None
    monkeypatch.delenv("GEM_TEST_KEY", raising=False)
    assert Embedder.from_config(cfg, {}) is None
    monkeypatch.setenv("GEM_TEST_KEY", " k ")
    e = Embedder.from_config(cfg, {"embed_model": "m2"})
    assert (e.base_url, e.key, e.model) == ("http://g", "k", "m2")


class Client:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kw):
        self.calls.append(kw["json"]["input"])
        status, data = self.responses.pop(0)
        return SimpleNamespace(status_code=status, text="t", json=lambda: data)


def test_embed_rate_limit_and_errors_set_cooldowns():
    e = Embedder("http://x", "k", "m", client=Client((429, {})))
    with pytest.raises(RateLimited):
        e.embed(["a"])
    # Compare against now + wait, the same sum embed() makes: on Windows the clock may not tick between the two
    # reads, and (now + 70) - now can come out as 70.00000000000006.
    now = time.monotonic()
    assert now + 60 < e.down_until <= now + memvec.RATE_WAIT
    with pytest.raises(RuntimeError, match="temporarily off"):
        e.embed(["a"])

    e = Embedder("http://x", "k", "m", client=Client((500, {})), cooldown=5)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        e.embed(["a"])
    assert e.down_until <= time.monotonic() + 5


def test_embed_incomplete_answer():
    e = Embedder("http://x", "k", "m", client=Client((200, {"data": [{"index": 0, "embedding": [1, 0]}]})))
    with pytest.raises(RuntimeError, match="incomplete"):
        e.embed(["a", "b"])


def test_query_cache_and_eviction(monkeypatch):
    monkeypatch.setattr(memvec, "QUERY_CACHE", 1)
    c = Client((200, {"data": [{"embedding": [3, 4]}]}), (200, {"data": [{"embedding": [0, 2]}]}),
               (200, {"data": [{"embedding": [1, 0]}]}))
    e = Embedder("http://x", "k", "m", client=c)
    assert e.query("  hello   world ") == pytest.approx([0.6, 0.8])
    assert e.query("hello world") == pytest.approx([0.6, 0.8])  # cached
    e.query("other")
    e.query("hello world")  # evicted, so asked again
    assert c.calls == [["hello world"], ["other"], ["hello world"]]


# ------------------------------------------------------------------------ memdir
def book(tmp_path) -> NoteBook:
    return NoteBook(tmp_path / "m")


def test_parse_iso_rejects_dates_the_platform_cannot_convert(monkeypatch):
    assert memdir._parse_iso("not a date") is None
    assert memdir._parse_iso("2024-05-01T10:00:00") is not None

    class WinDatetime(datetime):
        @classmethod
        def fromtimestamp(cls, ts, tz=None):
            raise OSError(22, "Invalid argument")  # what Windows does for dates before 1970

    monkeypatch.setattr(memdir, "datetime", WinDatetime)
    assert memdir._parse_iso("1969-07-20T20:17:00") is None


def test_note_with_unconvertible_date_still_loads(tmp_path, monkeypatch):
    b = book(tmp_path)
    b.ensure()
    (b.root / "old.md").write_text("---\nname: old\ndescription: d\ncreated: 1969-07-20T20:17:00\n---\n\nbody\n",
                                   encoding="utf-8")
    real = memdir.datetime

    class WinDatetime(real):
        @classmethod
        def fromtimestamp(cls, ts, tz=None):
            if ts < 0:
                raise OSError(22, "Invalid argument")
            return real.fromtimestamp(ts, tz)

    monkeypatch.setattr(memdir, "datetime", WinDatetime)
    notes = b.scan()
    assert [n.name for n in notes] == ["old"]
    assert notes[0].created == notes[0].modified


def test_parse_note_text_edges():
    assert parse_note_text("---\nname: x\nno end") == ({}, "---\nname: x\nno end")
    meta, body = parse_note_text('---\ntitle: "broken\nplain line\n---\nbody')
    assert meta == {"title": "broken"} and body == "body"


def test_atomic_write_removes_temp_on_failure(tmp_path, monkeypatch):
    def fail(*a):
        raise OSError("disk full")

    monkeypatch.setattr(memdir.os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        memdir._atomic_write(tmp_path / "f.md", "x")
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(memdir.os, "unlink", fail)
    with pytest.raises(OSError, match="disk full"):
        memdir._atomic_write(tmp_path / "g.md", "x")


def test_load_missing_and_outside_root(tmp_path):
    b = book(tmp_path)
    assert b._load(tmp_path / "missing.md") is None
    outside = tmp_path / "loose.md"
    outside.write_text("hello", encoding="utf-8")
    n = b._load(outside)
    assert n is not None and n.name == "loose" and n.description == "hello"


def test_resolve_alias_and_md_suffix(tmp_path):
    b = book(tmp_path)
    b.save("efe", "Efe, a friend", "user", "likes games", aliases=["gravity"])
    assert b.resolve_alias("  ") is None
    assert b.resolve_alias("efe").name == "efe"
    assert b.resolve_alias("Gravity").name == "efe"
    assert b.resolve_alias("nobody") is None
    assert b.get("efe.md").name == "efe"


def test_save_rejects_empty_and_cuts_long_body(tmp_path):
    b = book(tmp_path)
    with pytest.raises(ValueError):
        b.save("x", "", "user", "  ")
    note, new = b.save("long", "d", "user", "a" * (memdir.MAX_BODY + 50))
    assert new and len(note.body) == memdir.MAX_BODY and note.body.endswith("…")


def test_delete_missing_and_trash_pruning(tmp_path, monkeypatch):
    monkeypatch.setattr(memdir, "KEEP_TRASH", 1)
    b = book(tmp_path)
    gone = b.delete("nope")
    assert gone is None
    for name in ("one", "two"):
        b.save(name, name, "user", name)
        b.delete(name)
    assert len(list((b.root / ".trash").glob("*.md"))) == 1


def test_index_line_hooks_and_points_to(tmp_path):
    b = book(tmp_path)
    note, _ = b.save("big", "w " * 140, "user", "body")
    line = b._index_line(note)
    assert line.endswith("…") and len(line.split(" — ", 1)[1]) == 200
    assert NoteBook._points_to(line, "big")
    assert NoteBook._points_to("- [x](people/efe.md)", "efe")
    assert not NoteBook._points_to(line, "small")


def test_repair_index_on_empty_book(tmp_path):
    changed = book(tmp_path).repair_index()
    assert changed is False


def test_index_for_prompt_cuts_by_bytes(tmp_path, monkeypatch):
    b = book(tmp_path)
    for i in range(6):
        b.save(f"note-{i}", f"description number {i} " * 4, "user", "body")
    monkeypatch.setattr(memdir, "MAX_INDEX_BYTES", 300)
    out = b.index_for_prompt()
    head, warning = out.split("\n\n> WARNING: ")
    assert len(head.encode("utf-8")) <= 300 and not head.endswith("…")
    assert "only its first" in warning


def test_logs(tmp_path):
    b = book(tmp_path)
    with pytest.raises(ValueError):
        b.append_log("   ")
    day = 24 * 3600
    t = datetime(2024, 5, 10, 12).timestamp()
    b.append_log("first day " * 20, when=t)
    b.append_log("second day", when=t + day)
    out = b.logs_since(t - day, limit_chars=80)
    assert "second day" in out and "first day" not in out


def test_try_lock_read_back_mismatch(tmp_path, monkeypatch):
    b = book(tmp_path)
    pids = iter([111, 222])
    monkeypatch.setattr(memdir.os, "getpid", lambda: next(pids))
    first = b.try_lock()
    assert first is None
    b.lock_path.unlink()
    monkeypatch.setattr(memdir.os, "getpid", lambda: "x")
    second = b.try_lock()
    assert second is None


def test_release_restores_time_and_ignores_os_errors(tmp_path, monkeypatch):
    b = book(tmp_path)
    prior = b.try_lock()
    assert prior is not None
    b.release(prior=1_000_000.0, ok=False)
    assert b.last_dream() == pytest.approx(1_000_000.0)

    def fail(*a):
        raise OSError("read-only")

    monkeypatch.setattr(memdir.os, "utime", fail)
    b.release(prior=5.0, ok=False)  # no error


def test_backup_none_and_pruning(tmp_path, monkeypatch):
    b = book(tmp_path)
    none = b.backup()
    assert none is None
    b.save("n", "d", "user", "b")
    monkeypatch.setattr(memdir, "KEEP_BACKUPS", 1)
    b.backup()
    last = b.backup()
    assert b.backups() == [last.name]


def test_restore_rejects_bad_stamp(tmp_path):
    with pytest.raises(ValueError):
        book(tmp_path).restore("../etc")


def test_project_root_cases(tmp_path, monkeypatch):
    assert memdir.project_root(None) is None

    def oserr(*a, **kw):
        raise OSError("no git")

    monkeypatch.setattr(memdir.subprocess, "run", oserr)
    assert memdir.project_root(str(tmp_path / "a")) is None

    home_git = str(Path.home() / ".git")
    monkeypatch.setattr(memdir.subprocess, "run",
                        lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout=home_git + "\n", stderr=""))
    assert memdir.project_root(str(tmp_path / "b")) is None


def test_mentions_edges():
    assert memdir._mentions("efe geldi", {"efe", "geldi"}, "") is False
    assert memdir._mentions("ab geldi", {"ab", "geldi"}, "ab") is True
    assert memdir._mentions("abc geldi", {"abc", "geldi"}, "ab") is False


def test_selection_edges(tmp_path):
    b = book(tmp_path)
    b.save("efe", "Efe, a friend", "user", "likes games")
    b.save("staj", "internship notes", "project", "three days a week")
    notes = b.scan()
    assert memdir.linked_notes("efe", []) == []
    assert memdir.select_relevant("  ", notes) == []
    assert [n.name for n in memdir.select_relevant("efe nerede", notes, limit=1)] == ["efe"]
    assert memdir.keyword_relevant("ve bu", notes) == []
