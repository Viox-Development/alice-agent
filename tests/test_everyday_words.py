"""Everyday sentences that a rule without a model took for a command (audit of Dec 28)."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from alice.modes import interject
from alice.reflex import follow, here, instant, places, play
from alice.voice import complete, stt


@pytest.fixture(autouse=True)
def fresh():
    follow.forget()
    yield
    follow.forget()


def plan(text):
    return instant.match_instant_command(text)


@pytest.mark.parametrize("text", ["sesi bir ayarla", "ses bir yap"])
def test_bir_that_softens_a_request_is_no_volume(text):
    got = plan(text)
    assert got is None or got.kind != "volume"


@pytest.mark.parametrize("text, level", [("sesi yüzde bir yap", "1"), ("sesi yirmi bir yap", "21"), ("sesi 30 yap", "30")])
def test_a_level_that_is_said_is_still_set(text, level):
    assert plan(text).arg == level


@pytest.mark.parametrize("text", ["şöyle yaz daha kibar olsun", "şunu yaz daha kibar bir dille", "şunu yaz bana mail olarak", "şunu yaz bir daha"])
def test_how_to_write_is_not_typed(text):
    got = plan(text)
    assert got is None or got.kind != "type"


@pytest.mark.parametrize("text, typed", [("şunu yaz doğum günün kutlu olsun", "doğum günün kutlu olsun"), ("şunu yaz: daha kibar olsun", "daha kibar olsun")])
def test_what_is_dictated_is_typed(text, typed):
    assert here.match(text, instant._words(text)[1]) == ("type", typed, "")


@pytest.mark.parametrize("name, title", [("çok", "Çok güzel şarkılar - YouTube"), ("özet", "Özet rapor.docx"), ("work", "Homework - Notepad"),
                                         ("work", "Workspace - Slack"), ("saat", "Saat farkı hesaplama")])
def test_an_everyday_word_names_no_window(name, title):
    assert not instant._window_named(name, [title])


def test_an_app_in_a_title_is_still_found():
    assert instant._window_named("Chrome", ["Yeni sekme - Google Chrome"])


@pytest.mark.parametrize("word, app", [("hesap", "Hesap Makinesi"), ("görev", "Görev Yöneticisi"), ("task", "Task Manager")])
def test_an_everyday_noun_opens_no_app(word, app):
    assert not instant._start_app(word, [(app, "id")])
    assert instant._start_app(app, [(app, "id")])


@pytest.mark.parametrize("text", ["doktoru ara", "müdürü ara", "taksi ara", "mehmeti bir ara", "yarın ara", "biraz ara", "kısa bir ara", "yemeğe ara"])
def test_a_call_or_a_break_is_no_search(monkeypatch, text):
    monkeypatch.setattr(follow, "_site", lambda front: "youtube")
    monkeypatch.setattr(instant, "front_window", lambda *a: None)
    assert plan(text) is None


def test_the_site_in_front_is_still_searched(monkeypatch):
    monkeypatch.setattr(follow, "_site", lambda front: "youtube")
    monkeypatch.setattr(instant, "front_window", lambda *a: None)
    assert plan("lofi ara").place == "search:youtube:lofi"


def test_a_number_is_the_volume_only_right_after_it():
    follow.note(instant.InstantPlan("key", "volumeup"))
    assert plan("70 yap").arg == "70"
    instant.forget()  # another request went to the model
    assert plan("70 yap") is None


def test_one_more_app_only_right_after_an_app():
    follow.note(instant.InstantPlan("open", "Spotify"))
    assert plan("bir de Discord").arg == "Discord"
    instant.forget()
    assert plan("bir de Discord") is None


@pytest.mark.parametrize("text", ["search youtube for lofi", "type: dear", "volume 4"])
def test_half_a_sentence_is_not_cut_off(text):
    assert complete.verdict(text) != "whole"


def test_a_whole_command_is_still_whole():
    assert complete.verdict("aşağı kaydır") == "whole"


def test_the_second_one_ends_the_job_and_a_question_does_not():
    assert interject.changes("do the second one") and interject.changes("do the blue one")
    assert not interject.changes("do you see it")


@pytest.mark.parametrize("title", ["CSS multiple columns - MDN Web Docs", "The Maze Runner - IMDb", "Columns - Notion"])
def test_a_page_is_no_game(title):
    assert not play.arrow_game(SimpleNamespace(title=title))


def test_right_now_is_no_move():
    assert play.directions("right now") == [] and play.directions("ok right") == []
    assert play.directions("right") == ["right"] and play.directions("press right now") == ["right"]


def test_a_site_said_with_the_ending_apart():
    said, low = instant._words("YouTube da lofi ara")
    assert places.match(said, low)[0] == "search:youtube:lofi"


def test_the_twins_of_known_commands():
    assert plan("ses kapat").arg == "volumemute"
    if sys.platform != "darwin":  # there Ctrl is another key than the one that copies, so it isn't guessed
        assert plan("ctrl c ye bas").arg == "ctrl+c"
    assert plan("close that window please").arg == "close"


def test_the_way_a_talk_ends_is_no_noise():
    assert not stt.is_hallucination("Tamam, teşekkürler.")
    assert stt.is_hallucination("Teşekkürler.") and stt.is_hallucination("İzlediğiniz için teşekkürler")


def test_with_the_memory_off_no_name_is_read_from_it(monkeypatch):
    from alice.voice import vocab

    monkeypatch.setattr(vocab, "_cache", None)
    monkeypatch.setattr(vocab, "_cache_off", False)
    monkeypatch.setattr(vocab, "memory_names", lambda: ["Zzyzx"])
    for other in ("project_names", "bookmark_names", "start_menu_apps"):
        monkeypatch.setattr(vocab, other, lambda *a: [])
    assert "Zzyzx" in vocab.known_names(SimpleNamespace(data={"memory": {"enabled": True}}))
    assert "Zzyzx" not in vocab.known_names(SimpleNamespace(data={"memory": {"enabled": False}}))


def test_the_local_voice_is_started_ahead_only_when_it_speaks_first():
    from alice.voice.tts import TTSRouter

    started = []
    local = SimpleNamespace(name="local", ensure_server=lambda: started.append(1))
    cloud = SimpleNamespace(name="cloud")
    for prefer in ("cloud", "local"):
        before = {t.ident for t in __import__("threading").enumerate()}
        TTSRouter(cloud, local, prefer=prefer, policy=lambda: {}).warm_up()
        for t in __import__("threading").enumerate():
            if t.ident not in before:
                t.join(5)
        assert started == ([1] if prefer == "local" else [])


@pytest.mark.parametrize("text", [
    "beni sonra ara", "beni saat beşte ara", "ahmet'i yarın ara", "bizi de ara", "istersen ara", "sakın ara", "önce ara",
    "müsait olunca ara", "eve gelince beni ara", "işin bitince ara", "10 dakika ara", "beş dakika ara", "whatsapp'tan ara",
    "search for a job later", "search for me", "search up"])
def test_a_call_or_a_break_is_not_searched(text, monkeypatch):
    monkeypatch.setattr(instant, "front_window", lambda windows=None: None)
    monkeypatch.setattr(follow, "_site", lambda front: "youtube")
    assert plan(text) is None


@pytest.mark.parametrize("text", ["lofi ara", "lofi da ara", "müşteri hizmetleri videosu ara", "search for dakika lofi"])
def test_what_is_looked_for_is_still_searched(text, monkeypatch):
    monkeypatch.setattr(instant, "front_window", lambda windows=None: None)
    monkeypatch.setattr(follow, "_site", lambda front: "youtube")
    assert plan(text).place.startswith("search:youtube:")


@pytest.mark.parametrize("text", ["search youtube for lofi and turn the volume down", "google'da lofi ara ve sesi kıs",
                                  "search youtube for lofi and send it to Sam"])
def test_a_second_job_is_not_part_of_the_search(text):
    assert places.match(*instant._words(text)) is None


@pytest.mark.parametrize("text", ["şunu yaz mı diyorsun", "şunu yaz dediğimde bekle", "şunu yaz dersem yazma"])
def test_talk_about_writing_is_not_typed(text):
    assert here.match(text, instant._words(text)[1]) is None


@pytest.mark.parametrize("text", ["turn it up", "turn it down", "aşağı yukarı"])
def test_talk_moves_nothing_in_a_game(text):
    assert play.directions(text) == []
