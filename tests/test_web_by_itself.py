"""ALICE in a browser runs in a small computer of the person's own on the server, where nobody has a terminal: what can
be set up there sets itself up, and nothing sends the person to a command or a file."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from alice import clock, doctor, hosts, places, projects
from alice.app import web_git
from alice.config import Config, alice_home, default_config_dict
from alice.connect import oauth, runner
from alice.connect.manifest import discover
from alice.tools import gmail, shell
from alice.tools.base import ToolError
from alice.tools.github import GitHubAPI

KEY = "github-key-0000"


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setenv("ALICE_PLACE", hosts.WEB)
    monkeypatch.setattr(places, "_limited", False)
    for name in ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_PERSONAL_ACCESS_TOKEN", "GITHUB_PAT", "GOOGLE_CLIENT_ID", "SPOTIFY_CLIENT_ID",
                 "GIT_CONFIG_COUNT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(projects, "enabled", lambda _cfg: True)


# ------------------------------------------------------------------------------------------- no command, no file
def said():
    """What ALICE says about a service that isn't connected."""
    out = [oauth.dead_message("google_calendar"), oauth.dead_message("gmail:work"), gmail.Gmail().description]
    for m in discover(None)[0].values():
        out += [runner.ready(m)[1], m.auth.help]
        with pytest.raises(runner.ConnectError) as e:
            runner._apply_auth(m, {}, {})
        out.append(str(e.value))
    with pytest.raises(ToolError) as e:
        GitHubAPI(None)
    out.append(str(e.value))
    cfg = Config(default_config_dict())
    return out + [f"{c.detail} {c.fix}" for c in (doctor.check_calendar(cfg), doctor.check_gmail(cfg), doctor.check_projects(cfg))]


def test_nothing_sends_them_to_a_terminal_or_a_file(web, monkeypatch):
    monkeypatch.setattr(projects, "get", lambda _cfg: [])
    text = "\n".join(said())
    assert not [w for w in ("alice connect", "alice setup", ".env", "gh auth", "config.toml", "[projects]") if w in text], text
    assert "Settings, Connections, Services" in text
    monkeypatch.delenv("ALICE_PLACE")
    text = "\n".join(said())  # on a computer both are there
    assert all(w in text for w in ("alice connect spotify", "alice setup google", "~/.alice/.env", "gh auth login"))


def test_no_project_yet_is_no_fault_and_she_looks_by_herself(web, monkeypatch):
    looked = []
    monkeypatch.setattr(projects, "get", looked.append)
    assert doctor.check_projects(Config(default_config_dict())).status == "ok" and len(looked) == 1


def test_she_is_told_that_nobody_has_root_there(web):
    assert "sudo and apt don't work" in places.words() and "Leave the user no step" in places.words()


# ------------------------------------------------------------------------------------------------------ weather
def test_the_weather_is_never_the_servers(web, monkeypatch):
    from alice.extras import brief
    from alice.tools.extras import Weather

    asked = []

    class Client:
        def __init__(self, **_kw):
            pass

        def get(self, url, **_kw):
            asked.append(url)
            raise httpx.ConnectError("offline")

        def close(self):
            pass

    monkeypatch.setattr(brief.httpx, "Client", Client)
    ctx = type("Ctx", (), {"config": Config(default_config_dict())})()
    monkeypatch.setattr(clock, "_zone", "America/Argentina/Buenos_Aires")
    assert "time zone" in Weather().run(ctx).text and "time zone" not in Weather().run(ctx, city="Ankara").text
    assert asked == ["https://wttr.in/Buenos Aires", "https://wttr.in/Ankara"]
    for zone in ("", "Etc/UTC", "UTC"):  # no zone names no city: then it isn't asked at all
        monkeypatch.setattr(clock, "_zone", zone)
        assert clock.city() == "" and brief.weather("", auto=True)
    assert len(asked) == 2
    monkeypatch.delenv("ALICE_PLACE")
    brief.weather("", auto=True)
    assert asked[-1] == "https://wttr.in/"  # a computer's own address says where it is


# ---------------------------------------------------------------------------------------------------------- git
def test_commands_push_with_the_github_key(web, monkeypatch):
    from alice.config import LOADED_ENV_KEYS

    assert "GIT_CONFIG_COUNT" not in shell._env() and shell._env()["GIT_TERMINAL_PROMPT"] == "0"  # never waits for a password
    monkeypatch.setenv("GITHUB_TOKEN", KEY)
    monkeypatch.setattr(sys.modules["alice.config"], "LOADED_ENV_KEYS", {*LOADED_ENV_KEYS, "GITHUB_TOKEN"})
    env = shell._env()
    assert env["GITHUB_TOKEN"] == KEY and env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert "GIT_CONFIG_COUNT" not in os.environ
    monkeypatch.delenv("ALICE_PLACE")
    assert "GITHUB_TOKEN" not in shell._env() and "GIT_CONFIG_COUNT" not in shell._env()  # there gh has a login of its own


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_first_commit_needs_no_name(web, monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "theirs"))
    for name in ("GIT_CONFIG_NOSYSTEM", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    alice_home().mkdir(parents=True, exist_ok=True)

    def commit():
        for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
        return subprocess.run(["git", "log", "-1", "--format=%an|%ae"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    web_git.begin('Ada "the\\first" L\n')
    assert commit() == 'Ada "the\\first" L|alice@localhost'

    def github(request):
        assert request.url.path == "/user"
        return httpx.Response(200, json={"login": "ada-l", "id": 7, "name": "Ada Lovelace", "email": "ada@example.com"})

    monkeypatch.setenv("GITHUB_TOKEN", KEY)
    web_git.learn(httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(github))).join(10)
    assert commit() == "Ada Lovelace|7+ada-l@users.noreply.github.com"
    (tmp_path / "theirs").write_text("[user]\n\tname = Mine\n\temail = me@example.com\n", encoding="utf-8")
    assert commit() == "Mine|me@example.com"  # what they set themselves comes first


def test_a_key_that_says_nothing_changes_nothing(web, monkeypatch):
    alice_home().mkdir(parents=True, exist_ok=True)
    web_git.write("Ada", web_git.NOBODY)
    before = web_git.path().read_text(encoding="utf-8")
    assert web_git.learn() is None  # no key
    monkeypatch.setenv("GITHUB_TOKEN", KEY)
    for answer in (httpx.Response(401, json={"message": "no"}), httpx.Response(200, json={"login": "a\nb", "id": 7}), httpx.Response(200, text="<html>")):
        web_git.learn(httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(lambda _r, a=answer: a))).join(10)
        assert web_git.path().read_text(encoding="utf-8") == before


# ---------------------------------------------------------------------------------------------------- the image
def test_the_image_has_what_a_key_typed_there_needs():
    image = (Path(__file__).parents[1] / "scripts" / "server" / "workspace" / "Containerfile").read_text(encoding="utf-8")
    assert image.count("uv sync") == image.count("--extra home --extra claude")  # nobody can add a package to ALICE's own Python there
