"""The deploy scripts, checked as text: what a real run on a machine showed must hold stays so."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SH = (ROOT / "scripts" / "deploy_oracle.sh").read_text(encoding="utf-8")
PS1 = (ROOT / "scripts" / "deploy_oracle.ps1").read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize("name", ["deploy_oracle.sh", "server/alice-backup"])
def test_bash_reads_the_scripts(name):
    subprocess.run(["bash", "-n", str(ROOT / "scripts" / name)], check=True)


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
