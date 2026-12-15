"""Phone notifications on the computer (alice/home/phone_watch.py): app names, reading over ADB with the settings file
cached, polling in the background or in place, and the speak-now / batch-later decisions.

Everything runs offline: the settings file, the ADB device and the clock are replaced with fakes."""

from __future__ import annotations

import threading
import types

import pytest

from alice.home import phone_watch as pw
from alice.home.phone_watch import PhoneWatch


def n(app, title="", text=""):
    return {"app": app, "title": title, "text": text}


def watch(sent=None, ok=True, mode="normal", **kw):
    sent = [] if sent is None else sent
    box = {"mode": mode}

    def notify(x):
        sent.append(x)
        return ok

    w = PhoneWatch(notify, mode=lambda: box["mode"], read=kw.pop("read", lambda: []), clock=kw.pop("clock", lambda: 0.0),
                   **kw)
    w.box = box
    return w, sent


# ---------------------------------------------------------------- app names


@pytest.mark.parametrize("pkg, name", [
    ("com.whatsapp", "WhatsApp"), ("org.telegram.messenger", "Telegram"), ("com.android.mms", "Messages"),
    ("com.google.android.gm", "Gmail"), ("com.google.android.youtube", "YouTube"), ("com.facebook.katana", "Facebook"),
    ("com.spotify.music", "Music"), ("com.example.trendyol", "Trendyol"), ("single", "Single"),
])
def test_app_name(pkg, name):
    assert pw._app_name(pkg) == name


# ---------------------------------------------------------------- reading over ADB


class FakeDevice:
    made: list = []
    result: list | Exception = []

    def __init__(self, host, kind, adb):
        FakeDevice.made.append((host, kind, adb))

    def notifications(self):
        if isinstance(FakeDevice.result, Exception):
            raise FakeDevice.result
        return FakeDevice.result


@pytest.fixture
def adb(monkeypatch):
    import alice.config as config
    from alice.home import android

    conf = {"android": {"phone": "192.168.1.5:5555", "adb": "/opt/adb"}}
    loads = []

    def load_config():
        loads.append(1)
        if isinstance(conf, Exception):
            raise conf
        return types.SimpleNamespace(data=conf)

    FakeDevice.made, FakeDevice.result = [], [n("com.whatsapp", "Ahmet", "selam")]
    monkeypatch.setattr(config, "load_config", load_config)
    monkeypatch.setattr(android, "Device", FakeDevice)
    monkeypatch.setattr(android, "adb_path", lambda p="": f"resolved:{p}")
    clock = {"t": 1000.0}
    monkeypatch.setattr(pw.time, "time", lambda: clock["t"])
    return types.SimpleNamespace(conf=conf, loads=loads, clock=clock)


def test_reads_phone_notifications_over_adb(adb):
    w = PhoneWatch(lambda x: True, background=False)
    assert w._read_adb() == [n("com.whatsapp", "Ahmet", "selam")]
    assert FakeDevice.made == [("192.168.1.5:5555", "phone", "resolved:/opt/adb")]


def test_settings_file_is_read_again_only_every_five_minutes(adb):
    w = PhoneWatch(lambda x: True, background=False)
    w._read_adb()
    adb.clock["t"] += 200
    w._read_adb()
    assert len(adb.loads) == 1  # cached
    adb.conf["android"] = {}  # the phone was unpaired
    adb.clock["t"] += 101
    assert w._read_adb() is None
    assert len(adb.loads) == 2


def test_no_phone_configured_waits_silently(adb):
    adb.conf.pop("android")
    w = PhoneWatch(lambda x: True)
    assert w._read_adb() is None
    assert FakeDevice.made == []


def test_unreadable_settings_count_as_no_phone(adb, monkeypatch):
    import alice.config as config

    def broken():
        raise ValueError("bad toml")

    monkeypatch.setattr(config, "load_config", broken)
    assert PhoneWatch(lambda x: True)._read_adb() is None


def test_phone_out_of_reach_is_tried_again_later(adb):
    from alice.home.android import AdbError

    FakeDevice.result = AdbError("device offline")
    w = PhoneWatch(lambda x: True)
    assert w._read_adb() is None
    FakeDevice.result = [n("com.whatsapp", "A", "b")]
    assert w._read_adb() == [n("com.whatsapp", "A", "b")]  # no backoff: next poll reads again


def test_default_reader_is_adb():
    w = PhoneWatch(lambda x: True)
    assert w.read == w._read_adb
    assert w.name == "telefon" and w.EVERY == 20.0


# ---------------------------------------------------------------- polling


def test_collect_polls_in_place_at_most_every_interval():
    t = {"now": 100.0}
    reads = []
    w, _ = watch(read=lambda: reads.append(1) or [], clock=lambda: t["now"], background=False)
    assert w.collect() == []
    w.collect()
    t["now"] += w.EVERY - 0.1
    w.collect()
    assert len(reads) == 1
    t["now"] += 0.1
    w.collect()
    assert len(reads) == 2


def test_collect_reads_in_a_background_thread_and_waits_for_it():
    gate, started, reads = threading.Event(), threading.Event(), []
    t = {"now": 0.0}

    def slow_read():
        reads.append(1)
        started.set()
        gate.wait(5)
        return []

    w, _ = watch(read=slow_read, clock=lambda: t["now"])
    w.collect()
    assert started.wait(5)
    assert w._thread.name == "alice-phone" and w._thread.daemon
    t["now"] += 100
    w.collect()  # the slow read is still running: no second thread
    assert len(reads) == 1
    gate.set()
    w._thread.join(5)
    w.collect()
    w._thread.join(5)
    assert len(reads) == 2


def test_poll_without_phone_changes_nothing():
    w, sent = watch(read=lambda: None)
    w._poll()
    assert w.seen is None and sent == []


def test_poll_hands_items_to_the_decision():
    t = {"now": 0.0}
    items = [[n("com.whatsapp", "A", "eski")], [n("com.whatsapp", "A", "eski"), n("com.whatsapp", "B", "yeni")]]
    w, sent = watch(read=lambda: items.pop(0), clock=lambda: t["now"])
    w._poll()
    w._poll()
    assert [x.body for x in sent] == ["WhatsApp, B: yeni"]


# ---------------------------------------------------------------- decision


def test_first_read_only_remembers_what_is_already_there():
    w, sent = watch()
    assert w.handle([n("com.whatsapp", "A", "x"), n("com.google.android.gm", "Okul", "y")], 0) == []
    assert sent == [] and w.pending == {}


def test_message_is_spoken_as_a_phone_notification():
    w, sent = watch()
    w.handle([], 0)
    assert w.handle([n("org.telegram.messenger", "Ayşe", "geldim")], 1) == ["Telegram, Ayşe: geldim"]
    note = sent[0]
    assert (note.title, note.severity, note.topic, note.kind) == ("Phone", "info", "phone", "info")


def test_message_without_text_is_spoken_without_trailing_colon():
    w, _ = watch()
    w.handle([], 0)
    assert w.handle([n("com.google.android.dialer", "Cevapsız arama: Annem", "")], 1) == [
        "Phone, Cevapsız arama: Annem"]


def test_long_message_is_cut():
    w, _ = watch()
    w.handle([], 0)
    said = w.handle([n("com.whatsapp", "A", "x" * 500)], 1)
    assert len(said[0]) == 220


def test_messages_from_different_apps_are_spoken_in_order():
    w, _ = watch()
    w.handle([], 0)
    said = w.handle([n("org.telegram.messenger", "B", "2"), n("com.whatsapp", "A", "1")], 1)
    assert said == ["WhatsApp, A: 1", "Telegram, B: 2"]  # sorted by package name


def test_same_app_is_spoken_again_after_the_gap():
    w, _ = watch()
    w.handle([], 0)
    w.handle([n("com.whatsapp", "A", "1")], 10)
    assert w.handle([n("com.whatsapp", "A", "2")], 10 + pw.APP_GAP - 1) == []
    assert w.pending == {"com.whatsapp": 1}
    assert w.handle([n("com.whatsapp", "A", "3")], 10 + pw.APP_GAP) == ["WhatsApp, A: 3"]


def test_refused_message_still_starts_the_app_gap():
    """When the notifier holds a message back (quiet hours, focus), it is not reported as said, and the same app
    still waits out the gap."""
    w, sent = watch(ok=False)
    w.handle([], 0)
    assert w.handle([n("com.whatsapp", "A", "1")], 5) == []
    assert len(sent) == 1
    w.handle([n("com.whatsapp", "A", "2")], 6)
    assert len(sent) == 1 and w.pending == {"com.whatsapp": 1}


def test_system_notifications_are_ignored():
    w, _ = watch()
    w.handle([], 0)
    w.handle([n("com.android.systemui", "USB", "şarj"), n("com.google.android.gms", "Play", "x"),
              n("com.android.vending", "Güncelleme", "y"), n("com.android.providers.downloads", "İndirme", "z"),
              n("android", "Sistem", "w")], 1)
    assert w.pending == {}


def test_notification_that_comes_back_is_new_again():
    w, _ = watch()
    w.handle([], 0)
    item = n("com.whatsapp", "A", "tamam")
    w.handle([item], 100)
    w.handle([], 200)  # dismissed on the phone
    assert w.handle([item], 300) == ["WhatsApp, A: tamam"]


def test_digest_waits_for_an_hour_and_enough_notifications():
    t0 = 0.0
    w, _ = watch(clock=lambda: t0)
    w.handle([], 0)
    w.handle([n("com.google.android.gm", "a", "1"), n("com.google.android.gm", "b", "2"),
              n("com.google.android.youtube", "c", "3")], pw.DIGEST_EVERY - 1)
    assert sum(w.pending.values()) == 3  # an hour has not passed yet
    assert w.handle([], pw.DIGEST_EVERY) == ["3 notifications waiting on the phone: Gmail 2, YouTube 1."]
    assert w.pending == {}


def test_digest_with_too_few_notifications_keeps_them_for_the_next_hour():
    w, sent = watch()
    w.handle([], 0)
    w.handle([n("com.google.android.gm", "a", "1")], 10)
    assert w.handle([], pw.DIGEST_EVERY + 10) == []
    assert w.pending == {"com.google.android.gm": 1} and w.last_digest == pw.DIGEST_EVERY + 10
    w.handle([n("com.google.android.gm", "b", "2"), n("com.x.app", "c", "3")], pw.DIGEST_EVERY + 20)
    assert w.handle([], 2 * pw.DIGEST_EVERY + 10) == ["3 notifications waiting on the phone: Gmail 2, App 1."]
    assert len(sent) == 1


def test_digest_names_the_four_busiest_apps():
    w, _ = watch()
    w.handle([], 0)
    items = [n(f"com.app{i}.a{i}", str(i), str(k)) for i in range(6) for k in range(i + 1)]
    said = w.handle(items, pw.DIGEST_EVERY)
    assert said == ["21 notifications waiting on the phone: A5 6, A4 5, A3 4, A2 3."]


def test_refused_digest_keeps_the_count():
    w, sent = watch(ok=False)
    w.handle([], 0)
    w.handle([n("com.google.android.gm", str(i), "x") for i in range(3)], 10)
    assert w.handle([], pw.DIGEST_EVERY) == []
    assert len(sent) == 1 and sum(w.pending.values()) == 3


def test_digest_is_held_back_outside_normal_mode_and_comes_after():
    w, _ = watch(mode="game")
    w.handle([], 0)
    w.handle([n("com.google.android.gm", str(i), "x") for i in range(3)], 10)
    assert w.handle([], 2 * pw.DIGEST_EVERY) == []
    assert w.last_digest == 0  # the hour is not used up while held back
    w.box["mode"] = "normal"
    assert w.handle([], 2 * pw.DIGEST_EVERY + 20) == ["3 notifications waiting on the phone: Gmail 3."]


def test_messages_are_spoken_in_game_mode_too():
    w, _ = watch(mode="flight")
    w.handle([], 0)
    assert w.handle([n("com.discord", "Deniz", "gel")], 1) == ["Discord, Deniz: gel"]


def test_phone_texts_follow_the_turkish_interface(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "tr")
    w, sent = watch()
    w.handle([], 0)
    assert w.handle([n("com.android.mms", "Ayşe", "geldim")], 1) == ["Mesajlar, Ayşe: geldim"]
    assert sent[0].title == "Telefon"
