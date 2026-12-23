"""#1158 (item 2): the settings that had no place in the window are saved through the same whitelist. Hours, keys, a
city and lists are checked by alice/app/setting_kinds.py; anything else is refused with its reason."""

from types import SimpleNamespace

import pytest

from alice.app import setting_kinds as sk
from alice.app.server import AppState


@pytest.fixture
def state(monkeypatch):
    written: list[tuple] = []
    monkeypatch.setattr("alice.config.set_config_value", lambda *a: written.append(a))
    return SimpleNamespace(cfg=SimpleNamespace(data={}), ASSISTANT_SETTINGS=AppState.ASSISTANT_SETTINGS,
                           ASSISTANT_RANGES=AppState.ASSISTANT_RANGES, written=written)


def put(state, section, key, value):
    return AppState.assistant_set(state, section, key, value)  # type: ignore[arg-type]


def why(state, section, key, value):
    return AppState.assistant_refusal(state, section, key, value)  # type: ignore[arg-type]


@pytest.mark.parametrize(("value", "saved"), [
    ("23:00-07:00", "23:00-07:00"), (" 00:30 - 08:00 ", "00:30-08:00"), ("", ""), ("  ", "")])
def test_hours_are_saved_tidied(state, value, saved):
    assert put(state, "core", "quiet_hours", value)
    assert state.written == [("core", "quiet_hours", saved)]
    assert state.cfg.data["core"]["quiet_hours"] == saved


@pytest.mark.parametrize("value", ["25:00-07:00", "23:00", "7-8", "23:00-23:00", "23:60-01:00", 2300, None])
def test_hours_that_are_not_hours_are_refused(state, value):
    assert not put(state, "kairos", "quiet_hours", value)
    assert not state.written
    assert why(state, "kairos", "quiet_hours", value) == "a span of hours like 23:00-07:00, or empty for none"


@pytest.mark.parametrize(("value", "saved"), [
    ("<ctrl>+<alt>+a", "<ctrl>+<alt>+a"), ("<CTRL> + <ALT> + Q", "<ctrl>+<alt>+q"), ("<f13>", "<f13>")])
def test_keys(state, value, saved):
    assert put(state, "quick", "hotkey", value)
    assert state.written == [("quick", "hotkey", saved)]


# "<scrolllock>" and two main keys match the pattern, but neither the shortcuts nor push-to-talk understand them
@pytest.mark.parametrize("value", ["", "ctrl+alt+a", "<ctrl>+", "<ctrl>++a", "<a>+<b>+<c>+<d>+<e>+<f>", "<ctrl>+ab",
                                   ["<f13>"], "<ctrl>+<scrolllock>", "<ctrl>+a+b", "<ctrl>+<alt>"])
def test_keys_that_pynput_would_not_read_are_refused(state, value):
    assert not put(state, "hud", "hotkey", value)
    assert why(state, "hud", "hotkey", value) == "a key like <ctrl>+<alt>+a"


def test_push_to_talk_can_be_turned_off_but_a_shortcut_cannot(state):
    assert put(state, "voice", "ptt_key", "")
    assert not put(state, "quick", "region_hotkey", "")
    assert why(state, "voice", "ptt_key", "x y") == "one key like <scroll_lock>, or empty to turn it off"


@pytest.mark.parametrize(("value", "ok"), [("<scroll_lock>", True), ("<f13>", True), ("<Pause>", True), ("x", True),
                                           ("<ctrl>+x", False), ("<scrolllock>", False), ("<f99>", False)])
def test_push_to_talk_is_one_key_held_down(state, value, ok):
    # alice/voice/listen.py PushToTalk holds one key; a combination would never open the microphone
    assert put(state, "voice", "ptt_key", value) is ok


def test_a_city(state):
    assert put(state, "brief", "city", "  İzmir ")
    assert state.written == [("brief", "city", "İzmir")]
    assert not put(state, "brief", "city", "x" * 61)
    assert not put(state, "brief", "city", "Ankara\n[agent]\nsandbox = 'off'")  # one line: nothing slips into the file
    assert why(state, "brief", "city", 3) == "one line of up to 60 characters"


def test_subsets_keep_their_order_and_take_only_known_names(state):
    assert put(state, "kairos", "sources", ["web", "calendar"])
    assert state.written == [("kairos", "sources", ["web", "calendar"])]
    assert put(state, "kairos", "sources", [])  # only its own tools: allowed, the page says what it means
    for bad in (["calendar", "calendar"], ["shell"], "calendar", [1]):
        assert not put(state, "kairos", "sources", bad)
    assert why(state, "images", "providers", ["x"]) == "some of: antigravity, chatgpt, grok, cloudflare, gemini"


def test_a_volume_of_one_is_kept_as_a_volume(state):
    assert put(state, "voice", "volume", 1)  # JSON has no 1.0: the page's 1 arrives as an int
    assert state.written == [("voice", "volume", 1.0)] and type(state.written[0][2]) is float
    assert not put(state, "voice", "volume", 0.3)
    assert not put(state, "voice", "volume", True)


@pytest.mark.parametrize(("section", "key", "good", "bad"), [
    ("agent", "confirm_outward", False, "no"), ("agent", "resume_after_limit", True, 1),
    ("core", "task_permission_mode", "ask", "plan"), ("notify", "phone_away_minutes", 45, 241),
    ("notify", "reply_min_seconds", 0, -1), ("thinking", "fast", "high", "xhigh"), ("voice", "follow_up", 3, 9),
    ("kairos", "daily_wakes", 30, 0), ("kairos", "daily_tokens", 0, 5_000), ("hud", "mode", "quiet", "loud"),
    ("timeline", "keep_days", 14, 400), ("night", "enabled", False, "off")])
def test_the_new_settings(state, section, key, good, bad):
    assert put(state, section, key, good)
    assert not put(state, section, key, bad)


def test_every_kind_is_one_the_checker_knows_and_every_subset_has_its_choices():
    for (section, key), allowed in AppState.ASSISTANT_SETTINGS.items():
        if isinstance(allowed, str):
            assert allowed in sk.KINDS, (section, key)
            assert (allowed == sk.SUBSET) == ((section, key) in sk.CHOICES), (section, key)


def test_every_setting_is_in_the_default_config_or_read_with_a_default():
    from alice.config import default_config_dict

    data = default_config_dict()
    missing = [f"{s}.{k}" for s, k in AppState.ASSISTANT_SETTINGS if k not in (data.get(s) or {})]
    # without [ui] name ALICE greets the computer's user (status), or the account's on the web
    assert missing == ["ui.name", "thinking.vision"]  # vision falls back to thinking.default (providers/thinking.py level_for)


@pytest.mark.parametrize(("section", "key", "good", "bad"), [
    ("drive", "allow_drive_mode", False, "no"), ("drive", "speed", "deliberate", "turbo"),
    ("drive", "takeover_tolerance", 12, 65), ("computer_use", "background_mode", True, 1),
    ("computer_use", "drive_takeover_guard", False, None), ("safety", "kill_switch", False, "off")])
def test_the_computer_control_settings(state, section, key, good, bad):
    assert put(state, section, key, good)
    assert not put(state, section, key, bad)


def test_app_names_are_saved_as_a_tidy_list(state):
    assert put(state, "safety", "never_capture_apps", " 1Password, KeePass,,1Password ")
    assert state.written == [("safety", "never_capture_apps", ["1Password", "KeePass"])]
    assert put(state, "safety", "private_target_only", ["Bitwarden"])
    assert put(state, "safety", "never_capture_apps", "")  # an empty field clears the list
    assert state.written[-1] == ("safety", "never_capture_apps", [])
    for bad in ("a\nb\x07", ["x" * 61], [1], ",".join(f"app{i}" for i in range(51))):
        assert not put(state, "safety", "never_capture_apps", bad), bad
    assert why(state, "safety", "never_capture_apps", 3) == \
        "up to 50 names separated by commas, each up to 60 characters"
