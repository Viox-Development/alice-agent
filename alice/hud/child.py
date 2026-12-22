"""The HUD process that ALICE starts for herself: `alice hud --port PORT --parent PID` without the rest of the command line.

`alice.cli` brings the agent, the providers and the tools with it; none of that draws, and it is most of the time between
"show me" and the first mark on the screen."""

from __future__ import annotations

import os
import sys


def main(port: str, parent: str) -> int:
    from alice.config import alice_home, load_config
    from alice.hud import window

    if sys.stdout is None:  # pythonw.exe
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - for as long as the process lives
    if sys.stderr is None:
        try:
            sys.stderr = open(alice_home() / "core.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        except OSError:
            sys.stderr = sys.stdout
    hud = load_config().data.get("hud", {})
    return window.run(int(port), hud if isinstance(hud, dict) else {}, alive=window._parent_alive(int(parent)))
