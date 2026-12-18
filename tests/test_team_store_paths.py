"""Paths of the project store that test_team.py does not reach: the saved-file retry, trimming a conversation, the
project list cache, the test command guess and the templates."""

from __future__ import annotations

import json
import os

import pytest

from alice import team_store
from alice.tools.base import ToolError


@pytest.fixture(autouse=True)
def empty_cache():
    team_store._list_cache.clear()
    yield
    team_store._list_cache.clear()


def write_project(name, data):
    f = team_store.projects_dir() / f"{name}.json"
    f.write_text(json.dumps(data), encoding="utf-8")
    return f


# folders


def test_projects_and_templates_folders_are_made_under_alice_home(tmp_path, monkeypatch):
    import alice.config

    monkeypatch.setattr(alice.config, "alice_home", lambda: tmp_path / "home")
    assert team_store.projects_dir() == tmp_path / "home" / "projects" and (tmp_path / "home" / "projects").is_dir()
    assert team_store.templates_dir() == tmp_path / "home" / "project_templates"
    assert (tmp_path / "home" / "project_templates").is_dir()


# _read_saved


class Flaky:
    def __init__(self, fails, text="ok"):
        self.fails = fails
        self.text = text
        self.reads = 0

    def read_text(self, encoding):
        self.reads += 1
        if self.reads <= self.fails:
            raise PermissionError("being replaced")
        return self.text


def test_read_saved_retries_while_the_file_is_being_replaced(monkeypatch):
    sleeps = []
    monkeypatch.setattr(team_store.time, "sleep", sleeps.append)
    f = Flaky(3)
    assert team_store._read_saved(f) == "ok"
    assert f.reads == 4 and sleeps == [0.05] * 3


def test_read_saved_gives_up_after_the_last_try(monkeypatch):
    monkeypatch.setattr(team_store.time, "sleep", lambda s: None)
    f = Flaky(99)
    with pytest.raises(PermissionError):
        team_store._read_saved(f, tries=4)
    assert f.reads == 4


def test_read_saved_with_no_tries_reads_nothing():
    f = Flaky(0)
    assert team_store._read_saved(f, tries=0) == "" and f.reads == 0


# _slim


def test_slim_drops_images_and_cuts_long_text():
    msgs = [
        {"role": "user", "content": [{"type": "text", "text": "bak"}, {"type": "image_url", "image_url": {}}]},
        {"role": "tool", "content": "x" * 25},
        {"role": "assistant", "content": "kısa"},
        {"role": "assistant", "content": None, "tool_calls": [1]},
    ]
    out = team_store._slim(msgs, limit=10)
    assert (
        isinstance(out[0]["content"], str)
        and out[0]["content"].startswith("bak\n")
        and "image_url" not in out[0]["content"]
    )
    assert out[1]["content"] == "x" * 10 + "\n... [15 karakter kaydedilmedi]"
    assert out[2] == {"role": "assistant", "content": "kısa"}
    assert out[3] == {"role": "assistant", "content": None, "tool_calls": [1]}
    assert msgs[1]["content"] == "x" * 25  # the original is not changed


def test_slim_keeps_text_at_the_limit():
    assert team_store._slim([{"role": "tool", "content": "y" * 6000}])[0]["content"] == "y" * 6000


# list_projects


def test_list_projects_fills_defaults_and_counts_open_questions():
    write_project(
        "p1",
        {
            "questions": [{"q": "a"}, {"q": "b", "answer": "ok"}, {"q": "c", "answer": ""}],
            "members": [{"name": "kod", "status": "done", "extra": 1}],
            "status": "running",
        },
    )
    (row,) = team_store.list_projects()
    assert row == {
        "id": "p1",
        "title": "",
        "goal": "",
        "created": 0,
        "updated": 0,
        "origin": "alice",
        "cwd": "",
        "status": "stopped",
        "questions": 2,
        "members": [{"name": "kod", "status": "done", "model": "", "picked": "", "replaces": "", "replaced_by": ""}],
    }


def test_list_projects_newest_first_by_updated_then_created():
    write_project("a", {"id": "a", "created": 10})
    write_project("b", {"id": "b", "created": 5, "updated": 50})
    write_project("c", {"id": "c", "created": 30, "status": "done"})
    rows = team_store.list_projects()
    assert [r["id"] for r in rows] == ["b", "c", "a"]
    assert rows[1]["status"] == "done"


def test_list_projects_skips_broken_files_and_other_names():
    write_project("good", {"id": "good"})
    (team_store.projects_dir() / "bad.json").write_text("{not json", encoding="utf-8")
    (team_store.projects_dir() / "notes.txt").write_text("{}", encoding="utf-8")
    assert [r["id"] for r in team_store.list_projects()] == ["good"]


def test_list_projects_skips_a_file_that_cannot_be_read(monkeypatch):
    f = write_project("p", {"id": "p"})

    def denied(path, tries=10):
        raise OSError("locked")

    monkeypatch.setattr(team_store, "_read_saved", denied)
    assert team_store.list_projects() == []
    assert str(f) not in team_store._list_cache


def test_list_projects_skips_a_file_that_vanishes_before_stat(monkeypatch):
    write_project("p", {"id": "p"})
    real_stat = type(team_store.projects_dir()).stat

    def gone(self, *a, **k):
        if self.suffix == ".json":
            raise FileNotFoundError(self)
        return real_stat(self, *a, **k)

    monkeypatch.setattr(type(team_store.projects_dir()), "stat", gone)
    assert team_store.list_projects() == []


def test_list_projects_reuses_the_row_of_an_unchanged_file(monkeypatch):
    f = write_project("p", {"id": "p", "title": "ilk"})
    assert team_store.list_projects()[0]["title"] == "ilk"
    reads = []
    real = team_store._read_saved
    monkeypatch.setattr(team_store, "_read_saved", lambda path, tries=10: reads.append(path) or real(path))
    rows = team_store.list_projects()
    assert rows[0]["title"] == "ilk" and reads == []
    rows[0]["title"] = "changed by the caller"
    assert team_store.list_projects()[0]["title"] == "ilk"  # the cache hands out copies

    st = f.stat()
    f.write_text(json.dumps({"id": "p", "title": "yeni!"}), encoding="utf-8")
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert team_store.list_projects()[0]["title"] == "yeni!" and reads == [f]


# guess_check


def test_guess_check_npm_only_with_a_test_script(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": "jest"}}), encoding="utf-8")
    assert team_store.guess_check(tmp_path) == "npm test"
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"build": "x"}}), encoding="utf-8")
    assert team_store.guess_check(tmp_path) == ""
    (tmp_path / "package.json").write_text(json.dumps({"scripts": None}), encoding="utf-8")
    assert team_store.guess_check(tmp_path) == ""


@pytest.mark.parametrize(
    "make",
    [
        lambda d: (d / "pytest.ini").write_text("", encoding="utf-8"),
        lambda d: (d / "tox.ini").write_text("", encoding="utf-8"),
        lambda d: (d / "tests").mkdir(),
        lambda d: (d / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8"),
    ],
)
def test_guess_check_python_projects(make, tmp_path):
    make(tmp_path)
    assert team_store.guess_check(tmp_path) == "python -m pytest -q"


def test_guess_check_pyproject_without_pytest_falls_through(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (tmp_path / "go.mod").write_text("module x\n", encoding="utf-8")
    assert team_store.guess_check(tmp_path) == "go test ./..."


def test_guess_check_npm_without_tests_falls_through_to_python(tmp_path):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    assert team_store.guess_check(tmp_path) == "python -m pytest -q"


def test_guess_check_cargo_before_go(tmp_path):
    (tmp_path / "Cargo.toml").write_text("", encoding="utf-8")
    (tmp_path / "go.mod").write_text("", encoding="utf-8")
    assert team_store.guess_check(tmp_path) == "cargo test"


def test_guess_check_empty_folder(tmp_path):
    assert team_store.guess_check(tmp_path) == ""


@pytest.mark.parametrize(
    "name, raw",
    [("package.json", b"{broken"), ("pyproject.toml", b"\xff\xfe pytest \x80")],
)
def test_guess_check_unreadable_files_give_no_guess(name, raw, tmp_path):
    (tmp_path / name).write_bytes(raw)
    assert team_store.guess_check(tmp_path) == ""


# templates


@pytest.mark.parametrize(
    "name, slug",
    [
        ("Web Sitesi", "web-sitesi"),
        ("  Çağrı Şöyle Güzel Öğün  ", "cagri-soyle-guzel-ogun"),
        ("a/b\\c..d", "a-b-c-d"),
        ("my_tpl-1", "my_tpl-1"),
        ("x" * 60, "x" * 40),
        ("--düz--", "duz"),
    ],
)
def test_template_file_names(name, slug):
    assert team_store._tpl_file(name) == team_store.templates_dir() / f"{slug}.json"


@pytest.mark.parametrize("name", ["", "   ", "!!!", "---", "日本"])
def test_template_name_with_no_usable_letters(name):
    with pytest.raises(ToolError, match="the template name is empty"):
        team_store._tpl_file(name)


def test_list_templates_sorted_and_skips_broken_files():
    d = team_store.templates_dir()
    (d / "b.json").write_text(json.dumps({"name": "B"}), encoding="utf-8")
    (d / "a.json").write_text(json.dumps({"name": "A"}), encoding="utf-8")
    (d / "c.json").write_text("{nope", encoding="utf-8")
    (d / "d.txt").write_text("{}", encoding="utf-8")
    assert team_store.list_templates() == [{"name": "A"}, {"name": "B"}]


def test_delete_template_removes_the_file_and_ignores_a_missing_one():
    f = team_store._tpl_file("Sil Beni")
    f.write_text("{}", encoding="utf-8")
    team_store.delete_template("Sil Beni")
    assert not f.exists()
    team_store.delete_template("Sil Beni")  # no error the second time
    with pytest.raises(ToolError):
        team_store.delete_template("")
