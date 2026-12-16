"""Phone app update paths the end-to-end tests miss: an invalid local version file, git failures, a missing or
broken version.json on the branch, an APK that is already current, and the background refresh throttle.

git is replaced with fakes; nothing is fetched.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time

import pytest

from alice.app import phone_apk

# conftest stubs refresh_async out for every test (and resets the throttle); keep the real one for the throttle test.
_REAL_REFRESH_ASYNC = phone_apk.refresh_async


def _install(code, apk=b"PK-old", **extra):
    phone_apk.folder().mkdir(parents=True, exist_ok=True)
    phone_apk.apk_path().write_bytes(apk)
    meta = {"version_code": code, "version_name": f"0.2.{code}", "sha256": hashlib.sha256(apk).hexdigest(), **extra}
    (phone_apk.folder() / "version.json").write_text(json.dumps(meta), encoding="utf-8")


def _fake_git(monkeypatch, fetch=(0, ""), blobs=None):
    calls = []
    monkeypatch.setattr(phone_apk, "_git", lambda args, repo, timeout=60.0: calls.append(args) or fetch)
    monkeypatch.setattr(phone_apk, "_blob", lambda repo, name: (blobs or {}).get(name))
    return calls


# ---------- info ----------

@pytest.mark.parametrize("meta", [[1, 2], {"version_code": 0}, {"version_code": -3}, {}])
def test_info_ignores_a_version_file_without_a_positive_code(meta):
    phone_apk.folder().mkdir(parents=True, exist_ok=True)
    phone_apk.apk_path().write_bytes(b"PK")
    (phone_apk.folder() / "version.json").write_text(json.dumps(meta), encoding="utf-8")
    assert phone_apk.info() is None


def test_info_needs_the_apk_too():
    _install(4)
    phone_apk.apk_path().unlink()
    assert phone_apk.info() is None


def test_info_fills_missing_name_and_hash():
    phone_apk.folder().mkdir(parents=True, exist_ok=True)
    phone_apk.apk_path().write_bytes(b"PK12")
    (phone_apk.folder() / "version.json").write_text('{"version_code": "6"}', encoding="utf-8")
    assert phone_apk.info() == {"version_code": 6, "version_name": "", "size": 4, "sha256": ""}


# ---------- _blob ----------

@pytest.mark.parametrize("err", [OSError("no git"), subprocess.TimeoutExpired("git", 60)])
def test_blob_returns_none_when_git_cannot_run(monkeypatch, tmp_path, err):
    def boom(*a, **kw):
        raise err
    monkeypatch.setattr(subprocess, "run", boom)
    assert phone_apk._blob(tmp_path, "version.json") is None


def test_blob_returns_none_for_a_missing_file(monkeypatch, tmp_path):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 128, b"", b"fatal"))
    assert phone_apk._blob(tmp_path, "version.json") is None


def test_blob_reads_bytes_from_the_separate_ref(monkeypatch, tmp_path):
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, cwd=kw["cwd"])
        return subprocess.CompletedProcess(cmd, 0, b"\x00\xffPK", b"")
    monkeypatch.setattr(subprocess, "run", run)
    assert phone_apk._blob(tmp_path, "ALICE.apk") == b"\x00\xffPK"
    assert seen == {"cmd": ["git", "cat-file", "blob", f"{phone_apk.REF}:ALICE.apk"], "cwd": str(tmp_path)}


def test_git_helper_is_the_updaters(monkeypatch, tmp_path):
    from alice import updater

    monkeypatch.setattr(updater, "_git", lambda args, repo, timeout: (0, f"{args} {timeout}"))
    assert phone_apk._git(["status"], tmp_path, 5) == (0, "['status'] 5")


# ---------- refresh ----------

def test_refresh_outside_a_git_folder_reports_it(monkeypatch):
    from alice import updater

    monkeypatch.setattr(updater, "repo_dir", lambda: None)
    assert phone_apk.refresh(force=True) is None
    assert phone_apk.view()["error_code"] == phone_apk.E_NO_SOURCE
    assert "not running from a git folder" in phone_apk.view()["error"]


def test_refresh_keeps_the_last_line_of_a_failed_fetch(monkeypatch, tmp_path):
    _install(2)
    _fake_git(monkeypatch, fetch=(1, "warning: x\nfatal: could not read from remote\n"))
    assert phone_apk.refresh(force=True, repo=tmp_path)["version_code"] == 2
    assert phone_apk.view()["error"] == "fatal: could not read from remote"


def test_refresh_with_a_silent_failed_fetch(monkeypatch, tmp_path):
    _fake_git(monkeypatch, fetch=(1, ""))
    assert phone_apk.refresh(force=True, repo=tmp_path) is None
    assert phone_apk.view()["error"] == "git fetch failed"


@pytest.mark.parametrize("raw", [None, b"{not json", b"[1, 2]"])
def test_refresh_without_a_usable_version_json(monkeypatch, tmp_path, raw):
    _install(2)
    _fake_git(monkeypatch, blobs={"version.json": raw})
    assert phone_apk.refresh(force=True, repo=tmp_path)["version_code"] == 2
    assert phone_apk.view()["error"] == "no version.json on the android-apk branch"


def test_refresh_does_not_download_when_current(monkeypatch, tmp_path):
    _install(5)
    phone_apk._last["error"] = "old error"
    asked = []
    monkeypatch.setattr(phone_apk, "_git", lambda args, repo, timeout=60.0: (0, ""))
    monkeypatch.setattr(phone_apk, "_blob", lambda repo, name: asked.append(name) or
                        json.dumps({"version_code": 5}).encode())
    assert phone_apk.refresh(force=True, repo=tmp_path)["version_code"] == 5
    assert asked == ["version.json"]  # the APK itself was not read
    assert "error" not in phone_apk.view()


def test_refresh_with_a_missing_apk_blob_keeps_the_old_one(monkeypatch, tmp_path):
    _install(1)
    _fake_git(monkeypatch, blobs={"version.json": json.dumps({"version_code": 2}).encode()})
    assert phone_apk.refresh(force=True, repo=tmp_path)["version_code"] == 1
    assert phone_apk.view()["error"] == "the APK is missing or damaged"


def test_refresh_without_a_hash_on_the_branch_records_one(monkeypatch, tmp_path):
    apk = b"PK-new"
    _fake_git(monkeypatch, blobs={"version.json": json.dumps({"version_code": 3}).encode(), "ALICE.apk": apk})
    got = phone_apk.refresh(force=True, repo=tmp_path)
    assert got["sha256"] == hashlib.sha256(apk).hexdigest()
    assert not list(phone_apk.folder().glob("*.tmp"))


def test_refresh_fetches_into_the_separate_ref(monkeypatch, tmp_path):
    calls = _fake_git(monkeypatch, blobs={})
    phone_apk.refresh(force=True, repo=tmp_path)
    assert calls == [["fetch", "--quiet", "origin", f"+refs/heads/{phone_apk.BRANCH}:{phone_apk.REF}"]]


# ---------- background refresh ----------

def test_refresh_async_is_throttled(monkeypatch):
    started = []
    monkeypatch.setattr(threading, "Thread", lambda **kw: started.append(kw) or type("T", (), {"start": lambda s: None})())
    phone_apk._last["at"] = time.monotonic()
    _REAL_REFRESH_ASYNC()
    assert started == []
    phone_apk._last["at"] = 0.0
    _REAL_REFRESH_ASYNC()
    assert len(started) == 1 and started[0]["target"] is phone_apk.refresh and started[0]["daemon"] is True


def test_view_reports_checking_while_a_fetch_runs():
    with phone_apk._lock:
        assert phone_apk.view()["checking"] is True
    assert phone_apk.view()["checking"] is False
