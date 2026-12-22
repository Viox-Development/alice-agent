"""The docs stay in step with the code: the feature registry, the generated pages and every link (scripts/docs_check.py)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "docs_check.py"


@pytest.fixture(scope="module")
def dc():
    spec = importlib.util.spec_from_file_location("docs_check", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["docs_check"] = mod  # dataclasses look their module up here
    try:
        spec.loader.exec_module(mod)
        yield mod
    finally:
        sys.modules.pop("docs_check", None)


def test_registry_matches_the_code(dc):
    problems = dc.check_registry(dc.load_registry(), dc.collect_facts())
    assert not problems, "docs/features.toml is out of step with the code:\n" + "\n".join(problems)


def test_generated_pages_are_current(dc):
    problems = dc.check_generated()
    assert not problems, "\n".join(problems)


def test_every_relative_link_resolves(dc):
    problems = dc.check_links()
    assert not problems, "broken links in the docs:\n" + "\n".join(problems)


def test_the_guide_is_the_same_in_both_languages(dc):
    problems = dc.check_languages()
    assert not problems, "docs/guide and docs/guide/tr have drifted apart:\n" + "\n".join(problems)


def _guide(tmp_path, english: str, turkish: str | None):
    (tmp_path / "tr").mkdir()
    (tmp_path / "x.md").write_text(english, encoding="utf-8")
    if turkish is not None:
        (tmp_path / "tr" / "x.md").write_text(turkish, encoding="utf-8")
    return tmp_path


def test_a_translated_page_may_say_it_in_its_own_words(dc, tmp_path):
    guide = _guide(tmp_path, "# Notes\n\n## Search\n\nSet `[voice] engine`, then:\n\n```bash\n"
                             "alice notes search jump --days 3   # the last three\n```\n",
                   "# Notlar\n\n## Ara\n\n```bash\nalice notes search zıplama --days 3   # son üç gün\n```\n\n"
                   "Önce `[voice] engine` ayarla.\n")
    assert dc.check_languages(guide) == []


@pytest.mark.parametrize("turkish, expected", [
    (None, "docs/guide/x.md has no Turkish page"),
    ("# A\n\n`alice doctor`, `[voice] engine`, `~/.alice/.env`\n", "headings don't match"),
    ("# A\n\n## B\n\n`alice doctor`, `[voice] engine`\n", "lacks what docs/guide/x.md has: ~/.alice/.env"),
    ("# A\n\n## B\n\n`alice doctor`, `[voice] mode`, `~/.alice/.env`\n", "docs/guide/x.md lacks what"),
])
def test_languages_that_drift_apart_are_reported(dc, tmp_path, turkish, expected):
    guide = _guide(tmp_path, "# A\n\n## B\n\n`alice doctor`, `[voice] engine`, `~/.alice/.env`\n", turkish)
    problems = dc.check_languages(guide)
    assert any(expected in p for p in problems), problems


def test_a_turkish_page_alone_is_reported(dc, tmp_path):
    guide = _guide(tmp_path, "# A\n", "# A\n")
    (guide / "tr" / "y.md").write_text("# Y\n", encoding="utf-8")
    assert dc.check_languages(guide) == ["docs/guide/tr/y.md has no English page: add docs/guide/y.md"]


@pytest.mark.parametrize("name", ["README.md", "docs/README.tr.md"])
def test_the_readme_keeps_its_fixed_parts(dc, name):
    """CONTRIBUTING.md, What stays in the README: a rewrite once dropped the badges and Star History."""
    text = (dc.ROOT / name).read_text(encoding="utf-8")
    title, badges = text.split("\n")[0], text.split("\n")[2]
    assert title == "# ALICE Lumière"
    for part in ("ci.yml/badge.svg", "codeql.yml/badge.svg", "coverage-badge", "License-AGPL_v3", "badge/python-",
                 "badge/platform-", "PRs-welcome"):
        assert part in badges, f"{name}: the badge {part} is missing under the title"
    assert "Artificial Logic and Intelligence Computation Engine" in text and "⭐" in text
    star = text[text.index("## Star History"):]
    assert star.count("\n## ") == 0, f"{name}: Star History is the last section"
    assert "prefers-color-scheme: dark" in star and "prefers-color-scheme: light" in star
    assert "https://www.star-history.com/?repos=viox-development%2Falice-agent" in star


def _feature(**kw):
    base = {"id": "x", "name": "X", "area": "Extras", "summary": "s", "code": ["alice/cli.py"], "docs": []}
    base.update(kw)
    return base


def _facts(dc, **kw):
    facts = dict(config_sections={"voice"}, commands=("voice",), pages={"ALICE → Voice"}, extras={"voice"},
                 guide_pages=set())
    facts.update(kw)
    return dc.Facts(**facts)


def test_a_complete_entry_passes(dc):
    f = _feature(config=["voice"], commands=["voice"], settings=["ALICE → Voice"], extra="voice",
                 docs=["docs/guide/voice.md"])
    assert dc.check_registry([f], _facts(dc)) == []


@pytest.mark.parametrize("change, expected", [
    ({"code": ["alice/no_such_module.py"]}, "code path alice/no_such_module.py does not exist"),
    ({"config": ["nope"]}, "[nope] is not in DEFAULT_CONFIG_TOML"),
    ({"commands": ["nope"]}, "`alice nope` is not in SUBCOMMANDS"),
    ({"settings": ["ALICE → Nope"]}, "Settings page 'ALICE → Nope' is not in settings.js"),
    ({"extra": "nope"}, "pip extra 'nope' is not in pyproject.toml"),
    ({"docs": ["docs/guide/nope.md"]}, "doc page docs/guide/nope.md is broken"),
    ({"docs": ["docs/guide/voice.md#no-such-heading"]}, "has no heading with that anchor"),
    ({"area": "Nope"}, "area must be one of"),
    ({"platforms": ["amiga"]}, "platform 'amiga'"),
    ({"colour": "red"}, "unknown field 'colour'"),
])
def test_a_wrong_entry_is_reported(dc, change, expected):
    f = _feature(config=["voice"], commands=["voice"])
    f.update(change)
    problems = dc.check_registry([f], _facts(dc))
    assert any(expected in p for p in problems), problems


def test_a_section_command_or_guide_page_without_a_feature_is_reported(dc):
    facts = _facts(dc, config_sections={"voice", "newthing"}, commands=("voice", "newcmd"),
                   guide_pages={"docs/guide/voice.md", "docs/guide/new.md"})
    f = _feature(config=["voice"], commands=["voice"], docs=["docs/guide/voice.md"])
    problems = "\n".join(dc.check_registry([f], facts))
    assert "[newthing] belongs to no feature" in problems
    assert "`alice newcmd` belongs to no feature" in problems
    assert "docs/guide/new.md belongs to no feature" in problems


def test_two_features_cannot_claim_one_section_or_share_a_heading(dc):
    a = _feature(id="a", name="Same", config=["voice"], commands=["voice"])
    b = _feature(id="a", name="Same", config=["voice"])
    problems = "\n".join(dc.check_registry([a, b], _facts(dc)))
    assert "the id is used twice" in problems
    assert "[voice] is already listed by a" in problems
    assert "share the heading anchor #same" in problems


def test_slug_follows_github(dc):
    assert dc.slug("Install (Windows)") == "install-windows"
    assert dc.slug("Go to (Ctrl+K)") == "go-to-ctrlk"
    assert dc.slug("KAIROS: the background watch") == "kairos-the-background-watch"
    assert dc.slug("`[voice]` and [the guide](x.md)") == "voice-and-the-guide"
    assert dc.slug("Ev: bilgisayar, Wi-Fi, TV ve telefon") == "ev-bilgisayar-wi-fi-tv-ve-telefon"


def test_broken_links_and_anchors_are_found(dc, tmp_path):
    (tmp_path / "other.md").write_text("# Title\n\n## Two words\n", encoding="utf-8")
    page = tmp_path / "page.md"
    page.write_text("[ok](other.md#two-words) [web](https://example.com) [self](#here)\n\n## Here\n\n"
                    "[gone](missing.md) [bad anchor](other.md#nope)\n\n```\n[in code](also-missing.md)\n```\n"
                    "`[inline](inline-missing.md)`\n", encoding="utf-8")
    problems = "\n".join(dc.check_links([page]))
    assert "missing.md, which does not exist" in problems
    assert "other.md#nope, but other.md has no heading" in problems
    assert "also-missing" not in problems and "inline-missing" not in problems
    assert "two-words" not in problems and "example.com" not in problems and "#here" not in problems


def test_config_chunks_keep_comments_with_their_section(dc):
    text = "# header\n\n# about a\n[a]\nx = 1\n\n[a.sub]\ny = 2\n# about b\n[b]\nz = 3\n"
    chunks = dict(dc.config_chunks(text))
    assert chunks[""] == "# header"
    assert chunks["a"].startswith("# about a\n[a]") and "[a.sub]" in chunks["a"]
    assert chunks["b"] == "# about b\n[b]\nz = 3"
