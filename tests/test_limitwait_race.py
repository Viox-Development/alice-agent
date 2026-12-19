"""A scheduler tick that read a plan before another thread changed it must not act on the old plan (#1295)."""

from __future__ import annotations

import threading

from alice import limitwait


class _Paused:
    """A Resumer whose busy() check (called by due() after it read the plan) waits until the test lets it go."""

    def __init__(self, path):
        self.sends: list[str] = []
        self.done: list[tuple[str, str]] = []
        self.inside = threading.Event()
        self.go = threading.Event()
        self.r = limitwait.Resumer(self._send, busy=self._busy, path=path,
                                   on_done=lambda sid, how: self.done.append((sid, how)))
        self.result: list[str] = []

    def _send(self, sid: str, text: str) -> bool:
        self.sends.append(sid)
        return True

    def _busy(self, sid: str) -> bool:
        self.inside.set()
        assert self.go.wait(5)
        return False

    def tick(self, now: float) -> threading.Thread:
        t = threading.Thread(target=lambda: self.result.extend(self.r.due(now)))
        t.start()
        assert self.inside.wait(5)
        return t


def test_a_cancel_during_a_paused_tick_means_no_send(tmp_path):
    p = _Paused(tmp_path / "resume.json")
    p.r.plan("a", 100)  # due at 160
    t = p.tick(200)
    assert p.r.cancel("a") is True
    p.go.set()
    t.join(5)
    assert p.sends == [] and p.result == []
    assert p.done == [("a", "cancelled")]
    assert p.r.planned("a") == 0


def test_continue_now_during_a_paused_tick_sends_once(tmp_path):
    p = _Paused(tmp_path / "resume.json")
    p.r.plan("a", 100)
    t = p.tick(200)
    assert p.r.now("a") is True
    p.go.set()
    t.join(5)
    assert p.sends == ["a"]
    assert p.done == [("a", "continued")]
    assert p.r.planned("a") == 0


def test_a_replaced_plan_is_not_sent_or_dropped_by_the_old_tick(tmp_path):
    p = _Paused(tmp_path / "resume.json")
    p.r.plan("a", 100)
    t = p.tick(200)
    assert p.r.plan("a", 500) == 500 + limitwait.MARGIN
    p.go.set()
    t.join(5)
    assert p.sends == [] and p.done == []
    assert p.r.planned("a") == 560


def test_a_plan_made_while_its_old_resume_is_being_sent_survives(tmp_path):
    path = tmp_path / "resume.json"
    holder: dict[str, limitwait.Resumer] = {}
    sends: list[str] = []

    def send(sid: str, text: str) -> bool:
        sends.append(sid)
        holder["r"].plan(sid, 500)  # the resumed turn hits the limit again before send() returns
        return True

    r = holder["r"] = limitwait.Resumer(send, path=path)
    r.plan("a", 100)
    assert r.due(200) == ["a"]
    assert sends == ["a"]
    assert r.planned("a") == 560
    assert r.due(300) == []


def test_a_failed_send_restores_only_its_own_plan(tmp_path):
    path = tmp_path / "resume.json"
    holder: dict[str, limitwait.Resumer] = {}

    def send(sid: str, text: str) -> bool:
        holder["r"].cancel(sid)  # cancelled while the send was running, then the send fails
        return False

    r = holder["r"] = limitwait.Resumer(send, path=path)
    r.plan("a", 100)
    assert r.due(200) == []
    assert r.planned("a") == 0  # the cancel holds; the failed send does not bring the plan back


def test_a_failed_send_keeps_the_plan_after_a_restart(tmp_path):
    path = tmp_path / "resume.json"
    r = limitwait.Resumer(lambda sid, text: False, path=path)
    r.plan("a", 100)
    assert r.due(200) == []
    again = limitwait.Resumer(lambda sid, text: True, path=path)
    assert again.planned("a") == 160
    assert again.due(200) == ["a"]


def test_two_ticks_at_once_send_once(tmp_path):
    path = tmp_path / "resume.json"
    gate = threading.Barrier(2)
    sends: list[str] = []
    lock = threading.Lock()

    def busy(sid: str) -> bool:
        gate.wait(5)  # both ticks have read the plan
        return False

    def send(sid: str, text: str) -> bool:
        with lock:
            sends.append(sid)
        return True

    r = limitwait.Resumer(send, busy=busy, path=path)
    r.plan("a", 100)
    threads = [threading.Thread(target=r.due, args=(200,)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert sends == ["a"]
