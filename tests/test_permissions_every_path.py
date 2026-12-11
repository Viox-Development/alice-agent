"""deny and ask rules with a path pattern are checked against every path a call names, not only "path": the files in
an apply_patch text, a file_ops "paths" list and a move/copy "destination". allow rules are not widened."""

from __future__ import annotations

import pytest

from alice import permissions as perm
from alice.tools.base import DANGER, SEND, WRITE, Tool, ToolContext
from tests.conftest import make_config


class FakeTool(Tool):
    def __init__(self, name: str, risk: str = WRITE):
        self.name = name
        self.risk = risk


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def patch(*lines: str) -> str:
    return "\n".join(["*** Begin Patch", *lines, "*** End Patch"])


DENY = {"allow": [], "ask": [], "deny": ["*(secrets/*)", "*(*.env)"]}


@pytest.mark.parametrize(
    "text",
    [
        patch("*** Add File: secrets/key.txt", "+x"),
        patch("*** Add File: notes.txt", "+x", "*** Delete File: secrets/key.txt"),
        patch("*** Update File: a.txt", "*** Move to: prod.env", "@@", "-a", "+b"),
        patch("*** Add File: ./secrets/key.txt", "+x"),
    ],
)
def test_deny_rule_stops_a_patch_that_touches_a_denied_file(ctx, text):
    p = perm.Permissions("yolo", rules=DENY)
    assert p.decide(FakeTool("apply_patch"), {"patch": text}, ctx) == "deny"


def test_deny_rule_stops_a_patch_with_an_absolute_path(ctx, workdir):
    p = perm.Permissions("yolo", rules=DENY)
    text = patch(f"*** Add File: {workdir / 'secrets' / 'key.txt'}", "+x")
    assert p.decide(FakeTool("apply_patch"), {"patch": text}, ctx) == "deny"


def test_a_harmless_patch_is_not_denied(ctx):
    p = perm.Permissions("yolo", rules=DENY)
    assert p.decide(FakeTool("apply_patch"), {"patch": patch("*** Add File: notes.txt", "+x")}, ctx) == "allow"


def test_deny_rule_stops_a_multi_file_operation(ctx):
    p = perm.Permissions("yolo", rules=DENY)
    args = {"action": "delete", "paths": ["a.txt", "secrets/key.txt"]}
    assert p.decide(FakeTool("file_ops"), args, ctx) == "deny"
    assert p.matching_rule(FakeTool("file_ops"), args, ctx, "deny") == "*(secrets/*)"


def test_deny_rule_stops_a_move_into_a_denied_place(ctx):
    p = perm.Permissions("yolo", rules=DENY)
    args = {"action": "move", "path": "a.txt", "destination": "prod.env"}
    assert p.decide(FakeTool("file_ops"), args, ctx) == "deny"
    ok = {"action": "move", "path": "a.txt", "destination": "b.txt"}
    assert p.decide(FakeTool("file_ops"), ok, ctx) == "allow"


def test_deny_rule_stops_sharing_a_denied_file(ctx):
    p = perm.Permissions("yolo", rules={"allow": [], "ask": [], "deny": ["share(*.env)"]})
    assert p.decide(FakeTool("share", SEND), {"paths": ["report.md", ".env"]}, ctx) == "deny"


def test_ask_rule_applies_to_every_path_too(ctx):
    p = perm.Permissions("auto", rules={"allow": [], "ask": ["apply_patch(migrations/*)"], "deny": []})
    text = patch("*** Add File: notes.txt", "+x", "*** Add File: migrations/0002.sql", "+y")
    assert p.decide(FakeTool("apply_patch"), {"patch": text}, ctx) == "ask"


def test_allow_rule_is_not_widened_by_other_paths(ctx):
    p = perm.Permissions("ask", rules={"allow": ["apply_patch(src/*)", "file_ops(src/*)"], "ask": [], "deny": []})
    text = patch("*** Add File: src/a.py", "+x")
    assert p.decide(FakeTool("apply_patch"), {"patch": text}, ctx) == "ask"
    args = {"action": "delete", "paths": ["src/a.py"]}
    assert p.decide(FakeTool("file_ops"), args, ctx) == "ask"


def test_a_command_is_matched_on_the_command_alone(ctx):
    p = perm.Permissions("yolo", rules=DENY)
    args = {"command": "ls", "paths": ["secrets/key.txt"], "destination": "prod.env"}
    assert p.decide(FakeTool("run_command", DANGER), args, ctx) == "allow"


def test_bad_values_in_other_paths_are_ignored(ctx):
    p = perm.Permissions("yolo", rules=DENY)
    args = {"action": "delete", "paths": [None, 3, ""], "destination": 5, "patch": "not a patch"}
    assert p.decide(FakeTool("file_ops"), args, ctx) == "allow"


def test_rule_matches_keeps_its_old_meaning_without_every_path():
    args = {"patch": patch("*** Add File: secrets/key.txt", "+x")}
    assert not perm.rule_matches("apply_patch(secrets/*)", "apply_patch", args)
    assert perm.rule_matches("apply_patch(secrets/*)", "apply_patch", args, every_path=True)
