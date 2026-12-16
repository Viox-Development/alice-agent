"""Latest version of the phone app (Android): downloaded by the PC, served to the phone over the local network.

CI (.github/workflows/android.yml) places the APK and version info into the "android-apk" branch of the repo
on each release (single commit, overwritten each time). ALICE fetches this branch periodically and stores it under
~/.alice/phone/; the app on the phone queries the version via /api/phone/app, and if it is newer, downloads it from
/api/phone/app.apk and updates itself. (The phone app can also read the branch from GitHub itself when the PC can't
help: android/.../Updater.java.)

Where the branch comes from: first over plain HTTPS (the repo is public), which needs no git and no GitHub login.
That matters: ALICE-Setup.exe installs have no git checkout at all, and those PCs never got a phone update while
this only used `git fetch` (#1102). git stays as the fallback for a private fork.

Every new APK is checked against its SHA-256 and against the key that signed the one already here: Android refuses an
update signed by another key, so such an APK is never handed to a phone.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from alice.config import alice_home

BRANCH = "android-apk"
REF = "refs/alice/android-apk"  # separate ref so it does not mix into the user's branch list
EVERY = 30 * 60.0  # seconds: will not be fetched more frequently than this
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
MAX_APK = 64 * 2**20  # bytes: the APK is ~2.5 MB; anything near this is not ours
# The phone's check waits this long for a refresh, then gets an answer with "checking": the relay server gives up on a
# request after 45 s (relay/src/index.js), and a phone away from home asked through it got only "504" (#1102).
WAIT = 25.0
_lock = threading.Lock()
_last: dict[str, Any] = {"at": 0.0, "error": ""}
_job: threading.Thread | None = None
_job_lock = threading.Lock()

# Why a refresh failed, as a stable code the phone app turns into its own words (strings.xml): the English "error"
# next to it is for logs and the PC's settings page.
E_NO_SOURCE = "no_source"        # no HTTPS answer and no git checkout to fetch with
E_FETCH = "fetch_failed"         # GitHub could not be reached, or git fetch failed
E_NO_VERSION = "no_version"      # the branch has no usable version.json
E_DAMAGED = "damaged"            # the APK is missing, too big, or does not match its checksum
E_SIGNER = "signer_changed"      # signed by another key than the APK phones have: Android would refuse it


class _Source(NamedTuple):
    meta: dict[str, Any] | None  # None: the branch has no readable version.json
    apk: Callable[[], bytes | None]  # downloads the APK only when it is needed


def folder() -> Path:
    return alice_home() / "phone"


def apk_path() -> Path:
    return folder() / "ALICE.apk"


def _code(meta: dict[str, Any]) -> int:
    """version_code as an int, or 0 when it is missing or not a whole number (the file comes from disk or a branch)."""
    try:
        return int(meta.get("version_code") or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def info() -> dict[str, Any] | None:
    """Version of the APK on the PC: {"version_code", "version_name", "size", "sha256"} or None."""
    try:
        meta = json.loads((folder() / "version.json").read_text(encoding="utf-8"))
        size = apk_path().stat().st_size
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict) or _code(meta) <= 0:
        return None
    return {"version_code": _code(meta), "version_name": str(meta.get("version_name") or ""),
            "size": size, "sha256": str(meta.get("sha256") or "")}


def _git(args: list[str], repo: Path, timeout: float = 60.0) -> tuple[int, str]:
    from alice.updater import _git as git

    return git(args, repo, timeout)


def _blob(repo: Path, name: str) -> bytes | None:
    """Bytes of the file at REF (read directly so git cat-file does not corrupt non-text content)."""
    import subprocess

    from alice.updater import NO_WINDOW
    try:
        r = subprocess.run(["git", "cat-file", "blob", f"{REF}:{name}"], cwd=str(repo), capture_output=True,
                           timeout=60, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _meta(raw: bytes | None) -> dict[str, Any] | None:
    try:
        meta = json.loads(raw or b"")
    except ValueError:
        return None
    return meta if isinstance(meta, dict) else None


def _get(url: str, timeout: float = 15.0, accept: str = "") -> Any:
    import httpx

    headers = {"User-Agent": "alice-phone-apk", **({"Accept": accept} if accept else {})}
    return httpx.get(url, timeout=timeout, follow_redirects=True, headers=headers)


def _download(url: str) -> bytes | None:
    """The APK from GitHub, streamed with a size cap; one retry, since a dropped connection is the common failure."""
    import httpx

    for attempt in range(2):
        try:
            with httpx.stream("GET", url, timeout=60.0, follow_redirects=True,
                              headers={"User-Agent": "alice-phone-apk"}) as r:
                if r.status_code != 200:
                    return None
                buf = bytearray()
                for chunk in r.iter_bytes(1 << 16):
                    buf += chunk
                    if len(buf) > MAX_APK:
                        return None
                return bytes(buf)
        except httpx.HTTPError:
            if attempt:
                return None
            time.sleep(2)
    return None


def _from_github() -> tuple[_Source | None, str]:
    """The branch over HTTPS: (source, "") or (None, why). (None, "") means GitHub doesn't serve it (a private fork):
    try git instead."""
    import httpx

    from alice.updater import REPO

    # Read the branch at its exact commit: raw.githubusercontent.com caches a branch name for minutes, and a cached
    # version.json next to a fresh APK (or the other way round) would fail the checksum.
    ref = BRANCH
    try:
        r = _get(f"{API}/repos/{REPO}/commits/{BRANCH}", accept="application/vnd.github.sha")
        if r.status_code == 200 and re.fullmatch(r"[0-9a-f]{40}", r.text.strip()):
            ref = r.text.strip()
    except httpx.HTTPError:
        pass  # rate limited or unreachable: the branch name works too, the raw request below says which
    bust = f"?t={int(time.time())}" if ref == BRANCH else ""
    try:
        r = _get(f"{RAW}/{REPO}/{ref}/version.json{bust}")
    except httpx.HTTPError as e:
        return None, f"could not reach GitHub ({type(e).__name__})"
    if r.status_code == 404:
        return None, ""
    if r.status_code != 200:
        return None, f"GitHub answered {r.status_code}"
    meta = _meta(r.content)
    if meta is None:
        return None, ""
    return _Source(meta, lambda: _download(f"{RAW}/{REPO}/{ref}/ALICE.apk{bust}")), ""


def _from_git(repo: Path) -> tuple[_Source | None, str]:
    code, out = _git(["fetch", "--quiet", "origin", f"+refs/heads/{BRANCH}:{REF}"], repo)
    if code != 0:
        return None, (out.strip().splitlines() or ["git fetch failed"])[-1]
    return _Source(_meta(_blob(repo, "version.json")), lambda: _blob(repo, "ALICE.apk")), ""


def _fail(code: str, error: str) -> None:
    _last["code"], _last["error"] = code, error


def _signer_ok(apk: bytes) -> bool:
    """False when the APK phones have now is signed and the new one is not signed by the same key."""
    from alice.app import apk_cert

    try:
        old = apk_cert.signer_sha256(apk_path())
    except (OSError, apk_cert.NotSigned):
        return True  # nothing (readable) here yet: Android checks it against the installed app anyway
    try:
        return apk_cert.signer_sha256(apk) == old
    except apk_cert.NotSigned:
        return False


def refresh(force: bool = False, repo: Path | None = None) -> dict[str, Any] | None:
    """Fetch the android-apk branch; replace if there is a newer APK. Returns the version on the PC."""
    from alice.updater import repo_dir

    with _lock:
        if not force and time.monotonic() - _last["at"] < EVERY and _last["at"]:
            return info()
        _last["at"] = time.monotonic()
        src, err = (None, "") if repo is not None else _from_github()
        if src is None and not err:
            repo = repo or repo_dir()
            if repo is None:
                _fail(E_NO_SOURCE, "GitHub doesn't serve the phone app and ALICE is not running from a git folder")
                return info()
            src, err = _from_git(repo)
        if src is None:
            _fail(E_FETCH, err)
            return info()
        meta = src.meta
        if meta is None:
            _fail(E_NO_VERSION, "no version.json on the android-apk branch")
            return info()
        if _code(meta) <= 0:
            _fail(E_NO_VERSION, "the version.json on the android-apk branch has no valid version_code")
            return info()
        cur = info()
        if cur and cur["version_code"] >= _code(meta):
            _fail("", "")
            return cur
        apk = src.apk()
        if not apk or (meta.get("sha256") and hashlib.sha256(apk).hexdigest() != meta["sha256"]):
            _fail(E_DAMAGED, "the APK is missing or damaged")
            return cur
        if not _signer_ok(apk):
            _fail(E_SIGNER, "the new APK is signed with another key than the current one; phones would refuse it")
            return cur
        meta["sha256"] = hashlib.sha256(apk).hexdigest()
        folder().mkdir(parents=True, exist_ok=True)
        tmp = apk_path().with_suffix(".tmp")
        tmp.write_bytes(apk)
        tmp.replace(apk_path())
        (folder() / "version.json").write_text(json.dumps(meta), encoding="utf-8")
        _fail("", "")
        return info()


def refresh_async() -> None:
    if time.monotonic() - _last["at"] < EVERY and _last["at"]:
        return
    threading.Thread(target=refresh, daemon=True, name="phone-apk").start()


def refresh_wait(wait: float = WAIT) -> dict[str, Any]:
    """A forced refresh for the phone's own check: waits up to `wait` seconds, then answers with what is here and
    "checking": true, and the download goes on. One refresh at a time however many phones ask."""
    global _job
    with _job_lock:
        if _job is None or not _job.is_alive():
            _job = threading.Thread(target=refresh, kwargs={"force": True}, daemon=True, name="phone-apk")
            _job.start()
        job = _job
    job.join(wait)
    return view()


def read_part(range_header: str | None) -> tuple[int, bytes, dict[str, str]] | None:
    """The APK for /api/phone/app.apk: (status, body, headers), or None when there is none. Honours "Range: bytes=N-"
    so a phone whose download broke halfway (a train, a weak signal) continues instead of starting over."""
    try:
        data = apk_path().read_bytes()
    except OSError:
        return None
    size = len(data)
    # Strip first and keep the pattern free of repeats around the header: it comes from the network.
    m = re.fullmatch(r"bytes=(\d{1,15})-(\d{0,15})", (range_header or "")[:64].strip())
    if not m:
        return 200, data, {"Accept-Ranges": "bytes"}
    start = int(m.group(1))
    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
    if start >= size or end < start:
        return 416, b"", {"Accept-Ranges": "bytes", "Content-Range": f"bytes */{size}"}
    return 206, data[start:end + 1], {"Accept-Ranges": "bytes", "Content-Range": f"bytes {start}-{end}/{size}"}


def view() -> dict[str, Any]:
    out: dict[str, Any] = dict(info() or {})
    out["available"] = bool(out)
    # A fetch is running: the version above may be about to change (the settings page says "checking").
    out["checking"] = _lock.locked()
    if _last.get("error"):
        out["error"] = _last["error"]
        if _last.get("code"):
            out["error_code"] = _last["code"]
    return out
