"""Covers the paths of alice/app/system.py that test_system_panel.py leaves out."""

from __future__ import annotations

import os
import sys
import threading
import time
import types

import pytest

from alice.app import system
from alice.config import Config, alice_home, default_config_dict
from alice.core import service
from alice.voice import stt as stt_mod


def cfg():
    return Config(default_config_dict())


def wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


class FakeMic:
    def __init__(self, loud=True, fail_read=False):
        self.loud, self.fail_read = loud, fail_read

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def read(self):
        if self.fail_read:
            raise OSError("device unplugged")
        time.sleep(0.003)
        return (b"\x00\x20" if self.loud else b"\0\0") * 480


def _run_mic(**kw):
    t = system.MicTest(cfg(), seconds=kw.pop("seconds", 0.05), **kw)
    t._run()  # synchronous: the thread body
    return t.view()


# _events


def test_events_lists_recent_events_with_short_bodies():
    from alice.core.store import Store

    with Store() as st:
        st.add_event("error", "takvim", "x" * 400)
    evs = system._events()
    assert evs[0]["title"] == "takvim" and len(evs[0]["body"]) == 300 and evs[0]["kind"] == "error"


def test_events_survive_a_broken_database(monkeypatch):
    from alice.core import store

    def boom(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(store, "Store", boom)
    assert system._events() == []


# _wait_lock_released


def test_wait_lock_returns_without_a_lock_file():
    (alice_home() / "core.pid").unlink(missing_ok=True)
    system._wait_lock_released(123, sleep=lambda s: pytest.fail("no wait"))


def test_wait_lock_returns_when_another_pid_holds_it():
    lock = alice_home() / "core.pid"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("999", encoding="utf-8")
    system._wait_lock_released(123, sleep=lambda s: pytest.fail("no wait"))
    lock.unlink()


def test_wait_lock_returns_when_the_holder_is_dead():
    lock = alice_home() / "core.pid"
    lock.parent.mkdir(parents=True, exist_ok=True)
    dead = 2**22 + 12345
    lock.write_text(str(dead), encoding="utf-8")
    system._wait_lock_released(dead, sleep=lambda s: pytest.fail("no wait"))
    lock.unlink()


def test_wait_lock_gives_up_after_the_timeout(monkeypatch):
    lock = alice_home() / "core.pid"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(str(os.getpid()), encoding="utf-8")
    slept = []
    system._wait_lock_released(os.getpid(), sleep=slept.append, timeout=0.0)
    assert slept == []
    clock = iter([0.0, 0.1, 0.2, 99.0])
    monkeypatch.setattr(system.time, "monotonic", lambda: next(clock))
    system._wait_lock_released(os.getpid(), sleep=slept.append, timeout=1.0)
    assert slept == [0.3, 0.3]
    lock.unlink()


# stop_core


def test_stop_core_when_nothing_runs(monkeypatch):
    monkeypatch.setattr(service, "read_state", lambda: {"running": False})
    monkeypatch.setattr(service, "request_stop", lambda: pytest.fail("nothing to stop"))
    assert system.stop_core() is True


def test_stop_core_waits_for_a_core_that_is_still_closing(monkeypatch):
    monkeypatch.setattr(service, "read_state", lambda: {"running": False})
    monkeypatch.setattr(service, "request_stop", lambda: pytest.fail("it is already closing"))
    holders = [4242, None]
    monkeypatch.setattr(service, "lock_holder", lambda: holders.pop(0))
    waited = []
    monkeypatch.setattr(system, "_wait_lock_released", lambda pid, sleep: waited.append(pid))
    assert system.stop_core() is True
    assert waited == [4242]


def test_stop_core_cleans_up_when_the_process_cannot_be_found(monkeypatch):
    import psutil

    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "pid": None})
    monkeypatch.setattr(service, "request_stop", lambda: None)
    released = []
    monkeypatch.setattr(service, "release_lock_of", lambda pid: released.append(pid))
    monkeypatch.setattr(psutil, "Process", lambda pid: pytest.fail("pid None never reaches psutil"))
    service.state_path().parent.mkdir(parents=True, exist_ok=True)
    service.state_path().unlink(missing_ok=True)
    service.stop_path().unlink(missing_ok=True)
    assert system.stop_core(wait=0, sleep=lambda s: None) is True  # state and stop files already gone: no error
    assert released == [None]


def test_stop_core_tolerates_a_process_that_vanished(monkeypatch):
    import psutil

    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "pid": 2**22 + 12345})
    monkeypatch.setattr(service, "request_stop", lambda: None)
    monkeypatch.setattr(service, "release_lock_of", lambda pid: None)

    def gone(pid):
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(psutil, "Process", gone)
    service.state_path().parent.mkdir(parents=True, exist_ok=True)
    service.state_path().write_text("{}", encoding="utf-8")
    assert system.stop_core(wait=0, sleep=lambda s: None) is True
    assert not service.state_path().exists()


# MicTest


def test_mic_test_reports_a_missing_package():
    def mic():
        raise ModuleNotFoundError("No module named 'sounddevice'", name="sounddevice")

    v = _run_mic(mic=mic)
    assert v["state"] == "error" and v["message"] == "sounddevice is not installed"


def test_mic_test_missing_package_without_a_name():
    def mic():
        raise ModuleNotFoundError("gone")

    assert _run_mic(mic=mic)["message"] == "sounddevice is not installed"


def test_mic_test_reports_a_microphone_that_will_not_open():
    def mic():
        raise OSError("busy")

    v = _run_mic(mic=mic)
    assert v["state"] == "error" and v["message"] == "could not open the microphone: busy"


def test_mic_test_reports_a_read_error():
    v = _run_mic(mic=lambda: FakeMic(fail_read=True))
    assert v["state"] == "error" and v["message"] == "could not read the microphone: device unplugged"


def test_mic_test_reports_an_stt_error():
    class Bad:
        def transcribe(self, audio):
            raise stt_mod.STTError("no engine")

    v = _run_mic(mic=FakeMic, stt=lambda c: Bad())
    assert v["state"] == "done" and v["message"] == "could not transcribe: no engine"


def test_mic_test_sound_but_no_speech():
    class Empty:
        last = ""

        def transcribe(self, audio):
            return "   "

    v = _run_mic(mic=FakeMic, stt=lambda c: Empty())
    assert v["state"] == "done" and v["message"] == "sound came in but no speech was understood" and v["engine"] == ""


def test_mic_test_defaults_to_the_real_microphone_and_stt(monkeypatch):
    from alice.voice import audio

    class Router:
        last = "local"

        def transcribe(self, a):
            return "selam"

    monkeypatch.setattr(audio, "Microphone", FakeMic)
    monkeypatch.setattr(stt_mod, "make_stt", lambda c: Router())
    v = _run_mic()
    assert v["state"] == "done" and v["text"] == "selam" and v["engine"] == "local"


def test_mic_test_view_is_a_copy():
    t = system.MicTest(cfg())
    v = t.view()
    v["state"] = "hacked"
    assert t.view()["state"] == "idle"


# SystemPanel


def test_view_survives_a_broken_stt_router(monkeypatch):
    def boom(c):
        raise RuntimeError("bad config")

    monkeypatch.setattr(stt_mod, "make_stt", boom)
    v = system.SystemPanel(cfg()).view()
    assert v["voice"]["stt"] == [] and isinstance(v["events"], list)


def test_view_lists_stt_engines_and_voice_settings(monkeypatch):
    monkeypatch.setattr(stt_mod, "make_stt", lambda c: types.SimpleNamespace(
        engines=[types.SimpleNamespace(name="groq"), types.SimpleNamespace(name="whisper")]))
    c = cfg()
    c.data.setdefault("voice", {}).update({"enabled": True, "wake_phrase": False, "ptt_key": "f8"})
    v = system.SystemPanel(c).view()["voice"]
    assert v["stt"] == ["groq", "whisper"] and v["enabled"] is True and v["wake_phrase"] is False
    assert v["ptt_key"] == "f8"


def test_restart_in_core_false_without_a_hook_or_core(monkeypatch):
    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "pid": os.getpid()})
    assert system.SystemPanel(cfg())._restart_in_core() is False  # no restart hook
    monkeypatch.setattr(service, "read_state", lambda: {"running": False})
    assert system.SystemPanel(cfg(), restart_core=lambda: True)._restart_in_core() is False


def test_background_refuses_a_second_operation(monkeypatch):
    gate = threading.Event()
    p = system.SystemPanel(cfg())
    assert p._background("starting", gate.wait) == {"ok": True}
    res = p._background("stopping", lambda: None)
    assert res["ok"] is False and res["error"].startswith("starting")
    gate.set()
    assert wait(lambda: not p._busy)


def test_background_clears_busy_even_when_the_operation_fails():
    p = system.SystemPanel(cfg())
    done = threading.Event()

    def fail():
        done.set()
        raise RuntimeError("x")

    old = threading.excepthook
    threading.excepthook = lambda args: None
    try:
        p._background("starting", fail)
        assert done.wait(5) and wait(lambda: not p._busy)
    finally:
        threading.excepthook = old


def test_action_start_and_stop(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "start_detached", lambda: calls.append("start"))
    monkeypatch.setattr(system, "stop_core", lambda: calls.append("stop"))
    monkeypatch.setattr(system.time, "sleep", lambda s: None)
    p = system.SystemPanel(cfg())
    assert p.action("start", {})["ok"]
    assert wait(lambda: calls == ["start"] and not p._busy)
    assert p.action("stop", {})["ok"]
    assert wait(lambda: calls == ["start", "stop"] and not p._busy)


def test_action_autostart_reports_install_errors(monkeypatch):
    def boom():
        raise PermissionError("denied")

    monkeypatch.setattr(service, "install_autostart", boom)
    res = system.SystemPanel(cfg()).action("autostart", {"on": True})
    assert res == {"ok": False, "error": "could not install: denied"}


def test_action_voice_off_restarts_a_running_core(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "pid": os.getpid() + 1})
    monkeypatch.setattr(service, "start_detached", lambda: calls.append("start"))
    monkeypatch.setattr(system, "stop_core", lambda: calls.append("stop"))
    monkeypatch.setattr(system.time, "sleep", lambda s: None)
    p = system.SystemPanel(cfg())
    assert p.action("voice", {"on": False})["ok"]
    assert wait(lambda: calls == ["stop", "start"] and not p._busy)
    assert p.cfg.data["voice"]["enabled"] is False


def test_action_mic_test_starts_the_test(monkeypatch):
    p = system.SystemPanel(cfg())
    monkeypatch.setattr(p.mic_test, "start", lambda: {"ok": True, "started": 1})
    assert p.action("mic_test", {}) == {"ok": True, "started": 1}


def test_packages_report_missing_modules(monkeypatch):
    monkeypatch.setitem(sys.modules, "pystray", None)
    import importlib.util as iu

    real = iu.find_spec
    monkeypatch.setattr(iu, "find_spec", lambda name, *a: None if name == "pystray" else real(name, *a))
    pk = {p["name"]: p["ok"] for p in system.SystemPanel(cfg()).view()["packages"]}
    assert pk["pystray"] is False
