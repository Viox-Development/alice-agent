"""Does a pull request need the Windows and macOS test jobs? (#1468)

The Windows job set the wait time of every PR, while most PRs change code that runs the same on every OS. A PR runs
the Windows and macOS parts only when it changes something that can behave differently there:

* a file on PLATFORM_PATHS (OS-specific modules, the test setup, the dependencies, the CI itself), or
* a changed Python file that holds an OS check or an OS-only API (PLATFORM_MARKERS), as it reads in the PR.

Pushes to main, the nightly run and a manual run always run them, and so does a PR labelled `full-ci`, so a break
that slipped through here is caught on main within one merge.

    python .github/scripts/platform_changes.py BASE HEAD   # prints "true" or "false"
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

PLATFORM_PATHS = (
    # the test run itself: a change here can break every Windows or macOS test
    ".github/workflows/ci.yml",
    ".github/workflows/ci-macos.yml",
    ".github/actions/pytest/*",
    ".github/actions/platform/*",
    ".github/scripts/platform_changes.py",
    ".github/scripts/wait_for_jobs.py",
    "tests/conftest.py",
    "pyproject.toml",
    "uv.lock",
    # modules that exist for one OS, or that start and stop processes and windows
    "alice/win*.py",
    "alice/procgroup.py",
    "alice/consolewatch.py",
    "alice/hotkeys.py",
    "alice/sandbox*.py",
    "alice/tools/shell*.py",
    "alice/tools/desktop*.py",
    "alice/tools/macax.py",
    "alice/hud/*",
    "alice/modes/background/*",
    "alice/app/window*.py",
    "alice/voice/audio.py",
    "alice/core/clipwatch.py",
    "installer/*",
    "packaging/*",
    "*.ps1",
    "*.bat",
    "*.cmd",
    # tests of those
    "tests/test_shell*",
    "tests/test_no_console_paths.py",
    "tests/test_win*",
    "tests/test_mac*",
    "tests/test_procgroup*",
    "tests/test_sandbox*",
    "tests/test_hud*",
    "tests/test_background*",
)

# An OS check or an API that only some OSes have, in a changed .py file.
PLATFORM_MARKERS = re.compile(
    r"sys\.platform|os\.name\b|platform\.system\(|platform\.mac_ver|IS_WIN|IS_MAC|WINDOWS\b|"
    r"\bctypes\b|\bwinreg\b|\bmsvcrt\b|\bwin32\w*|\bpywintypes\b|\bAppKit\b|\bQuartz\b|\bobjc\b|"
    r"\bfcntl\b|\btermios\b|\bpty\b|creationflags|CREATE_NO_WINDOW|start_new_session|os\.killpg|os\.setsid|"
    r"signal\.SIG(?:KILL|TERM|INT|HUP|CHLD|BREAK)|CTRL_(?:C|BREAK)_EVENT|os\.sep\b|os\.pathsep\b|ntpath|posixpath"
)


def needs_platform_tests(changed: list[str], read) -> bool:
    """changed: paths in the PR (added, modified, renamed or deleted); read(path) -> the file's text or None."""
    for path in changed:
        if any(fnmatch.fnmatch(path, pattern) for pattern in PLATFORM_PATHS):
            return True
        if path.endswith(".py"):
            text = read(path)
            if text is not None and PLATFORM_MARKERS.search(text):
                return True
    return False


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def main(base: str, head: str) -> None:
    changed = [p for p in _git("diff", "--name-only", f"{base}...{head}").splitlines() if p]

    def read(path: str) -> str | None:
        for rev in (head, base):  # a file the PR deleted: what it held before
            try:
                return _git("show", f"{rev}:{path}")
            except subprocess.CalledProcessError:
                continue
        return None

    print("true" if needs_platform_tests(changed, read) else "false")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
