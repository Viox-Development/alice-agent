"""Tools say what really happened and what they left out."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from alice.tools import findfiles as ff
from alice import session, work
from alice.tools import patch, web
from alice.tools.base import COMPUTER, READ, ToolError
from alice.tools.home import SamsungTV
from alice.tools.worktools import Chats, Tasks


def _ctx(tmp_path):
    return SimpleNamespace(cwd=tmp_path, resolve=lambda value: tmp_path / value)


def test_a_hunk_of_only_new_lines_without_an_anchor_goes_to_the_end():
    ops = patch.parse_patch("*** Begin Patch\n*** Update File: a.py\n@@\n+last = 3\n*** End Patch")
    assert patch.apply_chunks("first = 1\nsecond = 2\n", ops[0].chunks, "a.py") == "first = 1\nsecond = 2\nlast = 3\n"


def test_new_lines_at_the_end_do_not_hide_the_lines_a_later_hunk_changes():
    ops = patch.parse_patch("*** Begin Patch\n*** Update File: a.py\n@@\n+last = 3\n@@\n-first = 1\n+first = 0\n*** End Patch")
    assert patch.apply_chunks("first = 1\nsecond = 2\n", ops[0].chunks, "a.py") == "first = 0\nsecond = 2\nlast = 3\n"


def test_tidy_counts_what_moved_and_names_what_did_not(monkeypatch, tmp_path):
    for name in ("a.pdf", "b.pdf"):
        (tmp_path / name).write_bytes(b"x")
    plan = [(tmp_path / name, tmp_path / "Belgeler" / name) for name in ("a.pdf", "b.pdf")]
    monkeypatch.setattr(ff, "tidy_plan", lambda folder=None: plan)
    real = ff.shutil.move

    def move(src, dest):
        if src.endswith("b.pdf"):
            raise PermissionError("in use")
        return real(src, dest)

    monkeypatch.setattr(ff.shutil, "move", move)
    text = ff.FindFiles().run(_ctx(tmp_path), "tidy", apply=True).text
    assert "1 files moved (Belgeler 1)" in text and "1 NOT moved" in text and "b.pdf" in text


@pytest.mark.parametrize("action", ["downloads", "search", "recent"])
def test_a_list_of_files_that_was_cut_says_so(monkeypatch, tmp_path, action):
    for i in range(25):
        (tmp_path / f"note{i}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(ff, "downloads_dir", lambda: tmp_path)
    monkeypatch.setattr(ff, "search_roots", lambda: [tmp_path])
    monkeypatch.setattr(ff, "_lnk_target", lambda lnk: tmp_path / lnk.stem)
    recent_dir = tmp_path / "Microsoft" / "Windows" / "Recent"
    recent_dir.mkdir(parents=True)
    for i in range(25):
        (recent_dir / f"note{i}.txt.lnk").write_bytes(b"")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert "of 25 matches" in ff.FindFiles().run(_ctx(tmp_path), action, "note", "metin").text


def _fetched(monkeypatch, body: str):
    seen = []
    monkeypatch.setattr(web, "cache_get", lambda key: (200, "https://a.test/", body, "", None))

    def chat(role, msgs, **kw):
        seen.append(msgs[-1]["content"])
        return SimpleNamespace(text="the answer")

    ctx = SimpleNamespace(router=SimpleNamespace(chat=chat), config=SimpleNamespace(agent={}))
    return ctx, seen


def test_an_answer_from_parts_of_a_long_page_says_so(monkeypatch):
    ctx, _ = _fetched(monkeypatch, "\n\n".join(f"Paragraph {i} about prices." for i in range(3000)))
    text = web.WebFetch().run(ctx, "https://a.test/", prompt="prices").text
    assert "the answer" in text and "only the parts" in text


def test_start_counts_with_a_prompt_too(monkeypatch):
    ctx, seen = _fetched(monkeypatch, "early " * 10 + "LATE")
    text = web.WebFetch().run(ctx, "https://a.test/", prompt="what", start=60).text
    assert "LATE" in seen[0] and "early" not in seen[0] and "from character 60" in text
    assert "past the end" in web.WebFetch().run(ctx, "https://a.test/", prompt="what", start=999).text


def _tv(monkeypatch, tmp_path, pressed):
    from alice.home import samsung

    class Remote:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def keys(self, key, times=1):
            pressed.append(key)

    monkeypatch.setattr(samsung, "info", lambda host, timeout=None: {"device": {"PowerState": "on"}})
    monkeypatch.setattr(samsung, "Remote", Remote)
    return SimpleNamespace(config=SimpleNamespace(data={"samsung_tv": {"host": "10.0.0.2"}}))


def test_tv_power_without_a_state_only_looks(monkeypatch, tmp_path):
    pressed: list[str] = []
    ctx = _tv(monkeypatch, tmp_path, pressed)
    assert "on" in SamsungTV().run(ctx, action="power").text and not pressed
    assert SamsungTV().risk_for({"action": "power"}) == READ
    assert SamsungTV().risk_for({"action": "power", "state": "off"}) == COMPUTER
    SamsungTV().run(ctx, action="power", state="toggle")
    assert pressed == ["KEY_POWER"]


def _chat_file(sid: str, texts: list[str]) -> None:
    d = session.sessions_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{sid}.json").write_text(json.dumps({"messages": [{"role": "user", "content": t} for t in texts]}),
                                   encoding="utf-8")


def test_a_chat_search_says_which_matches_it_left_out(monkeypatch):
    _chat_file("one", [f"pineapple {i}" for i in range(5)])
    search = lambda: Chats().run(SimpleNamespace(), "search", "pineapple").text  # noqa: E731
    assert "2 earlier matches in this chat" in search()
    for i in range(25):
        _chat_file(f"more{i}", ["pineapple"])
    assert "more chats were not looked at" in search()


def test_tasks_update_of_a_row_that_is_gone_is_an_error(monkeypatch):
    monkeypatch.setattr(work, "update_task", lambda sid, **f: None)
    ctx = SimpleNamespace(state={"sessions": SimpleNamespace(all_tasks=lambda done: [{"id": "t1", "title": "x"}])})
    with pytest.raises(ToolError):
        Tasks().run(ctx, "update", id="t1", goal="ship it")
