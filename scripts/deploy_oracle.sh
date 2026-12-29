#!/usr/bin/env bash
# Deploy or update the ALICE server (#1050 step 12) on a Linux VPS, e.g. the Oracle Cloud A1 host.
#
# Runs as root on the server, non-interactive and safe to run again: it brings the server to the given ref of origin
# (main by default). From a PC use scripts/deploy_oracle.ps1, which copies this file over and runs it in the background
# with a log.
#
#   sudo bash deploy_oracle.sh [--ref main] [--host alice.example.com] [--email you@example.com]
#                              [--max-accounts 50] [--web] [--site FOLDER_OR_TAR_GZ]
#
# How an update goes, so that a failure never takes the running server with it:
#   1. a backup that opens, before anything on the machine changes
#   2. the new version is made ready beside the running one: code and packages in /opt/alice-releases/<commit>, the new
#      units and settings in a work folder
#   3. the switch, a few seconds: services stop, the account database is copied, /opt/alice (a link) points to the new
#      version, services start
#   4. a health check. When it fails, the previous version, its units, settings and account database come back, and
#      the cloud workspaces' helper and image, which step 2 already put in place.
# A run that is cut off (a lost machine too) is put right by the next one; until then the old version runs, or starts
# with the machine.
#
# What it sets up:
#   /opt/alice                 a link to the version in use in /opt/alice-releases (root-owned): the code and its venv,
#                              the exact package versions and hashes of uv.lock. The previous version is kept.
#   /var/lib/alice             ALICE_HOME of the server (user alice, 0700): accounts/<id>/ and server/accounts.sqlite3
#   /etc/alice/device.key      32 random bytes that seal the server's device keys (ALICE_KEY_FILE), outside ALICE_HOME
#   /etc/alice/backup.identity the age key of the daily encrypted backups
#   /etc/alice/mail.password, google.secret   the owner's own, when they set up mail or Google sign-in (docs/SERVER.md);
#                              this script only sets who may read them
#   alice-api.service          the account server on 127.0.0.1:8445 (sign-in, devices, vaults, gateway, cloud chats)
#   alice-server.service       one headless core per account (`alice server run`)
#   alice.slice                both services, with a higher CPU weight than the cloud workspaces
#   alice-egress.service       what the alice user may reach on the network; without it the two services don't start
#   caddy                      from Caddy's own package repository (updated daily with the system): HTTPS on 443 (Let's
#                              Encrypt) -> 127.0.0.1:8445; 80 only for the certificate and redirect
#   alice-backup.timer         daily encrypted, restore-checked backup of /var/lib/alice to /var/backups/alice, 7 days
#                              kept; an off-box copy when /etc/alice/backup.conf names one
#   scripts/server/workspace-setup.sh: the cloud workspaces (#1052)
#   scripts/server/site-setup.sh: the public site at /, only with --site; built on the server, again every three hours
#   unattended-upgrades        daily security updates with an automatic reboot at 04:50 when one needs it; rpcbind off
#   ufw                        incoming: ssh, 80 and 443, unless the machine brings a firewall of its own (Oracle's images)
#
# The public host name is a setting ([server] public_host in /var/lib/alice/config.toml); give --host once and it is
# kept. Change it (a real domain later) by running this again with the new --host. --max-accounts writes [server]
# max_accounts, how many accounts the server takes; without it the setting stays as it is.
#
# Everything is at that one name: the public site at /, ALICE in the browser at /lumiere, the account at /account, and /v1
# for the apps. Names the server had before go on answering the apps that know them (former_hosts).
#
# --web turns ALICE in the browser on ([server.web] on = true, kept like the others; docs/SERVER.md). Without it, and without
# that setting, nothing of it is set up: no app image, no alice-app.socket.
# --site puts up the public site from its source: a folder, or a .tar.gz of one, with build.py, fetch.py and site.toml.
# Without it a site that is there stays.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

REPO="https://github.com/Viox-Development/alice-agent.git"
REF="main"
HOST=""
EMAIL=""
MAX_ACCOUNTS=""
WEB=""
SITE=""
CODE=/opt/alice
RELEASES=/opt/alice-releases
SWITCH=$RELEASES/.switch  # there while a switch is under way: what is needed to go back
HOME_DIR=/var/lib/alice
ETC=/etc/alice
BACKUPS=/var/backups/alice
UNITS=/etc/systemd/system
UV_HOME=/opt/alice-uv
API_PORT=8445
LIVE=/var/lib/alice-site/live  # the public site as it is served (scripts/server/site-setup.sh)
CFG=$HOME_DIR/config.toml
DB=$HOME_DIR/server/accounts.sqlite3

while [ $# -gt 0 ]; do
  case "$1" in
    --web) WEB=1; shift; continue ;;
    --ref) REF="${2:-}" ;;
    --host) HOST="${2:-}" ;;
    --email) EMAIL="${2:-}" ;;
    --max-accounts) MAX_ACCOUNTS="${2:-}" ;;
    --site) SITE="${2:-}" ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  [ $# -ge 2 ] || { echo "$1 needs a value" >&2; exit 2; }
  shift 2
done
[[ "$REF" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$ ]] || { echo "bad --ref" >&2; exit 2; }
[[ "$HOST" =~ ^([A-Za-z0-9][A-Za-z0-9.-]{0,252})?$ ]] || { echo "bad --host" >&2; exit 2; }
[[ "$MAX_ACCOUNTS" =~ ^([1-9][0-9]{0,4})?$ ]] || { echo "bad --max-accounts" >&2; exit 2; }
[[ "$EMAIL" =~ ^([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+)?$ ]] || { echo "bad --email" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 2; }
if [ -n "$SITE" ]; then
  SITE=$(readlink -e -- "$SITE") || { echo "--site: there is no such file or folder" >&2; exit 2; }
  [ -d "$SITE" ] || tar -tzf "$SITE" >/dev/null 2>&1 || { echo "--site: neither a folder nor a .tar.gz" >&2; exit 2; }
fi
if [ -z "$HOST" ] && ! grep -qs '^[[:space:]]*public_host' "$CFG"; then
  echo "no public host yet: run with --host <name>" >&2; exit 2
fi

# A new name has to lead here before anything changes: without that there is no certificate, and Let's Encrypt stops
# answering after a few failed tries. A machine behind another address (NAT) can't tell, so only a name that leads to
# another place than the present one is refused.
address() { getent ahostsv4 "$1" | awk 'NR == 1 {print $1}'; }
if [ -n "$HOST" ]; then
  now=$(sed -n 's/^[[:space:]]*public_host[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$CFG" 2>/dev/null | head -n 1) || true
  to=$(address "$HOST") || true
  if [ -z "$to" ]; then
    echo "$HOST leads nowhere yet: add its A record, wait a few minutes and run this again. Nothing was changed." >&2; exit 1
  fi
  from=$(if [ -n "$now" ]; then address "$now"; fi) || true
  if [ -n "$from" ] && [ "$from" != "$to" ]; then
    echo "$HOST leads to $to, but this server is $from: correct its A record and run this again. Nothing was changed." >&2; exit 1
  fi
fi

find /root -maxdepth 1 -name 'alice-site-*.tar.gz' -type f -mtime +1 -delete  # sent by a run that didn't get to it
step() { echo "== $(date '+%F %T') $*"; }
apt_install() { apt-get install -y -qq -o=Dpkg::Use-Pty=0 "$@"; }

exec 8>/run/alice-deploy.lock
flock -n 8 || { echo "another deploy is running" >&2; exit 1; }

# ------------------------------------------------------------------------------------- the switch, and the way back
UNIT_FILES=(alice.slice alice-api.service alice-server.service alice-egress.service alice.slice.d/memory.conf
            alice-api.service.d/memory.conf alice-server.service.d/memory.conf)

# Make $CODE a link to $1. Until this deploy /opt/alice was a folder: then link and folder change places in one step
# (renameat2), so /opt/alice is never missing, and the folder becomes $RELEASES/legacy.
point_to() {
  if [ -L "$CODE.next" ]; then rm -f -- "${CODE:?}.next"; fi
  ln -s -- "$1" "$CODE.next"
  if [ -d "$CODE" ] && [ ! -L "$CODE" ]; then
    if [ -d "$RELEASES/legacy" ]; then rm -rf -- "${RELEASES:?}/legacy"; fi
    swap "$CODE.next" "$CODE"
    mv -T -- "$CODE.next" "$RELEASES/legacy"
  else
    mv -T -- "$CODE.next" "$CODE"
  fi
}
swap() {
  python3 -I - "$1" "$2" <<'PY' || { mv -T -- "$2" "$2.aside" && mv -T -- "$1" "$2" && mv -T -- "$2.aside" "$1"; }
import ctypes, os, sys
a, b = (os.fsencode(p) for p in sys.argv[1:])
sys.exit(0 if ctypes.CDLL(None).renameat2(-100, a, -100, b, 2) == 0 else 1)  # AT_FDCWD, RENAME_EXCHANGE
PY
}

# $HOME_DIR is alice's own, so alice makes what goes in there. The settings are root's: the whole file is replaced.
as_alice() { runuser -u alice -- "$@"; }
put_config() { cp -aT --remove-destination -- "$1" "$CFG.new" && mv -T -- "$CFG.new" "$CFG"; }

api_answers() { curl -fsS -m 5 "http://127.0.0.1:$API_PORT/v1/server" >/dev/null 2>&1; }
wait_for_api() {
  for _ in $(seq 1 45); do
    if api_answers; then return 0; fi
    sleep 1
  done
  return 1
}

# The cloud workspaces aren't part of the version's folder: workspace-setup.sh puts the new helper, its settings and the
# image in place before the switch. What was there is kept until the new version answers, so the way back has it.
WSKEEP=$RELEASES/.workspaces
WS_HELPER=/usr/local/sbin/alice-ws
WS_IMAGE=localhost/alice-ws
APP_IMAGES=/var/lib/alice-app-image
WS_FILES=("$WS_HELPER" /etc/alice-ws/alice-ws.conf /etc/alice-ws/app-seccomp.json /etc/sudoers.d/alice-ws "$UNITS/alice.slice"
          "$UNITS/alice-ws-egress.service" "$UNITS/alice-ws-gc.service" "$UNITS/alice-ws-gc.timer"
          "$UNITS/alice-app.socket" "$UNITS/alice-app@.service")
ws_podman() {
  local uid
  uid=$(id -u alice-ws) || return 1
  (cd / && runuser -u alice-ws -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    HOME=/var/lib/alice-ws podman "$@")
}

keep_workspaces() {
  local f
  rm -rf -- "${WSKEEP:?}" "${WSKEEP:?}.new"
  [ -x "$WS_HELPER" ] || return 0  # a first install: nothing to go back to
  install -d -m 0700 "$WSKEEP.new"
  for f in "${WS_FILES[@]}"; do
    if [ -e "$f" ]; then install -d "$(dirname "$WSKEEP.new$f")"; cp -a -- "$f" "$WSKEEP.new$f"; fi
  done
  readlink "$APP_IMAGES/current" > "$WSKEEP.new/app" || true
  # A second name keeps the image through the build's prune.
  if podman image exists "$WS_IMAGE:latest"; then podman tag "$WS_IMAGE:latest" "$WS_IMAGE:previous"; fi
  if ws_podman image exists "$WS_IMAGE:latest"; then
    ws_podman tag "$WS_IMAGE:latest" "$WS_IMAGE:previous"
    touch "$WSKEEP.new/image"
  fi
  mv -T -- "$WSKEEP.new" "$WSKEEP"
}

restore_workspaces() {
  local f app c ok=1
  [ -d "$WSKEEP" ] || return 0
  echo "putting the previous cloud workspaces back" >&2
  for f in "${WS_FILES[@]}"; do
    if [ -e "$WSKEEP$f" ]; then
      cp -a --remove-destination -- "$WSKEEP$f" "$f" || ok=""
    elif [ -e "$f" ]; then
      case "$f" in *.socket) systemctl disable --now "${f##*/}" >/dev/null 2>&1 || true ;; esac
      rm -f -- "${f:?}"
    fi
  done
  if [ -e "$WSKEEP/image" ]; then
    ws_podman tag "$WS_IMAGE:previous" "$WS_IMAGE:latest" || ok=""
    podman tag "$WS_IMAGE:previous" "$WS_IMAGE:latest" || true  # root's copy is only the build's
  fi
  app=$(cat "$WSKEEP/app" 2>/dev/null)
  if [ -n "$app" ]; then
    if [ -d "$APP_IMAGES/$app" ]; then
      ln -sfn "$app" "$APP_IMAGES/next" && mv -T "$APP_IMAGES/next" "$APP_IMAGES/current" || ok=""
    else
      echo "the previous app image is gone: run workspace-setup.sh of the previous version" >&2
    fi
  fi
  systemctl daemon-reload
  systemctl restart alice-ws-egress.service || ok=""
  if [ -e "$UNITS/alice-app.socket" ]; then systemctl restart alice-app.socket || ok=""; fi
  # What runs now began with the new helper or image; it starts again with the next request.
  for c in $(ws_podman ps -aq --filter label=alice-ws.account; ws_podman ps -aq --filter label=alice-app.account); do
    ws_podman rm -f "${c:?}" >/dev/null || ok=""
  done
  if [ -n "$ok" ]; then rm -rf -- "${WSKEEP:?}"; else echo "not all of it came back: kept in $WSKEEP" >&2; fi
}

# The new version runs: the way back isn't needed any more.
drop_workspaces() {
  [ -d "$WSKEEP" ] || return 0
  podman rmi "$WS_IMAGE:previous" >/dev/null 2>&1 || true
  ws_podman rmi "$WS_IMAGE:previous" >/dev/null 2>&1 || true
  rm -rf -- "${WSKEEP:?}"
}

# Back to what ran before the switch: version, units, settings, and the account database when the new version was already
# in place (before that nobody else touched it). What the failed version left of the database is set aside, not deleted.
go_back() {
  local f stamp prev
  trap - EXIT TERM INT HUP
  set +e
  prev=$(cat "$SWITCH/previous" 2>/dev/null)
  if [ -z "$prev" ]; then
    rm -rf -- "${SWITCH:?}"
    echo "there is no previous version to go back to" >&2
    return 1
  fi
  echo "going back to the previous version" >&2
  systemctl stop alice-server.service alice-api.service
  if [ -e "$SWITCH/database-saved" ] && [ "$(readlink "$CODE")" = "$(cat "$SWITCH/next")" ]; then
    stamp=$(date +%Y%m%d-%H%M%S)
    for f in "$DB" "$DB-wal" "$DB-shm"; do
      [ ! -e "$f" ] || mv -- "$f" "$f.failed-$stamp"
    done
    for f in "$SWITCH"/database/*; do as_alice sh -c 'umask 077; cat > "$1"' sh "$HOME_DIR/server/${f##*/}" < "$f"; done
  fi
  if [ "$prev" = legacy ]; then
    if [ -L "$CODE" ] && [ -d "$RELEASES/legacy" ]; then
      swap "$RELEASES/legacy" "$CODE"
      if [ -L "$RELEASES/legacy" ]; then rm -f -- "${RELEASES:?}/legacy"; fi
    fi
  else
    point_to "$prev"
  fi
  for f in "${UNIT_FILES[@]}"; do
    if [ -e "$SWITCH/units/$f" ]; then cp -a -- "$SWITCH/units/$f" "$UNITS/$f"; else rm -f -- "${UNITS:?}/${f:?}"; fi
  done
  [ ! -e "$SWITCH/config.toml" ] || put_config "$SWITCH/config.toml"
  [ ! -e "$SWITCH/alice.env" ] || cp -a -- "$SWITCH/alice.env" "$ETC/alice.env"
  restore_workspaces  # after the units: the switch saved alice.slice when the new one was already there
  systemctl daemon-reload
  systemctl start alice-api.service alice-server.service
  if wait_for_api; then
    rm -rf -- "${SWITCH:?}" "${RELEASES:?}/.ready"
    echo "the previous version runs again" >&2
  else
    echo "the previous version doesn't answer either: journalctl -u alice-api" >&2
  fi
  set -e
}

# The version that ran before the one in use stays, for a way back by hand (docs/SERVER.md): its folder's name is noted.
keep_as_previous() {
  local dir=$1
  [ "$dir" != legacy ] || dir=$RELEASES/legacy
  if [ -n "$dir" ] && [ "$dir" != "$(readlink "$CODE")" ]; then echo "$dir" > "$RELEASES/.previous"; fi
}

# A run that was cut off in the middle of its switch.
if [ -L "$CODE.next" ]; then rm -f -- "${CODE:?}.next"; fi
if [ -d "$CODE.next" ] && [ ! -e "$RELEASES/legacy" ]; then mv -T -- "$CODE.next" "$RELEASES/legacy"; fi
if [ -d "$CODE.aside" ] && [ ! -L "$CODE.aside" ] && [ ! -e "$CODE" ]; then mv -T -- "$CODE.aside" "$CODE"; fi
if [ -e "$SWITCH/previous" ]; then
  step "an earlier deploy was cut off during its switch"
  if [ "$(readlink "$CODE" || true)" = "$(cat "$SWITCH/next")" ] && api_answers; then
    echo "its version is in place and answers: kept"
    keep_as_previous "$(cat "$SWITCH/previous")"
    drop_workspaces
    rm -rf -- "${SWITCH:?}"
  else
    go_back || true
    [ ! -e "$SWITCH" ] || { echo "nothing more is changed until the server answers" >&2; exit 1; }
  fi
fi
restore_workspaces  # a run that was cut off before its switch

# --------------------------------------------------------------------------------------------- 1. a backup, before all
# With the backup script that is on the machine: an older one may end with an error after it made a good file (one damaged
# database), or without one because a log grew while it was read; so what counts is a new file, and it tries three times.
# If that brings none, the new version's script gets its turn before the switch.
backed_up=""
new_backup() { find "$BACKUPS" -maxdepth 1 -name 'alice-*.tar.zst.*' ! -name '*.part' -type f -newer "$1" 2>/dev/null | sort | tail -n 1; }
if [ -s "$DB" ]; then
  step "backup"
  since=/run/alice-deploy.since
  if [ -x /usr/local/sbin/alice-backup ] && ! grep -q 'backup\.identity' /usr/local/sbin/alice-backup; then
    # The older script (before age) writes over the file of the same day: this morning's stays under another name.
    today="$BACKUPS/alice-$(date +%F).tar.zst.enc"
    if [ -f "$today" ]; then cp -p -- "$today" "${today%.tar.zst.enc}-$(date +%H%M%S).tar.zst.enc"; fi
  fi
  touch "$since"
  sleep 1
  if [ -x /usr/local/sbin/alice-backup ]; then
    for _ in 1 2 3; do
      if /usr/local/sbin/alice-backup; then break; fi
      [ -z "$(new_backup "$since")" ] || break
      sleep 5
    done
    backed_up=$(new_backup "$since")
  fi
  if [ -n "$backed_up" ]; then echo "made: $backed_up"; else echo "none yet: the new version's backup script tries before the switch"; fi
fi

# ------------------------------------------------------------------- 2. the new version, beside the one that is running
step "packages"
free_mb=$(df -Pm /opt | awk 'NR == 2 {print $4}')
[ "$free_mb" -ge 2048 ] || { echo "only $free_mb MB free on /opt: a new version needs 2 GB beside the old one" >&2; exit 1; }
apt-get update -qq
apt_install git python3-venv python3-dev build-essential sqlite3 zstd age openssl gpg curl ca-certificates

step "user alice and folders"
if ! id alice >/dev/null 2>&1; then
  useradd --system --home-dir "$HOME_DIR" --shell /usr/sbin/nologin --user-group alice
fi
install -d -m 0700 -o alice -g alice "$HOME_DIR"
install -d -m 0750 -o root -g alice "$ETC"
install -d -m 0711 -o root -g root "$BACKUPS"  # passable: the backup's checks run as alice in a folder in it
install -d -m 0755 -o root -g root "$RELEASES"
# The account cores' unit hides these two, so they have to exist before it starts.
as_alice sh -c 'mkdir -p -- "$@" && chmod 0700 -- "$@"' sh "$HOME_DIR/server" "$HOME_DIR/device"
if [ ! -s "$ETC/device.key" ]; then
  (umask 077; head -c 32 /dev/urandom > "$ETC/device.key.new")
  mv -- "$ETC/device.key.new" "$ETC/device.key"
fi
chown alice:alice "$ETC/device.key"; chmod 0400 "$ETC/device.key"
if [ ! -s "$ETC/backup.identity" ]; then
  rm -f -- "${ETC:?}/backup.identity"
  (umask 077; age-keygen -o "$ETC/backup.identity" 2>/dev/null)
fi
chown root:root "$ETC/backup.identity"; chmod 0400 "$ETC/backup.identity"
# The owner's secrets for mail and Google sign-in: the account server reads them as group alice, nobody else.
for f in mail.password google.secret google-tools.secret; do
  if [ -e "$ETC/$f" ]; then chown root:alice "$ETC/$f"; chmod 0640 "$ETC/$f"; fi
done

step "code: $REF"
SOURCE=$RELEASES/.source.git
[ -d "$SOURCE" ] || git init --quiet --bare "$SOURCE"
git -C "$SOURCE" fetch --quiet --prune --tags --force "$REPO" '+refs/heads/*:refs/remotes/origin/*'
SHA=$(git -C "$SOURCE" rev-parse --verify --quiet "refs/remotes/origin/$REF^{commit}" ||
      git -C "$SOURCE" rev-parse --verify --quiet "$REF^{commit}") || { echo "no branch, tag or commit $REF" >&2; exit 1; }
NEW=$RELEASES/${SHA:0:12}
git -C "$SOURCE" log -1 --format='%h: %s' "$SHA"
if [ ! -e "$NEW/.complete" ]; then
  rm -rf -- "${NEW:?}"  # half made by a run that was cut off
  git clone --quiet --no-checkout "$SOURCE" "$NEW" 2>/dev/null  # it says the clone is empty: only branches count there
  git -C "$NEW" checkout --quiet --detach "$SHA"

  step "python packages (uv.lock)"
  # Exactly the versions and hashes of uv.lock (--locked: the deploy stops when the lock doesn't belong to this version).
  # What has to be built here (ALICE itself, evdev) is built with the setuptools of build-requirements.txt, by hash too.
  [ -x "$UV_HOME/bin/python" ] || python3 -m venv "$UV_HOME"
  "$UV_HOME/bin/pip" install --quiet --disable-pip-version-check --only-binary :all: --require-hashes \
    -r "$NEW/scripts/server/uv-requirements.txt"
  (
    cd "$NEW"
    export UV_PROJECT_ENVIRONMENT="$NEW/venv" UV_PYTHON_DOWNLOADS=never UV_CACHE_DIR=/var/cache/alice-uv UV_NO_CONFIG=1
    "$UV_HOME/bin/uv" venv --quiet --python "$(command -v python3)" "$NEW/venv"
    "$UV_HOME/bin/uv" pip install --quiet --python "$NEW/venv/bin/python" --only-binary :all: --require-hashes \
      -r scripts/server/build-requirements.txt
    "$UV_HOME/bin/uv" sync --quiet --locked --no-dev --inexact --no-build-isolation --compile-bytecode
  )
  chown -R root:root "$NEW"
  chmod -R a+rX "$NEW"
  "$NEW/venv/bin/python" -c "import alice.cloud, alice.account.serve"
  touch "$NEW/.complete"
fi

step "settings and services"
# Everything the switch puts in place waits in this folder until then.
READY=$RELEASES/.ready
rm -rf -- "${READY:?}"
install -d -m 0700 "$READY" "$READY/alice.slice.d" "$READY/alice-api.service.d" "$READY/alice-server.service.d"
# [server] public_host: kept from the last run unless --host is given.
if [ -n "$SITE" ] || [ -e "$LIVE/index.html" ]; then site=$LIVE; else site=""; fi
HOST="$(NOW="$CFG" OUT="$READY/config.toml" WANT="$HOST" MOST="$MAX_ACCOUNTS" WEB="$WEB" SITE="$site" "$NEW/venv/bin/python" - <<'PY'
import json, os, re, tomllib
from pathlib import Path
p, new = Path(os.environ["NOW"]), os.environ["WANT"]
text = p.read_text(encoding="utf-8") if p.exists() else ""
try:
    server = tomllib.loads(text).get("server", {})
except tomllib.TOMLDecodeError:
    raise SystemExit(f"{p} is not valid TOML; fix it first")
old, web = server.get("public_host", ""), server.get("web", {})
host = new or old
if not host:
    raise SystemExit("no public host yet: run with --host <name>")


def put(text, key, line, name="server"):
    """key = ... in one table, and only there: another table may have a key of the same name."""
    found = re.search(rf"(?m)^\[{re.escape(name)}\][ \t]*(?:#.*)?$", text)
    if not found:
        return text.rstrip() + ("\n\n" if text.strip() else "") + f"[{name}]\n" + line + "\n"
    head, rest = text[:found.end()], text[found.end():]
    end = re.search(r"(?m)^[ \t]*\[", rest)
    table, tail = (rest[:end.start()], rest[end.start():]) if end else (rest, "")
    table, n = re.subn(rf"(?m)^[ \t]*{key}[ \t]*=.*$", line, table, count=1)
    return head + (table if n else "\n" + line + table) + tail


def drop(text, key, name):
    found = re.search(rf"(?m)^\[{re.escape(name)}\][ \t]*(?:#.*)?$", text)
    head, rest = text[:found.end()], text[found.end():]
    end = re.search(r"(?m)^[ \t]*\[", rest)
    table, tail = (rest[:end.start()], rest[end.start():]) if end else (rest, "")
    return head + re.sub(rf"(?m)^[ \t]*{key}[ \t]*=.*\n?", "", table, count=1) + tail


changed = text
if new and new != old:
    changed = put(changed, "public_host", f'public_host = "{new}"')
# An ALICE that still knows an old name goes on there; the pages send people on to the new one. ALICE in the browser had a
# name of its own once: she is at /lumiere now, and that name is an old one like the others.
former = [h for h in [*server.get("former_hosts", []), old, web.get("host", "")] if h and h != host]
former = list(dict.fromkeys(former))
if former != server.get("former_hosts", []):
    changed = put(changed, "former_hosts", f"former_hosts = {json.dumps(former)}")
if os.environ["MOST"]:
    changed = put(changed, "max_accounts", f"max_accounts = {int(os.environ['MOST'])}")
if "host" in web:
    changed = drop(changed, "host", "server.web")
if os.environ.get("WEB") or web.get("on", bool(web.get("host"))) is True:
    if web.get("on") is not True:
        changed = put(changed, "on", "on = true", "server.web")
    if os.environ.get("SITE") and not web.get("site"):  # where the introduction for someone signed out is
        changed = put(changed, "site", f"site = {json.dumps(os.environ['SITE'])}", "server.web")
    if not server.get("workspace_app_slots"):  # settable once: each account has ids of its own
        changed = put(changed, "workspace_app_slots", "workspace_app_slots = 1000")
tomllib.loads(changed)  # never leave a broken file
Path(os.environ["OUT"]).write_text(changed, encoding="utf-8")
print(host)
PY
)"
# The server's processes read their settings; only root changes them (a core must not be able to point the mail
# password at another host).
chown root:alice "$READY/config.toml"; chmod 0640 "$READY/config.toml"
FORMER=$("$NEW/venv/bin/python" -I -c 'import sys, tomllib
print(*tomllib.load(open(sys.argv[1], "rb"))["server"].get("former_hosts", []))' "$READY/config.toml")
[[ "$FORMER" =~ ^[A-Za-z0-9.\ -]*$ ]] || { echo "[server] former_hosts: host names only" >&2; exit 1; }
WEB=$("$NEW/venv/bin/python" -I -c 'import sys, tomllib
print("1" if tomllib.load(open(sys.argv[1], "rb"))["server"].get("web", {}).get("on") is True else "")' "$READY/config.toml")
echo "address: $HOST, ALICE in the browser: $([ -n "$WEB" ] && echo on || echo off)${FORMER:+ (names from before: $FORMER)}"

cat > "$READY/alice.env" <<EOF
ALICE_HOME=$HOME_DIR
ALICE_KEY_FILE=$ETC/device.key
ALICE_SERVER_ROOT=$HOME_DIR
ALICE_PUBLIC_HOST=$HOST
PYTHONUNBUFFERED=1
LANG=C.UTF-8
EOF
chmod 0640 "$READY/alice.env"; chown root:alice "$READY/alice.env"

install -m 0644 "$NEW/scripts/server/alice.slice" "$READY/alice.slice"

# ALICE in the browser: the server asks for people's containers at /run/alice-ws/control.sock (alice-app.socket), so nothing
# below is loosened for it. Each request of a page takes two sockets, its own and the one to the person's ALICE.
WEB_LIMIT=${WEB:+LimitNOFILE=8192}
cat > "$READY"/alice-api.service <<EOF
[Unit]
Description=ALICE account server (sign-in, devices, vaults, gateway, cloud chats)
After=network-online.target alice-egress.service
Wants=network-online.target
# No start without the filter: what an account may reach on the network depends on it.
Requires=alice-egress.service

[Service]
Type=simple
User=alice
Group=alice
Slice=alice.slice
EnvironmentFile=$ETC/alice.env
WorkingDirectory=$HOME_DIR
TasksMax=1024
ExecStart=$CODE/venv/bin/alice server api --host 127.0.0.1 --port $API_PORT --trust-proxy
Restart=always
RestartSec=3
UMask=0077
OOMScoreAdjust=-500
# The account cores run as the same user. A process that holds a capability they lack is closed to them in /proc (its
# memory, environment and file system view), which would otherwise be the way round their InaccessiblePaths. It is the
# harmless "may bind port 443", not used for anything else.
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$HOME_DIR
ReadOnlyPaths=$CFG
InaccessiblePaths=$BACKUPS
ProtectClock=yes
ProtectHostname=yes
ProtectKernelLogs=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM
$WEB_LIMIT

[Install]
WantedBy=multi-user.target
EOF

# The account cores start workspace commands through the root helper with sudo (#1052), so this one can't have
# NoNewPrivileges, nor a setting that implies it (seccomp filters, RestrictNamespaces...); the commands themselves run
# in rootless containers. What it never needs is out of its sight: the server's keys and secrets, the account database
# and the sealed device keys. It deletes removed accounts from accounts/ and accounts-removed/, which stay open.
# OOMPolicy=continue: one core that runs out of memory doesn't take the others down.
cat > "$READY"/alice-server.service <<EOF
[Unit]
Description=ALICE server: one headless core per account
After=network-online.target alice-egress.service alice-api.service
Wants=network-online.target
Requires=alice-egress.service

[Service]
Type=simple
User=alice
Group=alice
Slice=alice.slice
EnvironmentFile=$ETC/alice.env
WorkingDirectory=$HOME_DIR
ExecStart=$CODE/venv/bin/alice server run
Restart=always
RestartSec=5
UMask=0077
KillMode=mixed
TimeoutStopSec=30
InaccessiblePaths=$ETC $HOME_DIR/server $HOME_DIR/device $BACKUPS
ReadOnlyPaths=$CFG
OOMPolicy=continue

[Install]
WantedBy=multi-user.target
EOF

# The API and the account cores (user alice) call model providers, git hosts and the like on the internet; they never
# need the cloud metadata service or private networks. Blocking those in the kernel for that uid means no account
# setting (a provider address, a connection URL) can make the server reach them, whatever a name resolves to later.
# Loopback stays open: each account's own CLIProxyAPI and the account API listen there. Port 25 is closed for every
# user but root, the workspaces' containers included: nothing here is a mail server (codes go out over 465 or 587).
# ct state: what is left to send after a program closed its socket has no owner; its connection was let through before.
apt_install nftables >/dev/null
ALICE_UID=$(id -u alice)
cat > "$READY"/alice-egress <<EOF
#!/usr/bin/env bash
set -euo pipefail
nft -f - <<'NFT'
table inet alice_srv
delete table inet alice_srv
table inet alice_srv {
  chain limits {
    ip daddr 127.0.0.0/8 accept
    ip6 daddr ::1 accept
    ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 169.254.0.0/16, 172.16.0.0/12, 192.0.0.0/24, 192.168.0.0/16, 198.18.0.0/15 } counter reject with icmpx type admin-prohibited
    ip6 daddr { fc00::/7, fe80::/10 } counter reject with icmpx type admin-prohibited
  }
  chain output {
    type filter hook output priority filter; policy accept;
    meta skuid != 0 meta oifname != "lo" tcp dport 25 counter reject with tcp reset
    meta skuid != $ALICE_UID accept
    meta skuid $ALICE_UID goto limits
    ct state established,related accept
    goto limits
  }
}
NFT
EOF
chmod 0700 "$READY"/alice-egress
cat > "$READY"/alice-egress.service <<'EOF'
[Unit]
Description=ALICE server: no cloud metadata or private networks for the alice user, no outgoing port 25
Wants=network-online.target
After=network-online.target nftables.service ufw.service
Before=alice-api.service alice-server.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/alice-egress

[Install]
WantedBy=multi-user.target
EOF
step "cloud workspaces"
# With the settings that the switch will put in place: a new name, or ALICE in the browser, needs no second run.
keep_workspaces
trap 'exit 143' TERM INT HUP
trap 'set +e; restore_workspaces' EXIT  # until the switch has its own way back
ALICE_SERVER_CONFIG="$READY/config.toml" bash "$NEW/scripts/server/workspace-setup.sh"

# Memory. What the workspaces may take (user-<uid>.slice, set by workspace-setup.sh) and 1 GB for the system stay free of
# the server's own services. Inside them the account cores leave 1 GB to the account API, so a crowd of cores can't push it
# out, and the API gets no more than that: a flood of requests ends the API alone, which starts again in seconds. On a
# small machine the parts overlap and the limits only keep one of them from taking everything.
total_mb=$(awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo)
ws_mb=0
if id alice-ws >/dev/null 2>&1; then
  ws=$(systemctl show -p MemoryMax --value "user-$(id -u alice-ws).slice" 2>/dev/null || true)
  if [[ "$ws" =~ ^[0-9]+$ ]] && [ "${#ws}" -lt 16 ]; then ws_mb=$((ws / 1048576)); fi
fi
alice_mb=$((total_mb - ws_mb - 1024))
if [ "$alice_mb" -lt $((total_mb * 2 / 5)) ]; then alice_mb=$((total_mb * 2 / 5)); fi
if [ "$alice_mb" -lt 2048 ]; then alice_mb=2048; fi
cores_mb=$((alice_mb - 1024))
printf '# Written by deploy_oracle.sh for this machine (%s MB).\n[Slice]\nMemoryMax=%sM\n' "$total_mb" "$alice_mb" \
  > "$READY/alice.slice.d/memory.conf"
printf '[Service]\nMemoryMax=1024M\nMemoryHigh=900M\n' > "$READY/alice-api.service.d/memory.conf"
printf '[Service]\nMemoryMax=%sM\nMemoryHigh=%sM\nTasksMax=8192\n' "$cores_mb" "$((cores_mb * 9 / 10))" \
  > "$READY/alice-server.service.d/memory.conf"
echo "of $total_mb MB: account API 1024 MB, account cores together at most $cores_mb MB, workspaces $ws_mb MB"

if [ -s "$DB" ] && [ -z "$backed_up" ]; then
  step "backup (the new version's script)"
  bash "$NEW/scripts/server/alice-backup" || [ -n "$(new_backup "$since")" ] || {
    echo "no backup could be made: the switch doesn't happen, the old version goes on running" >&2; exit 1; }
fi

# ------------------------------------------------------------------------------------------------------ 3. the switch
step "switch"
previous=""
if [ -L "$CODE" ]; then previous=$(readlink "$CODE"); elif [ -d "$CODE" ]; then previous=legacy; fi
rm -rf -- "${SWITCH:?}" "${SWITCH:?}.new"
install -d -m 0700 "$SWITCH.new" "$SWITCH.new/units" "$SWITCH.new/database"
for f in "${UNIT_FILES[@]}"; do
  if [ -e "$UNITS/$f" ]; then install -d "$(dirname "$SWITCH.new/units/$f")"; cp -a -- "$UNITS/$f" "$SWITCH.new/units/$f"; fi
done
if [ -e "$CFG" ]; then cp -a -- "$CFG" "$SWITCH.new/config.toml"; fi
if [ -e "$ETC/alice.env" ]; then cp -a -- "$ETC/alice.env" "$SWITCH.new/alice.env"; fi
echo "$NEW" > "$SWITCH.new/next"
echo "$previous" > "$SWITCH.new/previous"
mv -T -- "$SWITCH.new" "$SWITCH"
trap 'exit 143' TERM INT HUP
trap 'echo "the switch did not get through" >&2; go_back || true; exit 1' EXIT

for u in alice-server.service alice-api.service; do
  if [ -e "$UNITS/$u" ]; then systemctl stop "$u"; fi
done
if [ -s "$DB" ]; then
  # Nobody writes now: file, WAL and index together are the database as it is.
  for f in "$DB" "$DB-wal" "$DB-shm"; do
    if [ -e "$f" ]; then cp -a -- "$f" "$SWITCH/database/"; fi
  done
  sync
  touch "$SWITCH/database-saved"
fi
point_to "$NEW"
install -m 0700 -o root -g root "$READY/alice-egress" /usr/local/sbin/alice-egress
for f in "${UNIT_FILES[@]}"; do
  install -d -m 0755 "$(dirname "$UNITS/$f")"
  install -m 0644 "$READY/$f" "$UNITS/$f"
done
put_config "$READY/config.toml"
cp -a -- "$READY/alice.env" "$ETC/alice.env.new"; mv -- "$ETC/alice.env.new" "$ETC/alice.env"
systemctl daemon-reload
systemctl enable --quiet alice-egress.service alice-api.service alice-server.service
systemctl restart alice-egress.service
nft list table inet alice_srv >/dev/null
systemctl start alice-api.service

# ------------------------------------------------------------------------------------------------ 4. the health check
wait_for_api || { echo "account API: not answering" >&2; journalctl -u alice-api -n 30 --no-pager >&2 || true; exit 1; }
echo "account API: ok"
systemctl start alice-server.service
sleep 5
if ! systemctl is-active --quiet alice-server.service || ! api_answers; then
  echo "alice-server doesn't stay up" >&2; journalctl -u alice-server -n 30 --no-pager >&2 || true; exit 1
fi
echo "account cores: ok"
trap - EXIT TERM INT HUP
drop_workspaces  # before $SWITCH goes: a run cut off in between drops it too, and never restores it
rm -rf -- "${SWITCH:?}" "${READY:?}"
find "$HOME_DIR/server" -maxdepth 1 -name 'accounts.sqlite3*.failed-*' -type f -mtime +14 -delete
keep_as_previous "$previous"
previous=$(cat "$RELEASES/.previous" 2>/dev/null || true)
for d in "$RELEASES"/*/; do
  d=${d%/}
  if [ -d "$d" ] && [ "$d" != "$NEW" ] && [ "$d" != "$previous" ]; then
    name=${d##*/}
    rm -rf -- "${RELEASES:?}/${name:?}"
  fi
done

# ------------------------------------------------------------------------------------------------------ 5. the rest
# The new version runs. What fails from here on ends the deploy with an error, but leaves the server up.
step "backups"
# scripts/server/alice-backup (#1280): consistent SQLite copies of every database, encrypted with age, a restore check of
# each new backup, and an off-box copy once /etc/alice/backup.conf names one.
install -m 0700 -o root -g root "$CODE/scripts/server/alice-backup" /usr/local/sbin/alice-backup
install -m 0700 -o root -g root "$CODE/scripts/server/alice-mail" /usr/local/sbin/alice-mail
if [ ! -e "$ETC/backup.conf" ]; then
  cat > "$ETC/backup.conf" <<'EOF'
# Off-box copy of each nightly backup (docs/SERVER.md, Backups). Off while rclone_remote is empty.
# rclone_remote=NAME:PATH          an rclone remote, e.g. OCI Object Storage, S3 or SFTP on another machine
# rclone_config=/etc/alice/rclone.conf
# keep_days=14
# What people keep in ALICE in the browser: the most of one account, and of all their backups here, in MB.
# web_account_mb=2048
# web_total_mb=20480
rclone_remote=
EOF
fi
chown root:root "$ETC/backup.conf"; chmod 0600 "$ETC/backup.conf"
cat > "$UNITS"/alice-backup.service <<'EOF'
[Unit]
Description=ALICE server data backup (encrypted)

[Service]
Type=oneshot
Nice=10
IOSchedulingClass=idle
ExecStart=/usr/local/sbin/alice-backup nightly
# Whoever signs in to the server reads it when the last night brought no good backup.
ExecStopPost=/bin/sh -c 'mkdir -p /etc/motd.d; if [ "$$SERVICE_RESULT" = success ]; then rm -f /etc/motd.d/alice-backup; else echo "The last ALICE backup failed or reported a problem: journalctl -u alice-backup" > /etc/motd.d/alice-backup; fi'
EOF
cat > "$UNITS"/alice-backup.timer <<'EOF'
[Unit]
Description=Daily ALICE server data backup

[Timer]
OnCalendar=*-*-* 04:30:00
RandomizedDelaySec=15min
Persistent=true

[Install]
WantedBy=timers.target
EOF

# Before Caddy: whether there is a site decides what / is. Without --site only the tools of one that is there are renewed.
problems=()
if [ -n "$SITE" ] || [ -e /opt/alice-site/current ]; then
  step "public site"
  bash "$CODE/scripts/server/site-setup.sh" ${SITE:+"$SITE"} || problems+=("the public site: see above what is wrong with it; what was there before stays")
  if [[ "$SITE" == /root/alice-site-*.tar.gz ]]; then rm -f -- "${SITE:?}"; fi  # the copy that deploy_oracle.ps1 sent
fi

step "caddy (HTTPS)"
# Caddy's own packages (https://caddyserver.com/docs/install): Ubuntu's stays on the version it was released with. Same
# package name, user and data folder (/var/lib/caddy), so the certificates stay; a copy is kept from before the switch.
CADDY_KEY=65760C51EDEA2017CEA2CA15155B6D79CA56EA34
CADDY_LIST=/etc/apt/sources.list.d/caddy-stable.list
CADDY_RING=/usr/share/keyrings/caddy-stable-archive-keyring.gpg
caddy_repo() {
  local work got
  work=$(mktemp -d)
  curl -fsSL -m 60 https://dl.cloudsmith.io/public/caddy/stable/gpg.key -o "$work/key.asc" || return 1
  # Only the one pinned key goes into the keyring, whatever else the download holds.
  gpg --batch --quiet --homedir "$work" --import "$work/key.asc" 2>/dev/null || return 1
  gpg --batch --homedir "$work" --export "$CADDY_KEY" >"$work/key.gpg" 2>/dev/null
  got=$(gpg --batch --homedir "$work" --show-keys --with-colons "$work/key.gpg" 2>/dev/null |
        awk -F: '$1 == "pub" {n++} $1 == "fpr" && !f {f = $10} END {print n ":" f}')
  [ "$got" = "1:$CADDY_KEY" ] || { echo "the key of Caddy's repository is another one" >&2; return 1; }
  install -m 0644 "$work/key.gpg" "$CADDY_RING"
  echo "deb [signed-by=$CADDY_RING] https://dl.cloudsmith.io/public/caddy/stable/deb/debian any-version main" >"$CADDY_LIST"
  chmod 0644 "$CADDY_LIST"
  if ! apt-get update -qq -o Dir::Etc::sourcelist="$CADDY_LIST" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0; then
    mv -- "$CADDY_LIST" "$CADDY_LIST.off"
    return 1
  fi
  rm -rf -- "${work:?}"
}
if [ ! -s "$CADDY_LIST" ]; then
  if [ -d /var/lib/caddy ] && [ ! -e /var/lib/caddy.before-official ]; then
    cp -a /var/lib/caddy /var/lib/caddy.before-official
  fi
  caddy_repo || echo "WARNING: Caddy's own repository can't be used now; Ubuntu's older package stays. Run the deploy again later." >&2
fi
apt_install -o=Dpkg::Options::=--force-confdef -o=Dpkg::Options::=--force-confold caddy
caddy version
# A name from before stays only while it leads here: for one that doesn't, Caddy would go on asking for certificates in vain.
here=$(address "$HOST") || true
STILL=""
for h in $FORMER; do
  at=""
  for _ in 1 2 3; do at=$(address "$h") || true; [ -z "$at" ] || break; sleep 1; done
  if [ -z "$here" ] || [ "$at" = "$here" ]; then STILL="$STILL $h"
  else echo "left out: $h ${at:+leads to $at}${at:-leads nowhere}, not to this server"; fi
done
SITE_AT=""
if [ -e "$LIVE/index.html" ]; then SITE_AT=$LIVE; fi

# admin off: Caddy's control port (localhost:2019) would let any process on the server change what it serves. So a new
# configuration takes a restart (a second), not a reload. Bodies: the account API takes at most 4 MiB.
# read_body is for a whole upload: 4 MB in three minutes is 23 KB a second, a poor phone line. Answers that go on for
# hours (the event streams) have no limit.
#
# What goes to alice-api is decided on the address exactly as it was sent (vars_regexp on the raw one), because that is
# what alice-api reads: no decoding, no tidying of // or .. and no other case. The site's files are found the same way: only
# plain names (letters, digits, - _ and a dot inside), everything else is not found.

# Logs without what may be secret: no headers, no query, and of a page only which one: not the chat, the note or the
# preview it shows.
quiet() {
  cat <<'EOF'
format filter {
			wrap console
			fields {
				request>uri regexp "(?i)^(/lumiere/(?:chat|cloud|scenes|focus|memory|preview)/)[^?]*|(/preview/)[^?]*|[?].*" "$1$2"
				request>headers delete
				resp_headers delete
			}
		}
EOF
}
to_api() {
  cat <<EOF
reverse_proxy 127.0.0.1:$API_PORT {
				flush_interval -1
			}
EOF
}
# The site's pages: plain files in which nothing runs but the site's own files. A page is asked for without a slash at the end.
site_pages() {
  local own="https://$HOST/static/"
  cat <<EOF
		handle {
			header {
				Strict-Transport-Security "max-age=31536000"
				X-Content-Type-Options nosniff
				Referrer-Policy strict-origin-when-cross-origin
				Cross-Origin-Opener-Policy same-origin
				Cross-Origin-Resource-Policy same-origin
				Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=(), publickey-credentials-get=(), publickey-credentials-create=()"
				Content-Security-Policy "default-src 'none'; script-src $own; style-src $own; style-src-attr 'unsafe-inline'; img-src $own; font-src $own; media-src $own; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
				-Server
			}
			root * $SITE_AT
			encode zstd gzip
			route {
				redir @slash {re.slash.1} permanent
				header @static Cache-Control "public, max-age=300, must-revalidate"
				header @fresh Cache-Control no-cache
				handle @page {
					rewrite * {file_match.relative}
					file_server {
						hide .*
						disable_canonical_uris
					}
				}
				handle @security {
					file_server
				}
				handle {
					request_header -If-None-Match
					request_header -If-Modified-Since
					request_header -Range
					rewrite * /404.html
					header {
						Cache-Control no-cache
						-Etag
						-Last-Modified
						defer
					}
					file_server {
						status 404
						disable_canonical_uris
					}
				}
			}
		}
EOF
}
no_site() {
  cat <<EOF
		handle {
			header {
				Strict-Transport-Security "max-age=31536000"
				X-Content-Type-Options nosniff
				Cache-Control no-cache
				-Server
			}
			redir @root $([ -n "$WEB" ] && echo /lumiere || echo /account) 302
			respond 404
		}
EOF
}
caddyfile() {
  local account='(account|v1)([/?]|$)|[.]well-known/assetlinks[.]json([?]|$)'
  # it keeps a device's keys in the browser: only at an address that nothing else shares (alice/account/pages.py)
  [ -n "$WEB$SITE_AT" ] || account="$account|passkeys([/?]|\$)"
  cat <<EOF
{
$(if [ -n "$EMAIL" ]; then echo "	email $EMAIL"; fi)
	admin off
	log {
		output stderr
		$(quiet)
	}
	servers {
		timeouts {
			read_header 10s
			read_body 3m
			idle 2m
		}
	}
}

$HOST {
	@account vars_regexp {http.request.uri} ^/($account)
$(if [ -n "$WEB" ]; then cat <<'WEBEND'
	@lumiere {
		vars_regexp {http.request.uri} ^/lumiere([/?]|$)
		not vars_regexp {http.request.uri} ^/lumiere/(app|download|features|jobs|releases)([/?]|$)
	}
	@large vars_regexp {http.request.uri} ^/lumiere/api/
	@files vars_regexp {http.request.uri} ^/lumiere/static/
WEBEND
fi)
$(if [ -n "$SITE_AT" ]; then cat <<'SITEEND'
	@slash vars_regexp slash {http.request.uri} ^((?:/[A-Za-z0-9_-][A-Za-z0-9._-]*)+)/([?].*)?$
	@static path /static/*
	@fresh not path /static/*
	@security vars_regexp {http.request.uri} ^/[.]well-known/security[.]txt(?:[?]|$)
	@page {
		method GET HEAD
		vars_regexp {http.request.uri} ^/(?:[A-Za-z0-9_-][A-Za-z0-9._-]*(?:/[A-Za-z0-9_-][A-Za-z0-9._-]*)*)?(?:[?]|$)
		file {
			try_files {path} {path}/index.html
		}
	}
SITEEND
else echo '	@root vars_regexp {http.request.uri} ^/([?]|$)'; fi)
	route {
		handle @account {
			request_body {
				max_size 5MB
			}
			header {
				Strict-Transport-Security "max-age=31536000"
				X-Content-Type-Options nosniff
				Referrer-Policy no-referrer
				-Server
			}
			$(to_api)
		}
$(if [ -n "$WEB" ]; then cat <<WEBEND
		# ALICE in the browser: up to 32 MB in one request (alice/account/web.py MAX_BODY). alice-api sets the headers of each
		# answer itself. Only the app's own files are compressed: the rest are streams, or answers with secrets in them.
		handle @lumiere {
			route {
				request_body @large {
					max_size 33MiB
				}
				@small not vars_regexp {http.request.uri} ^/lumiere/api/
				request_body @small {
					max_size 5MB
				}
				encode @files zstd gzip
				header {
					?Strict-Transport-Security "max-age=31536000"
					?X-Content-Type-Options nosniff
					-Server
				}
				$(to_api)
			}
		}
WEBEND
fi)
$(if [ -n "$SITE_AT" ]; then site_pages; else no_site; fi)
	}
	log {
		output stderr
		$(quiet)
	}
}
EOF
  [ -n "${STILL// /}" ] || return 0
  cat <<EOF

# Names from before: the apps that know them go on, and the pages send people on to the new one.
$(printf '%s\n' $STILL | paste -sd, - | sed 's/,/, /g') {
	@known vars_regexp {http.request.uri} ^/((account|passkeys|privacy|v1)([/?]|$)|[?]|$)
	header {
		Strict-Transport-Security "max-age=31536000"
		X-Content-Type-Options nosniff
		Referrer-Policy no-referrer
		-Server
	}
	route {
		handle @known {
			request_body {
				max_size 5MB
			}
			$(to_api)
		}
		respond 404
	}
	log {
		output stderr
		$(quiet)
	}
}
EOF
}
caddyfile > /etc/caddy/Caddyfile.new
caddy fmt --overwrite /etc/caddy/Caddyfile.new >/dev/null 2>&1 || true
if ! out=$(caddy validate --config /etc/caddy/Caddyfile.new --adapter caddyfile 2>&1); then
  echo "$out" >&2; echo "HTTPS keeps its old settings" >&2; exit 1
fi
if [ -e /etc/caddy/Caddyfile ]; then cp -p /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before; fi
mv /etc/caddy/Caddyfile.new /etc/caddy/Caddyfile
install -d -m 0755 "$UNITS/caddy.service.d"
cat > "$UNITS/caddy.service.d/alice.conf" <<'EOF'
# No reload without the admin port: systemctl restart caddy.
[Service]
ExecReload=
EOF
systemctl daemon-reload
systemctl enable --quiet caddy
systemctl restart caddy || true
sleep 2
if ! systemctl is-active --quiet caddy; then
  journalctl -u caddy -n 20 --no-pager >&2 || true
  if [ -e /etc/caddy/Caddyfile.before ]; then
    cp -p /etc/caddy/Caddyfile.before /etc/caddy/Caddyfile
    systemctl restart caddy || true
  fi
  echo "caddy doesn't start with the new settings: back to the old ones" >&2; exit 1
fi

step "security updates and unused services"
# unattended-upgrades installs security updates every day, but a kernel fix only takes effect after a reboot, and this
# box runs untrusted code in containers (a kernel bug is the way out of one). So it reboots when an update needs it,
# at 04:50, after the 04:30 backup; every ALICE unit, the workspace mount, the egress filters and the timers are enabled
# and come back on their own (#1282). Our own file sorts after 50unattended-upgrades and 20auto-upgrades, so its
# values win and those distro files stay untouched.
apt_install unattended-upgrades >/dev/null
cat > /etc/apt/apt.conf.d/52alice-unattended-upgrades <<'EOF'
// Written by ALICE's deploy_oracle.sh (#1282): install security updates daily, reboot at 04:50 when one needs it.
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "04:50";
// Caddy from its own repository too; our Caddyfile stays when a package brings a new one.
Unattended-Upgrade::Origins-Pattern { "site=dl.cloudsmith.io"; };
Dpkg::Options { "--force-confdef"; "--force-confold"; };
EOF
chmod 0644 /etc/apt/apt.conf.d/52alice-unattended-upgrades
apt-config dump | grep -E '^Unattended-Upgrade::Automatic-Reboot(-Time)? ' || true
# The server's logs hold addresses and times of requests (never a message, a password or a code): a month is enough.
install -d -m 0755 /etc/systemd/journald.conf.d
printf '[Journal]\nMaxRetentionSec=1month\n' >/etc/systemd/journald.conf.d/52-alice.conf
systemctl restart systemd-journald
# rpcbind (NFS's port mapper) listens on port 111 on every address; nothing here uses NFS, so it doesn't run at all
# rather than relying on the firewall to hide it.
for unit in rpcbind.socket rpcbind.service; do
  if [ -n "$(systemctl list-unit-files "$unit" --no-legend 2>/dev/null)" ]; then
    systemctl disable --now --quiet "$unit" || true
  fi
done
if [ -f /var/run/reboot-required ]; then
  echo "a reboot is pending ($(tr '\n' ' ' 2>/dev/null </var/run/reboot-required.pkgs)): it happens at 04:50"
fi

step "firewall"
# Incoming: ssh on whatever port it listens on, 80 and 443. ufw is switched on only where nothing else guards the machine:
# Oracle's images bring rules of their own (/etc/iptables/rules.v4), which their boot disk needs, and Oracle says not to use
# ufw on them (https://docs.oracle.com/iaas/Content/Compute/known-issues.htm). There, those rules and the cloud's security
# list decide.
ssh_ports=$( { sshd -T 2>/dev/null | awk '$1 == "port" {print $2}'
               ss -Hltnp 2>/dev/null | awk '/"sshd"/ {n = split($4, a, ":"); print a[n]}'
               systemctl show -p Listen --value ssh.socket 2>/dev/null | grep -oE ':[0-9]+' | tr -d ':'; } |
             grep -E '^[0-9]{1,5}$' | sort -un || true)
[ -n "$ssh_ports" ] || ssh_ports=22
if command -v ufw >/dev/null && [[ "$(LC_ALL=C ufw status 2>/dev/null)" == "Status: active"* ]]; then
  guard=ufw
elif [ -s /etc/iptables/rules.v4 ] || [ -n "$(ls -A /sys/class/iscsi_session 2>/dev/null)" ]; then
  guard=own
else
  apt_install ufw >/dev/null
  guard=new
fi
if [ "$guard" = own ]; then
  echo "the machine has firewall rules of its own (/etc/iptables/rules.v4): left as they are."
  echo "ports 80 and 443 have to be open in them and in the cloud's security list"
else
  for port in $ssh_ports 80 443; do ufw allow "$port/tcp" >/dev/null; done
  if [ "$guard" = new ]; then ufw --force enable >/dev/null; fi
  ufw status | sed -n '1,12p'
fi

step "check"
systemctl enable --quiet alice-backup.timer
systemctl start alice-backup.timer
# The cores must not see the keys: looked at from inside their unit.
core_pid=$(systemctl show -p MainPID --value alice-server.service)
if [ "${core_pid:-0}" -gt 0 ] && nsenter -t "$core_pid" -m -- test -e "$ETC/device.key"; then
  echo "alice-server can see $ETC: its sandbox isn't in force" >&2; exit 1
fi
# Through the address people use, certificate included; a first certificate can take a minute or two.
answers() {  # PATH [text that its headers must have]
  local head
  for _ in $(seq 1 60); do
    head=$(curl -sS -m 10 -o /dev/null -D - "https://$HOST$1" 2>/dev/null | tr -d '\r') || true
    if [[ "$head" =~ ^HTTP/[0-9.]+\ 200 && "$head" == *"${2:-}"* ]]; then echo "https://$HOST$1: ok"; return 0; fi
    sleep 2
  done
  problems+=("https://$HOST$1 doesn't answer as it should: journalctl -u caddy -u alice-api")
}
answers /v1/server
if [ -n "$WEB" ]; then
  answers /lumiere/signin
  # The page alone says little: start an ALICE as a person's is started, and see that she answers.
  tried=0
  /usr/local/sbin/alice-ws app-check || tried=$?
  if [ "$tried" = 75 ]; then echo "WARNING: every place is taken, so no ALICE was started to try it: sudo alice-ws app-check later"
  elif [ "$tried" != 0 ]; then problems+=("no ALICE starts in the browser version: sudo alice-ws app-check says why"); fi
fi
if [ -n "$SITE_AT" ]; then answers / "script-src https://$HOST/static/;"; fi
# A backup of the new version's data, opened and checked like a restore would (the first one encrypted with age, too).
made=0
/usr/local/sbin/alice-backup || made=$?
if [ "$made" = 3 ]; then echo "WARNING: the backup after the update reports a problem: sudo alice-backup"
elif [ "$made" != 0 ]; then problems+=("no backup could be made with the new version: sudo alice-backup says why"); fi
if [ ! -e "$ETC/kit-shown" ]; then
  echo "SAVE THE RECOVERY KIT: without it no backup opens on another machine. Once, from your own PC:"
  echo "  ssh <this server> \"sudo alice-backup kit\" > alice-server-kit.txt     (then keep that file off the server)"
fi
if [ ${#problems[@]} -gt 0 ]; then
  echo "The new version runs, but this is not right yet:" >&2
  printf '  %s\n' "${problems[@]}" >&2
  exit 1
fi
step "done at ${SHA:0:8}"
