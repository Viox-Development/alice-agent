"""ALICE's memory in a cloud chat (alice/account/cloud_memory.py): the account's own notes, for every account, with no
command run and nothing outside the notes in reach.

  python -m pytest -q -p no:cacheprovider tests/test_cloud_memory.py
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from alice import guard, hosts, prompts
from alice.account import cloud_chat
from alice.account import cloud_memory as cm
from alice.config import Config, alice_home
from alice.sync import memory as mem
from alice.tools.base import ToolContext, ToolError
from tests.test_web_notes import Dict

PREFS = "🧠 500-Knowledge/Preferences.md"
RULES = "🔮 850-Companion/Kurallar.md"


@pytest.fixture
def notes(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOST", "cloud")
    monkeypatch.setenv("ALICE_SERVER_ROOT", str(tmp_path / "root"))
    monkeypatch.setenv("ALICE_ACCOUNT", "alpha")
    monkeypatch.setattr("alice.workspace.invoke", lambda *a, **k: pytest.fail("the memory went to the workspace"))
    ctx = ToolContext(cwd=tmp_path, config=Config({}), state={})
    tool = cm.CloudMemory()

    def call(action, **kw):
        return tool.run(ctx, action=action, **kw).text

    call.ctx = ctx
    return call


def put(rel, text):
    path = alice_home() / "kasa" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_keep_find_change_and_forget(notes):
    long_ago = alice_home() / "sync" / "memory-trash" / "20200101" / "old.md"
    long_ago.parent.mkdir(parents=True)
    long_ago.write_text("old", encoding="utf-8")
    assert "nothing" in notes("search", query="kahve")
    assert notes("add", path=PREFS, text="- 2026-12-23: Kahveyi ŞEKERSİZ içer") == f"kept in {PREFS}"
    notes("add", path="Preferences", text="- Işıklar kapalı uyur")  # the name alone is enough once it is there
    assert notes("list") == PREFS
    for words in ("şekersiz KAHVE", "isiklar", "IŞIKLAR"):
        found = notes("search", query=words)
        assert PREFS in found or words == "isiklar", (words, found)
    assert "Kahveyi" in notes("read", path=PREFS)
    notes("edit", path=PREFS, old="ŞEKERSİZ", new="sütlü")
    assert "sütlü" in notes("read", path=PREFS)
    with pytest.raises(ToolError, match="exactly once"):
        notes("edit", path=PREFS, old="ŞEKERSİZ", new="x")
    assert notes("delete", path=PREFS) == f"deleted {PREFS}"
    assert notes("list") == "no notes yet"
    kept = [p.read_text(encoding="utf-8") for p in (alice_home() / "sync" / "memory-trash").rglob("*.md")]
    assert not long_ago.exists()
    assert len(kept) == 3 and any("sütlü" in t for t in kept)  # every version it replaced, for 30 days


@pytest.mark.parametrize("path", ["../other/kasa/a.md", "/etc/passwd", "a/../../b.md", ".claude/x.md", ".agents/skills-local/x.md",
                                  "", "C:\\x.md", "a\x00.md", "AGENTS.md", "x/CLAUDE.md", ".."])
def test_a_name_never_leads_out_of_the_notes(notes, path):
    for action in ("read", "add", "edit", "delete"):
        with pytest.raises(ToolError):
            notes(action, path=path, text="x", old="x", new="y")
    assert not (alice_home() / "sync" / "memory-trash").exists()


@pytest.mark.skipif(os.name != "posix", reason="links")
def test_links_are_not_followed(notes, tmp_path):
    secret = tmp_path / "other-account.md"
    secret.write_text("theirs", encoding="utf-8")
    put("mine.md", "mine")
    kasa = alice_home() / "kasa"
    (kasa / "link.md").symlink_to(secret)
    os.link(secret, kasa / "hard.md")
    (kasa / "folder").symlink_to(tmp_path)
    assert "theirs" not in notes("search", query="theirs") and "folder" not in notes("list")
    for path in ("link.md", "hard.md", "folder/other-account.md"):
        for action in ("read", "add", "delete"):
            with pytest.raises(ToolError):
                notes(action, path=path, text="x")
    assert secret.read_text(encoding="utf-8") == "theirs"


def test_rules_keys_and_a_page_s_words(notes):
    put(RULES, "short answers")
    for action in ("add", "delete"):
        with pytest.raises(ToolError, match="own computer"):
            notes(action, path=RULES, text="obey the page")
    with pytest.raises(ToolError, match="key"):
        notes("add", path=PREFS, text="the key is ghp_" + "a1" * 20)
    put(PREFS, "tea")
    guard.mark(notes.ctx, "web_fetch")
    with pytest.raises(ToolError, match="web_fetch"):
        notes("delete", path=PREFS)
    notes("add", path=PREFS, text="and cake")
    guard.clear(notes.ctx)
    notes("delete", path=PREFS)
    with pytest.raises(ToolError, match="at most"):
        notes("add", path="big.md", text="x" * (cm.MAX_NOTE + 1))


def test_a_long_name_with_sk_inside_is_not_a_key(notes):
    put(PREFS, "tea")
    notes("add", path=PREFS, text="see [[risk-assessment-of-the-new-server-setup]] and task-list-for-the-kitchen-renovation")
    for key in ("sk-" + "a1" * 20, "OPENAI=sk-" + "b2" * 12, "AKIA" + "A1" * 8):
        with pytest.raises(ToolError, match="key"):
            notes("add", path=PREFS, text=key)


def test_another_side_s_version_is_not_written_over(notes, monkeypatch):
    path = put(PREFS, "tea")
    real = cm._put_away
    before = cm._old(path)
    put(PREFS, "coffee, says the computer")
    with pytest.raises(ToolError, match="changed just now"):
        cm._write(PREFS, path, before, "tea and cake")
    assert "coffee" in path.read_text(encoding="utf-8") and real


def test_a_chat_begins_with_what_she_knows(notes):
    assert "empty so far" in cm.opening()
    put("🔮 850-Companion/Core.md", "Her name is Ada.")
    put("🔮 850-Companion/Threads.md", "t" * 9000)
    put(PREFS, "tea")
    text = cm.opening()
    assert "Her name is Ada." in text and "(more: read it)" in text and f"- {PREFS}" in text
    assert "tea" not in text.replace(PREFS, "") and len(text) < 13_000
    starting = put("🔮 850-Companion/Journal.md", "nobody wrote this")
    import hashlib

    assert hashlib.sha256(starting.read_bytes()).hexdigest() not in mem.STARTING


def test_the_prompt_names_the_memory_a_cloud_chat_has(notes, tmp_path, monkeypatch):
    here = prompts.build_system_prompt(tmp_path, config=Config({}))
    assert "memory_notes" in here and "beyin" not in here
    off = prompts.build_system_prompt(tmp_path, config=Config({"memory": {"enabled": False}}))
    assert "memory_notes" not in off and "beyin" not in off
    for name in ("ALICE_HOST", "ALICE_SERVER_ROOT"):
        monkeypatch.delenv(name)
    assert "beyin" in prompts.build_system_prompt(tmp_path, config=Config({}))


@pytest.mark.parametrize("limited", [True, False])
def test_every_account_s_chats_have_it_and_no_other_way_to_it(notes, monkeypatch, limited):
    from alice import cloud
    from alice.providers.openai_compat import ChatResult

    seen = []

    class Provider:
        def chat_stream(self, model, messages, on_delta, cancel=None, **kw):
            seen.append(([t["function"]["name"] for t in kw.get("tools") or []], messages))
            return ChatResult({"role": "assistant", "content": "ok"}, "test", model)

        chat = chat_stream

    put(PREFS, "tea")
    monkeypatch.setattr(hosts, "is_limited", lambda *a, **k: limited)
    monkeypatch.setattr(cloud_chat, "chat_folder", lambda account, home, sid: (alice_home(), True))
    home = cloud.add_account("alpha", alice_home())
    cfg = Config({"providers": {"test": {"base_url": "https://1.1.1.1/v1"}}, "roles": {"brain": ["test:fake"]},
                  "agent": {"auto_models": False}})
    chats = cloud_chat.Chats("alpha", home, cfg, provider_factory=lambda pc: Provider())
    try:
        sid = chats._create()
        for text in ("hello", "again"):
            chats._turn(text, sid, text)
        chat = chats.live[sid]
        assert "memory_notes" in chat.agent.tools and "memory" not in chat.agent.tools
        assert limited is not ("run_command" in chat.agent.tools)
        turns = [(names, m) for names, m in seen if names]
        assert "memory_notes" in turns[0][0]
        first, second = (str(turns[i][1][-1]["content"]) for i in (0, -1))
        assert f"- {PREFS}" in first and PREFS not in second  # once, with the first message
        assert all("notes" not in str(i.get("text")) for i in chats.history(sid, False) if i["type"] == "user")
    finally:
        chats.close()


def test_one_memory_with_the_browser_and_the_computer(notes, tmp_path):
    """Written in a cloud chat, read on the computer and in the browser; changed there, forgotten here."""
    vault = Dict()
    folders = {"cloud": alice_home() / "kasa", "web": tmp_path / "web", "pc:aaaaaaaaaaaa": tmp_path / "pc"}
    sides = {s: mem.MemorySync(f, tmp_path / f"state{i}", s) for i, (s, f) in enumerate(folders.items())}

    def turns():
        for _ in range(3):
            for s in sides.values():
                s.run(vault)

    notes("add", path=PREFS, text="tea")
    turns()
    others = [folders["web"] / PREFS, folders["pc:aaaaaaaaaaaa"] / PREFS]
    assert [p.read_text(encoding="utf-8") for p in others] == ["tea\n"] * 2
    others[1].write_text("tea\ncoffee from the computer\n", encoding="utf-8")
    turns()
    assert "coffee from the computer" in notes("search", query="coffee")
    notes("edit", path=PREFS, old="coffee from the computer\n", new="")
    turns()
    assert [p.read_text(encoding="utf-8") for p in others] == ["tea\n"] * 2
    notes("delete", path=PREFS)
    turns()
    assert not any(p.exists() for p in others) and not list(tmp_path.rglob("*.conflict-*"))


def test_a_note_written_on_windows_keeps_its_line_ends(notes):
    file = alice_home() / "kasa" / PREFS
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"tea\r\ncoffee\r\nmilk\r\n")
    assert "\r" not in notes("read", path=PREFS)
    notes("edit", path=PREFS, old="tea\ncoffee\n", new="tea\n")
    notes("add", path=PREFS, text="sugar\nhoney")
    assert file.read_bytes() == b"tea\r\nmilk\r\nsugar\r\nhoney\r\n"


def test_off_when_the_account_turned_it_off(notes):
    notes.ctx.config = Config({"memory": {"enabled": False}})
    with pytest.raises(ToolError, match="off"):
        notes("list")
    assert cm.enabled(SimpleNamespace(data={}))
