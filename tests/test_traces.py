"""Opt-in local traces of every model call (#1779): synthetic providers only, ALICE_HOME is the test's own folder."""

from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace

import pytest

from alice import traces
from alice.agent import Agent, NullUI
from alice.permissions import Permissions
from alice.providers.openai_compat import ChatResult, ProviderError, StreamCancelled, normalize_message
from alice.providers.router import AllProvidersFailed, Router
from alice.tools import ToolContext, all_tools
from tests.conftest import FakeProvider, make_config, tool_call

SID = "20261224-120000-test"


def on(cfg, days: int = 14):
    cfg.data["traces"] = {"enabled": True, "retention_days": days}
    return cfg


def router_with(cfg, providers) -> Router:
    return Router(cfg, provider_factory=lambda pc: providers[pc.name], sleep=lambda s: None, max_wait=0)


def scope(tracer: traces.Tracer, tools=None, system="sys") -> traces.CallScope:
    return tracer.begin_call(tracer.begin_turn("hi"), "brain", system, tools or [], 1)


def kinds(records, t):
    return [r for r in records if r.get("t") == t]


def make_agent(script, workdir, traced=True, **agent_cfg):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["b:v"]}, **agent_cfg)
    if traced:
        on(cfg)
    provs = {"a": FakeProvider("a", script), "b": FakeProvider("b", ["unused"])}
    router = Router(cfg, provider_factory=lambda pc: provs[pc.name], sleep=lambda s: None)
    ctx = ToolContext(cwd=workdir, config=cfg, router=router)
    ctx.state["session_id"] = SID
    agent = Agent(cfg, router, all_tools(), ctx, Permissions("auto"), NullUI("y"), system_prompt="sys")
    return agent, provs


# ------------------------------------------------------------------------------------------- attempts and fallback
def test_fallback_attempts_are_linked_and_attributed():
    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    a = FakeProvider("a", [ProviderError("rate_limit", "429", 429, retry_after=30)])
    b = FakeProvider("b", ["from b"])
    tracer = traces.Tracer(SID)
    sc = scope(tracer)
    assert router_with(cfg, {"a": a, "b": b}).chat("brain", [{"role": "user", "content": "hi"}], trace=sc).text == "from b"

    recs = traces.read(SID)
    rows = traces.attempts(recs)
    assert [(r["seq"], r["requested"], r["status"]) for r in rows] == [
        (1, {"provider": "a", "model": "m1"}, "error"),
        (2, {"provider": "b", "model": "m2"}, "success")]
    assert {r["call"] for r in rows} == {sc.call} and {r["turn"] for r in rows} == {sc.turn}
    assert "429" in rows[0]["error"]
    # The provider named no model: served is unknown, not a copy of the request; the endpoint that answered is b.
    assert rows[1]["served"] == {"endpoint": "b", "provider": "unknown", "model": "unknown"}
    end = kinds(recs, "call_end")[-1]
    assert end["status"] == "success" and end["attempt"] == rows[1]["attempt"]
    assert kinds(recs, "session")[0]["os"]["system"]


def test_reported_model_and_provider_are_kept_apart_from_the_request():
    class Reporting(FakeProvider):
        def chat(self, model, messages, tools=None, **kw):
            return ChatResult(normalize_message({"content": "ok"}), self.name, "served-x", {},
                              reported_model="served-x", reported_provider="upstream-y")

    cfg = make_config({"brain": ["a:asked"]})
    tracer = traces.Tracer(SID)
    router_with(cfg, {"a": Reporting("a", [])}).chat("brain", [{"role": "user", "content": "hi"}], trace=scope(tracer))
    row = traces.attempts(traces.read(SID))[0]
    assert row["requested"]["model"] == "asked"
    assert row["served"] == {"endpoint": "a", "provider": "upstream-y", "model": "served-x"}


def test_skipped_models_and_total_failure_are_recorded():
    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    tracer = traces.Tracer(SID)
    r = router_with(cfg, {"a": FakeProvider("a", [ProviderError("auth", "bad key", 401)]),
                          "b": FakeProvider("b", [ProviderError("server", "boom", 500)])})
    r.dead_providers.add("b")
    with pytest.raises(AllProvidersFailed):
        r.chat("brain", [{"role": "user", "content": "hi"}], trace=scope(tracer))
    recs = traces.read(SID)
    assert [s["ref"] for s in kinds(recs, "skip")] == ["b:m2"]
    assert kinds(recs, "call_end")[-1]["status"] == "error"


def test_same_model_retry_is_its_own_attempt_linked_to_the_first():
    cfg = make_config({"brain": ["a:m"]})
    a = FakeProvider("a", [ProviderError("too_large", "the answer hit max_tokens, no content"), "done"])
    tracer = traces.Tracer(SID)
    router_with(cfg, {"a": a}).chat("brain", [{"role": "user", "content": "hi"}], max_tokens=100, trace=scope(tracer))
    first, second = traces.attempts(traces.read(SID))
    assert first["status"] == "error" and second["status"] == "success"
    assert second["retry_of"] == first["attempt"]


# ----------------------------------------------------------------------------- interrupted, cancelled, crashed
class Sink:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.resets = 0
        self.stop = False

    def on_delta(self, text: str) -> None:
        self.parts.append(text)

    def on_reset(self) -> None:
        self.resets += 1

    def cancelled(self) -> bool:
        return self.stop


class Streaming(FakeProvider):
    def chat_stream(self, model, messages, on_delta, tools=None, **kw):
        item = self.script.pop(0)
        if callable(item):
            return item(on_delta)
        on_delta(item)
        return ChatResult(normalize_message({"content": item}), self.name, model, {"prompt_tokens": 1})


def test_stream_broken_after_output_is_interrupted_not_error():
    def broken(on_delta):
        on_delta("half a sen")
        raise ProviderError("network", "connection reset")

    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    tracer = traces.Tracer(SID)
    sink = Sink()
    res = router_with(cfg, {"a": Streaming("a", [broken]), "b": Streaming("b", ["whole"])}).chat(
        "brain", [{"role": "user", "content": "hi"}], stream=sink, trace=scope(tracer))
    assert res.text == "whole" and sink.resets == 1
    assert [r["status"] for r in traces.attempts(traces.read(SID))] == ["interrupted", "success"]


def test_cancelled_stream_is_cancelled():
    sink = Sink()

    def stopped(on_delta):
        sink.stop = True
        raise StreamCancelled()

    cfg = make_config({"brain": ["a:m"]})
    tracer = traces.Tracer(SID)
    with pytest.raises(StreamCancelled):
        router_with(cfg, {"a": Streaming("a", [stopped])}).chat(
            "brain", [{"role": "user", "content": "hi"}], stream=sink, trace=scope(tracer))
    assert [r["status"] for r in traces.attempts(traces.read(SID))] == ["cancelled"]


def test_attempt_without_end_reads_as_incomplete_after_a_crash():
    tracer = traces.Tracer(SID)
    sc = scope(tracer)
    sc.attempt("a:m")  # dispatched; ALICE died before the answer
    with traces.trace_path(SID).open("a", encoding="utf-8") as f:
        f.write('{"t": "attempt_end", "attem')  # a line cut short by the crash
    rows = traces.attempts(traces.read(SID))
    assert [r["status"] for r in rows] == ["incomplete"]


def test_garbled_answer_is_closed_again_as_error(monkeypatch):
    from alice.providers import router as router_mod

    monkeypatch.setattr(router_mod, "looks_garbled", lambda text: text == "GARBLED")
    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    tracer = traces.Tracer(SID)
    router_with(cfg, {"a": FakeProvider("a", ["GARBLED"]), "b": FakeProvider("b", ["fine"])}).chat(
        "brain", [{"role": "user", "content": "hi"}], trace=scope(tracer))
    rows = traces.attempts(traces.read(SID))
    assert rows[0]["status"] == "error" and rows[0]["note"] == "answer rejected after it arrived"
    assert rows[1]["status"] == "success"


# ------------------------------------------------------------------------------------------ snapshots and schema
def test_schema_change_within_a_turn_is_marked_and_snapshots_stored_once():
    tracer = traces.Tracer(SID)
    turn = tracer.begin_turn("hi")
    one = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
    two = one + [{"type": "function", "function": {"name": "run_command", "parameters": {}}}]
    tracer.begin_call(turn, "brain", "sys", one)
    tracer.begin_call(turn, "brain", "sys", one)
    tracer.begin_call(turn, "brain", "sys", two)
    tracer.begin_call(tracer.begin_turn("next"), "brain", "sys", one)  # a new turn starts fresh
    calls = kinds(traces.read(SID), "call")
    assert [c.get("changed") for c in calls] == [None, None, ["tools"], None]
    assert calls[0]["tools"] == calls[1]["tools"] != calls[2]["tools"]
    assert calls[0]["system"] == calls[2]["system"]
    snaps = sorted(p.name for p in traces.snapshots_dir().glob("*.json"))
    assert len(snaps) == 3  # one system prompt, two tool sets
    body = json.loads((traces.snapshots_dir() / f"{calls[2]['tools'].partition(':')[2]}.json").read_text("utf-8"))
    assert body["format"] == traces.FORMAT and body["kind"] == "tools" and len(body["body"]) == 2


# ------------------------------------------------------------------------------------------------- the agent
def test_agent_links_parallel_and_failed_tool_calls_to_their_results(workdir):
    (workdir / "a.txt").write_text("alpha", encoding="utf-8")
    two = {"content": "", "tool_calls": [
        {"id": "r1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a.txt"}'}},
        {"id": "r2", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "missing.txt"}'}}]}
    agent, _ = make_agent([two, "done"], workdir)
    assert agent.run_turn("read them") == "done"
    recs = traces.read(SID)
    asked = [tc for a in traces.attempts(recs) for tc in a.get("tool_calls", [])]
    assert [tc["id"] for tc in asked] == ["r1", "r2"]
    results = {r["tool_call_id"]: r for r in kinds(recs, "tool_result")}
    assert results["r1"]["status"] == "success" and "alpha" in results["r1"]["text"]
    assert results["r2"]["status"] == "error"
    assert len(kinds(recs, "turn")) == 1 and len(kinds(recs, "call")) == 2
    assert all(c["turn"] == kinds(recs, "turn")[0]["turn"] for c in kinds(recs, "call"))


def test_agent_records_the_shell_that_ran(workdir):
    from alice.tools.shell import shell_argv

    agent, _ = make_agent([tool_call("run_command", {"command": "echo hi"}, "s1"), "ok"], workdir)
    agent.run_turn("run it")
    res = kinds(traces.read(SID), "tool_result")[0]
    assert res["tool_call_id"] == "s1"
    assert res["shell"] == traces.shell_label(shell_argv("echo hi")[0])
    assert traces.SHELL_KEY not in agent.ctx.state


@pytest.mark.parametrize("exe, label", [
    ("/usr/bin/bash", "bash"), ("/bin/sh", "sh"), (r"C:\Program Files\PowerShell\7\pwsh.exe", "pwsh"),
    (r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "powershell"),
    (r"C:\Program Files\Git\bin\bash.exe", "git-bash"), (r"C:\Program Files\Git\usr\bin\sh.exe", "git-bash"),
    (r"C:\Windows\System32\bash.exe", "bash"), ("/opt/homebrew/bin/zsh", "zsh"),
    ("/usr/bin/python3.12", "python"), ("", "unknown")])
def test_shell_label_names_what_ran(exe, label):
    assert traces.shell_label(exe) == label


def test_compaction_is_marked(workdir):
    agent, provs = make_agent(["summary of what happened so far, the user asked about files"] * 3, workdir)
    agent.messages = [{"role": "system", "content": "sys"}]
    for i in range(6):
        agent.messages += [{"role": "user", "content": f"question {i} " + "x" * 400},
                           {"role": "assistant", "content": "", "tool_calls": [
                               {"id": f"t{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
                           {"role": "tool", "tool_call_id": f"t{i}", "name": "read_file", "content": "y" * 20000},
                           {"role": "assistant", "content": f"answer {i}"}]
    agent._trace_turn = ""
    assert agent.compact()
    marks = kinds(traces.read(SID), "marker")
    by_kind = {m["kind"]: m for m in marks}
    assert by_kind["compaction"]["model_input"] is True and by_kind["compaction"]["summarized"] > 0


def test_shortened_old_tool_outputs_are_marked(workdir):
    from alice.agent import KEEP_OUTPUTS

    agent, _ = make_agent(["unused"], workdir)
    agent.messages = [{"role": "system", "content": "sys"}]
    for i in range(KEEP_OUTPUTS + 2):
        agent.messages += [{"role": "assistant", "content": "", "tool_calls": [
                               {"id": f"t{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
                           {"role": "tool", "tool_call_id": f"t{i}", "name": "read_file", "content": "y" * 20000}]
    agent._shrink_old_outputs(force=True)
    mark = kinds(traces.read(SID), "marker")[0]
    assert mark["kind"] == "truncation" and mark["model_input"] is True
    assert mark["tool_call_ids"] == ["t0", "t1"]


def test_display_only_archive_shortening_is_not_a_model_input_change(workdir):
    agent, _ = make_agent(["a summary of the conversation"] * 3, workdir)
    agent.on_compact = lambda old: None
    agent.messages = [{"role": "system", "content": "sys"}]
    for i in range(6):
        agent.messages += [{"role": "user", "content": f"q{i} " + "x" * 3000}, {"role": "assistant", "content": f"a{i}"}]
    assert agent.compact()
    marks = {m["kind"]: m for m in kinds(traces.read(SID), "marker")}
    assert marks["archive_shortened"]["model_input"] is False
    assert marks["compaction"]["model_input"] is True


# --------------------------------------------------------------------------------------------- privacy
def test_secrets_and_personal_data_are_redacted_everywhere(workdir, monkeypatch):
    monkeypatch.setenv("ALICE_TEST_API_KEY", "verysecretvalue123")
    leak = ("key sk-test-0000000000 mail me@example.com call +90 532 123 45 67 Authorization: Bearer abcdefgh12345 "
            "password=hunter22 env verysecretvalue123 at " + os.path.expanduser("~") + "/notes")
    agent, _ = make_agent([tool_call("read_file", {"path": "x.txt", "note": leak}, "k1"), leak], workdir)
    (workdir / "x.txt").write_text(leak, encoding="utf-8")
    agent.messages[0]["content"] = "system " + leak
    agent.run_turn(leak)
    stored = traces.trace_path(SID).read_text("utf-8")
    stored += "".join(p.read_text("utf-8") for p in traces.snapshots_dir().glob("*.json"))
    for secret in ("sk-test-0000000000", "me@example.com", "532 123 45 67", "abcdefgh12345", "hunter22",
                   "verysecretvalue123"):
        assert secret not in stored, secret
    assert "[email]" in stored and "[phone]" in stored
    if len(os.path.expanduser("~")) > 1:
        assert os.path.expanduser("~") + "/notes" not in stored


def test_secret_named_keys_and_hidden_reasoning_are_never_written():
    r = traces.Redactor()
    out = r.value({"api_key": "plain-looking", "content": "ok", "reasoning_content": "private chain",
                   "nested": [{"thinking": "deep", "signature": "sig", "text": "fine"}]})
    assert out == {"api_key": "***", "content": "ok", "nested": [{"text": "fine"}]}

    class Thinking(FakeProvider):
        def chat(self, model, messages, tools=None, **kw):
            msg = normalize_message({"content": "answer"})
            msg["reasoning_content"] = "hidden chain of thought"
            msg["_thinking"] = [{"type": "thinking", "thinking": "hidden", "signature": "sig-0000"}]
            return ChatResult(msg, self.name, model, {}, reasoned=True)

    tracer = traces.Tracer(SID)
    router_with(make_config({"brain": ["a:m"]}), {"a": Thinking("a", [])}).chat(
        "brain", [{"role": "user", "content": "hi"}], trace=scope(tracer))
    stored = traces.trace_path(SID).read_text("utf-8")
    assert "hidden" not in stored and "sig-0000" not in stored
    row = traces.attempts(traces.read(SID))[0]
    assert row["reasoned"] is True and row["text"] == "answer"


def test_a_field_that_fails_to_redact_is_omitted(monkeypatch):
    tracer = traces.Tracer(SID)

    def broken(self, value, key=""):
        raise RuntimeError("no")

    monkeypatch.setattr(traces.Redactor, "value", broken)
    tracer.begin_turn("secret sk-test-0000000000")
    rec = kinds(traces.read(SID), "turn")[0]
    assert rec["text"] == traces.OMITTED


def test_nothing_is_written_when_tracing_is_off(workdir):
    agent, _ = make_agent([tool_call("run_command", {"command": "echo hi"}), "ok"], workdir, traced=False)
    agent.run_turn("hi")
    assert not traces.traces_dir().exists()
    assert traces.open_tracer(make_config({"brain": ["a:m"]}), SID) is None  # the default config: off
    assert traces.settings(make_config({"brain": ["a:m"]})) == (False, traces.DEFAULT_RETENTION_DAYS)


def test_router_without_trace_works_as_before():
    cfg = make_config({"brain": ["a:m"]})
    assert router_with(cfg, {"a": FakeProvider("a", ["ok"])}).chat("brain", [{"role": "user", "content": "x"}]).text == "ok"
    assert not traces.traces_dir().exists()


def test_tracing_never_breaks_a_call(monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")

    tracer = traces.Tracer(SID)
    monkeypatch.setattr(traces.Tracer, "_snapshot", boom)  # a hook that fails at the worst moment
    cfg = make_config({"brain": ["a:m"]})
    sc = traces.CallScope(tracer, "t-x", "c-x", "brain")
    monkeypatch.setattr(traces.CallScope, "attempt", boom)
    assert router_with(cfg, {"a": FakeProvider("a", ["ok"])}).chat(
        "brain", [{"role": "user", "content": "x"}], trace=sc).text == "ok"


# ------------------------------------------------------------------------------------- retention and deletion
def _two_sessions():
    t1, t2 = traces.Tracer("s-old"), traces.Tracer("s-new")
    t1.begin_call(t1.begin_turn(""), "brain", "shared prompt", [{"only": "old"}])
    t2.begin_call(t2.begin_turn(""), "brain", "shared prompt", [{"only": "new"}])
    return t1, t2


def test_expiry_deletes_old_traces_and_snapshots_only_they_used():
    t1, _t2 = _two_sessions()
    old = time.time() - 30 * 86400
    os.utime(t1.path, (old, old))
    assert len(list(traces.snapshots_dir().glob("*.json"))) == 3
    assert traces.expire(14) == 1
    assert not t1.path.exists() and traces.trace_path("s-new").exists()
    assert len(list(traces.snapshots_dir().glob("*.json"))) == 2  # the shared prompt stays with s-new
    assert traces.expire(0) == 0  # 0 = keep forever


def test_open_tracer_expires_once_per_process(monkeypatch):
    t1, _ = _two_sessions()
    old = time.time() - 30 * 86400
    os.utime(t1.path, (old, old))
    monkeypatch.setattr(traces, "_expired_once", False)
    assert traces.open_tracer(on(make_config({"brain": ["a:m"]}), days=7), "s-third") is not None
    assert not t1.path.exists()


def test_deletion_covers_linked_snapshots():
    _two_sessions()
    deleted = traces.delete("s-new")
    assert deleted
    assert traces.read("s-new") == []
    left = [json.loads(p.read_text("utf-8"))["body"] for p in traces.snapshots_dir().glob("*.json")]
    assert {"only": "new"} not in [b[0] if isinstance(b, list) and b else b for b in left]
    assert traces.delete_all() == 1
    assert list(traces.snapshots_dir().glob("*.json")) == []
    outside = traces.delete("../etc")
    assert not outside and traces.trace_path("../x") is None


def test_a_cleared_chat_writes_its_snapshots_again():
    tracer = traces.Tracer(SID)
    ref = tracer._snapshot("system", "sys")
    assert traces.delete_all() == 0  # no trace yet: only the snapshot, which no trace uses
    assert tracer._snapshot("system", "sys") == ref
    assert (traces.snapshots_dir() / f"{ref.partition(':')[2]}.json").exists()


def test_deleting_a_chat_in_the_app_deletes_its_trace():
    from alice import session as sess

    sess.save(SID, [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], os.getcwd())
    traces.Tracer(SID).begin_turn("hi")
    from alice.app.server import AppState

    AppState.delete_session(type("Fake", (), {"deleted_sids": set(), "find_chat": lambda self, sid: None,
                                             "bus": type("B", (), {"publish": lambda self, ev: None})(),
                                             "wakes": SimpleNamespace(wakes=SimpleNamespace(drop_chat=lambda sid: None)),
                                             "resumer": type("R", (), {"cancel": lambda self, sid: None})()})(), SID)
    assert not traces.trace_path(SID).exists()


def test_old_sessions_load_and_resume_without_traces(workdir):
    from alice import session as sess

    sess.save(SID, [{"role": "system", "content": "s"}, {"role": "user", "content": "before"},
                    {"role": "assistant", "content": "old answer"}], workdir)
    loaded = sess.load(SID)
    assert loaded is not None and traces.read(SID) == []
    agent, _ = make_agent(["new answer"], workdir)
    agent.messages = [{"role": "system", "content": "sys"}, *loaded[1]]
    assert agent.run_turn("go on") == "new answer"
    recs = traces.read(SID)
    # Only the new call is recorded: nothing is inferred for the history that came before tracing.
    assert len(kinds(recs, "turn")) == 1 and len(traces.attempts(recs)) == 1
