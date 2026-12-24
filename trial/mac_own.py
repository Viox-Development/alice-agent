"""What does an app that isn't in front take from CGEventPostToPid, while the user types and moves the mouse? (#1827)"""
import os, subprocess, sys, tempfile, threading, time
from pathlib import Path
import Quartz as Q
import ApplicationServices as AX
from AppKit import NSWorkspace, NSRunningApplication

print("trusted", AX.AXIsProcessTrusted(), "may post", Q.CGPreflightPostEventAccess())
T = Path(tempfile.mkdtemp())
logs = {n: T / f"{n}.log" for n in ("target", "user")}
procs = {n: subprocess.Popen([sys.executable, "trial/app.py", n, str(x), "100", str(logs[n])]) for n, x in (("target", 40), ("user", 520))}
time.sleep(6)
def front(): Q.CFRunLoopRunInMode(Q.kCFRunLoopDefaultMode, 0.01, False); a = NSWorkspace.sharedWorkspace().frontmostApplication(); return a.processIdentifier() if a else 0
def top():  # the window list tells it without a run loop
    for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, 0):
        if w["kCGWindowLayer"] == 0: return w["kCGWindowOwnerPID"]
def windows(pid): return [(w["kCGWindowNumber"], dict(w["kCGWindowBounds"])) for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly, 0) if w["kCGWindowOwnerPID"] == pid and w["kCGWindowLayer"] == 0]
def back(pid): NSRunningApplication.runningApplicationWithProcessIdentifier_(pid).activateWithOptions_(3); time.sleep(.6)
P, U = procs["target"].pid, procs["user"].pid
print("target", P, windows(P), "user", U, windows(U), "in front", front(), top())
for n, p in logs.items(): print(n, p.read_text().replace("\n", " | "))
if not windows(P) or not windows(U):
    print([(w["kCGWindowOwnerName"], w["kCGWindowLayer"], dict(w["kCGWindowBounds"])) for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionAll, 0)][:30]); sys.exit("no windows")
wid, box = windows(P)[0]
ox, oy = box["X"], box["Y"] + box["Height"] - 300  # top left of the content
at = {"field": (ox + 200, oy + 38), "button": (ox + 80, oy + 75), "pad": (ox + 100, oy + 200), "eager": (ox + 290, oy + 200)}
src = Q.CGEventSourceCreate(Q.kCGEventSourceStatePrivate)

def mouse(kind, xy, how, button=0, n=1):
    e = Q.CGEventCreateMouseEvent(src, kind, xy, button)
    Q.CGEventSetIntegerValueField(e, Q.kCGMouseEventClickState, n)
    if "window" in how:
        Q.CGEventSetIntegerValueField(e, Q.kCGMouseEventWindowUnderMousePointer, wid)
        Q.CGEventSetIntegerValueField(e, Q.kCGMouseEventWindowUnderMousePointerThatCanHandleThisEvent, wid)
    Q.CGEventPostToPid(P, e)
def click(xy, how, button=0, n=1):
    down, up = ((1, 2), (3, 4))[button]
    mouse(5, xy, how); time.sleep(.02)
    for i in range(1, n + 1):
        mouse(down, xy, how, button, i); time.sleep(.03); mouse(up, xy, how, button, i); time.sleep(.03)
def key(code, flags=0, text=None):
    for d in (True, False):
        e = Q.CGEventCreateKeyboardEvent(src, code, d); Q.CGEventSetFlags(e, flags)
        if text: Q.CGEventKeyboardSetUnicodeString(e, len(text), text)
        Q.CGEventPostToPid(P, e); time.sleep(.01)
def text(s):
    for ch in s: key(0, 0, ch)
def ax_app(): return AX.AXUIElementCreateApplication(P)
def ax_focus():
    err, ws = AX.AXUIElementCopyAttributeValue(ax_app(), "AXWindows", None)
    if err or not ws: return f"no windows ({err})"
    err, kids = AX.AXUIElementCopyAttributeValue(ws[0], "AXChildren", None)
    f = next(k for k in kids if AX.AXUIElementCopyAttributeValue(k, "AXRole", None)[1] == "AXTextField")
    return AX.AXUIElementSetAttributeValue(f, "AXFocused", True), AX.AXUIElementSetAttributeValue(ws[0], "AXMain", True)

def step(name, do):
    for p in logs.values(): p.write_text("")
    if front() != U: back(U)
    if front() != U: print("STEP", name, "- the user's app would not come back"); return
    typed, stop, moved, away, places = [0], threading.Event(), [0], set(), [0]
    real = Q.CGEventSourceCreate(Q.kCGEventSourceStateHIDSystemState)
    def user():
        i = 0
        while not stop.is_set():
            for d in (True, False):
                e = Q.CGEventCreateKeyboardEvent(real, 32, d); Q.CGEventSetFlags(e, 0); Q.CGEventPost(Q.kCGHIDEventTap, e)
            typed[0] += 1; i += 1
            want = (700 + i % 40, 520 + i % 25)
            Q.CGEventPost(Q.kCGHIDEventTap, Q.CGEventCreateMouseEvent(real, 5, want, 0)); time.sleep(.02)
            got = Q.CGEventGetLocation(Q.CGEventCreate(None))
            if abs(got.x - want[0]) > 1 or abs(got.y - want[1]) > 1: places[0] += 1
            if top() != U: away.add(top())
            time.sleep(.01)
    t = threading.Thread(target=user); t.start(); time.sleep(.3)
    try: said = do()
    except Exception as e: said = f"{type(e).__name__}: {e}"
    time.sleep(.6); stop.set(); t.join(); time.sleep(.3)
    lines = [l.split(" ", 1)[1] for l in logs["target"].read_text().splitlines()]
    mine = [l for l in logs["user"].read_text().splitlines() if "field text" in l]
    users = [l.split(" ", 1)[1] for l in logs["user"].read_text().splitlines() if "field text" not in l]
    print(f"STEP {name:44s} target heard {lines[:14]}{'...' + str(len(lines)) if len(lines) > 14 else ''} | said {said} | user typed {typed[0]} arrived {len(mine)}, pointer elsewhere {places[0]}, other app in front {away or 'never'}, front at the end {'user' if front() == U else front()} {users[:6]}", flush=True)
    if front() != U: back(U)

import signal
signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(TimeoutError("took too long")))
CMD, SHIFT = Q.kCGEventFlagMaskCommand, Q.kCGEventFlagMaskShift
def get(el, what): err, v = AX.AXUIElementCopyAttributeValue(el, what, None); return None if err else v
def put(el, what, v): return AX.AXUIElementSetAttributeValue(el, what, v)
def under(xy):
    a = ax_app(); AX.AXUIElementSetMessagingTimeout(a, 2.0)
    err, el = AX.AXUIElementCopyElementAtPosition(a, *xy, None)
    return el
def names(el): return None if el is None else (get(el, "AXRole"), AX.AXUIElementCopyActionNames(el, None)[1])
def press(xy): el = under(xy); return names(el), None if el is None else AX.AXUIElementPerformAction(el, "AXPress")
def focus(xy): el = under(xy); r = put(el, "AXFocused", True); time.sleep(.15); return names(el), r, get(el, "AXFocused")
def value(xy): el = under(xy); return None if el is None else get(el, "AXValue")
def select(xy, a_, n): el = under(xy); return put(el, "AXSelectedTextRange", AX.AXValueCreate(AX.kAXValueCFRangeType, (a_, n)))
def bounded(do):
    def f():
        return do()
    return f
def tries(where, pre, xy, field2=None):
    signal.alarm(75)
    try:
        for name, do in (("focus, text", lambda: (focus(xy), text("ışık Ğ"))),
                         ("Backspace, Left, text", lambda: (key(51), key(123), text("z"))),
                         ("select all by range, text", lambda: (select(xy, 0, 99), time.sleep(.1), text("new"))),
                         ("Cmd+A, text", lambda: (key(0, CMD), time.sleep(.1), text("all"))),
                         ("Shift+Left twice, text", lambda: (key(123, SHIFT), key(123, SHIFT), text("s"))),
                         ("Tab, text", lambda: (key(48), time.sleep(.1), text("tab")))):
            step(f"{where}: {name}", do)
            print("     field", repr(value(xy)), "" if field2 is None else "second " + repr(value(field2)), "title", pre(), flush=True)
    except TimeoutError as e: print("STEP", where, e, flush=True)
    finally: signal.alarm(0)
time.sleep(.2)
at["second"] = (ox + 300, oy + 76)
step("Cocoa: press the button by its place", lambda: press(at["button"]))
tries("Cocoa", lambda: "", at["field"], at["second"])
def title(pid):
    a = AX.AXUIElementCreateApplication(pid); AX.AXUIElementSetMessagingTimeout(a, 2.0)
    return [get(w, "AXTitle") for w in (get(a, "AXWindows") or [])]
page = T / "a.html"
page.write_text("""<title>page</title><body style="margin:0;height:3000px"><input id=i style="position:fixed;left:20px;top:20px;width:300px;height:30px"><input id=j style="position:fixed;left:340px;top:20px;width:200px;height:30px"><button id=b style="position:fixed;left:20px;top:70px;width:200px;height:30px">Export</button>
<script>let s=[];const t=w=>{if(s[s.length-1]!=w)s.push(w);document.title='page '+s.slice(-6).join(' ')};b.onclick=()=>t('clicked');i.oninput=()=>t('i['+i.value+']');j.oninput=()=>t('j['+j.value+']');onscroll=()=>t('scroll')</script>""")
note = T / "note.txt"; note.write_text("one two three\n")
def running(name): return next((a for a in NSWorkspace.sharedWorkspace().runningApplications() if a.localizedName() == name), None)
for prog, args in (("TextEdit", [str(note)]), ("Safari", [str(page)]), ("Google Chrome", [])):
    if prog == "Google Chrome":
        subprocess.Popen(["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--no-first-run", "--no-default-browser-check", "--force-renderer-accessibility", f"--user-data-dir={T/'chrome'}", page.as_uri()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else: subprocess.run(["open", "-g", "-a", prog, *args])
    time.sleep(8)
    app = running(prog)
    ws = [w for w in windows(app.processIdentifier()) if w[1]["Height"] > 200] if app else []
    if not ws: print(prog, "has no window", app and title(app.processIdentifier())); continue
    P = app.processIdentifier(); wid, box = ws[0]
    signal.alarm(20); top_ = None
    try:
        for y in range(int(box["Y"]) + 30, int(box["Y"]) + 260, 6):  # the first text field of the page, from the top
            el = under((box["X"] + 150, y)); role = get(el, "AXRole") if el is not None else None
            up = el; web = prog == "TextEdit"
            for _ in range(6):
                if up is None: break
                if get(up, "AXRole") == "AXWebArea": web = True
                up = get(up, "AXParent")
            if web and role in ("AXTextField", "AXTextArea"): top_ = y; break
    except TimeoutError as e: print(prog, e)
    finally: signal.alarm(0)
    print("APP", prog, P, dict(box), "field at", top_, title(P), flush=True)
    if top_ is None: app.terminate(); continue
    xy = (box["X"] + 150, top_ + 6)
    tries(prog, lambda: title(P), xy, None if prog == "TextEdit" else (box["X"] + 420, top_ + 6))
    if prog != "TextEdit":
        step(f"{prog}: press the button by its place", lambda: press((box["X"] + 100, top_ + 55))); print("     title", title(P), flush=True)
    app.forceTerminate()
for p in procs.values(): p.kill()
