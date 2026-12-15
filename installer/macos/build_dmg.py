"""Build ALICE-macOS.dmg: an unsigned ALICE.app on a disk image, next to a link to /Applications.

    python installer/macos/build_dmg.py --out dist --tag v0.6.0

Runs on macOS (osacompile, codesign, hdiutil); .github/workflows/macos.yml builds it for each release. ALICE.app is
the same kind of AppleScript applet `alice shortcut` makes (alice/app/window.py), with two scripts in its Resources:
launch.sh (installer/macos/launch.sh) and install.sh. On the first start the app runs install.sh in a Terminal
window, so the download installs ALICE the way the curl line does (a git checkout with its own venv, updated by git);
after that it opens ALICE straight away.
"""

from __future__ import annotations

import argparse
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # run as a script from anywhere: import this checkout's alice

from alice.app import window  # noqa: E402
from alice.pkgupdate import TAG_RX  # noqa: E402

HERE = Path(__file__).resolve().parent
DMG_NAME = "ALICE-macOS.dmg"
APP_NAME = "ALICE.app"
BUNDLE_ID = "com.hayatexe.alice"  # the Android app's id too
ICON = ROOT / "alice" / "app" / "static" / "icon.png"
HDIUTIL_TRIES = 3

# The applet: everything else is in launch.sh, which can be tested without a Mac. Exit 3 from "start" means ALICE is
# not installed yet; the install runs in Terminal so its progress (and any missing-package hint) is visible.
APPLESCRIPT = """\
set launcher to quoted form of POSIX path of (path to resource "launch.sh")
try
\tdo shell script "/bin/bash " & launcher & " start"
on error errText number errNum
\tif errNum is 3 then
\t\ttell application "Terminal"
\t\t\tactivate
\t\t\tdo script "/bin/bash " & launcher & " install"
\t\tend tell
\telse
\t\tdisplay alert "ALICE could not start" message errText as critical
\tend if
end try
"""

Run = Callable[..., Any]


def check_tag(tag: str) -> str:
    if tag and not TAG_RX.match(tag):
        raise SystemExit(f"not a release tag: {tag}")
    return tag


def bundle_version(tag: str, pyproject: Path = ROOT / "pyproject.toml") -> str:
    """CFBundleShortVersionString: numbers only (v0.5.1-beta.1 -> 0.5.1); without a tag, pyproject's version."""
    if tag:
        return tag[1:].split("-", 1)[0]
    m = re.search(r'^version = "([^"]+)"', pyproject.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else "0.0.0"


def launcher_text(source: str, tag: str) -> str:
    """launch.sh with the release tag filled in, so the app installs the version it was downloaded as."""
    check_tag(tag)
    out, n = re.subn(r'^ALICE_TAG=""$', f'ALICE_TAG="{tag}"', source, count=1, flags=re.M)
    if n != 1:
        raise SystemExit("launch.sh has no ALICE_TAG=\"\" line")
    return out


def info_plist(data: dict[str, Any], version: str, tag: str) -> dict[str, Any]:
    out = dict(data)
    out.update({
        "CFBundleName": "ALICE",
        "CFBundleDisplayName": "ALICE",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "CFBundleGetInfoString": f"ALICE {tag or version}",
        "CFBundleIconFile": "applet",
        # Shown in macOS's "ALICE wants to control Terminal" prompt on the first start.
        "NSAppleEventsUsageDescription": "ALICE opens Terminal once to install itself and show the progress.",
    })
    # A newer osacompile names an icon in Assets.car; that one would win over applet.icns.
    out.pop("CFBundleIconName", None)
    return out


def write_icon(resources: Path, icon: Path = ICON) -> None:
    from PIL import Image  # a dependency of ALICE itself

    with Image.open(icon) as im:
        im.convert("RGBA").save(resources / "applet.icns")
    (resources / "Assets.car").unlink(missing_ok=True)


def build_app(app: Path, tag: str, compile_app: Callable[[Path, str], Path] = window.compile_mac_app) -> Path:
    """ALICE.app: the applet, its scripts, icon and Info.plist. Not signed yet (sign() after the last change)."""
    if app.exists():
        shutil.rmtree(app)
    compile_app(app, APPLESCRIPT)
    resources = app / "Contents" / "Resources"
    resources.mkdir(parents=True, exist_ok=True)
    launch = resources / "launch.sh"
    launch.write_text(launcher_text((HERE / "launch.sh").read_text(encoding="utf-8"), tag), encoding="utf-8",
                      newline="\n")
    shutil.copyfile(ROOT / "install.sh", resources / "install.sh")
    for f in (launch, resources / "install.sh"):
        f.chmod(0o755)
    write_icon(resources)
    plist = app / "Contents" / "Info.plist"
    with plist.open("rb") as fh:
        data = plistlib.load(fh)
    with plist.open("wb") as fh:
        plistlib.dump(info_plist(data, bundle_version(tag), tag), fh)
    return app


def sign(app: Path, run: Run = subprocess.run) -> None:
    """Ad-hoc signature over the finished bundle. osacompile signs the applet, but the edits above break that seal,
    and on Apple silicon a downloaded app with a broken seal is reported as "damaged" with no way to open it.
    Ad-hoc is not a Developer ID: macOS still asks before the first start (right-click > Open)."""
    run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)


def build_dmg(out: Path, tag: str, run: Run = subprocess.run,
              compile_app: Callable[[Path, str], Path] = window.compile_mac_app,
              sleep: Callable[[float], None] = time.sleep) -> Path:
    stage = out / "dmg"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    app = build_app(stage / APP_NAME, tag, compile_app)
    sign(app, run)
    # The usual drag-to-install window: the app next to a link to /Applications.
    os.symlink("/Applications", stage / "Applications")
    dmg = out / DMG_NAME
    dmg.unlink(missing_ok=True)
    cmd = ["hdiutil", "create", "-volname", "ALICE", "-srcfolder", str(stage), "-fs", "HFS+", "-format", "UDZO",
           "-ov", str(dmg)]
    # hdiutil on CI runners now and then fails with "Resource busy"; a second try a few seconds later works.
    for attempt in range(HDIUTIL_TRIES):
        if run(cmd, check=attempt == HDIUTIL_TRIES - 1).returncode == 0:
            break
        sleep(5)
    return dmg


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", default="dist", help="output folder (default: dist)")
    p.add_argument("--tag", default="", help="release tag (vX.Y.Z); empty: the app installs the latest release")
    a = p.parse_args(argv)
    dmg = build_dmg(Path(a.out).resolve(), check_tag(a.tag))
    print(dmg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
