"""Trial only (#1126): the Android app in an emulator against the servers of trial/world.py. Taps and typing go through
Android's own input (adb shell input); the pages are only read over the WebView's/Chrome's debugging port."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import traceback
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from websockets.sync.client import connect

from trial.world import API, KEY, NAME, PASSWORD, PHONE, URL, Model, World

PKG = "com.hayatexe.alice"
OUT = Path(sys.argv[1])
APK = sys.argv[2]
SDK = int(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
results: list[tuple[str, str, str]] = []
shots = 0


def adb(*a, check=True, timeout=90, binary=False):
    p = subprocess.run(["adb", *a], capture_output=True, timeout=timeout)
    if check and p.returncode:
        raise AssertionError((a, p.returncode, p.stdout[-300:], p.stderr[-300:]))
    return p.stdout if binary else p.stdout.decode(errors="replace")


def sh(cmd, **kw):
    return adb("shell", cmd, **kw)


def shot(name):
    global shots
    shots += 1
    try:
        (OUT / f"{shots:02d}-{name}.png").write_bytes(adb("exec-out", "screencap", "-p", binary=True))
    except Exception as e:  # noqa: BLE001
        print("no screenshot:", e)


def wait(what, test, seconds=30.0, every=0.7):
    end, last = time.monotonic() + seconds, None
    while time.monotonic() < end:
        try:
            got = test()
            if isinstance(got, ET.Element) or got:  # an Element without children is falsy
                return got
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(every)
    raise AssertionError(f"waited {seconds:g} s for {what}; last error: {last!r}")


def blank():
    """Nothing is drawn on the screen (below the status bar)."""
    import io

    from PIL import Image

    im = Image.open(io.BytesIO(adb("exec-out", "screencap", "-p", binary=True))).convert("L")
    im = im.crop((0, im.height // 10, im.width, im.height * 9 // 10))
    lo, hi = im.getextrema()
    return hi - lo < 12


# ---- native screens
def nodes():
    sh("uiautomator dump /sdcard/ui.xml", check=False)
    root = ET.fromstring(adb("exec-out", "cat", "/sdcard/ui.xml", binary=True).decode("utf-8", "replace"))
    return list(root.iter("node"))


def box(n):
    x0, y0, x1, y1 = map(int, re.findall(r"\d+", n.get("bounds")))
    return x0, y0, x1, y1


def find(pattern, cls=None, where=None):
    for n in where or nodes():
        if cls and cls not in n.get("class", ""):
            continue
        if re.search(pattern, n.get("text", "") or n.get("content-desc", "") or ""):
            x0, y0, x1, y1 = box(n)
            if x1 > x0 and y1 > y0:
                return n


def tap_node(n):
    x0, y0, x1, y1 = box(n)
    sh(f"input tap {(x0 + x1) // 2} {(y0 + y1) // 2}")


def tap(pattern, cls=None, seconds=30.0, scroll=False):
    def go():
        n = find(pattern, cls)
        if n is None and scroll:
            sh("input swipe 500 1500 500 700 300")
            return None
        return n
    n = wait(f"“{pattern}” on the screen", go, seconds)
    tap_node(n)
    return n


def typed(text):
    sh("input text '" + text.replace(" ", "%s") + "'")


def texts():
    return [n.get("text") for n in nodes() if n.get("text")]


def crashes():
    log = adb("logcat", "-d", "-b", "crash", check=False)
    return [ln for ln in log.splitlines() if PKG in ln]


# ---- pages
class Page:
    def __init__(self, socket, port, match):
        adb("forward", f"tcp:{port}", f"localabstract:{socket}")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def look():
            tabs = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=5).read())
            return next((t for t in tabs if t.get("type") == "page" and re.search(match, t.get("url", ""))), None)
        t = wait(f"a page {match}", look, 60)
        self.ws = connect(re.sub(r"ws://[^/]+", f"ws://127.0.0.1:{port}", t["webSocketDebuggerUrl"]), origin=None, max_size=None, proxy=None, ping_interval=None)
        self.n = 0

    def js(self, code):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": "Runtime.evaluate", "params": {"expression": code, "returnByValue": True, "awaitPromise": True}}))
        while True:
            m = json.loads(self.ws.recv(timeout=20))
            if m.get("id") == self.n:
                r = m["result"]
                if "exceptionDetails" in r:
                    raise AssertionError(r["exceptionDetails"].get("exception", {}).get("description", "js error")[:200])
                return r["result"].get("value")

    def tap_until(self, expr, shown):
        for _ in range(4):
            self.tap(expr)
            time.sleep(1.5)
            if self.js(f"!!document.querySelector('{shown}')?.getBoundingClientRect().width"):
                return
            print("pressed again:", expr, [(n.get("class"), n.get("bounds")) for n in nodes() if "WebView" in n.get("class", "")])
        raise AssertionError(f"{expr} didn't open {shown}")

    def tap(self, expr, seconds=25.0):
        """A real touch in the middle of the element that the expression names."""
        if not expr.startswith("(") and "document" not in expr:
            expr = f"document.querySelector({json.dumps(expr)})"

        def where():
            return self.js("(()=>{const e=" + expr + """; if(!e||e.disabled) return null; e.scrollIntoView({block:'nearest'});
                const r=e.getBoundingClientRect(); if(!r.width||!r.height) return null;
                return [(r.x+r.width/2)*devicePixelRatio,(r.y+r.height/2)*devicePixelRatio]})()""")
        wait(expr, where, seconds)
        time.sleep(0.6)  # an animation, the keyboard
        x, y = wait(expr, where, seconds)
        every = nodes()
        same = [n for n in every if expr.startswith("document.querySelector(\"#") and n.get("resource-id") == expr[25:-2]]
        if len(same) == 1 and box(same[0])[2] > box(same[0])[0]:  # Android itself knows where the element is
            return tap_node(same[0])
        web = sorted((n for n in every if "WebView" in n.get("class", "")), key=lambda n: -(box(n)[3] - box(n)[1]))
        x0, y0 = box(web[0])[:2] if web else (0, 0)
        sh(f"input tap {int(x + x0)} {int(y + y0)}")
        time.sleep(0.5)

    def has(self, text, seconds=40.0):
        return wait(f"“{text}” in the page", lambda: text in (self.js("document.body.innerText") or ""), seconds)


def webview(match):
    pid = wait("the app's process", lambda: sh(f"pidof {PKG}", check=False).split())[0]
    return Page(f"webview_devtools_remote_{pid}", 9333, match)


def step(name):
    def deco(f):
        def run(*a):
            t = time.monotonic()
            try:
                note = f(*a) or ""
                got = "PASS"
            except Exception as e:  # noqa: BLE001
                got, note = "FAIL", f"{type(e).__name__}: {e}"[:700]
                traceback.print_exc()
                shot("fail-" + name.split()[0])
                try:
                    print("on the screen:", texts()[:40])
                    for k, p in [x for x in state.items() if isinstance(x[1], Page)]:
                        print("page", k, repr((p.js("location.href + ' | ' + document.body.innerText") or "")[-700:]))
                    print("in front:", re.findall(r"(?:topResumedActivity|mResumedActivity|ResumedActivity).*", sh("dumpsys activity activities", check=False))[:2])
                except Exception as e2:  # noqa: BLE001
                    print("no dump:", e2)
            results.append((name, got, note))
            print(f"RESULT | {name} | {got} | {time.monotonic() - t:.0f} s | {note}", flush=True)
            return got == "PASS"
        return run
    return deco


def asked(word):
    return sum(1 for w in Model.asked if word in w)


def compose(p, text):
    word = text.split()[-1]
    p.tap("#q")
    typed(text)  # the phone's keyboard may write the first letter large
    wait("the text in the composer", lambda: word in p.js("document.querySelector('#q').value"), 15)
    wait("the Send button", lambda: "end" in (p.js("document.querySelector('#go').getAttribute('aria-label')") or ""), 15)
    for _ in range(3):
        p.tap("#go")
        time.sleep(2)
        if word not in p.js("document.querySelector('#q').value"):
            return
        if "airplane" in state:
            return  # it stays in the composer: the step looks at it
        print("pressed Send again")


def answer(p, word, seconds=150.0):
    """Waits for the answer in the page; returns how long after the model's own answer it was there."""
    p.has("ANSWER-" + word, seconds)
    late = time.time() - Model.done[word]
    print(f"LATENCY {word}: in the page {late:.1f} s after the model answered")
    return f"{late:.0f} s after the model's answer"


def ready(p, seconds=150.0):
    """The page is there, with its styles."""
    t = time.monotonic()
    wait("the page with its styles", lambda: p.js("document.readyState==='complete' && !!window.AliceBackend && !!document.querySelector('#q') && "
         "getComputedStyle(document.querySelector('#dmTabs')).display!=='block' && document.querySelector('#root').getBoundingClientRect().height>200"), seconds)
    took = time.monotonic() - t
    slow = p.js("(()=>{const r=performance.getEntriesByType('resource').map(e=>e.duration).sort((a,b)=>a-b); return [r.length, Math.round(r[r.length>>1]||0), Math.round(r[r.length-1]||0), Math.round(performance.timing.loadEventEnd-performance.timing.navigationStart)]})()")
    print(f"PAGE ready after {took:.0f} s more; [requests, median ms, slowest ms, load ms] = {slow}")
    p.js("typeof es!=='undefined' && es && es.addEventListener('message', e=>(window.__t=window.__t||[]).push([Date.now(), e.data.slice(0,60), e.data.length]))")
    return f"load {slow[3] / 1000:.1f} s, {slow[0]} requests"


def offline(on):
    state["airplane"] = True
    if on:
        adb("reverse", "--remove", f"tcp:{API}")
    sh(f"cmd connectivity airplane-mode {'enable' if on else 'disable'}")
    wait("airplane mode", lambda: sh("settings get global airplane_mode_on").strip() == ("1" if on else "0"))
    if not on:
        adb("reverse", f"tcp:{API}", f"tcp:{API}")
        state.pop("airplane")


def notifications():
    dump = sh("dumpsys notification --noredact", check=False)
    out = []
    for block in dump.split("NotificationRecord(")[1:]:
        if f"pkg={PKG}" in block[:200]:
            t = re.search(r"android\.title=\w+ \((.*?)\)\n", block)
            x = re.search(r"android\.text=\w+ \((.*?)\)\n", block, re.S)
            out.append((t.group(1) if t else "", x.group(1) if x else ""))
    return out


# ---- the trial
w = World(OUT / "logs")
state: dict = {}


@step("a install, start, no crash")
def a_start():
    adb("install", "-r", "-g" if False else "-t", APK, timeout=300)
    adb("reverse", f"tcp:{API}", f"tcp:{API}")
    adb("logcat", "-c", check=False)
    sh(f"am start -W -n {PKG}/.MainActivity")
    wait("the first screen", lambda: find("Continue with your account"), 60)
    shot("first-screen")
    assert not crashes(), crashes()[:5]
    return sh(f"dumpsys package {PKG} | grep -m1 versionName").strip()


@step("b sign in with the account in the phone's browser")
def b_sign_in():
    tap("Advanced: your own server", scroll=True)
    n = wait("the address field", lambda: find("", "EditText"), 15)
    tap_node(n)
    typed(URL)
    sh("input keyevent 111")
    time.sleep(1)
    shot("own-server")
    tap("^Continue$", "Button", scroll=True)
    page = Page("chrome_devtools_remote", 9222, r"/account")
    wait("the sign-in page's buttons", lambda: page.js("[...document.querySelectorAll('section')].some(s=>!s.hidden)"), 30)
    shot("browser")
    view = page.js("[...document.querySelectorAll('section')].filter(s=>!s.hidden).map(s=>s.id).join()")
    print("the page shows", view, "| browser:", page.js("navigator.userAgent"))
    time.sleep(3)
    n = find("^No thanks$")
    if n is not None:  # Chrome's own question about its notifications
        tap_node(n)
        time.sleep(2)
    if "v-start" in view:
        page.tap_until("#to-password", "#user")
    elif "v-password" not in view:
        page.tap("#to-other")
        page.tap("#password")
    page.tap("#user")
    typed(NAME)
    page.tap("#secret")
    typed(PASSWORD)
    sh("input keyevent 66")
    page.tap("#otp")
    typed(w.totp())
    shot("browser-code")
    sh("input keyevent 66")

    def back():
        if find("Last step: say yes on another device") is not None:
            return True
        n = find("Open ALICE|Back to ALICE|Open$|Go back|^Continue$")
        if n is not None:
            print("pressed", n.get("text") or n.get("content-desc"))
            tap_node(n)
    try:
        wait("the app's waiting screen", back, 60, 2)
    finally:
        shot("waiting")
    return "the page came back to the app; the app waits for approval"


@step("b-fallback sign-in page's calls made by a script, the app opened with the page's own way back")
def b_scripted():
    prefs = sh(f"run-as {PKG} cat shared_prefs/alice_account.xml")
    url = re.search(r'name="link_url">([^<]+)<', prefs).group(1).replace("&amp;", "&")
    call = w.page(url)
    call("open")
    out = call("password", name=NAME, password=PASSWORD, totp_code=w.totp())
    assert out["next"] == "done" and out["back"].startswith("alice://linked"), out
    sh(f"am start -W -a android.intent.action.VIEW -d '{out['back']}' {PKG}")
    wait("the app's waiting screen", lambda: find("Last step: say yes on another device"), 40)


@step("c approval on the PC with the code")
def c_approve():
    def code():
        t = texts()
        i = t.index("Code")
        fp = t[t.index("This phone's fingerprint") + 1] if "This phone's fingerprint" in t else ""
        return (t[i + 1], fp) if re.search(r"\w{3}", t[i + 1]) and "…" not in t[i + 1] else None

    def seen():
        got = code() if "Code" in texts() else None
        if got and got[1]:
            return got
        sh("input swipe 500 1500 500 900 300")
    shown, fp = wait("the code and the fingerprint", seen, 40)
    shot("code")
    rows = [d for d in w.act("devices")["devices"] if d["kind"] == "phone"]
    assert len(rows) == 1 and rows[0]["state"] == "pending" and rows[0]["fingerprint"] == fp, (rows, fp)
    try:
        w.act("approve", device=rows[0]["id"], code="WRON-GCOD", fingerprint=fp)
        wrong = "ACCEPTED"
    except AssertionError as e:
        wrong = "refused"
        print("a wrong code:", str(e)[:200])
    assert wrong == "refused"
    w.act("approve", device=rows[0]["id"], code=shown, fingerprint=fp)
    wait("the app to see it", lambda: find("Open my chats"), 30)
    shot("let-in")
    assert [d["state"] for d in w.act("devices")["devices"] if d["kind"] == "phone"] == ["approved"]
    return f"phone {rows[0]['name']} approved; a wrong code was refused; same fingerprint on both sides"


def allow_notifications():
    if SDK >= 33:
        try:
            tap("^Allow$", seconds=12)
        except AssertionError:
            print("no permission question")


@step("d the PC's page through the account, LAN not available")
def d_page():
    sh("input keyevent 4")
    tap(r"· connected$", scroll=True, seconds=40)
    allow_notifications()
    prefs = sh(f"run-as {PKG} cat shared_prefs/alice.xml", check=False)
    assert "name=\"base\"" not in prefs and "name=\"relay\"" not in prefs, prefs
    p = state["pc"] = webview(r"pc\.alice\.invalid")
    p.js("document.title")
    wait("the composer", lambda: p.js("!!document.querySelector('#q') && document.querySelector('#q').getBoundingClientRect().width>0"), 60)
    try:
        load = ready(p, 90)
    except AssertionError:
        load = "never with its styles"
    shot("pc-page")
    if blank():
        errors = p.js("[...document.scripts].length + ' scripts, body: ' + getComputedStyle(document.body).display + ', root: ' + getComputedStyle(document.querySelector('#root')).height")
        said = adb("logcat", "-d", "-s", "chromium:*", check=False).splitlines()
        raise AssertionError(f"the page is loaded but the screen is blank ({errors}); " + " / ".join(x[-230:] for x in said if "CONSOLE" in x)[:900])
    log = (w.home / "gateway.log").read_text().splitlines()
    assert any("/m" in ln for ln in log), log[:5]
    print("gateway.log:", *log[:4], sep="\n  ")
    return f"{p.js('location.href')}; {len(log)} requests in the PC's gateway.log; no LAN or relay address in the app; {load}"


@step("e1 a message to the PC and its answer")
def e_message():
    p = state["pc"]
    compose(p, "hello TRIALpc1")
    late = answer(p, "TRIALpc1")
    shot("pc-answer")
    print("events:", p.js("JSON.stringify((window.__t||[]).slice(-12))"))
    assert asked("TRIALpc1") == 1, Model.asked
    return f"answer in the page {late}; the PC's model was asked once"


@step("e2 a message with a file to the PC")
def e_file():
    p = state["pc"]
    f = OUT / "trialnote.txt"
    f.write_text("the word is SECRETWORDx42\n")
    adb("push", str(f), "/sdcard/Download/trialnote.txt")
    sh("am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///sdcard/Download/trialnote.txt", check=False)
    p.tap("#plusBtn")
    p.tap("(()=>[...document.querySelectorAll('#sheet button, #sheet [role=button], .sheet button')].find(b=>/^\\s*File/.test(b.innerText)))()")
    time.sleep(3)
    shot("picker")
    try:
        tap("trialnote", seconds=12)
    except AssertionError:
        tap("Show roots", seconds=5)
        tap("^Downloads$", seconds=8)
        tap("trialnote", seconds=12)
    wait("the file's chip", lambda: "trialnote" in p.js("document.querySelector('#att').innerText"), 30)
    compose(p, "read it TRIALfile1")
    wait("the PC to answer", lambda: "TRIALfile1" in Model.done, 60)
    late = "seen by the model"
    shot("pc-file")
    words = next(x for x in Model.asked if "TRIALfile1" in x)
    copies = [str(c.relative_to(w.tmp)) for c in w.tmp.rglob("*trialnote*") if c.is_file() and c.read_bytes() == f.read_bytes()]
    assert copies or "SECRETWORDx42" in words, words[:400]
    return f"answer {late}; file's text in the model's message: {'SECRETWORDx42' in words}; same bytes on the PC: {copies[:2]}"


@step("f1 offline on the PC's page: nothing lost, nothing doubled")
def f_pc():
    p = state["pc"]
    offline(True)
    compose(p, "offline TRIALpcoff")
    time.sleep(8)
    shot("pc-offline")
    seen = p.js("[document.querySelector('#q').value, (document.querySelector('#toast')||{}).innerText||'', (document.querySelector('#offline')||{}).hidden, AliceBackend.kind, !!AliceBackend.outbox]")
    offline(False)
    time.sleep(35)
    shot("pc-online-again")
    alone = asked("TRIALpcoff")
    if alone == 0 and "TRIALpcoff" in p.js("document.querySelector('#q').value"):
        def again():
            p.tap("#go")
            time.sleep(4)
            return "TRIALpcoff" not in p.js("document.querySelector('#q').value")
        wait("the message to go out", again, 90)
    answer(p, "TRIALpcoff")
    assert asked("TRIALpcoff") == 1, asked("TRIALpcoff")
    return f"offline the page showed {seen}; sent by itself after coming back: {alone == 1}; the model got it once"


@step("g1 PC: reply notification with the app closed, over the account")
def g_pc():
    p = state["pc"]
    compose(p, "SLOW TRIALpcnote")
    wait("the model to be asked", lambda: asked("TRIALpcnote"), 20)
    close_app()
    got = wait("the notification", lambda: [n for n in notifications() if "ANSWER-TRIALpcnote" in n[1]], 60)
    print(f"LATENCY notification: {time.time() - Model.done['TRIALpcnote']:.1f} s after the model answered")
    sh("cmd statusbar expand-notifications", check=False)
    time.sleep(2)
    shot("pc-notification")
    print("notifications:", notifications())
    n = find("ANSWER-TRIALpcnote")
    if n is not None:
        tap_node(n)
        time.sleep(6)
        shot("from-notification")
    return f"{got[0]}"


def close_app():
    """Out of the recent apps, as a swipe does: the window goes, the notification service stays."""
    sh("input keyevent 3")
    time.sleep(1)
    task = re.search(r"#(\d+)[^\n]*" + PKG.replace(".", r"\."), sh("dumpsys activity activities"))
    if task:
        sh(f"am stack remove {task.group(1)}", check=False)
    time.sleep(1)
    left = re.search(r"Hist #\d+: ActivityRecord\{[^\n]*" + PKG.replace(".", r"\."), sh("dumpsys activity activities"))
    print("the app's window is gone:", not left, "| service:", "EventService" in sh(f"dumpsys activity services {PKG}"))


@step("g2 PC: approval request in a notification, Allow pressed there")
def g_allow():
    sh(f"am start -W -n {PKG}/.MainActivity")
    p = webview(r"pc\.alice\.invalid")
    ready(p)
    compose(p, "SLOW TRIALperm")
    wait("the model to be asked", lambda: asked("TRIALperm"), 20)
    close_app()
    got = wait("the question", lambda: [n for n in notifications() if "trialcmd" in n[1]], 60)
    assert not (w.tmp / "trialcmd.txt").exists() and not list(w.tmp.rglob("trialcmd.txt"))
    sh("cmd statusbar expand-notifications", check=False)
    time.sleep(2)
    shot("pc-permission")
    n = find("^Allow$", None)
    if n is None:
        tap_node(find("trialcmd"))
        time.sleep(1)
        n = find("^Allow$")
    if n is None:
        tap("Expand", seconds=8)
    tap("^Allow$", seconds=15)
    wait("the command to run on the PC", lambda: list(w.tmp.rglob("trialcmd.txt")), 40)
    sh("cmd statusbar collapse", check=False)
    return f"{got[0]}; after Allow the command ran on the PC"


@step("f2 cloud: page, message, answer")
def f_cloud():
    w.start_cloud()
    sh(f"am start -W -n {PKG}/.AccountActivity")
    tap("Chat in the cloud", seconds=40)
    p = state["cloud"] = webview(r"appassets")
    wait("the composer", lambda: p.js("!!document.querySelector('#q') && AliceBackend.kind==='cloud'"), 60)
    ready(p)
    time.sleep(3)
    shot("cloud-page")
    compose(p, "hello TRIALcl1")
    try:
        late = answer(p, "TRIALcl1", 90)
    except AssertionError:
        print("cloud: the model was asked", asked("TRIALcl1"), "| state", str(w.desk("GET", "/api/cloud/state"))[:600])
        print("cloud: sessions", str(p.js("AliceBackend.fetch('/api/sessions').then(r=>r.text())"))[:600])
        print("cloud: page state", p.js("JSON.stringify({sid:S.sid,busy:S.busy,es:es&&es.readyState,toast:document.querySelector('#toast').innerText})"))
        print("cloud: events", p.js("JSON.stringify((window.__t||[]).slice(-12))"))
        raise
    shot("cloud-answer")
    assert asked("TRIALcl1") == 1
    return f"answer from the account's cloud core {late}"


@step("f3 cloud: queued in airplane mode, sent exactly once")
def f_queue():
    p = state["cloud"]
    offline(True)
    compose(p, "queued TRIALcl2")
    wait("the outbox", lambda: p.js("AliceBackend.outbox.list().then(l=>l.length)") == 1, 30)
    shot("cloud-queued")
    compose(p, "queued TRIALcl3")
    wait("the outbox", lambda: p.js("AliceBackend.outbox.list().then(l=>l.length)") == 2, 30)
    assert asked("TRIALcl2") == 0
    # the app is killed meanwhile and opened again offline: the queue must still be there
    sh(f"am force-stop {PKG}")
    sh(f"am start -W -n {PKG}/.MainActivity")
    p = state["cloud"] = webview(r"appassets")
    kept = wait("the queue after a restart", lambda: p.js("window.AliceBackend && AliceBackend.outbox.list().then(l=>l.length)") == 2, 60)
    shot("cloud-queued-restart")
    offline(False)
    p.has("ANSWER-TRIALcl3", 90)
    time.sleep(20)
    shot("cloud-sent")
    n = (asked("TRIALcl2"), asked("TRIALcl3"))
    left = p.js("AliceBackend.outbox.list().then(l=>l.length)")
    order = [x for x in Model.asked if "TRIALcl2" in x or "TRIALcl3" in x]
    assert left == 0, left
    assert n[1] == 1 and n[0] in (0, 1), (n, order)
    page = p.js("document.body.innerText").lower()
    counts = {k: page.count("queued " + k.lower()) for k in ("TRIALcl2", "TRIALcl3")}
    assert counts == {"TRIALcl2": 1, "TRIALcl3": 1}, counts
    return f"kept through an app kill: {kept}; outbox empty; model asked {n} times; bubbles {counts}"


@step("g3 cloud: reply notification with the app closed")
def g_cloud():
    p = state["cloud"]
    compose(p, "SLOW TRIALclnote")
    wait("the model to be asked", lambda: asked("TRIALclnote"), 20)
    close_app()
    got = wait("the notification", lambda: [n for n in notifications() if "ANSWER-TRIALclnote" in n[1]], 60)
    sh("cmd statusbar expand-notifications", check=False)
    time.sleep(2)
    shot("cloud-notification")
    return f"{got}"


@step("h old WebView: the message to update Android System WebView")
def h_old():
    sh(f"am start -W -n {PKG}/.AccountActivity")
    tap("Chat in the cloud", seconds=40)
    n = wait("the message", lambda: find("Update Android System WebView"), 40)
    shot("old-webview")
    return n.get("text")


def small():
    """The pictures in the log too, small: where the artifact can't be fetched (as scripts/ui_shots_log.py)."""
    import base64
    import io

    from PIL import Image

    for f in sorted(OUT.glob("*.png")):
        try:
            im = Image.open(f).convert("RGB")
            im.thumbnail((420, 900))
            b = io.BytesIO()
            im.save(b, "JPEG", quality=55)
            print(f"SHOT {f.stem}.jpg 1/1 {base64.b64encode(b.getvalue()).decode()}", flush=True)
        except Exception as e:  # noqa: BLE001
            print("no picture:", f.name, e)


def seen(p):
    """What the page's open event stream has handed to the page, and what the page shows."""
    return p.js("JSON.stringify({events:(window.__t||[]).length, bytes:(window.__t||[]).reduce((n,x)=>n+x[2],0), stream:es&&es.readyState})")


@step("s1 PC page: live answer, then 80 KB of events")
def s_pc():
    p = state["pc"]
    compose(p, "hello TRIALpcone")
    wait("the model", lambda: "TRIALpcone" in Model.done, 30)
    time.sleep(45)
    first = ("ANSWER-TRIALpcone" in p.js("document.body.innerText"), seen(p))
    w.desk("POST", "/api/send", {"text": "BIG TRIALpcbig"})
    time.sleep(35)
    shot("pc-after-big")
    second = ("ANSWER-TRIALpcone" in p.js("document.body.innerText"), seen(p))
    return f"45 s after the model answered: in the page {first}; after 80 KB more: {second}"


@step("s2 cloud page: live answer, then 80 KB of events")
def s_cloud():
    w.start_cloud()
    sh(f"am start -W -n {PKG}/.AccountActivity")
    tap("Chat in the cloud", seconds=40)
    p = state["cloud"] = webview(r"appassets")
    ready(p)
    time.sleep(12)
    compose(p, "hello TRIALclone")
    wait("the model", lambda: "TRIALclone" in Model.done, 30)
    time.sleep(45)
    first = ("ANSWER-TRIALclone" in p.js("document.body.innerText"), seen(p))
    compose(p, "BIG TRIALclbig")
    time.sleep(35)
    second = ("ANSWER-TRIALclone" in p.js("document.body.innerText"), seen(p))
    shot("cloud-after-big")
    return f"45 s after the model answered: in the page {first}; after 80 KB more: {second}"


def static_files(p):
    return p.js("JSON.stringify(performance.getEntriesByType('resource').filter(e=>e.name.includes('/static/')).reduce((o,e)=>(o[e.responseStatus]=(o[e.responseStatus]||0)+1,o),{}))")


@step("s3 PC page opened again: the app still running, and after a cold start")
def s_again():
    n = len((w.home / "gateway.log").read_text().splitlines())
    close_app()
    sh(f"am start -W -n {PKG}/.MainActivity")
    p = webview(r"pc\.alice\.invalid")
    time.sleep(20)
    shot("pc-warm")
    warm = static_files(p), p.js("typeof S"), p.js("getComputedStyle(document.querySelector('#dmTabs')).display")
    log = (w.home / "gateway.log").read_text().splitlines()[n:]
    said = [x[-200:] for x in adb("logcat", "-d", "-s", "chromium:*", check=False).splitlines() if "502" in x][-2:]
    print("warm: 304 from the PC:", sum(x.endswith(" 304") for x in log), "of", len(log), "| console:", said)
    sh(f"am force-stop {PKG}")
    sh(f"am start -W -n {PKG}/.MainActivity")
    p = state["pc"] = webview(r"pc\.alice\.invalid")
    time.sleep(20)
    shot("pc-cold")
    cold = static_files(p), p.js("typeof S"), p.js("getComputedStyle(document.querySelector('#dmTabs')).display")
    return f"static files by status, S, tab bar: warm {warm}, cold {cold}"


def main():
    print("Android", sh("getprop ro.build.version.release").strip(), "API", sh("getprop ro.build.version.sdk").strip(), sh("getprop ro.build.fingerprint").strip())
    print("WebView", re.findall(r"Current WebView package.*", sh("dumpsys webviewupdate"))[:1], "| Chrome", sh("dumpsys package com.android.chrome | grep -m1 versionName", check=False).strip())
    try:
        w.start()
        print("the account server, the PC and its gateway are up:", w.account, "| PC phone server on port", PHONE)
        ok = a_start() and (b_sign_in() or b_scripted()) and c_approve()
        if ok and SDK < 30:
            ok = d_page() and e_message()
            w.start_cloud()
            h_old()
        elif ok:
            if d_page():
                e_file()
                s_pc()
                s_again()
                g_pc()
                sh(f"am force-stop {PKG}")
                g_allow()
            s_cloud()
    finally:
        print("crashes of the app:", crashes()[:5] or "none")
        (OUT / "logcat.txt").write_text(adb("logcat", "-d", check=False), encoding="utf-8")
        w.stop()
        log = (w.logs / "pc-gateway.log")
        if log.exists():
            lines = log.read_text().splitlines()
            print(len(lines), "lines in the PC's gateway.log; not 200:", [x for x in lines if not x.endswith(" 200")][:15])
            print(*lines[:75:6], sep="\n")
        small()
        print("\n==== results")
        for r in results:
            print("RESULT |", " | ".join(r))
    assert KEY
    sys.exit(0 if results and all(r[1] == "PASS" for r in results) else 1)


if __name__ == "__main__":
    main()
