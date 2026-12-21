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
        assert f"needs: [changes, test-{os_name}]\n" in result and "if: ${{ !cancelled() }}" in result
        assert f"needs.test-{os_name}.result" in result and 'test "$RESULT" = success' in result
    assert 'python: "3.11"' in jobs["test"] and 'python: "3.13", coverage: true' in jobs["test"]


def test_windows_and_macos_parts_run_on_main_and_on_platform_changes():
    """#1468: a PR runs the Windows and macOS parts only when it needs them; main, the nightly and manual runs always."""
    jobs = _ci_jobs()
    decide = jobs["changes"]
    assert 'if [ "$EVENT" != pull_request ] || [ "$FULL" = true ]; then' in decide
    assert "platform_changes.py" in decide and "fetch-depth: 0" in decide
    for os_name in ("windows", "macos"):
        assert "needs: changes\n    if: needs.changes.outputs.platform == 'true'" in jobs[f"test-{os_name}"]
        result = jobs[f"test-{os_name}-result"]
        assert f"needs: [changes, test-{os_name}]" in result
        # skipped parts pass the required check only when the PR was found not to need them
        assert 'test "$PLATFORM" = false && test "$RESULT" = skipped' in result
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "schedule:\n    - cron:" in text


def _platform():
    import importlib.util

    spec = importlib.util.spec_from_file_location("platform_changes", ROOT / ".github" / "scripts" / "platform_changes.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_platform_changes_decides_by_path_and_by_content():
    pc = _platform()
    texts = {
        "alice/app/cloud_chats.py": "def call(account):\n    return 1\n",
        "alice/memory.py": "import sys\nif sys.platform == 'win32':\n    pass\n",
        "alice/tools/run.py": "subprocess.Popen(cmd, creationflags=flags)\n",
    }
    read = texts.get
    assert pc.needs_platform_tests(["alice/app/cloud_chats.py", "docs/SERVER.md", "alice/app/static/duet.js"], read) is False
    assert pc.needs_platform_tests(["alice/memory.py"], read) is True
    assert pc.needs_platform_tests(["alice/tools/run.py"], read) is True
    for path in ("alice/winconsole.py", "alice/hud/cocoa.py", "alice/modes/background/win32.py", "tests/conftest.py",
                 "uv.lock", ".github/workflows/ci.yml", "scripts/deploy_oracle.ps1", "tests/test_shell_output.py"):
        assert pc.needs_platform_tests([path], lambda p: None) is True, path
    assert pc.needs_platform_tests([], read) is False


def test_platform_changes_reads_the_git_diff(tmp_path):
    import subprocess

    pc = _platform()
    run = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True).stdout  # noqa: E731
    run("init", "-q", "-b", "main")
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    run("add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a")
    base = run("rev-parse", "HEAD").strip()
    (tmp_path / "a.py").write_text("import os\nSEP = os.sep\n", encoding="utf-8")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "b")
    head = run("rev-parse", "HEAD").strip()
    pc.ROOT = tmp_path
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pc.main(base, head)
    assert out.getvalue().strip() == "true"
    run("rm", "-q", "a.py")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pc.main(head, run("rev-parse", "HEAD").strip())
    assert out.getvalue().strip() == "true"  # a deleted file is read as it was
