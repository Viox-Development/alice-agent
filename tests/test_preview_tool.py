"""The preview tool: the built-in browser, the dev-server start and the log summary, all faked and offline."""

from __future__ import annotations

import threading
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice.app.builtin_browser import BrowserError
from alice.tools import preview
from alice.tools.base import EXEC, READ, ToolContext, ToolError, ToolResult
from alice.tools.preview import Preview, format_logs
from alice.tools.shell import RunCommand


class FakeBrowser:
    def __init__(self, loaded: bool = True, png: bytes | None = b"PNG", fail: str = ""):
        self.calls: list[tuple] = []
        self.loaded = loaded
        self.png = png
        self.fail = fail
        self.tab = {"title": "My app", "url": "http://localhost:5173/"}
        self.rows: list[dict[str, Any]] = []

    def _maybe_fail(self, name: str):
        if self.fail == name:
            raise BrowserError("the panel is closed")

    def navigate(self, url):
        self.calls.append(("navigate", url))
        self._maybe_fail("navigate")

    def history(self, how):
        self.calls.append(("history", how))

    def wait_load(self, timeout):
        self.calls.append(("wait_load", timeout))
        return self.loaded

    def screenshot_png(self):
        self._maybe_fail("screenshot_png")
        return self.png

    def current(self):
        return self.tab

    def logs(self, since=None):
        self.calls.append(("logs", since))
        return self.rows


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(preview.time, "sleep", slept.append)
    return slept


@pytest.fixture
def browser():
    return FakeBrowser()


@pytest.fixture
def ctx(tmp_path, browser):
    c = ToolContext(cwd=tmp_path, config=SimpleNamespace(agent={}, data={}))
    c.state["builtin_browser"] = lambda: browser
    return c


# ---------------------------------------------------------------- format_logs


def test_format_logs_empty():
    assert format_logs([]) == "No console errors/warnings, no failed network requests."


def test_format_logs_counts_and_labels():
    rows = [
        {"kind": "exception", "level": "error", "text": "TypeError:\n   x is undefined"},
        {"kind": "network", "level": "error", "text": "GET /api 500"},
        {"kind": "log", "level": "warning", "text": "slow"},
        {"kind": "custom", "level": "warning", "text": 42},
    ]
    text = format_logs(rows)
    lines = text.splitlines()
    assert lines[0] == "2 errors, 2 warnings:"
    assert lines[1] == "- [uncaught error error] TypeError: x is undefined"
    assert lines[2] == "- [network error] GET /api 500"
    assert lines[3] == "- [browser warning] slow"
    assert lines[4] == "- [custom warning] 42"


def test_format_logs_keeps_the_last_rows_and_cuts_long_text():
    rows = [{"kind": "network", "level": "error", "text": f"r{i} " + "y" * 500} for i in range(50)]
    text = format_logs(rows, limit=3)
    assert text.startswith("50 errors, 0 warnings:")
    assert "r47" in text and "r46" not in text
    assert all(len(line) <= 400 + len("- [network error] ") for line in text.splitlines()[1:])


# ---------------------------------------------------------------- _reachable


class _Resp:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.mark.parametrize(("outcome", "expected"), [
    (_Resp(200), True), (_Resp(404), True), (_Resp(503), False),
    (urllib.error.HTTPError("u", 401, "no", None, None), True),  # type: ignore[arg-type]
    (urllib.error.HTTPError("u", 502, "bad", None, None), False),  # type: ignore[arg-type]
    (ConnectionRefusedError(), False), (ValueError("unknown url type"), False),
])
def test_reachable(monkeypatch, outcome, expected):
    def urlopen(url, timeout):
        assert timeout == 2
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(preview.urllib.request, "urlopen", urlopen)
    assert preview._reachable("http://localhost:1") is expected


# ---------------------------------------------------------------- tool basics


def test_risk_and_summary():
    assert Preview().risk_for({"action": "open", "command": "npm run dev"}) == EXEC
    assert Preview().risk_for({"action": "open"}) == READ
    assert Preview().summary({"action": "open", "url": "http://x"}) == "open http://x"
    assert Preview().summary({"action": "logs"}) == "logs"


def test_needs_the_builtin_browser(tmp_path):
    c = ToolContext(cwd=tmp_path, config=SimpleNamespace(agent={}))
    with pytest.raises(ToolError, match="only in the ALICE app"):
        Preview().run(c, action="logs")
    c.state["builtin_browser"] = "not callable"
    with pytest.raises(ToolError, match="only in the ALICE app"):
        Preview().run(c, action="check")


def test_logs_only(ctx, browser):
    browser.rows = [{"kind": "network", "level": "error", "text": "GET /x 404"}]
    res = Preview().run(ctx, action="logs")
    assert res.text.startswith("1 errors, 0 warnings:")
    assert browser.calls == [("logs", None)]


def test_open_needs_url(ctx):
    with pytest.raises(ToolError, match="open needs url"):
        Preview().run(ctx, action="open")


def test_unknown_action(ctx):
    with pytest.raises(ToolError, match="unknown action: close"):
        Preview().run(ctx, action="close")


def test_open_navigates_and_returns_the_screenshot(ctx, browser, no_sleep):
    res = Preview().run(ctx, action="open", url="http://localhost:5173")
    assert isinstance(res, ToolResult)
    assert browser.calls[0] == ("navigate", "http://localhost:5173")
    assert browser.calls[1] == ("wait_load", 20)
    assert browser.calls[2][0] == "logs" and isinstance(browser.calls[2][1], float)
    assert no_sleep == [1.2]
    assert "My app — http://localhost:5173/" in res.text and "not finished loading" not in res.text
    assert "No console errors" in res.text
    assert res.text.endswith("The screenshot is attached; the user sees it in the panel too.")
    assert res.images == [b"PNG"]


def test_check_reloads_or_opens_a_url(ctx, browser):
    Preview().run(ctx, action="check")
    assert browser.calls[0] == ("history", "reload")
    browser.calls.clear()
    Preview().run(ctx, action="check", url="http://localhost:3000/about")
    assert browser.calls[0] == ("navigate", "http://localhost:3000/about")


def test_check_unfinished_page_without_a_screenshot(ctx, browser):
    browser.loaded = False
    browser.png = None
    browser.tab = {"title": "", "url": "http://localhost:3000/"}
    res = Preview().run(ctx, action="check")
    assert "(untitled) — http://localhost:3000/ (not finished loading)" in res.text
    assert res.images == []


@pytest.mark.parametrize("where", ["navigate", "screenshot_png"])
def test_browser_errors_become_tool_errors(ctx, browser, where):
    browser.fail = where
    with pytest.raises(ToolError, match="built-in browser: the panel is closed"):
        Preview().run(ctx, action="open", url="http://localhost:5173")


# ---------------------------------------------------------------- starting the server


class FakePopen:
    def __init__(self, code=None):
        self.returncode = code

    def poll(self):
        return self.returncode


def _bg(tmp_path: Path, pid: int, code=None, log: str | None = None):
    path = tmp_path / f"{pid}.log"
    if log is not None:
        path.write_text(log, encoding="utf-8")
    return SimpleNamespace(pid=pid, popen=FakePopen(code), log=path, notify=True)


@pytest.fixture
def server(monkeypatch, ctx, tmp_path):
    """Fakes RunCommand and the reachability check: answers[i] is what _reachable says on its i-th call."""
    state: dict[str, Any] = {"answers": [False, True], "commands": [], "proc": _bg(tmp_path, 321),
                             "text": "started in the background: pid=321"}

    def run(self, c, command, background=False, **kw):
        state["commands"].append((command, background))
        if state["proc"] is not None:
            c.state.setdefault("bg_procs", {})[state["proc"].pid] = state["proc"]
        return ToolResult(state["text"])

    def reachable(url):
        answers = state["answers"]
        return answers.pop(0) if len(answers) > 1 else answers[0]

    monkeypatch.setattr(RunCommand, "run", run)
    monkeypatch.setattr(preview, "_reachable", reachable)
    return state


def test_open_with_command_starts_the_server_and_mutes_it(ctx, browser, server):
    res = Preview().run(ctx, action="open", url="http://localhost:5173", command="npm run dev")
    assert server["commands"] == [("npm run dev", True)]
    assert server["proc"].notify is False
    assert res.text.startswith("Server started (pid=321).\n")
    assert browser.calls[0] == ("navigate", "http://localhost:5173")


def test_open_with_command_skips_a_running_server(ctx, browser, server):
    server["answers"] = [True]
    res = Preview().run(ctx, action="open", url="http://localhost:5173", command="npm run dev")
    assert server["commands"] == []
    assert res.text.startswith("The server was already running; the command was not run.")


def test_server_without_a_pid_still_waits(ctx, browser, server):
    server["text"] = "approval denied"
    server["proc"] = None
    server["answers"] = [False, False, True]
    res = Preview().run(ctx, action="open", url="http://localhost:5173", command="npm run dev")
    assert "Server started (pid=?)." in res.text


def test_server_that_exits_reports_its_log_tail(ctx, server, tmp_path):
    server["proc"] = _bg(tmp_path, 400, code=1, log="x" * 2000 + "Error: port 5173 in use")
    server["text"] = "pid=400"
    server["answers"] = [False]
    with pytest.raises(ToolError, match="the server command ended \\(code 1\\)") as e:
        Preview().run(ctx, action="open", url="http://localhost:5173", command="npm run dev")
    assert str(e.value).endswith("Error: port 5173 in use")
    assert len(str(e.value).split("\n", 1)[1]) == 1500


def test_server_that_exits_without_a_log(ctx, server, tmp_path):
    server["proc"] = _bg(tmp_path, 401, code=127)
    server["text"] = "pid=401"
    server["answers"] = [False]
    with pytest.raises(ToolError, match="code 127") as e:
        Preview().run(ctx, action="open", url="http://localhost:5173", command="nope")
    assert str(e.value).endswith("didn't open:\n")


def test_server_wait_can_be_stopped(ctx, server):
    stop = threading.Event()
    stop.set()
    ctx.state["agent"] = SimpleNamespace(cancel=stop)
    server["answers"] = [False]
    with pytest.raises(ToolError) as e:
        Preview().run(ctx, action="open", url="http://localhost:5173", command="npm run dev")
    assert "did not answer" not in str(e.value)


def test_server_that_never_answers_times_out(ctx, server, monkeypatch):
    clock = iter(range(0, 10_000, 3))
    monkeypatch.setattr(preview.time, "monotonic", lambda: float(next(clock)))
    server["answers"] = [False]
    with pytest.raises(ToolError, match=r"http://localhost:5173 did not answer within 5 s \(server pid=321"):
        Preview().run(ctx, action="open", url="http://localhost:5173", command="npm run dev", wait=1)


@pytest.mark.parametrize(("wait", "expected"), [(0, 60), (2, 5), (90, 90), (9999, 300)])
def test_wait_is_clamped(ctx, browser, server, monkeypatch, wait, expected):
    seen: list[int] = []
    monkeypatch.setattr(Preview, "_serve", staticmethod(lambda c, cmd, url, w: seen.append(w) or ""))
    Preview().run(ctx, action="open", url="http://localhost:5173", command="npm run dev", wait=wait)
    assert seen == [expected]


def test_tools_are_registered():
    assert [t.name for t in preview.TOOLS] == ["preview"]


# ---------------------------------------------------------------- model-facing text is English


def test_console_rows_are_labelled_in_english():
    assert format_logs([{"kind": "console", "level": "error", "text": "boom"}]).endswith("- [console error] boom")


def test_page_header_is_english(ctx):
    assert "\nPage: My app — http://localhost:5173/" in "\n" + Preview().run(ctx, action="check").text


def test_stopped_wait_says_so_in_english(ctx, server):
    stop = threading.Event()
    stop.set()
    ctx.state["agent"] = SimpleNamespace(cancel=stop)
    server["answers"] = [False]
    with pytest.raises(ToolError, match="^stopped by the user$"):
        Preview().run(ctx, action="open", url="http://localhost:5173", command="npm run dev")
