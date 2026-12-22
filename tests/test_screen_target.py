"""One plain click on something the user can see: what they mean, found by rules (alice/reflex/target.py), through the
screen agent and through both live voice backends. The screens are modelled on what UI Automation and OCR report for
these apps; nothing here touches a real window."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from alice.decider import Answer, Decision
from alice.reflex import observers
from alice.reflex.agent import ScreenAgent
from alice.reflex.perceive import Item, Screen
from alice.reflex.target import on_screen_request, parse, resolve, same_word
from alice.tools import desktop
from alice.tools.base import ToolResult
from alice.tools.meta import Reflex, reflex_verdict
from alice.voice import latency, on_screen
from alice.voice.live import LiveSession
from alice.voice.live_chatgpt import RealtimeSession


def ax(n, role, label, rect, **kw):
    return Item(f"i{n}", "ax", role, label[:80], rect, ref=n, full=label if len(label) > 80 else "", **kw)


def ocr(n, text, rect):
    return Item(f"i{n}", "ocr", "text", text, rect)


LONG = "Rafale M nasıl uçar? Uçak gemisinden kalkış, iniş ve kokpitten görüntülerle bütün anlatım (4K) 12 dakika, 34 saniye"


def youtube_home(n_videos=3):
    """Browser tabs, the page's own menu and a row of videos: a picture with a length badge, the title under it."""
    items = [ax(1, "TabItem", "YouTube", (0.0, 0.0, 0.1, 0.03)), ax(2, "TabItem", "Videolar - Drive", (0.1, 0.0, 0.2, 0.03)),
             ax(3, "Edit", "Ara", (0.3, 0.06, 0.6, 0.1), editable=True, value="video"),
             ax(4, "Hyperlink", "Ana sayfa", (0.0, 0.12, 0.1, 0.16)), ax(5, "Hyperlink", "Videolarınız", (0.0, 0.2, 0.1, 0.24))]
    titles = [LONG, "Typhoon vs Rafale 8 dakika, 2 saniye", "Kokpit turu 21 dakika"]
    for k in range(n_videos):
        x = 0.15 + 0.28 * k
        items += [ax(10 + 3 * k, "Hyperlink", "küçük resim", (x, 0.2, x + 0.25, 0.45)),
                  ocr(11 + 3 * k, f"{12 + k}:34", (x + 0.21, 0.42, x + 0.24, 0.44)),
                  ax(12 + 3 * k, "Hyperlink", titles[k], (x, 0.46, x + 0.25, 0.5))]
    return Screen("YouTube - Chrome", "desktop", items)


def youtube_watch(button="Oynat (k)"):
    return Screen("Rafale - YouTube", "desktop", [
        ax(1, "Button", button, (0.02, 0.7, 0.05, 0.74)), ax(2, "Slider", "Ses", (0.08, 0.7, 0.12, 0.74)),
        ax(3, "Button", "Tam ekran (f)", (0.6, 0.7, 0.63, 0.74)), ocr(4, "3:21 / 12:34", (0.13, 0.7, 0.2, 0.74)),
        ax(5, "Hyperlink", "Typhoon vs Rafale 8 dakika, 2 saniye", (0.7, 0.1, 0.95, 0.2)),
        ax(6, "Hyperlink", "Kokpit turu 21 dakika", (0.7, 0.25, 0.95, 0.35))])


# ------------------------------------------------------------------------------------------------- the words
@pytest.mark.parametrize(("said", "want"), [
    ("ekrandaki videoya tıkla", {"kind": "video", "name": ()}),
    ("sağdaki videoya tıklar mısın", {"kind": "video", "side": "right"}),
    ("YouTube'daki üçüncü videoya tıkla", {"kind": "video", "ordinal": 3, "place": ("youtube",)}),
    ("3. videoya tıkla", {"kind": "video", "ordinal": 3}),
    ("ekrandaki Impossible şarkısına tıkla", {"kind": "song", "name": ("impossible",)}),
    ("Discord'daki genel kanalına tıkla", {"name": ("genel",), "sort": ("kanalina",), "place": ("discord",)}),
    ("Oynat düğmesine bas", {"kind": "button", "name": ("oynat",)}),
    ("click the Open button", {"kind": "button", "name": ("open",)}),
    ('click "Search or start a new chat"', {"exact": "search or start a new chat"}),
    ("Videolar sekmesine tıkla", {"kind": "tab", "name": ("videolar",)}),
    ("şuna tıkla", {"points": True, "name": ()}),
    ("Dosya'ya tıkla", {"name": ("dosya",)}),
    ("click the last link", {"kind": "link", "ordinal": -1}),
])
def test_a_click_request_is_read(said, want):
    spec = parse(said)
    assert spec is not None and {k: getattr(spec, k) for k in want} == want


@pytest.mark.parametrize("said", [
    "arama kutusuna lofi yaz", "Kaydet'e bas ve pencereyi kapat", "dosyaya çift tıkla", "sağ tıkla", "enter tuşuna bas",
    "aşağı kaydır", "hiçbir düğmeye basma", "hava nasıl", "", "tıkla", "click Save, then close it",
    "pick a tech", "bir video aç", "play a song"])
def test_anything_but_one_plain_click_is_left_to_the_screen_agent(said):
    assert parse(said) is None


@pytest.mark.parametrize(("said", "yes"), [
    ("ekrandaki videoya tıkla", True), ("şu videoyu aç", True), ("click that link", True), ("sağdaki resme tıkla", True),
    ("YouTube'da Coldplay videosu aç", False), ("bana bir video aç", False), ("şu videoyu YouTube'da ara", False),
    ("Spotify'ı aç", False), ("ekranda ne yazıyor", False)])
def test_only_words_about_the_screen_count_as_on_the_screen(said, yes):
    assert on_screen_request(said) is yes


@pytest.mark.parametrize(("said", "shown", "yes"), [
    ("ayarlari", "ayarlar", True), ("kitabi", "kitap", True), ("imposible", "impossible", True),
    ("settings", "set", False), ("gorsel", "gorev", False), ("2024", "2025", False)])
def test_words_match_through_suffixes_and_a_misheard_letter(said, shown, yes):
    assert same_word(said, shown) is yes


# ------------------------------------------------------------------------------------------------- the screen
def test_the_only_video_is_clicked_not_the_videos_tab():
    """The item list's order put "Videolar" and the search box holding "video" first; the video itself has no word of
    the request on it."""
    m = resolve(parse("ekrandaki videoya tıkla"), youtube_home(1))
    assert m.status == "clear" and m.item.full == LONG


def test_several_videos_and_nothing_that_says_which_is_a_question():
    m = resolve(parse("ekrandaki videoya tıkla"), youtube_home())
    assert m.status == "which" and m.item is None
    assert [i.label[:7] for i in m.candidates] == ["Rafale ", "Typhoon", "Kokpit "]  # a picture and its title: one video


@pytest.mark.parametrize(("said", "label"), [
    ("ikinci videoya tıkla", "Typhoon"), ("son videoyu aç", "Kokpit"), ("soldaki videoya tıkla", "Rafale"),
    ("Typhoon videosuna tıkla", "Typhoon"), ("click the third video", "Kokpit")])
def test_position_or_name_picks_the_video(said, label):
    m = resolve(parse(said), youtube_home())
    assert m.status == "clear" and m.item.label.startswith(label)


def test_the_pointer_says_which_video():
    m = resolve(parse("şu videoya tıkla"), youtube_home(), pointer=(0.5, 0.48))
    assert m.status == "clear" and m.item.label.startswith("Typhoon")


def test_the_open_video_is_the_video_on_the_screen():
    m = resolve(parse("ekrandaki videoya tıkla"), youtube_watch())
    assert m.status == "clear" and m.item.label == "Oynat (k)"
    assert resolve(parse("ikinci videoya tıkla"), youtube_watch()).item.label.startswith("Kokpit")


def test_play_does_not_pause_a_playing_video():
    assert resolve(parse("videoyu oynat"), youtube_watch("Duraklat (k)")).status == "already"
    assert resolve(parse("videoyu oynat"), youtube_watch()).status == "clear"


def test_message_times_are_not_videos():
    chat = Screen("WhatsApp", "desktop", [ax(1, "ListItem", "Ahmet geldim 5 dakika önce", (0, 0.1, 0.3, 0.2)),
                                          ocr(2, "21:35", (0.25, 0.17, 0.29, 0.19)), ocr(3, "Tamam görüşürüz", (0.4, 0.2, 0.6, 0.24))])
    assert resolve(parse("ekrandaki videoya tıkla"), chat).status == "none"


def test_ocr_alone_finds_a_video_on_a_video_site():
    page = Screen("Twitch - Opera", "desktop", [ocr(1, "1:02:33", (0.3, 0.4, 0.35, 0.42)),
                                                ocr(2, "Rafale ile ilk uçuş", (0.1, 0.45, 0.3, 0.48)), ocr(3, "Takip et", (0.8, 0.1, 0.9, 0.12))])
    assert resolve(parse("videoya tıkla"), page).item.label == "Rafale ile ilk uçuş"


def test_a_name_prefers_the_whole_label_and_never_the_search_box():
    s = Screen("Editör", "desktop", [ax(1, "Edit", "Ara", (0, 0, 0.3, 0.05), value="Kaydet", editable=True),
                                     ax(2, "Button", "Farklı Kaydet", (0.1, 0.9, 0.2, 0.95)), ax(3, "Button", "Kaydet", (0.3, 0.9, 0.4, 0.95)),
                                     ocr(4, "Kaydet", (0.31, 0.91, 0.39, 0.94))])
    m = resolve(parse("Kaydet'e bas"), s)
    assert m.status == "clear" and m.item.key == "i3"
    assert resolve(parse("farklı kaydet düğmesine tıkla"), s).item.key == "i2"
    assert resolve(parse("yazdır düğmesine tıkla"), s).status == "none"


def test_a_target_past_the_decision_engines_list_is_found():
    s = youtube_home(1)
    s.items, s.rest = s.items[:3], s.items[3:]
    assert resolve(parse("ekrandaki videoya tıkla"), s).item.full == LONG


def test_a_list_entry_is_not_opened_with_a_single_click():
    s = Screen("Belgeler", "desktop", [ax(1, "ListItem", "Rafale", (0.1, 0.1, 0.4, 0.15))])
    assert resolve(parse("Rafale klasörünü aç"), s).status == "none"
    assert resolve(parse("Rafale klasörüne tıkla"), s).status == "clear"


def test_this_is_what_the_pointer_is_on():
    s = youtube_home()
    assert resolve(parse("şuna tıkla"), s, pointer=(0.05, 0.14)).item.label == "Ana sayfa"
    assert resolve(parse("buraya tıkla"), s, pointer=(0.95, 0.95)).item.center == pytest.approx((0.95, 0.95))
    assert resolve(parse("şuna tıkla"), s).status == "none"


# ------------------------------------------------------------------------------------------------- the screen agent
class Obs:
    kind = "desktop"

    def __init__(self, screen, works=1, image=False):
        self.s, self.works, self.acts, self.reads = screen, works, [], 0
        self.image = image

    def screen(self, goal=""):
        self.reads += 1
        done = self.works and len(self.acts) >= self.works
        return Screen("sonra" if done else self.s.title, "desktop", [] if done else list(self.s.items), rest=self.s.rest)

    def act(self, action, item=None, text="", keys="", drop=None):
        self.acts.append((action, item.label if item else ""))

    def act_escalated(self, action, item, text=""):
        self.acts.append(("mouse " + action, item.label))


class Never:
    """No model may be asked for what the rules can do."""

    supports_images = False

    def decide(self, *a, **kw):
        raise AssertionError("the decision engine was asked")


def no_translation(goal):
    raise AssertionError("the goal was translated")


def test_a_clear_target_is_clicked_with_no_model_call(tmp_path):
    obs = Obs(youtube_home(1))
    agent = ScreenAgent(obs, Never(), translate=no_translation, settle=0, trace_path=tmp_path / "t.jsonl")
    res = agent.run("ekrandaki videoya tıkla")
    assert res.status == "done" and obs.acts == [("click", LONG[:80])]
    assert agent.timing["how"] == "rules" and "t_act" in agent.timing
    assert json.loads((tmp_path / "t.jsonl").read_text(encoding="utf-8").splitlines()[0])["how"] == "rules"


def test_nothing_is_clicked_when_several_things_fit():
    obs = Obs(youtube_home())
    res = ScreenAgent(obs, Never(), settle=0).run("ekrandaki videoya tıkla")
    assert res.status == "needs_choice" and obs.acts == [] and "Typhoon" in res.reason
    assert "which one" in reflex_verdict("needs_choice")


def test_a_click_that_did_nothing_is_made_once_more_with_the_mouse_then_reported():
    obs = Obs(youtube_home(1), works=2)
    assert ScreenAgent(obs, Never(), settle=0).run("videoya tıkla").status == "done"
    assert [a for a, _l in obs.acts] == ["click", "mouse click"]
    obs = Obs(youtube_home(1), works=0)
    res = ScreenAgent(obs, Never(), settle=0).run("videoya tıkla")
    assert res.status == "needs_help" and "nothing changed" in res.reason and len(obs.acts) == 2


def test_the_mouse_is_not_tried_where_the_mode_forbids_it():
    obs = Obs(youtube_home(1), works=0)
    agent = ScreenAgent(obs, Never(), settle=0)
    agent.execution_mode = "background"
    agent.run("videoya tıkla")
    assert obs.acts == [("click", LONG[:80])]


def test_the_safety_gate_still_stops_a_named_button_but_not_a_video_title():
    form = Screen("Mail", "desktop", [ax(1, "Button", "Gönder", (0.1, 0.1, 0.2, 0.2))])
    obs = Obs(form)
    assert ScreenAgent(obs, Never(), settle=0).run("Gönder düğmesine bas").status == "needs_confirmation"
    assert obs.acts == []
    video = Screen("YouTube", "desktop", [ax(1, "Hyperlink", "Arabamı satın almadan önce izle, abone ol 3 dakika", (0.1, 0.1, 0.4, 0.3))])
    assert ScreenAgent(Obs(video), Never(), settle=0).run("videoya tıkla").status == "done"


class Torn:
    supports_images = False

    def __init__(self, *probs):
        self.probs = probs

    def decide(self, state, questions, images=None):
        keys = list(state["items"])
        p = dict(zip(keys, self.probs, strict=False))
        best = max(p, key=p.get)
        out = {"action": Answer("choice", "click", 0.9, {"click": 0.9}), "done": Answer("noul", 0.0, 1.0),
               "missing": Answer("noul", 0.0, 1.0), "key": Answer("choice", "enter", 1.0),
               "item": Answer("choice", best, p[best], p), "drop": Answer("choice", keys[0], 1.0)}
        return Decision({k: v for k, v in out.items() if k in questions}, "jev", 0.1)


def test_a_torn_decision_engine_is_a_question_not_a_click():
    s = Screen("x", "desktop", [ax(1, "Button", "Alfa", (0, 0, 0.1, 0.1)), ax(2, "Button", "Beta", (0.5, 0, 0.6, 0.1)),
                                ax(3, "Button", "Gama", (0.8, 0, 0.9, 0.1))])
    obs = Obs(s)
    res = ScreenAgent(obs, Torn(0.4, 0.35, 0.25), settle=0).run("tercihler düğmesine tıkla")
    assert res.status == "needs_choice" and obs.acts == [] and "Alfa" in res.reason and "Beta" in res.reason
    obs = Obs(s)
    assert ScreenAgent(obs, Torn(0.8, 0.1, 0.1), settle=0).run("tercihler düğmesine tıkla").status == "clicked"


def test_the_goal_is_translated_while_the_screen_is_read():
    started, order = threading.Event(), []

    def translate(goal):
        started.set()
        time.sleep(0.05)
        order.append("translated")
        return "open the preferences and look"

    class Slow(Obs):
        def screen(self, goal=""):
            assert self.reads or started.wait(2)  # the translation is already running when the first read starts
            order.append("read")
            return super().screen(goal)

    ScreenAgent(Slow(youtube_home(1)), Torn(0.9, 0.1), translate=translate, settle=0).run("tercihleri aç ve şuna bak", max_steps=1)
    assert order[:2] == ["read", "translated"]


# ------------------------------------------------------------------------------------------------- other windows
def win(title, rect):
    return NS(title=title, rect=rect, process="", foreground=False)


def test_windows_the_user_can_see_without_alices_own_and_the_covered_ones():
    wins = [win("ALICE Live", (800, 900, 1400, 1000)), win("", (0, 0, 3000, 1000)), win("War Thunder", (0, 0, 1500, 1000)),
            win("Not Defteri", (100, 100, 900, 800)), win("YouTube - Chrome", (1500, 0, 3000, 1000)), win("Program Manager", (0, 0, 3000, 1000))]
    assert [w.title for w in observers.user_windows(wins)] == ["War Thunder", "YouTube - Chrome"]


def test_the_video_on_the_other_monitor_is_found_and_the_front_windows_elements_are_kept():
    ctx = NS(state={"ui_elems": {1: "front"}, "ui_items": {}})
    pages = {"Discord": Screen("Discord", "desktop", [ax(1, "ListItem", "genel", (0, 0, 0.1, 0.1))]), "YouTube - Chrome": youtube_home(1)}

    class Look:
        def __init__(self, _ctx, title, _goal):
            self.title = title

        def screen(self, _goal):
            ctx.state["ui_elems"] = {1: self.title}
            return pages[self.title]

        def pointer(self):
            return None

    wins = [win("Discord", (0, 0, 1000, 1000)), win("YouTube - Chrome", (1000, 0, 2000, 1000))]
    obs, scr, m = observers.look_elsewhere(ctx, parse("ekrandaki videoya tıkla"), "g", windows=wins, observe=Look)
    assert m.item.full == LONG and obs.quiet is False and ctx.state["ui_elems"] == {1: "YouTube - Chrome"}
    ctx.state["ui_elems"] = {1: "front"}
    assert observers.look_elsewhere(ctx, parse("yazdır düğmesine tıkla"), "g", windows=wins, observe=Look) is None
    assert ctx.state["ui_elems"] == {1: "front"}

    front = Obs(pages["Discord"])
    other = Obs(youtube_home(1))
    agent = ScreenAgent(front, Never(), settle=0)
    agent.elsewhere = lambda spec, goal: (other, other.s, resolve(spec, other.s))
    assert agent.run("ekrandaki videoya tıkla").status == "done" and front.acts == [] and other.acts


def test_the_bar_is_never_the_screen(monkeypatch):
    monkeypatch.setattr(observers, "foreground_title", lambda: "ALICE Live")
    monkeypatch.setattr(observers, "user_windows", lambda windows=None: [win("YouTube - Chrome", (0, 0, 1, 1))])
    assert observers.DesktopObserver(NS(state={}, config=None), None, "ekrandaki videoya tıkla").title == "YouTube - Chrome"


# ------------------------------------------------------------------------------------------------- read ahead
def test_a_screen_read_ahead_is_used_once_and_only_while_fresh(monkeypatch):
    obs = observers.DesktopObserver(NS(state={}, config=None), None, "")
    reads = []
    monkeypatch.setattr(obs, "_read", lambda: reads.append(1) or ("T", [ax(1, "Button", "Kaydet", (0, 0, 1, 1))], [], None, None))
    monkeypatch.setattr(observers, "focused_control", lambda: "")
    obs.prepare()
    assert obs.ready and obs.screen("Kaydet'e bas").items[0].label == "Kaydet" and obs.warm and len(reads) == 1
    obs.screen()
    assert not obs.warm and len(reads) == 2
    obs.prepare()
    monkeypatch.setattr(observers, "foreground_title", lambda: "başka pencere")
    assert not obs.ready  # another window came to the front since


# ------------------------------------------------------------------------------------------------- live voice
class VoiceAgent:
    def __init__(self, result="RESULT: goal done."):
        self.messages, self.ui, self.ctx = [{"role": "system", "content": "s"}], NS(), NS(state={})
        self.tools = {"reflex": Reflex(), "youtube": NS(spec=lambda: {"function": {"name": "youtube", "description": "d"}},
                                                         risk_for=lambda a: "computer")}
        self.ran, self.result = [], result

    def _enable_groups_for(self, *a, **kw):
        pass

    def _execute_calls(self, calls):
        self.ran += [(c["function"]["name"], json.loads(c["function"]["arguments"])) for c in calls]
        self.ctx.state["screen_timing"] = {"t_act": time.monotonic(), "read_ms": 400, "pick_ms": 2, "act_ms": 30, "how": "rules"}
        return [ToolResult(self.result)]


def realtime(agent, **voice):
    cfg = NS(data={"voice": {"mode": "live", **voice}, "providers": {}})
    return RealtimeSession(cfg, agent, connect=lambda *a: None)


def fn(name, **args):
    return {"id": "c", "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


def test_chatgpt_realtime_can_click_on_the_screen_even_with_an_old_tool_list():
    """The reported bug: with no tool that clicks, "ekrandaki videoya tıkla" became a YouTube search."""
    agent = VoiceAgent()
    s = realtime(agent, live_realtime_tools=["youtube", "media", "windows"])
    names = [t["name"] for t in s._tool_specs()]
    assert "on_screen" in names and "reflex" not in names
    assert "ALREADY on their screen" in s._instructions()
    s._run_tool(fn("on_screen", goal="ekrandaki ikinci videoya tıkla"))
    assert agent.ran == [("reflex", {"goal": "ekrandaki ikinci videoya tıkla", "target": "desktop", "max_steps": 8})]
    assert s._run_tool(fn("on_screen")).is_error


@pytest.mark.parametrize(("name", "args"), [("youtube", {"action": "play", "query": "video"}), ("think", {"request": "videoya tıkla"}),
                                            ("windows", {"action": "navigate", "target": "youtube.com"})])
def test_chatgpt_realtime_wrong_tool_becomes_the_click(name, args):
    agent = VoiceAgent()
    s = realtime(agent)
    s._new_words(time.monotonic())
    threading.Timer(0.05, lambda: (s._turn.update(words="Ekrandaki videoya tıkla."), s._turn["heard"].set())).start()
    s._run_tool(fn(name, **args))  # the transcript comes a moment after the call
    assert [(n, a["goal"], a["target"]) for n, a in agent.ran] == [("reflex", "Ekrandaki videoya tıkla.", "desktop")]
    assert s._instead(name, json.dumps(args)) is None  # once: the model's second try is its own


def test_chatgpt_realtime_keeps_a_right_call():
    agent = VoiceAgent()
    s = realtime(agent)
    s._turn.update(words="YouTube'da Coldplay videosu aç")
    s._run_tool(fn("youtube", action="play", query="Coldplay"))
    s._turn.update(words="şu videoya tıkla")
    s._run_tool(fn("youtube", action="seek", at=60))
    assert [n for n, _a in agent.ran] == ["youtube", "youtube"]


def gemini(agent):
    s = LiveSession(NS(data={"voice": {}, "providers": {}}), agent)
    s._late_filler = None
    s._new_turn()
    return s


@pytest.mark.parametrize(("name", "args"), [
    ("youtube", {"action": "play", "query": "video"}), ("browser", {"action": "goto", "url": "youtube.com"}),
    ("computer_task", {"goal": "x"}), ("reflex", {"goal": "ekrandaki videoya tıkla", "target": "browser"})])
def test_gemini_live_clicks_the_screen_the_user_sees(name, args):
    agent, sent = VoiceAgent(), []
    s = gemini(agent)
    s._turn["user"] = "ekrandaki videoya tıkla"
    s._run_call(NS(send=lambda m: sent.append(json.loads(m))), {"id": "1", "name": name, "args": args})
    assert [(n, a["target"]) for n, a in agent.ran] == [("reflex", "desktop")]
    answer = sent[-1]["toolResponse"]["functionResponses"][0]
    assert answer["name"] == name and "goal done" in answer["response"]["result"]


def test_the_screen_is_read_while_the_model_is_still_answering(monkeypatch):
    seen = []
    monkeypatch.setattr(on_screen, "prepare", lambda ctx: seen.append(ctx) or ToolResult(""))
    for s in (realtime(VoiceAgent()), gemini(VoiceAgent())):
        seen.clear()
        ask = (lambda s=s: s._prepare_screen()) if isinstance(s, RealtimeSession) else (lambda s=s: s._prepare_screen("şuna tıkla"))
        ask()
        ask()
        end = time.monotonic() + 2
        while not seen and time.monotonic() < end:
            time.sleep(0.01)
        assert seen == [s.agent.ctx]
    quiet = gemini(VoiceAgent())
    quiet._prepare_screen("hava nasıl")
    assert quiet._tools_q is None  # nothing is read for anything else


def test_each_stage_is_measured():
    ctx = NS(state={"screen_timing": {"t_act": 12.5, "read_ms": 400, "pick_ms": 2, "act_ms": 30, "how": "rules"}})
    line = on_screen.record(ctx, 10.0, 11.0, "m")
    assert line.startswith("screen action 2.5 s after the user stopped: model 1.0 s")
    row = latency.load()[-1]
    assert (row["kind"], row["s"], row["think_s"], row["read_s"], row["how"]) == ("screen", 2.5, 1.0, 0.4, "rules")
    assert "of that: model 1.0 s, reading the screen 0.4 s" in latency.summary()
    assert on_screen.record(ctx, 10.0, 11.0) == ""  # used once


# ------------------------------------------------------------------------------------------------- browser tabs
class Tab:
    def __init__(self, name, front, works=True):
        self.name, self.front, self.works = name, front, works

    def select(self):
        if self.works:
            self.front["t"] = f"{self.name} - Chrome"


def test_a_site_that_is_not_open_is_known_at_once(monkeypatch):
    front = {"t": "Gmail - Chrome"}
    tabs = [Tab("Gmail", front), Tab("(3) YouTube", front)]
    monkeypatch.setattr(desktop, "focus_window", lambda t: t)
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    monkeypatch.setattr(desktop, "active_title", lambda: front["t"])
    monkeypatch.setattr(desktop, "browser_tabs", lambda title: [(t.name, t) for t in tabs])
    monkeypatch.setattr("alice.tools.computer.press_keys", lambda k: pytest.fail("went through the tabs"))
    assert desktop.switch_tab("github", "Chrome") is None
    assert desktop.switch_tab("youtube", "Chrome") == "(3) YouTube - Chrome"


def test_an_unreadable_tab_list_goes_through_the_tabs(monkeypatch):
    pressed, front = [], {"t": "Gmail - Chrome"}
    monkeypatch.setattr(desktop, "focus_window", lambda t: t)
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    monkeypatch.setattr(desktop, "active_title", lambda: front["t"])

    def press(k):
        pressed.append(k)
        front["t"] = "YouTube - Chrome"

    monkeypatch.setattr("alice.tools.computer.press_keys", press)
    monkeypatch.setattr(desktop, "browser_tabs", lambda title: [("Sekme arama", Tab("x", front))])  # not the tabs
    assert desktop.switch_tab("youtube", "Chrome") == "YouTube - Chrome" and pressed == ["ctrl+tab"]


def test_reflex_works_on_the_users_window_when_the_browser_is_alices_own(monkeypatch):
    made = []

    class Fake:
        kind = "desktop"

        def __init__(self, ctx, title, goal, echoes=()):
            made.append(title)

        def screen(self, goal=""):
            return Screen("YouTube", "desktop", youtube_home().items, image=Image.new("RGB", (10, 10)))

    monkeypatch.setattr(observers, "DesktopObserver", Fake)
    monkeypatch.setattr(observers, "BrowserObserver", lambda *a: pytest.fail("ALICE's own browser"))
    monkeypatch.setattr("alice.modes.policy.guard", lambda *a, **kw: None)
    ctx = NS(state={"builtin_browser": lambda: None}, config=NS(agent={}, data={}), decider=Never(), router=NS(), emit=lambda s: None)
    out = Reflex().run(ctx, "ekrandaki videoya tıkla", "browser")
    assert made == [None] and "which one" in out.text


# ------------------------------------------------------------------------------- a video in the window (#1686)
class Playing(Obs):
    """A page with a video that plays by itself (the left half) and a button. `answer`: what a click does to the picture."""

    VIDEO = (0.05, 0.1, 0.45, 0.5)

    def __init__(self, at, answer=""):
        super().__init__(Screen("Film", "desktop", [Item("i1", "ax", "Button", "Kaydet", at, ref=1)]), works=0)
        self.answer, self.n = answer, 0

    def picture(self):
        from PIL import Image

        img = Image.new("RGB", (640, 360), "white")
        w, h = img.size
        clicked = bool(self.acts)
        if not (clicked and self.answer == "stops"):
            self.n += 1
        left, top, right, bottom = self.VIDEO
        x = left + (right - left - 0.1) * (self.n % 5) / 4
        img.paste("black", (int(x * w), int(top * h), int((x + 0.1) * w), int(bottom * h)))
        if clicked and self.answer == "saved":
            img.paste("green", (int(0.7 * w), int(0.8 * h), int(0.9 * w), int(0.9 * h)))
        return img

    def screen(self, goal=""):
        scr = super().screen(goal)
        scr.image = self.picture()
        return scr


BESIDE, ON_IT = (0.7, 0.2, 0.9, 0.3), (0.1, 0.2, 0.2, 0.3)


@pytest.mark.parametrize("at, answer, status, acts", [
    (BESIDE, "saved", "done", ["click"]),
    (BESIDE, "", "needs_help", ["click", "mouse click"]),  # it was "done", as the video had gone on
    (ON_IT, "stops", "done", ["click"]),
    (ON_IT, "", "clicked", ["click"]),  # nobody can tell, and a second click would undo the first
])
def test_a_video_that_plays_is_no_answer_to_a_click(at, answer, status, acts):
    obs = Playing(at, answer)
    res = ScreenAgent(obs, Never(), translate=no_translation, settle=0).run("Kaydet'e tıkla")
    assert res.status == status and [a for a, _label in obs.acts] == acts
    if status == "clicked":
        assert "moves by itself" in res.reason


def test_what_moves_by_itself_is_left_out_of_the_comparison():
    from PIL import Image

    from alice.reflex.perceive import image_changed, moving_places, touches

    def frame(*boxes):
        img = Image.new("RGB", (320, 180), "white")
        for box in boxes:
            img.paste("black", box)
        return img

    moving = moving_places(frame((20, 20, 60, 60)), frame((30, 20, 70, 60)))
    assert moving and moving_places(frame(), frame()) == [] and moving_places(None, frame()) == []
    assert not image_changed(frame((20, 20, 60, 60)), frame((40, 20, 80, 60)), apart_from=moving)
    assert image_changed(frame((20, 20, 60, 60)), frame((40, 20, 80, 60), (250, 140, 300, 160)), apart_from=moving)
    assert touches((0.1, 0.1, 0.2, 0.2), moving) and not touches((0.8, 0.8, 0.9, 0.9), moving) and not touches(None, moving)
