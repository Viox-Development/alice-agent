"""The script that puts .github/release-highlights.md above the release draft's notes (#1032)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "release_highlights.py"
REPO_FILE = SCRIPT.parents[1] / "release-highlights.md"


@pytest.fixture
def rh():
    spec = importlib.util.spec_from_file_location("release_highlights", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


HIGHLIGHTS = "<!-- how to write this -->\n## Highlights\n\n- Auto mode\n- Notifications\n"


def test_highlights_changed_after_last_release_are_used(rh):
    out = rh.header(HIGHLIGHTS, changed="2026-12-16T10:00:00Z", released="2026-12-15T13:58:44Z")
    assert out == "## Highlights\n\n- Auto mode\n- Notifications"


def test_highlights_older_than_last_release_are_stale(rh):
    # Written for the release that is already out: the next draft starts without them.
    assert rh.header(HIGHLIGHTS, changed="2026-12-15T12:00:00Z", released="2026-12-15T13:58:44Z") == ""


def test_no_published_release_yet_uses_the_highlights(rh):
    assert rh.header(HIGHLIGHTS, changed="2026-12-15T12:00:00Z", released="").startswith("## Highlights")


def test_unknown_change_date_uses_the_highlights(rh):
    # Better to show highlights than to drop them silently when the commit date can't be read.
    assert rh.header(HIGHLIGHTS, changed="", released="2026-12-15T13:58:44Z").startswith("## Highlights")


def test_dates_with_offsets_compare_as_instants(rh):
    # 16:00+03:00 is 13:00Z, before the release at 13:58Z.
    assert rh.header(HIGHLIGHTS, changed="2026-12-15T16:00:00+03:00", released="2026-12-15T13:58:44Z") == ""


@pytest.mark.parametrize("text", ["", "\n\n", "<!-- only a comment -->\n", "<!--\nmulti\nline\n-->\n  \n"])
def test_file_with_only_comments_gives_no_header(rh, text):
    assert rh.header(text, changed="2026-12-16T10:00:00Z", released="") == ""


def test_dollar_signs_are_not_template_variables(rh):
    # release-drafter expands $VARIABLES in the header: "$CHANGES" would pull the whole change list in again.
    assert rh.header("Use $CHANGES or $5 off", changed="", released="") == "Use &#36;CHANGES or $5 off"


def test_cli_prints_the_header(rh, tmp_path, capsys):
    path = tmp_path / "h.md"
    path.write_text(HIGHLIGHTS, encoding="utf-8")
    assert rh.main([str(path), "--changed", "2026-12-16T10:00:00Z", "--released", "2026-12-15T13:58:44Z"]) == 0
    assert capsys.readouterr().out.startswith("## Highlights")


def test_cli_missing_file_prints_nothing(rh, tmp_path, capsys):
    assert rh.main([str(tmp_path / "missing.md"), "--changed", "", "--released", ""]) == 0
    assert capsys.readouterr().out == ""


def test_repo_file_keeps_its_how_to_and_goes_stale_after_a_release(rh):
    # The committed file keeps the how-to comment, which never reaches the notes. The highlights written under it
    # for the next release (#1032) are left out of every draft once a release is published after the file changed,
    # so no later draft gets highlights written for an earlier release.
    text = REPO_FILE.read_text(encoding="utf-8")
    assert text.lstrip().startswith("<!--")
    assert "How to use it" not in rh.header(text, changed="", released="")
    assert rh.header(text, changed="2026-01-01T00:00:00Z", released="2026-01-02T00:00:00Z") == ""
