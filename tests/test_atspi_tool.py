"""AT-SPI elements (alice/tools/atspi.py): loading, the scan's limits and failures, and every wrapper method."""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from alice.tools import atspi

STATES = SimpleNamespace(ACTIVE="active", SHOWING="showing", SENSITIVE="sensitive", ENABLED="enabled")


class Boom(Exception):
    pass


def boom(*a, **k):
    raise Boom("the app went away")


class Node:
    """A fake Atspi.Accessible. Interfaces are plain attributes so a test can swap one for None or a raiser."""

    def __init__(self, role="push button", name="Go", children=(), states=("showing", "sensitive"),
                 rect=(0, 0, 40, 20), actions=(), text=None):
        self.role, self.name, self.children, self.states = role, name, list(children), set(states)
        self.rect, self.actions, self.text = rect, list(actions), text
        self.log: list[Any] = []
        self.parent: Any = None
        for c in self.children:
            c.parent = self

    def get_child_count(self):
        return len(self.children)

    def get_child_at_index(self, i):
        return self.children[i]

    def get_role_name(self):
        return self.role

    def get_name(self):
        return self.name

    def get_state_set(self):
        return SimpleNamespace(contains=lambda s: s in self.states)

    def get_component_iface(self):
        if self.rect is None:
            return None
        node = self

        class Comp:
            def get_extents(self, coord):
                x, y, w, h = node.rect
                return SimpleNamespace(x=x, y=y, width=w, height=h)

            def grab_focus(self):
                node.log.append("focus")
                return node.focusable

        return Comp()

    focusable = True

    def get_action_iface(self):
        if not self.actions:
            return None
        node = self

        class Act:
            def get_n_actions(self):
                return len(node.actions)

            def get_action_name(self, i):
                return node.actions[i]

            def do_action(self, i):
                node.log.append(node.actions[i])
                return node.action_result

        return Act()

    action_result = True

    def get_text_iface(self):
        return None if self.text is None else SimpleNamespace(get_text=lambda a, b: self.text)

    def get_editable_text_iface(self):
        if self.text is None:
            return None

        def set_text_contents(t):
            self.text = t
            return self.writable

        return SimpleNamespace(set_text_contents=set_text_contents)

    writable = True

    def get_parent(self):
        return self.parent

    def get_index_in_parent(self):
        return self.parent.children.index(self)


def fake(windows):
    desk = Node("desktop", "", children=[Node("application", "app", children=windows)])
    return SimpleNamespace(StateType=STATES, CoordType=SimpleNamespace(SCREEN="screen"), get_desktop=lambda i: desk)


def active(*children, name="Editor"):
    return Node("frame", name, children=children, states=("active", "showing"))


@pytest.fixture
def clicks(monkeypatch):
    done: list[tuple] = []
    monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace(
        click=lambda x, y, clicks=1, button="left": done.append((x, y, clicks, button))))
    return done


def element(node, rect=(0, 0, 40, 20)):
    return atspi.AtspiElement(fake([]), node, rect)


# ---------------------------------------------------------------- load


def test_load_returns_the_atspi_module(monkeypatch):
    versions: list[tuple] = []
    gi = ModuleType("gi")
    gi.require_version = lambda name, v: versions.append((name, v))  # type: ignore[attr-defined]
    repo = ModuleType("gi.repository")
    repo.Atspi = "the-module"  # type: ignore[attr-defined]
    gi.repository = repo  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repo)
    assert atspi.load() == "the-module"
    assert versions == [("Atspi", "2.0")]


def test_load_without_the_typelib_says_what_to_install(monkeypatch):
    gi = ModuleType("gi")

    def require_version(name, v):
        raise ValueError("Namespace Atspi not available")

    gi.require_version = require_version  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gi", gi)
    with pytest.raises(RuntimeError, match=r"python3-gi gir1.2-atspi-2.0.*Namespace Atspi not available") as e:
        atspi.load()
    assert e.value.__cause__ is None


# ---------------------------------------------------------------- helpers


def test_children_skip_none_and_survive_errors():
    n = Node(children=[Node(name="a")])
    n.children.append(None)
    assert [c.name for c in atspi._children(n)] == ["a"]
    n.get_child_count = boom  # type: ignore[method-assign]
    assert atspi._children(n) == []


def test_has_state_is_false_on_errors():
    n = Node(states=("showing",))
    assert atspi._has_state(fake([]), n, "SHOWING") is True
    assert atspi._has_state(fake([]), n, "NO_SUCH_STATE") is False
    n.get_state_set = boom  # type: ignore[method-assign]
    assert atspi._has_state(fake([]), n, "SHOWING") is False


def test_extents_and_text_value_failures():
    at = fake([])
    assert atspi._extents(at, Node(rect=(5, 6, 10, 20))) == (5, 6, 15, 26)
    assert atspi._extents(at, Node(rect=None)) is None
    raiser = Node()
    raiser.get_component_iface = boom  # type: ignore[method-assign]
    assert atspi._extents(at, raiser) is None
    assert atspi._text_value(Node(text="hi")) == "hi"
    assert atspi._text_value(Node(text="")) == ""
    assert atspi._text_value(Node()) == ""
    raiser.get_text_iface = boom  # type: ignore[method-assign]
    assert atspi._text_value(raiser) == ""


def test_find_window_by_title_and_errors():
    win = Node("frame", "Notes - Editor", states=("showing",))
    at = fake([Node("frame", None, states=("showing",)), win])
    assert atspi.find_window(at, "  EDITOR ") is win
    with pytest.raises(RuntimeError, match="no window titled 'Mail' found"):
        atspi.find_window(at, "Mail")
    with pytest.raises(RuntimeError, match="no foreground window found"):
        atspi.find_window(at)


def test_find_window_ignores_a_blank_title():
    win = active()
    assert atspi.find_window(fake([Node("frame", "Back", states=("showing",)), win]), "   ") is win


# ---------------------------------------------------------------- collect


def test_collect_skips_elements_that_fail_and_keeps_the_rest():
    broken = Node(name="Broken")
    broken.get_role_name = boom  # type: ignore[method-assign]
    title, items, wrappers = atspi.collect(atspi=fake([active(broken, Node(name="Fine"))]))
    assert title == "Editor"
    assert [i["name"] for i in items] == ["Fine"]
    assert isinstance(wrappers[1], atspi.AtspiElement)


def test_collect_skips_hidden_tiny_and_unplaced_elements():
    _, items, _ = atspi.collect(atspi=fake([active(
        Node(name="hidden", states=("sensitive",)), Node(name="thin", rect=(0, 0, 1, 30)),
        Node(name="flat", rect=(0, 0, 30, 1)), Node(name="nowhere", rect=None), Node("label", "text"),
        Node(name="shown"))]))
    assert [i["name"] for i in items] == ["shown"]


def test_collect_keeps_unnamed_fields_and_documents():
    field = Node("entry", "", text="")
    doc = Node("document web", "")
    nameless_button = Node("push button", "")
    _, items, _ = atspi.collect(atspi=fake([active(field, doc, nameless_button)]))
    assert [(i["role"], i["name"], i["value"]) for i in items] == [("Edit", "", ""), ("Document", "", "")]


def test_collect_cuts_names_and_values():
    _, items, _ = atspi.collect(atspi=fake([active(Node("entry", "n" * 200, text="v" * 200))]))
    assert items[0]["name"] == "n" * 80 and items[0]["value"] == "v" * 80
    assert items[0]["auto_id"] == "" and items[0]["enabled"] is True


def test_collect_enabled_through_the_enabled_state():
    _, items, _ = atspi.collect(atspi=fake([active(Node(states=("showing", "enabled")))]))
    assert items[0]["enabled"] is True


def test_collect_stops_at_the_limit():
    _, items, _ = atspi.collect(limit=3, atspi=fake([active(*[Node(name=f"b{i}") for i in range(10)])]))
    assert [i["name"] for i in items] == ["b0", "b1", "b2"]


def test_collect_stops_at_the_budget(monkeypatch):
    clock = iter([0.0, 0.0, 0.0, 99.0, 99.0])
    monkeypatch.setattr(atspi.time, "monotonic", lambda: next(clock))
    _, items, _ = atspi.collect(budget=1.0, atspi=fake([active(*[Node(name=f"b{i}") for i in range(5)])]))
    assert [i["name"] for i in items] == ["b0", "b1"]


def test_collect_is_breadth_first_and_bounded_in_depth():
    deep = Node(name="d15")
    for depth in range(14, 0, -1):
        deep = Node("panel", "", children=[deep] + ([Node(name=f"d{depth}")] if depth == 1 else []))
    _, items, _ = atspi.collect(atspi=fake([active(deep, Node(name="top"))]))
    # depth 1 holds the outer panel and "top"; "d1" sits at depth 2; the button 15 levels down is never reached.
    assert [i["name"] for i in items] == ["top", "d1"]


def test_collect_with_an_unnamed_window():
    title, _, _ = atspi.collect(atspi=fake([active(name="")]))
    assert title == ""


def test_collect_loads_atspi_when_not_given(monkeypatch):
    monkeypatch.setattr(atspi, "load", lambda: fake([active(Node(name="Loaded"))]))
    assert atspi.collect()[1][0]["name"] == "Loaded"


# ---------------------------------------------------------------- actions


def test_do_picks_the_first_matching_action_in_order():
    n = Node(actions=["Press", "Click"])
    assert element(n)._do("click", "press") is True
    assert n.log == ["Click"]


def test_do_without_a_match_or_when_reading_fails():
    assert element(Node(actions=["open"]))._do("click") is False
    assert element(Node())._do("click") is False
    n = Node(actions=["click"])
    n.get_action_iface = boom  # type: ignore[method-assign]
    assert element(n)._do("click") is False


def test_do_reports_the_action_result():
    n = Node(actions=["click"])
    n.action_result = False
    assert element(n)._do("click") is False


def test_mouse_clicks_go_to_the_center(clicks):
    el = element(Node(), rect=(10, 20, 30, 60))
    el.click_input()
    el.double_click_input()
    el.right_click_input()
    assert clicks == [(20, 40, 1, "left"), (20, 40, 2, "left"), (20, 40, 1, "right")]


def test_invoke_uses_a_click_like_action():
    n = Node(actions=["jump"])
    element(n).invoke()
    assert n.log == ["jump"]


def test_set_focus_grabs_or_falls_back_to_a_click(clicks):
    n = Node()
    element(n).set_focus()
    assert n.log == ["focus"] and clicks == []
    n.focusable = False
    element(n).set_focus()
    assert clicks == [(20, 10, 1, "left")]
    clicks.clear()
    element(Node(rect=None)).set_focus()
    assert clicks == [(20, 10, 1, "left")]


def test_toggle():
    n = Node(actions=["press"])
    element(n).toggle()
    assert n.log == ["press"]
    with pytest.raises(RuntimeError, match="can't be opened or closed"):
        element(Node()).toggle()


def test_expand_and_collapse_share_one_action():
    n = Node(actions=["expand or contract"])
    element(n).expand()
    element(n).collapse()
    assert n.log == ["expand or contract", "expand or contract"]
    with pytest.raises(RuntimeError, match="can't be expanded"):
        element(Node(actions=["press"])).collapse()


def test_select_through_its_own_action():
    n = Node(actions=["select", "click"])
    element(n).select()
    assert n.log == ["select"]


class Parent(Node):
    def __init__(self, picked: bool, **kw):
        super().__init__(**kw)
        self.picked = picked
        self.selected: list[int] = []

    def get_selection_iface(self):
        def select_child(i):
            self.selected.append(i)
            return self.picked

        return SimpleNamespace(select_child=select_child)


def test_select_through_the_parent_selection():
    item = Node("list item", "b")
    parent = Parent(True, role="list", children=[Node("list item", "a"), item])
    element(item).select()
    assert parent.selected == [1] and item.log == []


def test_select_falls_back_to_invoke():
    item = Node("list item", "a", actions=["activate"])
    Parent(False, role="list", children=[item])
    element(item).select()
    assert item.log == ["activate"]

    lone = Node("list item", "a", actions=["click"])  # no parent at all: the selection lookup fails
    element(lone).select()
    assert lone.log == ["click"]

    plain = Node("list item", "a", actions=["click"])
    Node("list", children=[plain]).get_selection_iface = lambda: None  # type: ignore[method-assign]
    element(plain).select()
    assert plain.log == ["click"]


def test_select_without_any_way_raises():
    with pytest.raises(RuntimeError, match="no click action"):
        element(Node("list item", "a")).select()


# ---------------------------------------------------------------- text


def test_set_edit_text_and_read_back():
    n = Node("entry", "Name", text="old")
    el = element(n)
    el.set_edit_text("new")
    assert el.get_value() == "new"
    assert el.window_text() == "Name"


def test_set_edit_text_on_a_read_only_field():
    with pytest.raises(RuntimeError, match="isn't writable"):
        element(Node("entry")).set_edit_text("x")
    n = Node("entry", text="old")
    n.writable = False
    with pytest.raises(RuntimeError, match="isn't writable"):
        element(n).set_edit_text("x")


def test_window_text_of_an_unnamed_element():
    assert element(Node(name="")).window_text() == ""


def test_set_focus_clicks_when_grabbing_focus_fails(clicks):
    n = Node()
    n.get_component_iface = lambda: SimpleNamespace(grab_focus=boom)  # type: ignore[method-assign]
    element(n).set_focus()
    assert clicks == [(20, 10, 1, "left")]


def test_set_focus_clicks_when_the_component_cannot_be_read(clicks):
    n = Node()
    n.get_component_iface = boom  # type: ignore[method-assign]
    element(n).set_focus()
    assert clicks == [(20, 10, 1, "left")]
