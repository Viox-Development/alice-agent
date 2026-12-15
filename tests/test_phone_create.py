"""The phone's Create screen (alice/app/static/dm-create.js and dm-create.css)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from alice.app.server import STATIC

JS = (STATIC / "dm-create.js").read_text(encoding="utf-8")
CSS = (STATIC / "dm-create.css").read_text(encoding="utf-8")
PAGE = (STATIC / "m.html").read_text(encoding="utf-8")
node = pytest.mark.skipif(shutil.which("node") is None, reason="node yok")


def _fn(name: str) -> str:
    """The body of one top-level function (or `name = function`) in dm-create.js."""
    m = re.search(rf"^(?:async )?function {re.escape(name)}\(|^{re.escape(name)} = function \(", JS, re.M)
    assert m, name
    end = JS.index("\n}", m.start())
    return JS[m.start():end]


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
    pure = JS[JS.index("/* pure:start"):JS.index("/* pure:end */")]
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
      const names = (o) => dmcView(rows, o).map((r) => r.name);
      return {{
        recent: names({{}}), name: names({{sort: "name"}}), size: names({{sort: "size"}}),
        images: names({{type: "image"}}), search: names({{q: "SHOT 1"}}), both: names({{type: "image", q: "budget"}}),
        types: dmcTypesIn(rows), kinds: rows.map((r) => dmcType(r.name)), ext: [dmcExt("a.jpeg"), dmcExt("notes")],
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
    item = _fn("dmcItem")
    # no picture is fetched while the list is drawn; it waits for the row to scroll into view
    assert "dmFileBlob" not in item and "dmcThumbUrl" not in item
    watch = _fn("dmcWatchThumbs")
    assert "IntersectionObserver" in watch and "dmcLoadThumb" in watch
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
    assert re.search(r"\.dmc-scroll \{[^}]*var\(--messages-phone-bar-room", CSS)
    assert "@media (prefers-reduced-motion: reduce)" in CSS
    # an image no longer shows at its own size over the list: it is a cropped square, or a 4:3 tile in the grid
    assert re.search(r"\.dmc-thumb img \{[^}]*object-fit: cover", CSS)
    assert re.search(r'\[data-view=grid\] \.dmc-thumb \{[^}]*aspect-ratio: 4 / 3', CSS)


def test_every_script_and_stylesheet_of_the_phone_page_is_served():
    """The server only serves the static files it lists: a file the page loads but the list lacks is a 404, and the
    phone draws Create with no styles (or not at all)."""
    from alice.app.server import STATIC_FILES

    wanted = set(re.findall(r'(?:src|href)="/static/([^"/]+\.(?:js|css))"', PAGE))
    wanted |= set(re.findall(r'@import url\("/static/([^"/]+\.css)"\)', PAGE))
    assert {"dm-create.js", "dm-create.css"} <= wanted
    assert not wanted - set(STATIC_FILES), sorted(wanted - set(STATIC_FILES))


def test_create_title_is_centred():
    css = (STATIC / "dm-create.css").read_text(encoding="utf-8")
    assert ".dmc > .dm-hd { justify-content: center; }" in css
    assert "text-align: center" in css.split(".dmc > .dm-hd > .dm-title", 1)[1].split("}", 1)[0]
