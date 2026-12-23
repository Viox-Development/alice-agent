"""The blender tool (alice/tools/blender.py): finding Blender, opening a scene and running a bpy script.

Blender itself never runs here. subprocess.Popen is replaced with a fake process that prints what the tool's wrapper
script would print (the @@ALICE@@ sections), so the tests check how the tool builds the command line, reads that output
and cleans up after itself, on every platform and without Blender installed.
"""

from __future__ import annotations

import subprocess
import tempfile
import types
from pathlib import Path
from typing import Any

import pytest

from alice.tools import blender as bl
from alice.tools.base import COMPUTER, EXEC, ToolContext, ToolError
from tests.conftest import make_config

PNG = b"\x89PNG\r\n\x1a\nfake"


def _out(*, user: str = "", error: str = "", scene: str = "Cube [MESH] location=(0, 0, 0) size=(2, 2, 2)",
         notes: tuple[str, ...] = (), banner: bool = True) -> str:
    """What Blender prints for a run: its own banner, the user's prints, then the wrapper's marked sections."""
    lines = ["Blender 4.2.1 LTS (hash 396f546c9d82 built 2024-08-19)", "Read prefs: /home/u/.config/blender/userpref.blend",
             "found bundled python: /opt/blender/4.2/python", "Color management: using fallback mode"] if banner else []
    lines += [user] if user else []
    if error:
        lines += [bl.MARK + "HATA", error]
    if scene is not None:
        lines += [bl.MARK + "SAHNE", scene, bl.MARK + "SON"]
    lines += [bl.MARK + "NOT " + n for n in notes]
    return "\n".join(lines) + "\n"


class FakeProc:
    """Stands in for subprocess.Popen: writes the scripted output and, when asked, the preview PNG."""

    instances: list["FakeProc"] = []
    output = ""
    rc = 0
    hang = False
    write_png = True

    def __init__(self, argv: list[str], **kwargs: Any):
        self.argv, self.kwargs = argv, kwargs
        self.pid = 4242 + len(FakeProc.instances)
        self.killed = False
        if "blender" in str(argv[0] if isinstance(argv, (list, tuple)) else argv).lower():
            FakeProc.instances.append(self)  # Popen is replaced for everybody: a thread another test left behind doesn't count
        stdout = kwargs.get("stdout")
        if hasattr(stdout, "write"):
            stdout.write(self.output.encode("utf-8"))
            stdout.flush()
        if "--python" in argv and argv[-1] != "-" and self.write_png and not self.hang:
            Path(argv[-1]).write_bytes(PNG)

    def wait(self, timeout: float | None = None) -> int:
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired(self.argv, timeout or 0)
        return -9 if self.killed else self.rc

    def kill(self) -> None:
        self.killed = True


@pytest.fixture
def proc(monkeypatch, tmp_path):
    FakeProc.instances, FakeProc.output, FakeProc.rc, FakeProc.hang, FakeProc.write_png = [], _out(), 0, False, True
    # A module of the tool's own to change: the real one is everybody's, and what a thread of an earlier test starts meanwhile
    # would count as Blender's (#1781)
    own = types.ModuleType("subprocess")
    own.__dict__.update({**vars(subprocess), "Popen": FakeProc})
    monkeypatch.setattr(bl, "subprocess", own)
    monkeypatch.setattr(bl, "find_blender", lambda ctx=None: "/opt/blender/blender")
    monkeypatch.setattr(bl, "alice_home", lambda: tmp_path / "home")
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))  # the tool's work folders land here, so the tests can see them
    return FakeProc


def _ctx(tmp_path: Path, **agent: Any) -> ToolContext:
    return ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}, **agent))


def _work_dirs(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "tmp").glob("alice-blender-*"))


# --- find_blender --------------------------------------------------------------------------------------------------


class _Cfg:
    def __init__(self, data: dict[str, Any]):
        self.data = data


def _find_ctx(tmp_path: Path, blender: dict[str, Any] | None = None) -> ToolContext:
    return ToolContext(cwd=tmp_path, config=_Cfg({"blender": blender} if blender is not None else {}))  # type: ignore[arg-type]


def test_find_blender_prefers_the_configured_path(tmp_path, monkeypatch):
    exe = tmp_path / "blender.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(bl.shutil, "which", lambda name: "/usr/bin/blender")
    assert bl.find_blender(_find_ctx(tmp_path, {"path": str(exe)})) == str(exe)


def test_find_blender_ignores_a_configured_path_that_is_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(bl.shutil, "which", lambda name: "/usr/bin/blender")
    assert bl.find_blender(_find_ctx(tmp_path, {"path": str(tmp_path / "missing.exe")})) == "/usr/bin/blender"


def test_find_blender_without_a_context_or_config_uses_path(tmp_path, monkeypatch):
    monkeypatch.setattr(bl.shutil, "which", lambda name: "/usr/bin/blender")
    assert bl.find_blender() == "/usr/bin/blender"
    assert bl.find_blender(_find_ctx(tmp_path, {})) == "/usr/bin/blender"
    assert bl.find_blender(_find_ctx(tmp_path)) == "/usr/bin/blender"


def _installed(monkeypatch, lines: list[str]) -> list[str]:
    from alice.tools import desktop

    asked: list[str] = []
    monkeypatch.setattr(bl.shutil, "which", lambda name: None)
    monkeypatch.setattr(desktop, "find_installed_apps", lambda name: asked.append(name) or lines)
    return asked


def test_find_blender_picks_blender_exe_among_installed_programs(monkeypatch):
    asked = _installed(monkeypatch, ["Start menu: C:/Blender/blender-launcher.exe",
                                     "Program Files: C:/Blender/Blender.EXE",
                                     "Uninstall: C:/Blender/readme.txt"])
    assert bl.find_blender() == "C:/Blender/Blender.EXE"
    assert asked == ["blender"]


def test_find_blender_falls_back_to_the_first_installed_exe(monkeypatch):
    _installed(monkeypatch, ["Uninstall: C:/Blender/notes.txt", "Start menu: C:/Blender/blender-launcher.exe",
                             "Steam: D:/Steam/steamapps/common/Blender/blender-4.2.exe"])
    assert bl.find_blender() == "C:/Blender/blender-launcher.exe"


def test_find_blender_not_found_says_how_to_configure_it(monkeypatch):
    _installed(monkeypatch, ["Uninstall: C:/Blender/notes.txt"])
    with pytest.raises(ToolError, match=r"Blender not found.*\[blender\] path"):
        bl.find_blender()


# --- _section ------------------------------------------------------------------------------------------------------


def test_section_reads_up_to_the_next_mark():
    out = _out(error="Traceback ...\nNameError: x", scene="Cube [MESH]")
    assert bl._section(out, "HATA") == "Traceback ...\nNameError: x"
    assert bl._section(out, "SAHNE") == "Cube [MESH]"


def test_section_missing_or_last():
    assert bl._section("no marks at all", "SAHNE") == ""
    assert bl._section(bl.MARK + "SAHNE\nCube [MESH]\n", "SAHNE") == "Cube [MESH]"


# --- tool basics ---------------------------------------------------------------------------------------------------


def test_risk_and_summary():
    tool = bl.Blender()
    assert tool.risk_for({"action": "open"}) == COMPUTER
    assert tool.risk_for({"action": "run"}) == EXEC
    assert tool.summary({"action": "run", "file": "house.blend"}) == "run house.blend"
    assert tool.summary({"action": "open"}) == "open"


def test_blend_path_default_and_given(tmp_path, monkeypatch):
    monkeypatch.setattr(bl, "alice_home", lambda: tmp_path / "home")
    tool, ctx = bl.Blender(), _ctx(tmp_path)
    assert tool._blend(ctx, None) == tmp_path / "home" / "blender" / "sahne.blend"
    assert tool._blend(ctx, "scenes/house.blend") == (tmp_path / "scenes" / "house.blend").resolve()
    assert tool._blend(ctx, "scenes/house.BLEND") == (tmp_path / "scenes" / "house.BLEND").resolve()
    assert tool._blend(ctx, "scenes/house") == (tmp_path / "scenes" / "house.blend").resolve()
    assert tool._blend(ctx, "scenes/house.py") == (tmp_path / "scenes" / "house.blend").resolve()


def test_unknown_action(tmp_path, proc):
    with pytest.raises(ToolError, match="unknown action: render"):
        bl.Blender().run(_ctx(tmp_path), action="render", code="x")
    assert proc.instances == []


@pytest.mark.parametrize("code", [None, "", "  \n "])
def test_run_needs_code(tmp_path, proc, code):
    with pytest.raises(ToolError, match="run needs code"):
        bl.Blender().run(_ctx(tmp_path), action="run", code=code)
    assert proc.instances == []
    assert _work_dirs(tmp_path) == []


# --- open ----------------------------------------------------------------------------------------------------------


def test_open_without_a_scene_file(tmp_path, proc):
    with pytest.raises(ToolError, match="no scene file: .*Create it with action=run first"):
        bl.Blender().run(_ctx(tmp_path), action="open")
    assert proc.instances == []


@pytest.mark.parametrize("windows", [False, True])
def test_open_starts_blender_detached(tmp_path, proc, monkeypatch, windows):
    monkeypatch.setattr(bl, "IS_WIN", windows)
    blend = tmp_path / "house.blend"
    blend.write_bytes(b"BLENDER")
    out = bl.Blender().run(_ctx(tmp_path), action="open", file="house.blend")
    (p,) = proc.instances
    assert p.argv == ["/opt/blender/blender", str(blend)]
    assert {p.kwargs[k] for k in ("stdout", "stderr", "stdin")} == {subprocess.DEVNULL}
    if windows:
        assert p.kwargs["creationflags"] == 0x00000008 | 0x00000200
        assert "start_new_session" not in p.kwargs
    else:
        assert p.kwargs["start_new_session"] is True
        assert "creationflags" not in p.kwargs
    assert out.text == f"opening in the Blender window: {blend}"


# --- run -----------------------------------------------------------------------------------------------------------


def _argv_tail(p: FakeProc) -> list[str]:
    return p.argv[p.argv.index("--") + 1:]


def test_run_first_time_starts_from_the_factory_scene(tmp_path, proc):
    res = bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy\nprint('hi')")
    (p,) = proc.instances
    blend = tmp_path / "home" / "blender" / "sahne.blend"
    assert p.argv[:3] == ["/opt/blender/blender", "-b", "--factory-startup"]
    assert p.argv[3] == "--python" and p.argv[4].endswith("wrapper.py")
    user, out_blend, preview = _argv_tail(p)
    assert Path(user).name == "script.py" and out_blend == str(blend) and preview == "-"
    assert blend.parent.is_dir()
    assert p.kwargs["stderr"] == subprocess.STDOUT and p.kwargs["stdin"] == subprocess.DEVNULL
    assert p.kwargs["env"]["PYTHONIOENCODING"] == "utf-8" and p.kwargs["env"]["PYTHONUNBUFFERED"] == "1"
    assert not res.is_error
    assert str(blend) in res.text


def test_run_writes_the_script_and_the_wrapper(tmp_path, proc, monkeypatch):
    seen: dict[str, str] = {}

    class Reading(FakeProc):
        def __init__(self, argv, **kwargs):
            seen["wrapper"] = Path(argv[argv.index("--python") + 1]).read_text(encoding="utf-8")
            seen["user"] = Path(argv[argv.index("--") + 1]).read_text(encoding="utf-8")
            super().__init__(argv, **kwargs)

    monkeypatch.setattr(bl.subprocess, "Popen", Reading)
    bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy\n# ğüşiöç\n")
    assert seen["wrapper"] == bl.WRAPPER
    assert seen["user"] == "import bpy\n# ğüşiöç\n"


def test_run_continues_in_the_existing_scene_unless_new(tmp_path, proc):
    blend = tmp_path / "home" / "blender" / "sahne.blend"
    blend.parent.mkdir(parents=True)
    blend.write_bytes(b"BLENDER")
    tool, ctx = bl.Blender(), _ctx(tmp_path)
    tool.run(ctx, action="run", code="import bpy")
    tool.run(ctx, action="run", code="import bpy", new=True)
    first, second = proc.instances
    assert first.argv[2] == str(blend)
    assert second.argv[2] == "--factory-startup"


def test_run_with_preview_returns_the_image(tmp_path, proc):
    import base64

    res = bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy", preview=True)
    (p,) = proc.instances
    assert Path(_argv_tail(p)[2]).name == "onizleme.png"
    assert res.images == [base64.b64encode(PNG).decode()]


def test_run_with_preview_but_no_image_written(tmp_path, proc):
    proc.write_png = False
    proc.output = _out(notes=("no visible object in the scene, no preview taken",))
    res = bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy", preview=True)
    assert res.images == []
    assert res.text.endswith("no visible object in the scene, no preview taken")


def test_run_success_lists_prints_and_objects_without_blenders_own_lines(tmp_path, proc):
    proc.output = _out(user="made 3 walls\n\nrender | Saved: '/tmp/x.png'",
                       scene="Wall [MESH] location=(0, 0, 1) size=(4, 0.2, 2)\nCamera [CAMERA] location=(7, -7, 5) size=(0, 0, 0)")
    res = bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy")
    assert not res.is_error
    assert "print output:\nmade 3 walls" in res.text
    assert "Wall [MESH]" in res.text and "Camera [CAMERA]" in res.text
    for noise in ("Blender 4.2.1", "Read prefs", "found bundled python", "Color management", "render | Saved:"):
        assert noise not in res.text
    assert "SCRIPT ERROR" not in res.text and "exited with code" not in res.text


def test_run_script_error_is_reported_with_the_scene(tmp_path, proc):
    proc.rc = 1
    proc.output = _out(user="before the error", error="Traceback (most recent call last):\nNameError: name 'cube' is not defined")
    res = bl.Blender().run(_ctx(tmp_path), action="run", code="cube.scale = 2")
    assert res.is_error
    assert res.text.startswith("SCRIPT ERROR (the scene was not saved; fix the script and run it again):\nTraceback")
    assert "NameError: name 'cube' is not defined" in res.text
    assert "print output:\nbefore the error" in res.text
    assert "Cube [MESH]" in res.text


def test_run_blender_crash_without_sections(tmp_path, proc):
    proc.rc = 3
    proc.output = "Blender 4.2.1 LTS\nError: Not freed memory blocks: 2\nSegmentation fault\n"
    res = bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy")
    assert res.is_error
    assert res.text.startswith("Blender exited with code 3:\n")
    assert "Segmentation fault" in res.text


def test_run_exit_code_zero_but_no_scene_section_is_not_a_success(tmp_path, proc):
    proc.output = "Blender 4.2.1 LTS\nsomething went wrong before the wrapper ran\n"
    res = bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy")
    assert res.text.startswith("Blender exited with code 0:")
    assert not res.is_error  # rc 0 and no traceback section


def test_run_output_is_cut_to_the_configured_limit(tmp_path, proc):
    proc.output = _out(user="x" * 5000)
    res = bl.Blender().run(_ctx(tmp_path, tool_output_chars=1000), action="run", code="import bpy")
    assert len(res.text) < 1500


@pytest.mark.parametrize(("asked", "used"), [(1, 10), (300, 300), (99999, 1800)])
def test_run_timeout_is_clamped(tmp_path, proc, monkeypatch, asked, used):
    waits: list[float] = []

    class Timed(FakeProc):
        def wait(self, timeout=None):
            waits.append(timeout)
            return super().wait(timeout)

    monkeypatch.setattr(bl.subprocess, "Popen", Timed)
    bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy", timeout=asked)
    assert waits == [used]


def test_run_timeout_kills_blender_and_returns_the_tail(tmp_path, proc):
    proc.hang = True
    proc.output = "Blender 4.2.1 LTS\nstill building the city...\n"
    res = bl.Blender().run(_ctx(tmp_path), action="run", code="while True: pass", timeout=15)
    (p,) = proc.instances
    assert p.killed
    assert res.is_error
    assert res.text.startswith("TIMEOUT (15 s): the script did not finish")
    assert "still building the city..." in res.text


def test_run_registers_blender_for_the_stop_button(tmp_path, proc, monkeypatch):
    ctx = _ctx(tmp_path)
    during: list[bool] = []

    class Watched(FakeProc):
        def wait(self, timeout=None):
            during.append(self in ctx.state["fg_procs"])
            return super().wait(timeout)

    monkeypatch.setattr(bl.subprocess, "Popen", Watched)
    bl.Blender().run(ctx, action="run", code="import bpy")
    assert during == [True]
    assert ctx.state["fg_procs"] == set()


def test_run_removes_its_work_folder(tmp_path, proc):
    bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy", preview=True)
    assert _work_dirs(tmp_path) == []


def test_run_timeout_removes_its_work_folder(tmp_path, proc):
    # The timeout answer returned before the clean-up, so every timed-out run left its script folder in temp.
    proc.hang = True
    bl.Blender().run(_ctx(tmp_path), action="run", code="while True: pass", timeout=10)
    assert _work_dirs(tmp_path) == []


def test_run_blender_that_wont_start_is_a_tool_error_and_leaves_no_folder(tmp_path, proc, monkeypatch):
    # A Blender path that can't be started (deleted since, or not executable) raised a bare OSError past the tool and
    # left the work folder behind.
    def refuse(argv, **kwargs):
        raise PermissionError(13, "Permission denied", argv[0])

    monkeypatch.setattr(bl.subprocess, "Popen", refuse)
    with pytest.raises(ToolError, match=r"could not start Blender \(/opt/blender/blender\): .*Permission denied"):
        bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy")
    assert _work_dirs(tmp_path) == []


def test_run_answer_is_written_in_english(tmp_path, proc):
    # Tool results are model-facing text and are written in English (AGENTS.md); the success line, the object list's
    # heading and the wrapper's location/size labels were Turkish.
    res = bl.Blender().run(_ctx(tmp_path), action="run", code="import bpy")
    blend = tmp_path / "home" / "blender" / "sahne.blend"
    assert res.text.splitlines()[0] == f"done, the scene was saved: {blend}"
    assert "objects in the scene:\nCube [MESH]" in res.text
    for turkish in ("tamam", "kaydedildi", "sahnedeki", "nesneler"):
        assert turkish not in res.text


def test_wrapper_reports_objects_and_tracebacks_in_english():
    assert 'print(f"{o.name} [{o.type}] location={loc} size={dim}")' in bl.WRAPPER
    assert 'compile(code, "script.py", "exec")' in bl.WRAPPER  # the file name the model sees in a traceback
    assert "konum=" not in bl.WRAPPER and "boyut=" not in bl.WRAPPER and "betik" not in bl.WRAPPER
