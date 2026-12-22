"""Records ALICE's `sketch` tool drawing in Windows' own Paint, in real time. The strokes come from scripts/sketches/*.svg, written
beforehand by a model; the mouse, Paint and the timing are real. Based on scripts/sketch_check.py."""
import os, subprocess, sys, threading, time
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ALICE_HOME", str(out.resolve().parent / "alice-home"))
    import imageio_ffmpeg
    import pygetwindow as gw
    from alice.config import load_config
    from alice.modes import drive
    from alice.tools.base import ToolContext
    from alice.tools.computer import press_keys
    from alice.tools.hands import the_screen
    from alice.tools.sketch import Sketch
    from sketch_check import COLOURS
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    ctx = ToolContext(cwd=Path.cwd(), config=load_config(), state={"agent": SimpleNamespace(cancel=threading.Event())})
    screen, _n = the_screen()
    subprocess.Popen([str(Path(os.environ.get("SystemRoot", "C:/Windows"), "System32", "mspaint.exe"))])
    end = time.monotonic() + 20
    while not (found := [w for w in gw.getAllWindows() if "Paint" in w.title and w.width > 200]) and time.monotonic() < end:
        time.sleep(0.3)
    w = found[0]
    time.sleep(1.5)
    w.moveTo(0, 0)
    w.resizeTo(screen.width, screen.height - 48)
    w.activate()
    time.sleep(1)

    def pt(x, y):
        return [round((w.top + y - screen.top) / screen.height * 1000, 1), round((w.left + x - screen.left) / screen.width * 1000, 1)]
    colours = [{"colour": c, "at": pt(752 + 22 * (n % 10), 70 + 22 * (n // 10))} for n, c in enumerate(COLOURS)]
    paper = [*pt(14, 153), *pt(626, 611)]
    brush, bucket = {"at": pt(343, 78)}, {"at": pt(276, 79)}
    for name in ("house", "cat"):
        rec = subprocess.Popen([ff, "-y", "-loglevel", "error", "-f", "gdigrab", "-framerate", "20", "-draw_mouse", "1", "-i", "desktop",
                                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", str(out / f"{name}.mp4")],
                               stdin=subprocess.PIPE)
        time.sleep(1.5)
        drive.monitor.reset()
        t = time.monotonic()
        svg = (Path("scripts/sketches") / f"{name}.svg").read_text(encoding="utf-8")
        res = Sketch().run(ctx, svg=svg, box=paper, colours=colours, pen=brush, bucket=bucket)
        line = f"{name}: {time.monotonic() - t:.1f} s; {' '.join(res.text.split())[:300]}"
        print(line, flush=True)
        (out / f"{name}.txt").write_text(line, encoding="utf-8")
        time.sleep(2)
        rec.communicate(b"q", timeout=30)
        press_keys("ctrl+a"); time.sleep(0.2); press_keys("delete"); time.sleep(0.5)
    return 0


if __name__ == "__main__":
    code = main(Path(sys.argv[1]))
    sys.stdout.flush()
    os._exit(code)
