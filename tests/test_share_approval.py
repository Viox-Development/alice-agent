"""What the user approves before the share tool publishes a Gist is exactly what gets published."""

from __future__ import annotations

import pytest

from alice.tools.base import ToolContext, ToolError
from alice.tools.permshare import MAX_FILES, Share
from tests.conftest import make_config


class API:
    def __init__(self):
        self.calls = []

    def post(self, path, body):
        self.calls.append((path, body))
        return {"html_url": "https://gist.github.com/x/1", "files": {}}


def share_ctx(workdir):
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    api = API()
    ctx.state["github_api"] = api
    return ctx, api


def test_summary_names_every_file_the_user_approves():
    paths = [f"f{i}.md" for i in range(10)]
    assert Share().summary({"paths": paths}) == ", ".join(paths)


def test_summary_says_when_the_gist_would_be_public():
    assert Share().summary({"paths": ["a.md"], "public": True}) == "a.md (public)"
    assert Share().summary({"paths": ["a.md"], "public": False}) == "a.md"
    assert Share().summary({"paths": ["a.md"]}) == "a.md"


def test_more_than_ten_files_are_refused_not_cut(workdir):
    for i in range(11):
        (workdir / f"f{i}.md").write_text("x", encoding="utf-8")
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match=r"at most 10 files at a time \(11 given\)"):
        Share().run(ctx, [f"f{i}.md" for i in range(11)])
    assert api.calls == []
    Share().run(ctx, [f"f{i}.md" for i in range(10)])
    assert len(api.calls[0][1]["files"]) == 10


def test_two_files_with_the_same_name_are_refused(workdir):
    for d in ("a", "b"):
        (workdir / d).mkdir()
        (workdir / d / "report.md").write_text(f"from {d}", encoding="utf-8")
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="two files are named report.md"):
        Share().run(ctx, ["a/report.md", "b/report.md"])
    assert api.calls == []


def test_the_same_file_twice_is_refused_too(workdir):
    (workdir / "a.md").write_text("x", encoding="utf-8")
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="two files are named a.md"):
        Share().run(ctx, ["a.md", "./a.md"])
    assert api.calls == []


def test_file_limit_matches_the_description():
    assert MAX_FILES == 10 and "at most 10" in Share.parameters["properties"]["paths"]["description"]
