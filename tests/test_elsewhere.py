"""A relative path that isn't under the working folder: the error names where this chat has worked that has it."""

from __future__ import annotations

import pytest

from alice.tools import elsewhere
from alice.tools.base import ToolContext, ToolError
from alice.tools.files import Grep, ReadFile
from tests.conftest import make_config


@pytest.fixture
def places(tmp_path):
    vault, project = tmp_path / "vault", tmp_path / "project"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "cli.py").write_text("x = 1\n", encoding="utf-8")
    vault.mkdir()
    return ToolContext(cwd=vault, config=make_config({"brain": ["a:m"]})), project


@pytest.mark.parametrize("command", ['cd "{p}"; git status', "Set-Location '{p}\\pkg'; ls", "cd {p} && ls"])
def test_read_and_grep_name_the_folder_a_command_went_to(places, command):
    ctx, project = places
    elsewhere.worked_in(ctx, command.format(p=project.as_posix()).replace("\\", "/"), ctx.cwd)
    for call in (lambda: ReadFile().run(ctx, "pkg/cli.py"), lambda: Grep().run(ctx, "x", path="pkg/cli.py")):
        with pytest.raises(ToolError) as e:
            call()
        assert str(project / "pkg" / "cli.py") in str(e.value)


def test_a_file_read_earlier_points_to_its_project(places):
    ctx, project = places
    (project / "other.py").write_text("y\n", encoding="utf-8")
    ReadFile().run(ctx, str(project / "other.py"))
    assert elsewhere.found(ctx, "pkg/cli.py") == [project / "pkg" / "cli.py"]


def test_no_guess_without_a_reason_or_outside_the_workspace(places):
    ctx, project = places
    assert elsewhere.hint(ctx, "pkg/cli.py") == ""
    elsewhere.worked_in(ctx, "ls", project)
    assert elsewhere.hint(ctx, "pkg/missing.py") == ""
    assert elsewhere.hint(ctx, str(project / "nope")) == ""
    ctx.state["workspace_root"] = ctx.cwd.resolve()
    assert elsewhere.hint(ctx, "pkg/cli.py") == ""
