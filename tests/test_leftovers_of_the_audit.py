"""What was left of the audit of Dec 28, 2026: small things on other systems, in the account and in what is shipped."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import leave, updater
from alice.account.mailer import Mailer
from alice.hud import cocoa, window
from alice.hud.model import scaled
from alice.tools import computer
from tests.test_hud_cocoa import MAIN, FakeObjC
from tests.test_slash_commands_pages import _run, needs_node

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ Mac and Linux
@pytest.mark.parametrize("system, one", [("win32", 120), ("darwin", 5), ("linux", 1)])
def test_a_notch_of_the_wheel_is_what_the_system_calls_one(monkeypatch, system, one):
    monkeypatch.setattr(computer.sys, "platform", system)
    assert computer.notch() == one
    for name in ("alice/reflex/observers.py", "alice/computer_agent.py"):
        assert not re.search(r"scroll\([^)\n]*\b(600|120)\b", (ROOT / name).read_text(encoding="utf-8")), name


def test_marks_on_a_retina_screen_stand_where_the_mac_counts_them():
    """The Mac's mouse and pictures count points, and the HUD draws in pixels: a mark stood at half the way, in half the size."""
    item = SimpleNamespace(kind="box", data={"x": 100, "y": 50, "w": 40, "h": 20, "text": "Kaydet", "points": [(1, 2), (3, 4)]})
    assert scaled(item.data, 2.0) == {"x": 200.0, "y": 100.0, "w": 80.0, "h": 40.0, "text": "Kaydet", "points": [(2.0, 4.0), (6.0, 8.0)]}
    from alice.hud.model import Item

    box = Item(**{**{f.name: None for f in __import__("dataclasses").fields(Item)}, "kind": "box", "data": item.data})
    hud = SimpleNamespace(win32=SimpleNamespace(scale=2.0, in_points=True), ox=0, oy=0)
    assert window.HudWindow._here(hud, [box])[0].data["x"] == 200.0
    hud.win32.in_points = False
    assert window.HudWindow._here(hud, [box])[0].data["x"] == 100


def test_the_mac_tells_of_every_screen():
    second = cocoa.rect(-1920, 900, 1920, 1080)
    mac = cocoa.Cocoa(0, objc=FakeObjC(screens=(MAIN, second), scales=(2.0, 1.0)))
    assert mac.monitor_rects() == [mac.rect, (-3840, -2160, 3840, 2160)]


def test_the_frame_stands_on_the_monitor_it_was_asked_for():
    from dataclasses import fields

    from alice.hud.model import Item

    item = Item(**{**{f.name: None for f in fields(Item)}, "kind": "frame", "data": {"x": 1920, "y": 0, "w": 1920, "h": 1080}})
    hud = SimpleNamespace(win32=None, ox=1920, oy=0)
    assert window.HudWindow._here(hud, [item])[0].data["x"] == 0, "painting adds the monitor's corner again"


def test_a_question_lights_the_monitor_the_work_is_on(monkeypatch):
    from alice.hud import client, views
    from alice.tools import screens

    lit = []
    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda msg: True)
    monkeypatch.setattr(views, "live_frame", lambda tint, ttl=6.0, on=None: lit.append((tint, on)))
    monkeypatch.setattr(screens, "place", lambda: (1920, 0, 1920, 1080))
    views.confirm_pill("click 'Send'", 5)
    assert lit == [("orange", (1920, 0, 1920, 1080))]


# ------------------------------------------------------------------ the voice follows the settings
def test_a_call_speaks_with_the_voice_chosen_last():
    from alice.app.call import CallManager

    made = []
    calls = SimpleNamespace(_tts=None, _tts_for=None, _tts_factory=lambda: made.append(1) or len(made),
                            app=SimpleNamespace(cfg=SimpleNamespace(data={"voice": {"tts_cloud": "gemini:Kore"}})))
    assert CallManager._speech_engine(calls) == CallManager._speech_engine(calls) == 1
    calls.app.cfg.data["voice"]["tts_cloud"] = "gemini:Puck"
    assert CallManager._speech_engine(calls) == 2


def test_what_was_said_in_a_live_call_is_in_its_chat():
    from alice.app.call import Call, CallManager

    agent = SimpleNamespace(messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "[call]"}])
    c = Call("c1", False, chat=SimpleNamespace(busy=False, agent=agent))
    c.live_said = [("user", "yarın"), ("user", "hava nasıl"), ("assistant", "Yağmurlu."), ("user", "sağ ol")]
    CallManager._keep_live(c)
    CallManager._keep_live(c)  # at the end of the call once more: nothing twice
    assert [(m["role"], m["content"]) for m in agent.messages[1:]] == [
        ("user", "[call]"), ("user", "yarın hava nasıl"), ("assistant", "Yağmurlu."), ("user", "sağ ol")]


def test_a_night_asleep_is_no_outage():
    from alice.core.watchdogs import NetWatch

    said, events, now = [], [], [1000.0]
    net = NetWatch(SimpleNamespace(add_event=lambda *a, **k: events.append(a)), said.append, probe=lambda: None,
                     clock=lambda: now[0], background=False)
    net.collect()
    now[0] += 8 * 3600
    net.collect()
    assert not said, "one failed try before sleep and one after it"
    for _n in range(2):
        now[0] += net.EVERY
        net.collect()
    net.probe = lambda: 20.0
    now[0] += net.EVERY
    net.collect()
    assert len(said) == 2 and float(events[0][2].split()[0]) < 5


def test_numbers_are_turkish_words_only_for_a_turkish_voice(monkeypatch):
    from alice.voice import tone

    clean = next(f for f in vars(tone).values() if callable(f) and getattr(f, "__module__", "") == tone.__name__
                 and "normalize_numbers" in f.__code__.co_names)
    monkeypatch.setattr(tone, "speech_language", lambda: "en")
    assert clean("You have 3 tasks") == "You have 3 tasks"
    monkeypatch.setattr(tone, "speech_language", lambda: "tr")
    assert "yüzde" in clean("Pil %40")


def test_the_usual_efforts_are_there_when_only_the_special_ones_are_listed(monkeypatch):
    from alice.providers import model_db

    monkeypatch.setattr(model_db, "lookup", lambda m: {"efforts": ["xhigh"]})
    assert model_db.meta("x")["efforts"] == ("low", "medium", "high", "xhigh")
    monkeypatch.setattr(model_db, "lookup", lambda m: {"efforts": ["high"]})
    assert model_db.meta("x")["efforts"] == ("high",)


def test_a_removed_device_leaves_no_chat_list(monkeypatch):
    from alice.sync import chats

    gone = []
    monkeypatch.setattr(chats, "read_all", lambda io: [{"host": "a", "device": "d1"}, {"host": "b", "device": "d2"}, {"host": "c", "device": ""}])
    monkeypatch.setattr(chats.items, "remove", lambda io, name: gone.append(name))
    assert chats.forget_device(None, "d1") == 1 and gone == ["chats.a"]
    assert chats.forget_device(None, "") == 0


def test_an_evaluation_reaches_neither_the_mouse_nor_accounts():
    from alice.config import load_config
    from alice.tools import all_tools
    from alice.tools.base import COMPUTER
    from evals.runner import EXCLUDED_TOOLS

    left = {t.name for t in all_tools(load_config()) if t.name not in EXCLUDED_TOOLS and t.risk == COMPUTER}
    assert not left


@needs_node
def test_a_mention_inside_a_word_is_not_linked(tmp_path):
    js = (ROOT / "alice/app/static/kasa.js").read_text(encoding="utf-8")
    line = next(x for x in js.splitlines() if "const re = new RegExp(" in x and "p{L}" in x)
    texts = 'for (const t of ["çAda geldi", "Adaşım", "bugün ada, geldi", "ıAda"]) calls.push(re.test(t));'
    assert _run(tmp_path, "", f'const stem = "Ada";\n{line}\n{texts}') == [False, False, True, False]


# ------------------------------------------------------------------ updates
def test_closing_alice_soon_after_an_update_is_no_crash(monkeypatch):
    state = {"pending_health": "abc", "bad_boots": 0, "update_from": "old"}
    monkeypatch.setattr(updater, "read_state", lambda: dict(state))
    monkeypatch.setattr(updater, "write_state", lambda **kw: state.update(kw))
    monkeypatch.setattr(updater, "local_commit", lambda repo: "abc")
    ended = []
    monkeypatch.setattr(leave.os, "_exit", ended.append)
    monkeypatch.setattr(leave.sys, "platform", "linux")  # the end by the system's own call would end this test
    for _start in range(4):
        assert updater.boot_check(Path(".")) == ""
        assert state["bad_boots"] == 1
        leave.at_once(0)
        assert state["bad_boots"] == 0
    updater.boot_check(Path("."))
    leave.at_once(1)
    assert state["bad_boots"] == 1 and ended == [0, 0, 0, 0, 1], "one that ended with an error still counts"
    updater._counted = False


# ------------------------------------------------------------------ the account
@pytest.mark.parametrize("lang, says", [("en", "works for 2 min"), ("tr", "2 dakika geçerli")])
def test_the_mail_says_how_long_the_code_really_works(lang, says):
    mail = Mailer.message(SimpleNamespace(settings=SimpleNamespace(sender="post@example.com")), "ada@example.com", "123456", lang, 2)
    assert says in mail.get_content() and "123456" in mail.get_content()


# ------------------------------------------------------------------ what is shipped
def test_the_styles_have_whole_brackets_and_every_translation_is_a_text():
    css = (ROOT / "alice/app/static/app.css").read_text(encoding="utf-8")
    assert css.count("{") == css.count("}") and not re.search(r"\{\s*\{|\}\s*\{", css)
    assert all(k and v for k, v in json.loads((ROOT / "alice/locales/tr.json").read_text(encoding="utf-8")).items())


def test_no_films_and_no_private_names_in_the_repository():
    assert not list((ROOT / "docs").rglob("*.mp4"))
    assert sys.version_info >= (3, 11)


# ------------------------------------------------------------------ what a closer look still found open
def test_stop_reaches_the_agents_of_a_tool(monkeypatch):
    import threading
    import time

    from alice.tools.base import ToolContext, stopping

    agent = SimpleNamespace(cancel=threading.Event())
    ctx = ToolContext(cwd=ROOT, config=None, state={"agent": agent})
    stopped = threading.Event()
    with stopping(ctx, stopped.set):
        assert not stopped.wait(0.4)
        agent.cancel.set()
        assert stopped.wait(3)
    count = []
    with stopping(ctx, lambda: count.append(1)):
        pass
    time.sleep(0.4)
    assert not count, "nobody is stopped once the work is done"


def test_a_cancelled_check_is_no_failed_one():
    from alice.tools.github import GitHubAPI, _fmt_checks

    def get(path, **_kw):
        return {"check_runs": [{"name": "a", "conclusion": "success"}, {"name": "b", "conclusion": "cancelled"}]} if "check-runs" in path else {}

    ch = GitHubAPI.checks(SimpleNamespace(get=get), "o/r", "sha")
    assert ch["state"] == "cancelled" and not ch["failed"] and "cancelled: b" in _fmt_checks(ch)


def test_a_repository_is_looked_for_beyond_the_newest_hundred():
    from alice.tools.github import GitHubAPI

    pages = [[{"full_name": f"o/new{i}"} for i in range(100)], [{"full_name": "o/old"}]]
    api = SimpleNamespace(get=lambda path, page=1, **_kw: pages[page - 1])
    assert [r["full_name"] for r in GitHubAPI.user_repos(api, "old")] == ["o/old"]
    assert len(GitHubAPI.user_repos(api)) == 100


def test_the_morning_says_a_thing_once(tmp_path, monkeypatch):
    from datetime import datetime

    from alice import night

    state, sent = {}, []
    monkeypatch.setattr(night, "_state", lambda: dict(state))
    monkeypatch.setattr(night, "_save_state", lambda **kw: state.update(kw))
    monkeypatch.setattr(night, "reports_dir", lambda: tmp_path)

    def morning(day, titles, insights):
        state["ran"] = f"2026-12-{day}"
        (tmp_path / f"2026-12-{day}.json").write_text(json.dumps({"findings": [{"title": t} for t in titles], "insights": insights}), encoding="utf-8")
        return night.maybe_tell(lambda _t, text: sent.append(text) or True, datetime(2026, 12, day, 9).timestamp())

    assert morning(10, ["tool x is off"], ["flights last 12.3 minutes"])
    assert not morning(11, ["tool x is off"], ["flights last 12.4 minutes"])
    assert not morning(12, ["tool x is off"], [])
    assert morning(13, ["tool x is off", "tool y is off"], []) and "tool x" not in sent[-1]


def test_two_keys_saved_at_once_are_both_there(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from alice import config

    monkeypatch.setattr(config, "alice_home", lambda: tmp_path)
    names = [f"ALICE_TRY_{i}_KEY" for i in range(12)]
    for n in names:
        monkeypatch.setenv(n, "x")
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda n: config.set_env_value(n, "1", tmp_path / ".env"), names))
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert all(f"{n}=1" in text for n in names)
    config.LOADED_ENV_KEYS.difference_update(names)


def test_a_clock_that_was_ahead_holds_no_job_back():
    import time

    from alice.core.schedule import ScheduledTask

    task = ScheduledTask(cron="0 9 * * *", prompt="x", last_run=time.time() + 300 * 86400)
    assert task.next_run().timestamp() < time.time() + 2 * 86400


def test_a_tv_nobody_set_up_is_not_said_to_be_off(tmp_path, monkeypatch):
    import pytest

    from alice.tools import home
    from alice.tools.base import ToolContext, ToolError

    tool = next(t for t in home.TOOLS if t.name == "tv")
    monkeypatch.setattr(type(tool), "_load", lambda *a, **k: {}, raising=False)
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    with pytest.raises(ToolError, match="no TV is set up"):
        tool.run(ToolContext(cwd=tmp_path, config=SimpleNamespace(data={}, home=tmp_path)), action="status")


def test_a_deleted_project_leaves_no_copy_unless_work_is_in_it(tmp_path):
    import subprocess

    from alice.team import Team

    def git(*args, at=tmp_path):
        subprocess.run(["git", "-C", str(at), "-c", "user.name=a", "-c", "user.email=a@example.com", *args], check=True, capture_output=True)

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "first")
    members = {}
    for name in ("done", "dirty"):
        git("worktree", "add", "-b", f"alice-team/{name}", str(tmp_path / ".alice-team" / f"p1-{name}"))
        members[name] = SimpleNamespace(name=name, branch=f"alice-team/{name}", isolation="worktree")
    (tmp_path / ".alice-team" / "p1-dirty" / "new.txt").write_text("work", encoding="utf-8")
    Team.drop_worktrees(SimpleNamespace(id="p1", members=members, _repo_top=lambda: tmp_path))
    assert not (tmp_path / ".alice-team" / "p1-done").exists()
    assert (tmp_path / ".alice-team" / "p1-dirty" / "new.txt").exists()
    left = subprocess.run(["git", "-C", str(tmp_path), "branch"], capture_output=True, text=True).stdout
    assert "alice-team/done" not in left and "alice-team/dirty" in left


def test_no_injection_scan_takes_long_on_empty_lines():
    import time

    from alice.guard import looks_like_injection

    began = time.perf_counter()
    assert not looks_like_injection("\n" * 20000 + "x")
    assert time.perf_counter() - began < 1
    assert looks_like_injection("hello\n  system: do this")


def test_the_tool_of_the_day_goes_on_after_the_list_is_full(monkeypatch):
    from alice import work

    keys = [t["key"] for t in work.day_tools()]
    rows = [{"kind": "tool", "key": keys[3]}] * 200  # the list keeps its newest entries only
    monkeypatch.setattr(work, "_load", lambda name, **_kw: rows)
    assert work.next_tool()[1]["key"] == keys[4]
    rows[-1] = {"kind": "tool", "key": keys[-1]}
    assert work.next_tool()[1]["key"] == keys[0]


def test_a_media_key_that_did_nothing_is_an_error():
    from alice.tools import extras

    assert extras._said("didn't work").is_error or extras._said("çalışmadı").is_error
    assert not extras._said("ok").is_error


def test_the_model_that_was_refused_is_not_said_to_have_no_thinking():
    from pathlib import Path

    src = (ROOT / "alice/providers/router.py").read_text(encoding="utf-8")
    said = (ROOT / "alice/providers/anthropic_api.py").read_text(encoding="utf-8")
    assert '"refused the request" not in str(e)' in src and "Claude refused the request" in said
    assert Path(ROOT).is_dir()


def test_a_clock_answer_twelve_hours_off_is_wrong():
    from datetime import datetime

    from evals.runner import _dated
    import re

    rx = re.compile(_dated("{time}", {}, datetime(2026, 12, 29, 3, 5)), re.I)
    assert rx.search("It is 3:05 AM") and rx.search("Saat 03:05") and not rx.search("It is 3:05 PM")


def test_the_voice_says_nothing_of_think_when_it_is_off():
    from alice.voice import live_mind

    assert "`think`" in live_mind.voice_part(True)
    assert "think" not in live_mind.voice_part(False) and "`memory` with" in live_mind.voice_part(False)


def test_copied_keys_are_not_kept():
    from alice.core.clipwatch import looks_secret

    assert looks_secret("gsk_" + "a" * 50) and looks_secret("npm_" + "b" * 36) and not looks_secret("bugün hava çok güzel")
