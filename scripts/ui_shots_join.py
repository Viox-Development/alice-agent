"""Rebuild the screenshots from a job log written by scripts/ui_shots_log.py.

    python scripts/ui_shots_join.py job.log out/
"""

import base64
import re
import sys
from pathlib import Path

LINE = re.compile(r"SHOT (\S+) (\d+)/(\d+) (\S*)\s*$")


def main() -> None:
    log, out = Path(sys.argv[1]), Path(sys.argv[2] if len(sys.argv) > 2 else "ui-shots")
    out.mkdir(parents=True, exist_ok=True)
    parts: dict[str, dict[int, str]] = {}
    totals: dict[str, int] = {}
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        m = LINE.search(line)
        if not m:
            continue
        name, n, total, data = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        if "/" in name or name.startswith("."):
            continue
        parts.setdefault(name, {})[n] = data
        totals[name] = total
    for name, got in parts.items():
        if len(got) != totals[name]:
            print(f"incomplete: {name} {len(got)}/{totals[name]}")
            continue
        (out / name).write_bytes(base64.b64decode("".join(got[i] for i in range(1, totals[name] + 1))))
    print(f"{len(parts)} files")


if __name__ == "__main__":
    main()
