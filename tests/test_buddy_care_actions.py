"""BUDDY: the soul from a model, the care actions (play, rename, reroll), moods and side comments."""

from __future__ import annotations

import getpass
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice import buddy, config
from tests.conftest import make_config


def t(h: int, d: int = 13) -> float:
    return datetime(2026, 11, d, h, 0).timestamp()


@pytest.fixture
def p(tmp_path):
    return tmp_path / "buddy.json"


def chatty(c: dict[str, Any] | None = None) -> Any:
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["buddy"] = c or {"chatter": True}
    return cfg


class Router:
    def __init__(self, reply: Any = None, error: Exception | None = None, text: bool = False):
        self.reply, self.error, self.text, self.calls = reply, error, text, []

    def chat(self, role, messages, **kw):
        self.calls.append((role, messages, kw))
        if self.error:
            raise self.error
        if self.text:
            return SimpleNamespace(text=self.reply)
        return SimpleNamespace(message={"content": self.reply})


# ----------------------------------------------------------------------- seed and roll
def test_settings_merge_defaults():
    assert buddy.settings(None) == {"enabled": True, "chatter": True}
    assert buddy.settings(SimpleNamespace(data={"buddy": {"chatter": False}})) == {"enabled": True, "chatter": False}
    assert buddy.settings(SimpleNamespace(data={"buddy": None})) == buddy.DEFAULTS


def test_user_seed_survives_a_missing_user(monkeypatch):
    def boom():
        raise OSError("no login")

    monkeypatch.setattr(getpass, "getuser", boom)
    assert buddy.user_seed().startswith("kullanıcı@")


def test_roll_without_config_uses_the_user_seed(monkeypatch):
    monkeypatch.setattr(config, "load_config", lambda: (_ for _ in ()).throw(ValueError("bad toml")))
    assert buddy.roll() == buddy.roll(buddy.user_seed())


def test_roll_reads_a_custom_seed_from_config(monkeypatch):
    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(data={"buddy": {"seed": "abc"}}))
    assert buddy.roll() == buddy.roll("abc")


def test_art_puts_the_hat_on_top():
    b = buddy.Bones("robot", "nadir", "o", "taç", False, {})
    art = b.art()
    assert art[0].strip() == "♔" and len(art) == 5 and "|o o|" in art[2]
    assert buddy.Bones("robot", "yaygın", "o", "yok", False, {}).art("x")[1] == " |x x| "


def test_level_curve():
    assert [buddy.level(x) for x in (-5, 0, 4, 5, 20, 45)] == [1, 1, 1, 2, 3, 4]


def test_load_raises_on_bad_files_without_backup(p):
    import pytest

    p.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValueError):
        buddy._load(p)
    p.write_text("{nope", encoding="utf-8")
    with pytest.raises(ValueError):
        buddy._load(p)


def test_decay_without_time_passing_only_stamps(p):
    st: dict[str, Any] = {"updated": t(12)}
    buddy._decay(st, t(12))
    assert st == {"updated": t(12), "food": 80.0, "energy": 80.0, "mood": 80.0}


# -------------------------------------------------------------------------------- soul
def test_soul_from_the_model(p):
    r = Router('Sure: {"name": "  Biscuit  ", "persona": "Loves tea."} done')
    v = buddy.view(path=p, router=r, now=t(12))
    assert v["name"] == "Biscuit" and v["persona"] == "Loves tea."
    role, messages, kw = r.calls[0]
    assert role == "fast" and kw["max_tokens"] == 120 and "JSON only" in messages[0]["content"]
    buddy.view(path=p, router=r, now=t(12))
    assert len(r.calls) == 1  # the soul is chosen once


def test_soul_reads_a_text_reply_and_trims(p):
    r = Router(json.dumps({"name": "N" * 40, "persona": "P" * 300}), text=True)
    v = buddy.view(path=p, router=r, now=t(12))
    assert v["name"] == "N" * 20 and v["persona"] == "P" * 200


@pytest.mark.parametrize("router", [Router(error=RuntimeError("down")), Router("no json here"),
                                    Router('{"name": "", "persona": ""}')])
def test_soul_falls_back_to_the_list(p, router):
    v = buddy.view(path=p, router=router, now=t(12))
    assert v["name"] in buddy.NAMES
    assert v["persona"].startswith("A curious")


def test_persona_follows_chaos(p, monkeypatch):
    calm = buddy.Bones("tilki", "yaygın", "o", "yok", False, {"KAOS": 10})
    wild = buddy.Bones("tilki", "yaygın", "o", "yok", False, {"KAOS": 90})
    a: dict[str, Any] = {}
    b: dict[str, Any] = {}
    buddy._soul(a, calm)
    buddy._soul(b, wild)
    assert a["persona"] == "A curious, rather calm fox." and b["persona"] == "A curious, slightly mischievous fox."


# ------------------------------------------------------------------------------- moods
@pytest.mark.parametrize(("st", "hour", "want"), [
    ({"energy": 50}, 3, "uyuyor"), ({"energy": 95, "mood": 90}, 3, "çok mutlu"), ({"food": 10}, 12, "aç"),
    ({"energy": 10}, 12, "yorgun"), ({"mood": 81}, 12, "çok mutlu"), ({"mood": 60}, 12, "keyifli"),
    ({"mood": 40}, 12, "durgun"), ({"mood": 10}, 12, "küs"),
])
def test_mood_word(st, hour, want):
    assert buddy.mood_word(st, t(hour)) == want


def test_view_face_follows_mood(p):
    buddy.view(path=p, now=t(12))
    st = buddy._load(p)
    st.update(food=5.0)
    buddy._save(st, p)
    v = buddy.view(path=p, now=t(12))
    assert v["mood"] == "hungry" and any("°" in row for row in v["art"])
    assert v["enabled"] is True
    assert buddy.view(chatty({"enabled": False}), path=p, now=t(12))["enabled"] is False


def test_view_drops_an_old_comment(p):
    buddy.view(path=p, now=t(12))
    st = buddy._load(p)
    st["say"] = {"text": "hi", "ts": t(12)}
    buddy._save(st, p)
    assert buddy.view(path=p, now=t(12) + 30)["say"] == "hi"
    assert buddy.view(path=p, now=t(12) + 120)["say"] == ""


# ----------------------------------------------------------------------------- actions
def test_pet_raises_mood_and_counts(p):
    buddy.view(path=p, now=t(12))
    out = buddy.act("pet", path=p, now=t(12))
    st = buddy._load(p)
    assert st["pets"] == 1 and st["xp"] == 1 and st["name"] in out


def test_play_when_rested_and_when_tired(p):
    buddy.view(path=p, now=t(12))
    out = buddy.act("play", path=p, now=t(12))
    st = buddy._load(p)
    assert "had a lot of fun" in out and st["energy"] == 68 and st["xp"] == 3 and st["mood"] == 100
    st["energy"] = 10.0
    buddy._save(st, p)
    assert "very tired" in buddy.act("play", path=p, now=t(12))
    assert buddy._load(p)["energy"] == 10.0


@pytest.mark.parametrize("value", ["", "   "])
def test_rename_needs_a_name_and_saves_nothing(p, value):
    buddy.view(path=p, now=t(12))
    before = buddy._load(p)
    assert buddy.act("rename", value, path=p, now=t(12) + 3600) == "a new name is needed"
    assert buddy._load(p) == before


def test_rename_squashes_spaces_and_trims(p):
    assert buddy.act("rename", "  Kocamanbir   Isim  Ki Uzun Oldu ", path=p, now=t(12)) == \
        "Its name is now Kocamanbir Isim Ki U."


def test_unknown_action_saves_nothing(p):
    assert buddy.act("dance", path=p, now=t(12)) == "unknown action: dance"
    assert not p.exists()


def test_reroll_saves_a_new_seed(p, monkeypatch):
    monkeypatch.setattr(buddy, "_seed_override", None)
    saved = []
    monkeypatch.setattr(config, "set_config_value", lambda *a: saved.append(a))
    buddy.view(path=p, now=t(12))
    out = buddy.act("reroll", path=p, now=t(12))
    (section, key, seed), = saved
    assert (section, key) == ("buddy", "seed") and len(seed) == 12
    new = buddy.roll(seed)
    assert out.startswith("A new friend joined! Species: " + buddy.label(buddy.SPECIES_EN, new.species))
    assert buddy._load(p)["name"] in out


def test_reroll_survives_a_config_that_cannot_be_written(p, monkeypatch):
    monkeypatch.setattr(buddy, "_seed_override", None)
    def boom(*a):
        raise OSError("read-only")

    monkeypatch.setattr(config, "set_config_value", boom)
    assert buddy.act("reroll", path=p, now=t(12)).startswith("A new friend joined!")


# ------------------------------------------------------------------------- side comments
def test_no_comment_while_asleep(p):
    r = Router("zzz")
    buddy.view(path=p, now=t(3))
    st = buddy._load(p)
    st["energy"] = 20.0
    buddy._save(st, p)
    assert buddy.on_turn(chatty(), r, "a", "b", path=p, now=t(3), chance=1.0) == ""
    assert r.calls == []


def test_no_comment_without_chatter_or_router_or_luck(p, monkeypatch):
    assert buddy.on_turn(chatty({"chatter": False}), Router("x"), path=p, now=t(12), chance=1.0) == ""
    assert buddy.on_turn(chatty(), None, path=p, now=t(12) + 600, chance=1.0) == ""
    monkeypatch.setattr(buddy.random, "random", lambda: 0.9)
    assert buddy.on_turn(chatty(), Router("x"), path=p, now=t(12) + 1200, chance=0.5) == ""
    assert buddy._load(p)["xp"] == 3  # every turn still feeds it


def test_comment_from_content_parts(p):
    r = Router([{"type": "text", "text": ' "Hello '}, "skip", {"type": "text", "text": 'there" '}])
    assert buddy.on_turn(chatty(), r, "hi", "hey", path=p, now=t(12), chance=1.0) == "Hello there"
    content = r.calls[0][1][0]["content"]
    assert "Owner: hi" in content and "Assistant: hey" in content


def test_comment_is_cut_and_squashed(p):
    r = Router("word  " * 40, text=True)
    out = buddy.on_turn(chatty(), r, path=p, now=t(12), chance=1.0)
    assert len(out) == 90 and "  " not in out


@pytest.mark.parametrize("router", [Router(error=RuntimeError("down")), Router("   ")])
def test_failed_or_empty_comment_is_silent(p, router):
    assert buddy.on_turn(chatty(), router, path=p, now=t(12), chance=1.0) == ""
    assert "say" not in buddy._load(p)


def test_card_lists_everything(p):
    out = buddy.card(path=p)
    v = buddy.view(path=p)
    assert out.splitlines()[:len(v["art"])] == v["art"]
    assert v["name"] in out and "Level " in out and "ODAK" in out and v["persona"] in out


def test_load_retries_transient_permission_error(p, monkeypatch):
    buddy._save({"name": "Pıtır", "xp": 42}, p)
    real_read_text = Path.read_text
    calls = {"n": 0}

    def flaky_read(self, *args, **kwargs):
        if self == p and calls["n"] < 2:
            calls["n"] += 1
            raise PermissionError("locked")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky_read)
    monkeypatch.setattr(buddy.time, "sleep", lambda _: None)
    assert buddy._load(p)["xp"] == 42
    assert calls["n"] == 2


def test_corrupt_json_does_not_clobber_existing_file(p):
    p.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ValueError):
        buddy.view(path=p, now=t(12))
    with pytest.raises(ValueError):
        buddy.act("pet", path=p, now=t(12))
    with pytest.raises(ValueError):
        buddy.on_turn(chatty(), path=p, now=t(12))
    assert p.read_text(encoding="utf-8") == "{corrupt"


def test_load_recovers_from_backup_on_corrupt_or_unreadable(p, monkeypatch):
    buddy._save({"name": "Fıstık", "xp": 99}, p)
    p.write_text("{corrupt", encoding="utf-8")
    assert buddy._load(p)["xp"] == 99

    real_read_text = Path.read_text

    def deny_main(self, *args, **kwargs):
        if self == p:
            raise PermissionError("locked")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", deny_main)
    monkeypatch.setattr(buddy.time, "sleep", lambda _: None)
    assert buddy._load(p)["xp"] == 99


def test_save_retries_permission_error_and_cleans_temp(p, monkeypatch):
    real_replace = Path.replace
    calls = {"n": 0}

    def flaky_replace(self, target):
        if target == p and calls["n"] < 2:
            calls["n"] += 1
            raise PermissionError("locked")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", flaky_replace)
    monkeypatch.setattr(buddy.time, "sleep", lambda _: None)
    buddy._save({"name": "Zıpzıp", "xp": 7}, p)
    assert calls["n"] == 2
    assert buddy._load(p)["xp"] == 7
    assert not list(p.parent.glob("*.tmp"))

    def always_fail(self, target):
        if target == p:
            raise PermissionError("still locked")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", always_fail)
    with pytest.raises(PermissionError):
        buddy._save({"name": "Zıpzıp", "xp": 8}, p)
    assert not list(p.parent.glob("*.tmp"))
