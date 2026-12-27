"""Folders, sites, Windows' own pages and searches that open without a model (alice/reflex/places.py)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from alice.reflex import instant, places
from alice.reflex.instant import match_instant_command, resolvable, run_instant
from tests.conftest import make_config

PLACES = [
    ("downloads klasörünü aç", "folder:Downloads"), ("İndirilenler'i açar mısın", "folder:Downloads"), ("indirilenleri aç", "folder:Downloads"),
    ("bana downloads klasörünü açabilir misin lütfen", "folder:Downloads"), ("open my downloads folder", "folder:Downloads"),
    ("belgeler klasörüne git", "folder:Documents"), ("show me the pictures folder", "folder:Pictures"), ("video klasörünü aç", "folder:Videos"),
    ("masaüstündeki OS klasörünü aç", "folder:Desktop/os"), ("open the OS folder on my desktop", "folder:Desktop/os"),
    ("projeler klasörünü aç", "folder:?/projeler"), ("dosya gezginini aç", "system:explorer.exe"), ("open task manager", "system:taskmgr.exe"),
    ("görev yöneticisini aç", "system:taskmgr.exe"), ("çöp kutusunu aç", "system:shell:RecycleBinFolder"),
    ("bluetooth ayarlarını aç", "system:ms-settings:bluetooth"), ("open windows settings", "system:ms-settings:"),
    ("windows ses ayarlarını aç", "system:ms-settings:sound"), ("youtube'u aç", "site:youtube"), ("youtubeu aç", "site:youtube"),
    ("YouTube'a gir", "site:youtube"), ("go to github", "site:github"), ("trendyol sitesini aç", "site:trendyol"),
    ("github.com'a gir", "url:https://github.com/"), ("open https://github.com/Viox-Development", "url:https://github.com/Viox-Development"),
    ("youtube'da lofi ara", "search:youtube:lofi"), ("youtubeda Barış Manço arar mısın", "search:youtube:Barış Manço"),
    ("youtube'u aç ve lofi hip hop ara", "search:youtube:lofi hip hop"), ("google'da hava durumu ara", "search:google:hava durumu"),
    ("search youtube for lofi", "search:youtube:lofi"), ("search for red shoes on amazon", "search:amazon:red shoes"),
]
NONE = [
    "downloads klasörünü aç ve son dosyayı bul", "bu klasörü aç", "yeni klasör aç", "klasörü aç", "open this folder", "open a new folder",
    "ayarları aç", "ses ayarlarını aç", "open settings", "open privacy settings", "bluetooth'u aç", "report.pdf aç", "main.py aç", "arşiv.zip aç",
    "example.com/setup.exe aç", "user@example.com aç", "http://example.com:8080 aç", "file:///c:/x aç", "google'da ara",
    "youtube'da lofi ara ve ilkini aç", "youtube'da bunu ara", "search youtube for lofi and play the first one", "delete the downloads folder",
    "downloads klasörünü sil", "klasördeki resmi aç", "müzik aç", "..\\gizli klasörünü aç",
]


@pytest.mark.parametrize("said, place", PLACES)
def test_a_named_place_is_recognised(said, place):
    plan = match_instant_command(said)
    assert plan is not None and (plan.kind, plan.place) == ("open", place)


@pytest.mark.parametrize("said", NONE)
def test_what_is_no_place_or_more_than_one_step_is_not(said):
    plan = match_instant_command(said)
    assert plan is None or not plan.place


def test_words_that_may_go_on_are_marked():
    assert match_instant_command("search youtube for lofi").grows and match_instant_command("volume 4").grows
    assert not match_instant_command("youtube'da lofi ara").grows and not match_instant_command("sesi 40 yap").grows


@pytest.fixture
def home(monkeypatch, tmp_path):
    for name in ("Downloads", "Desktop", "Documents"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(places, "known_dir", lambda n: tmp_path if n == "Home" else p if (p := tmp_path / n).is_dir() else None)
    monkeypatch.setattr(instant, "front_window", lambda *a: None)
    monkeypatch.setattr(instant, "_start_apps", lambda: [("GitHub Desktop", "g"), ("Netflix", "n")])
    return tmp_path


def test_a_folder_opens_with_no_model(home, tmp_path):
    opened = []
    plan = match_instant_command("downloads klasörünü aç")
    assert resolvable(plan)
    res = run_instant(plan, actions={"open": lambda t: opened.append(t) or f"opened: {t}"}, trace_dir=tmp_path)
    assert opened == [str(home / "Downloads")] and instant.closing_words(res.report()) == "Done." and res.llm_calls == 0


def test_a_folder_by_its_name_only_when_there_is_one(home):
    plan = match_instant_command("OS klasörünü aç")
    assert not resolvable(plan)
    (home / "Desktop" / "OS").mkdir()
    (home / "Desktop" / "OS notları").mkdir()
    assert places.find(plan.place) == str(home / "Desktop" / "OS")
    (home / "Documents" / "os").mkdir()
    assert not resolvable(plan) and resolvable(match_instant_command("masaüstündeki OS klasörünü aç"))
    (home / "Desktop" / "liste").write_text("x")
    assert not resolvable(match_instant_command("liste klasörünü aç"))  # a file


def test_a_place_that_is_gone_is_an_error_not_done(home, tmp_path):
    res = run_instant(match_instant_command("OS klasörünü aç"), actions={"open": lambda t: pytest.fail("opened")}, trace_dir=tmp_path)
    assert res.status == "error" and instant.closing_words(res.report()) == ""


def test_a_site_is_the_app_only_when_it_has_that_name(home):
    assert instant._target(match_instant_command("github'ı aç")) == "https://github.com/"
    assert instant._target(match_instant_command("netflix'i aç")) == "netflix"
    assert instant._target(match_instant_command("youtube'da a&b #1 ara")) == "https://www.youtube.com/results?search_query=a%26b+%231"


def test_what_is_in_front_decides(home, monkeypatch):
    youtube = match_instant_command("youtube'u aç")
    assert resolvable(youtube) and not resolvable(youtube, front=NS(title="Lofi - YouTube - Opera", handle=0))
    monkeypatch.setattr(places, "_IS_WIN", True)
    bin_ = match_instant_command("çöp kutusunu aç")
    assert resolvable(bin_) and not resolvable(bin_, front=NS(title="Gelen Kutusu - Gmail - Opera", handle=0))
    monkeypatch.setattr(places, "_choosing_a_file", lambda front: True)
    assert not resolvable(match_instant_command("downloads klasörünü aç"))
    monkeypatch.setattr(places, "_IS_WIN", False)
    assert not resolvable(bin_)


def test_windows_programs_are_opened_with_their_folder(monkeypatch):
    monkeypatch.setattr(places, "_IS_WIN", True)
    monkeypatch.setenv("SystemRoot", "W")
    assert Path(places.find("system:taskmgr.exe")) == Path("W/System32/taskmgr.exe")


@pytest.mark.parametrize("said, level", [("sesi yüzde 30 yap", 30), ("sesi 50 yap", 50), ("sesi yarıya indir", 50), ("sesi elliye getir", 50),
                                         ("sesi yüzde yirmi beş yap", 25), ("sesi 30'a kıs", 30), ("set the volume to 40%", 40), ("ses %70 yap", 70)])
def test_the_volume_goes_to_the_level_that_was_said(said, level, tmp_path):
    took = []
    res = run_instant(match_instant_command(said), actions={"volume": lambda n: took.append(n) or "ok"}, trace_dir=tmp_path)
    assert took == [level] and res.status == "acted"


def test_no_level_is_guessed():
    for said in ("sesi 10 artır", "sesi 150 yap", "Spotify'ın sesini 30 yap", "volume 300"):
        assert match_instant_command(said) is None, said


@pytest.mark.skipif(instant._IS_MAC, reason="other keys on a Mac")
def test_key_combinations_that_close_or_delete_are_left_to_the_model():
    for said, keys in (("ctrl c bas", "ctrl+c"), ("ctrl+shift+t'ye bas", "ctrl+shift+t"), ("press ctrl+f", "ctrl+f"), ("windows tuşuna bas", "win"),
                       ("kopyala", "ctrl+c"), ("yapıştır", "ctrl+v"), ("hepsini seç", "ctrl+a")):
        assert match_instant_command(said).arg == keys
    for said in ("alt f4 bas", "press alt+f4", "ctrl w bas", "a bas", "ctrl+enter bas", "bunu kopyala"):
        assert match_instant_command(said) is None, said


def _ctx(tmp_path, **state):
    from alice.tools.base import ToolContext

    ctx = ToolContext(cwd=tmp_path, config=make_config({"fast": ["a:m"]}))
    ctx.state.update(state)
    return ctx


def test_after_reading_something_from_outside_no_address_opens_by_itself(home, monkeypatch, tmp_path):
    from alice import guard
    from alice.safety import readiness
    from alice.tools.base import ToolError
    from alice.tools.meta import Reflex

    opened = []
    monkeypatch.setattr(instant, "_default_actions", lambda: {"open": lambda t: opened.append(t) or f"opened: {t}"})
    monkeypatch.setattr(readiness, "preflight", lambda *a, **k: "")
    ctx = _ctx(tmp_path)
    Reflex().run(ctx, goal="google'da kedi ara", target="desktop")
    assert opened == ["https://www.google.com/search?q=kedi"]
    guard.mark(ctx, "web_fetch")
    with pytest.raises(ToolError):  # the loop, which has no decision engine here
        Reflex().run(ctx, goal="google'da gizli not ara", target="desktop")
    Reflex().run(ctx, goal="downloads klasörünü aç", target="desktop")
    assert opened[1:] == [str(home / "Downloads")]


def test_an_ordinary_chat_begins_with_it_too(home, tmp_path):
    from alice.app.live_voice import plain_first

    chat = NS(agent=NS(tools={"reflex": object()}), ctx=_ctx(tmp_path))
    step = plain_first(chat, "downloads klasörünü aç")
    assert step["_close"] and step["tool_calls"][0]["function"]["name"] == "reflex"
    assert plain_first(chat, "aşağı kaydır") is None  # ALICE's own window is in front
    assert plain_first(chat, "downloads klasöründe ne var?") is None
    chat.ctx.state["execution_mode"] = "guide"
    assert plain_first(chat, "downloads klasörünü aç") is None
    chat.ctx.state["execution_mode"], chat.agent.tools = "drive", {}
    assert plain_first(chat, "downloads klasörünü aç") is None
