"""Edge paths of magicdocs, tool_results and prompts: failures that must stay quiet and the branches the main tests skip."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import magicdocs, prompts, tool_results

TALK = [{"role": "system", "content": "s"}, {"role": "user", "content": "Port artık 9000."},
        {"role": "assistant", "content": "Tamam."}]


class Router:
    def __init__(self, reply="", exc: Exception | None = None):
        self.reply, self.exc, self.calls = reply, exc, 0

    def chat(self, role, messages, **kw):
        self.calls += 1
        if self.exc:
            raise self.exc
        return SimpleNamespace(text=self.reply)


def _doc(tmp_path: Path, text: str = "# MAGIC DOC: Kurulum\nPort 8000.\n") -> tuple[Path, dict]:
    path = tmp_path / "notlar.md"
    path.write_text(text, encoding="utf-8")
    return path, {"magic_docs": {str(path): {"title": "Kurulum", "at": 0.0}}}


# ---- magicdocs -------------------------------------------------------------------------------------------------------

def test_title_of_an_unreadable_path_is_none(tmp_path):
    assert magicdocs.title_of(tmp_path / "yok.md") is None
    assert magicdocs.title_of(tmp_path) is None  # a folder


def test_nothing_is_asked_without_a_conversation(tmp_path):
    _, state = _doc(tmp_path)
    router = Router("# MAGIC DOC: Kurulum\nyeni\n")
    assert magicdocs.update(state, router, [{"role": "system", "content": "s"}]) == []
    assert router.calls == 0


def test_a_document_whose_title_was_removed_is_left_alone(tmp_path):
    path, state = _doc(tmp_path, "# Artık sıradan\nPort 8000.\n")
    router = Router("# MAGIC DOC: Kurulum\nPort 9000.\n")
    assert magicdocs.update(state, router, TALK) == []
    assert router.calls == 0 and path.read_text(encoding="utf-8").startswith("# Artık")


def test_a_document_over_the_size_limit_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(magicdocs, "MAX_DOC", 20)
    _, state = _doc(tmp_path)
    router = Router("# MAGIC DOC: Kurulum\nPort 9000.\n")
    assert magicdocs.update(state, router, TALK) == [] and router.calls == 0


def test_a_failing_model_leaves_the_document_as_it_is(tmp_path):
    path, state = _doc(tmp_path)
    assert magicdocs.update(state, Router(exc=RuntimeError("down")), TALK) == []
    assert path.read_text(encoding="utf-8") == "# MAGIC DOC: Kurulum\nPort 8000.\n"


def test_a_document_changed_meanwhile_is_not_overwritten(tmp_path):
    path, state = _doc(tmp_path)

    class Editing(Router):
        def chat(self, role, messages, **kw):
            path.write_text("# MAGIC DOC: Kurulum\nKullanıcı düzenledi.\n", encoding="utf-8")
            return super().chat(role, messages, **kw)

    assert magicdocs.update(state, Editing("# MAGIC DOC: Kurulum\nPort 9000.\n"), TALK) == []
    assert "Kullanıcı düzenledi" in path.read_text(encoding="utf-8")


def test_a_write_error_skips_the_document(tmp_path, monkeypatch):
    path, state = _doc(tmp_path)
    real = Path.read_bytes

    def boom(self):
        if self == path:
            raise PermissionError("locked")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", boom)
    assert magicdocs.update(state, Router("# MAGIC DOC: Kurulum\nPort 9000.\n"), TALK) == []
    assert path.read_text(encoding="utf-8") == "# MAGIC DOC: Kurulum\nPort 8000.\n"


def test_the_title_line_is_kept_when_the_model_renames_the_document(tmp_path):
    """The module promises that the title line is kept; a model that wrote another title used to rename the file's doc."""
    path, state = _doc(tmp_path, "# MAGIC DOC: Kurulum\n_Kurulum adımları_\nPort 8000.\n")
    done = magicdocs.update(state, Router("# MAGIC DOC: Sunucu kurulumu\n_Kurulum adımları_\nPort 9000.\n"), TALK)
    assert done == [str(path)]
    assert path.read_text(encoding="utf-8") == "# MAGIC DOC: Kurulum\n_Kurulum adımları_\nPort 9000.\n"
    assert magicdocs.title_of(path) == "Kurulum"


def test_crlf_documents_stay_crlf(tmp_path):
    path = tmp_path / "notlar.md"
    path.write_bytes(b"# MAGIC DOC: Kurulum\r\nPort 8000.\r\n")
    state = {"magic_docs": {str(path): {"title": "Kurulum", "at": 0.0}}}
    assert magicdocs.update(state, Router("# MAGIC DOC: Kurulum\nPort 9000.\n"), TALK) == [str(path)]
    assert path.read_bytes() == b"# MAGIC DOC: Kurulum\r\nPort 9000.\r\n"


# ---- tool_results ----------------------------------------------------------------------------------------------------

def test_old_result_folders_are_swept_once_an_hour(monkeypatch):
    monkeypatch.setattr(tool_results, "_last_sweep", 0.0)
    old = tool_results.root() / "20200101"
    old.mkdir(parents=True)
    (old / "x.txt").write_text("eski", encoding="utf-8")
    stamp = time.time() - (tool_results.KEEP_DAYS + 1) * 86400
    os.utime(old, (stamp, stamp))
    assert tool_results.save("yeni", "c1", "grep") is not None
    assert not old.exists()
    old.mkdir()
    os.utime(old, (stamp, stamp))
    tool_results.save("yeni", "c2", "grep")  # within the hour: no second sweep
    assert old.exists()


def test_a_sweep_that_cannot_list_the_folder_is_quiet(monkeypatch):
    monkeypatch.setattr(tool_results, "_last_sweep", 0.0)

    def boom(self):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "iterdir", boom)
    tool_results._sweep(time.time())  # no exception


def test_an_unwritable_result_folder_falls_back_to_cutting(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setattr(tool_results, "root", lambda: blocker)  # a file where the folder should be
    assert tool_results.save("x", "c", "grep") is None
    out = tool_results.shape("A" * 5000, 1000, "c", "grep")
    assert "[full output in file:" not in out and len(out) < 5000


# ---- prompts ---------------------------------------------------------------------------------------------------------

def test_prune_scratch_with_no_folder_deletes_nothing():
    assert prompts.prune_scratch() == 0


def test_prune_scratch_skips_files_it_cannot_delete(monkeypatch):
    root = prompts.scratch_dir()
    (root / "sub").mkdir(parents=True)
    (root / "keep").mkdir()
    old, kept = root / "sub" / "old.txt", root / "keep" / "busy.txt"
    for p in (old, kept):
        p.write_text("x", encoding="utf-8")
        stamp = time.time() - 30 * 86400
        os.utime(p, (stamp, stamp))
    real = os.unlink

    def unlink(path, *a, **kw):
        if Path(path) == kept:
            raise PermissionError("in use")
        return real(path, *a, **kw)

    monkeypatch.setattr(os, "unlink", unlink)
    assert prompts.prune_scratch() == 1
    assert kept.exists() and not old.exists() and not (root / "sub").exists()  # only the emptied folder goes


def test_prune_scratch_survives_a_listing_error(monkeypatch):
    prompts.scratch_dir().mkdir(parents=True)

    def boom(path):
        raise PermissionError("denied")

    monkeypatch.setattr(os, "scandir", boom)
    assert prompts.prune_scratch() == 0


def test_prune_scratch_keeps_no_list_of_the_files():
    """119,000 files of old work copies lay there: the list of them left the core 240 MB larger until it was restarted (#1175)."""
    import tracemalloc

    root = prompts.scratch_dir()
    for d in range(20):
        (root / f"copy{d}").mkdir(parents=True)
        for n in range(100):
            (root / f"copy{d}" / f"a_file_with_quite_a_long_name_{n}.py").touch()
    peaks = []
    for _ in range(3):  # what other threads use at that moment is counted as well: once it was 218,000. A list is there each time
        tracemalloc.start()
        try:
            assert prompts.prune_scratch() == 0
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
    assert min(peaks) < 200_000, peaks  # the list of these 2000 took more than 1 MB


def test_prune_scratch_does_not_follow_a_link(tmp_path):
    old = tmp_path / "mine" / "old.txt"
    old.parent.mkdir()
    old.write_text("x", encoding="utf-8")
    stamp = time.time() - 30 * 86400
    os.utime(old, (stamp, stamp))
    link = prompts.scratch_dir() / "link"
    link.parent.mkdir(parents=True)
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(old.parent), str(link))
    else:
        link.symlink_to(old.parent, target_is_directory=True)
    prompts.prune_scratch()
    assert old.exists()


def test_windows_and_powershell_notes_reach_the_prompt(monkeypatch, tmp_path):
    from alice import selfaware

    monkeypatch.setattr(selfaware.sys, "platform", "win32")
    monkeypatch.setattr(selfaware.platform, "version", lambda: "10.0.26100")
    monkeypatch.setattr(selfaware.platform, "release", lambda: "10")
    monkeypatch.setattr(prompts, "shell_name", lambda: "powershell")
    text = prompts.build_system_prompt(tmp_path, personality=False)
    assert "Windows 11 (build 26100" in text  # Windows reports 11 as 10.0 with a build of 22000 or more
    assert "Windows PowerShell 5.1" in text and "`py`" in text


@pytest.mark.parametrize("body, shown", [("Bana Hayat de.", True), ("  \n", False)])
def test_user_instructions_file_is_included_when_it_has_text(tmp_path, body, shown):
    from alice.config import alice_home

    alice_home().mkdir(parents=True, exist_ok=True)
    (alice_home() / "instructions.md").write_text(body, encoding="utf-8")
    text = prompts.build_system_prompt(tmp_path, personality=False)
    assert ("# User Instructions" in text) is shown
    assert ("Bana Hayat de." in text) is shown
