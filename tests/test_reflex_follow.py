"""Requests that lean on the one before them (alice/reflex/follow.py): what was opened, what is in front, and nothing guessed."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.reflex import follow, instant


def win(title, process="opera.exe", handle=7):
    return SimpleNamespace(title=title, process=process, handle=handle, foreground=True, rect=(0, 0, 9, 9))


@pytest.fixture
def screen(monkeypatch):
    """The window in front; a test changes `screen.front`."""
    s = SimpleNamespace(front=None)
    monkeypatch.setattr(instant, "front_window", lambda windows=None: s.front)
    monkeypatch.setattr(instant, "_windows", lambda: [s.front] if s.front else [])
    monkeypatch.setattr(instant, "_start_apps", lambda: [("Spotify", "s"), ("Discord", "d")])
    monkeypatch.setattr("alice.reflex.places._choosing_a_file", lambda front: False)
    follow.forget()
    yield s
    follow.forget()


def do(text):
    """Run it with the computer's own part left out."""
    plan = instant.match_instant_command(text)
    assert plan is not None, text
    acts = {n: (lambda *a, **k: "") for n in ("open", "volume", "key", "window", "focus", "scroll", "move")}
    res = instant.run_instant(plan, actions={**acts, "active": lambda: ""}, allow_irreversible=True)
    assert res.status in ("acted", "done"), res
    return plan


def later(monkeypatch, seconds):
    now = follow.time.monotonic()
    monkeypatch.setattr(follow, "time", SimpleNamespace(monotonic=lambda: now + seconds))


def place(text):
    plan = instant.match_instant_command(text)
    return plan.place if plan is not None else None


@pytest.mark.parametrize("said, words", [("lofi ara", "lofi"), ("Barış Manço ara", "Barış Manço"), ("bana lofi arar mısın", "lofi"),
                                         ("bir de minecraft ara", "minecraft"), ("peki kedi videoları ara", "kedi videoları"),
                                         ("search for lofi beats", "lofi beats")])
def test_a_search_after_a_site_was_opened_goes_to_that_site(screen, said, words):
    do("youtube'u aç")
    assert place(said) == f"search:youtube:{words}"


def test_the_site_in_front_is_searched_whoever_opened_it(screen):
    screen.front = win("(2) lofi - YouTube - Opera")
    assert place("kedi ara") == "search:youtube:kedi"
    screen.front = win("hava durumu - Google'da Ara - Google Chrome", "chrome.exe")
    assert place("kedi ara") == "search:google:kedi"
    screen.front = win("YouTube nedir - Vikipedi - Opera")
    assert place("kedi ara") == "search:vikipedi:kedi"


def test_a_search_with_no_site_goes_to_the_model(screen, monkeypatch):
    assert place("lofi ara") is None
    screen.front = win("Notlar - Not Defteri", "notepad.exe")
    assert place("lofi ara") is None
    screen.front = win("Gelen Kutusu - Gmail - Opera")
    assert place("lofi ara") is None
    do("youtube'u aç")
    later(monkeypatch, 30)  # they went on to something else in the meantime
    assert place("lofi ara") is None
    screen.front = win("ALICE", "python.exe")  # typed in ALICE's own window
    assert place("lofi ara") == "search:youtube:lofi"
    later(monkeypatch, 400)
    assert place("lofi ara") is None


@pytest.mark.parametrize("said", ["annemi ara", "Efe'yi ara", "bunu ara", "notlarımda lofi ara", "Spotify'da lofi ara", "bu sayfada fiyat ara",
                                  "0555 ara", "beni ara", "lofi ara ve ilkini aç", "ara"])
def test_what_is_no_search_of_that_page_is_left_alone(screen, said):
    do("youtube'u aç")
    assert not (place(said) or "").startswith("search:")


def test_the_web_needs_no_site(screen):
    assert place("internette hava durumu ara") == "search:google:hava durumu"
    assert place("search the web for lofi") == "search:google:lofi"


def test_one_more_of_the_same_search(screen):
    do("youtube'da minecraft ara")
    plan = instant.match_instant_command("bir de Roblox")
    assert (plan.place, plan.grows) == ("search:youtube:Roblox", True)
    assert place("bide roblox") == "search:youtube:roblox"
    for other in ("bir de şunu özetle", "bir de mail at", "bir de saat kaç", "bir de bana yardım et", "roblox"):
        assert place(other) is None, other


def test_one_more_app(screen):
    do("spotify'ı aç")
    for said in ("bir de Discord", "Discord'u da", "discord da"):
        plan = instant.match_instant_command(said)
        assert plan.kind == "open" and instant.resolvable(plan), said
        assert instant._as_called(plan).arg.lower() == "discord"
    assert place("bir de github") == "site:github"
    follow.forget()
    assert instant.match_instant_command("discord da") is None


def test_the_words_that_tie_it_to_the_one_before_are_no_part_of_it(screen):
    assert place("bide github'ı aç") == place("peki github'ı aç") == "site:github"
    assert instant.match_instant_command("bir de sesi kapat").kind == "key"


def test_a_number_is_the_volume_only_after_the_volume(screen, monkeypatch):
    assert instant.match_instant_command("70 yap") is None
    do("sesi 50 yap")
    assert instant.match_instant_command("70 yap").arg == "70"
    assert instant.match_instant_command("şimdi 30 olsun").arg == "30"
    do("youtube'u aç")  # what was opened in between doesn't matter
    assert instant.match_instant_command("70 yap").kind == "volume"
    later(monkeypatch, 90)
    assert instant.match_instant_command("70 yap") is None


def test_it_is_the_window_that_was_opened_while_that_one_is_in_front(screen):
    do("spotify'ı aç")
    screen.front = win("Spotify Premium", "spotify.exe")
    assert instant.match_instant_command("onu küçült").arg == "minimize"
    assert instant.match_instant_command("onu sağa yasla").arg == "right"
    shut = instant.match_instant_command("onu kapat")
    assert (shut.kind, shut.arg, shut.irreversible) == ("window", "close", True)
    screen.front = win("Ödev - Word", "winword.exe")  # another window now: it is not known what "onu" is
    assert instant.match_instant_command("onu kapat") is None


def test_it_is_the_tab_of_a_site(screen):
    do("youtube'u aç")
    screen.front = win("YouTube - Opera")
    plan = instant.match_instant_command("onu kapat")
    assert (plan.kind, plan.label, plan.irreversible) == ("key", "close tab", True)


def test_a_folder_in_the_folder_that_was_opened(screen, monkeypatch, tmp_path):
    (tmp_path / "Ödevler" / "Fizik").mkdir(parents=True)
    monkeypatch.setattr("alice.reflex.places.known_dir", lambda name: tmp_path if name == "Downloads" else None)
    do("indirilenler klasörünü aç")
    inner = do("içindeki ödevler klasörünü aç")
    assert inner.place == f"dir:{tmp_path / 'Ödevler'}" and instant.resolvable(inner)
    assert place("fizik klasörünü aç") == f"dir:{tmp_path / 'Ödevler' / 'Fizik'}"  # one deeper
    assert not (place("içindeki yok klasörünü aç") or "").startswith("dir:")
    screen.front = win("Ödevler - Dosya Gezgini", "")
    assert instant.match_instant_command("onu küçült").arg == "minimize"
    screen.front = win("Ödevler - Opera")
    assert instant.match_instant_command("onu küçült") is None


def test_open_it_again(screen, monkeypatch):
    plan = instant.match_instant_command("onu tekrar aç")
    assert plan is None or not instant.resolvable(plan)
    do("reddit'i aç")
    assert place("onu tekrar aç") == place("tekrar aç") == "site:reddit"


def test_a_named_window_is_made_small(screen):
    screen.front = win("Adsız - Not Defteri", "notepad.exe")
    plan = instant.match_instant_command("not defterini küçült")
    assert (plan.kind, plan.arg) == ("window", "minimize") and instant.resolvable(plan)
    done = []
    instant.run_instant(plan, actions={"window": lambda name, op: done.append((name, op))})
    assert done == [("Adsız - Not Defteri", "minimize")]
    for nothing_open in ("yazıyı küçült", "resmi büyüt", "spotify'ı küçült", "not defterini kapat"):
        plan = instant.match_instant_command(nothing_open)
        assert plan is None or not instant.resolvable(plan), nothing_open


def test_what_failed_is_not_what_it_is_about(screen):
    plan = instant.match_instant_command("youtube'u aç")

    def broken(target):
        raise RuntimeError("no browser")

    assert instant.run_instant(plan, actions={"open": broken}).status == "error"
    assert place("lofi ara") is None


@pytest.mark.skipif(instant.sys.platform != "win32", reason="Windows only")
def test_the_windows_of_this_computer_come_with_their_program():
    """Every one had "" there: a chat, a password manager and Spotify behind a song's name were not known."""
    from alice.reflex import observers
    from alice.safety import privacy

    known = {w.handle: w.process for w in privacy.visible_windows(fresh=True) or [] if w.process}
    seen = {w.handle: w.process for w in observers._top_windows()}
    assert all(seen[h] == known[h] for h in seen.keys() & known.keys())
