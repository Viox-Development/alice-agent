"""Team notifications, permission prompts and the user's "Ask the council" button (alice/team.py)."""
from __future__ import annotations

import threading
import time
import types

import pytest

from alice import team as team_mod
from alice.providers.router import Router
from alice.team import MemberUI, Team
from alice.tools.base import ToolContext, ToolError
from tests.conftest import FakeProvider, make_config


def make_team(workdir, notify=None, **agent_cfg) -> Team:
    """A project whose model would fail the test if anything asked it: these tests never run an agent."""
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]}, **agent_cfg)
    if notify is not None:
        cfg.data["notify"] = notify
    prov = FakeProvider("a", lambda *a, **k: pytest.fail("no model call expected"))
    router = Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None)
    ctx = ToolContext(cwd=workdir, config=cfg, router=router)
    return Team(ctx, "Build a small API\nwith tests", council=False)


# ------------------------------------------------------------------ _notify
class _Sent:
    """Catches the notify thread and the two ways out (desktop toast, ntfy) so the test runs them in its own thread."""

    def __init__(self, monkeypatch, desktop_fails=False, post_fails=False):
        self.threads: list[dict] = []
        self.toasts: list = []
        self.posts: list[dict] = []
        sent = self

        class CaughtThread:
            def __init__(self, target, daemon=False, name=""):
                sent.threads.append({"target": target, "daemon": daemon, "name": name})

            def start(self):
                pass  # run() below calls the target

        def desktop(n):
            if desktop_fails:
                raise OSError("no notification daemon")
            sent.toasts.append(n)
            return True

        def post(url, content=b"", timeout=None, params=None):
            if post_fails:
                raise OSError("network down")
            sent.posts.append({"url": url, "content": content, "timeout": timeout, "params": params})

        import httpx

        from alice.core import notify

        monkeypatch.setattr(team_mod, "threading", types.SimpleNamespace(Thread=CaughtThread))
        monkeypatch.setattr(notify, "desktop_notify", desktop)
        monkeypatch.setattr(httpx, "post", post)

    def run(self) -> None:
        for t in self.threads:
            t["target"]()


def test_notify_without_ntfy_shows_only_the_desktop_toast(workdir, monkeypatch):
    team = make_team(workdir)
    sent = _Sent(monkeypatch)
    team._notify("backend needs your answer", "ask")
    assert len(sent.threads) == 1 and sent.threads[0]["daemon"]  # in the background, never blocks the project
    assert sent.toasts == []  # nothing is sent until the thread runs
    sent.run()
    assert len(sent.toasts) == 1 and sent.posts == []
    toast = sent.toasts[0]
    assert (toast.title, toast.body, toast.severity, toast.topic, toast.kind) == (
        "ALICE is asking", "backend needs your answer", "warn", "project", "task")


@pytest.mark.parametrize(("kind", "title", "severity"), [
    ("done", "Project finished", "info"), ("stall", "An agent got stuck", "warn"),
    ("failed", "An agent failed", "warn"), ("something-else", "ALICE", "info")])
def test_notify_title_and_severity_follow_the_kind(workdir, monkeypatch, kind, title, severity):
    team = make_team(workdir)
    sent = _Sent(monkeypatch)
    team._notify("x", kind)
    sent.run()
    assert (sent.toasts[0].title, sent.toasts[0].severity) == (title, severity)


def test_notify_sends_to_ntfy_topic_with_the_title_as_a_parameter(workdir, monkeypatch):
    team = make_team(workdir, notify={"ntfy": " my-topic "})
    sent = _Sent(monkeypatch)
    team._notify("ş" * 1500, "done")
    sent.run()
    assert len(sent.toasts) == 1 and len(sent.toasts[0].body) == 300
    assert len(sent.posts) == 1
    post = sent.posts[0]
    assert post["url"] == "https://ntfy.sh/my-topic"
    # headers can't carry non-ASCII text, so the title goes in the query
    assert post["params"] == {"title": "Project finished", "tags": "robot"}
    assert post["content"] == ("ş" * 1000).encode("utf-8") and post["timeout"] == 10


def test_notify_uses_a_full_ntfy_url_and_the_team_setting(workdir, monkeypatch):
    team = make_team(workdir, team_ntfy="https://ntfy.example.org/alerts")
    sent = _Sent(monkeypatch)
    team._notify("hi", "failed")
    sent.run()
    assert [p["url"] for p in sent.posts] == ["https://ntfy.example.org/alerts"]


def test_notify_errors_are_swallowed(workdir, monkeypatch):
    team = make_team(workdir, notify={"ntfy": "my-topic"})
    sent = _Sent(monkeypatch, desktop_fails=True, post_fails=True)
    team._notify("hi", "stall")
    sent.run()  # neither failure may escape the notify thread
    assert sent.toasts == [] and sent.posts == []


def test_notify_desktop_failure_still_sends_to_the_phone(workdir, monkeypatch):
    team = make_team(workdir, notify={"ntfy": "my-topic"})
    sent = _Sent(monkeypatch, desktop_fails=True)
    team._notify("hi", "done")
    sent.run()
    assert len(sent.posts) == 1


def test_notify_can_be_turned_off(workdir, monkeypatch):
    team = make_team(workdir, team_notify=False, team_ntfy="my-topic")
    sent = _Sent(monkeypatch)
    team._notify("hi", "ask")
    assert sent.threads == []


# --------------------------------------------------------------- ask_permission
def _member_ui(team, answer, name="backend", add=True):
    """The member's UI with the main chat's permission prompt replaced by `answer`."""
    asked: list[tuple] = []

    def ask(tool, summary, risk):
        asked.append((tool, summary, risk))
        return answer(tool, summary, risk) if callable(answer) else answer

    team.parent_ctx.state["agent"] = types.SimpleNamespace(ui=types.SimpleNamespace(ask_permission=ask))
    member = team.add({"name": name, "task": "write the endpoint"}) if add else team_mod.Member(name, "helper")
    return MemberUI(team, member), member, asked


@pytest.mark.parametrize(("answer", "expected"), [("y", "y"), ("n", "n"), ("p", "p")])
def test_permission_passes_the_users_answer_back(workdir, answer, expected):
    team = make_team(workdir)
    ui, member, asked = _member_ui(team, answer)
    member.status = "running"
    assert ui.ask_permission("run_command", "rm -rf build", "high") == expected
    tool, summary, risk = asked[0]
    assert tool == "run_command" and risk == "high"
    assert summary == f"[{team.title[:30]} / backend] rm -rf build"  # the user sees which project and agent asks
    assert member.status == "running"  # back to what it was after the answer


def test_permission_always_is_narrowed_to_yes_for_one_agent(workdir):
    team = make_team(workdir)
    ui, _member, _asked = _member_ui(team, "a")
    # "always" belongs to the main session; a teammate only gets this one step
    assert ui.ask_permission("write_file", "edit a.py", "medium") == "y"


def test_permission_timed_out_prompt_counts_as_denied(workdir):
    """The prompt closes with "n" when nobody answers before the chat is stopped (see the app's ask_permission)."""
    team = make_team(workdir)
    stopped = threading.Event()

    def unanswered(tool, summary, risk):
        stopped.wait(0.05)  # nobody answers; the wait gives up
        return "n"

    ui, member, _asked = _member_ui(team, unanswered)
    member.status = "running"
    assert ui.ask_permission("run_command", "deploy", "high") == "n"
    assert member.status == "running"


def test_permission_shows_the_agent_as_waiting_while_asking(workdir):
    team = make_team(workdir)
    seen = []
    ui, member, _asked = _member_ui(team, lambda *a: seen.append(member.status) or "y")
    member.status = "running"
    ui.ask_permission("run_command", "pytest", "low")
    assert seen == ["waiting"] and member.status == "running"


def test_permission_status_is_restored_when_the_prompt_fails(workdir):
    team = make_team(workdir)

    def broken(*a):
        raise RuntimeError("UI went away")

    ui, member, _asked = _member_ui(team, broken)
    member.status = "running"
    with pytest.raises(RuntimeError):
        ui.ask_permission("run_command", "pytest", "low")
    assert member.status == "running"


def test_permission_without_a_chat_ui_is_denied(workdir):
    team = make_team(workdir)
    member = team.add({"name": "backend", "task": "x"})
    assert MemberUI(team, member).ask_permission("run_command", "pytest", "low") == "n"
    team.parent_ctx.state["agent"] = types.SimpleNamespace(ui=object())  # a UI that can't ask
    assert MemberUI(team, member).ask_permission("run_command", "pytest", "low") == "n"


def test_permission_for_a_helper_outside_the_team_leaves_no_status(workdir):
    team = make_team(workdir)
    ui, helper, _asked = _member_ui(team, "y", name="scratch", add=False)
    helper.status = "running"
    assert ui.ask_permission("run_command", "ls", "low") == "y"
    assert "scratch" not in team.members and helper.status == "running"


def test_permission_prompts_from_two_agents_are_asked_one_at_a_time(workdir):
    team = make_team(workdir)
    inside, overlap = [0], []

    def slow(*a):
        inside[0] += 1
        overlap.append(inside[0])
        time.sleep(0.05)
        inside[0] -= 1
        return "y"

    ui_a, _a, _asked = _member_ui(team, slow, name="backend")
    ui_b = MemberUI(team, team.add({"name": "tests", "task": "write tests"}))
    threads = [threading.Thread(target=ui.ask_permission, args=("run_command", "x", "low")) for ui in (ui_a, ui_b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert overlap == [1, 1]  # the second prompt waited for the first


# ------------------------------------------------------------------ ask_council
class FakeCouncil:
    """Stands in for Team._council: records each call and returns a finished council snapshot."""

    def __init__(self, decision="approve", state="done", error=None):
        self.calls: list[dict] = []
        self.decision, self.state, self.error = decision, state, error

    def __call__(self, kind, subject, context, store, cwd=None, previous=None, critical=False):
        self.calls.append({"kind": kind, "subject": subject, "context": context, "store": store, "cwd": cwd,
                           "previous": previous})
        if self.error:
            raise self.error
        snap = {"kind": kind, "state": self.state, "result": {"decision": self.decision, "score": 1.0},
                "votes": [], "findings": []}
        store.append(snap)
        return snap


def _council_team(workdir, monkeypatch, council):
    team = make_team(workdir)
    events: list[str] = []
    monkeypatch.setattr(team, "_council", council)
    monkeypatch.setattr(team, "event", events.append)  # the lead loop is not started
    monkeypatch.setattr(team, "diff", lambda name, limit=0: f"diff of {name}")
    return team, events


def _settle(team) -> None:
    assert team.wait_until(lambda: team.council_busy == 0, 5)


def test_ask_council_about_the_whole_project(workdir, monkeypatch):
    council = FakeCouncil()
    team, events = _council_team(workdir, monkeypatch, council)
    for name in ("backend", "tests"):
        m = team.add({"name": name, "task": f"{name} work"})
        m.result = f"{name} report"
    team.ask_council()
    _settle(team)
    [call] = council.calls
    assert call["kind"] == "adhoc" and call["store"] is team.councils
    assert call["subject"] == f"The project's current state: {team.goal}"
    for name in ("backend", "tests"):
        assert f"## {name}: {name} work\n{name} report\ndiff of {name}" in call["context"]
    assert len(events) == 1 and events[0].startswith("The user asked the council; the result:\n")
    assert "APPROVED" in events[0]


def test_ask_council_while_the_council_is_meeting_is_refused(workdir, monkeypatch):
    team, _events = _council_team(workdir, monkeypatch, FakeCouncil())
    team.council_busy = 1
    with pytest.raises(ToolError, match="already meeting"):
        team.ask_council()


def test_ask_council_stopped_by_the_project_sends_no_event(workdir, monkeypatch):
    team, events = _council_team(workdir, monkeypatch, FakeCouncil(state="stopped"))
    team.ask_council()
    _settle(team)
    assert events == []


def test_ask_council_failure_tells_the_lead(workdir, monkeypatch):
    team, events = _council_team(workdir, monkeypatch, FakeCouncil(error=RuntimeError("no models")))
    team.ask_council()
    _settle(team)
    assert events == ["The council could not meet (RuntimeError: no models); do the review yourself."]


def test_ask_council_about_one_agent_applies_its_decision(workdir, monkeypatch):
    council = FakeCouncil(decision="approve")
    team, _events = _council_team(workdir, monkeypatch, council)
    m = team.add({"name": "backend", "task": "write the endpoint"})
    m.status, m.result = "review", "done, see diff"
    team.ask_council("backend")
    _settle(team)
    [call] = council.calls
    assert call["kind"] == "adhoc" and call["store"] is m.councils and call["previous"] is None
    assert "backend" in call["subject"] and "done, see diff" in call["context"]
    assert m.status == "done" and not m.council_running
    assert any(x.sender == team_mod.COUNCIL and x.to == "backend" for x in team.log)


def test_ask_council_about_one_agent_runs_even_while_another_council_meets(workdir, monkeypatch):
    council = FakeCouncil()
    team, _events = _council_team(workdir, monkeypatch, council)
    m = team.add({"name": "backend", "task": "x"})
    m.status = "done"
    team.council_busy = 1  # a project-level council is meeting; asking about one agent is still allowed
    team.ask_council("backend")
    assert team.wait_until(lambda: team.council_busy == 1, 5)
    assert len(council.calls) == 1 and m.status == "done"  # not in review: the result is only reported


@pytest.mark.parametrize("status", ["running", "waiting", "asking"])
def test_ask_council_about_a_busy_agent_is_refused(workdir, monkeypatch, status):
    council = FakeCouncil()
    team, _events = _council_team(workdir, monkeypatch, council)
    team.add({"name": "backend", "task": "x"}).status = status
    with pytest.raises(ToolError, match="backend is running"):
        team.ask_council("backend")
    assert council.calls == []


def test_ask_council_about_an_agent_whose_council_runs_is_refused(workdir, monkeypatch):
    team, _events = _council_team(workdir, monkeypatch, FakeCouncil())
    m = team.add({"name": "backend", "task": "x"})
    m.status, m.council_running = "review", True
    with pytest.raises(ToolError):
        team.ask_council("backend")


def test_ask_council_about_an_unknown_agent_is_refused(workdir, monkeypatch):
    council = FakeCouncil()
    team, _events = _council_team(workdir, monkeypatch, council)
    with pytest.raises(ToolError, match="ghost"):
        team.ask_council("ghost")
    assert council.calls == []
