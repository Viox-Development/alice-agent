"""The deploy scripts, checked as text: what a real run on a machine showed must hold stays so."""

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SH = (ROOT / "scripts" / "deploy_oracle.sh").read_text(encoding="utf-8")
PS1 = (ROOT / "scripts" / "deploy_oracle.ps1").read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize("name", ["deploy_oracle.sh", "server/alice-backup", "server/alice-mail"])
def test_bash_reads_the_scripts(name):
    subprocess.run(["bash", "-n", str(ROOT / "scripts" / name)], check=True)


@pytest.mark.parametrize("name", ["deploy_oracle.sh", "server/alice-backup", "server/alice-mail"])
def test_an_older_bash_reads_the_scripts_too(name):
    """bash 3.2 (macOS) counts the quotes of a here-document inside $( ): one apostrophe there breaks the rest of the file."""
    text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
    for m in re.finditer(r"\$\([^\n]*<<'(\w+)'[^\n]*\n(.*?)\n\1\n", text, re.S):
        odd = [line for line in m[2].splitlines() if line.count("'") % 2]
        assert not odd, f"an apostrophe alone, in {name}: {odd}"


def test_the_backup_comes_before_anything_changes():
    backup = SH.index('step "backup"')
    for later in ('step "packages"', "apt-get update", "useradd", 'point_to "$NEW"'):
        assert backup < SH.rindex(later), later


def test_the_switch_can_go_back():
    switch = SH.index('step "switch"')
    assert SH.index("trap ", switch) < SH.index('point_to "$NEW"')


def test_nothing_is_removed_through_a_variable_that_may_be_empty():
    for args in re.findall(r"\brm -\S+ (?:-- )?([^;|&\n]*)", SH):
        assert not re.search(r"\$(?!\{\w+:\?\})", args), args


def test_the_pc_script_suits_windows_powershell():
    """5.1 reads a file without a BOM in the PC's old code page, and loses double quotes inside an argument."""
    assert PS1.isascii()
    for line in PS1.splitlines():
        if 'Remote "' in line:
            assert '`"' not in line, line
    assert "/tmp/" not in PS1


def new_config(tmp_path, text, want="", most="", web=""):
    """config.toml after the deploy's own program has been over it."""
    program = SH.split("<<'PY'\n")[1].split("\nPY\n")[0]
    assert "public_host" in program
    (tmp_path / "now.toml").write_text(text, encoding="utf-8")
    env = {**os.environ, "NOW": str(tmp_path / "now.toml"), "OUT": str(tmp_path / "out.toml"), "WANT": want, "MOST": most, "WEB": web}
    said = subprocess.run([sys.executable, "-c", program], env=env, capture_output=True, text=True, check=True).stdout
    return said.strip(), tomllib.loads((tmp_path / "out.toml").read_text(encoding="utf-8"))


def test_a_new_name_keeps_the_old_one_answering(tmp_path):
    first = '[server]\npublic_host = "1-2-3-4.sslip.io"\nmax_accounts = 50\n\n[server.mail]\nhost = "smtp.example.com"\n'
    host, got = new_config(tmp_path, first, want="account.example.com")
    assert host == "account.example.com"
    assert got["server"] == {"public_host": "account.example.com", "former_hosts": ["1-2-3-4.sslip.io"], "max_accounts": 50,
                             "mail": {"host": "smtp.example.com"}}
    text = (tmp_path / "out.toml").read_text(encoding="utf-8")
    assert new_config(tmp_path, text)[1] == got  # the next deploy, without a name
    host, back = new_config(tmp_path, text, want="1-2-3-4.sslip.io")
    assert back["server"]["former_hosts"] == ["account.example.com"]
    assert "former_hosts" not in new_config(tmp_path, "", want="account.example.com", most="5")[1]["server"]


def test_the_browser_version_is_off_until_it_gets_a_name(tmp_path):
    first = '[server]\npublic_host = "account.example.com"\n\n[server.mail]\nhost = "smtp.example.com"\n'
    assert "web" not in new_config(tmp_path, first)[1]["server"]
    _host, got = new_config(tmp_path, first, web="app.example.com")
    assert got["server"] == {"public_host": "account.example.com", "workspace_app_slots": 1000, "web": {"host": "app.example.com"},
                             "mail": {"host": "smtp.example.com"}}
    text = (tmp_path / "out.toml").read_text(encoding="utf-8").replace("= 1000", "= 300").replace("[server.web]\n", "[server.web]\nmax_running = 4\n")
    assert new_config(tmp_path, text)[1]["server"]["web"] == {"host": "app.example.com", "max_running": 4}  # kept
    again = new_config(tmp_path, text, web="a.example.com")[1]["server"]
    assert again["web"] == {"host": "a.example.com", "max_running": 4} and again["workspace_app_slots"] == 300


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")
def test_the_two_sites_of_caddy():
    part = "quiet_log() {" + SH.split("quiet_log() {")[1].split("} > /etc/caddy/Caddyfile.new")[0] + "}"

    def sites(web):
        env = {**os.environ, "HOST": "account.example.com", "FORMER": "old.example.com", "EMAIL": "", "API_PORT": "8445", "WEB": web}
        return subprocess.run(["bash", "-euo", "pipefail", "-c", part], env=env, capture_output=True, text=True, check=True).stdout

    alone, both = sites(""), sites("app.example.com")
    assert both.startswith(alone) and "app.example.com" not in alone and alone.count("log {") == 1
    web = both.removeprefix(alone)
    assert web.startswith("\napp.example.com {") and "max_size 33MB" in web and "flush_interval -1" in web and "log {" in web
    assert alone.count("{") == alone.count("}") and web.count("{") == web.count("}")
    assert "NoNewPrivileges=yes" in SH.split('"$READY"/alice-api.service <<EOF')[1].split("\nEOF")[0]


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize(("leads_to", "config", "goes_on"), [
    ("192.0.2.1", True, True), ("192.0.2.9", True, False), ("", True, False), ("192.0.2.1", False, True)])
def test_a_new_name_must_lead_to_this_server_first(tmp_path, leads_to, config, goes_on):
    check = "# A new name" + SH.split("# A new name")[1].split("\nstep() {")[0]
    if config:
        (tmp_path / "config.toml").write_text('[server]\npublic_host = "old.example.com"\n', encoding="utf-8")
    names = tmp_path / "getent"
    names.write_text(f"""#!/bin/sh
case "$2" in old.example.com) echo "192.0.2.1 STREAM";; *) [ -n "{leads_to}" ] && echo "{leads_to} STREAM";; esac
""", encoding="utf-8")
    names.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "CFG": str(tmp_path / "config.toml"),
           "HOST": "account.example.com", "WEB": ""}
    done = subprocess.run(["bash", "-euo", "pipefail", "-c", check + "\necho went on"], env=env, capture_output=True, text=True)
    assert ("went on" in done.stdout) == goes_on and (done.returncode == 0) == goes_on
    assert goes_on or "Nothing was changed." in done.stderr
