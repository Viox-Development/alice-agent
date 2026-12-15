"""alice/voice/install_local.py: finding a Python, the NVIDIA probe and every failure path of the Chatterbox install.

Nothing here starts a real interpreter or pip: subprocess, shutil.which and the step runner are faked."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from alice.voice import install_local as il


# ------------------------------------------------------------------ paths
def test_venv_dir_is_under_alice_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "home"))
    assert il.venv_dir() == tmp_path / "home" / "tts-venv"


def test_venv_python_per_platform(tmp_path, monkeypatch):
    monkeypatch.setattr(il.sys, "platform", "win32")
    assert il.venv_python(tmp_path) == tmp_path / "Scripts/python.exe"
    monkeypatch.setattr(il.sys, "platform", "linux")
    assert il.venv_python(tmp_path) == tmp_path / "bin/python"
    monkeypatch.setattr(il, "venv_dir", lambda: tmp_path / "default")
    assert il.venv_python() == tmp_path / "default" / "bin/python"


# ------------------------------------------------------------------ _out
def test_out_returns_stripped_stdout_only_on_success(monkeypatch):
    def fake_run(cmd, **kw):
        assert kw["timeout"] == 60 and kw["capture_output"] and kw["text"]
        return subprocess.CompletedProcess(cmd, 0 if cmd[0] == "good" else 1, stdout="  3.11\n", stderr="")

    monkeypatch.setattr(il.subprocess, "run", fake_run)
    assert il._out(["good"]) == "3.11"
    assert il._out(["bad"]) is None


@pytest.mark.parametrize("exc", [FileNotFoundError("no such program"), subprocess.TimeoutExpired(["x"], 60)])
def test_out_swallows_missing_program_and_timeout(monkeypatch, exc):
    def boom(cmd, **kw):
        raise exc

    monkeypatch.setattr(il.subprocess, "run", boom)
    assert il._out(["x"]) is None


# ------------------------------------------------------------------ find_python
def _versions(monkeypatch, table: dict[str, str | None]):
    """Fake _out: the first word of a candidate command decides which version it reports."""
    asked: list[list[str]] = []

    def fake_out(cmd):
        prog = tuple(cmd[:-2])
        asked.append(list(prog))
        return table.get(" ".join(prog))

    monkeypatch.setattr(il, "_out", fake_out)
    return asked


def test_find_python_prefers_the_first_supported_name(monkeypatch):
    monkeypatch.setattr(il.sys, "platform", "linux")
    monkeypatch.setattr(il.shutil, "which", lambda n: "/usr/bin/" + n if n in ("python3.11", "python3.12") else None)
    asked = _versions(monkeypatch, {"python3.11": "3.11", "python3.12": "3.12"})
    assert il.find_python() == (["python3.11"], "3.11")
    assert asked == [["python3.11"]]


def test_find_python_skips_unsupported_versions_and_falls_back_to_this_interpreter(monkeypatch):
    monkeypatch.setattr(il.sys, "platform", "linux")
    monkeypatch.setattr(il.shutil, "which", lambda n: "/usr/bin/x" if n == "python3.11" else None)
    asked = _versions(monkeypatch, {"python3.11": "3.10", sys.executable: "3.12"})
    assert il.find_python() == ([sys.executable], "3.12")
    assert asked == [["python3.11"], [sys.executable]]


def test_find_python_none_when_nothing_supported(monkeypatch):
    monkeypatch.setattr(il.sys, "platform", "linux")
    monkeypatch.setattr(il.shutil, "which", lambda n: None)
    _versions(monkeypatch, {sys.executable: "3.13"})
    assert il.find_python() is None


def test_find_python_on_windows_checks_installed_pythons_then_the_launcher(tmp_path, monkeypatch):
    monkeypatch.setattr(il.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    exe312 = tmp_path / "Programs" / "Python" / "Python312" / "python.exe"
    exe312.parent.mkdir(parents=True)
    exe312.write_text("", encoding="utf-8")
    monkeypatch.setattr(il.shutil, "which", lambda n: "C:/Windows/py.exe" if n == "py" else None)
    asked = _versions(monkeypatch, {str(exe312): None, "py -3.11": None, "py -3.12": "3.12"})
    assert il.find_python() == (["py", "-3.12"], "3.12")
    assert asked == [[str(exe312)], ["py", "-3.11"], ["py", "-3.12"]]


def test_find_python_on_windows_without_localappdata_does_not_look_in_the_current_folder(tmp_path, monkeypatch):
    # Bug: Path("") / "Programs" / "Python" is relative, so a folder by that name under the current directory was
    # taken for an installed Python.
    monkeypatch.setattr(il.sys, "platform", "win32")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.chdir(tmp_path)
    fake = tmp_path / "Programs" / "Python" / "Python311" / "python.exe"
    fake.parent.mkdir(parents=True)
    fake.write_text("", encoding="utf-8")
    monkeypatch.setattr(il.shutil, "which", lambda n: None)
    asked = _versions(monkeypatch, {sys.executable: "3.11"})
    assert il.find_python() == ([sys.executable], "3.11")
    assert asked == [[sys.executable]]


# ------------------------------------------------------------------ has_nvidia
def test_has_nvidia(monkeypatch):
    monkeypatch.setattr(il.shutil, "which", lambda n: None)
    assert il.has_nvidia() is False
    monkeypatch.setattr(il.shutil, "which", lambda n: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(il, "_out", lambda cmd: None)  # the tool is there but no driver answers
    assert il.has_nvidia() is False
    monkeypatch.setattr(il, "_out", lambda cmd: "GPU 0: Fake")
    assert il.has_nvidia() is True


# ------------------------------------------------------------------ install
class Steps:
    """A fake runner: records every command, makes the venv's python on `-m venv`, and fails the steps it is told to."""

    def __init__(self, venv: Path, fail: tuple[str, ...] = (), make_python: bool = True):
        self.venv, self.fail, self.make_python, self.calls = venv, fail, make_python, []

    def __call__(self, cmd: list[str]) -> int:
        self.calls.append(cmd)
        line = " ".join(cmd)
        if "-m venv" in line and self.make_python:
            py = il.venv_python(self.venv)
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("", encoding="utf-8")
        return 1 if any(f in line for f in self.fail) else 0

    def lines(self) -> list[str]:
        return [" ".join(c) for c in self.calls]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """A 3.11 interpreter, no NVIDIA card and an import check that passes, unless a test changes them."""
    venv = tmp_path / "v"
    monkeypatch.setattr(il, "venv_dir", lambda: venv)
    monkeypatch.setattr(il, "find_python", lambda: (["python3.11"], "3.11"))
    monkeypatch.setattr(il, "has_nvidia", lambda: False)
    answers = {"torch": "2.6.0 12.4 True", "torchaudio": "2.6.0", "freeze": "numpy==2.0\nrich==13\ntorch==2.6.0",
               "chatterbox": "ok"}

    def fake_out(cmd):
        code = cmd[-1]
        if code == "freeze":
            return answers["freeze"]
        for key in ("chatterbox", "torchaudio", "torch"):
            if key in code:
                return answers[key]
        return None

    monkeypatch.setattr(il, "_out", fake_out)
    emitted: list[str] = []
    return venv, answers, emitted


def test_install_without_python_explains_how_to_get_one(setup, monkeypatch):
    monkeypatch.setattr(il, "find_python", lambda: None)
    with pytest.raises(RuntimeError, match="Python 3.11-3.12 not found"):
        il.install(emit=lambda s: None, run=lambda c: 0)


def test_install_with_another_version_warns_and_keeps_the_existing_venv(setup, monkeypatch):
    venv, answers, emitted = setup
    monkeypatch.setattr(il, "find_python", lambda: (["python3.12"], "3.12"))
    il.venv_python(venv).parent.mkdir(parents=True)
    il.venv_python(venv).write_text("", encoding="utf-8")
    steps = Steps(venv)
    py = il.install(emit=emitted.append, run=steps)
    assert py == il.venv_python(venv)
    assert any("Python 3.12 will be used" in e for e in emitted)
    assert not any("-m venv" in line for line in steps.lines())  # already there: not made again
    # Whisper is installed with torch and numpy pinned so it cannot swap the PyTorch build
    assert (venv / "constraints.txt").read_text(encoding="utf-8") == "numpy==2.0\ntorch==2.6.0\n"


def test_install_venv_command_fails(setup):
    venv, _, emitted = setup
    with pytest.raises(RuntimeError, match="could not create the virtual environment"):
        il.install(emit=emitted.append, run=Steps(venv, fail=("-m venv",)))


def test_install_venv_command_succeeds_without_an_interpreter(setup):
    # Bug: a venv step that exits 0 but leaves no python went on to run pip with a missing program.
    venv, _, emitted = setup
    steps = Steps(venv, make_python=False)
    with pytest.raises(RuntimeError, match="could not create the virtual environment"):
        il.install(emit=emitted.append, run=steps)
    assert not any("pip" in line for line in steps.lines())


def test_install_chatterbox_fails(setup):
    venv, _, emitted = setup
    with pytest.raises(RuntimeError, match="could not install chatterbox-tts"):
        il.install(emit=emitted.append, run=Steps(venv, fail=("chatterbox-tts",)))


def test_install_cuda_build_tried_on_every_index_then_warns(setup, monkeypatch):
    venv, answers, emitted = setup
    monkeypatch.setattr(il, "has_nvidia", lambda: True)
    answers["torch"] = "2.6.0+cpu  False"
    answers["torchaudio"] = None  # torchaudio missing: only torch is reinstalled
    steps = Steps(venv, fail=("--index-url",))
    il.install(emit=emitted.append, run=steps)
    tried = [c for c in steps.calls if "--index-url" in c]
    assert [c[c.index("--index-url") + 1] for c in tried] == [f"https://download.pytorch.org/whl/{i}"
                                                               for i in il.CUDA_INDEXES]
    assert all("torch==2.6.0" in c and not any(p.startswith("torchaudio") for p in c) for c in tried)
    assert any("could not install PyTorch with CUDA" in e for e in emitted)


def test_install_skips_cuda_when_torch_already_uses_the_card(setup, monkeypatch):
    venv, _, emitted = setup
    monkeypatch.setattr(il, "has_nvidia", lambda: True)
    steps = Steps(venv)
    il.install(emit=emitted.append, run=steps)
    assert not any("--index-url" in c for c in steps.calls)
    assert "PyTorch: 2.6.0 12.4 True" in emitted


def test_install_whisper_failure_is_only_a_warning(setup):
    venv, _, emitted = setup
    il.install(emit=emitted.append, run=Steps(venv, fail=("openai-whisper",)))
    assert any("could not install Whisper" in e for e in emitted)
    from alice.config import load_config

    assert load_config().data["voice"]["tts_local"] == "chatterbox"


def test_install_import_check_fails_and_names_the_command(setup):
    venv, answers, emitted = setup
    answers["chatterbox"] = None
    answers["freeze"] = None  # pip freeze failing leaves an empty constraints file, not a crash
    with pytest.raises(RuntimeError, match="cannot be imported") as e:
        il.install(emit=emitted.append, run=Steps(venv))
    assert str(il.venv_python(venv)) in str(e.value)
    assert (venv / "constraints.txt").read_text(encoding="utf-8") == "\n"
    from alice.config import load_config

    assert load_config().data["voice"].get("tts_local") != "chatterbox"  # nothing written on failure


def test_install_default_runner_echoes_and_turns_a_missing_program_into_a_failure(setup, monkeypatch):
    # Bug: subprocess.call raised FileNotFoundError out of install(), so `alice voice install-local` showed a traceback
    # instead of its message.
    venv, _, emitted = setup
    seen: list[list[str]] = []

    def fake_call(cmd):
        seen.append(cmd)
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(il.subprocess, "call", fake_call)
    with pytest.raises(RuntimeError, match="could not create the virtual environment"):
        il.install(emit=emitted.append)
    assert seen == [["python3.11", "-m", "venv", str(venv)]]
    assert emitted[-1] == "$ python3.11 -m venv " + str(venv)


def test_install_default_runner_returns_the_exit_code(setup, monkeypatch):
    venv, _, emitted = setup

    def fake_call(cmd):
        if "venv" in cmd:
            il.venv_python(venv).parent.mkdir(parents=True, exist_ok=True)
            il.venv_python(venv).write_text("", encoding="utf-8")
        return 0

    monkeypatch.setattr(il.subprocess, "call", fake_call)
    assert il.install(emit=emitted.append) == il.venv_python(venv)
    assert any(e.startswith("$ ") and "chatterbox-tts" in e for e in emitted)
