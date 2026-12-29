"""Small things of the audit of Dec 28 that had no test: search in any letter case, packages of an update, Downloads."""

from __future__ import annotations

import inspect

from alice import timeline, updater
from alice.textkit import plain
from alice.tools import fetch_file


def test_a_search_finds_turkish_letters_in_any_case():
    assert plain("IŞIK İstanbul") == plain("ışık istanbul") == "işik istanbul"
    assert len(plain("İİ")) == 2  # places found in it are places in the text
    assert timeline.snippet("Dün İSTANBUL yağmurluydu", [plain("istanbul")]).startswith("Dün")


def test_an_update_whose_packages_fail_is_rolled_back():
    src = inspect.getsource(updater.apply_update)
    assert "if not install_deps(repo, say)" in src and src.index("install_deps(") < src.index("rollback(") < src.index("smoke_test(")


def test_the_linux_downloads_folder_has_the_desktops_name(tmp_path, monkeypatch):
    (tmp_path / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/İndirilenler"\n', encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(fetch_file.sys, "platform", "linux")
    monkeypatch.setattr("uuid.UUID", lambda *_a: (_ for _ in ()).throw(OSError()))  # as where Windows' call is missing
    assert fetch_file.downloads_dir().name == "İndirilenler"
