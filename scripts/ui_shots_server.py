"""Starts the ALICE app with a throwaway home and a fake model, for taking pictures of the interface
(scripts/ui_shots.mjs, .github/workflows/ui-shots.yml). Prints the desktop address on the
first line (with SHOTS_BUNDLE: the bundled phone UI's address on the second and a fake ALICE cloud's on the third) and
keeps running until it is stopped. Nothing here reaches a real account or model.

SHOTS_DEMO=1 gives the README pictures something to show (#230): a small project with a failing test in the working
folder, and a scripted model that, when asked, runs the test, reads the code, fixes it and runs the test again. The
tools really run (the test really fails and then passes); only the model's words are scripted. Asked for a page ("page",
"sayfa") it writes one and shows it, and a hello ("hello", "selam") it only answers. SHOTS_STREAM=1: its words come piece by piece, as a real model's do.

SHOTS_HOME: a home that is already filled (scripts/ui_compare_demo.py), in place of a new empty one; Memory is on there. SHOTS_SOCKET: listen on this Unix
socket instead of a port, with the key in ALICE_WEB_TOKEN, as one person's ALICE on the web does (scripts/web_app/run.py).
There the interface's language is the home's own setting, which the person can change; elsewhere SHOTS_LANG fixes it."""

from __future__ import annotations

import json
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.temp_folders import script_folder  # noqa: E402

HOME = {"ALICE_HOME": os.environ.get("SHOTS_HOME") or str(script_folder("alice-shots-")),
        "ALICE_KASA": os.environ.get("SHOTS_KASA") or ("1" if os.environ.get("SHOTS_HOME") else "0")}
os.environ.update(HOME)
LANG = os.environ.get("ALICE_LANG") or os.environ.get("SHOTS_LANG", "en")  # of the model's words, too
if not os.environ.get("SHOTS_SOCKET"):
    os.environ["ALICE_LANG"] = LANG
# The pictures show a made-up user, not whoever takes them (the app greets and labels the account by the login name)
if os.environ.get("SHOTS_DEMO") == "1":
    for var in ("LOGNAME", "USER", "LNAME", "USERNAME"):
        os.environ[var] = os.environ.get("SHOTS_USER", "ada")
# `python` in the demo's shell commands is this Python, the one with pytest
os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")

from alice.app.server import AppServer, AppState  # noqa: E402
from tests.conftest import FakeProvider, make_config  # noqa: E402

os.environ.update(HOME)  # the tests' own setting, which came with that import, isn't meant for this
Path(HOME["ALICE_HOME"]).mkdir(parents=True, exist_ok=True)

DATES = '''from datetime import date


def days_between(start: date, end: date) -> int:
    """Days from start to end, counting both days."""
    return (end - start).days
'''
TEST = '''from datetime import date

from dates import days_between


def test_same_day_counts_once():
    assert days_between(date(2026, 1, 1), date(2026, 1, 1)) == 1


def test_a_week():
    assert days_between(date(2026, 1, 1), date(2026, 1, 7)) == 7
'''
FIX = "    return (end - start).days + 1\n"

# What the scripted model says in each step after the user's message, in the interface language.
WORDS = {
    "en": {
        "title": "Fix the failing date test",
        "run": "Let me run the tests first to see what fails.",
        "read": "Both failures are one day short. Looking at the function:",
        "edit": "The docstring says both days count, but the subtraction leaves out the last one. Adding it:",
        "again": "Running the tests again:",
        "done": "Fixed. `days_between` counted the days *between* the two dates, but its docstring (and the tests) "
                "count both ends.\n\n| | Before | After |\n|---|---|---|\n| Same day | 0 | 1 |\n| Jan 1 to Jan 7 "
                "| 6 | 7 |\n\nThe change is one line in `dates.py`:\n\n```python\nreturn (end - start).days + 1\n```\n\n"
                "Both tests pass now.",
        "make": "I'll write it as one file that opens anywhere.",
        "file": "hello.html", "head": "Hello!", "line": "A small page, made by ALICE.",
        "made": "Here it is. It's one file, so you can open it anywhere or send it to someone.",
        "talk": "Hello! I'm here. Tell me what you need, and I'll get to it.",
    },
    "tr": {
        "title": "Kırılan tarih testini düzelt",
        "run": "Önce testleri çalıştırıp neyin kırıldığına bakıyorum.",
        "read": "İki hata da bir gün eksik. Fonksiyona bakıyorum:",
        "edit": "Docstring iki günün de sayıldığını söylüyor ama çıkarma son günü dışarıda bırakıyor. Ekliyorum:",
        "again": "Testleri yeniden çalıştırıyorum:",
        "done": "Düzeldi. `days_between` iki tarihin *arasındaki* günleri sayıyordu; docstring'i (ve testler) iki "
                "ucu da sayıyor.\n\n| | Önce | Sonra |\n|---|---|---|\n| Aynı gün | 0 | 1 |\n| 1 Ocak – 7 Ocak "
                "| 6 | 7 |\n\nDeğişiklik `dates.py` içinde tek satır:\n\n```python\nreturn (end - start).days + 1\n```"
                "\n\nİki test de geçiyor.",
        "make": "Her yerde açılan tek bir dosya olarak yazıyorum.",
        "file": "merhaba.html", "head": "Merhaba!", "line": "ALICE'in yaptığı küçük bir sayfa.",
        "made": "Hazır. Tek dosya, istediğin yerde açabilir ya da birine gönderebilirsin.",
        "talk": "Selam! Buradayım. Neye ihtiyacın olduğunu söyle, hemen başlayayım.",
    },
}


def _call(text: str, name: str, args: dict[str, Any], n: int) -> dict[str, Any]:
    return {"content": text, "tool_calls": [{"id": f"demo{n}", "type": "function",
                                             "function": {"name": name, "arguments": json.dumps(args)}}]}


def demo_model(lang: str):
    w = WORDS.get(lang, WORDS["en"])
    test = "python -m pytest -q -p no:cacheprovider test_dates.py"
    steps = [
        _call(w["run"], "run_command", {"command": test}, 1),
        _call(w["read"], "read_file", {"path": "dates.py"}, 2),
        _call(w["edit"], "edit_file", {"path": "dates.py", "old_string": "    return (end - start).days\n",
                                       "new_string": FIX}, 3),
        _call(w["again"], "run_command", {"command": test}, 4),
        {"content": w["done"]},
    ]
    page = (f'<!doctype html><meta charset="utf-8"><title>{w["head"]}</title><style>body{{margin:0;min-height:100vh;display:grid;'
            f'place-content:center;font:20px sans-serif;color:#222;background:#fff3ea}}</style><h1>{w["head"]}</h1><p>{w["line"]}</p>\n')
    pages = [_call(w["make"], "write_file", {"path": w["file"], "content": page}, 5), _call("", "send_file", {"paths": [w["file"]]}, 6),
             {"content": w["made"]}]

    def script(model: str, messages: list[dict[str, Any]], tools: Any = None, **kw: Any) -> Any:
        if not tools:  # a title or another side request: a short line
            return w["title"]
        last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
        done = sum(1 for m in messages[last_user:] if m.get("role") == "assistant")
        asked = str(messages[last_user].get("content") or "").lower() if messages else ""
        now = pages if re.search(r"\bpage\b|sayfa", asked) else [{"content": w["talk"]}] if re.search(r"\bhello\b|selam", asked) else steps
        return now[min(done, len(now) - 1)]

    return script


class Slow(FakeProvider):
    """SHOTS_STREAM: the reply's words come one after another."""

    def chat_stream(self, model: str, messages: Any, on_delta: Any, tools: Any = None, **kw: Any) -> Any:
        result = self.chat(model, messages, tools, **kw)
        for word in re.findall(r"\s*\S+\s*", str(result.message.get("content") or "")):
            on_delta(word)
            time.sleep(0.03)
        return result


def _png(w: int, h: int) -> bytes:
    """A small real PNG (a colour gradient), without Pillow."""
    import struct
    import zlib

    rows = b"".join(b"\x00" + bytes(v for x in range(w) for v in (40 + 180 * x // w, 90 + 120 * y // h, 200))
                    for y in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def sent_samples(work: Path) -> None:
    """Files "ALICE sent" for the phone's file card picture (#1206): an HTML page and a picture, listed in Create the
    way send_file lists them, so /api/created hands their paths to ui_shots.mjs and /api/file_get serves them."""
    from alice import work as work_list

    out = work / "sent"
    out.mkdir(parents=True, exist_ok=True)
    page = out / "karsilastirma.html"
    page.write_text("<!doctype html><title>Benchmark</title><h1>ALICE Theorem vs Opus</h1>", encoding="utf-8")
    pic = out / "onizleme.png"
    pic.write_bytes(_png(320, 200))
    work_list.record_created([{"path": str(p), "name": p.name, "size": p.stat().st_size} for p in (page, pic)], "")


def serve_bundle(folder: str) -> str:
    """SHOTS_BUNDLE=<folder made by scripts/bundle_phone_ui.py>: serve the phone UI the Android app carries from its own
    origin, the way the app does (#1214), and let that origin call this server's /api/v1. Returns the page's address
    (printed on the second line), or "" without a bundle."""
    if not folder:
        return ""
    import functools
    import threading
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    class Quiet(SimpleHTTPRequestHandler):
        extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".woff2": "font/woff2", ".webp": "image/webp",
                          ".js": "text/javascript"}

        def log_message(self, *args: Any) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=folder))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{httpd.server_address[1]}"
    os.environ["ALICE_APP_ORIGINS"] = origin
    return origin + "/ui/index.html"


class FakeCloud:
    """A stand-in for the ALICE account server's cloud chat (alice/account/cloud_app.py), for the phone's cloud picture.
    The real one answers signed requests at <server>/v1/app/api/v1/<op>; the Android app signs and forwards them, so the
    page only sees <base>/api/v1/<op>. This serves that, in memory, with one chat, and a switch (GET /__down?on=1|0) that
    makes it answer 503 like a server that can't be reached, so the page's outbox has something to wait out.
    GET /__stats says how many messages arrived, and how many times each client_message_id. The account server's own
    sign-in page is here too (/account, alice/account/pages.py), and GET /__qr a real QR code for the pictures; what the
    page asks (/v1/link/...) is answered by ui_shots.mjs, so no account is made and no mail is sent."""

    def __init__(self) -> None:
        import queue
        import threading

        self.lock = threading.Lock()
        self.down = False
        self.queue = queue
        self.subscribers: list = []
        self.sid = "20261221-091500-c1d2"  # an id of alice.session.new_session_id()'s shape, as the desktop checks
        self.sent: dict[str, int] = {}
        self.model = ""  # the pick of the chat
        self.turns: list[dict[str, Any]] = [
            {"type": "user", "text": "What should I plan for the week?"},
            {"type": "assistant", "text": "A light week: **Monday** deep work, **Wednesday** the review, **Friday** buffer.\n\n"
                                          "This chat lives on the ALICE cloud, so it answers with every computer off."},
        ]

    def publish(self, event: dict[str, Any]) -> None:
        with self.lock:
            for q in self.subscribers:
                q.put(event)

    def state(self) -> dict[str, Any]:
        return {"ok": True, "host": "cloud", "session": self.sid, "sid": self.sid, "busy": False, "running": [],
                "pending": [], "model": self.model or "gemini:gemini-3.5-flash", "mode": "ask", "model_ready": True, "model_menu": True}

    def models(self) -> dict[str, Any]:
        def group(name: str, label: str, *models: str) -> dict[str, Any]:
            return {"name": name, "label": label, "models": [{"ref": f"{name}:{m}", "model": m, "ok": True, "status": "", "main": i < 2}
                                                            for i, m in enumerate(models)]}

        return {"ok": True, "sid": self.sid, "picked": self.model, "default": "gemini:gemini-3.5-flash", "providers": [
            group("anthropic", "Claude", "claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"),
            group("gemini", "Gemini", "gemini-3.5-flash", "gemini-3.5-pro")]}

    def start(self) -> str:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import parse_qs, urlparse

        from types import SimpleNamespace

        from alice import qr
        from alice.account import pages

        cloud = self
        # A plain grey square where the server's owner puts Google's own picture, which isn't ours to draw.
        logo = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><rect width="20" height="20" rx="4" fill="#8a8a8a"/></svg>'
        door = SimpleNamespace(links=SimpleNamespace(host=""), passkeys=None, settings=SimpleNamespace(
            google=SimpleNamespace(logo=logo),
            notice="A sample of the text the server's owner writes here.\n\nWhat is kept, and who can read it."))

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                pass

            def reply(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                u = urlparse(self.path)
                if u.path == "/__down":
                    cloud.down = parse_qs(u.query).get("on", ["0"])[0] == "1"
                    return self.reply(200, {"down": cloud.down})
                if u.path == "/__qr":
                    text = "alice://approve#a-sample-for-the-pictures-0123456789"
                    return self.reply(200, {"svg": qr.svg(text), "modules": qr.modules(text)})
                if pages.serve(self, door, ""):  # type: ignore[arg-type]
                    return None
                if u.path == "/__stats":
                    return self.reply(200, {"sent": cloud.sent})
                op = u.path.removeprefix("/cloud/api/v1/")
                if not u.path.startswith("/cloud/api/v1/") or cloud.down:
                    return self.reply(503, {"error": "Cloud chat unavailable."})
                if op == "hello":
                    from alice.app.server import hello

                    return self.reply(200, {**hello(), "host": "cloud", "capabilities": ["chat", "events", "client_message_id"]})
                if op == "sessions":
                    return self.reply(200, [{"id": cloud.sid, "title": "Plan the week", "host": "cloud", "updated": time.time(),
                                             "cwd": "cloud"}])
                if op == "state":
                    return self.reply(200, cloud.state())
                if op == "models":
                    return self.reply(200, cloud.models())
                if op == "history":
                    return self.reply(200, list(cloud.turns))
                if op == "events":
                    q = cloud.queue.Queue()
                    with cloud.lock:
                        cloud.subscribers.append(q)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    try:
                        event: Any = {"type": "status", **cloud.state()}
                        while True:
                            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n" if event else b": ping\n\n")
                            self.wfile.flush()
                            try:
                                event = q.get(timeout=5)
                            except cloud.queue.Empty:
                                event = None
                    except OSError:
                        pass
                    finally:
                        with cloud.lock:
                            if q in cloud.subscribers:
                                cloud.subscribers.remove(q)
                    return None
                return self.reply(404, {"error": "Not found."})

            def do_POST(self) -> None:  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                op = urlparse(self.path).path.removeprefix("/cloud/api/v1/")
                if cloud.down:
                    return self.reply(503, {"error": "Cloud chat unavailable."})
                data = json.loads(body or b"{}")
                if op == "new":
                    return self.reply(200, cloud.state())
                if op == "resume":
                    return self.reply(200, {**cloud.state(), "ok": True})
                if op == "model":
                    cloud.model = str(data.get("ref") or "")
                    cloud.publish({"type": "status", "sid": cloud.sid, **cloud.state()})
                    return self.reply(200, cloud.state())
                if op in ("stop", "here"):
                    return self.reply(200, {"ok": True})
                if op == "send":
                    mid = data.get("client_message_id", "")
                    duplicate = mid in cloud.sent
                    cloud.sent[mid] = cloud.sent.get(mid, 0) + 1
                    if not duplicate:
                        text = data.get("text", "")
                        cloud.turns.append({"type": "user", "text": text, "client_message_id": mid})
                        answer = "Got it. This reply came from the cloud, with every computer off."
                        cloud.turns.append({"type": "assistant", "text": answer})
                        cloud.publish({"type": "user", "sid": cloud.sid, "text": text, "client_message_id": mid})
                        cloud.publish({"type": "stream_end", "sid": cloud.sid, "text": answer})
                    return self.reply(200, {"ok": True, "sid": cloud.sid, "client_message_id": mid, "duplicate": duplicate})
                return self.reply(404, {"error": "Not found."})

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{httpd.server_address[1]}/cloud"


class ShotsAccount:
    """The PC's account for the pictures: AccountClient.app and app_open (alice/app/cloud_chats.py) on the fake cloud,
    with no keys and no signing."""

    state = "approved"

    def __init__(self, base: str) -> None:
        self.base = base

    def app_open(self, method: str, rest: str, data: dict[str, Any] | None = None, *, timeout: float = 30) -> Any:
        import urllib.error
        import urllib.request

        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(f"{self.base}/api/v1/{rest}", data=body, method=method,
                                         headers={"Content-Type": "application/json"})
        try:
            return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - the fake cloud on 127.0.0.1
        except urllib.error.HTTPError as e:
            return e

    def app(self, method: str, rest: str, data: dict[str, Any] | None = None) -> tuple[int, Any]:
        response = self.app_open(method, rest, data)
        with response:
            raw = response.read()
        return response.status, json.loads(raw) if raw else None


def main() -> None:
    signal.signal(signal.SIGTERM, lambda *_a: sys.exit(0))  # so its folders go as well
    work = script_folder("alice-shots-work-")
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    if os.environ.get("SHOTS_DEMO") == "1":
        # SHOTS_WORK: a short folder of your own, so the pictures don't show this machine's temp path
        work = Path(os.environ.get("SHOTS_WORK") or work) / "dates"
        work.mkdir(parents=True, exist_ok=True)
        (work / "dates.py").write_text(DATES, encoding="utf-8")
        (work / "test_dates.py").write_text(TEST, encoding="utf-8")
        script = demo_model(LANG)
        factory = lambda pc: (Slow if os.environ.get("SHOTS_STREAM") else FakeProvider)("a", script)  # noqa: E731
        mode = "yolo"  # the demo's commands run without a question in the pictures
    else:
        factory = lambda pc: FakeProvider("a", [])  # noqa: E731
        mode = "auto"
        sent_samples(work)
    state = AppState(cfg, work, mode, provider_factory=factory)
    # /account/linked?link=shots is the browser's way back from a sign-in that worked; any other link ran out
    state.account.linked = lambda link, code: link == "shots"
    if os.environ.get("SHOTS_SOCKET"):
        from alice import i18n
        from alice.app import web_host

        cfg.data.setdefault("ui", {})["language"] = i18n.language()  # the home's own, which this made-up config doesn't know

        state.token, state.account_name = os.environ.pop(web_host.TOKEN), os.environ.get("SHOTS_NAME", "Ada")
        srv = web_host.listen_at(state, Path(os.environ["SHOTS_SOCKET"])).start()
        try:
            threading.Event().wait()
        finally:
            srv.stop()
    bundle = serve_bundle(os.environ.get("SHOTS_BUNDLE", ""))
    srv = AppServer(state, port=int(os.environ.get("SHOTS_PORT", "0"))).start()
    # With a bundle: the third line is the fake cloud's base address, for the phone's cloud picture (ui_shots.mjs), and
    # the desktop's Sessions list that cloud's chat beside its own (#1050 step 11), as a PC signed in to an account does.
    cloud_url = FakeCloud().start() if bundle else ""
    if cloud_url:
        from alice.app import cloud_chats

        account = ShotsAccount(cloud_url)
        cloud_chats.account_of = lambda _state: account
    print(srv.url + (f"\n{bundle}\n{cloud_url}" if bundle else ""), flush=True)
    try:
        while True:
            time.sleep(3600)
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
