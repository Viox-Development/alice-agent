"""Automatically downloads and installs CLIProxyAPI on first use (`~/.alice/cliproxy`).

Instead of putting the binary in the repository (77 MB, platform-specific), it is downloaded from GitHub releases
and SHA-256 verified against `checksums.txt`. `config.yaml`, `keys.txt`, and `CLIPROXY_API_KEY` are generated
if missing; this way the user does not have to download a zip and extract it manually.
"""

from __future__ import annotations

import hashlib
import os
import platform
import secrets
import shutil
import tarfile
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any, Callable

import httpx

from alice.app import cliproxy
from alice.i18n import _

REPO = "router-for-me/CLIProxyAPI"
PINNED_VERSION = "v8.0.57"  # tested version; can be changed via [cliproxy] version in config
# SHA-256 of PINNED_VERSION's file for each platform: the tag names a release, these name its bytes. To raise
# PINNED_VERSION, replace all six: `gh api repos/router-for-me/CLIProxyAPI/releases/tags/<version>` lists each asset's
# digest, and the release's checksums.txt has to say the same.
PINNED_SHA256 = {
    "CLIProxyAPI_8.0.57_darwin_aarch64.tar.gz": "dd620c0d24e000ffe908d0d8eeb4a6c7315a31d3776fa09f198856b09fd7821f",
    "CLIProxyAPI_8.0.57_darwin_amd64.tar.gz": "428ad123451238972d208ba76d360df461517647e78bcb2ef8ab7cce5b3eebe1",
    "CLIProxyAPI_8.0.57_linux_aarch64.tar.gz": "62ec089e714af886b152e5eaf9010aaa5feb17b2a964d17b338b03316ed22144",
    "CLIProxyAPI_8.0.57_linux_amd64.tar.gz": "1e7b31c4bdbfeb91947fbb686933c36234ffa84c1beb781c7c020c035763545e",
    "CLIProxyAPI_8.0.57_windows_aarch64.zip": "c059bcb52b19ddf393c1fb9135dea1f94472a43d47cd55e7e06f6cd0db9265c8",
    "CLIProxyAPI_8.0.57_windows_amd64.zip": "45687b19ee71aad70236daefc31d33a8b9390b8ad1831c2c84acadc981a2964c",
}
_TIMEOUT = 60.0


def _log(s: str) -> None:
    """Default progress callback when none is given: ignores the message."""


def asset_name(version: str, system: str | None = None, machine: str | None = None) -> str:
    """File name to download for version + platform (e.g. CLIProxyAPI_8.0.57_windows_amd64.zip)."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    arch = "aarch64" if machine in ("arm64", "aarch64") else "amd64"
    ver = version.strip().lstrip("vV")
    if system == "windows":
        return f"CLIProxyAPI_{ver}_windows_{arch}.zip"
    if system == "darwin":
        return f"CLIProxyAPI_{ver}_darwin_{arch}.tar.gz"
    return f"CLIProxyAPI_{ver}_linux_{arch}.tar.gz"


def _release_json(version: str) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{REPO}/releases/tags/{version}"
    headers = {"User-Agent": "ALICE", "Accept": "application/vnd.github+json"}
    with httpx.Client(timeout=_TIMEOUT) as c:
        r = c.get(url, headers=headers)
        r.raise_for_status()
        return r.json()


def _download(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", url, timeout=_TIMEOUT, follow_redirects=True,
                      headers={"User-Agent": "ALICE"}) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    return dest


def _asset_url(release: dict[str, Any], name: str) -> str:
    for a in release.get("assets") or []:
        if str(a.get("name")) == name:
            return str(a.get("browser_download_url") or "")
    raise FileNotFoundError(f"{name} is not in this release")


def checksum_for(checksums_text: str, name: str) -> str:
    """SHA-256 of the file from `checksums.txt` (lowercase)."""
    for line in checksums_text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name:
            return parts[0].strip().lower()
    raise ValueError(f"no checksum found for {name}")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _extract(archive: Path, dest: Path) -> None:
    """Unpack into `dest`. The archive is unpacked into a scratch folder first, so a single top folder in the
    archive (zip or tar) is moved up even when `dest` already holds the config, keys and accounts."""
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".unpack-", dir=dest.parent) as tmp:
        out = Path(tmp)
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                z.extractall(out)
        else:
            with tarfile.open(archive) as t:
                if hasattr(tarfile, "data_filter"):
                    # "data" filter: rejects absolute paths, "..", links outside folder, device files, and setuid.
                    t.extractall(out, filter="data")
                else:  # Python 3.11.0 to 3.11.3 have no filter: the same checks by hand, and each entry written here
                    root = out.resolve()
                    for m in t.getmembers():
                        target = (out / m.name).resolve()
                        if (not (m.isfile() or m.isdir()) or os.path.isabs(m.name)
                                or (target != root and root not in target.parents)):
                            raise ValueError(f"unsafe entry in the archive: {m.name}")
                        if m.isdir():
                            target.mkdir(parents=True, exist_ok=True)
                            continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with t.extractfile(m) as src, open(target, "wb") as f:  # type: ignore[union-attr]
                            shutil.copyfileobj(src, f)
                        target.chmod(0o755 if m.mode & 0o100 else 0o644)  # runnable stays runnable, nothing else (no setuid)
        entries = list(out.iterdir())
        top = entries[0] if len(entries) == 1 and entries[0].is_dir() else out
        # Copy over what is there: files are replaced, folders are merged, nothing already in dest is removed.
        shutil.copytree(top, dest, dirs_exist_ok=True)


def _write_config(home: Path, keys: dict[str, str]) -> None:
    base = str(home).replace("\\", "/")
    config = f"""config-version: 8
# Local CLI proxy for ALICE: turns Claude Code / ChatGPT accounts into an OpenAI-compatible endpoint.
# ALICE created this file automatically; accounts are connected from the app.
server:
  host: "127.0.0.1"
  port: 8317

oauth:
  auth-dir: "{base}/auths"

management:
  allow-remote: false
  secret-key: "{keys['management_key']}"

# Several accounts: conversations are shared among the accounts in turn; when one hits its limit, the next is used.
# session-affinity: the same conversation stays on the same account (each account has its own prompt cache; otherwise
# the cache is always cold).
routing:
  strategy: "round-robin"
  session-affinity: true

access:
  api-keys:
    - "{keys['api_key']}"
"""
    _write_private(home / "config.yaml", config)


def _write_private(path: Path, text: str) -> None:
    """Write key-containing file so only the user can read it (0600 on POSIX; on Windows file is already in
    the user profile, ACL comes from there)."""
    if os.name == "nt":
        path.write_text(text, encoding="utf-8")
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o600)  # if file already exists os.open mode is not applied


def ensure_config() -> dict[str, str]:
    """Generate config.yaml + keys.txt if missing; write CLIPROXY_API_KEY to ~/.alice/.env. Do not touch existing."""
    home = cliproxy.home()
    home.mkdir(parents=True, exist_ok=True)
    (home / "auths").mkdir(exist_ok=True)
    keys_file = home / "keys.txt"
    keys: dict[str, str] = {}
    if keys_file.exists():
        for line in keys_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line:
                k, _sep, v = line.partition("=")
                keys[k.strip()] = v.strip()
    if not keys.get("api_key") or not keys.get("management_key"):
        keys = {"api_key": "alice-" + secrets.token_urlsafe(24), "management_key": secrets.token_urlsafe(32)}
        _write_private(keys_file, "\n".join(f"{k}={v}" for k, v in keys.items()) + "\n")
    if not (home / "config.yaml").exists():
        _write_config(home, keys)
    try:
        from alice.config import read_env, set_env_value

        if not read_env().get("CLIPROXY_API_KEY"):
            set_env_value("CLIPROXY_API_KEY", keys["api_key"])
    except Exception:  # noqa: BLE001 - if .env cannot be written proxy still works, key can be entered manually
        pass
    return keys


def _find_checksums(release: dict[str, Any]) -> str:
    for a in release.get("assets") or []:
        if str(a.get("name")) == "checksums.txt":
            with httpx.Client(timeout=_TIMEOUT, follow_redirects=True) as c:
                r = c.get(str(a.get("browser_download_url") or ""), headers={"User-Agent": "ALICE"})
                r.raise_for_status()
                return r.text
    raise FileNotFoundError("no checksums.txt in the release")


_install_lock = threading.Lock()  # the Install button and the startup install can run at the same time


def install(version: str = "", force: bool = False, log: Callable[[str], None] | None = None,
            dest: Path | None = None) -> dict[str, Any]:
    """Download, verify, and install CLIProxyAPI into `~/.alice/cliproxy`. Existing config/accounts are preserved.
    One install at a time: a second one waits, then finds the proxy installed. dest: install the program alone into
    this folder (the server's shared bin folder, alice/cloud_proxy.py): no config.yaml, keys.txt or .env is made."""
    with _install_lock:
        return _install(version, force, log, dest)


def _install(version: str, force: bool, log: Callable[[str], None] | None, dest: Path | None = None) -> dict[str, Any]:
    emit = log or _log
    home = dest if dest is not None else cliproxy.home()
    binary = home / cliproxy.binary_name()
    # No api_key in result: UI does not use it (key is in keys.txt and .env), prevent leaking to logging/display.
    if binary.exists() and not force:
        if dest is None:
            ensure_config()
        return {"ok": True, "already": True, "path": str(home)}
    version = (version or PINNED_VERSION).strip()
    if version.lower() in ("", "latest"):
        version = PINNED_VERSION
    name = asset_name(version)
    emit(_("Downloading CLIProxyAPI {version}: {name}", version=version, name=name))
    release = _release_json(version)
    url = _asset_url(release, name)
    # The pinned version is checked against the hashes in this file; a version set by hand against its release's own.
    pinned = version == PINNED_VERSION
    want = PINNED_SHA256[name] if pinned else checksum_for(_find_checksums(release), name)
    with tempfile.TemporaryDirectory(prefix="alice-cliproxy-") as tmp:
        archive = _download(url, Path(tmp) / name)
        got = sha256_of(archive)
        if got != want:
            if pinned:
                return {"ok": False, "error": _("checksum mismatch: {name} is not the file ALICE expects for {version} "
                                                "({got}… instead of {want}…); nothing was installed",
                                                name=name, version=version, got=got[:12], want=want[:12])}
            return {"ok": False, "error": f"checksum mismatch ({got[:12]}… != {want[:12]}…)"}
        emit(_("Checksum matches, unpacking"))
        _extract(archive, home)
    binary = home / cliproxy.binary_name()
    if not binary.exists():
        return {"ok": False, "error": "cli-proxy-api not found in the archive"}
    if os.name != "nt":
        binary.chmod(binary.stat().st_mode | 0o111)
    if dest is None:
        ensure_config()
    emit(_("Install complete"))
    return {"ok": True, "version": version, "path": str(home)}


def install_async(version: str = "") -> dict[str, Any]:
    """Start installation without blocking the UI request."""
    threading.Thread(target=lambda: install(version, log=_log), daemon=True, name="alice-cliproxy-install").start()
    return {"ok": True, "started": True}


def ensure_installed(version: str = "") -> dict[str, Any]:
    """Install if not installed; complete config if installed."""
    home = cliproxy.home()
    if (home / cliproxy.binary_name()).exists():
        ensure_config()
        return {"ok": True, "already": True}
    return install(version)
