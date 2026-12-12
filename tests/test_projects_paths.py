"""projects: the scan, card, cache and lookup paths the other tests don't reach (Windows drives, unreadable folders,
scan limits, git files that can't be read, the background refresh)."""

from __future__ import annotations

import os
import sys
import threading
import types
from pathlib import Path

import pytest

from alice import projects as pj

# conftest turns projects off for every test so nothing scans the real home folder; keep the real check to test it.
REAL_ENABLED = pj.enabled


def cfg(**projects):
    return types.SimpleNamespace(data={"projects": projects})


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setattr(pj.Path, "home", classmethod(lambda cls: h))
    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "alice"))
    return h


# --- roots ----------------------------------------------------------------------------------------------------------


def test_roots_add_other_windows_drives_but_not_the_system_drive(monkeypatch, home):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("SystemDrive", "d:")
    seen = []

    def exists(self):
        seen.append(str(self))
        return str(self) in (str(Path("C:/")), str(Path("E:/")))

    monkeypatch.setattr(pj.Path, "exists", exists)
    monkeypatch.setattr(pj.Path, "resolve", lambda self, strict=False: self)
    monkeypatch.setattr(pj.Path, "is_dir", lambda self: self == Path("E:/"))
    assert pj.roots(cfg()) == [(Path("E:/"), 2)]
    assert str(Path("D:/")) not in seen and str(Path("C:/")) in seen and str(Path("Z:/")) in seen


def test_roots_skip_other_drives_when_switched_off(monkeypatch, home):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(pj.Path, "exists", lambda self: pytest.fail("drives must not be checked"))
    assert pj.roots(cfg(other_drives=False)) == []


def test_roots_skip_a_folder_that_cannot_be_resolved(monkeypatch, home):
    (home / "Desktop").mkdir()
    (home / "GitHub").mkdir()
    real = pj.Path.resolve

    def resolve(self, strict=False):
        if self.name == "Desktop":
            raise OSError("loop")
        return real(self, strict)

    monkeypatch.setattr(pj.Path, "resolve", resolve)
    assert pj.roots(cfg(other_drives=False)) == [(home / "GitHub", 3)]


def test_roots_use_config_paths_and_depth_once(home, tmp_path):
    extra = tmp_path / "games"
    extra.mkdir()
    (home / "Desktop").mkdir()
    assert pj.roots(cfg(paths=[str(extra), str(extra)], depth=1, other_drives=False)) == [(extra, 1), (home / "Desktop", 1)]


# --- detect and scan ------------------------------------------------------------------------------------------------


def test_detect_unreadable_folder(tmp_path):
    assert pj.detect(tmp_path / "missing") is None


def test_detect_dotnet_and_plain_repo(tmp_path):
    (tmp_path / "Game.sln").write_text("", encoding="utf-8")
    assert pj.detect(tmp_path) == "dotnet"
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    assert pj.detect(other) == "repo"
    assert pj.detect(tmp_path / "other" / ".git") is None


def project_tree(root: Path) -> None:
    for name in ("a", "b", "c"):
        (root / name).mkdir(parents=True)
        (root / name / "package.json").write_text("{}", encoding="utf-8")


def test_scan_stops_at_the_limit(monkeypatch, tmp_path):
    project_tree(tmp_path)
    monkeypatch.setattr(pj, "roots", lambda cfg=None: [(tmp_path, 2)])
    assert len(pj.scan(limit=2)) == 2


def test_scan_stops_at_the_deadline(monkeypatch, tmp_path):
    project_tree(tmp_path)
    monkeypatch.setattr(pj, "roots", lambda cfg=None: [(tmp_path, 2)])
    assert pj.scan(deadline=-1) == []


def test_scan_respects_depth_and_skipped_folders(monkeypatch, tmp_path):
    (tmp_path / "deep" / "deeper").mkdir(parents=True)
    (tmp_path / "deep" / "deeper" / "go.mod").write_text("", encoding="utf-8")
    for skipped in ("node_modules", ".hidden", "$tmp"):
        (tmp_path / skipped).mkdir()
        (tmp_path / skipped / "go.mod").write_text("", encoding="utf-8")
    monkeypatch.setattr(pj, "roots", lambda cfg=None: [(tmp_path, 1)])
    assert pj.scan() == []
    monkeypatch.setattr(pj, "roots", lambda cfg=None: [(tmp_path, 2)])
    assert [p.name for p in pj.scan()] == ["deeper"]


def test_scan_skips_a_folder_it_cannot_list(monkeypatch, tmp_path):
    monkeypatch.setattr(pj, "roots", lambda cfg=None: [(tmp_path, 2)])

    def scandir(path):
        raise PermissionError("denied")

    monkeypatch.setattr(pj.os, "scandir", scandir)
    assert pj.scan() == []


def test_scan_does_not_card_the_same_project_twice(monkeypatch, tmp_path):
    (tmp_path / "go.mod").write_text("", encoding="utf-8")
    cards = []
    monkeypatch.setattr(pj, "roots", lambda cfg=None: [(tmp_path, 1), (tmp_path, 1)])
    monkeypatch.setattr(pj, "card", lambda p, kind: cards.append(p) or pj.Project(p.name, str(p), kind))
    assert len(pj.scan()) == 1 and len(cards) == 1


# --- card -----------------------------------------------------------------------------------------------------------


def test_card_when_git_files_cannot_be_read(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    real = pj.Path.read_text

    def read_text(self, *a, **kw):
        if self.parent.name == ".git":
            raise OSError("locked")
        return real(self, *a, **kw)

    monkeypatch.setattr(pj.Path, "read_text", read_text)
    pr = pj.card(tmp_path, "repo")
    assert pr.branch == "" and pr.remote == "" and pr.last_commit == ""


def test_card_detached_head_and_no_origin(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("0123456789abcdef\n", encoding="utf-8")
    (tmp_path / ".git" / "config").write_text('[remote "upstream"]\n\turl = https://x/y.git\n', encoding="utf-8")
    pr = pj.card(tmp_path, "repo")
    assert pr.branch == "0123456" and pr.remote == ""


def test_card_unity_without_a_version_file(tmp_path):
    (tmp_path / "Assets").mkdir()
    (tmp_path / "ProjectSettings").mkdir()
    assert pj.card(tmp_path, "unity").kind == "unity"


def test_card_unity_version_file_without_a_version(tmp_path):
    (tmp_path / "ProjectSettings").mkdir()
    (tmp_path / "ProjectSettings" / "ProjectVersion.txt").write_text("nothing", encoding="utf-8")
    assert pj.card(tmp_path, "unity").kind == "unity"


def test_clean_remote_keeps_other_hosts_and_drops_tokens():
    assert pj._clean_remote("https://tok@gitlab.com/a/b.git") == "https://gitlab.com/a/b.git"
    assert pj._clean_remote("git@github.com:me/repo.git") == "me/repo"


# --- commits, languages, mtime --------------------------------------------------------------------------------------


def log_line(ts: int, msg: str) -> str:
    return f"{'0' * 40} {'1' * 40} Me <me@example.com> {ts} +0300\t{msg}"


def test_commits_skip_garbage_and_moves(tmp_path):
    (tmp_path / ".git" / "logs").mkdir(parents=True)
    (tmp_path / ".git" / "logs" / "HEAD").write_text("\n".join([
        log_line(1700000000, "commit (initial): first"),
        "not a reflog line",
        log_line(1700000100, "checkout: moving from main to dev"),
        log_line(1700000200, "pull: Fast-forward"),
        log_line(1700000300, "merge dev: Merge made by the 'ort' strategy."),
        log_line(1700000400, "commit (amend): second"),
    ]) + "\n", encoding="utf-8")
    assert pj.commits(tmp_path) == [(1700000400.0, "second"), (1700000000.0, "first")]
    assert pj.commits(tmp_path, 1) == [(1700000400.0, "second")]


def test_languages_stop_after_the_cap(tmp_path):
    (tmp_path / "b").mkdir()
    for i in range(3):
        (tmp_path / f"{i}.py").write_text("", encoding="utf-8")
    (tmp_path / "b" / "x.cs").write_text("", encoding="utf-8")
    assert pj.languages(tmp_path, cap=2) == ["Python"]
    assert pj.languages(tmp_path) == ["Python", "C#"]


def test_newest_mtime_skips_vanished_files_and_stops_at_the_cap(monkeypatch, tmp_path):
    (tmp_path / "b").mkdir()
    (tmp_path / "1.txt").write_text("", encoding="utf-8")
    (tmp_path / "2.txt").write_text("", encoding="utf-8")
    (tmp_path / "b" / "3.txt").write_text("", encoding="utf-8")
    real = os.path.getmtime

    def getmtime(p):
        if p.endswith("2.txt"):
            raise FileNotFoundError(p)
        return {"1.txt": 100.0, "3.txt": 300.0}.get(os.path.basename(p), real(p))

    monkeypatch.setattr(pj.os.path, "getmtime", getmtime)
    assert pj.newest_mtime(tmp_path, cap=1) == 100.0
    assert pj.newest_mtime(tmp_path) == 300.0


# --- cache and refresh ----------------------------------------------------------------------------------------------


def test_enabled_reads_the_config():
    assert REAL_ENABLED() is True and REAL_ENABLED(cfg()) is True
    assert REAL_ENABLED(cfg(enabled=False)) is False
    assert REAL_ENABLED(types.SimpleNamespace(data={"projects": None})) is True


def enable(monkeypatch):
    monkeypatch.setattr(pj, "enabled", REAL_ENABLED)
    monkeypatch.setattr(pj, "_refreshing", threading.Event())  # a flag left by another test can't block these


def test_get_refreshes_in_the_background(monkeypatch, home):
    enable(monkeypatch)
    done = threading.Event()

    def refresh(c=None):
        done.set()
        return [pj.Project("new", "/p")]

    monkeypatch.setattr(pj, "refresh", refresh)
    assert pj.get() == []
    assert done.wait(5)
    for _ in range(100):
        if not pj._refreshing.is_set():
            break
        threading.Event().wait(0.02)
    assert not pj._refreshing.is_set()


def test_a_failing_background_refresh_is_swallowed(monkeypatch, home):
    enable(monkeypatch)
    started = threading.Event()

    def refresh(c=None):
        started.set()
        raise RuntimeError("disk")

    monkeypatch.setattr(pj, "refresh", refresh)
    pj.get()
    assert started.wait(5)
    for _ in range(100):
        if not pj._refreshing.is_set():
            break
        threading.Event().wait(0.02)
    assert not pj._refreshing.is_set()


def test_get_waits_for_the_scan_when_asked(monkeypatch, home):
    enable(monkeypatch)
    monkeypatch.setattr(pj, "scan", lambda c=None: [pj.Project("fresh", "/f")])
    assert [p.name for p in pj.get(background=False)] == ["fresh"]
    scanned, cached = pj.load()
    assert scanned > 0 and [p.name for p in cached] == ["fresh"]


def test_get_does_not_start_a_second_refresh(monkeypatch, home):
    enable(monkeypatch)
    pj._refreshing.set()
    monkeypatch.setattr(pj, "refresh", lambda c=None: pytest.fail("already refreshing"))
    assert pj.get() == []


def test_find_needs_letters():
    assert pj.find("   ", [pj.Project("x", "/x")]) == []


def test_names_survive_errors(monkeypatch):
    def broken(cfg=None):
        raise RuntimeError("bad cache")

    monkeypatch.setattr(pj, "get", broken)
    assert pj.names() == []


def test_info_when_the_folder_is_gone(tmp_path):
    p = pj.Project("gone", str(tmp_path / "gone"), readme="A project that was deleted from the disk.")
    out = pj.info(p)
    assert "Klasör" not in out and out.endswith("README: A project that was deleted from the disk.")
