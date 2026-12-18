"""One damaged project file no longer takes the whole project list down, and a package.json of the wrong shape
gives no test command instead of an error."""

from __future__ import annotations

import json

import pytest

from alice import team_store


@pytest.fixture(autouse=True)
def empty_cache():
    team_store._list_cache.clear()
    yield
    team_store._list_cache.clear()


def write(name, content):
    (team_store.projects_dir() / f"{name}.json").write_text(content, encoding="utf-8")


@pytest.mark.parametrize("content", ["[]", "null", '"text"', "3"])
def test_a_project_file_that_is_not_an_object_is_skipped(content):
    write("ok", json.dumps({"id": "ok"}))
    write("odd", content)
    assert [r["id"] for r in team_store.list_projects()] == ["ok"]


@pytest.mark.parametrize("members", [["x"], [None], [1, {"name": "kod", "status": "done"}], "kod", {"name": "x"}])
def test_members_of_the_wrong_shape_are_left_out(members):
    write("p", json.dumps({"id": "p", "members": members}))
    (row,) = team_store.list_projects()
    kod = {"name": "kod", "status": "done", "model": "", "picked": "", "replaces": "", "replaced_by": ""}
    expected = [kod] if isinstance(members, list) and len(members) == 2 else []
    assert row["members"] == expected


@pytest.mark.parametrize(
    "questions, count",
    [(["soru"], 0), ([None, {"q": "a"}], 1), ("soru", 0), ({"q": "a"}, 0), ([{"q": "a", "answer": "b"}, {}], 1)],
)
def test_questions_of_the_wrong_shape_are_not_counted(questions, count):
    write("p", json.dumps({"id": "p", "questions": questions}))
    assert team_store.list_projects()[0]["questions"] == count


def test_a_time_that_is_not_a_number_sorts_as_oldest():
    write("words", json.dumps({"id": "words", "updated": "dün"}))
    write("list", json.dumps({"id": "list", "created": [1]}))
    write("new", json.dumps({"id": "new", "updated": 50}))
    write("old", json.dumps({"id": "old", "created": 5}))
    ids = [r["id"] for r in team_store.list_projects()]
    assert ids[:2] == ["new", "old"] and set(ids[2:]) == {"words", "list"}


@pytest.mark.parametrize("content", ["[]", "null", '"x"', '{"scripts": ["test"]}', '{"scripts": "jest"}'])
def test_guess_check_with_an_odd_package_json_gives_no_npm_guess(content, tmp_path):
    (tmp_path / "package.json").write_text(content, encoding="utf-8")
    assert team_store.guess_check(tmp_path) == ""


def test_guess_check_odd_package_json_still_finds_python_tests(tmp_path):
    (tmp_path / "package.json").write_text("[]", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    assert team_store.guess_check(tmp_path) == "python -m pytest -q"
