"""Edge paths of alice/core/rules.py and alice/mentions.py that the older tests do not reach."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from alice import mentions
from alice.core import rules as rmod
from alice.core.rules import Rule, RuleEngine, RuleSet, fmt_duration, parse_rule
from alice.core.store import Store
from alice.decider import DeciderError


class Notifier:
    def __init__(self, fail: bool = False):
        self.sent = []
        self.fail = fail

    def send(self, n):
        if self.fail:
            raise RuntimeError("no channel")
        self.sent.append(n)


def engine(store, rules, **kw) -> RuleEngine:
    rs = SimpleNamespace(rules=rules)
    return RuleEngine(rs, store, kw.pop("notifier", None) or Notifier(), **kw)


# ------------------------------------------------------------------------- Rule
def test_rule_rejects_bad_action_and_numbers():
    with pytest.raises(ValueError):
        Rule("k", ">", 1, "m", action="shout")
    for bad in ({"threshold": None}, {"threshold": "high"}, {"duration": True}, {"cooldown": float("nan")}):
        with pytest.raises(ValueError, match="invalid"):
            Rule.from_dict({"metric": "k", "op": ">", "threshold": 1, "message": "m", **bad})


@pytest.mark.parametrize("modes, want", [("flight", ["flight"]), ("normal, dev", ["normal", "dev"]),
                                         (None, []), (("quiet",), ["quiet"]), (7, [])])
def test_rule_modes_are_always_a_list(modes, want):
    r = Rule("k", ">", 1, "m", modes=modes)
    assert r.modes == want


def test_string_modes_are_not_matched_letter_by_letter():
    # "modes": "flight" from the model used to fire in mode "l" and print as "f, l, i, g, h, t".
    with Store(":memory:") as st:
        now = time.time()
        st.add("k", 5, ts=now)
        r = Rule("k", ">", 1, "hot", modes="flight")
        assert "[flight]" in r.summary()
        assert engine(st, [r], mode=lambda: "l").evaluate(now) == []
        assert len(engine(st, [r], mode=lambda: "flight").evaluate(now)) == 1


def test_fmt_duration_units():
    assert fmt_duration(7200) == "2 h"
    assert fmt_duration(90) == "1.5 min"
    assert fmt_duration(30) == "30 s"


# ---------------------------------------------------------------------- RuleSet
def test_ruleset_corrupt_file_and_bad_rows(tmp_path):
    p = tmp_path / "rules.json"
    p.write_text("{not json", encoding="utf-8")
    rs = RuleSet(p)
    assert [r.id for r in rs.rules] == [r.id for r in rmod.DEFAULT_RULES]  # as if there had been no file yet
    p.write_text('[{"metric": "k", "op": "~", "threshold": 1, "message": "m"}, "junk", '
                 '{"metric": "k", "op": ">", "threshold": 1, "message": "m", "id": "ok"}]', encoding="utf-8")
    rs.load()
    assert [r.id for r in rs.rules] == ["ok"]
    assert rs.set_enabled("missing", False) is False


# ------------------------------------------------------------------- RuleEngine
def test_instant_rule_needs_a_fresh_value():
    with Store(":memory:") as st:
        now = time.time()
        r = Rule("k", ">", 1, "m")
        assert engine(st, [r]).check(r, "k", now) is None
        st.add("k", 5, ts=now - rmod.FRESH - 10)
        assert engine(st, [r]).check(r, "k", now) is None


def test_a_broken_rule_is_reported_once_and_others_still_run(capsys):
    class Boom(Store):
        def last(self, key):
            if key == "bad":
                raise RuntimeError("db gone")
            return super().last(key)

    with Boom(":memory:") as st:
        now = time.time()
        st.add("good", 5, ts=now)
        e = engine(st, [Rule("bad", ">", 1, "m", id="b"), Rule("good", ">", 1, "ok {value:g}", id="g")])
        assert [f.rule.id for f in e.evaluate(now)] == ["g"]
        assert "rule error (b, bad)" in capsys.readouterr().out
        assert e.last_fired[("b", "bad")] == now


@pytest.mark.parametrize("message", ["{nope}", "{0}", "{value:q}", "{value.real.x}"])
def test_format_falls_back_on_bad_placeholders(message):
    r = Rule("k", ">", 1, message)
    assert RuleEngine._format(r, "k", 2.5) == f"{message} (k = 2.5)"


def test_confirm_without_decider_and_with_a_failing_one():
    with Store(":memory:") as st:
        now = time.time()
        st.add("k", 5, ts=now)
        r = Rule("k", ">", 1, "m", confirm="worth it?")
        assert len(engine(st, [r]).evaluate(now)) == 1

        class Bad:
            def decide(self, state, questions):
                raise DeciderError("down")

        assert len(engine(st, [Rule("k", ">", 1, "m", confirm="?", id="x")], decider=Bad()).evaluate(now)) == 1

        class No:
            def decide(self, state, questions):
                return {"notify": SimpleNamespace(value=0.1)}

        assert engine(st, [Rule("k", ">", 1, "m", confirm="?", id="y")], decider=No()).evaluate(now) == []


def test_agent_action_survives_agent_and_notifier_failures():
    with Store(":memory:") as st:
        now = time.time()
        st.add("k", 5, ts=now)

        def agent(prompt):
            raise RuntimeError("model down")

        n = Notifier()
        e = engine(st, [Rule("k", ">", 1, "alert", action="agent", prompt="look")], notifier=n, run_agent=agent)
        e.sync_agent = True
        e.evaluate(now)
        assert "research failed" in n.sent[0].body and "model down" in n.sent[0].body

        e = engine(st, [Rule("k", ">", 1, "alert", action="agent", prompt="look", id="z")],
                   notifier=Notifier(fail=True), run_agent=lambda p: "done")
        e.sync_agent = True
        assert len(e.evaluate(now)) == 1  # the notifier error is swallowed


def test_parse_rule_without_json_and_with_bad_numbers():
    router = SimpleNamespace(chat=lambda *a, **kw: SimpleNamespace(text="no idea"))
    with pytest.raises(ValueError, match="no rule"):
        parse_rule("tell me", router)
    router = SimpleNamespace(chat=lambda *a, **kw: SimpleNamespace(
        text='{"metric": "watch.hr", "op": ">", "threshold": 120, "duration": null, "message": "m"}'))
    with pytest.raises(ValueError, match="duration"):
        parse_rule("tell me", router)


# -------------------------------------------------------------------- mentions
def test_unreadable_and_binary_files(tmp_path, monkeypatch):
    (tmp_path / "bin.dat").write_bytes(b"\x00\x01\x02")
    (tmp_path / "locked.txt").write_text("secret", encoding="utf-8")
    out = mentions.expand_mentions("see @bin.dat", tmp_path)
    assert "binary dosya, 3 byte" in out

    real_open = type(tmp_path).open

    def no_open(self, *a, **kw):
        if self.name == "locked.txt":
            raise PermissionError("denied")
        return real_open(self, *a, **kw)

    monkeypatch.setattr(type(tmp_path), "open", no_open)
    assert mentions.expand_mentions("see @locked.txt", tmp_path) == "see @locked.txt"


def test_complete_paths_stops_after_many_entries(tmp_path, monkeypatch):
    def walk(root):
        for i in range(5):
            yield str(tmp_path / f"d{i}"), [], [f"f{j}.py" for j in range(9000)]

    monkeypatch.setattr(mentions.os, "walk", walk)
    out = mentions.complete_paths(tmp_path, "f1", limit=5)
    assert out and all(p.startswith(("d0/", "d1/", "d2/")) for p in out)
