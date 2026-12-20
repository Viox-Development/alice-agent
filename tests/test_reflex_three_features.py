"""Regression coverage for verification, Six Clocks, and the kill switch together."""

from alice.reflex.agent import ScreenAgent
from alice.safety.killswitch import global_kill_switch
from alice.telemetry.clocks import load_traces
from tests.test_post_action_verify import Brain, SilentApp


def _run(app, steps, trace_dir):
    agent = ScreenAgent(app, Brain(steps), settle=0)
    agent.trace_dir = trace_dir
    return agent.run("Tara butonuna bas ve sonucu kontrol et")


def test_unverified_action_has_no_verified_clock(tmp_path):
    global_kill_switch.reset()
    try:
        app = SilentApp()
        result = _run(app, [{"action": "click", "item": "Tara"}, {"done": 0.95}], tmp_path)
        row, = load_traces(tmp_path)
        assert result.status == "unverified"
        assert len(app.acts) == 1
        assert row["status"] == "unverified"
        assert row["t_first_action"] is not None
        assert row["t_verified_done"] is None
    finally:
        global_kill_switch.reset()


def test_kill_switch_after_action_stops_without_verified_clock(tmp_path):
    class AbortAfterClick(SilentApp):
        def act(self, *args, **kwargs):
            super().act(*args, **kwargs)
            global_kill_switch.notify_esc(100.0)
            global_kill_switch.notify_esc(100.1)

    global_kill_switch.reset()
    try:
        app = AbortAfterClick()
        result = _run(app, [{"action": "click", "item": "Tara"}, {"done": 0.95}], tmp_path)
        row, = load_traces(tmp_path)
        assert result.status == "aborted"
        assert len(app.acts) == 1
        assert row["status"] == "stopped"
        assert row["t_first_action"] is not None
        assert row["t_verified_done"] is None
    finally:
        global_kill_switch.reset()
