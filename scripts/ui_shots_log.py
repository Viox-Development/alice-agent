"""Print the screenshots in a folder as base64 lines: "SHOT <name> <part>/<parts> <data>".

For reading the pictures back from the job's log (scripts/ui_shots_join.py) where the artifact can't be downloaded.
"""

import base64
import sys
from pathlib import Path

PART = 48_000


def main() -> None:
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "ui-shots")
    for f in sorted(folder.glob("*")):
        if f.suffix not in (".jpg", ".png", ".webp", ".txt"):
            continue
        data = base64.b64encode(f.read_bytes()).decode()
        parts = [data[i:i + PART] for i in range(0, len(data), PART)] or [""]
        for n, chunk in enumerate(parts, 1):
            print(f"SHOT {f.name} {n}/{len(parts)} {chunk}", flush=True)


if __name__ == "__main__":
    main()
