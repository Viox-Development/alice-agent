"""Tests never download CLIProxyAPI from GitHub (#1818): not from a test's own code, and not from a server that a
module-scoped fixture starts before any test's own fixtures run (tests/test_web_page.py's did). The guard lives in
tests/conftest.py (no_cliproxy_download)."""

from __future__ import annotations

import threading

import pytest

from alice.app import cliproxy, cliproxy_setup as cs


def what_reaches_github() -> dict[str, object]:
    """Start the proxy the way the app server does at launch, then ask for the release, the checksums and the archive."""
    before = set(threading.enumerate())
    cliproxy.start_in_background(install=True, version=cs.PINNED_VERSION)
    started = [t.name for t in threading.enumerate() if t not in before and t.name == "alice-cliproxy"]
    refused = []
    for ask in (lambda: cs._release_json(cs.PINNED_VERSION),
                lambda: cs._find_checksums({"assets": [{"name": "checksums.txt", "browser_download_url": "https://x"}]}),
                lambda: cs._download("https://x/a.tar.gz", cs.cliproxy.home() / "a.tar.gz")):
        try:
            ask()
        except AssertionError as e:
            refused.append(str(e))
    return {"started": started, "refused": refused}


@pytest.fixture(scope="module")
def at_module_setup():
    return what_reaches_github()


def test_a_module_scoped_fixture_starts_no_proxy_and_reaches_no_github(at_module_setup):
    assert at_module_setup["started"] == []
    assert len(at_module_setup["refused"]) == 3 and all("GitHub" in r for r in at_module_setup["refused"])


def test_a_test_reaches_no_github_either():
    seen = what_reaches_github()
    assert seen["started"] == [] and len(seen["refused"]) == 3


def test_a_fake_client_of_a_test_still_answers(monkeypatch):
    class Answer:
        def raise_for_status(self):
            pass

        def json(self):
            return {"tag_name": "v1"}

    class Client:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def get(self, url, headers=None):
            return Answer()

    monkeypatch.setattr(cs.httpx, "Client", Client)
    assert cs._release_json("v1") == {"tag_name": "v1"}
