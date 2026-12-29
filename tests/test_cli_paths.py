"""alice/cli.py: the paths the other cli tests leave out (JSON output, key bindings, doctor lines, app start-up
notices, attaching to the core, console-less start, the rest of the subcommand dispatch)."""

from __future__ import annotations

import importlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

from alice import cli
from alice.config import alice_home, init_home, set_config_value
from alice.permissions import Permissions
from alice.providers.router import Router
from alice.tools.base import ToolResult
from tests.conftest import make_config


@pytest.fixture
def out(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buf, width=200, highlight=False, color_system=None))
    return buf.getvalue


# ------------------------------------------------------------------ RichUI / JsonUI
def test_ask_permission_project_answer(monkeypatch, out):
    answers = iter(["proje", "proje", "n"])
    monkeypatch.setattr(cli.console, "input", lambda prompt="": next(answers))
    assert cli.RichUI().ask_permission("write_file", "a.txt", "write") == "p"
    assert cli.RichUI().ask_permission("mail", "x", "send") == "n"  # nothing that sends is allowed for good: asked again


def test_json_ui_stream_events_and_notes():
    buf = io.StringIO()
    ui = cli.JsonUI(buf, stream=True)
    ui.stream_start()
    ui.stream_delta("Mer")
    ui.stream_reset()
    ui.stream_end("Merhaba", "a:m1")
    ui.stream_end("", "a:m1")  # the same model is listed once
    ui.tool_start("c1", "read_file", "a.txt")
    ui.tool_end("c1", "read_file", ToolResult("x" * 5000, is_error=True))
    assert ui.ask_permission("run_command", "rm x", "danger") == "n"
    ui.info("key missing")
    events = [json.loads(line) for line in buf.getvalue().splitlines()]
    assert [e["type"] for e in events] == ["delta", "reset", "assistant", "assistant", "tool_use", "tool_result",
                                         "permission_denied", "info"]
    assert events[5]["is_error"] is True and len(events[5]["text"]) == 4000
    assert ui.models == ["a:m1"] and ui.tools == ["read_file"] and ui.errors == ["key missing"]


def test_json_ui_without_stream_writes_nothing():
    buf = io.StringIO()
    ui = cli.JsonUI(buf)
    ui.stream_reset()
    ui.info("note")
    assert buf.getvalue() == "" and ui.errors == ["note"]


# ------------------------------------------------------------------ prompt key bindings
class _Buf:
    def __init__(self, text):
        self.document = SimpleNamespace(text_before_cursor=text)
        self.ops = []

    def delete_before_cursor(self, n):
        self.ops.append(("delete", n))

    def insert_text(self, t):
        self.ops.append(("insert", t))

    def validate_and_handle(self):
        self.ops.append(("submit",))


def test_prompt_enter_backslash_and_newline_bindings(workdir):
    from prompt_toolkit.application.current import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.keys import Keys
    from prompt_toolkit.output import DummyOutput

    from alice.tools.base import ToolContext

    cfg = make_config({"brain": ["a:m1"]})
    agent = SimpleNamespace(permissions=Permissions("auto"), decider=None, compact_at=50000,
                            context_tokens=lambda: 0)
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        ps = cli.make_prompt_session(agent, Router(cfg, lists={}), ToolContext(cwd=workdir, config=cfg))
        binds = {b.keys: b.handler for b in ps.key_bindings.bindings}
    enter = binds[(Keys.ControlM,)]
    cont = _Buf("first line\\")
    enter(SimpleNamespace(current_buffer=cont))
    assert cont.ops == [("delete", 1), ("insert", "\n")]
    done = _Buf("send this")
    enter(SimpleNamespace(current_buffer=done))
    assert done.ops == [("submit",)]
    for keys in ((Keys.Escape, Keys.ControlM), (Keys.ControlJ,)):
        buf = _Buf("")
        binds[keys](SimpleNamespace(current_buffer=buf))
        assert buf.ops == [("insert", "\n")]


def test_repl_keeps_going_when_the_session_cannot_be_saved(monkeypatch, workdir, out):
    from alice import session as sess

    cfg = make_config({"brain": ["a:m1"]})
    turns = []
    agent = SimpleNamespace(messages=[{"role": "system", "content": "s"}], run_turn=turns.append,
                            permissions=Permissions("auto"))
    inputs = iter(["hello"])

    class PS:
        def prompt(self, msg, default=""):
            try:
                return next(inputs)
            except StopIteration:
                raise EOFError from None

    def full_disk(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(sess, "save", full_disk)
    monkeypatch.setattr(cli, "make_prompt_session", lambda *a: PS())
    cleaned = []
    monkeypatch.setattr(cli, "cleanup", cleaned.append)
    ctx = SimpleNamespace(cwd=workdir, state={})
    cli.repl(agent, Router(cfg, lists={}), ctx, cfg, resume=None)
    assert turns == ["hello"] and cleaned == [ctx]


# ------------------------------------------------------------------ doctor
def test_doctor_connect_skips_when_there_are_no_connections(monkeypatch, out):
    from alice.connect import manifest

    monkeypatch.setattr(manifest, "discover", lambda cfg: ({}, ["ignored"]))
    cli._doctor_connect(make_config({}))
    assert out() == ""


def test_doctor_connect_lists_ready_waiting_and_errors(monkeypatch, out):
    from alice.connect import manifest, runner

    found = {"a": SimpleNamespace(label="Spotify", ok=True), "b": SimpleNamespace(label="Steam", ok=False)}
    monkeypatch.setattr(manifest, "discover", lambda cfg: (found, ["bad.toml: no name"]))
    monkeypatch.setattr(runner, "ready", lambda m: (m.ok, "" if m.ok else "key missing"))
    cli._doctor_connect(make_config({}))
    text = out()
    assert "Connections: Spotify" in text and "waiting: Steam (key missing)" in text and "bad.toml: no name" in text


def test_doctor_connect_none_ready(monkeypatch, out):
    from alice.connect import manifest, runner

    monkeypatch.setattr(manifest, "discover", lambda cfg: ({"b": SimpleNamespace(label="Steam")}, []))
    monkeypatch.setattr(runner, "ready", lambda m: (False, "sign in"))
    cli._doctor_connect(make_config({}))
    assert "none ready" in out() and "Steam (sign in)" in out()


@pytest.mark.parametrize("info,expected", [
    (SimpleNamespace(error="no git", available=False, local="", remote=""), "no git"),
    (SimpleNamespace(error="", available=True, local="abcdef123", remote="9876543ff"),
     "new version available (9876543) · update mode: notify"),
    (SimpleNamespace(error="", available=False, local="abcdef123", remote=""), "@ abcdef1  up to date"),
])
def test_doctor_update_lines(monkeypatch, out, info, expected):
    from alice import updater

    monkeypatch.setattr(updater, "settings", lambda cfg: {"mode": "notify"})
    monkeypatch.setattr(updater, "check", lambda cfg, timeout, details: info)
    cli._doctor_update(make_config({}))
    assert expected in out()


def test_doctor_update_check_failure_is_one_line(monkeypatch, out):
    from alice import updater

    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(updater, "check", boom)
    cli._doctor_update(make_config({}))
    assert "could not check the version: network down" in out()


def test_doctor_shows_provider_errors_and_a_working_decision(monkeypatch, out):
    from alice import doctor as doc

    cfg = make_config({"brain": ["a:m1"]})
    monkeypatch.setattr(type(cfg), "provider_errors", lambda self: {"groq": "no base_url"})
    monkeypatch.setattr(cli, "_doctor_update", lambda cfg: None)
    monkeypatch.setattr(cli, "_doctor_connect", lambda cfg: None)
    monkeypatch.setattr(doc, "probe_providers", lambda cfg: [
        {"name": "a", "key": "yok", "env": "A_KEY", "model": "m1", "status": "skip", "detail": "no key"}])
    monkeypatch.setattr(doc, "run_all", lambda cfg, cwd: [
        SimpleNamespace(status="warn", name="playwright", detail="missing", fix="pip install playwright")])

    class Decision(dict):
        latency = 0.042
        engine = "llm:fast"

    class Dec:
        names = ["llm:fast"]

        def decide(self, obs, qs):
            return Decision(next=SimpleNamespace(value="click_signin", confidence=0.9),
                            done=SimpleNamespace(value=0.1))

    monkeypatch.setattr(cli.Decider, "from_config", staticmethod(lambda cfg, router, **kw: Dec()))
    assert cli.doctor(cfg) == 0
    text = out()
    assert "[providers.groq] not used: no base_url" in text
    assert "test decision: next=click_signin (0.90), done=0.10" in text and "42 ms, llm:fast" in text
    assert "no A_KEY" in text and "→ pip install playwright" in text


# ------------------------------------------------------------------ reflex
def _reflex(monkeypatch, run):
    from alice.reflex import agent, observers

    monkeypatch.setattr(observers, "BrowserObserver", lambda ctx, url: SimpleNamespace(url=url))

    class Agent:
        def __init__(self, *a, **k):
            pass

        def run(self, goal, max_steps, inputs):
            return run()

    monkeypatch.setattr(agent, "ScreenAgent", Agent)
    monkeypatch.setattr(cli, "cleanup", lambda ctx: None)
    return SimpleNamespace(target="browser", url="https://example.com", title=None, input=None, goal="sign in",
                           max_steps=3, close=False)


def test_reflex_browser_waits_for_enter_before_closing(monkeypatch, out):
    a = _reflex(monkeypatch, lambda: SimpleNamespace(status="steps_done", report=lambda: "report"))
    asked = []
    monkeypatch.setattr(cli.console, "input", lambda prompt="": asked.append(prompt) or "")
    assert cli.reflex_cmd(make_config({"fast": ["a:x"]}), a) == 0
    assert asked and "Enter to close the browser" in asked[0]


def test_reflex_without_a_separate_browser_says_what_to_do(monkeypatch, out):
    from alice.tools.base import ToolError
    from alice.tools.browser import NO_SEPARATE

    def no_browser():
        raise ToolError(NO_SEPARATE)

    a = _reflex(monkeypatch, no_browser)
    assert cli.reflex_cmd(make_config({"fast": ["a:x"]}), a) == 1
    text = out()
    assert "--remote-debugging-port=9222" in text and "[agent]" in text and NO_SEPARATE not in text


def test_reflex_other_tool_error_is_printed(monkeypatch, out):
    from alice.tools.base import ToolError

    def fail():
        raise ToolError("page closed [x]")

    a = _reflex(monkeypatch, fail)
    assert cli.reflex_cmd(make_config({"fast": ["a:x"]}), a) == 1
    assert "page closed [x]" in out()


# ------------------------------------------------------------------ workspace / core
def test_default_workspace_survives_bad_config_and_unwritable_home(monkeypatch, tmp_path):
    def broken(*a, **k):
        raise ValueError("bad toml")

    monkeypatch.setattr(cli, "load_config", broken)
    home = tmp_path / "home"
    home.mkdir()
    (home / "ALICE").write_text("a file, not a folder", encoding="utf-8")  # mkdir fails with an OSError
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert cli.default_workspace() == home


def _core(monkeypatch, in_core=True, attach=None):
    from alice.app import host, window

    monkeypatch.setattr(cli, "load_config", lambda: SimpleNamespace(data={"app": {"in_core": in_core}}))
    monkeypatch.setattr(host, "attach", attach or (lambda: "http://127.0.0.1:5/?t=secret"))
    monkeypatch.setattr(host, "follow", lambda url: "watcher")
    opened = []
    monkeypatch.setattr(window, "open_window", lambda url, watch: opened.append((url, watch)))
    return opened


def test_attach_to_core_off_in_config(monkeypatch):
    opened = _core(monkeypatch, in_core=False)
    assert cli._attach_to_core() is None and opened == []


def test_attach_to_core_failure_or_no_url_falls_back(monkeypatch):
    def boom():
        raise ConnectionError("core down")

    _core(monkeypatch, attach=boom)
    assert cli._attach_to_core() is None
    _core(monkeypatch, attach=lambda: "")
    assert cli._attach_to_core() is None


def test_attach_to_core_opens_window_without_the_token_in_the_output(monkeypatch, out):
    opened = _core(monkeypatch)
    assert cli._attach_to_core() == 0
    assert opened == [("http://127.0.0.1:5/?t=secret", "watcher")]
    assert "http://127.0.0.1:5/" in out() and "secret" not in out()


def test_attach_to_core_ctrl_c_closes_the_window(monkeypatch):
    from alice.app import window

    _core(monkeypatch)

    def ctrl_c(url, watch):
        raise KeyboardInterrupt

    monkeypatch.setattr(window, "open_window", ctrl_c)
    assert cli._attach_to_core() == 0


# ------------------------------------------------------------------ app start-up notices
def _app(monkeypatch, *, boot="ok", rollback=None, announcement=None, added=()):
    from alice import updater
    from alice.app import server, window

    seen = {"infos": [], "restarts": []}

    class State:
        def __init__(self, cfg, cwd, mode):
            self.ui = SimpleNamespace(info=seen["infos"].append)
            self.router = SimpleNamespace(first_available=lambda role: "a:m")

        def watch_updates(self, pending):
            pass

    class Server:
        url = "http://127.0.0.1:1/"

        def __init__(self, state, port):
            pass

        def start(self):
            return self

        def stop(self):
            seen["stopped"] = True

    monkeypatch.setattr(server, "AppState", State)
    monkeypatch.setattr(server, "AppServer", Server)
    monkeypatch.setattr(window, "open_window", lambda url, prefer: None)
    monkeypatch.setattr(updater, "boot_check", lambda: boot)
    monkeypatch.setattr(updater, "restart", lambda *a, **k: seen["restarts"].append(k))
    monkeypatch.setattr(updater, "startup_update", lambda *a, **k: None)
    for name in ("mark_running", "watch_health", "mark_app", "clear_app"):
        monkeypatch.setattr(updater, name, lambda: None)
    monkeypatch.setattr(updater, "consume_rollback", lambda who: rollback)
    monkeypatch.setattr(updater, "consume_announcement", lambda who: announcement)
    monkeypatch.setattr(cli, "refresh_home", lambda: list(added))
    return seen


def test_app_restarts_after_a_rolled_back_boot(monkeypatch, workdir, out):
    seen = _app(monkeypatch, boot="rolled")
    assert cli.app_cmd(["--cwd", str(workdir), "--window", "browser"]) == 0
    assert seen["restarts"] == [{"env": {"ALICE_RESTARTED": "1"}}]
    assert "went back to the previous one" in out()


def test_app_tells_about_new_keys_rollback_and_changes(monkeypatch, workdir):
    changes = [f"change {i}" for i in range(10)]
    seen = _app(monkeypatch, added=["GROQ_API_KEY", "MISTRAL_API_KEY"],
                rollback={"from": "aaaaaaaaa", "to": "bbbbbbbbb", "reason": "crashed"},
                announcement={"from": "1111111111", "to": "2222222222", "changes": changes})
    assert cli.app_cmd(["--cwd", str(workdir), "--window", "browser"]) == 0
    infos = "\n".join(seen["infos"])
    assert "New key fields arrived: GROQ_API_KEY, MISTRAL_API_KEY" in infos
    assert "(aaaaaaa) didn't start" in infos and "(bbbbbbb)" in infos and "Reason: crashed" in infos
    assert "(1111111 → 2222222)" in infos and "- change 7" in infos and "- change 8" not in infos
    assert "… and 2 more changes" in infos and seen["stopped"]


def test_app_announcement_without_changes_is_quiet(monkeypatch, workdir):
    seen = _app(monkeypatch, announcement={"from": "1", "to": "2", "changes": []})
    assert cli.app_cmd(["--cwd", str(workdir), "--window", "browser"]) == 0
    assert seen["infos"] == []


def test_app_opens_even_when_the_core_cannot_start(monkeypatch, workdir):
    from alice.core import service

    seen = _app(monkeypatch)
    init_home()
    set_config_value("voice", "enabled", True)

    def boom():
        raise RuntimeError("no service manager")

    monkeypatch.setattr(service, "start_detached", boom)
    assert cli.app_cmd(["--cwd", str(workdir), "--window", "browser"]) == 0
    assert seen["stopped"] and not any("core was started" in s for s in seen["infos"])


# ------------------------------------------------------------------ main()
def test_version_word_points_to_the_flag():
    hint = cli.unknown_command_hint(["version"])
    assert hint and "alice --version" in hint


def test_main_without_console_writes_errors_to_the_rotated_core_log(monkeypatch, out):
    big = alice_home() / "core.log"
    big.parent.mkdir(parents=True, exist_ok=True)
    big.write_bytes(b"x" * 2_000_001)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    seen = {}

    def dispatch(argv):
        seen.update(out=sys.stdout, err=sys.stderr, console=cli.console.file)
        print("lost", file=sys.stderr)
        return 0

    monkeypatch.setattr(cli, "_dispatch", dispatch)
    try:
        assert cli.main(["x"]) == 0
    finally:
        seen["out"].close()
        seen["err"].close()
    assert seen["console"] is seen["out"]
    assert (alice_home() / "core.log.1").stat().st_size == 2_000_001
    assert big.read_text(encoding="utf-8") == "lost\n"


def test_main_without_console_and_unwritable_log_uses_devnull(monkeypatch, out):
    (alice_home() / "core.log").mkdir(parents=True)  # opening a folder as a file fails
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    seen = {}
    monkeypatch.setattr(cli, "_dispatch", lambda argv: seen.update(out=sys.stdout, err=sys.stderr) or 0)
    try:
        assert cli.main(["x"]) == 0
    finally:
        seen["out"].close()
    assert seen["err"] is seen["out"]


class _WinOut(io.StringIO):
    def __init__(self, fail=False):
        super().__init__()
        self.fail = fail
        self.encodings = []

    def reconfigure(self, encoding):
        if self.fail:
            raise OSError("console handle")
        self.encodings.append(encoding)


@pytest.mark.parametrize("fail", [False, True])
def test_main_on_windows_switches_the_console_to_utf8(monkeypatch, fail):
    stdout = _WinOut(fail)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(cli, "_dispatch", lambda argv: 0)
    assert cli.main(["x"]) == 0
    assert stdout.encodings == ([] if fail else ["utf-8"])


def test_main_ctrl_c_is_a_short_line(monkeypatch, out):
    def ctrl_c(argv):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_dispatch", ctrl_c)
    assert cli.main(["x"]) == 130
    assert out().strip() == "stopped"
    monkeypatch.setenv("ALICE_LANG", "tr")
    assert cli.main(["x"]) == 130
    assert "durduruldu" in out()


def test_main_help_word(capsys):
    assert cli.main(["help"]) == 0
    assert "--output-format" in capsys.readouterr().out


def test_main_log_lists_recent_records(monkeypatch, out):
    from alice import actionlog

    asked = []
    rows = [{"text": "second"}, {"text": "first"}]
    monkeypatch.setattr(actionlog, "recent", lambda n: asked.append(n) or rows)
    monkeypatch.setattr(actionlog, "format_row", lambda r: r["text"] + " [mail]")
    assert cli.main(["log", "5"]) == 0
    assert asked == [5]
    text = out()
    assert text.index("first [mail]") < text.index("second [mail]")


def test_main_log_without_records(monkeypatch, out):
    from alice import actionlog

    asked = []
    monkeypatch.setattr(actionlog, "recent", lambda n: asked.append(n) or [])
    assert cli.main(["log", "many"]) == 0
    assert asked == [30] and "hasn't sent anything" in out()


@pytest.mark.parametrize("cmd,mod,attr", [
    ("setup", "alice.setup_google", "setup_cmd"), ("eval", "alice.evals", "eval_cmd"),
    ("connect", "alice.connect.cli", "connect_cmd"), ("feeds", "alice.core.cli", "feeds_cmd"),
    ("relay", "alice.app.relay", "relay_cmd"), ("hud", "alice.hud.window", "hud_cmd"),
    ("vision", "alice.sims.vision", "vision_cmd"), ("night", "alice.night", "night_cmd"),
    ("timeline", "alice.timeline", "timeline_cmd"),
])
def test_main_dispatches_the_other_subcommands(monkeypatch, cmd, mod, attr):
    m = importlib.import_module(mod)
    seen = []
    monkeypatch.setattr(m, attr, lambda argv: seen.append(argv) or 9)
    assert cli.main([cmd, "a", "--b"]) == 9
    assert seen == [["a", "--b"]]


def test_main_update(monkeypatch):
    monkeypatch.setattr(cli, "update_cmd", lambda argv: 4 if argv == ["--check"] else 0)
    assert cli.main(["update", "--check"]) == 4


def test_main_missing_folder(out, tmp_path):
    assert cli.main(["-p", "x", "--cwd", str(tmp_path / "nope")]) == 2
    assert "no such folder" in out()


def test_main_json_output_goes_to_stdout_only(monkeypatch, workdir, capsys, out):

    class Agent:
        ui = None
        halt_reason = ""

        def run_turn(self, prompt):
            self.ui.stream_end("done: " + prompt, "a:m1")
            self.ui.tool_start("c1", "read_file", "a.txt")
            self.ui.info("a note")
            cli.console.print("progress line")
            return "done: " + prompt

    agent = Agent()
    router = SimpleNamespace(role_overrides={}, providers_cfg={}, first_available=lambda role: "a:m1")
    monkeypatch.setattr(cli, "build", lambda cfg, cwd, mode, verbose=False: (agent, router, None))
    monkeypatch.setattr(cli, "cleanup", lambda ctx: None)
    assert cli.main(["-p", "--output-format", "stream-json", "--cwd", str(workdir), "task"]) == 0
    cap = capsys.readouterr()
    events = [json.loads(line) for line in cap.out.splitlines()]
    assert [e["type"] for e in events] == ["assistant", "tool_use", "info", "result"]
    result = events[-1]
    assert result["result"] == "done: task" and result["is_error"] is False
    assert result["models"] == ["a:m1"] and result["tools"] == ["read_file"] and result["notes"] == ["a note"]
    assert "progress line" in cap.err and "progress line" not in cap.out


def test_main_json_output_reports_a_failed_turn(monkeypatch, workdir, capsys, out):
    agent = SimpleNamespace(ui=None, run_turn=lambda prompt: "")
    router = SimpleNamespace(role_overrides={}, providers_cfg={}, first_available=lambda role: "a:m1")
    monkeypatch.setattr(cli, "build", lambda cfg, cwd, mode, verbose=False: (agent, router, None))
    monkeypatch.setattr(cli, "cleanup", lambda ctx: None)
    assert cli.main(["-p", "--output-format", "json", "--cwd", str(workdir), "task"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    result = json.loads(lines[0])
    assert result["is_error"] is True and result["result"] == "" and result["models"] == []


def test_an_enter_pressed_too_early_is_no_yes(monkeypatch):
    from alice import cli

    asked = []
    monkeypatch.setattr(cli, "_drop_typed", lambda: asked.append("dropped"))
    answers = iter(["", "n", ""])
    monkeypatch.setattr(cli.console, "input", lambda *_a, **_k: asked.append("asked") or next(answers))
    ui = cli.RichUI.__new__(cli.RichUI)
    monkeypatch.setattr(ui, "_spin_stop", lambda: None, raising=False)
    monkeypatch.setattr(ui, "_live_stop", lambda: None, raising=False)
    assert ui.ask_permission("run_command", "rm -rf x", "danger") == "n"  # Enter alone is asked again
    assert asked == ["dropped", "asked", "asked"]
    assert ui.ask_permission("write_file", "a.txt", "write") == "y"


def test_what_waits_in_the_console_is_dropped_and_a_pipe_is_not(monkeypatch):
    import sys
    from types import SimpleNamespace as NS

    from alice import cli

    waiting = list("\r\r")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "msvcrt", NS(kbhit=lambda: bool(waiting), getwch=lambda: waiting.pop()))
    monkeypatch.setattr(sys, "stdin", NS(isatty=lambda: False))
    cli._drop_typed()
    assert len(waiting) == 2
    monkeypatch.setattr(sys, "stdin", NS(isatty=lambda: True))
    cli._drop_typed()
    assert waiting == []
