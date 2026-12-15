"""macOS .dmg (installer/macos): the build script with osacompile, codesign and hdiutil faked, and ALICE.app's
launcher (launch.sh) run with fake Pythons and system tools."""

from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
MACOS = ROOT / "installer" / "macos"

_spec = importlib.util.spec_from_file_location("alice_build_dmg", MACOS / "build_dmg.py")
assert _spec and _spec.loader
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

needs_bash = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")


# ------------------------------------------------------------------------------------------------ build_dmg.py
def test_applescript_starts_alice_or_installs_it_in_terminal():
    s = build.APPLESCRIPT
    assert 'path to resource "launch.sh"' in s
    assert '" start"' in s and '" install"' in s
    # Exit 3 from "start" (not installed) is the only error that opens Terminal; others are shown.
    assert "errNum is 3" in s and 'tell application "Terminal"' in s and "display alert" in s


@pytest.mark.parametrize(("tag", "want"), [("v0.6.0", "0.6.0"), ("v0.5.1-beta.2", "0.5.1"), ("v1.2.3-rc.1", "1.2.3")])
def test_bundle_version_is_numbers_only(tag, want):
    assert build.bundle_version(tag) == want


def test_bundle_version_without_a_tag_comes_from_pyproject(tmp_path):
    p = tmp_path / "pyproject.toml"
    p.write_text('[project]\nname = "alice-harness"\nversion = "9.8.7"\n', encoding="utf-8")
    assert build.bundle_version("", p) == "9.8.7"


def test_launcher_gets_the_release_tag():
    src = (MACOS / "launch.sh").read_text(encoding="utf-8")
    assert 'ALICE_TAG="v0.6.0"' in build.launcher_text(src, "v0.6.0")
    assert build.launcher_text(src, "") == src


@pytest.mark.parametrize("tag", ["main", "v1.2", "v1.2.3; rm -rf /", 'v1.2.3"'])
def test_launcher_rejects_anything_but_a_release_tag(tag):
    with pytest.raises(SystemExit):
        build.launcher_text((MACOS / "launch.sh").read_text(encoding="utf-8"), tag)


def test_launcher_without_the_tag_line_is_an_error():
    with pytest.raises(SystemExit):
        build.launcher_text("#!/bin/bash\n", "v1.0.0")


def test_info_plist_names_the_app_and_drops_the_asset_catalog_icon():
    data = {"CFBundleExecutable": "applet", "CFBundleIconName": "applet", "CFBundleName": "applet"}
    out = build.info_plist(data, "0.6.0", "v0.6.0")
    assert out["CFBundleExecutable"] == "applet"  # osacompile's own keys stay
    assert out["CFBundleName"] == "ALICE" and out["CFBundleIdentifier"] == build.BUNDLE_ID
    assert out["CFBundleShortVersionString"] == "0.6.0" and out["CFBundleIconFile"] == "applet"
    assert "Terminal" in out["NSAppleEventsUsageDescription"]
    assert "CFBundleIconName" not in out and data["CFBundleIconName"] == "applet"


def _fake_osacompile(app: Path, script: str) -> Path:
    """What osacompile leaves: an applet bundle with an Info.plist, an icon and (newer macOS) an asset catalog."""
    res = app / "Contents" / "Resources"
    res.mkdir(parents=True)
    (res / "Assets.car").write_bytes(b"car")
    (res / "applet.icns").write_bytes(b"old")
    with (app / "Contents" / "Info.plist").open("wb") as fh:
        plistlib.dump({"CFBundleExecutable": "applet", "CFBundleIconName": "applet"}, fh)
    (res / "script.txt").write_text(script, encoding="utf-8")
    return app


def _build(tmp_path, monkeypatch, tag="v0.6.0", codes=(0,)):
    calls, links, sleeps = [], [], []
    left = list(codes)

    def run(cmd, **kw):
        calls.append((cmd, kw))
        code = left.pop(0) if cmd[0] == "hdiutil" and left else 0
        if code and kw.get("check"):
            raise subprocess.CalledProcessError(code, cmd)
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(build.os, "symlink", lambda src, dst: links.append((src, Path(dst))))
    dmg = build.build_dmg(tmp_path / "dist", tag, run=run, compile_app=_fake_osacompile, sleep=sleeps.append)
    return dmg, calls, links, sleeps


def test_build_dmg_makes_the_app_signs_it_then_the_image(tmp_path, monkeypatch):
    dmg, calls, links, _ = _build(tmp_path, monkeypatch)
    stage = tmp_path / "dist" / "dmg"
    app = stage / "ALICE.app"
    res = app / "Contents" / "Resources"
    assert dmg == tmp_path / "dist" / build.DMG_NAME
    assert (res / "script.txt").read_text(encoding="utf-8") == build.APPLESCRIPT
    assert 'ALICE_TAG="v0.6.0"' in (res / "launch.sh").read_text(encoding="utf-8")
    assert (res / "install.sh").read_bytes() == (ROOT / "install.sh").read_bytes()
    if os.name == "posix":
        assert os.access(res / "launch.sh", os.X_OK) and os.access(res / "install.sh", os.X_OK)
    assert b"\r\n" not in (res / "launch.sh").read_bytes()  # bash on macOS chokes on CRLF
    assert (res / "applet.icns").read_bytes()[:4] == b"icns" and not (res / "Assets.car").exists()
    with (app / "Contents" / "Info.plist").open("rb") as fh:
        info = plistlib.load(fh)
    assert info["CFBundleShortVersionString"] == "0.6.0" and "CFBundleIconName" not in info
    assert links == [("/Applications", stage / "Applications")]
    # The signature covers the finished bundle, so it comes after every edit, and the image after the signature.
    assert [c[0][0] for c in calls] == ["codesign", "hdiutil"]
    assert calls[0][0][-1] == str(app) and "-" in calls[0][0]
    hd = calls[1][0]
    assert hd[:2] == ["hdiutil", "create"] and hd[hd.index("-srcfolder") + 1] == str(stage) and hd[-1] == str(dmg)


def test_build_dmg_without_a_tag_installs_the_latest_release(tmp_path, monkeypatch):
    _build(tmp_path, monkeypatch, tag="")
    launch = tmp_path / "dist" / "dmg" / "ALICE.app" / "Contents" / "Resources" / "launch.sh"
    assert 'ALICE_TAG=""' in launch.read_text(encoding="utf-8")


def test_build_dmg_tries_hdiutil_again_when_busy(tmp_path, monkeypatch):
    _, calls, _, sleeps = _build(tmp_path, monkeypatch, codes=(1, 0))
    hd = [kw for cmd, kw in calls if cmd[0] == "hdiutil"]
    assert len(hd) == 2 and sleeps == [5]
    with pytest.raises(subprocess.CalledProcessError):
        _build(tmp_path, monkeypatch, codes=(1, 1, 1))


def test_build_dmg_replaces_an_earlier_build(tmp_path, monkeypatch):
    _build(tmp_path, monkeypatch)
    (tmp_path / "dist" / "dmg" / "leftover").write_text("x", encoding="utf-8")
    _build(tmp_path, monkeypatch)
    assert not (tmp_path / "dist" / "dmg" / "leftover").exists()


def test_main_rejects_a_bad_tag(tmp_path):
    with pytest.raises(SystemExit):
        build.main(["--out", str(tmp_path), "--tag", "latest"])


# ------------------------------------------------------------------------------------------------ launch.sh
def _bin(tmp_path: Path, **fakes: str) -> Path:
    """A PATH with only the system tools launch.sh uses plus fakes, so no real Python or macOS tool is reached."""
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    for tool in ("bash", "dirname", "sed", "head", "nohup", "cat"):
        real = shutil.which(tool)
        if real and not (d / tool).exists():
            (d / tool).symlink_to(real)
    for name, body in fakes.items():
        f = d / name
        f.write_text("#!/bin/bash\n" + body + "\n", encoding="utf-8")
        f.chmod(0o755)
    return d


def _fake_alice_python(path: Path, marker: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/bash\n[ "$1" = -I ] && exit 0\necho "$PWD $*" > "{marker}"\n', encoding="utf-8")
    path.chmod(0o755)
    return path


def _launch(tmp_path: Path, mode: str, path: Path, script: Path | None = None, **env: str):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    base = {"HOME": str(home), "PATH": str(path), "ALICE_HOME": str(home / ".alice"),
            "XDG_DATA_HOME": str(home / ".local" / "share")}
    return subprocess.run(["bash", str(script or MACOS / "launch.sh"), mode], capture_output=True, text=True,
                          env={**base, **env}, timeout=30)


def _wait_for(p: Path) -> str:
    for _ in range(100):
        if p.exists() and p.read_text(encoding="utf-8").strip():
            return p.read_text(encoding="utf-8").strip()
        time.sleep(0.05)
    raise AssertionError(f"{p} was not written")


@needs_bash
def test_launcher_parses():
    assert subprocess.run(["bash", "-n", str(MACOS / "launch.sh")]).returncode == 0


@needs_bash
def test_start_without_an_install_exits_3(tmp_path):
    r = _launch(tmp_path, "start", _bin(tmp_path))
    assert r.returncode == 3


@needs_bash
def test_start_opens_the_recorded_python(tmp_path):
    marker = tmp_path / "ran"
    py = _fake_alice_python(tmp_path / "my env" / "bin" / "python", marker)
    (tmp_path / "home" / ".alice").mkdir(parents=True)
    (tmp_path / "home" / ".alice" / "python.json").write_text(json.dumps({"python": str(py)}), encoding="utf-8")
    r = _launch(tmp_path, "start", _bin(tmp_path))
    assert r.returncode == 0, r.stderr
    assert _wait_for(marker) == f"{tmp_path / 'home'} -m alice app"


@needs_bash
def test_start_falls_back_to_install_sh_default_folder(tmp_path):
    marker = tmp_path / "ran"
    _fake_alice_python(tmp_path / "home" / ".local" / "share" / "alice" / ".venv" / "bin" / "python", marker)
    (tmp_path / "home" / ".alice").mkdir(parents=True)
    (tmp_path / "home" / ".alice" / "python.json").write_text(json.dumps({"python": "/gone/python"}),
                                                                encoding="utf-8")
    assert _launch(tmp_path, "start", _bin(tmp_path)).returncode == 0
    assert _wait_for(marker).endswith("-m alice app")


@needs_bash
def test_start_ignores_a_python_without_alice(tmp_path):
    py = tmp_path / "home" / ".local" / "share" / "alice" / ".venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/bash\nexit 1\n", encoding="utf-8")
    py.chmod(0o755)
    assert _launch(tmp_path, "start", _bin(tmp_path)).returncode == 3


def _app_copy(tmp_path: Path, tag: str = "v0.6.0") -> Path:
    """launch.sh inside a fake ALICE.app, with an install.sh that records how it was run."""
    res = tmp_path / "ALICE.app" / "Contents" / "Resources"
    res.mkdir(parents=True)
    launch = res / "launch.sh"
    launch.write_text(build.launcher_text((MACOS / "launch.sh").read_text(encoding="utf-8"), tag), encoding="utf-8")
    (res / "install.sh").write_text(f'echo "ref=$ALICE_REF" > "{tmp_path / "installed"}"\n', encoding="utf-8")
    return launch


OK_PYTHON = "exit 0"
REC_OPEN = 'echo "$*" >> "$(dirname "$0")/../opened"'


@needs_bash
def test_install_runs_install_sh_with_the_tag_then_reopens_the_app(tmp_path):
    launch = _app_copy(tmp_path)
    path = _bin(tmp_path, python3=OK_PYTHON, open=REC_OPEN, uname="echo Linux")
    r = _launch(tmp_path, "install", path, launch)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "installed").read_text(encoding="utf-8").strip() == "ref=v0.6.0"
    assert (tmp_path / "opened").read_text(encoding="utf-8").strip() == str(tmp_path / "ALICE.app")


@needs_bash
def test_install_honours_alice_ref(tmp_path):
    launch = _app_copy(tmp_path)
    path = _bin(tmp_path, python3=OK_PYTHON, open=REC_OPEN, uname="echo Linux")
    assert _launch(tmp_path, "install", path, launch, ALICE_REF="ci-install").returncode == 0
    assert (tmp_path / "installed").read_text(encoding="utf-8").strip() == "ref=ci-install"


@needs_bash
def test_install_asks_for_the_command_line_tools_first(tmp_path):
    launch = _app_copy(tmp_path)
    log = tmp_path / "xcode"
    path = _bin(tmp_path, python3=OK_PYTHON, open=REC_OPEN, uname="echo Darwin",
                **{"xcode-select": f'echo "$*" >> "{log}"; [ "$1" = --install ]'})
    r = _launch(tmp_path, "install", path, launch)
    assert r.returncode == 1 and "Command Line Tools" in r.stdout
    assert log.read_text(encoding="utf-8").split() == ["-p", "--install"]
    assert not (tmp_path / "installed").exists()


@needs_bash
def test_install_without_python_310_points_to_python_org(tmp_path):
    launch = _app_copy(tmp_path)
    path = _bin(tmp_path, python3="exit 1", open=REC_OPEN, uname="echo Darwin", **{"xcode-select": "exit 0"})
    r = _launch(tmp_path, "install", path, launch)
    assert r.returncode == 1 and "Python 3.10" in r.stdout
    assert (tmp_path / "bin" / ".." / "opened").read_text(encoding="utf-8").strip() == \
        "https://www.python.org/downloads/macos/"
    assert not (tmp_path / "installed").exists()


@needs_bash
def test_unknown_mode_is_a_usage_error(tmp_path):
    r = _launch(tmp_path, "bogus", _bin(tmp_path))
    assert r.returncode == 2 and "usage" in r.stderr
