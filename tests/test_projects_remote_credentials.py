"""A remote URL's user name and token must never reach the projects.json card file, whatever the URL scheme."""

from __future__ import annotations

import json

import pytest

from alice import projects as pj


@pytest.mark.parametrize(("url", "clean"), [
    ("https://me:ghp_secret@github.com/me/repo.git", "me/repo"),
    ("http://me:ghp_secret@github.com/me/repo.git", "me/repo"),
    ("ssh://me:secret@github.com/me/repo.git", "me/repo"),
    ("http://oauth2:glpat-secret@gitlab.example.com/team/app.git", "http://gitlab.example.com/team/app.git"),
    ("HTTPS://tok@gitlab.com/a/b.git", "HTTPS://gitlab.com/a/b.git"),
    ("git+ssh://deploy:secret@host.example/x.git", "git+ssh://host.example/x.git"),
    ("git@github.com:me/repo.git", "me/repo"),
    ("https://github.com/me/repo", "me/repo"),
])
def test_clean_remote_drops_credentials(url, clean):
    assert pj._clean_remote(url) == clean


def test_saved_card_has_no_token(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "alice"))
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "config").write_text(
        '[remote "origin"]\n\turl = http://oauth2:glpat-secret@gitlab.example.com/team/app.git\n', encoding="utf-8")
    pj.save([pj.card(repo, "repo")])
    text = (tmp_path / "alice" / "projects.json").read_text(encoding="utf-8")
    assert "glpat-secret" not in text and "oauth2" not in text
    assert json.loads(text)["projects"][0]["remote"] == "http://gitlab.example.com/team/app.git"
