"""A window to a side, dictated text and "where is it?", each without a model (alice/reflex/here.py)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from alice.reflex import here, instant
from alice.reflex.instant import closing_words, match_instant_command, resolvable, run_instant
from alice.safety.privacy import WindowInfo
from alice.tools.base import ToolContext, ToolError
from alice.tools.meta import Reflex
from tests.conftest import make_config

CHROME = WindowInfo("Haberler - Google Chrome", "chrome.exe", (0, 0, 800, 600), True, handle=11)
SPOTIFY = WindowInfo("Spotify Premium", "Spotify.exe", (0, 0, 800, 600), False, handle=22)

ASKS = [
    ("pencereyi sola yasla", ("window", "left", "")), ("bu pencereyi sağa al", ("window", "right", "")),
    ("Spotify'ı sağa yaslar mısın", ("window", "right", "spotify'i")), ("bunu diğer ekrana taşı", ("window", "other_screen", "")),
    ("snap chrome to the left", ("window", "left", "chrome")), ("move this to the other monitor", ("window", "other_screen", "")),
    ("şunu yaz: Yarın gelemiyorum, hastayım", ("type", "Yarın gelemiyorum, hastayım", "")), ('"Merhaba dünya" yaz', ("type", "Merhaba dünya", "")),
    ("şunu yaz yarın gelemiyorum", ("type", "yarın gelemiyorum", "")), ("type: hello", ("type", "hello", "")),
    ("kaydet nerede?", ("show", "kaydet", "")), ("Kaydet düğmesi nerede", ("show", "kaydet", "dugmesi")),
    ("where is the save button?", ("show", "save", "button")),
]
NOT_THESE = ["metni sola yasla", "bunu sola yasla", "move the image to the left", "şunu yaz ve gönder", "şunu yaz: geliyorum ve gönder", "şunu yaz",
             "bir şiir yaz", "bana mail yaz", "type hello", "downloads klasörünü göster", "bu kelime en çok hangi cümlelerde ve nerede", "şunu yaz: " + "a" * 700]


@pytest.mark.parametrize("said, want", ASKS)
def test_what_is_asked(said, want):
    plan = match_instant_command(said)
    assert plan is not None and (plan.kind, plan.arg, plan.name) == want
    assert plan.mutating is (plan.kind != "show") and plan.grows is (plan.kind == "type")


@pytest.mark.parametrize("said", NOT_THESE)
def test_what_a_model_has_to_read(said):
    plan = match_instant_command(said)
    assert plan is None or plan.kind not in ("type", "show") and plan.arg not in instant.SIDES


@pytest.fixture
def desk(monkeypatch):
    monkeypatch.setattr(instant, "_IS_WIN", True)
    monkeypatch.setattr(instant, "_windows", lambda: [CHROME, SPOTIFY])
    monkeypatch.setattr(instant, "front_window", lambda *a: CHROME)
    monkeypatch.setattr(instant, "_open_windows", lambda: [CHROME.title, SPOTIFY.title])
    monkeypatch.setattr(instant, "_start_apps", lambda: [])


@pytest.mark.parametrize("said, handle", [("pencereyi sola yasla", 11), ("Spotify'ı sola yasla", 22), ("spotifyı sola yasla", 22), ("chrome'u sola yasla", 11)])
def test_the_window_that_is_meant_moves(desk, said, handle):
    moved = []
    plan = match_instant_command(said)
    assert resolvable(plan)
    res = run_instant(plan, actions={"move": lambda h, where: moved.append((h, where)) or "it is there"})
    assert res.status == "done" and moved == [(handle, "left")] and closing_words(res.report())


def test_an_app_that_is_not_open_is_for_the_model(desk):
    assert not resolvable(match_instant_command("photoshop'u sola yasla"))


def test_nothing_is_typed_without_a_field(desk, monkeypatch):
    plan = match_instant_command("şunu yaz: merhaba")
    monkeypatch.setattr(here, "field_ready", lambda: False)
    assert not resolvable(plan)
    monkeypatch.setattr(here, "field_ready", lambda: True)
    assert resolvable(plan)
    res = run_instant(plan, actions={"type": lambda text: (_ for _ in ()).throw(ToolError("no field has the keyboard"))})
    assert res.status == "error" and not closing_words(res.report())


def _field(**kw):
    from alice.tools.typed import Focus

    return Focus(**{"name": "Mesaj", "kind": 50004, "writable": True, **kw})


@pytest.mark.parametrize("focus", [None, _field(password=True), _field(kind=50000, writable=None)])
def test_a_password_or_a_button_gets_no_text(monkeypatch, focus):
    from alice.tools import hands, typed

    monkeypatch.setattr(typed, "focus", lambda: focus)
    monkeypatch.setattr(hands, "type_out", lambda *a: pytest.fail("typed"))
    assert not here.field_ready()
    with pytest.raises(ToolError):
        here.write("merhaba")


def test_the_text_goes_out_as_one_line(monkeypatch):
    from alice.tools import hands, typed

    out = []
    monkeypatch.setattr(typed, "focus", _field)
    monkeypatch.setattr(typed, "before_caret", lambda f, n: "")
    monkeypatch.setattr(typed, "landed", lambda *a: typed.IN)
    monkeypatch.setattr(hands, "type_out", out.append)
    assert "in the field" in here.write("bir\niki") and out == ["bir iki"]
    monkeypatch.setattr(typed, "landed", lambda *a: typed.NOT_IN)
    with pytest.raises(ToolError):
        here.write("bir")


@pytest.fixture
def buttons(monkeypatch):
    from alice.tools import named

    things = [named.Thing("Kaydet", (10, 10, 60, 30), None, 50000), named.Thing("Kaydet", (15, 12, 50, 28), None, 50020),
              named.Thing("Farklı kaydet", (100, 10, 200, 30), None, 50000), named.Thing("Ankara", (10, 80, 60, 95), None, 50005),
              named.Thing("Sil", (10, 200, 60, 220), None, 50000), named.Thing("Sil", (300, 200, 360, 220), None, 50000)]
    monkeypatch.setattr(here.sys, "platform", "win32")
    monkeypatch.setattr(named, "_asks", lambda: NS(_in=lambda handle, want, edges: [t for t in things if named.called(want, t.name)]))


@pytest.mark.parametrize("name, thing, rect", [
    ("kaydet", "", (10, 10, 60, 30)), ("farkli kaydet", "dugmesi", (100, 10, 200, 30)),
    ("ankara", "", None), ("sil", "", None), ("gonder", "", None),  # a link of the page, two of them, none
])
def test_only_the_one_control_with_the_name(buttons, name, thing, rect):
    assert here.spot(name, thing, CHROME) == rect
    assert here.spot(name, thing, None) is None


def test_where_is_it_draws_and_presses_nothing_in_guide_mode_too(desk, monkeypatch, tmp_path):
    from alice.voice.on_screen import plain_args

    drawn = []
    monkeypatch.setattr(here, "spot", lambda name, thing, window: (1, 2, 3, 4))
    monkeypatch.setattr(here, "show", lambda ctx, rect, name: drawn.append((rect, name)) or f"circled '{name}' on the screen")
    ctx = ToolContext(cwd=tmp_path, config=make_config({}), state={"execution_mode": "guide"})
    assert plain_args("kaydet nerede?", ctx, ctx.config)["goal"] == "kaydet nerede?"
    assert plain_args("pencereyi sola yasla", ctx, ctx.config) is None
    out = Reflex().run(ctx, goal="kaydet nerede?", target="desktop")
    assert drawn == [((1, 2, 3, 4), "kaydet")] and closing_words(out.text) and closing_words(out.text) != closing_words("instant command (x): done: y [0 model calls]")


def test_hey_alice_needs_no_model_for_these(desk, monkeypatch, tmp_path):
    from alice.voice.on_screen import ready_step

    ctx = ToolContext(cwd=tmp_path, config=make_config({}), state={})
    agent = NS(tools={"reflex": object()}, ctx=ctx)
    assert ready_step(agent, "saat kaç")["content"].startswith("Saat ")
    step = ready_step(agent, "sesi 30 yap")
    assert step["_close"] and step["tool_calls"][0]["function"]["name"] == "reflex"
    assert ready_step(agent, "gökyüzü neden mavi") is None
    assert ready_step(NS(tools={}, ctx=ctx), "sesi 30 yap") is None and ready_step(object(), "sesi 30 yap") is None


def test_the_windows_tool_moves_them_as_well(monkeypatch):
    import sys

    from alice.tools import desktop

    moved = []
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setitem(sys.modules, "pygetwindow", NS(getAllWindows=lambda: [NS(title="Spotify Premium", _hWnd=22)]))
    monkeypatch.setattr(here, "move", lambda h, op: moved.append((h, op)) or "it is there")
    assert "it is there" in desktop.window_op("Spotify", "other_screen") and moved == [(22, "other_screen")]
