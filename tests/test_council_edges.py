"""Council edge cases: capital-letter votes and areas, plan rounds end to end, debate stances, reports."""

from __future__ import annotations

import pytest

from alice.council import (Council, Finding, Vote, _QuietUI, blocking, dedupe, fix_list, norm_area, norm_scores,
                           norm_vote, parse_block, plan_council, plan_override, report, retally, tally)
from tests.test_council import FakeMember, finding, js


def make_council(workdir, kind="work", members=None, **kw) -> Council:
    from alice.tools import ToolContext
    from tests.conftest import make_config

    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    c = Council(ctx, kind, "küçük iş", "a\n" * 10, depth=kw.pop("depth", 2), **kw)
    if members is not None:
        c._agent = lambda role: members[role]
    return c


# ------------------------------------------------------------------------------------------ normalizing
@pytest.mark.parametrize("raw, area", [
    ("RISK", "risk"), ("VERIFICATION", "doğrulama"), ("DECOMPOSITION", "bölme"), ("SIRA", "sıra"),
    ("Doğrulama", "doğrulama"), ("İSİM", ""), ("scope|order", "kapsam"), (None, "")])
def test_norm_area_reads_capitals_in_english_and_turkish(raw, area):
    assert norm_area(raw) == area


@pytest.mark.parametrize("raw, vote", [
    ("ŞARTLI", "conditional"), ("ŞARTLI ONAY", "conditional"), ("Şartlı", "conditional"), ("REDDET", "reject"),
    ("APPROVE", "approve"), (" Onay ", "approve"), ("belki", ""), (None, "")])
def test_norm_vote_reads_turkish_capitals(raw, vote):
    assert norm_vote(raw) == vote


def test_norm_scores_skips_bad_text_and_reads_capital_keys():
    assert norm_scores({"KAPSAM": "x", "RISK": "4.6", "VERIFICATION": 0, "sıra": True, "bölme": "nan"}) == {
        "risk": 5, "doğrulama": 1}
    assert norm_scores("kapsam 3") == {}


def test_parse_block_skips_broken_candidates():
    text = 'önce {bozuk json, sonra {"vote": "approve"} ve {"kırık": '
    assert parse_block(text) == {"vote": "approve"}
    assert parse_block("```json\n[1, 2]\n```") == {}


def test_plan_council_with_given_roles_always_adds_the_verifier():
    roles, rounds = plan_council("work", "x", 10, False, depth="3", roles=["critic", "nope"])
    assert roles == ["critic", "verifier"] and rounds == 3
    assert plan_council("work", "x", 10, False, depth=9)[1] == 3


def test_plan_override_rejecting_user_revises():
    res = plan_override({"decision": "approve"}, [], {"vote": "reject"})
    assert res["decision"] == "revise"
    assert plan_override({"decision": "approve"}, [], None)["decision"] == "approve"


def test_tally_keeps_a_conditional_users_note():
    v = Vote("critic", "m", 1.0, last="approve")
    res = tally([v], [], {"vote": "conditional", "note": "README eklensin"})
    assert res["conditions"] == ["README eklensin"] and res["decision"] == "approve_conditions"


def test_dedupe_drops_empty_and_repeated_conditions():
    items = ["", "a b", "test dosyası eklenmeli ve çalıştırılmalı sonra",
             "test dosyası eklenmeli ve çalıştırılmalı sonra hemen"]
    assert dedupe(items) == ["test dosyası eklenmeli ve çalıştırılmalı sonra"]


# ----------------------------------------------------------------------------------------- plan rounds
def plan_finding_js(**kw):
    return {"severity": "critical", "area": "KAPSAM", "agent": "Backend", "title": "ödeme sayfası yok",
            "evidence": "plan madde 2", "fix": "ekle", **kw}


def test_plan_round_end_to_end_with_scores_checks_and_verifier_findings(workdir):
    members = {
        "critic": FakeMember(js(vote="REDDET", reason="eksik", scores={"KAPSAM": 2, "RISK": "4"},
                                findings=[plan_finding_js(), {"title": ""}, "metin"]),
                             js(vote="reject", stances=[{"id": "f1", "stance": "AGREE", "note": "hâlâ eksik"}])),
        "advocate": FakeMember(js(vote="approve", reason="iyi", scores={"sıra": 5}),
                               js(vote="ŞARTLI", conditions="ödeme eklensin",
                                  stances=[{"id": "F1", "stance": "Agree", "note": "evet eksik"},
                                           {"id": "F9", "stance": "agree", "note": "yok böyle"}, "x"])),
        "verifier": FakeMember(
            js(vote="reject", checks=["x", {"id": "f1", "status": "confirmed", "note": "baktım", "severity": "minor"},
                                      {"id": "F1", "status": "bilmem"}],
               findings=[{"severity": "major", "area": "order", "title": "sıra yanlış", "agent": "genel"}]),
            js(vote="reject", checks=[{"id": "F2", "status": "unclear", "note": "emin değilim",
                                       "severity": "critical"}])),
    }
    c = make_council(workdir, "plan", members)
    snap = c.run()
    f1, f2 = snap["findings"]
    assert f1["severity"] == "minor" and f1["area"] == "kapsam" and f1["agent"] == "backend"
    assert f1["status"] == "confirmed" and f1["check"] == "baktım"
    assert f2["by"] == "verifier" and f2["area"] == "sıra" and f2["severity"] == "major"
    assert f2["status"] == "unclear"  # the verifier can't raise a plan finding to critical
    votes = {v["role"]: v for v in snap["votes"]}
    assert votes["critic"]["scores"] == {"kapsam": 2, "risk": 4}
    assert votes["advocate"]["last"] == "conditional" and votes["advocate"]["conditions"] == ["ödeme eklensin"]
    assert "F1" in votes["advocate"]["basis"]  # "Agree" counts as agreeing
    assert [n["stance"] for n in f1["notes"]] == ["agree", "agree"]
    assert snap["rubric"] == {"kapsam": 2.0, "risk": 4.0, "sıra": 5.0}
    assert snap["result"]["decision"] == "revise" and snap["result"]["veto"] == [] and snap["result"]["blocking"] == []
    assert all(a["state"] == "done" for a in snap["activity"].values())
    text = report(snap)
    assert "Plan scores (1-5): kapsam 2.0" in text and "[kapsam / backend]" in text
    assert "Conditions: ödeme eklensin" in text


def test_finish_marks_members_still_waiting_as_done(workdir):
    c = make_council(workdir, members={})
    c.activity = {"critic": {"state": "waiting"}, "verifier": {"state": "failed"}}
    c._finish()
    assert c.activity == {"critic": {"state": "done"}, "verifier": {"state": "failed"}} and c.state == "done"


def test_debate_without_change_ends_and_keeps_old_reason(workdir):
    members = {r: FakeMember(js(stances=[{"id": "F1", "stance": "disagree", "note": "kanıt yok"}]))
               for r in ("critic", "verifier")}
    c = make_council(workdir, members=members)
    c.roles = ["critic", "verifier"]
    c.findings = [Finding("F1", "critic", "major", "x")]
    c.votes = {"critic": Vote("critic", "m", 1.0, last="reject", reason="eski"),
               "verifier": Vote("verifier", "m", 1.0, last="approve")}
    assert c._debate() is False
    assert c.votes["critic"].reason == "eski" and c.votes["critic"].basis == []
    assert len(c.findings[0].notes) == 2


# ------------------------------------------------------------------------------------------ misc paths
def test_agent_needs_a_parent_agent_and_router(workdir):
    c = make_council(workdir)
    with pytest.raises(RuntimeError, match="can't run in this context"):
        c._agent("critic")


def test_stop_stops_every_speaking_member(workdir):
    class Member:
        stopped = False

        def stop(self):
            self.stopped = True

    c = make_council(workdir)
    a, b = Member(), Member()
    c._agents = [a, b]
    c.stop()
    assert a.stopped and b.stopped and c._stop.is_set()


def test_tick_swallows_a_broken_screen_callback(workdir):
    def boom():
        raise ValueError("ekran yok")

    c = make_council(workdir, on_change=boom)
    c._tick(force=True)
    c._tick()  # within a second: not called again


def test_model_for_picks_by_role_and_importance(workdir):
    c = make_council(workdir)
    assert c.model_for("critic") == ("brain", "medium") and c.model_for("advocate") == ("fast", "low")
    c.relevant = ["ux"]
    assert c.model_for("ux") == ("brain", "medium")
    c.critical = True
    assert c.model_for("verifier") == ("brain", "high") and c.model_for("advocate") == ("brain", "medium")
    c.images = {"ana": "b64"}
    assert c.model_for("ux") == ("vision", "medium")


def test_retally_recounts_a_saved_plan_with_the_users_word():
    snap = {"kind": "plan", "votes": [{"role": "critic", "model": "m", "weight": 1.0, "last": "reject",
                                       "basis": ["F1"], "extra": 1}],
            "findings": [{"id": "F1", "by": "critic", "severity": "major", "title": "eksik", "status": "confirmed",
                          "area": "kapsam", "junk": 2}]}
    assert retally(snap, None)["result"]["decision"] == "revise"
    out = retally(snap, {"vote": "approve"})
    assert out["result"]["decision"] == "approve_conditions" and out["user_vote"] == {"vote": "approve"}


def test_report_shows_errors_conditions_and_the_users_vote():
    snap = {"kind": "adhoc", "result": {"decision": "contested", "score": 0.5, "veto": [], "error": "Boom: x",
                                        "conditions": ["test ekle"]},
            "votes": [{"role": "misafir", "first": "", "last": "", "counted": False, "note": "did not vote"}],
            "findings": [{"id": "F1", "severity": "minor", "status": "refuted", "title": "t"}],
            "user_vote": {"vote": "conditional", "note": "acele etme"}}
    text = report(snap)
    assert text.startswith("Ask the council: CONTESTED (your call) (approval 50%)")
    assert "could not finish: Boom: x" in text and "- misafir: no vote (not counted: did not vote)" in text
    assert "(1 findings refuted by the verifier)" in text and "Conditions: test ekle" in text
    assert "The user's vote: conditional approve acele etme" in text


def test_fix_list_and_blocking():
    snap = {"findings": [{"id": "F1", "severity": "minor", "status": "unclear", "title": "isim", "fix": "değiştir",
                          "evidence": "a.py:1"}],
            "result": {"conditions": ["isim değiştir"]}}
    assert fix_list(snap).startswith("- [F1] (minor) isim — değiştir Evidence: a.py:1")
    assert blocking(snap) is False
    assert blocking({"findings": [], "result": {"conditions": ["x"]}}) is True
    assert "no concrete finding" in fix_list({})


def test_quiet_ui_routes_progress_and_permission_questions(workdir):
    class Base:
        def ask_permission(self, name, summary, risk):
            return f"{name}|{summary}|{risk}"

    c = make_council(workdir)
    ui = _QuietUI(Base(), c, "verifier")
    ui.tool_start("1", "read_file", "a.py")
    assert c.activity["verifier"]["last"] == "read_file a.py"
    assert "[council / verifier] pytest" in ui.ask_permission("run_command", "pytest", "high")
    assert ui.anything_else("x") is None
    assert _QuietUI(object()).ask_permission("x", "y", "z") == "n"
    _QuietUI(object()).tool_start("1", "grep", "x")  # no council: nothing to update


def test_round1_work_finding_with_an_unknown_severity_is_minor(workdir):
    members = {"critic": FakeMember(js(vote="reject", findings=[finding(sev="ölümcül")]))}
    c = make_council(workdir, members=members)
    c.roles = ["critic", "verifier"]
    c._round1()
    assert c.findings[0].severity == "minor" and c.votes["critic"].basis == ["F1"]


def test_verify_work_findings_default_to_major_and_unchecked_ones_turn_unclear(workdir):
    members = {"verifier": FakeMember(js(vote="reject", findings=[{"title": "test kırık", "severity": "??"}]))}
    c = make_council(workdir, members=members)
    c.findings = [Finding("F1", "critic", "minor", "isim")]
    c._verify()
    assert [(f.id, f.severity, f.status) for f in c.findings] == [("F1", "minor", "unclear"),
                                                                   ("F2", "major", "confirmed")]
    assert c.votes["verifier"].basis == ["F2"]
    res = tally([Vote("advocate", "m", 1.0), *c.votes.values()], c.findings)
    assert res["decision"] == "revise"
