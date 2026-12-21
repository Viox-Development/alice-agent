"""The Settings window's new order (#1154, items of #1158): every setting on the one page it belongs to.

ALICE: General, Models, Voice, Permissions and safety, KAIROS, Tools, Shortcuts. Automations: Rules and tasks,
Notifications. Connections: Services, Model keys and accounts, Phone and devices. System: Health, Core, Usage, Activity.
Notes are on the Memory page and Setup is gone, each of its parts on the page it belongs to."""

import re

from alice.app.server import STATIC

KIT = (STATIC / "settings.js").read_text(encoding="utf-8")
ALICE = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
AUTO = (STATIC / "settings-auto.js").read_text(encoding="utf-8")
CONNECT = (STATIC / "settings-connect.js").read_text(encoding="utf-8")
SYSTEM = (STATIC / "settings-system.js").read_text(encoding="utf-8")
UI = (STATIC / "ui.js").read_text(encoding="utf-8")
KASA = (STATIC / "kasa.js").read_text(encoding="utf-8")
PHONE = (STATIC / "dm-more.js").read_text(encoding="utf-8")
ALL = ALICE + AUTO + CONNECT + SYSTEM


def page(tab: str) -> str:
    for src in (ALICE, AUTO, CONNECT, SYSTEM):
        if f"SX_DRAW.{tab} = async" in src:
            i = src.index(f"SX_DRAW.{tab} = async")
            j = re.compile(r"\n(?:SX_DRAW\.\w+ = async|/\* =+)").search(src, i + 10)
            return src[i : j.start() if j else len(src)]
    raise AssertionError(f"no page {tab}")


def groups() -> list[tuple[str, list[tuple[str, str]]]]:
    block = KIT[KIT.index("const SX_PAGES = [") : KIT.index("];", KIT.index("const SX_PAGES = ["))]
    out = []
    for g in re.finditer(r'\[_\("([^"]+)"\), \[(.*?)\]\]', block, re.S):
        out.append((g.group(1), re.findall(r'\["([a-z]+)", _\("([^"]+)"\)', g.group(2))))
    return out


def test_the_window_lists_the_new_order():
    assert groups() == [
        ("ALICE", [("general", "General"), ("models", "Models"), ("voice", "Voice"), ("permissions", "Permissions and safety"),
                   ("computer", "Computer control"), ("kairos", "KAIROS"), ("tools", "Tools"), ("keys", "Shortcuts")]),
        ("Automations", [("auto", "Rules and tasks"), ("notify", "Notifications")]),
        ("Connections", [("connect", "Services"), ("apikeys", "Model keys and accounts"), ("account", "Phone and devices")]),
        ("System", [("health", "Health"), ("system", "Core"), ("usage", "Usage"), ("activity", "Activity")]),
    ]
    for gone in ("assistant", "notes", "logs", "setup"):
        assert f"SX_DRAW.{gone} = async" not in ALL, gone


def test_an_old_page_name_still_opens_where_its_things_went():
    alias = KIT[KIT.index("const SX_MOVED = {") : KIT.index("};", KIT.index("const SX_MOVED = {"))]
    for old, new in (("assistant", "permissions"), ("logs", "activity"), ("setup", "system")):
        assert f"{old}: \"{new}\"" in alias, old
    show = KIT[KIT.index("async function showSettings(") :]
    assert 'tab === "notes"' in show and "showKasaNotes()" in show


def test_the_main_window_sections_follow_the_same_order():
    sections = UI[UI.index("const SECTIONS = {") : UI.index("};", UI.index("const SECTIONS = {"))]
    assert '["auto", "notify"]' in sections
    assert '["health", "system", "usage", "activity"]' in sections
    assert '["connect", "apikeys", "account"]' in sections
    assert '["general", "models", "voice", "permissions", "kairos", "tools", "keys"]' in sections
    assert 'showSettings("setup")' not in UI


def test_permissions_and_safety_are_on_one_page():  # item 9, 17
    perm = page("permissions")
    for what in ("setMode(", '"agent", "sandbox"', '"agent", "taint_guard"', "rule_delete", '"agent", "max_steps"'):
        assert what in perm, what
    assert "setMode(" not in page("general")


def test_the_assistant_page_is_split_where_each_part_belongs():  # item 17
    assert '"buddy", "enabled"' in page("general")
    assert '"agent", "search_grounding"' in page("tools")
    assert '"gmail", "notify"' in page("notify")
    assert "kairosBlock(page)" in page("kairos")
    assert '"greeting", "enabled"' in page("voice")


def test_models_are_tried_on_the_models_page_only():  # item 11
    assert '"doctor_run"' in ALL and '"doctor_run"' not in page("health")
    assert "sxDoctor(page)" in page("models")


def test_everything_about_the_voice_is_on_the_voice_page():  # items 13, 14
    voice = page("voice")
    assert "sxMicTest()" in voice and 'action: "voice"' in voice
    assert 'sxSection(page, _("Voiceprint")' in voice
    assert "voiceprint" in voice[voice.index("sxPage(") : voice.index(")", voice.index("sxPage(") + 200)].lower()
    core = page("system")
    assert "sxMicTest" not in core and '"voice", { on }' not in core and 'action: "voice"' not in core


def test_tools_holds_hooks_plugins_and_skills():  # items 20, 26
    tools = page("tools")
    assert "hook_add" in tools and "plugin_new" in tools and "d.skills" in tools
    assert "hook_add" not in page("auto")


def test_the_morning_summary_and_weekly_report_are_scheduled_tasks():  # item 28
    auto = page("auto")
    assert '"brief"' in auto and '"report"' in auto and "sxSchedule(" in auto
    # the two are drawn as their own lines, not a second time in the plain list
    assert "SX_REPORT_IDS" in auto


def test_notes_live_on_the_memory_page_and_activity_holds_the_logs():  # item 29
    assert "function showKasaNotes(" in KASA and "/api/notes/action" in KASA
    act = page("activity")
    assert "d.sent" in act and "d.feedback" in act and "sxDisclose(_(\"Advanced: the test set\")" in act


def test_google_is_one_section_on_services():  # item 30
    svc = page("connect")
    assert 'sxSection(page, "Google"' in svc and "google_client" in svc and "gmail_connect" in svc
    assert "google_" not in page("apikeys")


def test_a_service_key_is_entered_on_the_services_line():  # items 31, 32, 33
    svc = page("connect")
    assert "sxKey(" in svc and '"GITHUB_TOKEN"' in CONNECT
    assert 'showSettings("apikeys")' not in svc
    assert '_("Elsewhere")' not in ALL


def test_model_keys_and_both_kinds_of_accounts_are_on_one_page():  # item 35
    keys = page("apikeys")
    assert "isModel" in keys and "sxAccounts(page)" in keys
    acc = CONNECT[CONNECT.index("function sxAccounts(") :]
    assert "cliproxySection(" in acc and "chatgptSection(" in acc
    chat = CONNECT[CONNECT.index("function chatgptSection(") :]
    assert 'act("chatgpt_logout"' in chat and "confirmDialog(" in chat[: chat.index('act("chatgpt_logout"') + 200]


def test_the_phone_and_the_account_are_one_page():  # item 36
    acct = page("account")
    assert "phone_enable" in acct and "sxPhoneBridge(" in acct
    assert "Wi-Fi" in acct


def test_the_core_mode_has_a_name_of_its_own():  # item 37
    core = page("system")
    assert '_("Mode")' not in core and '_("Focus")' in core


def test_setup_is_gone_and_its_parts_have_pages():  # item 39
    core = page("system")
    assert "openFeatures()" in core and '"shortcut"' in core
    assert "dcs_install" in page("tools")


def test_the_phone_notes_no_longer_show_a_task_as_text():  # item 44
    notes = PHONE[PHONE.index("function openNotes(") : PHONE.index("function openHealth(")]
    assert "d.brief" not in notes
