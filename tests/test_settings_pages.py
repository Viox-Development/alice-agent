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


def test_health_voice_usage_and_shortcuts_wear_the_design_language():
    for sel in (
        ".hl-tile",
        ".hl-list",
        ".hl-row",
        ".hl-fix",
        ".hl-prov",
        ".voice-grid",
        ".voice-card",
        ".vc-play",
        ".enroll-steps",
        ".st-stat",
        ".st-bar",
        "kbd",
    ):
        assert re.search(r"#setRows (?::is\([^)]*)?" + re.escape(sel) + r"\b", CSS), sel


def test_usage_and_shortcuts_are_rows_of_their_own_pages():
    for fn in ("function usagePane(", "function shortcutsPane("):
        page = UI[UI.index(fn) :]
        page = page[: page.index("\n}\n")]
        assert "setRow(" in page, fn
        assert "use-row" not in page and "list-row" not in page, fn
    show = UI[UI.index("async function showSettings(") :]
    assert "usagePane(pane, data.usage)" in show and "shortcutsPane(pane)" in show


def test_shortcuts_show_the_command_key_on_a_mac():
    assert 'k.replace(/\\bCtrl\\b/g, "⌘")' in UI
    page = UI[UI.index("function shortcutsPane(") :]
    assert "macKeys(k)" in page[: page.index("\n}\n")]


def test_deleting_the_voiceprint_is_not_labelled_close():
    card = UI[UI.index("function enrollCard(") :]
    card = card[: card.index("\n}\n")]
    assert 'btn(_("Close"), "remove")' not in card
    assert 'btn(_("Delete my voiceprint"), "remove")' in card


def test_no_turkish_heading_is_left_in_the_english_interface():
    # "Hook'lar (n)" was written straight into Rules and tasks, so English showed it in Turkish
    assert "Hook'lar" not in UI
    assert '_("Hooks ({n})", { n: (d.hooks || []).length })' in UI


def test_notes_and_rules_build_their_sentences_whole():
    # a sentence glued from pieces can't be translated in the right order
    assert '+ _(" removed")' not in UI
    assert '_("The definitions are in ")' not in UI
    for sel in ("pre.mem", ".chk", ".sched-wd", ".auto-preview", ".icon-btn", ".acct-code", ".acct-qr"):
        assert re.search(r"#setRows (?::is\([^)]*)?" + re.escape(sel) + r"\b", CSS), sel


def test_gmail_accounts_are_with_the_other_connections():
    assistant = UI[UI.index("function assistantPane(") :]
    assistant = assistant[: assistant.index("\n}\n")]
    assert "gmail_connect" not in assistant and "Gmail accounts" not in assistant
    connect = UI[UI.index("function connectPane(") :]
    connect = connect[: connect.index("\n}\n")]
    assert "gmailAccounts(pane, assistant || {})" in connect
    assert 'tab === "connect") && "/api/assistant"' in UI


def test_feeds_and_the_sent_list_each_live_on_one_page():
    connect = UI[UI.index("function connectPane(") :]
    connect = connect[: connect.index("\n}\n")]
    assert "d.actions" not in connect and "for (const f of d.feeds" not in connect
    assert "showSettings(tab)" in connect and '"auto")' in connect and '"logs")' in connect


def test_the_voice_page_says_its_sentence_whole():
    page = UI[UI.index("function voicePane(") : UI.index("function voicePane(") + 600]
    assert "the first time takes a few seconds). The voice" in page
    assert '_("seconds).' not in UI


def test_the_tools_page_builds_each_card_one_way_and_says_why_descriptions_are_english():
    page = UI[UI.index("function toolCard(") : UI.index("function healthPane(")]
    assert page.count('el("div", "tool-card")') == 1
    assert 'window.ALICE_LANG !== "en"' in page
    assert '(t.description || "")' in page


def test_a_skill_without_a_description_does_not_read_undefined():
    assert 'x.description ? kind + " · " + x.description : kind' in UI
