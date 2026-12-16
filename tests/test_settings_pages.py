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


def test_the_window_opens_before_the_page_has_its_data_and_the_last_click_wins():
    js = (STATIC / "settings.js").read_text(encoding="utf-8")
    fn = js[js.index("showSettings = async function") :]
    assert fn.index('$("#setLayer").hidden = false') < fn.index("await stShowPage(tab)")
    assert "if (ST.tab !== tab)" in fn[fn.index("await stShowPage(tab)") :]


def test_a_page_asks_for_its_data_in_parallel():
    show = UI[UI.index("async function showSettings(") :]
    show = show[: show.index("const sec = secOf(tab)")]
    assert "Promise.all" in show
    assert show.count("await api(") == 1
