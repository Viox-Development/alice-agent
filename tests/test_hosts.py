"""Chats, standing tasks, rules and scheduled jobs record the host that runs them and the account they belong to
(#1050). Local mode is one PC and the account "local", as before."""

from __future__ import annotations

import json
import os
import re
import threading

import pytest

from alice import hosts, session
from alice.config import alice_home
from alice.core.rules import Rule, RuleSet
from alice.core.schedule import ScheduledTask, TaskStore
from alice.core.tasks import Task
from alice.core.tasks import TaskBook as StandingTasks


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("ALICE_HOST", raising=False)
    monkeypatch.delenv("ALICE_ACCOUNT", raising=False)


def test_a_pc_gets_a_stable_id_kept_in_alice_home():
    first = hosts.this_host()
    assert re.fullmatch(r"pc:[0-9a-f]{12}", first)
    assert json.loads((alice_home() / "host.json").read_text(encoding="utf-8"))["id"] == first
    assert hosts.this_host() == first
    assert hosts.is_pc(first) and not hosts.is_cloud(first)


def test_each_alice_home_is_its_own_host(tmp_path, monkeypatch):
    first = hosts.this_host()
    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "other"))
    assert hosts.this_host() != first


def test_a_broken_host_file_gets_a_new_id():
    alice_home().mkdir(parents=True, exist_ok=True)
    (alice_home() / "host.json").write_text("{not json", encoding="utf-8")
    assert re.fullmatch(r"pc:[0-9a-f]{12}", hosts.this_host())


def test_two_processes_starting_at_once_agree_on_the_id():
    seen: list[str] = []
    workers = [threading.Thread(target=lambda: seen.append(hosts.this_host())) for _ in range(8)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    assert len(set(seen)) == 1


def test_the_server_says_it_is_the_cloud(monkeypatch):
    monkeypatch.setenv("ALICE_HOST", "cloud")
    assert hosts.this_host() == hosts.CLOUD
    assert hosts.is_cloud(hosts.CLOUD) and not hosts.is_pc(hosts.CLOUD)
    assert not (alice_home() / "host.json").exists()


def test_a_wrong_host_setting_is_reported(monkeypatch):
    monkeypatch.setenv("ALICE_HOST", "server")
    with pytest.raises(ValueError, match="ALICE_HOST"):
        hosts.this_host()


def test_the_account_is_local_unless_set(monkeypatch):
    assert hosts.account_id() == hosts.LOCAL_ACCOUNT == "local"
    monkeypatch.setenv("ALICE_ACCOUNT", "hayat")
    assert hosts.account_id() == "hayat"
    monkeypatch.setenv("ALICE_ACCOUNT", "../etc")
    with pytest.raises(ValueError, match="ALICE_ACCOUNT"):
        hosts.account_id()


@pytest.mark.parametrize("value", ["cloud", "pc:0123456789ab", ""])
def test_check_host_takes_hosts_and_empty(value):
    assert hosts.check_host(value) == value


@pytest.mark.parametrize("value", ["server", "pc:", "pc:../x", "PC:0123456789ab", 5])
def test_check_host_refuses_anything_else(value):
    with pytest.raises(ValueError):
        hosts.check_host(value)


def test_a_saved_chat_records_its_host_and_account(tmp_path):
    path = session.save("20261215-100000", [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}],
                        tmp_path)
    body = json.loads(path.read_text(encoding="utf-8"))
    assert body["host"] == hosts.this_host()
    assert body["account"] == "local"
    assert session.load_place("20261215-100000") == (hosts.this_host(), "local")


def test_a_chat_saved_for_another_account(tmp_path):
    session.save("20261215-100001", [{"role": "system", "content": "s"}], tmp_path, account="hayat")
    assert session.load_place("20261215-100001") == (hosts.this_host(), "hayat")


def test_a_chat_from_before_hosts_belongs_to_this_pc(tmp_path):
    path = session.sessions_dir() / "20261215-100002.json"
    path.write_text(json.dumps({"cwd": str(tmp_path), "messages": []}), encoding="utf-8")
    assert session.load_place("20261215-100002") == (hosts.this_host(), "local")
    assert session.load("20261215-100002") is not None


def test_a_saved_rule_records_where_it_runs(tmp_path):
    rules = RuleSet(tmp_path / "rules.json")
    rule = rules.add(Rule("pc.cpu.temp", ">", 90, "hot"))
    assert (rule.host, rule.account) == (hosts.this_host(), "local")
    again = RuleSet(tmp_path / "rules.json").get(rule.id)
    assert again is not None and again.host == hosts.this_host()


def test_default_rules_belong_to_the_host_that_holds_them(tmp_path):
    # Built at import time: reading host.json then would touch the real home. Empty means "this host".
    rules = RuleSet(tmp_path / "rules.json")
    assert rules.rules and all(r.host == "" for r in rules.rules)


def test_a_rule_with_a_wrong_host_is_refused():
    with pytest.raises(ValueError):
        Rule("pc.cpu.temp", ">", 90, "hot", host="server")


def test_a_scheduled_job_records_where_it_runs(tmp_path):
    store = TaskStore(tmp_path / "tasks.json")
    job = store.add(ScheduledTask(cron="0 9 * * *", prompt="morning"))
    assert (job.host, job.account) == (hosts.this_host(), "local")
    assert TaskStore(tmp_path / "tasks.json").get(job.id).host == hosts.this_host()


def test_a_job_from_before_hosts_still_loads(tmp_path):
    (tmp_path / "tasks.json").write_text(json.dumps([{"cron": "0 9 * * *", "prompt": "x", "id": "old1"}]),
                                         encoding="utf-8")
    job = TaskStore(tmp_path / "tasks.json").get("old1")
    assert job is not None and job.host == ""


def test_a_standing_task_records_where_it_runs(tmp_path):
    store = StandingTasks(tmp_path / "standing.db")
    task = store.save(Task(name="repo", responsibility="watch the repo"))
    assert (task.host, task.account) == (hosts.this_host(), "local")
    assert store.get(task.id).host == hosts.this_host()


def test_a_standing_task_keeps_a_host_it_already_has(tmp_path):
    store = StandingTasks(tmp_path / "standing.db")
    task = store.save(Task(name="repo", responsibility="watch the repo", host="cloud", account="hayat"))
    assert (store.get(task.id).host, store.get(task.id).account) == ("cloud", "hayat")


def test_nothing_reads_the_host_at_import():
    # The id is made on first use, inside ALICE_HOME, never while modules load.
    assert not os.path.exists(alice_home() / "host.json")


def test_the_local_account_lives_in_alice_home_itself(tmp_path):
    assert hosts.account_home("local") == alice_home()
    assert hosts.account_home("local", tmp_path) == tmp_path


def test_other_accounts_get_their_own_folder(tmp_path):
    assert hosts.account_home("hayat", tmp_path) == tmp_path / "accounts" / "hayat"
    assert hosts.account_home("hayat") == alice_home() / "accounts" / "hayat"


@pytest.mark.parametrize("bad", ["", "..", "../x", "a/b", "Hayat", "a" * 65, "-x"])
def test_an_account_folder_never_leaves_the_accounts_folder(tmp_path, bad):
    with pytest.raises(ValueError):
        hosts.account_home(bad, tmp_path)


def test_accounts_lists_account_folders(tmp_path):
    assert hosts.accounts(tmp_path) == []
    for name in ("zeynep", "hayat", "Not An Id", "local"):
        (tmp_path / "accounts" / name).mkdir(parents=True)
    (tmp_path / "accounts" / "file").write_text("x", encoding="utf-8")
    assert hosts.accounts(tmp_path) == ["hayat", "zeynep"]


def test_an_account_process_runs_as_that_account_in_the_cloud(tmp_path, monkeypatch):
    env = hosts.account_env("hayat", tmp_path, base={"PATH": "/bin", "ALICE_HOST": "x"})
    assert env == {"PATH": "/bin", "ALICE_HOME": str(tmp_path / "accounts" / "hayat"), "ALICE_ACCOUNT": "hayat",
                   "ALICE_HOST": "cloud"}
    for key in ("ALICE_HOME", "ALICE_ACCOUNT", "ALICE_HOST"):
        monkeypatch.setenv(key, env[key])
    assert (hosts.this_host(), hosts.account_id(), alice_home()) == ("cloud", "hayat", tmp_path / "accounts" / "hayat")
