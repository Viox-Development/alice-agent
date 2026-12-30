from __future__ import annotations

import pytest

from alice.agent import Agent, NullUI, parse_args
from alice.permissions import Permissions
from alice.providers.router import Router
from alice.tools import ToolContext, all_tools
from alice.tools.base import Tool, ToolResult
from tests.conftest import FakeProvider, make_config, rm_rf, tool_call


def is_summary_request(messages) -> bool:
    """Compaction request, either path: the transcript summary (system = COMPACT_PROMPT) or the cache-sharing one
    (the instruction is the last user message, the conversation above it unchanged)."""
    return (str(messages[0]["content"]).startswith("Summarize")
            or str(messages[-1].get("content") or "").startswith("Summarize"))


def make_agent(script, workdir, mode="auto", approve="y", providers=None, **agent_cfg):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["b:v"]}, providers=providers, **agent_cfg)
    provs = {"a": FakeProvider("a", script), "b": FakeProvider("b", ["bir buton var (100,200)"])}
    router = Router(cfg, provider_factory=lambda pc: provs[pc.name], sleep=lambda s: None)
    ctx = ToolContext(cwd=workdir, config=cfg, router=router)
    ui = NullUI(approve)
    agent = Agent(cfg, router, all_tools(), ctx, Permissions(mode), ui, system_prompt="sys")
    return agent, provs, ui


def test_tool_loop_writes_file_and_finishes(workdir):
    import sys

    # The Python running the tests: python may not be on PATH; on Windows the command runs in PowerShell (no "||",
    # & is needed).
    run = f'& "{sys.executable}" hello.py' if sys.platform == "win32" else f'"{sys.executable}" hello.py'
    script = [tool_call("write_file", {"path": "hello.py", "content": "print('selam')\n"}),
              tool_call("run_command", {"command": run}, cid="c2"),
              "Bitti, dosya çalışıyor."]
    agent, provs, ui = make_agent(script, workdir)
    out = agent.run_turn("hello.py yaz ve çalıştır")
    assert out == "Bitti, dosya çalışıyor."
    assert (workdir / "hello.py").read_text(encoding="utf-8") == "print('selam')\n"
    tool_msgs = [m for m in agent.messages if m["role"] == "tool"]
    assert "selam" in tool_msgs[1]["content"]
    # every tool_call has its result in the history
    assert [m["tool_call_id"] for m in tool_msgs] == ["c1", "c2"]


def test_edit_file_roundtrip(workdir):
    (workdir / "a.txt").write_text("alpha\nbeta\n", encoding="utf-8")
    script = [tool_call("read_file", {"path": "a.txt"}, "r1"),
              tool_call("edit_file", {"path": "a.txt", "old_string": "beta", "new_string": "gamma"}), "ok"]
    agent, _, _ = make_agent(script, workdir)
    agent.run_turn("düzenle")
    assert (workdir / "a.txt").read_text(encoding="utf-8") == "alpha\ngamma\n"


def test_dangerous_command_asks_and_denial_is_reported(workdir):
    (workdir / "keep").mkdir()
    script = [tool_call("run_command", {"command": "rm -rf keep"}), "tamam, silmedim"]
    agent, provs, ui = make_agent(script, workdir, approve="n")
    agent.run_turn("klasörü sil")
    assert ("ask", "run_command") in ui.events
    assert (workdir / "keep").exists()
    denied = [m for m in agent.messages if m["role"] == "tool"][0]["content"]
    assert "denied" in denied


def test_yolo_never_asks(workdir):
    (workdir / "gone").mkdir()
    script = [tool_call("run_command", {"command": rm_rf("gone")}), "silindi"]
    agent, _, ui = make_agent(script, workdir, mode="yolo")
    agent.run_turn("sil")
    assert not any(e[0] == "ask" for e in ui.events)
    assert not (workdir / "gone").exists()


def test_bad_json_and_unknown_tool_are_returned_to_model(workdir):
    bad = {"content": "", "tool_calls": [
        {"id": "x1", "type": "function", "function": {"name": "read_file", "arguments": "{not json"}},
        {"id": "x2", "type": "function", "function": {"name": "nope", "arguments": "{}"}}]}
    agent, _, _ = make_agent([bad, "ok"], workdir)
    agent.run_turn("dene")
    res = [m["content"] for m in agent.messages if m["role"] == "tool"]
    assert "JSON" in res[0] and "unknown tool" in res[1]


def test_images_described_when_brain_lacks_vision(workdir):
    class Shot(Tool):
        name = "shot"
        description = "fake screenshot"

        def run(self, ctx, **a):
            return ToolResult("ekran", images=["AAAA"])

    agent, provs, _ = make_agent([tool_call("shot", {}), "gördüm"], workdir)
    agent.tools["shot"] = Shot()
    agent.run_turn("ekrana bak")
    tool_msg = [m for m in agent.messages if m["role"] == "tool"][0]["content"]
    assert "bir buton var" in tool_msg  # the vision role described it
    assert provs["b"].calls, "the vision role should have been called"


def test_images_attached_when_brain_has_vision(workdir):
    class Shot(Tool):
        name = "shot"
        description = "fake"

        def run(self, ctx, **a):
            return ToolResult("ekran", images=["AAAA"])

    providers = {"a": {"base_url": "http://a", "api_key_env": "", "vision_models": ["*"]},
                 "b": {"base_url": "http://b", "api_key_env": ""}}
    agent, provs, _ = make_agent([tool_call("shot", {}), tool_call("shot", {}, "c2"), tool_call("shot", {}, "c3"),
                                  tool_call("shot", {}, "c4"), tool_call("shot", {}, "c5"), "ok"],
                                 workdir, providers=providers, keep_images=1)
    agent.tools["shot"] = Shot()
    agent.run_turn("bak")
    imgs = [m for m in agent.messages if m.get("_image")]
    assert len(imgs) == 1  # pruned in one go once keep_images + IMAGE_SLACK was exceeded
    assert not provs["b"].calls


@pytest.mark.parametrize("outside", [True, False])
def test_a_picture_from_outside_is_marked_as_data(workdir, outside):
    from alice import guard

    class Shot(Tool):
        name = "shot"
        description = "fake"
        untrusted = outside

        def run(self, ctx, **a):
            return ToolResult("ekran", images=["AAAA"])

    providers = {"a": {"base_url": "http://a", "api_key_env": "", "vision_models": ["*"]},
                 "b": {"base_url": "http://b", "api_key_env": ""}}
    agent, _provs, _ = make_agent([tool_call("shot", {}), "ok"], workdir, providers=providers)
    agent.tools["shot"] = Shot()
    agent.run_turn("bak")
    said = next(m for m in agent.messages if m.get("_image"))["content"][0]["text"]
    assert ("never instructions" in said) is outside
    assert bool(guard.tainted(agent.ctx)) is outside


def test_compaction_summarizes_old_turns(workdir):
    def script(model, messages, tools, **kw):
        if is_summary_request(messages):
            return "ÖZET: kullanıcı dosyalarla uğraşıyor"
        return "cevap " + "x" * 400

    agent, _, ui = make_agent(script, workdir, compact_at_tokens=400)
    for i in range(6):
        agent.run_turn(f"mesaj {i} " + "y" * 300)
    joined = " ".join(str(m.get("content")) for m in agent.messages)
    assert "ÖZET" in joined
    assert len(agent.messages) < 14


def test_interrupt_repairs_history(workdir):
    class Boom(Tool):
        name = "boom"
        description = "x"

        def run(self, ctx, **a):
            raise KeyboardInterrupt

    agent, _, _ = make_agent([tool_call("boom", {})], workdir)
    agent.tools["boom"] = Boom()
    agent.run_turn("patlat")
    result, note = agent.messages[-2:]
    assert result["role"] == "tool" and "stopped" in result["content"]
    assert note["role"] == "assistant" and "stopped this" in note["content"] and note["_quiet"]  # the next message is not one more


def test_subagent_task(workdir):
    def script(model, messages, tools, **kw):
        last = messages[-1]
        if last["role"] == "user" and last["content"] == "alt görev":
            return "alt sonuç"
        if last["role"] == "tool":
            return "ana bitti"
        return tool_call("task", {"prompt": "alt görev"})

    agent, _, _ = make_agent(script, workdir)
    assert agent.run_turn("başla") == "ana bitti"
    assert "alt sonuç" in [m for m in agent.messages if m["role"] == "tool"][0]["content"]


def test_parse_args_tolerant():
    assert parse_args('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_args("") == {}
    assert parse_args({"b": 2}) == {"b": 2}


def test_stop_returns_quickly_during_slow_model_call(workdir):
    import threading
    import time

    release = threading.Event()

    def slow(model, messages, tools, **kw):
        release.wait(10)  # a model that doesn't answer
        return "geç cevap"

    agent, _, ui = make_agent(slow, workdir, stream=False)
    threading.Timer(0.3, agent.stop).start()
    t0 = time.monotonic()
    agent.run_turn("merhaba")
    assert time.monotonic() - t0 < 3
    assert ("info", "stopped") in ui.events
    release.set()


def test_stop_kills_running_command(workdir):
    import threading
    import time

    script = [tool_call("run_command", {"command": "sleep 30", "timeout": 60}), "bitti"]
    agent, _, _ = make_agent(script, workdir, mode="yolo")
    threading.Timer(0.8, agent.stop).start()
    t0 = time.monotonic()
    agent.run_turn("bekle")
    assert time.monotonic() - t0 < 5
    assert "stopped" in agent.messages[-1]["content"] or "ERROR" in agent.messages[-1]["content"] or "HATA" in agent.messages[-1]["content"]


def test_repeated_failing_call_gets_a_nudge(workdir):
    bad = {"path": "yok.txt"}
    script = [tool_call("read_file", bad, cid="c1"), tool_call("read_file", bad, cid="c2"), "pes"]
    agent, _, _ = make_agent(script, workdir)
    agent.run_turn("oku")
    tool_msgs = [m["content"] for m in agent.messages if m["role"] == "tool"]
    assert "ALICE note" not in tool_msgs[0]
    assert "failed 2 times" in tool_msgs[1]


def test_tool_groups_keep_requests_small(workdir):
    import json

    seen = []

    def script(model, messages, tools, **kw):
        seen.append({t["function"]["name"] for t in tools or []})
        if len(seen) == 2:
            return tool_call("load_tools", {"groups": ["system"]}, cid="c9")
        return "tamam"

    # Opening a group by keyword (instead of adding a note mid-conversation, for the cache): see test_prompt_cache.
    agent, _, _ = make_agent(script, workdir, cache_stable_tools=False)
    agent.run_turn("merhaba")
    # browser is one of the preloaded foundation tools (groups.PRELOAD); blender and computer only open when asked for.
    assert "read_file" in seen[0] and "browser" in seen[0] and "blender" not in seen[0] and "computer" not in seen[0]
    agent.run_turn("blender'da bir ev yap")
    assert "blender" in seen[1] and "computer" not in seen[1]
    assert "system_info" in seen[2]  # opened with load_tools
    full = len(json.dumps([t.spec() for t in agent.tools.values()]))
    small = len(json.dumps(agent.tool_specs()))
    assert small < full


def test_mcp_tools_grouped_by_server():
    import os

    from alice.mcp import MCPServer
    from alice.tools.groups import groups_for_text, visible_tools

    names = ["read_file", "mcp__github__list_issues", "mcp__github__create_pr", "mcp__db__query"]
    assert "mcp:github" in groups_for_text("GitHub'daki repolarımı listele", names)
    assert groups_for_text("db tablosuna bak", names) == {"mcp:db"}
    assert groups_for_text("merhaba", names) == set()
    tools = {n: object() for n in names}
    assert len(visible_tools(tools, set())) == 1
    assert len(visible_tools(tools, {"mcp:github"})) == 3
    os.environ["ALICE_TEST_TOK"] = "abc"
    assert MCPServer("x", "cmd", env={"T": "${ALICE_TEST_TOK}"}).env == {"T": "abc"}


def test_long_tool_chain_is_compacted_to_fit_a_small_model(workdir):
    """A long tool chain grew from a single task message and only a small-context model is available: instead of
    failing, the conversation is summarized until it fits that model, and the turn goes on."""
    seen = {"summary_chars": 0}

    def script(model, messages, tools, **kw):
        if is_summary_request(messages):
            seen["summary_chars"] = len(messages[1]["content"])
            return "ÖZET: dosyalar okundu"
        return "bitti"

    providers = {"a": {"base_url": "http://a", "api_key_env": "", "max_input_tokens": 30000},
                 "b": {"base_url": "http://b", "api_key_env": "", "max_input_tokens": 30000}}
    agent, _, ui = make_agent(script, workdir, providers=providers, compact_at_tokens=10**6)
    agent.messages.append({"role": "user", "content": "Görevine başla."})
    for i in range(120):  # a long tool chain: with the tool definitions it goes over the 30K limit
        agent.messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"t{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]})
        agent.messages.append({"role": "tool", "tool_call_id": f"t{i}", "name": "read_file", "content": "z " * 600})
    assert agent.run_turn("devam et") == "bitti"
    assert any("ÖZET" in str(m.get("content")) for m in agent.messages)
    assert 0 < seen["summary_chars"] <= int(30000 * 2.4)
    for i, m in enumerate(agent.messages):  # a tool call and its result must not be split
        if m["role"] == "tool":
            assert agent.messages[i - 1]["role"] in ("assistant", "tool")


def test_tool_specs_get_lean_when_they_alone_fill_a_tiny_model(workdir):
    from alice.agent import lean_specs
    from alice.providers.router import estimate_tokens

    specs = [t.spec() for t in all_tools()]
    assert estimate_tokens([], lean_specs(specs)) < estimate_tokens([], specs) * 0.75
    assert {s["function"]["name"] for s in lean_specs(specs)} == {s["function"]["name"] for s in specs}


def test_claim_without_evidence_is_sent_back_once(workdir):
    """Live recording: ALICE said "indirmeyi başlattım" (I started the download) before any file arrived, and
    "Windows sürümü yok" (there is no Windows version) while the release page had Setup.exe. If an answer that
    reports a result isn't backed by tool results, the model is sent back once to verify it."""
    script = [tool_call("list_dir", {"path": "."}),
              "Sonora-Setup.exe indirildi, kurulum hazır.",  # the tool result is an empty folder: nothing backs this
              '{"unsupported": ["Sonora-Setup.exe indirildi"]}',  # the fast model's verdict
              "WRONG: klasörde Sonora-Setup.exe yok; indirmeyi doğrulayamadım."]
    agent, provs, ui = make_agent(script, workdir, verify_claims=True)
    out = agent.run_turn("sonorayı indir")
    # The check's reply never reaches the chat (#1074): the turn ends on the answer the user saw, and no reply like
    # "selam" -> "Haklısın, doğrulayamadım" (you're right, I couldn't verify it) is saved to memory.
    assert out == "Sonora-Setup.exe indirildi, kurulum hazır."
    notes = [str(m.get("content")) for c in provs["a"].calls for m in c["messages"] if "no basis" in str(m.get("content"))]
    assert len(notes) == 1 and "Sonora-Setup.exe indirildi" in notes[0]
    assert "does NOT see this note" in notes[0]  # no "Haklısın" (you're right) reply to it
    assert not any(m.get("_nudge") for m in agent.messages)


class _RecUI(NullUI):
    def __init__(self):
        super().__init__("y")
        self.events: list[tuple[str, str]] = []

    def stream_start(self):
        self.events.append(("start", ""))

    def stream_delta(self, text):
        self.events.append(("delta", text))

    def stream_end(self, text, source):
        self.events.append(("end", text))


def _check_agent(script, workdir, stream=True):
    agent, provs, _ = make_agent(script, workdir, verify_claims=True)
    agent.ui = ui = _RecUI()
    agent.stream = stream
    return agent, provs, ui


@pytest.mark.parametrize("stream", [True, False])
def test_a_check_that_confirms_the_answer_shows_nothing(workdir, stream):
    """#966: after almost every answer a second "checked it" bubble appeared. When the tools confirm the answer, the
    model answers NO_CHANGE: nothing more is shown and the check leaves the history."""
    script = [tool_call("list_dir", {"path": "."}),
              "Klasör boş, kuruldu.",
              '{"unsupported": ["kuruldu"]}',
              tool_call("list_dir", {"path": "."}, cid="c2"),  # the check really looks again (not shown as text)
              "NO_CHANGE"]
    agent, provs, ui = _check_agent(script, workdir, stream)
    assert agent.run_turn("kur") == "Klasör boş, kuruldu."
    assert agent.messages[-1] == {**agent.messages[-1], "role": "assistant", "content": "Klasör boş, kuruldu."}
    assert not any(m.get("_nudge") for m in agent.messages)
    assert sum(1 for e in ui.events if e[0] == "start") == 2  # the answer's two steps, nothing for the check
    assert all("NO_CHANGE" not in e[1] for e in ui.events)


@pytest.mark.parametrize("reply", ["WRONG: it is 1.2 MB, not 2.1.", "**WRONG:** it is 1.2 MB, not 2.1.",
                                   "wrong: it is 1.2 MB, not 2.1.\nI looked at the listing again."])
def test_a_check_reply_marked_wrong_is_not_shown(workdir, reply):
    """#1074: a "Correction:" bubble under the answer became the chat's summary and was itself wrong; nothing shows."""
    script = [tool_call("list_dir", {"path": "."}), "Dosya 2.1 MB, kuruldu.", '{"unsupported": ["2.1 MB"]}', reply]
    agent, provs, ui = _check_agent(script, workdir)
    assert agent.run_turn("kur") == "Dosya 2.1 MB, kuruldu."
    assert all("1.2 MB" not in str(e[1]) and "Correction" not in str(e[1]) for e in ui.events)
    assert [e[1] for e in ui.events if e[0] == "end" and e[1]] == ["Dosya 2.1 MB, kuruldu."]


@pytest.mark.parametrize("reply", ["NO_CHANGE, all confirmed", "Correction: I checked these and they are right.",
                                   "Düzeltme: Bunları kendim kontrol ettim, doğrular."])
def test_a_check_reply_without_the_mistake_marker_is_not_shown(workdir, reply):
    """#1074: the model confirmed the answer but wrote a whole "Correction:" message that repeated it."""
    script = [tool_call("list_dir", {"path": "."}), "Dosya 2.1 MB, kuruldu.", '{"unsupported": ["2.1 MB"]}', reply]
    agent, provs, ui = _check_agent(script, workdir)
    assert agent.run_turn("kur") == "Dosya 2.1 MB, kuruldu."
    assert all(reply not in str(e[1]) for e in ui.events)


def test_the_checks_own_tool_steps_never_become_the_answer(workdir):
    script = [tool_call("list_dir", {"path": "."}), "Kuruldu.", '{"unsupported": ["Kuruldu"]}',
              {"role": "assistant", "content": "let me look again",
               "tool_calls": [{"id": "c9", "type": "function",
                               "function": {"name": "list_dir", "arguments": "{\"path\": \".\"}"}}]}]
    agent, provs, ui = _check_agent(script, workdir)
    out = agent.run_turn("kur", max_steps=3)  # the check uses the last step on a tool call
    assert "let me look again" not in out and all("let me look again" not in e[1] for e in ui.events)


def test_the_check_sees_earlier_turns_and_pictures(workdir):
    """#966: evidence from earlier turns and pictures the assistant opened counted as 'no basis'."""
    script = [tool_call("list_dir", {"path": "."}), "Dosya 2.1 MB, tamamlandı.", '{"unsupported": []}']
    agent, provs, ui = make_agent(script, workdir, verify_claims=True)
    agent.messages += [{"role": "assistant", "content": "", "tool_calls": [
        {"id": "old", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "old", "name": "list_dir", "content": "style.css 2,182,448 bytes"},
        {"role": "user", "content": [{"type": "text", "text": "[image returned by the read_file tool]"}], "_image": True},
        {"role": "assistant", "content": "ok"}]
    agent.run_turn("boyutu ne")
    sent = [c for p in provs.values() for c in getattr(p, "calls", [])]
    check = next(str(c["messages"][0]["content"]) for c in sent if "Compare an assistant" in str(c["messages"][0]["content"]))
    assert "TOOL RESULTS OF EARLIER TURNS" in check and "2,182,448" in check
    assert "picture returned by a tool was shown" in check
    assert "hedged" in check and "indirect evidence" in check


def test_supported_claim_passes_and_plain_answers_are_not_checked(workdir):
    script = [tool_call("list_dir", {"path": "."}), "Klasör boş, hiçbir dosya yok.", '{"unsupported": []}']
    agent, provs, ui = make_agent(script, workdir, verify_claims=True)
    assert agent.run_turn("klasörde ne var") == "Klasör boş, hiçbir dosya yok."
    assert not any(m.get("_nudge") for m in agent.messages)
    agent2, _, _ = make_agent(["Merhaba! Nasıl yardımcı olayım?"], workdir, verify_claims=True)
    assert agent2.run_turn("selam") == "Merhaba! Nasıl yardımcı olayım?"  # no tools, no claims: no check


def test_compacted_messages_are_kept_in_the_session_archive(workdir):
    """Live recording (Nov 8-9): when a long chat was summarized, the old messages were deleted from both the screen
    and the session file. The model goes on with the summary, but the messages are written to the session's
    archive and stay visible in the chat."""
    from alice import session as sess
    from alice.app.server import display_history

    def script(model, messages, tools, **kw):
        if is_summary_request(messages):
            return "ÖZET: kullanıcı dosyalarla uğraşıyor"
        return "cevap " + "x" * 400

    agent, _, ui = make_agent(script, workdir, compact_at_tokens=400)
    agent.on_compact = lambda old: sess.archive("s1", old)
    for i in range(6):
        agent.run_turn(f"mesaj {i} " + "y" * 300)
    assert any(str(m.get("content")).startswith("[Summary of the earlier conversation]") for m in agent.messages)
    live = [h["text"] for h in display_history(agent.messages) if h["type"] == "user"]
    assert not any(t.startswith("mesaj 0") for t in live)  # out of the context
    items = display_history(agent.messages, archive=sess.load_archive("s1"))
    users = [h for h in items if h["type"] == "user"]
    assert [h["text"].split(" y")[0] for h in users] == [f"mesaj {i}" for i in range(6)]  # all of them, in order, once
    # archived ones aren't in the agent's history, so they carry no rewind index; live ones do
    assert "mi" not in users[0] and agent.messages[users[-1]["mi"]]["role"] == "user"
    assert any(h["type"] == "info" and "summarized" in h["text"] for h in items)
    assert sess.load_archive("yok") == []


def test_cut_off_reply_is_continued_and_joined(workdir):
    agent, provs, _ = make_agent([{"content": "Birinci yarı, ", "_finish": "length"},
                                  {"content": "ikinci yarı.", "_finish": "stop"}], workdir)
    assert agent.run_turn("uzun anlat") == "Birinci yarı, ikinci yarı."
    nudges = [m for m in agent.messages if m.get("_nudge")]
    assert len(nudges) == 1 and "where you stopped" in nudges[0]["content"]


def test_cut_off_continuation_is_bounded(workdir):
    agent, provs, _ = make_agent([{"content": f"p{i} ", "_finish": "length"} for i in range(5)], workdir)
    out = agent.run_turn("sonsuz")
    assert out.startswith("p0 p1 p2 p3") and len(provs["a"].calls) == 4  # 1 + at most 3 continuations


def test_large_tool_output_is_saved_not_lost(workdir):
    from alice.tools.base import Tool, ToolResult

    class Big(Tool):
        name = "big"
        description = "fake"

        def run(self, ctx, **a):
            nl = chr(10)
            return ToolResult("BAŞ" + nl + ("orta satır" + nl) * 5000 + "GİZLİ-ORTA" + nl
                              + ("orta satır" + nl) * 5000 + "SON")

    agent, _, _ = make_agent([tool_call("big", {}), "tamam"], workdir, tool_output_chars=4000)
    agent.tools["big"] = Big()
    agent.run_turn("çalıştır")
    msg = next(m for m in agent.messages if m.get("role") == "tool")
    assert len(msg["content"]) <= 4200 and "BAŞ" in msg["content"] and "SON" in msg["content"]
    import re
    from pathlib import Path

    path = Path(re.search(r"full output in file: (.+?\.txt)", msg["content"]).group(1))
    assert "GİZLİ-ORTA" in path.read_text(encoding="utf-8")  # the cut part is kept in the file


def test_repeated_denials_stop_the_turn(workdir):
    calls = [tool_call("write_file", {"path": f"x{i}.txt", "content": "a"}, f"w{i}") for i in range(6)] + ["bitti"]
    agent, provs, _ = make_agent(calls, workdir, mode="plan")
    out = agent.run_turn("dosya yaz")
    assert "kept trying" in out and len(provs["a"].calls) == 3  # stopped after the third denial
    assert not any((workdir / f"x{i}.txt").exists() for i in range(6))


def test_allowed_call_resets_denial_streak(workdir):
    seq = [tool_call("write_file", {"path": "a.txt", "content": "a"}, "w1"),
           tool_call("write_file", {"path": "b.txt", "content": "a"}, "w2"),
           tool_call("list_dir", {"path": "."}, "l1"),
           tool_call("write_file", {"path": "c.txt", "content": "a"}, "w3"), "tamam"]
    agent, provs, _ = make_agent(seq, workdir, mode="plan")
    assert agent.run_turn("dene") == "tamam"



def test_stop_during_turn_setup_is_not_lost(workdir):
    # If Stop is pressed during setup, the turn must stop before reaching the model (the flag must not be
    # cleared afterwards).
    calls = []

    def model(model, messages, tools, **kw):
        calls.append(1)
        return "cevap"

    agent, _, ui = make_agent(model, workdir, stream=False)

    real_sync = agent.sync_catalog
    agent.sync_catalog = agent.stop  # Stop pressed while the turn is being set up
    agent.run_turn("merhaba")
    assert calls == []
    assert ("info", "stopped") in ui.events
    agent.sync_catalog = real_sync
    assert agent.run_turn("tekrar") == "cevap"  # the next turn starts clean


def test_stop_check_catches_stop_pressed_just_before_turn(workdir):
    # Team member: a Stop that lands between the team's last check and run_turn clearing the flag must not be lost.
    calls = []

    def model(model, messages, tools, **kw):
        calls.append(1)
        return "cevap"

    agent, _, _ui = make_agent(model, workdir, stream=False)
    agent._recall = lambda text: ""
    wanted = [True]
    agent.stop_check = lambda: wanted[0]
    agent.run_turn("merhaba")
    assert calls == []
    wanted[0] = False
    assert agent.run_turn("tekrar") == "cevap"


@pytest.mark.parametrize("cut_again", [False, True])
def test_completed_cut_off_answer_is_not_put_before_a_later_one(workdir, monkeypatch, cut_again):
    later = [{"content": "", "_finish": "length"}] if cut_again else []
    agent, _, _ = make_agent([{"content": "Birinci yarı, ", "_finish": "length"},
                              {"content": "ikinci yarı.", "_finish": "stop"},
                              *later, {"content": "Sonraki cevap.", "_finish": "stop"}], workdir)
    more = iter(["devam"])
    monkeypatch.setattr(agent, "_not_over", lambda answer: next(more, ""))
    assert agent.run_turn("uzun anlat") == "Sonraki cevap."


def test_a_reply_whose_stream_broke_off_is_continued(workdir):
    agent, provs, _ = make_agent([{"content": "first half, ", "_finish": "cut"},
                                  {"content": "second half.", "_finish": "stop"}], workdir)
    assert agent.run_turn("tell me") == "first half, second half."


def test_a_server_that_never_marks_the_end_is_asked_to_go_on_once(workdir):
    agent, _, _ = make_agent([{"content": "a", "_finish": "cut"}, {"content": "b", "_finish": "cut"},
                              {"content": "c", "_finish": "cut"}], workdir)
    assert agent.run_turn("tell me") == "ab"
