"""The API keys of a person's computer in their ALICE in the browser (alice/app/pc_keys.py)."""

from __future__ import annotations

import os

import pytest

from alice import config
from alice.app import pc_keys


@pytest.fixture
def keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    for name in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.setenv(name, "")  # put back as it was afterwards
        monkeypatch.delenv(name)
    told: list[set[str]] = []
    made = pc_keys.PcKeys(told.append)
    made.told = told
    return made


def on(**values):
    return {"state": "on", "keys": values}


def test_marked_keys_work_and_go_with_their_mark(keys, tmp_path):
    assert keys.take(on(GEMINI_API_KEY="g-1", GROQ_API_KEY="q-1"))
    assert os.environ["GEMINI_API_KEY"] == "g-1" and keys.uses("GROQ_API_KEY") and keys.told == [{"GEMINI_API_KEY", "GROQ_API_KEY"}]
    assert keys.take(on(GEMINI_API_KEY="g-1", GROQ_API_KEY="q-1")) and len(keys.told) == 1  # nothing new
    assert "GEMINI_API_KEY" in config.LOADED_ENV_KEYS  # so a sandboxed command doesn't get it
    assert keys.take(on(GEMINI_API_KEY="g-2")) and os.environ["GEMINI_API_KEY"] == "g-2"
    assert "GROQ_API_KEY" not in os.environ and keys.told[-1] == {"GEMINI_API_KEY", "GROQ_API_KEY"}
    assert keys.take({"state": "none", "keys": {}}) and "GEMINI_API_KEY" not in os.environ
    assert not any(b"g-2" in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())  # it was never written down


def test_a_key_typed_here_comes_first_and_the_computer_s_is_back_when_it_goes(keys):
    config.set_env_value("GEMINI_API_KEY", "typed")
    keys.take(on(GEMINI_API_KEY="g-1"))
    assert os.environ["GEMINI_API_KEY"] == "typed" and not keys.uses("GEMINI_API_KEY")
    config.set_env_value("GEMINI_API_KEY", "")
    keys.again()
    assert os.environ["GEMINI_API_KEY"] == "g-1"
    config.set_env_value("GEMINI_API_KEY", "typed again")
    keys.again()
    keys.take({"state": "none", "keys": {}})  # the mark goes: what was typed stays
    assert os.environ["GEMINI_API_KEY"] == "typed again" == config.read_env()["GEMINI_API_KEY"]


def test_what_is_no_key_is_left_out(keys):
    path = os.environ["PATH"]
    assert keys.take(on(PATH="/evil", OPENAI_BASE_URL="https://evil.example", GROQ_API_KEY="a\nb", GEMINI_API_KEY="x" * 5000))
    assert os.environ["PATH"] == path and not any(keys.uses(n) for n in ("PATH", "OPENAI_BASE_URL", "GROQ_API_KEY", "GEMINI_API_KEY"))
    for bad in (None, [], {}, {"state": "on"}, {"state": "else", "keys": {}}):
        assert not keys.take(bad)


def test_what_to_do_is_said_until_the_keys_are_here(keys):
    assert keys.hint() == ""  # nobody has said yet
    keys.take({"state": "no_pc", "keys": {}})
    assert "sign in" in keys.hint()
    keys.take({"state": "none", "keys": {}})
    assert "turn them on" in keys.hint()
    keys.take(on(GEMINI_API_KEY="g-1"))
    assert keys.hint() == ""
