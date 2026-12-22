"""#1097: the working folder could only be seen and changed in Settings > General. The message box has a folder button
beside the model, the effort and the permission mode."""

from alice.app.server import STATIC


def test_the_message_box_has_a_working_folder_button_that_opens_the_picker():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    tools = page[page.index('class="lu-tools"'):page.index('id="sendBtn"')]
    order = [tools.index(f'id="{i}"') for i in ("cwdBtn", "modelBtn", "thinkBtn", "modeBtn", "micBtn")]
    assert order == sorted(order)  # the folder comes first
    scripts = (STATIC / "app.js").read_text(encoding="utf-8") + (STATIC / "ui.js").read_text(encoding="utf-8")
    assert '$("#cwdBtn").addEventListener("click"' in scripts and "askCwd" in scripts


def test_the_folder_button_follows_the_folder_and_shows_the_whole_path_in_its_tooltip():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '$("#cwd").textContent' in js  # the folder's name, written on every status
    assert '$("#cwdBtn").title' in js  # the whole path


def test_the_folder_stays_in_settings_too():
    page = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    assert 'sxLine(_("Working folder")' in page
