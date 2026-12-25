"""The `alice setup google` wizard (alice/setup_google.py): every branch of run(), the helpers and setup_cmd().

tests/test_assistant_setup.py walks the happy path once. These tests take the other roads: quitting at each step,
the downloaded file being refused or unreadable, pasting a file path, a JSON blob or a bare Client ID, Calendar and
Gmail failing, and the `alice setup` command wiring the real connectors. No browser opens, no OAuth runs and nothing
is written outside the test's folder.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from alice import setup_google

CID = "123-abc.apps.googleusercontent.com"
SECRET = "GOCSPX-xyz"
CLIENT = {"installed": {"client_id": CID, "client_secret": SECRET, "redirect_uris": ["http://localhost"]}}


@pytest.fixture(autouse=True)
def no_client(monkeypatch):
    # Each test starts with no Google client in the environment; set_env writes os.environ, monkeypatch undoes it.
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)


class Wizard:
    """Feeds scripted answers to run() and records what it said, opened and connected."""

    def __init__(self, tmp_path: Path, answers: list[str], calendar: Any = None, gmail: Any = None):
        self.answers = list(answers)
        self.asked: list[str] = []
        self.said: list[str] = []
        self.opened: list[str] = []
        self.gmail_asked: list[str] = []
        self.env = tmp_path / "alice" / ".env"
        self.downloads = tmp_path / "Downloads"
        self.downloads.mkdir(exist_ok=True)
        self.calendar, self.gmail = calendar, gmail

    def ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        if not self.answers:
            raise AssertionError(f"the wizard asked more than the test answered: {prompt!r}")
        return self.answers.pop(0)

    def run(self) -> int:
        gmail = None
        if self.gmail is not None:
            def gmail(acc: str) -> Any:
                self.gmail_asked.append(acc)
                return self.gmail(acc)
        return setup_google.run(self.ask, self.said.append, self.opened.append, connect_calendar=self.calendar,
                                connect_gmail=gmail, env_path=self.env, downloads=self.downloads)

    def env_lines(self) -> list[str]:
        return self.env.read_text(encoding="utf-8").splitlines() if self.env.exists() else []


STEPS_DONE = [""] * len(setup_google.STEPS)


# --- helpers -------------------------------------------------------------------------------------------------------


def test_set_env_creates_the_folder_and_file(tmp_path):
    env = tmp_path / "new" / ".env"
    setup_google.set_env(env, "GOOGLE_CLIENT_ID", CID)
    assert env.read_text(encoding="utf-8") == f"GOOGLE_CLIENT_ID={CID}\n"
    assert os.environ["GOOGLE_CLIENT_ID"] == CID


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_set_env_keeps_the_secret_file_private(tmp_path):
    env = tmp_path / ".env"
    setup_google.set_env(env, "GOOGLE_CLIENT_SECRET", SECRET)
    assert env.stat().st_mode & 0o777 == 0o600


def test_set_env_replaces_only_the_first_matching_line_and_keeps_others(tmp_path):
    env = tmp_path / ".env"
    env.write_text("﻿# my keys\n  GOOGLE_CLIENT_ID = old\nGOOGLE_CLIENT_ID_EXTRA=keep\n# GOOGLE_CLIENT_ID=commented\n",
                   encoding="utf-8")
    setup_google.set_env(env, "GOOGLE_CLIENT_ID", CID)
    assert env.read_text(encoding="utf-8").splitlines() == [
        "# my keys", f"GOOGLE_CLIENT_ID={CID}", "GOOGLE_CLIENT_ID_EXTRA=keep", "# GOOGLE_CLIENT_ID=commented"]


@pytest.mark.parametrize("block", ["installed", "web", None])
def test_read_client_json_accepts_desktop_web_and_bare_clients(block):
    inner = {"client_id": CID, "client_secret": SECRET}
    data = {block: inner} if block else inner
    assert setup_google.read_client_json(json.dumps(data)) == (CID, SECRET)


def test_read_client_json_without_a_secret():
    assert setup_google.read_client_json(json.dumps({"installed": {"client_id": CID}})) == (CID, "")


@pytest.mark.parametrize("text", ['{"installed": {"client_id": "123"}}', "{}", "not json"])
def test_read_client_json_refuses_other_content(text):
    with pytest.raises(ValueError):
        setup_google.read_client_json(text)


def test_find_downloaded_json_picks_the_newest_client_file(tmp_path):
    old, new = tmp_path / "client_secret_old.json", tmp_path / "client_secret_new.json"
    other = tmp_path / "notes.json"
    for i, p in enumerate((old, other, new)):
        p.write_text("{}", encoding="utf-8")
        os.utime(p, (1_700_000_000 + i * 100, 1_700_000_000 + i * 100))
    os.utime(other, (1_800_000_000, 1_800_000_000))  # newest of all, but not a client file
    assert setup_google.find_downloaded_json(tmp_path) == new


def test_find_downloaded_json_none_or_missing_folder(tmp_path):
    assert setup_google.find_downloaded_json(tmp_path) is None
    assert setup_google.find_downloaded_json(tmp_path / "nope") is None


def test_find_downloaded_json_unreadable_folder(tmp_path, monkeypatch):
    def refuse(self, pattern):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "glob", refuse)
    assert setup_google.find_downloaded_json(tmp_path) is None


def test_find_downloaded_json_defaults_to_the_home_downloads_folder(tmp_path, monkeypatch):
    (tmp_path / "Downloads").mkdir()
    (tmp_path / "Downloads" / "client_secret_1.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert setup_google.find_downloaded_json() == tmp_path / "Downloads" / "client_secret_1.json"


# --- run(): the Cloud steps ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("at", range(len(setup_google.STEPS)))
def test_quit_at_any_step_stops_without_writing(tmp_path, at):
    w = Wizard(tmp_path, [""] * at + [" Q "])
    assert w.run() == 1
    assert w.opened == [url for _, url, _ in setup_google.STEPS[:at + 1]]
    assert w.said[-1] == "Stopped halfway. To resume: alice setup google"
    assert not w.env.exists()


def test_skip_moves_on_to_the_next_step(tmp_path):
    w = Wizard(tmp_path, ["s"] * len(setup_google.STEPS) + [CID, SECRET, "n", ""])
    assert w.run() == 0
    assert w.opened == [url for _, url, _ in setup_google.STEPS]
    assert [s.split(" ", 1)[0] for s in w.said[1:1 + len(setup_google.STEPS)]] == \
        [f"\n{i}/{len(setup_google.STEPS)}" for i in range(1, len(setup_google.STEPS) + 1)]


def test_existing_client_skips_the_cloud_steps(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CID)
    w = Wizard(tmp_path, ["n", ""])
    assert w.run() == 0
    assert w.opened == []
    assert "The Google client is already set up; skipping the Cloud steps." in w.said
    assert not w.env.exists()


def test_blank_client_id_in_the_environment_does_not_count(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "   ")
    w = Wizard(tmp_path, [" q"])
    assert w.run() == 1
    assert len(w.opened) == 1


def test_the_steps_make_a_sign_in_that_lasts_and_turn_on_every_api():
    """In 'Testing' Google ends each sign-in after 7 days, and Drive needs three APIs the wizard used to leave off."""
    publish, apis = setup_google.STEPS[setup_google.PUBLISH_STEP], setup_google.STEPS[setup_google.API_STEP]
    assert "Publish app" in publish[2] and publish[1].endswith("/auth/audience")
    for api in ("calendar-json", "gmail", "drive", "docs", "sheets"):
        assert f"{api}.googleapis.com" in apis[1]
    servers, client = setup_google.STEPS[setup_google.SERVER_STEP], setup_google.STEPS[setup_google.CLIENT_STEP]
    for api in ("calendar", "gmail", "drive", "docs", "sheets"):
        assert f"{api}mcp.googleapis.com" in servers[1]
    assert "AI-powered agent" in client[2] and client[1].endswith("/auth/clients")


def test_an_earlier_setup_is_told_how_to_make_it_last(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CID)
    w = Wizard(tmp_path, ["n", ""])
    assert w.run() == 0
    said = "\n".join(w.said)
    assert "Publish app" in said and "/auth/audience" in said and "drive.googleapis.com" in said
    assert "AI-powered agent" in said and "drivemcp.googleapis.com" in said


def test_an_unreadable_env_file_keeps_its_keys(tmp_path, monkeypatch):
    """It was taken for an empty file, and saving the Google client wrote over every model key."""
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=sk-test-0000\n", encoding="utf-8")
    real = Path.read_text

    def locked(self, *a, **k):
        if self == env:
            raise PermissionError("in use")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", locked)
    with pytest.raises(PermissionError):
        setup_google.set_env(env, "GOOGLE_CLIENT_ID", CID)
    monkeypatch.undo()
    assert env.read_text(encoding="utf-8") == "GEMINI_API_KEY=sk-test-0000\n"


# --- run(): getting the client -------------------------------------------------------------------------------------


def _client_file(folder: Path, name: str = "client_secret_42.json", data: Any = None) -> Path:
    p = folder / name
    p.write_text(json.dumps(CLIENT if data is None else data), encoding="utf-8")
    return p


@pytest.mark.parametrize("yes", ["", "y", "YES", "e", "Evet"])
def test_downloaded_file_is_used_on_any_yes(tmp_path, yes):
    w = Wizard(tmp_path, STEPS_DONE + [yes, "n", ""])
    _client_file(w.downloads)
    assert w.run() == 0
    assert w.asked[len(setup_google.STEPS)] == "\nFound client_secret_42.json in Downloads. Use it? [Y/n] > "
    assert w.env_lines() == [f"GOOGLE_CLIENT_ID={CID}", f"GOOGLE_CLIENT_SECRET={SECRET}"]
    assert f"Client saved: {w.env}" in w.said


def test_downloaded_file_refused_asks_for_a_path(tmp_path):
    w = Wizard(tmp_path, STEPS_DONE + ["n", ""])
    _client_file(w.downloads)
    assert w.run() == 1
    assert w.said[-1] == "No client entered. To resume: alice setup google"
    assert not w.env.exists()


def test_unreadable_downloaded_file_falls_back_to_pasting(tmp_path):
    w = Wizard(tmp_path, STEPS_DONE + ["", CID, SECRET, "n", ""])
    _client_file(w.downloads, data={"installed": {"client_id": "not-google"}})
    assert w.run() == 0
    assert any(s.startswith("could not read it: this is not a Google OAuth client file") for s in w.said)
    assert w.env_lines() == [f"GOOGLE_CLIENT_ID={CID}", f"GOOGLE_CLIENT_SECRET={SECRET}"]


def test_pasted_json_path_with_quotes(tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    path = _client_file(other, "my client.json")
    w = Wizard(tmp_path, STEPS_DONE + [f'  "{path}"  ', "n", ""])
    assert w.run() == 0
    assert w.env_lines() == [f"GOOGLE_CLIENT_ID={CID}", f"GOOGLE_CLIENT_SECRET={SECRET}"]


def test_pasted_json_text(tmp_path):
    w = Wizard(tmp_path, STEPS_DONE + [json.dumps(CLIENT), "n", ""])
    assert w.run() == 0
    assert w.env_lines()[0] == f"GOOGLE_CLIENT_ID={CID}"


def test_pasted_path_that_does_not_exist_asks_again(tmp_path):
    w = Wizard(tmp_path, STEPS_DONE + [str(tmp_path / "gone.json"), CID, "", "n", ""])
    assert w.run() == 0
    assert any(s.startswith("could not read it:") for s in w.said)
    assert w.env_lines() == [f"GOOGLE_CLIENT_ID={CID}"]  # an empty secret is not written


def test_pasted_bad_json_text_asks_again(tmp_path):
    w = Wizard(tmp_path, STEPS_DONE + ["{not json", ""])
    assert w.run() == 1
    assert any(s.startswith("could not read it:") for s in w.said)


def test_pasted_text_that_is_neither_asks_again(tmp_path):
    w = Wizard(tmp_path, STEPS_DONE + ["hello", CID, SECRET, "n", ""])
    assert w.run() == 0
    assert ("That doesn't look like a Client ID or a JSON file (it should end in .apps.googleusercontent.com)."
            in w.said)
    assert w.asked.count("Paste the Client secret > ") == 1


# --- run(): Calendar and Gmail -------------------------------------------------------------------------------------


def _connected(tmp_path: Path, answers: list[str], **kw: Any) -> Wizard:
    w = Wizard(tmp_path, answers, **kw)
    os.environ["GOOGLE_CLIENT_ID"] = CID  # skip the Cloud steps; the autouse fixture removes it again
    return w


@pytest.mark.parametrize(("result", "line"), [
    (True, "Calendar connected."),
    (False, "Calendar could not connect; try again later: alice connect google_calendar"),
])
def test_calendar_result_is_reported(tmp_path, result, line):
    calls: list[int] = []
    w = _connected(tmp_path, ["", ""], calendar=lambda: calls.append(1) or result)
    assert w.run() == 0
    assert calls == [1]
    assert line in w.said


def test_calendar_without_a_connector_counts_as_failed(tmp_path):
    w = _connected(tmp_path, ["y", ""])
    assert w.run() == 0
    assert "Calendar could not connect; try again later: alice connect google_calendar" in w.said


def test_calendar_declined_is_not_tried(tmp_path):
    w = _connected(tmp_path, ["no", ""], calendar=lambda: pytest.fail("calendar must not be tried"))
    assert w.run() == 0
    assert not any("Calendar" in s for s in w.said[1:])


def test_gmail_accounts_names_failures_and_summary(tmp_path):
    def gmail(acc: str) -> Any:
        return {"school": "me@school.edu", "work": None}.get(acc, "")

    w = _connected(tmp_path, ["n", "  School ", "çalışma", "a" * 31, "work", "home", ""], gmail=gmail)
    assert w.run() == 0
    assert w.gmail_asked == ["school", "work", "home"]
    assert w.said.count("Use only letters, digits, - and _ (no accented letters), e.g. school.") == 2
    assert "connected: school (me@school.edu)" in w.said
    assert "connected: home" in w.said
    assert not any(s.startswith("connected: work") for s in w.said)  # connect_gmail gave None: not connected
    assert w.said[-1] == "\nDone. Gmail: school (me@school.edu), home. To check: alice doctor"


def test_gmail_without_a_connector_records_the_name(tmp_path):
    w = _connected(tmp_path, ["n", "personal", ""])
    assert w.run() == 0
    assert w.said[-1] == "\nDone. Gmail: personal. To check: alice doctor"


def test_no_gmail_accounts(tmp_path):
    w = _connected(tmp_path, ["n", ""])
    assert w.run() == 0
    assert w.said[-1] == "\nDone. To check: alice doctor"


# --- setup_cmd -----------------------------------------------------------------------------------------------------


class FakeConsole:
    printed: list[str] = []

    def __init__(self, *args: Any, **kwargs: Any):
        FakeConsole.printed = []

    def print(self, text: Any = "", *args: Any, **kwargs: Any) -> None:
        FakeConsole.printed.append(str(text))

    def input(self, prompt: str = "") -> str:
        return ""


@pytest.fixture
def console(monkeypatch):
    import rich.console

    monkeypatch.setattr(rich.console, "Console", FakeConsole)
    return FakeConsole


@pytest.mark.parametrize("argv", [[], ["gmail"], ["Google"]])
def test_setup_cmd_usage(console, argv):
    assert setup_google.setup_cmd(argv) == 2
    assert console.printed == ["usage: alice setup google   (Google Calendar + Gmail setup)"]


def _capture_run(monkeypatch) -> dict[str, Any]:
    got: dict[str, Any] = {}

    def fake_run(ask, say, **kw):
        got.update(kw, ask=ask, say=say)
        return 0

    monkeypatch.setattr(setup_google, "run", fake_run)
    return got


def test_setup_cmd_runs_the_wizard_on_the_console(console, monkeypatch):
    got = _capture_run(monkeypatch)
    assert setup_google.setup_cmd(["google", "--extra"]) == 0
    assert got["ask"].__self__.__class__ is FakeConsole
    got["say"]("[bold]not markup[/]")
    assert console.printed[-1] == r"\[bold]not markup\[/]"  # the wizard's text is escaped, never read as markup


class _Manifest:
    def __init__(self):
        self.auth, self.name = "AUTH", "google_calendar"


def test_setup_cmd_connect_calendar(console, monkeypatch):
    from alice import config
    from alice.connect import manifest, oauth

    got = _capture_run(monkeypatch)
    setup_google.setup_cmd(["google"])
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(config, "load_config", lambda: "CFG")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CID)
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", SECRET)

    monkeypatch.setattr(manifest, "discover", lambda cfg: ({}, []))
    assert got["connect_calendar"]() is False  # no google_calendar connector defined

    monkeypatch.setattr(manifest, "discover", lambda cfg: ({"google_calendar": _Manifest()}, []))

    def authorize(auth, name, cid, secret, emit):
        calls.append((auth, name, cid, secret))
        emit("open the browser")

    monkeypatch.setattr(oauth, "authorize", authorize)
    assert got["connect_calendar"]() is True
    assert calls == [("AUTH", "google_calendar", CID, SECRET)]
    assert console.printed[-1] == "[dim]open the browser[/]"

    def refuse(*args, **kwargs):
        raise oauth.OAuthError("access_denied [x]")

    monkeypatch.setattr(oauth, "authorize", refuse)
    assert got["connect_calendar"]() is False
    assert console.printed[-1] == r"[red]access_denied \[x][/]"


def test_setup_cmd_connect_gmail(console, monkeypatch):
    from alice.tools import gmail

    got = _capture_run(monkeypatch)
    setup_google.setup_cmd(["google"])

    def connect(acc, emit):
        emit(f"signing in {acc}")
        return f"{acc}@gmail.com"

    monkeypatch.setattr(gmail, "connect", connect)
    assert got["connect_gmail"]("personal") == "personal@gmail.com"
    assert console.printed[-1] == "[dim]signing in personal[/]"

    def broken(acc, emit):
        raise RuntimeError("port 8080 [busy]")

    monkeypatch.setattr(gmail, "connect", broken)
    assert got["connect_gmail"]("personal") is None
    assert console.printed[-1] == r"[red]could not connect: port 8080 \[busy][/]"


@pytest.mark.parametrize("text", ["[1, 2]", '"client"', "null", "42", '{"installed": "x"}', '{"web": ["x"]}'])
def test_read_client_json_refuses_json_that_is_not_an_object(text):
    # A JSON file that isn't an object (or whose installed/web block isn't one) raised AttributeError, which the
    # wizard doesn't catch, so picking the wrong .json file crashed `alice setup google`.
    with pytest.raises(ValueError, match="not a Google OAuth client file"):
        setup_google.read_client_json(text)


def test_wizard_survives_a_pasted_json_file_that_is_a_list(tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    wrong = other / "package-lock.json"
    wrong.write_text("[]", encoding="utf-8")
    w = Wizard(tmp_path, STEPS_DONE + [str(wrong), CID, SECRET, "n", ""])
    assert w.run() == 0
    assert "could not read it: this is not a Google OAuth client file (no client_id found)" in w.said
    assert w.env_lines() == [f"GOOGLE_CLIENT_ID={CID}", f"GOOGLE_CLIENT_SECRET={SECRET}"]


def test_pasted_path_in_the_home_folder_with_a_tilde(tmp_path, monkeypatch):
    # "~/Downloads/x.json" was read literally (a folder named "~"), so the file was "not found".
    home = tmp_path / "home"
    (home / "keys").mkdir(parents=True)
    _client_file(home / "keys", "google.json")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    w = Wizard(tmp_path, STEPS_DONE + ["~/keys/google.json", "n", ""])
    assert w.run() == 0
    assert not any(s.startswith("could not read it") for s in w.said)
    assert w.env_lines() == [f"GOOGLE_CLIENT_ID={CID}", f"GOOGLE_CLIENT_SECRET={SECRET}"]


def test_pasted_path_with_an_upper_case_extension(tmp_path):
    # A path ending in ".JSON" was taken for neither a file nor a Client ID and refused.
    other = tmp_path / "elsewhere"
    other.mkdir()
    path = _client_file(other, "CLIENT_SECRET.JSON")
    w = Wizard(tmp_path, STEPS_DONE + [str(path), "n", ""])
    assert w.run() == 0
    assert not any(s.startswith("That doesn't look like") for s in w.said)
    assert w.env_lines() == [f"GOOGLE_CLIENT_ID={CID}", f"GOOGLE_CLIENT_SECRET={SECRET}"]


def test_the_steps_name_what_publish_app_waits_for():
    """Google keeps "Publish app" grey until Branding has a home page and a privacy policy."""
    for title, _url, how in (setup_google.STEPS[setup_google.PUBLISH_STEP - 1], setup_google.STEPS[setup_google.PUBLISH_STEP]):
        assert "https://alicelabs.app/privacy" in how and "home page" in how, title
