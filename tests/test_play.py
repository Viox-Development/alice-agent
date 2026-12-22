"""Directions said while a game is in front become arrow keys (#1674)."""

from __future__ import annotations

import pytest

from alice.reflex import instant, play
from alice.safety.privacy import WindowInfo
from alice.voice.complete import verdict


def _win(title: str) -> WindowInfo:
    return WindowInfo(title, "", (0, 0, 1000, 800), foreground=True)


@pytest.fixture(autouse=True)
def _clean():
    play.forget()
    yield
    play.forget()


@pytest.fixture
def front(monkeypatch):
    def put(title: str) -> None:
        monkeypatch.setattr(instant, "front_window", lambda *a: _win(title))
    return put


@pytest.mark.parametrize("said, ways", [
    ("Aşağı kaydır.", "down"), ("Sola kaydır.", "left"), ("Bir daha sağa kaydır.", "right"), ("sağa", "right"),
    ("SAĞA", "right"), ("asagi", "down"), ("yukarı çıkar mısın", "up"), ("yukarı kaydırır mısın", "up"),
    ("sola, sonra yukarı", "left up"), ("Aşağı kaydır. Sola kaydır. Aşağı kaydır. Sağa kaydır.", "down left down right"),
    ("iki kere sola", "left left"), ("sola iki kere", "left left"), ("3 kere sağa sonra aşağı", "right right right down"),
    ("swipe left", "left"), ("go up and then right", "up right"), ("press the down arrow key", "down"),
    ("sağ ok tuşuna bas", "right"), ("tamam şimdi yukarı", "up"),
    ("could you go left please", "left"),
])
def test_a_sentence_of_directions(said, ways):
    assert " ".join(play.directions(said)) == ways


@pytest.mark.parametrize("said", [
    "", "merhaba", "sağa tıkla", "sağdaki videoya tıkla", "yukarıda ne yazıyor", "sola ve", "aşağı kaydır ve ilkini aç",
    "sağa kaydırma", "don't go left", "sesi yukarı", "sayfayı aşağı kaydır", "bir daha", "oyna", "kaydır", "two",
    "sola " * 13, "up to you", "geri git",
])
def test_anything_else_is_not_a_move(said):
    assert play.directions(said) == []


@pytest.mark.parametrize("title", [
    "2048 - Google Chrome", "2048", "Play 2048 Online - Microsoft Edge", "play2048.co - Mozilla Firefox", "2048.io",
    "Tetris", "Snake - Opera", "Yılan Oyunu - Google Chrome", "2048 | 1.284 puan - Google Chrome",
])
def test_a_game_in_front(title):
    assert play.arrow_game(_win(title))


@pytest.mark.parametrize("title", [
    "", "Gelen Kutusu - Google Chrome", "2048 nasıl oynanır - YouTube - Google Chrome", "2048 - Google Search - Google Chrome",
    "2048 (video game) - Wikipedia - Google Chrome", "snake.py - Visual Studio Code", "gabrielecirulli/2048 - GitHub",
    "tetris.txt - Notepad", "Rapor 12048 - Word",
])
def test_a_page_about_a_game_is_no_game(title):
    assert not play.arrow_game(_win(title))


def test_in_a_game_down_is_a_key_and_elsewhere_it_scrolls(front):
    front("2048 - Google Chrome")
    plan = instant.match_instant_command("aşağı kaydır")
    assert (plan.kind, plan.arg, plan.game) == ("key", "down", True) and instant.resolvable(plan)
    front("Gelen Kutusu - Google Chrome")
    plan = instant.match_instant_command("aşağı kaydır")
    assert (plan.kind, plan.arg, plan.game) == ("scroll", "down", False)
    assert instant.match_instant_command("sağa") is None


def test_the_window_is_only_looked_at_for_directions(monkeypatch):
    monkeypatch.setattr(instant, "front_window", lambda *a: pytest.fail("looked at the windows"))
    assert instant.match_instant_command("sonraki sekme").arg == "ctrl+tab"


def test_the_moves_are_sent_in_order_and_once_more(front, tmp_path):
    front("2048")
    sent: list[str] = []
    acts = {"game_key": sent.append, "scroll": lambda *a: pytest.fail("scrolled")}
    res = instant.run_instant(instant.match_instant_command("sola, sonra iki kere yukarı"), actions=acts, trace_dir=tmp_path)
    assert res.status == "acted" and sent == ["left", "up", "up"] and res.llm_calls == 0
    again = instant.match_instant_command("bir daha")
    assert again.kind == "again" and instant.resolvable(again)
    instant.run_instant(again, actions=acts, trace_dir=tmp_path)
    assert sent == ["left", "up", "up"] * 2
    instant.forget()


@pytest.mark.parametrize("mode, status", [("guide", "refused"), ("preview", "preview")])
def test_guide_and_preview_send_no_key(front, tmp_path, mode, status):
    front("2048")
    res = instant.run_instant(instant.match_instant_command("sağa"), mode=mode, trace_dir=tmp_path,
                              actions={"game_key": lambda k: pytest.fail("sent a key")})
    assert res.status == status


def test_a_window_alice_has_just_played_counts_as_a_game(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(play.time, "monotonic", lambda: now[0])
    page = _win("Elma Topla - skor 120 - Google Chrome")
    play.played(page.title, ["down", "down", "enter"])
    assert not play.arrow_game(page)  # only along: that is a list or a text
    play.played(page.title, ["left"])
    assert play.arrow_game(page) and play.arrow_game(_win("Elma Topla - skor 480 - Google Chrome"))
    assert not play.arrow_game(_win("Başka sayfa - Google Chrome"))
    now[0] += play.PLAYED_FOR + 1
    assert not play.arrow_game(page)


def test_one_direction_in_a_game_needs_no_longer_wait(front):
    front("2048")
    assert verdict("sola") == "whole" and verdict("sola ve") == "open"
    front("Not Defteri")
    assert verdict("sola") == ""


def test_hands_tells_which_window_she_plays(front):
    from alice.tools import hands

    front("Elma Topla - Google Chrome")
    hands._played(["ctrl+z", "enter"])
    assert instant.match_instant_command("aşağı kaydır").kind == "scroll"
    hands._played(["down", "left"])
    assert instant.match_instant_command("aşağı kaydır").game
