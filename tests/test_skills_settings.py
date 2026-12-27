"""Skills and subagents from Settings → Tools (#1158): turned on and off, read for editing, saved, and the endpoints the
page calls. They used to be read-only; the only way to change one was its file by hand."""

from __future__ import annotations

import json

import httpx
import pytest

from alice import kasa, skills
from alice.app.server import AppServer, AppState
from alice.config import alice_home
from tests.conftest import FakeProvider, make_config


def write_skill(folder, name, desc="does it", body="Step one.", extra=None):
    d = folder / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n{body}\n", encoding="utf-8")
    for fname, text in (extra or {}).items():
        (d / fname).write_text(text, encoding="utf-8")
    return d / "SKILL.md"


@pytest.fixture
def home():
    return alice_home()


@pytest.fixture(autouse=True)
def no_vault(monkeypatch):
    monkeypatch.setattr(kasa, "supported", lambda: False)


# ------------------------------------------------------------------------------------------------- on and off


def test_a_skill_turned_off_is_left_out_but_listed_for_settings(home, workdir):
    write_skill(home / "skills", "build")
    write_skill(home / "skills", "deploy")
    skills.set_off("skills", "Build", True, workdir)
    assert set(skills.load_skills(workdir)) == {"deploy"}
    every = skills.load_skills(workdir, include_off=True)
    assert every["build"].off and not every["deploy"].off
    assert "build" not in skills.skills_prompt(workdir)
    skills.set_off("skills", "build", False, workdir)
    assert set(skills.load_skills(workdir)) == {"build", "deploy"}


def test_a_subagent_turned_off_is_not_offered(home, workdir):
    skills.save_agent("rev", "reviews", "Review it.", cwd=workdir)
    skills.set_off("agents", "rev", True, workdir)
    assert skills.load_agents(workdir) == {} and skills.agents_note(workdir) == ""
    assert skills.load_agents(workdir, include_off=True)["rev"].off
    # saving it again (an edit) keeps the same file and keeps it off
    a = skills.save_agent("rev", "reviews code", "Review it.", cwd=workdir)
    assert a.path == home / "agents" / "rev.md" and skills.load_agents(workdir, include_off=True)["rev"].off


def test_off_list_is_kept_per_kind_in_one_file(home, workdir):
    write_skill(home / "skills", "same")
    skills.save_agent("same", "a helper", "Help.", cwd=workdir)
    skills.set_off("skills", "same", True, workdir)
    assert json.loads((home / "skills-off.json").read_text(encoding="utf-8")) == {"skills": ["same"]}
    assert "same" in skills.load_agents(workdir)  # the subagent with the same name stays on


def test_unknown_names_and_kinds_are_refused(home, workdir):
    with pytest.raises(ValueError, match="no such skill or subagent"):
        skills.set_off("skills", "ghost", True, workdir)
    with pytest.raises(ValueError, match="unknown kind"):
        skills.set_off("tools", "x", True, workdir)
    assert not (home / "skills-off.json").exists()


def test_a_gone_skill_can_still_be_turned_back_on(home, workdir):
    path = write_skill(home / "skills", "old")
    skills.set_off("skills", "old", True, workdir)
    path.unlink()
    skills.set_off("skills", "old", False, workdir)
    assert skills.off_names("skills") == set()


@pytest.mark.parametrize("text", ["not json", '["a list"]', '{"skills": "build"}', '{"skills": ["build", 3]}'])
def test_a_broken_off_file_turns_nothing_off(home, workdir, text):
    write_skill(home / "skills", "build")
    home.mkdir(exist_ok=True)
    (home / "skills-off.json").write_text(text, encoding="utf-8")
    on = skills.load_skills(workdir)
    assert ("build" in on) is (text != '{"skills": ["build", 3]}')  # only a real list of names counts
    skills.set_off("skills", "build", True, workdir)  # and writing over it works
    assert "build" not in skills.load_skills(workdir)


# ------------------------------------------------------------------------------------------------- saving a skill


def test_save_skill_writes_a_new_one(home, workdir):
    s = skills.save_skill("Unity Build", "  build   the player ", "1. Run Unity.\n", cwd=workdir)
    assert s.name == "unity-build" and s.path == home / "skills" / "unity-build" / "SKILL.md"
    text = s.path.read_text(encoding="utf-8")
    assert text == "---\nname: unity-build\ndescription: build the player\n---\n\n1. Run Unity.\n"
    assert skills.load_skills(workdir)["unity-build"].description == "build the player"


def test_save_skill_updates_in_place_and_keeps_its_files(home, workdir):
    write_skill(home / "skills", "build", extra={"run.sh": "echo hi"})
    skills.save_skill("build", "new words", "New steps.", cwd=workdir)
    assert (home / "skills" / "build" / "run.sh").read_text(encoding="utf-8") == "echo hi"
    assert skills.load_skills(workdir)["build"].body() == "New steps."


def test_editing_a_skill_from_elsewhere_writes_a_copy_that_wins(home, workdir):
    claude = write_skill(workdir / ".claude" / "skills", "lint", body="Old.")
    skills.save_skill("lint", "lint it", "New.", where="project", cwd=workdir)
    assert claude.read_text(encoding="utf-8").endswith("Old.\n")  # the .claude file is untouched
    mine = skills.load_skills(workdir)["lint"]
    assert mine.path == workdir / ".alice" / "skills" / "lint" / "SKILL.md" and mine.body() == "New."


@pytest.mark.parametrize("name,desc,body,where,cwd", [
    ("Bad/Name", "d", "b", "user", True), ("ok", " ", "b", "user", True), ("ok", "d", "", "user", True),
    ("ok", "d", "b", "project", False)])
def test_save_skill_refuses_what_it_can_not_write(home, workdir, name, desc, body, where, cwd):
    with pytest.raises(ValueError):
        skills.save_skill(name, desc, body, where, workdir if cwd else None)
    assert not (home / "skills").exists()


# ------------------------------------------------------------------------------------------------- the endpoints


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state, owns_state=False).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    client.close()
    srv.stop()
    state.shutdown()


def test_settings_lists_off_ones_with_where_they_live(app, home, workdir):
    state, client = app
    write_skill(home / "skills", "mine")
    write_skill(workdir / ".claude" / "skills", "shared")
    skills.save_agent("helper", "helps", "Help.", where="project", cwd=workdir)
    skills.set_off("skills", "mine", True, workdir)
    view = client.get("/api/assistant").json()
    got = {s["name"]: (s["off"], s["where"]) for s in view["skills"]}
    assert got == {"mine": (True, "user"), "shared": (False, "other")}
    assert [(a["name"], a["off"], a["where"]) for a in view["agents"]] == [("helper", False, "project")]


def test_read_save_and_switch_endpoints(app, home, workdir):
    state, client = app
    write_skill(home / "skills", "build", extra={"run.sh": "x"})
    r = client.post("/api/skills/read", json={"name": "Build"}).json()
    assert r["ok"] and r["body"] == "Step one." and r["files"] == ["run.sh"] and r["where"] == "user"
    assert client.post("/api/skills/read", json={"name": "nope"}).status_code == 404
    r = client.post("/api/skills/save", json={"name": "build", "description": "builds", "body": "Two."}).json()
    assert r == {"ok": True, "note": "build saved"}
    assert client.post("/api/skills/switch", json={"kind": "skill", "name": "build", "on": False}).json() == {"ok": True}
    assert "build" not in skills.load_skills(workdir)
    r = client.post("/api/skills/switch", json={"kind": "tool", "name": "build", "on": True})
    assert r.status_code == 400 and "unknown kind" in r.json()["error"]
    r = client.post("/api/skills/save", json={"name": "x", "description": "", "body": "b"})
    assert r.status_code == 400 and r.json()["ok"] is False


def test_a_copy_of_a_project_claude_skill_goes_where_it_wins(home, workdir):
    write_skill(workdir / ".claude" / "skills", "lint", body="Old.")
    skills.save_skill("lint", "lint it", "New.", where="user", cwd=workdir)
    assert not (home / "skills" / "lint").exists()
    assert skills.load_skills(workdir)["lint"].body() == "New."


def test_the_vaults_skills_are_gone_while_the_memory_is_off(home, workdir, monkeypatch, tmp_path):
    vault = tmp_path / "vault"
    write_skill(vault, "beyin", body="Vault.")
    monkeypatch.setattr(kasa, "supported", lambda: True)
    monkeypatch.setattr(kasa, "skills_dir", lambda: vault)
    assert "beyin" in skills.load_skills(workdir)
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text("[memory]\nenabled = false\n", encoding="utf-8")
    assert "beyin" not in skills.load_skills(workdir)


def test_a_copy_of_a_vault_skill_stays_in_your_folder(home, workdir, monkeypatch, tmp_path):
    vault = tmp_path / "vault"
    write_skill(vault, "beyin", body="Vault.")
    monkeypatch.setattr(kasa, "supported", lambda: True)
    monkeypatch.setattr(kasa, "skills_dir", lambda: vault)
    skills.save_skill("beyin", "memory", "Mine.", cwd=workdir)
    assert (vault / "beyin" / "SKILL.md").read_text(encoding="utf-8").endswith("Vault.\n")
    got = skills.load_skills(workdir)["beyin"]
    assert got.path == home / "skills" / "beyin" / "SKILL.md" and got.body() == "Mine."
