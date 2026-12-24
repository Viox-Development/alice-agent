"""Trial for #1351 (Gate G4): Background mode's own actions (alice/modes/background/runtime.act, as ui_act runs them) on real
Windows windows that lie behind the user's. Temporary; not for main.   python trial/background_focus.py [times]"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ALICE_HOME"] = tempfile.mkdtemp(prefix="alice-bg-")
N = int(sys.argv[1]) if len(sys.argv) > 1 else 50
u32 = ctypes.windll.user32
u32.GetForegroundWindow.restype = ctypes.c_void_p

FORM = r"""
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object Windows.Forms.Form; $f.Text = '%TITLE%'; $f.Width = 420; $f.Height = 260; $f.StartPosition = 'Manual'; $f.Left = %LEFT%; $f.Top = 80
$l = New-Object Windows.Forms.Label; $l.Text = 'count 0'; $l.Top = 10; $l.Left = 10; $l.Width = 300; $f.Controls.Add($l)
$b = New-Object Windows.Forms.Button; $b.Text = 'Export'; $b.Top = 50; $b.Left = 10; $b.Width = 120; $f.Controls.Add($b)
$c = New-Object Windows.Forms.CheckBox; $c.Text = 'Weekly'; $c.Top = 90; $c.Left = 10; $f.Controls.Add($c)
$t = New-Object Windows.Forms.TextBox; $t.AccessibleName = 'Name'; $t.Top = 130; $t.Left = 10; $t.Width = 300; $f.Controls.Add($t)
$script:n = 0; $b.Add_Click({ $script:n++; $l.Text = "count $script:n" })
[void]$f.ShowDialog()
"""


def form(title: str, left: int) -> subprocess.Popen:
    p = Path(tempfile.mkdtemp()) / "form.ps1"
    p.write_text(FORM.replace("%TITLE%", title).replace("%LEFT%", str(left)), encoding="utf-8-sig")
    return subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-File", str(p)], creationflags=subprocess.CREATE_NO_WINDOW)


class Watch:
    """The window in front and the pointer, looked at about every millisecond, by nobody of ALICE's."""

    def __init__(self) -> None:
        self.run, self.seen, self.looks = True, set(), 0
        self.t = threading.Thread(target=self.loop, daemon=True)

    def loop(self) -> None:
        from ctypes import wintypes
        p = wintypes.POINT()
        while self.run:
            u32.GetCursorPos(ctypes.byref(p))
            self.seen.add((u32.GetForegroundWindow() or 0, p.x, p.y))
            self.looks += 1
            time.sleep(0.001)

    def __enter__(self) -> Watch:
        self.t.start()
        return self

    def __exit__(self, *_a: object) -> None:
        self.run = False
        self.t.join(2)


def pct(v: list[float], p: float) -> float:
    s = sorted(v)
    return round(s[min(len(s) - 1, round((len(s) - 1) * p))], 1)


def main() -> int:
    from alice import feature_flags
    from alice.config import init_home
    from alice.modes.background import runtime

    init_home()
    cfg = Path(os.environ["ALICE_HOME"]) / "config.toml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("\nbackground_mode = false", "\nbackground_mode = true"), encoding="utf-8")
    print("background_mode:", feature_flags.enabled("background_mode"), "Windows", sys.getwindowsversion()[:3], flush=True)
    from pywinauto import Desktop

    procs = [form("Trial target", 40), form("Trial user", 600)]
    notepad = subprocess.Popen(["notepad.exe"])
    desk = Desktop(backend="uia")
    for title in ("Trial target", "Trial user"):
        desk.window(title=title).wait("exists visible", timeout=40)
    target, user = desk.window(title="Trial target").wrapper_object(), desk.window(title="Trial user").wrapper_object()
    time.sleep(3)
    results = {}

    def series(app: str, win: object, el: object, action: str, text: object, read: object) -> None:
        ms, bad, moved, refused = [], 0, 0, []
        for i in range(N):
            user.set_focus()
            time.sleep(0.05)
            front = u32.GetForegroundWindow()
            if front != user.handle:
                print("  the user's window is not in front, step skipped", flush=True)
                continue
            before = read()
            say = f"text {i}" if text else None
            ctx = SimpleNamespace(state={"ui_window": win.handle}, config=None)
            with Watch() as w:
                t = time.perf_counter()
                try:
                    runtime.act(ctx, el, action, say, (lambda: el.iface_value.CurrentValue) if text else None, label=action)
                except Exception as e:  # noqa: BLE001 - a refusal is a result
                    refused.append(f"{type(e).__name__}: {e}"[:200])
                ms.append((time.perf_counter() - t) * 1000)
                time.sleep(0.15)
            if {s[0] for s in w.seen} != {front}:
                bad += 1
            if len({s[1:] for s in w.seen}) > 1:
                moved += 1
            after = read()
            if (after != say) if text else (after == before):
                refused.append(f"NOT DONE: {before!r} -> {after!r}")
        results[f"{app} {action}"] = bad
        print(f"{app:14s} {action:9s} n={len(ms)} ms p50={pct(ms, .5)} p95={pct(ms, .95)} | another window in front at any moment: {bad} | pointer moved: {moved} | "
              f"refused or not done: {len(refused)} {sorted(set(refused))[:2]}", flush=True)

    def kid(win: object, kind: str) -> object:
        return win.descendants(control_type=kind)[0]

    label = kid(target, "Text")
    series("WinForms", target, next(b for b in target.descendants(control_type="Button") if b.window_text() == "Export"), "click", None, lambda: label.window_text())
    box = kid(target, "CheckBox")
    series("WinForms", target, box, "toggle", None, lambda: box.get_toggle_state())
    edit = kid(target, "Edit")
    series("WinForms", target, edit, "set_text", True, lambda: edit.iface_value.CurrentValue)
    try:
        note = next(w for w in desk.windows() if "Notepad" in w.window_text())
        area = (note.descendants(control_type="Edit") + note.descendants(control_type="Document"))[0]
        series("Notepad", note, area, "set_text", True, lambda: area.iface_value.CurrentValue)
    except Exception as e:  # noqa: BLE001
        print("Notepad: could not be tried:", type(e).__name__, str(e)[:200])
    for p in [*procs, notepad]:
        p.kill()
    print("RESULT", results)
    return 0


if __name__ == "__main__":
    sys.exit(main())
