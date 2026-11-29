from __future__ import annotations

from pathlib import Path

import pytest

from alice import session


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
