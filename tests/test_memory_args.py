"""memory_args.repair: the spellings the model really used for beyin's commands (from the tool log)."""

from __future__ import annotations

import json

import pytest

from alice.tools.memory_args import repair


@pytest.mark.parametrize("argv,request_", [
    (["note-edit"], {"path": "a.md", "sha256": "f" * 64, "old": "x", "new": "y"}),
    (["note-edit", "a.md"], {"expected_sha256": "f" * 64, "old_string": "x", "new_string": "y"}),
    (["note-edit", "a.md"], {"path": "a.md", "sha256": "f" * 64, "find": "x", "replace": "y"}),
    (["note-edit"], {"source": "a.md", "expected_sha256": "f" * 64, "edits": [{"old_string": "x", "new_string": "y"}]}),
])
def test_an_edit_written_like_a_file_edit_is_understood(argv, request_):
    out, text = repair(argv, json.dumps(request_))
    assert out == ["note-edit"]
    assert json.loads(text) == {"source": "a.md", "expected_sha256": "f" * 64, "edits": [{"old": "x", "new": "y"}]}


def test_a_new_note_named_by_path_and_body():
    _, text = repair(["note-create"], json.dumps({"path": "a.md", "body": "b"}))
    assert json.loads(text) == {"source": "a.md", "text": "b"}


def test_two_different_notes_are_left_for_beyin_to_refuse():
    call = (["note-edit", "b.md"], json.dumps({"source": "a.md"}))
    assert repair(*call) == call


def test_a_receipt_without_an_event_id_gets_one_and_keeps_it_when_sent_again():
    call = ["receipt", "--harness", "claude", "--session", "s", "--summary", "done", "--source", "a.md"]
    out, _ = repair(call, "")
    assert out[out.index("--ref") + 1] == "a.md" and out[-2] == "--event-id"
    assert repair(call, "")[0] == out
    assert repair(["receipt", "--summary", "other", "--ref", "a.md"], "")[0][-1] != out[-1]


@pytest.mark.parametrize("option", ["--file", "--summary-file"])
def test_a_summary_on_stdin(option):
    out, text = repair(["receipt", "--session", "s", option, "-", "--ref", "a.md"], "- done\nopen: x")
    assert text == "" and option not in out and "--summary=- done\nopen: x" in out and "--event-id" in out


def test_json_and_receipt_options_together_become_one_json():
    out, text = repair(["receipt", "--harness", "claude", "--session", "s", "--file", "-"],
                       json.dumps({"summary": "done", "sources": ["a.md"]}))
    assert out == ["receipt", "--harness", "claude", "--file", "-"]
    data = json.loads(text)
    assert data.pop("event_id") and data == {"summary": "done", "refs": ["a.md"], "session": "s"}


@pytest.mark.parametrize("argv,text", [
    (["receipt", "--help"], ""),
    (["receipt", "--file", "r.json", "--session", "s"], ""),
    (["receipt", "--summary-file", "C:/x.txt", "--ref", "a.md"], "other"),
    (["receipt", "--session", "s", "--file", "-"], '{"summary": "cut'),
    (["note-read", "a.md"], ""),
    (["note-edit", "--help"], ""),
])
def test_what_is_not_certain_is_left_alone(argv, text):
    assert repair(argv, text) == (argv, text)
