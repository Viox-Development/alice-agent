"""Instant-command fast path (issue #1357): strict matching, zero model calls, mode and safety gates."""

from __future__ import annotations

from pathlib import Path

import pytest

from alice.reflex import instant
from alice.reflex.instant import InstantPlan, match_instant_command, run_instant
from alice.telemetry.clocks import load_traces
from tests.conftest import make_config

UNAMBIGUOUS = [
    ("scroll down", ("scroll", "down")), ("Scroll up", ("scroll", "up")), ("scroll left", ("scroll", "left")),
    ("scroll right", ("scroll", "right")), ("scroll", ("scroll", "down")), ("aşağı kaydır", ("scroll", "down")),
    ("yukarı kaydır", ("scroll", "up")), ("page down", ("key", "pagedown")), ("sayfa yukarı", ("key", "pageup")),
    ("next tab", ("key", "ctrl+tab")), ("previous tab", ("key", "ctrl+shift+tab")),
    ("prev tab", ("key", "ctrl+shift+tab")), ("sonraki sekmeye geç", ("key", "ctrl+tab")),
    ("önceki sekme", ("key", "ctrl+shift+tab")), ("volume up", ("key", "volumeup")),
    ("sesi kıs", ("key", "volumedown")), ("open Notepad", ("open", "Notepad")),
    ("launch the calculator", ("open", "calculator")), ("Not Defteri'ni aç", ("open", "Not Defteri")),
    ("switch to Chrome", ("focus", "Chrome")), ("Chrome'a geç", ("focus", "Chrome")),
    ("please open Spotify", ("open", "Spotify")), ("what window is active?", ("query", "")),
    ("hangi pencere aktif", ("query", "")),
]

COMPLEX = [
    "open the report inside Notion and delete row 2", "open Notepad and type hello", "scroll down to the comments",
    "scroll down and click the first result", "close the tab with the invoice", "open the file report.pdf",
    "switch to Chrome, then search for weather", "open settings", "go to the next page and save it",
    "Not Defteri'ni aç ve 1'den 10'a kadar yaz", "Chrome'a geç sonra yeni sekme aç", "delete row 2",
    "open it", "switch to the window", "search for lofi", "open the second email from Ali in Gmail",
    "open the downloads folder and find the installer", "scroll down a bit until you see the price table",
    "focus the search box and type music", "geri dön", "open a very long application name here", "send it",
]


@pytest.mark.parametrize("text,want", UNAMBIGUOUS)
def test_unambiguous_commands_take_the_instant_path(text, want):
    plan = match_instant_command(text)
    assert plan is not None, text
    assert (plan.kind, plan.arg) == want


@pytest.mark.parametrize("text", COMPLEX)
def test_complex_or_ambiguous_requests_go_to_the_planner(text):
    assert match_instant_command(text) is None, text


def test_precision_at_least_twenty_each_way():
    assert len(UNAMBIGUOUS) >= 20 and len(COMPLEX) >= 20
    assert sum(match_instant_command(t) is not None for t, _ in UNAMBIGUOUS) == len(UNAMBIGUOUS)
    assert sum(match_instant_command(t) is None for t in COMPLEX) == len(COMPLEX)


def test_close_tab_is_irreversible_and_queries_do_not_mutate():
    close = match_instant_command("close tab")
    assert close is not None and close.irreversible and close.arg.endswith("+w")
    q = match_instant_command("which window is active")
    assert q is not None and not q.mutating


class Fake:
    def __init__(self, front: str = "Untitled - Notepad"):
        self.calls: list[tuple[str, str]] = []
        self.front = front

    def actions(self):
        return {"scroll": lambda d: self.calls.append(("scroll", d)), "key": lambda k: self.calls.append(("key", k)),
                "open": lambda n: self.calls.append(("open", n)) or f"opened {n}",
                "focus": lambda n: self.calls.append(("focus", n)) or n, "active": lambda: self.front}


def test_instant_run_makes_no_model_call_and_acts_fast(tmp_path: Path):
    fake = Fake()
    res = run_instant(match_instant_command("next tab"), actions=fake.actions(), trace_dir=tmp_path, goal="next tab")
    assert res.status == "acted" and fake.calls == [("key", "ctrl+tab")] and res.llm_calls == 0
    row = load_traces(tmp_path, "instant")[-1]
    assert row["llm_calls"] == 0 and row["s1_calls"] == 0 and row["s2_calls"] == 0
    ttfa_ms = (row["t_first_action"] - row["t_request"]) * 1000
    assert ttfa_ms < 80, ttfa_ms
    assert row["steps"][0]["action"] == "key" and "0 model calls" in res.report()


def test_focus_is_verified_from_the_front_window(tmp_path: Path):
    fake = Fake(front="Google Chrome")
    res = run_instant(match_instant_command("switch to Chrome"), actions=fake.actions(), trace_dir=tmp_path)
    assert res.status == "done" and fake.calls == [("focus", "Chrome")]
    assert load_traces(tmp_path, "instant")[-1]["status"] == "verified"
    other = Fake(front="Spotify")
    res = run_instant(match_instant_command("switch to Chrome"), actions=other.actions(), trace_dir=tmp_path)
    assert res.status == "acted" and "Spotify" in res.detail


def test_guide_mode_refuses_acting_but_answers_queries(tmp_path: Path):
    fake = Fake()
    res = run_instant(match_instant_command("scroll down"), mode="guide", actions=fake.actions(), trace_dir=tmp_path)
    assert res.status == "refused" and fake.calls == []
    res = run_instant(match_instant_command("what window is active"), mode="guide", actions=fake.actions(),
                      trace_dir=tmp_path)
    assert res.status == "done" and "Untitled - Notepad" in res.detail


def test_dry_run_only_previews(tmp_path: Path):
    fake = Fake()
    res = run_instant(match_instant_command("open Notepad"), mode="dry_run", actions=fake.actions(),
                      trace_dir=tmp_path)
    assert res.status == "preview" and "open Notepad" in res.detail and fake.calls == []


def test_irreversible_goes_through_the_safety_gate(tmp_path: Path):
    fake = Fake()
    plan = match_instant_command("close tab")
    res = run_instant(plan, actions=fake.actions(), trace_dir=tmp_path)
    assert res.status == "needs_confirmation" and fake.calls == []
    res = run_instant(plan, allow_irreversible=True, actions=fake.actions(), trace_dir=tmp_path)
    assert res.status == "acted" and fake.calls == [("key", plan.arg)]


def test_title_focuses_the_window_before_keys(tmp_path: Path):
    fake = Fake()
    run_instant(match_instant_command("page down"), title="Notepad", actions=fake.actions(), trace_dir=tmp_path)
    assert fake.calls == [("focus", "Notepad"), ("key", "pagedown")]


def test_errors_are_reported_and_traced(tmp_path: Path):
    def boom(_n):
        raise RuntimeError("no such app")

    res = run_instant(match_instant_command("open Foo"), actions={"open": boom}, trace_dir=tmp_path)
    assert res.status == "error" and "no such app" in res.detail
    assert load_traces(tmp_path, "instant")[-1]["status"] == "failed"
    res = run_instant(InstantPlan("weird", "x"), actions=Fake().actions(), trace_dir=tmp_path)
    assert res.status == "error"


def test_reflex_tool_uses_the_fast_path_without_a_decision_engine(monkeypatch, tmp_path):
    from alice.tools.base import ToolContext
    from alice.tools.meta import Reflex

    fake = Fake()
    monkeypatch.setattr(instant, "_default_actions", fake.actions)
    monkeypatch.setattr(instant, "_open_windows", lambda: [])
    monkeypatch.setenv("ALICE_TRACE_DIR", str(tmp_path))
    ctx = ToolContext(cwd=tmp_path, config=make_config({"fast": ["a:m"]}))
    out = Reflex().run(ctx, goal="scroll down", target="desktop")
    assert not out.is_error and "0 model calls" in out.text and fake.calls == [("scroll", "down")]
    ctx.state["execution_mode"] = "guide"
    out = Reflex().run(ctx, goal="next tab", target="desktop")
    assert "REFUSED" in out.text and fake.calls == [("scroll", "down")]
    ctx.state["execution_mode"] = "drive"
    out = Reflex().run(ctx, goal="close tab", target="desktop")
    assert "STOPPED" in out.text and len(fake.calls) == 1


def test_reflex_tool_keeps_the_loop_for_work_with_inputs(tmp_path):
    from alice.tools.base import ToolContext, ToolError
    from alice.tools.meta import Reflex

    ctx = ToolContext(cwd=tmp_path, config=make_config({"fast": ["a:m"]}))
    with pytest.raises(ToolError):  # no decision engine: the loop path is taken (and needs one)
        Reflex().run(ctx, goal="scroll down", target="desktop", inputs={"search": "x"})


def test_open_and_switch_need_a_real_app_or_window():
    plan = match_instant_command("open Privacy")
    assert plan is not None and not instant.resolvable(plan, app_known=lambda n: False)
    assert instant.resolvable(plan, app_known=lambda n: n == "Privacy")
    focus = match_instant_command("switch to Chrome")
    assert instant.resolvable(focus, windows=["New Tab - Google Chrome"])
    assert not instant.resolvable(focus, windows=["Untitled - Notepad"])
    assert instant.resolvable(match_instant_command("scroll down"), windows=[])
    assert match_instant_command("Ayarlar'ı aç") is None  # in-app Settings: the screen agent finds it


def test_known_app_uses_path_and_open_windows(monkeypatch):
    import shutil

    monkeypatch.setattr(instant, "_open_windows", lambda: ["Spotify Premium"])
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gedit" if n == "gedit" else None)
    assert instant.known_app("gedit") and instant.known_app("Spotify") and not instant.known_app("Nonexistent")
