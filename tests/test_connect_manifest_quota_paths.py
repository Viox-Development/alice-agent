"""Remaining paths of alice/connect/manifest.py (validation errors, wrong value types) and alice/quota_watch.py
(reading the proxy's accounts, the background run). No network: the proxy calls are faked."""

from __future__ import annotations

import pytest

from alice import quota_watch as qw
from alice.connect import manifest as mf
from tests.conftest import make_config

GOOD = """
name = "iyi"
base_url = "https://example.com/api"

[actions.list]
path = "/items"
"""


def _data(action=None, **top):
    d = {"name": "demo", "base_url": "https://example.com", "actions": {"a": action if action is not None else {}}}
    d.update(top)
    return d


# ================================================================== manifest: validation messages


@pytest.mark.parametrize("action,want", [
    ("not a table", "action a: must be a table"),
    ({"method": "HEAD"}, "action a: method must be GET | POST"),
    ({"params": {"q": "text"}}, "parameter q: must be a table"),
    ({"params": {"q": {"into": "cookie"}}}, "parameter q: into must be query|path|body|header|template"),
])
def test_action_and_param_errors(action, want):
    with pytest.raises(mf.ManifestError, match=want.replace("|", r"\|")):
        mf.parse(_data(action))


@pytest.mark.parametrize("auth,want", [
    ("token", "auth: must be a table"),
    ({"kind": "basic"}, "auth.kind must be none | api_key"),
    ({"kind": "oauth2", "authorize_url": "https://a", "client_id_env": "ID"}, "oauth2 needs authorize_url, token_url"),
    ({"kind": "bearer", "env": "TOKEN", "place": "cookie"}, "auth.place must be query or header"),
])
def test_auth_errors(auth, want):
    with pytest.raises(mf.ManifestError, match=want.replace("|", r"\|")):
        mf.parse(_data(auth=auth))


def test_no_actions_message_is_english():
    with pytest.raises(mf.ManifestError, match=r"at least one \[actions.<name>\] table is needed"):
        mf.parse(_data(actions={}))


# ================================================================== manifest: wrong value types


@pytest.mark.parametrize("data", [
    _data({"params": ["q"]}),
    _data({"limit": "many"}),
    _data({"headers": "Accept: json"}),
    _data({"body": [1, 2]}),
    _data({"cache_seconds": "soon"}),
    _data({"fields": 5}),
    _data(auth={"kind": "bearer", "env": "TOKEN", "redirect_port": "auto"}),
    _data(actions=["a"]),
])
def test_wrong_value_type_is_a_manifest_error(data):
    # These used to escape as AttributeError/TypeError/ValueError, which discover() did not catch.
    with pytest.raises(mf.ManifestError, match="demo: a value has the wrong type"):
        mf.parse(data)


def test_one_bad_value_does_not_hide_the_other_definitions(tmp_path, monkeypatch):
    d = tmp_path / "connect"
    d.mkdir()
    (d / "iyi.toml").write_text(GOOD, encoding="utf-8")
    (d / "kotu.toml").write_text(GOOD.replace('"iyi"', '"kotu"') + "params = [\"q\"]\n", encoding="utf-8")
    monkeypatch.setattr(mf, "user_dir", lambda: d)
    seen = []
    found, errors = mf.discover(make_config({"brain": ["a:m"]}), emit=seen.append)
    assert "iyi" in found and "kotu" not in found
    assert len(errors) == 1 and "kotu" in errors[0]
    assert seen and seen[0].startswith("connection definition skipped:")


@pytest.mark.parametrize("key,where", [("scopes", "auth"), ("enum", "param"), ("fields", "action")])
def test_a_bare_string_list_is_one_item(key, where):
    if where == "auth":
        m = mf.parse(_data(auth={"kind": "oauth2", "authorize_url": "https://a", "token_url": "https://t",
                                 "client_id_env": "ID", "scopes": "read"}))
        assert m.auth.scopes == ["read"]
    elif where == "param":
        m = mf.parse(_data({"params": {"q": {"enum": "only"}}}))
        assert m.actions["a"].params["q"].enum == ["only"]
    else:
        m = mf.parse(_data({"fields": "title"}))
        assert m.actions["a"].fields == ["title"]


def test_list_values_still_work():
    m = mf.parse(_data({"fields": ["a", 2], "params": {"q": {"enum": ["x", "y"]}}}))
    assert m.actions["a"].fields == ["a", "2"]
    assert m.actions["a"].params["q"].enum == ["x", "y"]


# ================================================================== quota_watch: proxy accounts


def test_proxy_accounts_when_proxy_is_off(monkeypatch):
    from alice.app import cliproxy

    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": False})
    monkeypatch.setattr(cliproxy, "_req", lambda *a: pytest.fail("the proxy must not be asked"))
    assert qw.proxy_accounts() == []


@pytest.mark.parametrize("reply,count", [
    ({"files": [{"id": "claude-a.json", "email": "a@example.com"}, "junk", {"id": "codex-b.json"}]}, 2),
    ({"files": None}, 0),
    (["not", "a", "dict"], 0),
])
def test_proxy_accounts_reads_credentials(monkeypatch, reply, count):
    from alice.app import cliproxy

    asked = []
    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": True})
    monkeypatch.setattr(cliproxy, "_req", lambda method, path: asked.append((method, path)) or reply)
    accs = qw.proxy_accounts()
    assert asked == [("GET", "/v8/management/credentials")]
    assert len(accs) == count
    if count:
        assert accs[0]["email"] == "a@example.com"


def _account(pct):
    return {"name": "claude-a", "email": "a@example.com", "provider": "claude", "provider_name": "Claude",
            "ready": True, "quota": {"percent": pct, "windows": [{"label": "5h", "percent": pct, "reset": 0}]}}


def test_background_run_sends_each_warning():
    got = []
    w = qw.QuotaWatch(got.append, fetch=lambda: [_account(96)])
    w._run()
    assert len(got) == 1 and "used 96% of its 5h quota" in got[0]
    w._run()  # same window, same level: said once
    assert len(got) == 1


def test_background_run_ignores_a_broken_proxy():
    def boom():
        raise OSError("proxy down")

    got = []
    qw.QuotaWatch(got.append, fetch=boom)._run()
    assert got == []
