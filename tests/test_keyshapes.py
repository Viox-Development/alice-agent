"""The one place that says what a key looks like (alice/keyshapes.py): every kind each caller knew before, and ordinary
text that must pass."""

from __future__ import annotations

import pytest

from alice import config_cli, keyshapes
from alice.account import cloud_memory
from alice.core import clipwatch
from alice.providers.openai_compat import redact

A = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0u1V2w3X4y5Z6"  # 52 made-up characters

KEYS = ["ghp_" + A[:36], "gho_" + A[:36], "ghu_" + A[:36], "ghs_" + A[:36], "ghr_" + A[:36], "github_pat_" + A,
        "sk-" + A[:40], "sk-or-v1-" + A, "sk-proj-" + A, "sk-ant-" + A, "AIza" + A[:35], "gsk_" + A[:44],
        "csk-" + A[:40], "nvapi-" + A, "xai-" + A[:48], "hf_" + A[:34], "glpat-" + A[:24], "npm_" + A[:36],
        "pypi-" + A, "AKIA" + A[:16].upper()] + [f"xox{kind}-" + A[:24] for kind in "abprs"]

ORDINARY = ["Please ask-me-anything about the task-list-of-the-day.", "Set npm_config_registry before you install.",
            "The workflow uses pypi-publish to release.", "from huggingface_hub import hf_hub_download",
            "https://github.com/a/b/pull/12", "Toplantı yarın saat üçte, gündemi sonra yollarım.",
            "the risk-assessment-framework-document is ready", "a highlight-the-differences view"]


@pytest.mark.parametrize("key", KEYS)
def test_every_caller_knows_the_key(key):
    assert keyshapes.LOOSE_RX.search(f"the key is {key} now"), key
    assert key not in redact(f"401: bad key {key}")
    if not key.startswith(("npm_", "pypi-")):  # package names start like that too: only the whole key counts
        assert config_cli.mask(key) == "***"
        assert clipwatch.looks_secret(key)
    assert cloud_memory._KEY.search(f"note: {key}")


@pytest.mark.parametrize("key", ["ghp_" + A[:36], "github_pat_" + A, "sk-proj-" + A, "AIza" + A[:35], "glpat-" + A[:24],
                                 "gsk_" + A[:44], "hf_" + A[:34]])
def test_a_whole_key_is_masked_behind_a_letter_too(key):
    assert key not in keyshapes.LOOSE_RX.sub("***", f"token{key}")


@pytest.mark.parametrize("key", [k for k in KEYS if not k.startswith(("xox", "AKIA"))])
def test_a_whole_key_is_kept_out_of_commits(key):
    assert keyshapes.SECRET_RX.search(f"+KEY = '{key}'"), key


@pytest.mark.parametrize("key", ["sk-" + A[:20], "rk-" + A[:20], "pk-" + A[:20], "ghp_" + A[:30],
                                 "github_pat_" + A[:30], "AIza" + A[:30], "xoxb-" + A[:10]])
def test_notes_refuse_the_shorter_shapes_too(key):
    assert cloud_memory._KEY.search(key), key


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_sentences_pass(text):
    assert not keyshapes.SECRET_RX.search(text)
    assert not keyshapes.LOOSE_RX.search(text)
    assert not keyshapes.PREFIX_RX.match(text)
    assert not cloud_memory._KEY.search(text)
    assert not clipwatch.looks_secret(text)
    assert redact(text) == text
