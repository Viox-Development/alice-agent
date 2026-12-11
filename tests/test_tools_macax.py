"""macOS UI elements (alice/tools/macax.py): the paths test_macax.py leaves out.

Rows with bad numbers, the item limit, the script sent to osascript, osascript missing or too slow, other
osascript errors, and the mouse actions of MacElement.
"""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from alice.tools import macax

SEP = macax.SEP


def row(role, name="", value="", x=10, y=20, w=100, h=30):
    return SEP.join([role, name, value, str(x), str(y), str(w), str(h)])


def out(*rows, title="Notes"):
    return "\n".join([title, *rows]) + "\n"


# ---------------------------------------------------------------- parse


def test_parse_empty_output():
    assert macax.parse("") == ("", [])
    assert macax.parse(None) == ("", [])  # type: ignore[arg-type]
    assert macax.parse("  Only a title  \n") == ("Only a title", [])


def test_parse_skips_rows_with_bad_numbers_and_keeps_reals_and_negatives():
    title, items = macax.parse(out(row("AXButton", "Bad", x="left"),
                                   row("AXButton", "Real", x="10.7", y="-900", w="80.2", h="24.9"),
                                   row("AXButton", "Wide", w="2", h="1")))
    assert title == "Notes"
    (item,) = items
    assert item["name"] == "Real" and item["rect"] == (10, -900, 90, -876) and item["center"] == (50, -888)


def test_parse_keeps_unnamed_fields_and_web_areas_but_not_other_unnamed_controls():
    _t, items = macax.parse(out(row("AXSearchField"), row("AXWebArea"), row("AXLink"), row("AXPopUpButton")))
    assert [i["role"] for i in items] == ["Edit", "Document", "ComboBox"]


def test_parse_drops_values_of_controls_that_are_not_edited():
    _t, items = macax.parse(out(row("AXCheckBox", "Wrap", "1"), row("AXComboBox", "Font", " Menlo ")))
    assert [(i["name"], i["value"]) for i in items] == [("Wrap", ""), ("Font", "Menlo")]


def test_parse_cuts_long_names_and_values_and_fills_the_common_fields():
    _t, (item,) = macax.parse(out(row("AXTextArea", "n" * 100, "v" * 100)))
    assert len(item["name"]) == len(item["value"]) == 80
    assert item["auto_id"] == "" and item["enabled"] is True and item["id"] == 1


def test_parse_stops_at_the_limit():
    rows = [row("AXButton", f"b{i}") for i in range(10)]
    _t, items = macax.parse(out(*rows), limit=3)
    assert [i["name"] for i in items] == ["b0", "b1", "b2"] and [i["id"] for i in items] == [1, 2, 3]


# ---------------------------------------------------------------- collect


@pytest.fixture
def osascript(monkeypatch):
    monkeypatch.setattr(macax.shutil, "which", lambda name: "/usr/bin/osascript" if name == "osascript" else None)


def test_collect_needs_osascript(monkeypatch):
    monkeypatch.setattr(macax.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="osascript not found"):
        macax.collect(run=lambda *a, **k: pytest.fail("must not run"))


def test_collect_sends_the_script_with_the_item_limit_and_a_time_limit(osascript):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return SimpleNamespace(returncode=0, stdout=out(row("AXButton", "OK")), stderr="")

    win, items, wrappers = macax.collect("  Notes  ", limit=100, budget=10, run=run)
    cmd, kw = seen["cmd"], seen["kw"]
    assert cmd[:2] == ["/usr/bin/osascript", "-e"] and cmd[3] == "Notes"
    assert "if n > 400 then exit repeat" in cmd[2] and "LIMIT" not in cmd[2]
    assert kw["timeout"] == 12 and kw["capture_output"] and kw["text"] and kw["errors"] == "replace"
    assert win == "Notes" and wrappers[1].rect == items[0]["rect"]


def test_collect_small_limit_and_budget_have_floors(osascript):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["timeout"] = cmd, kw["timeout"]
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    assert macax.collect(None, limit=5, budget=0.1, run=run) == ("", [], {})
    assert "if n > 200 then exit repeat" in seen["cmd"][2] and seen["cmd"][3] == "" and seen["timeout"] == 3.0


def test_collect_too_slow(osascript):
    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    with pytest.raises(RuntimeError, match="too many elements"):
        macax.collect(run=slow)


@pytest.mark.parametrize("err", ["execution error: (-25211)", "System Events got an error (-1719)"])
def test_collect_permission_error_codes(osascript, err):
    with pytest.raises(RuntimeError, match="Accessibility permission"):
        macax.collect(run=lambda cmd, **kw: SimpleNamespace(returncode=1, stdout="", stderr=err))


def test_collect_other_errors(osascript):
    with pytest.raises(RuntimeError, match="no window titled Mail"):
        macax.collect("Mail", run=lambda cmd, **kw: SimpleNamespace(returncode=1, stdout="",
                                                                    stderr="  no window titled Mail (-2700)\n"))
    with pytest.raises(RuntimeError, match="could not read the window's elements"):
        macax.collect(run=lambda cmd, **kw: SimpleNamespace(returncode=1, stdout="", stderr=None))


# ---------------------------------------------------------------- MacElement


@pytest.fixture
def clicks(monkeypatch):
    got = []
    monkeypatch.setitem(sys.modules, "pyautogui",
                        SimpleNamespace(click=lambda x, y, clicks=1, button="left": got.append((x, y, clicks, button))))
    return got


def test_element_clicks_its_center(clicks):
    e = macax.MacElement((100, 200, 181, 231))
    for act in ("invoke", "click_input", "set_focus", "toggle", "expand", "collapse", "select"):
        getattr(e, act)()
    e.double_click_input()
    e.right_click_input()
    assert set(clicks[:7]) == {(140, 215, 1, "left")} and len(clicks) == 9
    assert clicks[7:] == [(140, 215, 2, "left"), (140, 215, 1, "right")]


def test_element_text_goes_through_the_keyboard(clicks):
    with pytest.raises(RuntimeError, match="keyboard"):
        macax.MacElement((0, 0, 10, 10)).set_edit_text("hello")
    assert clicks == []
