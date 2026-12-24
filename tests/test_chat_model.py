"""A default model for new chats and a model per chat that sticks (#1213).

Before, one global pinned_brain: a model picked in one chat changed it everywhere, and a leftover pin
(pinned_brain = "llamacpp:ALICE Theorem" from a test) made the vision check treat a chat running on Claude as blind
(#1211). Now Settings sets the default (default_model, migrated from pinned_brain in code), each chat keeps the model
picked in it in its session file, and whatever asks "which model serves this chat" reads the chat's model."""
from __future__ import annotations

import queue
import time

import httpx
import pytest

from alice import session as sess
from alice.app.server import AppServer, AppState, start_mode
from alice.providers.router import ChatRouter, default_model
from tests.conftest import FakeProvider, make_config


def _wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class App:
    """An app state with a fake provider per provider name, its server and a client; restart() builds it again from
    the same config, as the core does after an update."""

    def __init__(self, cfg, workdir):
        self.cfg, self.workdir = cfg, workdir
        self.served: list[str] = []
        self.start()

    def _provider(self, pc):
        prov = FakeProvider(pc.name, [])

        def answer(model, messages, tools, **kw):
            if f"{pc.name}:{model}" != "a:fast":  # the quick jobs (titles) aren't the chat's answers
                self.served.append(f"{pc.name}:{model}")
            return "tamam"

        prov.script = answer
        return prov

    def start(self):
        self.state = AppState(self.cfg, self.workdir, start_mode(self.cfg), provider_factory=self._provider)
        self.srv = AppServer(self.state).start()
        self.client = httpx.Client(base_url=self.srv.url.split("/?")[0], headers={"X-Alice-Token": self.state.token},
                                   timeout=10)

    def stop(self):
        self.srv.stop()

    def restart(self):
        self.stop()
        self.start()

    def say(self, text="selam", sid=""):
        assert self.client.post("/api/send", json={"text": text, "sid": sid}).json()["ok"]
        st = self.state

        def idle():
            chat = st.find_chat(sid) if sid else st.chat
            return chat is None or not chat.busy

        assert _wait(idle)
        assert _wait(lambda: (sess.sessions_dir() / f"{sid or st.sid}.json").exists())


@pytest.fixture
def cfg():
    return make_config({"brain": ["a:m"], "fast": ["a:fast"], "vision": ["b:eye"]})


@pytest.fixture
def app(cfg, workdir):
    a = App(cfg, workdir)
    yield a
    a.stop()


def test_two_chats_keep_two_models_and_a_restart_keeps_both(app):
    c = app.client
    app.say()
    one = app.state.sid
    c.post("/api/model", json={"role": "brain", "ref": "a:one"})
    c.post("/api/new", json={})
    app.say()
    two = app.state.sid
    c.post("/api/model", json={"role": "brain", "ref": "b:two"})
    assert c.post("/api/resume", json={"id": one}).json()["model"] == "a:one"
    assert c.post("/api/resume", json={"id": two}).json()["model"] == "b:two"
    app.restart()
    c = app.client
    assert c.get("/api/state", params={"sid": one}).json()["model"] == "a:one"
    assert c.post("/api/resume", json={"id": two}).json()["model"] == "b:two"
    app.served.clear()
    app.say("tekrar", sid=one)  # from the phone: it answers with its own model, not the computer's chat's
    assert app.served and set(app.served) == {"a:one"}


def test_a_new_chat_gets_the_default_and_the_default_changes_no_open_chat(app):
    c = app.client
    app.say()
    mine = app.state.sid
    c.post("/api/model", json={"role": "brain", "ref": "a:mine"})
    assert c.post("/api/model", json={"role": "brain", "ref": "b:def", "default": True}).json()["ok"]
    assert app.state.chat.router.role_overrides["brain"] == ["a:mine"]
    assert app.state.status()["default_model"] == "b:def"
    assert c.post("/api/new", json={}).json()["model"] == "b:def"
    assert c.post("/api/new", json={"detached": True}).json()["model"] == "b:def"  # the phone's new chat
    assert c.get("/api/state", params={"sid": mine}).json()["model"] == "a:mine"
    # Settings shows the default; the chat's pill its own
    data = c.get("/api/models/all", params={"sid": mine}).json()
    assert data["pins"]["brain"] == "b:def" and data["pinned"] == "a:mine"
    app.restart()
    assert app.client.post("/api/new", json={}).json()["model"] == "b:def"
    c = app.client
    assert c.post("/api/model", json={"role": "brain", "ref": "reset", "default": True}).json()["ok"]
    assert app.state.cfg.agent["default_model"] == "auto" and "brain" not in app.state.router.role_overrides


def test_picking_a_model_in_a_chat_leaves_the_default_alone(app):
    c = app.client
    c.post("/api/model", json={"role": "brain", "ref": "a:other"})
    assert "brain" not in app.state.router.role_overrides
    assert not app.state.cfg.agent.get("default_model") and not app.state.cfg.agent.get("pinned_brain")
    assert c.post("/api/new", json={}).json()["model"] == "a:m"


def test_the_phone_shows_the_same_model_as_the_computer(app):
    c = app.client
    app.say()
    sid = app.state.sid
    c.post("/api/model", json={"role": "brain", "ref": "b:two"})
    c.post("/api/new", json={})  # the computer goes on in another chat
    phone = c.get("/api/state", params={"sid": sid}).json()
    assert (phone["model"], phone["session"]) == ("b:two", sid)
    assert c.get("/api/state").json()["model"] == "a:m"
    # a model picked on the phone shows on the computer when it opens that chat
    c.post("/api/model", json={"role": "brain", "ref": "a:phone", "sid": sid})
    assert c.post("/api/resume", json={"id": sid}).json()["model"] == "a:phone"


def test_the_vision_check_uses_the_chats_model_not_a_leftover_pin(cfg, workdir):
    """#1211: pinned_brain pointed at a blind local model while the chat ran on a model that sees."""
    cfg.data["agent"]["pinned_brain"] = "a:blind"
    app = App(cfg, workdir)
    try:
        st = app.state
        assert st.router.role_overrides["brain"] == ["a:blind"]  # migrated: the old pin is the default
        st.chat.router.role_overrides["brain"] = ["b:eye"]
        assert st.agent._brain_sees_images()
        other = st.chat_for(sess.new_session_id())
        assert other is not None and not other.agent._brain_sees_images()  # a new chat: the blind default
        other.router.role_overrides["brain"] = ["b:eye"]
        assert other.agent._brain_sees_images()
    finally:
        app.stop()


def test_the_context_limit_reads_the_chats_model(cfg, workdir):
    cfg.data["providers"]["b"]["max_input_tokens"] = 400000
    app = App(cfg, workdir)
    try:
        st = app.state
        small = st.status()["ctx_window"]
        st.chat.router.role_overrides["brain"] = ["b:big"]
        st.chat.router.last_ref["brain"] = "a:m"  # the model that answered before the pick
        assert st.chat.router.model_for("brain") == "b:big"
        assert st.status()["ctx_window"] == st.router.context_limit("b:big") > small
        other = st.chat_for(sess.new_session_id())  # another chat on the default keeps the default's window
        assert other is not None and st.status(other.sid)["ctx_window"] == small
    finally:
        app.stop()


def test_migration_reads_pinned_brain_without_rewriting_it():
    agent = {"pinned_brain": "llamacpp:ALICE Theorem"}
    assert default_model(agent) == "llamacpp:ALICE Theorem"
    agent["default_model"] = "cliproxy:claude-opus-5-5"
    assert default_model(agent) == "cliproxy:claude-opus-5-5"
    agent["default_model"] = "auto"  # automatic, even with the older pin still in the file
    assert default_model(agent) == ""
    assert agent["pinned_brain"] == "llamacpp:ALICE Theorem"
    assert default_model({}) == "" and default_model({"default_model": "nonsense"}) == ""


def test_a_chat_without_a_saved_model_uses_the_default(cfg, workdir):
    sess.save("20261201-101010", [{}, {"role": "user", "content": "eski"}], workdir, {"started": 1.0})
    cfg.data["agent"]["default_model"] = "b:def"
    app = App(cfg, workdir)
    try:
        assert app.client.get("/api/state", params={"sid": "20261201-101010"}).json()["model"] == "b:def"
    finally:
        app.stop()


def test_an_unavailable_chat_model_hands_the_turn_to_the_default_and_stays_chosen(cfg, workdir):
    cfg.data["agent"]["default_model"] = "a:def"
    app = App(cfg, workdir)
    st = app.state
    q = st.bus.subscribe()
    try:
        app.say()
        sid = st.sid
        app.client.post("/api/model", json={"role": "brain", "ref": "gone:x"})  # its provider was removed
        app.served.clear()
        app.say("devam")
        assert app.served and set(app.served) == {"a:def"}
        assert st.chat.router.role_overrides["brain"] == ["gone:x"]  # the chat keeps its choice
        assert sess.load_extra(sid)["settings"]["model"] == ["gone:x"]
        assert st.chat.router.turn_brain is None and st.status()["model"] == "gone:x"
        notes = []
        while True:
            try:
                ev = q.get_nowait()
            except queue.Empty:
                break
            if ev.get("type") == "info" and "gone:x" in ev.get("text", ""):
                notes.append(ev)
        assert len(notes) == 1 and notes[0]["level"] == "warn" and "a:def" in notes[0]["text"]
    finally:
        st.bus.unsubscribe(q)
        app.stop()


def test_a_model_whose_key_is_gone_or_whose_server_is_down_is_unavailable(cfg, monkeypatch):
    from alice.providers.router import Router

    cfg.data["providers"]["k"] = {"base_url": "http://k", "api_key_env": "ALICE_TEST_KEY_0000", "max_input_tokens": 1000}
    monkeypatch.delenv("ALICE_TEST_KEY_0000", raising=False)
    base = Router(cfg, provider_factory=lambda pc: FakeProvider(pc.name, []))
    view = ChatRouter(base)
    assert view.unavailable("k:x")  # no key
    assert view.unavailable("a:m") == ""
    view.cooldown_until["a:m"], view.cooldown_kind["a:m"] = time.monotonic() + 600, "unreachable"
    assert view.unavailable("a:m")  # its server is down
    view.cooldown_kind["a:m"] = "rate_limit"
    assert view.unavailable("a:m") == ""  # a short rate limit: a model picked by hand is still tried
    # no default to hand the turn to: the chat's model is tried and the error says why
    view.role_overrides["brain"] = ["k:x"]
    assert view.begin_turn() and view.chain("brain") == base._role_chain("brain")
    view.end_turn()
    assert view.chain("brain") == ["k:x"]


def _saved_settings(sid):
    """The settings in a task's saved file, read once they are there (#1433). Waiting only for the file was not
    enough: the task's turn saves it again at every step, and on Windows a read that lands while a save replaces the
    file fails, so load_extra gives {} for that moment. The value returned is the read that had them."""
    reads: list[dict] = []
    got = _wait(lambda: "settings" in (reads.append(sess.load_extra(sid)) or reads[-1]))
    assert got
    return reads[-1]["settings"]


def test_a_task_gets_its_chats_model(app):
    from alice import subagents

    st = app.state
    st.chat.router.role_overrides["brain"] = ["b:chat"]
    sid, err = st.chat.ctx.state["sessions"].start("iş", "İş", False, subagents.Options())
    assert not err
    assert _saved_settings(sid)["model"] == ["b:chat"]
    # a model given for the task wins
    sid2, err = st.chat.ctx.state["sessions"].start("iş", "İş 2", False, subagents.Options(model="a:given"))
    assert not err
    assert _saved_settings(sid2)["model"] == ["a:given"]
