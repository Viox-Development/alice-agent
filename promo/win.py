"""Pictures of ALICE on a real Windows desktop at 1920 x 1080: she points at a control in Windows' own Settings, and she draws in Paint."""
import os, subprocess, sys, threading, time, traceback
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import pointer_windows as pw
os.environ["ALICE_LANG"] = "en"
OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)


def grab(name):
    from PIL import ImageGrab
    ImageGrab.grab().save(OUT / f"{name}.png", optimize=True)


def quiet_desk():
    import win32con, win32gui
    def each(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) in ("CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass"):
            win32gui.ShowWindow(h, win32con.SW_MINIMIZE)
    win32gui.EnumWindows(each, None)


def guide(c):
    import pyautogui, win32con, win32gui
    from pywinauto import Desktop
    from alice.hud.companion import ALICE
    pyautogui.FAILSAFE = False
    for uri, wants, label, words, name in [
        ("ms-settings:display", ["Scale"], "Click here", "Scale is right here. Pick 125% and everything gets bigger.", "scale"),
        ("ms-settings:personalization-colors", ["Choose your mode"], "Click here", "This is the one. Open it and choose Dark.", "dark-mode"),
        ("ms-settings:mousetouchpad", ["Mouse pointer speed", "Mouse"], "Drag this", "This slider sets how fast the pointer moves.", "mouse"),
    ]:
        try:
            os.startfile(uri)
            time.sleep(7)
            win = Desktop(backend="uia").window(title="Settings", found_index=0)
            win32gui.ShowWindow(win.handle, win32con.SW_MAXIMIZE)
            time.sleep(2)
            quiet_desk()
            every = [(d.window_text(), d.element_info.control_type, d.rectangle()) for d in win.descendants()]
            (OUT / f"{name}-names.txt").write_text("\n".join(f"{k} | {t} | {r}" for t, k, r in every if t), encoding="utf-8")
            hit = next(((t, k, r) for w in wants for k0 in ("ComboBox", "Slider", "Button", "Group", "Text") for t, k, r in every if t == w and k == k0 and r.width() > 0), None)
            grab(f"{name}-0")
            if not hit:
                c.say(f"{name}: no control"); continue
            r = hit[2]
            W, H = pyautogui.size()
            box = [r.top / H * 1000, r.left / W * 1000, r.bottom / H * 1000, r.right / W * 1000]
            pyautogui.moveTo(r.left - 260, r.bottom + 150)
            c.draw({"shape": "circle", "box": box, "name": hit[0], "text": label})
            time.sleep(1.2); grab(f"{name}-1-ring")
            ALICE.wipe(); time.sleep(.5)
            c.draw({"shape": "point", "box": box, "name": hit[0]})
            ALICE.say(c.cfg, words, final=True)
            time.sleep(1.2); grab(f"{name}-2-words")
            ALICE.wipe(); time.sleep(.4)
            c.draw({"shape": "circle", "box": box, "name": hit[0]})
            ALICE.say(c.cfg, words, final=True)
            time.sleep(1.2); grab(f"{name}-3-both")
            ALICE.wipe()
        except Exception:
            c.say(name + ": " + traceback.format_exc()[-700:])
    subprocess.run(["taskkill", "/F", "/IM", "SystemSettings.exe"], capture_output=True)


def paint(c):
    import pygetwindow as gw
    from PIL import ImageGrab
    from alice.config import load_config
    from alice.modes import drive
    from alice.tools.base import ToolContext
    from alice.tools.hands import the_screen
    from alice.tools.sketch import Sketch
    from sketch_check import COLOURS
    ctx = ToolContext(cwd=Path.cwd(), config=load_config(), state={"agent": SimpleNamespace(cancel=threading.Event())})
    screen, _ = the_screen()
    subprocess.Popen([str(Path(os.environ.get("SystemRoot", "C:/Windows"), "System32", "mspaint.exe"))])
    end = time.monotonic() + 20
    while not (found := [w for w in gw.getAllWindows() if "Paint" in w.title and w.width > 200]) and time.monotonic() < end:
        time.sleep(.3)
    w = found[0]; time.sleep(1.5)
    w.moveTo(0, 0); w.resizeTo(screen.width, screen.height - 48); w.activate(); time.sleep(1.5)
    quiet_desk(); time.sleep(.5)
    im = ImageGrab.grab().convert("RGB"); x0, y0 = w.left + 14, w.top + 153
    x, y = x0, y0
    while x < screen.width - 30 and im.getpixel((x, y0 + 40)) == (255, 255, 255): x += 1
    while y < screen.height - 90 and im.getpixel((x0 + 40, y)) == (255, 255, 255): y += 1
    c.say(f"paper {x0},{y0} to {x},{y}")
    abs_pt = lambda x, y: [round((y - screen.top) / screen.height * 1000, 1), round((x - screen.left) / screen.width * 1000, 1)]
    pt = lambda a, b: abs_pt(w.left + a, w.top + b)
    colours = [{"colour": col, "at": pt(752 + 22 * (n % 10), 70 + 22 * (n // 10))} for n, col in enumerate(COLOURS)]
    stop = threading.Event()
    def watch():
        n = 0
        while not stop.wait(3):
            if n < 14: ImageGrab.grab().save(OUT / f"paint-{n:02}.png", optimize=True)
            n += 1
    import imageio_ffmpeg
    rec = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "gdigrab", "-framerate", "25", "-draw_mouse", "1",
                            "-offset_x", "0", "-offset_y", "0", "-video_size", "1560x780", "-i", "desktop", "-c:v", "libx264", "-preset", "veryfast",
                            "-crf", "20", "-pix_fmt", "yuv420p", str(OUT / "cat.mp4")], stdin=subprocess.PIPE)
    time.sleep(1.5)
    drive.monitor.reset()
    t = time.monotonic()
    svg = (ROOT / "scripts/sketches/cat.svg").read_text(encoding="utf-8")
    res = Sketch().run(ctx, svg=svg, box=[*abs_pt(x0 + 10, y0 + 6), *abs_pt(x - 10, y - 10)], colours=colours, pen={"at": pt(343, 78)}, bucket={"at": pt(276, 79)})
    c.say(f"cat {time.monotonic() - t:.1f} s: {' '.join(res.text.split())[:300]}")
    time.sleep(2); rec.communicate(b'q', timeout=30); grab("paint-done")


c = pw.Check(OUT, 100) if hasattr(pw, "Check") else None
try:
    from alice.tools.computer import _dpi_aware
    _dpi_aware()
    c.say(f"scale {pw.set_scale(100)}")
    quiet_desk(); time.sleep(1); grab("desk")
    c.open_hud()
    if 'guide' in sys.argv: guide(c)
    c.close_hud()
    paint(c)
except Exception:
    print(traceback.format_exc())
(OUT / "report.txt").write_text("\n".join(c.lines), encoding="utf-8")
sys.stdout.flush(); os._exit(0)
