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

for how in ("plain", "window"):
    for where in ("button", "pad", "eager", "field"):
        step(f"click {where} ({how})", lambda: click(at[where], how))
    step(f"double click eager ({how})", lambda: click(at["eager"], how, 0, 2))
    step(f"right click eager ({how})", lambda: click(at["eager"], how, 1))
    def drag():
        x, y = at["eager"]; mouse(1, (x - 60, y), how)
        for i in range(30): mouse(6, (x - 60 + 4 * i, y + 2 * (i % 5)), how); time.sleep(.008)
        mouse(2, (x + 60, y), how)
    step(f"stroke eager ({how})", drag)
    def wheel():
        e = Q.CGEventCreateScrollWheelEvent(src, 1, 1, -3); Q.CGEventSetLocation(e, at["eager"])
        if how == "window": Q.CGEventSetIntegerValueField(e, 91, wid); Q.CGEventSetIntegerValueField(e, 92, wid)
        Q.CGEventPostToPid(P, e)
    step(f"wheel eager ({how})", wheel)
step("text, nothing done before", lambda: text("ışık Ğ"))
step("AX focus on the field, text", lambda: (ax_focus(), time.sleep(.1), text("ışık Ğ"))[0])
step("click the field (window), text", lambda: (click(at["field"], "window"), time.sleep(.1), text("abc")))
step("click eager (window), then keys", lambda: (click(at["eager"], "window"), time.sleep(.1), text("abc")))
step("Cmd+K", lambda: key(40, Q.kCGEventFlagMaskCommand))
step("AX focus, Cmd+A, text", lambda: (ax_focus(), time.sleep(.1), key(0, Q.kCGEventFlagMaskCommand), text("new"))[0])

# real programs: a page in each browser that says in its title what it hears
page = T / "a.html"
page.write_text("""<title>page</title><body style="margin:0;height:3000px"><input id=i style="position:fixed;left:20px;top:20px;width:300px;height:30px"><canvas id=c width=300 height=200 style="position:fixed;left:20px;top:100px;background:#aaa"></canvas>
<script>let s=[];const t=w=>{if(s[s.length-1]!=w)s.push(w);document.title='page '+s.join(' ')};c.onmousedown=e=>t('down'+e.button);c.onmousemove=e=>e.buttons&&t('drag');c.onmouseup=()=>t('up');c.ondblclick=()=>t('dbl');c.oncontextmenu=()=>t('menu');i.oninput=()=>t('['+i.value+']');i.onfocus=()=>t('focus');onscroll=()=>t('scroll');onkeydown=e=>e.metaKey&&t('cmd'+e.key)</script>""")
def title(pid):
    err, ws = AX.AXUIElementCopyAttributeValue(AX.AXUIElementCreateApplication(pid), "AXWindows", None)
    return [AX.AXUIElementCopyAttributeValue(w, "AXTitle", None)[1] for w in (ws or [])]
for prog in ("Safari", "Google Chrome", "Firefox"):
    if not os.path.exists(f"/Applications/{prog}.app"): print("not here:", prog); continue
    subprocess.run(["open", "-g", "-a", prog, str(page)]); time.sleep(9)
    app = next((a for a in NSWorkspace.sharedWorkspace().runningApplications() if a.localizedName() == prog), None)
    if app is None: print(prog, "did not start"); continue
    P = app.processIdentifier(); ws = [w for w in windows(P) if w[1]["Height"] > 200]
    if not ws: print(prog, "has no window", title(P)); continue
    wid, box = ws[0]
    err, el = AX.AXUIElementCopyElementAtPosition(ax_app(), box["X"] + 200, box["Y"] + box["Height"] - 60, None)
    web = None
    while el is not None and not err:
        if AX.AXUIElementCopyAttributeValue(el, "AXRole", None)[1] == "AXWebArea": web = el; break
        err, el = AX.AXUIElementCopyAttributeValue(el, "AXParent", None)
    top_ = box["Y"] + (87 if prog != "Safari" else 52)
    if web is not None:
        err, pos = AX.AXUIElementCopyAttributeValue(web, "AXPosition", None)
        if not err: ok, pt = AX.AXValueGetValue(pos, AX.kAXValueCGPointType, None); top_ = pt.y
    print(prog, P, box, "page at", top_, title(P))
    c, i = (box["X"] + 150, top_ + 200), (box["X"] + 150, top_ + 35)
    for how in ("plain", "window"):
        for what, do in (("click canvas", lambda: click(c, how)), ("double click", lambda: click(c, how, 0, 2)), ("right click", lambda: click(c, how, 1)), ("click field, text", lambda: (click(i, how), time.sleep(.2), text("ışık"))),
                         ("Cmd+A", lambda: key(0, Q.kCGEventFlagMaskCommand))):
            before = title(P)
            step(f"{prog}: {what} ({how})", do)
            print("     title", before, "->", title(P), flush=True)
    app.terminate()
for p in procs.values(): p.kill()
