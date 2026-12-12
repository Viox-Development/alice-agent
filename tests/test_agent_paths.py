"""alice/agent.py paths the turn tests don't reach: the stream sink, malformed calls, memory/buddy/magic-doc side
jobs, routing corners, the tool-execution guards and the diagnostics that must never break a turn."""

from __future__ import annotations

import threading
from concurrent.futures import Future
from types import SimpleNamespace as NS

import pytest

from alice import agent as agent_mod
from alice.agent import (Agent, NullUI, _fallback_summary, _is_request, _last_request, _sanitize_calls, _Sink,
                         RUNNING_HEAD)
from alice.providers.openai_compat import ChatResult
from alice.providers.router import AllProvidersFailed
from alice.session import STOPPED, SUMMARY_HEAD
from alice.tools.base import COMPUTER, READ, SEND, Tool, ToolError, ToolResult
from tests.conftest import tool_call
from tests.test_agent_internals import call, make_agent


class Boom:
    """Raises on any attribute use: stands for a broken dependency."""

    def __getattr__(self, name):
        raise RuntimeError(f"broken: {name}")


# ------------------------------------------------------------------------------------------ the stream sink
def test_null_ui_records_a_stream_reset():
    ui = NullUI()
    ui.stream_reset()
    assert ui.events == [("reset", None)]


def test_sink_reset_drops_early_results_and_stays_quiet_once_dead():
    ui, resets = NullUI(), []
    sink = _Sink(ui, threading.Event())
    sink.early_reset = lambda: resets.append(1)
    sink.on_delta("half")
    sink.on_reset()
    assert sink.parts == [] and ui.events[-1] == ("reset", None) and resets == [1]
    sink.dead = True
    sink.on_reset()
    assert resets == [1, 1] and ui.events.count(("reset", None)) == 1  # early results dropped, UI left alone


def test_sink_tool_progress_reaches_a_ui_that_wants_it_and_starts_the_clock():
    seen = []

    class UI(NullUI):
        def tool_delta(self, name, size):
            seen.append((name, size))

    sink = _Sink(UI(), threading.Event())
    sink.on_tool("write_file", 120)
    assert seen == [("write_file", 120)] and sink.first_at > 0
    sink.dead = True
    sink.on_tool("write_file", 240)
    assert seen == [("write_file", 120)]
    plain = _Sink(NullUI(), threading.Event())
    plain.on_tool("write_file", 1)  # a UI without tool_delta
    assert plain.first_at > 0


# ------------------------------------------------------------------------------------------ message helpers
def test_sanitize_calls_rebuilds_a_function_that_is_not_an_object():
    msg = {"tool_calls": [{"id": "c1", "function": "read_file"}, {"id": "c2", "function": {"name": None,
                                                                                         "arguments": {"a": 1}}}]}
    _sanitize_calls(msg)
    assert msg["tool_calls"][0]["function"] == {"name": "", "arguments": "{}"}
    assert msg["tool_calls"][1]["function"] == {"name": "", "arguments": '{"a": 1}'}


def test_requests_written_as_text_and_image_parts_count():
    parts = [{"type": "image_url", "image_url": {"url": "data:"}}, {"type": "text", "text": "what is this?"}]
    assert _is_request({"role": "user", "content": parts})
    assert not _is_request({"role": "user", "content": [{"type": "image_url"}]})
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": parts},
            {"role": "assistant", "content": "a cat"}]
    assert _last_request(msgs) == "what is this?"


def test_last_request_is_empty_without_a_user_request_and_recall_context_stops_at_three_turns(workdir):
    assert _last_request([{"role": "system", "content": "sys"}, {"role": "assistant", "content": "hi"}]) == ""
    agent, _, _ = make_agent(workdir)
    for i in range(5):
        agent.messages += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]
    assert agent._recent_chat_text().splitlines() == ["User: q2", "ALICE: a2", "User: q3", "ALICE: a3", "User: q4",
                                                      "ALICE: a4"]


def test_last_request_carries_on_the_request_an_earlier_summary_kept():
    summary = f"{SUMMARY_HEAD}\nwork so far\n\n{RUNNING_HEAD}\nfix the login page"
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": summary},
            {"role": "assistant", "content": "ok"}]
    assert _last_request(msgs) == "fix the login page"


def test_fallback_summary_keeps_an_earlier_summary_shortened():
    old = [{"role": "user", "content": f"{SUMMARY_HEAD}\n" + "older work " * 400},
           {"role": "user", "content": "now the tests"}, {"role": "assistant", "content": "done"}]
    text = _fallback_summary(old)
    assert "(earlier summary) " in text and "now the tests" in text and len(text) < 4000


# ------------------------------------------------------------------------------------------ setup
def test_a_broken_hook_setting_does_not_stop_the_agent_from_starting(workdir, monkeypatch):
    from alice import hooks

    monkeypatch.setattr(hooks.Hooks, "from_config", classmethod(lambda cls, cfg, cwd=None: 1 / 0))
    agent, _, _ = make_agent(workdir)
    assert agent.hooks.hooks == [] and not agent.hooks.has("PreToolUse")


def test_hint_groups_adds_a_note_to_image_messages_and_skips_non_user_tails(workdir):
    agent, _, _ = make_agent(workdir)
    agent.messages.append({"role": "assistant", "content": "hi"})
    agent._hint_groups({"web"})
    assert agent.messages[-1] == {"role": "assistant", "content": "hi"}
    parts = [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "data:"}}]
    agent.messages.append({"role": "user", "content": list(parts)})
    agent._hint_groups({"web", "mcp:github"})
    msg = agent.messages[-1]
    assert msg["_display"] == "look" and msg["content"][:2] == parts
    assert "web (" in msg["content"][-1]["text"] and "mcp:github (MCP server)" in msg["content"][-1]["text"]


# ------------------------------------------------------------------------------------------ memory side jobs
def test_memory_errors_never_stop_the_conversation(workdir):
    agent, _, _ = make_agent(workdir)
    agent.memory = Boom()
    agent.refresh_memory()  # logged, not raised
    assert agent._recall("hello") == ""
    agent.ctx.state["memory_wrote"] = True
    agent._remember_turn("hello", "hi")  # logged, not raised; the buddy and magic docs still run
    assert "memory_wrote" not in agent.ctx.state


def test_magic_docs_update_in_the_background_with_the_chat_so_far(workdir, monkeypatch):
    from alice import magicdocs

    agent, _, _ = make_agent(workdir)
    got, done = [], threading.Event()
    monkeypatch.setattr(magicdocs, "update", lambda state, router, msgs: (got.append(list(msgs)), done.set()))
    agent._update_magic_docs()  # nothing read yet: no thread
    assert not got
    agent.ctx.state["magic_docs"] = {"notes.md": "Notes"}
    agent.messages.append({"role": "user", "content": "hi"})
    agent._update_magic_docs()
    assert done.wait(5) and got[0][-1]["content"] == "hi"
    agent.messages.append({"role": "assistant", "content": "later"})
    assert len(got[0]) == 2  # a copy: later messages don't leak into the running update


def test_buddy_stays_quiet_in_voice_and_survives_its_own_errors(workdir, monkeypatch):
    from alice import buddy

    agent, _, _ = make_agent(workdir)
    monkeypatch.setattr(buddy, "settings", lambda cfg: {"enabled": True})
    calls, done = [], threading.Event()

    def on_turn(cfg, router, user, reply):
        calls.append(user)
        done.set()
        raise RuntimeError("buddy broke")

    monkeypatch.setattr(buddy, "on_turn", on_turn)
    agent.memory_channel = "voice"
    agent._feed_buddy("hello", "hi")
    agent.memory_channel = ""
    agent._feed_buddy("again", "hi")
    assert done.wait(5) and calls == ["again"]


# ------------------------------------------------------------------------------------------ routing
def test_run_turn_switches_to_the_routed_role_and_back(workdir, monkeypatch):
    agent, prov, _ = make_agent(workdir, script=["done"])
    seen = []
    monkeypatch.setattr(agent, "_route_role", lambda text: "brain")
    real = agent._run_turn

    def run(*a, **k):
        seen.append(agent.role)
        return real(*a, **k)

    monkeypatch.setattr(agent, "_run_turn", run)
    assert agent.run_turn("hi") == "done" and seen == ["brain"] and agent.role == "brain"


def test_route_role_survives_a_broken_log_and_chain(monkeypatch):
    from alice.providers import jev_route
    from tests.test_jev_route import agent_stub

    monkeypatch.setattr(jev_route, "route", lambda *a, **k: jev_route.Route("strong", "code", {"code": 0.9}))
    a = agent_stub()
    a.router.on_event = lambda s: 1 / 0  # the log line raising must not cost the routing
    monkeypatch.setattr(jev_route, "tier_chain", lambda *a, **k: 1 / 0)
    assert a._route_role("fix this code") is None  # no chain: today's behaviour
    monkeypatch.setattr(jev_route, "tier_chain", lambda *a, **k: [])
    assert a._route_role("fix this code") is None
    monkeypatch.setattr(jev_route, "route", lambda *a, **k: jev_route.Route("unknown", "?"))
    assert a._route_role("fix this code") is None


def test_sticky_role_needs_a_chain_and_a_measurable_context(monkeypatch):
    from tests.test_jev_route import warm_stub

    a = warm_stub(prev_role="route-strong")
    assert a._sticky_role(a.config.data["routing"]) is None  # no override chain for route-strong
    a = warm_stub()
    a._last_call_at = 0.0
    assert a._sticky_role(a.config.data["routing"]) is None  # no call yet
    a = warm_stub(cache_sticky_minutes=10)
    a.context_tokens = lambda: 1 / 0
    assert a._sticky_role(a.config.data["routing"]) is None
    a = warm_stub(cache_sticky_minutes=10)
    assert a._sticky_role(a.config.data["routing"]) == "brain"


def test_sticky_skips_jev_only_when_the_chains_can_be_read(monkeypatch):
    from alice.providers import jev_route
    from tests.test_jev_route import warm_stub

    a = warm_stub()
    monkeypatch.setattr(jev_route, "tier_chain", lambda *a, **k: 1 / 0)
    assert a._sticky_skips_jev({}, "brain") is False
    monkeypatch.setattr(jev_route, "tier_chain", lambda *args, **k: list(a.router.chain("brain")))
    assert a._sticky_skips_jev({}, "brain") is True


# ------------------------------------------------------------------------------------------ the turn loop
def test_session_start_hook_context_goes_into_the_first_message_only(workdir):
    agent, prov, _ = make_agent(workdir, script=["one", "two"])
    runs = []

    class FakeHooks:
        hooks = ["x"]

        def has(self, event):
            return event == "SessionStart"

        def run(self, event, payload, tool=""):
            runs.append(event)
            return [NS(code=0, stdout="branch: main", stderr="")]

    agent.hooks = FakeHooks()
    agent.run_turn("first")
    agent.run_turn("second")
    assert runs == ["SessionStart"]
    first = [m for m in prov.calls[0]["messages"] if m["role"] == "user"][-1]["content"]
    assert "branch: main" in first


def test_usage_and_step_callbacks_that_raise_do_not_break_the_turn(workdir):
    agent, _, _ = make_agent(workdir, script=[tool_call("peek", {"path": "a"}), "finished"])
    agent.on_usage = lambda usage: 1 / 0
    agent.on_step = lambda: 1 / 0
    assert agent.run_turn("look") == "finished"


def test_lean_tool_definitions_when_even_they_fill_the_narrow_model(workdir, monkeypatch):
    agent, prov, _ = make_agent(workdir, script=["ok"])
    errors = ["a:m: request ~90000 tokens, model limit 8000"]
    tries = []
    real = agent.router.chat

    def chat(role, messages, **kw):
        tries.append(len(messages))
        if len(tries) == 1:
            raise AllProvidersFailed("brain", errors)
        return real(role, messages, **kw)

    monkeypatch.setattr(agent.router, "chat", chat)
    monkeypatch.setattr(agent_mod, "fits_after_compact", lambda errs: 100)
    monkeypatch.setattr(agent, "_maybe_compact", lambda force=False, limit=None: True)
    monkeypatch.setattr(agent, "_roomy", lambda res: False)
    assert agent.run_turn("hi") == "ok"
    assert agent._lean is True and len(tries) == 2
    monkeypatch.setattr(agent, "_roomy", lambda res: True)
    prov.script.append("again")
    agent.run_turn("hi again")
    assert agent._lean is False  # a wide model answered: full definitions again


def test_turn_budget_for_subagents_and_bad_values(workdir):
    agent, _, _ = make_agent(workdir, turn_token_budget=5000, sub_turn_token_budget=800)
    assert agent._turn_budget() == 5000
    agent.is_child = True
    assert agent._turn_budget() == 800
    agent.config.agent["sub_turn_token_budget"] = 0
    assert agent._turn_budget() == 0  # 0 = unlimited for subagents
    agent.config.agent["sub_turn_token_budget"] = "lots"
    assert agent._turn_budget() == 0


def test_steered_message_with_images_goes_in_as_parts(workdir):
    agent, _, _ = make_agent(workdir)
    agent._inbox = [("see this", ["QUJD"])]
    assert agent._drain_inbox()
    msg = agent.messages[-1]
    assert msg["_user_images"] == 1 and msg["_display"] == "see this" and msg["_steer"]
    assert msg["content"][0]["type"] == "text" and msg["content"][1]["image_url"]["url"].endswith("QUJD")


def test_halt_notice_survives_a_failing_save(workdir):
    agent, _, _ = make_agent(workdir)
    agent.on_step = lambda: 1 / 0
    assert agent._halt("no model", error=True) == "no model"
    assert agent.messages[-1]["_error"] and agent.halted


# ------------------------------------------------------------------------------------------ rewind
def test_rewind_refuses_while_working_and_reports_files_it_cannot_restore(workdir, monkeypatch):
    agent, _, ui = make_agent(workdir)
    agent.messages.append({"role": "user", "content": "change it"})
    agent.busy = True
    with pytest.raises(RuntimeError):
        agent.rewind(1)
    agent.busy = False
    blocker = workdir / "file"
    blocker.write_text("x", encoding="utf-8")
    agent.checkpoints[1] = {str(blocker / "child.txt"): b"old"}  # its folder is a file: cannot be restored
    text, restored = agent.rewind(1)
    assert text == "change it" and restored == []
    assert any("child.txt" in m for m in ui.infos)


# ------------------------------------------------------------------------------------------ tool execution
class Slow(Tool):
    name = "slow"
    description = "fake read-only tool that raises"
    parameters = {"type": "object", "properties": {}}
    risk = READ

    def run(self, ctx, **a):
        raise ValueError("disk gone")


def test_execute_calls_after_a_stop_marks_every_call_stopped(workdir):
    agent, _, _ = make_agent(workdir)
    agent.cancel.set()
    res = agent._execute_calls([call("peek", {"path": "a"}, "c1"), call("peek", {"path": "b"}, "c2")])
    assert [r.text for r in res] == [STOPPED, STOPPED]


def test_await_returns_a_failed_future_as_a_tool_error(workdir):
    agent, _, _ = make_agent(workdir)
    fut: Future = Future()
    fut.set_exception(ValueError("disk gone"))
    res = agent._await(fut)
    assert res.is_error and res.text == "ValueError: disk gone"


def test_early_start_skips_screen_tools_and_survives_errors(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)

    class Screen(Tool):
        name = "peek"
        description = "x"
        parameters = {"type": "object", "properties": {}}
        risk = COMPUTER

        def run(self, ctx, **a):
            return ToolResult("clicked")

    monkeypatch.setattr(agent, "_prepare", lambda c, quiet=False: (Screen(), {}, "s"))
    monkeypatch.setattr(agent, "_parallel_ok", lambda prep: True)
    agent._early_start(call("peek", {}))
    assert agent.__dict__.get("_early", {}) == {}
    monkeypatch.setattr(agent, "_prepare", lambda c, quiet=False: 1 / 0)
    agent._early_start(call("peek", {}))  # logged; the normal path runs the call later
    assert agent.__dict__.get("_early", {}) == {}


def test_take_early_drops_a_call_whose_final_arguments_do_not_parse(workdir):
    agent, _, _ = make_agent(workdir)
    agent.__dict__["_early"] = {"c1": ({"path": "a"}, agent.tools["peek"], "s", Future())}
    assert agent._take_early(call("peek", "{not json", "c1")) is None
    assert agent._take_early(call("peek", {"path": "a"}, "c1")) is None  # already taken


def test_parallel_ok_is_false_when_the_tool_cannot_judge_its_arguments(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)
    tool = agent.tools["peek"]
    monkeypatch.setattr(tool, "parallel_for", lambda ctx, args: 1 / 0)
    assert agent._parallel_ok((tool, {"path": 3}, "s")) is False


def test_a_failing_permission_log_does_not_stop_the_call(workdir, monkeypatch):
    from alice import permissions

    agent, _, ui = make_agent(workdir, mode="ask")
    monkeypatch.setattr(permissions, "record_answer", lambda *a, **k: 1 / 0)
    prep = agent._prepare(call("save", {"path": "a.txt"}))
    assert not isinstance(prep, ToolResult) and ui.asked


def test_execute_adds_what_happened_on_screen(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)
    monkeypatch.setattr(agent, "_watch", lambda tool, args: NS(note=lambda: "\n[screen] a dialog opened"))
    res = agent._execute(call("peek", {"path": "a"}), agent.tools["peek"], {"path": "a"}, "peek a")
    assert res.text == "seen\n[screen] a dialog opened"
    monkeypatch.setattr(agent, "_watch", lambda tool, args: NS(note=lambda: ""))
    assert agent._execute(call("peek", {}), agent.tools["peek"], {}, "peek").text == "seen"


def test_post_tool_hook_feedback_is_labelled_in_english(workdir):
    agent, _, _ = make_agent(workdir)

    class FakeHooks:
        hooks = ["x"]

        def has(self, event):
            return event == "PostToolUse"

        def run(self, event, payload, tool=""):
            from alice.hooks import BLOCK

            return [NS(code=BLOCK, stdout="", stderr="lint failed", blocked=True, failed=False)]

    agent.hooks = FakeHooks()
    res = agent._execute(call("peek", {}), agent.tools["peek"], {}, "peek")
    assert res.text == "seen\n\n[hook feedback]\nlint failed"  # model-facing: was "[hook geri bildirimi]"


def test_note_read_ignores_magic_doc_errors(workdir, monkeypatch):
    from alice import magicdocs

    agent, _, _ = make_agent(workdir)
    monkeypatch.setattr(magicdocs, "note_read", lambda *a: 1 / 0)
    tool = NS(name="read_file")
    agent._note_read(tool, {"path": "a.md"}, ToolResult("text"))  # must not raise


def test_watch_only_on_windows_and_only_for_screen_actions(workdir, monkeypatch):
    from alice.tools import outcome

    agent, _, _ = make_agent(workdir)
    broken = NS(name="x", risk_for=lambda args: 1 / 0)
    assert agent._watch(broken, {}) is None
    shell = NS(name="run_command", risk_for=lambda args: READ)
    monkeypatch.setattr(outcome, "IS_WIN", False)
    assert agent._watch(shell, {"command": "dir"}) is None
    monkeypatch.setattr(outcome, "IS_WIN", True)
    made = []
    monkeypatch.setattr(outcome, "Watch", lambda opening: made.append(opening) or "watch")
    app = NS(name="app", risk_for=lambda args: COMPUTER)
    assert agent._watch(app, {"action": "open"}) == "watch" and made == [True]
    assert agent._watch(app, {"action": "screenshot"}) is None
    agent.config.agent["observe_outcomes"] = False
    assert agent._watch(app, {"action": "open"}) is None


def test_fence_leaves_results_alone_when_the_guard_is_off(workdir, monkeypatch):
    from alice import guard

    agent, _, _ = make_agent(workdir)
    tool = NS(name="web_fetch", untrusted=True)
    monkeypatch.setattr(guard, "enabled", lambda ctx: False)
    res = ToolResult("page text")
    assert agent._fence(tool, res) is res


def test_outward_log_skips_tools_whose_risk_cannot_be_computed(monkeypatch):
    from alice import actionlog

    logged = []
    monkeypatch.setattr(actionlog, "log", lambda *a: logged.append(a))
    Agent._log_outward(NS(name="x", risk_for=lambda args: 1 / 0), {}, "s", "sent")
    Agent._log_outward(NS(name="mail", risk_for=lambda args: SEND), {"to": "a"}, "mail a", "sent", "ok")
    assert logged == [("mail", "mail a", "sent", {"to": "a"}, "ok")]


def test_run_tool_turns_tool_errors_into_results(workdir):
    agent, _, _ = make_agent(workdir)

    class Typed(Tool):
        name = "typed"
        description = "x"
        parameters = {"type": "object", "properties": {"path": {"type": "string"}}}

        def run(self, ctx, path=""):
            raise TypeError("wrong type inside the tool")

    class Refuses(Tool):
        name = "refuses"
        description = "x"
        parameters = {"type": "object", "properties": {}}

        def run(self, ctx, **a):
            raise ToolError("not allowed here")

    assert agent._run_tool(Slow(), {}).text == "ValueError: disk gone"
    assert agent._run_tool(Refuses(), {}).text == "not allowed here"
    res = agent._run_tool(Typed(), {"path": "a"})
    assert res.is_error and res.text == "invalid parameter: wrong type inside the tool"
    res = agent._run_tool(Typed(), {"nope": 1})
    assert res.is_error and "nope" in res.text


def test_tool_log_problems_do_not_break_the_turn(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)
    monkeypatch.setattr("alice.config.alice_home", lambda: 1 / 0)
    agent._log_tool_call("peek", {"path": "a"}, ToolResult("x"), 0.1)  # must not raise


# ------------------------------------------------------------------------------------------ claim check, images
def test_claim_check_stream_receiver_ignores_resets(workdir, monkeypatch):
    from tests.test_agent_internals import _turn

    agent, _, _ = make_agent(workdir, verify_claims=True)
    _turn(agent)
    seen = []

    def chat(role, messages, stream=None, **kw):
        stream.on_reset()  # the fast model fell over mid-stream: nothing is shown, nothing breaks
        stream.on_delta("x")
        seen.append(stream.cancelled())
        return ChatResult({"role": "assistant", "content": '{"unsupported": []}'}, "a", "f", {})

    monkeypatch.setattr(agent.router, "chat", chat)
    assert agent._unverified("Sonora-Setup.exe downloaded, ready to install.") == ""
    assert seen == [False]


def test_describe_images_reports_a_missing_vision_model(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)
    monkeypatch.setattr(agent.router, "chat", lambda *a, **k: (_ for _ in ()).throw(KeyError("vision")))
    assert agent._describe_images(["QUJD"]).startswith("(could not describe the image: ")


def test_worker_note_lists_other_models_and_survives_router_errors(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)
    monkeypatch.setattr(agent.router, "worker_models", lambda ref: ["b:x", "b:y"], raising=False)
    assert agent._worker_note() == " Other models you can give them: b:x, b:y."
    monkeypatch.setattr(agent.router, "worker_models", lambda ref: 1 / 0, raising=False)
    assert agent._worker_note() == ""


# ------------------------------------------------------------------------------------------ cache bookkeeping
def test_effort_latch_resets_when_the_levels_cannot_be_read(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)
    latch = agent._effort_latch()
    latch["a:m"] = {"effort": "high"}
    assert agent._effort_latch() == {"a:m": {"effort": "high"}}  # same levels: kept
    monkeypatch.setattr(agent.router, "thinking_overrides", None, raising=False)
    assert agent._effort_latch() == {}  # unreadable levels count as a change


def test_cache_ttl_from_the_setting_and_a_broken_one(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir, cache_ttl_minutes=10)
    assert agent._cache_ttl("a:m") == 600
    agent.config.agent["cache_ttl_minutes"] = "ten"
    assert agent._cache_ttl("a:m") == agent_mod.CACHE_COLD_S
    assert agent._cache_ttl("cliproxy:claude") == agent_mod.CACHE_LONG_S
    monkeypatch.setattr(agent.router, "last_ref", Boom(), raising=False)
    monkeypatch.setattr(agent.router, "providers_cfg", Boom(), raising=False)
    assert agent._cache_ttl() == agent_mod.CACHE_COLD_S  # nothing readable: the short default


def test_on_claude_api_follows_the_provider_kind(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)
    assert agent._on_claude_api() is False
    agent.router.providers_cfg["a"].kind = "anthropic"
    assert agent._on_claude_api() is True
    monkeypatch.setattr(agent.router, "last_ref", Boom(), raising=False)
    assert agent._on_claude_api() is False


def test_cache_diagnostics_never_break_a_turn(workdir, monkeypatch):
    agent, _, ui = make_agent(workdir)
    monkeypatch.setattr(agent, "cache_breaks", Boom())
    agent._cache_before([])
    res = ChatResult({"role": "assistant", "content": "x"}, "a", "m", {"prompt_tokens": 10})
    agent._cache_after(res)  # both logged, not raised
    assert ui.infos == []


def test_unexpected_cache_break_is_counted_and_shown_when_asked(workdir, monkeypatch):
    agent, _, ui = make_agent(workdir, cache_break_notice=True)
    brk = NS(expected=False, text=lambda: "cache broke: tools changed")
    monkeypatch.setattr(agent.cache_breaks, "after", lambda *a: brk)
    res = ChatResult({"role": "assistant", "content": "x"}, "a", "m", {"prompt_tokens": 10,
                                                                        "context_cleared_tokens": 1500})
    agent._cache_after(res)
    assert agent.stats["cache_breaks"] == 1 and agent.stats["context_cleared"] == 1500
    assert ui.infos == ["cache broke: tools changed"]


def test_old_outputs_stay_when_the_claude_api_clears_them_itself(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir, context_editing=True)
    for i in range(agent_mod.KEEP_OUTPUTS + 2):
        agent.messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": "x" * 5000})
    monkeypatch.setattr(agent, "_on_claude_api", lambda: True)
    before = [m["content"] for m in agent.messages]
    agent._shrink_old_outputs(force=True)
    assert [m["content"] for m in agent.messages] == before
    monkeypatch.setattr(agent, "_on_claude_api", lambda: False)
    agent._shrink_old_outputs(force=True)
    assert agent.messages[1]["content"].startswith("[old output, shortened")


# ------------------------------------------------------------------------------------------ compaction
def test_compact_at_with_a_bad_cap_and_no_model(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir, compact_max_tokens="lots")
    assert agent.compact_at == min(agent_mod.AUTO_COMPACT_MAX, max(16000, int(100000 * agent_mod.AUTO_COMPACT_RATIO)))
    monkeypatch.setattr(agent.router, "first_available", lambda role: (_ for _ in ()).throw(KeyError(role)))
    assert agent.compact_at == agent_mod.LEGACY_COMPACT_AT
    agent.config.agent["compact_max_tokens"] = 0  # no cap
    monkeypatch.setattr(agent.router, "first_available", lambda role: "a:m")
    assert agent.compact_at == 60000


def test_compaction_keeps_going_when_saving_fails(workdir):
    from tests.test_agent_internals import _long_chat

    agent, _, _ = make_agent(workdir, script=["# Summary\nThe user asked for requests 0 to 10."],
                             compact_at_tokens=16000, compact_shared_cache=False)
    _long_chat(agent, turns=12)
    agent.on_step = lambda: 1 / 0
    assert agent._maybe_compact() is True
    assert agent.messages[1]["content"].startswith(SUMMARY_HEAD)


def test_roomy_compares_the_model_window_with_the_fixed_prompt(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)
    res = ChatResult({"role": "assistant", "content": "x"}, "a", "m", {})
    assert agent._roomy(res) is True  # 100k window
    monkeypatch.setattr(agent.router, "context_limit", lambda ref: 10)
    assert agent._roomy(res) is False
    monkeypatch.setattr(agent.router, "context_limit", lambda ref: 1 / 0)
    assert agent._roomy(res) is False
