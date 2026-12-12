"""A project card must keep the whole branch name: "feature/login" is not "login"."""

from __future__ import annotations

import pytest

from alice import projects as pj


@pytest.mark.parametrize(("head", "branch"), [
    ("ref: refs/heads/main", "main"),
    ("ref: refs/heads/feature/login", "feature/login"),
    ("ref: refs/heads/users/me/fix-1", "users/me/fix-1"),
    ("ref:refs/heads/dev", "dev"),
    ("0123456789abcdef0123", "0123456"),
])
def test_card_keeps_the_whole_branch_name(tmp_path, head, branch):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text(head + "\n", encoding="utf-8")
    assert pj.card(tmp_path, "repo").branch == branch
