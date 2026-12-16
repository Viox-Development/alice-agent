"""Starts the ALICE app with a throwaway home and a fake model, for taking pictures of the interface
(scripts/ui_shots.mjs, .github/workflows/ui-shots.yml). Prints the desktop address on the first line and keeps running
until it is stopped. Nothing here reaches a real account or model."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ALICE_HOME"] = tempfile.mkdtemp(prefix="alice-shots-")
os.environ["ALICE_KASA"] = "0"
os.environ.setdefault("ALICE_LANG", os.environ.get("SHOTS_LANG", "en"))

from alice.app.server import AppServer, AppState  # noqa: E402
from tests.conftest import FakeProvider, make_config  # noqa: E402


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="alice-shots-work-"))
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    state = AppState(cfg, work, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    srv = AppServer(state, port=int(os.environ.get("SHOTS_PORT", "0"))).start()
    print(srv.url, flush=True)
    try:
        while True:
            time.sleep(3600)
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
