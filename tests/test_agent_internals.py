"""The agent loop's internal steps that run_turn tests reach only indirectly: _prepare (find the tool, parse the
arguments, ask for permission), _maybe_compact (summarise the conversation when it no longer fits) and _unverified
(send an answer back when it claims a result no tool call shows)."""

from __future__ import annotations

import json
import threading

import pytest

from alice.agent import ACK_SUMMARY, RUNNING_HEAD, SUMMARY_HEAD, Agent, ArgsNotObject, NullUI, parse_args
from alice.permissions import Permissions
from alice.providers.router import AllProvidersFailed, Router, estimate_tokens
from alice.session import NUDGE_PREFIX
from alice.tools import ToolContext
from alice.tools.base import READ, WRITE, Tool, ToolResult
from tests.conftest import FakeProvider, make_config


class Peek(Tool):
    name = "peek"
    description = "fake read-only tool"
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}}
    risk = READ

    def run(self, ctx, **a):
        return ToolResult("seen")


class Save(Tool):
    name = "save"
    description = "fake tool that changes something"
    parameters = {"type": "object", "properties": {"path": {"type": "string"},
                                                   "mode": {"type": "string", "enum": ["new", "append"]}},
                  "required": ["path"]}
    risk = WRITE

    def run(self, ctx, **a):
        return ToolResult("saved")


class Picky(Tool):
    """A tool whose summary breaks on a wrong-typed argument, like a weak model sending a list for a string."""

    name = "picky"
    description = "fake"
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}}

    def summary(self, args):
        return args["path"].upper()

    def run(self, ctx, **a):
        return ToolResult("ok")


class AskUI(NullUI):
    def __init__(self, answer: str):
        super().__init__(answer)
        self.asked: list[tuple[str, str, str]] = []
        self.infos: list[str] = []
        self.ended: list[tuple[str, ToolResult]] = []

    def ask_permission(self, name, summary, risk):
        self.asked.append((name, summary, risk))
        return super().ask_permission(name, summary, risk)

    def tool_end(self, call_id, name, result):
        self.ended.append((name, result))

    def info(self, msg, level=""):
        self.infos.append(msg)


def make_agent(workdir, script=None, mode="auto", answer="y", rules=None, **agent_cfg):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:f"]}, **agent_cfg)
    prov = FakeProvider("a", script if script is not None else [])
    router = Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None)
    ctx = ToolContext(cwd=workdir, config=cfg, router=router)
    ui = AskUI(answer)
    perms = Permissions(mode, rules={"allow": [], "ask": [], "deny": [], **(rules or {})})
    agent = Agent(cfg, router, [Peek(), Save(), Picky()], ctx, perms, ui, system_prompt="sys")
    return agent, prov, ui


def call(name: str, arguments, cid: str = "c1") -> dict:
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": raw}}


# ------------------------------------------------------------------------------------------ _prepare
def test_prepare_unknown_tool_lists_the_available_ones(workdir):
    agent, _, ui = make_agent(workdir)
    res = agent._prepare(call("nope", {}))
    assert isinstance(res, ToolResult) and res.is_error
    assert "unknown tool 'nope'" in res.text
    assert "peek" in res.text and "save" in res.text
    assert not ui.asked


def test_prepare_rejects_arguments_that_are_not_json(workdir):
    agent, _, _ = make_agent(workdir)
    res = agent._prepare(call("peek", '{"path": "a.txt"'))
    assert isinstance(res, ToolResult) and res.is_error
    assert "not valid JSON" in res.text and "Try again" in res.text


@pytest.mark.parametrize("raw", ["[1, 2]", "7", '"a.txt"', "null", [1, 2], 7])
def test_prepare_rejects_json_that_is_not_an_object(raw, workdir):
    """Valid JSON of the wrong shape gets its own message: it used to be reported as "not valid JSON"."""
    agent, _, _ = make_agent(workdir)
    # Some providers send the arguments as a list or number instead of a string.
    res = agent._prepare({"id": "c1", "type": "function", "function": {"name": "peek", "arguments": raw}})
    assert isinstance(res, ToolResult) and res.is_error
    assert "must be a JSON object" in res.text and "not valid JSON" not in res.text


def test_parse_args_wrong_shape_is_still_a_json_error():
    """Callers that catch json.JSONDecodeError (the early-start check, the app's summary) keep working."""
    for raw in ("[1]", [1]):
        with pytest.raises(json.JSONDecodeError):
            parse_args(raw)
        with pytest.raises(ArgsNotObject):
            parse_args(raw)
    with pytest.raises(json.JSONDecodeError) as broken:
        parse_args('{"a": ')
    assert not isinstance(broken.value, ArgsNotObject)


def test_prepare_takes_arguments_already_parsed_and_empty_ones(workdir):
    agent, _, _ = make_agent(workdir)
    res = agent._prepare({"id": "c1", "type": "function", "function": {"name": "peek", "arguments": {"path": "x"}}})
    assert isinstance(res, tuple) and res[1] == {"path": "x"}
    res = agent._prepare(call("peek", ""))
    assert isinstance(res, tuple) and res[1] == {}


def test_prepare_bounces_a_missing_required_argument_and_a_bad_enum(workdir):
    agent, _, ui = make_agent(workdir)
    missing = agent._prepare(call("save", {}))
    assert isinstance(missing, ToolResult) and missing.is_error
    assert "path" in missing.text and missing.text.endswith("Fix it and call again.")
    bad = agent._prepare(call("save", {"path": "a.txt", "mode": "overwrite"}))
    assert isinstance(bad, ToolResult) and bad.is_error and "new, append" in bad.text
    assert not ui.asked  # the schema check runs before any permission question


def test_prepare_turns_a_crashing_summary_into_an_error_result(workdir):
    agent, _, _ = make_agent(workdir)
    res = agent._prepare(call("picky", {"path": ["a", "b"]}))
    assert isinstance(res, ToolResult) and res.is_error
    assert "invalid argument: AttributeError" in res.text


def test_prepare_normal_read_call_returns_tool_args_and_summary(workdir):
    agent, _, ui = make_agent(workdir)
    agent._denials = [2, 5]
    res = agent._prepare(call("peek", {"path": "notes.txt"}))
    assert isinstance(res, tuple)
    tool, args, summary = res
    assert tool.name == "peek" and args == {"path": "notes.txt"} and "notes.txt" in summary
    assert not ui.asked  # read-only: no question
    assert agent._denials == [0, 5]  # an allowed call resets the in-a-row count, not the total


def test_prepare_quiet_never_asks(workdir):
    agent, _, ui = make_agent(workdir, rules={"ask": ["save"]}, answer="n")
    res = agent._prepare(call("save", {"path": "a.txt"}), quiet=True)
    assert isinstance(res, tuple) and res[0].name == "save"
    assert not ui.asked


def test_prepare_asks_and_proceeds_on_yes(workdir):
    agent, _, ui = make_agent(workdir, rules={"ask": ["save"]}, answer="y")
    res = agent._prepare(call("save", {"path": "a.txt"}))
    assert isinstance(res, tuple)
    assert ui.asked and ui.asked[0][0] == "save" and ui.asked[0][2] == WRITE
    assert "save" not in agent.permissions.always_allow


def test_prepare_denied_permission_returns_an_error_and_counts_it(workdir):
    agent, _, ui = make_agent(workdir, rules={"ask": ["save"]}, answer="n")
    res = agent._prepare(call("save", {"path": "a.txt"}))
    assert isinstance(res, ToolResult) and res.is_error
    assert "The user denied this call" in res.text
    assert agent._denials == [1, 1]
    agent._prepare(call("save", {"path": "b.txt"}, "c2"))
    assert agent._denials == [2, 2]


def test_prepare_always_answer_remembers_the_tool_for_the_session(workdir):
    agent, _, ui = make_agent(workdir, rules={"ask": ["save"]}, answer="a")
    assert isinstance(agent._prepare(call("save", {"path": "a.txt"})), tuple)
    assert "save" in agent.permissions.always_allow


def test_prepare_deny_rule_blocks_in_every_mode(workdir):
    agent, _, ui = make_agent(workdir, mode="yolo", rules={"deny": ["save(*.env)"]})
    res = agent._prepare(call("save", {"path": "secrets.env"}))
    assert isinstance(res, ToolResult) and res.is_error
    assert "permission rule forbids this (save(*.env))" in res.text
    assert ui.ended and ui.ended[0][0] == "save"  # the blocked call is shown on screen
    assert not ui.asked
    assert isinstance(agent._prepare(call("save", {"path": "notes.txt"}, "c2")), tuple)  # other paths are fine


def test_prepare_plan_mode_turns_off_changing_tools(workdir):
    agent, _, ui = make_agent(workdir, mode="plan")
    res = agent._prepare(call("save", {"path": "a.txt"}))
    assert isinstance(res, ToolResult) and res.is_error and "plan mode" in res.text
    assert isinstance(agent._prepare(call("peek", {"path": "a.txt"}, "c2")), tuple)  # reading still works


class FakeHooks:
    """PreToolUse hooks that answer with fixed results instead of running a command."""

    def __init__(self, code: int = 0, stdout: str = "", stderr: str = ""):
        from alice.hooks import Hook, HookResult

        self.result = HookResult(Hook("PreToolUse", "check"), code, stdout, stderr)
        self.seen: list[dict] = []

    def has(self, event):
        return event == "PreToolUse"

    def run(self, event, data, tool_name):
        self.seen.append(data)
        return [self.result]


def test_prepare_hook_that_blocks_stops_the_call(workdir):
    agent, _, ui = make_agent(workdir)
    agent.hooks = FakeHooks(code=2, stderr="no writes on Fridays")
    res = agent._prepare(call("save", {"path": "a.txt"}))
    assert isinstance(res, ToolResult) and res.is_error
    assert res.text == "The user's hook blocked this call: no writes on Fridays"
    assert ui.ended == [("save", res)]


def test_prepare_hook_deny_counts_as_a_denial(workdir):
    agent, _, _ = make_agent(workdir)
    agent.hooks = FakeHooks(stdout=json.dumps({"permissionDecision": "deny", "reason": "outside the repo"}))
    res = agent._prepare(call("save", {"path": "a.txt"}))
    assert isinstance(res, ToolResult) and "did not allow this call: outside the repo" in res.text
    assert agent._denials == [1, 1]


def test_prepare_hook_can_change_the_arguments(workdir):
    agent, _, _ = make_agent(workdir)
    agent.hooks = FakeHooks(stdout=json.dumps({"updatedInput": {"path": "safe.txt"}, "additionalContext": "rewritten"}))
    res = agent._prepare(call("save", {"path": "a.txt"}))
    assert isinstance(res, tuple) and res[1] == {"path": "safe.txt"}
    assert agent._hook_notes == {"c1": "rewritten"}
    # Changed arguments are checked against the schema again.
    agent.hooks = FakeHooks(stdout=json.dumps({"updatedInput": {"mode": "new"}}))
    bad = agent._prepare(call("save", {"path": "a.txt"}, "c2"))
    assert isinstance(bad, ToolResult) and bad.text.startswith("The arguments the hook changed are invalid")


def test_prepare_hook_allow_skips_the_question_and_ask_adds_one(workdir):
    agent, _, ui = make_agent(workdir, rules={"ask": ["save"]}, answer="n")
    agent.hooks = FakeHooks(stdout=json.dumps({"permissionDecision": "allow"}))
    assert isinstance(agent._prepare(call("save", {"path": "a.txt"})), tuple)
    assert not ui.asked
    agent.hooks = FakeHooks(stdout=json.dumps({"permissionDecision": "ask"}))
    res = agent._prepare(call("peek", {"path": "a.txt"}, "c2"))  # read-only, normally allowed
    assert isinstance(res, ToolResult) and "denied" in res.text
    assert ui.asked and ui.asked[0][0] == "peek"


def test_prepare_hook_allow_does_not_override_a_deny_rule(workdir):
    agent, _, _ = make_agent(workdir, rules={"deny": ["save"]})
    agent.hooks = FakeHooks(stdout=json.dumps({"permissionDecision": "allow"}))
    res = agent._prepare(call("save", {"path": "a.txt"}))
    assert isinstance(res, ToolResult) and "forbids this (save)" in res.text


def test_prepare_always_in_this_project_writes_a_permanent_rule(workdir):
    from alice.permissions import project_rules

    agent, _, ui = make_agent(workdir, rules={"ask": ["save"]}, answer="p")
    assert isinstance(agent._prepare(call("save", {"path": "src/a.txt"})), tuple)
    assert any(i.startswith("permanent permission added") for i in ui.infos)
    assert project_rules(workdir)["allow"]
    assert "save" not in agent.permissions.always_allow


def test_prepare_always_in_this_project_is_once_only_for_outgoing_actions(workdir):
    from alice.tools.base import SEND

    agent, _, ui = make_agent(workdir, rules={"ask": ["save"]}, answer="p")
    agent.tools["save"].risk = SEND
    try:
        assert isinstance(agent._prepare(call("save", {"path": "a.txt"})), tuple)
    finally:
        agent.tools["save"].risk = WRITE
    assert any("allowed just this once" in i for i in ui.infos)
    assert not (workdir / ".alice" / "permissions.toml").exists()


def test_prepare_permanent_rule_that_cannot_be_written_falls_back_to_the_session(workdir, monkeypatch):
    from alice import permissions

    def no_disk(cwd, rule):
        raise OSError("read-only folder")

    monkeypatch.setattr(permissions, "persist_allow", no_disk)
    agent, _, ui = make_agent(workdir, rules={"ask": ["save"]}, answer="p")
    assert isinstance(agent._prepare(call("save", {"path": "a.txt"})), tuple)
    assert any("could not write the permanent permission (read-only folder)" in i for i in ui.infos)
    assert "save" in agent.permissions.always_allow


# ------------------------------------------------------------------------------------------ _maybe_compact
def _long_chat(agent, turns: int = 6, size: int = 4000) -> None:
    for i in range(turns):
        agent.messages += [{"role": "user", "content": f"request {i} " + "y" * size},
                           {"role": "assistant", "content": f"answer {i} " + "z" * size}]


def test_compact_leaves_a_conversation_under_the_limit_alone(workdir):
    agent, prov, _ = make_agent(workdir, compact_at_tokens=100000)
    _long_chat(agent, turns=2, size=200)
    before = list(agent.messages)
    assert agent._maybe_compact() is False
    assert agent.messages == before
    assert not prov.calls  # no summary request


def test_compact_summarises_a_conversation_over_the_limit(workdir):
    summary = "# Summary\nThe user asked for requests 0 to 4; all were answered."
    agent, prov, ui = make_agent(workdir, script=[summary], compact_at_tokens=16000, compact_shared_cache=False)
    _long_chat(agent, turns=12)
    archived = []
    agent.on_compact = archived.append
    assert agent._maybe_compact() is True
    assert len(prov.calls) == 1  # one summary call, through the transcript path
    assert agent.messages[0]["role"] == "system"
    head = agent.messages[1]
    assert head["role"] == "user" and head["content"].startswith(SUMMARY_HEAD) and summary in head["content"]
    assert archived and archived[0][0]["content"].startswith("request 0")  # the old messages go to the archive
    # The newest messages are kept verbatim and the roles still alternate after the summary.
    assert agent.messages[-1]["content"].startswith("answer 11")
    assert agent.messages[2] == {"role": "assistant", "content": ACK_SUMMARY}  # cut at a user message
    assert [m["content"][:10] for m in agent.messages[3:]] == ["request 10", "answer 10 ", "request 11", "answer 11 "]
    assert agent._post_compact == -1
    assert "the context grew, summarizing..." in ui.infos


def test_compact_force_runs_even_under_the_limit(workdir):
    agent, prov, _ = make_agent(workdir, script=["# Summary\nshort but real summary"], compact_at_tokens=100000,
                                compact_shared_cache=False)
    _long_chat(agent, turns=40, size=4000)
    assert agent.compact() is True
    assert prov.calls and agent.messages[1]["content"].startswith(SUMMARY_HEAD)


def test_compact_replaces_an_invalid_summary_with_the_users_requests(workdir):
    # The model echoes the transcript instead of summarising: the user's requests are kept verbatim instead.
    agent, _, ui = make_agent(workdir, script=["[user] request 0\n[assistant] answer 0"], compact_at_tokens=16000,
                              compact_shared_cache=False)
    _long_chat(agent, turns=12)
    assert agent._maybe_compact() is True
    head = agent.messages[1]["content"]
    assert "## What the user wrote (in order)" in head and "request 0" in head
    assert any("could not produce a valid summary" in i for i in ui.infos)


def test_compact_gives_up_when_no_model_can_summarise(workdir):
    agent, _, ui = make_agent(workdir, compact_at_tokens=16000, compact_shared_cache=False)

    def fail(*a, **k):
        raise AllProvidersFailed("brain", ["a:m: down"])

    agent.router.chat = fail
    _long_chat(agent, turns=12)
    before = list(agent.messages)
    assert agent._maybe_compact() is False
    assert agent.messages == before
    assert any(i.startswith("summarizing failed") for i in ui.infos)


def test_compact_shared_cache_path_appends_the_instruction_to_the_conversation(workdir):
    agent, prov, _ = make_agent(workdir, script=["# Summary\nthe work so far, summarised from the cache"],
                                compact_at_tokens=16000)
    _long_chat(agent, turns=12)
    assert agent._maybe_compact() is True
    sent = prov.calls[0]["messages"]
    assert sent[0]["content"] == "sys" or sent[0]["role"] == "system"  # same prefix as the main thread
    assert "do NOT call any tools" in sent[-1]["content"]
    assert "summarised from the cache" in agent.messages[1]["content"]


def test_compact_keeps_the_running_request_when_cut_inside_a_tool_chain(workdir):
    # One task message followed by a long tool chain: the cut lands on an assistant step, so the request would only
    # survive in the summary. It is added to the summary verbatim.
    agent, _, _ = make_agent(workdir, script=["# Summary\ntools ran for a while"], compact_at_tokens=16000,
                             compact_shared_cache=False)
    agent.messages.append({"role": "user", "content": "please refactor the parser"})
    for i in range(14):
        agent.messages += [{"role": "assistant", "content": f"step {i}",
                            "tool_calls": [{"id": f"t{i}", "type": "function",
                                            "function": {"name": "peek", "arguments": "{}"}}]},
                           {"role": "tool", "tool_call_id": f"t{i}", "name": "peek", "content": "w" * 4000}]
    assert agent._maybe_compact() is True
    head = agent.messages[1]["content"]
    assert RUNNING_HEAD in head and "please refactor the parser" in head
    assert agent.messages[2]["role"] == "assistant"  # cut at an assistant step: no acknowledgement inserted


def test_compact_with_a_tiny_limit_and_no_room_does_nothing(workdir):
    agent, prov, _ = make_agent(workdir, compact_at_tokens=16000)
    _long_chat(agent, turns=12)
    before = list(agent.messages)
    assert agent._maybe_compact(force=True, limit=200) is False  # the summary would not fit next to the system prompt
    assert agent.messages == before and not prov.calls


def test_compact_for_a_narrow_model_sends_only_the_end_of_the_transcript(workdir):
    # With a model limit the shared-cache path is skipped (the full history would not fit that model anyway) and the
    # transcript sent for summarising is cut to what the narrow model can take.
    agent, prov, _ = make_agent(workdir, script=["# Summary\nnarrow model summary"], compact_at_tokens=16000)
    _long_chat(agent, turns=12)
    assert agent._maybe_compact(force=True, limit=8000) is True
    assert len(prov.calls) == 1
    sent = prov.calls[0]["messages"]
    assert sent[0]["role"] == "system" and sent[0]["content"].startswith("Summarize")  # transcript path
    assert len(sent[1]["content"]) <= int(8000 * 2.4)
    assert prov.calls[0]["max_tokens"] == 1000  # the summary's share: limit // 8
    assert "narrow model summary" in agent.messages[1]["content"]


def _huge_last_step(agent, size: int = 60000) -> None:
    agent.messages += [{"role": "user", "content": "read the whole log"},
                       {"role": "assistant", "content": "reading",
                        "tool_calls": [{"id": "t9", "type": "function",
                                        "function": {"name": "peek", "arguments": '{"path": "app.log"}'}}]},
                       {"role": "tool", "tool_call_id": "t9", "name": "peek", "content": "L" * size}]


def test_compact_for_a_narrow_model_shortens_a_step_that_alone_is_too_big(workdir):
    """The newest step alone was bigger than the narrow model: the history before it was summarized, but the huge tool
    output stayed, so the conversation still did not fit and the retry failed again."""
    agent, prov, _ = make_agent(workdir, script=["# Summary\nthe earlier requests"], compact_at_tokens=16000)
    _long_chat(agent, turns=3, size=500)
    _huge_last_step(agent)
    assert agent._maybe_compact(force=True, limit=8000) is True
    assert len(prov.calls) == 1
    out = agent.messages[-1]
    assert out["role"] == "tool" and out["tool_call_id"] == "t9"
    assert len(out["content"]) < 3500 and out["content"].startswith("L")
    assert estimate_tokens(agent.messages, agent._specs()) < 8000  # now it fits the narrow model


def test_compact_without_a_model_limit_keeps_the_newest_tool_output(workdir):
    agent, _, _ = make_agent(workdir, script=["# Summary\nthe earlier requests"], compact_at_tokens=16000,
                             compact_shared_cache=False)
    _long_chat(agent, turns=3, size=500)
    _huge_last_step(agent)
    assert agent._maybe_compact(force=True) is True
    assert agent.messages[-1]["content"] == "L" * 60000


def test_compact_waits_for_real_growth_after_a_summary(workdir):
    agent, prov, _ = make_agent(workdir, compact_at_tokens=16000)
    agent._post_compact = -1  # just summarised: the next size seen becomes the floor
    agent.context_tokens = lambda: 30000
    assert agent._maybe_compact() is False
    assert agent._post_compact == 30000
    assert agent._maybe_compact() is False  # not grown by the margin yet
    assert not prov.calls


def test_compact_with_nothing_to_cut_does_nothing(workdir):
    agent, prov, _ = make_agent(workdir, compact_at_tokens=16000)
    agent.messages.append({"role": "user", "content": "x" * 80000})
    assert agent._maybe_compact(force=True) is False
    assert not prov.calls


def test_compact_survives_a_failing_archive_and_saves_right_away(workdir):
    agent, _, _ = make_agent(workdir, script=["# Summary\nall good so far"], compact_at_tokens=16000,
                             compact_shared_cache=False)
    _long_chat(agent, turns=12)
    saved = []

    def broken_archive(old):
        raise RuntimeError("disk full")

    agent.on_compact = broken_archive
    agent.on_step = lambda: saved.append(len(agent.messages))
    assert agent._maybe_compact() is True
    assert saved == [len(agent.messages)]  # saved after the rewrite, not before


def test_compact_transcript_carries_tool_calls_and_skips_provider_errors(workdir):
    agent, prov, _ = make_agent(workdir, script=["# Summary\nthe earlier work"], compact_at_tokens=16000,
                                compact_shared_cache=False)
    agent.messages += [{"role": "user", "content": "check the folder"},
                       {"role": "assistant", "content": "looking",
                        "tool_calls": [{"id": "t0", "type": "function",
                                        "function": {"name": "peek", "arguments": '{"path": "docs"}'}}]},
                       {"role": "tool", "tool_call_id": "t0", "name": "peek", "content": "two files"},
                       {"role": "assistant", "content": "provider exploded", "_error": True}]
    _long_chat(agent, turns=12)
    assert agent._maybe_compact() is True
    transcript = prov.calls[0]["messages"][1]["content"]
    assert '-> peek({"path": "docs"})' in transcript
    assert "provider exploded" not in transcript


# ------------------------------------------------------------------------------------------ _unverified
def _turn(agent, answer_tools=True):
    """A turn with one user request; with answer_tools, one tool call and its result."""
    agent._turn_start = len(agent.messages)
    agent.messages.append({"role": "user", "content": "download sonora"})
    if answer_tools:
        agent.messages += [{"role": "assistant", "content": "",
                            "tool_calls": [{"id": "t1", "type": "function",
                                            "function": {"name": "peek", "arguments": '{"path": "Downloads"}'}}]},
                           {"role": "tool", "tool_call_id": "t1", "name": "peek", "content": "Downloads is empty"}]
        agent._turn_tools = {"peek"}
    else:
        agent._turn_tools = set()


def test_unverified_claim_with_no_tool_call_this_turn_is_not_checked(workdir):
    # Nothing ran this turn, so there is nothing to compare against (and no extra model call on a chat answer).
    agent, prov, _ = make_agent(workdir, script=['{"unsupported": ["x"]}'], verify_claims=True)
    _turn(agent, answer_tools=False)
    assert agent._unverified("Sonora-Setup.exe downloaded, ready to install.") == ""
    assert not prov.calls


def test_unverified_claim_contradicting_the_tool_result_is_sent_back(workdir):
    agent, prov, _ = make_agent(workdir, script=['Sure: {"unsupported": ["Sonora-Setup.exe downloaded"]}'],
                                verify_claims=True)
    _turn(agent)
    note = agent._unverified("Sonora-Setup.exe downloaded, ready to install.")
    assert note.startswith(NUDGE_PREFIX)
    assert "have no basis" in note and "Sonora-Setup.exe downloaded" in note
    # The fast model saw the request, the tool call and its result next to the answer.
    prompt = prov.calls[0]["messages"][0]["content"]
    assert "USER REQUEST:\ndownload sonora" in prompt
    assert "[peek] Downloads is empty" in prompt and 'peek({"path": "Downloads"})' in prompt
    assert prov.calls[0]["model"] == "f"  # the verify role defaults to fast


def test_unverified_claim_backed_by_a_matching_tool_call_passes(workdir):
    agent, prov, _ = make_agent(workdir, script=['{"unsupported": []}'], verify_claims=True)
    _turn(agent)
    assert agent._unverified("Not found: Downloads is empty.") == ""
    assert len(prov.calls) == 1


def test_unverified_ordinary_answer_is_not_checked(workdir):
    agent, prov, _ = make_agent(workdir, script=['{"unsupported": ["x"]}'], verify_claims=True)
    _turn(agent)
    assert agent._unverified("The folder has a few files; which one do you want?") == ""
    assert not prov.calls  # no claim word: no model call


def test_unverified_is_skipped_for_voice_plan_subagents_and_when_turned_off(workdir):
    claim = "It is installed."
    for setup in ("voice", "plan", "child", "off"):
        agent, prov, _ = make_agent(workdir, script=['{"unsupported": ["x"]}'], verify_claims=setup != "off")
        _turn(agent)
        if setup == "voice":
            agent.role = "voice"
        elif setup == "plan":
            agent.permissions.mode = "plan"
        elif setup == "child":
            agent.is_child = True
        assert agent._unverified(claim) == "", setup
        assert not prov.calls, setup


def test_unverified_a_malformed_verdict_leaves_the_answer_alone(workdir):
    for verdict in ("I think it's fine", '{"unsupported": [', '{"unsupported": [}', '{"other": 1}', ""):
        agent, _, _ = make_agent(workdir, script=[verdict], verify_claims=True)
        _turn(agent)
        assert agent._unverified("It is installed.") == "", verdict


def test_unverified_a_failing_verifier_leaves_the_answer_alone(workdir):
    agent, _, _ = make_agent(workdir, verify_claims=True)

    def boom(*a, **k):
        raise AllProvidersFailed("fast", ["a:f: down"])

    agent.router.chat = boom
    _turn(agent)
    assert agent._unverified("It is installed.") == ""


def test_unverified_gives_up_when_the_check_runs_out_of_time(workdir):
    agent, _, _ = make_agent(workdir, verify_claims=True, verify_seconds=0.3)
    release = threading.Event()
    seen = {}

    def slow(role, messages, **k):
        seen["stream"] = k["stream"]
        release.wait(5)
        raise RuntimeError("cancelled")

    agent.router.chat = slow
    _turn(agent)
    try:
        assert agent._unverified("It is installed.") == ""
        assert seen["stream"].cancelled()  # the provider request is told to stop, not left running
    finally:
        release.set()


def test_brain_sees_images_follows_the_model_serving_this_chat(workdir):
    # #1211: a local pinned brain without vision made a Claude chat look blind; screenshots then went to the
    # describe-model path. The check now uses the chat's chosen model, else the one that answered last.
    agent, _, _ = make_agent(workdir, providers={
        "a": {"base_url": "http://a", "api_key_env": "", "vision_models": []},
        "c": {"base_url": "http://c", "api_key_env": "", "vision_models": ["claude-*"]},
    })
    r = agent.router
    assert not agent._brain_sees_images()  # global brain a:m has no vision
    r.last_ref[agent.role] = "c:claude-x"
    assert agent._brain_sees_images()  # the model that answered this chat sees
    r.role_overrides[agent.role] = ["a:m"]
    assert not agent._brain_sees_images()  # a model picked for the chat wins over last_ref
    r.role_overrides[agent.role] = ["c:claude-x"]
    assert agent._brain_sees_images()


def test_compact_keeps_the_users_request_not_a_background_report(workdir):
    # A long tool chain started by a background task's report: the report is not what the user asked for.
    agent, _, _ = make_agent(workdir, script=["# Summary\nsorting the photos is under way"], compact_at_tokens=16000,
                             compact_shared_cache=False)
    agent.messages += [{"role": "user", "content": "sort the photos, keep the originals"},
                       {"role": "assistant", "content": "started a helper"},
                       {"role": "user", "content": "[Session finished] helper done", "_kind": "task_result"}]
    for i in range(12):
        agent.messages += [{"role": "assistant", "content": "", "tool_calls": [call("peek", {}, f"c{i}")]},
                           {"role": "tool", "tool_call_id": f"c{i}", "name": "peek", "content": "x" * 8000}]
    assert agent.compact() is True
    head = agent.messages[1]["content"]
    ongoing = head.split("## Ongoing work: the user's latest request (verbatim)", 1)[1]
    assert "sort the photos, keep the originals" in ongoing and "helper done" not in ongoing


def test_the_request_after_compaction_skips_the_limit_resume_but_keeps_a_tasks_instructions(workdir):
    from alice.agent import _last_request
    from alice.limitwait import RESUME_TEXT

    task = {"role": "user", "content": "check every link in the docs", "_kind": "system_note"}
    resume = {"role": "user", "content": RESUME_TEXT, "_kind": "system_note"}
    assert _last_request([task, resume]) == "check every link in the docs"
