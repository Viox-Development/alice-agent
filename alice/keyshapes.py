"""What an API key or token looks like: the one place that says it. Standard library only.

The callers ask with different care, so there are three shapes:

- `SECRET_RX`: a whole key in a text, long enough that ordinary words and code don't match (a commit, a shared file);
- `LOOSE_RX`: anything that starts like a key, for masking what is shown or logged, where hiding too much costs little;
- `PREFIX_RX`: a single value that is meant to be a key, judged by how it starts.

A new kind of key goes into all three that apply; tests/test_keyshapes.py holds an example of each.
"""

from __future__ import annotations

import re

SECRET_RX = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|sk-[A-Za-z0-9_-]{32,}|AIza[0-9A-Za-z_-]{35}|"
    r"gsk_[A-Za-z0-9]{40,}|nvapi-[A-Za-z0-9_-]{40,}|xai-[A-Za-z0-9]{40,}|hf_[A-Za-z0-9]{30,}|glpat-[A-Za-z0-9_-]{20,}|"
    r"npm_[A-Za-z0-9]{36}|pypi-[A-Za-z0-9_-]{50,}|_authToken\s*=\s*[A-Za-z0-9._-]{20,}|https?://[^\s/:@]+:[^\s/@]{16,}@|"
    r"xox[baprs]-[A-Za-z0-9-]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----")

# No letter or digit before the prefix: "task-list-of-the-day" holds no "sk-" key. npm and PyPI only at their full
# length: "npm_config_registry" and "pypi-publish" are names.
LOOSE_RX = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_\w{8,}|sk-[\w-]{8,}|xox[abeprs]-[\w-]{8,}|AIza[\w-]{8,}|glpat-[\w-]{8,}|"
    r"hf_[A-Za-z0-9]{8,}|gsk_[A-Za-z0-9]{8,}|csk-[A-Za-z0-9]{12,}|nvapi-[\w-]{8,}|xai-[A-Za-z0-9]{12,}|"
    r"npm_[A-Za-z0-9]{36}|pypi-[\w-]{50,}|AKIA[0-9A-Z]{16})|"
    # A whole key is one wherever it stands, also right behind a letter ("tokenghp_...")
    r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{40,}|sk-(?=[\w-]*\d)[\w-]{32,}|AIza[\w-]{35}|glpat-(?=[\w-]*\d)[\w-]{20,}|"
    r"gsk_[A-Za-z0-9]{40,}|hf_[A-Za-z0-9]{30,}")

PREFIX_RX = re.compile(
    r"^(?:gh[pousr]_|github_pat_|sk-|xox[abeprs]-|AIza|glpat-|hf_|gsk_|csk-|nvapi-|xai-|AKIA|ya29\.|eyJ)")
