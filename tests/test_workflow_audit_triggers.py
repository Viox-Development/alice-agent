"""Privileged trigger detection in the workflow audit (alice/workflow_audit.py) for the short trigger forms, and the
f-string operator count of the workflow script checker (alice/workflow/script.py)."""

from __future__ import annotations

import pytest

from alice import workflow_audit
from alice.workflow.script import _in_braces

PWN = """name: ci
on: {trigger}
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{{{ github.event.pull_request.head.sha }}}}
"""


@pytest.mark.parametrize("trigger", ["pull_request_target", "workflow_run", "'pull_request_target'",
                                     "pull_request_target  # labels only"])
def test_single_trigger_on_the_on_line_is_privileged(trigger):
    """Bug: `on: pull_request_target` (one trigger, written on the `on:` line) was not seen as privileged, so a
    checkout of the PR's head under it was not reported as a pwn request."""
    found = workflow_audit.audit(PWN.format(trigger=trigger))
    assert [(i.line, i.severity) for i in found] == [(9, "critical")]


@pytest.mark.parametrize("trigger", ["pull_request", "push", "pull_request_targets", "[push, pull_request]"])
def test_ordinary_triggers_are_not_privileged(trigger):
    assert workflow_audit.audit(PWN.format(trigger=trigger)) == []


def test_quoted_on_key_and_list_item_with_a_comment():
    assert workflow_audit._privileged(["'on': workflow_run"])
    assert workflow_audit._privileged(["on:", "  - workflow_run  # after CI"])


def test_privileged_without_a_jobs_section():
    assert workflow_audit._privileged(["on:", "  pull_request_target:"])
    assert not workflow_audit._privileged(["name: nothing", "on: push"])


@pytest.mark.parametrize("text, count", [
    ('f"plain"', 0),
    ('f"{a}"', 0),
    ('f"{a+b}"', 1),
    ('f"{{not a field}} {x.y}"', 1),       # escaped braces are text, the field has one operator
    ('f"{d[k]:>10}"', 3),                  # [ : > all count, the closing ] does not
    ('f"{a}}}"', 0),                        # a stray closing brace does not go below zero
    ('f"}{a*b}"', 1),
])
def test_in_braces_counts_operators_inside_fields(text, count):
    assert _in_braces(text) == count
