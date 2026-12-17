"""The phone's offline send queue (alice/app/static/backend.js makeOutbox, #1214 step 2): order, no doubles, cancel,
backoff, refusals. The logic runs in node (tests/js/outbox_check.js) against a fake clock and a fake store."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_outbox_logic():
    r = subprocess.run([NODE, str(ROOT / "tests" / "js" / "outbox_check.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout
    assert r.stdout.count("ok   ") >= 10
