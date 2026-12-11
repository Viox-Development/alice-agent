"""The folder picker (alice/app/folders.py) gets paths and names from the app's request. A null byte or another
control character in them must come back as a normal error, not crash the request."""

from __future__ import annotations

import pytest

from alice.app import folders


@pytest.mark.parametrize("name", ["a\x00b", "tab\there", "line\nbreak", "\x1b[31m"])
def test_make_dir_refuses_control_characters(tmp_path, name):
    assert folders.make_dir(str(tmp_path), name) == {"ok": False, "error": "invalid folder name"}
    assert list(tmp_path.iterdir()) == []


def test_make_dir_with_a_null_byte_in_the_parent(tmp_path):
    out = folders.make_dir(str(tmp_path) + "\x00", "x")
    assert out["ok"] is False and out["error"].startswith("no such folder:")


def test_listing_a_path_with_a_null_byte(tmp_path):
    out = folders.listing(str(tmp_path) + "/a\x00b")
    assert out["ok"] is False and out["error"].startswith("no such folder:")
