"""alice doctor's checks one by one, the provider probe's error paths and its helpers; everything faked and offline."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from alice import doctor
from alice.doctor import Check


def cfg(agent: dict | None = None, data: dict | None = None) -> Any:
    return SimpleNamespace(agent=agent or {}, data=data or {})


# ---------------------------------------------------------------- _safe


def test_safe_turns_a_crash_into_a_fail_row():
    def crash():
        raise KeyError("x" * 300)

    row = doctor._safe("Memory", crash)
    assert row.name == "Memory" and row.status == "fail"
    assert row.detail.startswith("KeyError: 'xxx") and len(row.detail) == len("KeyError: ") + 160


# ---------------------------------------------------------------- Google search


def test_grounding_off_and_without_a_key(monkeypatch):
    assert doctor.check_grounding(cfg({"search_grounding": False})).status == "off"
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    row = doctor.check_grounding(cfg())
    assert row.status == "off" and "GEMINI_API_KEY" in row.fix


def test_grounding_without_network(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", " k ")
    row = doctor.check_grounding(cfg(), network=False)
    assert (row.status, row.detail) == ("ok", "key present (not tested)")


@pytest.fixture
def web(monkeypatch):
    from alice.tools import web as web_mod

    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setitem(web_mod._grounding, "down_until", 0.0)
    return web_mod


def test_grounding_works_and_unlocks_real_use(monkeypatch, web):
    seen: list[tuple] = []

    def search(query, key, model, timeout):
        seen.append((key, model, timeout))
        web._grounding["down_until"] = time.time() + 3600  # a real failure inside would lock it
        return {"sources": [1, 2, 3]}

    monkeypatch.setattr(web, "gemini_search", search)
    row = doctor.check_grounding(cfg({"grounding_model": "gemini-x"}))
    assert row.status == "ok" and "3 sources" in row.detail
    assert seen == [("k", "gemini-x", 20)]
    assert web._grounding["down_until"] == 0.0


def test_grounding_value_error_is_a_warning(monkeypatch, web):
    def search(*a, **k):
        web._grounding["down_until"] = time.time() + 3600
        raise ValueError("grounding is not enabled " + "z" * 200)

    monkeypatch.setattr(web, "gemini_search", search)
    row = doctor.check_grounding(cfg())
    assert row.status == "warn" and "grounding is not enabled" in row.detail and "z" * 121 not in row.detail
    assert "classic search works" in row.fix
    assert web._grounding["down_until"] == 0.0


# ---------------------------------------------------------------- semantic search


class FakeEmbedder:
    model = "text-embedding-x"

    def __init__(self, fail: bool = False):
        self.fail = fail

    def embed(self, texts):
        if self.fail:
            raise RuntimeError("401 bad key")
        return [[0.0] * 768 for _ in texts]


@pytest.fixture
def embedder(monkeypatch):
    from alice.memvec import Embedder

    box: dict[str, Any] = {"emb": FakeEmbedder()}
    monkeypatch.setattr(Embedder, "from_config", classmethod(lambda c, config, o: box["emb"]))
    return box


def test_embedding_off(embedder):
    embedder["emb"] = None
    row = doctor.check_embedding(cfg(data={"memory": {"embed_provider": "ollama"}}))
    assert row.status == "off" and "provider: ollama" in row.detail


def test_embedding_untested_working_and_broken(embedder):
    assert doctor.check_embedding(cfg(), network=False).detail == "text-embedding-x (not tested)"
    row = doctor.check_embedding(cfg())
    assert row.status == "ok" and "768 dimensions" in row.detail
    embedder["emb"] = FakeEmbedder(fail=True)
    row = doctor.check_embedding(cfg())
    assert row.status == "warn" and "401 bad key" in row.detail


# ---------------------------------------------------------------- memory


def test_memory_off_and_empty():
    assert doctor.check_memory(cfg(data={"memory": {"enabled": False}})).status == "off"
    row = doctor.check_memory(cfg())
    assert row.status == "ok" and "empty so far" in row.detail


class FakeMem:
    def __init__(self):
        self._lock = threading.Lock()
        self.db = SimpleNamespace(execute=lambda sql: SimpleNamespace(fetchone=lambda: (7,)))

    def summaries(self, n):
        return [1, 2]

    def all_books(self):
        return [SimpleNamespace(scan=lambda: [1, 2, 3]), SimpleNamespace(scan=lambda: [1])]

    def followups(self):
        return [1]


@pytest.fixture
def memory_db():
    from alice.config import alice_home

    alice_home().mkdir(parents=True, exist_ok=True)
    (alice_home() / "memory.db").write_bytes(b"")


def test_memory_counts(monkeypatch, memory_db):
    import alice.memory

    monkeypatch.setattr(alice.memory, "shared_memory", lambda c: FakeMem())
    row = doctor.check_memory(cfg())
    assert row.detail == "4 notes, 2 conversation summaries, 1 open follow-ups, 7 vectors"


def test_memory_that_cannot_open(monkeypatch, memory_db):
    import alice.memory

    monkeypatch.setattr(alice.memory, "shared_memory", lambda c: None)
    assert doctor.check_memory(cfg()).status == "off"


# ---------------------------------------------------------------- projects


@pytest.fixture
def projects(monkeypatch):
    from alice import projects as mod

    monkeypatch.setattr(mod, "enabled", lambda c: True)
    return mod


def test_projects_off(monkeypatch, projects):
    monkeypatch.setattr(projects, "enabled", lambda c: False)
    assert doctor.check_projects(cfg()).status == "off"


def test_projects_not_scanned_yet(monkeypatch, projects):
    monkeypatch.setattr(projects, "load", lambda: (0, []))
    row = doctor.check_projects(cfg())
    assert row.status == "warn" and "not scanned yet" in row.detail


def test_projects_found_and_none(monkeypatch, projects):
    found = [SimpleNamespace(name=n) for n in ("a", "b", "c", "d", "e")]
    monkeypatch.setattr(projects, "load", lambda: (time.time() - 7200, found))
    row = doctor.check_projects(cfg())
    assert row.status == "ok" and row.detail == "5 projects (scanned 2 hours ago): a, b, c, d" and row.fix == ""
    monkeypatch.setattr(projects, "load", lambda: (time.time(), []))
    row = doctor.check_projects(cfg())
    assert row.status == "warn" and row.detail == "0 projects (scanned 0 hours ago)" and "[projects] paths" in row.fix


# ---------------------------------------------------------------- calendar


@pytest.fixture
def calendar(monkeypatch):
    from alice.connect import manifest, oauth, runner

    state: dict[str, Any] = {"m": SimpleNamespace(name="google_calendar", actions={"upcoming": "UP"}),
                             "ready": (True, ""), "calls": [], "fail": None, "sign_in": False}
    monkeypatch.setattr(manifest, "discover", lambda c: ({"google_calendar": state["m"]} if state["m"] else {}, []))
    monkeypatch.setattr(runner, "ready", lambda m: state["ready"])

    def call(m, action, args, cache):
        state["calls"].append((action, sorted(args), cache))
        if state["fail"]:
            raise state["fail"]

    monkeypatch.setattr(runner, "call", call)
    monkeypatch.setattr(oauth, "needs_sign_in", lambda name: state["sign_in"])
    return state


def test_calendar_definition_off(calendar):
    calendar["m"] = None
    assert doctor.check_calendar(cfg()).status == "off"


def test_calendar_connected_is_read_once(calendar):
    row = doctor.check_calendar(cfg())
    assert (row.status, row.detail) == ("ok", "connected")
    assert calendar["calls"] == [("UP", ["maxResults", "timeMax", "timeMin"], False)]


def test_calendar_connected_without_network_or_upcoming(calendar):
    assert doctor.check_calendar(cfg(), network=False).status == "ok"
    calendar["m"].actions = {}
    assert doctor.check_calendar(cfg()).status == "ok"
    assert calendar["calls"] == []


def test_calendar_connected_but_unreadable(calendar):
    calendar["fail"] = RuntimeError("404 Not Found")
    row = doctor.check_calendar(cfg())
    assert row.status == "fail" and "404 Not Found" in row.detail and "alice connect google_calendar" in row.fix


def test_calendar_needs_sign_in(calendar):
    calendar["ready"] = (False, "token expired")
    calendar["sign_in"] = True
    row = doctor.check_calendar(cfg())
    assert row.status == "fail" and "In production" in row.fix


def test_calendar_not_set_up(monkeypatch, calendar):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    calendar["ready"] = (False, "not connected")
    row = doctor.check_calendar(cfg())
    assert (row.status, row.detail) == ("off", "not connected") and "alice setup google" in row.fix
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "id")
    assert "alice connect google_calendar" in doctor.check_calendar(cfg()).fix
    calendar["ready"] = (False, "GOOGLE_CLIENT_ID missing")
    assert "alice setup google" in doctor.check_calendar(cfg()).fix


# ---------------------------------------------------------------- Gmail


@pytest.fixture
def gmail(monkeypatch):
    from alice.connect import oauth, store
    from alice.tools import gmail as mod

    state: dict[str, Any] = {"accs": ["work", "home"], "emails": {"work": "w@example.com"}, "sign_in": set(),
                             "broken": {}}
    monkeypatch.setattr(mod, "accounts", lambda: state["accs"])
    monkeypatch.setattr(store, "get", lambda key: {"email": state["emails"].get(key.removeprefix(mod.PREFIX), "")})
    monkeypatch.setattr(oauth, "needs_sign_in", lambda key: key.removeprefix(mod.PREFIX) in state["sign_in"])

    def token(acc):
        if acc in state["broken"]:
            raise RuntimeError(state["broken"][acc])
        return "tok"

    monkeypatch.setattr(mod, "token", token)
    return state


def test_gmail_without_accounts(gmail):
    gmail["accs"] = []
    row = doctor.check_gmail(cfg())
    assert row.status == "off" and "Add Gmail" in row.fix


def test_gmail_all_working(gmail):
    row = doctor.check_gmail(cfg())
    assert (row.status, row.detail) == ("ok", "work (w@example.com), home")


def test_gmail_broken_accounts(gmail):
    gmail["sign_in"] = {"work"}
    gmail["broken"] = {"home": "invalid_grant " + "q" * 200}
    row = doctor.check_gmail(cfg())
    assert row.status == "warn"
    assert row.detail.startswith("work: sign-in invalid, sign in again; home: invalid_grant")
    assert "q" * 81 not in row.detail and "same name" in row.fix


def test_gmail_without_network_skips_the_token(gmail):
    gmail["broken"] = {"home": "would fail"}
    assert doctor.check_gmail(cfg(), network=False).status == "ok"


# ---------------------------------------------------------------- sandbox, greeting, update, OCR


def test_sandbox_rows(monkeypatch):
    from alice import sandbox

    monkeypatch.setattr(sandbox, "mode", lambda ctx: "off")
    assert doctor.check_sandbox(cfg()).status == "off"
    monkeypatch.setattr(sandbox, "mode", lambda ctx: "on")
    monkeypatch.setattr(sandbox, "backend", lambda: ("bwrap", ""))
    row = doctor.check_sandbox(cfg())
    assert (row.status, row.detail) == ("ok", "on mode, backend: bwrap")
    monkeypatch.setattr(sandbox, "backend", lambda: ("", "bubblewrap missing: sudo apt install bubblewrap"))
    row = doctor.check_sandbox(cfg())
    assert row.status == "warn" and row.detail.endswith("; commands fail") and row.fix == "sudo apt install bubblewrap"
    monkeypatch.setattr(sandbox, "mode", lambda ctx: "auto")
    monkeypatch.setattr(sandbox, "backend", lambda: ("", "no user namespaces"))
    row = doctor.check_sandbox(cfg())
    assert "commands ask for approval" in row.detail and row.fix == ""


def test_greeting_rows(monkeypatch):
    from alice import presence

    monkeypatch.setattr(presence, "settings", lambda c: {"enabled": False})
    assert doctor.check_greeting(cfg()).status == "off"
    monkeypatch.setattr(presence, "settings", lambda c: {"enabled": True, "away_minutes": 20})
    monkeypatch.setattr(presence, "idle_seconds", lambda: None)
    assert doctor.check_greeting(cfg()).fix == "sudo apt install xprintidle"
    monkeypatch.setattr(presence, "idle_seconds", lambda: 42.4)
    row = doctor.check_greeting(cfg())
    assert row.status == "ok" and "after 20 min away; idle for 42 s" in row.detail


def test_update_health_rows(monkeypatch):
    from alice import updater

    state: dict[str, Any] = {}
    monkeypatch.setattr(updater, "read_state", lambda: state)
    assert doctor.check_update_health(cfg()).detail == "no problems"
    state.update(bad=["a", "b"])
    assert doctor.check_update_health(cfg()).detail == "no problems (2 broken versions skipped)"
    state.update(pending_health=True)
    assert "trying a new version" in doctor.check_update_health(cfg()).detail
    state.update(rollback={"ts": time.time() - 3600, "from": "abcdef123", "to": "0123456789", "reason": "crash"})
    row = doctor.check_update_health(cfg())
    assert row.status == "warn" and "(abcdef1 → 0123456): crash" in row.detail
    state.update(rollback={"ts": time.time() - 8 * 86400, "from": "a", "to": "b", "reason": "old"})
    assert doctor.check_update_health(cfg()).status == "ok"
    state.update(rollback="not a dict")
    assert doctor.check_update_health(cfg()).status == "ok"


def test_ocr_ready(monkeypatch):
    from alice.reflex import perceive

    monkeypatch.setattr(perceive, "ocr_available", lambda: (True, ""))
    assert doctor.check_ocr(cfg()).status == "ok"


def test_ocr_missing_without_a_package_hint(monkeypatch):
    from alice.reflex import perceive

    monkeypatch.setattr(perceive, "ocr_available", lambda: (False, "Windows has no OCR language"))
    row = doctor.check_ocr(cfg())
    assert row.status == "off" and row.detail.startswith("Windows has no OCR language;") and row.fix == ""


def test_run_all_returns_one_row_per_check_even_when_they_crash(monkeypatch):
    for name in ("check_grounding", "check_embedding", "check_calendar", "check_gmail"):
        monkeypatch.setattr(doctor, name, lambda c, network=True: (_ for _ in ()).throw(RuntimeError("down")))
    for name in ("check_memory", "check_projects", "check_sandbox", "check_greeting", "check_ocr",
                 "check_update_health"):
        monkeypatch.setattr(doctor, name, lambda c: Check("x", "ok", ""))
    monkeypatch.setattr(doctor, "check_rules", lambda c, cwd: Check("x", "ok", ""))
    rows = doctor.run_all(cfg(), network=True)
    assert len(rows) == 11
    assert [r.status for r in rows].count("fail") == 4
    assert rows[5].name == "Gmail" and rows[5].detail == "RuntimeError: down"


# ---------------------------------------------------------------- test_ref / test_refs


def test_test_ref_survives_a_broken_cache(monkeypatch):
    from alice.providers import ranking

    monkeypatch.setattr(ranking, "load_cache", lambda path=None: (_ for _ in ()).throw(OSError("bad json")))
    assert doctor.test_ref(None, "x", SimpleNamespace(models=["m1"])) == "x:m1"
    assert doctor.test_ref(None, "x", SimpleNamespace()) == ""


class Router:
    def __init__(self, ids=None, fail=False):
        self.ids, self.fail = ids or [], fail

    def client(self, name):
        if self.fail:
            raise RuntimeError("no catalog")
        return SimpleNamespace(list_models=lambda: self.ids)


def test_test_refs_order_and_skips(monkeypatch):
    from alice.providers import ranking

    results = {
        "1": {"ref": "p:bad-auth", "ok": False, "error_kind": "auth"},
        "2": {"ref": "p:gone", "ok": False, "error_kind": "not_found"},
        "3": {"ref": "p:slow", "ok": False, "error_kind": "server", "quality": 9},
        "4": {"ref": "p:good", "ok": True, "quality": 5},
        "5": {"ref": "q:other", "ok": True, "quality": 10},
    }
    monkeypatch.setattr(ranking, "load_cache", lambda path=None: {"results": results})
    refs = doctor.test_refs(Router(), "p", SimpleNamespace(models=["good", "listed"]), "p:mine", limit=4)
    assert refs == ["p:mine", "p:good", "p:slow", "p:listed"]


def test_test_refs_with_a_broken_cache_and_catalog(monkeypatch):
    from alice.providers import ranking

    monkeypatch.setattr(ranking, "load_cache", lambda path=None: (_ for _ in ()).throw(OSError("bad")))
    assert doctor.test_refs(Router(fail=True), "p", SimpleNamespace(models=[])) == []


# ---------------------------------------------------------------- short_err


@pytest.mark.parametrize(("err", "expected"), [
    ("[quota] insufficient credit balance", "out of credit or has none"),
    ("[quota] Insufficient funds on the account", "out of credit or has none"),
    ("[auth] payment_method_required", "wants a payment method: the provider requires a card on the account even for "
                                       "free use"),
    ('[not_found] {"error": {"message": "model\\nfoo  missing"}}', "no such model: model foo missing"),
    ("[weird] plain text", "plain text"),
    ("[server] ", "provider error"),
    ("no kind at all", "no kind at all"),
])
def test_short_err(err, expected):
    assert doctor.short_err(err) == expected


def test_short_err_is_cut():
    out = doctor.short_err("x" * 300, limit=20)
    assert len(out) == 20 and out.endswith("…")


# ---------------------------------------------------------------- probe_providers


def probe(monkeypatch, providers, script, **kw):
    from alice.providers import ranking
    from tests.conftest import FakeProvider, make_config

    monkeypatch.setattr(ranking, "load_cache", lambda path=None: {})
    return {r["name"]: r for r in doctor.probe_providers(
        make_config({"brain": ["auto"]}, providers), factory=lambda pc: FakeProvider(pc.name, script(pc.name)), **kw)}


def err(kind, text):
    from alice.providers.openai_compat import ProviderError

    return ProviderError(kind, text)


def test_probe_only_some_providers(monkeypatch):
    rows = probe(monkeypatch, {"a": {"base_url": "http://a", "api_key_env": "", "models": ["m"]},
                               "b": {"base_url": "http://b", "api_key_env": "", "models": ["m"]}},
                 lambda name: lambda *a, **k: "ok", only={"b"})
    assert list(rows) == ["b"] and rows["b"]["status"] == "ok" and rows["b"]["key"] == "gerekmez"


def test_probe_rejected_key_stops_at_once(monkeypatch):
    monkeypatch.setenv("AK", "k")
    calls: list[str] = []

    def script(name):
        def reply(model, *a, **k):
            calls.append(model)
            return err("auth", "invalid api key")
        return reply

    rows = probe(monkeypatch, {"a": {"base_url": "http://a", "api_key_env": "AK", "models": ["m1", "m2", "m3"]}}, script)
    assert rows["a"]["status"] == "fail" and rows["a"]["key"] == "var"
    assert rows["a"]["detail"] == "key rejected: invalid api key · check it in Connections → Keys"
    assert calls == ["m1"]


def test_probe_payment_required_stops_too(monkeypatch):
    calls: list[str] = []

    def script(name):
        def reply(model, *a, **k):
            calls.append(model)
            return err("quota", "Payment Required")
        return reply

    rows = probe(monkeypatch, {"a": {"base_url": "http://a", "api_key_env": "", "models": ["m1", "m2"]}}, script)
    assert rows["a"]["status"] == "fail" and calls == ["m1"]


def test_probe_other_errors_and_empty_answers_try_the_next_model(monkeypatch):
    def script(name):
        def reply(model, *a, **k):
            return {"m1": err("bad_request", "unsupported parameter"), "m2": "", "m3": err("garbled", "??")}[model]
        return reply

    rows = probe(monkeypatch, {"a": {"base_url": "http://a", "api_key_env": "", "models": ["m1", "m2", "m3"]}}, script)
    row = rows["a"]
    assert row["status"] == "fail" and row["model"] == "a:m3"
    assert row["detail"].startswith("?? · tried: m1: unsupported parameter; m2: empty answer; m3: ??")


def test_probe_ok_after_a_failed_first_model(monkeypatch):
    def script(name):
        def reply(model, *a, **k):
            return err("server", "502 Bad Gateway") if model == "m1" else "ok"
        return reply

    rows = probe(monkeypatch, {"a": {"base_url": "http://a", "api_key_env": "", "models": ["m1", "m2"]}}, script)
    assert rows["a"]["status"] == "ok" and rows["a"]["model"] == "a:m2"
    assert "the first one tried failed (m1: provider error: 502 Bad Gateway)" in rows["a"]["detail"]


def test_probe_emits_progress(monkeypatch):
    lines: list[str] = []
    probe(monkeypatch, {"a": {"base_url": "http://a", "api_key_env": "", "models": ["m"]}},
          lambda name: lambda *a, **k: "ok", emit=lines.append)
    assert lines == ["trying a (m)…"]


def test_check_rules_counts_rules_hooks_and_skills(tmp_path):
    from tests.conftest import make_config

    row = doctor.check_rules(make_config({"brain": ["a:m"]}), tmp_path)
    assert row.status == "ok" and row.detail.startswith("permission rules ") and "skills " in row.detail


def test_test_ref_prefers_the_explicit_then_the_best_measured(monkeypatch):
    from alice.providers import ranking

    results = {"1": {"ref": "x:low", "ok": True, "quality": 2}, "2": {"ref": "x:high", "ok": True, "quality": 8},
               "3": {"ref": "x:broken", "ok": False, "quality": 9}, "4": {"ref": "y:other", "ok": True, "quality": 10}}
    monkeypatch.setattr(ranking, "load_cache", lambda path=None: {"results": results})
    assert doctor.test_ref(None, "x", SimpleNamespace(models=["m"]), "x:hand") == "x:hand"
    assert doctor.test_ref(None, "x", SimpleNamespace(models=["m"])) == "x:high"


def test_test_refs_credit_provider_takes_the_cheapest_from_the_catalog(monkeypatch):
    from alice.providers import ranking

    monkeypatch.setattr(ranking, "load_cache", lambda path=None: {})
    catalog = [{"id": "models/big-pro"}, {"name": "tiny-nano"}, {"id": "some-flash"}, {"id": ""}]
    refs = doctor.test_refs(Router(catalog), "v", SimpleNamespace(models=[], auto=False), limit=3)
    assert refs == ["v:tiny-nano", "v:some-flash", "v:big-pro"]


def test_test_refs_auto_provider_sorts_the_catalog_by_quality(monkeypatch):
    from alice.providers import ranking

    monkeypatch.setattr(ranking, "load_cache", lambda path=None: {})
    top = ranking.UNKNOWN_QUALITY
    monkeypatch.setattr(ranking, "quality", lambda ref: {"s:good": top + 2, "s:ok": top + 1}.get(ref))
    refs = doctor.test_refs(Router([{"id": "unknown"}, {"id": "ok"}, {"id": "good"}]), "s", SimpleNamespace(models=[]))
    assert refs[:2] == ["s:good", "s:ok"] and "s:unknown" in refs


def test_probe_disabled_providers_say_why(monkeypatch):
    monkeypatch.delenv("NOKEY", raising=False)
    monkeypatch.delenv("UNSET_ACCOUNT_ID_FOR_TEST", raising=False)
    rows = probe(monkeypatch, {
        "nokey": {"base_url": "http://n", "api_key_env": "NOKEY", "models": ["m"]},
        "acct": {"base_url": "http://x/${UNSET_ACCOUNT_ID_FOR_TEST}/v1", "api_key_env": "", "models": ["m"]},
    }, lambda name: lambda *a, **k: "ok")
    assert rows["nokey"]["key"] == "yok" and rows["nokey"]["detail"] == "no key (NOKEY)"
    assert rows["acct"]["detail"] == "account ID missing" and rows["acct"]["status"] == "off"


def test_probe_uses_the_model_written_in_a_role(monkeypatch):
    from alice.providers import ranking
    from tests.conftest import FakeProvider, make_config

    monkeypatch.setattr(ranking, "load_cache", lambda path=None: {})
    asked: list[str] = []

    def reply(model, *a, **k):
        asked.append(model)
        return "ok"

    rows = doctor.probe_providers(make_config({"brain": ["auto", "a:chosen"]},
                                              {"a": {"base_url": "http://a", "api_key_env": "", "models": ["m"]}}),
                                  factory=lambda pc: FakeProvider(pc.name, reply))
    assert rows[0]["model"] == "a:chosen" and asked == ["chosen"]


def test_probe_credit_provider_tries_one_model_and_says_it_uses_credit(monkeypatch):
    from alice.providers import ranking
    from tests.conftest import FakeProvider, make_config

    class Catalog(FakeProvider):
        def list_models(self):
            return [{"id": "big-pro"}, {"id": "small-mini"}]

    monkeypatch.setattr(ranking, "load_cache", lambda path=None: {})
    rows = doctor.probe_providers(make_config({"brain": ["auto"]},
                                              {"v": {"base_url": "http://v", "api_key_env": "", "auto": False}}),
                                  factory=lambda pc: Catalog(pc.name, lambda *a, **k: "ok"))
    assert rows[0]["model"] == "v:small-mini" and rows[0]["detail"].endswith(" · uses credit (very little)")


def test_probe_key_present_but_no_model_known(monkeypatch):
    monkeypatch.setenv("SK", "k")
    rows = probe(monkeypatch, {"s": {"base_url": "http://s", "api_key_env": "SK"}}, lambda name: lambda *a, **k: "ok")
    assert rows["s"]["status"] == "off" and "model list couldn't be fetched" in rows["s"]["detail"]


def test_probe_local_model_that_is_not_running(monkeypatch):
    rows = probe(monkeypatch, {"local": {"base_url": "http://localhost:1/v1", "api_key_env": "", "models": ["m"]}},
                 lambda name: lambda *a, **k: err("unreachable", "could not connect (local)"))
    assert rows["local"]["status"] == "off" and "fine if you didn't install it" in rows["local"]["detail"]


def test_probe_timeout_in_the_old_wording(monkeypatch):
    rows = probe(monkeypatch, {"a": {"base_url": "http://a", "api_key_env": "", "models": ["m"]}},
                 lambda name: lambda *a, **k: err("network", "zaman aşımı (ReadTimeout)"), timeout=12)
    assert rows["a"]["status"] == "fail" and rows["a"]["detail"].startswith("no answer in 12 s")


@pytest.mark.parametrize("text", ["timed out (ReadTimeout)", "connection timed out (a)",
                                  "timed out: the model hasn't given its first answer for 30 s"])
def test_probe_timeout_in_the_current_wording(monkeypatch, text):
    rows = probe(monkeypatch, {"a": {"base_url": "http://a", "api_key_env": "", "models": ["m"]}},
                 lambda name: lambda *a, **k: err("network", text), timeout=12)
    assert rows["a"]["status"] == "fail" and rows["a"]["detail"].startswith("no answer in 12 s")


def test_ocr_missing_package_gets_the_install_hint(monkeypatch):
    from alice import deps
    from alice.reflex import perceive

    why = "the OCR package isn't installed in this Python (ALICE installs it at startup), by hand: pip install winrt"
    monkeypatch.setattr(perceive, "ocr_available", lambda: (False, why))
    monkeypatch.setattr(deps, "install_command", lambda pkgs: "py -m pip install winrt-runtime")
    row = doctor.check_ocr(cfg())
    assert row.status == "off"
    assert row.fix == "ALICE installs missing packages itself on start; right now: py -m pip install winrt-runtime"
