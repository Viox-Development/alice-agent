"""deps.heal runs in a background thread at every start; a pyproject.toml it cannot read (a merge conflict left
by an update, a bad edit, a wrong encoding) used to raise out of the thread with a traceback instead of logging."""

from __future__ import annotations

import pytest

from alice import deps, updater


@pytest.mark.parametrize("content", [
    "[project\nname = 'demo'\n",  # TOML syntax error
    "<<<<<<< HEAD\n[project]\n=======\n[project]\n>>>>>>> origin/main\n",  # merge conflict markers
    b"[project]\nname = '\xff\xfe'\n",  # not UTF-8
])
def test_heal_logs_and_returns_empty_on_unreadable_pyproject(monkeypatch, tmp_path, content):
    path = tmp_path / "pyproject.toml"
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    monkeypatch.setattr(deps, "REPO", tmp_path)
    monkeypatch.setattr(updater, "installed_extras", lambda: [])
    logs = []
    assert deps.heal(logs.append, run=lambda *a, **k: pytest.fail("should not run pip")) == []
    assert len(logs) == 1 and "pyproject.toml" in logs[0]


def test_heal_still_reads_a_good_pyproject(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\ndependencies = []\n', encoding="utf-8")
    monkeypatch.setattr(deps, "REPO", tmp_path)
    monkeypatch.setattr(updater, "installed_extras", lambda: [])
    logs = []
    assert deps.heal(logs.append, run=lambda *a, **k: pytest.fail("nothing is missing")) == []
    assert logs == []
