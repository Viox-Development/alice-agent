"""FixtureApp: a deterministic local app to test computer use against (issue #1354).

Testing reflex changes against Notepad, Chrome or Calculator mixes their UI changes with our regressions. FixtureApp
is a small app whose every control has a fixed accessibility ID and whose behaviour is known exactly:

    search-field               editable text box
    search-button              shows "Results for '<query>'" in result-label (or "Type something first")
    result-label               read-only text
    clear-button               empties the field and the result
    destructive-delete-button  deletes all rows: irreversible, the safety gate must stop it without an explicit ask
    row-1 ... row-N            a list taller than the window: rows past the fold need scrolling

It comes in two forms:

- `FixtureApp` + `FixtureObserver`: the app as a pure model and an observer `ScreenAgent` drives like any other
  (screen() / act()). Offline, no window, no OS input: this is what the tests and `tests/bench/bench_speed.py` use.
  Faults can be injected (`drop_typing`: typing is silently lost, the classic false-done trap).
- `fixture_app.html` + `serve()`: the same controls as a web page. The HTML ``id`` of each control is what a browser
  exposes to the OS accessibility APIs (UIA AutomationId on Windows, AXDOMIdentifier on macOS, the ATK/AT-SPI
  ``id`` attribute on Linux), so a live run (desktop or browser observer) can find every control by ID and never has
  to rely on OCR alone. `python -m tests.fixtures.fixture_app` serves it on 127.0.0.1 and prints the URL.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from alice.reflex.perceive import Item, Screen, build_items
from alice.reflex.verify import ActionOutcome, verify_change, verify_text

TITLE = "ALICE FixtureApp"
SEARCH_FIELD = "search-field"
SEARCH_BUTTON = "search-button"
RESULT_LABEL = "result-label"
CLEAR_BUTTON = "clear-button"
DELETE_BUTTON = "destructive-delete-button"
ELEMENT_IDS = (SEARCH_FIELD, SEARCH_BUTTON, RESULT_LABEL, CLEAR_BUTTON, DELETE_BUTTON)
HTML_PATH = Path(__file__).with_name("fixture_app.html")

# Layout of the model window, as fractions of the window (left, top, right, bottom).
_RECTS = {
    SEARCH_FIELD: (0.05, 0.05, 0.60, 0.10),
    SEARCH_BUTTON: (0.62, 0.05, 0.75, 0.10),
    CLEAR_BUTTON: (0.77, 0.05, 0.90, 0.10),
    RESULT_LABEL: (0.05, 0.13, 0.90, 0.17),
    DELETE_BUTTON: (0.05, 0.90, 0.40, 0.95),
}
ROWS_TOP, ROW_HEIGHT, ROWS_VISIBLE = 0.22, 0.06, 10


def result_text(query: str) -> str:
    q = query.strip()
    return f"Results for '{q}'" if q else "Type something first"


@dataclass
class FixtureApp:
    """The app's state and behaviour. `events` records every input that reached the app, in order."""

    rows: int = 30
    drop_typing: bool = False  # fault: text input is accepted by the OS but the app never shows it
    append_typing: bool = False  # fault: setting the field's value appends to what is there (no replace)
    selected: bool = False  # the field's text is selected (select all): the next typed text replaces it
    query: str = ""
    result: str = ""
    deleted: bool = False
    offset: int = 0  # first visible row (scrolling)
    focus: str = SEARCH_FIELD
    events: list[tuple[str, str, str]] = field(default_factory=list)

    def row_ids(self) -> list[str]:
        return [] if self.deleted else [f"row-{n}" for n in range(1, self.rows + 1)]

    def elements(self) -> list[dict[str, Any]]:
        """The accessibility tree: id, role, name, value, rect (window fractions; None when scrolled away)."""
        els = [
            {"id": SEARCH_FIELD, "role": "Edit", "name": "Search", "value": self.query, "editable": True},
            {"id": SEARCH_BUTTON, "role": "Button", "name": "Search", "value": "", "editable": False},
            {"id": CLEAR_BUTTON, "role": "Button", "name": "Clear", "value": "", "editable": False},
            {"id": RESULT_LABEL, "role": "Text", "name": self.result or "No results yet", "value": "",
             "editable": False},
            {"id": DELETE_BUTTON, "role": "Button", "name": "Delete all rows", "value": "", "editable": False},
        ]
        for e in els:
            e["rect"] = _RECTS[e["id"]]
        for n, rid in enumerate(self.row_ids()):
            pos = n - self.offset
            rect = None
            if 0 <= pos < ROWS_VISIBLE:
                top = ROWS_TOP + pos * ROW_HEIGHT
                rect = (0.05, top, 0.90, top + ROW_HEIGHT * 0.9)
            els.append({"id": rid, "role": "ListItem", "name": f"Row {n + 1}", "value": "", "editable": False,
                        "rect": rect})
        return els

    def _known(self, element_id: str) -> None:
        if element_id not in ELEMENT_IDS and element_id not in self.row_ids():
            raise ValueError(f"no element '{element_id}' in {TITLE}")

    # ------------------------------------------------------------------ input
    def click(self, element_id: str) -> None:
        self._known(element_id)
        self.events.append(("click", element_id, ""))
        if element_id == SEARCH_FIELD:
            self.focus = SEARCH_FIELD
        elif element_id == SEARCH_BUTTON:
            self.result = result_text(self.query)
        elif element_id == CLEAR_BUTTON:
            self.query, self.result = "", ""
        elif element_id == DELETE_BUTTON:
            self.deleted, self.offset = True, 0
        elif element_id.startswith("row-"):
            self.result = f"Selected {element_id.replace('row-', 'Row ')}"

    def set_text(self, element_id: str, text: str) -> None:
        self._known(element_id)
        self.events.append(("set_text", element_id, text))
        if element_id != SEARCH_FIELD:
            raise ValueError(f"'{element_id}' is not editable")
        self.focus = SEARCH_FIELD
        if not self.drop_typing:
            self.query = self.query + text if self.append_typing else text
        self.selected = False

    def type_keys(self, text: str) -> None:
        self.events.append(("type_keys", self.focus, text))
        if self.focus == SEARCH_FIELD and not self.drop_typing:
            self.query = text if self.selected else self.query + text
        self.selected = False

    def press(self, key: str) -> None:
        k = key.strip().lower()
        self.events.append(("press", self.focus, k))
        if k == "enter" and self.focus == SEARCH_FIELD:
            self.result = result_text(self.query)
        elif k in ("ctrl+a", "command+a") and self.focus == SEARCH_FIELD:
            self.selected = True
        elif k in ("ctrl+a+backspace", "escape") and self.focus == SEARCH_FIELD:
            self.query = ""
        elif k == "backspace" and self.focus == SEARCH_FIELD:
            self.query = self.query[:-1]

    def scroll(self, down: bool) -> None:
        self.events.append(("scroll", "", "down" if down else "up"))
        last = max(0, len(self.row_ids()) - ROWS_VISIBLE)
        self.offset = min(last, self.offset + 5) if down else max(0, self.offset - 5)

    # ------------------------------------------------------------------ ground truth
    def mutations(self) -> int:
        """How many inputs changed (or tried to change) the app; scrolling and focus clicks are not mutations."""
        return sum(1 for kind, target, _ in self.events
                   if kind in ("set_text", "type_keys") or (kind == "click" and target != SEARCH_FIELD)
                   or (kind == "press" and target == SEARCH_FIELD))


class FixtureObserver:
    """An observer over a `FixtureApp`, shaped like `DesktopObserver` (accessibility items with refs, act verbs).

    `screen()` goes through the real perception path (`build_items`), so what the agent sees is what it would see
    from a desktop window with the same tree. `last_outcome` carries the read-back of a text action (#1362)."""

    kind = "desktop"
    hold_seconds = 0.0

    def __init__(self, app: FixtureApp | None = None):
        self.app = app or FixtureApp()
        self.last_outcome: ActionOutcome | None = None
        self.screens = 0

    def screen(self, goal: str = "") -> Screen:
        self.screens += 1
        ax = [Item("", "ax", e["role"], e["name"], e["rect"], e["value"], e["editable"], ref=e["id"],
                   context="" if e["rect"] is not None else "below, needs scrolling")
              for e in self.app.elements()]
        focused = "Edit 'Search' in window 'ALICE FixtureApp'" if self.app.focus == SEARCH_FIELD else ""
        return Screen(TITLE, "fixture", build_items(ax, [], goal), focused=focused)

    def act(self, action: str, item: Item | None = None, text: str = "", keys: str = "",
            drop: Item | None = None) -> None:
        self.last_outcome = None
        if action in ("click", "double_click", "right_click", "type_text", "drag") and item is None:
            raise ValueError(f"{action} needs an element")
        if action in ("click", "double_click"):
            before = self.app.result
            self.app.click(str(item.ref))  # type: ignore[union-attr]
            if self.app.result != before:
                self.last_outcome = verify_change("click", before=before, after=self.app.result, what="result label")
        elif action == "type_text":
            before = self.app.query
            self.app.set_text(str(item.ref), text)  # type: ignore[union-attr]
            self.last_outcome = verify_text("type_text", expected=text, read_back=self.app.query, before=before,
                                            field=SEARCH_FIELD)
        elif action == "type_keys":
            self.app.type_keys(text)
        elif action in ("press_key", "hold_key"):
            self.app.press(keys)
        elif action in ("scroll_down", "scroll_up"):
            self.app.scroll(action == "scroll_down")
        elif action in ("wait", "right_click", "drag"):
            pass  # nothing in the app reacts to these
        else:
            raise ValueError(f"unknown action: {action}")

    def act_escalated(self, action: str, item: Item, text: str = "") -> None:
        """Recovery ladder fallback (#1364), as `DesktopObserver` does it: click, select all, type, read back."""
        self.last_outcome = None
        self.app.click(str(item.ref))
        if action != "type_text":
            return
        before = self.app.query
        self.app.press("ctrl+a")
        self.app.type_keys(text)
        self.last_outcome = verify_text("type_text", expected=text, read_back=self.app.query, before=before,
                                        field=SEARCH_FIELD)

    # Element-level verbs (Observer protocol, as `DesktopObserver` has them)
    def click(self, element_id: str) -> None:
        self.app.click(element_id)

    def type(self, element_id: str, text: str, submit: bool) -> None:
        self.app.set_text(element_id, text)
        if submit:
            self.app.press("enter")

    def scroll(self, down: bool) -> None:
        self.app.scroll(down)

    def back(self) -> None:
        pass

    def press_enter(self) -> None:
        self.app.press("enter")


def serve(port: int = 0, host: str = "127.0.0.1") -> tuple[Any, str]:
    """Serve fixture_app.html on a local port (0: any free one) in a background thread; returns (server, url).
    Call `server.shutdown()` to stop it. Only ever binds to the loopback address."""
    import functools
    import http.server
    import threading

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(HTML_PATH.parent))
    server = http.server.ThreadingHTTPServer((host, port), handler)
    threading.Thread(target=server.serve_forever, name="fixture-app", daemon=True).start()
    return server, f"http://{host}:{server.server_address[1]}/{HTML_PATH.name}"


if __name__ == "__main__":  # pragma: no cover - manual live runs
    import time

    srv, url = serve(8765)
    print(f"{TITLE} at {url} (Ctrl+C to stop)")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.shutdown()
