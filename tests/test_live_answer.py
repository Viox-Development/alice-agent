"""Copy and Insert under an answer in ALICE Live's bar, and the microphone chosen in Settings."""

from __future__ import annotations

import sys
from types import SimpleNamespace as NS

import pytest

from alice.app import live, setting_kinds
from alice.reflex import instant
from alice.safety.privacy import WindowInfo
from alice.tools import selection
from alice.tools.base import ToolContext, ToolError
from alice.voice import audio
from tests.conftest import make_config
from tests.test_live_page import JOB, page

MIC = """
  const asks = []; const mic = (id, label) => ({ kind: "audioinput", deviceId: id, label });
  let list = [mic("default", "Default - Yeti"), mic("a", "Realtek"), mic("b", "Yeti (0d8c:0012)")];
  ctx.navigator.mediaDevices = { enumerateDevices: async () => list, getUserMedia: async (o) => { asks.push(o.audio.deviceId ? o.audio.deviceId.exact : ""); return { getTracks: () => [], getAudioTracks: () => [] }; } };
"""


# ------------------------------------------------------------------ in the bar
def test_the_answer_can_be_copied_and_put_where_the_user_was(tmp_path):
    got = page(tmp_path, """const copied = []; ctx.navigator.clipboard = { writeText: async (t) => { copied.push(t); } };""" + JOB + """
      const working = $.sayActs.hidden; finish("Dear Ada"); const shown = [$.sayActs.hidden, $.insert.hidden];
      $.copy.click(); await wait(20); const said = line(); $.insert.click(); await wait(20);
      state.mode = "guide"; await wait(3100); const guide = $.insert.hidden;
      send({ type: "info", level: "err", text: "it broke" });
      out({ working, shown, copied, said, guide, sent: posts.filter((p) => p[0] === "/api/live/insert").map((p) => p[1]), error: $.sayActs.hidden });""")
    assert got == {"working": True, "shown": [False, False], "copied": ["Dear Ada"], "said": "Copied", "guide": True, "sent": [{"text": "Dear Ada"}], "error": True}


@pytest.mark.parametrize("chosen, asked", [("", [""]), ("yeti", ["b"]), ("Gone mic", [""])])
def test_the_bar_opens_the_chosen_microphone(tmp_path, chosen, asked):
    got = page(tmp_path, MIC + f"""state.input = {chosen!r}; state.one = false; await wait(3100); $.mic.click(); await wait(100); out(asks.slice(0, 1));""")
    assert got == asked


# ------------------------------------------------------------------ into the window
@pytest.fixture
def desk(monkeypatch, tmp_path):
    from alice.tools import computer, desktop, hands, typed

    d = NS(window=WindowInfo("Mail", "mail.exe", (0, 0, 9, 9), False, handle=3), out=[], field=NS(field=True, password=False, writable=True))

    def forward(title):
        d.window = WindowInfo("Mail", "mail.exe", (0, 0, 9, 9), True, handle=d.comes)

    d.comes = 3
    monkeypatch.setattr(instant, "front_window", lambda *a: d.window)
    monkeypatch.setattr(typed, "focus", lambda: d.field)
    monkeypatch.setattr(desktop, "focus_window", forward)
    monkeypatch.setattr(hands, "in_a_chat", lambda: False)
    monkeypatch.setattr(hands, "type_out", lambda text, soft=0: d.out.append(text))
    monkeypatch.setattr(computer, "type_text", d.out.append)
    d.ctx = ToolContext(cwd=tmp_path, config=make_config({}), state={"execution_mode": "drive"})
    monkeypatch.setattr(live, "_live_chat", lambda state, make=False: NS(ctx=d.ctx))
    return d


def test_insert_types_it_into_the_field(desk):
    live.insert(None, "Dear Ada\r\nsee you")
    assert desk.out == ["Dear Ada\nsee you"]


@pytest.mark.parametrize("field", [None, NS(field=False, password=False, writable=None), NS(field=True, password=True, writable=True),
                                   NS(field=True, password=False, writable=False)])
def test_insert_needs_a_field_that_takes_text(desk, field):
    desk.field = field
    with pytest.raises(ToolError, match="Click into a text field"):
        live.insert(None, "x")
    assert desk.out == []


def test_insert_goes_to_no_other_window_and_not_in_guide_mode(desk):
    desk.comes = 4
    with pytest.raises(ToolError, match="could not be brought"):
        live.insert(None, "x")
    with pytest.raises(ToolError):
        live.insert(None, "  ")
    desk.ctx.state["execution_mode"] = "guide"
    with pytest.raises(ToolError):
        selection.insert(desk.ctx, "x")
    assert desk.out == []


# ------------------------------------------------------------------ which microphone
class Sound:
    apis = [{"name": "MME"}, {"name": "Windows WASAPI"}]
    devices = [{"name": "Yeti Stereo Microphone (Yeti St", "hostapi": 0, "max_input_channels": 2}, {"name": "Speakers", "hostapi": 1, "max_input_channels": 0},
               {"name": "Realtek", "hostapi": 1, "max_input_channels": 1}, {"name": "Yeti Stereo Microphone (Yeti Stereo)", "hostapi": 1, "max_input_channels": 2}]

    def query_hostapis(self):
        return self.apis

    def query_devices(self):
        return self.devices


def test_a_microphone_is_found_by_its_name(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert [n for _i, n in audio._inputs(Sound())] == ["Realtek", "Yeti Stereo Microphone (Yeti Stereo)"]  # each once, with its whole name
    assert audio.chosen_input(Sound(), "realtek") == 2
    assert audio.chosen_input(Sound(), "") is None and audio.chosen_input(Sound(), "unplugged") is None


def test_the_choice_is_read_when_the_microphone_opens(monkeypatch, tmp_path):
    monkeypatch.setattr("alice.config.alice_home", lambda: tmp_path)
    assert audio.wanted_input() == ""
    (tmp_path / "config.toml").write_text('[voice]\ninput_device = "Realtek"\n', encoding="utf-8")
    assert audio.wanted_input() == "Realtek"
    (tmp_path / "config.toml").write_text("[voice", encoding="utf-8")
    assert audio.wanted_input() == ""


def test_what_settings_may_save():
    assert setting_kinds.check("device", " Yeti ") == "Yeti" and setting_kinds.check("device", "") == ""
    assert setting_kinds.check("device", "a\nb") is None and setting_kinds.check("device", 3) is None
