"""Sandbox setup paths that don't need the real sandbox: backend probing, wrapping per platform, secret hiding,
environment scrubbing, Windows labels and the Windows helper. Everything here is faked, so it runs on any OS."""
from __future__ import annotations

import ctypes
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import sandbox, sandbox_run
from alice.config import alice_home
from tests.conftest import make_config


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    monkeypatch.setattr(sandbox, "_probe", {})
    monkeypatch.setattr(sandbox, "_EXE_FIXED", set())
    monkeypatch.setattr(sandbox, "_REPAIRED", [])


def ctx(workdir, **agent):
    from alice.tools import ToolContext

    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}, **agent))


class Run:
    """subprocess.run stand-in: records argv and answers with a fixed result or error."""

    def __init__(self, code=0, stderr=b"", stdout=b"", error=None):
        self.code, self.stderr, self.stdout, self.error = code, stderr, stdout, error
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        if self.error:
            raise self.error
        return SimpleNamespace(returncode=self.code, stderr=self.stderr, stdout=self.stdout)


# ------------------------------------------------------------------------------------------- backend
def linux(monkeypatch, bwrap="/usr/bin/bwrap"):
    monkeypatch.setattr(sandbox, "IS_WIN", False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: bwrap if name == "bwrap" else None)


def test_windows_backend_is_low_integrity(monkeypatch):
    monkeypatch.setattr(sandbox, "IS_WIN", True)
    assert sandbox.backend() == ("lowil", "")


@pytest.mark.parametrize("found, problem", [("/usr/bin/sandbox-exec", ""), (None, "sandbox-exec not found")])
def test_mac_backend_needs_sandbox_exec(monkeypatch, found, problem):
    monkeypatch.setattr(sandbox, "IS_WIN", False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: found if name == "sandbox-exec" else None)
    assert sandbox.backend() == ("sandbox-exec", problem)


def test_linux_without_bwrap_says_how_to_install_it(monkeypatch):
    linux(monkeypatch, bwrap=None)
    name, problem = sandbox.backend()
    assert name == "bwrap" and "apt install bubblewrap" in problem


def test_working_bwrap_is_probed_once_per_process(monkeypatch):
    linux(monkeypatch)
    run = Run(code=0)
    monkeypatch.setattr(sandbox.subprocess, "run", run)
    assert sandbox.backend() == ("bwrap", "")
    assert run.calls == [["/usr/bin/bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "true"]]
    assert sandbox.backend() == ("bwrap", "") and len(run.calls) == 1  # remembered


def test_bwrap_that_fails_reports_its_error_cut_short(monkeypatch):
    linux(monkeypatch)
    monkeypatch.setattr(sandbox.subprocess, "run", Run(code=1, stderr=b"bwrap: No permissions " + b"x" * 300))
    name, problem = sandbox.backend()
    assert name == "bwrap" and problem.startswith("bwrap does not work: bwrap: No permissions")
    assert len(problem) == len("bwrap does not work: ") + 160


@pytest.mark.parametrize("error", [OSError("exec format error"), subprocess.TimeoutExpired("bwrap", 10)])
def test_bwrap_that_cannot_start_is_a_problem_not_a_crash(monkeypatch, error):
    linux(monkeypatch)
    monkeypatch.setattr(sandbox.subprocess, "run", Run(error=error))
    name, problem = sandbox.backend()
    assert name == "bwrap" and problem.startswith("bwrap does not work: ")


# ------------------------------------------------------------------------------------------- choosing the folder
def test_folder_that_cannot_be_resolved_is_refused(monkeypatch, workdir):
    def broken_home():
        raise OSError("no home")

    monkeypatch.setattr(sandbox.Path, "home", broken_home)
    assert sandbox.boxable(workdir) == "no home"


def test_personal_folder_that_cannot_be_resolved_is_skipped(monkeypatch, workdir):
    real = Path.resolve

    def resolve(self, *a, **k):
        if self.name == "Downloads":
            raise OSError("broken link")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "resolve", resolve)
    assert sandbox.boxable(workdir) == ""
    assert "personal folder" in sandbox.boxable(Path.home() / "Desktop" / "proje")  # the others still count


def test_target_uses_cwd_argument_and_falls_back_to_the_context_folder(workdir):
    sub = workdir / "sub"
    good = SimpleNamespace(cwd=workdir, resolve=lambda p: workdir / p)
    assert sandbox._target(good, {"cwd": "sub"}) == sub
    assert sandbox._target(good, {}) == workdir

    def refuse(p):
        raise ValueError("outside the project")

    assert sandbox._target(SimpleNamespace(cwd=workdir, resolve=refuse), {"cwd": "../x"}) == workdir


def test_usable_only_when_the_sandbox_can_really_be_set_up(monkeypatch, workdir):
    monkeypatch.setattr(sandbox, "backend", lambda: ("bwrap", ""))
    assert sandbox.usable(ctx(workdir, sandbox="on"), {"command": "ls"})
    assert not sandbox.usable(ctx(workdir, sandbox="on"), {"command": "ls", "cwd": str(Path.home())})
    monkeypatch.setattr(sandbox, "backend", lambda: ("bwrap", "bwrap yok"))
    on = ctx(workdir, sandbox="on")
    assert sandbox.applies(on, {"command": "ls"}) and not sandbox.usable(on, {"command": "ls"})


@pytest.mark.parametrize("value, expected", [("on", "on"), ("off", "off"), ("auto", "auto"), ("bogus", "auto")])
def test_unknown_mode_falls_back_to_auto(workdir, value, expected):
    assert sandbox.mode(ctx(workdir, sandbox=value)) == expected


def test_mode_and_network_without_a_config():
    bare = SimpleNamespace()
    assert sandbox.mode(bare) == "auto" and sandbox.network(bare) is True


# ------------------------------------------------------------------------------------------- wrapping
def test_wrap_refuses_when_the_backend_or_folder_is_unusable(monkeypatch, workdir):
    monkeypatch.setattr(sandbox, "backend", lambda: ("bwrap", "bwrap yok"))
    with pytest.raises(RuntimeError, match="bwrap yok"):
        sandbox.wrap(["ls"], workdir, ctx(workdir))
    monkeypatch.setattr(sandbox, "backend", lambda: ("bwrap", ""))
    with pytest.raises(RuntimeError, match="can't be a sandbox area"):
        sandbox.wrap(["ls"], Path.home(), ctx(workdir))


def test_windows_wrap_runs_through_the_low_integrity_helper(monkeypatch, workdir, tmp_path):
    done = []
    monkeypatch.setattr(sandbox, "backend", lambda: ("lowil", ""))
    monkeypatch.setattr(sandbox, "repair_old_labels", lambda: done.append("repair"))
    monkeypatch.setattr(sandbox, "label_low", lambda folder: done.append(("label", folder)))
    monkeypatch.setattr(sandbox, "hide_secrets", lambda: done.append("hide"))
    monkeypatch.setattr(sandbox, "low_temp", lambda: tmp_path / "low")
    argv, env = sandbox.wrap(["cmd", "/c", "dir"], workdir, ctx(workdir))
    assert argv == [sys.executable, "-m", "alice.sandbox_run", "--", "cmd", "/c", "dir"]
    assert env == {"TEMP": str(tmp_path / "low"), "TMP": str(tmp_path / "low")}
    assert done == ["repair", ("label", workdir.resolve()), "hide"]


def test_mac_wrap_uses_a_profile_for_the_project_folder(monkeypatch, workdir):
    secret = alice_home() / "relay.json"
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sandbox, "backend", lambda: ("sandbox-exec", ""))
    argv, env = sandbox.wrap(["ls"], workdir, ctx(workdir, sandbox_network=False))
    assert argv[:2] == ["sandbox-exec", "-p"] and argv[3:] == ["ls"] and env == {}
    profile = argv[2]
    assert json.dumps(str(workdir.resolve())) in profile and "(deny network*)" in profile
    denied = profile.split("(deny file-read* ", 1)[1].split("(deny network*)")[0]
    assert f"(subpath {json.dumps(str(secret))})" in denied


def test_bwrap_wrap_masks_secret_files_and_folders(monkeypatch, workdir):
    home = alice_home()
    (home / "cliproxy" / "auths").mkdir(parents=True)
    (home / ".env").write_text("A=1", encoding="utf-8")
    monkeypatch.setattr(sandbox, "backend", lambda: ("bwrap", ""))
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: None)  # bwrap left off PATH since the probe
    argv, env = sandbox.wrap(["ls"], workdir, ctx(workdir))
    assert argv[0] == "bwrap" and argv[-1] == "ls" and env == {}
    s = " ".join(argv)
    assert f"--ro-bind /dev/null {home / '.env'}" in s and f"--tmpfs {home / 'cliproxy' / 'auths'}" in s
    assert "--unshare-net" not in s  # network stays on by default
    assert "--die-with-parent" in argv and "--new-session" in argv and "--tmpfs /tmp" in s


def test_mac_profile_lists_every_secret_path():
    from pathlib import PurePosixPath

    p = sandbox.mac_profile(PurePosixPath("/p"), net=True, secrets=[PurePosixPath("/h/.env"), PurePosixPath("/h/a b")])
    assert '(deny file-read* (subpath "/h/.env") (subpath "/h/a b"))' in p
    assert "(deny file-read*" not in sandbox.mac_profile(PurePosixPath("/p"), net=True, secrets=[])


# ------------------------------------------------------------------------------------------- secrets
def test_secret_paths_are_only_the_ones_that_exist(monkeypatch):
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    home = alice_home()
    assert sandbox.secret_paths() == []
    (home / "cliproxy").mkdir(parents=True)
    (home / "cliproxy" / "keys.txt").write_text("k", encoding="utf-8")
    (home / "phone-token").write_text("t", encoding="utf-8")
    (home / "notes.md").write_text("not secret", encoding="utf-8")
    assert sandbox.secret_paths() == [home / "phone-token", home / "cliproxy" / "keys.txt"]


def test_on_a_mac_secrets_are_hidden_before_they_are_written(monkeypatch):
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")  # its rules are about paths, whether something is there yet or not
    home = alice_home()
    got = sandbox.secret_paths()
    assert {home / ".env", home / "app.json", home / "phone-token", home / "cliproxy" / "keys.txt"} <= set(got)
    assert home / "notes.md" not in got and not any(p == home for p in got)


def test_hide_secrets_labels_each_file_and_keeps_going_on_errors(monkeypatch, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    seen = []

    def hide(p):
        seen.append(p)
        if p == a:
            raise OSError("access denied")
        return True

    monkeypatch.setattr(sandbox, "secret_paths", lambda: [a, b])
    monkeypatch.setattr(sandbox, "hide_from_sandbox", hide)
    sandbox.hide_secrets()
    assert seen == [a, b]


def test_scrub_env_drops_keys_but_keeps_what_commands_need(monkeypatch, workdir):
    from alice import config as cfg

    monkeypatch.setattr(cfg, "LOADED_ENV_KEYS", {"MY_SERVICE_URL"})
    monkeypatch.setattr(cfg, "read_env", lambda *a, **k: {"from_dotenv": "1"})
    env = {"PATH": "/bin", "HOME": "/h", "LD_LIBRARY_PATH": "/lib", "LANG": "tr_TR.UTF-8",
           "OPENAI_API_KEY": "x", "HF_TOKEN": "x", "aws_secret_access_key": "x", "DB_PASSWORD": "x",
           "GITHUB_TOKEN": "x", "GH_TOKEN": "x", "CLIPROXY_PORT": "1", "ALICE_RELAY_SECRET": "x",
           "MY_SERVICE_URL": "x", "FROM_DOTENV": "x", "DEPLOY_KEY": "kept-by-allow"}
    out = sandbox.scrub_env(env, ctx(workdir, sandbox_env_allow=["deploy_key"]))
    assert out == {"PATH": "/bin", "HOME": "/h", "LD_LIBRARY_PATH": "/lib", "LANG": "tr_TR.UTF-8",
                   "DEPLOY_KEY": "kept-by-allow"}
    assert "DEPLOY_KEY" not in sandbox.scrub_env(env)  # no context: no allow list


# ------------------------------------------------------------------------------------------- Windows labels
def test_restoring_exes_ignores_a_missing_icacls(monkeypatch, tmp_path):
    run = Run(error=FileNotFoundError("icacls"))
    monkeypatch.setattr(sandbox.subprocess, "run", run)
    sandbox._restore_exes(tmp_path)
    assert run.calls == [["icacls", str(tmp_path / "*.exe"), "/setintegritylevel", "M", "/T", "/C", "/Q"]]


def test_label_low_does_nothing_off_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "IS_WIN", False)
    monkeypatch.setattr(sandbox.subprocess, "run", Run(error=AssertionError("ran")))
    sandbox.label_low(tmp_path)


def test_label_low_failure_stops_the_command(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "IS_WIN", True)
    monkeypatch.setattr(sandbox, "_labels_path", lambda: tmp_path / "sandbox_dirs.json")
    monkeypatch.setattr(sandbox.subprocess, "run", Run(code=5, stderr="Access is denied." * 30))
    with pytest.raises(RuntimeError, match=r"could not prepare the project folder.*Access is denied") as e:
        sandbox.label_low(tmp_path / "proje")
    assert len(str(e.value)) < 300
    assert not (tmp_path / "sandbox_dirs.json").exists()


def test_label_low_reads_a_broken_list_as_empty_and_survives_an_unwritable_one(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    labels = blocker / "sandbox_dirs.json"  # its parent is a file: reading and writing both fail
    run = Run(code=0, stderr="", stdout="")
    monkeypatch.setattr(sandbox, "IS_WIN", True)
    monkeypatch.setattr(sandbox, "_labels_path", lambda: labels)
    monkeypatch.setattr(sandbox.subprocess, "run", run)
    sandbox.label_low(tmp_path / "proje")
    assert [c[3] for c in run.calls] == ["(OI)(CI)low", "M"]

    good = tmp_path / "dirs.json"
    good.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(sandbox, "_labels_path", lambda: good)
    sandbox.label_low(tmp_path / "other")
    assert json.loads(good.read_text(encoding="utf-8")) == [str(tmp_path / "other").lower()]


def test_repair_keeps_a_folder_whose_reset_cannot_run(monkeypatch, tmp_path):
    labels = tmp_path / "sandbox_dirs.json"
    downloads = str(Path.home() / "Downloads")
    labels.write_text(json.dumps([downloads]), encoding="utf-8")
    monkeypatch.setattr(sandbox, "IS_WIN", True)
    monkeypatch.setattr(sandbox, "_labels_path", lambda: labels)
    monkeypatch.setattr(sandbox.subprocess, "run", Run(error=subprocess.TimeoutExpired("icacls", 300)))
    assert sandbox.repair_old_labels() == []
    assert json.loads(labels.read_text(encoding="utf-8")) == [downloads]


def test_repair_with_a_broken_list_does_nothing(monkeypatch, tmp_path):
    labels = tmp_path / "sandbox_dirs.json"
    labels.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(sandbox, "IS_WIN", True)
    monkeypatch.setattr(sandbox, "_labels_path", lambda: labels)
    monkeypatch.setattr(sandbox.subprocess, "run", Run(error=AssertionError("ran")))
    assert sandbox.repair_old_labels() == []


def test_repair_still_reports_folders_when_the_list_cannot_be_saved(monkeypatch, tmp_path):
    labels = tmp_path / "sandbox_dirs.json"
    downloads = str(Path.home() / "Downloads")
    labels.write_text(json.dumps([downloads]), encoding="utf-8")
    monkeypatch.setattr(sandbox, "IS_WIN", True)
    monkeypatch.setattr(sandbox, "_labels_path", lambda: labels)
    monkeypatch.setattr(sandbox.subprocess, "run", Run(code=0))
    real_write = Path.write_text

    def write_text(self, *a, **k):
        if self == labels:
            raise OSError("read-only")
        return real_write(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", write_text)
    assert sandbox.repair_old_labels() == [downloads]


def test_low_temp_lives_under_local_low(monkeypatch, tmp_path):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    p = sandbox.low_temp()
    assert p == tmp_path / "AppData" / "LocalLow" / "ALICE-sandbox" and p.is_dir()


# ------------------------------------------------------------------------------------------- Windows API calls
class Fn:
    """A fake Windows API function: records calls and returns a fixed value."""

    def __init__(self, result=1):
        self.result, self.calls = result, []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


class Dll(SimpleNamespace):
    pass


def fake_windows_api(monkeypatch, **results):
    advapi32 = Dll(**{name: Fn(results.get(name, 1)) for name in (
        "ConvertStringSecurityDescriptorToSecurityDescriptorW", "GetSecurityDescriptorSacl", "OpenProcessToken",
        "ConvertStringSidToSidW", "GetLengthSid", "SetTokenInformation")})
    advapi32.SetNamedSecurityInfoW = Fn(results.get("SetNamedSecurityInfoW", 0))
    kernel32 = Dll(LocalFree=Fn(0), GetCurrentProcess=Fn(-1), CloseHandle=Fn(1))
    dlls = {"advapi32": advapi32, "kernel32": kernel32}
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, use_last_error=False: dlls[name], raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    return advapi32, kernel32


def test_hide_from_sandbox_is_windows_only(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "IS_WIN", False)
    assert sandbox.hide_from_sandbox(tmp_path) is False


def test_hide_from_sandbox_sets_a_no_read_up_label(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "IS_WIN", True)
    advapi32, kernel32 = fake_windows_api(monkeypatch)
    secret = tmp_path / "phone-token"
    secret.write_text("t", encoding="utf-8")
    assert sandbox.hide_from_sandbox(secret) is True
    assert advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.calls[0][0] == "S:(ML;;NWNR;;;ME)"
    path, obj_type, info = advapi32.SetNamedSecurityInfoW.calls[0][:3]
    assert (path, obj_type, info) == (str(secret), 1, 0x10)
    assert len(kernel32.LocalFree.calls) == 1

    assert sandbox.hide_from_sandbox(tmp_path) is True  # a folder: the label is inherited by its files
    assert advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.calls[1][0] == "S:(ML;OICI;NWNR;;;ME)"


@pytest.mark.parametrize("failing", ["ConvertStringSecurityDescriptorToSecurityDescriptorW",
                                     "GetSecurityDescriptorSacl", "SetNamedSecurityInfoW"])
def test_hide_from_sandbox_reports_failure(monkeypatch, tmp_path, failing):
    monkeypatch.setattr(sandbox, "IS_WIN", True)
    _, kernel32 = fake_windows_api(monkeypatch, **{failing: 87 if failing == "SetNamedSecurityInfoW" else 0})
    assert sandbox.hide_from_sandbox(tmp_path / "x") is False
    # the descriptor is freed whenever it was made
    assert len(kernel32.LocalFree.calls) == (0 if failing.startswith("ConvertString") else 1)


def test_lower_integrity_sets_the_low_level(monkeypatch):
    advapi32, kernel32 = fake_windows_api(monkeypatch, GetLengthSid=12)
    sandbox.lower_integrity()
    assert advapi32.OpenProcessToken.calls[0][1] == 0x0080 | 0x0008
    assert advapi32.ConvertStringSidToSidW.calls[0][0] == "S-1-16-4096"
    assert advapi32.SetTokenInformation.calls[0][1] == 25
    assert len(kernel32.CloseHandle.calls) == 1


@pytest.mark.parametrize("failing, step", [("OpenProcessToken", "OpenProcessToken"),
                                           ("ConvertStringSidToSidW", "ConvertStringSidToSid"),
                                           ("SetTokenInformation", "SetTokenInformation")])
def test_lower_integrity_raises_so_the_command_does_not_run(monkeypatch, failing, step):
    fake_windows_api(monkeypatch, **{failing: 0})
    with pytest.raises(OSError) as e:
        sandbox.lower_integrity()
    assert (e.value.errno, e.value.strerror) == (5, step)


# ------------------------------------------------------------------------------------------- the helper
def test_helper_without_a_command(capsys):
    assert sandbox_run.main(["--"]) == 2
    assert "komut yok" in capsys.readouterr().err


def test_helper_does_not_run_the_command_without_the_sandbox(monkeypatch, capsys, tmp_path):
    def fail():
        raise OSError(5, "SetTokenInformation")

    monkeypatch.setattr(sandbox, "lower_integrity", fail)
    marker = tmp_path / "ran"
    code = sandbox_run.main(["--", sys.executable, "-c", f"open({str(marker)!r}, 'w')"])
    assert code == 126 and not marker.exists()
    assert "the command was not run" in capsys.readouterr().err


def test_helper_passes_output_and_exit_code_through(monkeypatch, capfd):
    monkeypatch.setattr(sandbox, "lower_integrity", lambda: None)
    code = sandbox_run.main([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"])
    out, err = capfd.readouterr()
    assert code == 3 and out.strip() == "out" and err.strip() == "err"


def test_label_list_lives_in_alice_home():
    assert sandbox._labels_path() == alice_home() / "sandbox_dirs.json"
