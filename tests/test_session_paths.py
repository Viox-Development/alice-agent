"""alice/session.py: atomic write cleanup, archive edge cases, broken session files and title generation."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import session as s


def test_atomic_write_cleans_temp_on_error(tmp_path, monkeypatch):
    # a folder of its own: tmp_path also holds the test's ALICE_HOME, which other work may write to meanwhile (#1526)
    folder = tmp_path / "w"
    folder.mkdir()
    target = folder / "a.json"

    def boom(self, dst):
        raise OSError("locked")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(OSError):
        s._atomic_write(target, "{}")
    assert list(folder.iterdir()) == []


def test_atomic_write_temp_already_gone(tmp_path, monkeypatch):
    def boom(self, dst):
        self.unlink()
        raise OSError("locked")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(OSError, match="locked"):
        s._atomic_write(tmp_path / "b.json", "{}")


def test_archive_nothing_and_long_tool_output():
    s.archive("arc", [])
    assert not s.archive_path("arc").exists()
    s.archive("arc", [{"role": "tool", "content": "x" * (s.ARCHIVE_TOOL_CHARS + 50), "reasoning_content": "r"}])
    row = s.load_archive("arc")[0]
    assert row["content"].endswith("…(shortened)") and "reasoning_content" not in row


def test_ends_with_short_file(tmp_path):
    p = tmp_path / "x"
    p.write_bytes(b"ab")
    assert s._ends_with(p, b"abcdef") is False


def test_archive_skips_bad_lines():
    s.sessions_dir().mkdir(parents=True, exist_ok=True)
    s.archive_path("bad").write_text('{"role": "user", "content": "a"}\n{yarım\n[1]\n', encoding="utf-8")
    assert s.load_archive("bad") == [{"role": "user", "content": "a"}]
    s.archive_path("bad2").write_text('{yarım\n"metin"\n{"role": "user", "content": "ilk istek"}\n', encoding="utf-8")
    assert s._first_archived("bad2") == "ilk istek"


def test_summary_body_without_head():
    assert s.summary_body("düz metin") == "düz metin"
    assert s.summary_body(s.OLD_SUMMARY_HEAD + " özet") == "özet"


def _write(name, text):
    d = s.sessions_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")


def test_broken_session_files_are_listed_but_never_the_latest_chat():
    _write("20261212-9.json", "{yarım")
    _write("20261212-8.json", "[1, 2]")
    _write("20261212-7.json", json.dumps({"messages": "metin"}))
    _write("20261212-6.json", json.dumps({"cwd": "/x", "messages": [{"role": "user", "content": "iyi"}, 3]}))
    assert [sid for sid, _c, _f in s.list_sessions()] == ["20261212-9", "20261212-8", "20261212-7", "20261212-6"]
    assert s.load() == ("20261212-6", [{"role": "user", "content": "iyi"}])
    assert all(m["_damaged"] for m in s.load("20261212-9")[1])  # tests/test_damaged_chat.py
    assert s.load_extra("20261212-8") == {}
    assert s.saved_cwd("20261212-8") is None


def test_broken_checkpoints_file():
    _write("k.checkpoints", "[1]")
    assert s.load_checkpoints("k") == {}
    _write("k.checkpoints", json.dumps({"0": "metin", "x": {"a": None}, "1": {"b": 5}, "2": {"c": None}}))
    assert s.load_checkpoints("k") == {2: {"c": None}}


def test_first_prompt_skips_non_dicts_and_reads_parts():
    msgs = ["metin", None, {"role": "user", "content": [{"type": "image"}, {"type": "text", "text": "yedekle"}]}]
    assert s.first_prompt(msgs) == "yedekle"


def test_list_sessions_survives_non_dict_message():
    d = s.sessions_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "20261212-1.json").write_text(json.dumps({"cwd": "/x", "messages": ["x", {"role": "user", "content": "selam"}]}),
                                       encoding="utf-8")
    assert [(sid, first) for sid, _cwd, first in s.list_sessions()] == [("20261212-1", "selam")]


@pytest.mark.parametrize("cwd", [5, ["a"], "", None])
def test_saved_cwd_bad_values(cwd):
    d = s.sessions_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "c.json").write_text(json.dumps({"cwd": cwd, "messages": []}), encoding="utf-8")
    assert s.saved_cwd("c") is None


def test_saved_cwd_existing_dir(tmp_path):
    d = s.sessions_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "c.json").write_text(json.dumps({"cwd": str(tmp_path), "messages": []}), encoding="utf-8")
    assert s.saved_cwd("c") == tmp_path


def test_checkpoints_skip_when_total_too_big(monkeypatch):
    monkeypatch.setattr(s, "CHECKPOINT_TOTAL_MAX", 10)
    s.sessions_dir().mkdir(parents=True, exist_ok=True)
    s.save_checkpoints("cp", {0: {"a.txt": b"12345678", "b.txt": b"123456", "c.txt": None}})
    assert s.load_checkpoints("cp") == {0: {"a.txt": b"12345678", "c.txt": None}}


class Router:
    def __init__(self, text=None, error=None):
        self.text, self.error = text, error

    def chat(self, *a, **k):
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text)


def test_make_title_edges():
    assert s.make_title(Router("x"), "ab") == ""
    assert s.make_title(Router(error=RuntimeError("no model")), "Unity projemi yedekle") == ""
    assert s.make_title(Router("  \n "), "Unity projemi yedekle") == ""
    assert s.make_title(Router(None), "Unity projemi yedekle") == ""
    assert s.make_title(Router("Başlık: Unity yedeği"), "Unity projemi yedekle") == "Unity yedeği"
