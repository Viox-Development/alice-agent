"""macOS and Linux Background executors and the capability matrix (issue #1371), with mocked AX / AT-SPI / X11."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice.modes.background import (
    FOCUS_STOLEN,
    OK,
    REQUIRES_DRIVE,
    TARGET_GONE,
    UNSUPPORTED,
    capabilities,
    linux,
    macos,
)
from tests.fixtures.fixture_app import SEARCH_BUTTON, SEARCH_FIELD, FixtureApp

ROOT = Path(__file__).resolve().parents[1]
APP_PID, USER_PID = 4242, 99


class FakeMac:
    def __init__(self, app: FixtureApp):
        self.app = app
        self.front = USER_PID
        self.pos = (10, 20)
        self.started = {APP_PID: 1.0, USER_PID: 2.0}
        self.posted: list[tuple[int, str]] = []
        self.activated: list[int] = []

    def frontmost_pid(self) -> int:
        return self.front

    def cursor(self) -> tuple[int, int]:
        return self.pos

    def process_started(self, pid: int) -> float:
        return self.started[pid]

    def post_text_to_pid(self, pid: int, text: str) -> bool:
        self.posted.append((pid, text))
        if pid == APP_PID:
            self.app.type_keys(text)
        return True

    def activate(self, pid: int) -> bool:
        self.front = pid
        self.activated.append(pid)
        return True


class FakeAx:
    """Just enough of ApplicationServices for AxElement: one element per ref."""

    def __init__(self, elements: dict[str, dict[str, Any]]):
        self.el = elements

    def AXUIElementGetPid(self, ref, _):  # noqa: N802 - the pyobjc names
        return 0, self.el[ref]["pid"]

    def AXUIElementCopyActionNames(self, ref, _):  # noqa: N802
        return 0, self.el[ref].get("actions", [])

    def AXUIElementIsAttributeSettable(self, ref, attr, _):  # noqa: N802
        return 0, self.el[ref].get("settable", False)

    def AXUIElementCopyAttributeValue(self, ref, attr, _):  # noqa: N802
        return 0, self.el[ref].get(attr[2:].lower(), None)

    def AXUIElementPerformAction(self, ref, action):  # noqa: N802
        self.el[ref]["on_" + action]()
        return 0

    def AXUIElementSetAttributeValue(self, ref, attr, value):  # noqa: N802
        self.el[ref]["on_set"](value)
        return 0


def _mac(app: FixtureApp, steals: bool = False):
    api = FakeMac(app)

    def press():
        if steals:
            api.front = APP_PID  # the app activated itself on AXPress
        app.click(SEARCH_BUTTON)

    ax = FakeAx(
        {
            "field": {"pid": APP_PID, "settable": True, "on_set": lambda v: app.set_text(SEARCH_FIELD, v)},
            "button": {"pid": APP_PID, "actions": ["AXPress"], "on_AXPress": press},
            "editor": {"pid": APP_PID, "focused": True},  # no settable AXValue: keys go to the pid
            "other": {"pid": USER_PID, "actions": ["AXPress"], "on_AXPress": lambda: None},
        }
    )
    el = {k: macos.AxElement(k, ax) for k in ax.el}
    return api, macos.MacBackgroundExecutor(api, macos.bind(api, APP_PID)), el


def test_mac_ax_actions_keep_the_users_app_in_front():
    app = FixtureApp()
    api, ex, el = _mac(app)
    r1 = ex.set_text(el["field"], "kedi", read_back=lambda: app.query)
    r2 = ex.invoke(el["button"], read_back=lambda: app.result)
    assert (r1.status, r1.how, r2.status, r2.how) == (OK, "ax:AXValue", OK, "ax:AXPress")
    assert app.result == "Results for 'kedi'" and api.front == USER_PID and api.pos == (10, 20)


def test_mac_keys_go_to_the_target_pid_only():
    app = FixtureApp()
    api, ex, el = _mac(app)
    r = ex.set_text(el["editor"], "abc", read_back=lambda: app.query)
    assert (r.status, r.how) == (OK, "cgevent:PostToPid")
    assert api.posted == [(APP_PID, "abc")]


def test_mac_activation_is_focus_stolen_and_the_user_app_comes_back():
    app = FixtureApp()
    api, ex, el = _mac(app, steals=True)
    assert ex.invoke(el["button"], read_back=lambda: app.result).status == FOCUS_STOLEN
    assert api.front == USER_PID and api.activated == [USER_PID]


def test_mac_refuses_other_apps_shortcuts_and_a_relaunched_target():
    app = FixtureApp()
    api, ex, el = _mac(app)
    assert ex.invoke(el["other"]).status == UNSUPPORTED
    assert ex.keys("cmd+s").status == REQUIRES_DRIVE and ex.keys("option+tab").status == REQUIRES_DRIVE
    api.started[APP_PID] = 5.0  # quit and a new process got the pid
    assert ex.set_text(el["field"], "x").status == TARGET_GONE
    assert api.posted == [] and app.query == ""


class FakeX11:
    def __init__(self):
        self.active, self.pos = 0x100, (5, 5)
        self.started = {APP_PID: 1.0}

    def active_window(self) -> int:
        return self.active

    def cursor(self) -> tuple[int, int]:
        return self.pos

    def process_started(self, pid: int) -> float:
        return self.started[pid]

    def activate(self, window: int) -> bool:
        self.active = window
        return True


class FakeAcc:
    def __init__(self, pid: int, actions: dict[str, Any] | None = None, edit: Any = None):
        self.pid, self.actions, self.edit = pid, actions or {}, edit

    def get_process_id(self):
        return self.pid

    def get_action_iface(self):
        names = list(self.actions)
        return (
            SimpleNamespace(
                get_n_actions=lambda: len(names),
                get_action_name=lambda i: names[i],
                do_action=lambda i: (self.actions[names[i]](), True)[1],
            )
            if names
            else None
        )

    def get_editable_text_iface(self):
        return self.edit

    def get_parent(self):
        raise RuntimeError("no parent")


def test_linux_x11_uses_atspi_actions_and_checks_the_active_window():
    app = FixtureApp()
    api = FakeX11()
    ex = linux.executor(api, linux.bind(api, APP_PID), reason="")
    field = linux.AtspiTarget(
        FakeAcc(APP_PID, edit=SimpleNamespace(set_text_contents=lambda t: (app.set_text(SEARCH_FIELD, t), True)[1]))
    )
    button = linux.AtspiTarget(FakeAcc(APP_PID, {"click": lambda: app.click(SEARCH_BUTTON)}))
    assert ex.set_text(field, "kedi", read_back=lambda: app.query).how == "atspi:EditableText"
    assert ex.invoke(button, read_back=lambda: app.result).status == OK
    assert app.result == "Results for 'kedi'" and api.active == 0x100

    def grab():
        api.active = 0x200

    assert ex.invoke(linux.AtspiTarget(FakeAcc(APP_PID, {"click": grab}))).status == FOCUS_STOLEN
    assert api.active == 0x100
    # no pointer fallback: an element with no action is refused, a field that doesn't take text too
    assert ex.invoke(linux.AtspiTarget(FakeAcc(APP_PID))).status == UNSUPPORTED
    assert ex.set_text(linux.AtspiTarget(FakeAcc(APP_PID)), "x").status == UNSUPPORTED


def test_wayland_refuses_at_once_with_the_reason(monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr("sys.platform", "linux")
    ex = linux.executor(None, None)
    for r in (ex.invoke(object()), ex.set_text(object(), "x"), ex.keys("enter")):
        assert r.status == UNSUPPORTED and "Wayland" in r.detail
    assert capabilities.probe()["platform"] == "linux-wayland"
    assert capabilities.probe()["supported"] == {}


@pytest.mark.parametrize("platform,key,no", [("win32", "windows", ["shortcuts"]), ("darwin", "macos", [])])
def test_probe_names_the_platform_row(monkeypatch, platform, key, no):
    monkeypatch.setattr("sys.platform", platform)
    p = capabilities.probe()
    assert p["platform"] == key and "invoke" in p["supported"] and all(a in p["unsupported"] for a in no) and ("scroll" in p["supported"] or key != "macos")


def test_matrix_is_complete_and_matches_the_docs():
    for row in capabilities.MATRIX.values():
        assert set(row) == set(capabilities.ACTIONS)
    assert capabilities.MATRIX["windows"]["shortcuts"] == capabilities.NO
    assert capabilities.markdown() in (ROOT / "docs" / "dev" / "computer-use.md").read_text(encoding="utf-8")
