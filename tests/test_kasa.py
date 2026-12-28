"""The memory vault (alice.kasa): beyin installed in ALICE's home, its hooks and commands driven like Claude Code does.

One vault is installed for the module (the installer takes a few seconds) and the tests run against it."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from alice import kasa

pytestmark = pytest.mark.skipif(not kasa.supported(), reason="beyin needs Python 3.11+")


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    home = tmp_path_factory.mktemp("kasa-home")
    mp = pytest.MonkeyPatch()
    mp.setenv("ALICE_HOME", str(home))
    mp.setenv("ALICE_KASA", "1")
    assert kasa.ensure(), "the bundled beyin installer failed"
    yield home
    mp.undo()


@pytest.fixture
def vault(installed, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(installed))
    monkeypatch.setenv("ALICE_KASA", "1")
    return kasa.vault_dir()


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a right there")
def test_a_note_opens_when_the_home_is_reached_through_a_link(installed, tmp_path, monkeypatch):
    """/tmp on macOS is one, and so may be the folder a server keeps its accounts in."""
    (tmp_path / "home").symlink_to(installed, target_is_directory=True)
    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ALICE_KASA", "1")
    assert kasa.save_note("wiki/linked home.md", "# Here\n", None)
    note = kasa.read_note("wiki/linked home.md")
    assert note["path"] == "wiki/linked home.md" and "Here" in note["content"]
    with pytest.raises(ValueError):
        kasa.note_path("../outside.md")


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a right there")
def test_a_link_in_the_vault_that_leads_out_of_it_is_refused(vault, tmp_path):
    """Also into a folder beside the vault whose name begins with the vault's own."""
    beside = vault.with_name(vault.name + "-other")
    for i, place in enumerate((tmp_path, beside)):
        place.mkdir(exist_ok=True)
        (place / "secret.md").write_text("secret", encoding="utf-8")
        (vault / f"way{i}").symlink_to(place, target_is_directory=True)
        try:
            with pytest.raises(ValueError):
                kasa.read_note(f"way{i}/secret.md")
        finally:
            (vault / f"way{i}").unlink()


def test_the_bundled_engine_is_the_release_with_its_license():
    assert (kasa.UPSTREAM / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")
    assert kasa.upstream_version().count(".") == 2


def test_install_writes_the_companion_notes_and_no_other_clients(vault):
    assert kasa.installed_version() == kasa.upstream_version()
    companion = vault / "🔮 850-Companion"
    for name in ("Core.md", "Kurallar.md", "Last-Session.md", "Threads.md", "Journal.md"):
        assert (companion / name).is_file(), name
    assert (vault / "AGENTS.md").is_file()
    assert (kasa.skills_dir() / "beyin" / "SKILL.md").is_file()
    # Other coding clients' adapters and the user-wide launcher are not ALICE's business.
    assert not (vault / ".opencode").exists() and not (vault / ".pi").exists()
    # The state lives outside the vault.
    assert not kasa.state_dir().resolve().is_relative_to(vault.resolve())


def test_ensure_does_not_reinstall_a_current_vault(vault, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("installer ran again")

    monkeypatch.setattr(kasa, "_run", boom)
    assert kasa.ensure()


def test_session_start_brings_the_companion_notes(vault):
    # the first hook may come before beyin's own index sync has finished ("sync is still running"): sync first
    kasa.cli(["sync"])
    ctx = kasa.hook_context(kasa.hook("SessionStart", "20261213-200000", source="startup"))
    assert "850-Companion/Core.md" in ctx
    assert "Receipt session=" in ctx


def test_protocol_tells_the_agent_how_to_use_the_vault(vault):
    text = kasa.protocol()
    assert str(vault) in text and "`memory` tool" in text
    assert "companion" in text.lower()  # the vault's own AGENTS.md follows


def test_note_read_and_create_through_the_cli(vault):
    code, out = kasa.cli(["note-read", "🔮 850-Companion/Threads.md"])
    assert code == 0, out
    assert "sha256" in out.lower()
    note = {"source": "knowledge/alice-test.md", "text": "Bir deneme notu.", "metadata": {"kind": "fact"}}
    code, out = kasa.cli(["note-create"], stdin=json.dumps(note, ensure_ascii=False), session_id="20261213-200001")
    assert code == 0, out
    assert (vault / "knowledge" / "alice-test.md").is_file()


def test_the_memory_tool_takes_the_spellings_the_model_uses(vault):
    """"path" and "old_string" for a note, a receipt without an event id: all of them used to be refused by beyin."""
    from alice.tools import ToolContext
    from alice.tools.meta import Memory

    ctx = ToolContext(cwd=vault, config=None)

    def call(args, text=""):
        result = Memory().run(ctx, args, text)
        assert not result.is_error, result.text
        return result.text

    call(["note-create"], json.dumps({"path": "knowledge/yazim.md", "body": "eski satir"}))
    sha = json.loads(call(["note-read", "knowledge/yazim.md"]))["sha256"]
    call(["note-edit", "knowledge/yazim.md"], json.dumps({"sha256": sha, "old_string": "eski", "new_string": "yeni"}))
    assert "yeni satir" in (vault / "knowledge" / "yazim.md").read_text(encoding="utf-8")
    call(["receipt", "--harness", "claude", "--session", "s1", "--summary-file", "-", "--source",
          "knowledge/yazim.md"], "Yazim denemesi.\nAcik is yok.")
    call(["receipt", "--harness", "claude", "--session", "s1", "--file", "-"],
         json.dumps({"summary": "Ikinci kayit.", "sources": ["knowledge/yazim.md"]}))


def test_denied_commands_are_refused(vault):
    with pytest.raises(ValueError):
        kasa.cli(["bridge", "--help"])
    with pytest.raises(ValueError):
        kasa.cli([])


def test_an_edit_without_a_receipt_is_reminded_once(vault):
    sid = "20261213-200002"
    kasa.hook("UserPromptSubmit", sid, prompt="Threads'e bir satır ekle")
    target = vault / "🔮 850-Companion" / "Threads.md"
    target.write_text(target.read_text(encoding="utf-8") + "\n- deneme\n", encoding="utf-8")
    kasa.hook("PostToolUse", sid, tool_name="Edit", tool_input={"file_path": str(target)})
    back, _note = kasa.stop_reminder(kasa.hook("Stop", sid, stop_hook_active=False))
    assert "receipt" in back
    # beyin reminds once per edit window: the continued Stop lets the turn end.
    again, _ = kasa.stop_reminder(kasa.hook("Stop", sid, stop_hook_active=True))
    assert again == ""


def test_the_agent_gets_context_and_is_reminded_to_write_the_receipt(vault, tmp_path):
    from alice.agent import Agent, NullUI
    from alice.permissions import Permissions
    from alice.providers.router import Router
    from alice.tools import ToolContext, all_tools
    from tests.conftest import FakeProvider, make_config, tool_call

    new_note = vault / "knowledge" / "ajan-denemesi.md"
    seen: list[str] = []

    def script(model, messages, tools, **kw):
        last = str(messages[-1].get("content") or "")
        seen.append(last)
        if len(seen) == 1:  # the first answer edits a vault note with the file tool
            return tool_call("write_file", {"path": str(new_note), "content": "# Deneme\n\nAjanın yazdığı not.\n"})
        return "tamam"

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    prov = FakeProvider("a", script)
    router = Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None)
    ctx = ToolContext(cwd=tmp_path, config=cfg, router=router)
    ctx.state["session_id"] = "20261213-200003"
    agent = Agent(cfg, router, all_tools(), ctx, Permissions("auto"), NullUI("y"), system_prompt="sys")
    assert kasa.attach(agent, "test")
    assert "Your memory: the beyin vault" in agent.messages[0]["content"]
    # The prompt hook waits 1.5 s for its source sync and otherwise answers from the last index; on a busy Windows
    # runner that sync took longer and the index from the install had no companion notes yet. Synced first, the
    # last index has them either way.
    code, out = kasa.cli(["sync"])
    assert code == 0, out
    agent.run_turn("Bir not yaz")
    assert "850-Companion/Core.md" in seen[0]  # the companion notes came with the first message
    assert any("receipt" in s for s in seen[2:]), seen  # no receipt after the edit: beyin's reminder sent it back


def test_a_chat_without_an_app_chat_id_still_gets_the_hooks(vault, tmp_path):
    """The terminal and the voice assistant have no app chat id: every beyin hook used to be skipped there, so ALICE
    got no companion notes, no per-message context and no reminder after writing a note with the memory tool."""
    from alice.agent import Agent, NullUI
    from alice.permissions import Permissions
    from alice.providers.router import Router
    from alice.tools import ToolContext, all_tools
    from tests.conftest import FakeProvider, make_config, tool_call

    note = {"source": "knowledge/sesli-not.md", "text": "# Sesli not\n\nKullanıcı kahveyi şekersiz içer.\n"}
    seen: list[str] = []

    def script(model, messages, tools, **kw):
        seen.append(str(messages[-1].get("content") or ""))
        if len(seen) == 1:  # the first answer writes a note with the memory tool, as the protocol says
            return tool_call("memory", {"args": ["note-create"], "input": json.dumps(note, ensure_ascii=False)})
        return "tamam"

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    prov = FakeProvider("a", script)
    router = Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None)
    ctx = ToolContext(cwd=tmp_path, config=cfg, router=router)  # no ctx.state["session_id"], as in alice/cli.py
    agent = Agent(cfg, router, all_tools(), ctx, Permissions("auto"), NullUI("y"), system_prompt="sys")
    assert kasa.attach(agent, "ses")
    assert kasa.session_of(ctx.state)  # attach gave the chat a session of its own
    code, out = kasa.cli(["sync"])  # as above: the prompt hook doesn't wait long for its own sync
    assert code == 0, out
    agent.run_turn("Kahveyi şekersiz içtiğimi hatırla")
    assert "850-Companion/Core.md" in seen[0]
    assert (vault / "knowledge" / "sesli-not.md").is_file()
    assert any("receipt" in s for s in seen[2:]), seen


def test_attach_keeps_the_app_chat_id_as_the_session(vault, tmp_path):
    from types import SimpleNamespace

    agent = SimpleNamespace(is_child=False, config=None, ctx=SimpleNamespace(state={"session_id": "20261215-090000"}),
                            kasa=False, refresh_memory=lambda force=False: None)
    assert kasa.attach(agent, "uygulama")
    assert kasa.SESSION_KEY not in agent.ctx.state and kasa.session_of(agent.ctx.state) == "20261215-090000"


def _receipt_session(sid: str) -> str:
    import hashlib

    return hashlib.sha256(sid.encode()).hexdigest()[:24]  # the hook's "Receipt session=" value


def test_an_edit_outside_the_vault_opens_the_receipt_window_like_beyins_bridge(vault, tmp_path):
    """In Claude Code, beyin's global bridge reminds about edits in any project folder. ALICE's own work is outside
    the vault, and the vault hook drops such edits, so ALICE was never sent back for a receipt."""
    sid = "20261215-090001"
    kasa.hook("UserPromptSubmit", sid, prompt="projedeki hatayı düzelt")
    kasa.edit_window(sid, "edit_file", str(tmp_path / "proje" / "app.py"))
    back, _ = kasa.stop_reminder(kasa.hook("Stop", sid, stop_hook_active=False))
    assert "receipt" in back and _receipt_session(sid) in back
    again, _ = kasa.stop_reminder(kasa.hook("Stop", sid, stop_hook_active=True))
    assert again == ""  # once per edit window, as beyin does


def test_a_receipt_closes_the_window_and_a_chat_turn_is_not_reminded(vault, tmp_path):
    sid = "20261215-090002"
    kasa.hook("UserPromptSubmit", sid, prompt="selam")
    assert kasa.stop_reminder(kasa.hook("Stop", sid, stop_hook_active=False))[0] == ""  # no edit, no nagging
    kasa.edit_window(sid, "write_file", str(tmp_path / "proje" / "yeni.py"))
    code, out = kasa.cli(["receipt", "--harness", "claude", "--session", _receipt_session(sid), "--event-id", "e1",
                          "--summary", "Projede hata düzeltildi.\nÖğrenilen: yok (tek satırlık düzeltme)",
                          "--evidence", "none", "--reason", "kod proje klasöründe"], session_id=sid)
    assert code == 0, out
    assert kasa.stop_reminder(kasa.hook("Stop", sid, stop_hook_active=False))[0] == ""


def test_the_agent_is_reminded_after_editing_a_project_file(vault, tmp_path):
    from alice.agent import Agent, NullUI
    from alice.permissions import Permissions
    from alice.providers.router import Router
    from alice.tools import ToolContext, all_tools
    from tests.conftest import FakeProvider, make_config, tool_call

    project = tmp_path / "proje"
    project.mkdir()
    seen: list[str] = []

    def script(model, messages, tools, **kw):
        seen.append(str(messages[-1].get("content") or ""))
        if len(seen) == 1:  # ALICE's normal work: a file in the user's project, not in the vault
            return tool_call("write_file", {"path": str(project / "app.py"), "content": "print('ok')\n"})
        return "tamam"

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    prov = FakeProvider("a", script)
    router = Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None)
    ctx = ToolContext(cwd=project, config=cfg, router=router)
    ctx.state["session_id"] = "20261215-090003"
    agent = Agent(cfg, router, all_tools(), ctx, Permissions("auto"), NullUI("y"), system_prompt="sys")
    assert kasa.attach(agent, "uygulama")
    agent.run_turn("app.py dosyasını yaz")
    assert (project / "app.py").is_file()
    reminders = [s for s in seen[2:] if "receipt" in s]
    assert len(reminders) == 1, seen  # sent back once, then the turn ends


def test_a_command_counts_as_an_edit_only_for_files_it_names_that_changed_while_it_ran(tmp_path):
    import os
    import time

    project = tmp_path / "proje"
    (project / "src").mkdir(parents=True)
    named = project / "app.py"
    quoted = project / "src" / "çok kelimeli.txt"
    globbed = project / "src" / "b.py"
    old = project / "eski.py"
    for f in (named, quoted, globbed, old):
        f.write_text("x", encoding="utf-8")
    since = time.time()
    os.utime(old, (since - 60, since - 60))  # named but not changed by the command
    os.utime(project / "src", (since - 60, since - 60))
    until = time.time()

    def changed(command):
        return {p.name for p in kasa.shell_changes(command, project, since, until)}

    assert changed("sed -i 's/a/b/' app.py eski.py") == {"app.py"}
    assert changed('cd src && echo x > "çok kelimeli.txt"') == {"çok kelimeli.txt"}
    assert changed("black src/*.py") == {"b.py"}
    assert changed("open('src/b.py', 'w').write('y')") == {"b.py"}  # run_command's python code
    assert changed("git status") == set()  # nothing named
    assert changed("cat $HOME/app.py https://x.test/app.py") == set()  # a variable or a URL is not a path


def test_a_shell_edit_in_a_project_reminds_the_agent(vault, tmp_path):
    from alice.agent import Agent, NullUI
    from alice.permissions import Permissions
    from alice.providers.router import Router
    from alice.tools import ToolContext, all_tools
    from tests.conftest import FakeProvider, make_config, tool_call

    project = tmp_path / "proje"
    project.mkdir()
    (project / "app.py").write_text("print('eski')\n", encoding="utf-8")
    seen: list[str] = []

    def script(model, messages, tools, **kw):
        seen.append(str(messages[-1].get("content") or ""))
        if len(seen) == 1:  # the edit goes through the shell, not a file tool
            return tool_call("run_command", {"python": "open('app.py', 'w').write(\"print('yeni')\\n\")"})
        return "tamam"

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    prov = FakeProvider("a", script)
    router = Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None)
    ctx = ToolContext(cwd=project, config=cfg, router=router)
    ctx.state["session_id"] = "20261215-090004"
    agent = Agent(cfg, router, all_tools(), ctx, Permissions("auto"), NullUI("y"), system_prompt="sys")
    assert kasa.attach(agent, "uygulama")
    agent.run_turn("app.py dosyasını güncelle")
    assert "yeni" in (project / "app.py").read_text(encoding="utf-8")
    reminders = [s for s in seen[2:] if "receipt" in s]
    assert len(reminders) == 1, seen


def test_a_vault_note_written_through_the_shell_reminds_like_claude_code(vault, tmp_path):
    """beyin's own Stop reads the turn's shell commands from the transcript, as it does for Claude Code (#212)."""
    from alice.agent import Agent, NullUI
    from alice.permissions import Permissions
    from alice.providers.router import Router
    from alice.tools import ToolContext, all_tools
    from tests.conftest import FakeProvider, make_config, tool_call

    note = vault / "notes" / "kabuktan-not.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    seen: list[str] = []

    def script(model, messages, tools, **kw):
        seen.append(str(messages[-1].get("content") or ""))
        if len(seen) == 1:
            return tool_call("run_command", {"python": f"open({str(note)!r}, 'w').write('# Not\\n')"})
        return "tamam"

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    prov = FakeProvider("a", script)
    router = Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None)
    ctx = ToolContext(cwd=tmp_path, config=cfg, router=router)
    ctx.state["session_id"] = "20261215-090005"
    agent = Agent(cfg, router, all_tools(), ctx, Permissions("auto"), NullUI("y"), system_prompt="sys")
    assert kasa.attach(agent, "uygulama")
    # The prompt hook starts beyin's source sync and lets a slow one run on in the background; while it writes the
    # index, the Stop hook's read of the receipts (a one-second sqlite timeout) fails and beyin fails open, with no
    # reminder (#1496). Synced first, the turn's own sync has nothing left to write.
    code, out = kasa.cli(["sync"])
    assert code == 0, out
    agent.run_turn("kasaya not yaz")
    assert note.is_file()
    reminders = [s for s in seen[2:] if "receipt" in s]
    assert len(reminders) == 1, seen
    assert not list(kasa.state_dir().rglob("*.jsonl")), "the turn's transcript is not kept"


def test_a_stop_whose_index_read_was_missed_is_asked_again(vault, monkeypatch):
    """beyin's Stop fails open when its one-second index read hits a lock (#1541); the window stays open and
    unanswered, so ALICE asks again instead of losing the reminder."""
    sid = "20261215-090006"
    folder = kasa.state_dir() / "receipt-reminders"
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(sid.encode("utf-8")).hexdigest()
    (folder / (digest + ".edited")).write_text("{}", encoding="utf-8")
    assert kasa.window_unanswered(sid)
    monkeypatch.setattr(kasa.time, "sleep", lambda s: None)
    answers = [{}, {}, {"decision": "block", "reason": "write the receipt"}]
    calls = []

    def fake_hook(event, session_id, **fields):
        calls.append(event)
        return answers.pop(0)

    monkeypatch.setattr(kasa, "hook", fake_hook)
    assert kasa.stop_reminder(kasa.stop(sid))[0] == "write the receipt"
    assert calls == ["Stop"] * 3
    # answered (.done) or no window: one call only
    (folder / (digest + ".done")).write_text("{}", encoding="utf-8")
    calls.clear()
    answers[:] = [{}]
    assert kasa.stop(sid) == {} and calls == ["Stop"]


def test_memory_page_reads_links_searches_and_saves(vault):
    (vault / "notes").mkdir(exist_ok=True)
    a = vault / "notes" / "sayfa-a.md"
    b = vault / "notes" / "sayfa-b.md"
    a.write_text("# A\n\nBkz. [[sayfa-b|B notu]] ve [[yok-boyle]]. #deneme\n", encoding="utf-8")
    b.write_text("# B\n\nB'nin metni: kiraz.\n", encoding="utf-8")
    paths = [n["path"] for n in kasa.tree()]
    assert "notes/sayfa-a.md" in paths and not any(p.startswith(".") for p in paths)
    na = kasa.read_note("notes/sayfa-a.md")
    assert [link["path"] for link in na["links"]] == ["notes/sayfa-b.md", ""]
    assert na["tags"] == ["deneme"]
    nb = kasa.read_note("notes/sayfa-b.md")
    assert nb["backlinks"][0]["path"] == "notes/sayfa-a.md"
    assert kasa.search("kiraz")[0]["path"] == "notes/sayfa-b.md"
    g = kasa.graph()
    assert {"from": "notes/sayfa-a.md", "to": "notes/sayfa-b.md"} in g["edges"]
    # saving goes through beyin's note-edit; a stale sha is a conflict and writes nothing
    r = kasa.save_note("notes/sayfa-b.md", "# B\n\nYeni metin.\n", nb["sha256"])
    assert r["status"] == "written", r
    assert b.read_text(encoding="utf-8").endswith("Yeni metin.\n")
    stale = kasa.save_note("notes/sayfa-b.md", "# B\n\nEzme.\n", nb["sha256"])
    assert stale["status"] == "conflict"
    assert "Ezme" not in b.read_text(encoding="utf-8")
    new = kasa.save_note("notes/yeni-not.md", "# Yeni\n", None)
    assert new["status"] in ("written", "created", "succeeded"), new
    assert (vault / "notes" / "yeni-not.md").is_file()
    for bad in ("../disari.md", ".claude/x.md", ""):
        with pytest.raises(ValueError):
            kasa.note_path(bad)


def test_kasa_is_off_in_the_rest_of_the_suite(monkeypatch):
    monkeypatch.setenv("ALICE_KASA", "0")
    assert not kasa.enabled({})


def test_memory_enabled_false_in_config_toml_turns_the_memory_off(monkeypatch):
    from alice.config import Config

    monkeypatch.delenv("ALICE_KASA", raising=False)
    monkeypatch.setattr(kasa, "supported", lambda: True)
    monkeypatch.setattr("alice.places.is_limited", lambda: False)
    assert not kasa.enabled(Config({"memory": {"enabled": False}}))
    assert kasa.enabled(Config({"memory": {"enabled": True}}))
    assert kasa.enabled(Config({}))  # on unless the person turns it off
    assert not kasa.enabled({"memory": {"enabled": False}})


def test_an_agent_whose_config_turns_the_memory_off_gets_no_vault(monkeypatch):
    from types import SimpleNamespace

    from alice.config import Config

    monkeypatch.delenv("ALICE_KASA", raising=False)
    monkeypatch.setattr(kasa, "supported", lambda: True)
    monkeypatch.setattr("alice.places.is_limited", lambda: False)
    monkeypatch.setattr(kasa, "protocol", lambda: "the vault's protocol")
    agent = SimpleNamespace(config=Config({"memory": {"enabled": False}}), is_child=False)
    assert kasa.attach(agent, "chat") is False
    assert not getattr(agent, "kasa", False)


def test_memory_off_also_stops_the_sync_with_the_account_and_on_starts_it_again(monkeypatch):
    from alice.config import alice_home
    from alice.sync import pc

    monkeypatch.delenv("ALICE_KASA", raising=False)
    kasa.vault_dir().mkdir(parents=True, exist_ok=True)
    file = alice_home() / "config.toml"
    file.write_text("[memory]\nenabled = false\n", encoding="utf-8")
    assert pc.memory_sync() is None
    file.write_text("[memory]\nenabled = true\n", encoding="utf-8")
    assert pc.memory_sync() is not None


def test_memory_off_takes_the_tool_away(monkeypatch):
    from types import SimpleNamespace

    from alice.config import Config
    from alice.tools import all_tools
    from alice.tools.base import ToolError

    ran: list = []
    monkeypatch.setattr(kasa, "cli", lambda argv, **kw: (ran.append(argv), (0, "written"))[1])
    off, on = Config({"memory": {"enabled": False}}), Config({})
    tool = next(t for t in all_tools(on) if t.name == "memory")
    assert "memory" not in {t.name for t in all_tools(off)}
    with pytest.raises(ToolError, match="turned the memory off"):  # a chat that has the tool already
        tool.run(SimpleNamespace(config=off, state={}), ["note-create"], "{}")
    assert ran == []
    assert tool.run(SimpleNamespace(config=on, state={}), ["note-create"], "{}").text == "written"


@pytest.mark.skipif(shutil.which("git") is None or sys.platform != "win32", reason="windows only path check")
def test_inside_only_matches_the_vault(vault):
    assert kasa.inside(vault / "x.md")
    assert not kasa.inside(vault.parent / "elsewhere.md")


def test_tags_start_with_a_letter_and_mentions_are_found(vault):
    assert kasa.tags_of("PR #32 merged, #34 closed. #rafale and #proje/alt") == ["proje/alt", "rafale"]
    (vault / "notes").mkdir(exist_ok=True)
    (vault / "notes" / "anma-hedef.md").write_text("# Hedef\n", encoding="utf-8")
    (vault / "notes" / "anma-kaynak.md").write_text("Bugun anma-hedef notunu dusundum.\n", encoding="utf-8")
    n = kasa.read_note("notes/anma-hedef.md")
    assert [m["path"] for m in n["mentions"]] == ["notes/anma-kaynak.md"]
    assert n["backlinks"] == []


def test_rename_rewrites_links_and_delete_goes_to_the_trash(vault):
    (vault / "notes").mkdir(exist_ok=True)
    (vault / "notes" / "eski-ad.md").write_text("# Eski\n", encoding="utf-8")
    (vault / "notes" / "baglayan.md").write_text("Bkz. [[eski-ad]] ve [[eski-ad#Baslik|takma]].\n", encoding="utf-8")
    r = kasa.rename_note("notes/eski-ad.md", "notes/yeni-ad")
    assert r["path"] == "notes/yeni-ad.md" and r["updated_links"] == ["notes/baglayan.md"]
    assert (vault / "notes" / "baglayan.md").read_text(encoding="utf-8") == "Bkz. [[yeni-ad]] ve [[yeni-ad#Baslik|takma]].\n"
    with pytest.raises(ValueError):
        kasa.rename_note("notes/yeni-ad.md", "notes/baglayan.md")  # never overwrites
    gone = kasa.delete_note("notes/yeni-ad.md")
    assert not (vault / "notes" / "yeni-ad.md").exists()
    assert Path(gone["trash"]).is_file()


def test_chart_data_is_read_by_path_or_by_name_within_limits(vault, monkeypatch):
    (vault / "notes" / "veri").mkdir(parents=True, exist_ok=True)
    (vault / "notes" / "veri" / "saat.csv").write_bytes("﻿ay,saat\nOcak,12\n".encode("utf-8"))
    by_path = kasa.read_data("notes/veri/saat.csv")
    assert by_path == {"path": "notes/veri/saat.csv", "text": "ay,saat\nOcak,12\n"}  # the BOM is dropped
    # Charts View writes only the file name: the first file with that name in the vault is used.
    assert kasa.read_data("saat.csv")["path"] == "notes/veri/saat.csv"
    assert kasa.read_data("baska/klasor/SAAT.csv")["path"] == "notes/veri/saat.csv"
    with pytest.raises(FileNotFoundError):
        kasa.read_data("olmayan.csv")
    for bad in ("notes/a.md", "notes/a.exe", "notes/veri/saat"):
        with pytest.raises(ValueError):
            kasa.read_data(bad)
    with pytest.raises(ValueError):
        kasa.read_data("../../disarida.csv")
    monkeypatch.setattr(kasa, "DATA_LIMIT", 10)
    with pytest.raises(ValueError, match="5 MB"):
        kasa.read_data("notes/veri/saat.csv")


def test_an_empty_note_can_be_filled_and_crlf_is_not_added(vault):
    assert kasa.save_note("notes/bos.md", "", None)["status"]
    first = kasa.read_note("notes/bos.md")
    assert kasa.save_note("notes/bos.md", "satir 1\nsatir 2\n", first["sha256"])["status"] == "written"
    assert (vault / "notes" / "bos.md").read_bytes() == b"satir 1\nsatir 2\n"
    assert kasa.save_note("notes/bos.md", "x", first["sha256"])["status"] == "conflict"


def test_night_care_knows_limits_and_undoes_its_own_writes(vault, monkeypatch):
    from alice import kasa_care
    from alice.tools import ToolContext
    from alice.tools.base import ToolError

    (vault / "notes").mkdir(exist_ok=True)
    for name in "abc":
        (vault / "notes" / f"bakim-{name}.md").write_text(f"# {name}\n\n[[olmayan-not]]\n", encoding="utf-8")
    monkeypatch.setattr(kasa_care, "findings", lambda: {"broken_links": [{"source": "notes/bakim-a.md"}]})
    ctx = ToolContext(cwd=vault, config=None)

    def edit(memory, rel, old, new):
        said = json.loads(memory.run(ctx, ["note-read", rel]).text)
        return memory.run(ctx, ["note-edit"], json.dumps({"source": rel, "expected_sha256": said["sha256"], "edits": [{"old": old, "new": new}]}))

    def careful(prompt, memory):  # an agent that fixes notes and asks one question, while others write too
        assert "at most 2 notes" in prompt
        assert not edit(memory, "notes/bakim-a.md", "[[olmayan-not]]", "duzeltildi").is_error
        (vault / "notes" / "baskasi.md").write_text("from a chat", encoding="utf-8")
        assert not memory.run(ctx, ["note-create"], json.dumps({"source": "notes/bakim-yeni.md", "text": "# Yeni\n"})).is_error
        assert not edit(memory, "notes/bakim-a.md", "duzeltildi", "iyi").is_error  # the same one again counts once
        said = json.loads(memory.run(ctx, ["note-read", "notes/bakim-a.md"]).text)
        assert not memory.run(ctx, ["note-edit", "notes/bakim-a.md"],
                              json.dumps({"sha256": said["sha256"], "old_string": "iyi", "new_string": "tamam"})).is_error
        with pytest.raises(ToolError, match="most"):
            edit(memory, "notes/bakim-b.md", "[[olmayan-not]]", "x")
        for args in (["receipt-forget", "--apply"], ["sync"], ["ingest"], ["companion-compact"], []):
            with pytest.raises(ToolError):
                memory.run(ctx, args, "{}")
        assert not memory.run(ctx, ["note-edit", "--help"]).is_error  # asking how is no write
        for bad in ("", "[]", '{"source": "../x.md"}', '{"source": 5}', '{"path": "../x.md"}'):
            with pytest.raises(ToolError):
                memory.run(ctx, ["note-edit"], bad)
        with pytest.raises(ToolError):
            memory.run(ctx, ["note-edit", "--file", "x.json"], "{}")
        return '```json\n{"summary": "Kirik baglanti duzeltildi.", "questions": ["Hangisi dogru?"]}\n```'

    cfg = type("C", (), {"data": {"memory": {"care_limit": 2}}})()
    rec = kasa_care.run(cfg, agent=careful, force=True)
    assert rec["status"] == "changed" and [(c["path"], c["kind"]) for c in rec["changes"]] == [
        ("notes/bakim-a.md", "changed"), ("notes/bakim-yeni.md", "created")]
    assert rec["questions"] == ["Hangisi dogru?"] and rec["summary"]
    assert kasa_care.for_brief()["questions"] == ["Hangisi dogru?"]
    assert kasa_care.undo(rec["id"])["restored"] == ["notes/bakim-a.md", "notes/bakim-yeni.md"]
    assert "olmayan-not" in (vault / "notes" / "bakim-a.md").read_text(encoding="utf-8")
    assert not (vault / "notes" / "bakim-yeni.md").exists() and list(kasa.trash_dir().rglob("bakim-yeni.md"))
    assert (vault / "notes" / "baskasi.md").read_text(encoding="utf-8") == "from a chat"


def test_night_care_undo_leaves_a_note_that_others_wrote_too(vault, monkeypatch):
    from alice import kasa_care

    note = vault / "notes" / "ortak.md"
    note.parent.mkdir(exist_ok=True)
    note.write_text("bir", encoding="utf-8")
    memory = kasa_care.CareMemory(kasa_care.snapshot("20261223-120000"), 8)
    note.write_text("care", encoding="utf-8")
    memory._wrote("notes/ortak.md", b"bir")
    note.write_text("care again", encoding="utf-8")
    memory._wrote("notes/ortak.md", b"a device wrote this in between")
    change = memory.changes()[0]
    assert change["shared"] and change["before"] == hashlib.sha256(b"bir").hexdigest()
    kasa_care._save([{"id": "20261223-120000", "at": 1.0, "own": True, "changes": [change]}])
    assert kasa_care.undo("20261223-120000")["skipped"] == ["notes/ortak.md"]
    assert note.read_text(encoding="utf-8") == "care again"


def test_night_care_with_nothing_to_fix_makes_no_model_call(vault, monkeypatch):
    from alice import kasa_care

    monkeypatch.setattr(kasa_care, "findings", lambda: {})
    rec = kasa_care.run(None, agent=lambda p, m: pytest.fail("no model call"), force=True)
    assert rec["status"] == "clean"
