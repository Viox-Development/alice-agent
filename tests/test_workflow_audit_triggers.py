"""Privileged trigger detection in the workflow audit (alice/workflow_audit.py) for the short trigger forms."""

from __future__ import annotations

import pytest

from alice import workflow_audit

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
