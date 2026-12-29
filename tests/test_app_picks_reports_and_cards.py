"""A pick is kept when no more chats fit, a branch isn't switched from a chat that only can be read, a proposal that
could not start stays, and a report for a deleted chat doesn't bring it back."""

from __future__ import annotations

import httpx
import pytest

from alice import session, work
from alice.app.server import AppServer, AppState, SessionsAPI

from tests.conftest import FakeProvider, make_config


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    prov.script = lambda model, messages, tools, **kw: "tamam"
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    srv.stop()


def _saved(sid: str, workdir) -> None:
    session.save(sid, [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], workdir, {})


def test_a_mode_picked_while_no_more_chats_fit_is_kept(app, workdir, monkeypatch):
    state, client = app
    sid = session.new_session_id()
    _saved(sid, workdir)
    monkeypatch.setattr(state, "running", lambda: ["x"] * state.MAX_BACKGROUND)
    r = client.post("/api/mode", json={"mode": "ask", "sid": sid}).json()
    assert r["ok"] and r["mode"] == "ask"


def test_a_chat_that_can_only_be_read_does_not_switch_the_branch(app, monkeypatch):
    state, client = app
    switched = []
    monkeypatch.setattr("alice.tools.github.switch_branch", lambda *a, **k: switched.append(a) or "")
    monkeypatch.setattr(state, "read_only", lambda sid: "only read")
    r = client.post("/api/git/switch", json={"branch": "main"})
    assert r.status_code == 409 and r.json()["error"] == "only read" and not switched


def test_a_proposal_whose_task_failed_to_start_stays(app, monkeypatch):
    state, client = app
    row = work.add_suggestion("Tidy", "Tidy the folder")

    def start(self, *a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(SessionsAPI, "start", start)
    try:
        client.post("/api/work/action", json={"action": "accept", "id": row["id"]})
    except httpx.HTTPError:
        pass
    assert [r["id"] for r in work.list_suggestions()] == [row["id"]]


def test_a_report_for_a_deleted_chat_does_not_bring_it_back(app, workdir):
    state, _client = app
    sid = session.new_session_id()
    _saved(sid, workdir)
    state.delete_session(sid)
    assert state.deliver(sid, "[Session finished] done", tries=1)
    assert state.find_chat(sid) is None and not (session.sessions_dir() / f"{sid}.json").exists()
