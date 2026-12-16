"""Settings → Models drawn with the Atelier design language (#1100, docs/DESIGN.md): one row per job (main model, quick
tasks, voice, images) saying what the job is for, the model it uses and who chose it; a job's list only offers models
that suit it; providers below. The page's own rules sit in models.js and models.css, outside ui.js."""

import json
import re
import shutil
import subprocess

import pytest

from alice.app.server import STATIC, STATIC_FILES
from alice.providers.router import PINNABLE_ROLES, Router
from tests.conftest import FakeProvider, make_config

JS = (STATIC / "models.js").read_text(encoding="utf-8")
CSS = (STATIC / "models.css").read_text(encoding="utf-8")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def test_the_page_is_served_and_loaded_after_ui_and_the_design_language():
    assert STATIC_FILES.get("models.js") == "text/javascript" and STATIC_FILES.get("models.css") == "text/css"
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert html.count('src="/static/models.js"') == 1 and html.count('href="/static/models.css"') == 1
    assert html.index('src="/static/ui.js"') < html.index('src="/static/models.js"')
    assert html.index('href="/static/atelier.css"') < html.index('href="/static/models.css"')


def test_the_page_lives_in_its_own_file():
    ui = (STATIC / "ui.js").read_text(encoding="utf-8")
    assert "function modelsPage(" in JS and "function modelsPage(" not in ui
    old = (STATIC / "app.css").read_text(encoding="utf-8")
    assert ".prov-card" not in old and ".mp-hero" not in old and ".pc-model" not in old


def test_the_page_builds_with_the_design_languages_parts_only():
    used = set(re.findall(r'"((?:at|mdl|mp|pc|prov)-[a-z-]+)', JS)) | set(re.findall(r'\b((?:at|mdl|mp|pc|prov)-[a-z-]+)', JS))
    assert not {c for c in used if c.startswith(("mp-", "pc-", "prov-"))}, used
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b|\b\d+ms\b", CSS), "models.css takes colours and durations from tokens"


def test_every_job_that_keeps_a_pick_has_a_row():
    roles = re.findall(r'\["(brain|fast|voice|vision)", "[a-z]+", "[a-z]+"', JS)
    assert tuple(roles) == PINNABLE_ROLES or sorted(roles) == sorted(PINNABLE_ROLES)


def test_catalog_rows_say_which_models_read_pictures(monkeypatch):
    cfg = make_config({"brain": ["a:m"]}, providers={"a": {"base_url": "https://a.example/v1", "api_key_env": ""}})
    r = Router(cfg, provider_factory=lambda pc: FakeProvider("a", []), sleep=lambda s: None,
               auto_cache={"results": {"a:m": {"ok": True}}})
    monkeypatch.setattr(Router, "supports_vision", lambda self, ref: ref == "a:m")
    rows = [m for p in r.catalog_view() for m in p["models"]]
    assert rows and all("vision" in m for m in rows) and rows[0]["vision"] is True


def _run(body: str):
    code = "const _ = (s, v) => v ? s.replace(/\\{(\\w+)\\}/g, (m, k) => v[k]) : s;\n" + JS + "\n" + body + \
        "\nconsole.log(JSON.stringify(out));"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


DATA = """
const data = {
  models: { brain: [{ ref: "a:down", ok: false }, { ref: "a:big", ok: true }], fast: [{ ref: "a:small", ok: true }] },
  all: { pins: { voice: "b:talk" }, providers: [
    { name: "a", enabled: true, hidden: false, models: [
      { ref: "a:big", model: "big", ok: true, vision: true },
      { ref: "a:small", model: "small", ok: true, vision: false, main: false },
      { ref: "a:old", model: "old", ok: false, retired: true, vision: true },
      { ref: "a:off", model: "off", ok: true, hidden: true, vision: true },
      { ref: "a:embed", model: "embed", ok: true, chat: false } ] },
    { name: "b", enabled: true, hidden: true, models: [{ ref: "b:talk", model: "talk", ok: true }] },
    { name: "c", enabled: false, hidden: false, models: [{ ref: "c:x", model: "x", ok: true }] } ] },
};
const refs = (groups) => groups.flatMap(([p, rows]) => rows.map((x) => x.ref));
"""


@needs_node
def test_a_job_shows_your_pick_or_its_first_ready_automatic_model():
    got = _run(DATA + 'const out = ["brain", "fast", "voice", "vision"].map((r) => mdlCurrent(r, data));')
    assert got == [{"ref": "a:big", "picked": False}, {"ref": "a:small", "picked": False},
                   {"ref": "b:talk", "picked": True}, {"ref": "", "picked": False}]


@needs_node
def test_a_jobs_list_only_offers_models_that_suit_it():
    got = _run(DATA + 'const out = { brain: refs(mdlChoices("brain", data.all)), fast: refs(mdlChoices("fast", data.all)),'
                      ' vision: refs(mdlChoices("vision", data.all)) };')
    # never: retired, switched off, not a chat model, a hidden or keyless provider; images: only models that read them
    assert got == {"brain": ["a:big"], "fast": ["a:big", "a:small"], "vision": ["a:big"]}


def test_the_settings_window_draws_the_pages_head_and_finds_its_rows():
    """settings.js turns a page's heading and first line into its tinted head and searches rows marked
    data-settings-row; the page gives it both instead of drawing a second head of its own."""
    assert 'pane.append(el("h2", "", _("Models"))' in JS and "at-hero" not in JS
    assert JS.count("dataset.settingsRow") >= 5
