"""#1097: the working folder could only be seen and changed in Settings > General; the main screen's folder chip
(#cwdBtn) is hidden by duet.css. The composer now has a folder button beside Model / Thinking / Permissions."""

from alice.app.server import STATIC


def _composer_block() -> str:
    js = (STATIC / "duet.js").read_text(encoding="utf-8")
    i = js.index("/* ================================================================== composer: model, thinking, permissions */")
    return js[i:js.index("/* ==================================================================", i + 10)]


def test_the_composer_has_a_working_folder_button_that_opens_the_picker():
    block = _composer_block()
    assert 'dPill("pillFolder", IC.folder, _("Working folder"), () => askCwd())' in block
    # it is the first of the composer's buttons
    assert block.index("pillFolder") < block.index("pillModel")


def test_the_folder_button_follows_the_folder_and_shows_the_whole_path_in_its_tooltip():
    block = _composer_block()
    assert '$("#cwd").textContent' in block  # the folder's name, as app.js writes it on every status
    assert "S.status.cwd" in block  # the whole path in the tooltip
    assert '["#cwd", "#modelBtn", "#thinkLabel", "#modeLabel"]' in block  # redrawn when the folder changes


def test_the_folder_stays_in_settings_too():
    page = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    assert 'sxLine(_("Working folder")' in page
