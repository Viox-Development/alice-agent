"""Pick a part of the screen with the mouse, in a process of its own: `python -m alice.app.pick_area` (#1588).

The picture goes to stdout as PNG; nothing there means the user pressed Esc. A process of its own, because the picker is
a Tk window: macOS allows one only on a program's main thread, and ALICE's server answers on another.
"""

from __future__ import annotations

import base64
import sys


def main() -> int:
    from alice.app.quick import png_b64, select_region
    from alice.config import load_config

    load_config()  # the language, and the apps the user excluded from captures: they are painted black (#1380)
    try:
        img = select_region()
    except Exception as e:  # noqa: BLE001 - no Tk, no screen capture: the bar shows why
        print(e or type(e).__name__, file=sys.stderr)
        return 3
    if img is not None:
        sys.stdout.buffer.write(base64.b64decode(png_b64(img)))
        sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
