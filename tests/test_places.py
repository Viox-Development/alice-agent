"""What ALICE does and says in a browser (alice/places.py): the model's tools, the core's work, the pages' data, whom she
greets and what time it is."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from alice import clock, hosts, places, work
from alice.app import noexec, server, web_host
from alice.app.server import AppState
from alice.config import Config, alice_home, default_config_dict
from alice.core import due
from alice.core.rules import RuleSet
from alice.core.schedule import ScheduledTask, TaskStore
from alice.core.service import Core
from alice.core.store import Store
from alice.tools import all_tools, builtin_tools, placement
from tests.conftest import FakeProvider, make_config

linux = pytest.mark.skipif(sys.platform != "linux", reason="the server runs on Linux")
STATIC = Path(server.STATIC)


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setenv("ALICE_PLACE", "web")
    monkeypatch.setattr(places, "_has_browser", lambda: False)
    monkeypatch.setattr(places, "_limited", False)


@pytest.fixture
def state(workdir):
    prov = FakeProvider("a", lambda *a, **k: "ok")
    st = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}), workdir, "auto", provider_factory=lambda pc: prov)
    yield st
    st.shutdown()


def names(found):
    return {t.name for t in found}


# ------------------------------------------------------------------------------------------------------------- tools
def test_on_a_computer_nothing_changes(workdir):
    from alice.prompts import build_system_prompt

    assert places._ON_PC in build_system_prompt(workdir)
    assert names(builtin_tools()) <= names(all_tools()) and places.missing() == {} and places.words() == ""
    assert places.refusal("system", "stop") is None and places.needs("games") == {}


def test_the_model_gets_every_tool_that_needs_no_computer_of_theirs(web, monkeypatch):
    got = names(all_tools())
    assert placement.ANYWHERE_TOOLS <= got and places.WEB_TOOLS <= got
    assert not got & (placement.PC_TOOLS - places.WEB_TOOLS)
    assert not any(t.cloud_only for t in all_tools())  # they run right here, not in a workspace
    monkeypatch.setattr(places, "_has_browser", lambda: True)
    assert places.BROWSER_TOOLS <= names(all_tools()) and "browser" not in places.missing()


def test_an_account_that_may_not_run_commands_gets_none_that_does(web):
    places.set_limited(True)
    got = names(all_tools())
    assert not got & places.COMMAND_TOOLS and {"read_file", "write_file", "web_search", "schedule"} <= got
    assert places.missing()["commands"] == places.missing()["memory"] == "commands" and "owner of this server" in places.words()


def test_the_tables_name_only_what_exists():
    known = names(builtin_tools())
    assert places.WEB_TOOLS <= placement.PC_TOOLS and places.BROWSER_TOOLS <= placement.PC_TOOLS
    assert places.COMMAND_TOOLS <= known
    reasons = (STATIC / "place.js").read_text(encoding="utf-8")
    for reason in {*places.MISSING_ON_WEB.values(), "commands", "browser"}:
        assert f"  {reason}: _(" in reasons, reason


def test_the_prompt_says_where_she_is(web, workdir):
    from alice.prompts import build_system_prompt

    text = build_system_prompt(workdir)
    assert places._ON_WEB in text and "on the user's own computer with full" not in text
    assert "needs ALICE installed on their computer" in text and "send_file" in places.words()


# -------------------------------------------------------------------------------------------------------------- core
def core(tmp_path):
    cfg = Config(default_config_dict())
    cfg.data["core"]["quiet_hours"] = ""
    return Core(cfg, store=Store(tmp_path / "s.db"), rules=RuleSet(tmp_path / "rules.json"), tasks=TaskStore(tmp_path / "tasks.json"))


def test_the_core_runs_what_needs_no_computer(web, tmp_path, monkeypatch):
    c, ran = core(tmp_path), []
    assert c.cloud is False and [m.name for m in c.monitors] == ["feeds"]
    for thing, name, says in ((c.game_health, "check", "game"), (c.greeter, "tick", "greeter"), (c.kairos, "tick", "Kairos"),
                              (c.standing, "tick", "TaskRunner")):
        monkeypatch.setattr(thing, name, lambda *a, _n=says: ran.append(_n))
    monkeypatch.setattr(c, "_maybe_update", lambda now: ran.append("update"))
    monkeypatch.setattr(c, "_maybe_account_sync", lambda: ran.append("sync"))
    monkeypatch.setattr(c, "_run_due", lambda now: ran.append("schedules"))
    for name in ("_latency_report", "_important_mail", "_health_report", "_weekly", "_night", "_kasa_care", "_morning"):
        monkeypatch.setattr(c, name, lambda _n=name: ran.append(_n))
    c.tick(1000)
    c._memory_thread.join(10)  # right away: she may be here for minutes only
    assert [x for x in ran if x[0] != "_"] == ["schedules", "TaskRunner", "Kairos"]
    assert [x for x in ran if x[0] == "_"] == ["_important_mail", "_health_report", "_night", "_kasa_care"]
    c.store.close()


def test_health_finds_no_fault_in_what_only_a_computer_has(web, monkeypatch):
    from alice import doctor

    cfg = Config(default_config_dict())
    found = {c.name: c.status for c in doctor.run_all(cfg, network=False)}
    assert not {"Computer use", "Screen reading (OCR)", "Welcome back", "Live voice", "Update health"} & set(found)
    assert found["Command sandbox"] == "ok"
    monkeypatch.delenv("ALICE_PLACE")
    assert len(doctor.run_all(cfg, network=False)) == len(found) + 5


# ------------------------------------------------------------------------------------------------- the pages' data
def test_the_pages_are_told_what_is_missing(web, state):
    for said in (server.hello(), state.status()):
        assert said["place"] == "web" and said["missing"]["screen"] == "screen" and said["missing"]["browser"] == "browser"
    assert {t["template"]: t.get("needs") for t in state.tasks.view()["templates"]} == {
        "github-issues": None, "downloads-cleanup": "metrics", "flight-coach": "game"}
    assert "phone" not in {t["key"] for t in work.day_tools()} and "memory" in {t["key"] for t in work.day_tools()}


def test_no_tip_and_no_place_that_only_a_computer_has(web, monkeypatch, tmp_path):
    from alice.app import folders

    for name in ("Desktop", "Documents"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    assert [p["path"] for p in folders.places()] == [str(tmp_path), str(tmp_path / "Documents")]
    assert not [t for t in work.day_tools() if "QR" in t["body"] or "Hey Alice" in " ".join(t.values())]
    monkeypatch.setattr(places, "_limited", True)  # the memory is a program: this account has none
    assert not {"memory", "phone"} & {t["key"] for t in work.day_tools()}
    monkeypatch.delenv("ALICE_PLACE")
    assert str(tmp_path / "Desktop") in [p["path"] for p in folders.places()] and len(work.day_tools()) == len(work.TOOLS_OF_DAY)


def test_the_default_order_has_no_model_of_a_computer(web, monkeypatch):
    from alice.config import DEFAULT_CONFIG_TOML, alice_home, init_home, load_config
    from alice.app import cliproxy
    from alice.providers.router import AllProvidersFailed, Router

    monkeypatch.setattr(cliproxy, "live_models", lambda *a, **k: [])  # another test may have left a list
    init_home()  # config.toml begins as a copy of the template
    path = alice_home() / "config.toml"
    cfg = load_config()
    assert cfg.roles["brain"] == ["auto"] and not [m for chain in cfg.roles.values() for m in chain if m.startswith("ollama")]
    router = Router(cfg)
    assert not any(o["own"] for o in router.orders().values())
    with pytest.raises(AllProvidersFailed, match="Enter an API key"):  # no key yet: that is what it says
        router.chat("brain", [{"role": "user", "content": "x"}])
    path.write_text(path.read_text(encoding="utf-8").replace('voice = ["auto", "ollama:qwen3:8b"]', 'voice = ["ollama:mine", "auto"]'), encoding="utf-8")
    assert load_config().roles["voice"] == ["ollama:mine", "auto"]  # an order of the person's own stays
    monkeypatch.delenv("ALICE_PLACE")
    assert load_config().roles["fast"] == ["auto", "ollama:qwen3:8b"] and "ollama:qwen3:8b" in DEFAULT_CONFIG_TOML


def test_buttons_that_change_the_installation_are_refused(web, monkeypatch):
    for (panel, action), reason in places.REFUSED.items():
        no = places.refusal(panel, action)
        assert no["ok"] is False and no["reason"] == reason and no["error"]
    assert places.refusal("system", "mode") is None and places.refusal("features", "key") is None


def test_whom_she_greets(web, state, monkeypatch):
    monkeypatch.setattr(server, "_user_name", lambda: "Root")
    assert state.status()["user"] == ""  # never the unix user
    state.account_name = "Ada"
    assert state.status()["user"] == "Ada"
    assert state.assistant_set("ui", "name", "  Ada Lovelace ") and state.status()["user"] == "Ada Lovelace"
    monkeypatch.setenv("ALICE_PLACE", "")
    state.assistant_set("ui", "name", "")
    assert state.status()["user"] == "Root"  # on a computer, as before


# --------------------------------------------------------------------------------------------------------------- time
@pytest.fixture
def zone():
    before = os.environ.get("TZ")
    yield
    if before is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = before
    if hasattr(time, "tzset"):
        time.tzset()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows keeps its own")
def test_the_browsers_time_zone_is_hers(web, state, zone):
    assert state.here({"time_zone": "Asia/Tokyo"}) == {"ok": True, "time_zone": "Asia/Tokyo"}
    assert datetime.fromtimestamp(0).hour == 9 and state.cfg.data["ui"]["time_zone"] == "Asia/Tokyo"
    task = ScheduledTask("0 8 * * *", "x", created=0.0)
    assert task.next_run().timestamp() == 23 * 3600  # 08:00 there
    assert 'time_zone = "Asia/Tokyo"' in (alice_home() / "config.toml").read_text(encoding="utf-8")
    for bad in ("", None, 3, "Mars/Base", "../../etc/passwd", "/etc/localtime", "Asia/Tokyo\n", ":x", "Asia", "a" * 300):
        assert state.here({"time_zone": bad})["ok"] is False, bad
    assert datetime.fromtimestamp(0).hour == 9


def test_a_computer_keeps_its_own_time(state, zone):
    assert state.here({"time_zone": "Asia/Tokyo"})["ok"] is False


@pytest.mark.skipif(sys.platform == "win32", reason="no tzset")
def test_a_zone_without_the_systems_files(zone, monkeypatch, tmp_path):
    monkeypatch.setattr(clock.zoneinfo, "TZPATH", (str(tmp_path),))
    monkeypatch.setitem(sys.modules, "tzdata", None)
    assert clock.apply("Europe/Paris") is False


# --------------------------------------------------------------------------------------------------------- what's next
def test_the_next_thing_to_do(web, monkeypatch):
    cfg, now = Config(default_config_dict()), time.time()
    monkeypatch.setattr(due, "_night", lambda _cfg, _now: iter(()))
    assert due.next_due(cfg, now) is None
    tasks = TaskStore()
    tasks.add(ScheduledTask("0 0 1 1 *", "far"))
    far = due.next_due(cfg, now)
    assert far and far == tasks.tasks[0].next_run().timestamp()
    from alice import kairos

    kairos.save_state({"enabled": True, "next": now + 500})
    assert due.next_due(cfg, now) == pytest.approx(now + 500)
    tasks.add(ScheduledTask("* * * * *", "missed", created=now - 7200))
    assert due.next_due(cfg, now) == now  # never in the past
    (alice_home() / "tasks.json").write_text("{", encoding="utf-8")
    assert due.next_due(cfg, now) == pytest.approx(now + 500)


def test_a_standing_task_and_the_night(web, monkeypatch):
    from alice.core.tasks import Task, TaskBook
    from alice.session import sessions_dir

    cfg = Config(default_config_dict())
    now = datetime(2026, 12, 22, 12, 0).timestamp()
    with TaskBook() as book:
        book.save(Task("morning", "say it", {"type": "schedule", "cron": "30 18 * * *"}, created=now))
        assert due.next_due(cfg, now) == datetime(2026, 12, 22, 18, 30).timestamp()
        book.remove(book.list()[0].id)
    assert list(due._night(cfg, now)) == []  # no chat since: nobody is woken for nothing
    sessions_dir().mkdir(parents=True, exist_ok=True)
    (sessions_dir() / "20261222-100000-abcd.json").write_text("{}", encoding="utf-8")
    (at,) = due._night(cfg, now)
    when = datetime.fromtimestamp(at)
    assert when.day == 23 and 3 <= when.hour < 6


# ------------------------------------------------------------------------------------------------------- the start
def test_what_the_account_server_gives():
    token = "t" * 40
    assert web_host.Given.of({"token": token}).limited  # silence is no permission
    assert not web_host.Given.of({"token": token, "limited": False}).limited
    given = web_host.Given.of({"token": token, "lang": "../x", "name": "Ada\nLovelace", "limited": "no"})
    assert given.lang == given.name == "" and given.limited and token not in repr(given)
    for bad in ({}, {"token": "short"}, [], None):
        with pytest.raises(ValueError):
            web_host.Given.of(bad)


@linux
def test_programs_are_really_forbidden():
    code = """
import os, subprocess, threading
from alice.app import noexec
noexec.forbid()
def attempts():
    for go in (lambda: subprocess.run(["/bin/true"]), lambda: subprocess.run("true", shell=True), lambda: os.execv("/bin/true", ["true"]),
               lambda: os.posix_spawn("/bin/true", ["true"], {}), lambda: os.execve(os.open("/bin/true", os.O_RDONLY), ["true"], {})):
        try:
            go()
        except PermissionError:
            print("no", end=" ")
t = threading.Thread(target=attempts); t.start(); t.join()
print(open("/proc/self/status").read().split("Seccomp:")[1].split()[0])
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.split() == ["no"] * 5 + ["2"], r


def test_the_filter_for_both_kinds_of_machine():
    for machine, (arch, execve, execveat) in noexec._MACHINES.items():
        steps = noexec.steps(machine)

        def verdict(call, its_arch=arch, steps=steps):
            i, value = 0, 0
            while True:
                code, yes, no, k = steps[i]
                if code == noexec._RETURN:
                    return k
                if code == noexec._LOAD:
                    value, i = (its_arch if k == 4 else call), i + 1
                    continue
                hit = value == k if code == noexec._EQUAL else value >= k
                i += 1 + (yes if hit else no)

        assert verdict(0) == verdict(execve + 1) == verdict(execve - 1) == noexec._ALLOW
        assert verdict(execve) == verdict(execveat) == verdict(0x40000000 + 5) == verdict(0, arch ^ 1) == noexec._REFUSE


def test_idle_says_only_whether_and_when(web, state):
    said = state.idle_view()
    assert set(said) == {"busy", "commands", "due"} and said["busy"] is False and said["commands"] is False
    json.dumps(said)


def test_host_is_the_persons_own(web):
    assert hosts.is_pc(hosts.this_host())  # ALICE_HOST stays unset: "cloud" would send her tools elsewhere
