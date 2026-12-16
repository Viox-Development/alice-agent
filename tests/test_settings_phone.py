"""#1095: the phone's More screen (its settings) in the design language: rows in rounded groups with tinted icon
tiles, the switches tell a screen reader their new state, and the Model row is translated."""

import re

from alice.app.server import STATIC

M = (STATIC / "m.js").read_text(encoding="utf-8")
DM = (STATIC / "dm.js").read_text(encoding="utf-8")
CSS = (STATIC / "dm.css").read_text(encoding="utf-8")


def body(src: str, name: str) -> str:
    i = src.index(f"function {name}(")
    j = re.compile(r"\n(?:async )?function \w+\(").search(src, i + 10)
    return src[i : j.start() if j else len(src)]


def test_every_icon_on_more_has_a_tint():
    top = body(M, "drawMoreTop") + body(M, "appRow")
    icons = set(re.findall(r'(?:navRow|toggleRow)\("([a-z]+)"', top))
    assert icons
    tints = DM[DM.index("const DM_MORE_TINT") : DM.index("};", DM.index("const DM_MORE_TINT"))]
    assert not [i for i in icons if f"{i}:" not in tints]


def test_rows_carry_their_icon_and_more_is_shaped_after_each_draw():
    assert "r.dataset.icon = icon" in body(M, "toggleRow") and "r.dataset.icon = icon" in body(M, "navRow")
    assert "drawMoreTop = function" in DM and "dmShapeMore()" in DM
    assert "body.dm #v-more .dm-more-g" in CSS


def test_a_switch_says_its_new_state():
    assert 't.setAttribute("aria-checked", v ? "true" : "false")' in body(M, "toggleRow")


def test_the_model_row_is_translated():
    assert 'navRow("key", "Model"' not in M
    assert 'navRow("key", _("Model")' in M
