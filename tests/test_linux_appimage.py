"""Linux AppImage (installer/linux): the build script with appimagetool faked, and AppRun run with fake Pythons,
terminals and system tools."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
LINUX = ROOT / "installer" / "linux"

_spec = importlib.util.spec_from_file_location("alice_build_appimage", LINUX / "build_appimage.py")
assert _spec and _spec.loader
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

needs_bash = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")


# ------------------------------------------------------------------------------------------------ build_appimage.py
def test_launcher_gets_the_release_tag():
    src = (LINUX / "AppRun.sh").read_text(encoding="utf-8")
    assert 'ALICE_TAG="v0.6.0"' in build.launcher_text(src, "v0.6.0")
    assert 'ALICE_TAG="v0.6.0-rc.1"' in build.launcher_text(src, "v0.6.0-rc.1")
    assert build.launcher_text(src, "") == src


@pytest.mark.parametrize("tag", ["main", "v1.2", "v1.2.3; rm -rf /", 'v1.2.3"'])
def test_launcher_rejects_anything_but_a_release_tag(tag):
    with pytest.raises(SystemExit):
        build.launcher_text((LINUX / "AppRun.sh").read_text(encoding="utf-8"), tag)


def test_launcher_without_the_tag_line_is_an_error():
    with pytest.raises(SystemExit):
        build.launcher_text("#!/bin/bash\n", "v1.0.0")


def test_desktop_entry_names_apprun_and_the_icon():
    f = dict(line.split("=", 1) for line in build.DESKTOP_ENTRY.splitlines()[1:])
    assert build.DESKTOP_ENTRY.startswith("[Desktop Entry]\n")
    assert f["Name"] == "ALICE" and f["Exec"] == "AppRun" and f["Icon"] == "alice" and f["Type"] == "Application"


def _build(tmp_path, tag="v0.6.0", runtime=""):
    calls = []
    image = build.build_appimage(tmp_path / "dist", tag, "/tools/appimagetool", runtime,
                                 run=lambda cmd, **kw: calls.append((cmd, kw)) or SimpleNamespace(returncode=0))
    return image, calls


def test_build_appimage_fills_the_appdir_then_runs_appimagetool(tmp_path):
    image, calls = _build(tmp_path)
    appdir = tmp_path / "dist" / "ALICE.AppDir"
    assert image == tmp_path / "dist" / build.APPIMAGE_NAME
    assert 'ALICE_TAG="v0.6.0"' in (appdir / "AppRun").read_text(encoding="utf-8")
    assert (appdir / "install.sh").read_bytes().replace(b"\r\n", b"\n") == \
        (ROOT / "install.sh").read_bytes().replace(b"\r\n", b"\n")
    for f in ("AppRun", "install.sh"):
        assert b"\r\n" not in (appdir / f).read_bytes()  # bash fails on CRLF
        if os.name == "posix":
            assert os.access(appdir / f, os.X_OK)
    assert (appdir / "alice.desktop").read_text(encoding="utf-8") == build.DESKTOP_ENTRY
    icon = (ROOT / "alice" / "app" / "static" / "icon.png").read_bytes()
    assert (appdir / "alice.png").read_bytes() == icon and (appdir / ".DirIcon").read_bytes() == icon
    [(cmd, kw)] = calls
    assert cmd == ["/tools/appimagetool", "--no-appstream", str(appdir), str(image)]
    assert kw["check"] is True and kw["env"]["ARCH"] == "x86_64" and kw["env"]["APPIMAGE_EXTRACT_AND_RUN"] == "1"


def test_build_appimage_embeds_a_pinned_runtime(tmp_path):
    _, [(cmd, _kw)] = _build(tmp_path, runtime="/tools/runtime-x86_64")
    assert cmd[1:4] == ["--no-appstream", "--runtime-file", "/tools/runtime-x86_64"]


def test_build_appimage_without_a_tag_installs_the_latest_release(tmp_path):
    _build(tmp_path, tag="")
    assert 'ALICE_TAG=""' in (tmp_path / "dist" / "ALICE.AppDir" / "AppRun").read_text(encoding="utf-8")


def test_build_appimage_replaces_an_earlier_build(tmp_path):
    _build(tmp_path)
    (tmp_path / "dist" / "ALICE.AppDir" / "leftover").write_text("x", encoding="utf-8")
    (tmp_path / "dist" / build.APPIMAGE_NAME).write_text("old", encoding="utf-8")
    _build(tmp_path)
    assert not (tmp_path / "dist" / "ALICE.AppDir" / "leftover").exists()
    assert not (tmp_path / "dist" / build.APPIMAGE_NAME).exists()  # appimagetool (faked here) writes the new one


def test_main_rejects_a_bad_tag(tmp_path):
    with pytest.raises(SystemExit):
        build.main(["--out", str(tmp_path), "--tag", "latest"])


# ------------------------------------------------------------------------------------------------ AppRun
def _bin(tmp_path: Path, **fakes: str) -> Path:
    """A PATH with only the system tools AppRun uses plus fakes, so no real Python, terminal or notifier is reached."""
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    for tool in ("bash", "dirname", "readlink", "sed", "head", "nohup", "setsid", "mkdir", "cat", "cp"):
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


def _appdir(tmp_path: Path, tag: str = "v0.6.0", installs: Path | None = None) -> Path:
    """AppRun in an AppDir, with an install.sh that records how it ran and (optionally) installs a fake ALICE."""
    d = tmp_path / "mnt"
    d.mkdir()
    (d / "AppRun").write_text(build.launcher_text((LINUX / "AppRun.sh").read_text(encoding="utf-8"), tag),
                              encoding="utf-8")
    (d / "AppRun").chmod(0o755)
    body = f'echo "ref=$ALICE_REF" > "{tmp_path / "installed"}"\n'
    if installs is not None:
        body += f'mkdir -p "{installs.parent}"; cp "{tmp_path / "fakepy"}" "{installs}"\n'
    (d / "install.sh").write_text(body, encoding="utf-8")
    return d / "AppRun"


def _run(tmp_path: Path, apprun: Path, *args: str, path: Path, **env: str):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    base = {"HOME": str(home), "PATH": str(path), "ALICE_HOME": str(home / ".alice"),
            "XDG_DATA_HOME": str(home / ".local" / "share"), "APPIMAGE": "/downloads/ALICE-x86_64.AppImage"}
    return subprocess.run(["bash", str(apprun), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          env={**base, **env}, timeout=30)


def _wait_for(p: Path) -> str:
    for _ in range(100):
        if p.exists() and p.read_text(encoding="utf-8").strip():
            return p.read_text(encoding="utf-8").strip()
        time.sleep(0.05)
    raise AssertionError(f"{p} was not written")


def _venv_python(tmp_path: Path) -> Path:
    return tmp_path / "home" / ".local" / "share" / "alice" / ".venv" / "bin" / "python"


@needs_bash
def test_apprun_parses():
    assert subprocess.run(["bash", "-n", str(LINUX / "AppRun.sh")]).returncode == 0


@needs_bash
def test_installed_alice_opens_straight_away(tmp_path):
    marker = tmp_path / "ran"
    py = _fake_alice_python(tmp_path / "my env" / "bin" / "python", marker)
    (tmp_path / "home" / ".alice").mkdir(parents=True)
    (tmp_path / "home" / ".alice" / "python.json").write_text(json.dumps({"python": str(py)}), encoding="utf-8")
    term = tmp_path / "term"
    r = _run(tmp_path, _appdir(tmp_path), path=_bin(tmp_path, **{"x-terminal-emulator": f'echo "$*" > "{term}"'}))
    assert r.returncode == 0, r.stderr
    assert _wait_for(marker) == f"{tmp_path / 'home'} -m alice app"
    assert not term.exists() and not (tmp_path / "installed").exists()


@needs_bash
def test_falls_back_to_install_sh_default_folder(tmp_path):
    marker = tmp_path / "ran"
    _fake_alice_python(_venv_python(tmp_path), marker)
    (tmp_path / "home" / ".alice").mkdir(parents=True)
    (tmp_path / "home" / ".alice" / "python.json").write_text(json.dumps({"python": "/gone/python"}),
                                                                encoding="utf-8")
    assert _run(tmp_path, _appdir(tmp_path), path=_bin(tmp_path)).returncode == 0
    assert _wait_for(marker).endswith("-m alice app")


@needs_bash
@pytest.mark.parametrize(("terminal", "flag"), [("x-terminal-emulator", "-e"), ("gnome-terminal", "--"),
                                                 ("konsole", "-e"), ("xfce4-terminal", "-x"), ("kitty", "")])
def test_first_start_opens_a_terminal_that_runs_the_appimage_install(tmp_path, terminal, flag):
    term = tmp_path / "term"
    r = _run(tmp_path, _appdir(tmp_path), path=_bin(tmp_path, **{terminal: f'echo "$*" > "{term}"'}))
    assert r.returncode == 0, r.stderr
    want = " ".join(a for a in (flag, "/downloads/ALICE-x86_64.AppImage", "install", "--hold") if a)
    assert term.read_text(encoding="utf-8").strip() == want
    assert not (tmp_path / "installed").exists()  # the terminal does the install, not this process


@needs_bash
def test_install_runs_install_sh_with_the_tag_then_opens_alice(tmp_path):
    marker = tmp_path / "ran"
    _fake_alice_python(tmp_path / "fakepy", marker)
    apprun = _appdir(tmp_path, installs=_venv_python(tmp_path))
    r = _run(tmp_path, apprun, "install", path=_bin(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "installed").read_text(encoding="utf-8").strip() == "ref=v0.6.0"
    assert _wait_for(marker).endswith("-m alice app")
    assert "Press Enter" not in r.stdout


@needs_bash
def test_install_honours_alice_ref_and_holds_the_window(tmp_path):
    _fake_alice_python(tmp_path / "fakepy", tmp_path / "ran")
    apprun = _appdir(tmp_path, installs=_venv_python(tmp_path))
    r = _run(tmp_path, apprun, "install", "--hold", path=_bin(tmp_path), ALICE_REF="ci-install")
    assert r.returncode == 0
    assert (tmp_path / "installed").read_text(encoding="utf-8").strip() == "ref=ci-install"
    assert "Press Enter to close" in r.stdout


@needs_bash
def test_failed_install_is_reported_and_alice_not_started(tmp_path):
    apprun = _appdir(tmp_path)
    (apprun.parent / "install.sh").write_text("echo 'needs git' >&2; exit 1\n", encoding="utf-8")
    r = _run(tmp_path, apprun, "install", path=_bin(tmp_path))
    assert r.returncode == 1 and "needs git" in r.stderr


@needs_bash
def test_without_a_terminal_it_installs_in_the_background_and_notifies(tmp_path):
    notes = tmp_path / "notes"
    _fake_alice_python(tmp_path / "fakepy", tmp_path / "ran")
    apprun = _appdir(tmp_path, installs=_venv_python(tmp_path))
    r = _run(tmp_path, apprun, path=_bin(tmp_path, **{"notify-send": f'echo "$2" >> "{notes}"'}))
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "installed").read_text(encoding="utf-8").strip() == "ref=v0.6.0"
    assert _wait_for(tmp_path / "ran").endswith("-m alice app")
    log = tmp_path / "home" / ".local" / "share" / "alice-install.log"
    assert "Opening ALICE" in log.read_text(encoding="utf-8")
    assert notes.read_text(encoding="utf-8").startswith("Installing ALICE")


@needs_bash
def test_unknown_argument_is_a_usage_error(tmp_path):
    r = _run(tmp_path, _appdir(tmp_path), "bogus", path=_bin(tmp_path))
    assert r.returncode == 2 and "usage" in r.stderr
