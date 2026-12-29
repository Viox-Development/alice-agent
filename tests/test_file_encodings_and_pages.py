"""Scripts get their mark, a half-broken UTF-8 file is left alone, and pages keep their Turkish letters."""
import httpx
import pytest

from alice.tools import ToolContext, ToolError, browser, files, web
from alice.tools.files import EditFile, ReadFile, WriteFile
from alice.tools.patch import ApplyPatch
from tests.conftest import make_config

BOM = b"\xef\xbb\xbf"


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def test_a_script_added_by_a_patch_gets_the_mark(ctx, workdir):
    ApplyPatch().run(ctx, "*** Begin Patch\n*** Add File: a.ps1\n+echo 'ışık'\n*** End Patch")
    assert (workdir / "a.ps1").read_bytes() == BOM + "echo 'ışık'\n".encode()


def test_an_ascii_script_that_gets_turkish_letters_gets_the_mark(ctx, workdir):
    (workdir / "a.ps1").write_bytes(b"echo 'a'\n")
    ReadFile().run(ctx, "a.ps1")
    EditFile().run(ctx, "a.ps1", "'a'", "'ş'")
    assert (workdir / "a.ps1").read_bytes() == BOM + "echo 'ş'\n".encode()


@pytest.mark.parametrize("tool", ["edit", "write", "patch"])
def test_a_marked_file_with_a_bad_byte_is_not_rewritten(ctx, workdir, tool):
    raw = BOM + "ışık\n".encode() + b"\xff\nold\n"
    (workdir / "a.txt").write_bytes(raw)
    assert "ışık" in ReadFile().run(ctx, "a.txt").text
    with pytest.raises(ToolError, match="nothing was changed"):
        if tool == "edit":
            EditFile().run(ctx, "a.txt", "old", "new")
        elif tool == "write":
            WriteFile().run(ctx, "a.txt", "new\n")
        else:
            ApplyPatch().run(ctx, "*** Begin Patch\n*** Update File: a.txt\n-old\n+new\n*** End Patch")
    assert (workdir / "a.txt").read_bytes() == raw


def test_a_fetched_pdf_that_is_cut_names_no_option_web_fetch_lacks(monkeypatch):
    seen = {}
    monkeypatch.setattr(files, "read_pdf", lambda p, pages, most, more="": seen.setdefault("more", more))
    web._pdf_text(b"%PDF")
    assert "http_request" in seen["more"]


@pytest.mark.parametrize("charset", ["windows-1254", "iso-8859-9"])
def test_a_page_naming_its_charset_in_the_html_keeps_turkish_letters(monkeypatch, charset):
    raw = f'<html><head><meta charset="{charset}"></head><body>ışık ğüş</body></html>'.encode("cp1254")
    monkeypatch.setattr(web.httpx, "get", lambda url, **kw: httpx.Response(
        200, headers={"content-type": "text/html"}, content=raw, request=httpx.Request("GET", url)))
    assert "ışık ğüş" in web.fetch_page("https://example.test", allow_browser=False).text


def test_a_tab_closed_by_its_own_action_goes_back_to_its_opener():
    class Page:
        def __init__(self, opener=None, closed=False):
            self._opener, self.closed = opener, closed

        def is_closed(self):
            return self.closed

        def opener(self):
            return self._opener

        def wait_for_timeout(self, ms):
            if self.closed:
                raise RuntimeError("Target page, context or browser has been closed")

    first, last = Page(), Page()
    popup = Page(opener=first, closed=True)
    browser._settle(popup, 1)  # no error: nothing to wait for
    session = browser.BrowserSession.__new__(browser.BrowserSession)
    session.page, session.ctx = popup, type("C", (), {"pages": [first, last]})()
    assert session.ensure_page() is first


def test_a_full_element_list_says_it_is_cut():
    item = {"id": 1, "tag": "a", "role": "", "type": "", "text": "x", "placeholder": "", "value": "", "href": "", "inView": True}
    assert "first 120" in browser.format_snapshot("t", "u", [item] * 120)
    assert "first 120" not in browser.format_snapshot("t", "u", [item])
