"""Edge paths of ``alice.voice.lang``, ``alice.voice.latency`` and ``alice.voice.social``.

Everything is faked: the latency log lives in the isolated ALICE_HOME, the Windows registry and psutil are
stand-ins in ``sys.modules``, and no real process list or microphone is read.
"""

from __future__ import annotations

import json
import sys
import time
import types

import pytest

from alice.voice import lang, latency, social

# ---------------------------------------------------------------------------------------------------------------
# lang


def test_foreign_reads_the_speech_language_when_none_is_given(monkeypatch):
    import alice.i18n

    monkeypatch.setattr(alice.i18n, "speech_language", lambda: "en")
    assert lang.foreign("ich bin nicht bereit und das ist klar") is True
    monkeypatch.setattr(alice.i18n, "speech_language", lambda: "tr")
    assert lang.foreign("şunu aç, haritayı göster bana") is False


def test_foreign_in_english_mode_keeps_english_and_flags_other_languages():
    assert lang.foreign("can you open the map please", language="en") is False
    assert lang.foreign("ich bin nicht bereit und das ist klar", language="en") is True
    assert lang.foreign("¿qué es esto, señor? gracias", language="en") is True
    # Turkish letters and words count against English speech
    assert lang.foreign("şunu aç bir de şimdi değil", language="en") is True
    # one stray word is not enough
    assert lang.foreign("open the map gracias", language="en") is False


def test_foreign_in_another_language_checks_only_the_writing_system():
    assert lang.foreign("ich bin nicht bereit und das ist klar", language="de") is False
    assert lang.foreign("Привет, как дела у тебя", language="de") is True


def test_foreign_in_turkish_mode_with_only_ascii_letters():
    assert lang.foreign("ich bin nicht bereit und das ist klar", language="tr") is True
    assert lang.foreign("bunu yap sonra bir de oyun", language="tr") is False


# ---------------------------------------------------------------------------------------------------------------
# latency


def test_record_trims_the_file_when_it_grows_too_big(monkeypatch):
    path = latency.log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    old = json.dumps({"ts": time.time() - 90 * 86400, "kind": "live", "s": 1.0})
    path.write_text((old + "\n") * 13_000, encoding="utf-8")  # ~650 kB of rows older than KEEP_DAYS
    latency.record("live", 2.5, model="m")
    rows = path.read_text(encoding="utf-8").splitlines()
    assert len(rows) == 1 and json.loads(rows[0])["s"] == 2.5


def test_record_never_raises_when_the_log_cannot_be_written(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(latency, "log_path", lambda: blocker / "voice" / "latency.jsonl")
    latency.record("live", 1.0)  # parent is a file: OSError is swallowed


def test_load_skips_broken_rows_instead_of_failing_the_summary():
    path = latency.log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    good = {"ts": now, "kind": "live", "s": 1.5}
    path.write_text("\n".join([
        "not json",
        json.dumps([1, 2]),
        json.dumps({"ts": "yesterday", "kind": "live", "s": 1.0}),
        json.dumps({"ts": None, "kind": "live", "s": 1.0}),
        json.dumps({"ts": now, "s": 1.0}),
        json.dumps({"ts": now, "kind": ["live"], "s": 1.0}),
        json.dumps({"ts": now, "kind": "live", "s": True}),
        json.dumps({"ts": now, "kind": "live", "s": "2"}),
        '{"ts": %f, "kind": "live", "s": NaN}' % now,
        json.dumps(good),
    ]) + "\n", encoding="utf-8")
    assert latency.load() == [good]
    assert latency.summary().startswith("live: 1 turns, median 1.5 s")


@pytest.mark.parametrize("marker", ['{"last": null}', '{"last": [1]}', '{"last": "soon"}', "[]", "{"])
def test_weekly_report_starts_over_on_a_broken_marker(marker):
    latency.record("live", 2.0)
    path = latency.log_path().with_name("latency-report.json")
    path.write_text(marker, encoding="utf-8")
    now = time.time()
    assert latency.weekly_report(now) == ""
    assert json.loads(path.read_text(encoding="utf-8")) == {"last": now}


def test_weekly_report_survives_an_unwritable_marker(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(latency, "log_path", lambda: blocker / "voice" / "latency.jsonl")
    assert latency.weekly_report(time.time()) == ""  # first start, marker cannot be written


def test_weekly_report_still_reports_when_the_marker_cannot_be_updated(monkeypatch):
    latency.record("live", 2.0)
    marker = latency.log_path().with_name("latency-report.json")
    now = time.time()
    marker.write_text(json.dumps({"last": now - 8 * 86400}), encoding="utf-8")
    real = type(marker).write_text

    def refuse(self, *a, **kw):
        if self.name == "latency-report.json":
            raise OSError("read-only")
        return real(self, *a, **kw)

    monkeypatch.setattr(type(marker), "write_text", refuse)
    assert "live: 1 turns" in latency.weekly_report(now)


# ---------------------------------------------------------------------------------------------------------------
# social


class _Key:
    def __init__(self, names=(), values=None):
        self.names = list(names)
        self.values = values or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _winreg(roots: dict, values: dict) -> types.SimpleNamespace:
    def open_key(root, path):
        if path in roots:
            return roots[path]
        if path in values:
            return _Key(values=values[path])
        raise OSError("missing key")

    def enum_key(key, index):
        if index >= len(key.names):
            raise OSError("no more keys")
        return key.names[index]

    def query(key, name):
        if name not in key.values:
            raise OSError("missing value")
        return (key.values[name], 0)

    return types.SimpleNamespace(HKEY_CURRENT_USER=1, OpenKey=open_key, EnumKey=enum_key, QueryValueEx=query)


def test_mic_users_windows_skips_missing_keys_values_and_the_nonpackaged_entry(monkeypatch):
    fake = _winreg(
        # no NonPackaged key at all; the store key lists NonPackaged itself and an app without values
        {social.MIC_KEY: _Key(names=["NonPackaged", "Broken_x", "Zoom_x"])},
        {"Zoom_x": {"LastUsedTimeStart": 5, "LastUsedTimeStop": 0}, "Broken_x": {"LastUsedTimeStart": 5}},
    )
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert social.mic_users() == ["Zoom_x"]


def test_running_names_lowercases_process_names(monkeypatch):
    procs = [types.SimpleNamespace(info={"name": "DCS.exe"}), types.SimpleNamespace(info={"name": None})]
    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(process_iter=lambda attrs: iter(procs)))
    assert social.running_names() == {"dcs.exe", ""}


def test_running_names_is_empty_when_psutil_fails(monkeypatch):
    def boom(attrs):
        raise RuntimeError("access denied")

    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(process_iter=boom))
    assert social.running_names() == set()


def test_social_watch_survives_failing_mic_and_process_lists():
    def boom():
        raise RuntimeError("registry gone")

    watch = social.SocialWatch(mics=boom, procs=boom, every=0)
    assert watch.reason() == ""


def test_social_watch_logs_only_when_the_reason_changes():
    seen: list[str] = []
    mics = ["C:#Program Files#Discord#Discord.exe"]
    watch = social.SocialWatch(mics=lambda: mics, procs=lambda: set(), every=0, log=seen.append)
    assert watch.reason() == "in a Discord voice call"
    assert watch.reason() == "in a Discord voice call"
    mics = []
    assert watch.reason() == ""
    assert seen == ["selective wake: in a Discord voice call ('Alice' must start the sentence)", "selective wake off"]


def _cfg(voice):
    return types.SimpleNamespace(data={"voice": voice})


def test_social_watch_reads_social_mode_and_extra_apps_from_config():
    watch = social.SocialWatch(_cfg({"social_mode": False}), mics=lambda: ["discord.exe"], procs=set, every=0)
    assert watch.reason() == ""
    watch = social.SocialWatch(_cfg({"social_apps": ["Mumble"]}), mics=lambda: ["mumble.exe"], procs=set, every=0)
    assert watch.reason() == "in a Mumble voice call"


def test_social_apps_given_as_one_string_is_one_app_not_its_letters():
    cfg = _cfg({"social_apps": "Mumble"})
    watch = social.SocialWatch(cfg, mics=lambda: ["C:#Games#unity.exe"], procs=set, every=0)
    assert watch.reason() == ""  # used to match the letter "u"
    assert "mumble" in watch.voice_apps and "u" not in watch.voice_apps
    watch = social.SocialWatch(cfg, mics=lambda: ["mumble"], procs=set, every=0)
    assert watch.reason() == "in a Mumble voice call"


def test_empty_social_app_names_do_not_match_every_microphone_user():
    watch = social.SocialWatch(_cfg({"social_apps": ["", "  "]}), mics=lambda: ["obs64.exe"], procs=set, every=0)
    assert watch.reason() == ""


@pytest.mark.parametrize("cfg", [
    types.SimpleNamespace(data={"voice": None}),
    types.SimpleNamespace(data={"voice": "off"}),
    types.SimpleNamespace(data=None),
    types.SimpleNamespace(data=[]),
    _cfg({"social_apps": 5}),
    object(),
])
def test_social_watch_falls_back_to_defaults_on_an_odd_config(cfg):
    watch = social.SocialWatch(cfg, mics=lambda: [], procs=lambda: {"aces"}, every=0)
    assert watch.enabled is True
    assert watch.voice_apps == social.VOICE_APPS
    assert watch.reason() == "War Thunder is open"


def test_short_text_and_junk():
    assert lang.foreign("que?", language="tr") is False  # too short to judge
    assert lang.junk("---") and lang.junk("<no speech detected>") and lang.junk(None)
    assert not lang.junk("Alice, haritayı aç")
