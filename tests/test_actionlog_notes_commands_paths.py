"""Remaining paths of alice/actionlog.py, alice/extras/notes.py and alice/commands.py: a log that can't be written,
a notes file with a corrupt byte or odd JSON lines, and custom command files that can't be read."""

from __future__ import annotations

import json

from alice import actionlog, commands
from alice.config import alice_home
from alice.extras import notes


# ================================================================== actionlog


def test_log_never_raises_when_the_file_cannot_be_written(monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(actionlog, "path", lambda: blocker / "actions.jsonl")  # parent is a file: mkdir fails
    actionlog.log("send_message", "to Ayşe: hi", "sent")  # must not raise
    assert actionlog.recent() == []


def test_log_writes_and_reads_back():
    actionlog.log("send_message", "to Ayşe: hi", "rejected", {"to": "Ayşe"}, detail="user said no")
    rows = actionlog.recent()
    assert len(rows) == 1 and rows[0]["outcome"] == "rejected" and rows[0]["detail"] == "user said no"


# ================================================================== notes


def _write_notes(*lines: bytes) -> None:
    p = notes.path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\n".join(lines) + b"\n")


def test_notes_survive_a_corrupt_byte():
    good = json.dumps({"ts": 100.0, "text": "süt al"}, ensure_ascii=False).encode()
    _write_notes(good, b'{"ts": 200.0, "text": "yar\xc4\xb1n \xff toplant\xc4\xb1"}')
    found = notes.all_notes()
    assert [n.text for n in found][0] == "süt al"
    assert len(found) == 2 and found[1].text.startswith("yarın")  # the bad byte becomes U+FFFD, the note stays


def test_notes_skip_json_lines_that_are_not_notes():
    good = json.dumps({"ts": 1.0, "text": "kalsın"}).encode()
    _write_notes(b"[1, 2]", b"5", b'{"ts": null, "text": "x"}', b'{"text": "no ts"}', b"not json", good)
    assert [n.text for n in notes.all_notes()] == ["kalsın"]


def test_notes_search_still_works_after_skipped_lines():
    notes.add("Yarın dişçi", ts=10.0)
    with open(notes.path(), "a", encoding="utf-8") as f:
        f.write("[]\n")
    notes.add("market", ts=20.0)
    assert [n.text for n in notes.search("disci")] == ["Yarın dişçi"]
    assert [n.text for n in notes.search(since=15.0)] == ["market"]


# ================================================================== commands


def test_unreadable_custom_command_is_skipped(tmp_path):
    d = alice_home() / "commands"
    d.mkdir(parents=True, exist_ok=True)
    (d / "broken.md").mkdir()  # a folder named like a command: reading it is an OSError
    (d / "ok.md").write_text("---\ndescription: say hi\n---\nSay hi to $ARGUMENTS", encoding="utf-8")
    found = commands.load_custom(tmp_path)
    assert set(found) == {"ok"}
    assert found["ok"].expand("Ayşe") == "Say hi to Ayşe"


def test_expand_custom_needs_a_slash(tmp_path):
    d = alice_home() / "commands"
    d.mkdir(parents=True, exist_ok=True)
    (d / "ok.md").write_text("Say hi", encoding="utf-8")
    assert commands.expand_custom("ok", tmp_path) is None
    assert commands.expand_custom("/ok there", tmp_path) == "Say hi\n\nthere"
