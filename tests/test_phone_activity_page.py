"""The account menu's Activity on the phone opened the Tasks list with no tab picked and never showed the events."""

from __future__ import annotations

import re

from alice.app.server import STATIC


def _js() -> str:
    return (STATIC / "dm.js").read_text(encoding="utf-8")


def test_activity_opens_its_own_page_with_the_computer_events():
    js = _js()
    # the menu row calls the page, it no longer sets a Tasks tab that renderBell doesn't know
    assert re.search(r'item\("hist", _\("Activity"\), dmActivity\);', js)
    assert 'DM.tasksTab = "events"' not in js
    fn = js[js.index("function dmActivity()"):js.index("function dmSuggestPage(")]
    assert 'show("bell")' in fn and 'popAll("bell")' in fn
    assert 'push("bell", _("Activity")' in fn and "drawEvents(body, false)" in fn and "entry.refresh" in fn


def test_tasks_list_falls_back_to_all_for_a_tab_it_does_not_know():
    js = _js()
    bell = js[js.index("renderBell = function ()"):js.index("function dmWorkPage(")]
    tabs = re.search(r'if \(!\[([^\]]*)\]\.includes\(DM\.tasksTab\)\) DM\.tasksTab = "all";', bell)
    assert tabs
    known = set(re.findall(r'"(\w+)"', tabs.group(1)))
    # every tab the segment control offers is kept
    seg = re.search(r"dmSeg\(\[(.*?)\],\s*DM\.tasksTab", bell, re.S)
    assert seg and known == set(re.findall(r'\["(\w+)"', seg.group(1)))


def test_activity_timeline_has_dm_spacing():
    css = (STATIC / "dm.css").read_text(encoding="utf-8")
    assert re.search(r"body\.dm \.tl \{[^}]*padding-left: 22px", css)
    assert re.search(r"body\.dm \.tli \{[^}]*padding:", css)
