"""The less travelled paths of alice/evals.py: malformed cases, feedback that can't be written or read, voice.log
reading, the empty-answer check, the recording UI and the CLI's feedback listing and comparison lines."""
from __future__ import annotations

import json

from alice import evals, i18n
from alice.config import alice_home


def test_cases_without_a_sentence_or_not_a_table_are_skipped(tmp_path):
    p = tmp_path / "evals.toml"
    p.write_text('case = [{say = "  "}, {say = "hello there", role = ""}]\n', encoding="utf-8")
    assert [(c.say, c.role) for c in evals.load_cases(p)] == [("hello there", "brain")]
    p.write_text('[[case]]\nexpect = "x"\n\n[[case]]\nsay = "what time is it"\nname = "time"\n', encoding="utf-8")
    cases = evals.load_cases(p)
    assert [c.label for c in cases] == ["time"]


def test_feedback_without_a_request_is_logged_but_adds_no_case(tmp_path):
    p = tmp_path / "evals.toml"
    assert evals.record_feedback("  ", "some answer", path=p) is False
    assert not p.exists()
    assert evals.recent_feedback()[-1]["reply"] == "some answer"


def test_feedback_note_goes_into_the_case_comment_in_english(tmp_path):
    p = tmp_path / "evals.toml"
    assert evals.record_feedback("weather in Ankara", "I  don't\nknow", note="it\tshould search", source="app", path=p)
    text = p.read_text(encoding="utf-8")
    assert "# disliked (app): I don't know | note: it should search\n" in text
    assert evals.record_feedback("weather in Ankara", "again", path=p) is False  # same request: no second case


def test_feedback_that_cannot_be_written_does_not_break_the_conversation(tmp_path, monkeypatch):
    (tmp_path / "blocked").write_text("a file where the folder should be", encoding="utf-8")
    monkeypatch.setattr(evals, "feedback_path", lambda: tmp_path / "blocked" / "feedback.jsonl")
    assert evals.record_feedback("open the door", "no", path=tmp_path / "evals.toml") is True
    assert evals.recent_feedback() == []  # unreadable file: nothing, no error


def test_broken_feedback_lines_are_skipped():
    evals.feedback_path().parent.mkdir(parents=True, exist_ok=True)
    evals.feedback_path().write_text('{"say": "a"}\nnot json\n{"say": "b"}\n', encoding="utf-8")
    assert [r["say"] for r in evals.recent_feedback()] == ["a", "b"]
    assert [r["say"] for r in evals.recent_feedback(1)] == ["b"]


def test_sayings_from_log_reads_the_last_ones_and_skips_noise():
    assert evals.sayings_from_log() == []  # no voice.log yet
    log = alice_home() / "voice.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join([
        "10:00 heard [mic]: turn on the lights",
        "10:01 duyulan [mic] (doğrudan): eski kayıt burada",
        "10:02 heard [mic]: hm",  # one word: not a case
        "10:03 heard [mic]: radio static counted as noise",
        "10:04 live [g] heard: what is the weather | answer: sunny",
        "10:05 heard [mic] (direct): play some music",
    ]), encoding="utf-8")
    assert evals.sayings_from_log(2) == ["what is the weather", "play some music"]
    assert evals.sayings_from_log() == ["turn on the lights", "eski kayıt burada", "what is the weather",
                                        "play some music"]


def test_check_reports_every_reason_in_english():
    case = evals.Case("hi", expect="hello", forbid="sorry", expect_tools=["web_search"], forbid_tools=["run_command"])
    assert evals.check(case, "  ", ["run_command"]) == [
        "not in the answer: hello", "expected tool not called: web_search", "forbidden tool called: run_command",
        "empty answer"]
    assert evals.check(case, "hello", ["web_search"]) == []


def test_check_reasons_follow_the_language():
    i18n.set_language("tr")
    try:
        assert evals.check(evals.Case("hi", expect="hello"), "x", []) == ["cevapta yok: hello"]
    finally:
        i18n.set_language(None)


def test_recording_ui_keeps_tools_and_models_and_declines():
    ui = evals._RecUI()
    ui.tool_start("c1", "web_search", "weather")
    assert ui.ask_permission("run_command", "rm", "danger") == "n"
    ui.stream_end("text", "")
    ui.stream_end("text", "groq:fake")
    assert ui.tools == ["web_search", "run_command"] and ui.models == ["groq:fake"]
    assert ui.anything_else(1, x=2) is None


def test_feedback_listing(monkeypatch, capsys):
    assert evals.eval_cmd(["--feedback"]) == 0
    assert "no feedback" in capsys.readouterr().out
    evals.feedback_path().parent.mkdir(parents=True, exist_ok=True)
    rows = [{"ts": 0, "say": "weather", "reply": "[bold]no idea", "note": "search it", "source": "app"},
            {"ts": 0, "say": "", "reply": "x"}]
    evals.feedback_path().write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    assert evals.eval_cmd(["--feedback"]) == 0
    out = capsys.readouterr().out
    assert "answer: [bold]no idea" in out and "note: search it" in out and "cases:" in out and " ?" in out


def test_a_run_reports_what_broke_and_what_got_fixed(monkeypatch, capsys):
    cases = [evals.Case("one", name="one"), evals.Case("two", name="two")]
    outcomes = [evals.Outcome(cases[0], True, "ok", ["web_search"], [], 0.2, "m"),
                evals.Outcome(cases[1], False, "bad [answer]", [], ["empty answer"], 0.3, "m")]
    monkeypatch.setattr(evals, "load_cases", lambda: cases)
    monkeypatch.setattr(evals, "run_all", lambda cases, on_case: [on_case(i, o) or o for i, o in enumerate(outcomes, 1)])
    evals.results_path().parent.mkdir(parents=True, exist_ok=True)
    evals.results_path().write_text(json.dumps({"passed": 1, "total": 2, "cases": [
        {"say": "one", "passed": False}, {"say": "two", "passed": True}]}), encoding="utf-8")
    assert evals.eval_cmd([]) == 1
    out = capsys.readouterr().out
    assert "1/2 passed (previous run: 1/2)" in out and "fixed: one" in out and "broke: two" in out
    assert "answer: bad [answer]" in out and "tools: web_search" in out


def test_no_cases_says_how_to_add_them(capsys):
    assert evals.eval_cmd(["--only", "nothing"]) == 1
    assert "alice eval --add" in capsys.readouterr().out
