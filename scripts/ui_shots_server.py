"""Starts the ALICE app with a throwaway home and a fake model, for taking pictures of the interface
(scripts/ui_shots.mjs, .github/workflows/ui-shots.yml, scripts/readme_shots.mjs). Prints the desktop address on the
first line and keeps running until it is stopped. Nothing here reaches a real account or model.

SHOTS_DEMO=1 gives the README pictures something to show (#230): a small project with a failing test in the working
folder, and a scripted model that, when asked, runs the test, reads the code, fixes it and runs the test again. The
tools really run (the test really fails and then passes); only the model's words are scripted."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ALICE_HOME"] = tempfile.mkdtemp(prefix="alice-shots-")
os.environ["ALICE_KASA"] = "0"
os.environ.setdefault("ALICE_LANG", os.environ.get("SHOTS_LANG", "en"))
# The pictures show a made-up user, not whoever takes them (the app greets and labels the account by the login name)
if os.environ.get("SHOTS_DEMO") == "1":
    for var in ("LOGNAME", "USER", "LNAME", "USERNAME"):
        os.environ[var] = os.environ.get("SHOTS_USER", "ada")
# `python` in the demo's shell commands is this Python, the one with pytest
os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")

from alice.app.server import AppServer, AppState  # noqa: E402
from tests.conftest import FakeProvider, make_config  # noqa: E402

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

    def script(model: str, messages: list[dict[str, Any]], tools: Any = None, **kw: Any) -> Any:
        if not tools:  # a title or another side request: a short line
            return w["title"]
        last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
        done = sum(1 for m in messages[last_user:] if m.get("role") == "assistant")
        return steps[min(done, len(steps) - 1)]

    return script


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


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="alice-shots-work-"))
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    if os.environ.get("SHOTS_DEMO") == "1":
        # SHOTS_WORK: a short folder of your own, so the pictures don't show this machine's temp path
        work = Path(os.environ.get("SHOTS_WORK") or work) / "dates"
        work.mkdir(parents=True, exist_ok=True)
        (work / "dates.py").write_text(DATES, encoding="utf-8")
        (work / "test_dates.py").write_text(TEST, encoding="utf-8")
        script = demo_model(os.environ["ALICE_LANG"])
        factory = lambda pc: FakeProvider("a", script)  # noqa: E731
        mode = "yolo"  # the demo's commands run without a question in the pictures
    else:
        factory = lambda pc: FakeProvider("a", [])  # noqa: E731
        mode = "auto"
        sent_samples(work)
    state = AppState(cfg, work, mode, provider_factory=factory)
    bundle = serve_bundle(os.environ.get("SHOTS_BUNDLE", ""))
    srv = AppServer(state, port=int(os.environ.get("SHOTS_PORT", "0"))).start()
    print(srv.url + (f"\n{bundle}" if bundle else ""), flush=True)
    try:
        while True:
            time.sleep(3600)
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
