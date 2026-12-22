"""Prism, the screen that makes things: what both pages share (alice/app/static/prism.js, prism.css) and the phone's own
part (dm-create.js, dm-create.css)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from alice.app.server import STATIC

JS = (STATIC / "dm-create.js").read_text(encoding="utf-8")
PRISM = (STATIC / "prism.js").read_text(encoding="utf-8")
PRISM_CSS = (STATIC / "prism.css").read_text(encoding="utf-8")
DESK = (STATIC / "lumiere.js").read_text(encoding="utf-8")
CSS = (STATIC / "dm-create.css").read_text(encoding="utf-8")
PAGE = (STATIC / "m.html").read_text(encoding="utf-8")
node = pytest.mark.skipif(shutil.which("node") is None, reason="node yok")


def _fn(name: str, src: str = JS) -> str:
    """The body of one top-level function (or `name = function`) in a script, dm-create.js unless told."""
    m = re.search(rf"^(?:async )?function {re.escape(name)}\(|^{re.escape(name)} = function \(", src, re.M)
    assert m, name
    return src[m.start():src.index("\n}", m.start())]


def test_the_phone_page_loads_create_after_dm():
    assert PAGE.index('href="/static/dm.css"') < PAGE.index('href="/static/dm-create.css"')
    assert PAGE.index('src="/static/dm.js"') < PAGE.index('src="/static/dm-create.js"')
    # dm.js no longer draws Create: one place does
    dm = (STATIC / "dm.js").read_text(encoding="utf-8")
    assert "renderProjects = function" not in dm and "renderProjects = function" in JS


@node
def test_phone_scripts_share_scope_without_conflicts(tmp_path):
    """m.html's scripts run in one global scope; a name declared twice breaks the whole phone page."""
    names = [n for n in re.findall(r'src="/static/([^"]+\.js)"', PAGE) if not n.endswith(".min.js")]
    assert names.index("dm.js") < names.index("dm-create.js")
    bundle = tmp_path / "phone.js"
    bundle.write_text("\n;\n".join((STATIC / n).read_text(encoding="utf-8") for n in names), encoding="utf-8")
    p = subprocess.run(["node", "--check", str(bundle)], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]


def _run_pure(script: str) -> object:
    pure = PRISM[PRISM.index("/* pure:start"):PRISM.index("/* pure:end */")]
    prelude = "const _ = (s, a) => s.replace(/\\{(\\w+)\\}/g, (m, k) => (a && k in a ? a[k] : m));\n"
    p = subprocess.run(["node", "-e", prelude + pure + "\nconsole.log(JSON.stringify((() => {" + script + "})()));"],
                       capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]
    return json.loads(p.stdout)


ROWS = [
    {"name": "report.docx", "ts": 100, "size": 5000},
    {"name": "shot 2.png", "ts": 300, "size": 90000},
    {"name": "shot 10.png", "ts": 200, "size": 1000},
    {"name": "budget.xlsx", "ts": 50, "size": 20000},
    {"name": "page.html", "ts": 400, "size": 700},
    {"name": "notes", "ts": 10, "size": 1},
]


@node
def test_files_sort_filter_and_search():
    out = _run_pure(f"""
      const rows = {json.dumps(ROWS)};
      const names = (o) => prView(rows, o).map((r) => r.name);
      return {{
        recent: names({{}}), name: names({{sort: "name"}}), size: names({{sort: "size"}}),
        images: names({{type: "image"}}), search: names({{q: "SHOT 1"}}), both: names({{type: "image", q: "budget"}}),
        types: prTypesIn(rows), kinds: rows.map((r) => prType(r.name)), ext: [prExt("a.jpeg"), prExt("notes")],
        untouched: rows.map((r) => r.name),
      }};
    """)
    assert out["recent"] == ["page.html", "shot 2.png", "shot 10.png", "report.docx", "budget.xlsx", "notes"]
    # numbers in names sort as numbers ("shot 2" before "shot 10"), letters ignore case
    assert out["name"] == ["budget.xlsx", "notes", "page.html", "report.docx", "shot 2.png", "shot 10.png"]
    assert out["size"][0] == "shot 2.png" and out["size"][-1] == "notes"
    assert out["images"] == ["shot 2.png", "shot 10.png"]
    assert out["search"] == ["shot 10.png"] and out["both"] == []
    # the filter offers only the types there are files of
    assert out["types"] == ["image", "page", "sheet", "doc", "other"]
    assert out["kinds"] == ["doc", "image", "image", "sheet", "page", "other"]
    assert out["ext"] == ["JPEG", ""]
    assert out["untouched"] == [r["name"] for r in ROWS]  # sorting copies, the loaded rows keep their order


def test_events_redraw_only_the_list_not_the_box():
    """Every "work"/"busy" event reloaded Create and rebuilt the whole screen: the text being typed in the box was wiped,
    the list jumped to the top and every picture was downloaded again."""
    render = _fn("renderProjects")
    built = render.index('v.querySelector(":scope > .dmc")')
    assert built < render.index("v.replaceChildren()")
    assert "dmcDrawList();" in render[built:render.index("v.replaceChildren()")]
    load = _fn("dmLoadCreated")
    assert "dmcDrawList()" in load and "renderProjects" not in load
    # the box keeps its draft even when the screen is built again (another tab replaced the view)
    assert "inp.value = DMC.draft" in _fn("dmcHero")
    # the same rows draw nothing new; only their times are brought up to date
    draw = _fn("dmcDrawList")
    assert draw.index("key === DMC.listKey") < draw.index("list.replaceChildren()")


def test_pictures_load_when_seen_and_are_kept():
    # nothing is fetched while the cards are drawn; a file is looked into when its card scrolls into view
    for item in (_fn("dmcItem"), _fn("luMadeCard", DESK), _fn("prLook", PRISM)):
        assert "dmFileBlob" not in item and "dmcThumbUrl" not in item and "prFill" not in item and "api(" not in item
    watch = _fn("prWatch", PRISM)
    assert "IntersectionObserver" in watch and "prFill" in watch
    assert "prWatch(ul" in _fn("dmcDrawList") and "prWatch(grid" in _fn("drawCreate", DESK)
    fill = _fn("prFill", PRISM)
    assert "PR_LOOKS.has(key)" in fill and "PR_LOOKS.size > 60" in fill  # read once, and not all kept for ever
    url = _fn("dmcThumbUrl")
    assert "DMC.thumbs.get(key)" in url and "URL.revokeObjectURL" in url


def test_make_it_keeps_the_text_until_the_task_starts():
    go = _fn("dmcGo")
    # a second tap while it starts does nothing, and a failed start leaves the text in the box
    assert go.index("if (DMC.busy) return;") < go.index('dmWorkAct("start"')
    assert go.index("if (!r || !r.id)") < go.index('inp.value = DMC.draft = ""')
    # a kind picked from the cards goes in front of the request, as on the computer
    assert "`${k.ask()}: ${v}`" in go


def test_the_list_leaves_room_for_the_tab_bar_and_respects_reduced_motion():
    # the bar stands under the page, not over it (test_app), so the list only needs its own end
    assert re.search(r"\.dmc-scroll \{[^}]*padding-bottom: 16px", CSS)
    assert "@media (prefers-reduced-motion: reduce)" in CSS and "@media (prefers-reduced-motion: reduce)" in PRISM_CSS
    # an image no longer shows at its own size over the list: it is cropped to its card
    assert re.search(r"\.pr-look > img \{[^}]*object-fit: cover", PRISM_CSS)
    assert re.search(r"\[data-view=grid\] \.pr-look \{ height: 122px", CSS)


def test_every_script_and_stylesheet_of_the_phone_page_is_served():
    """The server only serves the static files it lists: a file the page loads but the list lacks is a 404, and the
    phone draws Create with no styles (or not at all)."""
    from alice.app.server import STATIC_FILES

    wanted = set(re.findall(r'(?:src|href)="/static/([^"/]+\.(?:js|css))"', PAGE))
    wanted |= set(re.findall(r'@import url\("/static/([^"/]+\.css)"\)', PAGE))
    assert {"dm-create.js", "dm-create.css"} <= wanted
    assert not wanted - set(STATIC_FILES), sorted(wanted - set(STATIC_FILES))


def test_the_question_is_centred_and_names_the_box_on_both_pages():
    assert re.search(r"\.pr-open :is\(h1, h2\) \{[^}]*text-align: center", PRISM_CSS)
    desk = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<h1 id="createTitle" data-i18n>What shall ALICE make\?</h1>', desk)
    assert re.search(r'id="createInput"[^>]*aria-labelledby="createTitle"', desk)
    assert '"aria-labelledby", "dmcTitle"' in _fn("dmcHero")


@node
def test_a_small_look_reads_cells_as_a_spreadsheet_does():
    out = _run_pure("""
      return [prCells('a;"b, c";d\\n1;2;3', "x.csv", 5, 2), prCells('"Rent, May",900\\nPower,80', "x.csv", 1, 9), prCells("a\\tb,c", "x.tsv", 5, 5)];
    """)
    assert out == [[["a", "b, c"], ["1", "2"]], [["Rent, May", "900"]], [["a", "b,c"]]]


def test_a_file_seen_small_runs_nothing():
    """A card shows the file itself: a web page in a frame without scripts, everything else through DOMPurify or as text."""
    sheet = _fn("prSheet", PRISM)
    assert 'f.setAttribute("sandbox", "")' in sheet
    assert sheet.count("innerHTML") == sheet.count("DOMPurify.sanitize(") == 2
    assert "ALLOWED_ATTR: []" in PRISM


def test_each_picture_is_drawn_with_its_own_names():
    # a gradient or mask shared with a picture on a hidden page is not drawn at all
    art = _fn("prArt", PRISM)
    assert '"pr" + ++prArtN' in art
    assert set(re.findall(r'id="\$\{(\w+)\}(\w)"', art)) == {("id", "f"), ("id", "m"), ("id", "g")}
