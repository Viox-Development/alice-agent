"""Continue a stopped task with another model, from its page on the desktop and the phone (#1225).

Before: a task that stopped on a model's limit could only be continued on the same model; the page had no way to pick
another one. Now the task page has "Another model": it lists the models that can take the task over, pins the pick on
that task's chat and sends Continue to it, while the chat in front keeps its own model."""
from __future__ import annotations

import shutil
import time

import httpx
import pytest

from alice.app.server import STATIC, AppServer, AppState
from tests.conftest import FakeProvider, make_config
from tests.test_side_pane import _run_pure

node = pytest.mark.skipif(shutil.which("node") is None, reason="node yok")


@node
def test_choices_are_the_models_that_can_take_it_over():
    out = _run_pure("""
      const all = {brain: ["a:m"], pinned: "", providers: [
        {name: "a", enabled: true, models: [
          {ref: "a:m"}, {ref: "a:hidden", hidden: true}, {ref: "a:twin", twin: "a:m"},
          {ref: "a:nochat", chat: false}, {ref: "a:aux", main: false}, {ref: "a:broken", ok: false}, {ref: "a:big"}]},
        {name: "off", enabled: false, models: [{ref: "off:x"}]},
        {name: "gone", enabled: true, hidden: true, models: [{ref: "gone:x"}]},
        {name: "b", label: "Bee", enabled: true, models: [{ref: "b:y"}]},
      ]};
      return [wvResumeChoices(all), wvResumeChoices({...all, pinned: "b:y"}).filter(x => x.now).map(x => x.ref),
              wvResumeChoices(all, 2).length, wvResumeChoices(null), wvResumeChoices({providers: "x"})];
    """)
    rows, pinned_now, capped, empty, bad = out
    assert [(r["ref"], r["provider"], r["now"]) for r in rows] == [
        ("a:m", "a", True), ("a:big", "a", False), ("b:y", "Bee", False)]
    assert pinned_now == ["b:y"] and capped == 2 and empty == [] and bad == []


def test_both_task_pages_offer_another_model_when_it_stopped():
    shared = (STATIC / "workview.js").read_text(encoding="utf-8")
    assert "async function wvResumeWithModel(" in shared and '"/api/models/all?sid="' in shared
    assert '{ role: "brain", ref, sid }' in shared and '{ text: _("Continue"), sid }' in shared
    for page in ("side.js", "dm-work.js"):
        js = (STATIC / page).read_text(encoding="utf-8")
        i = js.index('_("Another model")')
        assert "wvResumeWithModel(other, w.id," in js[i : i + 200]
        # offered next to Continue, which shows only for a stopped or waiting task
        assert '_("Continue")' in js[max(0, i - 600) : i]


def _wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    seen: list[str] = []
    prov.script = lambda model, messages, tools, **kw: (seen.append(model), "tamam")[1]
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client, seen
    srv.stop()


def test_pick_then_continue_runs_the_stopped_chat_on_the_new_model(app):
    state, client, seen = app
    assert client.post("/api/send", json={"text": "görev"}).json()["ok"]
    assert _wait(lambda: not state.chat.busy and any(m.get("role") == "assistant" for m in state.agent.messages))
    state.chat.save()
    task = state.sid
    client.post("/api/new", json={})
    front = state.sid
    assert front != task

    # what the menu does: pin the pick on the task's chat, then send Continue to that chat
    assert client.post("/api/model", json={"role": "brain", "ref": "a:other", "sid": task}).json()["ok"]
    seen.clear()
    assert client.post("/api/send", json={"text": "Continue", "sid": task}).json()["ok"]
    assert _wait(lambda: "other" in seen), seen
    assert state.sid == front and state.chat.router.role_overrides.get("brain") != ["a:other"]
    assert client.get("/api/state", params={"sid": task}).json()["model"] == "a:other"
