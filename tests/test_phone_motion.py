"""Each phone screen opens and closes with its own movement (docs/DESIGN.md, Motion; issue #1114).

The shared parts (atEnter, atLeave) are tested in test_design_language.py; these pin what each phone screen asked
for, and that a way out never holds up the answer it closes on."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
M = (STATIC / "m.js").read_text(encoding="utf-8")
DM = (STATIC / "dm.js").read_text(encoding="utf-8")
DM_CSS = (STATIC / "dm.css").read_text(encoding="utf-8")
ATELIER = (STATIC / "atelier.css").read_text(encoding="utf-8")


def _fn(src, name):
    start = src.index("function " + name + "(")
    return src[start:src.index("\n}\n", start)]


def test_a_sheet_answers_at_once_and_only_its_picture_lingers():
    close = _fn(M, "closeSheet")
    # the hide waits for the way out, the answer doesn't
    assert "atLeave(sh, () => { sh.hidden = true; })" in close
    assert close.index("atLeave(") < close.index("if (f) f(v);")
    # opening again while the last one is leaving keeps it on screen
    assert "atStay(sh);" in _fn(M, "openSheet")
    assert '$("#sheet").classList.add("at-scrim")' in M and '$("#sheet .sheet-card").classList.add("at-sheet")' in M


def test_back_ignores_what_is_already_on_its_way_out():
    assert 'const isShown = (n) => !n.hidden && !n.classList.contains("is-leaving");' in M
    assert not re.search(r'if \(!\$\("#(sheet|viewer)"\)\.hidden\)', M)


def test_the_live_screen_grows_in_and_fades_out():
    assert 'atEnter(v, undefined, "grow")' in _fn(M, "openViewer")
    close = _fn(M, "closeViewer")
    assert "clearInterval(viewerTimer)" in close and "atLeave(v, () => { v.hidden = true; })" in close
    assert '$("#viewer").classList.add("at-scrim")' in M


def test_a_pushed_page_slides_in_with_its_parts_and_goes_back_the_way_it_came():
    push = _fn(M, "push")
    assert 'body.classList.add("at-stagger");' in push and push.index("build(body") < push.index("atEnter(body)")
    assert "atLeave(pg, () => pg.remove())" in _fn(M, "pop")
    assert re.search(r"body\.dm \.page\.push\.is-leaving \{[^}]*animation: at-slide-out", DM_CSS)
    assert "@keyframes at-slide-out" in ATELIER


def test_tabs_fade_and_the_tasks_list_rises_only_on_a_real_opening():
    block = DM[DM.index("/* ================================================================== motion"):]
    # a whole tab view holds things fixed to the screen: fade only, no transform
    assert 'atEnter($("#v-" + S.tab), undefined, "fade")' in block
    # the 20 second redraw keeps the same key, so the list doesn't jump again
    assert 'DM.bellOpens + ":" + DM.tasksTab + ":" + (ul.childElementCount > 0)' in block
    assert "if (key === DM.bellKey) return;" in block
    assert 'if (tab === "bell" && was !== "bell") DM.bellOpens++;' in block
