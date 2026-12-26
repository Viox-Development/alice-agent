"""#1198: ALICE's AppUserModelID: registry registration, shortcut stamping, toast XML, the once-only migration."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from xml.dom import minidom

from alice import winident
from alice.winident import register as real_register
from alice.winident import stamp_shortcut as real_stamp
from alice.winident import toast as real_toast
from alice.winident import toast_xml


class _Key:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Winreg(SimpleNamespace):
    """A fake winreg: one key's values in a dict, every write counted."""

    HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_SZ = 1, 2, 4, 1

    def __init__(self, values=None, fail=False):
        super().__init__(values=dict(values or {}), writes=[], opened=[], fail=fail)

    def CreateKeyEx(self, root, path, reserved, access):
        if self.fail:
            raise PermissionError("denied")
        self.opened.append(path)
        return _Key()

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        self.writes.append(name)
        self.values[name] = value


def test_register_writes_name_and_icon_once(monkeypatch, tmp_path):
    reg = _Winreg()
    monkeypatch.setitem(sys.modules, "winreg", reg)
    monkeypatch.setattr(winident.sys, "platform", "win32")
    icon = tmp_path / "alice.png"
    assert real_register(icon) is True
    assert reg.opened == [r"Software\Classes\AppUserModelId\Viox.ALICE"]
    assert reg.values == {"DisplayName": "ALICE", "IconUri": str(icon), "IconBackgroundColor": "0"}
    reg.writes.clear()
    assert real_register(icon) is True and reg.writes == []  # idempotent: nothing rewritten on the next start


def test_register_fails_quietly(monkeypatch):
    monkeypatch.setitem(sys.modules, "winreg", _Winreg(fail=True))
    monkeypatch.setattr(winident.sys, "platform", "win32")
    assert real_register() is False
    monkeypatch.setattr(winident.sys, "platform", "linux")
    assert real_register() is False


def test_toast_xml_escapes_text_and_is_valid():
    xml = toast_xml('Disk <C:> & "D:"', "it's 95%")
    doc = minidom.parseString(xml)
    texts = [t.firstChild.data for t in doc.getElementsByTagName("text")]
    assert texts == ['Disk <C:> & "D:"', "it's 95%"]
    assert doc.documentElement.getAttribute("launch") == "open"
    assert len(minidom.parseString(toast_xml("only a title")).getElementsByTagName("text")) == 1


def test_toast_off_windows_is_false(monkeypatch):
    monkeypatch.setattr(winident.sys, "platform", "linux")
    assert real_toast("t", "b") is False


def test_stamp_shortcut_sets_the_aumid_on_each_lnk(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(winident.sys, "platform", "win32")
    monkeypatch.setattr(winident.subprocess, "run",
                        lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=0))
    a, b = tmp_path / "ALICE.lnk", tmp_path / "Hayat's" / "ALICE.lnk"
    assert real_stamp([a, b, tmp_path / "notes.txt"]) is True
    script = calls[0][-1]
    assert calls[0][:2] == ["powershell", "-NoProfile"]
    assert f"[AliceLnk]::Stamp('{a}','Viox.ALICE');" in script
    assert "[AliceLnk]::Stamp('" + str(b).replace("'", "''") + "','Viox.ALICE');" in script
    assert "notes.txt" not in script
    assert "9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3" in script  # PKEY_AppUserModel_ID, property 5
    assert real_stamp([]) is False


def test_stamp_shortcut_failure_is_false(monkeypatch, tmp_path):
    monkeypatch.setattr(winident.sys, "platform", "win32")
    monkeypatch.setattr(winident.subprocess, "run", lambda cmd, **kw: SimpleNamespace(returncode=1))
    assert real_stamp([tmp_path / "ALICE.lnk"]) is False


def test_existing_shortcuts_are_stamped_once(monkeypatch, tmp_path):
    lnk = tmp_path / "ALICE.lnk"
    stamped = []
    monkeypatch.setattr(winident, "shortcut_paths", lambda: [lnk])
    monkeypatch.setattr(winident, "stamp_shortcut", lambda paths, aumid=winident.AUMID: stamped.append(paths) or True)
    winident._stamp_existing()
    winident._stamp_existing()
    assert stamped == [[lnk]]


def test_a_failed_stamp_is_tried_again_next_start(monkeypatch, tmp_path):
    results = iter([False, True])
    seen = []
    monkeypatch.setattr(winident, "shortcut_paths", lambda: [tmp_path / "ALICE.lnk"])
    monkeypatch.setattr(winident, "stamp_shortcut", lambda paths, aumid=winident.AUMID: seen.append(1) or next(results))
    winident._stamp_existing()
    winident._stamp_existing()
    winident._stamp_existing()
    assert len(seen) == 2


def test_claim_is_a_no_op_off_windows(monkeypatch):
    monkeypatch.setattr(winident.sys, "platform", "darwin")
    monkeypatch.setattr(winident, "set_process_id", lambda aumid=winident.AUMID: 1 / 0)
    winident.claim()


def test_the_shortcut_pinned_to_the_taskbar_counts_too(monkeypatch, tmp_path):
    pinned = tmp_path / "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar/ALICE.lnk"
    pinned.parent.mkdir(parents=True)
    monkeypatch.setattr(winident, "_shell_folder", lambda csidl: tmp_path if csidl == 0x1A else None)
    assert winident.shortcut_paths() == []
    pinned.write_bytes(b"x")
    assert winident.shortcut_paths() == [pinned]
