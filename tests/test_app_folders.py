"""Folder picker paths the other tests don't reach (alice/app/folders.py): a broken or odd recent list, quick
places on Windows and with Turkish folder names, unreadable folders and entries, the listing cap, breadcrumbs at
the root, and make_dir failures."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from alice.app import folders


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return home


# ---------------------------------------------------------------- recent folders


def test_a_recent_list_that_is_not_a_list_is_ignored():
    folders._recent_file().parent.mkdir(parents=True, exist_ok=True)
    folders._recent_file().write_text('{"a": 1}', encoding="utf-8")
    assert folders.recent_dirs() == []


def test_a_broken_recent_file_starts_over(tmp_path):
    folders._recent_file().parent.mkdir(parents=True, exist_ok=True)
    folders._recent_file().write_text("{not json", encoding="utf-8")
    assert folders.recent_dirs() == []
    folders.remember_dir(tmp_path)
    assert folders.recent_dirs() == [str(tmp_path)]


def test_gone_folders_and_odd_rows_are_skipped(tmp_path):
    folders._recent_file().parent.mkdir(parents=True, exist_ok=True)
    folders._recent_file().write_text(f'[42, "{tmp_path / "gone"}", null, "{tmp_path}"]'.replace("\\", "\\\\"),
                                      encoding="utf-8")
    assert folders.recent_dirs() == [str(tmp_path)]


def test_the_recent_list_keeps_the_newest_eight(tmp_path):
    made = []
    for i in range(10):
        d = tmp_path / f"d{i}"
        d.mkdir()
        folders.remember_dir(d)
        made.append(str(d))
    assert folders.recent_dirs() == made[::-1][:folders.RECENT_MAX]


def test_an_unwritable_recent_list_is_not_an_error(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr(folders, "_recent_file", lambda: blocker / "recent_dirs.json")
    folders.remember_dir(tmp_path)  # writing fails quietly
    assert folders.recent_dirs() == []


# ---------------------------------------------------------------- places


def fake_os_name(monkeypatch, name):
    """Give only the folders module another os.name. Changing the real os.name makes pathlib on Python 3.10/3.11
    build WindowsPath/PosixPath objects that can't exist on this system, which breaks pytest itself."""

    class Os:
        def __getattr__(self, attr):
            return getattr(os, attr)

    fake = Os()
    fake.name = name
    monkeypatch.setattr(folders, "os", fake)


def test_places_with_english_folders_and_a_clone_root(fake_home, tmp_path, monkeypatch):
    fake_os_name(monkeypatch, "posix")
    for name in ("Desktop", "Documents", "Downloads"):
        (fake_home / name).mkdir()
    clones = tmp_path / "clones"
    clones.mkdir()
    out = folders.places(clones)
    assert [p["icon"] for p in out] == ["home", "screen", "file", "down", "branch", "disk"]
    assert out[1]["path"] == str(fake_home / "Desktop") and out[4] == {"label": "GitHub", "path": str(clones),
                                                                         "icon": "branch"}
    assert out[-1]["path"] == "/"


def test_places_find_turkish_folder_names(fake_home, monkeypatch):
    fake_os_name(monkeypatch, "posix")
    (fake_home / "Masaüstü").mkdir()
    (fake_home / "İndirilenler").mkdir()
    out = folders.places(fake_home / "missing-clones")
    assert [p["path"] for p in out[1:3]] == [str(fake_home / "Masaüstü"), str(fake_home / "İndirilenler")]
    assert "branch" not in [p["icon"] for p in out]


def test_places_on_windows_list_the_drives_that_exist(fake_home, monkeypatch):
    fake_os_name(monkeypatch, "nt")
    real_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: str(self) in ("C:\\", "D:\\") or (
        not str(self).endswith(":\\") and real_exists(self)))
    out = folders.places()
    drives = [p for p in out if p["icon"] == "disk"]
    assert [d["label"] for d in drives] == ["C:", "D:"] and drives[0]["path"] == "C:\\"


# ---------------------------------------------------------------- listing


def test_empty_path_lists_the_home_folder(fake_home):
    (fake_home / "proj").mkdir()
    out = folders.listing("")
    assert out["path"] == str(fake_home.resolve()) and [d["name"] for d in out["dirs"]] == ["proj"]


def test_a_tilde_path_is_expanded(fake_home, monkeypatch):
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    (fake_home / "x").mkdir()
    assert folders.listing("~/x")["path"] == str((fake_home / "x").resolve())


def test_listing_the_root_has_no_parent_and_one_crumb():
    root = Path(Path.cwd().anchor)
    out = folders.listing(str(root))
    assert out["ok"] and out["parent"] == "" and out["crumbs"] == [{"name": str(root), "path": str(root)}]


def test_dollar_folders_are_hidden_like_dot_folders(tmp_path):
    for name in ("$Recycle.Bin", "work"):
        (tmp_path / name).mkdir()
    assert [d["name"] for d in folders.listing(str(tmp_path))["dirs"]] == ["work"]
    assert [d["name"] for d in folders.listing(str(tmp_path), True)["dirs"]] == ["$Recycle.Bin", "work"]


def test_names_are_sorted_without_case(tmp_path):
    for name in ("beta", "Alpha", "gamma"):
        (tmp_path / name).mkdir()
    assert [d["name"] for d in folders.listing(str(tmp_path))["dirs"]] == ["Alpha", "beta", "gamma"]


def test_the_folder_itself_can_be_a_git_repo(tmp_path):
    (tmp_path / ".git").mkdir()
    out = folders.listing(str(tmp_path))
    assert out["git"] is True and out["dirs"] == []


def test_an_unresolvable_path_is_used_as_given(tmp_path, monkeypatch):
    def boom(self, strict=False):
        raise OSError("too many links")

    monkeypatch.setattr(Path, "resolve", boom)
    (tmp_path / "a").mkdir()
    out = folders.listing(str(tmp_path))
    assert out["ok"] and out["path"] == str(tmp_path)


def test_an_unreadable_folder_is_reported(tmp_path, monkeypatch):
    def scandir(path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(folders.os, "scandir", scandir)
    out = folders.listing(str(tmp_path))
    assert out == {"ok": False, "error": "could not open: Permission denied"}


def test_an_entry_that_cannot_be_checked_is_skipped(tmp_path, monkeypatch):
    class Entry:
        def __init__(self, name, ok=True):
            self.name, self.ok = name, ok

        def is_dir(self):
            if not self.ok:
                raise OSError("stale handle")
            return True

    monkeypatch.setattr(folders.os, "scandir", lambda p: [Entry("good"), Entry("bad", ok=False)])
    assert [d["name"] for d in folders.listing(str(tmp_path))["dirs"]] == ["good"]


def test_a_huge_folder_is_cut_and_marked(tmp_path, monkeypatch):
    monkeypatch.setattr(folders, "LIST_MAX", 3)
    for i in range(5):
        (tmp_path / f"d{i}").mkdir()
    out = folders.listing(str(tmp_path))
    assert [d["name"] for d in out["dirs"]] == ["d0", "d1", "d2"] and out["truncated"] is True


def test_a_small_folder_is_not_marked_cut(tmp_path):
    (tmp_path / "only").mkdir()
    assert folders.listing(str(tmp_path))["truncated"] is False


# ---------------------------------------------------------------- make_dir


def test_make_dir_trims_the_name(tmp_path):
    out = folders.make_dir(str(tmp_path), "  new folder  ")
    assert out == {"ok": True, "path": str(tmp_path / "new folder")} and (tmp_path / "new folder").is_dir()


@pytest.mark.parametrize("bad", [" ", ".", "a*b", "a?b", 'a"b', "a<b", "a>b", "a|b"])
def test_make_dir_refuses_more_bad_names(tmp_path, bad):
    assert folders.make_dir(str(tmp_path), bad) == {"ok": False, "error": "invalid folder name"}


def test_make_dir_needs_an_existing_parent(tmp_path):
    out = folders.make_dir(str(tmp_path / "missing"), "x")
    assert out == {"ok": False, "error": f"no such folder: {tmp_path / 'missing'}"}


def test_make_dir_reports_a_refused_create(tmp_path, monkeypatch):
    def mkdir(self, *a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "mkdir", mkdir)
    assert folders.make_dir(str(tmp_path), "x") == {"ok": False, "error": "could not create: Permission denied"}


def test_make_dir_error_without_strerror(tmp_path, monkeypatch):
    def mkdir(self, *a, **k):
        raise OSError("disk gone")

    monkeypatch.setattr(Path, "mkdir", mkdir)
    assert folders.make_dir(str(tmp_path), "x") == {"ok": False, "error": "could not create: disk gone"}


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths")
def test_make_dir_expands_a_tilde_parent(fake_home, monkeypatch):
    monkeypatch.setenv("HOME", str(fake_home))
    assert folders.make_dir("~", "fresh") == {"ok": True, "path": str(fake_home / "fresh")}
