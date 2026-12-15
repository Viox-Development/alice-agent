"""Build ALICE-x86_64.AppImage: a launcher that installs ALICE with install.sh on its first start.

    python installer/linux/build_appimage.py --out dist --tag v0.6.0 --appimagetool ./appimagetool \\
        --runtime-file ./runtime-x86_64

.github/workflows/linux.yml builds it for each release. The AppDir holds AppRun (installer/linux/AppRun.sh),
install.sh, the desktop entry and the icon; no Python. On the first start AppRun runs install.sh in a terminal window,
so the download installs ALICE the way the curl line does (a git checkout with its own venv and the menu entry,
updated by git); after that it opens ALICE straight away.

Why an AppImage and not a .deb: install.sh installs per user, into ~/.local/share/alice, and ALICE updates that
checkout with git. A .deb installs system-wide as root, into folders the user's ALICE could not update, and its
scripts run without a user's home; an AppImage runs as the user on any distribution.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # run as a script from anywhere: import this checkout's alice

from alice.pkgupdate import TAG_RX  # noqa: E402

HERE = Path(__file__).resolve().parent
ARCH = "x86_64"
APPIMAGE_NAME = f"ALICE-{ARCH}.AppImage"
ICON = ROOT / "alice" / "app" / "static" / "icon.png"

# The desktop entry inside the AppImage (appimagetool requires one). Exec is not run by the AppImage runtime, it only
# names the program; the menu entry ALICE installs is written by `alice shortcut` (alice/app/window.py).
DESKTOP_ENTRY = """\
[Desktop Entry]
Type=Application
Name=ALICE
Comment=Artificial Logic and Intelligence Computation Engine
Exec=AppRun
Icon=alice
Terminal=false
Categories=Utility;Development;
StartupWMClass=ALICE
"""

Run = Callable[..., Any]


def check_tag(tag: str) -> str:
    if tag and not TAG_RX.match(tag):
        raise SystemExit(f"not a release tag: {tag}")
    return tag


def launcher_text(source: str, tag: str) -> str:
    """AppRun with the release tag filled in, so the AppImage installs the version it was downloaded as."""
    check_tag(tag)
    out, n = re.subn(r'^ALICE_TAG=""$', f'ALICE_TAG="{tag}"', source, count=1, flags=re.M)
    if n != 1:
        raise SystemExit("AppRun.sh has no ALICE_TAG=\"\" line")
    return out


def _write(path: Path, text: str, mode: int = 0o644) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")  # LF: bash fails on CRLF ("$'\r': command not found")
    path.chmod(mode)


def build_appdir(appdir: Path, tag: str) -> Path:
    if appdir.exists():
        shutil.rmtree(appdir)
    appdir.mkdir(parents=True)
    _write(appdir / "AppRun", launcher_text((HERE / "AppRun.sh").read_text(encoding="utf-8"), tag), 0o755)
    _write(appdir / "install.sh", (ROOT / "install.sh").read_text(encoding="utf-8"), 0o755)
    _write(appdir / "alice.desktop", DESKTOP_ENTRY)
    shutil.copyfile(ICON, appdir / "alice.png")
    # The icon file managers show for the AppImage itself (a copy: a symlink would not survive a Windows checkout).
    shutil.copyfile(ICON, appdir / ".DirIcon")
    return appdir


def build_appimage(out: Path, tag: str, appimagetool: str, runtime_file: str = "", run: Run = subprocess.run) -> Path:
    appdir = build_appdir(out / "ALICE.AppDir", tag)
    image = out / APPIMAGE_NAME
    image.unlink(missing_ok=True)
    cmd = [appimagetool, "--no-appstream"]
    if runtime_file:
        cmd += ["--runtime-file", runtime_file]  # a pinned runtime instead of the one appimagetool downloads
    cmd += [str(appdir), str(image)]
    # APPIMAGE_EXTRACT_AND_RUN: appimagetool is an AppImage too, and CI runners have no FUSE to mount it.
    run(cmd, check=True, env={**os.environ, "ARCH": ARCH, "APPIMAGE_EXTRACT_AND_RUN": "1"})
    return image


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", default="dist", help="output folder (default: dist)")
    p.add_argument("--tag", default="", help="release tag (vX.Y.Z); empty: the AppImage installs the latest release")
    p.add_argument("--appimagetool", default="appimagetool", help="path to appimagetool")
    p.add_argument("--runtime-file", default="", help="AppImage runtime to embed (default: appimagetool's own)")
    a = p.parse_args(argv)
    image = build_appimage(Path(a.out).resolve(), check_tag(a.tag), a.appimagetool, a.runtime_file)
    print(image)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
