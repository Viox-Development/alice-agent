"""On the server (host "cloud", #1050) the core runs only what doesn't need a PC."""

from __future__ import annotations

import pytest

from alice.config import Config, default_config_dict
from alice.core.rules import RuleSet
from alice.core.schedule import TaskStore
from alice.core.service import Core
from alice.core.store import Store


def make(tmp_path, host):
    cfg = Config(default_config_dict())
    cfg.data["core"]["quiet_hours"] = ""
    cfg.data.setdefault("watch", {})["export_path"] = str(tmp_path / "export.xml")
    return Core(cfg, store=Store(tmp_path / "s.db"), rules=RuleSet(tmp_path / "rules.json"),
                tasks=TaskStore(tmp_path / "tasks.json"), host=host)


def names(core):
    return [getattr(m, "name", type(m).__name__) for m in core.monitors]


def test_on_the_pc_the_core_watches_the_pc(tmp_path):
    core = make(tmp_path, "pc:0123456789ab")
    assert core.cloud is False
    assert core.pc in core.monitors and "feeds" in names(core)
    core.store.close()


def test_in_the_cloud_only_feeds_are_watched(tmp_path):
    core = make(tmp_path, "cloud")
    assert core.cloud is True
    assert names(core) == ["feeds"]
    core.store.close()


def test_the_host_comes_from_this_machine_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOST", "cloud")
    core = make(tmp_path, None)
    assert core.cloud is True
    core.store.close()


def test_a_cloud_tick_leaves_pc_parts_out(tmp_path, monkeypatch):
    core = make(tmp_path, "cloud")
    called = []
    for attr, method in (("game_health", "check"), ("greeter", "tick"), ("kairos", "tick")):
        monkeypatch.setattr(getattr(core, attr), method, lambda *a, _n=attr, **k: called.append(_n))
    monkeypatch.setattr(core, "_maybe_update", lambda now: called.append("update"))
    monkeypatch.setattr(core.quiet_game, "mode", lambda mode: called.append("quiet_game"))
    ran = []
    monkeypatch.setattr(core, "_run_due", lambda now: ran.append("scheduled"))
    monkeypatch.setattr(core.standing, "tick", lambda now: ran.append("standing"))
    monkeypatch.setattr(core, "_maybe_prwatch", lambda now: ran.append("prwatch"))
    core.tick(1000)
    core.tick(1015)
    assert called == []
    assert ran == ["scheduled", "standing", "prwatch"] * 2
    assert core.modes.current == "normal"
    core.store.close()


def test_a_pc_tick_still_runs_them(tmp_path, monkeypatch):
    core = make(tmp_path, "pc:0123456789ab")
    called = []
    for attr, method in (("game_health", "check"), ("greeter", "tick"), ("kairos", "tick")):
        monkeypatch.setattr(getattr(core, attr), method, lambda *a, _n=attr, **k: called.append(_n))
    monkeypatch.setattr(core, "_maybe_update", lambda now: called.append("update"))
    core.monitors = []
    core.tick(1000)
    assert called == ["game_health", "update", "greeter", "kairos"]
    core.store.close()


@pytest.mark.parametrize("host, want", [
    ("cloud", ["important e-mails", "health report", "memory care"]),
    ("pc:0123456789ab", ["voice mode latency report", "important e-mails", "health report", "weekly summary",
                         "night cycle", "memory care", "worktree cleanup", "anticipation", "morning prep"]),
])
def test_the_memory_job_steps(tmp_path, monkeypatch, host, want):
    core = make(tmp_path, host)
    ran = []
    seen = []

    def step_error(name, e):
        seen.append((name, e))

    for attr, label in (("_latency_report", "voice mode latency report"), ("_important_mail", "important e-mails"),
                        ("_health_report", "health report"), ("_weekly", "weekly summary"),
                        ("_kasa_care", "memory care"),
                        ("_worktree_cleanup", "worktree cleanup"),
                        ("_morning", "morning prep")):
        monkeypatch.setattr(core, attr, lambda *a, _l=label: ran.append(_l))
    monkeypatch.setattr(core, "_night", lambda: ran.append("night cycle"))
    monkeypatch.setattr(core.anticipator, "check", lambda: ran.append("anticipation"))
    monkeypatch.setattr(core, "_step_error", step_error)
    core.memory_job()
    assert seen == []
    assert ran == want
    core.store.close()


def test_prime_on_the_cloud_reads_no_processes(tmp_path, monkeypatch):
    core = make(tmp_path, "cloud")
    read = []
    monkeypatch.setattr(core.pc, "_procs", lambda: read.append(1))
    core.prime()
    assert read == [] and core.modes.current == "normal"
    core.store.close()


def test_prime_on_the_pc_reads_processes(tmp_path, monkeypatch):
    core = make(tmp_path, "pc:0123456789ab")
    read = []
    monkeypatch.setattr(core.pc, "_procs", lambda: read.append(1))
    core.prime()
    assert read == [1]
    core.store.close()
