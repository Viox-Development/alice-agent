"""Per-app privacy exclusions: frames never carry an excluded app (#1380)."""

from __future__ import annotations

import types

import pytest

from alice.safety import privacy
from alice.safety.privacy import CapturePolicy, WindowInfo

W, H = 8, 6


def shot(left=0, top=0):
    """An mss-like ScreenShot: all-white BGRA pixels."""
    return types.SimpleNamespace(raw=bytearray(b"\xff" * (W * H * 4)), pos=types.SimpleNamespace(left=left, top=top),
                                 size=types.SimpleNamespace(width=W, height=H))


def black(s, x, y):
    off = (y * W + x) * 4
    return s.raw[off:off + 4] == bytearray(4)


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setattr(privacy, "_policy", CapturePolicy())
    monkeypatch.setattr(privacy, "_announced", set())
    yield


def test_policy_and_matching():
    pol = privacy.policy_from({"safety": {"never_capture_apps": ["1Password", " ", "1password"],
                                          "private_target_only": "KeePass"}})
    assert pol.never == ("1password",) and pol.private == ("keepass",) and pol.active
    assert not privacy.policy_from({}).active and not privacy.policy_from(None).active
    assert privacy.matching_app(pol.never, "Vault - 1Password", "") == "1password"
    assert privacy.matching_app(pol.never, "", "1PASSWORD.EXE") == "1password"
    assert privacy.matching_app(pol.never, "Notepad", "notepad.exe") == ""
    win = WindowInfo("Database - KeePass", "keepass.exe", (0, 0, 1, 1))
    assert privacy.excluded_app(win, pol) == "keepass"
    assert privacy.excluded_app(win, pol, target="fill the form in KeePass") == ""


def test_excluded_window_is_masked_and_others_are_untouched():
    pol = CapturePolicy(never=("1password",))
    wins = [WindowInfo("Vault - 1Password", "1Password.exe", (2, 1, 5, 4)), WindowInfo("Notepad", "notepad.exe", (0, 0, 8, 6))]
    s = privacy.guard_shot(shot(), pol=pol, windows=wins)
    assert all(black(s, x, y) for x in range(2, 5) for y in range(1, 4))
    assert not black(s, 0, 0) and not black(s, 5, 1) and not black(s, 7, 5)


def test_mask_follows_the_monitor_offset_and_clips():
    pol = CapturePolicy(never=("keepass",))
    # the shot is the second monitor at x=100; the window overlaps its left edge
    s = privacy.guard_shot(shot(left=100), pol=pol, windows=[WindowInfo("KeePass", "", (95, 0, 102, 2))])
    assert black(s, 0, 0) and black(s, 1, 1) and not black(s, 2, 0) and not black(s, 0, 2)
    s = privacy.guard_shot(shot(left=100), pol=pol, windows=[WindowInfo("KeePass", "", (0, 0, 50, 50))])
    assert not any(black(s, x, y) for x in range(W) for y in range(H))  # on the other monitor


def test_private_app_is_visible_only_as_the_named_target():
    pol = CapturePolicy(private=("keepass",))
    wins = [WindowInfo("KeePass", "KeePass.exe", (0, 0, 8, 6))]
    assert black(privacy.guard_shot(shot(), pol=pol, windows=wins), 3, 3)
    assert not black(privacy.guard_shot(shot(), target="KeePass", pol=pol, windows=wins), 3, 3)


def test_unknown_window_list_falls_back_to_the_window_in_front(monkeypatch):
    pol = CapturePolicy(never=("1password",))
    monkeypatch.setattr(privacy, "foreground_window", lambda: WindowInfo("1Password", "", None, True))
    s = privacy.guard_shot(shot(), pol=pol, windows=None)
    assert all(black(s, x, y) for x in range(W) for y in range(H))
    monkeypatch.setattr(privacy, "foreground_window", lambda: WindowInfo("Notepad", "", None, True))
    assert not black(privacy.guard_shot(shot(), pol=pol, windows=None), 0, 0)
    # an excluded window whose position is unknown: the whole frame
    s = privacy.guard_shot(shot(), pol=pol, windows=[WindowInfo("1Password", "", None)])
    assert black(s, 7, 5)


def test_inactive_policy_does_not_list_windows(monkeypatch):
    monkeypatch.setattr(privacy, "visible_windows", lambda fresh=False: pytest.fail("listed windows"))
    s = shot()
    assert privacy.guard_shot(s) is s and not black(s, 0, 0)


def test_every_screen_capture_grab_is_guarded(monkeypatch):
    """screen_capture() is where every mss grab passes: frame egress of an excluded app is blocked 100%."""
    import sys

    from alice.tools import imaging

    class FakeMss:
        monitors = [{"left": 0, "top": 0, "width": W, "height": H}]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def grab(self, mon):
            return shot()

    monkeypatch.setitem(sys.modules, "mss", types.SimpleNamespace(MSS=FakeMss))
    privacy.configure({"safety": {"never_capture_apps": ["1Password", "KeePass"]}})
    monkeypatch.setattr(privacy, "visible_windows",
                        lambda fresh=False: [WindowInfo("KeePass", "keepass.exe", (0, 0, W, H))])
    with imaging.screen_capture() as sct:
        assert sct.monitors == FakeMss.monitors
        s = sct.grab(sct.monitors[0])
    assert all(black(s, x, y) for x in range(W) for y in range(H))


def test_load_config_sets_the_process_policy(tmp_path, monkeypatch):
    from alice.config import alice_home, load_config

    home = alice_home()
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text('[safety]\nnever_capture_apps = ["Signal"]\ndebug_trace = true\n',
                                      encoding="utf-8")
    load_config()
    assert privacy.current_policy().never == ("signal",) and privacy.retain_raw_media()
    (home / "config.toml").write_text("", encoding="utf-8")
    cfg = load_config()
    assert not privacy.current_policy().active and not privacy.retain_raw_media(cfg)


def test_check_target():
    cfg = {"safety": {"never_capture_apps": ["1Password"], "private_target_only": ["KeePass"]}}
    assert privacy.check_target({}, title="", foreground=None) == ""
    assert "never_capture_apps" in privacy.check_target(cfg, title="1Password")
    note = WindowInfo("Notepad", "notepad.exe", None, True)
    assert privacy.check_target(cfg, foreground=note) == ""
    kp = WindowInfo("db.kdbx - KeePass", "KeePass.exe", None, True)
    assert "excluded" in privacy.check_target(cfg, foreground=kp)
    assert privacy.check_target(cfg, goal="type the password into KeePass", foreground=kp) == ""
    assert "cannot tell" in privacy.check_target(cfg, foreground=None)
    assert privacy.check_target(cfg, title="KeePass") == ""  # named as the target: private apps may be seen


def test_linux_window_list_from_wmctrl(monkeypatch):
    monkeypatch.setattr(privacy.shutil, "which", lambda name: "/usr/bin/wmctrl")
    out = "0x01  0 0  10 20 300 200 host Vault - 1Password\nbad line\n"
    wins = privacy._windows_linux(run=lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=out))
    assert wins == [WindowInfo("Vault - 1Password", "", (10, 20, 310, 220))]
    assert privacy._windows_linux(run=lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="")) is None
    monkeypatch.setattr(privacy.shutil, "which", lambda name: None)
    assert privacy._windows_linux() is None


def test_visible_windows_caches_and_failures_are_unknown(monkeypatch):
    calls = []
    monkeypatch.setattr(privacy, "_cache", {"at": -1e9, "wins": None})
    monkeypatch.setattr(privacy.sys, "platform", "linux")

    def listing(run=None):
        calls.append(1)
        raise OSError("broken")

    monkeypatch.setattr(privacy, "_windows_linux", listing)
    assert privacy.visible_windows(fresh=True) is None
    assert privacy.visible_windows() is None and len(calls) == 1


def test_first_frame_notice_names_the_provider_once(monkeypatch):
    shown, lines = [], []
    from alice.hud import client

    monkeypatch.setattr(client, "show", lambda kind, ttl=3.0, **f: shown.append(f) or True)
    assert privacy.announce_frames("claude", emit=lines.append)
    assert not privacy.announce_frames("claude", emit=lines.append)
    assert privacy.announce_frames("gemini", emit=lines.append)
    assert not privacy.announce_frames("")
    assert len(lines) == 2 and "claude" in lines[0] and "gemini" in lines[1]
    assert shown[0]["id"] == "frame-consent"


def test_grab_screen_announces_the_serving_provider(monkeypatch):
    from alice.tools import computer

    seen = []
    monkeypatch.setattr(privacy, "announce_frames", lambda p, emit=None: seen.append(p))
    ctx = types.SimpleNamespace(router=types.SimpleNamespace(model_for=lambda role: "cliproxy-claude:opus"), emit=None)
    computer._announce_frames(ctx)
    ctx.router = None
    computer._announce_frames(ctx)
    assert seen == ["cliproxy-claude"]
