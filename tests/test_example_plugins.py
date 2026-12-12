"""examples/plugins/: each example loads through the plugin loader from a plugin folder and its tools work."""

from __future__ import annotations

import datetime as dt
import random
import re
import shutil
import sys
from pathlib import Path

import pytest

from alice import plugins
from alice.config import Config, default_config_dict
from alice.tools import builtin_tools, groups
from alice.tools.base import ToolContext, ToolError

EXAMPLES = Path(__file__).resolve().parent.parent / "examples" / "plugins"
SOURCES = {"dice": "dice.py", "units": "units.py", "word_of_the_day": "word_of_the_day"}


@pytest.fixture
def loaded(tmp_path, monkeypatch):
    """Copy every example into a fresh plugin folder and load it the way ALICE does at startup."""
    folder = tmp_path / "plugins"
    folder.mkdir()
    for src in SOURCES.values():
        path = EXAMPLES / src
        if path.is_dir():
            shutil.copytree(path, folder / src)
        else:
            shutil.copy(path, folder / src)
    monkeypatch.setattr(plugins, "plugin_dir", lambda: folder)
    monkeypatch.setattr(plugins, "_entry_points", lambda: [])
    reserved = {t.name for t in builtin_tools()} | set(groups.GROUPS) | {"all"}
    found = plugins.load_plugins(Config(default_config_dict()), reserved=reserved)
    assert plugins.errors() == []
    return {p.name: p for p in found}


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(cwd=tmp_path, config=Config(default_config_dict()))


def _tool(loaded, plugin, name):
    return next(t for t in loaded[plugin].tools if t.name == name)


def test_every_example_loads_without_errors_or_clashes(loaded):
    assert set(loaded) == set(SOURCES)
    for p in loaded.values():
        assert p.description and p.version == "1.0"
        re.compile(p.keywords)


def test_example_tools_follow_the_tool_style_rules(loaded):
    """The same basic checks tests/test_tool_style.py makes for built-in tools (docs/TOOL-STYLE.md)."""
    for p in loaded.values():
        for tool in p.tools:
            desc = tool.description.strip()
            assert len(desc) >= 150 and desc[0].isupper(), tool.name
            assert len(desc) < 1000, f"{tool.name}: Gemini Live cuts descriptions after 1000 characters"
            assert tool.name == tool.name.lower() and " " not in tool.name and "-" not in tool.name
            props = tool.parameters.get("properties") or {}
            for name, prop in props.items():
                assert len(str(prop.get("description") or "")) >= 8, f"{tool.name}.{name}"
            for req in tool.parameters.get("required") or []:
                assert req in props, f"{tool.name}: required {req!r} is not defined"


def test_keywords_open_the_groups_for_typical_requests(loaded):
    def opens(plugin, text):
        return re.search(loaded[plugin].keywords, text, re.IGNORECASE) is not None

    assert opens("dice", "roll 2d6 for me") and opens("dice", "zar at")
    assert opens("units", "convert 5 miles to km") and opens("units", "100 fahrenheit kaç derece")
    assert opens("word_of_the_day", "what's the word of the day?")
    assert not opens("dice", "good morning") and not opens("units", "good morning")


# ------------------------------------------------------------------------ dice
def test_dice_roll_adds_the_bonus_and_lists_each_die(loaded, ctx, monkeypatch):
    rolls = iter([4, 2])
    monkeypatch.setattr(random, "randint", lambda a, b: next(rolls))
    assert _tool(loaded, "dice", "dice_roll").run(ctx, dice="2d6+1").text == "2d6+1: 4 + 2 + 1 = 7"


def test_dice_roll_defaults_to_one_die_and_handles_a_minus(loaded, ctx, monkeypatch):
    seen = []
    monkeypatch.setattr(random, "randint", lambda a, b: seen.append((a, b)) or 20)
    assert _tool(loaded, "dice", "dice_roll").run(ctx, dice=" D20 - 3 ").text == "1d20-3: 20 - 3 = 17"
    assert seen == [(1, 20)]


def test_dice_roll_results_stay_in_range(loaded, ctx):
    tool = _tool(loaded, "dice", "dice_roll")
    for _ in range(50):
        total = int(tool.run(ctx, dice="3d6").text.rsplit("= ", 1)[1])
        assert 3 <= total <= 18


@pytest.mark.parametrize("dice, error", [
    ("", "could not read"), ("two dice", "could not read"), ("0d6", "between 1 and 100"),
    ("101d6", "between 1 and 100"), ("1d1", "2 to 1000 sides"), ("1d1001", "2 to 1000 sides"),
])
def test_dice_roll_explains_what_to_write(loaded, ctx, dice, error):
    with pytest.raises(ToolError, match=error):
        _tool(loaded, "dice", "dice_roll").run(ctx, dice=dice)


def test_pick_random_picks_without_repeats(loaded, ctx):
    tool = _tool(loaded, "dice", "pick_random")
    picked = tool.run(ctx, options=["pizza", " sushi ", "", "kebab"], count=3).text.split(", ")
    assert sorted(picked) == ["kebab", "pizza", "sushi"]
    assert tool.run(ctx, options=["only"]).text == "only"


@pytest.mark.parametrize("options, count, error", [
    ([], 1, "no options"), (["", "  "], 1, "no options"), (["a", "b"], 3, "between 1 and 2"),
    (["a"], 0, "between 1 and 1"),
])
def test_pick_random_refuses_impossible_requests(loaded, ctx, options, count, error):
    with pytest.raises(ToolError, match=error):
        _tool(loaded, "dice", "pick_random").run(ctx, options=options, count=count)


# ----------------------------------------------------------------------- units
@pytest.mark.parametrize("value, a, b, expected", [
    (5, "mi", "km", "5 mi = 8.04672 km"),
    (1, "kg", "lb", "1 kg = 2.20462 lb"),
    (100, "c", "f", "100 c = 212 f"),
    (-40, "F", "C", "-40 F = -40 C"),
    (0, "k", "c", "0 k = -273.15 c"),
    (36, "km/h", "m/s", "36 km/h = 10 m/s"),
    (1, "gal", "l", "1 gal = 3.78541 l"),
    (2.5, "nmi", "m", "2.5 nmi = 4630 m"),
])
def test_unit_convert(loaded, ctx, value, a, b, expected):
    assert _tool(loaded, "units", "unit_convert").run(ctx, value=value, from_unit=a, to_unit=b).text == expected


@pytest.mark.parametrize("value, a, b, error", [
    (1, "parsec", "km", "unknown unit 'parsec'"),
    (1, "km", "usd", "unknown unit 'usd'"),
    (1, "kg", "km", "cannot convert mass .* to length"),
    (1, "c", "m", "cannot convert temperature .* to length"),
    ("lots", "m", "km", "value must be a number"),
])
def test_unit_convert_explains_the_problem(loaded, ctx, value, a, b, error):
    with pytest.raises(ToolError, match=error):
        _tool(loaded, "units", "unit_convert").run(ctx, value=value, from_unit=a, to_unit=b)


# ------------------------------------------------------------ word of the day
def test_word_of_the_day_is_stable_for_a_date_and_reads_its_own_folder(loaded, ctx):
    tool = _tool(loaded, "word_of_the_day", "word_of_the_day")
    mod = sys.modules[type(tool).__module__]
    words = mod.load_words()
    assert len(words) >= 7 and all(w and m for w, m in words)
    day = dt.date(2026, 12, 31)
    word, meaning = words[day.toordinal() % len(words)]
    first = tool.run(ctx, date="2026-12-31").text
    assert first == f"2026-12-31: {word}, {meaning}"
    assert tool.run(ctx, date="2026-12-31").text == first
    assert tool.run(ctx, date="2027-01-01").text != first
    assert tool.run(ctx).text.startswith(dt.date.today().isoformat() + ": ")


def test_word_of_the_day_errors(loaded, ctx, tmp_path, monkeypatch):
    tool = _tool(loaded, "word_of_the_day", "word_of_the_day")
    mod = sys.modules[type(tool).__module__]
    with pytest.raises(ToolError, match="must look like 2026-12-31"):
        tool.run(ctx, date="31/12/2026")
    empty = tmp_path / "words.txt"
    empty.write_text("# only a comment\n\nno colon here\n", encoding="utf-8")
    monkeypatch.setattr(mod, "WORDS", empty)
    monkeypatch.setattr(mod.load_words, "__defaults__", (empty,))
    with pytest.raises(ToolError, match="is empty"):
        tool.run(ctx)
    monkeypatch.setattr(mod, "WORDS", tmp_path / "missing.txt")
    monkeypatch.setattr(mod.load_words, "__defaults__", (tmp_path / "missing.txt",))
    with pytest.raises(ToolError, match="could not read the word list"):
        tool.run(ctx)
