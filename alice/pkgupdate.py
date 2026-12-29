"""Updates for an ALICE installed from ALICE-Setup.exe: no git, no pip, nothing to install on the user's PC.

ALICE-Setup.exe ships the source, its own Python and every package (installer/bundle.ps1); the folder carries a
stamp, PACKAGED_FILE, with the release it came from and the hash of the uv.lock it was built from. Each release
(.github/workflows/windows.yml) attaches three files:

* alice-update.json  {"tag", "lock", "src_sha256", "setup_sha256"}: small, read first
* alice-src.zip      the source only (a few MB)
* ALICE-Setup.exe    the full installer

If the new release was built from the same lock (no package changed), only alice-src.zip is downloaded: the source
folders are swapped in place, the old ones kept in OLD_DIR. If the packages changed, ALICE-Setup.exe is downloaded and
run silently; it stops ALICE, upgrades the install and opens it again.

Every download is checked against the SHA-256 in alice-update.json and, when GitHub reports one, the asset's own
digest. A source update goes through the same smoke test and boot-health rollback as a git update (alice/updater.py):
the previous source comes back from OLD_DIR.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from alice.i18n import _

PACKAGED_FILE = ".alice-packaged"
MANIFEST = "alice-update.json"
SOURCE_ZIP = "alice-src.zip"
SETUP_EXE = "ALICE-Setup.exe"
NEW_DIR = ".update-new"
OLD_DIR = ".update-old"
# Never replaced by a source update: the bundled Python and packages, the stamp, and the update's own folders.
KEEP = {".venv", "python", PACKAGED_FILE, NEW_DIR, OLD_DIR, "constraints.txt"}
MAX_ZIP = 200 * 2**20       # bytes, the source zip
MAX_SETUP = 1200 * 2**20    # bytes, the full installer
MAX_UNPACKED = 400 * 2**20  # bytes, the source zip once unpacked
# vX.Y.Z, or a pre-release vX.Y.Z-alpha.N / -beta.N / -rc.N (built by the release workflows for testing).
TAG_RX = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?$")
_PRE_RANK = {"alpha": 0, "beta": 1, "rc": 2}
_RELEASE_RANK = 3  # a final release sorts after its own pre-releases


# --------------------------------------------------------------------------------- the install
def packaged(root: Path | None) -> bool:
    return bool(root) and (root / PACKAGED_FILE).is_file()  # type: ignore[operator]


def stamp(root: Path) -> dict[str, Any]:
    try:
        data = json.loads((root / PACKAGED_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_stamp(root: Path, **changes: Any) -> None:
    data = {**stamp(root), **changes}
    tmp = root / (PACKAGED_FILE + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, root / PACKAGED_FILE)


def version(tag: str) -> tuple[int, ...]:
    """A sortable version for a tag: v0.5.1-beta.1 < v0.5.1-rc.1 < v0.5.1 < v0.5.2. () if it is not a version tag."""
    m = TAG_RX.match(tag or "")
    if not m:
        return ()
    major, minor, patch, pre, num = m.groups()
    rank = _PRE_RANK[pre] if pre else _RELEASE_RANK
    return int(major), int(minor), int(patch), rank, int(num or 0)


# --------------------------------------------------------------------------------- GitHub
def latest(repo: str, timeout: float = 12.0) -> tuple[dict[str, Any], str]:
    """The newest published release: ({"tag", "notes", "assets": {name: {"url", "size", "digest"}}}, error)."""
    import httpx

    try:
        r = httpx.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=timeout, follow_redirects=True,
                      headers={"Accept": "application/vnd.github+json", "User-Agent": "alice-updater"})
    except httpx.HTTPError as e:
        return {}, _("could not reach GitHub: {error}", error=type(e).__name__)
    if r.status_code == 404:
        return {}, _("no release has been published yet")
    if r.status_code >= 400:
        return {}, _("GitHub answered {code}", code=r.status_code)
    try:
        data = r.json()
    except ValueError:
        return {}, _("GitHub sent an unreadable answer")
    assets = {}
    for a in data.get("assets") or []:
        if isinstance(a, dict) and a.get("name") and a.get("browser_download_url"):
            assets[str(a["name"])] = {"url": str(a["browser_download_url"]), "size": int(a.get("size") or 0),
                                      "digest": str(a.get("digest") or "")}
    tag = str(data.get("tag_name") or "")
    if not version(tag):
        return {}, _("the latest release has no version tag")
    return {"tag": tag, "notes": str(data.get("body") or ""), "assets": assets}, ""


def _download(asset: dict[str, Any], dest: Path, limit: int, sha256: str = "", timeout: float = 600.0) -> str:
    """Stream an asset to dest, checking its size and SHA-256. "" if fine, otherwise the reason (dest removed)."""
    import httpx

    if not str(asset.get("url", "")).startswith("https://"):
        return _("refusing a download that is not https")
    want = {sha256.lower()} - {""}
    digest = str(asset.get("digest") or "")
    if digest.startswith("sha256:"):
        want.add(digest[7:].lower())
    if len(want) > 1:
        return _("the release's checksums disagree")
    if not want:
        return _("the release gives no checksum for {name}", name=dest.name)
    h = hashlib.sha256()
    size = 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with httpx.stream("GET", asset["url"], timeout=timeout, follow_redirects=True,
                          headers={"User-Agent": "alice-updater"}) as r:
            if r.status_code >= 400:
                return _("download failed ({code})", code=r.status_code)
            with open(dest, "wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("too big")
                    h.update(chunk)
                    f.write(chunk)
    except (httpx.HTTPError, OSError, ValueError) as e:
        dest.unlink(missing_ok=True)
        return _("download failed: {error}", error=str(e)[:200] or type(e).__name__)
    if h.hexdigest() not in want:
        dest.unlink(missing_ok=True)
        return _("{name} did not match its checksum; not installed", name=dest.name)
    return ""


def manifest(release: dict[str, Any], work: Path) -> tuple[dict[str, Any], str]:
    """alice-update.json of the release (checked against GitHub's own digest of it when there is one)."""
    import httpx

    asset = release.get("assets", {}).get(MANIFEST)
    if not asset:
        return {}, _("the release has no {name}; install it with ALICE-Setup.exe", name=MANIFEST)
    dest = work / MANIFEST
    digest = str(asset.get("digest") or "")
    if digest.startswith("sha256:"):
        err = _download(asset, dest, 64 * 1024)
        if err:
            return {}, err
        raw = dest.read_bytes()
    else:  # an older release without asset digests: the manifest is small, read it directly over https
        try:
            r = httpx.get(asset["url"], timeout=30, follow_redirects=True, headers={"User-Agent": "alice-updater"})
            r.raise_for_status()
            raw = r.content[:64 * 1024]
        except httpx.HTTPError as e:
            return {}, _("download failed: {error}", error=type(e).__name__)
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        return {}, _("{name} is not valid", name=MANIFEST)
    if not isinstance(data, dict) or data.get("tag") != release.get("tag"):
        return {}, _("{name} is for another release", name=MANIFEST)
    return data, ""


# --------------------------------------------------------------------------------- source update
def _safe_members(z: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Entries of the source zip, refusing anything that would land outside the folder or over the kept parts."""
    out, total = [], 0
    for info in z.infolist():
        name = info.filename.replace("\\", "/")
        p = PurePosixPath(name)
        if p.is_absolute() or ".." in p.parts or ":" in name or not p.parts:
            raise ValueError(f"unsafe path in the update: {name}")
        if p.parts[0] in KEEP:
            raise ValueError(f"the update may not replace {p.parts[0]}")
        total += info.file_size
        if total > MAX_UNPACKED:
            raise ValueError("the update unpacks too big")
        out.append(info)
    return out


def unpack(zip_path: Path, into: Path) -> list[str]:
    """Unpack the source zip into `into` (emptied first). Returns its top-level names."""
    shutil.rmtree(into, ignore_errors=True)
    into.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as z:
        members = _safe_members(z)
        z.extractall(into, members)
    tops = sorted({PurePosixPath(m.filename.replace("\\", "/")).parts[0] for m in members})
    if "alice" not in tops or "pyproject.toml" not in tops:
        raise ValueError("the update has no ALICE source in it")
    return tops


def swap(root: Path, tops: list[str]) -> None:
    """Move each top-level entry of NEW_DIR into place; what it replaces goes to OLD_DIR (emptied first)."""
    new, old = root / NEW_DIR, root / OLD_DIR
    shutil.rmtree(old, ignore_errors=True)
    old.mkdir()
    moved: list[str] = []
    try:
        for name in tops:
            if (root / name).exists():
                os.replace(root / name, old / name)
            moved.append(name)
            os.replace(new / name, root / name)
    except OSError:
        for name in reversed(moved):  # put back what was already moved; the caller reports the failure
            if (old / name).exists():
                _remove(root / name)
                os.replace(old / name, root / name)
        raise
    (old / ".tops").write_text("\n".join(tops), encoding="utf-8")
    shutil.rmtree(new, ignore_errors=True)


def _remove(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p, ignore_errors=True)
    elif p.exists() or p.is_symlink():
        p.unlink()


def restore(root: Path) -> bool:
    """Put the source from before the last update back (smoke test failed, or the new version kept crashing)."""
    old = root / OLD_DIR
    try:
        tops = (old / ".tops").read_text(encoding="utf-8").split()
    except OSError:
        return False
    ok = True
    for name in tops:
        try:
            if (old / name).exists():
                _remove(root / name)
                os.replace(old / name, root / name)
            else:
                _remove(root / name)  # the update added it; the old version did not have it
        except OSError:
            ok = False
    if ok:
        shutil.rmtree(old, ignore_errors=True)
    return ok


# --------------------------------------------------------------------------------- full update
def run_setup(exe: Path) -> None:
    """Start the downloaded installer silently, detached. It stops ALICE, upgrades the folder and opens ALICE."""
    args = [str(exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"]
    kw: dict[str, Any] = {"close_fds": True}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    subprocess.Popen(args, **kw)


def apply(root: Path, release: dict[str, Any], work: Path, smoke: Callable[[Path], str],
          say: Callable[[str], None] = lambda _m: None, start_setup: Callable[[Path], None] = run_setup,
          swapped: Callable[[str], None] = lambda _tag: None) -> tuple[str, str]:
    """Install `release` into `root`. Returns (outcome, message): outcome is "updated" (source swapped, restart
    to use it), "setup" (the installer is running and will reopen ALICE), "rolled" (the new source failed its smoke
    test, the old one is back) or "" (nothing changed)."""
    info, err = manifest(release, work)
    if err:
        return "", err
    tag = str(info.get("tag"))
    assets = release.get("assets", {})
    if str(info.get("lock") or "") != str(stamp(root).get("lock") or ""):
        if sys.platform != "win32":
            return "", _("the packages changed in {tag}; install the new version by hand", tag=tag)
        asset = assets.get(SETUP_EXE)
        if not asset:
            return "", _("the release has no {name}", name=SETUP_EXE)
        say(_("{tag} changes ALICE's packages: downloading the full installer…", tag=tag))
        exe = work / f"ALICE-Setup-{tag}.exe"
        err = _download(asset, exe, MAX_SETUP, str(info.get("setup_sha256") or ""))
        if err:
            return "", err
        start_setup(exe)
        return "setup", _("installing {tag}; ALICE reopens when it finishes", tag=tag)
    asset = assets.get(SOURCE_ZIP)
    if not asset:
        return "", _("the release has no {name}", name=SOURCE_ZIP)
    say(_("downloading {tag}…", tag=tag))
    zpath = work / f"alice-src-{tag}.zip"
    err = _download(asset, zpath, MAX_ZIP, str(info.get("src_sha256") or ""))
    if err:
        return "", err
    try:
        tops = unpack(zpath, root / NEW_DIR)
        swap(root, tops)
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        shutil.rmtree(root / NEW_DIR, ignore_errors=True)
        return "", _("could not unpack the update: {error}", error=str(e)[:200])
    finally:
        zpath.unlink(missing_ok=True)
    # From here the new code is what starts next: a quit during the test below must find it named, with the way back.
    before = str(stamp(root).get("tag") or "")
    _write_stamp(root, tag=tag)
    swapped(tag)
    problem = smoke(root)
    if problem:
        if restore(root):
            _write_stamp(root, tag=before)
        return "rolled", problem
    return "updated", tag
