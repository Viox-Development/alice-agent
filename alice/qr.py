"""QR codes (segno, pure Python)."""

from __future__ import annotations

import segno


def modules(text: str) -> list[str]:
    """The code as rows of "1" (dark) and "0", with its quiet zone, for a page that draws it itself."""
    code = segno.make(text, micro=False, error="m")
    return ["".join("1" if m else "0" for m in row) for row in code.matrix_iter(border=2)]


def svg(text: str) -> str:
    rows = modules(text)
    n = len(rows)
    dark = "".join(f"M{x} {y}h1v1h-1z" for y, row in enumerate(rows) for x, on in enumerate(row) if on == "1")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges">'
            f'<path fill="#fff" d="M0 0h{n}v{n}H0z"/><path fill="#000" d="{dark}"/></svg>')
