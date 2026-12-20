"""Voice corpus: importing recent recordings, the manifest lock and replay (#537).

Everything here uses fake audio and a fake assistant, so no Whisper or voice print model is ever loaded.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest

from alice.config import alice_home
from alice.voice import corpus
from alice.voice.audio import Audio


@pytest.fixture(autouse=True)
def no_corpus_env(monkeypatch):
    monkeypatch.delenv("ALICE_CORPUS", raising=False)  # the corpus lives under the fake ALICE home of conftest


def _wav(path: Path, seconds: float = 0.5, rate: int = 16000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Audio.silence(seconds, rate).save(path)
    return path


def _recent() -> Path:
    return alice_home() / "voice" / "recent"


class FakeAssistant:
    """Stands in for VoiceAssistant: records the state replay set up and returns a fixed decision."""

    def __init__(self, decision=None):
        self.decision_to_give = decision or {"woke": True, "reason": "uyandi", "spk": 0.61, "head": "Alice saat kaç"}
        self.calls = []
        self.decision = {}
        self.muted = True
        self._awaiting_answer = True
        self._unwoken, self._score, self._barge = "old", 0.9, True

    def handle_audio(self, audio, direct=False, ptt=False):
        self.calls.append({
            "seconds": audio.seconds, "direct": direct, "ptt": ptt, "muted": self.muted,
            "armed": self.armed_until > 0, "called": self._called_until, "armed_until": self.armed_until,
            "social": self.social(), "awaiting": self._awaiting_answer,
            "reset": (self._unwoken, self._score, self._barge),
        })
        self.decision = dict(self.decision_to_give)


# -- import_recent -------------------------------------------------------------------------------------------------


def test_two_recent_recordings_are_imported_once():
    recent = _recent()
    _wav(recent / "20261211-101500-001.wav")
    (recent / "20261211-101500-001.json").write_text(json.dumps(
        {"woke": False, "reason": "uyandirma_yok", "spk": 0.55, "head": "", "direct": False, "muted": True,
         "path": "x"}), encoding="utf-8")
    _wav(recent / "20261211-101502-002.wav", seconds=1.0)
    (recent / "20261211-101502-002.json").write_text(json.dumps(
        {"woke": True, "reason": "uyandi", "spk": 0.7, "head": "alice hava nasıl", "armed": True}), encoding="utf-8")
    (recent / "notes.txt").write_text("not audio", encoding="utf-8")
    logged = []

    assert corpus.import_recent(log=logged.append) == 2

    base = corpus.root()
    assert base == alice_home() / "voice" / "corpus"  # under the fake home, never the real ~/.alice
    cases = {c.id: c for c in corpus.load_manifest(base)}
    assert set(cases) == {"20261211-101500-001", "20261211-101502-002"}

    quiet = cases["20261211-101500-001"]
    assert (quiet.label, quiet.bucket, quiet.confidence) == ("uyanmamaliydi", "konusma-yok", "guclu")
    assert quiet.labeled_by == "içe-alma"
    assert quiet.state == {"direct": False, "muted": True}  # only the assistant state keys are kept
    assert quiet.orig == {"reason": "uyandirma_yok", "spk": 0.55, "head": "", "path": "x"}
    assert quiet.dur == 0.5 and quiet.wav(base).exists()

    woke = cases["20261211-101502-002"]
    assert (woke.label, woke.bucket, woke.confidence) == ("belirsiz", "pozitif", "zayif")
    assert woke.state == {"armed": True} and woke.dur == 1.0
    assert Audio.load(woke.wav(base)).rate == 16000
    assert len(logged) == 2 and "belirsiz" in logged[1]

    assert corpus.import_recent() == 0  # a second import adds nothing
    assert len(corpus.load_manifest(base)) == 2


def test_new_recording_after_an_import_is_the_only_one_added(tmp_path):
    recent, base = tmp_path / "recent", tmp_path / "corpus"
    _wav(recent / "a.wav")
    assert corpus.import_recent(recent=recent, base=base) == 1
    _wav(recent / "b.wav")
    assert corpus.import_recent(recent=recent, base=base) == 1
    assert [c.id for c in corpus.load_manifest(base)] == ["a", "b"]


def test_recording_already_in_the_corpus_under_another_id_is_skipped(tmp_path):
    recent, base = tmp_path / "recent", tmp_path / "corpus"
    _wav(recent / "old-take.wav")
    corpus.add(recent / "old-take.wav", "uyanmaliydi", case_id="renamed", orig={"recent": "x/old-take.wav"}, base=base)
    assert corpus.import_recent(recent=recent, base=base) == 0


def test_other_speaker_keeps_no_text(tmp_path):
    recent, base = tmp_path / "recent", tmp_path / "corpus"
    _wav(recent / "friend.wav")
    (recent / "friend.json").write_text(json.dumps(
        {"woke": False, "reason": "ses_izi", "spk": 0.1, "head": "özel bir cümle"}), encoding="utf-8")
    assert corpus.import_recent(recent=recent, base=base) == 1
    (case,) = corpus.load_manifest(base)
    assert case.bucket == "baska-konusmaci" and case.orig["head"] == ""


def test_missing_or_broken_side_file_is_replayed_with_the_assistant(tmp_path):
    recent, base = tmp_path / "recent", tmp_path / "corpus"
    _wav(recent / "no-side.wav")
    _wav(recent / "bad-side.wav")
    (recent / "bad-side.json").write_text("{not json", encoding="utf-8")
    va = FakeAssistant({"woke": False, "reason": "uyandirma_yok", "spk": 0.5, "head": "naber"})

    assert corpus.import_recent(va, recent=recent, base=base) == 2

    assert len(va.calls) == 2  # each one replayed from its own path, with no saved state
    assert all(c["direct"] is False and c["ptt"] is False for c in va.calls)
    cases = {c.id: c for c in corpus.load_manifest(base)}
    assert {c.label for c in cases.values()} == {"uyanmamaliydi"}
    assert cases["no-side"].orig["head"] == "naber" and cases["no-side"].bucket == "negatif-konusma"


def test_without_a_side_file_or_an_assistant_the_recording_is_unsure_silence(tmp_path):
    recent, base = tmp_path / "recent", tmp_path / "corpus"
    _wav(recent / "bare.wav")
    assert corpus.import_recent(recent=recent, base=base) == 1
    (case,) = corpus.load_manifest(base)
    assert (case.label, case.bucket) == ("uyanmamaliydi", "konusma-yok")


def test_no_recent_folder_imports_nothing(tmp_path):
    assert corpus.import_recent(recent=tmp_path / "missing", base=tmp_path / "corpus") == 0
    assert corpus.load_manifest(tmp_path / "corpus") == []


# -- _locked -------------------------------------------------------------------------------------------------------


def _append_slowly(base: Path, n: int, tag: str) -> None:
    """Read, wait, write: without the lock, two of these at once lose each other's entries."""
    for i in range(n):
        with corpus._locked(base):
            cases = corpus.load_manifest(base)
            time.sleep(0.002)
            cases.append(corpus.Case(f"{tag}-{i}", f"audio/{tag}-{i}.wav", 1.0, "belirsiz"))
            corpus.save_manifest(cases, base)


def test_two_threads_writing_the_manifest_lose_no_entry(tmp_path):
    base = tmp_path / "corpus"
    threads = [threading.Thread(target=_append_slowly, args=(base, 15, tag)) for tag in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    ids = [c.id for c in corpus.load_manifest(base)]
    assert sorted(ids) == sorted([f"a-{i}" for i in range(15)] + [f"b-{i}" for i in range(15)])
    assert not (base / "manifest.lock").exists()
    assert not list(base.glob("*.tmp"))


def test_threads_adding_and_relabelling_at_once_keep_every_case(tmp_path):
    base = tmp_path / "corpus"
    src = _wav(tmp_path / "src.wav", seconds=0.1)
    first = corpus.add(src, "belirsiz", case_id="first", base=base)
    errors = []

    def adder(tag):
        try:
            for i in range(8):
                corpus.add(src, "uyanmaliydi", case_id=f"{tag}{i}", base=base)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    def relabeller():
        try:
            for i in range(8):
                assert corpus.relabel(first.id, base, note=str(i))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=adder, args=(t,)) for t in "xy"] + [threading.Thread(target=relabeller)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert errors == []
    cases = {c.id: c for c in corpus.load_manifest(base)}
    assert len(cases) == 17 and cases["first"].note == "7"


def _write_while_locked(base: Path, fail: bool) -> None:
    with corpus._locked(base):
        assert (base / "manifest.lock").exists()
        if fail:
            raise RuntimeError("write failed")


def test_lock_file_is_removed_even_when_the_block_fails(tmp_path):
    base = tmp_path / "corpus"
    with pytest.raises(RuntimeError, match="write failed"):
        _write_while_locked(base, fail=True)
    assert not (base / "manifest.lock").exists()
    with corpus._locked(base, wait=0.5):  # and the next caller gets in straight away
        pass


def test_another_process_holding_the_lock_makes_us_wait(tmp_path):
    base = tmp_path / "corpus"
    base.mkdir()
    lock = base / "manifest.lock"
    lock.write_text("", encoding="utf-8")  # as if "alice voice corpus label" were writing right now
    entered = threading.Event()

    def writer():
        with corpus._locked(base, wait=10):
            entered.set()

    t = threading.Thread(target=writer)
    t.start()
    time.sleep(0.2)
    assert not entered.is_set()
    lock.unlink()  # the other process finishes
    t.join(timeout=10)
    assert entered.is_set()


def _open_denied_first(monkeypatch, times: int):
    real_open, calls = os.open, []

    def fake_open(path, flags, *args):
        calls.append(path)
        if len(calls) <= times:
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, flags, *args)

    monkeypatch.setattr(corpus.os, "open", fake_open)
    return calls


def test_a_lock_being_deleted_on_windows_is_waited_for(tmp_path, monkeypatch):
    # #1448: creating the lock file while its holder deletes it raises PermissionError on Windows.
    monkeypatch.setattr(corpus, "_WINDOWS", True)
    calls = _open_denied_first(monkeypatch, 2)
    base = tmp_path / "corpus"
    with corpus._locked(base, wait=5):
        assert (base / "manifest.lock").exists()
    assert len(calls) == 3
    assert not (base / "manifest.lock").exists()


def test_permission_denied_is_raised_elsewhere_and_after_the_wait_on_windows(tmp_path, monkeypatch):
    base = tmp_path / "corpus"
    monkeypatch.setattr(corpus, "_WINDOWS", False)
    calls = _open_denied_first(monkeypatch, 1000)
    with pytest.raises(PermissionError), corpus._locked(base, wait=5):
        pass
    assert len(calls) == 1  # not retried: the folder really is not writable
    monkeypatch.setattr(corpus, "_WINDOWS", True)
    with pytest.raises(PermissionError), corpus._locked(base, wait=0.2):
        pass
    monkeypatch.undo()
    with corpus._locked(base, wait=0.5):  # the thread lock was released on the way out
        pass


def test_a_fresh_lock_that_never_goes_away_times_out(tmp_path):
    base = tmp_path / "corpus"
    base.mkdir()
    lock = base / "manifest.lock"
    lock.write_text("", encoding="utf-8")
    t0 = time.monotonic()
    with pytest.raises(TimeoutError), corpus._locked(base, wait=0.2):
        pass
    assert time.monotonic() - t0 < 5
    assert lock.exists()  # another process's lock is not ours to delete
    lock.unlink()
    with corpus._locked(base, wait=0.5):  # the thread lock was released on the way out
        pass


def test_an_abandoned_lock_is_taken_over(tmp_path):
    base = tmp_path / "corpus"
    base.mkdir()
    lock = base / "manifest.lock"
    lock.write_text("", encoding="utf-8")
    old = time.time() - 120
    os.utime(lock, (old, old))  # left behind by a crash two minutes ago
    with corpus._locked(base, wait=0.5):
        assert lock.exists() and lock.stat().st_mtime > old
    assert not lock.exists()


def test_lock_that_vanishes_while_checked_is_retried(tmp_path, monkeypatch):
    base = tmp_path / "corpus"
    base.mkdir()
    lock = base / "manifest.lock"
    lock.write_text("", encoding="utf-8")
    real_stat = Path.stat
    vanished = []

    def stat_then_gone(self, *a, **k):
        if self == lock and not vanished:
            vanished.append(True)
            os.remove(lock)  # the other process finished between our open and our stat
            raise FileNotFoundError(str(lock))
        return real_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", stat_then_gone)
    with corpus._locked(base, wait=2):
        pass
    assert vanished


# -- replay --------------------------------------------------------------------------------------------------------


def _case(tmp_path, state=None, name="c1") -> tuple[corpus.Case, Path]:
    base = tmp_path / "corpus"
    _wav(base / "audio" / f"{name}.wav", seconds=0.75)
    return corpus.Case(name, f"audio/{name}.wav", 0.75, "uyanmaliydi", state=state or {}), base


def test_replay_returns_the_assistants_decision_and_reason(tmp_path):
    case, base = _case(tmp_path)
    va = FakeAssistant({"woke": True, "reason": "uyandi", "spk": 0.61, "head": "Alice saat kaç"})
    d = corpus.replay(case, va, base)
    assert isinstance(d, corpus.Decision)
    assert (d.woke, d.reason, d.spk, d.head) == (True, "uyandi", 0.61, "Alice saat kaç")
    assert d.ms >= 0
    (call,) = va.calls
    assert call["seconds"] == 0.75


def test_replay_restores_the_state_the_recording_had(tmp_path):
    state = {"direct": True, "ptt": True, "armed": True, "social": "discord", "muted": True, "awaiting": True}
    case, base = _case(tmp_path, state)
    va = FakeAssistant({"woke": False, "reason": "sessiz", "spk": None, "head": None})
    d = corpus.replay(case, va, base)
    (call,) = va.calls
    assert call["direct"] is True and call["ptt"] is True
    assert call["muted"] is True and call["awaiting"] is True and call["social"] == "discord"
    assert call["armed"] and call["called"] == call["armed_until"]
    assert call["reset"] == (None, None, False)  # leftovers from the previous recording are cleared
    assert (d.woke, d.reason, d.spk, d.head) == (False, "sessiz", None, "")
    assert va.muted is False and va._awaiting_answer is False  # not left muted for the next recording


def test_replay_with_no_state_is_a_plain_unarmed_listen(tmp_path):
    case, base = _case(tmp_path)
    va = FakeAssistant({"woke": False, "reason": "uyandirma_yok"})
    d = corpus.replay(case, va, base)
    (call,) = va.calls
    assert call["direct"] is False and call["ptt"] is False and call["muted"] is False
    assert call["armed_until"] == 0.0 and call["social"] == "" and call["awaiting"] is False
    assert d.spk is None and d.head == ""


def test_evaluate_uses_replay_and_counts_a_false_wake(tmp_path):
    good, base = _case(tmp_path, name="good")
    bad = corpus.Case("bad", "audio/good.wav", 0.75, "uyanmamaliydi", confidence="kesin")
    rep = corpus.evaluate([good, bad], FakeAssistant(), base, runs=3)
    assert rep["n"] == 2 and rep["false_wakes"] == ["bad"] and rep["false_wakes_strong"] == ["bad"]
    assert rep["missed"] == [] and rep["unstable"] == []
