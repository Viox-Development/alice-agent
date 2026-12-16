"""Phone app update over HTTPS (#1102): the PC reads the android-apk branch without git, keeps one signing key,
answers the phone within the relay's time limit and lets a broken download continue (Range)."""

from __future__ import annotations

import hashlib
import json
import threading
import time

import httpx
import pytest

from alice.app import phone_apk
from tests.apk_fakes import signed_apk

COMMIT = "85613f17d19319dec5dcc9a6952b3c5e502591b2"
# conftest replaces _from_github for every test (no network); this is the real one.
_REAL_FROM_GITHUB = phone_apk._from_github


def _real_from_github():
    return _REAL_FROM_GITHUB()


def _install(code, apk):
    phone_apk.folder().mkdir(parents=True, exist_ok=True)
    phone_apk.apk_path().write_bytes(apk)
    meta = {"version_code": code, "version_name": f"0.2.{code}", "sha256": hashlib.sha256(apk).hexdigest()}
    (phone_apk.folder() / "version.json").write_text(json.dumps(meta), encoding="utf-8")


def _github(monkeypatch, code, apk, sha=None):
    meta = {"version_code": code, "version_name": f"0.2.{code}",
            "sha256": sha if sha is not None else hashlib.sha256(apk).hexdigest()}
    asked = []

    def apk_fn():
        asked.append("apk")
        return apk

    monkeypatch.setattr(phone_apk, "_from_github", lambda: (phone_apk._Source(meta, apk_fn), ""))
    return asked


# ---------- refresh from GitHub ----------

def test_refresh_needs_no_git_checkout(monkeypatch):
    from alice import updater

    monkeypatch.setattr(updater, "repo_dir", lambda: None)  # an ALICE-Setup.exe install: no .git
    apk = signed_apk(b"key", b"v67")
    _github(monkeypatch, 67, apk)
    assert phone_apk.refresh(force=True)["version_code"] == 67
    assert phone_apk.apk_path().read_bytes() == apk
    assert "error" not in phone_apk.view()


def test_refresh_skips_the_download_when_current(monkeypatch):
    _install(67, signed_apk(b"key"))
    asked = _github(monkeypatch, 67, signed_apk(b"key", b"other"))
    assert phone_apk.refresh(force=True)["version_code"] == 67
    assert asked == []


def test_refresh_refuses_an_apk_signed_by_another_key(monkeypatch):
    old = signed_apk(b"key", b"v66")
    _install(66, old)
    _github(monkeypatch, 67, signed_apk(b"another-key", b"v67"))
    assert phone_apk.refresh(force=True)["version_code"] == 66
    assert phone_apk.apk_path().read_bytes() == old
    assert phone_apk.view()["error_code"] == phone_apk.E_SIGNER


def test_refresh_refuses_an_unsigned_apk_over_a_signed_one(monkeypatch):
    _install(66, signed_apk(b"key"))
    _github(monkeypatch, 67, b"PK-not-signed")
    assert phone_apk.refresh(force=True)["version_code"] == 66
    assert phone_apk.view()["error_code"] == phone_apk.E_SIGNER


def test_refresh_reports_a_damaged_download(monkeypatch):
    _github(monkeypatch, 67, signed_apk(b"key"), sha="0" * 64)
    assert phone_apk.refresh(force=True) is None
    assert phone_apk.view()["error_code"] == phone_apk.E_DAMAGED


def test_refresh_reports_github_unreachable_without_trying_git(monkeypatch):
    from alice import updater

    monkeypatch.setattr(phone_apk, "_from_github", lambda: (None, "could not reach GitHub (ConnectError)"))
    monkeypatch.setattr(updater, "repo_dir", lambda: pytest.fail("git must not be needed"))
    phone_apk.refresh(force=True)
    view = phone_apk.view()
    assert view["error_code"] == phone_apk.E_FETCH and "could not reach GitHub" in view["error"]


def test_refresh_falls_back_to_git_for_a_private_fork(monkeypatch, tmp_path):
    from alice import updater

    apk = b"PK-from-git"
    meta = {"version_code": 9, "sha256": hashlib.sha256(apk).hexdigest()}
    monkeypatch.setattr(updater, "repo_dir", lambda: tmp_path)
    monkeypatch.setattr(phone_apk, "_git", lambda args, repo, timeout=60.0: (0, ""))
    monkeypatch.setattr(phone_apk, "_blob", lambda repo, name: {"version.json": json.dumps(meta).encode(),
                                                                 "ALICE.apk": apk}[name])
    assert phone_apk.refresh(force=True)["version_code"] == 9  # conftest: GitHub serves nothing here


# ---------- reading the branch over HTTPS ----------

class _Resp:
    def __init__(self, status, body=b""):
        self.status_code, self.content = status, body
        self.text = body.decode()


def _fake_get(monkeypatch, answers):
    seen = []

    def get(url, timeout=15.0, accept=""):
        seen.append(url)
        for prefix, resp in answers:
            if url.startswith(prefix):
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise AssertionError(url)

    monkeypatch.setattr(phone_apk, "_get", get)
    return seen


def test_from_github_pins_the_branch_commit(monkeypatch):
    seen = _fake_get(monkeypatch, [
        (f"{phone_apk.API}/", _Resp(200, COMMIT.encode() + b"\n")),
        (f"{phone_apk.RAW}/", _Resp(200, b'{"version_code": 67, "sha256": "ab"}')),
    ])
    got = []
    monkeypatch.setattr(phone_apk, "_download", lambda url: got.append(url) or b"apk")
    src, err = _real_from_github()
    assert err == "" and src.meta["version_code"] == 67
    assert seen[1] == f"{phone_apk.RAW}/Viox-Development/alice-agent/{COMMIT}/version.json"
    assert src.apk() == b"apk" and got == [f"{phone_apk.RAW}/Viox-Development/alice-agent/{COMMIT}/ALICE.apk"]


def test_from_github_uses_the_branch_name_when_the_api_is_rate_limited(monkeypatch):
    seen = _fake_get(monkeypatch, [
        (f"{phone_apk.API}/", _Resp(403, b"rate limited")),
        (f"{phone_apk.RAW}/", _Resp(200, b'{"version_code": 67}')),
    ])
    src, err = _real_from_github()
    assert src is not None and err == ""
    assert seen[1].startswith(f"{phone_apk.RAW}/Viox-Development/alice-agent/android-apk/version.json?t=")


def test_from_github_says_nothing_when_github_does_not_serve_it(monkeypatch):
    _fake_get(monkeypatch, [(f"{phone_apk.API}/", _Resp(404)), (f"{phone_apk.RAW}/", _Resp(404))])
    assert _real_from_github() == (None, "")  # a private fork: refresh tries git


def test_from_github_reports_network_failures(monkeypatch):
    _fake_get(monkeypatch, [(f"{phone_apk.API}/", httpx.ConnectError("down")),
                            (f"{phone_apk.RAW}/", httpx.ConnectError("down"))])
    assert _real_from_github() == (None, "could not reach GitHub (ConnectError)")
    _fake_get(monkeypatch, [(f"{phone_apk.API}/", _Resp(500)), (f"{phone_apk.RAW}/", _Resp(500))])
    assert _real_from_github() == (None, "GitHub answered 500")


def test_download_retries_once_and_caps_the_size(monkeypatch):
    calls = []

    class Stream:
        def __init__(self, chunks, status=200):
            self.chunks, self.status_code = chunks, status

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_bytes(self, n):
            yield from self.chunks

    answers = [httpx.ReadTimeout("slow"), Stream([b"PK", b"ok"])]

    def stream(method, url, **kw):
        calls.append(url)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr(phone_apk.time, "sleep", lambda s: None)
    assert phone_apk._download("https://x/ALICE.apk") == b"PKok" and len(calls) == 2
    monkeypatch.setattr(phone_apk, "MAX_APK", 3)
    answers[:] = [Stream([b"PK", b"too-big"])]
    assert phone_apk._download("https://x/ALICE.apk") is None
    answers[:] = [Stream([], status=404)]
    assert phone_apk._download("https://x/ALICE.apk") is None


# ---------- the phone's check and download ----------

def test_refresh_wait_answers_in_time_while_the_download_goes_on(monkeypatch):
    release = threading.Event()

    def slow_refresh(force=False, repo=None):
        with phone_apk._lock:
            release.wait(5)

    monkeypatch.setattr(phone_apk, "refresh", slow_refresh)
    monkeypatch.setattr(phone_apk, "_job", None)
    start = time.monotonic()
    view = phone_apk.refresh_wait(0.2)
    assert time.monotonic() - start < 2
    assert view["checking"] is True and view["available"] is False
    release.set()
    phone_apk._job.join(2)
    assert phone_apk.view()["checking"] is False


def test_refresh_wait_shares_one_refresh_between_phones(monkeypatch):
    runs = []
    release = threading.Event()

    def slow_refresh(force=False, repo=None):
        runs.append(1)
        release.wait(5)

    monkeypatch.setattr(phone_apk, "refresh", slow_refresh)
    monkeypatch.setattr(phone_apk, "_job", None)
    phone_apk.refresh_wait(0.05)
    phone_apk.refresh_wait(0.05)
    release.set()
    phone_apk._job.join(2)
    assert runs == [1]


def test_read_part_whole_and_ranges():
    assert phone_apk.read_part(None) is None
    _install(5, b"0123456789")
    assert phone_apk.read_part(None) == (200, b"0123456789", {"Accept-Ranges": "bytes"})
    assert phone_apk.read_part("bytes=4-") == (206, b"456789", {"Accept-Ranges": "bytes", "Content-Range": "bytes 4-9/10"})
    assert phone_apk.read_part("bytes=2-3")[1] == b"23"
    assert phone_apk.read_part("bytes=8-99")[2]["Content-Range"] == "bytes 8-9/10"
    assert phone_apk.read_part("bytes=10-") == (416, b"", {"Accept-Ranges": "bytes", "Content-Range": "bytes */10"})
    assert phone_apk.read_part("items=1-")[0] == 200  # not a byte range: the whole file
