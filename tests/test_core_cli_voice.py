"""alice/core/cli.py: `alice feeds`, and how core events reach the user when the core runs with voice (spoken
notifications, the game-alert mute key and its beeps, chat delivery). Speaker, notifier, hotkeys and sounds are
fakes: nothing plays, no notification is shown, no microphone is opened."""

from __future__ import annotations

import io
import sys
import threading
import types

import pytest
from rich.console import Console

from alice.core import cli as core_cli
from alice.core.feeds import FeedMonitor, feeds_path
from alice.core.modes import Policy
from alice.core.notify import Notification


@pytest.fixture
def out(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(core_cli, "console", Console(file=buf, width=200, highlight=False, color_system=None))
    return buf.getvalue


FEED = """
[[feed]]
name = "chat"
connector = "discord"
action = "messages"
id_field = "id"
title = "{author}"
body = "{content}"
[feed.when]
any = ["alice"]
[feed.escalate]
regex = "acil"

[[feed]]
name = "friends"
connector = "steam"
action = "profile"
mode = "change"
watch = ["game"]
id_field = "steamid"
enabled = false
"""


def write_feeds(text: str = FEED) -> None:
    p = feeds_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


# alice feeds ----------------------------------------------------------------------------------------------------

def test_feeds_list_without_a_file(out):
    assert core_cli.feeds_cmd([]) == 0
    assert "no feeds" in out() and "alice feeds --new" in out()


def test_feeds_list_shows_each_feed_and_disabled_ones(out):
    write_feeds()
    assert core_cli.feeds_cmd(["list"]) == 0
    text = out()
    assert "chat" in text and "discord.messages" in text
    assert "friends" in text and "(off)" in text


def test_feeds_new_writes_a_template_that_loads(out):
    from alice.core.feeds import load_feeds

    assert core_cli.feeds_cmd(["--new"]) == 0
    assert "created" in out() and feeds_path().read_text(encoding="utf-8") == core_cli.FEED_TEMPLATE
    feeds, errors = load_feeds()
    assert [f.name for f in feeds] == ["example"]
    assert errors == ["feed off: example: channel_id not filled in"]  # the placeholder keeps it off until edited
    assert core_cli.feeds_cmd(["--new"]) == 1  # never overwrites
    assert "already exists" in out()


def test_feeds_shows_errors_from_the_file(out):
    write_feeds('[[feed]]\nname = "broken"\n')  # no connector/action
    assert core_cli.feeds_cmd([]) == 0
    assert "required" in out()


def test_feeds_test_runs_one_feed_with_the_network_faked(out, monkeypatch):
    write_feeds()
    asked = []

    def fetch(self, feed):
        asked.append(feed.name)
        return [{"id": 1, "author": "ali", "content": "alice bak"},
                {"id": 2, "author": "veli", "content": "selam"},
                {"id": 3, "author": "can", "content": "alice acil"}]

    monkeypatch.setattr(FeedMonitor, "_call_connector", fetch)
    assert core_cli.feeds_cmd(["--test", "chat"]) == 0
    text = out()
    assert asked == ["chat"] and "3 items, 2 meet the condition" in text
    lines = [ln for ln in text.splitlines() if ln.startswith("  ")]
    assert lines[0].lstrip().startswith("✓ ali — alice bak") and lines[1].lstrip().startswith("✗ veli")
    assert lines[2].lstrip().startswith("! can — alice acil")  # escalated: critical


def test_feeds_test_in_change_mode_explains_it(out, monkeypatch):
    write_feeds(FEED.replace("enabled = false\n", ""))
    monkeypatch.setattr(FeedMonitor, "_call_connector", lambda self, feed: [])
    assert core_cli.feeds_cmd(["--test", "friends"]) == 0
    assert "0 items" in out() and "change mode" in out()


def test_feeds_test_unknown_name_fails(out):
    write_feeds()
    assert core_cli.feeds_cmd(["--test", "nope"]) == 1
    assert "no such feed" in out() and "nope" in out()


def test_feeds_test_shows_a_fetch_error_instead_of_crashing(out, monkeypatch):
    write_feeds()

    def broken(self, feed):
        raise RuntimeError("discord is down")

    monkeypatch.setattr(FeedMonitor, "_call_connector", broken)
    assert core_cli.feeds_cmd(["--test", "chat"]) == 1
    assert "discord is down" in out()


def test_feeds_test_with_an_ask_condition_builds_a_decider(out, monkeypatch):
    write_feeds(FEED.replace('any = ["alice"]', 'ask = "Is it urgent?"'))
    from alice import decider as decider_mod
    from alice.providers import router as router_mod

    built = []

    class FakeDecider:
        def ask(self, *a, **k):
            return True

    monkeypatch.setattr(router_mod, "Router", lambda cfg: "router")
    monkeypatch.setattr(decider_mod.Decider, "from_config", classmethod(lambda cls, cfg, r: built.append(r) or FakeDecider()))
    monkeypatch.setattr(FeedMonitor, "_call_connector", lambda self, feed: [])
    assert core_cli.feeds_cmd(["--test", "chat"]) == 0
    assert built == ["router"]


# _raise_priority ------------------------------------------------------------------------------------------------

def test_raise_priority_only_on_windows_and_when_asked(monkeypatch):
    logs = []
    monkeypatch.setattr(core_cli.sys, "platform", "linux")
    core_cli._raise_priority({}, logs.append)
    assert logs == []
    monkeypatch.setattr(core_cli.sys, "platform", "win32")
    core_cli._raise_priority({"priority": "normal"}, logs.append)
    assert logs == []


def test_raise_priority_success_and_failure(monkeypatch):
    import psutil

    monkeypatch.setattr(core_cli.sys, "platform", "win32")
    nice = []
    monkeypatch.setattr(psutil, "ABOVE_NORMAL_PRIORITY_CLASS", 0x8000, raising=False)
    monkeypatch.setattr(psutil, "Process", lambda: types.SimpleNamespace(nice=nice.append))
    logs = []
    core_cli._raise_priority({}, logs.append)
    assert nice == [0x8000] and "above normal" in logs[0]

    def denied():
        raise psutil.AccessDenied()

    monkeypatch.setattr(psutil, "Process", lambda: types.SimpleNamespace(nice=lambda v: denied()))
    core_cli._raise_priority({"priority": "ABOVE_NORMAL"}, logs.append)
    assert "could not change the process priority" in logs[-1]


# _start_voice: spoken notifications and the alert mute key ---------------------------------------------------------

class FakeSpeaker:
    def __init__(self):
        self.said = []
        self.alerts_muted = False
        self.stopped = 0
        self.prewarmed = []
        self.released = 0
        self.tts = types.SimpleNamespace(release_gpu=self.release)

    def release(self):
        self.released += 1

    def say(self, text, emotion=None, severity="info", topic=""):
        self.said.append((text, emotion, severity, topic))

    def stop_alerts(self):
        self.stopped += 1

    def prewarm(self, lines, limit=0, log=None):
        self.prewarmed.append(limit)


class FakeHotkeys:
    instances: list = []

    def __init__(self, keys):
        self.keys = keys
        self.failed = ""
        self.started = False
        FakeHotkeys.instances.append(self)

    def start(self):
        self.started = True


@pytest.fixture
def voice_env(monkeypatch, out):
    """Fake the voice modules _start_voice imports. Returns handles; the mic is off unless the test turns it on."""
    env = types.SimpleNamespace(speaker=FakeSpeaker(), logs=[], mic=False, assistants=[], trimmed=[], saved=[],
                                threads=[])

    stt = types.SimpleNamespace(wake_gate=None, trim=env.trimmed.append)

    class FakeAssistant:
        def __init__(self, agent, speaker, stt, **kw):
            self.kw = kw
            env.assistants.append(self)

        def run(self):
            pass

    assistant = types.ModuleType("alice.voice.assistant")
    assistant.VoiceAssistant = FakeAssistant
    assistant.build_voice_agent = lambda cfg, inner_ui=None: ("agent", env.speaker, None)
    assistant.live_text_options = lambda v: {}
    assistant.make_live = lambda cfg, agent: None
    assistant.voice_log = env.logs.append
    mods = {
        "alice.voice.assistant": assistant,
        "alice.voice.social": types.SimpleNamespace(SocialWatch=lambda cfg, log=None: types.SimpleNamespace(reason=None)),
        "alice.voice.speaker_id": types.SimpleNamespace(SpeakerGate=types.SimpleNamespace(load=lambda cfg, log=None: None)),
        "alice.voice.audio": types.SimpleNamespace(mic_available=lambda: env.mic),
        "alice.voice.stt": types.SimpleNamespace(make_stt=lambda cfg: stt),
        "alice.voice.vocab": types.SimpleNamespace(known_names=lambda cfg: None),
        "alice.voice.corpus": types.SimpleNamespace(attach=lambda va, log=None: setattr(va, "corpus", True)),
    }
    # _start_voice imports this one for real. It must be loaded before the stand-ins are in place: afterwards it would
    # look for names they don't have, or keep one of them for the tests that follow (#1758).
    import alice.voice.one_model

    for name, mod in mods.items():
        monkeypatch.setitem(sys.modules, name, mod)
        # `from alice.voice import corpus` reads the package attribute first, which a real import left behind
        monkeypatch.setattr(alice.voice, name.rsplit(".", 1)[1], mod, raising=False)
    import alice.hotkeys
    from alice import config

    FakeHotkeys.instances = []
    monkeypatch.setattr(alice.hotkeys, "WinHotkeys", FakeHotkeys)
    monkeypatch.setattr(config, "set_config_value", lambda *a: env.saved.append(a))
    real_thread = threading.Thread

    def thread(*a, **k):  # keep track so tests can wait for the beep thread
        t = real_thread(*a, **k)
        env.threads.append(t)
        return t

    monkeypatch.setattr(threading, "Thread", thread)
    return env


def make_core():
    notifier = types.SimpleNamespace(channels=[])
    return types.SimpleNamespace(hooks=[], notifier=notifier, anticipator=types.SimpleNamespace(hooks=[]))


def make_cfg(**voice):
    return types.SimpleNamespace(data={"voice": {"prewarm_callouts": False, **voice}})


def test_notifications_are_spoken_unless_the_mode_is_silent(voice_env, out):
    core = make_core()
    assert core_cli._start_voice(make_cfg(), core) is None  # no microphone: only speaks notifications
    assert "no microphone" in out()
    speak = core.notifier.channels[-1]
    speak(Notification("Title", "Body text", "warn", "pc", emotion="calm"), Policy("normal"))
    speak(Notification("Only title", "", "info", "pc"), Policy("normal"))
    speak(Notification("Quiet", "shh", "info", "pc"), Policy("quiet", voice=False))
    speak(Notification("ALICE health report", "HTTP 402", "warn", "core", read_only=True), Policy("normal"))
    assert voice_env.speaker.said == [("Body text", "calm", "warn", "pc"), ("Only title", None, "info", "pc")]


def test_gpu_hook_trims_stt_and_releases_the_voice_gpu(voice_env):
    core = make_core()
    core_cli._start_voice(make_cfg(), core)
    hook = core.hooks[-1]
    hook(Policy("normal"))
    hook(Policy("flight", local_gpu=False))
    assert voice_env.trimmed == [True, False] and voice_env.speaker.released == 1


def test_mute_key_is_only_registered_on_windows(voice_env, monkeypatch):
    monkeypatch.setattr(core_cli.sys, "platform", "linux")
    core_cli._start_voice(make_cfg(game_mute_key="f9"), make_core())
    assert FakeHotkeys.instances == []


def start_with_mute_key(voice_env, monkeypatch, failed=""):
    monkeypatch.setattr(core_cli.sys, "platform", "win32")
    beeps = []
    winsound = types.ModuleType("winsound")
    winsound.Beep = lambda freq, ms: beeps.append(freq)
    monkeypatch.setitem(sys.modules, "winsound", winsound)
    orig_init = FakeHotkeys.__init__

    def init(self, keys):
        orig_init(self, keys)
        self.failed = failed

    monkeypatch.setattr(FakeHotkeys, "__init__", init)
    core_cli._start_voice(make_cfg(game_mute_key="f9"), make_core())
    hk = FakeHotkeys.instances[-1]
    return hk, beeps


def test_toggling_mutes_stops_alerts_saves_and_beeps(voice_env, monkeypatch, out):
    hk, beeps = start_with_mute_key(voice_env, monkeypatch)
    assert hk.started and list(hk.keys) == ["f9"] and "alert mute shortcut ready: f9" in voice_env.logs
    toggle = hk.keys["f9"]
    toggle()
    for t in voice_env.threads:
        t.join(5)
    sp = voice_env.speaker
    assert sp.alerts_muted and sp.stopped == 1 and voice_env.saved[-1] == ("voice", "game_alerts", False)
    assert beeps == [880, 440] and "game alert sound off" in out()
    toggle()
    for t in voice_env.threads:
        t.join(5)
    assert not sp.alerts_muted and sp.stopped == 1  # unmuting doesn't stop anything
    assert voice_env.saved[-1] == ("voice", "game_alerts", True) and beeps[2:] == [440, 880]
    assert "game alert sound on" in out()


def test_muted_core_still_delivers_notifications(voice_env, monkeypatch):
    """The mute key only silences game alerts inside the speaker: other notifications keep reaching the channels."""
    monkeypatch.setattr(core_cli.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winsound", types.SimpleNamespace(Beep=lambda f, ms: None))
    core = make_core()
    shown = []
    core.notifier.channels.append(lambda n, pol: shown.append(n.title))  # e.g. the desktop toast
    core_cli._start_voice(make_cfg(game_mute_key="f9"), core)
    FakeHotkeys.instances[-1].keys["f9"]()
    for t in voice_env.threads:
        t.join(5)
    assert voice_env.speaker.alerts_muted
    n = Notification("Disk almost full", "5 GB left", "warn", "pc")
    for channel in core.notifier.channels:
        channel(n, Policy("normal"))
    assert shown == ["Disk almost full"] and voice_env.speaker.said[-1][0] == "5 GB left"


def test_toggle_survives_a_config_write_error_and_a_failing_beep(voice_env, monkeypatch):
    hk, _ = start_with_mute_key(voice_env, monkeypatch)
    from alice import config

    def readonly(*a):
        raise OSError("read-only")

    monkeypatch.setattr(config, "set_config_value", readonly)

    def no_sound(freq, ms):
        raise RuntimeError("no sound card")

    monkeypatch.setattr(sys.modules["winsound"], "Beep", no_sound)
    hk.keys["f9"]()
    for t in voice_env.threads:
        t.join(5)
    assert voice_env.speaker.alerts_muted and any("could not save the game alert setting" in s for s in voice_env.logs)


def test_mute_key_registration_failure_is_logged(voice_env, monkeypatch):
    start_with_mute_key(voice_env, monkeypatch, failed="f9 is taken")
    assert any("could not register the alert mute shortcut" in s and "f9 is taken" in s for s in voice_env.logs)


def test_prewarm_is_scheduled_and_hooked_to_anticipation(voice_env, monkeypatch):
    timers = []

    class FakeTimer:
        def __init__(self, delay, fn, args=(), kwargs=None):
            timers.append((delay, kwargs))
            self.daemon = False

        def start(self):
            pass

    monkeypatch.setattr(threading, "Timer", FakeTimer)
    core = make_core()
    core_cli._start_voice(make_cfg(prewarm_callouts=True, prewarm_per_start=4), core)
    assert timers[0][0] == 120 and timers[0][1]["limit"] == 4
    core.anticipator.hooks[-1]()
    assert voice_env.speaker.prewarmed == [4]


def test_with_a_microphone_the_assistant_starts(voice_env):
    voice_env.mic = True
    gate = types.SimpleNamespace(warmed=False)
    gate.warm_up = lambda log=None: setattr(gate, "warmed", True)
    sys.modules["alice.voice.stt"].make_stt = lambda cfg: types.SimpleNamespace(wake_gate=gate, trim=lambda ok: None)
    va = core_cli._start_voice(make_cfg(ptt_key="f8", social_mode="ptt", follow_up=3), make_core())
    for t in voice_env.threads:
        t.join(5)
    assert va is voice_env.assistants[0] and gate.warmed
    # raw audio stays off disk by default (#1380): no corpus, no recent-sentence recordings
    assert not getattr(va, "corpus", False) and va.keep_recent is False
    assert va.kw["ptt_key"] == "f8" and va.kw["social_ptt"] is True and va.kw["follow_up"] == 3.0
    assert any(s.startswith("voice module started") for s in voice_env.logs)


def test_debug_trace_keeps_raw_voice_recordings(voice_env):
    voice_env.mic = True
    gate = types.SimpleNamespace(warmed=False, warm_up=lambda log=None: None)
    sys.modules["alice.voice.stt"].make_stt = lambda cfg: types.SimpleNamespace(wake_gate=gate, trim=lambda ok: None)
    cfg = make_cfg()
    cfg.data["safety"] = {"debug_trace": True}
    va = core_cli._start_voice(cfg, make_core())
    for t in voice_env.threads:
        t.join(5)
    assert getattr(va, "corpus", False) and va.keep_recent is True
    # turned on by hand without debug_trace: the user's own choice still counts
    va = core_cli._start_voice(make_cfg(corpus=True, keep_recent_audio=True), make_core())
    for t in voice_env.threads:
        t.join(5)
    assert getattr(va, "corpus", False) and va.keep_recent is True


# _start_app: delivering PR tracking output to a chat --------------------------------------------------------------

def test_chat_delivery(monkeypatch):
    import alice.app.host as app_host

    chats = {"busy": types.SimpleNamespace(busy=True), "free": types.SimpleNamespace(busy=False)}
    sent = []

    class State:
        def find_chat(self, sid):
            return chats.get(sid)

        def send(self, text, sid, background=False):
            assert background  # the PR watch's job is ALICE's own work, not the user's message (#1219)
            sent.append((sid, text))
            return (sid != "broken", "" if sid != "broken" else "socket closed")

        def create_project(self, d):
            return f"project:{d}"

    class FakeHost:
        def __init__(self, cfg, restart=None):
            self.state = None
            self.busy = True

        def start(self, background=True):
            return self

    monkeypatch.setattr(app_host, "AppHost", FakeHost)
    core = types.SimpleNamespace(restart=None)
    host = core_cli._start_app(types.SimpleNamespace(), core)
    assert core.busy_hook() is True
    assert core.chat_delivery("free", "x") == "the app isn't ready" and core.project_starter("d") is None
    host.state = State()
    assert core.chat_delivery("busy", "x") == "meşgul"  # busy chat: not interrupted, retried next tick
    assert core.chat_delivery("free", "fix CI") == "" and sent[-1] == ("free", "fix CI")
    assert core.chat_delivery("broken", "x") == "socket closed"
    assert core.project_starter("/p") == "project:/p"
