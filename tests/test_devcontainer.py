"""The dev container (#546) stays valid and installs what the checks in CONTRIBUTING.md need."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _config() -> dict:
    return json.loads((ROOT / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8"))


def test_devcontainer_uses_an_official_python_image():
    image = _config()["image"]
    assert image.startswith("mcr.microsoft.com/devcontainers/python:3.")
    minor = int(image.split(":3.", 1)[1].split("-", 1)[0])
    assert minor >= 10  # pyproject.toml: requires-python >= 3.10


def test_devcontainer_installs_the_dev_dependencies_and_ripgrep():
    cmd = _config()["postCreateCommand"]
    assert 'pip install -e ".[dev]"' in cmd and "pytest-cov" in cmd and "ripgrep" in cmd


def test_devcontainer_recommends_the_python_and_ruff_extensions():
    extensions = _config()["customizations"]["vscode"]["extensions"]
    assert {"ms-python.python", "charliermarsh.ruff"} <= set(extensions)


def test_contributing_mentions_the_dev_container():
    text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert ".devcontainer/devcontainer.json" in text and "Codespaces" in text
