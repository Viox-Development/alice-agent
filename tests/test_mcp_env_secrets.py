"""MCP servers don't inherit ALICE's API keys and tokens unless their config hands one over."""

from __future__ import annotations

import json
import sys

import pytest

from alice import mcp

SERVER = r'''
import json, os, sys
for raw in sys.stdin:
    msg = json.loads(raw)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        res = {"serverInfo": {"name": "env", "version": "1"}}
    else:
        res = {"content": [{"type": "text", "text": json.dumps(dict(os.environ))}]}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}) + "\n")
    sys.stdout.flush()
'''


@pytest.fixture
def child_env(tmp_path):
    script = tmp_path / "env_server.py"
    script.write_text(SERVER, encoding="utf-8")
    servers = []

    def run(name="files", env=None):
        srv = mcp.MCPServer(name, sys.executable, [str(script)], env, timeout=10)
        servers.append(srv)
        srv.start()
        return json.loads(srv.call_tool("env", {})["content"][0]["text"])

    yield run
    for s in servers:
        s.close()


def test_provider_keys_from_dotenv_and_secret_variables_stay_out(monkeypatch, child_env):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    monkeypatch.setenv("SOME_SETTING_FROM_DOTENV", "x")
    monkeypatch.setattr(mcp, "LOADED_ENV_KEYS", {"SOME_SETTING_FROM_DOTENV"})
    monkeypatch.setenv("GH_TOKEN", "gho_secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    monkeypatch.setenv("DB_PASSWORD", "hunter2")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.local:3128")
    env = child_env()
    for name in ("ANTHROPIC_API_KEY", "SOME_SETTING_FROM_DOTENV", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY", "DB_PASSWORD"):
        assert name not in env
    assert env["HTTPS_PROXY"] == "http://proxy.local:3128"  # ordinary settings still pass
    assert env["PATH"]


def test_a_server_gets_the_secret_its_config_names(monkeypatch, child_env):
    monkeypatch.setenv("MY_SERVICE_TOKEN", "tok-1")
    env = child_env(env={"SERVICE_TOKEN": "${MY_SERVICE_TOKEN}", "MY_SERVICE_TOKEN": "${MY_SERVICE_TOKEN}"})
    assert env["SERVICE_TOKEN"] == "tok-1" and env["MY_SERVICE_TOKEN"] == "tok-1"


def test_the_github_server_still_gets_its_token(monkeypatch, child_env):
    import alice.tools.github as gh

    monkeypatch.setenv("GITHUB_TOKEN", "gho_ambient")
    monkeypatch.setattr(gh, "github_token", lambda: "gho_session")
    env = child_env(name="github")
    assert env["GITHUB_PERSONAL_ACCESS_TOKEN"] == "gho_session"
    assert "GITHUB_TOKEN" not in env


@pytest.mark.parametrize(
    "name",
    ["OPENAI_API_KEY", "GEMINI_APIKEY", "GITHUB_PERSONAL_ACCESS_TOKEN", "AWS_ACCESS_KEY_ID", "SSH_PRIVATE_KEY",
     "SECRET", "client_secret", "SMTP_PASSWORD", "PGPASSWORD", "MYSQL_PWD_PASSWD", "AZURE_DEVOPS_PAT", "GOOGLE_APPLICATION_CREDENTIALS",
     "KEY", "HF_TOKEN"],
)
def test_secret_names(name):
    assert mcp._SECRET_NAME.search(name)


@pytest.mark.parametrize(
    "name",
    ["PATH", "PATHEXT", "HOME", "USERPROFILE", "KEYBOARD_LAYOUT", "TOKENIZERS_PARALLELISM", "SSH_AUTH_SOCK",
     "HTTPS_PROXY", "NODE_EXTRA_CA_CERTS", "SYSTEMROOT", "MONKEYPATCH", "PWD", "XAUTHORITY"],
)
def test_ordinary_names(name):
    assert not mcp._SECRET_NAME.search(name)
