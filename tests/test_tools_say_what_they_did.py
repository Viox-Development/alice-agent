"""Tools that said something else than they did, or left the end out without a word (audit of Dec 28)."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.tools.base import ToolContext, ToolError


@pytest.fixture
def ctx(tmp_path):
    from tests.test_agent import make_config

    return ToolContext(cwd=tmp_path, config=make_config({}))


def test_a_folder_named_in_the_pattern_is_searched(ctx, tmp_path):
    from alice.tools.files import Glob

    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "x.yml").write_text("a")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "out.py").write_text("a")
    assert "x.yml" in Glob().run(ctx, ".github/**/*.yml").text
    assert "out.py" in Glob().run(ctx, "build/*.py").text
    said = Glob().run(ctx, "**/*.yml").text
    assert said.startswith("no matches") and ".github" in said and "build" in said


def test_a_deleted_file_is_not_said_to_be_in_the_recycle_bin(ctx, tmp_path):
    from alice.tools.files import FileOps

    (tmp_path / "a.txt").write_text("a")
    said = FileOps().run(ctx, action="delete", path="a.txt").text
    assert "ALICE's own trash" in said and not (tmp_path / "a.txt").exists()


def test_a_long_mail_says_that_it_goes_on(ctx, monkeypatch):
    from alice.tools import gmail

    monkeypatch.setattr(gmail.Gmail, "_account", staticmethod(lambda a: "me"))
    monkeypatch.setattr(gmail, "read", lambda acc, i: ({}, "a" * 8000 + "THE END"))
    first = gmail.Gmail().run(ctx, "read", id="1").text
    assert "THE END" not in first and "offset=8000" in first
    rest = gmail.Gmail().run(ctx, "read", id="1", offset=8000).text
    assert rest.endswith("THE END")


def test_a_changed_draft_is_not_sent_as_the_old_one(ctx, monkeypatch):
    from alice.tools import gmail

    sent = []
    monkeypatch.setattr(gmail.Gmail, "_account", staticmethod(lambda a: "me"))
    monkeypatch.setattr(gmail, "send", lambda *a: sent.append(a) or "x")
    with pytest.raises(ToolError, match="goes out as it is"):
        gmail.Gmail().run(ctx, "send", draft_id="d", body="one line more")
    assert not sent


def test_a_made_up_sender_name_takes_no_time():
    from alice.tools.gmail import _short_from

    at = time.monotonic()
    _short_from('"a' + " " * 20000)
    assert time.monotonic() - at < 0.5
    assert _short_from('"Ayşe Yılmaz" <a@b.c>') == "Ayşe Yılmaz" and _short_from("<a@b.c>") == "<a@b.c>"


def test_an_unfinished_search_says_so(monkeypatch, tmp_path):
    from alice.tools import findfiles

    cut: list[str] = []
    assert findfiles.search("x", roots=[tmp_path], budget=-1.0, cut=cut) == [] and "CUT SHORT" in cut[0]


def test_dotless_i_matches_its_capital():
    from alice.tools import findfiles

    assert findfiles._match(Path("IŞIK.txt"), "ışık", "") and findfiles._match(Path("ışık.txt"), "IŞIK", "")


def test_a_download_does_not_replace_a_file(ctx, tmp_path, monkeypatch):
    from alice.tools import web

    (tmp_path / "notes.txt").write_text("mine")
    monkeypatch.setattr(web.httpx, "stream", lambda *a, **k: pytest.fail("asked for it"))
    with pytest.raises(ToolError, match="already there"):
        web.HttpRequest().run(ctx, "https://example.com/x", save_to="notes.txt")
    assert (tmp_path / "notes.txt").read_text() == "mine"


@pytest.mark.parametrize("tag, first", [("tr-TR", "tr-TR"), ("en-US", "en-US")])
def test_sites_are_asked_for_the_users_language(monkeypatch, tag, first):
    from alice import i18n
    from alice.tools import web

    monkeypatch.setattr(i18n, "locale", lambda lang=None: tag)
    said = web.accept_language()
    assert said.startswith(first) and ("tr" in said) == (tag == "tr-TR")


def test_the_same_answer_is_reported_once(ctx, monkeypatch):
    from alice.tools import monitor

    outs = iter([b"failed: a\n", b"failed: a\n", b"failed: a\nfailed: b\n"])
    monkeypatch.setattr(monitor.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=next(outs), stderr=b"", returncode=0))
    w = monitor.Watcher(1, "command", "x", "failed", "", time.time() + 60, every=0.0, once=False)
    read = monitor.Monitor._source(ctx, w)
    assert [read()[0] for _ in range(3)] == ["failed: a\n", "", "failed: b\n"]


def test_a_process_tells_of_its_end_again_after_the_watch(ctx, tmp_path):
    from alice.tools import monitor

    log = tmp_path / "log"
    log.write_text("ready\n")
    proc = SimpleNamespace(notify=True, log=log, err=None, popen=SimpleNamespace(poll=lambda: None))
    ctx.state["bg_procs"] = {5: proc}
    w = monitor.Watcher(1, "process", "5", "ready", "", time.time() + 60)
    read = monitor.Monitor._source(ctx, w)
    assert proc.notify is False
    monitor._loop(w, read, __import__("re").compile("ready"), lambda text: None)
    assert proc.notify is True


def test_new_output_is_seen_beside_older_errors(ctx):
    from alice.tools.shell import ProcessWait

    out, err = ["start", "warning: old"], None
    seen = iter([list(out), ["start ready", "warning: old"]])
    p = SimpleNamespace(pid=1, popen=SimpleNamespace(poll=lambda: err), notify=True)
    res = ProcessWait._wait(ctx, p, __import__("re").compile("ready"), lambda: "all of it", 1, lambda: next(seen))
    assert "pattern seen" in res.text


def test_words_of_the_users_own_service_open_it():
    from alice.tools import groups

    try:
        groups.connect_words(["hava istasyonu"])
        assert "connect" in groups.groups_for_text("hava istasyonu ne diyor")
    finally:
        groups.connect_words([])
    assert "connect" not in groups.groups_for_text("hava istasyonu ne diyor")


def test_files_too_long_together_are_kept_not_refused(monkeypatch, tmp_path):
    from alice.app import attachments

    def keep(name, data):
        p = tmp_path / name
        p.write_bytes(data)
        return p

    monkeypatch.setattr(attachments, "keep", keep)
    files, bad = attachments.clean_files([{"name": f"{n}.txt", "text": "a" * 150_000} for n in range(3)])
    assert bad is None and len(files) == 3 and "path" in files[2] and "text" in files[0]


@pytest.mark.parametrize("text", ["what day is it", "what day is it?", "what date is it", "what day is it today", "what day is today"])
def test_the_clock_answers_plain_questions(text):
    from alice.voice import clock

    assert clock.answer(text).startswith("Today is")


def test_a_list_that_clicks_takes_the_screen():
    from alice.tools.desktop import UIElements

    assert UIElements.clicks({"action": "click"}) and not UIElements.clicks({})
