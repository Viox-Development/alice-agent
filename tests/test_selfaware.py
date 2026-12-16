"""ALICE knowing itself and where it runs (alice/selfaware.py): the Environment block, the context line at the end of
every user message, the phone tag, refreshing the date for a new chat, and the preloaded foundation tools."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from alice import prompts, selfaware
from alice.tools.groups import PRELOAD, PRELOAD_CODE, catalog, preload_set, visible_tools
from tests.conftest import FakeProvider, make_config
from tests.test_agent import make_agent


@pytest.fixture(autouse=True)
def _no_machine(monkeypatch):
    """The core's state file and the computer's idle time are the real machine's: fixed values here."""
    import alice.core.service as service
    import alice.presence as presence

    monkeypatch.setattr(service, "read_state", lambda: {"running": False})
    monkeypatch.setattr(presence, "idle_seconds", lambda: 0.0)


def user_texts(provider):
    return [m["content"] for m in provider.calls[-1]["messages"] if m["role"] == "user" and isinstance(m["content"], str)]


# ----------------------------------------------------------------------------------------------- environment
@pytest.mark.parametrize(("release", "version", "expected"), [
    ("10", "10.0.26100", "Windows 11 (build 26100, AMD64)"),
    ("11", "10.0.22631", "Windows 11 (build 22631, AMD64)"),
    ("10", "10.0.19045", "Windows 10 (build 19045, AMD64)"),
    ("10", "garbage", "Windows 10 (build garbage, AMD64)"),
])
def test_windows_name_tells_11_from_10_by_the_build(release, version, expected):
    assert selfaware.windows_name(release, version, "AMD64") == expected


def test_utc_offset_and_clock():
    tr = timezone(timedelta(hours=3))
    now = datetime(2026, 12, 16, 14, 5, tzinfo=tr)
    assert selfaware.utc_offset(now) == "UTC+03:00"
    assert selfaware.utc_offset(datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=-5, minutes=-30)))) == "UTC-05:30"
    assert selfaware.clock(now) == "saat 14:05, Wed 2026-12-16, UTC+03:00"
    assert selfaware.time_zone(now).startswith("UTC+03:00")


def test_environment_block_knows_version_time_zone_and_settings(tmp_path):
    from alice import __version__

    cfg = make_config({"brain": ["a:m"]})
    cfg.data.setdefault("brief", {})["city"] = "İzmir"
    text = prompts.build_system_prompt(tmp_path, personality=False, config=cfg)
    env = text.split("# Environment", 1)[1]
    assert f"ALICE version: {__version__}" in env and "Time zone: UTC" in env
    assert "Home city (from settings, for weather and local questions): İzmir" in env
    assert "Features on:" in env
    assert "# Knowing yourself and where you are" in text  # the static part explains the context line
    from alice.providers.prompt_cache import DYNAMIC_HEADING

    assert text.index("# Knowing yourself") < text.index(DYNAMIC_HEADING)  # cached, not per chat


def test_a_broken_probe_leaves_only_that_fact_out(monkeypatch, tmp_path):
    import alice.features as features

    monkeypatch.setattr(features, "installed", lambda f, cfg: (_ for _ in ()).throw(RuntimeError("boom")))
    lines = selfaware.environment_lines(make_config({"brain": ["a:m"]}))
    assert any(line.startswith("- ALICE version:") for line in lines)
    assert any(line.startswith("- Features on: none; off:") for line in lines)


def test_refresh_environment_writes_todays_date(tmp_path):
    old = prompts.build_system_prompt(tmp_path, personality=False).replace(
        datetime.now().strftime("%Y-%m-%d"), "2020-01-01")
    assert "2020-01-01" in old
    new = prompts.refresh_environment(old, tmp_path)
    assert "2020-01-01" not in new and datetime.now().strftime("%Y-%m-%d") in new
    assert new.count("# Environment") == 1
    assert prompts.refresh_environment("no block here", tmp_path) == "no block here"


def test_a_new_chat_gets_a_fresh_date(workdir):
    agent, _, _ = make_agent(["ok"], workdir)
    agent.system_prompt = prompts.build_system_prompt(workdir, personality=False)
    agent.reset()
    stale = agent.messages[0]["content"].replace(datetime.now().strftime("%Y-%m-%d"), "2020-01-01")
    agent.system_prompt = stale
    agent.messages[0]["content"] = stale
    agent.reset()
    assert "2020-01-01" not in agent.messages[0]["content"]


# ---------------------------------------------------------------------------------------------- context line
def test_context_line_shows_model_and_permission_once_then_on_change(workdir):
    agent, provs, _ = make_agent(["bir", "iki", "üç"], workdir)
    agent.run_turn("merhaba")
    first = user_texts(provs["a"])[-1]
    assert "[saat " in first and "model: a:m" in first and "permission mode: auto" in first
    assert first.rstrip().endswith("]") and first.count("]") == 1
    agent.run_turn("nasılsın")
    second = user_texts(provs["a"])[-1]
    assert "[saat " in second and "model:" not in second and "permission mode" not in second
    agent.permissions.mode = "ask"
    agent.run_turn("devam")
    assert "permission mode: ask" in user_texts(provs["a"])[-1]


def test_context_line_comes_back_after_the_chat_is_reset(workdir):
    agent, provs, _ = make_agent(["bir", "iki"], workdir)
    agent.run_turn("merhaba")
    agent.reset()
    agent.run_turn("yeni sohbet")
    assert "model: a:m" in user_texts(provs["a"])[-1]


def test_phone_messages_say_so_with_the_idle_time(monkeypatch, workdir):
    import alice.presence as presence

    monkeypatch.setattr(presence, "idle_seconds", lambda: 3 * 3600 + 120.0)
    agent, provs, _ = make_agent(["ok", "ok"], workdir)
    agent.ctx.state["msg_client"] = "phone"
    agent.run_turn("ekrana bak")
    assert "from the phone (this computer has been idle for 3 h 2 min)" in user_texts(provs["a"])[-1]
    agent.run_turn("sonra")  # the tag is for one message: the next one comes from the computer
    assert "from the phone" not in user_texts(provs["a"])[-1]


def test_core_mode_is_mentioned_only_when_not_normal(monkeypatch):
    import alice.core.service as service

    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "mode": "flight"})
    assert selfaware.core_mode().startswith("flight")
    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "mode": "normal"})
    assert selfaware.core_mode() == ""
    monkeypatch.setattr(service, "read_state", lambda: {"running": False, "mode": "quiet"})
    assert selfaware.core_mode() == ""


def test_brackets_in_a_part_cannot_end_the_line_early(monkeypatch):
    monkeypatch.setattr(selfaware, "core_mode", lambda: "odd [mode]")

    class A:
        messages: list = []
        role = "brain"
        router = None

    line = selfaware.message_line(A(), now=datetime(2026, 12, 16, 9, 0))
    assert line.count("]") == 1 and "odd (mode)" in line


# ------------------------------------------------------------------------------------------------ phone tag
@pytest.fixture
def app(workdir):
    from alice.app.server import AppServer, AppState

    seen: list[str] = []

    def script(model, messages, tools=None, **kw):
        seen.append(next(m["content"] for m in reversed(messages) if m["role"] == "user"))
        return "tamam"

    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}, stream=False), workdir, "auto",
                     provider_factory=lambda pc: FakeProvider("a", script))
    srv = AppServer(state).start()
    c = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield c, state, seen
    srv.stop()


def _wait(state, seen, n):
    for _ in range(100):
        if len(seen) >= n and not state.chat.busy:
            return
        time.sleep(0.05)


def test_the_phone_app_header_reaches_the_model(app):
    c, state, seen = app
    assert c.post("/api/send", json={"text": "telefondan"}, headers={"X-Alice-Client": "phone"}).json()["ok"]
    _wait(state, seen, 1)
    assert "from the phone" in next(s for s in seen if s.startswith("telefondan"))
    assert c.post("/api/send", json={"text": "bilgisayardan"}, headers={"X-Alice-Client": "evil]"}).json()["ok"]
    _wait(state, seen, 2)
    sent = next(s for s in seen if s.startswith("bilgisayardan"))
    assert "from the phone" not in sent and "evil" not in sent  # only the known name is passed on


def test_the_phone_app_sends_the_header():
    from pathlib import Path

    js = (Path(selfaware.__file__).parent / "app" / "static" / "m.js").read_text(encoding="utf-8")
    assert '"X-Alice-Client": "phone"' in js


# ------------------------------------------------------------------------------------------- preloaded tools
def test_preload_setting():
    assert preload_set(True) == preload_set(None) == preload_set("true") == PRELOAD
    assert preload_set(True, project=True) == PRELOAD_CODE
    assert preload_set(False) == preload_set("false") == frozenset()
    assert preload_set(["browser", "", 3]) == {"browser"}


def test_preloaded_tools_are_sent_and_not_listed_as_loadable(workdir):
    agent, provs, _ = make_agent(["ok"], workdir)
    agent.sync_catalog()
    agent.run_turn("merhaba")
    sent = {t["function"]["name"] for t in provs["a"].calls[0]["tools"]}
    assert agent.preloaded() <= sent and agent.preloaded()
    listed = agent.messages[0]["content"].split("# Loadable tools", 1)[1]
    names = {n.strip(" …") for line in listed.splitlines() if "(" in line
             for n in line.split("(", 1)[1].split(")", 1)[0].split(",")}
    assert names and not names & agent.preloaded()
    assert {t.name for t in visible_tools(agent.tools, set(), agent.preloaded())} >= agent.preloaded()
    assert "reflex" not in catalog(agent.tools, PRELOAD) and "reflex" in catalog(agent.tools)


def test_preload_off_keeps_the_small_core(workdir):
    agent, _, _ = make_agent(["ok"], workdir, preload_tools=False)
    assert agent.preloaded() == frozenset()
    names = {s["function"]["name"] for s in agent.tool_specs()}
    assert not names & {"windows", "reflex", "browser"}


def test_subagents_and_voice_keep_the_small_core(workdir):
    agent, _, _ = make_agent(["ok"], workdir)
    agent.is_child = True
    assert agent.preloaded() == frozenset()
    agent.is_child = False
    agent.role = "voice"
    assert agent.preloaded() == frozenset()


def test_code_projects_preload_only_planning_and_reactions(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    agent, _, _ = make_agent(["ok"], tmp_path)
    assert agent.preloaded() == PRELOAD_CODE


def test_calling_a_preloaded_tool_does_not_open_its_whole_group(workdir):
    agent, _, _ = make_agent(["bitti"], workdir)
    agent._autoload("todo_write")
    assert "plan" not in agent.ctx.state.get("tool_groups", set())  # subagents, monitor... stay shut
    agent._autoload("process_list")  # not preloaded: its group opens as before
    assert "system" in agent.ctx.state.get("tool_groups", set())


def test_app_state_reports_version_model_and_permission_mode(workdir):
    from alice import __version__

    agent, _, _ = make_agent(["ok"], workdir)
    agent.ctx.state["agent"] = agent
    out = agent.tools["app_state"].run(agent.ctx, section="all").text
    assert f"Version: {__version__}" in out and "Permission mode: auto" in out and "Model in use:" in out
