"""Instant-command fast path (issue #1357): strict matching, zero model calls, mode and safety gates."""

from __future__ import annotations

from pathlib import Path

import pytest

from alice.reflex import instant
from alice.reflex.instant import InstantPlan, match_instant_command, run_instant
from alice.telemetry.clocks import load_traces
from tests.conftest import make_config

UNAMBIGUOUS = [
    ("scroll down", ("scroll", "down")), ("Scroll up", ("scroll", "up")), ("scroll left", ("scroll", "left")),
    ("scroll right", ("scroll", "right")), ("scroll", ("scroll", "down")), ("aşağı kaydır", ("scroll", "down")),
    ("yukarı kaydır", ("scroll", "up")), ("page down", ("key", "pagedown")), ("sayfa yukarı", ("key", "pageup")),
    ("next tab", ("key", "ctrl+tab")), ("previous tab", ("key", "ctrl+shift+tab")),
    ("prev tab", ("key", "ctrl+shift+tab")), ("sonraki sekmeye geç", ("key", "ctrl+tab")),
    ("önceki sekme", ("key", "ctrl+shift+tab")), ("volume up", ("key", "volumeup")),
    ("sesi kıs", ("key", "volumedown")), ("open Notepad", ("open", "Notepad")),
    ("launch the calculator", ("open", "calculator")), ("Not Defteri'ni aç", ("open", "Not Defteri")),
    ("switch to Chrome", ("focus", "Chrome")), ("Chrome'a geç", ("focus", "Chrome")),
    ("please open Spotify", ("open", "Spotify")), ("what window is active?", ("query", "")),
    ("hangi pencere aktif", ("query", "")),
]

COMPLEX = [
    "open the report inside Notion and delete row 2", "open Notepad and type hello", "scroll down to the comments",
    "scroll down and click the first result", "close the tab with the invoice", "open the file report.pdf",
    "switch to Chrome, then search for weather", "open settings", "go to the next page and save it",
    "Not Defteri'ni aç ve 1'den 10'a kadar yaz", "Chrome'a geç sonra yeni sekme aç", "delete row 2",
    "open it", "switch to the window", "search for lofi", "open the second email from Ali in Gmail",
    "open the downloads folder and find the installer", "scroll down a bit until you see the price table",
    "focus the search box and type music", "open a very long application name here", "send it",
]


# How people really say it (#1594): polite, with small amounts, without the Turkish letters. (kind, arg, amount)
SPOKEN = [
    ("biraz aşağı kaydır", ("scroll", "down", "small")), ("aşağı kaydırır mısın", ("scroll", "down", "")),
    ("scroll down a bit", ("scroll", "down", "small")), ("asagi kaydirirmisin", ("scroll", "down", "")),
    ("Alice, sayfayı biraz aşağı kaydırabilir misin lütfen?", ("scroll", "down", "small")),
    ("could you please scroll up a little bit", ("scroll", "up", "small")), ("bi aşağı in", ("scroll", "down", "")),
    ("biraz daha yukarı", ("scroll", "up", "small")), ("çok aşağı kaydır", ("scroll", "down", "large")),
    ("biraz daha", ("again", "", "small")), ("tekrar", ("again", "", "")), ("again", ("again", "", "")),
    ("geri git", ("key", "alt+left", "")), ("geri dön", ("key", "alt+left", "")), ("go back", ("key", "alt+left", "")),
    ("sayfayı yenile", ("key", "ctrl+r", "")), ("Spotify'ı açar mısın", ("open", "Spotify", "")),
    ("bana Spotify'ı aç", ("open", "Spotify", "")), ("can you open Spotify for me", ("open", "Spotify", "")),
    ("Not Defteri'ni açar mısın?", ("open", "Not Defteri", "")), ("Chrome'a geçer misin", ("focus", "Chrome", "")),
    ("sesi biraz kıs", ("key", "volumedown", "small")), ("geri al", ("key", "ctrl+z", "")),
    ("tam ekran yap", ("key", "f11", "")), ("enter'a bas", ("key", "enter", "")), ("esc'ye bas", ("key", "escape", "")),
    ("press the enter key", ("key", "enter", "")), ("en alta in", ("key", "ctrl+end", "")),
    ("scroll to the top", ("key", "ctrl+home", "")), ("masaüstünü göster", ("window", "desktop", "")),
    ("pencereyi kapat", ("window", "close", "")), ("videoyu durdur", ("media", "pause", "")),
    ("müzik durdur", ("media", "pause", "")), ("sesi arttır", ("key", "volumeup", "")),
    ("sesi biraz arttırır mısın", ("key", "volumeup", "small")),
    ("müziği duraklatır mısın", ("media", "pause", "")), ("sonraki şarkıya geç", ("media", "next", "")),
]
# One word away from the ones above.
NEAR = [
    "bana geri dön", "geri dön bana", "bana geri döner misin", "biraz", "biraz para gönder", "biraz daha detay ver", "tekrar dene", "tekrar anlat", "bir daha söyle", "geri gel",
    "mesajı geri al", "videoyu geri al", "undo the last commit", "delete'e bas", "enter'a bas ve gönder",
    "aşağı kaydır ve ilk videoya tıkla", "aşağıdaki linke tıkla", "en alta tıkla", "en alttaki mesajı oku", "sayfayı kapat",
    "Spotify'ı kapat", "ekranı kapat", "tüm pencereleri kapat", "pencereyi kapat ve kaydet",
    "bilgisayarı yeniden başlat", "müzik aç", "bir video aç", "ışığı aç", "sesi yüzde elli artır", "Spotify'ın sesini 30 yap", "daha fazla göster",
    "go back to the inbox", "go back to Chrome", "play the next song", "videoyu tam ekran yap", "devam et", "dur", "can you",
    "scroll down until you see the price table", "geri dön ve ikinci sonucu aç",
]


@pytest.fixture(autouse=True)
def _nothing_before(monkeypatch):
    monkeypatch.setattr(instant, "_last", None)


@pytest.mark.skipif(instant._IS_MAC, reason="other keys on a Mac")
@pytest.mark.parametrize("text,want", SPOKEN)
def test_everyday_forms_are_understood(text, want):
    plan = match_instant_command(text)
    assert plan is not None and (plan.kind, plan.arg, plan.amount) == want


@pytest.mark.parametrize("text", NEAR)
def test_near_misses_go_to_the_planner(text):
    assert match_instant_command(text) is None


@pytest.mark.parametrize("text,want", UNAMBIGUOUS)
def test_unambiguous_commands_take_the_instant_path(text, want):
    plan = match_instant_command(text)
    assert plan is not None, text
    assert (plan.kind, plan.arg) == want


@pytest.mark.parametrize("text", COMPLEX)
def test_complex_or_ambiguous_requests_go_to_the_planner(text):
    assert match_instant_command(text) is None, text


def test_precision_at_least_twenty_each_way():
    assert len(UNAMBIGUOUS) >= 20 and len(COMPLEX) >= 20
    assert sum(match_instant_command(t) is not None for t, _ in UNAMBIGUOUS) == len(UNAMBIGUOUS)
    assert sum(match_instant_command(t) is None for t in COMPLEX) == len(COMPLEX)


def test_close_tab_is_irreversible_and_queries_do_not_mutate():
    close = match_instant_command("close tab")
    assert close is not None and close.irreversible and close.arg.endswith("+w")
    q = match_instant_command("which window is active")
    assert q is not None and not q.mutating


class Fake:
    def __init__(self, front: str = "Untitled - Notepad"):
        self.calls: list[tuple[str, str]] = []
        self.front = front

    def actions(self):
        return {"scroll": lambda d, _n: self.calls.append(("scroll", d)), "key": lambda k: self.calls.append(("key", k)),
                "open": lambda n: self.calls.append(("open", n)) or f"opened {n}",
                "focus": lambda n: self.calls.append(("focus", n)) or n, "active": lambda: self.front}


def test_instant_run_makes_no_model_call_and_acts_fast(tmp_path: Path):
    fake = Fake()
    res = run_instant(match_instant_command("next tab"), actions=fake.actions(), trace_dir=tmp_path, goal="next tab")
    assert res.status == "acted" and fake.calls == [("key", "ctrl+tab")] and res.llm_calls == 0
    row = load_traces(tmp_path, "instant")[-1]
    assert row["llm_calls"] == 0 and row["s1_calls"] == 0 and row["s2_calls"] == 0
    ttfa_ms = (row["t_first_action"] - row["t_request"]) * 1000
    assert ttfa_ms < 80, ttfa_ms
    assert row["steps"][0]["action"] == "key" and "0 model calls" in res.report()


def test_focus_is_verified_from_the_front_window(tmp_path: Path):
    fake = Fake(front="Google Chrome")
    res = run_instant(match_instant_command("switch to Chrome"), actions=fake.actions(), trace_dir=tmp_path)
    assert res.status == "done" and fake.calls == [("focus", "Chrome")]
    assert load_traces(tmp_path, "instant")[-1]["status"] == "verified"
    other = Fake(front="Spotify")
    res = run_instant(match_instant_command("switch to Chrome"), actions=other.actions(), trace_dir=tmp_path)
    assert res.status == "acted" and "Spotify" in res.detail


def test_guide_mode_refuses_acting_but_answers_queries(tmp_path: Path):
    fake = Fake()
    res = run_instant(match_instant_command("scroll down"), mode="guide", actions=fake.actions(), trace_dir=tmp_path)
    assert res.status == "refused" and fake.calls == []
    res = run_instant(match_instant_command("what window is active"), mode="guide", actions=fake.actions(),
                      trace_dir=tmp_path)
    assert res.status == "done" and "Untitled - Notepad" in res.detail


def test_dry_run_only_previews(tmp_path: Path):
    fake = Fake()
    res = run_instant(match_instant_command("open Notepad"), mode="dry_run", actions=fake.actions(),
                      trace_dir=tmp_path)
    assert res.status == "preview" and "open Notepad" in res.detail and fake.calls == []


def test_irreversible_goes_through_the_safety_gate(tmp_path: Path):
    fake = Fake()
    plan = match_instant_command("close tab")
    res = run_instant(plan, actions=fake.actions(), trace_dir=tmp_path)
    assert res.status == "needs_confirmation" and fake.calls == []
    res = run_instant(plan, allow_irreversible=True, actions=fake.actions(), trace_dir=tmp_path)
    assert res.status == "acted" and fake.calls == [("key", plan.arg)]


def test_title_focuses_the_window_before_keys(tmp_path: Path):
    fake = Fake()
    run_instant(match_instant_command("page down"), title="Notepad", actions=fake.actions(), trace_dir=tmp_path)
    assert fake.calls == [("focus", "Notepad"), ("key", "pagedown")]


def test_errors_are_reported_and_traced(tmp_path: Path):
    def boom(_n):
        raise RuntimeError("no such app")

    res = run_instant(match_instant_command("open Foo"), actions={"open": boom}, trace_dir=tmp_path)
    assert res.status == "error" and "no such app" in res.detail
    assert load_traces(tmp_path, "instant")[-1]["status"] == "failed"
    res = run_instant(InstantPlan("weird", "x"), actions=Fake().actions(), trace_dir=tmp_path)
    assert res.status == "error"


def test_reflex_tool_uses_the_fast_path_without_a_decision_engine(monkeypatch, tmp_path):
    from alice.tools.base import ToolContext
    from alice.tools.meta import Reflex

    fake = Fake()
    monkeypatch.setattr(instant, "_default_actions", fake.actions)
    monkeypatch.setattr(instant, "_open_windows", lambda: [])
    monkeypatch.setenv("ALICE_TRACE_DIR", str(tmp_path))
    ctx = ToolContext(cwd=tmp_path, config=make_config({"fast": ["a:m"]}))
    out = Reflex().run(ctx, goal="scroll down", target="desktop")
    assert not out.is_error and "0 model calls" in out.text and fake.calls == [("scroll", "down")]
    ctx.state["execution_mode"] = "guide"
    out = Reflex().run(ctx, goal="next tab", target="desktop")
    assert "REFUSED" in out.text and fake.calls == [("scroll", "down")]
    ctx.state["execution_mode"] = "drive"
    out = Reflex().run(ctx, goal="close tab", target="desktop")
    assert "STOPPED" in out.text and len(fake.calls) == 1


def test_reflex_tool_keeps_the_loop_for_work_with_inputs(tmp_path):
    from alice.tools.base import ToolContext, ToolError
    from alice.tools.meta import Reflex

    ctx = ToolContext(cwd=tmp_path, config=make_config({"fast": ["a:m"]}))
    with pytest.raises(ToolError):  # no decision engine: the loop path is taken (and needs one)
        Reflex().run(ctx, goal="scroll down", target="desktop", inputs={"search": "x"})


def test_open_and_switch_need_a_real_app_or_window():
    plan = match_instant_command("open Privacy")
    assert plan is not None and not instant.resolvable(plan, app_known=lambda n: False)
    assert instant.resolvable(plan, app_known=lambda n: n == "Privacy")
    focus = match_instant_command("switch to Chrome")
    assert instant.resolvable(focus, windows=["New Tab - Google Chrome"])
    assert not instant.resolvable(focus, windows=["Untitled - Notepad"])
    assert instant.resolvable(match_instant_command("scroll down"), windows=[])
    assert match_instant_command("Ayarlar'ı aç") is None  # in-app Settings: the screen agent finds it


def test_known_app_uses_path_and_open_windows(monkeypatch):
    import shutil

    monkeypatch.setattr(instant, "_open_windows", lambda: ["Spotify Premium"])
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gedit" if n == "gedit" else None)
    assert instant.known_app("gedit") and instant.known_app("Spotify") and not instant.known_app("Nonexistent")


@pytest.mark.parametrize("said, kind, app", [
    ("spotifyı aç", "open", "spotify"), ("Hesap makinesini aç", "open", "Hesap makinesi"), ("chromeu açar mısın", "open", "chrome"),
    ("discorda geç", "focus", "discord"), ("chromea geç", "focus", "chrome")])
def test_a_name_said_without_its_apostrophe(monkeypatch, tmp_path, said, kind, app):
    """Speech recognition never writes "Spotify'ı"."""
    apps = [("Spotify", "s"), ("Hesap Makinesi", "h"), ("Google Chrome", "c")]
    wins = ["#genel | Sunucu - Discord", "Yeni Sekme - Google Chrome"]
    monkeypatch.setattr(instant, "_start_apps", lambda: apps)
    monkeypatch.setattr(instant, "_open_windows", lambda: wins)
    monkeypatch.setattr(instant, "_windows", lambda: [])
    plan = match_instant_command(said)
    assert plan is not None and plan.kind == kind and instant.resolvable(plan)
    took = []
    run_instant(plan, trace_dir=tmp_path, actions={kind: took.append, "active": lambda: ""})
    assert took == [app]


def test_an_ending_is_taken_off_only_for_an_app_there_is(monkeypatch):
    monkeypatch.setattr(instant, "_start_apps", lambda: [("Kamera", "k"), ("Opera", "o")])
    monkeypatch.setattr(instant, "_open_windows", lambda: ["Kapı fiyatları - Opera", "ikinci bölüm - Opera"])
    monkeypatch.setattr(instant, "_windows", lambda: [])
    for said in ("kapıyı aç", "ikinciye geç", "mektubu aç", "diğerine geç"):
        plan = match_instant_command(said)
        assert plan is None or not instant.resolvable(plan)
    plan = match_instant_command("operaya geç")
    assert instant.resolvable(plan) and instant._as_called(plan).arg == "opera"
    assert instant._as_called(match_instant_command("opera aç")).arg == "opera"  # a name that ends in a vowel itself


# ------------------------------------------------------------------------------------------------- #1594
def _win(title, foreground=False, rect=(0, 0, 1000, 800), process=""):
    from alice.safety.privacy import WindowInfo

    return WindowInfo(title, process, rect, foreground)


def test_again_repeats_the_last_scroll_for_a_short_time_only(monkeypatch, tmp_path):
    now = [100.0]
    monkeypatch.setattr(instant.time, "monotonic", lambda: now[0])
    did = []
    acts = {"scroll": lambda d, n: did.append((d, n)), "key": lambda k: did.append(k), "focus": lambda t: t}

    def run(text):
        plan = match_instant_command(text)
        assert plan is not None and instant.resolvable(plan)
        return run_instant(plan, actions=acts, trace_dir=tmp_path)

    again = match_instant_command("biraz daha")
    assert not instant.resolvable(again)  # nothing to repeat yet
    assert run_instant(again, actions=acts, trace_dir=tmp_path).status == "error"
    run("yukarı kaydır")
    now[0] += 10
    assert "scroll up a little" in run("biraz daha").report()
    now[0] += 10  # the time counts from the last one
    run("tekrar")
    assert did == [("up", 5), ("up", 2), ("up", 2)]
    now[0] += instant.REPEAT_FOR + 1
    assert not instant.resolvable(again)
    run("sesi kıs")
    run("biraz daha")
    assert did[3:] == ["volumedown"] * 7
    run("next tab")  # something else in between: "again" would be a guess
    assert not instant.resolvable(again)


def test_a_scroll_that_failed_is_not_repeated(tmp_path):
    def boom(*_a):
        raise RuntimeError("no display")

    assert run_instant(match_instant_command("scroll down"), actions={"scroll": boom}, trace_dir=tmp_path).status == "error"
    assert instant.last_plan() is None


def test_browser_keys_need_a_browser_in_front():
    back, full = match_instant_command("geri git"), match_instant_command("tam ekran yap")
    for title in ("Inbox - Google Chrome", "Docs - Personal - Microsoft\u200b Edge", "Mozilla Firefox", "x — Mozilla Firefox",
                  "Haber - Opera", "Yeni sekme - Yandex"):
        assert instant.resolvable(back, front=_win(title)), title
    for title in ("Untitled - Notepad", "opera.py - alice - Visual Studio Code", "Spotify Premium", ""):
        assert not instant.resolvable(back, front=_win(title)), title
    assert instant.resolvable(back, front=_win("", process="Safari"))
    assert instant.resolvable(full, front=_win("Haber - Google Chrome"))
    assert not instant.resolvable(full, front=_win("Lofi - YouTube - Google Chrome"))  # there it is the player's


def test_the_window_that_is_meant_is_the_one_behind_the_bar(monkeypatch):
    monkeypatch.setattr(instant, "_IS_WIN", True)
    bar, page = _win("ALICE Live", True, (300, 700, 700, 780)), _win("Inbox - Google Chrome")
    assert instant.front_window([bar, page]) is page
    note = _win("Untitled - Notepad", True)
    assert instant.front_window([bar.__class__("ALICE Live", "", bar.rect), note, page]) is note
    monkeypatch.setattr(instant, "_IS_WIN", False)
    assert instant.front_window([page]) is None  # a list that doesn't say what is in front


@pytest.mark.parametrize("pointer, moved", [((500, 740), [(500, 400)]), ((2500, 100), [(500, 400)]), ((100, 100), [])])
def test_the_wheel_turns_over_the_window_not_over_the_bar(monkeypatch, pointer, moved):
    from alice.tools import computer

    did, moves = [], []
    pg = type("PG", (), {"scroll": lambda self, n: did.append(n), "moveTo": lambda self, x, y: moves.append((x, y))})()
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(computer, "mouse_position", lambda: pointer)
    monkeypatch.setattr(instant, "_windows", lambda: [_win("ALICE Live", False, (300, 700, 700, 780)),
                                                      _win("Inbox - Google Chrome", True)])
    monkeypatch.setattr(instant.sys, "platform", "win32")
    instant._wheel("down", 5)
    assert did == [-600] and moves == moved


def test_media_acts_only_on_what_plays(monkeypatch, tmp_path):
    pause, resume = match_instant_command("videoyu durdur"), match_instant_command("müziği devam ettir")
    playing = {"app": "Chrome", "status": "playing", "title": "Lofi"}
    monkeypatch.setattr(instant, "_playing", lambda: playing)
    assert instant.resolvable(pause) and not instant.resolvable(resume)
    playing["app"] = "Spotify"
    assert not instant.resolvable(pause)  # the music is not the video
    assert instant.resolvable(match_instant_command("müziği durdur"))
    playing["status"] = "paused"
    assert instant.resolvable(resume) and not instant.resolvable(match_instant_command("müziği durdur"))
    monkeypatch.setattr(instant, "_playing", lambda: None)
    assert not instant.resolvable(pause)
    res = run_instant(pause, actions={"media": lambda a: False}, trace_dir=tmp_path)
    assert res.status == "error"


class Asks:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def ask_confirm(self, summary, seconds, target=None):
        self.asked.append(summary)
        return self.answer


def _tool(monkeypatch, tmp_path, answer=None, behind=False, **state):
    """The reflex tool on a desktop with one window, and what it did there."""
    from types import SimpleNamespace

    from alice.safety import readiness
    from alice.tools.base import ToolContext

    did = []
    monkeypatch.setattr(instant, "_default_actions", lambda: {
        "scroll": lambda d, n, *_: did.append(("scroll", d)), "key": lambda k: did.append(("key", k)),
        "focus": lambda t: did.append(("focus", t)) or t, "active": lambda: "Notes - Notepad",
        "window": lambda t, op: did.append((op, t)) or t})
    monkeypatch.setattr(instant, "front_window", lambda *a: _win("Notes - Notepad", not behind))
    monkeypatch.setattr(readiness, "preflight", lambda *a, **k: "")
    monkeypatch.setenv("ALICE_TRACE_DIR", str(tmp_path))
    ui = Asks(answer) if answer else None
    ctx = ToolContext(cwd=tmp_path, config=make_config({"fast": ["a:m"]}))
    ctx.state.update(agent=SimpleNamespace(ui=ui), **state)
    return ctx, did, ui


def _reflex(ctx, goal):
    from alice.tools.meta import Reflex

    return Reflex().run(ctx, goal=goal, target="desktop")


def test_closing_a_window_asks_first_and_closes_the_one_that_was_in_front(monkeypatch, tmp_path):
    ctx, did, ui = _tool(monkeypatch, tmp_path, "now")
    out = _reflex(ctx, "pencereyi kapat")
    assert did == [("close", "Notes - Notepad")] and "Notes - Notepad" in ui.asked[0]
    assert instant.closing_words(out.text) == "Done."
    ctx, did, ui = _tool(monkeypatch, tmp_path, "now")
    _reflex(ctx, "sekmeyi kapat")  # the press on Confirm put the bar in front: the window first, then its key
    assert [d[0] for d in did] == ["focus", "key"] and did[0][1] == "Notes - Notepad"


@pytest.mark.parametrize("answer", ["cancel", "timeout"])
def test_a_close_that_is_not_confirmed_does_not_happen(monkeypatch, tmp_path, answer):
    ctx, did, ui = _tool(monkeypatch, tmp_path, answer)
    for goal in ("pencereyi kapat", "sekmeyi kapat"):
        out = _reflex(ctx, goal)
        assert did == [] and "Not done" in out.text and instant.closing_words(out.text) == "Okay, I left it."
    assert len(ui.asked) == 2


def test_with_no_one_to_ask_a_close_stops_as_before(monkeypatch, tmp_path):
    ctx, did, _ui = _tool(monkeypatch, tmp_path)
    out = _reflex(ctx, "pencereyi kapat")
    assert did == [] and "STOPPED" in out.text and instant.closing_words(out.text) == ""


def test_ask_before_each_step_holds_for_plain_commands(monkeypatch, tmp_path):
    ctx, did, ui = _tool(monkeypatch, tmp_path, "cancel", confirm_each=True)
    assert "SKIPPED" in _reflex(ctx, "aşağı kaydır").text and did == [] and len(ui.asked) == 1
    ctx, did, ui = _tool(monkeypatch, tmp_path, "now", confirm_each=True)
    _reflex(ctx, "aşağı kaydır")
    assert did == [("focus", "Notes - Notepad"), ("scroll", "down")]


def test_the_bar_in_front_does_not_get_the_keys(monkeypatch, tmp_path):
    ctx, did, _ui = _tool(monkeypatch, tmp_path, behind=True)
    _reflex(ctx, "enter'a bas")
    assert did == [("focus", "Notes - Notepad"), ("key", "enter")]


def test_background_mode_and_drive_turned_off_send_nothing(monkeypatch, tmp_path):
    from alice.modes.policy import BackgroundRefusalError
    from alice.tools.base import ToolError

    ctx, did, _ui = _tool(monkeypatch, tmp_path, execution_mode="background")
    with pytest.raises(BackgroundRefusalError):
        _reflex(ctx, "aşağı kaydır")
    ctx, did2, _ui = _tool(monkeypatch, tmp_path)
    ctx.config.data["drive"] = {"allow_drive_mode": False}
    with pytest.raises(ToolError, match="drive_not_allowed"):
        _reflex(ctx, "aşağı kaydır")
    assert did == did2 == []


def test_what_is_said_at_the_end():
    q = run_instant(match_instant_command("hangi pencere aktif"), actions={"active": lambda: "Notes 'a' - Notepad"})
    assert instant.closing_words(q.report()) == "The window in front is “Notes 'a' - Notepad”."
    assert instant.closing_words("RESULT: whatever") == "" and instant.closing_words("") == ""


@pytest.mark.parametrize("title, moved", [("Untitled - Notepad", [(50, 50)]), (None, [])])
def test_the_wheel_goes_to_the_window_that_was_named(monkeypatch, tmp_path, title, moved):
    from alice.tools import computer

    moves = []
    pg = type("PG", (), {"scroll": lambda self, n: None, "moveTo": lambda self, x, y: moves.append((x, y))})()
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(computer, "mouse_position", lambda: (500, 500))  # over the other window
    monkeypatch.setattr(instant, "_windows", lambda: [_win("Untitled - Notepad", True, (0, 0, 100, 100)),
                                                      _win("Inbox - Google Chrome", False, (200, 200, 900, 900))])
    run_instant(match_instant_command("scroll down"), title=title, trace_dir=tmp_path, actions={"focus": lambda t: t})
    assert moves == moved


def test_a_word_inside_another_is_not_the_window_in_front(tmp_path: Path):
    fake = Fake(front="Homework - Notepad")
    res = run_instant(InstantPlan("focus", "work", "focus work"), actions=fake.actions(), trace_dir=tmp_path)
    assert res.status == "acted"


@pytest.mark.parametrize("goal", ["volume up", "game"])
def test_stop_ends_repeated_presses(monkeypatch, tmp_path: Path, goal):
    monkeypatch.setattr(instant.time, "sleep", lambda s: None)
    done: list[str] = []
    plan = (match_instant_command(goal) if goal != "game" else InstantPlan("key", "up up left", "arrows", game=True))
    res = run_instant(plan, actions={"key": done.append, "game_key": done.append}, stopped=lambda: bool(done),
                      trace_dir=tmp_path)
    assert len(done) == 1 and res.status == "refused" and "stopped" in res.detail
