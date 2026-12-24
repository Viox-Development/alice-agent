"""alice.voice.corpus: the paths the corpus tests don't reach (broken manifests, lock and disk errors, the replay
assistant's wiring). Whisper, the voice print and the assistant are fakes; nothing loads a model or plays audio."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from alice.voice import corpus
from alice.voice.audio import Audio
from tests.conftest import patch_sleep


@pytest.fixture(autouse=True)
def no_corpus_env(monkeypatch):
    monkeypatch.delenv("ALICE_CORPUS", raising=False)


def _audio(seconds=0.5):
    return Audio(b"\1\0" * int(16000 * seconds), 16000)


def _row(**kw):
    row = {"id": "a", "path": "audio/a.wav", "dur": 1.0, "label": "uyanmaliydi"}
    row.update(kw)
    return json.dumps(row)


# ---------------------------------------------------------------------------------------------- manifest
def test_manifest_skips_lines_it_cannot_use_and_keeps_the_rest(tmp_path):
    lines = [
        "{not json",
        "[1, 2]",  # was AttributeError: 'list' object has no attribute 'items'
        "5",
        json.dumps({"path": "audio/x.wav", "label": "belirsiz"}),  # no id: was TypeError
        _row(id=7),
        _row(id="ok1", extra="ignored"),
        _row(id="ok2", state=["direct"], orig="old", dur="2.5", ts="yesterday"),
        _row(id="ok3", dur=None),
    ]
    (tmp_path / "manifest.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    cases = corpus.load_manifest(tmp_path)
    assert [c.id for c in cases] == ["ok1", "ok2", "ok3"]
    assert cases[1].state == {} and cases[1].orig == {} and cases[1].dur == 2.5 and cases[1].ts == 0.0
    assert cases[2].dur == 0.0
    assert corpus.to_label(cases)  # sorting by ts works on the cleaned rows


def test_collector_keeps_working_on_a_manifest_with_a_broken_line(tmp_path):
    (tmp_path / "manifest.jsonl").write_text("[]\n", encoding="utf-8")
    c = corpus.Collector(tmp_path)
    c.on_decision(_audio(), {"woke": True, "reason": "uyandi", "head": "Alice"})  # was AttributeError
    c.on_correct("Sana demedim.")
    assert [x.label for x in corpus.load_manifest(tmp_path)] == ["uyanmamaliydi"]


def test_replay_and_import_survive_non_object_state_in_the_manifest(tmp_path):
    base, recent = tmp_path / "corpus", tmp_path / "recent"
    base.mkdir()
    (base / "manifest.jsonl").write_text(_row(id="old", orig=["x"], state="armed") + "\n", encoding="utf-8")
    recent.mkdir()
    _audio().save(recent / "r1.wav")
    assert corpus.import_recent(recent=recent, base=base) == 1  # was AttributeError: 'list' ... 'get'


def test_relabel_and_remove_report_an_unknown_id(tmp_path):
    corpus.add(_audio(), "uyanmaliydi", case_id="20261212-090000-001", base=tmp_path)
    assert corpus.relabel("nope", tmp_path, label="belirsiz") is False
    got = corpus.remove("nope", tmp_path)
    assert got is False
    assert [c.label for c in corpus.load_manifest(tmp_path)] == ["uyanmaliydi"]


def test_save_manifest_retries_a_manifest_another_process_is_reading(tmp_path, monkeypatch):
    real = Path.replace
    fails = [2]

    def replace(self, target):
        if Path(target).name == "manifest.jsonl" and fails[0]:
            fails[0] -= 1
            raise PermissionError("in use")
        return real(self, target)

    slept = []
    monkeypatch.setattr(Path, "replace", replace)
    patch_sleep(monkeypatch, corpus, slept.append)
    case = corpus.Case("a", "audio/a.wav", 1.0, "belirsiz")
    corpus.save_manifest([case], tmp_path)
    assert slept == [0.1, 0.1]
    assert [c.id for c in corpus.load_manifest(tmp_path)] == ["a"]


def test_save_manifest_gives_up_after_five_tries_and_leaves_no_temp_file(tmp_path, monkeypatch):
    def replace(self, target):
        raise PermissionError("in use")

    slept = []
    monkeypatch.setattr(Path, "replace", replace)
    patch_sleep(monkeypatch, corpus, slept.append)
    with pytest.raises(PermissionError):
        corpus.save_manifest([corpus.Case("a", "audio/a.wav", 1.0, "belirsiz")], tmp_path)
    assert len(slept) == 4
    assert list(tmp_path.glob("*.tmp")) == []  # the copy used to stay behind on every failed save


def test_lock_timeout_message_is_english(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "manifest.lock").write_text("", encoding="utf-8")
    with pytest.raises(TimeoutError, match="the corpus manifest is locked"):
        with corpus._locked(tmp_path, wait=0.0):
            pass


# ---------------------------------------------------------------------------------------------- collector
def test_settle_waits_for_the_next_decision_when_relabel_fails(tmp_path, monkeypatch):
    c = corpus.Collector(tmp_path)
    c.on_decision(_audio(), {"woke": True, "reason": "uyandi", "head": "Alice"})
    c.CONFIRM_AFTER = -1

    def locked(*a, **k):
        raise TimeoutError("locked")

    monkeypatch.setattr(corpus, "relabel", locked)
    c.on_decision(_audio(), {"woke": False, "reason": "kisa"})
    assert len(c._pending) == 1  # kept for the next try
    monkeypatch.undo()
    c.on_decision(_audio(), {"woke": False, "reason": "kisa"})
    assert c._pending == [] and corpus.load_manifest(tmp_path)[0].confidence == "guclu"


def test_correction_with_only_the_correction_sentence_pending(tmp_path):
    c = corpus.Collector(tmp_path)
    c.on_decision(_audio(), {"woke": True, "reason": "uyandi", "head": "Alice sana demedim"})
    logged = []
    c.log = logged.append
    c.on_correct("Alice sana demedim")
    (case,) = corpus.load_manifest(tmp_path)
    assert case.label == "uyanmaliydi" and case.confidence == "guclu" and case.note == "düzeltme cümlesi"
    assert logged == [] and c._pending == []


def test_attach_wires_the_collector_into_the_assistant(tmp_path):
    va = types.SimpleNamespace()
    logs = []
    c = corpus.attach(va, tmp_path, logs.append)
    assert isinstance(c, corpus.Collector) and c.base == tmp_path and c.log == logs.append
    assert va.on_decision == c.on_decision and va.on_correct == c.on_correct


# ---------------------------------------------------------------------------------------------- replay stand-ins
def test_replay_stand_ins_do_nothing():
    agent, spk, live, sink = corpus._Agent(), corpus._Speaker(), corpus._Live(["Ece"]), corpus._Sink()
    assert agent.ui is None and agent.run_turn("hi") == "" and agent.stop() is None
    assert spk.say("hi", "calm", wait=True) is True and spk.stop() is None and spk.wait(1) is None
    assert spk.speaking is False and spk.last_cut is None
    assert live.available and live.names() == ["Ece"]
    got = live.discard()
    assert live.prefetch("x") is None and got is None and live.converse(1, a=2) is None
    assert sink.put("job") is None


def test_deterministic_forces_temperature_zero_on_the_loaded_model():
    calls = []

    class Model:
        def transcribe(self, *a, **k):
            calls.append(k)
            return "ok"

    model = Model()
    gate = types.SimpleNamespace(_load=lambda: model)
    corpus._deterministic(gate)
    assert gate._load() is model
    assert model.transcribe("audio", temperature=[0.0, 0.2, 0.4], beam_size=1) == "ok"
    assert calls == [{"temperature": 0.0, "beam_size": 1}]


# ---------------------------------------------------------------------------------------------- build_replay_assistant
@pytest.fixture
def replay_deps(monkeypatch, tmp_path):
    from alice import config as config_mod
    from alice.voice import assistant as A
    from alice.voice import speaker_id as sid
    from alice.voice import stt as stt_mod
    from alice.voice import vocab

    monkeypatch.setattr(A, "voice_log", A.voice_log)  # build_replay_assistant replaces it: put it back afterwards
    seen = types.SimpleNamespace(gates=[], spk=[], va=[], profile={"vec": [1.0]}, cfg={"voice": {}}, names=["Ece"])

    class Gate:
        def __init__(self, model, language):
            self.model, self.language = model, language
            self.heard = ("Alice saat kaç", 0.9)
            seen.gates.append(self)

        def _load(self):
            return types.SimpleNamespace(transcribe=lambda *a, **k: k)

        def transcribe(self, audio):
            return self.heard

    class SpeakerGate:
        def __init__(self, profile, embedder, threshold=None):
            seen.spk.append((profile, embedder, threshold))

    class VA:
        def __init__(self, agent, speaker, stt, live=None, speaker_gate=None):
            self.agent, self.speaker, self.stt, self.live, self.speaker_gate = agent, speaker, stt, live, speaker_gate
            seen.va.append(self)

    def load_config():
        if isinstance(seen.cfg, Exception):
            raise seen.cfg
        return types.SimpleNamespace(data=seen.cfg)

    def known_names(cfg):
        if isinstance(seen.names, Exception):
            raise seen.names
        return seen.names

    monkeypatch.setattr(stt_mod, "WakeGate", Gate)
    monkeypatch.setattr(sid, "load_profile", lambda path: seen.profile)
    monkeypatch.setattr(sid, "Embedder", lambda path: ("embedder", path))
    monkeypatch.setattr(sid, "SpeakerGate", SpeakerGate)
    monkeypatch.setattr(A, "VoiceAssistant", VA)
    monkeypatch.setattr(config_mod, "load_config", load_config)
    monkeypatch.setattr(vocab, "known_names", known_names)
    return seen


def test_replay_assistant_wires_local_whisper_voice_print_and_fakes(replay_deps, tmp_path):
    from alice.voice import assistant as A
    from alice.voice import speaker_id as sid

    replay_deps.cfg = {"voice": {"speaker_threshold": "0.52"}}
    va = corpus.build_replay_assistant(home=tmp_path, wake_model="small")
    (gate,) = replay_deps.gates
    assert (gate.model, gate.language) == ("small", "tr")
    assert gate._load().transcribe(temperature=0.4) == {"temperature": 0.0}  # deterministic by default
    assert va.stt.wake_gate is gate and va.stt.engines == [] and va.stt.second_ear is None
    assert va.stt.transcribe(_audio()) == "Alice saat kaç"
    gate.heard = None
    assert va.stt.transcribe(_audio()) == ""
    (profile, embedder, threshold) = replay_deps.spk[0]
    assert profile == {"vec": [1.0]} and embedder == ("embedder", tmp_path / "models" / sid.MODEL_NAME)
    assert threshold == 0.52 and va.speaker_gate is not None
    assert isinstance(va.agent, corpus._Agent) and isinstance(va.speaker, corpus._Speaker)
    assert va.live.names() == ["Ece"] and isinstance(va._jobs, corpus._Sink)
    assert A.voice_log("anything") is None  # replay writes nothing to the real voice.log


def test_replay_assistant_threshold_and_names_given_or_unreadable(replay_deps, tmp_path):
    replay_deps.cfg = RuntimeError("no config")
    replay_deps.names = RuntimeError("no config")
    va = corpus.build_replay_assistant(home=tmp_path, deterministic=False)
    assert replay_deps.spk[0][2] is None and va.live.names() == []
    assert "temperature" not in replay_deps.gates[0]._load().transcribe(beam_size=1)
    va = corpus.build_replay_assistant(home=tmp_path, threshold=0.4, names=["Mert"])
    assert replay_deps.spk[1][2] == 0.4 and va.live.names() == ["Mert"]


def test_replay_assistant_without_a_profile_or_the_voice_print(replay_deps, tmp_path):
    from alice.config import alice_home

    replay_deps.profile = None
    va = corpus.build_replay_assistant()  # home defaults to ALICE's voice folder
    assert va.speaker_gate is None and replay_deps.spk == []
    va = corpus.build_replay_assistant(home=tmp_path, speaker=False)
    assert va.speaker_gate is None
    assert alice_home().name  # the default home came from the (fake) ALICE home


# ---------------------------------------------------------------------------------------------- import, play
def test_import_treats_an_unreadable_or_non_object_side_file_as_missing(tmp_path):
    recent, base = tmp_path / "recent", tmp_path / "corpus"
    recent.mkdir()
    for name, side in (("a", "[1, 2]"), ("b", '"woke"'), ("c", "{broken")):
        _audio().save(recent / f"{name}.wav")
        (recent / f"{name}.json").write_text(side, encoding="utf-8")
    assert corpus.import_recent(recent=recent, base=base) == 3  # was AttributeError on the list
    labels = {c.id: (c.label, c.bucket) for c in corpus.load_manifest(base)}
    assert set(labels.values()) == {("uyanmamaliydi", "konusma-yok")}


def test_play_sends_the_samples_to_the_sound_card(tmp_path, monkeypatch):
    played = []
    sd = types.SimpleNamespace(play=lambda data, rate: played.append((list(data[:2]), rate)),
                               wait=lambda: played.append("waited"))
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    _audio().save(tmp_path / "a.wav")
    corpus.play(tmp_path / "a.wav")
    assert played == [([1, 1], 16000), "waited"]


def test_play_without_a_sound_card_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    corpus.play(tmp_path / "missing.wav")


# ---------------------------------------------------------------------------------------------- report
def _rows():
    return [
        {"id": "u1", "label": "uyanmaliydi", "bucket": "pozitif", "confidence": "guclu", "expect": True,
         "woke": True, "reason": "uyandi", "spk": 0.61, "unstable": False, "ms": 900, "dur": 2.0},
        {"id": "o1", "label": "uyanmamaliydi", "bucket": "baska-konusmaci", "confidence": "guclu", "expect": False,
         "woke": False, "reason": "ses_izi", "spk": 0.12, "unstable": False, "ms": 700, "dur": 3.0},
    ]


@pytest.mark.parametrize("keep, line", [
    (("u1", "o1"), "Voice print    : user min 0.610 | other speaker max 0.120"),
    (("u1",), "Voice print    : user min 0.610 | other speaker max -"),
    (("o1",), "Voice print    : user min - | other speaker max 0.120"),
])
def test_report_shows_the_voice_print_range_it_has(keep, line):
    rows = [r for r in _rows() if r["id"] in keep]
    rep = {"rows": rows, **corpus.metrics(rows)}
    assert line in corpus.format_report(rep).splitlines()


def test_report_leaves_out_the_voice_print_line_without_scores():
    rows = [dict(r, spk=None) for r in _rows()]
    assert "Voice print" not in corpus.format_report({"rows": rows, **corpus.metrics(rows)})
