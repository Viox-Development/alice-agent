"""The phone UI bundled into the Android app (#1214): scripts/bundle_phone_ui.py copies m.html and everything it uses,
the page reaches its backend only through window.AliceBackend (backend.js), and backend.js's version check says
"update" for the right cases."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "alice" / "app" / "static"


def _bundler():
    spec = importlib.util.spec_from_file_location("bundle_phone_ui", ROOT / "scripts" / "bundle_phone_ui.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    out = tmp_path_factory.mktemp("phone-ui")
    info = _bundler().build(out)
    return out, info


def test_every_file_the_page_loads_is_bundled(bundle):
    out, info = bundle
    page = (out / "ui" / "index.html").read_text(encoding="utf-8")
    refs = set(re.findall(r'(?:src|href)="/static/([^"?]+)"', page))
    assert {"m.js", "backend.js", "dm.js", "i18n.js", "bundle-boot.js", "m-settings.js", "dm.css"} <= refs
    for name in refs:
        assert (out / "static" / name).is_file(), name
    # fonts and pictures the styles use, and the translations
    for name in ("Geist.woff2", "SourceSerif4-latin.woff2", "alice.png", "i18n/tr.js", "GEIST-LICENSE.txt"):
        assert (out / "static" / name).is_file(), name
    # bundle.json lists every file with its checksum
    for rel, sha in info["files"].items():
        assert hashlib.sha256((out / rel).read_bytes()).hexdigest() == sha, rel


def test_bundled_files_are_the_served_ones(bundle):
    out, _info = bundle
    from alice.app.server import STATIC_FILES

    for p in (out / "static").iterdir():
        if p.is_file() and p.name not in ("bundle-boot.js",) and not p.name.endswith((".txt", ".md")):
            assert p.name in STATIC_FILES, f"{p.name} is bundled but the core doesn't serve it"
            assert p.read_bytes() == (STATIC / p.name).read_bytes()


def test_the_page_has_no_key_and_no_placeholder(bundle):
    out, _info = bundle
    page = (out / "ui" / "index.html").read_text(encoding="utf-8")
    assert "{{" not in page
    assert '<meta content="" name="alice-token"/>' in page  # the app hands the key to backend.js, never the page
    assert 'rel="manifest"' not in page
    assert 'http-equiv="Content-Security-Policy"' in page and "connect-src http: https:" in page
    # the language is picked before i18n.js reads it, and backend.js comes before the scripts that use it
    assert page.index("bundle-boot.js") < page.index("/static/i18n.js")
    assert page.index("/static/backend.js") < page.index("/static/m.js")
    block = json.loads(re.search(r'<script id="alice-i18n" type="application/json">(.*?)</script>', page).group(1))
    assert block["lang"] == "en" and ["tr", "Türkçe", True] in block["languages"]


def test_catalog_is_the_one_the_core_serves(bundle):
    out, _info = bundle
    from alice.app.server import _catalog_script

    assert (out / "static" / "i18n" / "tr.js").read_bytes() == _catalog_script("tr")[1]


def test_rebuilding_replaces_the_old_bundle(tmp_path):
    b = _bundler()
    b.build(tmp_path)
    (tmp_path / "static" / "stale.js").write_text("x", encoding="utf-8")
    b.build(tmp_path)
    assert not (tmp_path / "static" / "stale.js").exists()


def test_a_file_that_is_held_for_a_moment_is_waited_for(tmp_path, monkeypatch):
    b, real, tried = _bundler(), shutil.rmtree, []

    def held(folder):
        tried.append(folder)
        if len(tried) < 3:
            raise OSError(145, "The directory is not empty")
        real(folder)

    monkeypatch.setattr(b.shutil, "rmtree", held)
    old = tmp_path / "old"
    old.mkdir()
    b.clear(old, wait=0)
    assert not old.exists() and len(tried) == 3
    monkeypatch.setattr(b.shutil, "rmtree", lambda folder: (_ for _ in ()).throw(OSError(145, "held")))
    with pytest.raises(OSError):
        b.clear(tmp_path, tries=2, wait=0)


def test_the_served_page_loads_backend_js_before_m_js():
    page = (STATIC / "m.html").read_text(encoding="utf-8")
    assert page.index("/static/backend.js") < page.index("/static/m.js")


def test_the_phone_ui_reaches_its_backend_only_through_alice_backend():
    """A direct fetch("/api/..."), EventSource or location.host would go to the app's own origin in the bundle."""
    bad = []
    for name in ("m.js", "dm.js", "dm-more.js", "dm-create.js", "dm-work.js", "m-kasa.js", "m-settings.js"):
        for n, line in enumerate((STATIC / name).read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r'(?<![\w.])fetch\(\s*["`]/api|new EventSource\(|location\.host\b', line):
                bad.append(f"{name}:{n}: {line.strip()}")
    assert not bad, "go through AliceBackend (backend.js):\n" + "\n".join(bad)


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize(("hello", "app", "want"), [
    ({"api_version": 1, "api_versions": [1], "min_app_version": "0.7.0"}, "0.7.1", {"ok": True}),
    ({"api_version": 1, "api_versions": [1], "min_app_version": "0.7.0"}, "0.7.0", {"ok": True}),
    ({"api_version": 1, "api_versions": [1], "min_app_version": "0.7.2"}, "0.7.1", {"ok": False, "why": "app_old", "need": "0.7.2"}),
    ({"api_version": 1, "api_versions": [1], "min_app_version": "0.8.0"}, "0.10.0", {"ok": True}),  # numeric, not text
    ({"api_version": 2, "api_versions": [2], "min_app_version": "0.9.0"}, "0.8.0", {"ok": False, "why": "app_old", "need": "0.9.0"}),
    ({"api_version": 0, "api_versions": [0], "min_app_version": "0.1.0"}, "0.8.0", {"ok": False, "why": "core_old"}),
    ({"api_version": 1, "api_versions": [1, 2], "min_app_version": "0.7.0"}, "0.7.0-dev", {"ok": True}),
    ({"api_version": 1, "min_app_version": "0.7.0"}, "", {"ok": True}),  # an app that doesn't know its version
    (None, "0.7.0", {"ok": True}),  # no hello (offline): never block
])
def test_backend_compat(hello, app, want):
    code = ("const b = require(process.argv[1]);"
            "process.stdout.write(JSON.stringify(b.compat(JSON.parse(process.argv[2]), process.argv[3], 1)));")
    r = subprocess.run([NODE, "-e", code, str(STATIC / "backend.js"), json.dumps(hello), app],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == want
