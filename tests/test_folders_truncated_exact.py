"""The folder picker's listing (alice/app/folders.py) says "truncated" only when subfolders were really left out,
not when a folder has exactly as many subfolders as the cap (files after them don't count either)."""

from __future__ import annotations

from alice.app import folders


def make(tmp_path, n):
    for i in range(n):
        (tmp_path / f"d{i:02}").mkdir()
    (tmp_path / "zz-file.txt").write_text("files don't count")


def test_exactly_the_cap_is_not_truncated(tmp_path, monkeypatch):
    monkeypatch.setattr(folders, "LIST_MAX", 3)
    make(tmp_path, 3)
    out = folders.listing(str(tmp_path))
    assert len(out["dirs"]) == 3 and out["truncated"] is False


def test_one_more_than_the_cap_is_truncated(tmp_path, monkeypatch):
    monkeypatch.setattr(folders, "LIST_MAX", 3)
    make(tmp_path, 4)
    out = folders.listing(str(tmp_path))
    assert [d["name"] for d in out["dirs"]] == ["d00", "d01", "d02"] and out["truncated"] is True

