"""ALICE's pointer, her words beside it and her drawings on a real Windows desktop (.github/workflows/pointer-windows.yml).

    python scripts/pointer_windows.py OUT_FOLDER [SCALE]

SCALE: 125 or 150, as chosen in Windows' display settings; the screen is made 1920 x 1080 first.

A small window of ordinary Windows controls is opened, once light and once dark, and ALICE draws on it the way the live
model does: through the `draw` tool, with boxes that are a few pixels off. Then the real mouse is used on it. Checked:

- each mark lands on the control that was meant, goes along when the list is scrolled, and goes away with it;
- a click goes through the drawing to the button under it, and the window keeps the focus;
- the words of a live answer stand beside the pointer, go on page after page and end by themselves;
- "sil" leaves nothing behind;
- none of it is in ALICE's own screenshots;
- on the widest screen this computer offers, in a real browser with many tabs: the tab that was named gets the mark though the
  box is a whole tab off, and a click goes to it;
- how long it takes from the first word to the first pixel, and what the HUD costs while nothing moves;
- her own mouse and keyboard click and type in a WPF text field, and the user's window stays in front all the while (#1846).

The HUD keeps itself out of every screenshot, so for the pictures in OUT_FOLDER one is started that does not; the last
part uses an ordinary one. No model and no account is used. Exits with 1 when a check fails."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.temp_folders import clear, script_folder  # noqa: E402

HOME = script_folder("alice-pointer-")
os.environ.update(ALICE_HOME=str(HOME), ALICE_KASA="0", ALICE_LANG="tr")

PORT = 41277
FORM = r"""
param($Dark, $Log)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'
[void][W.U]::SetProcessDPIAware()
$back = if ($Dark -eq '2') { [Drawing.Color]::FromArgb(60,130,240) } elseif ($Dark -eq '1') { [Drawing.Color]::FromArgb(24,24,28) } else { [Drawing.Color]::White }
$ink = if ($Dark -ne '0') { [Drawing.Color]::Gainsboro } else { [Drawing.Color]::FromArgb(30,30,30) }
$f = New-Object Windows.Forms.Form
$f.Text = 'ALICE deneme penceresi'; $f.StartPosition = 'Manual'; $f.Location = '30,30'; $f.Size = '940,680'
$f.BackColor = $back; $f.ForeColor = $ink; $f.Font = New-Object Drawing.Font('Segoe UI', 11)
function Btn($parent, $text, $x, $y) {
  $b = New-Object Windows.Forms.Button; $b.Text = $text; $b.Name = $text; $b.Location = "$x,$y"; $b.Size = '130,36'; $b.FlatStyle = 'Flat'
  $b.Add_Click({ Add-Content -Path $Log -Value $this.Text -Encoding UTF8 }); $parent.Controls.Add($b) }
Btn $f 'Kaydet' 640 24; Btn $f 'Paylaş' 780 24; Btn $f 'Sil' 500 24
$p = New-Object Windows.Forms.Panel; $p.Location = '20,90'; $p.Size = '880,530'; $p.AutoScroll = $true; $p.BackColor = $back
for ($i = 1; $i -le 30; $i++) {
  $l = New-Object Windows.Forms.Label; $l.Text = "Satır $i, burada sıradan bir yazı duruyor"; $l.Location = "20,$(20 + $i * 48)"; $l.Size = '420,28'
  $p.Controls.Add($l); Btn $p "Seç $i" 480 (14 + $i * 48) }
$f.Controls.Add($p)
$f.Add_Shown({ $f.Activate(); Set-Content -Path "$Log.ready" -Value 1 })
[void]$f.ShowDialog()
"""

# Two text fields as programs in WPF have them
FIELDS = r"""
Add-Type -AssemblyName PresentationFramework
[xml]$x = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" Title="ALICE WPF" Width="420" Height="260" Left="990" Top="60">
<StackPanel><TextBox Height="40"/><TextBox Height="60" AcceptsReturn="True"/></StackPanel></Window>
'@
[void][Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $x)).ShowDialog()
"""


def until(what: Callable[[], Any], seconds: float, why: str) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(0.02)
    raise TimeoutError(why)


def taken() -> bool:
    """Has a HUD the port? Looked up, not tried: trying takes the port for a moment, and ALICE herself is looking too."""
    import psutil

    return any(c.laddr and c.laddr.port == PORT for c in psutil.net_connections(kind="udp4"))


def displays() -> list[str]:
    import win32api

    out = []
    for m, _dc, box in win32api.EnumDisplayMonitors():
        out.append(f"{win32api.GetMonitorInfo(m)['Device']} {box} {dpi_of(int(m))} dpi")
    for i in range(16):
        try:
            d = win32api.EnumDisplayDevices(None, i)
        except Exception:  # noqa: BLE001 - that was the last one
            break
        out.append(f"adapter {d.DeviceName} {d.DeviceString} flags {d.StateFlags:#x}")
    return out


def dpi_of(monitor: int) -> int:
    import ctypes

    x, y = ctypes.c_uint(), ctypes.c_uint()
    ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(monitor), 0, ctypes.byref(x), ctypes.byref(y))
    return int(x.value)


def set_scale(percent: int) -> int:
    """The display's scale, as Settings > Display > Scale sets it, without signing out. What it is afterwards."""
    import ctypes
    import struct

    import win32api
    import win32con

    mode = win32api.EnumDisplaySettings(None, win32con.ENUM_CURRENT_SETTINGS)
    mode.PelsWidth, mode.PelsHeight = 1920, 1080
    mode.Fields = win32con.DM_PELSWIDTH | win32con.DM_PELSHEIGHT
    win32api.ChangeDisplaySettings(mode, 0)
    time.sleep(1)
    u = ctypes.windll.user32
    paths, modes = ctypes.c_uint32(), ctypes.c_uint32()
    u.GetDisplayConfigBufferSizes(2, ctypes.byref(paths), ctypes.byref(modes))
    p, m = ctypes.create_string_buffer(72 * paths.value), ctypes.create_string_buffer(64 * modes.value)
    if u.QueryDisplayConfig(2, ctypes.byref(paths), p, ctypes.byref(modes), m, None):
        raise OSError("the display's settings can't be read")
    source = p.raw[:12]  # adapter and id of the first path's source
    got = ctypes.create_string_buffer(struct.pack("<iI", -3, 32) + source + bytes(12), 32)
    if u.DisplayConfigGetDeviceInfo(got):
        raise OSError("the scale can't be read")
    least, _now, most = struct.unpack("<iii", got.raw[20:])
    steps = [100, 125, 150, 175, 200, 225, 250, 300, 350]
    want = min(most, max(least, steps.index(percent) + least))  # counted from the scale Windows recommends
    code = u.DisplayConfigSetDeviceInfo(ctypes.create_string_buffer(struct.pack("<iI", -4, 24) + source + struct.pack("<i", want), 24))
    time.sleep(2)
    if code:
        raise OSError(f"the scale can't be set ({code}); it may go from {least} to {most}")
    return round(dpi_of(int(win32api.MonitorFromPoint((0, 0), 1))) / 0.96)


def widest() -> tuple[int, int]:
    """The widest picture this display offers, up to the 3440x1440 of a wide monitor."""
    import win32api
    import win32con

    sizes, i = set(), 0
    while True:
        try:
            m = win32api.EnumDisplaySettings(None, i)
        except Exception:  # noqa: BLE001 - that was the last one
            break
        sizes.add((m.PelsWidth, m.PelsHeight))
        i += 1
    for w, h in sorted((s for s in sizes if s[0] <= 3440), key=lambda s: (s[0] / s[1] > 2, s[0]), reverse=True):
        mode = win32api.EnumDisplaySettings(None, win32con.ENUM_CURRENT_SETTINGS)
        mode.PelsWidth, mode.PelsHeight = w, h
        mode.Fields = win32con.DM_PELSWIDTH | win32con.DM_PELSHEIGHT
        if win32api.ChangeDisplaySettings(mode, 0) == 0:
            break
    time.sleep(1.5)
    return win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)


def windows_of(pids: set[int]) -> int:
    """How many windows of these processes are on the screen."""
    import win32gui
    import win32process

    found: list[int] = []
    win32gui.EnumWindows(lambda h, _: found.append(h) if win32gui.IsWindowVisible(h)
                         and win32process.GetWindowThreadProcessId(h)[1] in pids else None, None)
    return len(found)


class Check:
    def __init__(self, out: Path, scale: int = 100) -> None:
        self.scale = scale
        self.out, self.lines, self.failed = out, [], False
        self.form: subprocess.Popen[bytes] | None = None
        self.hud: subprocess.Popen[bytes] | None = None
        self.log = HOME / "clicks.txt"
        self.cfg = SimpleNamespace(data={"hud": {"port": PORT, "start_for_guide": True}})
        self.ctx = SimpleNamespace(config=self.cfg, state={})

    def say(self, line: str) -> None:
        print(line, flush=True)
        self.lines.append(line)

    def expect(self, ok: Any, line: str) -> None:
        self.failed |= not ok
        self.say(("ok   " if ok else "FAIL ") + line)

    # -------------------------------------------------------------- the pieces
    def open_form(self, look: str) -> None:
        script = HOME / "form.ps1"
        script.write_text(FORM, encoding="utf-8-sig")
        ready = Path(f"{self.log}.ready")
        ready.unlink(missing_ok=True)
        self.log.write_text("", encoding="utf-8")
        self.form = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-WindowStyle", "Hidden",  # noqa: S603, S607
                                      "-File", str(script), {"light": "0", "dark": "1", "blue": "2"}[look], str(self.log)])
        until(ready.exists, 60, "the window did not open")
        time.sleep(1.0)
        from pywinauto import Desktop

        self.win = Desktop(backend="uia").window(title="ALICE deneme penceresi")
        self.win.set_focus()

    def form_state(self) -> str:
        """Is it still there, and does it answer? One that doesn't for 5 s gets a second window of the same name from Windows."""
        try:
            import ctypes

            import win32gui
            import win32process

            found: list[int] = []
            win32gui.EnumWindows(lambda h, _: found.append(h) if win32gui.GetWindowText(h) == "ALICE deneme penceresi" else None, None)
            said = [f"{win32gui.GetClassName(h)} pid {win32process.GetWindowThreadProcessId(h)[1]} hung {bool(ctypes.windll.user32.IsHungAppWindow(h))}"
                    for h in found]
            return f"process {self.form and self.form.pid} ended {self.form and self.form.poll()}; {said or 'no window'}"
        except Exception as e:  # noqa: BLE001 - only told
            return f"not known ({e})"

    def close_form(self) -> None:
        if self.form is not None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.form.pid)], capture_output=True)  # noqa: S603, S607
            self.form = None
            time.sleep(0.5)

    def open_hud(self) -> None:
        """One that can be photographed, on the port ALICE looks at first."""
        code = ("from alice.hud import window; window.Win32.exclude_from_capture = lambda s, h: True; "
                f"import sys; sys.exit(window.run({PORT}, {{'opacity': 0.95}}))")
        self.hud = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT)  # noqa: S603
        until(taken, 30, "the HUD did not start")

    def close_hud(self) -> None:
        if self.hud is not None:
            self.hud.kill()
            self.hud.wait(10)
            self.hud = None

    def rect(self, name: str) -> tuple[int, int, int, int]:
        r = self.win.child_window(title=name, control_type="Button").rectangle()
        return r.left, r.top, r.right, r.bottom

    def box(self, name: str, off: int = 5) -> list[float]:
        """What a model would say: thousandths, and a few pixels off."""
        from alice.tools.imaging import screen_capture

        with screen_capture() as sct:
            m = sct.monitors[1]
        l, t, r, b = self.rect(name)
        return [(t - off - m["top"]) / m["height"] * 1000, (l + off - m["left"]) / m["width"] * 1000,
                (b + 2 - m["top"]) / m["height"] * 1000, (r + off - m["left"]) / m["width"] * 1000]

    def draw(self, *marks: dict[str, Any], **kw: Any) -> str:
        from alice.tools.drawtool import Draw

        t0 = time.monotonic()
        res = Draw().run(self.ctx, marks=list(marks) or None, **kw)
        self.say(f"     draw {[m['shape'] for m in marks]} {1000 * (time.monotonic() - t0):.0f} ms: {res.text}")
        return res.text

    def grab(self) -> Any:
        from PIL import ImageGrab

        return ImageGrab.grab()

    def shot(self, name: str) -> None:
        self.grab().save(self.out / f"{name}.png")

    @staticmethod
    def differs(a: Any, b: Any, box: tuple[int, int, int, int] | None = None) -> int:
        from PIL import ImageChops

        d = ImageChops.difference(a.convert("RGB"), b.convert("RGB")).convert("L").point(lambda v: 255 if v > 24 else 0)
        # without a box: all but the taskbar, whose clock went on a minute between two pictures
        d = d.crop(box or (0, 0, d.width, round(d.height * 0.93)))
        return d.histogram()[255]

    # -------------------------------------------------------------- the checks
    def drawings(self, look: str) -> None:
        import pyautogui

        from alice.hud.companion import ALICE

        pyautogui.FAILSAFE = False
        pyautogui.moveTo(300, 560)
        time.sleep(0.3)
        clean = self.grab()
        text = self.draw({"shape": "circle", "box": self.box("Kaydet"), "text": "Buraya bas"},
                         {"shape": "number", "box": self.box("Paylaş"), "text": "2"},
                         {"shape": "arrow", "box": self.box("Seç 3")},
                         {"shape": "note", "box": self.box("Seç 5"), "text": "Sırayla:\n[x] Satırı seç\n[ ] Kaydet'e bas\n[ ] Paylaş"})
        self.expect('circle on "Kaydet"' in text and 'number on "Paylaş"' in text and 'arrow on "Seç 3"' in text,
                    f"{look}: a box that is a few pixels off lands on the button that was meant")
        self.draw({"shape": "highlight", "box": self.box("Seç 8", 0)}, {"shape": "pen", "points": [[620, 60], [600, 90], [640, 130], [605, 170], [630, 215]]})
        time.sleep(0.8)
        self.shot(f"{look}-1-drawings")

        front = self._front()
        l, t, r, b = self.rect("Kaydet")
        pyautogui.click((l + r) // 2, (t + b) // 2)
        until(lambda: "Kaydet" in self.log.read_text(encoding="utf-8-sig"), 3, "the click did not reach the button")
        self.expect(self._front() == front, f"{look}: a click goes through the circle to the button, and the window keeps the focus")

        ring = next(m for m in ALICE.follower.marks.values() if m.name == "Seç 3")
        before = self.rect("Seç 3")
        pyautogui.moveTo(300, 400)
        pyautogui.scroll(-120)
        time.sleep(0.6)
        after = self.rect("Seç 3")
        self.expect(after[1] != before[1] and abs(ring.rect[1] - after[1]) <= 2,
                    f"{look}: scrolled {after[1] - before[1]} px, and the arrow went along ({ring.rect[1] - before[1]:.0f} px)")
        self.shot(f"{look}-2-scrolled")
        for _ in range(12):
            pyautogui.scroll(-120)
        time.sleep(0.8)
        names = [m.name for m in ALICE.follower.marks.values()]
        self.expect("Seç 3" not in names and "Kaydet" in names, f"{look}: scrolled out of sight its mark is gone, the others stay ({names})")
        self.shot(f"{look}-3-scrolled-away")
        ALICE.wipe()
        for _ in range(14):
            pyautogui.scroll(120)
        pyautogui.moveTo(300, 560)
        time.sleep(0.8)
        self.expect(self.differs(clean, self.grab(), (30, 30, 960, 120)) < 400 and not ALICE.drawn, f"{look}: wiped, nothing is left")

    @staticmethod
    def _front() -> int:
        import ctypes

        return int(ctypes.windll.user32.GetForegroundWindow())

    def words(self, look: str) -> None:
        import pyautogui

        from alice.hud.companion import ALICE

        pyautogui.moveTo(300, 330)
        time.sleep(0.2)
        clean = self.grab()
        ALICE.heard(self.cfg)
        time.sleep(1.2)
        self.shot(f"{look}-4-thinking")
        ALICE.quiet()
        until(lambda: self.differs(clean, self.grab()) < 60, 3, "the dots stayed")
        time.sleep(0.3)
        t0 = time.monotonic()
        ALICE.say(self.cfg, "Merhaba! Buradayım, ne yapalım?", final=True)
        until(lambda: self.differs(clean, self.grab()) > 300, 3, "no words")
        first = time.monotonic() - t0
        self.expect(first < 0.4, f"{look}: from the first word to the first pixel {1000 * first:.0f} ms (a screenshot takes part of it)")
        time.sleep(0.5)
        self.shot(f"{look}-5-hello")
        until(lambda: self.differs(clean, self.grab()) < 60, 6, "the words stayed")
        self.say(f"ok   {look}: read, they went away by themselves after {time.monotonic() - t0:.1f} s")
        self.draw({"shape": "point", "box": self.box("Paylaş")})
        answer = ("Paylaş düğmesi burada. Basınca kiminle paylaşacağını sorar, kişiyi seçip Gönder dersen dosya ona gider. "
                  "İstersen önce Kaydet'e bas, yoksa son değişikliklerin karşı tarafa gitmez. Bir de unutma, paylaştığın kişi dosyayı değiştirebilir.")
        for n in range(6, len(answer), 6):
            ALICE.say(self.cfg, answer[:n])
            time.sleep(0.05)
        ALICE.say(self.cfg, answer, final=True)
        self.shot(f"{look}-6-at-the-button")
        time.sleep(8)
        self.shot(f"{look}-7-second-page")
        ALICE.wipe()
        pyautogui.moveTo(*[v - 12 for v in pyautogui.size()])
        time.sleep(0.4)
        ALICE.say(self.cfg, "Köşede de kesilmiyor, öbür yana geçiyor.", final=True)
        time.sleep(0.9)
        self.shot(f"{look}-8-corner")
        ALICE.wipe()
        time.sleep(0.4)

    def written(self, look: str) -> None:
        """A note, a label and Guide's sentence are written letter by letter; with Windows' animations off they are there."""
        import ctypes

        import pyautogui
        from PIL import Image

        from alice.hud import client
        from alice.hud.companion import ALICE

        def film(name: str) -> list[Any]:
            seen, t0 = [], time.monotonic()
            self.draw({"shape": "circle", "box": self.box("Kaydet"), "text": "Buraya basınca dosyan kaydolur"},
                      {"shape": "note", "box": self.box("Seç 5"), "text": "Nasıl kaydedilir\n1. Dosya menüsünü aç\n2. Farklı kaydet'e bas\n[x] Klasörü seç\n- Adını yaz: Şığ, İnce, Güz"})
            client.show("label", id="guide:label", ttl=9, text="Önce Kaydet düğmesine bas, sonra klasörü seç ve adını yaz", icon="cursor",
                        severity="info", label_size="normal", label_bg="light", tint="aqua")
            while time.monotonic() - t0 < 2.4:
                seen.append(self.grab().convert("RGB"))
            some = [seen[round(i * (len(seen) - 1) / 8)] for i in range(9)]
            w, h = some[0].width // 2, some[0].height // 2
            sheet = Image.new("RGB", (w * 3, h * 3))
            for i, p in enumerate(some):
                sheet.paste(p.resize((w, h)), (i % 3 * w, i // 3 * h))
            sheet.save(self.out / f"{look}-9-{name}.png")
            return seen

        pyautogui.moveTo(300, 560)
        time.sleep(0.3)
        clean = self.grab()
        user32 = ctypes.windll.user32
        user32.SystemParametersInfoW(0x1043, 0, ctypes.c_void_p(1), 0)  # SPI_SETCLIENTAREAANIMATION: a server has them off
        time.sleep(1.2)
        seen = film("written")
        last = seen[-1]
        ways = [self.differs(p, last) for p in seen]
        self.expect(sum(a > b + 20 for a, b in zip(ways, ways[1:])) >= 3 and self.differs(clean, last) > 3000,
                    f"{look}: the words come one after the other ({len(seen)} pictures, still missing in each: {ways[:12]})")
        ALICE.wipe()
        time.sleep(0.6)
        self.expect(self.differs(clean, self.grab(), (30, 30, 960, 120)) < 400, f"{look}: wiped, nothing written is left")
        user32.SystemParametersInfoW(0x1043, 0, ctypes.c_void_p(0), 0)
        time.sleep(1.2)
        seen = film("animations-off")
        ALICE.wipe()
        user32.SystemParametersInfoW(0x1043, 0, ctypes.c_void_p(1), 0)
        time.sleep(1.2)
        self.say(f"     animations off, still missing in each picture: {[self.differs(p, seen[-1]) for p in seen][:12]}")

    def live(self) -> None:
        """The live bar's session with a service that only greets: its words come out beside the pointer."""
        import pyautogui

        from alice.hud.companion import ALICE
        from alice.voice.one_model_bar import BarSession

        pyautogui.moveTo(300, 330)
        time.sleep(0.5)
        clean = self.grab()
        s = BarSession(self.cfg, SimpleNamespace(ctx=self.ctx, tools={}, messages=[]), open_mic=True)
        s.on_step = lambda step: None
        s._saw({"serverContent": {"inputTranscription": {"text": "merhaba"}}})
        time.sleep(0.5)
        for piece in ("Merhaba! ", "Bugün ne ", "yapıyoruz?"):
            s._saw({"serverContent": {"outputTranscription": {"text": piece}}})
            time.sleep(0.1)
        s._saw({"serverContent": {"turnComplete": True}})
        time.sleep(0.4)
        self.expect(self.differs(clean, self.grab()) > 300, "live: \"merhaba\" is answered beside the pointer")
        self.shot("live-merhaba")
        self.draw({"shape": "circle", "box": self.box("Sil")})
        s._saw({"serverContent": {"inputTranscription": {"text": "sil"}}})
        s._saw({"toolCall": {"functionCalls": [{"id": "1", "name": "reflex", "args": {"goal": "\"Sil\" düğmesine bas"}}]}})
        time.sleep(0.6)
        self.expect(not ALICE.drawn and "Sil" not in self.log.read_text(encoding="utf-8-sig"),
                    "live: \"sil\" takes the drawing off and presses nothing")

    def stays(self) -> None:
        """While ALICE Live's bar is open her pointer stands where she clicked last, and what she says over her steps stays beside it."""
        import pyautogui

        from alice.hud import client
        from alice.hud.companion import ALICE

        ALICE.wipe()
        pyautogui.moveTo(300, 560)
        time.sleep(0.6)
        clean = self.grab()
        bar = subprocess.Popen([sys.executable, "-c", "import tkinter as t; w = t.Tk(); w.title('ALICE Live'); w.geometry('200x40+5+5'); "  # noqa: S603
                                "w.after(60000, w.destroy); w.mainloop()"])
        try:
            at = self.rect("Paylaş")
            x, y = (at[0] + at[2]) // 2, (at[1] + at[3]) // 2
            here = (max(0, x - 340), y - 20, x + 200, y + 110)  # near the right edge her words go to the left of it
            time.sleep(1.5)
            client.show("cursor", 1.5, x=x, y=y, action="click", id="computer", name="ALICE", tint="blue")
            time.sleep(4.0)
            self.expect(self.differs(clean, self.grab(), here) > 150, "stays: 4 s after the click her pointer is still there")
            self.shot("stays-1-after-the-click")
            for words in ("Paylaş'a bastım.", "Şimdi kişiyi seçiyorum."):
                ALICE.say(self.cfg, words, final=True)
                time.sleep(0.9)
                ALICE.step(self.cfg)
            pyautogui.moveTo(700, 600)
            time.sleep(0.9)
            self.shot("stays-2-two-steps-one-bubble")
            self.expect(self.differs(clean, self.grab(), here) > 700, "stays: her words stand beside it, not at the user's pointer")
        finally:
            bar.kill()
            bar.wait(10)
        ALICE.wipe()
        pyautogui.moveTo(300, 560)
        time.sleep(2.0)
        self.expect(self.differs(clean, self.grab(), here) < 60, "stays: the bar is closed, her pointer goes")

    # -------------------------------------------------------------- small things on a wide screen
    TITLES = ("Dağ yürüyüşü - YouTube", "Ekmek tarifi - YouTube", "Gelen kutusu", "Hava durumu", "Depo · GitHub", "Takvim", "Haberler",
              "Çeviri", "Harita", "Sözlük", "Belgeler", "Fotoğraflar", "Notlar", "Forum")

    def tabs(self) -> None:
        import statistics

        from pywinauto import Desktop

        from alice.hud.companion import ALICE
        from alice.tools import drawtool, hands, pointed
        from alice.voice.live import screen_frame
        from alice.voice.one_model import STILL_WIDTH

        size = widest()
        self.say(f"     the screen is {size[0]}x{size[1]}")
        self.close_hud()
        self.open_hud()  # one that knows this size
        pages = []
        for i, title in enumerate(self.TITLES):
            page = HOME / f"page{i}.html"
            page.write_text(f"<!doctype html><meta charset=utf-8><title>{title}</title><body style='font:20px sans-serif;padding:80px'>"
                            f"<h1>{title}</h1><p>Burada <a href='#'>YouTube</a> yazan bir bağlantı var.</p>", encoding="utf-8")
            pages.append(page.as_uri())
        exe = next(p for p in (Path(os.environ[v]) / rest for v in ("ProgramFiles", "ProgramFiles(x86)") for rest in
                               ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe")) if p.exists())
        browser = subprocess.Popen([str(exe), f"--user-data-dir={HOME / 'browser'}", "--no-first-run", "--no-default-browser-check",  # noqa: S603
                                    "--disable-features=msEdgeFirstRunExperience", "--start-maximized", *pages])
        try:
            win = Desktop(backend="uia").window(title_re=".*(Chrome|Edge).*", class_name="Chrome_WidgetWin_1", found_index=0)
            win.wait("visible", 40)
            time.sleep(4)
            win.set_focus()
            strip = {}
            for t in win.descendants(control_type="TabItem"):
                title = next((n for n in self.TITLES if n in t.window_text()), "")
                if title:
                    q = t.rectangle()
                    strip[title] = (q.left, q.top, q.right, q.bottom)
            self.say(f"     {exe.stem}: {len(strip)} tabs, one is {[(b[2] - b[0], b[3] - b[1]) for b in strip.values()][:1]} px")
            screen = drawtool.Picture()

            def box(title: str, across: float) -> list[float]:
                l, t, r, b = strip[title]
                by = across * (r - l)
                return [(t - screen.top) / screen.height * 1000, max(0.0, (l + by - screen.left) / screen.width * 1000),
                        (b - screen.top) / screen.height * 1000, min(1000.0, (r + by - screen.left) / screen.width * 1000)]

            def ring() -> tuple[float, float]:
                m = list(ALICE.follower.marks.values())[-1]
                return (m.rect[0] + m.rect[2]) / 2, (m.rect[1] + m.rect[3]) / 2

            self.ctx.state["close_looks"] = []
            blind = right = 0
            took = []
            for n, (title, r) in enumerate(strip.items()):
                off = 1.0 if n % 2 == 0 and n < len(strip) - 1 else -1.0
                self.draw({"shape": "circle", "box": box(title, off)}, clear=True)
                blind += r[0] <= ring()[0] <= r[2]
                t0 = time.monotonic()
                self.draw({"shape": "circle", "box": box(title, off), "name": title, "text": "Burada"}, clear=True)
                took.append(time.monotonic() - t0)
                right += r[0] <= ring()[0] <= r[2] and r[1] <= ring()[1] <= r[3]
                if n in (0, 5):
                    time.sleep(0.8)
                    self.shot(f"tabs-{n}-named")
            self.expect(right == len(strip) >= 10, f"tabs: with a box one tab off, the named one is shown {right} of {len(strip)} times (without its "
                                                   f"name {blind}); {1000 * statistics.median(took):.0f} ms, at most {1000 * max(took):.0f} ms")
            first = self.TITLES[0]
            text = self.draw({"shape": "circle", "box": box(first, 0.4), "name": "YouTube"}, clear=True)
            self.expect("YouTube" in text and strip[first][0] <= ring()[0] <= strip[self.TITLES[1]][2] and ring()[1] < strip[first][3],
                        "tabs: \"YouTube\" is one of its tabs, and not the link in the page")
            text = self.draw({"shape": "circle", "box": [600, 400, 640, 460], "name": "Takvim"}, clear=True)
            l, _t, r_, _b = strip["Takvim"]
            self.expect(l <= ring()[0] <= r_ and ring()[1] < strip[first][3], f"tabs: a place half a screen away: the only thing with that name is shown ({text[:90]})")
            on, _n = hands.the_screen()
            hit = 0
            for title, (l, t, r_, b) in list(strip.items())[:-1]:
                x, _y, _is, known = pointed.settle_on(f'"{title}" sekmesine tıkla', r_ + (r_ - l) // 4, (t + b) // 2, on.holds,
                                                      (on.left, on.top, on.left + on.width, on.top + on.height))
                hit += known and l <= x <= r_
            self.expect(hit == len(strip) - 1, f"tabs: a click with a point in the tab next door goes to the named one {hit} of {len(strip) - 1} times")
            # Where nothing vouches for it, the model gets a close-up with its mark in it
            self.ctx.state["close_looks"] = []
            text = self.draw({"shape": "circle", "box": box("Harita", 0)}, clear=True)
            shots = self.ctx.state["close_looks"]
            self.expect(drawtool.SHOWN in text and len(shots) == 1, "tabs: without a name the model is shown its own mark")
            import base64
            (self.out / "tabs-what-the-model-sees.jpg").write_bytes(base64.b64decode(shots[0]))
            (self.out / "tabs-whole-picture.jpg").write_bytes(base64.b64decode(screen_frame(STILL_WIDTH) or ""))
        finally:
            ALICE.wipe()
            self.ctx.state.pop("close_looks", None)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(browser.pid)], capture_output=True)  # noqa: S603, S607

    def cost(self) -> None:
        import psutil

        from alice.hud import ondemand
        from alice.hud.companion import ALICE

        self.close_hud()
        until(lambda: not taken(), 5, "the port stayed taken")
        ondemand.HUD.last = 0.0
        t0 = time.monotonic()
        ALICE.warm(self.cfg)
        self.say(f"     warm() came back after {1000 * (time.monotonic() - t0):.1f} ms")
        try:
            until(taken, 40, "the HUD did not open")
        except TimeoutError:
            sv = ondemand.HUD.sv
            self.say(f"     supervisor: {sv and sv.argv()}, exit {sv and sv.proc and sv.proc.poll()}, started again {sv and sv.restarts} times")
            if sv:
                sv.stop()
                p = subprocess.run([sys.executable, *sv.argv()[1:]], cwd=ROOT, capture_output=True, text=True, timeout=20)  # noqa: S603
                self.say(f"     by hand: {p.returncode} {p.stdout[-800:]} {p.stderr[-1500:]}")
            raise
        self.say(f"     an ordinary HUD was open after {time.monotonic() - t0:.2f} s")
        time.sleep(0.5)
        clean = self.grab()
        self.draw({"shape": "circle", "box": self.box("Kaydet"), "text": "Buraya bas"}, {"shape": "highlight", "box": self.box("Paylaş")})
        ALICE.say(self.cfg, "Bunu yalnız sen görüyorsun.", final=True)
        time.sleep(0.8)
        proc = psutil.Process(ondemand.HUD.sv.proc.pid)
        both = [proc, *proc.children(recursive=True)]
        shown = windows_of({p.pid for p in both})
        self.expect(shown >= 4, f"the marks, the pointer and the words are on the screen ({shown} windows)")
        seen = self.differs(clean, self.grab())
        self.expect(seen < 60, f"ALICE's own pictures of the screen don't show her marks ({seen} px differ)")
        time.sleep(5)  # the words are gone, the marks rest
        for p in both:
            p.cpu_percent()
        time.sleep(3)
        self.say(f"     the HUD with drawings that rest: {sum(p.cpu_percent() for p in both):.1f}% of one core, "
                 f"{sum(p.memory_info().rss for p in both) / 1e6:.0f} MB")
        ondemand.HUD.sv.stop()

    def fields(self) -> None:
        import win32gui
        from pywinauto import Desktop

        from alice.modes import own
        from alice.modes.own.api import Win32
        from alice.modes.own.hand import Hand

        script = HOME / "fields.ps1"
        script.write_text(FIELDS, encoding="utf-8-sig")
        p = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-WindowStyle", "Hidden", "-File", str(script)])  # noqa: S603, S607
        hand = Hand(Win32())
        try:
            win = Desktop(backend="uia").window(title="ALICE WPF")
            win.wait("exists visible", timeout=60)
            time.sleep(1.0)
            boxes = win.descendants(control_type="Edit")[:2]
            self.win.set_focus()
            time.sleep(0.5)
            users, away, over = win32gui.GetForegroundWindow(), [0], threading.Event()

            def watch() -> None:
                while not over.is_set():
                    away[0] += win32gui.GetForegroundWindow() != users
                    time.sleep(0.001)

            t = threading.Thread(target=watch, daemon=True)
            t.start()
            try:
                with own.using(hand, None):
                    for n in range(6):
                        r = boxes[n % 2].rectangle()
                        hand.click((r.left + r.right) // 2, (r.top + r.bottom) // 2)
                        time.sleep(0.2)
                        hand.keys(["end"], [0x23])
                        hand.text(f"ışık{n} ")
                        time.sleep(0.6)
            finally:
                over.set()
                t.join()
            got = [b.iface_value.CurrentValue for b in boxes]
            self.expect(got == ["ışık0 ışık2 ışık4 ", "ışık1 ışık3 ışık5 "], f"fields: each text is in the WPF field that was clicked ({got})")
            self.expect(away[0] == 0, f"fields: the user's window stays in front while she clicks and types there (away in {away[0]} looks)")
        finally:
            hand.free()
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)  # noqa: S603, S607

    def run(self) -> None:
        from alice.tools.computer import _dpi_aware

        _dpi_aware()
        if self.scale != 100:
            now = set_scale(self.scale)
            self.expect(now == self.scale, f"the display is at {now}%")
        for line in displays():
            self.say(f"     {line}")
        self.open_hud()
        for look in ("light", "blue", "dark") if self.scale == 100 else ("light",):  # blue: her own colour can't be seen there
            self.open_form(look)
            try:
                self.drawings(look)
                if look == "blue":
                    continue
                self.words(look)
                self.written(look)
                if look == "light":
                    self.live()
                    self.stays()
                    self.fields()
                else:
                    self.cost()
            finally:
                self.close_form()
        self.tabs()


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "pointer")
    out.mkdir(parents=True, exist_ok=True)
    threading.Timer(600, lambda: os._exit(3)).start()
    c = Check(out, int(sys.argv[2]) if len(sys.argv) > 2 else 100)
    try:
        c.run()
    except Exception:  # noqa: BLE001
        c.failed = True
        c.say(traceback.format_exc())
        c.say(f"     the window: {c.form_state()}")
        try:
            c.shot("error")
        except Exception:  # noqa: BLE001
            pass
    finally:
        c.close_form()
        c.close_hud()
        (out / "report.txt").write_text("\n".join(c.lines), encoding="utf-8")
    sys.stdout.flush()
    clear()
    os._exit(1 if c.failed else 0)


if __name__ == "__main__":
    main()
