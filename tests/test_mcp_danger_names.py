"""MCP tools that delete, merge or close ask first in every naming style, not only snake_case."""

from __future__ import annotations

import pytest

from alice import mcp
from alice.tools.base import DANGER, EXEC, READ, WRITE


class Srv:
    name = "srv"
    trust_annotations = False


def risk(name: str, **spec) -> str:
    return mcp.MCPTool(Srv(), {"name": name, **spec}).risk


@pytest.mark.parametrize(
    "name",
    [
        # kebab-case, dotted and camelCase names ran in auto mode without asking
        "branch-delete", "API-delete-a-block", "page.delete", "repoDelete", "APIDelete", "git-push-force",
        "issues/close", "notion-archive-page", "removeMember", "repo:transfer",
        # these were already caught and stay caught
        "delete_file", "merge_pull_request", "deleteFile", "dropTable", "close-issue", "DELETE_REPO", "force_push",
        "Destroy",
    ],
)
def test_destructive_names_ask_first(name):
    assert risk(name) == DANGER


@pytest.mark.parametrize(
    "name",
    ["create_issue", "list-branches", "getPage", "search.files", "undelete", "unarchive_page", "emerge", "redrop"],
)
def test_other_names_stay_exec(name):
    assert risk(name) == EXEC


def test_read_only_hint_rules_are_unchanged():
    assert risk("branch-delete", annotations={"readOnlyHint": True}) == DANGER
    assert risk("list-files", annotations={"readOnlyHint": True}) == WRITE

    class Trusted(Srv):
        trust_annotations = True

    assert mcp.MCPTool(Trusted(), {"name": "list-files", "annotations": {"readOnlyHint": True}}).risk == READ


@pytest.mark.parametrize(
    ("name", "words"),
    [("repoDelete", ["repo", "Delete"]), ("APIDelete", ["API", "Delete"]), ("a-b.c/d", ["a", "b", "c", "d"]),
     ("delete2File", ["delete2", "File"]), ("HTTPServer_close", ["HTTP", "Server", "close"])],
)
def test_word_break(name, words):
    assert [w for w in mcp._WORD_BREAK.split(name) if w] == words
