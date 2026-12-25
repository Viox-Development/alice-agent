"""Meta tools given one text where a list belongs, plus the less used paths of send_file, ask_user and plan mode."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from alice.permissions import Permissions
from alice.tools import ToolContext
from alice.tools.base import ToolError
from alice.tools.meta import (SENT_FILES, AgentDefs, AskUser, ExitPlanMode, NextStep, SendFile, Task,
                              _last_user_text)
from tests.conftest import make_config


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


class ChoiceUI:
    def __init__(self, answer):
        self.answer = answer
        self.asked: list = []

    def ask_choice(self, question, options, multi):
        self.asked.append((question, options, multi))
        return self.answer


# ------------------------------------------------------------------------------------------- send_file
def test_send_file_takes_one_path_given_as_text(ctx, workdir):
    (workdir / "rapor.txt").write_text("x", encoding="utf-8")
    r = SendFile().run(ctx, paths="rapor.txt")
    assert [f["name"] for f in r.files] == ["rapor.txt"] and "Not found" not in r.text


def test_send_file_shows_a_repeated_path_once(ctx, workdir):
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    r = SendFile().run(ctx, paths=["a.txt", "a.txt"])
    assert [f["name"] for f in r.files] == ["a.txt"]


def test_send_file_previews_images_and_keeps_the_card_when_preview_fails(ctx, workdir):
    from PIL import Image

    Image.new("RGB", (8, 8), "red").save(workdir / "ok.png")
    (workdir / "bozuk.png").write_bytes(b"not a png")
    r = SendFile().run(ctx, paths=["ok.png", "bozuk.png"])
    assert [f["name"] for f in r.files] == ["ok.png", "bozuk.png"] and len(r.images) == 1
    assert str(workdir / "bozuk.png") in SENT_FILES
    assert SendFile().summary({"paths": ["a", "b", "c", "d"]}) == "a, b, c"


# -------------------------------------------------------------------------------------------- ask_user
def test_ask_user_splits_options_given_as_one_text(ctx):
    ui = ChoiceUI("Evet")
    ctx.state["agent"] = NS(ui=ui)
    r = AskUser().run(ctx, question="Devam?", options="Evet\nHayır\n")
    assert ui.asked == [("Devam?", ["Evet", "Hayır"], False)] and "Evet" in r.text
    with pytest.raises(ToolError, match="two options"):
        AskUser().run(ctx, question="Devam?", options="Evet")


def test_ask_user_without_an_answer_says_not_to_assume(ctx):
    ctx.state["agent"] = NS(ui=ChoiceUI("  "))
    assert "didn't answer" in AskUser().run(ctx, question="?", options=["a", "b"]).text


def test_ask_user_with_a_ui_that_cannot_show_choices(ctx):
    class Voice:
        def __getattr__(self, name):
            return lambda *a, **k: "x"

    ctx.state["agent"] = NS(ui=Voice())
    assert "can't be shown" in AskUser().run(ctx, question="?", options=["a", "b"]).text


# ------------------------------------------------------------------------------------------- next_step
def test_next_step_makes_one_button_per_line_of_text(ctx):
    card = NextStep().run(ctx, recap="Bitti.", question="Yayınlayayım mı?", options="Evet\nHayır").card
    assert card["options"] == ["Evet", "Hayır"]
    assert NextStep().run(ctx, recap="Bitti.", options=["Evet"]).card["options"] == []


# ------------------------------------------------------------------------------------------ agent_defs
def test_agent_defs_save_reads_tools_given_as_one_text(ctx):
    t = AgentDefs()
    assert t.risk_for({"action": "save"}) == "write" and t.risk_for({"action": "list"}) == "read"
    assert t.summary({"action": "save", "name": "okur"}) == "save okur"
    t.run(ctx, action="save", name="okur", description="Sadece okur.", prompt="Dosyaları oku.",
          tools="read_file, grep  glob")
    out = t.run(ctx, action="list").text
    assert "okur: Sadece okur. [tools: read_file, grep, glob;" in out
    with pytest.raises(ToolError):
        t.run(ctx, action="save", name="Kötü İsim!", description="x", prompt="y")


# ---------------------------------------------------------------------------------------------- task
def test_task_continues_an_earlier_subagent_by_id(ctx, monkeypatch):
    from alice import subagents

    seen = {}

    def resume(c, sid, prompt, background=False):
        seen.update(id=sid, prompt=prompt, background=background)
        return NS(background=True, id=sid, label="arama")

    monkeypatch.setattr(subagents, "resume", resume)
    ctx.state["agent"] = NS()
    r = Task().run(ctx, prompt="devam et", id="a3", background=True)
    assert seen == {"id": "a3", "prompt": "devam et", "background": True}
    assert r.text.startswith("subagent a3 (arama) is running in the background")
    assert Task().summary({"id": "a3", "prompt": "x\ny", "background": True}) == "a3: x y · arka planda"


# -------------------------------------------------------------------------------------- exit_plan_mode
def plan_agent(answer):
    perms = Permissions("auto")
    perms.mode = "plan"
    return NS(permissions=perms, ui=ChoiceUI(answer) if answer is not None else object())


def test_exit_plan_mode_without_cards_or_answer_stays_in_plan_mode(ctx):
    t = ExitPlanMode()
    assert t.summary({"plan": "1. a\n2. b"}) == "1. a"
    assert t.summary({}) == ""
    ctx.state["agent"] = plan_agent(None)
    assert "can't be shown" in t.run(ctx, plan="plan").text
    agent = plan_agent("")
    ctx.state["agent"] = agent
    assert "didn't answer" in t.run(ctx, plan="plan").text and agent.permissions.mode == "plan"


def test_exit_plan_mode_approval_never_returns_to_plan(ctx):
    agent = plan_agent("Approve and apply")
    agent.permissions.before_plan = "plan"
    ctx.state["agent"] = agent
    assert "(auto)" in ExitPlanMode().run(ctx, plan="plan").text and agent.permissions.mode == "auto"


def test_the_user_sees_the_whole_plan_they_approve(ctx):
    plan = "\n".join(f"{n}. change file_{n}.py" for n in range(1, 1001)) + "\nlast: delete the old folder"
    agent = plan_agent("Approve and apply")
    ctx.state["agent"] = agent
    ExitPlanMode().run(ctx, plan=plan)
    assert len(plan) > 6000 and agent.ui.asked[0][0].endswith("\n\n" + plan)


# ------------------------------------------------------------------------------------- _last_user_text
def test_last_user_text_skips_nudges_and_joins_text_parts():
    msgs = [{"role": "user", "content": [{"type": "text", "text": "Ayarları"}, {"type": "image"}, "x",
                                         {"type": "text", "text": "aç"}]},
            {"role": "user", "content": "dürtme", "_nudge": True}, {"role": "assistant", "content": "tamam"}]
    assert _last_user_text(NS(state={"agent": NS(messages=msgs)})) == ("Ayarları  aç",)
    assert _last_user_text(NS(state={"agent": NS(messages=[{"role": "user", "content": "", "_display": "ana"}])})) \
        == ("ana",)
    assert _last_user_text(NS(state={"agent": NS(messages=[{"role": "user", "content": ""}])})) == ()
    assert _last_user_text(NS(state=None)) == ()


# ------------------------------------------------------------------------------------------------- reflex
def fake_reflex(monkeypatch, status: str, reason: str = "ran out of steps"):
    """Replace the screen agent and its helpers: no screen, no model. Returns what the loop was given."""
    from alice.reflex import agent as agent_mod
    from alice.reflex import observers
    from alice.reflex.loop import ReflexResult

    seen: dict = {}

    class Observer:
        hold_seconds = 1.0

        def __init__(self, *a, **k):
            seen["observer"] = self

    class Loop:
        def __init__(self, observer, *a, **k):
            seen["loop"] = self

        def run(self, goal, **kw):
            seen["run"] = (goal, kw)
            return ReflexResult(status, 20, reason, [], "Calculator", "desktop")

    monkeypatch.setattr(agent_mod, "ScreenAgent", Loop)
    for name in ("make_consultant", "make_planner", "make_translator"):
        monkeypatch.setattr(agent_mod, name, lambda router: None)
    monkeypatch.setattr("alice.reflex.loop.make_text_writer", lambda router: None)
    monkeypatch.setattr(observers, "DesktopObserver", Observer)
    return seen


def reflex_ctx(ctx):
    ctx.decider, ctx.router = object(), object()
    return ctx


@pytest.mark.parametrize("asked, held", [(3, 3.0), (60, 10.0), (0.001, 0.05)])
def test_reflex_hold_seconds_is_kept_between_a_tap_and_ten_seconds(ctx, monkeypatch, asked, held):
    from alice.tools.meta import Reflex

    seen = fake_reflex(monkeypatch, "done", "pressed")
    Reflex().run(reflex_ctx(ctx), "hold w", "desktop", hold_seconds=asked)
    assert seen["observer"].hold_seconds == held


def test_reflex_tells_the_model_to_split_a_long_goal_that_did_not_finish(ctx, monkeypatch):
    from alice.tools.meta import Reflex

    goal = "open the file menu, then pick save as, type report and press enter to save it"
    fake_reflex(monkeypatch, "max_steps")
    out = Reflex().run(reflex_ctx(ctx), goal, "desktop").text
    assert "This goal had several jobs in it" in out
    # Stopped inside a plan it made itself: the steps are already split, so no advice to split again.
    fake_reflex(monkeypatch, "needs_help", "step 3 of the plan failed")
    assert "several jobs" not in Reflex().run(reflex_ctx(ctx), goal, "desktop").text
    # A short goal that did not finish gets the plain verdict only.
    fake_reflex(monkeypatch, "max_steps")
    assert "several jobs" not in Reflex().run(reflex_ctx(ctx), "click Save", "desktop").text
