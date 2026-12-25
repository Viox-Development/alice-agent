"""The look of the terminal chat (alice/termui.py): first screen, command menu, and the status line under the input."""

from __future__ import annotations

import asyncio
import contextlib
import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from prompt_toolkit import PromptSession
from prompt_toolkit.application.current import create_app_session, set_app
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout.mouse_handlers import MouseHandlers
from prompt_toolkit.layout.screen import Screen, WritePosition
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from alice import cli, termui
from alice.permissions import Permissions
from alice.providers.router import Router
from alice.tools.base import ToolContext
from tests.conftest import make_config


@pytest.fixture
def terminal():
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        yield inp


def _session(workdir):
    cfg = make_config({"brain": ["a:m1"]})
    agent = SimpleNamespace(permissions=Permissions("auto"), decider=None, compact_at=50000, context_tokens=lambda: 0)
    return cli.make_prompt_session(agent, Router(cfg, lists={}), ToolContext(cwd=workdir, config=cfg))


def _draw(ps: PromptSession, typed: str = "", menu: bool = False, rows: int = 30, columns: int = 80) -> list[str]:
    """What the layout puts on a terminal of this size, row by row, after `typed`."""
    screen = Screen()

    async def draw() -> None:  # prompt_toolkit draws from inside its event loop
        ps.message = "› "
        ps.default_buffer.document = Document(typed)
        if menu:
            ps.default_buffer._set_completions(list(ps.completer.get_completions(Document(typed), CompleteEvent())))
        ps.app.layout.container.write_to_screen(screen, MouseHandlers(), WritePosition(0, 0, columns, rows), "", True,
                                                None)
        screen.draw_all_floats()

    with set_app(ps.app):
        asyncio.run(draw())
    return ["".join(screen.data_buffer[y][x].char for x in range(columns)).rstrip() for y in range(rows)]


def _names(text: str, cwd: Path) -> list[str]:
    return [c.text for c in termui.SlashCompleter(lambda: cwd).get_completions(Document(text), CompleteEvent())]


def test_status_line_is_right_under_the_input_in_a_tall_terminal(terminal, workdir):
    ps = _session(workdir)
    rows = _draw(ps)
    assert rows[0] == rows[2] == "─" * 80
    assert rows[1].startswith("› Write what you need")
    assert "mode: auto" in rows[3] and "a:m1" in rows[3]
    assert not any(rows[4:])
    rows = _draw(ps, "one\ntwo")
    assert rows[1:3] == ["› one", "  two"] and "mode: auto" in rows[4]


def test_command_menu_opens_between_the_input_and_the_status_line(terminal, workdir):
    rows = _draw(_session(workdir), "/mo", menu=True)
    assert "/mode" in rows[3] and "Permission mode" in rows[3] and "/model" in rows[4]
    assert "mode: auto" in rows[5]


def test_commands_match_by_prefix_and_only_in_the_first_word(workdir):
    assert _names("/mo", workdir) == ["/mode", "/model"]
    assert "/exit" in _names("/", workdir)
    assert _names("/model br", workdir) == _names("hello", workdir) == _names("see /mo", workdir) == []


def test_commands_of_the_app_are_left_out_unless_the_user_wrote_one(workdir):
    assert not {"/" + n for n in termui.APP_ONLY} & set(_names("/", workdir))
    folder = workdir / ".alice" / "commands"
    folder.mkdir(parents=True)
    (folder / "deploy.md").write_text("---\ndescription: Ship it\n---\nShip $ARGUMENTS", encoding="utf-8")
    assert _names("/dep", workdir) == ["/deploy"]


def test_tab_opens_the_menu_then_goes_through_it(terminal, workdir):
    ps = _session(workdir)
    tab = next(b.handler for b in ps.key_bindings.bindings if b.keys == (Keys.ControlI,))
    calls = []
    buf = SimpleNamespace(complete_state=None, complete_next=lambda: calls.append("next"),
                          start_completion=lambda select_first: calls.append("open"))
    tab(SimpleNamespace(current_buffer=buf))
    buf.complete_state = object()
    tab(SimpleNamespace(current_buffer=buf))
    assert calls == ["open", "next"]


def test_a_typed_message_is_returned(terminal, workdir):
    terminal.send_text("hello there\r")
    assert _session(workdir).prompt("› ") == "hello there"


def test_fit_leaves_out_the_last_parts_first():
    parts = [[("", "mode")], [("", "model")], [("", "folder")]]
    assert "".join(t for _s, t in termui.fit(parts, 80)) == " mode · model · folder"
    assert "".join(t for _s, t in termui.fit(parts, 14)) == " mode · model"
    assert "".join(t for _s, t in termui.fit(parts, 2)) == " mode"  # the first part always stays


def _shown(width: int = 100, **kw) -> str:
    info = termui.Welcome(**{"version": "1.2.3", "model": "a:m1", "mode": "auto", "cwd": Path("some[dir]"), **kw})
    buf = io.StringIO()
    Console(file=buf, width=width, color_system=None).print(info.render(width))
    return buf.getvalue()


def test_welcome_of_a_later_start_has_the_last_chats_and_the_folder():
    text = _shown(chats=[("2 h ago", "the [jump] bug")], branch="main", changes=3)
    assert termui.LOGO[0] in text and "v1.2.3" in text and "a:m1 · auto · some[dir]" in text
    assert "2 h ago  the [jump] bug" in text and "main · 3 changes" in text and "/resume" in text
    assert "First steps" not in text and "No model" not in text


def test_welcome_of_a_first_start_has_the_first_steps():
    text = _shown(first=True)
    assert "First steps" in text and "/init" in text and "/resume" not in text


def test_welcome_says_when_no_model_can_answer():
    text = _shown(model="", answers=False)
    assert "No model can answer yet" in text and "alice app" in text and "no model · auto" in text


@pytest.mark.parametrize("width, logo", [(100, True), (78, True), (60, True), (41, True), (30, False)])
def test_welcome_fits_the_terminal(width, logo):
    text = _shown(width, chats=[("2 h ago", "a long title " * 10)], branch="main", changes=None)
    assert all(len(line) <= width for line in text.splitlines())
    assert (termui.LOGO[0] in text) is logo and "Last chats" in text


def test_the_light_goes_over_the_name_only_on_the_first_start(monkeypatch):
    slept = []
    monkeypatch.setattr(termui.time, "sleep", slept.append)
    info = termui.Welcome("1.2.3", "a:m1", "auto", Path("x"))
    for first, terminal in ((False, True), (True, False)):  # a later start, and output that goes to a file
        info.first = first
        termui.show_welcome(Console(file=io.StringIO(), width=100, force_terminal=terminal), info)
    assert slept == []
    info.first = True
    termui.show_welcome(Console(file=io.StringIO(), width=100, force_terminal=True, _environ={"TERM": "xterm"}), info)
    assert sum(slept) == pytest.approx(termui.SWEEP_SECONDS)


def test_logo_is_ink_and_the_light_on_its_way_is_gold():
    assert termui.logo().plain.splitlines() == list(termui.LOGO)
    seen = [{str(span.style) for span in termui.logo(lit).spans} for lit in (0, 0.5, 1)]
    assert seen == [{termui.LINE}, {"bold", termui.GOLD, termui.LINE}, {"bold"}]


def test_colors_are_the_tints_of_the_app():
    css = (Path(termui.__file__).parent / "app" / "static" / "atelier.css").read_text(encoding="utf-8")
    for name in ("ORANGE", "BLUE", "GREEN", "VIOLET", "RED"):
        assert f"--at-tint-{name.lower()}: {getattr(termui, name)};" in css
    assert f"--at-tint-yellow: {termui.GOLD};" in css


@pytest.mark.parametrize("minutes, said", [(0, "1 min ago"), (59, "59 min ago"), (125, "2 h ago"), (3000, "2 days ago")])
def test_since(minutes, said):
    assert termui.since(1000, 1000 + minutes * 60) == said


def _router(url: str) -> SimpleNamespace:
    return SimpleNamespace(providers_cfg={"p": SimpleNamespace(base_url=url)})


def test_a_local_model_answers_only_while_its_server_runs(monkeypatch):
    import socket

    asked = []

    def connect(address, timeout):
        asked.append(address)
        if address[1] == 1:
            raise ConnectionRefusedError
        return contextlib.nullcontext()

    monkeypatch.setattr(socket, "create_connection", connect)
    assert cli._answers(_router("http://localhost:11434/v1"), "p:m")
    assert not cli._answers(_router("http://127.0.0.1:1/v1"), "p:m")
    assert cli._answers(_router("https://api.example.com/v1"), "p:m")  # not asked: that would be a request
    assert asked == [("localhost", 11434), ("127.0.0.1", 1)]
    assert not cli._answers(_router("http://localhost:1"), "")


def test_uncommitted_counts_files_and_gives_up_quietly(monkeypatch, tmp_path):
    import subprocess

    answers = [subprocess.CompletedProcess([], 0, b" M a.py\n?? b.py\n"), subprocess.CompletedProcess([], 128, b""),
               subprocess.TimeoutExpired("git", 1.5)]

    def run(*args, **kw):
        got = answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(subprocess, "run", run)
    assert [cli._uncommitted(tmp_path) for _i in range(3)] == [2, None, None]


def test_welcome_is_a_first_start_until_there_is_a_chat(workdir):
    from alice import session as sess
    from alice.config import alice_home

    cfg = make_config({"brain": ["a:m1"]})
    args = (SimpleNamespace(permissions=Permissions("ask")), Router(cfg, lists={}), ToolContext(cwd=workdir, config=cfg))
    info = cli._welcome(*args)
    assert info.first and info.mode == "ask" and info.model == "a:m1" and info.chats == []
    sess.save("20250101-000000", [{"role": "system"}, {"role": "user", "content": "fix the jump"}], workdir)
    info = cli._welcome(*args)
    assert not info.first and info.chats == [("1 min ago", "fix the jump")]
    (sess.sessions_dir() / "20250101-000000.json").unlink()
    (alice_home() / "history").write_text("", encoding="utf-8")
    assert not cli._welcome(*args).first


@pytest.mark.parametrize("level, color", [("err", termui.RED), ("warn", termui.GOLD)])
def test_the_light_has_the_color_of_the_note(monkeypatch, level, color):
    said = []
    monkeypatch.setattr(cli.console, "print", lambda text: said.append(text))
    cli.RichUI().info("a [note]", level)
    assert said == [f"[{color}]{termui.LIGHT} a \\[note][/]"]


@pytest.mark.parametrize("word", ["exit", "QUIT"])
def test_exit_without_a_slash_leaves_the_chat(monkeypatch, workdir, word):
    agent = SimpleNamespace(messages=[{"role": "system", "content": "s"}], permissions=Permissions("auto"),
                            run_turn=lambda text: pytest.fail(f"{text!r} went to the model"))
    monkeypatch.setattr(cli, "make_prompt_session", lambda *a: SimpleNamespace(prompt=lambda *a, **k: word))
    monkeypatch.setattr(cli, "cleanup", lambda c: None)
    cfg = make_config({"brain": ["a:m1"]})
    cli.repl(agent, Router(cfg, lists={}), ToolContext(cwd=workdir, config=cfg), cfg, resume=None)
