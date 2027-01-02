"""The same made-up day in any number of ALICE homes, for the pictures that put the desktop app beside the web version
(scripts/ui_compare.mjs). Everything is written through ALICE's own functions, as the app itself would have written it,
so the pages show it with no answer made up on the way.

    seed(home, work, lang, now)      from Python, before the app of that home starts
    python scripts/ui_compare_demo.py HOME WORK [LANG] [NOW]

Give two homes the same WORK folder and the same NOW and both show the same paths, names and times.

What it writes: ALICE's own chat, still empty (the start screen); a chat with an answer, code and tool cards; more chats
than the rail shows at once; three scenes; tasks in the states Focus has, a suggestion and two scheduled tasks; files in
Prism, a web page among them; a finished project with a site (its preview runs in a frame); three notes in Memory.

    python scripts/ui_compare_demo.py --serve

is the stand-in for scripts/web_app/run.py, which starts the web version: it prints the same one line of JSON, with two
ordinary apps on two homes in place of the app and its web version. The pictures should then come out alike."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

DATES = '''from datetime import date


def days_between(start: date, end: date) -> int:
    """Days from start to end, counting both days."""
    return (end - start).days + 1
'''
SITE = """<!doctype html><meta charset="utf-8"><title>Ada</title>
<style>body{margin:0;font:18px/1.5 sans-serif;color:#222;background:#fff}header{padding:56px 48px;background:#fff3ea}
h1{margin:0 0 8px;font-size:44px}main{padding:32px 48px;display:grid;grid-template-columns:1fr 1fr;gap:20px}
section{border:1px solid #ddd;border-radius:12px;padding:20px}</style>
<header><h1>%s</h1><p id="say">%s</p></header><main><section><h2>1</h2><p>%s</p></section><section><h2>2</h2><p>%s</p></section></main>
<script>document.getElementById("say").dataset.ran = "1";</script>
"""

TEXT: dict[str, dict[str, Any]] = {
    "en": {
        "ask": "test_dates.py is failing, can you fix it?",
        "run": "Let me run the tests first to see what fails.",
        "read": "Both failures are one day short. Looking at the function:",
        "done": "Fixed. `days_between` counted only the days in between, now it counts both ends.\n\n"
                "| | Before | After |\n|---|---|---|\n| Same day | 0 | 1 |\n| Jan 1 to Jan 7 | 6 | 7 |\n\n"
                "```python\ndef days_between(start: date, end: date) -> int:\n    \"\"\"Days from start to end, counting both "
                "days.\"\"\"\n    return (end - start).days + 1\n```\n\nBoth tests pass now.",
        "chat": "Fix the failing date test",
        "chats": ["Plan the week", "A letter to the landlord", "Compare two laptops", "Recipe for Sunday", "Notes from the physics class",
                  "Rename the holiday photos", "A name for the cat", "Bus times to the airport", "Explain recursion once more",
                  "Budget for December", "Gift ideas", "Learn the Greek alphabet", "Fix the printer"],
        "scenes": [("Portfolio site", "mineral", "What we are building and why"), ("Flight notes", "cornflower", "Checklists and lessons"),
                   ("House budget", "cactus", "Bills and savings")],
        "tasks": [("Put December's expenses in a table", "needs_user", "The table is ready. Shall I add last year's December beside it?"),
                  ("Fit the portfolio site to a phone", "done", "The menu folds and no line is cut on a narrow screen."),
                  ("A cold start checklist", "unfinished", "The first two pages are written.")],
        "idea": ("Back up the notes folder", "Back up my notes folder", "Nothing has been saved since Monday."),
        "timed": [("Morning summary", "Prepare the summary of the day: calendar, mail, weather.", "0 8 * * 1-5"),
                  ("Weekly backup", "Copy the notes folder to the backup drive.", "0 20 * * 0")],
        "files": {"Cold start.md": "# Cold start\n\n1. Battery: ON\n2. APU: ON, wait for the green light\n3. Right engine: CRANK\n4. At 10% throttle: IDLE\n",
                  "December expenses.csv": "Item,Amount\nGroceries,6420\nPower,1180\nInternet,649\nTravel,1350\n",
                  "Portfolio.html": None},
        "site": ("Hi, I'm Ada.", "I build games and small tools.", "A cockpit panel in Unity.", "A small date library."),
        "project": ("Portfolio site", "A one-page portfolio that also reads well on a phone", "The site is ready: one page, no line cut on a phone."),
        "notes": {"People": "# People\n\n* **Ada** writes the code\n* **Selin** draws\n\nSee [[Projects]].\n",
                  "Projects": "# Projects\n\n* Portfolio site, with [[People]]\n* Flight notes\n\n#project\n",
                  "Preferences": "# Preferences\n\n* Short answers first, details after\n* Metric units\n"},
    },
    "tr": {
        "ask": "test_dates.py kırılıyor, düzeltir misin?",
        "run": "Önce testleri çalıştırıp neyin kırıldığına bakıyorum.",
        "read": "İki hata da bir gün eksik. Fonksiyona bakıyorum:",
        "done": "Düzeldi. `days_between` yalnız aradaki günleri sayıyordu, şimdi iki ucu da sayıyor.\n\n"
                "| | Önce | Sonra |\n|---|---|---|\n| Aynı gün | 0 | 1 |\n| 1 Ocak ile 7 Ocak | 6 | 7 |\n\n"
                "```python\ndef days_between(start: date, end: date) -> int:\n    \"\"\"Days from start to end, counting both "
                "days.\"\"\"\n    return (end - start).days + 1\n```\n\nİki test de geçiyor.",
        "chat": "Kırılan tarih testini düzelt",
        "chats": ["Haftayı planla", "Ev sahibine mektup", "İki dizüstünü karşılaştır", "Pazar için tarif", "Fizik dersinin notları",
                  "Tatil fotoğraflarını adlandır", "Kediye isim", "Havaalanına otobüs saatleri", "Özyinelemeyi bir daha anlat",
                  "Aralık bütçesi", "Hediye fikirleri", "Yunan alfabesini öğren", "Yazıcıyı düzelt"],
        "scenes": [("Portfolyo sitesi", "mineral", "Ne yapıyoruz ve neden"), ("Uçuş notları", "cornflower", "Kontrol listeleri ve dersler"),
                   ("Ev bütçesi", "cactus", "Faturalar ve birikim")],
        "tasks": [("Aralık harcamalarını tabloya dök", "needs_user", "Tablo hazır. Yanına geçen yılın Aralık ayını da ekleyeyim mi?"),
                  ("Portfolyo sitesini telefona sığdır", "done", "Menü katlanıyor, dar ekranda hiçbir satır kesilmiyor."),
                  ("Soğuk çalıştırma kontrol listesi", "unfinished", "İlk iki sayfa yazıldı.")],
        "idea": ("Notlar klasörünü yedekle", "Notlar klasörümü yedekle", "Pazartesiden beri yedek alınmadı."),
        "timed": [("Sabah özeti", "Günün özetini hazırla: takvim, posta, hava.", "0 8 * * 1-5"),
                  ("Haftalık yedek", "Notlar klasörünü yedek diske kopyala.", "0 20 * * 0")],
        "files": {"Soğuk çalıştırma.md": "# Soğuk çalıştırma\n\n1. Akü: AÇIK\n2. APU: AÇIK, yeşil ışığı bekle\n3. Sağ motor: MARŞ\n4. Yüzde 10 gazda: RÖLANTİ\n",
                  "Aralık harcamaları.csv": "Kalem,Tutar\nMarket,6420\nElektrik,1180\nİnternet,649\nYol,1350\n",
                  "Portfolyo.html": None},
        "site": ("Merhaba, ben Ada.", "Oyunlar ve küçük araçlar yapıyorum.", "Unity ile bir kokpit paneli.", "Küçük bir tarih kütüphanesi."),
        "project": ("Portfolyo sitesi", "Telefonda da rahat okunan tek sayfalık bir portfolyo", "Site hazır: tek sayfa, telefonda kesilen satır yok."),
        "notes": {"Kişiler": "# Kişiler\n\n* **Ada** kodu yazıyor\n* **Selin** çiziyor\n\nBakınız: [[Projeler]].\n",
                  "Projeler": "# Projeler\n\n* Portfolyo sitesi, [[Kişiler]] ile\n* Uçuş notları\n\n#proje\n",
                  "Tercihler": "# Tercihler\n\n* Önce kısa cevap, ayrıntı sonra\n* Metrik birimler\n"},
    },
}


def call(name: str, args: dict[str, Any], text: str, answer: str, n: int, error: bool = False) -> list[dict[str, Any]]:
    """One step as a chat keeps it: what ALICE said, the tool she called and what it answered."""
    cid = f"demo{n}"
    out: dict[str, Any] = {"role": "tool", "tool_call_id": cid, "content": ("ERROR: " if error else "") + answer}
    return [{"role": "assistant", "content": text, "tool_calls": [
        {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}, out]


def stamp(at: float, letters: str) -> str:
    """A chat's id of alice.session.new_session_id()'s shape, for a time of ours."""
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(at)) + "-" + letters


def seed(home: Path, work: Path, lang: str = "en", now: float | None = None) -> dict[str, Any]:
    """Writes the day. Returns the ids of what a page may be asked for: {"main", "chat", "project"}."""
    home, work, now = Path(home), Path(work), now or time.time()
    was = {k: os.environ.get(k) for k in ("ALICE_HOME", "ALICE_KASA")}
    os.environ["ALICE_HOME"] = str(home)
    os.environ.pop("ALICE_KASA", None)
    home.mkdir(parents=True, exist_ok=True)
    try:
        return _seed(home, work, TEXT.get(lang, TEXT["en"]), now)
    finally:
        for k, v in was.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _seed(home: Path, work: Path, t: dict[str, Any], now: float) -> dict[str, Any]:
    from alice import kasa, session, team_store
    from alice import work as work_list
    from alice.core.tasks import Task, TaskBook

    dates = work / "dates"
    dates.mkdir(parents=True, exist_ok=True)
    (dates / "dates.py").write_text(DATES, encoding="utf-8")

    def chat(sid: str, messages: list[dict[str, Any]], at: float, **meta: Any) -> str:
        f = session.save(sid, [{"role": "system", "content": ""}, *messages], dates)
        os.utime(f, (at, at))
        session.set_meta(sid, **meta)
        return sid

    def talk(ask: str, answer: str) -> list[dict[str, Any]]:
        return [{"role": "user", "content": ask}, {"role": "assistant", "content": answer}]

    # ALICE's own chat: no file yet, so the app opens it empty, with the greeting
    main = stamp(now - 86400 * 30, "main")
    work_list.set_main(main)
    test = {"command": "python -m pytest -q test_dates.py"}
    fixed = chat(stamp(now - 2300, "date"), [
        {"role": "user", "content": t["ask"]},
        *call("run_command", test, t["run"], "2 failed in 0.02s", 1, error=True),
        *call("read_file", {"path": "dates.py"}, t["read"], DATES, 2),
        *call("edit_file", {"path": "dates.py", "old_string": "(end - start).days", "new_string": "(end - start).days + 1"}, "", "ok", 3),
        *call("run_command", test, "", "2 passed in 0.01s", 4),
        {"role": "assistant", "content": t["done"]}], now - 2280, title=t["chat"])
    for i, name in enumerate(t["chats"]):
        at = now - 90000 - i * 50000
        chat(stamp(at, f"c{i:03d}"), talk(name, name + "."), at, title=name)
    for i, (name, tint, purpose) in enumerate(t["scenes"]):
        at = now - 5000 - i * 9000
        chat(stamp(at, f"s{i:03d}"), talk(purpose, purpose + "."), at, title=name, channel={"purpose": purpose, "tint": tint})
    for i, (name, outcome, says) in enumerate(t["tasks"]):
        at = now - 1300 - i * 4100
        todos = [{"content": name, "status": "done"}, {"content": says, "status": "done" if outcome == "done" else "pending"}]
        chat(stamp(at, f"t{i:03d}"), [{"role": "user", "content": name}, *call("todo_write", {"todos": todos}, "", "ok", 1),
                                      {"role": "assistant", "content": says}],
             at, title=name, task={"parent": main, "started": at - 600, "outcome": outcome})

    title, prompt, why = t["idea"]
    work_list.add_suggestion(title, prompt, why)
    with TaskBook() as book:
        for i, (name, what, cron) in enumerate(t["timed"]):
            book.save(Task(name=name, responsibility=what, trigger={"type": "schedule", "cron": cron}, created=now - 9000 + i, id=f"timed{i}"))

    sent = work / "sent"
    sent.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, (name, text) in enumerate(t["files"].items()):
        f = sent / name
        f.write_text(text if text is not None else SITE % t["site"], encoding="utf-8")
        rows.append({"path": str(f), "name": name, "size": f.stat().st_size, "ts": now - 600 - i * 5000, "sid": fixed})
    (home / "created.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    site = work / "portfolio"
    site.mkdir(parents=True, exist_ok=True)
    (site / "index.html").write_text(SITE % t["site"], encoding="utf-8")
    name, goal, summary = t["project"]
    project = "20261201-120000-demo"
    (team_store.projects_dir() / f"{project}.json").write_text(json.dumps({
        "id": project, "title": name, "goal": goal, "origin": "user", "cwd": str(site), "created": now - 90000, "updated": now - 80000,
        "status": "done", "finished": True, "summary": summary, "lead_last": summary, "review": True, "council": False, "members": [], "log": [],
    }, ensure_ascii=False), encoding="utf-8")

    if kasa.enabled() and kasa.ensure():
        inbox = next((p for p in kasa.vault_dir().iterdir() if p.is_dir() and p.name.endswith("Inbox")), kasa.vault_dir())
        for name, text in t["notes"].items():
            (inbox / f"{name}.md").write_text(text, encoding="utf-8")
    return {"main": main, "chat": fixed, "project": project}


def serve() -> None:
    """Two ordinary apps with the same day (see the top of the file)."""
    lang, now = os.environ.get("SHOTS_LANG", "en"), time.time()
    from tests.temp_folders import script_folder

    top = script_folder("ui-compare-")
    apps, urls = [], []
    try:
        for side in ("desktop", "web"):
            seed(top / side, top / "work", lang, now)
            env = {**os.environ, "SHOTS_HOME": str(top / side), "SHOTS_DEMO": "1", "SHOTS_WORK": str(top / "work"),
                   "SHOTS_LANG": lang, "ALICE_LANG": lang, "SHOTS_BUNDLE": "", "SHOTS_PORT": "0"}
            app = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "ui_shots_server.py")], env=env,
                                   stdout=subprocess.PIPE, text=True, encoding="utf-8")
            apps.append(app)
            assert app.stdout is not None
            urls.append(app.stdout.readline().strip())
        if not all(urls):
            raise SystemExit("an app did not start")
        print(json.dumps({"url": urls[1], "cookie": {"name": "", "value": ""}, "desktop_url": urls[0]}), flush=True)
        while all(app.poll() is None for app in apps):
            time.sleep(1)
        raise SystemExit("an app ended")
    finally:
        for app in apps:
            app.terminate()


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    if "--serve" in sys.argv:
        import signal

        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # so the two apps are ended too
        serve()
    else:
        print(json.dumps(seed(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:4], now=float(sys.argv[4]) if len(sys.argv) > 4 else None)))
