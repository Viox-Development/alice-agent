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
sys.path.insert(0, os.getcwd())
import functools, http.server
from alice.modes.own.mac import MacHand, MacOS
api = MacOS(); hand = MacHand(api, show=lambda x, y: None)
def value(xy):
    err, el = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateApplication(PID), *xy, None)
    return None if err else AX.AXUIElementCopyAttributeValue(el, "AXValue", None)[1]
def title(): return [w.title for w in api._windows() if w.pid == PID]
def tries(where, xy, second=None, more=()):
    signal.alarm(90)
    try:
        for name, do in (("click the field, type", lambda: (hand.click(*xy), hand.text("ışık Ğ 🙂"))),
                         ("backspace, left, type", lambda: (hand.keys(["backspace"], [1]), hand.keys(["left"], [1]), hand.text("z"))),
                         ("shift+left twice, type", lambda: (hand.keys(["shift", "left"], [1, 1]), hand.keys(["shift", "left"], [1, 1]), hand.text("s"))),
                         ("ctrl+a, type", lambda: (hand.keys(["ctrl", "a"], [1, 1]), hand.text("A"))),
                         ("ctrl+e, type", lambda: (hand.keys(["ctrl", "e"], [1, 1]), hand.text("E"))),
                         ("alt+left, type", lambda: (hand.keys(["alt", "left"], [1, 1]), hand.text("o"))),
                         ("alt+backspace", lambda: hand.keys(["alt", "backspace"], [1, 1])),
                         ("end, shift+home, type", lambda: (hand.keys(["end"], [1]), hand.keys(["shift", "home"], [1, 1]), hand.text("new"))),
                         ("tab, type", lambda: (hand.keys(["tab"], [1]), hand.text("tab"))), *more):
            step(f"{where}: {name}", do)
            print("     value", repr(value(xy)), "" if second is None else "second " + repr(value(second)), "titles", title(), "keyboard", hand.keyboard_window(), "field", hand.field(), flush=True)
    except TimeoutError as e: print("STEP", where, e, flush=True)
    finally: signal.alarm(0)
PID = P
print("cursor", api.cursor(), "corners", api.corners(), "active", api.active(), "user", U, "windows", api._windows())
step("Cocoa: press the button", lambda: hand.click(*at["button"]))
for name, do in (("double click", lambda: hand.click(*at["button"], clicks=2)), ("right click", lambda: hand.click(*at["button"], button="right")), ("the grey pad", lambda: hand.click(*at["pad"])),
                 ("wheel", lambda: hand.scroll(-3, *at["pad"])), ("Cmd+A", lambda: hand.keys(["command", "a"], [1, 1]))): step("Cocoa: " + name, do)
page = T / "a.html"
page.write_text("""<title>page</title><body style="margin:0;height:3000px"><input id=i style="position:fixed;left:20px;top:20px;width:300px;height:30px"><input id=j style="position:fixed;left:340px;top:20px;width:200px;height:30px"><button id=b style="position:fixed;left:20px;top:70px;width:200px;height:30px">Export</button><a href="#there" style="position:fixed;left:260px;top:70px">link</a>
<canvas id=c tabindex=0 width=500 height=200 style="position:fixed;left:20px;top:130px;background:#cde"></canvas>
<script>let s=[];const t=w=>{if(s[s.length-1]!=w)s.push(w);document.title='page '+s.slice(-6).join(' ')};b.onclick=e=>t('clicked'+(e.isTrusted?'':'?'));i.oninput=()=>t('i['+i.value+']');j.oninput=()=>t('j['+j.value+']');onscroll=()=>t('scroll');const c=document.getElementById('c');for(const [n,w] of [['mousedown','cdown'],['mouseup','cup'],['dblclick','cdbl'],['contextmenu','cmenu'],['wheel','cwheel'],['click','cclick']])c.addEventListener(n,e=>t(w+e.offsetX+','+e.offsetY));c.onmousemove=e=>{if(e.buttons)t('cdrag')};c.onkeydown=e=>t('ckey'+e.key);onhashchange=()=>t('link')</script>""")
web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(T)))
threading.Thread(target=web.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{web.server_port}/a.html"
note = T / "note.txt"; note.write_text("one two three\n")
def pid_of(name): return next((w.pid for w in api._windows() if w.app == name), 0)
CHROME = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={T/'chrome'}", url]

E = T / "electron"; E.mkdir()
(E / "package.json").write_text('{"name":"trial","main":"main.js"}')
(E / "main.js").write_text("const {app,BrowserWindow}=require('electron');app.whenReady().then(()=>{const w=new BrowserWindow({x:20,y:80,width:900,height:600});w.loadURL('" + url + "')})")
FOX = T / "fox"; FOX.mkdir()
(FOX / "user.js").write_text("".join(f'user_pref("{k}", {v});\n' for k, v in {"browser.aboutwelcome.enabled": "false", "browser.shell.checkDefaultBrowser": "false", "datareporting.policy.dataSubmissionEnabled": "false", "browser.startup.homepage_override.mstone": '"ignore"', "termsofuse.bypassNotification": "true"}.items()))
from alice.extras import media
def volume(): return subprocess.run(["osascript", "-e", "get volume settings"], capture_output=True, text=True).stdout.strip()
print("MEDIA before", volume())
for k in ("volumeup", "volumedown", "volumemute", "volumemute", "playpause"):
    step("media key " + k, lambda: media.tap(k)); print("     volume", volume(), flush=True)
which = sys.argv[1]
APPS = {"firefox": ("Firefox", ["/Applications/Firefox.app/Contents/MacOS/firefox", "-profile", str(FOX), "-no-remote", url]),
        "electron": ("Electron", [os.environ.get("ELECTRON", "electron"), str(E)]), "chrome": ("Google Chrome", CHROME)}
for prog, cmd in (APPS[which],):
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        time.sleep(1)
        if any(w.app == prog and w.rect[3] - w.rect[1] > 200 and (prog == "TextEdit" or "page" in w.title or _ > 25) for w in api._windows()): break
    PID = pid_of(prog); back(U)
    if not PID: print(prog, "has no window", [(w.app, w.title) for w in api._windows()]); continue
    box = next(w.rect for w in api._windows() if w.pid == PID)
    found = None
    signal.alarm(30)
    try:
        for y in range(box[1] + 30, box[1] + 260, 6):
            api.thing_at(PID, box[0] + 150, y); time.sleep(.05); thing = api.thing_at(PID, box[0] + 150, y); up, inside = thing, prog == "TextEdit"
            for _ in range(12):
                if up is None: break
                inside = inside or up.role == "AXWebArea"; up = api.parent(up)
            if y % 24 < 6: print("   at", y, thing and (thing.role, thing.name[:30], thing.rect), inside)
            if thing and inside and thing.role in ("AXTextField", "AXTextArea"): found = y + 6; break
    except TimeoutError as e: print(prog, e)
    finally: signal.alarm(0)
    print("APP", prog, PID, box, "field at", found, title(), flush=True)
    if found:
        # out of the way of the user's window: whatever lies on top is hers to press
        x = box[0] + 150
        more = () if prog == "TextEdit" else (("press the button", lambda: hand.click(box[0] + 100, found + 50)), ("press the button again", lambda: hand.click(box[0] + 100, found + 50)), ("press the link", lambda: print("   link3", chain(268, 45)) or hand.click(box[0] + 268, found + 45)), ("pagedown", lambda: hand.keys(["pagedown"], [1])))
        w = api.window_at(x, found); print("   on top there", w)
        if prog != "TextEdit":
            for dx, dy in ((100, 50), (268, 45)):
                for _ in range(1):
                    th = api.thing_at(PID, box[0] + dx, found + dy); chain = []
                    while th and len(chain) < 5: chain.append((th.role, th.rect, sorted(th.actions)[:4])); th = api.parent(th)
                    print("   there", dx, dy, chain); time.sleep(.15)
        def chain(dx, dy):
            th = api.thing_at(PID, box[0] + dx, found + dy); out = []
            while th and len(out) < 4: out.append((th.role, th.rect, th.holds(box[0] + dx, found + dy), sorted(th.actions)[:1])); th = api.parent(th)
            return out
        print("   link0", chain(268, 45)); step(f"{prog}: press the link first", lambda: hand.click(box[0] + 268, found + 45)); print("   link1", chain(268, 45), title())
        print("   link2", chain(268, 48), chain(262, 50))
        el = api.thing_at(PID, x, found); print("   FOCUS field", el and (el.role, el.subrole, el.name, api.focused(el)))
        for wake in (False, True):
            if wake: api.wake(PID); time.sleep(1.5)
            for n in range(3):
                th = api.caret(PID); print("   FOCUS before", wake, th and (th.role, th.subrole, th.name, th.rect))
                el = api.thing_at(PID, x, found); print("   FOCUS set", AX.AXUIElementSetAttributeValue(el.ref, "AXFocused", True)); time.sleep(.4)
                th = api.caret(PID); print("   FOCUS after", th and (th.role, th.subrole, th.name, th.rect), "field says", api.focused(el), "window", AX.AXUIElementCopyAttributeValue(AX.AXUIElementCreateApplication(PID), "AXFocusedWindow", None)[0], flush=True)
        api.wake(PID, False)
        tries(prog, (x, found), None if prog == "TextEdit" else (box[0] + 420, found), more)
    if found and prog != "TextEdit":
        for dx, dy in ((100, 50), (268, 45)):
            th = api.thing_at(PID, box[0] + dx, found + dy); print("   after", th and (th.role, th.rect, sorted(th.actions)))
        cx, cy = box[0] + 200, found + 180
        for a_, do in (("click", lambda: hand.click(cx, cy)), ("then a key", lambda: hand.text("k")), ("double click", lambda: hand.click(cx, cy, clicks=2)), ("right click", lambda: hand.click(cx, cy, button="right")),
                       ("wheel", lambda: hand.scroll(-3, cx, cy)), ("draw", lambda: (hand.mouse_down(cx, cy), hand.move(cx + 60, cy + 30), hand.mouse_up()))):
            step(f"{prog}: canvas, {a_}", do); print("     titles", title(), flush=True)
        th = api.thing_at(PID, cx, cy); print("   canvas is", th and (th.role, th.name[:30], th.rect, sorted(th.actions)))
        step(f"{prog}: click the field again, type", lambda: (hand.click(x, found), hand.text("son")))
        print("     value", repr(value((x, found))), title())
        for a_ in ("AXManualAccessibility", "AXEnhancedUserInterface"): print("   ", a_, AX.AXUIElementCopyAttributeValue(AX.AXUIElementCreateApplication(PID), a_, None))
    subprocess.run(["kill", "-9", str(PID)])
for p in procs.values(): p.kill()
