"""ALICE Live's screen layer (#1538): the frame round the screen, the tinted pointer with ALICE's name, Guide's tint."""

from __future__ import annotations

import re
from pathlib import Path

from alice.hud import model, style, views

CSS = (Path(__file__).resolve().parents[1] / "alice" / "app" / "static" / "atelier.css").read_text(encoding="utf-8")


def test_tints_come_from_the_design_language():
    for name, hexv in re.findall(r"--at-tint-(\w+):\s*#([0-9a-fA-F]{6})", CSS):
        assert style.TINTS[name] == tuple(int(hexv[i:i + 2], 16) for i in (0, 2, 4))
    assert style.tint_rgb("nope") == style.BRAND_BLUE and style.tint_rgb(None) == style.BRAND_BLUE


def test_frame_command_is_validated():
    m = model.HudModel()
    m.apply({"kind": "frame", "tint": "blue", "ttl": 5, "id": "live-frame"}, 0.0)
    m.apply({"kind": "frame", "tint": "#ff00ff", "ttl": 5, "id": "bad"}, 0.0)
    kinds = [(i.kind, i.id) for i in m.visible()]
    assert ("frame", "live-frame") in kinds and ("frame", "bad") not in kinds


def test_frame_is_four_strips_that_meet_without_overlap():
    it = model.Item("frame", {"tint": "green"}, 0.0, 10.0, "live-frame")
    sps = style.layout([it], 1600, 900)
    assert len(sps) == 4
    area = sum(sp.w * sp.h for sp in sps)
    d = sps[0].h
    assert area == 1600 * d * 2 + d * (900 - 2 * d) * 2  # no pixel twice
    assert {round(sp.angle) for sp in sps} == {0, 90, 180, 270}
    assert style.layout([it], 100, 80) == []  # a screen too small for it: nothing


def test_frame_light_is_brightest_at_the_edge_and_rounds_the_corners():
    depth = 60
    assert style.frame_light(0, 450, 1600, 900, depth) == 1.0
    assert style.frame_light(800, 450, 1600, 900, depth) == 0.0
    # the corner is lit at least as much as either edge alone, so the two lights meet without a seam
    corner = style.frame_light(10, 10, 1600, 900, depth)
    assert corner >= style.frame_light(10, 450, 1600, 900, depth)


def test_frame_strips_render_in_the_tint():
    it = model.Item("frame", {"tint": "orange"}, 0.0, 10.0, "f")
    for sp in style.layout([it], 1600, 900):
        img = style.render(sp, 900)
        assert img.size == (sp.w, sp.h)
        r, g, b, a = img.getpixel((sp.w // 2, 0) if sp.angle == 0 else (sp.w // 2, sp.h - 1) if sp.angle == 180
                                  else (0, sp.h // 2) if sp.angle == 270 else (sp.w - 1, sp.h // 2))
        assert a > 100 and (r, g, b) == style.tint_rgb("orange")


def test_guide_drawings_take_their_tint():
    it = model.Item("circle", {"x": 100, "y": 100, "w": 80, "h": 40, "tint": "aqua"}, 0.0, 5.0, "g")
    sp = style.layout([it], 1600, 900)[0]
    img = style.render(sp, 900)
    colours = {px[:3] for px in img.getdata() if px[3] > 200}
    assert style.tint_rgb("aqua") in colours


def test_pointer_wears_the_tint_and_alices_name():
    p = style.Pointer(1080)
    p.rgb, p.name = style.tint_rgb("blue"), "ALICE"
    p.go(500, 400, "click", 0.0, (100, 100))
    img, x, y, moving = p.frame(0.5)
    assert img is not None
    colours = {px[:3] for px in img.getdata() if px[3] > 240}
    assert style.tint_rgb("blue") in colours


def test_views_send_the_frame_and_the_named_pointer(monkeypatch):
    sent = []
    monkeypatch.setattr(views.client, "active", True)
    monkeypatch.setattr(views.client, "show", lambda kind, **f: sent.append((kind, f)) or True)
    monkeypatch.setattr(views.client, "clear", lambda id="": sent.append(("clear", {"id": id})) or True)
    assert views.live_frame("green", ttl=9)
    assert sent[-1] == ("frame", {"tint": "green", "severity": "info", "ttl": 9, "id": views.FRAME_ID})
    views.click_target(10, 20, wait=False)
    assert sent[-1][0] == "cursor" and sent[-1][1]["name"] == "ALICE" and sent[-1][1]["tint"] == "blue"
    views.live_frame_clear()
    assert sent[-1] == ("clear", {"id": views.FRAME_ID})


def test_guide_overlay_draws_in_guide_tint():
    from alice.hud.guide_overlay import GuideOverlay

    got = []
    ov = GuideOverlay(send=lambda kind, **f: got.append(f) or True)
    ov._show("circle", "x", 3.0, x=1, y=2, w=30, h=30)
    assert got[-1]["tint"] == "aqua"


# ---------------------------------------------------------------------------------------------- driving lights it
def test_the_frame_follows_drive_takeover_and_stop(monkeypatch):
    from alice.modes import drive
    from alice.safety import killswitch

    shown = []
    monkeypatch.setattr(drive, "_frame", lambda tint, ttl=6.0: shown.append(tint))
    monkeypatch.setattr(drive, "_pointer", lambda m=None: (1.0, 1.0))
    monkeypatch.setattr(killswitch, "release_all_held", lambda *a: [])

    class Ctx:
        def __init__(self):
            from tests.conftest import make_config

            self.config = make_config({})
            self.state = {}

    clock = [100.0]
    m = drive.UserTakeoverMonitor(clock=lambda: clock[0], tag=drive.InjectedInputTag(clock=lambda: clock[0]))
    m.listen = lambda: True
    ctx = Ctx()
    with drive.driving(ctx, m):
        pass
    assert shown[-1] == "blue"  # ALICE drives
    clock[0] += 1  # her own input is over
    m.arm((1.0, 1.0))
    m.mouse(500, 500)
    assert shown[-1] == "green"  # the user has control
    clock[0] += 10
    drive.wait_for_user(ctx, m, 2.0, sleep=lambda dt: None)
    assert shown[-1] == "blue"  # she goes on
    drive._abort_all()
    assert shown[-1] is None  # stopped: the frame goes
    killswitch.global_kill_switch.reset()


def test_confirmation_turns_the_frame_orange(monkeypatch):
    sent = []
    monkeypatch.setattr(views.client, "active", True)
    monkeypatch.setattr(views.client, "show", lambda kind, **f: sent.append((kind, f.get("tint"))) or True)
    views.confirm_pill("Send the mail", 9.0)
    assert ("frame", "orange") in sent


# ---------------------------------------------------------------------------------------------- settings
def test_instructions_are_a_note_and_reach_the_prompt(tmp_path, monkeypatch):
    from alice.app import setting_kinds as sk
    from alice.prompts import build_system_prompt
    from tests.conftest import make_config

    assert sk.check(sk.NOTE, "  Use Firefox.\nNever close tabs.  ") == "Use Firefox.\nNever close tabs."
    assert sk.check(sk.NOTE, "x" * (sk.NOTE_MAX + 1)) is None
    assert sk.check(sk.NOTE, "bad\x07bell") is None
    cfg = make_config({})
    cfg.data["live"] = {"instructions": "Use Firefox, not Edge."}
    assert "Use Firefox, not Edge." in build_system_prompt(tmp_path, personality=False, config=cfg)
    cfg.data["live"] = {"instructions": ""}
    assert "use their computer" not in build_system_prompt(tmp_path, personality=False, config=cfg)


def test_live_settings_are_on_the_computer_control_page():
    from alice.app.server import AppState

    for key in (("live", "hotkey"), ("live", "keep_focus"), ("live", "instructions"), ("drive", "on_takeover"),
                ("drive", "resume_after")):
        assert key in AppState.ASSISTANT_SETTINGS, key
    js = (Path(__file__).resolve().parents[1] / "alice" / "app" / "static" / "settings-alice.js").read_text(encoding="utf-8")
    page = js[js.index("SX_DRAW.computer"):js.index("/* ================================================================== Tools")]
    for call in ('sxHotkey(v, "live", "hotkey"', 'sxOnOff(v, "live", "keep_focus"', 'sxNote(v, "live", "instructions"',
                 '"drive", "on_takeover"', '"drive", "resume_after"'):
        assert call in page, call


def test_live_state_carries_keep_focus_and_the_step():
    from types import SimpleNamespace

    from alice.app import live

    chat = SimpleNamespace(ctx=SimpleNamespace(state={}), busy=True, agent=SimpleNamespace(busy=True),
                           ui=SimpleNamespace(activity={"kind": "tool", "text": "computer click Send"}))
    st = SimpleNamespace(cfg=SimpleNamespace(data={"live": {"keep_focus": True}}), ctx=SimpleNamespace(state={}),
                         agent=SimpleNamespace(busy=False), _queued=False, live=chat,
                         ui=SimpleNamespace(activity={"kind": "tool", "text": "the front chat's own step"}))
    snap = live.live_state(st)  # the step of Live's own chat, never the chat in front's (#1547)
    assert snap["keep_focus"] is True and snap["step"] == "computer click Send" and snap["busy"] is True
    chat.busy = chat.agent.busy = False
    assert live.live_state(st)["step"] == "" and live.live_state(st)["busy"] is False


# ---------------------------------------------------------------------------------------------- the phone
def test_phone_computer_screen_has_the_live_card():
    js = (Path(__file__).resolve().parents[1] / "alice" / "app" / "static" / "dm.js").read_text(encoding="utf-8")
    assert "pc.append(dmLiveCard()," in js
    card = js[js.index("function dmLiveCard"):js.index("function dmPcPick")]
    assert 'api("/api/stop", { sid:' in card  # ALICE Live's own chat (#1546), not the phone's or the front one
    assert 'api("/api/live/mode", { mode: DM_LIVE.mode })' in card and 'api("/api/send", { text, sid })' in card
    assert 'api("/api/live/state")' in card
