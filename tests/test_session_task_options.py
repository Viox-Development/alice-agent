"""Tasks ALICE starts with the session tool (#1059): their permission questions go to the chat that started them
first (yolo passes, auto asks that chat's model, ask and plan ask the user), and ALICE can pick the task's model,
permission mode (never above its own), thinking level and folder.

Models are faked; the task's own turn is not run (send is replaced), only how the task chat is set up.
"""

from __future__ import annotations

import json

import pytest

from alice import session as sess
from alice.app.server import AppState
from alice.subagents import ChildPermissions, Options
from alice.tools.base import ToolContext, ToolError
from alice.tools.sessions import Session
from tests.conftest import FakeProvider, make_config


@pytest.fixture
def made(workdir, monkeypatch):
    answers: list[str] = []

    def reply(model, messages, tools, **kw):
        return answers.pop(0) if answers else "ok"

    cfg = make_config({"brain": ["a:big"], "fast": ["a:small"], "vision": ["a:big"]})
    prov = FakeProvider("a", reply)
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    sent: list[str] = []
    monkeypatch.setattr(st, "send", lambda text, sid="", **k: (sent.append(sid) or True, None))
    yield st, answers, sent
    st.shutdown()


def _start(st, prompt="do the job", title="Job", **opts):
    api = st.chat.ctx.state["sessions"]
    sid, err = api.start(prompt, title, False, Options(**opts) if opts else None)
    assert sid and not err, err
    return st.background[sid], api


def _no_user(chat, monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(chat.ui, "_ask_user", lambda name, *a, **k: asked.append(name) or "n")
    return asked


def test_a_task_of_a_yolo_chat_does_not_ask_the_user(made, monkeypatch):
    st, _answers, _sent = made
    st.chat.agent.permissions.mode = "yolo"
    task, _api = _start(st)
    asked = _no_user(task, monkeypatch)
    assert task.ui.ask_permission("shell", "rm -rf build", "dangerous") == "y"
    assert asked == []


def test_a_task_of_an_auto_chat_gets_its_answer_from_that_chats_model(made, monkeypatch):
    st, answers, _sent = made
    task, _api = _start(st, prompt="clean the build folder")
    asked = _no_user(task, monkeypatch)
    answers.append(json.dumps({"decision": "allow", "reason": "the job is cleaning the build folder"}))
    assert task.ui.ask_permission("shell", "rm -rf build", "dangerous") == "y"
    answers.append(json.dumps({"decision": "deny", "reason": "not part of the job"}))
    assert task.ui.ask_permission("shell", "rm -rf ~", "dangerous") == "n"
    assert task.ui.parent_note == "not part of the job"
    assert asked == []


def test_a_question_the_model_leaves_to_the_user_still_reaches_the_user(made, monkeypatch):
    st, answers, _sent = made
    task, _api = _start(st)
    asked = _no_user(task, monkeypatch)
    answers.append(json.dumps({"decision": "user", "reason": "needs the user"}))
    assert task.ui.ask_permission("email", "send mail", "write") == "n"
    assert asked == ["email"]


def test_a_task_of_an_ask_chat_asks_the_user(made, monkeypatch):
    st, _answers, _sent = made
    st.chat.agent.permissions.mode = "ask"
    task, _api = _start(st)
    asked = _no_user(task, monkeypatch)
    task.ui.ask_permission("edit", "a.py", "write")
    assert asked == ["edit"]


def test_the_parent_is_read_when_asked_so_a_mode_changed_later_counts(made, monkeypatch):
    st, _answers, _sent = made
    task, _api = _start(st)
    asked = _no_user(task, monkeypatch)
    st.chat.agent.permissions.mode = "yolo"  # the user switched after the task started
    assert task.ui.ask_permission("shell", "make", "write") == "y"
    assert asked == []


def test_a_closed_parent_leaves_the_question_to_the_user(made, monkeypatch):
    st, _answers, _sent = made
    task, _api = _start(st)
    task.ui.task_parent = None
    from alice.app import server

    server.link_task(st, task, "gone-chat", "Job")
    st.chat.agent.permissions.mode = "yolo"  # another chat in front: not this task's to answer
    asked = []
    monkeypatch.setattr(task.ui, "_ask_user", lambda name, *a: asked.append(name) or "n")
    assert task.ui.ask_permission("shell", "make", "write") == "n"
    assert asked == ["shell"]


def test_a_picked_mode_is_capped_at_the_parents_and_follows_it_down(made):
    st, _answers, _sent = made
    task, api = _start(st, permission_mode="yolo")
    assert isinstance(task.agent.permissions, ChildPermissions)
    assert task.agent.permissions.mode == "auto"
    assert any("capped at yours: auto" in n for n in api.last_setup)
    st.chat.agent.permissions.mode = "ask"
    assert task.agent.permissions.mode == "ask"
    st.chat.agent.permissions.mode = "yolo"
    assert task.agent.permissions.mode == "yolo"


def test_a_read_only_task_stays_in_plan(made):
    st, _answers, _sent = made
    st.chat.agent.permissions.mode = "yolo"
    task, api = _start(st, permission_mode="plan")
    assert task.agent.permissions.mode == "plan"
    assert api.last_setup == ["permission mode plan"]


def test_the_picked_mode_is_kept_with_the_task_on_disk(made):
    st, _answers, _sent = made
    task, _api = _start(st, permission_mode="ask")
    assert sess.load_meta()[task.sid]["task"]["permission_mode"] == "ask"


def test_a_model_and_thinking_level_go_to_the_task_chats_own_choices(made):
    st, _answers, _sent = made
    task, api = _start(st, model="a:small", thinking="high")
    assert task.router.role_overrides["brain"][0] == "a:small"
    assert task.router.thinking_overrides["brain"] == "high"
    assert "brain" not in st.chat.router.role_overrides  # the parent keeps its own
    assert "model a:small" in api.last_setup and "thinking high" in api.last_setup


def test_thinking_default_drops_the_parents_level(made):
    st, _answers, _sent = made
    st.chat.router.thinking_overrides["brain"] = "max"
    task, _api = _start(st, thinking="default")
    assert "brain" not in task.router.thinking_overrides


def test_a_size_picks_from_the_parents_family(made):
    st, _answers, _sent = made
    task, _api = _start(st, model="small")
    assert task.router.role_overrides["brain"][0].startswith("a:")


def test_an_unknown_model_or_level_is_refused_and_starts_nothing(made):
    st, _answers, sent = made
    api = st.chat.ctx.state["sessions"]
    with pytest.raises(ToolError, match="no model 'nope:x'"):
        api.start("job", "Job", False, Options(model="nope:x"))
    with pytest.raises(ToolError, match="thinking must be one of"):
        api.start("job", "Job", False, Options(thinking="huge"))
    with pytest.raises(ToolError, match="permission_mode must be one of"):
        api.start("job", "Job", False, Options(permission_mode="root"))
    assert st.background == {} and sent == []


def test_a_folder_inside_the_parents_is_the_tasks_working_folder(made, workdir):
    st, _answers, _sent = made
    (workdir / "site").mkdir()
    task, api = _start(st, cwd="site")
    assert task.ctx.cwd.resolve() == (workdir / "site").resolve()
    assert any(n.startswith("folder ") for n in api.last_setup)


def test_a_folder_outside_the_parents_is_refused(made, tmp_path):
    st, _answers, _sent = made
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    with pytest.raises(ToolError):
        st.chat.ctx.state["sessions"].start("job", "Job", False, Options(cwd=str(outside)))


def test_the_session_tool_passes_the_choices_and_says_what_it_set_up(made):
    st, _answers, _sent = made
    res = Session().run(st.chat.ctx, "start", prompt="research the API", title="Research",
                        permission_mode="plan", model="a:small")
    assert "Set up: permission mode plan; model a:small" in res.text
    task = next(iter(st.background.values()))
    assert task.agent.permissions.mode == "plan"


def test_the_session_tool_without_choices_calls_an_older_api_as_before(tmp_path):
    calls = []

    class Old:
        def start(self, prompt, title, fork):
            calls.append((prompt, title, fork))
            return "s1", None

    ctx = ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}))
    ctx.state["sessions"] = Old()
    res = Session().run(ctx, "start", prompt="job", title="Job")
    assert calls == [("job", "Job", False)] and "Set up" not in res.text


def test_a_task_opened_again_from_disk_asks_its_parent_and_keeps_its_mode(made, monkeypatch):
    st, answers, _sent = made
    task, _api = _start(st, permission_mode="ask")
    sid = task.sid
    task.save()
    st.background.pop(sid).close()
    again = st.chat_for(sid)
    assert again is not None and again.ui.task_parent is not None
    assert isinstance(again.agent.permissions, ChildPermissions) and again.agent.permissions.mode == "ask"
    st.chat.agent.permissions.mode = "yolo"
    asked = _no_user(again, monkeypatch)
    answers.append(json.dumps({"decision": "deny", "reason": "outside the job"}))
    assert again.ui.ask_permission("edit", "a.py", "write") == "n"  # picked to run in ask: the parent's model decides
    assert asked == [] and again.ui.parent_note == "outside the job"


def test_a_chat_that_is_not_a_task_still_asks_the_user(made, monkeypatch):
    st, _answers, _sent = made
    st.chat.agent.permissions.mode = "yolo"
    asked = _no_user(st.chat, monkeypatch)
    st.chat.ui.ask_permission("edit", "a.py", "write")
    assert asked == ["edit"]


def test_the_users_mode_switch_leaves_a_picked_mode_to_follow_its_parent(made):
    st, _answers, _sent = made
    st.chat.agent.permissions.mode = "yolo"
    planned, _api = _start(st, permission_mode="plan")
    plain, _api = _start(st, title="Other")
    st.set_mode("ask")
    assert planned.agent.permissions.mode == "plan"  # ALICE's pick for a read only task stays
    assert plain.agent.permissions.mode == "ask"
    st.set_mode("yolo")
    assert planned.agent.permissions.mode == "plan"
