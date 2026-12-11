"""A version_code that is not a whole number must not crash the phone app status.

The local version.json and the one on the android-apk branch are both outside ALICE's control (a hand edit, a
broken release). Before the fix, int() raised on them, so info(), view() (the settings page and /api/phone/app)
and refresh() crashed instead of reporting "no app" or an error.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from alice.app import phone_apk

BAD = ['"abc"', '"1.2"', "[3]", '{"n": 1}', "Infinity", "NaN"]


def _local(code_json: str) -> None:
    phone_apk.folder().mkdir(parents=True, exist_ok=True)
    phone_apk.apk_path().write_bytes(b"PK")
    (phone_apk.folder() / "version.json").write_text('{"version_code": %s}' % code_json, encoding="utf-8")


@pytest.mark.parametrize("code", BAD)
def test_info_treats_a_bad_local_code_as_no_app(code):
    _local(code)
    assert phone_apk.info() is None


@pytest.mark.parametrize("code", BAD)
def test_view_still_answers_with_a_bad_local_code(code):
    _local(code)
    assert phone_apk.view()["available"] is False


def _branch(monkeypatch, version_json: bytes, apk: bytes = b"PK-new") -> list[str]:
    asked = []
    monkeypatch.setattr(phone_apk, "_git", lambda args, repo, timeout=60.0: (0, ""))
    blobs = {"version.json": version_json, "ALICE.apk": apk}
    monkeypatch.setattr(phone_apk, "_blob", lambda repo, name: asked.append(name) or blobs[name])
    return asked


@pytest.mark.parametrize("code", BAD)
def test_refresh_keeps_the_installed_app_when_the_branch_code_is_bad(monkeypatch, tmp_path, code):
    phone_apk.folder().mkdir(parents=True, exist_ok=True)
    phone_apk.apk_path().write_bytes(b"PK-old")
    meta = {"version_code": 4, "sha256": hashlib.sha256(b"PK-old").hexdigest()}
    (phone_apk.folder() / "version.json").write_text(json.dumps(meta), encoding="utf-8")
    asked = _branch(monkeypatch, b'{"version_code": %s}' % code.encode())
    assert phone_apk.refresh(force=True, repo=tmp_path)["version_code"] == 4
    assert asked == ["version.json"]
    assert phone_apk.apk_path().read_bytes() == b"PK-old"
    assert "version_code" in phone_apk.view()["error"]


@pytest.mark.parametrize("version_json", [b"{}", b'{"version_code": 0}', b'{"version_code": "x"}'])
def test_refresh_does_not_store_an_apk_it_could_never_offer(monkeypatch, tmp_path, version_json):
    """Without a positive code info() would ignore the download anyway, so nothing is written."""
    _branch(monkeypatch, version_json)
    assert phone_apk.refresh(force=True, repo=tmp_path) is None
    assert not phone_apk.apk_path().exists()
    assert "version_code" in phone_apk.view()["error"]


def test_a_numeric_string_code_still_works(monkeypatch, tmp_path):
    _branch(monkeypatch, b'{"version_code": "7", "version_name": "0.2.7"}')
    got = phone_apk.refresh(force=True, repo=tmp_path)
    assert got["version_code"] == 7 and got["version_name"] == "0.2.7"
