"""ALICE Atelier's design language (alice/app/static/atelier.css, docs/DESIGN.md): one set of tokens and components
that the desktop and the phone both load, and that every screen draws from."""

from __future__ import annotations

import re
from pathlib import Path

from alice.app.server import STATIC, STATIC_FILES

CSS = (STATIC / "atelier.css").read_text(encoding="utf-8")
DOC = (Path(__file__).resolve().parents[1] / "docs" / "DESIGN.md").read_text(encoding="utf-8")
AGENTS = (Path(__file__).resolve().parents[1] / "AGENTS.md").read_text(encoding="utf-8")
TINTS = ("blue", "orange", "aqua", "yellow", "violet", "pink", "green", "red", "gray")


def _defined_tokens() -> set[str]:
    return set(re.findall(r"(--at-[a-z0-9-]+)\s*:", CSS))


def _components() -> set[str]:
    """The component classes atelier.css defines (modifiers are is-* classes and don't count)."""
    return set(re.findall(r"\.(at-[a-z0-9-]+)", CSS))


def test_both_pages_load_the_design_language_after_the_base_styles():
    assert STATIC_FILES.get("atelier.css") == "text/css"
    for page in ("index.html", "m.html"):
        html = (STATIC / page).read_text(encoding="utf-8")
        assert html.count('href="/static/atelier.css"') == 1, page
        # after the base stylesheet, before the screens' own stylesheets, which may build on it
        assert html.index('href="/static/alice-ui.css"') < html.index('href="/static/atelier.css"'), page
        for own in re.findall(r'href="/static/((?:duet|kasa|dm|dm-create|side|settings)\.css)"', html):
            assert html.index('href="/static/atelier.css"') < html.index(f'href="/static/{own}"'), (page, own)


def test_every_token_a_screen_uses_is_defined():
    defined = _defined_tokens()
    for f in sorted(STATIC.glob("*.css")) + sorted(STATIC.glob("*.js")):
        if f.name.endswith(".min.js"):
            continue
        used = set(re.findall(r"var\((--at-[a-z0-9-]+)", f.read_text(encoding="utf-8")))
        assert not used - defined, (f.name, sorted(used - defined))


def test_dark_mode_redefines_the_colours_that_change():
    dark = re.search(r':root\[data-mode="dark"\] \{(.*?)\n\}', CSS, re.S)
    assert dark
    for token in ("--at-ghost", "--at-ghost-sel", "--at-primary", "--at-on-primary", "--at-red", "--at-green"):
        assert token + ":" in dark.group(1), token


def test_the_tint_palette_lives_only_in_atelier():
    hexes = {name: re.search(rf"--at-tint-{name}:\s*(#[0-9a-f]{{6}})", CSS).group(1) for name in TINTS}  # type: ignore[union-attr]
    for name in TINTS:
        assert re.search(rf"\[data-tint={name}\] \{{ --k: var\(--at-tint-{name}\); \}}", CSS), name
    for f in STATIC.glob("*.css"):
        if f.name == "atelier.css":
            continue
        text = f.read_text(encoding="utf-8").lower()
        for name, value in hexes.items():
            assert value not in text, f"{f.name} repeats the {name} tint ({value}); use var(--at-tint-{name})"


def test_every_component_and_token_group_is_described():
    for cls in sorted(_components()):
        assert f".{cls}" in DOC or f"`{cls}`" in DOC, f".{cls} is not described in docs/DESIGN.md"
    for token in ("--at-text", "--at-ghost", "--at-primary", "--at-r-lg", "--at-fs-row", "--at-ease"):
        assert token in DOC, token
    assert "docs/DESIGN.md" in AGENTS and "atelier.css" in AGENTS


def test_motion_stops_for_people_who_ask_for_less():
    reduced = CSS[CSS.index("@media (prefers-reduced-motion: reduce)"):]
    for cls in (".at-in", ".at-pop", ".at-skel", ".at-switch"):
        assert cls in reduced, cls


def test_create_keeps_its_look_through_the_shared_tints():
    create = (STATIC / "dm-create.css").read_text(encoding="utf-8")
    for kind, tint in (("doc", "blue"), ("site", "orange"), ("sheet", "aqua"), ("deck", "yellow"), ("data", "violet"),
                       ("design", "pink")):
        assert f".dmc-hero[data-kind={kind}] {{ --k: var(--at-tint-{tint}); }}" in create, kind
