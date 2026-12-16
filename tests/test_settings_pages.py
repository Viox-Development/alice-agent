"""#1095: the pages' own parts (rows, cards, switches, risks, filter chips) wear the design language inside the
Settings window, also the ones a page adds after it loads, and the Core page no longer drops the keyboard focus."""

import re

from alice.app.server import STATIC

CSS = (STATIC / "settings.css").read_text(encoding="utf-8")
UI = (STATIC / "ui.js").read_text(encoding="utf-8")


def test_the_pages_own_parts_are_styled_inside_the_window():
    for sel in (".list-row", ".enroll", ".key-card", ".tool-card", ".risk", ".chip-btn", ".switch", ".enroll-meter"):
        assert re.search(r"#setRows (?::is\([^)]*)?" + re.escape(sel) + r"\b", CSS), sel
    # rows that follow one another read as one group even when a page adds them later
    assert ":has(+ :is(.at-row, .list-row))" in CSS


def test_the_core_page_waits_while_a_control_has_the_focus():
    page = UI[UI.index("function systemPane(") : UI.index("function keyName(")]
    assert "body.contains(document.activeElement)" in page


def test_the_tools_search_is_a_design_language_field():
    page = UI[UI.index("function toolsPage(") : UI.index("function healthPane(")]
    assert 'el("input", "at-field")' in page
