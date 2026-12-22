"""pywinauto brings win32ui with it, which no garbage collection may meet half loaded (#1743, alice/uia.py)."""

import ast
import gc
import sys
from pathlib import Path

import pytest

from alice import uia

ROOT = Path(__file__).resolve().parents[1]


class Finder:
    """win32ui, as far as this test needs it: it notes whether the collector was on while it loaded."""

    def __init__(self, fails: bool = False) -> None:
        self.fails, self.collector = fails, []

    def find_spec(self, name, path=None, target=None):
        if name != "win32ui":
            return None
        self.collector.append(gc.isenabled())
        if self.fails:
            raise ImportError("DLL load failed")
        from importlib.machinery import ModuleSpec
        return ModuleSpec(name, self)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        self.collector.append(gc.isenabled())


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(uia, "_loaded", False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delitem(sys.modules, "win32ui", raising=False)

    def put(finder):
        monkeypatch.setattr(sys, "meta_path", [finder, *sys.meta_path])
        return finder
    yield put
    sys.modules.pop("win32ui", None)


@pytest.mark.parametrize("fails", [False, True])
def test_the_collector_rests_while_win32ui_loads_and_goes_on_after(windows, fails):
    f = windows(Finder(fails))
    uia.ready()
    assert f.collector and not any(f.collector)
    assert gc.isenabled()
    n = len(f.collector)
    uia.ready()
    assert len(f.collector) == n  # once


def test_a_collector_that_was_off_stays_off(windows):
    windows(Finder())
    gc.disable()
    try:
        uia.ready()
        assert not gc.isenabled()
    finally:
        gc.enable()


def test_elsewhere_nothing_is_loaded(monkeypatch):
    monkeypatch.setattr(uia, "_loaded", False)
    monkeypatch.setattr(sys, "platform", "linux")
    uia.ready()
    assert "win32ui" not in sys.modules


def _statements(tree):
    for node in ast.walk(tree):
        for part in ("body", "orelse", "finalbody"):
            block = getattr(node, part, None)
            if isinstance(block, list):
                yield block


def test_every_place_that_imports_pywinauto_makes_ready_first():
    places, bad = 0, []
    for path in [*(ROOT / "alice").rglob("*.py"), *(ROOT / "evals" / "screen").rglob("*.py")]:
        text = path.read_text(encoding="utf-8")
        if "pywinauto" not in text:
            continue
        for block in _statements(ast.parse(text)):
            ready = False
            for node in block:
                if isinstance(node, ast.Expr) and ast.unparse(node) == "uia.ready()":
                    ready = True
                names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names] if isinstance(node, ast.Import) else []
                if any(n.split(".")[0] in ("pywinauto", "win32ui") for n in names) and path.name != "uia.py":
                    places += 1
                    if not ready:
                        bad.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert places >= 8 and not bad
