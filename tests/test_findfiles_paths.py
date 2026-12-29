"""Paths of the personal file finder that the other find_files tests do not reach: folder lookup, recent shortcuts and
their targets, the downloads and search walks, the tidy plan and the tool's open and tidy actions."""

from __future__ import annotations

import os
import sys
import time
import types
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest

from alice.tools import findfiles as ff
from alice.tools.base import ToolError

NOW = time.time()


def touch(path: Path, age_days: float = 0.0, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    stamp = NOW - age_days * 86400
    os.utime(path, (stamp, stamp))
    return path


def wname(path: Path) -> str:
    """The last part of a Windows path read from a shortcut, on any system."""
    return PureWindowsPath(str(path)).name


def ctx(tmp_path):
    return SimpleNamespace(cwd=tmp_path, resolve=lambda value: (tmp_path / value).resolve())


# folders


def test_home_prefers_userprofile(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert ff.home() == tmp_path
    monkeypatch.delenv("USERPROFILE")
    assert ff.home() == Path.home()


def test_downloads_dir_uses_home_downloads_when_it_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "home", lambda: tmp_path)
    (tmp_path / "Downloads").mkdir()
    assert ff.downloads_dir() == tmp_path / "Downloads"


def test_downloads_dir_falls_back_to_the_known_folder(tmp_path, monkeypatch):
    from alice.tools import fetch_file

    monkeypatch.setattr(ff, "home", lambda: tmp_path)
    monkeypatch.setattr(fetch_file, "downloads_dir", lambda: tmp_path / "D:" / "İndirilenler")
    assert ff.downloads_dir() == tmp_path / "D:" / "İndirilenler"


def test_search_roots_keeps_existing_folders_and_onedrive(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "home", lambda: tmp_path)
    for name in ("Desktop", "Downloads", "OneDrive - Okul", "OneDrive"):
        (tmp_path / name).mkdir()
    (tmp_path / "OneDrive.txt").write_text("", encoding="utf-8")
    roots = ff.search_roots()
    assert roots[:2] == [tmp_path / "Desktop", tmp_path / "Downloads"]
    assert set(roots[2:]) == {tmp_path / "OneDrive - Okul", tmp_path / "OneDrive"}


# small helpers


@pytest.mark.parametrize(
    "name, kind",
    [("a.PDF", "pdf"), ("b.xlsx", "excel"), ("c.HEIC", "resim"), ("d.7z", "arşiv"), ("e", ""), ("f.xyz", "")],
)
def test_kind_of(name, kind):
    assert ff.kind_of(Path(name)) == kind


def test_since_with_no_days_is_the_beginning():
    assert ff._since(None) == 0.0 and ff._since(0) == 0.0
    assert abs(ff._since(2) - (time.time() - 2 * 86400)) < 5


def test_fmt_sizes_and_a_missing_file(tmp_path):
    small = touch(tmp_path / "s.txt", data=b"x" * 3000)
    big = touch(tmp_path / "b.bin", data=b"x" * (3 * 2**20 + 1))
    assert ff._fmt(small, NOW).split(" | ")[1] == "2 KB"
    assert ff._fmt(big, NOW).split(" | ")[1] == "3.0 MB"
    line = ff._fmt(tmp_path / "gone.txt", NOW)
    assert line.split(" | ")[1:] == ["0 KB", str(tmp_path / "gone.txt")]


# recent


def lnk(folder: Path, name: str, target: str | None, age_days: float = 0.0) -> Path:
    data = b"\x4c\x00\x00\x00junk" + (target.encode("latin-1") + b"\x00more" if target else b"no path here")
    return touch(folder / name, age_days, data)


def test_recent_without_a_folder(tmp_path):
    assert ff.recent(folder=tmp_path / "missing") == []


def test_recent_uses_the_appdata_folder_by_default(tmp_path, monkeypatch):
    recent = tmp_path / "Microsoft" / "Windows" / "Recent"
    lnk(recent, "staj.pdf.lnk", "C:\\Users\\h\\staj.pdf")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(ff.sys, "platform", "linux")
    assert [wname(p) for p, _ in ff.recent()] == ["staj.pdf"]


def test_recent_filters_by_age_query_kind_and_extension(tmp_path, monkeypatch):
    monkeypatch.setattr(ff.sys, "platform", "linux")
    lnk(tmp_path, "staj mektup.pdf.lnk", "C:\\Belgeler\\staj mektup.pdf", age_days=1)
    lnk(tmp_path, "eski staj.pdf.lnk", "C:\\Belgeler\\eski staj.pdf", age_days=30)
    lnk(tmp_path, "staj notu.docx.lnk", "C:\\Belgeler\\staj notu.docx", age_days=2)
    lnk(tmp_path, "Belgeler.lnk", "C:\\Belgeler", age_days=0)  # a folder: no extension, skipped
    lnk(tmp_path, "tahmin.xlsx.lnk", None, age_days=0)  # no path in the file: guessed from the name
    (tmp_path / "not a shortcut.txt").write_text("", encoding="utf-8")
    got = ff.recent("staj", "pdf", days=8, folder=tmp_path)
    assert [str(p) for p, _ in got] == ["C:\\Belgeler\\staj mektup.pdf"]
    assert [wname(p) for p, _ in ff.recent(folder=tmp_path)] == [
        "tahmin.xlsx",
        "staj mektup.pdf",
        "staj notu.docx",
        "eski staj.pdf",
    ]
    assert len(ff.recent(folder=tmp_path, limit=2)) == 2


def test_recent_keeps_the_unicode_name_from_the_shortcut(tmp_path, monkeypatch):
    real = tmp_path / "real"
    touch(real / "Ödev 😀.pdf")
    link = touch(tmp_path / "links" / "Ödev 😀.pdf.lnk")
    monkeypatch.setattr(ff, "_lnk_target", lambda p: real / "?dev ?.pdf")
    assert ff.recent(folder=link.parent) == [(real / "Ödev 😀.pdf", link.stat().st_mtime)]


def test_recent_keeps_a_question_mark_name_when_no_unicode_file_exists(tmp_path, monkeypatch):
    link = touch(tmp_path / "links" / "Ödev.pdf.lnk")
    monkeypatch.setattr(ff, "_lnk_target", lambda p: tmp_path / "?dev.pdf")
    assert [p for p, _ in ff.recent(folder=link.parent)] == [tmp_path / "?dev.pdf"]


def test_recent_skips_a_shortcut_that_cannot_be_read(tmp_path, monkeypatch):
    touch(tmp_path / "a.pdf.lnk")
    real_stat = type(tmp_path).stat

    def broken(self, *a, **k):
        if self.suffix == ".lnk":
            raise PermissionError(self)
        return real_stat(self, *a, **k)

    monkeypatch.setattr(type(tmp_path), "stat", broken)
    assert ff.recent(folder=tmp_path) == []


# _lnk_target


def test_lnk_target_reads_the_local_path_from_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(ff.sys, "platform", "linux")
    link = lnk(tmp_path, "x.lnk", "D:\\Proje\\rapor.docx")
    assert ff._lnk_target(link) == Path("D:\\Proje\\rapor.docx")
    assert ff._lnk_target(lnk(tmp_path, "y.lnk", None)) is None
    assert ff._lnk_target(tmp_path / "missing.lnk") is None


def fake_win32(monkeypatch, target=None, error=None):
    shell = SimpleNamespace(CreateShortcut=lambda path: SimpleNamespace(TargetPath=target))

    def dispatch(name):
        assert name == "WScript.Shell"
        if error:
            raise error
        return shell

    client = types.ModuleType("win32com.client")
    client.Dispatch = dispatch
    pkg = types.ModuleType("win32com")
    pkg.client = client
    monkeypatch.setitem(sys.modules, "win32com", pkg)
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    monkeypatch.setattr(ff.sys, "platform", "win32")


def test_lnk_target_asks_the_windows_shell_first(tmp_path, monkeypatch):
    fake_win32(monkeypatch, target="C:\\Kullanıcılar\\Ödev.pdf")
    assert ff._lnk_target(tmp_path / "anything.lnk") == Path("C:\\Kullanıcılar\\Ödev.pdf")


@pytest.mark.parametrize("target, error", [("", None), (None, RuntimeError("no pywin32"))])
def test_lnk_target_reads_the_file_when_the_shell_gives_nothing(target, error, tmp_path, monkeypatch):
    # Off Windows there is no "mbcs" codec, so this also walks the latin-1 fallback.
    link = lnk(tmp_path, "x.lnk", "C:\\a\\b.txt")
    fake_win32(monkeypatch, target=target, error=error)
    assert ff._lnk_target(link) == Path("C:\\a\\b.txt")


# downloads


def test_downloads_filters_and_sorts(tmp_path):
    touch(tmp_path / "staj.pdf", 1)
    touch(tmp_path / "Belgeler" / "staj eski.pdf", 20)
    touch(tmp_path / "foto.png", 0)
    (tmp_path / "boş klasör").mkdir()
    assert [p.name for p, _ in ff.downloads(folder=tmp_path)] == ["foto.png", "staj.pdf", "staj eski.pdf"]
    assert [p.name for p, _ in ff.downloads("staj", days=8, folder=tmp_path)] == ["staj.pdf"]
    assert [p.name for p, _ in ff.downloads(kind="resim", folder=tmp_path)] == ["foto.png"]
    assert len(ff.downloads(folder=tmp_path, limit=1)) == 1


def test_downloads_without_a_folder(tmp_path):
    assert ff.downloads(folder=tmp_path / "missing") == []


def test_downloads_uses_the_downloads_folder_by_default(tmp_path, monkeypatch):
    touch(tmp_path / "a.zip")
    monkeypatch.setattr(ff, "downloads_dir", lambda: tmp_path)
    assert [p.name for p, _ in ff.downloads()] == ["a.zip"]


def test_downloads_skips_a_file_that_cannot_be_read(tmp_path, monkeypatch):
    touch(tmp_path / "a.pdf")
    real_is_file = type(tmp_path).is_file

    def broken(self):
        if self.name == "a.pdf":
            raise PermissionError(self)
        return real_is_file(self)

    monkeypatch.setattr(type(tmp_path), "is_file", broken)
    assert ff.downloads(folder=tmp_path) == []


# search


def test_search_skips_hidden_and_tool_folders_and_respects_depth(tmp_path):
    touch(tmp_path / "staj.pdf")
    touch(tmp_path / "a" / "b" / "staj derin.pdf")
    touch(tmp_path / "node_modules" / "staj.pdf")
    touch(tmp_path / ".gizli" / "staj.pdf")
    touch(tmp_path / "AppData" / "staj.pdf")
    names = sorted(p.name for p, _ in ff.search("staj", roots=[tmp_path]))
    assert names == ["staj derin.pdf", "staj.pdf"]
    assert [p.name for p, _ in ff.search("staj", roots=[tmp_path], max_depth=1)] == ["staj.pdf"]


def test_search_filters_by_days_kind_and_limit(tmp_path):
    touch(tmp_path / "yeni.pdf", 1)
    touch(tmp_path / "eski.pdf", 30)
    touch(tmp_path / "yeni.txt", 1)
    assert [p.name for p, _ in ff.search(kind="pdf", days=8, roots=[tmp_path])] == ["yeni.pdf"]
    assert len(ff.search(roots=[tmp_path], limit=2)) == 2


def test_search_uses_the_personal_folders_by_default(tmp_path, monkeypatch):
    touch(tmp_path / "x.pdf")
    monkeypatch.setattr(ff, "search_roots", lambda: [tmp_path])
    assert [p.name for p, _ in ff.search("x")] == ["x.pdf"]


def test_search_stops_when_the_time_budget_runs_out(tmp_path):
    touch(tmp_path / "x.pdf")
    assert ff.search(roots=[tmp_path], budget=-1) == []


def test_search_skips_a_file_that_vanishes(tmp_path, monkeypatch):
    touch(tmp_path / "x.pdf")
    real_stat = type(tmp_path).stat

    def gone(self, *a, **k):
        if self.name == "x.pdf":
            raise FileNotFoundError(self)
        return real_stat(self, *a, **k)

    monkeypatch.setattr(type(tmp_path), "stat", gone)
    assert ff.search(roots=[tmp_path]) == []


# tidy_plan


def test_tidy_plan_sorts_old_known_files_and_avoids_name_clashes(tmp_path):
    touch(tmp_path / "a.pdf", 3)
    touch(tmp_path / "b.PDF", 3)
    touch(tmp_path / "Belgeler" / "a.pdf", 3)  # already there
    touch(tmp_path / "foto.jpg", 3)
    touch(tmp_path / "yeni.pdf", 0)  # still downloading, maybe
    touch(tmp_path / "x.crdownload", 3)
    touch(tmp_path / "kod.py", 3)  # no tidy folder for code
    (tmp_path / "Klasör").mkdir()
    plan = {src.name: dest.relative_to(tmp_path).as_posix() for src, dest in ff.tidy_plan(tmp_path)}
    assert plan == {"a.pdf": "Belgeler/a (1).pdf", "b.PDF": "Belgeler/b.PDF", "foto.jpg": "Resimler/foto.jpg"}


def test_tidy_plan_two_files_never_target_the_same_name(tmp_path):
    touch(tmp_path / "a.pdf", 3)
    touch(tmp_path / "a (1).pdf", 3)
    touch(tmp_path / "Belgeler" / "a.pdf", 3)
    dests = [d.name for _, d in ff.tidy_plan(tmp_path)]
    assert len(dests) == len(set(dests)) == 2


def test_tidy_plan_without_a_folder_and_by_default(tmp_path, monkeypatch):
    assert ff.tidy_plan(tmp_path / "missing") == []
    touch(tmp_path / "a.mp3", 3)
    monkeypatch.setattr(ff, "downloads_dir", lambda: tmp_path)
    assert [d.parent.name for _, d in ff.tidy_plan()] == ["Sesler"]


def test_tidy_plan_skips_a_file_that_cannot_be_read(tmp_path, monkeypatch):
    touch(tmp_path / "a.pdf", 3)
    real_is_file = type(tmp_path).is_file

    def broken(self):
        if self.name == "a.pdf":
            raise PermissionError(self)
        return real_is_file(self)

    monkeypatch.setattr(type(tmp_path), "is_file", broken)
    assert ff.tidy_plan(tmp_path) == []


# the tool


@pytest.mark.parametrize(
    "args, risk",
    [
        ({"action": "tidy", "apply": True}, "write"),
        ({"action": "tidy"}, "read"),
        ({"action": "open"}, "computer"),
        ({"action": "search"}, "read"),
    ],
)
def test_risk_for(args, risk):
    from alice.tools import base

    assert ff.FindFiles().risk_for(args) == {"write": base.WRITE, "read": base.READ, "computer": base.COMPUTER}[risk]


def test_open_needs_an_existing_path(tmp_path):
    with pytest.raises(ToolError, match="open needs path"):
        ff.FindFiles().run(ctx(tmp_path), "open")
    with pytest.raises(ToolError, match="no such file"):
        ff.FindFiles().run(ctx(tmp_path), "open", path="nope.pdf")


@pytest.mark.parametrize("platform, program", [("linux", "xdg-open"), ("darwin", "open")])
def test_open_uses_the_desktop_opener(platform, program, tmp_path, monkeypatch):
    import subprocess

    touch(tmp_path / "rapor.pdf")
    started = []
    monkeypatch.setattr(ff.sys, "platform", platform)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd: started.append(cmd))
    res = ff.FindFiles().run(ctx(tmp_path), "open", path="rapor.pdf")
    assert res.text == "opened: rapor.pdf" and started == [[program, str((tmp_path / "rapor.pdf").resolve())]]


def test_open_on_windows_uses_startfile(tmp_path, monkeypatch):
    touch(tmp_path / "rapor.pdf")
    started = []
    monkeypatch.setattr(ff.sys, "platform", "win32")
    monkeypatch.setattr(ff.os, "startfile", started.append, raising=False)
    assert ff.FindFiles().run(ctx(tmp_path), "open", path="rapor.pdf").text == "opened: rapor.pdf"
    assert started == [str((tmp_path / "rapor.pdf").resolve())]


def test_tidy_with_nothing_to_move(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "downloads_dir", lambda: tmp_path)
    assert ff.FindFiles().run(ctx(tmp_path), "tidy").text == "Downloads is already tidy (no files to move)"


def test_tidy_shows_the_plan_then_moves(tmp_path, monkeypatch):
    for name in ("a.pdf", "b.docx", "c.png"):
        touch(tmp_path / name, 3)
    monkeypatch.setattr(ff, "downloads_dir", lambda: tmp_path)
    shown = ff.FindFiles().run(ctx(tmp_path), "tidy").text
    assert shown.startswith("3 files will be moved: Belgeler 2, Resimler 1.") and (tmp_path / "a.pdf").exists()
    done = ff.FindFiles().run(ctx(tmp_path), "tidy", apply=True).text
    assert done == "3 files moved (Belgeler 2, Resimler 1); they are in subfolders inside Downloads."
    assert (tmp_path / "Belgeler" / "a.pdf").exists() and (tmp_path / "Resimler" / "c.png").exists()


def test_tidy_skips_a_target_made_meanwhile_and_a_failed_move(tmp_path, monkeypatch):
    src_a, src_b = touch(tmp_path / "a.pdf", 3), touch(tmp_path / "b.pdf", 3)
    dest_a, dest_b = tmp_path / "Belgeler" / "a.pdf", tmp_path / "Belgeler" / "b.pdf"

    def plan():
        touch(dest_a)  # appears between planning and moving
        return [(src_a, dest_a), (src_b, dest_b)]

    monkeypatch.setattr(ff, "tidy_plan", plan)

    def no_move(src, dest):
        raise OSError("in use")

    monkeypatch.setattr(ff.shutil, "move", no_move)
    assert ff.FindFiles().run(ctx(tmp_path), "tidy", apply=True).text.startswith("0 files moved.\n2 NOT moved: ")
    assert src_a.exists() and src_b.exists()


def test_unknown_action(tmp_path):
    with pytest.raises(ToolError, match="unknown action: delete"):
        ff.FindFiles().run(ctx(tmp_path), "delete")


def test_downloads_action_with_no_hits_says_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "downloads", lambda q, k, d, cut=None: [])
    monkeypatch.setattr(ff, "search", pytest.fail)  # only recent falls back to search
    assert ff.FindFiles().run(ctx(tmp_path), "downloads", "x").text == "not found"
