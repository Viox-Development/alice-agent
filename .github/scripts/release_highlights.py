"""Print the release draft's header from .github/release-highlights.md (#1032).

The Release notes workflow passes this to release-drafter as its `header` on every push to main, so highlights
written once stay in the draft however many pull requests are merged after them. Highlights whose file was last
changed before the latest published release belong to that release: they are left out, so the next draft starts
clean without anyone emptying the file.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
# release-drafter expands $VARIABLES in the header ($CHANGES, $CONTRIBUTORS, ...). An HTML entity renders as "$"
# and is left alone. "$5" and the like are not variables and stay as they are.
_VARIABLE = re.compile(r"\$(?=[A-Z_])")


def _instant(value: str) -> datetime | None:
    value = value.strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def header(text: str, *, changed: str, released: str) -> str:
    """The highlights to put above the notes, or "" when there are none or they are stale."""
    body = _COMMENT.sub("", text).strip()
    if not body:
        return ""
    changed_at, released_at = _instant(changed), _instant(released)
    if changed_at and released_at and changed_at <= released_at:
        return ""
    return _VARIABLE.sub("&#36;", body)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="the highlights file")
    parser.add_argument("--changed", default="", help="date of the last commit that changed the file")
    parser.add_argument("--released", default="", help="publish date of the latest vX.Y.Z release")
    args = parser.parse_args(argv)
    try:
        text = args.path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return 0
    out = header(text, changed=args.changed, released=args.released)
    if out:
        sys.stdout.write(out + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
