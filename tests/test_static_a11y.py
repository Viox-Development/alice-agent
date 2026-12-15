"""Every control in the desktop app's static pages has an accessible name (#548).

A screen reader reads a button by its text, aria-label or aria-labelledby; a `title` alone is a tooltip and is
not reliably announced, and a placeholder disappears once the field has text. The pages also translate aria-label
the same way as title and placeholder, so an aria-label with a translated twin has to be listed in data-i18n-attr.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
PAGES = ["index.html", "quick.html", "m.html"]
# Hidden until a script fills their text: #stProcs with the running commands, #branchChip with the branch name.
SCRIPT_FILLED = {"stProcs", "branchChip"}
VOID = {"input", "img", "br", "hr", "meta", "link", "source", "wbr", "area", "base", "col", "embed", "track"}


class _Controls(HTMLParser):
    """Collects buttons, text fields and textareas with their attributes and the text inside them."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[dict] = []
        self._open: list[dict] = []
        self._labels: list[list[dict]] = []
        self._label_ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag == "label":
            if a.get("for"):
                self._label_ids.add(a["for"])
            self._labels.append([])
            return
        for c in self._open:
            if tag == "img" and a.get("alt"):
                c["text"] += a["alt"]
        if tag in ("button", "textarea", "input", "select"):
            c = {"tag": tag, "attrs": a, "text": "", "line": self.getpos()[0], "in_label": bool(self._labels)}
            self.found.append(c)
            if self._labels:
                self._labels[-1].append(c)
            if tag not in VOID:
                self._open.append(c)

    def handle_endtag(self, tag: str) -> None:
        if tag == "label" and self._labels:
            self._labels.pop()
        elif self._open and self._open[-1]["tag"] == tag:
            self._open.pop()

    def handle_data(self, data: str) -> None:
        for c in self._open:
            c["text"] += data
        if self._labels and data.strip():
            for c in self._labels[-1]:
                c["label_text"] = True


def _controls(page: str) -> list[dict]:
    p = _Controls()
    p.feed((STATIC / page).read_text(encoding="utf-8"))
    for c in p.found:
        c["labelled_for"] = c["attrs"].get("id", "") in p._label_ids
    return p.found


def _named(c: dict) -> bool:
    a = c["attrs"]
    if a.get("aria-label", "").strip() or a.get("aria-labelledby", "").strip():
        return True
    if c["tag"] == "input" and a.get("type") in ("file", "hidden"):
        return True                                       # opened from a named button, never focused itself
    if a.get("id") in SCRIPT_FILLED:
        return True
    if c["tag"] == "button":
        return bool(c["text"].strip())
    return bool(c.get("labelled_for") or c.get("label_text"))


@pytest.mark.parametrize("page", PAGES)
def test_every_control_has_an_accessible_name(page):
    missing = [f'{page}:{c["line"]} <{c["tag"]} id={c["attrs"].get("id", "")!r}>' for c in _controls(page) if not _named(c)]
    assert not missing, "controls without an accessible name:\n" + "\n".join(missing)


@pytest.mark.parametrize("page", PAGES)
def test_aria_label_is_translated_with_its_twin(page):
    """An aria-label copied from a translated title or placeholder is translated too, so Turkish users don't hear English."""
    bad = []
    for c in _controls(page):
        a = c["attrs"]
        names = a.get("data-i18n-attr", "").split()
        if not a.get("aria-label") or "aria-label" in names:
            continue
        if any(t in names and a.get(t) == a["aria-label"] for t in ("title", "placeholder")):
            bad.append(f'{page}:{c["line"]} {a["aria-label"]!r}')
    assert not bad, "aria-label left out of data-i18n-attr:\n" + "\n".join(bad)


@pytest.mark.parametrize("page", PAGES)
def test_a_button_with_visible_text_keeps_that_text_in_its_name(page):
    """WCAG 2.5.3: a visible word on the button must be part of its accessible name, or voice control can't find it."""
    bad = []
    for c in _controls(page):
        label, text = c["attrs"].get("aria-label", ""), re.sub(r"\s+", " ", c["text"]).strip()
        if c["tag"] == "button" and label and len(text) > 1 and text.lower() not in label.lower():
            bad.append(f'{page}:{c["line"]} text {text!r} vs aria-label {label!r}')
    assert not bad, "\n".join(bad)


def test_the_send_button_label_follows_its_title():
    """The send button turns into Stop while ALICE works; its spoken name has to change with the tooltip."""
    src = (STATIC / "app.js").read_text(encoding="utf-8")
    assert re.search(r'\$\("#sendBtn"\)\.title = .*\n\s*\$\("#sendBtn"\)\.setAttribute\("aria-label", \$\("#sendBtn"\)\.title\);', src)


def test_the_project_back_button_is_translated():
    """The back button used to say "Projeler" in every language."""
    src = (STATIC / "projects.js").read_text(encoding="utf-8")
    assert "<span>Projeler</span>" not in src
    assert 'back.appendChild(el("span", "", _("Projects")));' in src


# The agent form puts these fields inside a <label> with visible text (field() in agentForm), which names them.
LABELLED_BY_FIELD = ("const input = (v, ph) =>", "prompt.placeholder = ")


@pytest.mark.parametrize("script", ["ui.js", "wizard.js"])
def test_script_built_fields_have_a_name_beyond_the_placeholder(script):
    """Settings and setup build their fields in script; a placeholder alone is gone once the field has text, so each
    one also gets an aria-label (or sits in a labelled field)."""
    lines = (STATIC / script).read_text(encoding="utf-8").split("\n")
    bad = []
    for i, line in enumerate(lines):
        for m in re.finditer(r"([\w.]+)\.placeholder\s*=", line):
            var = m.group(1)
            if any(marker in line for marker in LABELLED_BY_FIELD):
                continue
            if not any(f'{var}.setAttribute("aria-label"' in x for x in lines[i:i + 3]):
                bad.append(f"{script}:{i + 1} {line.strip()[:100]}")
    assert not bad, "fields named only by their placeholder:\n" + "\n".join(bad)


def test_switches_carry_their_title_as_their_name():
    """switchEl is the on/off toggle on every settings page; its title used to be its only name."""
    src = (STATIC / "ui.js").read_text(encoding="utf-8")
    body = src[src.index("function switchEl("):src.index("function iconAct(")]
    assert 'b.setAttribute("aria-label", b.title);' in body


class _Tablists(HTMLParser):
    """Collects the buttons directly inside each role="tablist" element."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lists: list[list[dict]] = []
        self._depth: list[int] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = {k: (v or "") for k, v in attrs}
        if self._depth:
            self._depth[-1] += 1
            if tag == "button" and self._depth[-1] == 1:
                self.lists[-1].append({**a, "line": self.getpos()[0]})
        if a.get("role") == "tablist":
            self.lists.append([])
            self._depth.append(0)

    def handle_endtag(self, tag: str) -> None:
        if self._depth:
            if self._depth[-1] == 0:
                self._depth.pop()
            else:
                self._depth[-1] -= 1


@pytest.mark.parametrize("page", PAGES)
def test_a_tablist_holds_tabs(page):
    """A role="tablist" whose buttons are not role="tab" is read as an empty list (axe aria-required-children)."""
    p = _Tablists()
    p.feed((STATIC / page).read_text(encoding="utf-8"))
    bad = [f'{page}:{b["line"]} {b.get("data-tab", "")!r}' for tabs in p.lists for b in tabs
           if b.get("role") != "tab" or b.get("aria-selected") not in ("true", "false")]
    assert all(p.lists), f"{page}: a tablist with no buttons"
    assert not bad, "buttons in a tablist without role=tab and aria-selected:\n" + "\n".join(bad)


def test_the_side_panel_marks_its_open_tab():
    """renderPanel moves aria-selected with the highlighted tab, so a screen reader names the open one."""
    src = (STATIC / "ui.js").read_text(encoding="utf-8")
    body = src[src.index("function renderPanel("):]
    body = body[:body.index("\n}\n")]
    loop = body[body.index('$$("#panel .tab")'):body.index("app.classList.toggle")]
    assert 'classList.toggle("on", on)' in loop and 'setAttribute("aria-selected", String(on))' in loop


SCRIPTS = sorted(p.name for p in STATIC.glob("*.js") if ".min." not in p.name)
_BUTTON = re.compile(r'(?:const|let|var)?\s*([\w.]+)\s*=\s*(?:el\("button"(?:\s*,\s*"[^"]*")?\s*\)|btn\("[^"]*",\s*null\b)')
# One icon call and nothing else: svg(IC.x), svg("x", "cls"), kic("undo").
_ICON_ONLY = re.compile(r"^\s*(?:svg|kic|ic)\([^()]*(?:\([^()]*\)[^()]*)*\)\s*$")


def _icon_only_buttons(script: str) -> list[str]:
    """Buttons built in script whose only content is an icon, and that get no aria-label in the lines after.

    m.js's btn(cls, null, onClick, icon) is the same thing: an icon and no text."""
    lines = (STATIC / script).read_text(encoding="utf-8").split("\n")
    bad = []
    for i, line in enumerate(lines):
        m = _BUTTON.search(line)
        if not m:
            continue
        var, after = m.group(1), "\n".join(lines[i:i + 10])
        content = re.findall(rf"\b{re.escape(var)}\.(?:append|appendChild)\(([^;]*)\);", after)
        icon_only = "btn(" in m.group(0) and not content or content and all(_ICON_ONLY.match(c) for c in content)
        if icon_only and f'{var}.setAttribute("aria-label"' not in after:
            bad.append(f"{script}:{i + 1} {line.strip()[:100]}")
    return bad


@pytest.mark.parametrize("script", SCRIPTS)
def test_icon_only_buttons_built_in_script_have_a_name(script):
    """An icon button without text is read as just "button"; the phone's remove-image, play/pause and team send
    buttons were (#548)."""
    bad = _icon_only_buttons(script)
    assert not bad, "icon-only buttons without an aria-label:\n" + "\n".join(bad)


@pytest.mark.parametrize(("script", "marker"), [
    ("app.js", "function editInline("),       # the message being edited in place
    ("kasa.js", "function kasaRenameInline("),  # renaming a note in the vault list
    ("projects.js", 'sel.dataset.k = "logto"'),  # who a team message goes to
])
def test_script_built_fields_outside_a_label_have_a_name(script, marker):
    src = (STATIC / script).read_text(encoding="utf-8")
    body = src[src.index(marker):][:600]
    assert '.setAttribute("aria-label"' in body, f"{script}: the field after {marker!r} has no aria-label"
