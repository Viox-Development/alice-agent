"""What opens over something else is over it (#1592). Every file used to pick its own z-index, so the model list, dialogs
and toasts opened behind Settings, a toast behind the setup, a confirm dialog behind the Memory page's note finder. The
order now lives in atelier.css (--at-z-*); scripts/ui_layers.mjs opens each of them in a real browser (UI shots job)."""

from __future__ import annotations

import re

import pytest

from alice.app.server import STATIC

SKIP = {"alice-ui.css"}  # the shell's utility classes: nothing in it is fixed to the window above the page
SHEETS = sorted(f.name for f in STATIC.glob("*.css") if f.name not in SKIP)


def _rules(name: str) -> list[tuple[str, str]]:
    css = re.sub(r"/\*.*?\*/", "", (STATIC / name).read_text(encoding="utf-8"), flags=re.S)
    return [(sel.strip(), body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


def _order() -> dict[str, int]:
    css = (STATIC / "atelier.css").read_text(encoding="utf-8")
    return {name: int(z) for name, z in re.findall(r"--at-z-([a-z]+):\s*(\d+);", css)}


def _layer(name: str, selector: str) -> int:
    for sel, body in _rules(name):
        m = re.search(r"z-index:\s*var\(--at-z-([a-z]+)\)", body)
        if m and selector in [s.strip() for s in sel.split(",")]:
            return _order()[m.group(1)]
    raise AssertionError(f"{selector} in {name} takes no layer from atelier.css")


@pytest.mark.parametrize("name", SHEETS)
def test_what_is_fixed_to_the_window_takes_its_layer_from_the_one_order(name):
    for sel, body in _rules(name):
        z = re.search(r"z-index:\s*([^;]+)", body)
        if not z:
            continue
        if re.search(r"position:\s*fixed", body):
            m = re.fullmatch(r"var\(--at-z-([a-z]+)\)", z.group(1).strip())
            assert m and m.group(1) in _order(), f"{name}: {sel} is fixed to the window with z-index {z.group(1)}"
        elif re.fullmatch(r"-?\d+", z.group(1).strip()):  # inside a page: low enough to stay under every layer
            assert int(z.group(1)) < _order()["pop"], f"{name}: {sel} has z-index {z.group(1)}"


def test_scripts_take_their_layers_from_it_too():
    for f in STATIC.glob("*.js"):
        if f.name.endswith(".min.js"):
            continue
        for z in re.findall(r"z-index:\s*([^;\"'`]+)|zIndex\s*=\s*[\"'`]?([^;\"'`]+)", f.read_text(encoding="utf-8")):
            assert "--at-z-" in "".join(z), f"{f.name} sets z-index {''.join(z)}"


def test_the_order():
    names = ["frame", "bar", "pop", "banner", "window", "setup", "viewer", "dialog", "menu", "palette", "drop", "toast", "stop"]
    order = _order()
    assert sorted(order, key=order.get) == names and len(set(order.values())) == len(names)


def test_each_surface_is_on_its_layer():
    desktop = [("app.css", ".pv-host"), ("kasa.css", ".kasa-pop"), ("settings.css", "#setLayer"), ("app.css", ".wizard"),
               ("app.css", "#overlay"), ("app.css", "#menu"), ("app.css", "#palette"), ("app.css", "#dropzone"), ("app.css", "#toast")]
    phone = [("m.css", "#tabs"), ("m.css", "#offline"), ("m.css", ".call"), ("m.css", "#viewer"), ("m.css", ".sheet"), ("m.css", ".toast")]
    for page in (desktop, phone):
        z = [_layer(*x) for x in page]
        assert z == sorted(z) and len(set(z)) == len(z), dict(zip(page, z, strict=True))
    memory = {_layer("kasa.css", s) for s in (".kasa-pop", ".kasa-menu", ".kasa-suggest", ".kasa-modal-bg")}
    assert memory == {_order()["pop"]}  # they never overlap each other: the later one is on top
    assert _layer("dm-create.css", ".dmc-viewer") == _layer("m.css", "#viewer")


def test_both_pages_have_the_order_before_the_scripts():
    for page in ("index.html", "m.html"):
        html = (STATIC / page).read_text(encoding="utf-8")
        assert 'href="/static/atelier.css"' in html


def test_a_menu_does_not_stay_where_the_old_window_size_put_it():
    ui = (STATIC / "ui.js").read_text(encoding="utf-8")
    assert 'window.addEventListener("resize", () => { applyZoom(); closeMenu(); });' in ui


def test_the_offline_line_makes_room_for_itself_on_the_phone():
    js = (STATIC / "m.js").read_text(encoding="utf-8")
    css = (STATIC / "dm.css").read_text(encoding="utf-8")
    assert js.count('$("#offline").hidden') == 0  # only showOffline opens and closes it
    assert 'classList.toggle("is-offline", on)' in js and "body.dm.is-offline #root" in css
