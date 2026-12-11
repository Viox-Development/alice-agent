"""The Logs tab's actions answer with an error instead of failing the request.

Notes actions turn ValueError, TypeError and OSError into {"ok": false, "error": ...}, but logs actions had no such
guard. A broken evals.toml (a TOML error is a ValueError) made "run tests", "add case" and "add from voice.log"
fail with no message, as did a count that isn't a number or an evals.toml that can't be written. The Logs tab
itself already opens with a broken evals.toml.
"""

from __future__ import annotations

import pytest

from alice import evals
from alice.app.journal import Journal
from alice.config import Config, default_config_dict


def j():
    return Journal(Config(default_config_dict()))


@pytest.fixture
def broken_cases():
    p = evals.evals_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("[[case]\nsay = ", encoding="utf-8")
    return p


@pytest.mark.parametrize(("action", "d"), [("eval_run", {}), ("eval_add", {"text": "saat kaç"}),
                                           ("eval_from_log", {"n": 5})])
def test_broken_case_file(broken_cases, action, d):
    from alice.config import alice_home

    (alice_home() / "voice.log").write_text("10:00 duyulan [groq]: YouTube'u aç ve şarkı çal\n", encoding="utf-8")
    r = j().logs_action(action, d)
    assert r["ok"] is False and r["error"]


def test_count_that_is_not_a_number():
    r = j().logs_action("eval_from_log", {"n": "twenty"})
    assert r["ok"] is False and r["error"]


def test_case_file_that_cannot_be_written(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setattr(evals, "evals_path", lambda: tmp_path / "file" / "evals.toml")
    r = j().logs_action("eval_add", {"text": "saat kaç"})
    assert r["ok"] is False and r["error"]
    r = j().logs_action("eval_open", {})
    assert r["ok"] is False and r["error"]
