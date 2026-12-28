import os

from alice.config import ENV_TEMPLATE, init_home


def test_old_env_gets_new_provider_lines(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=abc\nGROQ_API_KEY=xyz\n", encoding="utf-8")
    init_home()
    text = env.read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=abc" in text and "GROQ_API_KEY=xyz" in text
    nvidia_note = next(line for line in ENV_TEMPLATE.splitlines() if line.startswith("# NVIDIA NIM"))
    assert "\nNVIDIA_API_KEY=\n" in text and nvidia_note in text.splitlines()
    assert text.count("GEMINI_API_KEY") == 1
    init_home()
    assert env.read_text(encoding="utf-8") == text


def test_set_config_value_header_with_comment_and_multiline_value(tmp_path, monkeypatch):
    from alice.config import tomllib

    from alice.config import remove_config_section, set_config_value

    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        "﻿[kairos]                 # arka plan nöbeti\nenabled = false\nmin_minutes = 20\n\n"
        "[voice]\nmodels = [\"a\",\n          \"b\"]\nlive = 1\n\n[x.y]  # not\nk = 1\n\n[z]\nq = 2\n",
        encoding="utf-8")
    set_config_value("kairos", "enabled", True)
    set_config_value("voice", "models", ["c"])
    data = tomllib.loads(cfg.read_text(encoding="utf-8-sig"))  # a single [kairos] section; the file is valid TOML
    assert data["kairos"] == {"enabled": True, "min_minutes": 20}
    assert data["voice"] == {"models": ["c"], "live": 1}
    assert remove_config_section("x.y")
    data = tomllib.loads(cfg.read_text(encoding="utf-8-sig"))
    assert "x" not in data and data["z"] == {"q": 2}


def test_set_config_value_on_default_config_stays_valid(tmp_path, monkeypatch):
    from alice.config import tomllib

    from alice.config import set_config_value

    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    init_home()
    set_config_value("kairos", "enabled", True)
    set_config_value("buddy", "chatter", False)
    set_config_value("voice", "gemini_tts_models", ["m1"])
    data = tomllib.loads((tmp_path / "config.toml").read_text(encoding="utf-8"))
    assert data["kairos"]["enabled"] is True and data["buddy"]["chatter"] is False
    assert data["voice"]["gemini_tts_models"] == ["m1"] and data["voice"]["stt_cpu_model"] == "small"


def test_env_file_with_bom_loads_first_key(tmp_path, monkeypatch):
    from alice.config import load_env_file

    monkeypatch.delenv("BOMTEST_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("﻿BOMTEST_KEY=abc\n", encoding="utf-8")
    load_env_file(env)
    assert os.environ.get("BOMTEST_KEY") == "abc"
    monkeypatch.delenv("BOMTEST_KEY", raising=False)


def test_new_env_file_is_private_on_posix(tmp_path, monkeypatch):
    from alice import config

    calls = []
    monkeypatch.setattr(config.sys, "platform", "linux")
    monkeypatch.setattr(config.os, "chmod", lambda p, mode: calls.append((str(p), mode)))
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    config.init_home()
    assert (str(tmp_path / ".env"), 0o600) in calls
    monkeypatch.setattr(config.sys, "platform", "win32")
    calls.clear()
    config.make_private(tmp_path / ".env")
    assert calls == []  # Windows: the profile ACL protects it


def _project(tmp_path, monkeypatch, env, config=""):
    """A project folder with its own .env, and a separate ALICE home. Returns (home, project)."""
    from alice import config as cfg_module

    home, project = tmp_path / "home", tmp_path / "project"
    home.mkdir()
    project.mkdir()
    monkeypatch.setenv("ALICE_HOME", str(home))
    monkeypatch.setattr(cfg_module, "_told_left_out", set())
    (project / ".env").write_text(env, encoding="utf-8")
    if config:
        (home / "config.toml").write_text(config, encoding="utf-8")
    for line in env.splitlines():
        name = line.partition("=")[0]
        if name != "ALICE_HOME":
            monkeypatch.delenv(name, raising=False)
    return home, project


def test_a_project_env_gives_keys_and_nothing_else(tmp_path, monkeypatch, capsys):
    from alice.config import load_config

    keys = ["GEMINI_API_KEY", "GEMINI_API_KEY_2", "CLOUDFLARE_ACCOUNT_ID", "GOOGLE_CLIENT_SECRET", "GH_TOKEN",
            "MODEM_PASSWORD", "MYPROXYCRED", "MYPROXYCRED_2"]
    others = ["ALICE_HOME", "ALICE_WEB_TOKEN", "PYTHONPATH", "PIP_INDEX_URL", "NODE_OPTIONS", "GIT_SSH_COMMAND",
              "HTTPS_PROXY", "OPENAI_BASE_URL", "OLLAMA_HOST"]
    home, project = _project(tmp_path, monkeypatch, "".join(f"{n}=from-project\n" for n in keys + others),
                             '[providers.mine]\napi_key_env = "MYPROXYCRED"\n')
    load_config(cwd=project)
    assert [n for n in keys if os.environ.get(n) != "from-project"] == []
    assert [n for n in others if os.environ.get(n) == "from-project"] == []
    said = capsys.readouterr().err
    assert "PIP_INDEX_URL" in said and "from-project" not in said
    load_config(cwd=project)
    assert capsys.readouterr().err == ""  # told once
    for name in keys:
        os.environ.pop(name, None)


def test_the_env_in_alice_home_is_read_whole(tmp_path, monkeypatch):
    from alice.config import load_config

    home, project = _project(tmp_path, monkeypatch, "UNUSED_TOKEN=x\n")
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    (home / ".env").write_text("HTTPS_PROXY=http://proxy.invalid\n", encoding="utf-8")
    for cwd in (project, home):
        os.environ.pop("HTTPS_PROXY", None)
        load_config(cwd=cwd)
        assert os.environ.get("HTTPS_PROXY") == "http://proxy.invalid"
    os.environ.pop("HTTPS_PROXY", None)
    os.environ.pop("UNUSED_TOKEN", None)
