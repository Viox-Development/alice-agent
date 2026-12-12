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
