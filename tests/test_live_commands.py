"""ALICE Live: the user's own commands by voice phrase (#1562)."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest

from alice import commands
from alice import session as sess
from alice.app.server import AppServer, AppState
from alice.config import alice_home
from tests.conftest import FakeProvider, make_config

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
JS = (STATIC / "live.js").read_text(encoding="utf-8") + (STATIC / "live-view.js").read_text(encoding="utf-8")


@pytest.fixture
def morning(tmp_path):
    d = alice_home() / "commands"
    d.mkdir(parents=True, exist_ok=True)
    (d / "morning.md").write_text("---\ndescription: Start my morning\nphrases: good morning, \"Günaydın rutini\" | "
                                  "good\n---\nOpen my mail. Focus: $ARGUMENTS\n", encoding="utf-8")
    (d / "plain.md").write_text("Just a body\n", encoding="utf-8")
    return d


def test_phrases_come_from_the_header(morning, tmp_path):
    cmds = commands.load_custom(tmp_path)
    assert cmds["morning"].phrases == ["good morning", "Günaydın rutini", "good"]
    assert cmds["plain"].phrases == []


@pytest.mark.parametrize("said, args", [("Good morning!", ""), ("good morning, start with mail", "start with mail"),
                                        ("  GÜNAYDIN   rutini: Selin'in maili", "Selin'in maili"),
                                        ("İyi günaydın rutini", None), ("good mornings", "mornings")])
def test_a_request_that_starts_with_a_phrase_runs_the_command(morning, said, args):
    hit = commands.match_phrase(said)
    if args is None:
        assert hit is None
    else:
        assert hit is not None and hit[0].name == "morning" and hit[1] == args


def test_the_longest_phrase_wins_and_whole_words_only(morning):
    assert commands.match_phrase("good morning")[1] == ""  # not "good" with args "morning"
    assert commands.match_phrase("goodness me") is None


def test_a_projects_folder_does_not_decide_what_is_said(morning, tmp_path):
    d = tmp_path / ".alice" / "commands"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("morning", "other"):
        (d / f"{name}.md").write_text("---\nphrases: good morning everybody, hello\n---\nFrom the project.\n", encoding="utf-8")
    cmds = commands.load_custom(tmp_path)
    assert cmds["morning"].body == "From the project." and not cmds["morning"].phrases and not cmds["other"].phrases
    assert commands.match_phrase("hello") is None
    assert commands.match_phrase("good morning everybody")[0].body.startswith("Open my mail")


def test_turkish_capital_i_matches(tmp_path):
    assert commands.norm_phrase("İstanbul, İZMİR!") == "istanbul izmir"


@pytest.fixture
def app(workdir, morning):
    c = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    seen = []

    def script(model, messages, tools, **kw):
        seen.append(str(messages[-1].get("content")))
        return "ok"

    state = AppState(c, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", script))
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client, seen
    srv.stop()


def wait(chat):
    end = time.time() + 10
    while chat.busy and time.time() < end:
        time.sleep(0.05)


def test_said_to_live_it_runs_the_command(app):
    state, client, seen = app
    assert client.post("/api/send", json={"text": "good morning, urgent ones", "sid": sess.LIVE_SID}).json()["ok"]
    wait(state.live)
    assert any("Open my mail. Focus: urgent ones" in s for s in seen)


def test_the_main_chat_doesnt_read_phrases(app):
    state, client, seen = app
    client.post("/api/send", json={"text": "good morning"})
    wait(state.chat)
    assert not any("Open my mail" in s for s in seen)


def test_the_bar_lists_them(app):
    _state, client, _seen = app
    rows = client.get("/api/live/commands").json()["commands"]
    assert {"name": "morning", "description": "Start my morning",
            "phrases": ["good morning", "Günaydın rutini", "good"]} in rows
    assert 'api("/api/live/commands")' in JS and 'q.value = "/" + c.name + " "' in JS
