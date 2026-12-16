"""The sixteen Settings pages, written from scratch with settings.js's kit. These are the promises the old pages kept
that the new ones keep too: whole sentences, English tool descriptions, the Mac's command key, the Core page leaving a
focused control alone, each kind of thing on one page."""

import re

from alice.app.server import STATIC

ALICE = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
AUTO = (STATIC / "settings-auto.js").read_text(encoding="utf-8")
CONNECT = (STATIC / "settings-connect.js").read_text(encoding="utf-8")
SYSTEM = (STATIC / "settings-system.js").read_text(encoding="utf-8")
ALL = ALICE + AUTO + CONNECT + SYSTEM


def page(src: str, tab: str) -> str:
    i = src.index(f"SX_DRAW.{tab} = async")
    j = re.compile(r"\n(?:SX_DRAW\.\w+ = async|/\* =+)").search(src, i + 10)
    return src[i : j.start() if j else len(src)]


def test_the_core_page_waits_while_a_control_has_the_focus():
    assert "body.contains(document.activeElement)" in page(SYSTEM, "system")


def test_a_page_asks_for_its_data_in_parallel():
    assert "Promise.all([" in page(ALICE, "models") and "Promise.all([" in page(CONNECT, "connect")


def test_shortcuts_show_the_command_key_on_a_mac():
    assert 'k.replace(/\\bCtrl\\b/g, "⌘")' in ALICE
    assert "sxKeys(macKeys(k))" in page(ALICE, "keys")


def test_deleting_the_voiceprint_is_not_labelled_close():
    assert 'b(_("Close"), "remove"' not in ALICE
    assert 'b(_("Delete my voiceprint"), "remove", "d")' in ALICE


def test_the_voice_page_says_its_sentence_whole():
    assert "the first time takes a few seconds). The voice" in page(ALICE, "voice")
    assert '_("seconds).' not in ALL


def test_no_turkish_heading_is_left_in_the_english_interface():
    assert "Hook'lar" not in ALL
    assert '_("Hooks ({n})", { n: (d.hooks || []).length })' in page(AUTO, "auto")
    for name, src in (("alice", ALICE), ("auto", AUTO), ("connect", CONNECT), ("system", SYSTEM)):
        code = re.sub(r"//.*|/\*[\s\S]*?\*/", "", src)
        assert not re.search(r"[çğışöüÇĞİŞÖÜ]|saatlik|Eklentiler", code.replace("Türkçe", "")), name


def test_notes_and_rules_build_their_sentences_whole():
    assert '+ _(" removed")' not in ALL and '_("The definitions are in ")' not in ALL


def test_gmail_accounts_are_with_the_other_connections():
    assert "gmail_connect" not in page(ALICE, "assistant") and "Gmail accounts" not in page(ALICE, "assistant")
    assert 'action: "gmail_connect"' in page(CONNECT, "connect")


def test_feeds_and_the_sent_list_each_live_on_one_page():
    connect = page(CONNECT, "connect")
    assert "d.actions" not in connect and "for (const f of d.feeds" not in connect
    assert 'showSettings("auto")' in connect and 'showSettings("logs")' in connect


def test_the_tools_page_says_why_descriptions_are_english():
    tools = page(ALICE, "tools")
    assert 'window.ALICE_LANG !== "en"' in tools and '(t.description || "")' in tools
    assert tools.count("sxItem(name, t.description") == 1


def test_a_skill_without_a_description_does_not_read_undefined():
    assert 'x.description ? kind + " · " + x.description : kind' in ALICE


def test_the_chatgpt_sign_in_is_on_keys_not_on_setup():
    setup = page(SYSTEM, "setup")
    assert "chatgpt" not in setup.lower()
    keys = page(CONNECT, "apikeys")
    assert "cliproxySection(page)" in keys and "chatgptSection(page)" in keys
    sec = CONNECT[CONNECT.index("function chatgptSection(") :]
    assert 'act("chatgpt_login")' in sec and 'cg.state === "running"' in sec and 'cg.models_state === "loading"' in sec


def test_the_wizard_still_finds_the_subscription_accounts():
    wizard = (STATIC / "wizard.js").read_text(encoding="utf-8")
    assert 'typeof cliproxySection === "function"' in wizard
    assert re.search(r"^function cliproxySection\(pane\) \{", CONNECT, re.M)


def test_retired_models_get_a_fix_and_not_a_dead_choice():
    models = page(ALICE, "models")
    assert "sx-fix" in models and '_("Back to automatic")' in models
    assert "!x.retired" in ALICE[ALICE.index("function sxModelChoices(") : ALICE.index("function sxModelMenu(")]


def test_a_tool_description_is_never_cut_inside_a_word():
    from alice.app.server import short_description

    long = (
        "Lists the files and subfolders of a folder with their sizes and types (does not go into subfolders). "
        "Pass names like 'Downloads', 'Desktop', 'Documents' and the right folder is found even when it was moved elsewhere, renamed, or lives on another drive."
    )
    assert (
        short_description(long)
        == "Lists the files and subfolders of a folder with their sizes and types (does not go into subfolders)."
    )
    words = short_description("word " * 80)
    assert words.endswith("word…") and len(words) <= 221
    assert short_description("Short one.\nSecond line") == "Short one."
