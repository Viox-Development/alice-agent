"""The short list of tools for ALICE Live (#1828), and Background mode with it. "Hey Alice" and the bar as it is are left alone."""

from __future__ import annotations

import json
import re
from contextlib import nullcontext
from types import SimpleNamespace as NS

import pytest

from alice import feature_flags
from alice.extras import media
from alice.modes import drive, own, policy
from alice.modes.background import linux, quiet
from alice.tools import builtin_tools, computer, desktop
from alice.tools.base import ToolContext, ToolError
from alice.tools.hands import Hands
from alice.voice import one_model, one_model_bar
from alice.voice.one_model_bar import BarSession, HandOver
from tests.conftest import make_config, tool_call
from tests.test_one_model import app, asks, calls, connect_bar, here, idle  # noqa: F401 - fixtures of its service

FULL = ["reflex", "windows", "browser", "youtube", "media", "spotify", "weather", "notes", "now", "web_search", "ask_user", "ui_elements", "ui_act",
        "look", "hands", "play", "sketch", "draw", "pc_sound"]
GONE = ["browser", "ui_elements", "ui_act", "youtube", "spotify", "media", "weather", "notes", "now"]
SHORT = ["reflex", "hands", "play", "sketch", "look", "pc_sound", "draw", "windows", "web_search", "ask_user"]
HAVE = {t.name: t for t in builtin_tools()}
HAVE["spotify"] = NS(name="spotify", spec=lambda: {"type": "function", "function": {"name": "spotify", "description": "Songs.", "parameters": {"type": "object", "properties": {}}}})


def config(short=False):
    return NS(data={"voice": {"live_fillers": False}, "providers": {}, "live": {"one_model": True, "short_tools": short}}, get=lambda *a: None)


def live_agent(cfg, mode="drive"):
    return NS(messages=[{"role": "system", "content": "s"}], ctx=NS(state={"execution_mode": mode}, config=cfg), ui=None, tools=HAVE, tool_specs=lambda: [],
              _enable_groups_for=lambda **k: None, router=NS(newest=lambda ref: "gemini:gemini-x-flash"))


def bar(short, mode="drive"):
    cfg = config(short)
    s = BarSession(cfg, live_agent(cfg, mode), open_mic=True)
    setup = s._setup("m")["setup"]
    return s, setup, setup["systemInstruction"]["parts"][0]["text"]


def of(setup):
    return {d["name"]: d.get("behavior") for t in setup["tools"] for d in t["functionDeclarations"]}


@pytest.fixture(autouse=True)
def background_is_on(monkeypatch):
    monkeypatch.setattr(feature_flags, "enabled", lambda name, *a: name != "stream_commands")


# ------------------------------------------------------------------ the lists
def test_the_bar_has_its_full_list_until_the_short_one_is_turned_on():
    from alice.config import default_config_dict

    assert default_config_dict()["live"]["short_tools"] is False
    s, setup, text = bar(False)
    assert list(of(setup)) == [*FULL, "hand_over", "rule", "jobs", "think"] and not s.short
    assert "`browser` for sites, `ui_act` for apps" in text and "files, mail, code, research, a long text to write.\n" in text and "Sites, videos, music" not in text


def test_the_short_list_is_these_fourteen_and_nothing_it_is_told_names_another():
    s, setup, text = bar(True)
    assert list(of(setup)) == [*SHORT, "hand_over", "rule", "jobs", "think"] and len(of(setup)) == 14 and s.short
    assert {n for n, b in of(setup).items() if b == "NON_BLOCKING"} == {"hand_over", "rule", "jobs", "think"}
    told = text + json.dumps(setup["tools"], ensure_ascii=False)
    assert not re.search(r"ui_act|ui_elements|`(browser|youtube|spotify|media|weather|notes|now)`", told)
    for what in ("a note to keep", "an exact volume", "how the user is doing", "playpause", "The weather: `web_search`"):
        assert what in text
    assert not re.search(r"\{(elsewhere|background|language)\}", text)
    assert set(FULL) - set(SHORT) == set(GONE)


@pytest.mark.parametrize("short", [False, True])
def test_a_long_job_can_be_given_away_only_while_commands_stream(short, monkeypatch):
    assert "computer_task" not in of(bar(short)[1])
    monkeypatch.setattr(feature_flags, "enabled", lambda name, *a: True)
    assert of(bar(short)[1])["computer_task"] == "BLOCKING"


@pytest.mark.parametrize("short", [False, True])
def test_hey_alice_keeps_the_tools_it_has(short, monkeypatch):
    monkeypatch.setattr("alice.voice.live.monitor_layout", lambda: "one")
    s = one_model.OneModelSession(config(short), live_agent(config(short)))
    got = of(s._setup("m")["setup"])
    assert list(one_model.VOICE_TOOLS) == [*FULL, "memory", "computer_task", "task_control"]
    assert got == {**dict.fromkeys(FULL, "BLOCKING"), "memory": None, "computer_task": None, "task_control": None, "think": None}


def test_a_kept_connection_with_the_other_list_is_not_used_again():
    s, _setup, _text = bar(True)
    row = NS(model=one_model.MARK + one_model_bar.live_models.models(s.cfg)[0], facts={"short": False})
    kept = []
    s.line = NS(take=lambda fits: kept.append(fits(row)))
    assert s._again() is None and kept == [False]
    row.facts["short"] = True
    assert s._again() is None and kept == [False, True]


# ------------------------------------------------------------------ Background
@pytest.mark.parametrize("wayland, hers, words", [(True, False, "It is off on this computer"), (False, True, "a mouse and a keyboard of your own there"),
                                                  (False, False, "You have no mouse of your own on this computer")])
def test_it_is_told_what_background_is_on_this_computer(monkeypatch, wayland, hers, words):
    monkeypatch.setattr(policy, "off_here", lambda: "Wayland" if wayland else "")
    monkeypatch.setattr(own, "wanted", lambda cfg: hers)
    _s, _setup, text = bar(True)
    assert words in text and sum(w in text for w in ("It is off on this", "a keyboard of your own there", "You have no mouse of your own")) == 1


def test_on_a_mac_the_model_is_told_whether_real_clicks_are_there(monkeypatch):
    from alice.modes.own import mac_events

    monkeypatch.setattr(policy, "off_here", lambda: "")
    monkeypatch.setattr(own, "wanted", lambda cfg: True)
    monkeypatch.setattr(one_model_bar, "sys", NS(platform="darwin"))
    s, *_ = bar(True, "background")
    said = []
    for there in (True, False):
        monkeypatch.setattr(mac_events, "there", lambda there=there: there)
        said.append(s._background())
    assert said == [one_model_bar.BACKGROUND_MENUS, one_model_bar.BACKGROUND_MAC] and "wheel" in said[1] and "right click" in said[0]


def ask(name, **args):
    return [{"name": name, "args": args}]


def test_without_a_mouse_of_her_own_a_background_job_is_the_main_models(monkeypatch):
    monkeypatch.setattr(policy, "off_here", lambda: "")
    monkeypatch.setattr(own, "hand_for", lambda ctx: None)
    monkeypatch.setattr(one_model_bar, "sys", NS(platform="linux"))
    s, *_ = bar(True, "background")
    click, page = ask("reflex", goal="x", at=[1, 2]), ask("windows", action="navigate", target="example.com")
    assert s._for_main(click) and s._for_main(ask("hands", steps=[{"do": "type", "text": "a"}])) and s._for_main(page)
    assert not s._for_main(ask("reflex", goal="durdur", keys=["playpause"])) and not s._for_main(ask("hands", steps=[{"do": "key", "keys": "volumeup volumeup"}]))
    assert not s._for_main(ask("windows", action="list")) and not s._for_main(ask("web_search", query="x")) and not s._for_main([])
    monkeypatch.setattr(one_model_bar, "sys", NS(platform="darwin"))
    assert not s._for_main(page)  # macOS opens it behind the user's window
    assert s._for_main(ask("hand_over", request="x"))
    # Not in Drive, not with the full list, not where she has her own, and not where Background is off altogether
    s.agent.ctx.state["execution_mode"] = "drive"
    assert not s._for_main(click)
    s.agent.ctx.state["execution_mode"] = "background"
    s.short = False
    assert not s._for_main(click)
    s.short = True
    monkeypatch.setattr(policy, "off_here", lambda: "Wayland")
    assert not s._for_main(click)
    monkeypatch.setattr(policy, "off_here", lambda: "")
    monkeypatch.setattr(own, "hand_for", lambda ctx: object())
    assert not s._for_main(click)


@pytest.mark.parametrize("asked_for", ["reflex", "hand_over"])
def test_after_hand_over_the_main_model_is_still_in_background_mode(app, monkeypatch, asked_for):  # noqa: F811
    """The whole way: the bar's live model gives the job up, the chat model goes on with it, and what it calls is held to the mode."""
    st, provider = app
    st.cfg.data["live"]["short_tools"] = True
    monkeypatch.setattr(policy, "off_here", lambda: "")
    monkeypatch.setattr(own, "hand_for", lambda ctx: None)
    monkeypatch.setattr(quiet, "sys", NS(platform="linux"))
    ws = connect_bar(monkeypatch, lambda m, w: asks(m) and w.say(calls("reflex", goal='"Kaydet" düğmesine tıkla', at=[500, 500]) if asked_for == "reflex"
                                                                 else calls("hand_over", request="kaydet")))
    monkeypatch.setattr(one_model.ScreenSession, "_open", lambda self: (setattr(self, "model", "one-model m"), self._setup("m"), ws)[2])
    chat = st.live_chat()
    policy.set_mode(chat.ctx, "background")
    for name in ("focus_window", "open_app", "navigate_tab", "switch_tab"):
        monkeypatch.setattr(desktop, name, lambda *a, n=name, **k: pytest.fail(f"{n}: a window came to the front"))
    monkeypatch.setattr(computer, "press_keys", lambda *a: pytest.fail("keys of the user's keyboard"))
    script = [tool_call("hands", {"steps": [{"do": "click", "points": [[500, 500]]}]}), tool_call("windows", {"action": "navigate", "target": "example.com"}),
              tool_call("windows", {"action": "focus", "title": "Notlar"}), "Bunu yapamadım."]
    seen = []

    def answer(model, messages, tools, **kw):
        if not tools:
            return "Bitti."
        seen.append(policy.current_mode(chat.ctx))
        return script.pop(0) if script else "Bitti."
    provider.script = answer
    assert st.send("şunu arka planda kaydet", sid=chat.sid)[0]
    idle(chat)
    assert seen == ["background"] * 4 and not script and chat.agent.pilot is None
    results = [m["content"] for m in chat.agent.messages if m.get("role") == "tool"]
    assert len(results) == 3 and all("background_mode_refusal" in str(r) for r in results)


def test_a_step_in_the_middle_of_a_job_is_handed_over_too(monkeypatch):
    monkeypatch.setattr(policy, "off_here", lambda: "")
    monkeypatch.setattr(own, "hand_for", lambda ctx: None)
    s, *_ = bar(True, "background")
    answered = []
    s._answer = lambda c, text, aloud=False: answered.append(text)
    s._next = lambda wait, stopped, plain=False: one_model_bar.Step(calls=ask("reflex", goal="x", at=[1, 2]))
    s.wire = NS(ws=NS(send=lambda d: None))
    s._send = lambda obj: None
    with pytest.raises(HandOver):
        s.chat([{"role": "user", "content": "kaydet"}])
    assert answered == ["the main model does it now"]


def test_under_wayland_the_refusal_says_that_background_is_off(monkeypatch):
    monkeypatch.setattr(policy, "sys", NS(platform="linux"))
    monkeypatch.setattr(own, "hand_for", lambda ctx: None)
    monkeypatch.setattr(linux, "unsupported_reason", lambda: linux.WAYLAND)
    with pytest.raises(policy.BackgroundRefusalError, match="Background mode is off in this session"):
        policy.guard(NS(state={"execution_mode": "background"}), "hands", "hands")
    monkeypatch.setattr(linux, "unsupported_reason", lambda: "")
    with pytest.raises(policy.BackgroundRefusalError, match="never moves the user's mouse"):
        policy.guard(NS(state={"execution_mode": "background"}), "hands", "hands")
    monkeypatch.setattr(linux, "unsupported_reason", lambda: linux.WAYLAND)
    with pytest.raises(policy.BackgroundRefusalError, match="Background mode is off in this session"):
        quiet.windows(NS(state={"execution_mode": "background"}), "navigate", None, "example.com")
    monkeypatch.setattr(policy, "sys", NS(platform="win32"))
    assert policy.off_here() == ""


# ------------------------------------------------------------------ the media keys
@pytest.fixture
def ctx(workdir, monkeypatch):
    monkeypatch.setattr(own, "hand_for", lambda ctx: None)
    monkeypatch.setattr(policy, "off_here", lambda: "")
    c = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    c.state["execution_mode"] = "background"
    return c


@pytest.fixture
def taps(monkeypatch):
    out = []
    monkeypatch.setattr(media, "tap", lambda name: (out.append(name), "")[1])
    return out


def test_only_a_call_that_is_nothing_but_media_keys_is_one():
    assert quiet.media_call("reflex", {"goal": "x", "keys": ["PlayPause"]}) == ["playpause"]
    assert quiet.media_call("hands", {"steps": [{"do": "key", "keys": "volumeup volumeup"}, {"do": "key", "keys": "nexttrack"}]}) == ["volumeup", "volumeup", "nexttrack"]
    for name, args in (("reflex", {"keys": ["playpause", "enter"]}), ("reflex", {"keys": ["playpause"], "at": [1, 2]}), ("reflex", {"keys": ["playpause"], "text": "a"}),
                       ("reflex", {"keys": []}), ("reflex", {}), ("hands", {"steps": []}), ("hands", {"steps": "x"}), ("hands", {"steps": [{"do": "key", "keys": "ctrl+volumeup"}]}),
                       ("hands", {"steps": [{"do": "key", "keys": "playpause"}, {"do": "click", "points": [[1, 1]]}]}), ("play", {"keys": ["playpause"]}),
                       ("hands", {"steps": [{"do": "key", "keys": "playpause", "hold": ["shift"]}]}), ("hands", {"steps": [{"do": "key", "keys": "playpause"}], "more": True})):
        assert quiet.media_call(name, args) == [], (name, args)


def test_media_keys_pass_in_background_and_nothing_else_does(ctx, taps):
    from alice.tools import pointed

    said = Hands().run(ctx, steps=[{"do": "key", "keys": "volumedown volumedown"}]).text
    assert said.startswith("done:") and taps == ["volumedown"] * 2
    assert pointed.run(ctx, "müziği durdur", keys=["playpause"]).text.startswith("done:") and taps[2:] == ["playpause"]
    with pytest.raises(policy.BackgroundRefusalError):
        Hands().run(ctx, steps=[{"do": "key", "keys": "enter"}])
    with pytest.raises(policy.BackgroundRefusalError):
        pointed.run(ctx, "x", keys=["playpause", "enter"])
    assert len(taps) == 3


def test_a_media_key_that_did_nothing_is_no_success(ctx, monkeypatch):
    said = iter(["", "playerctl is missing"])
    monkeypatch.setattr(media, "tap", lambda name: next(said))
    with pytest.raises(ToolError, match=r"nexttrack key did nothing \(playerctl is missing\); the 1 before it were pressed"):
        quiet.media_keys(ctx, "hands", ["playpause", "nexttrack"])


def test_the_media_keys_ask_first_where_every_step_does_and_only_in_background(ctx, taps, monkeypatch):
    from alice.modes import step_confirm

    monkeypatch.setattr(step_confirm, "gate", lambda *a, **k: "SKIPPED: no")
    assert quiet.media_keys(ctx, "hands", ["playpause"]).text == "SKIPPED: no" and not taps
    ctx.state["execution_mode"] = "guide"
    assert quiet.media_keys(ctx, "hands", ["playpause"]) is None
    ctx.state["execution_mode"] = "background"
    monkeypatch.setattr(feature_flags, "enabled", lambda name: False)
    assert quiet.media_keys(ctx, "hands", ["playpause"]) is None and not taps


def test_a_plain_volume_or_pause_command_passes_in_background(ctx, taps, monkeypatch):
    from alice.reflex import instant
    from alice.tools import meta

    res = meta._run_plain(ctx, instant.InstantPlan("key", "volumedown", "volume down"), "", "sesi kıs", "background", False)
    assert res.text.startswith("done:") and taps == ["volumedown"] * instant.VOLUME_PRESSES[""]
    ran = []
    monkeypatch.setattr(instant, "run_instant", lambda plan, **kw: (ran.append(plan.kind), instant.InstantResult("acted", "paused", plan))[1])
    assert meta._run_plain(ctx, instant.InstantPlan("media", "pause", "pause"), "", "müziği durdur", "background", False).status == "acted" and ran == ["media"]
    with pytest.raises(policy.BackgroundRefusalError):
        meta._run_plain(ctx, instant.InstantPlan("scroll", "down", "scroll down"), "", "aşağı kaydır", "background", False)


def test_her_own_keyboard_lets_a_media_key_through_in_background_and_no_other_system_key():
    from alice.modes.own import NotOwn

    def keys(names, *a):
        raise NotOwn(f"{names[0]} is Windows' own", system=True)
    sent = []
    hand = NS(keys=keys, borrow=None, pointer=None, rest=lambda: None, begin=lambda: None, end=lambda: None)
    with own.using(hand, None):
        done = own.pressed(["playpause"], [0xB3], None, None, lambda: sent.append(own.current()))
        assert done
        assert sent == [None]  # the real key, and only for that moment
        assert own.current() is hand
        with pytest.raises(policy.BackgroundRefusalError):
            own.pressed(["win"], [0x5B], None, None, lambda: sent.append("win"))
        with pytest.raises(policy.BackgroundRefusalError):
            own.pressed(["ctrl", "playpause"], [0x11, 0xB3], None, None, lambda: sent.append("ctrl"))
    assert sent == [None]


def test_a_media_key_never_goes_out_as_a_scan_code_or_into_a_keyboard_without_one(taps, monkeypatch):
    monkeypatch.setattr(computer, "SCANCODES", True)
    monkeypatch.setattr(computer, "_scan_codes", lambda names: pytest.fail("the scan code of play is a G"))
    monkeypatch.setattr(computer, "_pyautogui", lambda: pytest.fail("macOS and Linux have no such key there"))
    computer.press_keys_game("playpause", 0.03)
    computer.press_keys("volumeup")
    assert taps == ["playpause", "volumeup"]
    monkeypatch.setattr(media, "tap", lambda name: "didn't work")
    with pytest.raises(ToolError, match="nexttrack key: didn't work"):
        computer.press_keys("nexttrack")


# ------------------------------------------------------------------ `windows` without a window coming to the front
@pytest.fixture
def no_window_moves(monkeypatch):
    for name in ("focus_window", "open_app", "navigate_tab", "switch_tab"):
        monkeypatch.setattr(desktop, name, lambda *a, n=name, **k: pytest.fail(f"{n}: a window came to the front"))
    monkeypatch.setattr(desktop, "running_window", lambda target: "Discord - Genel" if target == "Discord" else None)


def use(ctx, **kw):
    return HAVE["windows"].run(ctx, **kw).text


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_what_would_raise_a_window_is_refused_before_anything_happens(ctx, no_window_moves, monkeypatch, platform):
    monkeypatch.setattr(quiet, "sys", NS(platform=platform))
    monkeypatch.setattr(quiet.subprocess, "run", lambda *a, **k: pytest.fail("something was started"))
    for kw in ({"action": "focus", "title": "Notlar"}, {"action": "maximize", "title": "Notlar"}, {"action": "restore", "title": "Notlar"}, {"action": "switch_tab", "target": "Gmail"}):
        with pytest.raises(policy.BackgroundRefusalError, match="Nothing was opened or moved"):
            use(ctx, **kw)
    assert "already open: Discord - Genel. It was left where it is" in use(ctx, action="open", target="Discord")
    if platform != "darwin":
        for kw in ({"action": "open", "target": "notepad"}, {"action": "open", "target": "https://example.com"}, {"action": "navigate", "target": "example.com"}):
            with pytest.raises(policy.BackgroundRefusalError):
                use(ctx, **kw)


def test_what_moves_nothing_works_as_ever(ctx, monkeypatch):
    monkeypatch.setattr(desktop, "list_windows", lambda: ["Notlar"])
    monkeypatch.setattr(desktop, "window_op", lambda title, op: title)
    assert use(ctx, action="list") == "Notlar" and use(ctx, action="minimize", title="Notlar") == "minimize: Notlar"
    monkeypatch.setattr(desktop, "running_window", lambda t: None)
    monkeypatch.setattr(desktop, "open_app", lambda t: f"downloaded: {t}")
    assert use(ctx, action="open", target="https://example.com/x.zip") == "downloaded: https://example.com/x.zip"  # without a browser
    with pytest.raises(ToolError, match="needs target"):
        use(ctx, action="navigate")
    ctx.state["execution_mode"] = "drive"
    monkeypatch.setattr(desktop, "focus_window", lambda t: t)
    assert use(ctx, action="focus", title="Notlar") == "brought to the front: Notlar"


def test_on_a_mac_a_page_opens_behind_the_users_window(ctx, no_window_moves, monkeypatch):
    ran, front = [], NS(process="TextEdit", foreground=True)
    done = NS(returncode=0, stderr="")
    monkeypatch.setattr(quiet, "sys", NS(platform="darwin"))
    monkeypatch.setattr(quiet.subprocess, "run", lambda cmd, **k: (ran.append(cmd), done)[1])
    monkeypatch.setattr("alice.safety.privacy.visible_windows", lambda fresh=False: [front])
    assert "behind their window: https://example.com" in use(ctx, action="navigate", target="example.com")
    use(ctx, action="navigate", target="mavi balık")
    use(ctx, action="open", target="Notes")
    assert ran == [["open", "-g", "https://example.com"], ["open", "-g", "https://www.google.com/search?q=mavi+bal%C4%B1k"], ["open", "-g", "-a", "Notes"]]
    done.returncode, done.stderr = 1, "Unable to find application named 'Yok'"
    with pytest.raises(policy.BackgroundRefusalError, match="Unable to find application"):
        use(ctx, action="open", target="Yok")
    front.process = "Google Chrome"
    with pytest.raises(policy.BackgroundRefusalError, match="the user is in the browser now"):
        use(ctx, action="navigate", target="example.com")
    assert len(ran) == 4
    with pytest.raises(ToolError):
        use(ctx, action="open", target="/yok/boyle/bir/dosya.txt")


class Browser:
    """A browser's window (700) beside the user's (100), driven by ALICE's own keyboard."""

    def __init__(self):
        self.shown, self.front, self.there, self.did, self.takes = "Haberler - Opera", 100, True, [], ("ctrl+t", "enter")
        self.api = NS(root=lambda h: h, alive=lambda h: self.there, foreground=lambda: self.front, title=lambda h: self.shown)

    def turn_to(self, h):
        self.did.append(("to", h))

    def press(self, keys):
        self.did.append(keys)
        if keys in self.takes:
            self.shown = "Yeni sekme - Opera" if keys == "ctrl+t" else "Örnek Alan - Opera"


@pytest.fixture
def opera(ctx, no_window_moves, monkeypatch):
    b = Browser()
    monkeypatch.setitem(__import__("sys").modules, "pygetwindow", NS(getAllWindows=lambda: [NS(title=b.shown, _hWnd=700)]))
    monkeypatch.setattr(quiet, "sys", NS(platform="win32"))
    monkeypatch.setattr(quiet, "NEW_TAB", 0.05)
    monkeypatch.setattr(quiet, "OPENED", 0.05)
    monkeypatch.setattr(own, "hand_for", lambda ctx: b)
    monkeypatch.setattr(drive, "driving", lambda ctx: nullcontext())
    monkeypatch.setattr(desktop, "browser_window_title", lambda: "Opera")
    monkeypatch.setattr(computer, "press_keys", b.press)
    monkeypatch.setattr(computer, "type_text", lambda text: b.did.append(text))
    return b


def test_on_windows_her_own_keyboard_opens_the_page_in_the_window_behind(ctx, opera):
    said = use(ctx, action="navigate", target="example.com")
    assert said == "opened in a new tab of Opera, behind the user's window: Örnek Alan - Opera"
    assert opera.did == [("to", 700), "ctrl+t", "https://example.com", "enter"]


def test_no_address_is_typed_into_a_page_that_took_no_new_tab(ctx, opera):
    opera.takes = ()
    with pytest.raises(policy.BackgroundRefusalError, match="took no new tab"):
        use(ctx, action="navigate", target="example.com")
    assert opera.did == [("to", 700), "ctrl+t", "ctrl+t"]


def test_a_browser_that_lost_the_keys_once_gets_them_again(ctx, opera, monkeypatch):
    lost = [True]
    monkeypatch.setattr(computer, "press_keys", lambda keys: opera.did.append("lost") if lost and lost.pop() else opera.press(keys))
    assert use(ctx, action="navigate", target="example.com").startswith("opened in a new tab")
    assert opera.did == [("to", 700), "lost", "ctrl+t", "https://example.com", "enter"]


def test_a_page_that_is_not_seen_to_open_is_not_said_to_be_open(ctx, opera):
    opera.takes = ("ctrl+t",)
    with pytest.raises(ToolError, match="can't be seen that the page opened"):
        use(ctx, action="open", target="https://example.com")


def test_the_page_the_user_reads_is_left_alone_and_no_browser_is_started(ctx, opera, monkeypatch):
    opera.front = 700
    with pytest.raises(policy.BackgroundRefusalError, match="the user is in Opera now"):
        use(ctx, action="navigate", target="example.com")
    opera.front, opera.there = 100, False
    with pytest.raises(policy.BackgroundRefusalError, match="no window of Opera is open"):
        use(ctx, action="navigate", target="example.com")
    monkeypatch.setattr(own, "hand_for", lambda ctx: None)
    with pytest.raises(policy.BackgroundRefusalError, match="without a mouse and keyboard of ALICE's own"):
        use(ctx, action="navigate", target="example.com")
    assert opera.did == []
