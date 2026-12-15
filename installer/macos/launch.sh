#!/bin/bash
# The launcher inside ALICE.app from the macOS .dmg (installer/macos/build_dmg.py puts it in Contents/Resources).
#
#   launch.sh start     open ALICE in the background; exit 3 when ALICE is not installed yet
#   launch.sh install   install ALICE with install.sh (run in a Terminal window by the app), then open ALICE.app again
#
# The .dmg carries no Python and no packages: ALICE installs the way install.sh does (a git checkout in
# ~/.local/share/alice with its own venv), so it keeps itself updated with git like any other Linux or macOS install.
set -euo pipefail

# Set by the build to the release this ALICE.app came from, so the download installs that same version.
ALICE_TAG=""

here="$(cd "$(dirname "$0")" && pwd)"
PYTHON_DOWNLOAD="https://www.python.org/downloads/macos/"

# The Python ALICE recorded for itself (alice/runtime.py writes {"python": "/path"} to ~/.alice/python.json).
recorded_python() {
    local f="${ALICE_HOME:-$HOME/.alice}/python.json" py=""
    [ -f "$f" ] || return 0
    if [ -x /usr/bin/plutil ]; then
        py="$(/usr/bin/plutil -extract python raw -o - "$f" 2>/dev/null)" || py=""
    fi
    if [ -z "$py" ]; then
        # Without plutil (older macOS): plain paths only; a quote or backslash in the path needs plutil.
        py="$(sed -n 's/.*"python": *"\([^"\\]*\)".*/\1/p' "$f" | head -n 1)"
    fi
    printf '%s\n' "$py"
}

# The installed ALICE's Python: the recorded one, else install.sh's default place. -I: a folder named "alice" in the
# current directory must not count as an install.
alice_python() {
    local py
    for py in "$(recorded_python)" "${XDG_DATA_HOME:-$HOME/.local/share}/alice/.venv/bin/python"; do
        if [ -n "$py" ] && [ -x "$py" ] && "$py" -I -c 'import alice' >/dev/null 2>&1; then
            printf '%s\n' "$py"
            return 0
        fi
    done
    return 1
}

# Python 3.10+ on PATH, the same candidates install.sh looks for.
have_python() {
    local c
    for c in python3.13 python3.12 python3.11 python3.10 python3 python; do
        if command -v "$c" >/dev/null 2>&1 &&
            "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
            return 0
        fi
    done
    return 1
}

start() {
    local py
    py="$(alice_python)" || exit 3
    cd "$HOME"
    nohup "$py" -m alice app >/dev/null 2>&1 &
}

install() {
    # git (and the python3 stub) need the Command Line Tools. Without them every git or python3 call pops up the
    # install dialog and fails; ask for them once, plainly, instead of failing halfway through install.sh.
    if [ "$(uname -s)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then
        xcode-select --install >/dev/null 2>&1 || true
        printf '\nALICE needs Apple'"'"'s Command Line Tools (for git). Install them in the window that just opened,\n'
        printf 'then open ALICE again.\n'
        exit 1
    fi
    # The Command Line Tools' python3 is 3.9 on many macOS versions; ALICE needs 3.10+.
    if ! have_python; then
        printf '\nALICE needs Python 3.10 or newer. Install it from %s\n' "$PYTHON_DOWNLOAD"
        printf '(or with Homebrew: brew install python), then open ALICE again.\n'
        open "$PYTHON_DOWNLOAD" >/dev/null 2>&1 || true
        exit 1
    fi
    ALICE_REF="${ALICE_REF:-$ALICE_TAG}" bash "$here/install.sh"
    # Contents/Resources -> ALICE.app: open the app again, which now finds the install and starts it.
    open "$(cd "$here/../.." && pwd)"
}

case "${1:-}" in
    start) start ;;
    install) install ;;
    *) echo "usage: $0 start|install" >&2; exit 2 ;;
esac
