"""Repository CI settings that broke before (#966)."""

from __future__ import annotations

import re
import threading
from pathlib import Path

from tests import conftest

ROOT = Path(__file__).resolve().parents[1]


def test_dependabot_updates_python_packages_as_uv():
    text = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    ecosystems = re.findall(r"^  - package-ecosystem: (\S+)", text, re.M)
    # The Python packages are pinned by uv.lock: Dependabot's PRs come from the uv ecosystem, so the settings
    # (groups, ignores) must be written there; a pip entry next to it would only duplicate them.
    assert "uv" in ecosystems and "pip" not in ecosystems
    block = text.split("package-ecosystem: uv", 1)[1].split("  - package-ecosystem:", 1)[0]
    assert "directory: /\n" in block and "groups:" in block


def test_hang_report_names_the_test_and_its_stack():
    seen: dict[str, str] = {}
    ready = threading.Event()
    done = threading.Event()

    def stuck_in_this_function():
        ready.set()
        done.wait(5)

    t = threading.Thread(target=stuck_in_this_function, name="stuck")
    t.start()
    try:
        ready.wait(5)
        seen["report"] = conftest._hang_report("tests/test_x.py::test_y", t.ident or 0)
    finally:
        done.set()
        t.join(5)
    report = seen["report"]
    assert "HUNG TEST: tests/test_x.py::test_y" in report
    assert "stuck_in_this_function" in report
    assert "other threads" in report
    assert "(thread gone)" in conftest._hang_report("t", -1)


def test_hang_limit_defaults_and_bad_values():
    f = conftest._hang_limit
    assert f({}) == 0  # a plain local run: off
    assert f({"PYTEST_XDIST_WORKER": "gw0"}) == 300
    assert f({"CI": "true"}) == 300
    assert f({"CI": "true", "ALICE_TEST_HANG_LIMIT": "0"}) == 0
    assert f({"ALICE_TEST_HANG_LIMIT": "12.5"}) == 12.5
    for bad in ("off", "5m", "-3"):
        assert f({"CI": "true", "ALICE_TEST_HANG_LIMIT": bad}) == 0
