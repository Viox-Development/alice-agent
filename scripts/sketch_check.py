"""Draws whole pictures with ALICE's `sketch` tool on a real desktop, in Windows' own Paint and on a page in a browser (#1740).

    python scripts/sketch_check.py out/

The pictures in scripts/sketches/ are as different as people's wishes: an animal, a machine, a face, a landscape, a diagram,
handwriting. They were written by a model that was given the tool's own text and nothing else, not by the live model ALICE
uses: this says whether what a model writes gets onto the canvas, not how well that model draws. Look at the pictures.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

COLOURS = ["#000000", "#7f7f7f", "#880015", "#ed1c24", "#ff7f27", "#fff200", "#22b14c", "#00a2e8", "#3f48cc", "#a349a4",
           "#ffffff", "#c3c3c3", "#b97a57", "#ffaec9", "#ffc90e", "#efe4b0", "#b5e61d", "#99d9ea", "#7092be", "#c8bfe7"]

# A drawing page as many have it: a soft pen, colours, no bucket. ctrl+z takes the last line back
PAGE = """<!doctype html><meta charset=utf-8><title>Board</title><style>*{margin:0;user-select:none}body{padding:8px;background:#e8eaf0}
#p{display:flex;gap:6px;margin-bottom:8px}#p button{width:26px;height:26px;border:1px solid #999;border-radius:50%}canvas{background:#fff;border:1px solid #888}</style>
<div id=p></div><canvas id=c width=900 height=520></canvas><script>
const tell = o => fetch('/ev', {method: 'POST', body: JSON.stringify(o)}), q = c.getContext('2d'); let colour = '#000', on = null, lines = [];
addEventListener('mousemove', e => tell({ev: 'at', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio}), {once: true});
for (const v of COLOURS) {const b = document.createElement('button'); b.style.background = v; b.onclick = () => {colour = v; b.blur()}; p.append(b)}
function draw() {q.clearRect(0, 0, 900, 520); for (const l of lines) line(l)}
function line(l) {q.strokeStyle = l.v; q.lineWidth = 4; q.lineCap = q.lineJoin = 'round'; q.beginPath(); q.moveTo(...l.p[0]); for (const t of l.p) q.lineTo(...t); q.stroke()}
c.onpointerdown = e => {c.setPointerCapture(e.pointerId); on = {v: colour, p: [[e.offsetX, e.offsetY]]}; lines.push(on); line(on)};
c.onpointermove = e => {if (on) {on.p.push([e.offsetX, e.offsetY]); line({v: on.v, p: on.p.slice(-2)})}};
c.onpointerup = () => {on = null};
addEventListener('keydown', e => {if (e.ctrlKey && e.key == 'z') {lines.pop(); draw()} if (e.key == 'n') {lines = []; draw()}});
tell({ev: 'up'});
</script>"""


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ALICE_HOME", str(out.resolve().parent / "alice-home"))
    from alice.config import load_config
    from alice.modes import drive
    from alice.reflex.close_up import capture
    from alice.tools.base import ToolContext, ToolError
    from alice.tools.computer import press_keys
    from alice.tools.hands import the_screen
    from alice.tools.sketch import Sketch

    cancel = threading.Event()
    ctx = ToolContext(cwd=Path.cwd(), config=load_config(), state={"agent": SimpleNamespace(cancel=cancel)})
    screen, _n = the_screen()
    bad: list[str] = []

    def check(what: str, ok: bool, told: str = "") -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {what}: {told}", flush=True)
        if not ok:
            bad.append(what)

    def pt(x: float, y: float) -> list[float]:
        return [round((y - screen.top) / screen.height * 1000, 1), round((x - screen.left) / screen.width * 1000, 1)]

    def shot(name: str) -> None:
        capture(screen).save(out / f"{name}.png")

    def draw(where: str, name: str, most: float = 95, **args: Any) -> str:
        drive.monitor.reset()
        svg = (Path(__file__).parent / "sketches" / f"{name}.svg").read_text(encoding="utf-8")
        began = time.monotonic()
        try:
            res = Sketch().run(ctx, svg=svg, **args)
        except ToolError as e:
            shot(f"{where}-{name}")
            check(f"{where}: {name}", False, str(e))
            return str(e)
        took = time.monotonic() - began
        (out / f"{where}-{name}.jpg").write_bytes(base64.b64decode(res.images[0]))
        said = res.text.split("RESULT")[0]
        done = ctx.state["sketch"]
        check(f"{where}: {name}", res.text.startswith("done:") and "NOT " not in said and took < most, f"{' '.join(said.split())}; {took:.1f} s, a pen of {done.pen:.1f} px, "
              f"{done.paces[done.at]}, drawn again: {done.again_for}")
        return res.text

    def stop(where: str, **args: Any) -> None:
        at: list[float] = []
        timer = threading.Timer(3.0, lambda: (at.append(time.monotonic()), cancel.set()))
        timer.start()
        drive.monitor.reset()
        svg = (Path(__file__).parent / "sketches" / "flowchart.svg").read_text(encoding="utf-8")
        try:
            Sketch().run(ctx, svg=svg, **args)
            check(f"{where}: stop", False, "it was finished before")
        except ToolError as e:
            took = time.monotonic() - at[0] if at else 99.0
            check(f"{where}: stop", took < 0.5 and "stopped" in str(e), f"{took:.2f} s after it; {str(e).splitlines()[-1]}")
        finally:
            timer.cancel()
            cancel.clear()

    # ------------------------------------------------------------------ Windows' own Paint
    exe = Path(os.environ.get("SystemRoot", "C:/Windows"), "System32", "mspaint.exe")
    if exe.exists():
        import pygetwindow as gw

        subprocess.Popen([str(exe)])
        end = time.monotonic() + 20
        while not (found := [w for w in gw.getAllWindows() if "Paint" in w.title and w.width > 200]) and time.monotonic() < end:
            time.sleep(0.3)
        w = found[0]
        time.sleep(1.5)
        w.moveTo(0, 0)
        w.resizeTo(screen.width, screen.height - 48)
        w.activate()
        time.sleep(1)
        shot("paint-open")

        def at(x: float, y: float) -> list[float]:
            """A place of the ribbon, from the window's corner."""
            return pt(w.left + x, w.top + y)
        colours = [{"colour": c, "at": at(752 + 22 * (n % 10), 70 + 22 * (n // 10))} for n, c in enumerate(COLOURS)]
        paper = [*at(14, 153), *at(626, 611)]
        brush, pencil, bucket = {"at": at(343, 78)}, {"at": at(252, 79)}, {"at": at(276, 79)}

        def empty() -> None:
            drive.monitor.reset()
            press_keys("ctrl+a")
            time.sleep(0.2)
            press_keys("delete")
            time.sleep(0.3)

        for name in ("cat", "bicycle", "face", "house", "flowchart", "handwriting", "horse"):
            draw("paint", name, box=paper, colours=colours, pen=brush, bucket=bucket)
            shot(f"paint-{name}-screen") if name == "cat" else None
            empty()
        draw("pencil", "house", box=paper, colours=colours, pen=pencil, bucket=bucket)
        empty()
        draw("before", "horse", box=paper, colours=colours, pen=brush, bucket=bucket)
        draw("instead", "cat", box=paper, colours=colours, pen=brush, bucket=bucket, instead=True)
        empty()
        stop("paint", box=paper, colours=colours, pen=brush, bucket=bucket)
        subprocess.run(["taskkill", "/f", "/im", "mspaint.exe"], capture_output=True, check=False)
    else:
        print("skip Paint: it is not on this computer", flush=True)

    # ------------------------------------------------------------------ a page
    import json

    from job_check import Page

    page = Page(PAGE.replace("of COLOURS)", f"of {json.dumps(COLOURS)})"))

    def on(x: float, y: float) -> list[float]:
        return pt((page.left + x) * page.k, (page.top + y) * page.k)
    shot("page-open")
    colours = [{"colour": c, "at": on(21 + 32 * n, 21)} for n, c in enumerate(COLOURS)]
    board = [*on(9, 43), *on(870, 555)]
    for name in ("cat", "bicycle", "flowchart"):
        draw("page", name, box=board, colours=colours)
        press_keys("n")
        time.sleep(0.3)
    print(f"{len(bad)} failed: {', '.join(bad)}" if bad else "all of it", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    code = main(Path(sys.argv[1] if len(sys.argv) > 1 else "sketches"))
    sys.stdout.flush()
    os._exit(code)
