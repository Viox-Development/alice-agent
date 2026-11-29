"""Old Turkish voice.log markers stay readable; new lines use English (issue #480)."""

import json
from datetime import datetime

from alice import anticipate as a
from alice import evals, mood, night


def test_sayings_from_log_reads_both_markers(monkeypatch, tmp_path):
    monkeypatch.setattr(evals, "alice_home", lambda: tmp_path)
    (tmp_path / "voice.log").write_text(
        "2026-11-02 03:00:00 live [m] heard: hello world this is english | answer: ok\n"
        "2026-11-02 03:01:00 live [m] duyulan: bir iki üç kelime | cevap: tamam\n"
        "2026-11-02 03:02:00 counted as noise\n",
        encoding="utf-8",
    )
    assert set(evals.sayings_from_log(5)) == {"hello world this is english", "bir iki üç kelime"}


def test_heard_lines_reads_english_markers(tmp_path):
    p = tmp_path / "voice.log"
    p.write_text(
        "2026-11-02 03:20:00 live [m] heard: english words here | answer: ok\n"
        "2026-11-02 03:21:00 no wake [base 1sn]: other words\n",
        encoding="utf-8",
    )
    since = datetime(2026, 11, 2, 3, 10).timestamp()
    assert [x.strip() for x in mood.heard_lines(p, since)] == ["english words here", "other words"]


def test_false_wakes_reads_english_marker():
    lines = [f"2026-11-02 03:0{i}:00 woke [base 0.5sn]: plane plane {i}" for i in range(5)]
    f = night.false_wakes(lines, "2026-11-02")
    assert f is not None and f.count == 5


def test_morning_habits_reads_english_marker():
    lines = [f"2026-10-0{d} 07:{10 + d}:00 live [g] heard: Alice how is the weather today | answer: ..."
             for d in range(1, 6)]
    topics, starts = a.morning_habits(lines)
    assert topics == {"hava": 5} and len(starts) == 5


def test_session_lines_emit_english_marker(monkeypatch, tmp_path):
    monkeypatch.setattr(a, "alice_home", lambda: tmp_path)
    folder = tmp_path / "sessions"
    folder.mkdir()
    (folder / "20261102-074512.json").write_text(
        json.dumps({"messages": [{"role": "user", "content": "what is the schedule"}]}), encoding="utf-8"
    )
    assert a.session_lines(folder) == ["2026-11-02 07:45:12 chat heard: what is the schedule"]
