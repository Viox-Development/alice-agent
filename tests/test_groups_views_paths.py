"""Remaining paths of alice/tools/groups.py (plugin group lookup, project detection edges, load_tools errors) and
alice/hud/views.py (speech that needs no card, the now-playing label). No HUD window: the client is faked."""

from __future__ import annotations

from pathlib import Path

import pytest

from alice import plugins
from alice.hud import client, views
from alice.tools import groups
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config


# ================================================================== groups: lookup


def test_group_of_finds_a_plugin_tool(monkeypatch):
    monkeypatch.setattr(plugins, "groups", lambda: {"weather": ({"forecast_now"}, "Weather", r"hava")})
    assert groups.group_of("forecast_now") == "weather"
    assert groups.group_of("no_such_tool") is None
    assert groups.group_of("mcp__github__list_issues") == "mcp:github"


# ================================================================== groups: is_project


def test_home_folder_is_not_a_project(monkeypatch, tmp_path):
    home = tmp_path.resolve()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    (tmp_path / ".git").mkdir()  # a dotfiles repo in the home folder
    assert groups.is_project(tmp_path) is False


def test_folder_under_a_home_dotfiles_repo_is_not_a_project(monkeypatch, tmp_path):
    home = tmp_path.resolve()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    (tmp_path / ".git").mkdir()
    sub = tmp_path / "Downloads" / "photos"
    sub.mkdir(parents=True)
    assert groups.is_project(sub) is False


def test_unreadable_folder_is_not_a_project(monkeypatch, tmp_path):
    def boom(self):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "resolve", boom)
    assert groups.is_project(tmp_path) is False


# ================================================================== groups: load_tools


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def test_load_tools_accepts_a_comma_separated_string(ctx):
    name = next(iter(groups.GROUPS))
    other = list(groups.GROUPS)[1]
    r = groups.LoadTools().run(ctx, groups=f"{name}, {other}")
    assert r.text.startswith("opened: ")
    assert {name, other} <= ctx.state["tool_groups"]


def test_load_tools_all_lists_mcp_servers(ctx):
    ctx.state["tool_names"] = ["mcp__github__list_issues", "read_file"]
    with pytest.raises(ToolError, match=r"'all' is not accepted.*; MCP: mcp:github"):
        groups.LoadTools().run(ctx, groups=["all"])


def test_load_tools_unknown_group_message_is_english(ctx):
    with pytest.raises(ToolError, match=r"^unknown group: nope\. Groups: "):
        groups.LoadTools().run(ctx, groups=["nope"])


def test_load_tools_opens_an_mcp_server_by_its_name(ctx):
    ctx.state["tool_names"] = ["mcp__linear__list_issues"]
    r = groups.LoadTools().run(ctx, groups=["linear"])
    assert r.text == "opened: mcp:linear"
    assert "mcp:linear" in ctx.state["tool_groups"]


# A GitHub MCP server shares its name with the built-in "github" group (#1401). The built-in names win; the server
# stays reachable by its explicit "mcp:github" name.
GITHUB_MCP = ["mcp__github__list_issues", "mcp__linear__list_issues", "read_file"]


@pytest.mark.parametrize("asked", ["github", "code_review", "git"])
def test_load_tools_built_in_names_win_over_an_mcp_server_of_the_same_name(ctx, asked):
    ctx.state["tool_names"] = GITHUB_MCP
    r = groups.LoadTools().run(ctx, groups=[asked])
    assert ctx.state["tool_groups"] == {"github"}
    assert "code_review" in r.text and "mcp:github" not in r.text


def test_load_tools_explicit_mcp_name_still_opens_the_colliding_server(ctx):
    ctx.state["tool_names"] = GITHUB_MCP
    r = groups.LoadTools().run(ctx, groups=["mcp:github"])
    assert r.text == "opened: mcp:github"
    assert ctx.state["tool_groups"] == {"mcp:github"}


def test_load_tools_built_in_and_mcp_github_together(ctx):
    ctx.state["tool_names"] = GITHUB_MCP
    groups.LoadTools().run(ctx, groups=["code_review", "mcp:github", "linear"])
    assert ctx.state["tool_groups"] == {"github", "mcp:github", "mcp:linear"}


def test_load_tools_built_in_group_without_a_colliding_server(ctx):
    ctx.state["tool_names"] = ["mcp__linear__list_issues"]
    groups.LoadTools().run(ctx, groups=["code_review"])
    assert ctx.state["tool_groups"] == {"github"}


# ================================================================== hud views


@pytest.fixture
def hud(monkeypatch):
    shown = []
    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "show", lambda kind, **f: shown.append((kind, f)) or True)
    return shown


def test_short_plain_speech_needs_no_card(hud):
    assert views.speech("Tamam, hallettim.") is False
    assert hud == []


@pytest.mark.parametrize("n,want", [
    ({"title": "Sultan-ı Yegâh", "artist": "Kardeş Türküler"}, "Sultan-ı Yegâh · Kardeş Türküler"),
    ({"title": "x" * 80}, "x" * 60),
    ({"title": "t" * 50, "artist": "a" * 50}, "t" * 40 + " · " + "a" * 30),
])
def test_now_playing_label(hud, n, want):
    assert views.now_playing(n) is True
    kind, fields = hud[-1]
    assert kind == "label" and fields["text"] == want and fields["id"] == "music" and fields["icon"] == "music"


@pytest.mark.parametrize("n", [{}, {"title": ""}, {"artist": "only"}])
def test_now_playing_needs_a_title(hud, n):
    assert views.now_playing(n) is False
    assert hud == []


def test_now_playing_when_hud_is_off(monkeypatch):
    monkeypatch.setattr(client, "active", False)
    assert views.now_playing({"title": "song"}) is False
