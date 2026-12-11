"""A UI element whose value or name has a line break is still listed on macOS.

System Events prints one element per line, so a text area holding several lines of text (or a button whose
title wraps) came out over several lines. parse() split on every line break, saw none of the pieces as a full
row, and dropped the element, so ALICE could not find the text area it was asked to fill in.
"""

from __future__ import annotations

from alice.tools import macax

SEP = macax.SEP


def row(role, name, value, x, y, w, h):
    return SEP.join([role, name, value, str(x), str(y), str(w), str(h)])


def test_text_area_with_several_lines_is_kept():
    text = "\n".join(["Window",
                      row("AXButton", "Send", "", 10, 10, 60, 24),
                      row("AXTextArea", "Message", "Dear Ana,\nthanks for the notes.\n\nBye", 10, 50, 400, 200),
                      row("AXButton", "Cancel", "", 80, 10, 60, 24)]) + "\n"
    title, items = macax.parse(text)
    assert title == "Window"
    assert [(i["role"], i["name"]) for i in items] == [("Button", "Send"), ("Edit", "Message"), ("Button", "Cancel")]
    edit = items[1]
    assert edit["value"].startswith("Dear Ana, thanks for the notes.") and edit["value"].endswith("Bye")
    assert edit["rect"] == (10, 50, 410, 250) and [i["id"] for i in items] == [1, 2, 3]


def test_name_with_a_carriage_return_is_kept():
    text = "Window\n" + row("AXButton", "Save\rAll", "", 5, 5, 90, 30) + "\n"
    _title, (item,) = macax.parse(text)
    assert item["name"] == "Save All" and item["rect"] == (5, 5, 95, 35)


def test_a_broken_row_does_not_take_the_next_one_with_it():
    text = "\n".join(["Window", "AXButton" + SEP + "half a row", row("AXButton", "OK", "", 1, 1, 50, 20)]) + "\n"
    _title, items = macax.parse(text)
    assert [i["name"] for i in items] == ["OK"]
