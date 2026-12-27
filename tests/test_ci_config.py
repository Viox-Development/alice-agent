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


def test_an_id_too_long_for_windows_is_refused_at_collection():
    import pytest

    short, long = "tests/test_x.py::test_y[a]", f"tests/test_x.py::test_y[{'[' * 40_000}]"
    assert conftest._too_long_ids([short]) == [] and conftest._too_long_ids([short, long]) == [long[:120]]
    with pytest.raises(pytest.UsageError, match="ids="):
        conftest.pytest_collection_modifyitems(None, [type("Item", (), {"nodeid": long})()])


def test_shard_setting_is_k_of_n_or_a_usage_error():
    import pytest

    f = conftest._shard
    assert f({}) is None and f({"ALICE_TEST_SHARD": " "}) is None
    assert f({"ALICE_TEST_SHARD": "2/3"}) == (2, 3)
    for bad in ("3", "0/3", "4/3", "a/b", "1/3/4"):
        with pytest.raises(pytest.UsageError):
            f({"ALICE_TEST_SHARD": bad})


def _ci_jobs(name: str = "ci.yml") -> dict[str, str]:
    """A workflow's jobs as text blocks by job id (no YAML package in the dev dependencies)."""
    text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([\w-]+):\n", text, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


def test_the_required_windows_check_is_a_part_that_waits_for_the_others():
    """Branch protection requires "test (windows-latest, py3.12)"; it must stand for every part of the suite."""
    job = _ci_jobs()["test-windows"]
    parts = dict(re.findall(r'- \{ shard: (\d/\d), part: "(.*?)" \}', job))
    n = len(parts)
    assert set(parts) == {f"{k}/{n}" for k in range(1, n + 1)}  # together the whole suite
    assert "name: test (windows-latest, py3.12${{ matrix.part }})\n" in job and "shard: ${{ matrix.shard }}" in job
    names = [f"test (windows-latest, py3.12{part})" for part in parts.values()]
    assert names.count("test (windows-latest, py3.12)") == 1 and len(set(names)) == n
    waits = job.split("if: matrix.part == ''", 1)[1]
    assert "wait_for_jobs.py" in waits and "actions: read" in job
    assert set(re.findall(r'"(test \(.*?\))"', waits)) == set(names) - {"test (windows-latest, py3.12)"}


def test_macos_parts_report_as_one_check():
    jobs = _ci_jobs("ci-macos.yml")
    assert "shard: [1/2, 2/2]" in jobs["test-macos"] and "shard: ${{ matrix.shard }}" in jobs["test-macos"]
    result = jobs["test-macos-result"]
    assert "name: test (macos-latest, py3.12)\n" in result and "needs: [needed, test-macos]\n" in result
    assert "!cancelled()" in result and 'test "$RESULT" = success' in result


def test_a_missing_mac_does_not_turn_the_ci_badge_red():
    """GitHub cancels a job that finds no free Mac, and one cancelled job makes its whole run red. The README's badge
    reads ci.yml, so no job there may ask for a Mac; the checks that main requires all stay there."""
    jobs = _ci_jobs()
    assert not [name for name, job in jobs.items() if "macos-latest" in job]
    assert "runs-on: ubuntu-latest" in jobs["lint"] and "name:" not in jobs["lint"].split("steps:", 1)[0]  # the check is called "lint"
    assert "name: test (${{ matrix.os }}, py${{ matrix.python }})\n" in jobs["test"]
    for readme in ("README.md", "docs/README.tr.md"):
        assert "actions/workflows/ci.yml/badge.svg" in (ROOT / readme).read_text(encoding="utf-8")


def test_required_checks_wait_for_a_runner_once():
    """A job with `needs:` joins the queue only when the jobs before it end. On a PR, `settle` is skipped at once."""
    jobs = _ci_jobs()
    assert "if: github.event_name == 'push'\n" in jobs["settle"]
    for name in ("lint", "test", "test-windows"):
        assert re.findall(r"^    needs: (.*)$", jobs[name], re.M) == ["settle"]
        assert "    if: ${{ !cancelled() }}\n" in jobs[name]  # a skipped `settle` must not skip them
    assert 'python: "3.11"' in jobs["test"] and 'python: "3.13", coverage: true' in jobs["test"]


def test_windows_and_macos_parts_run_on_main_and_on_platform_changes():
    """#1468: a PR runs the Windows and macOS parts only when it needs them; main, the nightly and manual runs always."""
    decide = (ROOT / ".github" / "actions" / "platform" / "action.yml").read_text(encoding="utf-8")
    assert 'if [ "$EVENT" != pull_request ] || [ "$FULL" = true ]; then' in decide
    assert "platform_changes.py HEAD^1 HEAD" in decide
    jobs, mac = _ci_jobs(), _ci_jobs("ci-macos.yml")
    for job in (jobs["test-windows"], mac["needed"]):
        assert "uses: ./.github/actions/platform" in job and "fetch-depth: 2" in job
    # a Windows part that is not needed passes; one whose answer is missing fails in the step before
    assert "if: steps.platform.outputs.needed == 'true'" in jobs["test-windows"]
    assert "platform: ${{ steps.platform.outputs.needed }}" in mac["needed"]
    assert "needs.needed.outputs.platform == 'true'" in mac["test-macos"]
    for name in ("ci.yml", "ci-macos.yml"):
        text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
        assert "schedule:\n    - cron:" in text and "  pull_request:\n" in text and "branches: [main, master]" in text


def _script(name: str):
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, ROOT / ".github" / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_wait_for_jobs_passes_only_when_every_part_passed(capsys):
    w = _script("wait_for_jobs")

    def run(*answers):
        left, slept = list(answers), []

        def read():
            a = left.pop(0)
            if isinstance(a, Exception):
                raise a
            return a

        ok = w.wait(["p2", "p3"], read=read, sleep=slept.append)
        assert not left  # stopped at the last answer, not before it
        return ok, len(slept)

    assert run({"p2": "success", "p3": "success", "other": "failure"}) == (True, 0)
    # still queued, not in the list yet, and an API error: all of them mean asking again
    assert run({"p2": None}, OSError("502"), {"p2": "success", "p3": None}, {"p2": "success", "p3": "success"}) == (True, 3)
    # one that failed ends the wait at once, also while another still runs
    for bad in ("failure", "cancelled", "timed_out", "skipped"):
        assert run({"p2": None, "p3": bad}) == (False, 0)
    assert "::error::p3: skipped" in capsys.readouterr().out


def test_wait_for_jobs_reads_the_latest_attempt(monkeypatch):
    import io
    import json

    w = _script("wait_for_jobs")
    for key, value in {"GITHUB_API_URL": "https://api.example", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "7",
                       "GITHUB_TOKEN": "t"}.items():
        monkeypatch.setenv(key, value)
    asked = []

    def urlopen(req, timeout):
        asked.append(req.full_url)
        return io.BytesIO(json.dumps({"jobs": [
            {"name": "p2", "status": "completed", "conclusion": "success"},
            {"name": "p3", "status": "in_progress", "conclusion": None}]}).encode())

    monkeypatch.setattr(w.urllib.request, "urlopen", urlopen)
    assert w.jobs_of_run() == {"p2": "success", "p3": None}
    assert asked == ["https://api.example/repos/o/r/actions/runs/7/jobs?filter=latest&per_page=100"]


def _platform():
    return _script("platform_changes")


def test_platform_changes_decides_by_path_and_by_content():
    pc = _platform()
    texts = {
        "alice/app/cloud_chats.py": "def call(account):\n    return 1\n",
        "alice/memory.py": "import sys\nif sys.platform == 'win32':\n    pass\n",
        "alice/tools/run.py": "subprocess.Popen(cmd, creationflags=flags)\n",
    }
    read = texts.get
    assert pc.needs_platform_tests(["alice/app/cloud_chats.py", "docs/SERVER.md", "alice/app/static/lumiere.js"], read) is False
    assert pc.needs_platform_tests(["alice/memory.py"], read) is True
    assert pc.needs_platform_tests(["alice/tools/run.py"], read) is True
    for path in ("alice/winconsole.py", "alice/hud/cocoa.py", "alice/modes/background/win32.py", "tests/conftest.py",
                 "uv.lock", ".github/workflows/ci.yml", ".github/workflows/ci-macos.yml", "scripts/deploy_oracle.ps1", "tests/test_shell_output.py"):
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


def test_the_coverage_report_reaches_the_code_quality_page_without_a_second_test_run():
    jobs = _ci_jobs()
    upload = jobs["coverage-badge"]
    assert "uses: actions/upload-code-coverage@v1\n" in upload and "code-quality: write" in upload
    assert "if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n" in upload
    assert "pytest" not in upload.replace("code-coverage/pytest", "")
    # the job that runs a PR's code asks for no write permission
    assert ": write" not in jobs["test"]
    # by package, the report names files by their path in the repo; `--cov=alice` drops the leading alice/
    assert "--cov --cov-config=.github/coverage.ini " in jobs["test"]
    assert "source_pkgs = alice\n" in (ROOT / ".github" / "coverage.ini").read_text(encoding="utf-8")


def test_actions_that_are_not_githubs_own_are_pinned_to_a_commit():
    """A tag can be moved to other code. Dependabot updates a commit pin and its version comment together."""
    files = [*(ROOT / ".github" / "workflows").glob("*.yml"), *(ROOT / ".github" / "actions").glob("*/action.yml")]
    assert files
    loose = []
    for f in files:
        for use, comment in re.findall(r"^ *(?:- )?uses: *([^\s#]+)([^\n]*)", f.read_text(encoding="utf-8"), re.M):
            if use.startswith(("./", "actions/", "github/")):
                continue
            if not re.fullmatch(r"[^@]+@[0-9a-f]{40}", use) or not re.match(r" # v\d+\.\d+\.\d+$", comment):
                loose.append(f"{f.name}: {use}")
    assert loose == []
