"""A model key is tried when it is saved (#1147): a short request (the model list) with that key. A key the provider
turns away is not saved and the reason comes back; one that answers is saved and marked as working; one that can't be
tried (no answer, the network) is saved and says why. A key that isn't a model key is saved as before."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from alice.app.server import AppState
from alice.config import read_env
from alice.providers.openai_compat import ProviderError
from tests.conftest import make_config


class Lister:
    """A model client whose model list answers by the key it was made with."""

    def __init__(self, pc, made):
        self.key = pc.api_key
        self.closed = False
        made.append(self)

    def list_models(self):
        if self.key == "sk-test-bad":
            raise ProviderError("auth", "Invalid API key", 401)
        if self.key == "sk-test-offline":
            raise ProviderError("network", "connection refused")
        if self.key == "sk-test-slow":
            time.sleep(2)
        return [{"id": "m"}]

    def chat(self, *a, **k):
        raise AssertionError("trying a key must not send a chat")

    def close(self):
        self.closed = True


@pytest.fixture
def state(workdir, monkeypatch):
    from alice.app import server
    from alice.providers import ranking

    monkeypatch.setattr(ranking, "refresh_in_background", lambda *a, **k: None)
    monkeypatch.setattr(server, "KEY_TRY_TIMEOUT", 0.5)
    for k in ("A_API_KEY", "A_API_KEY_2", "GROQ_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    made: list[Lister] = []
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]},
                      providers={"a": {"base_url": "http://a", "api_key_env": "A_API_KEY", "custom": True}})
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: Lister(pc, made))
    st.made = made
    yield st
    st.shutdown()


def row(st, key):
    return next(r for r in st.keys()["keys"] if r["key"] == key)


def test_a_key_that_works_is_saved_and_marked_as_working(state):
    out = state.set_key("A_API_KEY", "sk-test-good")
    assert out == {"ok": True, "check": {"state": "works"}}
    assert os.environ["A_API_KEY"] == "sk-test-good" and read_env()["A_API_KEY"] == "sk-test-good"
    assert row(state, "A_API_KEY")["check"] == {"state": "works"}
    assert state.made[0].key == "sk-test-good" and state.made[0].closed  # the trial client is its own, and closed


def test_a_key_the_provider_turns_away_is_not_saved(state):
    state.set_key("A_API_KEY", "sk-test-good")
    out = state.set_key("A_API_KEY", "sk-test-bad")
    assert out["ok"] is False and out["check"]["state"] == "rejected"
    assert out["error"] == "a didn't accept this key: Invalid API key"
    assert os.environ["A_API_KEY"] == "sk-test-good" and read_env()["A_API_KEY"] == "sk-test-good"
    assert row(state, "A_API_KEY")["check"] == {"state": "works"}  # the saved key's line is unchanged


def test_a_key_that_cant_be_tried_is_saved_and_says_why(state):
    out = state.set_key("A_API_KEY", "sk-test-offline")
    assert out["ok"] is True and out["check"] == {"state": "untried", "error": "connection refused"}
    assert os.environ["A_API_KEY"] == "sk-test-offline"
    slow = state.set_key("A_API_KEY", "sk-test-slow")
    assert slow["ok"] is True and slow["check"] == {"state": "untried", "error": "no answer in 0.5 s"}


def test_another_account_key_is_tried_on_its_own(state):
    state.set_key("A_API_KEY", "sk-test-good")
    out = state.add_key("A_API_KEY", "sk-test-bad")
    assert out["ok"] is False and "didn't accept" in out["error"]
    assert "A_API_KEY_2" not in os.environ
    assert state.add_key("A_API_KEY", "sk-test-good-2") == {"ok": True, "key": "A_API_KEY_2", "check": {"state": "works"}}
    assert state.made[-1].key == "sk-test-good-2"


def test_deleting_or_a_key_that_isnt_a_model_key_is_not_tried(state):
    state.set_key("A_API_KEY", "sk-test-good")
    n = len(state.made)
    assert state.set_key("A_API_KEY", "") == {"ok": True}
    assert "check" not in row(state, "A_API_KEY")  # an empty key has no line about trying
    assert state.set_key("GROQ_API_KEY", "sk-test-bad") == {"ok": True}  # no provider called groq in this config
    assert len(state.made) == n


# ------------------------------------------------------------------ the Keys page (node, the kit stubbed)

JS = (Path(__file__).resolve().parents[1] / "alice" / "app" / "static" / "settings-connect.js").read_text(encoding="utf-8")
NODE = shutil.which("node")

STUBS = r"""
class El {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ""; this.children = []; this.hidden = false;
    this.textContent = text || ""; this.value = ""; this.title = ""; }
  appendChild(c) { this.children.push(c); return c; }
  append(...c) { this.children.push(...c); }
  setAttribute() {}
  addEventListener() {}
  querySelector() { return null; }
  focus() {}
}
const el = (tag, cls, text) => new El(tag, cls, text);
const _ = (s, v) => (v ? s.replace(/\{(\w+)\}/g, (m, k) => v[k]) : s);
const sxText = (tag, cls, text) => el(tag, cls, text);
const sxField = () => el("input", "sx-field");
const sxBtn = (label, onClick) => Object.assign(el("button", "sx-btn", label), { click: () => onClick() });
const sxActions = (...b) => { const r = el("div", "sx-actions"); r.append(...b.filter(Boolean)); return r; };
const sxItem = (title, meta, acts, o) => Object.assign(el("div", "sx-item", title), { meta, acts, dot: o && o.dot });
const sxPool = () => el("div");
const setTimeout = (f) => f();
const calls = [], toasts = [];
let redraws = 0, REPLY = {};
async function api(url, body) { calls.push([url, body]); return REPLY[body && body.key] || { ok: true }; }
const toast = (t) => toasts.push(t);
const sxRedraw = () => { redraws += 1; };
"""


def page(parts: list[dict], script: str) -> dict:
    if NODE is None:
        pytest.skip("needs node")
    start = JS.index("function sxKey(parts, o) {")
    fn = JS[start : JS.index("\n}\n", start) + 3]
    body = ("(async () => { const parts = " + json.dumps(parts) + "; const wrap = sxKey(parts); const [item, form] = wrap.children;"
            " const fields = form.children.filter((c) => c.className === 'sx-entry').map((r) => r.children.find((c) => c.tag === 'input'));"
            " const save = form.children[form.children.length - 1].children[0];" + script + "})();")
    r = subprocess.run([str(NODE), "-e", STUBS + fn + body], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


KEY = {"key": "A_API_KEY", "label": "A", "provider": "a", "field": "key"}


def test_the_line_says_whether_the_saved_key_works():
    show = "console.log(JSON.stringify({ meta: item.meta, dot: item.dot }));"
    works = page([{**KEY, "set": True, "source": "file", "preview": "••••good", "check": {"state": "works"}}], show)
    assert works == {"meta": "••••good · works", "dot": "ok"}
    untried = page([{**KEY, "set": True, "source": "file", "preview": "••••good",
                     "check": {"state": "untried", "error": "connection refused"}}], show)
    assert untried == {"meta": "••••good · not tried: connection refused", "dot": "warn"}


def test_a_key_the_provider_turns_away_says_why_and_stays_in_the_field():
    out = page([{**KEY, "set": False}], """
      REPLY.A_API_KEY = { ok: false, error: "a didn't accept this key: Invalid API key" };
      fields[0].value = "sk-test-bad";
      await save.click();
      console.log(JSON.stringify({ toasts, redraws, kept: fields[0].value }));""")
    assert out == {"toasts": ["a didn't accept this key: Invalid API key"], "redraws": 0, "kept": "sk-test-bad"}


def test_parts_go_address_first_and_a_failed_part_stops_the_rest():
    parts = [{**KEY, "key": "CF_TOKEN", "label": "Cloudflare", "field": "Token", "set": False},
             {"key": "CF_ACCOUNT", "label": "Cloudflare", "field": "Account ID", "provider": "", "set": False}]
    out = page(parts, """
      fields[0].value = "sk-test-0000"; fields[1].value = "acc";
      REPLY.CF_TOKEN = { ok: true, check: { state: "untried", error: "no answer in 12 s" } };
      await save.click();
      const first = { calls: calls.map((c) => c[1].key), toasts: toasts.slice(), redraws };
      calls.length = 0; toasts.length = 0;
      fields[0].value = "sk-test-0001"; fields[1].value = "acc2";
      REPLY.CF_ACCOUNT = { ok: false, error: "the value must be a single line" };
      await save.click();
      console.log(JSON.stringify({ first, calls: calls.map((c) => c[1].key), toasts, kept: [fields[0].value, fields[1].value] }));""")
    assert out["first"] == {"calls": ["CF_ACCOUNT", "CF_TOKEN"], "redraws": 1,
                            "toasts": ["Cloudflare saved, but it couldn't be tried: no answer in 12 s"]}
    assert out["calls"] == ["CF_ACCOUNT"] and out["toasts"] == ["the value must be a single line"]
    assert out["kept"] == ["sk-test-0001", "acc2"]  # nothing after the failed part was sent
