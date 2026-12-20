"""#1400: one task completion reaches the parent once. The same "[Session finished]" report was stored three times in the
parent chat: a later turn of the task that wrote no answer of its own (a system note, a background command's report,
the task reopened from disk) took the last answer in its history and reported it again. Only the answer of the turns
that just ended is reported, and the same answer is never delivered twice, even when the report is retried. A genuinely
new answer, even with the same words, is reported again."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from tests.conftest import make_config


def _wait(cond, secs=10.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def _ours(agent, workdir) -> bool:
    """run_turn is patched on the class, so a chat that an earlier test on this worker left running runs the fake too
    (#1456): it took this test's first answer, and the task then reported "(no answer)". Only this test's chats, the
    ones working in its folder, are answered."""
    return Path(agent.ctx.cwd).resolve() == workdir.resolve()


def _app(monkeypatch, workdir, reports, answers):
    """A task whose turns answer with the next item of `answers` ("" = the turn writes no answer)."""
    from alice.agent import Agent
    from alice.app.server import AppState

    def fake_turn(self, prompt, images=None, max_steps=None):
        if not _ours(self, workdir):
            return ""
        if prompt.startswith("[Session finished]"):
            reports.append(prompt)
            return "ok"
        self.messages.append({"role": "user", "content": prompt})
        said = answers.pop(0) if answers else ""
        if said:
            self.messages.append({"role": "assistant", "content": said})
        return said

    monkeypatch.setattr(Agent, "run_turn", fake_turn)
    return AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), workdir, "auto", provider_factory=lambda pc: None)


def _settle(state, sid):
    return _wait(lambda: (c := state.find_chat(sid)) is None or not c.busy)


def test_a_later_turn_with_no_answer_does_not_report_the_old_one_again(monkeypatch, workdir):
    reports: list[str] = []
    state = _app(monkeypatch, workdir, reports, ["PR'lar açıldı: #1353, #1378, #1362", "", ""])
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("P0 PR'larını aç", "Computer Use P0", fork=False)
        assert _wait(lambda: len(reports) == 1) and _settle(state, sid)
        assert "PR'lar açıldı" in reports[0]
        # ALICE's own background work wakes the task twice (a command's report, a watch event): no new answer
        assert state.send("[Command pid=12 finished: exit code 0, 4 s]\nmake", sid=sid, background=True)[0]
        assert _settle(state, sid)
        assert state.send("[Watch #2] file app.log: /ERR/ seen.", sid=sid, background=True)[0]
        assert _settle(state, sid)
        time.sleep(0.5)
        assert len(reports) == 1
    finally:
        state.shutdown()


def test_a_new_answer_is_reported_even_with_the_same_words(monkeypatch, workdir):
    reports: list[str] = []
    state = _app(monkeypatch, workdir, reports, ["ara rapor: 2/3 bitti", "Bitti.", "Bitti."])
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("iş", "İş", fork=False)
        assert _wait(lambda: len(reports) == 1) and _settle(state, sid)
        assert api.message(sid, "devam") == ""
        assert _wait(lambda: len(reports) == 2) and _settle(state, sid)
        assert api.message(sid, "bir daha kontrol et") == ""
        assert _wait(lambda: len(reports) == 3)
        assert "ara rapor" in reports[0] and reports[1].endswith("Bitti.") and reports[2] == reports[1]
    finally:
        state.shutdown()


def test_a_reopened_task_woken_by_a_note_does_not_repeat_its_report(monkeypatch, workdir):
    reports: list[str] = []
    state = _app(monkeypatch, workdir, reports, ["sonuç hazır", ""])
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("iş", "İş", fork=False)
        assert _wait(lambda: len(reports) == 1)
        assert _wait(lambda: state.find_chat(sid) is None)  # closed; the next note reopens it from disk
        assert state.send("[PR watch] There is work for o/r PR #3", sid=sid, background=True)[0]
        assert _wait(lambda: state.find_chat(sid) is None)
        time.sleep(0.5)
        assert len(reports) == 1
    finally:
        state.shutdown()


def test_a_retried_or_racing_report_is_delivered_once(monkeypatch, workdir):
    reports: list[str] = []
    state = _app(monkeypatch, workdir, reports, ["tek sonuç"])
    delivered: list[tuple[str, str]] = []
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("iş", "İş", fork=False)
        assert _wait(lambda: len(reports) == 1) and _settle(state, sid)
        task = state.chat_for(sid)
        assert task is not None
        monkeypatch.setattr(state, "deliver", lambda to, text, tries=30: delivered.append((to, text)) or "")
        # the end-of-turn callback runs again for the same completion, twice at once
        task.report_from = 0
        threads = [threading.Thread(target=state._report_to_parent, args=(task,)) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        time.sleep(0.3)
        assert delivered == []  # the parent already has this answer
    finally:
        state.shutdown()


def test_a_busy_parent_gets_the_report_once(monkeypatch, workdir):
    from alice.agent import Agent
    from alice.app.server import AppState

    started, go = threading.Event(), threading.Event()
    reports: list[str] = []

    def fake_turn(self, prompt, images=None, max_steps=None):
        if not _ours(self, workdir):
            return ""
        if prompt.startswith("[Session finished]"):
            reports.append(prompt)
            return "ok"
        self.messages.append({"role": "user", "content": prompt})
        if prompt == "uzun iş":
            started.set()
            go.wait(10)
            return "ok"
        if prompt.startswith("[Watch"):
            return ""  # the task's own follow-up: nothing new for the parent
        self.messages.append({"role": "assistant", "content": "görev bitti"})
        return "görev bitti"

    monkeypatch.setattr(Agent, "run_turn", fake_turn)
    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), workdir, "auto", provider_factory=lambda pc: None)
    try:
        assert state.send("uzun iş") == (True, None)
        assert started.wait(10)
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("iş", "İş", fork=False)
        assert _settle(state, sid)
        assert state.send("[Watch #1] file a.log: /ERR/ seen.", sid=sid, background=True)[0]
        assert _settle(state, sid)
        go.set()
        assert _wait(lambda: len(reports) == 1)
        assert _wait(lambda: not state.chat.busy)
        time.sleep(0.5)
        assert len(reports) == 1
    finally:
        go.set()
        state.shutdown()
