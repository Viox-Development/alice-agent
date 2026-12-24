"""Trial for #1175: ALICE's core and window on a GitHub Windows runner, idle for 15 minutes, and the built-in browser's
idle close with the shipped 600 s. Temporary; not for main.   python trial/idle_measure.py OUT fresh|long [idle_minutes]"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT, KIND = Path(sys.argv[1]).resolve(), sys.argv[2]
IDLE = float(sys.argv[3]) if len(sys.argv) > 3 else 15
CPU_S = "30" if IDLE >= 5 else "3"
OUT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="alice-idle-"))
HOME = WORK / "home"
HOME.mkdir()
ENV = {**os.environ, "ALICE_HOME": str(HOME), "PYTHONUTF8": "1", "ALICE_LANG": "en"}
for k in list(ENV):
    if k.endswith(("_API_KEY", "_TOKEN")):
        ENV.pop(k)
if sys.platform == "win32":  # to ask the window's own page what it shows; ALICE keeps switches already in here
    ENV["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = "--remote-debugging-port=9333 --remote-allow-origins=*"
os.environ["ALICE_HOME"] = str(HOME)
T0 = time.monotonic()


def say(*a: object) -> None:
    line = f"[{time.monotonic() - T0:7.1f}s] " + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(OUT / "trial.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def seed() -> str:
    """A long chat of 530 rows as the app shows them: questions, tool calls and written answers with lists and code."""
    from alice import session

    sid, msgs = session.new_session_id(), [{"role": "system", "content": "x"}]
    para = ("The adapter reads the table once, keeps the rows it needs and writes them back in one go. **Two things** to "
            "watch: the lock and the order of the columns. ") * 3
    for i in range(133):  # 4 rows each: question, tool call, short answer, long answer
        msgs += [{"role": "user", "content": f"Question {i}: how does part {i} work, and what should I check first?"},
                 {"role": "assistant", "content": f"I'll look at part {i}.", "tool_calls": [{"id": f"c{i}", "type": "function",
                  "function": {"name": "read_file", "arguments": json.dumps({"path": f"src/part_{i}.py"})}}]},
                 {"role": "tool", "tool_call_id": f"c{i}", "content": "\n".join(f"{n}: value_{n} = compute({n})" for n in range(40))},
                 {"role": "assistant", "content": f"## Part {i}\n\n{para}\n\n- first check `part_{i}.py`\n- then the *tests*\n- then "
                  f"the log\n\n```python\ndef part_{i}(rows):\n    return [r for r in rows if r.ok]\n```\n\n| a | b |\n|---|---|\n| {i} | x |\n"}]
    session.save(sid, msgs, WORK)
    return sid


def api(path: str, body: dict | None = None) -> dict:
    info = json.loads((HOME / "app.json").read_text(encoding="utf-8"))
    base, _, tok = info["url"].partition("/?t=")
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"X-Alice-Token": tok.split("&")[0], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:  # noqa: S310 - this computer
        return json.load(r)


def page(js: str) -> object:
    from websockets.sync.client import connect

    with urllib.request.urlopen("http://127.0.0.1:9333/json", timeout=5) as r:  # noqa: S310
        tab = next(p for p in json.load(r) if p.get("type") == "page")
    with connect(tab["webSocketDebuggerUrl"], max_size=None, proxy=None) as ws:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": js, "returnByValue": True}}))
        while True:
            m = json.loads(ws.recv(timeout=20))
            if m.get("id") == 1:
                return m["result"].get("result", {}).get("value", m)


def shot(name: str) -> None:
    try:
        from PIL import ImageGrab

        ImageGrab.grab().convert("RGB").save(OUT / f"{name}.jpg", quality=70)
    except Exception as e:  # noqa: BLE001
        say("no picture:", e)


def measure(name: str) -> dict:
    """The tool as the issue asks for it: --detail for the reader, --json for the figures, the same 30 s."""
    cmd = [sys.executable, "-m", "alice.resources", "--cpu-seconds", CPU_S]
    a = subprocess.Popen([*cmd, "--detail"], env=ENV, stdout=subprocess.PIPE, text=True, encoding="utf-8", cwd=ROOT)
    b = subprocess.run([*cmd, "--json"], env=ENV, capture_output=True, text=True, encoding="utf-8", cwd=ROOT, check=False)
    text = a.communicate()[0]
    (OUT / f"{name}.txt").write_text(text, encoding="utf-8")
    (OUT / f"{name}.json").write_text(b.stdout, encoding="utf-8")
    say(f"== {name}\n{text}")
    return json.loads(b.stdout)


def total(m: dict) -> str:
    t = m["total"]
    return (f"RAM {t['ram_mb']} MB, private {t['private_mb']} MB, VRAM {t['vram_mb']} MB, CPU {t['cpu_percent']} %, {t['processes']} processes; "
            + ", ".join(f"{p['part']} {p['ram_mb']}" for p in m["parts"]))


def state(js: str = "JSON.stringify({title: document.title, elements: document.querySelectorAll('*').length, rows: document.querySelectorAll('#log > *, .msg').length, "
                    "wizard: !!(document.querySelector('#wizard') && !document.querySelector('#wizard').hidden), vis: document.visibilityState, text: document.body.innerText.slice(0, 160)})") -> object:
    try:
        return page(js)
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def main() -> int:
    from alice.config import init_home

    init_home()
    cfg = HOME / "config.toml"
    s = cfg.read_text(encoding="utf-8")
    head, _, tail = s.partition("\n[update]\n")
    cfg.write_text(head + "\n[update]\n" + tail.replace('mode = "auto"', 'mode = "off"', 1), encoding="utf-8")  # not a real install
    import tomllib

    c = tomllib.loads(cfg.read_text(encoding="utf-8"))
    say("config:", {"update": c["update"]["mode"], "voice": c["voice"]["enabled"], "resources": c["resources"], "quick": c["quick"]["enabled"], "hud": c["hud"]["enabled"]})
    sid = seed() if KIND == "long" else ""
    log = open(OUT / "core.out.txt", "w", encoding="utf-8")
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    core = subprocess.Popen([sys.executable, "-m", "alice", "core", "run"], env=ENV, stdout=log, stderr=log, cwd=WORK, creationflags=flags)
    end = time.monotonic() + 120
    while not (HOME / "app.json").exists():
        if core.poll() is not None or time.monotonic() > end:
            say("the core did not come up", core.poll())
            return 1
        time.sleep(0.5)
    say("core is up, pid", core.pid, "/api/state answers:", bool(api("/api/state")))
    if sid:
        r = api("/api/resume", {"id": sid})
        say("long chat open:", r.get("ok"), "rows:", len(r.get("history") or []))
    if sys.platform == "win32":
        r = subprocess.run([sys.executable, "-m", "alice", "app"], env=ENV, cwd=WORK, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
        say("alice app ended with", r.returncode, (r.stdout + r.stderr)[-300:])
    time.sleep(30 if IDLE >= 5 else 5)
    say("the window's page:", state())
    shot("start")
    start = time.monotonic()
    sums = {}
    for at in (0.0, IDLE / 3, IDLE * 2 / 3, IDLE):
        time.sleep(max(0.0, start + at * 60 - time.monotonic()))
        name = f"idle-{at:04.1f}min"
        sums[name] = total(measure(name))
    say("the window's page:", state())
    shot("end")
    if KIND == "fresh":
        import psutil

        def browser() -> list[int]:
            got = []
            for p in psutil.process_iter(["pid", "cmdline"]):
                if "builtin-browser" in " ".join(p.info["cmdline"] or []):
                    got.append(p.info["pid"])
            return got

        say("built-in browser before:", len(browser()), "processes")
        say("navigate:", api("/api/browser/input", {"type": "navigate", "url": "data:text/html,<h1>idle test</h1>"}))
        used = time.monotonic()
        time.sleep(5)
        say("built-in browser open:", len(browser()), "processes")
        sums["browser-open"] = total(measure("browser-open"))
        gone = None
        limit = 720 if IDLE >= 5 else 60
        while time.monotonic() - used < limit:
            if not browser():
                gone = time.monotonic() - used
                break
            time.sleep(5)
        say(f"BROWSER RELEASED after {gone:.0f} s without use" if gone else f"BROWSER STILL THERE after {limit} s: {len(browser())}")
        time.sleep(20)
        sums["browser-gone"] = total(measure("browser-gone"))
    say("SUMMARY", KIND)
    for k, v in sums.items():
        say(f"  {k}: {v}")
    (OUT / "summary.json").write_text(json.dumps(sums, indent=1), encoding="utf-8")
    subprocess.run([sys.executable, "-m", "alice", "core", "stop"], env=ENV, cwd=WORK, timeout=60, check=False)
    try:
        core.wait(20)
    except subprocess.TimeoutExpired:
        core.kill()
    for f in ("core.log", "app.log"):
        if (HOME / f).exists():
            (OUT / f).write_bytes((HOME / f).read_bytes())
    return 0


if __name__ == "__main__":
    sys.exit(main())
