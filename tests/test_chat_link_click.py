"""#1092: a task's label over ALICE's answer (title · Finished) is drawn as a link with href="#" and opens the task in
the app. The chat's own link handler sent every link in the chat to the system browser, the label too, so clicking it
opened the browser on the app's own address. A link in a reply still opens in the browser; a click another handler
already took, or a link to "#", does not."""

import json
import shutil
import subprocess

import pytest

from alice.app.server import STATIC

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _part(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i) + len(end)]


FAKE = """
const ALICE_WEB = false;
const opened = [];
function api(path, body) { opened.push([path, body.url]); return Promise.resolve({}); }
function copyText() {}
function link(href) {
  const abs = href.startsWith("#") ? "http://127.0.0.1:8765/" + href : href;
  return { href: abs, getAttribute: (k) => (k === "href" ? href : null), closest: (s) => (s === "a[href]" ? this : null) };
}
function click(a, taken) {
  const e = { target: { closest: (s) => (s === "a[href]" ? a : null) }, defaultPrevented: !!taken, prevented: false,
              preventDefault() { this.prevented = true; this.defaultPrevented = true; } };
  chatClick(e);
  return e.prevented;
}
"""


def _run(body: str):
    js = (STATIC / "ui.js").read_text(encoding="utf-8")
    place = (STATIC / "place.js").read_text(encoding="utf-8")
    code = FAKE + _part(place, "function openAddress(url) {", "\n}\n") + _part(js, "function chatClick(e) {", "\n}\n") + body + "\nconsole.log(JSON.stringify(out));"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_link_in_a_reply_opens_in_the_browser():
    got = _run('const p = click(link("https://example.com/a")); const out = { p, opened };')
    assert got["p"] is True
    assert got["opened"] == [["/api/open", "https://example.com/a"]]


def test_a_task_label_opens_in_the_app_not_the_browser():
    # the label's own handler ran first (preventDefault, then the task opens in the app)
    got = _run('click(link("#"), true); const out = { opened };')
    assert got["opened"] == []


def test_a_link_to_hash_does_not_open_the_apps_address_in_the_browser():
    got = _run('const p = click(link("#top")); const out = { p, opened };')
    assert got["opened"] == []
    assert got["p"] is True  # and the app does not jump either


def test_the_chat_list_uses_the_handler():
    js = (STATIC / "ui.js").read_text(encoding="utf-8")
    assert 'list.addEventListener("click", chatClick);' in js
