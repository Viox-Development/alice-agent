"""alice/voice/cli.py: the `alice voice corpus` subcommands, with the corpus on disk faked."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from alice.config import Config, default_config_dict
from alice.voice import cli as vcli
from alice.voice import corpus as corpus_mod


@pytest.fixture
def out(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(vcli, "console", Console(file=buf, width=200, highlight=False, color_system=None))
    return buf.getvalue


@pytest.fixture
def corpus_home(tmp_path, monkeypatch):
    base = tmp_path / "corpus"
    base.mkdir()
    monkeypatch.setenv("ALICE_CORPUS", str(base))
    return base


def _cfg() -> Config:
    return Config(default_config_dict())


def _write(base, rows):
    (base / "manifest.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )


def _row(cid, label="uyanmaliydi", confidence="kesin", dur=60.0):
    return {"id": cid, "path": f"audio/{cid}.wav", "dur": dur, "label": label,
            "bucket": "", "confidence": confidence, "labeled_by": "kullanıcı",
            "ts": 0.0, "state": {}, "orig": {"head": "merhaba"}, "note": ""}


def test_corpus_stats_on_empty_corpus(corpus_home, out):
    assert vcli._corpus(_cfg(), []) == 0
    assert "0 recordings" in out()


def test_corpus_stats_counts_labels_and_minutes(corpus_home, out):
    _write(corpus_home, [_row("a"), _row("b", label="uyanmamaliydi", dur=120.0)])
    assert vcli._corpus(_cfg(), ["stats"]) == 0
    text = out()
    assert "2 recordings" in text and "3.0 min" in text
    assert "uyanmaliydi" in text and "uyanmamaliydi" in text and "kesin" in text


def test_corpus_rm_removes_the_selected_recording(corpus_home, out):
    _write(corpus_home, [_row("a"), _row("b")])
    assert vcli._corpus(_cfg(), ["rm", "b"]) == 0
    assert "deleted" in out()
    assert [c.id for c in corpus_mod.load_manifest()] == ["a"]


def test_corpus_rm_reports_a_missing_id(corpus_home, out):
    _write(corpus_home, [_row("a")])
    assert vcli._corpus(_cfg(), ["rm", "yok"]) == 1
    assert "not found" in out()
    assert len(corpus_mod.load_manifest()) == 1


def test_corpus_import_uses_replay_assistant(corpus_home, monkeypatch, out):
    calls = []
    monkeypatch.setattr(corpus_mod, "build_replay_assistant", lambda: "ASISTAN")
    monkeypatch.setattr(corpus_mod, "import_recent",
                        lambda va, log: calls.append(va) or 3)
    assert vcli._corpus(_cfg(), ["import"]) == 0
    assert calls == ["ASISTAN"]
    assert "3 recordings imported" in out()


def test_corpus_label_with_nothing_to_label(corpus_home, out):
    _write(corpus_home, [_row("a"), _row("b")])
    assert vcli._corpus(_cfg(), ["label"]) == 0
    assert "no recordings to label" in out()


def test_corpus_unknown_subcommand_shows_usage(corpus_home, out):
    assert vcli._corpus(_cfg(), ["bogus"]) == 2
    assert "usage: alice voice corpus" in out()


def test_voice_cmd_dispatches_corpus(monkeypatch):
    seen = []
    monkeypatch.setattr(vcli, "load_config", lambda: "CFG")
    monkeypatch.setattr(vcli, "_corpus", lambda cfg, argv: seen.append((cfg, argv)) or 0)
    assert vcli.voice_cmd(["corpus", "stats"]) == 0
    assert seen == [("CFG", ["stats"])]
