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


def test_shards_run_every_test_exactly_once():
    ids = [f"tests/test_{c}.py::test_{i}" for c in "zyxwv" for i in range(37)] + ["tests/test_a.py::test_p[1-2]"]
    for n in (1, 2, 3, 5):
        parts = [conftest._in_shard(list(reversed(ids)), k, n) for k in range(1, n + 1)]
        assert sorted(nid for p in parts for nid in p) == sorted(ids)
        # the split does not depend on the order the tests were collected in
        assert parts == [conftest._in_shard(ids, k, n) for k in range(1, n + 1)]
        # each part gets its share, not one part most of the suite
        assert max(map(len, parts)) - min(map(len, parts)) <= 1


def test_shard_setting_is_k_of_n_or_a_usage_error():
    import pytest

    f = conftest._shard
    assert f({}) is None and f({"ALICE_TEST_SHARD": " "}) is None
    assert f({"ALICE_TEST_SHARD": "2/3"}) == (2, 3)
    for bad in ("3", "0/3", "4/3", "a/b", "1/3/4"):
        with pytest.raises(pytest.UsageError):
            f({"ALICE_TEST_SHARD": bad})


def _ci_jobs() -> dict[str, str]:
    """ci.yml's jobs as text blocks by job id (no YAML package in the dev dependencies)."""
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([\w-]+):\n", text, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


def test_windows_and_macos_parts_report_under_the_required_check_names():
    jobs = _ci_jobs()
    for os_name, parts in (("windows", 3), ("macos", 2)):
        shards = jobs[f"test-{os_name}"]
        assert f"shard: [{', '.join(f'{k}/{parts}' for k in range(1, parts + 1))}]" in shards
        assert "shard: ${{ matrix.shard }}" in shards
        result = jobs[f"test-{os_name}-result"]
        # branch protection requires this name; it must stand for all the parts, also when one of them failed
        assert f"name: test ({os_name}-latest, py3.12)\n" in result
        assert f"needs: test-{os_name}\n" in result and "if: ${{ !cancelled() }}" in result
        assert f"needs.test-{os_name}.result" in result and 'test "$RESULT" = success' in result
    assert 'python: "3.11"' in jobs["test"] and 'python: "3.13", coverage: true' in jobs["test"]
