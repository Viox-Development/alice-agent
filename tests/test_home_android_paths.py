"""Edge paths of the ADB helpers for Android TVs and phones (alice/home/android.py)."""

from __future__ import annotations

import subprocess

import pytest

from alice.home import android


class Adb:
    """Stands in for android.run: answers by the first matching fragment, records every command."""

    def __init__(self, replies=None):
        self.calls: list[list[str]] = []
        self.replies = replies or {}

    def __call__(self, cmd, timeout=15):
        self.calls.append(cmd)
        joined = " ".join(cmd)
        for fragment, reply in self.replies.items():
            if fragment in joined:
                if isinstance(reply, BaseException):
                    raise reply
                out, err, code = reply if isinstance(reply, tuple) else (reply, "", 0)
                return subprocess.CompletedProcess(cmd, code, out, err)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def shells(self):
        return [c[-1] for c in self.calls if "shell" in c]


@pytest.fixture
def adb(monkeypatch):
    fake = Adb()
    monkeypatch.setattr(android, "run", fake)
    monkeypatch.setattr(android.shutil, "which", lambda n: "/usr/bin/adb")
    monkeypatch.setattr(android.net, "network_mismatch", lambda host: "")
    return fake


def _record(pkg, title=None, text=None):
    lines = [f"  NotificationRecord(0x1 pkg={pkg} user=UserHandle{{0}} id=1)"]
    if title is not None:
        lines.append(f"        android.title=String ({title})")
    if text is not None:
        lines.append(f"        android.text=String ({text})")
    return "\n".join(lines)


def test_notifications_skip_records_without_title_or_text():
    dump = "\n".join(["header", _record("com.whatsapp"), _record("com.google.android.gm", text="Staj programı")])
    assert android.parse_notifications(dump) == [{"app": "com.google.android.gm", "title": "", "text": "Staj programı"}]


def test_notifications_stop_at_the_limit_and_drop_repeats():
    dump = "\n".join(["header"] + [_record("com.whatsapp", "Abla", "Ekmek al")] * 2
                     + [_record(f"com.app{i}", f"t{i}") for i in range(5)])
    got = android.parse_notifications(dump, limit=3)
    assert got == [{"app": "com.whatsapp", "title": "Abla", "text": "Ekmek al"},
                   {"app": "com.app0", "title": "t0", "text": ""}, {"app": "com.app1", "title": "t1", "text": ""}]


def test_unknown_key_lists_the_valid_ones(adb):
    with pytest.raises(android.AdbError, match="unknown key: rewind. Valid: home, back"):
        android.Device("192.168.1.50").keys("rewind")
    assert adb.calls == []


@pytest.mark.parametrize("times, sent, said", [(0, 1, "tv: up"), (3, 3, "tv: up x3"), (99, 30, "tv: up x30")])
def test_key_presses_are_clamped(adb, times, sent, said):
    assert android.Device("192.168.1.50").keys("up", times) == said
    assert adb.shells() == ["input keyevent " + " ".join(["KEYCODE_DPAD_UP"] * sent)]


@pytest.mark.parametrize("wake, said", [("Awake", "tv: açık"), ("Asleep", "tv: uykuda"), ("", "tv: bilinmiyor")])
def test_power_status(adb, wake, said):
    adb.replies = {"mWakefulness": f"mWakefulness={wake}" if wake else ""}
    assert android.Device("192.168.1.50").power("status") == said
    assert not any("keyevent" in s for s in adb.shells())


@pytest.mark.parametrize("state, wake, key", [
    ("on", "Asleep", "KEYCODE_WAKEUP"), ("on", "Awake", None),
    ("off", "Awake", "KEYCODE_SLEEP"), ("off", "Asleep", None),
    ("toggle", "Awake", "KEYCODE_POWER"), ("toggle", "Asleep", "KEYCODE_POWER")])
def test_power_only_presses_what_changes_the_state(adb, state, wake, key):
    adb.replies = {"mWakefulness": f"mWakefulness={wake}"}
    assert android.Device("192.168.1.50").power(state) == f"tv: {state}"
    pressed = [s for s in adb.shells() if s.startswith("input keyevent")]
    assert pressed == ([f"input keyevent {key}"] if key else [])


def test_resolve_app_from_table_package_or_search(adb):
    adb.replies = {"pm list packages": "package:tr.com.exxen.tv\npackage:tr.com.exxen.tv.beta\nother line\n"}
    tv = android.Device("192.168.1.50")
    assert tv.resolve_app(" Netflix ") == "com.netflix.ninja"
    assert tv.resolve_app("com.example.player") == "com.example.player"
    assert adb.calls == []  # neither needs the package list
    assert tv.resolve_app("exxen") == "tr.com.exxen.tv"  # the shortest match wins
    with pytest.raises(android.AdbError, match="no app called 'blutv' found"):
        tv.resolve_app("blutv")


def test_resolve_app_uses_the_phone_table_for_a_phone(adb):
    assert android.Device("192.168.1.9:41233", "phone").resolve_app("whatsapp") == "com.whatsapp"


def test_open_app_starts_an_intent_action(adb):
    assert android.Device("192.168.1.9:41233", "phone").open_app("kamera") == "phone: opened kamera"
    assert adb.shells() == ["am start -a android.media.action.STILL_IMAGE_CAMERA"]


def test_open_app_on_a_tv_falls_back_to_the_normal_launcher(adb):
    adb.replies = {"LEANBACK_LAUNCHER": "** No activities found to run, monkey aborted.", "monkey": "Events injected: 1"}
    assert android.Device("192.168.1.50").open_app("kodi") == "tv: opened kodi"
    assert adb.shells() == ["monkey -p org.xbmc.kodi -c android.intent.category.LEANBACK_LAUNCHER 1",
                            "monkey -p org.xbmc.kodi -c android.intent.category.LAUNCHER 1"]


@pytest.mark.parametrize("kind, host", [("tv", "192.168.1.50"), ("phone", "192.168.1.9:41233")])
def test_open_app_without_any_launcher(adb, kind, host):
    adb.replies = {"monkey": "** No activities found to run, monkey aborted."}
    with pytest.raises(android.AdbError, match="could not start com.spotify.* \\(it has no launcher\\)"):
        android.Device(host, kind).open_app("spotify")
    assert len(adb.shells()) == (2 if kind == "tv" else 1)


def test_push_failure_is_explained(adb):
    adb.replies = {"push": ("", "adb: error: device offline", 1)}
    with pytest.raises(android.AdbError, match="is not connected"):
        android.Device("192.168.1.9:41233", "phone").push("/tmp/a.pdf")


def test_push_reports_the_folder(adb):
    assert android.Device("192.168.1.9:41233", "phone").push("/tmp/a.pdf", "/sdcard/Documents/") == (
        "sent: /sdcard/Documents/")
    assert adb.calls[-1][-3:] == ["push", "/tmp/a.pdf", "/sdcard/Documents/"]


def test_pair_failure_passes_the_adb_message_on(adb):
    adb.replies = {"pair": ("", "Failed: Unable to start pairing client.", 1)}
    with pytest.raises(android.AdbError, match="^Failed: Unable to start pairing client.$"):
        android.pair("192.168.1.11:37351", "016607")
    adb.replies = {"pair": ("", "", 1)}
    with pytest.raises(android.AdbError, match="^pairing failed$"):
        android.pair("192.168.1.11:37351", "016607")


def test_find_connect_address_tries_open_ports_after_mdns(adb, monkeypatch):
    sleeps = []
    monkeypatch.setattr(android.net, "open_ports", lambda ip, ports: [37351, 40001, 40002, 40003])
    adb.replies = {"mdns": "", "192.168.1.11:40001": TimeoutError("slow"),
                   "192.168.1.11:40002": "failed to connect to 192.168.1.11:40002",
                   "192.168.1.11:40003": "connected to 192.168.1.11:40003"}
    assert android.find_connect_address("192.168.1.11", skip=37351, tries=2, wait=0.5,
                                        sleep=sleeps.append) == "192.168.1.11:40003"
    assert sleeps == [0.5]  # one wait between the two mDNS looks
    tried = [c[-1] for c in adb.calls if c[1] == "connect"]
    assert tried == ["192.168.1.11:40001", "192.168.1.11:40002", "192.168.1.11:40003"]  # the pairing port is skipped


def test_find_connect_address_gives_up_after_six_ports(adb, monkeypatch):
    monkeypatch.setattr(android.net, "open_ports", lambda ip, ports: list(range(40000, 40010)))
    adb.replies = {"mdns": "", "connect": "cannot connect to 192.168.1.11"}
    assert android.find_connect_address("192.168.1.11", tries=1, sleep=lambda s: None) is None
    assert len([c for c in adb.calls if c[1] == "connect"]) == 6


@pytest.mark.parametrize("err", [OSError("adb vanished"), android.AdbError("adb not found")])
def test_mdns_errors_mean_no_address(adb, err):
    adb.replies = {"mdns": err}
    assert android.mdns_connect_address("192.168.1.11") is None


def test_mdns_without_adb_means_no_address(monkeypatch):
    monkeypatch.setattr(android.shutil, "which", lambda n: None)
    monkeypatch.setattr(android, "run", lambda *a, **k: pytest.fail("adb is not installed"))
    assert android.mdns_connect_address("192.168.1.11") is None


def test_mdns_ignores_other_hosts_and_pairing_services(adb):
    adb.replies = {"mdns": ("List of discovered mdns services\n"
                            "adb-1\t_adb-tls-pairing._tcp.\t192.168.1.11:37351\n"
                            "adb-2\t_adb-tls-connect._tcp.\t192.168.1.12:41000\n")}
    assert android.mdns_connect_address("192.168.1.11") is None
