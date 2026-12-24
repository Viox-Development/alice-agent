"""The pictures that put the desktop app beside its web version (scripts/ui_compare*.mjs, ui_compare_sheets.py).

No browser runs here. What can be checked without one: that every selector and function the pages are opened with is
still in the front end, how the two pictures are put together and compared, and that they survive the job's log."""

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
STATIC = ROOT / "alice" / "app" / "static"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node is not installed")


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sheets = load("ui_compare_sheets")


def node(code: str):
    pages = (SCRIPTS / "ui_compare_pages.mjs").as_uri()
    out = subprocess.run([NODE, "--input-type=module", "-e", f"import * as P from {json.dumps(pages)};\n{code}"],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def loaded_by(page: str) -> str:
    html = (STATIC / page).read_text(encoding="utf-8")
    names = re.findall(r'src="/static/([\w.-]+\.js)"', html)
    return "\n".join([html, *[(STATIC / n).read_text(encoding="utf-8") for n in names if not n.endswith(".min.js")]])


@needs_node
def test_every_selector_and_function_is_in_the_front_end():
    rows = node("console.log(JSON.stringify([...P.DESKTOP.map((p) => ['index.html', p]), ...P.PHONE.map((p) => ['m.html', p])]"
                ".map(([page, p]) => ({page, id: p.id, selectors: P.selectorsOf(p), functions: P.functionsOf(p)}))))")
    source = {page: loaded_by(page) for page in ("index.html", "m.html")}
    wrong = []
    for row in rows:
        text = source[row["page"]]
        for sel in row["selectors"]:
            bare = re.sub(r'\[[^\]]*\]', "", sel)
            for mark, name in re.findall(r"([#.])([A-Za-z][\w-]*)", bare):
                if not re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text):
                    wrong.append(f"{row['id']}: {mark}{name} in {sel}")
            for attr, value in re.findall(r'\[data-(sec|tab|pt|k)="([\w-]+)"\]', sel):
                if not re.search(rf'data-{attr}="{value}"|dataset\.{attr} = "{value}"|\["{value}", _', text):
                    wrong.append(f"{row['id']}: data-{attr}={value}")
        for fn in row["functions"]:
            if not re.search(rf"^(?:async )?function {fn}\(", text, re.M):
                wrong.append(f"{row['id']}: {fn}()")
    assert not wrong, "\n".join(wrong)


@needs_node
def test_every_settings_page_is_taken_on_both():
    pages = re.search(r"const SX_PAGES = \[(.*?)\n\];", (STATIC / "settings.js").read_text(encoding="utf-8"), re.S)
    assert pages
    tabs = re.findall(r'\["(\w+)", _\(', pages.group(1))
    got = node("console.log(JSON.stringify([P.SETTINGS, P.DESKTOP.map((p) => p.id), P.PHONE.map((p) => p.id)]))")
    assert got[0] == tabs
    # the desktop's "account" is the page the rail's Cloud row opens
    assert {f"settings-{t}" for t in tabs if t != "account"} | {"cloud"} <= set(got[1])
    assert {f"m-settings-{t}" for t in tabs} <= set(got[2])


@needs_node
def test_the_plan_is_dark_first_and_can_be_cut_down():
    rows = node("console.log(JSON.stringify([P.plan(), P.plan(['prism', 'wizard'])].map((l) => l.map((p) => [p.id, p.device, p.theme]))))")
    themes = [t for _, _, t in rows[0]]
    assert themes == sorted(themes) and 5 <= themes.count("light") <= 12
    assert len({(i, t) for i, _, t in rows[0]}) == len(rows[0])
    assert rows[1] and all("prism" in i or "wizard" in i for i, _, _ in rows[1])


@needs_node
def test_no_key_reaches_the_log():
    got = node("""console.log(JSON.stringify([
      P.plain("GET http://127.0.0.1:4000/api/events?t=abcDEF123 failed"),
      P.plain("refused /preview/JTop0TI4FW1ehsm0BfWsrMRM/2026-demo/index.html"),
      P.plain("token 980qotOIGhzSXIZfH8WG9y42e3VKO2Na is wrong"),
      P.plain("Cannot read properties of undefined (reading 'length')")]))""")
    assert got == ["GET http://127.0.0.1:4000/api/events failed", "refused /preview/…/2026-demo/index.html",
                   "token … is wrong", "Cannot read properties of undefined (reading 'length')"]


@needs_node
def test_a_long_page_is_shot_without_a_gap():
    got = node("console.log(JSON.stringify([P.stops(500, 600, 3), P.stops(1500, 600, 3), P.stops(9000, 600, 3), P.stops(0, 0, 3)]))")
    assert got[0] == [0] and got[3] == [0]
    assert got[1] == [0, 520, 1040] and len(got[2]) == 3


@needs_node
def test_the_web_versions_own_complaints_come_first():
    got = node("""const c = new P.Complaints();
      c.add("app", "console", "old", "home dark"); c.add("web", "console", "old", "home dark");
      c.add("web", "request", "GET /api/x?t=1 404", "chat dark"); c.add("web", "request", "GET /api/x?t=2 404", "focus dark");
      c.add("app", "csp", "z", "home dark"); console.log(JSON.stringify(c.lines()))""")
    assert got == ["web only | request GET /api/x 404 | web 2, app 0 | chat dark, focus dark",
                   "both | console old | web 1, app 1 | home dark", "app only | csp z | web 0, app 1 | home dark"]


def test_the_policy_stays_on_and_nothing_polls_past_it():
    text = (SCRIPTS / "ui_compare.mjs").read_text(encoding="utf-8")
    code = re.sub(r"^//.*$", "", text, flags=re.M)
    assert "bypassCSP" not in code and "waitForFunction" not in code 
    assert code.count(".route(") == 1 and '=== "/api/events" && !u.searchParams.has("t")' in code  # the app's phone page: its key
    assert "process.exitCode = 1" in code


def test_difference_says_how_much_and_where():
    a = Image.new("RGB", (800, 800), "white")
    b = a.copy()
    assert sheets.difference(a, b) == {"share": 0.0, "where": []}
    b.paste((255, 255, 240), (0, 0, 800, 400))  # too little to count
    b.paste("black", (400, 80, 480, 160))
    assert sheets.difference(a, b) == {"share": 1.0, "where": [(400, 80, 100)]}
    assert sheets.difference(a, b, 2)["where"][0][:2] == (160, 0)
    assert sheets.difference(a, a.crop((0, 0, 800, 400)))["share"] == 50.0  # a shorter page


def test_a_run_becomes_pictures_that_survive_the_log(tmp_path, monkeypatch, capsys):
    raw = tmp_path / "raw"
    raw.mkdir()
    rows = []
    for i in range(5):
        row = {"id": f"p{i}", "title": "Ayarlar, İzinler", "device": "desktop", "theme": "dark"}
        for side in ("app", "web"):
            files = [f"p{i}-{side}-{n}.png" for n in range(1, 3)]
            for f in files:
                Image.effect_noise((1440, 900), 40).convert("RGB").save(raw / f)
            row[side] = {"files": files, "still": True}
        rows.append(row)
    rows[4]["web"] = {"files": [], "missing": "#cloudRow"}
    (tmp_path / "pages.json").write_text(json.dumps(rows), encoding="utf-8")
    (tmp_path / "report.txt").write_text("MISSING web p4\n", encoding="utf-8")
    monkeypatch.setenv("SHOTS_BUDGET_MB", "6")
    monkeypatch.setattr(sys, "argv", ["x", str(tmp_path)])
    sheets.main()
    said = capsys.readouterr().out
    assert re.search(r"^p4 +dark +MISSING +web: #cloudRow$", said, re.M)
    out = tmp_path / "send"
    names = sorted(f.name for f in out.iterdir())
    assert names == [*[f"pair-p{i}-dark.jpg" for i in range(5)], "report.txt", "sheet-desktop-dark-01.jpg", "sheet-desktop-dark-02.jpg", "table.txt"]
    got = Image.open(out / "sheet-desktop-dark-01.jpg")
    assert got.width == 1600
    assert sum(f.stat().st_size for f in out.glob("*.jpg")) <= 6_000_000

    monkeypatch.setattr(sys, "argv", ["x", str(out)])
    load("ui_shots_log").main()
    lines = capsys.readouterr().out.splitlines()
    assert max(map(len, lines)) < 60_000
    log = tmp_path / "job.log"
    log.write_text("\n".join(f"2026-12-22T22:15:34.4162332Z {x}" for x in lines), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["x", str(log), str(tmp_path / "back")])
    load("ui_shots_join").main()
    for f in out.iterdir():
        assert (tmp_path / "back" / f.name).read_bytes() == f.read_bytes()


def test_the_demo_day_shows_in_the_app(tmp_path, monkeypatch):
    """What the pages are opened with is there: written by the seed, read by the app's own functions."""
    from alice import session, team_store, work
    from alice.site import find_entry

    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "home"))
    demo = load("ui_compare_demo")
    monkeypatch.setattr("alice.kasa.enabled", lambda *_: False)  # its installer takes seconds and has its own tests
    for lang in ("en", "tr"):
        home = tmp_path / lang
        ids = demo.seed(home, tmp_path / "work", lang, 1797978000.0)
        monkeypatch.setenv("ALICE_HOME", str(home))
        assert work.main_sid() == ids["main"] and not (session.sessions_dir() / f"{ids['main']}.json").exists()
        meta = session.load_meta()
        plain = [s for s, m in meta.items() if not m.get("channel") and not m.get("task")]
        assert len(plain) > 12  # more than the rail shows, so "Show all" is there
        loaded = session.load(ids["chat"])
        assert loaded and "```python" in loaded[1][-1]["content"] and any(m.get("tool_calls") for m in loaded[1])
        assert {t["outcome"] for t in work.list_tasks(meta, set(), session.sessions_dir())} == {"needs_user", "done", "unfinished"}
        assert [r["name"].rsplit(".", 1)[1] for r in work.list_created()] == ["md", "csv", "html"]
        project = team_store.list_projects()[0]
        assert project["id"] == ids["project"] and find_entry(Path(project["cwd"])) == "index.html"
