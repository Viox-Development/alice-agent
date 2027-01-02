from __future__ import annotations

import os
from pathlib import Path

import pytest

from alice import session, state_file, work


def temp_files(directory: Path) -> list[Path]:
    return [p for p in directory.iterdir() if p.name.endswith(".tmp")]


def test_atomic_write_normal_write_leaves_no_temp_file(tmp_path):
    path = tmp_path / "chat.json"
    session._atomic_write(path, '{"a": 1}')
    assert path.read_text(encoding="utf-8") == '{"a": 1}'
    assert temp_files(tmp_path) == []


def test_atomic_write_replace_failure_keeps_old_file_and_removes_temp(tmp_path, monkeypatch):
    path = tmp_path / "chat.json"
    path.write_text("old content", encoding="utf-8")

    def fail_replace(self, target):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        session._atomic_write(path, "new content")

    assert path.read_text(encoding="utf-8") == "old content"
    assert temp_files(tmp_path) == []


def test_a_saved_chat_says_its_images_were_not_kept_not_that_the_model_is_blind():
    from alice.providers.router import NO_VISION_IMAGE, SAVED_IMAGE

    shot = {"role": "user", "_image": True, "content": [
        {"type": "text", "text": "[image returned by the generate_image tool]"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "draw a boat"}, shot]
    session.save("img-chat-1", msgs, Path("."))
    _sid, loaded = session.load("img-chat-1")
    assert loaded[-1]["content"] == f"[image returned by the generate_image tool]\n{SAVED_IMAGE}"
    assert loaded[-1]["_image"] is True
    # a chat saved before the change: its old note is read as what it was
    old = {"role": "user", "_image": True, "content": f"[image returned by the read_file tool]\n{NO_VISION_IMAGE}"}
    session.save("img-chat-2", [msgs[0], old], Path("."))
    assert NO_VISION_IMAGE not in session.load("img-chat-2")[1][-1]["content"]


# -- Windows file sharing (#1442) ------------------------------------------------------------------------------------
def _denied(monkeypatch, method: str, times: int) -> list[Path]:
    """Path.<method> raises PermissionError the first `times` calls, as Windows does while the other side of a save
    holds the session file. Only files of the sessions folder count: a thread that an earlier test left behind may read
    files of its own meanwhile."""
    real, calls, folder = getattr(Path, method), [], session.sessions_dir()

    def flaky(self, *args, **kw):
        if self.parent != folder:
            return real(self, *args, **kw)
        calls.append(self)
        if len(calls) <= times:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kw)

    monkeypatch.setattr(Path, method, flaky)
    monkeypatch.setattr(session, "SHARING_PAUSE", 0)
    return calls


def test_a_read_that_overlaps_a_save_on_windows_is_tried_again(isolated_home, monkeypatch):
    session.save("s1", [{}, {"role": "user", "content": "hi"}], Path("."), {"settings": {"model": ["a:m"]}})
    monkeypatch.setattr(session, "_WINDOWS", True)
    calls = _denied(monkeypatch, "read_text", 2)
    assert session.load_extra("s1") == {"settings": {"model": ["a:m"]}}
    assert len(calls) == 3


def test_a_save_whose_replace_is_refused_on_windows_is_tried_again(isolated_home, monkeypatch):
    monkeypatch.setattr(session, "_WINDOWS", True)
    calls = _denied(monkeypatch, "replace", 3)
    session.save("s2", [{}, {"role": "user", "content": "hi"}], Path("."), {"settings": {"model": ["b:m"]}})
    assert len(calls) == 4
    assert session.load_extra("s2") == {"settings": {"model": ["b:m"]}}
    assert not list(session.sessions_dir().glob("s2.json.*.tmp"))  # no temp file left behind


def test_permission_denied_is_not_retried_off_windows_and_gives_up_on_windows(isolated_home, monkeypatch):
    session.save("s3", [{}], Path("."), {"settings": {}})
    monkeypatch.setattr(session, "_WINDOWS", False)
    calls = _denied(monkeypatch, "read_text", 1000)
    assert session.load_extra("s3") == {}  # unreadable reads as no extra, as before
    assert len(calls) == 1
    monkeypatch.setattr(session, "_WINDOWS", True)
    calls.clear()
    assert session.load_extra("s3") == {}
    assert len(calls) == session.SHARING_TRIES


def _busy(monkeypatch, name: str, times: int, op: str = "read_text") -> None:
    """The first `times` uses of the file `name` fail as they do on Windows while something else has it open."""
    monkeypatch.setattr(session, "_WINDOWS", True)
    monkeypatch.setattr(session, "SHARING_PAUSE", 0)
    monkeypatch.setattr(state_file, "_WINDOWS", True)
    monkeypatch.setattr(state_file, "PATIENCE", 0.3)
    owner = os if op.startswith("os.") else Path
    op = op.removeprefix("os.")
    real, left = getattr(owner, op), [times]

    def busy(self, *a, **k):
        if left[0] and name in (Path(self).name, *(Path(x).name for x in a if isinstance(x, Path))):
            left[0] -= 1
            raise PermissionError(5, "Access is denied")
        return real(self, *a, **k)

    monkeypatch.setattr(owner, op, busy)


@pytest.mark.parametrize("op", ["read_bytes", "os.replace"])
def test_a_chat_is_named_while_the_details_file_is_busy(isolated_home, monkeypatch, op):
    session.set_meta("a", title="First")
    _busy(monkeypatch, "session_meta.json", 2, op)
    session.set_meta("b", title="Second")
    assert {k: v["title"] for k, v in session.load_meta().items()} == {"a": "First", "b": "Second"}


def test_details_that_cannot_be_read_are_not_written_over(isolated_home, monkeypatch):
    """Naming one chat then dropped the name and pin of every other."""
    session.set_meta("a", title="First", pinned=True)
    with monkeypatch.context() as m:
        _busy(m, "session_meta.json", 10_000, "read_bytes")
        assert session.load_meta() == {}  # a list still opens
        with pytest.raises(OSError, match="can't be opened"):
            session.set_meta("b", title="Second")
    assert session.load_meta() == {"a": {"title": "First", "pinned": True}}


def test_the_lists_of_work_wait_and_are_not_written_over(isolated_home, monkeypatch):
    work._save("suggested.json", [{"id": "1"}])
    with monkeypatch.context() as m:
        _busy(m, "suggested.json", 2, "replace")
        work._save("suggested.json", [{"id": "1"}, {"id": "2"}])
    with monkeypatch.context() as m:
        _busy(m, "suggested.json", 10_000)
        assert work._load("suggested.json") == []
        with pytest.raises(PermissionError):
            work._load("suggested.json", to_change=True)
    assert [r["id"] for r in work._load("suggested.json")] == ["1", "2"]
