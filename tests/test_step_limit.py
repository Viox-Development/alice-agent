"""The step limit is read again at every turn, and background tasks get their own (#966)."""

from __future__ import annotations

import time

from alice import config as config_mod
from alice.agent import Agent
from alice.permissions import Permissions
from alice.tools.base import ToolContext
from tests.conftest import make_config


def _agent(workdir, cfg=None):
    cfg = cfg or make_config({"brain": ["a:m"]}, max_steps=80)
    return Agent(cfg, None, [], ToolContext(cwd=workdir, config=cfg), Permissions("auto"))


def test_a_changed_setting_applies_at_the_next_turn(workdir):
    a = _agent(workdir)
    assert a.step_limit() == 80
    a.config.agent["max_steps"] = 300  # e.g. the Settings page
    assert a.step_limit() == 300 and a.max_steps == 300


def test_a_limit_set_by_code_is_kept_until_the_setting_changes(workdir):
    a = _agent(workdir)
    a.max_steps = 5
    assert a.step_limit() == 5
    a.config.agent["max_steps"] = 120
    assert a.step_limit() == 120


def test_background_tasks_get_the_session_limit(workdir):
    a = _agent(workdir)
    a.ctx.state["report_to"] = "parent"
    assert a.step_limit() == 400
    a.config.agent["session_max_steps"] = 1500
    assert a.step_limit() == 1500
    a.config.agent["session_max_steps"] = 10  # lower than the chat limit: the higher one
    assert a.step_limit() == 80


def test_an_edit_of_config_toml_is_picked_up_without_a_restart(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text("[agent]\nmax_steps = 80\n", encoding="utf-8")
    cfg = config_mod.load_config(path, cwd=tmp_path)
    assert config_mod.agent_setting(cfg, "max_steps") == 80
    cfg.agent["max_steps"] = 77  # a value set in memory is not overwritten while the file is unchanged
    assert config_mod.agent_setting(cfg, "max_steps") == 77
    time.sleep(0.05)
    path.write_text("[agent]\nmax_steps = 400\n", encoding="utf-8")
    import os

    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 5))
    assert config_mod.agent_setting(cfg, "max_steps") == 400
    path.write_text("[agent\nbroken", encoding="utf-8")
    os.utime(path, (st.st_atime, st.st_mtime + 10))
    assert config_mod.agent_setting(cfg, "max_steps") == 400  # a broken file: the value it had


def test_tasks_marked_done_while_running_stay_running(tmp_path):
    from alice import work

    meta = {"t1": {"title": "x", "task": {"parent": "p", "started": 1, "archived": 2}},
            "t2": {"title": "y", "task": {"parent": "p", "started": 1, "archived": 2, "outcome": "step_limit"}}}
    rows = work.list_tasks(meta, {"t1"}, tmp_path)
    assert [(r["id"], r["state"]) for r in rows] == [("t1", "running")]
    rows = work.list_tasks(meta, set(), tmp_path, include_archived=True)
    assert {r["id"]: (r["state"], r["outcome"]) for r in rows} == {"t1": ("done", ""), "t2": ("done", "step_limit")}


def test_every_config_loaded_from_the_file_sees_an_edit(tmp_path):
    import os

    path = tmp_path / "config.toml"
    path.write_text("[agent]\nmax_steps = 80\n", encoding="utf-8")
    one = config_mod.load_config(path, cwd=tmp_path)
    two = config_mod.load_config(path, cwd=tmp_path)
    path.write_text("[agent]\nmax_steps = 250\n", encoding="utf-8")
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 5))
    assert config_mod.agent_setting(one, "max_steps") == 250
    assert config_mod.agent_setting(two, "max_steps") == 250
