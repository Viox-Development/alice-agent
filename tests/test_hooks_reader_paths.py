"""Edge paths of the hooks/usage tools and the HTML reader: tool summaries and bad indexes, a session without usage
statistics, page titles with icon <title>s, inline markup, tables, the pruner, BM25 selection and block detection."""

from __future__ import annotations

import sys

import pytest

from alice import hooks as hk
from alice.tools import reader as r
from alice.tools.base import ToolContext, ToolError
from alice.tools.hooks_usage import HooksTool, Usage, describe_hooks
from tests.conftest import make_config


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr("alice.config.alice_home", lambda: tmp_path)
    return tmp_path


# ------------------------------------------------------------------------------------------------ hooks / usage
def test_hooks_summary_names_the_action_and_index():
    t = HooksTool()
    assert t.summary({"action": "add", "event": "Stop", "command": "pytest -q"}) == "hook ekle: Stop * → pytest -q"
    long = t.summary({"action": "add", "event": "PostToolUse", "matcher": "edit_file", "command": "x" * 100})
    assert long == "hook ekle: PostToolUse edit_file → " + "x" * 60
    assert t.summary({"action": "remove", "index": 2}) == "hook remove #2"
    assert t.summary({"action": "test", "index": 0}) == "hook test #0"
    assert t.summary({}) == "hook list"
    assert t.risk_for({"action": "remove"}) == "danger" and t.risk_for({"action": "test"}) == "exec"
    assert t.risk_for({"action": "weird"}) == "read"


def test_hooks_remove_and_test_by_index(home, workdir):
    t = HooksTool()
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    assert t.run(ctx, "list").text == "no hooks"
    t.run(ctx, "add", event="Stop", command="echo one")
    # Portable: cmd.exe on Windows has no ";" separator, so "echo two >&2; exit 2" exited 0 there.
    fail = f'"{sys.executable}" -c "import sys; sys.stderr.write(\'two\'); sys.exit(2)"'
    t.run(ctx, "add", event="PostToolUse", command=fail, matcher="edit_file")
    out = t.run(ctx, "test", index=0)  # listed in event order: PostToolUse before Stop
    assert "exit code 2 (blocks / gives feedback)" in out.text and "stderr: two" in out.text
    for bad in (2, -1):
        with pytest.raises(ToolError, match="no such hook"):
            t.run(ctx, "test", index=bad)
    assert t.run(ctx, "remove", index=1).text == "removed: Stop echo one"
    assert [h.command for h in hk.file_hooks()] == [fail]
    with pytest.raises(ToolError, match="no such hook"):
        t.run(ctx, "remove")  # no index: -1 must not quietly remove the last hook
    with pytest.raises(ToolError):
        t.run(ctx, "add", event="Nope", command="x")


def test_describe_hooks_lists_config_hooks_as_not_removable(home, workdir):
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["hooks"] = {"Stop": [{"command": "make lint"}]}
    hk.add_hook("Stop", "echo file")
    text = describe_hooks(ToolContext(cwd=workdir, config=cfg))
    assert text.splitlines()[0] == "0. Stop [every tool] echo file (timeout 30 s) · never ran"
    assert "-. Stop [every tool] make lint (in config.toml; it can't be removed from here) · never ran" in text


@pytest.mark.parametrize("state", [{}, {"agent": object()}])
def test_usage_needs_an_agent_with_statistics(workdir, state):
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state.update(state)
    with pytest.raises(ToolError, match="no session statistics"):
        Usage().run(ctx)


def test_usage_with_no_calls_and_no_tools(workdir):
    u = {"turns": 0, "steps": 0, "llm_s": 0, "tool_s": 0, "input": 0, "cached": 0, "output": 0, "models": [],
         "tools": [], "ctx": {"total": 1500, "system": 1200, "tools": 300, "messages": 0}}
    agent = type("A", (), {"usage_breakdown": lambda self: u})()
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state["agent"] = agent
    out = Usage().run(ctx)
    assert "(no calls yet)" in out.text and "(no tools used)" in out.text
    assert "Input 0 (from cache 0, 0%)" in out.text and "Context is now ~1.5k" in out.text
    assert out.card["kind"] == "usage"


# ------------------------------------------------------------------------------------------------ reader: parse
def test_svg_icon_titles_do_not_join_the_page_title():
    html = ("<html><head><title>My Page</title></head><body><svg><title>Search</title></svg><p>x</p>"
            "<svg><title>Close</title></svg><title>Second</title></body></html>")
    _, title, _ = r.parse(html)
    assert title == "My Page"
    # An icon before the real title does not use up the one title slot.
    assert r.parse("<svg><title>x</title></svg><title>Real</title>")[1] == "Real"
    assert r.to_markdown(html).title == "My Page"


def test_self_closing_and_stray_void_end_tags_keep_the_tree():
    root, _, _ = r.parse("<div><p/>after<br/></br><span>s</span></div>")
    div = next(e for e in root.iter() if e.tag == "div")
    assert [c.tag if isinstance(c, r.Node) else c for c in div.children] == ["p", "after", "br", "span"]


def test_parse_keeps_a_partial_tree_when_the_parser_breaks(monkeypatch):
    real_feed = r._TreeBuilder.feed

    def feed(self, data):
        real_feed(self, data[:20])
        raise AssertionError("parser blew up")

    monkeypatch.setattr(r._TreeBuilder, "feed", feed)
    root, title, _ = r.parse("<title>Kept</title><p>lost later</p>")
    assert title == "Kept" and root.children


def test_link_text_len_counts_only_anchor_text():
    root, _, _ = r.parse('<div>plain words <a href="/x">link  text</a> <b><a href="/y">ab</a></b></div>')
    div = next(e for e in root.iter() if e.tag == "div")
    assert div.link_text_len() == len("link text") + len("ab")


# ------------------------------------------------------------------------------------------------ reader: markdown
def test_inline_markup_lists_quotes_and_links():
    html = ("<body><p>Some <strong>bold</strong>, <em>soft</em>, <code>x()</code> and <b> </b>text<br>next "
            '<img alt="cat"> <img></p><blockquote><p>Quoted line</p></blockquote><hr>'
            "<ul>stray<li>One</li><li>Two<ul><li>Nested</li></ul></li></ul>"
            "<span>inline <div>block inside</div> after</span>"
            '<p><a href="ftp://x/y">ftp</a> <a href="mailto:a@b">mail</a> <a href="/rel">rel</a> <a href="/rel">'
            "again</a></p></body>")
    p = r.to_markdown(html, "https://e.com/", fit=False)
    lines = p.markdown.split("\n")
    assert "Some **bold**, *soft*, `x()` and text" in lines and "next [image: cat]" in lines
    assert "> Quoted line" in lines and "---" in lines
    assert "- One" in lines and "  - Nested" in lines and not any("stray" in x for x in lines)
    assert ["inline", "block inside", "after"] == lines[lines.index("inline"):lines.index("inline") + 3]
    assert lines[-1] == "ftp mail rel⟨1⟩ again⟨1⟩"
    assert p.links == [("https://e.com/rel", "rel")]


def test_tables_drop_empty_and_duplicate_columns_and_layout_tables():
    html = ("<body><table><tr></tr></table>"
            "<table><tr><th>Name</th><th>Name</th><th>Empty</th><th>Size</th></tr>"
            "<tr><td>a.py</td><td>a.py</td><td></td><td>1</td></tr></table>"
            "<table><tr><td>only</td><td>row</td></tr></table>"
            "<table><tr><td>a</td><td>b|x</td></tr><tr><td>c</td><td>d</td></tr><tr><td>e</td></tr></table></body>")
    md = r.to_markdown(html, fit=False).markdown
    assert "| Name | Size |\n|---|---|\n| a.py | 1 |" in md
    assert "only row" in md.split("\n")
    assert "|  |  |\n|---|---|\n| a | b\\|x |\n| c | d |\n| e |  |" in md


def test_tidy_drops_short_headings_with_nothing_under_them():
    assert r._tidy("## Stars\n\n## Forks\n\nreal text\n\n## Empty end") == "## Forks\n\nreal text"
    long = "## A long headline that is clearly a news item"
    assert r._tidy(f"{long}\n\n## Next") == long


def test_tidy_keeps_code_blocks_untouched():
    md = r._tidy("Intro text here\n```\nmenu\nmenu\n## Two\n```\nLog in\n\nBody text that stays")
    assert md == "Intro text here\n```\nmenu\nmenu\n## Two\n```\n\nBody text that stays"


# ------------------------------------------------------------------------------------------------ reader: pruning
def test_wrapper_div_with_a_good_paragraph_is_kept():
    card = ('<div><div><a href="/a"><div><p>This paragraph has plenty of real words in it to keep.</p></div></a>'
            '</div><span><a href="/1">x</a><a href="/2">y</a><a href="/3">z</a></span></div>')
    root, _, _ = r.parse("<body>" + card + "</body>")
    body = next(e for e in root.iter() if e.tag == "body")
    outer = next(e for e in body.iter() if e.tag == "div")
    assert r._has_good_part(outer, r.THRESHOLD)
    r.prune(body)
    assert "plenty of real words" in body.text()


def test_pruning_that_removes_everything_falls_back_to_the_whole_page():
    words = " ".join(f"w{i}" for i in range(80))
    html = f'<body><div role="navigation"><p>{words}</p></div><script>var x</script></body>'
    p = r.to_markdown(html, "https://e.com/")
    assert "w0" in p.markdown and "var x" not in p.markdown


# ------------------------------------------------------------------------------------------------ reader: BM25
def test_bm25_falls_back_to_the_page_head():
    assert r.bm25_select("", "anything", budget=5) == ""
    assert r.bm25_select("abcdefgh", "the a", budget=4) == "abcd"  # only stop words / short tokens
    assert r.bm25_select("## One\n\nalpha beta\n\n## Two\n\ngamma", "zebra", budget=6) == "## One"


def test_bm25_boosts_code_and_reports_skipped_sections():
    md = ("## Setup\n\nInstall the thing with care.\n\n## Usage\n\nCall `frobnicate()` to start it.\n\n"
          "## Misc\n\nNothing related at all here.")
    out = r.bm25_select(md, "frobnicate", budget=10)
    assert out.startswith("### Usage\n\nCall `frobnicate()`") and "[1/3 sections" in out
    # The best chunk fits, a too big second one is skipped, a small third one still fits.
    md2 = ("## Frobnicate\n\nAbout it.\n\n## Beta\n\nfrobnicate " + "filler words " * 40
           + "\n\n## Gamma\n\nfrobnicate twice: frobnicate.")
    picked = r.bm25_select(md2, "frobnicate", budget=80)
    assert "### Frobnicate" in picked and "### Gamma" in picked and "### Beta" not in picked
    fenced = r.bm25_select("Text before.\n\n```\nfrobnicate()\n```", "frobnicate", budget=1000)
    assert "frobnicate()" in fenced


def test_chunks_keep_an_unclosed_fence_together_and_split_long_sections():
    parts = r.chunks("## H\n\n```\ncode\n\n# not a heading")
    assert parts == [("H", "```\ncode\n\n# not a heading")]
    long = r.chunks("\n\n".join(["x" * 500, "y" * 500]), size=900)
    assert [len(b) for _, b in long] == [500, 500]


def test_relevance_and_references():
    assert r.relevance("anything", "the a") == 0.0
    assert r.relevance("install the package", "install package now") == pytest.approx(2 / 3)
    links = [(f"https://e.com/{i}", "" if i % 2 else "t") for i in range(1, 5)]
    assert r.references(links, used={9}) == ""
    ref = r.references(links, limit=2)
    assert ref == "\n\n## Links\n⟨1⟩ https://e.com/1\n⟨2⟩ https://e.com/2 — t\n... 2 more links"


# ------------------------------------------------------------------------------------------------ reader: blocks
def test_detect_block_paths():
    assert r.detect_block(200, "<title>Just a moment...</title>") .startswith("bot protection")
    assert r.detect_block(200, "<html>challenge-platform</html>" + " " * 100, text_len=5000) == ""
    assert r.detect_block(429, "{}") == "HTTP 429 (too many requests)"
    assert r.detect_block(403, "<html>nope</html>") == "HTTP 403 block page"
    assert r.detect_block(403, '{"error": "x"}') == ""
    assert r.detect_block(404, "<p>blocked by policy</p>") == "HTTP 404: blocked"
    assert r.detect_block(200, "<p>hi</p>") == "almost empty response"
    small = "<html><body>" + "<p>Please verify you are human</p>" + " " * 200 + "</body></html>"
    assert r.detect_block(200, small).startswith("block page (verify you are")
    shell = '<html><body><div id="root"></div>' + " " * 200 + "</body></html>"
    assert r.detect_block(200, shell) == "page loaded with JavaScript (no text)"
    text = "<p>" + "word " * 100 + "</p>"
    assert r.detect_block(200, text) == ""


def test_page_links_and_same_site():
    html = ('<a href="/a">A</a><a href="/a#x">dup</a><a href="javascript:void(0)">j</a><a href="">e</a>'
            '<a href="ftp://h/f">f</a><a href="https://other.org/b">B</a>')
    assert r.page_links(html, "https://www.e.com/") == [("https://www.e.com/a", "A"), ("https://other.org/b", "B")]
    assert r.same_site("https://www.e.com/x", "https://e.com/") and not r.same_site("https://a.com", "https://b.com")
