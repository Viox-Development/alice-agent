"""One set of rules for what an answer may contain (static/md.js), on every page that shows one."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from alice.app.statics import STATIC, STATIC_FILES

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
PAGES = {"index.html": "app.js", "m.html": "m.js", "live.html": "live-view.js", "quick.html": "quick.js"}


def _html(*texts: str) -> list[str]:
    """The texts as the pages show them: the real marked and DOMPurify, over a stand-in document (md_page.js)."""
    p = subprocess.run(["node", str(Path(__file__).with_name("md_page.js")), str(STATIC)], input=json.dumps(texts),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout)


def test_every_page_uses_the_one_set():
    assert STATIC_FILES.get("md.js") == "text/javascript"
    for page, script in PAGES.items():
        html, js = ((STATIC / f).read_text(encoding="utf-8") for f in (page, script))
        order = [html.index(f"/static/{f}") for f in ("marked.min.js", "purify.min.js", "md.js", script)]
        assert order == sorted(order), page
        assert "mdHtml" in js and "sanitize(marked.parse" not in js


@needs_node
def test_ordinary_markdown_stays_as_it_was():
    out, table = _html("# Hi\n\n- [x] done\n- [ ] open\n\n**b** `c` [a](https://a.invalid \"t\")\n\n```js\n1 < 2\n```",
                       "|a|b|\n|:-:|--|\n|1|2|\n\n3. x\n4. y\n\n<details><summary>s</summary>t</details>")
    for part in ("<h1>Hi</h1>", "<li>☑ done</li>", "<li>☐ open</li>", "<strong>b</strong>", "<code>c</code>",
                 'href="https://a.invalid"', 'title="t"', '<code class="language-js">1 &lt; 2'):
        assert part in out, part
    for part in ('<th align="center">a</th>', "<td>2</td>", '<ol start="3">', "<details><summary>s</summary>t</details>"):
        assert part in table, part


@needs_node
def test_what_memory_writes_into_a_note_stays():
    out, = _html('<div class="kasa-embed" data-embed="wiki%2Fa.md"></div>\n\n<span class="mk-missing">m</span> '
                 '<span class="kasa-missing">n</span> <mark>k</mark> [x](#kasa=wiki%2Fa.md)')
    assert 'class="kasa-embed"' in out and 'data-embed="wiki%2Fa.md"' in out and 'href="#kasa=wiki%2Fa.md"' in out
    assert 'class="mk-missing"' in out and 'class="kasa-missing"' in out and "<mark>k</mark>" in out


@needs_node
def test_a_picture_is_its_description_and_nothing_loads_by_itself():
    out = "".join(_html("![a cat](https://a.invalid/c.png)", '<img src="https://a.invalid/c.png" alt="z">', *(
        f'<p>x<{tag} src="https://a.invalid" poster="https://a.invalid">y</{tag}></p>'
        for tag in ("video", "audio", "picture", "iframe", "object", "embed", "svg", "math", "link", "source", "base", "meta"))))
    assert "a cat" in out and "a.invalid" not in out


@needs_node
def test_no_style_class_id_or_control_of_the_page():
    out, link = _html('<div class="sheet language-js at-scrim" style="position:fixed" id="q" name="go" data-act="1" '
                      'aria-label="z" onclick="f()">t</div><form action="/x"><input name="a"><button>go</button></form>'
                      "<style>b{}</style>", "[a](javascript:f()) <a href=\"data:text/html,x\">b</a>")
    assert '<div class="language-js">t</div>' in out
    assert not re.search(r"style|\bid=|name=|data-act|aria-|onclick|<form|<input|<button", out)
    assert "href" not in link


def test_the_phone_app_loads_no_picture_from_elsewhere():
    from scripts.bundle_phone_ui import CSP

    found = re.search(r"img-src ([^;]*);", CSP)
    assert found and found[1].split() == ["'self'", "data:", "blob:"]
