"""Real clicks into a window behind the user's (#1827): which way, in which app. Not for main."""
import ctypes, functools, http.server, json, os, struct, subprocess, sys, threading, time, urllib.parse
SRC = open("trial/mac_apps.py").read()
exec(SRC[:SRC.index("import signal\n")])  # the user's window, the simulated user and step()
import objc
from AppKit import NSEvent
sys.path.insert(0, os.getcwd())
from alice.modes.own.mac import MacOS
api = MacOS()
CG = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
HI = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
try: SL = ctypes.CDLL("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight")
except OSError as e: SL = None; print("no SkyLight", e)
def sym(lib, n):
    try: return getattr(lib, n)
    except AttributeError: return None
class PT(ctypes.Structure): _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]
setloc = sym(CG, "CGEventSetWindowLocation") or sym(SL, "SLEventSetWindowLocation")
slpost, slrec, psnof = sym(SL, "SLEventPostToPid"), sym(SL, "SLPSPostEventRecordTo"), sym(HI, "GetProcessForPID")
for f, a in ((setloc, [ctypes.c_void_p, PT]), (slpost, [ctypes.c_int, ctypes.c_void_p]), (slrec, [ctypes.c_void_p, ctypes.c_void_p]), (psnof, [ctypes.c_int, ctypes.c_void_p])):
    if f: f.argtypes = a
print("SYMBOLS", {n: bool(sym(l, n)) for l, n in ((CG, "CGEventSetWindowLocation"), (SL, "SLEventSetWindowLocation"), (SL, "SLEventPostToPid"), (SL, "SLPSPostEventRecordTo"), (HI, "GetProcessForPID"))})
raw = lambda e: objc.pyobjc_id(e)
def psn(pid): b = ctypes.create_string_buffer(8); psnof(pid, b); return b
def record(pid, number, on):
    b = bytearray(0x200); b[4], b[8], b[0x8a] = 0xF8, 0x0D, 1 if on else 2; b[0x3c:0x40] = struct.pack("<I", number)
    return slrec(psn(pid), ctypes.create_string_buffer(bytes(b), 0x200))
def keywindow(pid, number):
    for k in (1, 2):
        b = bytearray(0x200); b[4], b[8], b[0x3a] = 0xF8, k, 0x10; b[0x3c:0x40] = struct.pack("<I", number); b[0x20:0x30] = b"\xff" * 16
        slrec(psn(pid), ctypes.create_string_buffer(bytes(b), 0x200))
class Way:
    def __init__(s, name, w): s.name, s.w, s.sl = name, w, "sl" in name.split("+")
    def __enter__(s):
        n = s.name.split("+")
        if "act" in n: s.told(1)
        if "rec" in n: record(s.w.pid, s.w.number, True)
        if "key" in n: keywindow(s.w.pid, s.w.number)
        if len(n) > 1: time.sleep(.05)
        if "prime" in n:
            r, s.w = s.w, s.w
            for k in (1, 2):
                e = Q.CGEventCreateMouseEvent(src, k, (-1, -1), 0); Q.CGEventSetIntegerValueField(e, 1, 1)
                for f in (51, 91, 92): Q.CGEventSetIntegerValueField(e, f, s.w.number)
                Q.CGEventSetIntegerValueField(e, 58, 1); Q.CGEventSetIntegerValueField(e, 40, s.w.pid); setloc(raw(e), PT(-1, -1)); s.post(e); time.sleep(.01)
            time.sleep(.04)
        s.front_ = attr(AX.AXUIElementCreateApplication(s.w.pid), "AXFrontmost")
        return s
    def __exit__(s, *_):
        n = s.name.split("+"); time.sleep(.15)
        if "act" in n: s.told(2)
        if "rec" in n: record(s.w.pid, s.w.number, False)
    def told(s, sub):
        e = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(13, (0, 0), 0, 0, s.w.number, None, sub, 0, 0).CGEvent()
        s.post(e)
    def post(s, e): slpost(s.w.pid, raw(e)) if s.sl else Q.CGEventPostToPid(s.w.pid, e)
    def dress(s, e, xy):
        for f in (51, 91, 92): Q.CGEventSetIntegerValueField(e, f, s.w.number)
        Q.CGEventSetIntegerValueField(e, 58, 1); Q.CGEventSetIntegerValueField(e, 40, s.w.pid)
        Q.CGEventSetFlags(e, s.flags); setloc(raw(e), PT(xy[0] - s.w.rect[0], xy[1] - s.w.rect[1])); s.post(e)
    flags = 0
    def m(s, kind, xy, button=0, n=1):
        e = Q.CGEventCreateMouseEvent(src, kind, xy, button); Q.CGEventSetIntegerValueField(e, 1, n); Q.CGEventSetIntegerValueField(e, 3, button)
        if kind in (1, 3, 6, 25): Q.CGEventSetDoubleValueField(e, 2, 1.0)
        s.dress(e, xy)
    def click(s, xy, button=0, n=1):
        d, u = ((1, 2), (3, 4), (25, 26))[button]; s.m(5, xy); time.sleep(.03)
        for i in range(1, n + 1): s.m(d, xy, button, i); time.sleep(.03); s.m(u, xy, button, i); time.sleep(.05)
    def wheel(s, xy, lines):
        s.m(5, xy); time.sleep(.03)
        for _ in range(abs(lines)):
            e = Q.CGEventCreateScrollWheelEvent(src, 1, 1, 3 if lines > 0 else -3); Q.CGEventSetLocation(e, xy); s.dress(e, xy); time.sleep(.03)
    def draw(s, a, b):
        s.m(5, a); time.sleep(.02); s.m(1, a); time.sleep(.03)
        for i in range(1, 11): s.m(6, (a[0] + (b[0] - a[0]) * i / 10, a[1] + (b[1] - a[1]) * i / 10)); time.sleep(.015)
        s.m(2, b)
    def cmd(s, code):
        for d in (True, False):
            e = Q.CGEventCreateKeyboardEvent(src, code, d); Q.CGEventSetFlags(e, Q.kCGEventFlagMaskCommand); Q.CGEventSetIntegerValueField(e, 51, s.w.number); s.post(e); time.sleep(.02)
    def text(s, t):
        for c in t: api.text(s.w.pid, c); time.sleep(.01)
heard, lock = [], threading.Lock()
PAGE = """<title>page</title><body style="margin:0;height:3000px;font:16px sans-serif"><input id=i style="position:fixed;left:20px;top:20px;width:300px;height:30px" value="word two"><button id=b style="position:fixed;left:20px;top:70px;width:200px;height:30px">Export</button><p id=p style="position:absolute;left:260px;top:60px">paragraph words</p>
<canvas id=c tabindex=0 width=440 height=200 style="position:fixed;left:20px;top:130px;background:#cde"></canvas>
<script>const t=w=>{fetch('/ev/'+encodeURIComponent(w))};t('zero '+[screenX,screenY,outerWidth-innerWidth,outerHeight-innerHeight]);b.onclick=e=>t('button'+(e.isTrusted?'':'?'));i.oninput=()=>t('i='+i.value);i.onselect=()=>t('sel='+i.value.slice(i.selectionStart,i.selectionEnd));onscroll=()=>t('scroll '+Math.round(scrollY));let D=0;
for(const n of ['mousedown','mouseup','click','dblclick','contextmenu','wheel','auxclick'])c.addEventListener(n,e=>{if(n=='contextmenu')e.preventDefault();t(n+e.button+' '+e.offsetX+','+e.offsetY)});c.onmousemove=e=>t('drag b'+e.buttons+' '+e.offsetX+','+e.offsetY);onblur=()=>t('blur');onfocus=()=>t('focus');document.onvisibilitychange=()=>t(document.visibilityState)
onmousemove=e=>{if(!D){D=1;t('origin '+[e.screenX-e.clientX,e.screenY-e.clientY])}}</script>"""
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(s):
        if s.path.startswith("/ev/"):
            with lock: heard.append(urllib.parse.unquote(s.path[4:]))
            body = b""
        else: body = PAGE.encode()
        s.send_response(200); s.send_header("Content-Type", "text/html; charset=utf-8"); s.send_header("Content-Length", str(len(body))); s.end_headers(); s.wfile.write(body)
    def log_message(s, *a): pass
web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=web.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{web.server_port}/a.html"
def attr(el, n): e, v = AX.AXUIElementCopyAttributeValue(el, n, None); return None if e else v
def menus(pid): return [w["kCGWindowLayer"] for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly, 0) if w["kCGWindowOwnerPID"] == pid and w["kCGWindowLayer"] > 0]
def raise_user():
    u = AX.AXUIElementCreateApplication(U); ws = attr(u, "AXWindows")
    if ws: AX.AXUIElementPerformAction(ws[0], "AXRaise")
def order(pid):  # is a window of pid over the user's?
    for w_ in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, 0):
        if w_["kCGWindowLayer"] == 0 and w_["kCGWindowOwnerPID"] in (pid, U): return w_["kCGWindowOwnerPID"] == pid
def run(where, w, acts, see):
    for way in WAYS:
        for name, do in acts:
            heard.clear(); got = {}
            raise_user(); time.sleep(.25); before = order(w.pid); over, stop_ = [], threading.Event(); t0 = time.time()
            def look_():
                last = before
                while not stop_.is_set():
                    if (now := order(w.pid)) != last: over.append(f"{'over' if now else 'under'}@{time.time() - t0:.2f}"); last = now
                    time.sleep(.004)
            lt = threading.Thread(target=look_)
            def go():
                nonlocal_t = lt.start()
                with Way(way, w) as h: got["f"] = h.front_; do(h)
                if "up" in way.split("+"): raise_user()
                time.sleep(.25); got["see"] = see()
            import io, contextlib
            out = io.StringIO()
            with contextlib.redirect_stdout(out): step("", go)
            stop_.set(); lt.ident and lt.join()
            line = out.getvalue(); tail = line[line.index("user typed"):].strip() if "user typed" in line else line.strip()
            said = line[line.index("| said ") + 7:line.index("| user typed")].strip() if "| user typed" in line else ""
            ev, n = [], len(heard)
            for h_ in list(heard):
                if h_.startswith("drag") and ev and ev[-1].startswith("drag"): ev[-1] = h_
                else: ev.append(h_)
            print(f"{where:9}|{way:11}|{name:12}| F={got.get('f')} {got.get('see')} {ev[:7]}{'' if len(ev) < 10 else '+' + str(len(ev))} {'' if said == 'None' else said} | ORDER first {'over' if before else 'under'} {over} | {tail}", flush=True)
            if menus(w.pid):
                for _ in range(2):
                    for d in (True, False): api.key(w.pid, 53, 0, d, "")
                    time.sleep(.2)
                print("          menu left open" if menus(w.pid) else "          menu closed with escape")
WAYS = os.environ.get("WAYS", "rec+prime,rec+sl+prime,prime").split(",")
which = sys.argv[1]
NAMES = {"cocoa": None, "textedit": "TextEdit", "safari": "Safari", "chrome": "Google Chrome", "electron": "Electron", "firefox": "Firefox"}
if which == "cocoa":
    w = next(x for x in api._windows() if x.pid == P); print("cocoa", w)
    def read(): return [l.split(" ", 1)[1] for l in logs["target"].read_text().splitlines()][:12]
    run("cocoa", w, (("click", lambda h: h.click(at["button"])), ("double", lambda h: h.click(at["pad"], n=2)), ("right", lambda h: h.click(at["pad"], 1)), ("wheel", lambda h: h.wheel(at["pad"], -3)),
        ("draw", lambda h: h.draw(at["pad"], (at["pad"][0] + 60, at["pad"][1] + 30))), ("field, type", lambda h: (h.click(at["field"]), h.text("aŞ"))), ("cmd+A, type", lambda h: (h.click(at["field"]), h.cmd(0), h.text("n")))), read)
else:
    procs["target"].kill(); time.sleep(1)
    note = T / "note.txt"; note.write_text("".join(f"line{i} two three four\n" for i in range(200)))
    E = T / "electron"; E.mkdir(); (E / "package.json").write_text('{"name":"trial","main":"main.js"}')
    (E / "main.js").write_text("const {app,BrowserWindow}=require('electron');app.whenReady().then(()=>{const w=new BrowserWindow({x:20,y:80,width:900,height:600});w.loadURL('" + url + "')})")
    FOX = T / "fox"; FOX.mkdir(); (FOX / "user.js").write_text("".join(f'user_pref("{k}", {v});\n' for k, v in {"browser.aboutwelcome.enabled": "false", "browser.shell.checkDefaultBrowser": "false", "datareporting.policy.dataSubmissionEnabled": "false", "browser.startup.homepage_override.mstone": '"ignore"', "termsofuse.bypassNotification": "true"}.items()))
    cmd = {"textedit": ["open", "-a", "TextEdit", str(note)], "safari": ["open", "-a", "Safari", url], "electron": [os.environ.get("ELECTRON", "electron"), str(E)], "firefox": ["/Applications/Firefox.app/Contents/MacOS/firefox", "-profile", str(FOX), "-no-remote", url],
           "chrome": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={T/'chrome'}", "--window-position=20,80", "--window-size=900,600", url]}[which]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); prog = NAMES[which]
    for i in range(45):
        time.sleep(1); w = next((x for x in api._windows() if x.app == prog and x.rect[3] - x.rect[1] > 200), None)
        if w and (which == "textedit" or any(h_.startswith("zero") for h_ in heard)): break
    time.sleep(3)
    # to the left, so the user's window lies over nothing that is pressed
    ax = attr(AX.AXUIElementCreateApplication(w.pid), "AXWindows")[0]
    AX.AXUIElementSetAttributeValue(ax, "AXPosition", AX.AXValueCreate(AX.kAXValueCGPointType, Q.CGPoint(0, 80))); AX.AXUIElementSetAttributeValue(ax, "AXSize", AX.AXValueCreate(AX.kAXValueCGSizeType, Q.CGSize(900, 600))); time.sleep(1)
    w = api.window(w.number); print(which, w, heard[:6])
    if which == "textedit":
        area = None
        def look(el, d=0):
            if attr(el, "AXRole") == "AXTextArea": return el
            for k in attr(el, "AXChildren") or []:
                if d < 5 and (f := look(k, d + 1)): return f
        area = look(ax)
        def bar(): b = attr(attr(area, "AXParent"), "AXVerticalScrollBar"); return round(float(attr(b, "AXValue") or 0), 3) if b else None
        x, y = w.rect[0] + 40, w.rect[1] + 160
        def see(): return {"selected": attr(area, "AXSelectedText"), "bar": bar(), "menus": menus(w.pid), "start": (attr(area, "AXValue") or "")[:0], "n": len(attr(area, "AXValue") or "")}
        run("textedit", w, (("click", lambda h: h.click((x, y))), ("double", lambda h: h.click((x, y), n=2)), ("wheel", lambda h: h.wheel((x, y), -3)), ("wheel back", lambda h: h.wheel((x, y), 9)), ("draw", lambda h: h.draw((x, y), (x + 80, y + 40))),
            ("click, type", lambda h: (h.click((x, y)), h.text("aŞ"))), ("cmd+A, type", lambda h: (h.click((x, y)), h.cmd(0), time.sleep(.2))), ("right", lambda h: h.click((x, y), 1))), see)
    else:
        back(U); heard.clear()
        for d in range(60):  # the user goes over the page once: where does it lie?
            Q.CGEventPost(Q.kCGHIDEventTap, Q.CGEventCreateMouseEvent(None, 5, (200 + d, 450 + d % 20), 0)); time.sleep(.03)
        time.sleep(1); o = next((h_ for h_ in heard if h_.startswith("origin")), None); print("origin", o, heard[:5])
        if o is None:
            Q.CGEventPost(Q.kCGHIDEventTap, Q.CGEventCreateMouseEvent(None, 5, (200, 450), 0)); api.activate(w.pid); time.sleep(1)
            for d in range(60): Q.CGEventPost(Q.kCGHIDEventTap, Q.CGEventCreateMouseEvent(None, 5, (200 + d, 450 + d % 20), 0)); time.sleep(.03)
            time.sleep(1); o = next((h_ for h_ in heard if h_.startswith("origin")), None); print("origin in front", o, heard[:5]); back(U)
        ox, oy = (float(v) for v in o.split(" ")[1].split(","))
        p = lambda a, b: (ox + a, oy + b)
        run(which, w, (("click", lambda h: h.click(p(60, 170))), ("button", lambda h: h.click(p(100, 85))), ("double", lambda h: h.click(p(60, 170), n=2)), ("right", lambda h: h.click(p(60, 170), 1)), ("middle", lambda h: h.click(p(60, 170), 2)),
            ("wheel", lambda h: h.wheel(p(60, 170), -2)), ("draw", lambda h: h.draw(p(60, 170), p(160, 220))), ("field, type", lambda h: (h.click(p(60, 35)), h.text("aŞ"))), ("word", lambda h: h.click(p(40, 35), n=2)),
            ("hover", lambda h: (h.m(5, p(60, 170)), time.sleep(.05), h.m(5, p(80, 180)))),
            ("cmd+A, type", lambda h: (h.click(p(60, 35)), h.cmd(0), time.sleep(.1), h.text("n"))), ("native menu", lambda h: h.click(p(300, 75), 1))), lambda: menus(w.pid))
for p_ in procs.values(): p_.kill()
os._exit(0)
