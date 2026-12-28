"""#1158: settings that were only in config.toml are on the Settings window now. Each one the server takes is drawn on
a page with the control its kind needs, and a key pressed in the window is saved under the name the shortcuts and
push-to-talk understand."""

import json
import re
import shutil
import subprocess

import pytest

from alice.app import setting_kinds
from alice.app.server import STATIC, AppState

PAGES = "\n".join(p.read_text(encoding="utf-8") for p in sorted(STATIC.glob("settings-*.js")))
KIT = (STATIC / "settings.js").read_text(encoding="utf-8")
NODE = shutil.which("node")

# the kind of control each kind of value is drawn with (alice/app/static/settings.js)
CONTROL = {setting_kinds.HOURS: "sxHours", setting_kinds.HOTKEY: "sxHotkey", setting_kinds.KEY_OR_OFF: "sxHotkey",
           setting_kinds.TEXT: "sxWords", setting_kinds.SUBSET: "sxSubset", setting_kinds.NAMES: "sxNames",
           setting_kinds.NOTE: "sxOwnWords"}


def drawn_on(section: str, key: str) -> str:
    """The page call that draws the setting, or ""."""
    m = re.search(rf'(\w+)\(\w+, "{section}", "{key}"', PAGES)
    return m.group(1) if m else ""


@pytest.mark.parametrize(("section", "key"), list(AppState.ASSISTANT_SETTINGS))
def test_every_setting_the_server_takes_is_on_a_page(section, key):
    if section == "thinking":
        # one line per job, drawn from SX_ROLES; the main model's effort is the chat's own switch
        roles = re.findall(r'\["(\w+)", _\("', PAGES[PAGES.index("const SX_ROLES = [") : PAGES.index("const sxRoleName")])
        assert key == "default" or key in roles
        assert 'sxSet("thinking", role, x, label)' in PAGES
        return
    kind = AppState.ASSISTANT_SETTINGS[(section, key)]
    call = drawn_on(section, key)
    if kind == setting_kinds.DEVICE:  # a list of what is plugged in now, not a control of its own
        assert f'sxSet("{section}", "{key}"' in PAGES
    elif isinstance(kind, str):
        assert call == CONTROL[kind], (section, key, call)
    else:
        assert call in ("sxOnOff", "sxOwn") or f'sxSet("{section}", "{key}"' in PAGES, (section, key)


def test_every_subset_offers_exactly_the_choices_the_server_takes():
    kairos = PAGES[PAGES.index("const KAIROS_SOURCES = {") :]
    kairos = kairos[: kairos.index("};")]
    assert re.findall(r"(\w+): ", kairos) == list(setting_kinds.CHOICES[("kairos", "sources")])
    images = PAGES[PAGES.index('sxSubset(v, "images", "providers"') :]
    images = images[: images.index("sxSection(")]
    assert re.findall(r'\["(\w+)", "', images) == list(setting_kinds.CHOICES[("images", "providers")])


@pytest.mark.parametrize("section", ["quick", "hud", "timeline"])
def test_what_the_core_reads_at_start_says_so(section):
    # the core reads these once; the page says a restart is needed rather than looking as if nothing happened
    i = PAGES.index(f'"{section}", "enabled"')
    near = PAGES[max(0, i - 1500) : i]
    assert "restart" in near or "restarts" in near, section


def test_the_core_page_draws_its_parts_below_the_install():
    system = PAGES[PAGES.index("SX_DRAW.system = async") : PAGES.index("SX_DRAW.usage = async")]
    assert "sxCoreParts(parts, v)" in system


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_a_key_pressed_in_the_window_is_saved_under_a_name_the_server_takes():
    start = KIT.index("const SX_KEY_CODES")
    code = KIT[start : KIT.index("const sxHotkeyText")] + """
const ev = (code, mods) => Object.assign({ code, ctrlKey: false, altKey: false, shiftKey: false, metaKey: false }, mods || {});
console.log(JSON.stringify([
  sxHotkeyOf(ev("KeyA", { ctrlKey: true, altKey: true })),
  sxHotkeyOf(ev("F13", { shiftKey: true })),
  sxHotkeyOf(ev("Digit5", { metaKey: true })),
  sxHotkeyOf(ev("PageUp", { ctrlKey: true })),
  sxHotkeyOf(ev("Semicolon", { altKey: true })),
  sxHotkeyOf(ev("ControlLeft", { ctrlKey: true })),
  sxHotkeyOf(ev("ScrollLock", { ctrlKey: true }), true),
  sxHotkeyOf(ev("Pause"), true),
]));
"""
    r = subprocess.run([str(NODE), "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    *combos, alone, ptt, pause = json.loads(r.stdout)
    assert combos == ["<ctrl>+<alt>+a", "<shift>+<f13>", "<cmd>+5", "<ctrl>+<page_up>", "<alt>+;"]
    for k in combos:
        assert setting_kinds.check(setting_kinds.HOTKEY, k) == k, k
    assert alone == ""  # a modifier on its own: the window waits for the rest
    # push-to-talk is one key held down: the modifiers are left out
    assert (ptt, pause) == ("<scroll_lock>", "<pause>")
    for k in (ptt, pause):
        assert setting_kinds.check(setting_kinds.KEY_OR_OFF, k) == k


def test_no_helper_of_the_settings_pages_is_written_twice():
    """The second one wins, in every script: each error and hint of these pages was an empty text box (#1712)."""
    names = [n for f in sorted(STATIC.glob("*settings*.js"))
             for n in re.findall(r"^(?:async )?function (\w+)", f.read_text(encoding="utf-8"), re.M)]
    assert [n for n in set(names) if names.count(n) > 1] == []
