"""The Settings window's kit and the server answers behind it, after the structural audit (#1144-#1153).

A choice that failed comes back; the server says why it refused; the search looks through every page; the Shortcuts
page lists the keys that really work; the phone's Do not disturb gives back the mode that was there before."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.app import system
from alice.app.server import AppState
from alice.config import Config, default_config_dict
from alice.core import service

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "alice" / "app" / "static"


def src(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


# ------------------------------------------------------------------ #1145: a refusal comes with its reason


@pytest.fixture
def state():
    return SimpleNamespace(ASSISTANT_SETTINGS=AppState.ASSISTANT_SETTINGS, ASSISTANT_RANGES=AppState.ASSISTANT_RANGES)


def why(state, section, key, value):
    return AppState.assistant_refusal(state, section, key, value)  # type: ignore[arg-type]


def test_an_unknown_setting_is_named(state):
    assert why(state, "agent", "nope", 1) == "unknown setting: agent.nope"


def test_a_switch_says_it_is_on_or_off(state):
    assert why(state, "buddy", "enabled", "maybe") == "this setting is on or off"


def test_a_number_gives_its_range(state):
    assert why(state, "agent", "max_steps", -5).startswith("a whole number from ")


def test_a_choice_lists_its_choices(state):
    assert why(state, "agent", "sandbox", "sometimes") == "one of: off, auto, on"


def test_the_server_sends_the_reason_and_the_window_shows_it():
    server = (ROOT / "alice" / "app" / "server.py").read_text(encoding="utf-8")
    assert "state.assistant_refusal(" in server
    assert '_("one of: {choices}", choices="auto, notify, off")' in server
    assert "(r && r.error) || _(\"could not save\")" in src("settings-alice.js")
    auto = (ROOT / "alice" / "app" / "automations.py").read_text(encoding="utf-8")
    assert auto.count('_("no such rule")') == 3 and '_("no such task")' in auto


# ------------------------------------------------------------------ #1144: a choice that failed comes back


def test_options_revert_when_the_save_fails_and_lazy_ones_move_focus_only():
    kit = src("settings.js")
    body = kit[kit.index("function sxOptions("):kit.index("// Many choices")]
    assert "await onPick(" in body and "r === false" in body and "cur = prev" in body
    assert "o.lazy" in body and "focusOn(j, true)" in body
    alice = src("settings-alice.js")
    assert '_("Language"), { lazy: true }' in alice and "if (!r) return false;" in alice
    assert '_("Focus"), { lazy: true }' in src("settings-system.js")
    assert "return !!(r && r.ok);" in src("settings-connect.js")


# ------------------------------------------------------------------ #1146: the search looks through every page


def test_search_reads_every_page_and_opens_a_result_at_its_line():
    kit = src("settings.js")
    assert "async function sxBuildIndex()" in kit and "for (const [tab, label] of SETTINGS_TABS)" in kit
    assert "if (!SX_DRAW[tab]) continue;" in kit  # every page, Cloud and phone too (#1154)
    acct = src("settings-connect.js")
    acct = acct[acct.index("SX_DRAW.account = async") :]
    # but the account asks its server nothing while the index is built: only its heading is found
    assert acct.index("if (SX.indexing)") < acct.index("await sxAccountIn(page)")
    assert "async function sxOpenAt(tab, title)" in kit and 'classList.add("is-found")' in kit
    assert "pagesFound.has(b.dataset.tab)" in kit  # a page whose lines match stays in the list
    assert ".sx-found-i" in src("settings.css")


# ------------------------------------------------------------------ #1148: Shortcuts lists the keys that work


def test_every_listed_shortcut_has_a_handler():
    alice = src("settings-alice.js")
    block = alice[alice.index("const SHORTCUTS = ["):alice.index("];", alice.index("const SHORTCUTS = ["))]
    keys = re.findall(r'\["([^"]+)", _\(', block)
    handlers = src("ui.js") + src("lumiere.js") + src("procs.js")
    for k in keys:
        m = re.fullmatch(r"Ctrl\+(Shift\+)?(.)", k)
        if not m:
            continue
        if k == "Ctrl+V":  # pasting is the browser's own key; the app listens for the paste
            assert 'addEventListener("paste"' in handlers
            continue
        letter = m.group(2).lower()
        pat = rf'e\.key(\.toLowerCase\(\))? === "{re.escape(letter)}"|k === "{re.escape(letter)}"'
        assert re.search(pat, handlers), f"{k} is listed but nothing handles it"
    assert "Command palette" not in block  # Ctrl+K opens the Go to window now
    assert "Ctrl+Shift+B" in keys and "1 / 2 / 3 / 4" in keys


# ------------------------------------------------------------------ #1152, #1153: Models and Updates


def test_models_shows_the_order_once():
    alice = src("settings-alice.js")
    assert '"{role} order"' not in alice
    assert alice.count('sxSection(page, _("Order")') == 1


def test_the_updates_line_describes_the_chosen_mode():
    alice = src("settings-alice.js")
    assert "function updateHelp(mode)" in alice
    for mode in ("auto:", "notify:", "off:"):
        assert mode in alice[alice.index("function updateHelp"):]


# ------------------------------------------------------------------ #1149, #1150: the phone


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    return tmp_path


def forced() -> str:
    p = service.force_path()
    return p.read_text(encoding="utf-8") if p.exists() else ""


def test_do_not_disturb_off_gives_back_the_mode_picked_by_hand(home):
    panel = system.SystemPanel(Config(default_config_dict()))
    service.force_mode("dev")
    assert panel.action("quiet", {"on": True}) == {"ok": True, "mode": "quiet"}
    assert forced() == "quiet"
    assert panel.action("quiet", {"on": True})["mode"] == "quiet"  # twice on keeps the first mode
    assert panel.action("quiet", {"on": False}) == {"ok": True, "mode": "dev"}
    assert forced() == "dev"


def test_do_not_disturb_off_after_automatic_is_automatic_again(home):
    panel = system.SystemPanel(Config(default_config_dict()))
    panel.action("quiet", {"on": True})
    assert panel.action("quiet", {"on": False}) == {"ok": True, "mode": "auto"}
    assert forced() == ""


def test_phone_counts_rules_and_tasks_the_same_way():
    more = src("dm-more.js")
    assert '{ action: "quiet", on }' in more
    assert "(au.tasks || []).filter((x) => x.enabled !== false).length" in more


# ------------------------------------------------------------------ the account's windows and the page after a sign-in


def test_a_disabled_button_an_empty_box_and_two_fields_can_be_told_apart():
    assert ".dialog .btn:disabled" in src("lumiere.css")
    css = src("settings.css")
    assert ".acct-tick input:not(:checked) { border-color: var(--at-text-2)" in css and ".acct-letin > .sx-field + .sx-field" in css


def test_the_page_after_a_sign_in_uses_the_fonts_this_app_serves():
    import re

    from alice.app import server

    fonts = re.findall(r'url\("/static/([^"]+)"\)', src("linked.css"))
    assert "Geist.woff2" in fonts and any(f.startswith("SourceSerif4") for f in fonts)
    for name in fonts:
        assert (Path(server.__file__).parent / "static" / name).is_file()
        assert f'"{name}": "font/woff2"' in (Path(server.__file__).parent / "server.py").read_text(encoding="utf-8")


def test_the_sign_in_pages_small_links_are_large_enough_for_a_finger():
    css = src("account-page.css")
    assert "min-height: 44px" in css[css.index(".ap-foot a") :].split("}")[0]
    assert "min-height: 44px" in css[css.index(".ap-link {") :].split("}")[0]
