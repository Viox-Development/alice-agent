"""Each page opens with its own movement (docs/DESIGN.md, Motion; issue #1114).

The shared parts (atEnter, .at-enter, .at-stagger) are tested in test_design_language.py. These tests pin which
movement each desktop page asked for, so a later change to a page doesn't quietly drop it or swap it for another."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
DUET = (STATIC / "duet.js").read_text(encoding="utf-8")
DUET_CSS = (STATIC / "duet.css").read_text(encoding="utf-8")
KASA = (STATIC / "kasa.js").read_text(encoding="utf-8")


def _motion_block():
    start = DUET.index("/* ================================================================== motion")
    return DUET[start:]


def test_each_desktop_page_has_its_own_movement():
    block = _motion_block()
    # the conversation fades back in (it holds the composer and things fixed to it: no transform)
    assert 'atEnter($("#scroller"), undefined, "fade")' in block
    # Create: the tab fades, its compose box rises, its tiles grow in one after another
    assert 'atEnter($("#createTab"), undefined, "fade")' in block
    assert re.search(r'#createTab\.at-enter \[data-part="make-hero"\] \{ animation: at-rise', DUET_CSS)
    assert '$("#createGrid").classList.add("at-stagger", "is-grow")' in block
    # a channel rises in
    assert 'atEnter($("#projectView"))' in block
    # Memory: the explorer slides in from the left, the note rises beside it
    assert 'atEnter(root, undefined, "fade")' in KASA
    assert re.search(r"\.kasa\.at-enter > \.kasa-side \{ --at-from: -24px; animation: at-slide", DUET_CSS)


def test_a_page_moves_only_when_it_really_opens():
    block = _motion_block()
    # the same page (or the same channel) again is not a new opening
    assert "if (now === was) return;" in block
    assert '"chan:" + S.proj.id' in block
    # Create's tiles grow once per opening, not on every redraw of the list
    draw = DUET[DUET.index("function drawCreate()"):]
    draw = draw[:draw.index("\n}\n")]
    assert "DUET.createFresh && shown.length" in draw
    assert "DUET.createFresh = false; atEnter(grid);" in draw


def test_the_motion_wrappers_come_last():
    # every other markSection wrapper must already be in place, or a later one would skip the movement
    block_at = DUET.index("const _dMarkSectionMotion = markSection;")
    assert all(m.start() < block_at for m in re.finditer(r"\nmarkSection = function", DUET[:block_at]))
    assert DUET[block_at:].count("\nmarkSection = function") == 1


def test_less_motion_switches_the_page_movements_off():
    reduced = DUET_CSS[DUET_CSS.index("/* ---------- motion"):]
    assert "prefers-reduced-motion: reduce" in reduced
    assert '#createTab.at-enter [data-part="make-hero"], .kasa.at-enter > * { animation: none; }' in reduced


SETTINGS = (STATIC / "settings.js").read_text(encoding="utf-8")
SETTINGS_CSS = (STATIC / "settings.css").read_text(encoding="utf-8")


def test_settings_pages_come_in_and_the_window_settles_away():
    # another page in the window: its head comes first and its groups follow; the same page redrawn stays still
    assert 'if (SX.shown !== tab) { page.classList.add("at-stagger"); atEnter(page); rows.scrollTop = 0; }' in SETTINGS
    assert 'if (!wasOpen) { SX.shown = ""; SX.index = null; }' in SETTINGS
    # closing fades it away; opening it again meanwhile keeps it
    close = SETTINGS[SETTINGS.index("function closeSettingsWindow()"):]
    assert "atLeave(layer, () => { layer.hidden = true; });" in close[:close.index("\n}\n")]
    assert 'const wasOpen = !layer.hidden && !layer.classList.contains("is-leaving");' in SETTINGS
    assert "atStay(layer);" in SETTINGS
    assert re.search(r"#setLayer\.is-leaving > \.sx-scrim, #setLayer\.is-leaving > #setDlg \{ animation: at-fade-out", SETTINGS_CSS)


def test_a_settings_page_doesnt_move_the_page_under_the_window():
    assert "if (sec in SECTIONS) return;" in _motion_block()


def test_the_side_pane_pages_rise_once_and_not_on_every_message():
    side = (STATIC / "side.js").read_text(encoding="utf-8")
    chat = side[side.index("function dChatPage"):side.index("function ldListKeys")]
    assert 'atParts(body, "chat:"' in chat  # This chat is drawn again for every message: it rises once per chat
    task = side[side.index("function ldTaskPage"):]
    assert "atParts(host, r.key)" in task
    assert "dataset.drawn" not in side  # the old guard cut a rise off mid-way when the data came
    assert 'atPartsForget($("#svTask"))' in side and 'atPartsForget($("#panelBody"))' in side


def test_the_task_list_comes_in_row_by_row_only_when_it_opens():
    js = (STATIC / "duet.js").read_text(encoding="utf-8")
    block = js[js.index("/* ================================================================== motion"):]
    assert '$("#tpList").classList.add("at-stagger")' in block
    assert "drawPane = function" in block and "DUET.tasksOpens" in block
    # the key is the opening, the tab and whether rows came: the 15 second refresh and a folded group don't move it
    assert "[DUET.tasksOpens || 0, PANE.tab," in block
    assert 'if (sec === "tasks") DUET.tasksOpens' in block


def test_the_phone_task_and_chat_pages_rise_once():
    work = (STATIC / "dm-work.js").read_text(encoding="utf-8")
    assert 'atParts(body, "w:" + w.id)' in work and 'atParts(body, "chat")' in work
    assert "entry.drawn" not in work
