"""#1198: alice-app.exe / alice-core.exe / alice-helper.exe, copies of pythonw.exe named and iconed as ALICE."""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from alice import runtime, winlauncher
from alice.winlauncher import ensure as real_ensure
from alice.winlauncher import path as real_path

WIN = pytest.mark.skipif(sys.platform != "win32", reason="Windows resources")


def _strings(block: bytes) -> dict[str, str]:
    """Read the key/value strings back out of a VS_VERSIONINFO block."""
    out = {}
    i = block.find("040904B0".encode("utf-16-le"))
    assert i > 0
    pos = (i + 18 + 3) & ~3  # after the StringTable key and its padding
    end = i - 6 + struct.unpack_from("<H", block, i - 6)[0]
    while pos < end:
        length, vlen, _t = struct.unpack_from("<HHH", block, pos)
        k_end = block.index(b"\0\0", pos + 6)
        while (k_end - (pos + 6)) % 2:
            k_end = block.index(b"\0\0", k_end + 1)
        key = block[pos + 6:k_end].decode("utf-16-le")
        v = (k_end + 2 + 3) & ~3
        out[key] = block[v:v + 2 * vlen].decode("utf-16-le").rstrip("\0")
        pos = (pos + length + 3) & ~3
    return out


def test_version_resource_carries_the_names():
    block = winlauncher.version_resource("ALICE core", "0.7.0-beta.2", original="alice-core.exe")
    assert struct.unpack_from("<H", block, 0)[0] == len(block)
    assert struct.unpack_from("<I", block, 40)[0] == 0xFEEF04BD  # VS_FIXEDFILEINFO right after the padded key
    ms, ls = struct.unpack_from("<II", block, 48)
    assert (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF) == (0, 7, 0, 2)
    s = _strings(block)
    assert s["FileDescription"] == "ALICE core" and s["ProductName"] == "ALICE"
    assert s["OriginalFilename"] == "alice-core.exe" and s["CompanyName"] == "Viox Development"


def test_icon_resources_split_an_ico():
    imgs = [b"A" * 10, b"BB" * 7]
    head = struct.pack("<HHH", 0, 1, 2)
    off = 6 + 16 * 2
    entries = b""
    for n, img in enumerate(imgs):
        entries += struct.pack("<BBBBHHII", 16 * (n + 1), 16 * (n + 1), 0, 0, 1, 32, len(img), off)
        off += len(img)
    images, group = winlauncher.icon_resources(head + entries + b"".join(imgs))
    assert images == [(1, imgs[0]), (2, imgs[1])]
    assert struct.unpack_from("<HHH", group, 0) == (0, 1, 2)
    assert struct.unpack_from("<BBBBHHIH", group, 6 + 14) == (32, 32, 0, 0, 1, 32, 14, 2)
    with pytest.raises(ValueError):
        winlauncher.icon_resources(struct.pack("<HHH", 0, 2, 1))


def test_console_python_maps_a_launcher_back_to_python(tmp_path):
    for n in ("python.exe", "pythonw.exe", "alice-core.exe"):
        (tmp_path / n).write_text("")
    # alice-core.exe is a GUI copy: pip, ruff, snippets get python.exe as before (#1073)
    assert runtime.console_python(tmp_path / "alice-core.exe") == tmp_path / "python.exe"
    if sys.platform == "win32":
        assert runtime.gui_python(tmp_path / "alice-core.exe") == tmp_path / "pythonw.exe"
    assert winlauncher.real_python(tmp_path / "alice-app.exe") == tmp_path / "pythonw.exe"
    assert winlauncher.real_python(tmp_path / "node.exe") == tmp_path / "node.exe"


def test_off_windows_there_are_no_launchers(monkeypatch):
    monkeypatch.setattr(winlauncher.sys, "platform", "linux")
    assert real_ensure() == {} and real_path("core") is None
    assert winlauncher.exe("core", "/usr/bin/python3") == Path("/usr/bin/python3")


@WIN
def test_brand_names_a_copied_interpreter(tmp_path):
    dst = tmp_path / "alice-core.exe"
    shutil.copy2(Path(sys.base_prefix) / "pythonw.exe", dst)
    winlauncher.brand(dst, "ALICE core", original="alice-core.exe")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Item '{dst}').VersionInfo.FileDescription"],
                       capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "ALICE core"
    kinds = {t for t, _n, _l in winlauncher._existing(dst)}
    assert kinds == {winlauncher.RT_ICON, winlauncher.RT_GROUP_ICON, winlauncher.RT_VERSION}


@WIN
def test_ensure_in_a_venv_makes_working_launchers_and_remakes_them_for_a_new_python(monkeypatch, tmp_path):
    venv = tmp_path / "venv"
    scripts = venv / "Scripts"
    scripts.mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"home = {sys.base_prefix}\ninclude-system-site-packages = true\n")
    shutil.copy2(Path(sys.base_prefix) / "pythonw.exe", scripts / "pythonw.exe")
    monkeypatch.setattr(winlauncher.sys, "prefix", str(venv))
    monkeypatch.setattr(winlauncher.sys, "base_prefix", sys.base_prefix)
    (scripts / "alice.exe").write_bytes(b"pip's command")
    made = real_ensure(check=False)  # the real start check needs `alice` importable from the venv; done below by hand
    assert set(made) == {"app", "core", "helper"} and (scripts / "alice-app.exe").is_file()
    assert (scripts / f"python{sys.version_info[0]}{sys.version_info[1]}.dll").is_file()  # loads from its own folder
    assert real_path("core") == scripts / "alice-core.exe"
    assert (scripts / "alice.exe").read_bytes() == b"pip's command"  # `alice` in a terminal still works
    r = subprocess.run([str(scripts / "alice-helper.exe"), "-c", "import sys; open(sys.argv[1], 'w').write(sys.prefix)",
                        str(tmp_path / "prefix.txt")], timeout=60)
    assert r.returncode == 0 and Path((tmp_path / "prefix.txt").read_text()) == venv  # the venv, as pythonw gives
    before = (scripts / "alice-app.exe").stat().st_mtime_ns
    assert real_ensure(check=False) == made and (scripts / "alice-app.exe").stat().st_mtime_ns == before  # nothing to do
    stamp = (scripts / winlauncher.STAMP).read_text()
    (scripts / winlauncher.STAMP).write_text(stamp.replace('"version": [', '"version": [0, '))  # Python updated
    assert real_path("core") is None  # stale until remade
    assert real_ensure(check=False) == made and real_path("core") is not None


def test_a_failed_rebuild_points_the_shortcuts_back_at_pythonw(monkeypatch, tmp_path):
    venv = tmp_path / "venv"
    scripts = venv / "Scripts"
    scripts.mkdir(parents=True)
    src = tmp_path / "base"
    src.mkdir()
    (src / "pythonw.exe").write_bytes(b"MZ")
    monkeypatch.setattr(winlauncher.sys, "platform", "win32")
    monkeypatch.setattr(winlauncher.sys, "prefix", str(venv))
    monkeypatch.setattr(winlauncher.sys, "base_prefix", str(src))
    monkeypatch.setattr(winlauncher, "brand", lambda p, d, icon=None, original="": None)
    monkeypatch.setattr(winlauncher, "_starts", lambda p: False)  # e.g. an antivirus blocks the new copies
    restored = []
    monkeypatch.setattr(winlauncher, "restore_shortcuts", lambda: restored.append(1))
    monkeypatch.setattr(winlauncher, "_folder_lock", lambda folder: _NoLock())
    assert winlauncher._ensure(check=True) == {}
    assert not (scripts / "alice-app.exe").exists() and restored == [1]


class _NoLock:
    def __enter__(self):
        return True

    def __exit__(self, *a):
        return None


def test_the_restart_uses_a_current_launcher_or_the_real_python(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from alice import updater
    from alice.core import service

    (tmp_path / "pythonw.exe").write_text("")
    monkeypatch.setattr(service.sys, "executable", str(tmp_path / "alice-core.exe"))
    seen = []
    monkeypatch.setattr(updater, "restart", lambda argv, env=None, **k: seen.append(argv[0]))
    core = SimpleNamespace(store=SimpleNamespace(add_event=lambda *a, **k: None))
    service.Core._restart_process(core)  # type: ignore[arg-type]
    assert seen == [str(tmp_path / "pythonw.exe")]  # the copy is stale for this Python (path() is None): real one


def test_a_core_in_a_terminal_restarts_in_its_console(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from alice import updater
    from alice.core import service

    monkeypatch.setattr(service.sys, "executable", str(tmp_path / "python.exe"))
    monkeypatch.setattr(winlauncher, "path", lambda role: tmp_path / "alice-core.exe")
    seen = []
    monkeypatch.setattr(updater, "restart", lambda argv, env=None, **k: seen.append(argv[0]))
    service.Core._restart_process(SimpleNamespace(store=SimpleNamespace(add_event=lambda *a, **k: None)))  # type: ignore[arg-type]
    assert seen == [str(tmp_path / "python.exe")]


def test_no_launcher_takes_the_name_of_a_console_command():
    import tomllib

    project = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8"))
    commands = {f"{name}.exe".lower() for name in project["project"]["scripts"]}
    assert not commands & {name.lower() for name, _desc in winlauncher.ROLES.values()}  # Windows ignores the case


def test_shortcuts_of_the_old_app_launcher_move_to_the_new_one(monkeypatch, tmp_path):
    from alice import winident
    from alice.core import service

    monkeypatch.setattr(winlauncher, "target_dir", lambda: tmp_path)
    monkeypatch.setattr(winlauncher, "path", lambda role: tmp_path / winlauncher.ROLES[role][0])
    monkeypatch.setattr(winident, "shortcut_paths", lambda: [tmp_path / "ALICE.lnk"])
    monkeypatch.setattr(service, "autostart_path", lambda: tmp_path / "none.lnk")
    scripts = []
    monkeypatch.setattr(winlauncher.subprocess, "run",
                        lambda argv, **k: scripts.append(argv[-1]) or subprocess.CompletedProcess(argv, 0))
    winlauncher._marker().parent.mkdir(parents=True, exist_ok=True)
    winlauncher._marker().write_text(str(tmp_path), encoding="utf-8")  # written by 0.9.0, for ALICE.exe
    assert not winlauncher.shortcuts_current()
    assert winlauncher.retarget_shortcuts()
    assert f"'{str(tmp_path / 'alice.exe').lower()}'" in scripts[0]
    assert f"$s.TargetPath='{tmp_path / 'alice-app.exe'}'" in scripts[0]
    assert winlauncher.shortcuts_current()


def test_a_half_made_launcher_of_a_process_that_ended_is_cleared(tmp_path):
    src, dest = tmp_path / "pythonw.exe", tmp_path / "alice-core.exe"
    src.write_bytes(b"new")
    dest.write_bytes(b"old")
    (tmp_path / "alice-core.exe.new4242").write_bytes(b"half")
    (tmp_path / "alice-app.exe.new4242").write_bytes(b"another launcher's")
    winlauncher._replace(src, dest, lambda p: None)
    assert dest.read_bytes() == b"new"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["alice-app.exe.new4242", "alice-core.exe", "pythonw.exe"]
