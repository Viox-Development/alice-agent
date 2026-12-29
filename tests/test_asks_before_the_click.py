"""Every way of clicking asks before a button that sends, pays or deletes; a spoken yes is for the step it was asked about."""

from __future__ import annotations

import io
import tomllib
from types import SimpleNamespace

import pytest

from alice.config import DEFAULT_CONFIG_TOML, Config
from alice.tools import atspi, browser, macax
from alice.tools.base import ToolContext, ToolError
from alice.voice.live import LiveUI

DEFAULTS = tomllib.loads(DEFAULT_CONFIG_TOML)


@pytest.fixture()
def ctx(tmp_path):
    return ToolContext(cwd=tmp_path, config=Config(DEFAULTS))


class _Loc:
    def __init__(self, name, role="button"):
        self.said = [name, role]

    def evaluate(self, _script, timeout=0):
        return self.said


# ---------------------------------------------------------------- browser
@pytest.mark.parametrize("name", ["Gönder", "Satın al", "Delete account"])
def test_a_page_s_button_that_sends_pays_or_deletes_is_not_pressed_unasked(ctx, name):
    with pytest.raises(ToolError, match="STOPPED"):  # nobody is there to say yes
        browser._ask_first(ctx, "click", _Loc(name), browser.BUTTON_JS)


def test_an_ordinary_button_or_link_is_pressed(ctx):
    browser._ask_first(ctx, "click", _Loc("Menu"), browser.BUTTON_JS)
    browser._ask_first(ctx, "click", _Loc("", ""), browser.BUTTON_JS)


def test_a_password_field_of_a_page_asks(ctx):
    with pytest.raises(ToolError, match="STOPPED"):
        browser._ask_first(ctx, "type", _Loc("", "password"), browser.FIELD_JS)


def test_the_browser_opens_web_pages_and_the_folder_s_own_files(ctx, tmp_path):
    page = tmp_path / "index.html"
    page.write_text("<p>hi</p>", encoding="utf-8")
    for url in ("example.com", "https://example.com", "http://localhost:3000", "localhost:3000", "about:blank", page.as_uri()):
        browser._may_open(ctx, url)


@pytest.mark.parametrize("url", ["file:///C:/Users/x/.ssh/id_rsa", "file:///etc/passwd", "javascript:alert(1)", "data:text/html,x",
                                 "file://server/share/x.html", "view-source:file:///etc/passwd"])
def test_the_browser_opens_no_other_file_and_no_script(ctx, url):
    with pytest.raises(ToolError):
        browser._may_open(ctx, url)


def test_a_key_file_in_the_folder_is_not_opened_in_the_browser(ctx, tmp_path):
    env = tmp_path / ".env"
    env.write_text("KEY=1", encoding="utf-8")
    with pytest.raises(ToolError):
        browser._may_open(ctx, env.as_uri())


# ---------------------------------------------------------------- voice
def test_a_spoken_yes_is_for_the_step_it_was_asked_about():
    ui = LiveUI()
    assert ui.ask_permission("run_command", "git status", "exec") == "n"
    ui.heard("evet")
    assert ui.ask_permission("run_command", "git push --force", "danger") == "n", "another step took the yes"
    ui.heard("evet")
    assert ui.ask_permission("run_command", "git push --force", "danger") == "y"
    assert ui.ask_permission("run_command", "git push --force", "danger") == "n", "one yes, one step"


def test_a_yes_long_after_the_question_is_none(monkeypatch):
    ui = LiveUI()
    ui.ask_permission("run_command", "x", "exec")
    ui.heard("tamam")
    ui.asked_at -= ui.ANSWER_WITHIN + 1
    assert ui.ask_permission("run_command", "x", "exec") == "n"


# ---------------------------------------------------------------- terminal
def test_a_closed_input_says_no(monkeypatch):
    from alice import cli
    from alice.core import cli as core_cli

    def closed(*_a, **_k):
        raise EOFError

    out = io.StringIO()
    monkeypatch.setattr(cli, "console", SimpleNamespace(input=closed, print=lambda *a, **k: out.write(str(a))))
    ui = cli.RichUI.__new__(cli.RichUI)
    ui._spin_stop = ui._live_stop = lambda: None
    assert ui.ask_permission("run_command", "x", "exec") == "n"
    monkeypatch.setattr(core_cli, "console", SimpleNamespace(input=closed))
    assert core_cli._confirm("?") is False
    monkeypatch.setattr(core_cli, "console", SimpleNamespace(input=lambda *_a: ""))
    assert core_cli._confirm("?") is False


def test_the_terminal_s_choices_are_seen_and_sends_are_never_for_good(monkeypatch):
    from rich.console import Console

    from alice import cli

    out, answers = io.StringIO(), iter(["p", "n"])
    console = Console(file=out, width=200)
    monkeypatch.setattr(console, "input", lambda prompt: (console.print(prompt), next(answers))[1])
    monkeypatch.setattr(cli, "console", console)
    ui = cli.RichUI.__new__(cli.RichUI)
    ui._spin_stop = ui._live_stop = lambda: None
    assert ui.ask_permission("mail", "x", "send") == "n", "p was taken for a send"
    assert "[y]" in out.getvalue() and "[p]" not in out.getvalue()


def test_the_welcome_s_git_call_runs_no_program_of_the_folder(monkeypatch, tmp_path):
    import subprocess

    from alice import cli

    seen = []
    monkeypatch.setattr(subprocess, "run", lambda args, **k: seen.append(args) or SimpleNamespace(returncode=0, stdout=""))
    cli._uncommitted(tmp_path)
    assert "core.fsmonitor=false" in seen[-1]


# ---------------------------------------------------------------- apps kept away
def test_the_plain_mouse_leaves_a_kept_app_alone(ctx, monkeypatch):
    from alice.safety import privacy
    from alice.tools import computer

    data = {**DEFAULTS, "safety": {**DEFAULTS.get("safety", {}), "never_capture_apps": ["bank"]}}
    ctx.config = Config(data)
    win = privacy.WindowInfo("My Bank", "bank.exe", (0, 0, 500, 500), True)
    monkeypatch.setattr(privacy, "foreground_window", lambda: win)
    monkeypatch.setattr(privacy, "visible_windows", lambda: [win])
    for action, at in (("click", (10, 10)), ("type", None), ("key", None), ("scroll", (10, 10))):
        with pytest.raises(ToolError, match="keeps from ALICE"):
            computer.ask_first(ctx, action, at)


# ---------------------------------------------------------------- Linux and macOS
class _Acc:
    def __init__(self, role, name="", kids=(), states=()):
        self.role, self.name, self.kids, self.states = role, name, list(kids), set(states)

    def get_role_name(self):
        return self.role

    def get_name(self):
        return self.name

    def get_child_count(self):
        return len(self.kids)

    def get_child_at_index(self, i):
        return self.kids[i]

    def get_state_set(self):
        return SimpleNamespace(contains=lambda s: s in self.states)

    def get_component_iface(self):
        return SimpleNamespace(get_accessible_at_point=lambda x, y, _c: self.kids[0] if self.kids else None)


def _atspi(win):
    return SimpleNamespace(StateType=SimpleNamespace(ACTIVE="ACTIVE", FOCUSED="FOCUSED", EDITABLE="EDITABLE"),
                           CoordType=SimpleNamespace(SCREEN=0),
                           get_desktop=lambda _i: _Acc("desktop", kids=[_Acc("application", kids=[win])]))


def test_linux_knows_the_button_under_a_point_and_the_password_field():
    send = _Acc("push button", "Send", [_Acc("image")])
    assert atspi.at_point(5, 5, _atspi(_Acc("frame", "Mail", [send], {"ACTIVE"}))) == ("Send", "Button")
    secret = _Acc("password text", "Password", states={"FOCUSED", "EDITABLE"})
    assert atspi.keyboard_field(_atspi(_Acc("frame", "Mail", [_Acc("panel", kids=[secret])], {"ACTIVE"}))) == ("Password", "password")


def test_a_mac_knows_the_button_under_a_point_and_the_password_field():
    def thing(role, title="", sub=""):
        return SimpleNamespace(role=role, title=title, subrole=sub)

    mac = SimpleNamespace(window_at=lambda x, y: SimpleNamespace(pid=7), thing_at=lambda p, x, y: thing("AXImage"),
                          parent=lambda t: thing("AXButton", "Send"), active_pid=lambda: 7,
                          caret=lambda p: thing("AXTextField", "Password", "AXSecureTextField"))
    assert macax.at_point(5, 5, mac) == ("Send", "Button")
    assert macax.keyboard_field(mac) == ("Password", "password")


def test_a_mac_s_password_is_not_listed():
    row = macax.SEP.join(["AXSecureTextField", "Password", "hunter2", "0", "0", "50", "20"])
    _title, items = macax.parse("Window\n" + row)
    assert items[0]["password"] and items[0]["value"] == ""
