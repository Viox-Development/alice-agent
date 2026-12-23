"""Settings > Models, written from scratch in settings-alice.js: one line per job (main model, quick tasks, voice,
images) saying what the job is for and the model it uses, chosen from a menu; a job's list only offers models that suit
it; providers below; the order each job tries its models in below them."""

import json
import re
import shutil
import subprocess

import pytest

from alice.app.server import STATIC
from alice.providers.router import PINNABLE_ROLES, Router
from tests.conftest import FakeProvider, make_config

JS = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def test_every_job_that_keeps_a_pick_has_a_line():
    block = JS[JS.index("const SX_ROLES = [") : JS.index("];", JS.index("const SX_ROLES = ["))]
    roles = re.findall(r'\["(brain|fast|voice|vision)", _\(', block)
    assert sorted(roles) == sorted(PINNABLE_ROLES)


def test_catalog_rows_say_which_models_read_pictures(monkeypatch):
    cfg = make_config({"brain": ["a:m"]}, providers={"a": {"base_url": "https://a.example/v1", "api_key_env": ""}})
    r = Router(cfg, provider_factory=lambda pc: FakeProvider("a", []), sleep=lambda s: None,
               lists={})
    monkeypatch.setattr(Router, "supports_vision", lambda self, ref: ref == "a:m")
    rows = [m for p in r.catalog_view() for m in p["models"]]
    assert rows and all("vision" in m for m in rows) and rows[0]["vision"] is True


def _run(body: str):
    part = JS[JS.index("function sxModelNow(") : JS.index("function sxModelMenu(")]
    provider = JS[JS.index("const SX_PC_PROVIDERS") : JS.index("// A provider's state")]
    code = "const ALICE_WEB = false;\n" + provider + part + "\n" + body + "\nconsole.log(JSON.stringify(out));"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


DATA = """
const models = { brain: [{ ref: "a:down", ok: false }, { ref: "a:big", ok: true }], fast: [{ ref: "a:small", ok: true }] };
const all = { pins: { voice: "b:talk" }, providers: [
  { name: "a", enabled: true, hidden: false, models: [
    { ref: "a:big", model: "big", ok: true, vision: true },
    { ref: "a:small", model: "small", ok: true, vision: false, main: false },
    { ref: "a:old", model: "old", ok: false, retired: true, vision: true },
    { ref: "a:off", model: "off", ok: true, hidden: true, vision: true },
    { ref: "a:embed", model: "embed", ok: true, chat: false } ] },
  { name: "b", enabled: true, hidden: true, models: [{ ref: "b:talk", model: "talk", ok: true }] },
  { name: "c", enabled: false, hidden: false, models: [{ ref: "c:x", model: "x", ok: true }] } ] };
const refs = (groups) => groups.flatMap(([p, rows]) => rows.map((x) => x.ref));
"""


@needs_node
def test_a_job_shows_your_pick_or_its_first_ready_automatic_model():
    got = _run(DATA + 'const out = ["brain", "fast", "voice", "vision"].map((r) => sxModelNow(r, models, all));')
    assert got == [{"ref": "a:big", "picked": False}, {"ref": "a:small", "picked": False},
                   {"ref": "b:talk", "picked": True}, {"ref": "", "picked": False}]


@needs_node
def test_a_jobs_list_only_offers_models_that_suit_it():
    got = _run(DATA + 'const out = { brain: refs(sxModelChoices("brain", all)), fast: refs(sxModelChoices("fast", all)),'
                      ' vision: refs(sxModelChoices("vision", all)) };')
    # never: retired, switched off, not a chat model, a hidden or keyless provider; images: only models that read them
    assert got == {"brain": ["a:big"], "fast": ["a:big", "a:small"], "vision": ["a:big"]}


def test_the_order_is_on_the_page_and_rows_can_be_found():
    models = JS[JS.index("SX_DRAW.models = async") : JS.index("SX_DRAW.voice = async")]
    assert "sxOrder(page, all)" in models
    assert "sxLine(" in models and "sxItem(" in models  # both mark themselves data-settings-row for the search
