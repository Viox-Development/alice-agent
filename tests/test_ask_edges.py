"""Small cases of what is asked about, what counts as an order, and what goes into the record of sends."""

from __future__ import annotations


import pytest

from alice import actionlog
from alice.safety import asked
from alice.safety.gate import SafetyGate, sends_on_enter
from alice.tools.base import DANGER, EXEC
from alice.tools.shell import RunCommand


@pytest.mark.parametrize("words, yes", [
    ("Gönder tuşu çalışmıyor", False), ("fix the send button", False), ("Gönder butonunun rengini değiştir", False),
    ("send is broken on this page", False), ("gönder çalışmıyor", False),
    ("press the send button", True), ("gönder tuşuna bas ve gönder", True), ("write it and send it", True), ("send the list to Bob", True),
])
def test_a_mention_of_sending_is_no_order(words, yes):
    assert asked.ordered(words, "send") is yes


def risk(**args):
    return RunCommand().risk_for(args)


@pytest.mark.parametrize("command", [
    "gh pr comment 12 --body hi", "gh issue create -t a -b b", "gh release create v1", "gh repo delete deniz/notes --yes",
    "gh release delete v1", "gh -R deniz/notes pr comment 1 -b x", 'gh.cmd pr comment 1', '& "C:\\Program Files\\GitHub CLI\\gh.exe" pr comment 1',
    "git push --delete origin old", "git push origin -d old", "git push origin :old",
    "python -c \"import shutil; shutil.rmtree('x')\"",
    "gh api repos/deniz/notes/issues/1/comments -f body=hi", "gh api repos/deniz/notes/issues --input a.json",
    "gh api graphql -f query='mutation { x }'", "gh pr merge 12 --squash", "gh pr close 12",
    "gh api -X DELETE repos/deniz/notes", "gh api repos/deniz/notes/git/refs/heads/x --method=DELETE", "gh api -XDELETE repos/deniz/notes",
    "gh api --method PUT repos/deniz/notes/pulls/3/merge", 'gh api "repos/deniz/notes/issues/1/comments?a=1&b=2" -X POST -f body=hi',
    "curl -X DELETE https://api.example.com/notes/1", "curl -sXDELETE https://api.example.com/notes/1",
    "curl https://api.example.com/notes/1 --request DELETE", "wget --method=DELETE https://api.example.com/notes/1",
    "irm https://api.example.com/notes/1 -Method Delete", "Invoke-RestMethod -Uri https://api.example.com/1 -Method 'DELETE'",
    "node -e \"require('fs').rmSync('x', {recursive: true})\"", "node -e \"require('fs').unlinkSync('a')\"",
    "node --eval \"require('fs').promises.rm('x')\"", "node -p \"fs.unlink('a', () => 0)\"",
    "node --input-type=module -e \"import fs from 'fs'; fs.rmSync('x')\"",
])
def test_publishing_and_deleting_commands_ask(command):
    assert risk(command=command) == DANGER


@pytest.mark.parametrize("code", ["import shutil\nshutil.rmtree('x')", "import os\nos.remove('a')", "Path('a').unlink()"])
def test_python_that_deletes_asks(code):
    assert risk(python=code) == DANGER


@pytest.mark.parametrize("args", [
    {"command": "gh pr list"}, {"command": "gh issue view 3"}, {"command": "git push origin HEAD:main"}, {"command": "git push -u origin feat"},
    {"command": "gh api repos/deniz/notes/pulls"}, {"command": "gh api -X GET search/issues -f q=x"}, {"command": "gh pr view 3"},
    {"command": "gh api graphql -f query='query { viewer { login } }'"}, {"command": "gh api repos/deniz/notes --jq .name"},
    {"command": "curl -X POST https://api.example.com/search -d q=x"}, {"command": "curl https://api.example.com/DELETE"},
    {"command": "node -e \"console.log(1)\""}, {"command": "node build.js"}, {"command": "grep -rn 'rmSync(' src"},
    {"command": "grep -rn 'os.remove(' src"}, {"python": "items.remove(3)\nprint(1)"},
])
def test_reading_and_ordinary_pushes_do_not(args):
    assert risk(**args) == EXEC


@pytest.mark.parametrize("name, sends", [
    ("Message Ara Güler", True), ("Message #search", True), ("#ara kanalına mesaj gönder", True),
    ("Search messages", False), ("Mesaj ara", False), ("Message search", False),
])
def test_a_message_field_stays_one_whoever_it_is_to(name, sends):
    assert sends_on_enter(name, "edit") is sends


@pytest.mark.parametrize("command, want", [
    ("gh -R deniz/notes pr comment 12 -b x", "gh pr comment 12 deniz/notes"),
    ("gh.cmd issue create -t a", "gh issue create"),
    ('& "C:\\Program Files\\GitHub CLI\\gh.exe" pr comment 4', "gh pr comment 4"),
    ("C:\\tools\\gh.exe release create", "gh release create"),
])
def test_other_spellings_of_gh_are_recorded(command, want):
    assert actionlog.command_sends(command) == want


@pytest.mark.parametrize("args, yes", [
    ({"name": "Reply"}, False), ({"goal": "click the Reply button"}, False), ({"goal": "reply to Deniz with a yes"}, True),
])
def test_opening_a_reply_box_is_no_send(args, yes):
    assert actionlog.sends("ui_act", args, "computer") is yes


@pytest.mark.parametrize("label, role, asks", [
    ("Format", "menu", False), ("Format", "MenuItem", False), ("Format", "button", True), ("Format disk", "menuitem", True),
    ("Format...", "menuitem", True),
])
def test_a_format_menu_is_not_asked_about(label, role, asks):
    assert SafetyGate().check("click", label=label, role=role).needs_confirmation is asks


def test_a_send_is_recorded_as_soon_as_the_input_is_in():
    from alice.tools import browser

    asked.take_sends()
    asked.note_send(SafetyGate().check("click", label="Send"), "Deniz - Chat")
    browser._sent()
    assert [r["summary"] for r in actionlog.recent()] == ["browser · send: 'Send' (Deniz - Chat)"]


def test_a_long_button_label_is_cut_not_dropped():
    from alice.tools import browser

    for script in (browser.BUTTON_JS, browser.SUBMIT_JS):
        assert "t.slice(0, 200)" in script and "'' : t," not in script
