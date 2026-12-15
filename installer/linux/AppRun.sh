#!/bin/bash
# AppRun of ALICE-x86_64.AppImage (installer/linux/build_appimage.py copies this file in as AppRun).
#
#   ALICE-x86_64.AppImage           open ALICE; the first time, install it in a terminal window first
#   ALICE-x86_64.AppImage install   install (or repair) ALICE in this terminal, then open it
#
# The AppImage carries no Python and no packages: it runs install.sh, so the install is the same git checkout in
# ~/.local/share/alice the curl line makes, with the `alice` command and the application menu entry, and it updates
# itself with git. After the first start the AppImage is only a launcher; the menu entry works without it.
set -euo pipefail

# Set by the build to the release this AppImage came from, so the download installs that same version.
ALICE_TAG=""

here="$(dirname "$(readlink -f "$0")")"
# The AppImage file itself (the runtime sets APPIMAGE). The folder above is a mount that goes away when this script
# ends, so a terminal opened for the install must start the AppImage again rather than a script inside it.
self="${APPIMAGE:-$here/AppRun}"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
LOG="$data/alice-install.log"

# The Python ALICE recorded for itself (alice/runtime.py writes {"python": "/path"} to ~/.alice/python.json).
# Plain paths only; a quote or backslash in the path falls back to install.sh's default place.
recorded_python() {
    local f="${ALICE_HOME:-$HOME/.alice}/python.json"
    [ -f "$f" ] || return 0
    sed -n 's/.*"python": *"\([^"\\]*\)".*/\1/p' "$f" | head -n 1
}

# The installed ALICE's Python: the recorded one, else install.sh's default place. -I: a folder named "alice" in the
# current directory must not count as an install.
alice_python() {
    local py
    for py in "$(recorded_python)" "$data/alice/.venv/bin/python"; do
        if [ -n "$py" ] && [ -x "$py" ] && "$py" -I -c 'import alice' >/dev/null 2>&1; then
            printf '%s\n' "$py"
            return 0
        fi
    done
    return 1
}

# Start ALICE on its own: not tied to this script, the AppImage's mount or the terminal it was started from.
launch() {
    cd "$HOME"
    if command -v setsid >/dev/null 2>&1; then
        setsid nohup "$1" -m alice app >/dev/null 2>&1 &
    else
        nohup "$1" -m alice app >/dev/null 2>&1 &
    fi
}

notify() {
    command -v notify-send >/dev/null 2>&1 && notify-send ALICE "$1" >/dev/null 2>&1 || true
}

# Run "$@" in a new terminal window, with the first terminal emulator found. Each one spells "run this" differently.
open_terminal() {
    local t
    for t in x-terminal-emulator gnome-terminal ptyxis kgx konsole xfce4-terminal mate-terminal kitty alacritty foot \
        xterm; do
        command -v "$t" >/dev/null 2>&1 || continue
        case "$t" in
            gnome-terminal | ptyxis | kgx) "$t" -- "$@" ;;
            xfce4-terminal | mate-terminal) "$t" -x "$@" ;;
            kitty | foot) "$t" "$@" ;;
            *) "$t" -e "$@" ;;
        esac
        return 0
    done
    return 1
}

install_here() {
    local hold="${1:-}" code=0 py
    ALICE_REF="${ALICE_REF:-$ALICE_TAG}" bash "$here/install.sh" || code=$?
    if [ "$code" = 0 ]; then
        if py="$(alice_python)"; then
            launch "$py"
            echo "Opening ALICE ..."
        else
            echo "ALICE was installed, but its Python was not found; open it from the application menu."
            code=1
        fi
    fi
    if [ "$hold" = --hold ]; then
        # A terminal opened just for the install closes when this ends; keep it until the result has been read.
        printf '\nPress Enter to close this window.'
        read -r _ || true
    fi
    return "$code"
}

open_alice() {
    local py
    if py="$(alice_python)"; then
        launch "$py"
        return 0
    fi
    # Not installed yet. Started from a terminal: install right here.
    if [ -t 0 ] && [ -t 1 ]; then
        install_here
        return
    fi
    # Double-clicked: show the install (a few minutes, and any missing system package) in a terminal window.
    if open_terminal "$self" install --hold; then
        return 0
    fi
    # No terminal emulator found: install without one, and say so where the desktop shows notifications.
    mkdir -p "$data"
    notify "Installing ALICE (a few minutes); it opens when it is done. Progress: $LOG"
    if ! install_here >"$LOG" 2>&1; then
        notify "ALICE could not be installed. See $LOG"
        return 1
    fi
}

case "${1:-}" in
    "") open_alice ;;
    install) install_here "${2:-}" ;;
    *) echo "usage: ${APPIMAGE:-$0} [install]" >&2; exit 2 ;;
esac
