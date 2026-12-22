"""How Settings and what stands around it looks: small places a rewrite of the page moved out of line."""
import re

from alice.app.server import STATIC


def _text(name):
    return (STATIC / name).read_text(encoding="utf-8")


def test_settings_search_box_has_no_icon_above_it():
    # The icon was hidden by a rule for an svg right under the label; the page's icons came to stand in an <i>, the rule
    # no longer matched, and the icon got a line of its own above the box.
    label = re.search(r'<label class="sx-find">(.*?)</label>', _text("index.html"), re.S).group(1)
    assert label.startswith("<input") and "data-ic" not in label


def test_a_menu_in_settings_keeps_its_arrow():
    # The arrow is a background image of every select (app.css); "background:" in the Settings rule wiped it.
    rule = re.search(r"^\.sx-field, \.sx-select \{(.*?)\}", _text("settings.css"), re.S | re.M).group(1)
    assert "background-color:" in rule and "background:" not in rule
    assert re.search(r"^select \{[^}]*background-image: url\(", _text("app.css"), re.M)


def test_the_companion_stays_above_the_box_after_a_refresh():
    # Its place is a class (mount in buddy.js); render() writes the whole class again every 20 seconds and dropped it, so
    # the side pane cut the companion off.
    line = next(x for x in _text("buddy.js").splitlines() if "B.box.className =" in x)
    assert 'classList.contains("above")' in line


def test_the_command_window_uses_the_pages_own_names():
    ui = _text("ui.js")
    for section, name in (("projects", "Prism"), ("tasks", "Focus")):
        line = next(x for x in ui.splitlines() if "act(" in x and f'goSection("{section}")' in x)
        assert f'_("{name}")' in line


def test_the_side_pane_does_not_share_the_sheet_with_a_page():
    # The rule that shows the pane outranked the ones that hid it, so Prism (and once Memory), opened with the pane open,
    # stood below it in the same sheet.
    rule = re.search(r"^#app:is\(\.tasks-open[^{]*\.lu-side \{ display: flex; \}", _text("lumiere.css"), re.M).group(0)
    assert ":not(.create-max, .in-page)" in rule


def test_the_phones_shortcuts_page_asks_for_the_commands():
    # Only the computer's page fills S.commands: the phone said "No commands." (#1770)
    page = _text("settings-alice.js").split("SX_DRAW.keys =", 1)[1].split("\n};", 1)[0]
    assert 'api("/api/commands")' in page
