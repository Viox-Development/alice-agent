#!/usr/bin/env bash
# Deploy or update the ALICE server (#1050 step 12) on a Linux VPS, e.g. the Oracle Cloud A1 host.
#
# Runs as root on the server, non-interactive and safe to run again: it updates /opt/alice to the given ref of
# origin (main by default), installs what is missing and restarts the services. From a PC use
# scripts/deploy_oracle.ps1, which copies this file over and runs it in the background with a log.
#
#   sudo bash deploy_oracle.sh [--ref main] [--host 204-216-213-242.sslip.io] [--email you@example.com]
#                              [--max-accounts 50]
#
# What it sets up:
#   /opt/alice                 the code (root-owned git checkout) and its venv /opt/alice/venv, the exact package
#                              versions and hashes of uv.lock (uv itself is in /opt/alice-uv)
#   /var/lib/alice             ALICE_HOME of the server (user alice, 0700): accounts/<id>/ and server/accounts.sqlite3
#   /etc/alice/device.key      32 random bytes that seal the server's device keys (ALICE_KEY_FILE), outside ALICE_HOME
#   /etc/alice/backup.identity the age key of the daily encrypted backups
#   /etc/alice/mail.password, google.secret   the owner's own, when they set up mail or Google sign-in (docs/SERVER.md);
#                              this script only sets who may read them
#   alice-api.service          the account server on 127.0.0.1:8445 (sign-in, devices, vaults, gateway, cloud chats)
#   alice-server.service       one headless core per account (`alice server run`)
#   alice.slice                both services, with a higher CPU weight than the cloud workspaces
#   caddy                      from Caddy's own package repository (updated daily with the system): HTTPS on 443 (Let's Encrypt) -> 127.0.0.1:8445; 80 only for the certificate and redirect
#   alice-backup.timer         daily encrypted, restore-checked backup of /var/lib/alice to /var/backups/alice, 7 days
#                              kept; an off-box copy when /etc/alice/backup.conf names one
#   scripts/server/workspace-setup.sh, when present: the cloud workspaces (#1052)
#   unattended-upgrades        daily security updates with an automatic reboot at 04:50 when one needs it; rpcbind off
#
# The public host name is a setting ([server] public_host in /var/lib/alice/config.toml); give --host once and it is
# kept. Change it (a real domain later) by running this again with the new --host. --max-accounts writes [server]
# max_accounts, how many accounts the server takes; without it the setting stays as it is.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

REPO="https://github.com/Viox-Development/alice-agent.git"
REF="main"
HOST=""
EMAIL=""
MAX_ACCOUNTS=""
CODE=/opt/alice
HOME_DIR=/var/lib/alice
ETC=/etc/alice
BACKUPS=/var/backups/alice
UV_HOME=/opt/alice-uv
API_PORT=8445

while [ $# -gt 0 ]; do
  case "$1" in
    --ref) REF="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --email) EMAIL="$2"; shift 2 ;;
    --max-accounts) MAX_ACCOUNTS="$2"; shift 2 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
[[ "$REF" =~ ^[A-Za-z0-9._/-]{1,100}$ ]] || { echo "bad --ref" >&2; exit 2; }
[[ "$MAX_ACCOUNTS" =~ ^([1-9][0-9]{0,4})?$ ]] || { echo "bad --max-accounts" >&2; exit 2; }
[[ "$EMAIL" =~ ^([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+)?$ ]] || { echo "bad --email" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 2; }

step() { echo "== $(date '+%F %T') $*"; }

step "packages"
apt-get update -qq
apt-get install -y -qq -o=Dpkg::Use-Pty=0 git python3-venv python3-dev build-essential sqlite3 zstd age openssl gpg curl ca-certificates

step "user alice and folders"
if ! id alice >/dev/null 2>&1; then
  useradd --system --home-dir "$HOME_DIR" --shell /usr/sbin/nologin --user-group alice
fi
install -d -m 0700 -o alice -g alice "$HOME_DIR"
install -d -m 0750 -o root -g alice "$ETC"
install -d -m 0700 -o root -g root "$BACKUPS"
# The account cores' unit hides these two, so they have to exist before it starts.
install -d -m 0700 -o alice -g alice "$HOME_DIR/server" "$HOME_DIR/device"
if [ ! -s "$ETC/device.key" ]; then
  head -c 32 /dev/urandom > "$ETC/device.key"
fi
chown alice:alice "$ETC/device.key"; chmod 0400 "$ETC/device.key"
if [ ! -s "$ETC/backup.identity" ]; then
  rm -f "$ETC/backup.identity"
  (umask 077; age-keygen -o "$ETC/backup.identity" 2>/dev/null)
fi
chown root:root "$ETC/backup.identity"; chmod 0400 "$ETC/backup.identity"
# The owner's secrets for mail and Google sign-in: the account server reads them as group alice, nobody else.
for f in mail.password google.secret; do
  if [ -e "$ETC/$f" ]; then chown root:alice "$ETC/$f"; chmod 0640 "$ETC/$f"; fi
done

step "code: $REF"
if [ ! -d "$CODE/.git" ]; then
  git clone --quiet "$REPO" "$CODE"
fi
git -C "$CODE" fetch --quiet --prune origin
if git -C "$CODE" rev-parse --verify --quiet "origin/$REF" >/dev/null; then
  git -C "$CODE" checkout --quiet --force --detach "origin/$REF"
else
  git -C "$CODE" checkout --quiet --force --detach "$REF"
fi
git -C "$CODE" clean -fdq -e venv
chown -R root:root "$CODE"
echo "at $(git -C "$CODE" rev-parse --short HEAD): $(git -C "$CODE" log -1 --format=%s)"

step "python packages (uv.lock)"
# Exactly the versions and hashes of uv.lock: --locked stops the deploy when the lock doesn't belong to this version.
[ -x "$UV_HOME/bin/python" ] || python3 -m venv "$UV_HOME"
"$UV_HOME/bin/pip" install --quiet --disable-pip-version-check --only-binary :all: --require-hashes \
  -r "$CODE/scripts/server/uv-requirements.txt"
(
  cd "$CODE"
  export UV_PROJECT_ENVIRONMENT="$CODE/venv" UV_PYTHON_DOWNLOADS=never UV_CACHE_DIR=/var/cache/alice-uv UV_NO_CONFIG=1
  "$UV_HOME/bin/uv" sync --quiet --locked --no-dev --python "$(command -v python3)" --compile-bytecode
)
chmod -R a+rX "$CODE"

step "settings"
# [server] public_host: kept from the last run unless --host is given.
CFG="$HOME_DIR/config.toml"
if [ -n "$HOST" ]; then
  [[ "$HOST" =~ ^[A-Za-z0-9.-]{1,253}$ ]] || { echo "bad --host" >&2; exit 2; }
fi
HOST="$(CFG="$CFG" NEW="$HOST" MOST="$MAX_ACCOUNTS" "$CODE/venv/bin/python" - <<'PY'
import os, re, tomllib
from pathlib import Path
p, new = Path(os.environ["CFG"]), os.environ["NEW"]
text = p.read_text(encoding="utf-8") if p.exists() else ""
try:
    old = tomllib.loads(text).get("server", {}).get("public_host", "")
except tomllib.TOMLDecodeError:
    raise SystemExit(f"{p} is not valid TOML; fix it first")
host = new or old
if not host:
    raise SystemExit("no public host yet: run with --host <name>")


def put(text, key, line):
    """key = ... in the [server] table, and only there: another table may have a key of the same name."""
    found = re.search(r"(?m)^\[server\][ \t]*(?:#.*)?$", text)
    if not found:
        return text.rstrip() + ("\n\n" if text.strip() else "") + "[server]\n" + line + "\n"
    head, rest = text[:found.end()], text[found.end():]
    end = re.search(r"(?m)^[ \t]*\[", rest)
    table, tail = (rest[:end.start()], rest[end.start():]) if end else (rest, "")
    table, n = re.subn(rf"(?m)^[ \t]*{key}[ \t]*=.*$", line, table, count=1)
    return head + (table if n else "\n" + line + table) + tail


changed = text
if new and new != old:
    changed = put(changed, "public_host", f'public_host = "{new}"')
if os.environ["MOST"]:
    changed = put(changed, "max_accounts", f"max_accounts = {int(os.environ['MOST'])}")
if changed != text:
    tomllib.loads(changed)  # never leave a file that doesn't read
    p.write_text(changed, encoding="utf-8")
print(host)
PY
)"
# The server's processes read their settings; only root changes them (a core must not be able to point the mail
# password at another host).
chown root:alice "$CFG"; chmod 0640 "$CFG"
echo "public host: $HOST"

cat > "$ETC/alice.env" <<EOF
ALICE_HOME=$HOME_DIR
ALICE_KEY_FILE=$ETC/device.key
ALICE_SERVER_ROOT=$HOME_DIR
ALICE_PUBLIC_HOST=$HOST
PYTHONUNBUFFERED=1
LANG=C.UTF-8
EOF
chmod 0640 "$ETC/alice.env"; chown root:alice "$ETC/alice.env"

step "slice and services"
if [ -f "$CODE/scripts/server/alice.slice" ]; then
  install -m 0644 "$CODE/scripts/server/alice.slice" /etc/systemd/system/alice.slice
else
  cat > /etc/systemd/system/alice.slice <<'EOF'
[Unit]
Description=ALICE server (API and account cores)
Before=slices.target

[Slice]
CPUWeight=1000
IOWeight=500
EOF
fi

cat > /etc/systemd/system/alice-api.service <<EOF
[Unit]
Description=ALICE account server (sign-in, devices, vaults, gateway, cloud chats)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=alice
Group=alice
Slice=alice.slice
EnvironmentFile=$ETC/alice.env
WorkingDirectory=$HOME_DIR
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

[Install]
WantedBy=multi-user.target
EOF

# The account cores start workspace commands through the root helper with sudo (#1052), so this one can't have
# NoNewPrivileges, nor a setting that implies it (seccomp filters, RestrictNamespaces...); the commands themselves run
# in rootless containers. What it never needs is out of its sight: the server's keys and secrets, the account database
# and the sealed device keys. It deletes removed accounts from accounts/ and accounts-removed/, which stay open.
# OOMPolicy=continue: one core that runs out of memory doesn't take the others down.
cat > /etc/systemd/system/alice-server.service <<EOF
[Unit]
Description=ALICE server: one headless core per account
After=network-online.target alice-api.service
Wants=network-online.target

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

step "cloud workspaces"
if [ -x "$CODE/scripts/server/workspace-setup.sh" ] || [ -f "$CODE/scripts/server/workspace-setup.sh" ]; then
  bash "$CODE/scripts/server/workspace-setup.sh"
else
  echo "scripts/server/workspace-setup.sh not in this version yet: cloud chats have no workspace"
fi

step "memory limits"
# What the workspaces may take (user-<uid>.slice, set by workspace-setup.sh) and 1 GB for the system stay free of the
# server's own services; inside them the account cores leave 768 MB to the account API, so a crowd of cores can't push
# it out. On a small machine the parts overlap and the limits only keep one of them from taking everything.
total_mb=$(awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo)
ws_mb=0
if id alice-ws >/dev/null 2>&1; then
  ws=$(systemctl show -p MemoryMax --value "user-$(id -u alice-ws).slice" 2>/dev/null || true)
  if [[ "$ws" =~ ^[0-9]+$ ]] && [ "${#ws}" -lt 16 ]; then ws_mb=$((ws / 1048576)); fi
fi
alice_mb=$((total_mb - ws_mb - 1024))
if [ "$alice_mb" -lt $((total_mb * 2 / 5)) ]; then alice_mb=$((total_mb * 2 / 5)); fi
if [ "$alice_mb" -lt 1536 ]; then alice_mb=1536; fi
install -d -m 0755 /etc/systemd/system/alice.slice.d /etc/systemd/system/alice-server.service.d
cat > /etc/systemd/system/alice.slice.d/memory.conf <<EOF
# Written by deploy_oracle.sh from this machine's memory (${total_mb} MB).
[Slice]
MemoryMax=${alice_mb}M
EOF
cat > /etc/systemd/system/alice-server.service.d/memory.conf <<EOF
[Service]
MemoryMax=$((alice_mb - 768))M
MemoryHigh=$(((alice_mb - 768) * 9 / 10))M
TasksMax=8192
EOF
echo "of $total_mb MB: server $alice_mb MB, its account cores at most $((alice_mb - 768)) MB, workspaces $ws_mb MB"

step "backups"
# scripts/server/alice-backup (#1280): consistent SQLite copies of every database, encrypted with age, a restore check of each new backup,
# and an off-box copy once /etc/alice/backup.conf names one.
if [ -f "$CODE/scripts/server/alice-backup" ]; then
  install -m 0700 -o root -g root "$CODE/scripts/server/alice-backup" /usr/local/sbin/alice-backup
else
  echo "scripts/server/alice-backup not in this version yet: the backup script is left as it is"
fi
if [ ! -e "$ETC/backup.conf" ]; then
  cat > "$ETC/backup.conf" <<'EOF'
# Off-box copy of each nightly backup (docs/SERVER.md, Backups). Off while rclone_remote is empty.
# rclone_remote=NAME:PATH          an rclone remote, e.g. OCI Object Storage, S3 or SFTP on another machine
# rclone_config=/etc/alice/rclone.conf
# keep_days=14
rclone_remote=
EOF
fi
chown root:root "$ETC/backup.conf"; chmod 0600 "$ETC/backup.conf"
cat > /etc/systemd/system/alice-backup.service <<'EOF'
[Unit]
Description=ALICE server data backup (encrypted)

[Service]
Type=oneshot
Nice=10
IOSchedulingClass=idle
ExecStart=/usr/local/sbin/alice-backup
EOF
cat > /etc/systemd/system/alice-backup.timer <<'EOF'
[Unit]
Description=Daily ALICE server data backup

[Timer]
OnCalendar=*-*-* 04:30:00
RandomizedDelaySec=15min
Persistent=true

[Install]
WantedBy=timers.target
EOF

# Before the new version touches the data: a backup that opens, or no update. (The account database also keeps a copy
# of itself when a new version changes its tables, server/accounts.sqlite3.v<old>.bak.)
if [ -s "$HOME_DIR/server/accounts.sqlite3" ]; then
  /usr/local/sbin/alice-backup || { echo "the backup before the update failed: nothing was restarted" >&2; exit 1; }
fi

step "egress filter for the alice user"
# The API and the account cores (user alice) call model providers, git hosts and the like on the internet; they never
# need the cloud metadata service or private networks. Blocking those in the kernel for that uid means no account
# setting (a provider address, a connection URL) can make the server reach them, whatever a name resolves to later.
# Loopback stays open: each account's own CLIProxyAPI and the account API listen there. Port 25 is closed for every
# user but root, the workspaces' containers included: nothing here is a mail server (codes go out over 465 or 587).
apt-get install -y -qq -o=Dpkg::Use-Pty=0 nftables >/dev/null
ALICE_UID=$(id -u alice)
cat > /usr/local/sbin/alice-egress <<EOF
#!/usr/bin/env bash
set -euo pipefail
nft -f - <<'NFT'
table inet alice_srv
delete table inet alice_srv
table inet alice_srv {
  chain output {
    type filter hook output priority filter; policy accept;
    meta skuid != 0 meta oifname != "lo" tcp dport 25 counter reject with tcp reset
    meta skuid != $ALICE_UID accept
    ip daddr 127.0.0.0/8 accept
    ip6 daddr ::1 accept
    ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 169.254.0.0/16, 172.16.0.0/12, 192.0.0.0/24, 192.168.0.0/16, 198.18.0.0/15 } counter reject with icmpx type admin-prohibited
    ip6 daddr { fc00::/7, fe80::/10 } counter reject with icmpx type admin-prohibited
  }
}
NFT
EOF
chmod 0700 /usr/local/sbin/alice-egress
cat > /etc/systemd/system/alice-egress.service <<'EOF'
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
systemctl daemon-reload
systemctl enable --quiet alice-egress.service
systemctl restart alice-egress.service
nft list table inet alice_srv >/dev/null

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
  got=$(gpg --batch --homedir "$work" --show-keys --with-colons "$work/key.asc" 2>/dev/null |
        awk -F: '$1 == "fpr" && !seen {print $10; seen = 1}')
  [ "$got" = "$CADDY_KEY" ] || { echo "the key of Caddy's repository is another one ($got)" >&2; return 1; }
  gpg --batch --homedir "$work" --dearmor <"$work/key.asc" >"$work/key.gpg" 2>/dev/null || return 1
  install -m 0644 "$work/key.gpg" "$CADDY_RING"
  echo "deb [signed-by=$CADDY_RING] https://dl.cloudsmith.io/public/caddy/stable/deb/debian any-version main" >"$CADDY_LIST"
  chmod 0644 "$CADDY_LIST"
  if ! apt-get update -qq -o Dir::Etc::sourcelist="$CADDY_LIST" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0; then
    mv -- "$CADDY_LIST" "$CADDY_LIST.off"
    return 1
  fi
  rm -rf -- "$work"
}
if [ ! -s "$CADDY_LIST" ]; then
  if [ -d /var/lib/caddy ] && [ ! -e /var/lib/caddy.before-official ]; then
    cp -a /var/lib/caddy /var/lib/caddy.before-official
  fi
  caddy_repo || echo "WARNING: Caddy's own repository can't be used now; Ubuntu's older package stays. Run the deploy again later." >&2
fi
apt-get install -y -qq -o=Dpkg::Use-Pty=0 -o=Dpkg::Options::=--force-confdef -o=Dpkg::Options::=--force-confold caddy
caddy version
# admin off: Caddy's control port (localhost:2019) would let any process on the server change what it serves. So a new
# configuration takes a restart (a second), not a reload. Bodies: the account API takes at most 4 MiB.
{
  echo "{"
  if [ -n "$EMAIL" ]; then echo "	email $EMAIL"; fi
  cat <<EOF
	admin off
	servers {
		timeouts {
			read_header 10s
			idle 2m
		}
	}
}

$HOST {
	request_body {
		max_size 5MB
	}
	reverse_proxy 127.0.0.1:$API_PORT {
		flush_interval -1
	}
	header {
		Strict-Transport-Security "max-age=31536000"
		X-Content-Type-Options nosniff
		Referrer-Policy no-referrer
		-Server
	}
	log {
		output stderr
		format filter {
			wrap console
			fields {
				request>uri regexp [?].* ""
				request>headers delete
				resp_headers delete
			}
		}
	}
}
EOF
} > /etc/caddy/Caddyfile
install -d -m 0755 /etc/systemd/system/caddy.service.d
cat > /etc/systemd/system/caddy.service.d/alice.conf <<'EOF'
# No reload without the admin port: systemctl restart caddy.
[Service]
ExecReload=
EOF
if ! out=$(caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile 2>&1); then
  echo "$out" >&2; exit 1
fi

step "security updates and unused services"
# unattended-upgrades installs security updates every day, but a kernel fix only takes effect after a reboot, and this
# box runs untrusted code in containers (a kernel bug is the way out of one). So it reboots when an update needs it,
# at 04:50, after the 04:30 backup; every ALICE unit, the workspace mount, the egress filters and the timers are enabled
# and come back on their own (#1282). Our own file sorts after 50unattended-upgrades and 20auto-upgrades, so its
# values win and those distro files stay untouched.
apt-get install -y -qq -o=Dpkg::Use-Pty=0 unattended-upgrades >/dev/null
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
ufw allow 22/tcp >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw status | sed -n '1,12p'

step "start"
systemctl daemon-reload
systemctl enable --quiet alice-api.service alice-server.service alice-backup.timer caddy
systemctl restart alice-api.service
sleep 2
systemctl restart alice-server.service
systemctl restart caddy
systemctl start alice-backup.timer

step "health"
for _ in $(seq 1 30); do
  if curl -fsS -m 5 "http://127.0.0.1:$API_PORT/v1/server" >/dev/null; then break; fi
  sleep 1
done
if curl -fsS -m 5 "http://127.0.0.1:$API_PORT/v1/server" >/dev/null; then echo "account API: ok"; else
  echo "account API: not answering"; journalctl -u alice-api -n 30 --no-pager; exit 1
fi
# The cores must not see the keys: looked at from inside their unit.
core_pid=$(systemctl show -p MainPID --value alice-server.service)
if [ "${core_pid:-0}" -gt 0 ] && nsenter -t "$core_pid" -m -- test -e "$ETC/device.key"; then
  echo "alice-server can see $ETC: its sandbox isn't in force" >&2; exit 1
fi
systemctl is-active alice-server.service
for _ in $(seq 1 60); do
  if curl -fsS -m 10 "https://$HOST/v1/server" >/dev/null 2>&1; then echo "https://$HOST: ok"; break; fi
  sleep 2
done
curl -fsS -m 10 "https://$HOST/v1/server" >/dev/null 2>&1 || echo "https://$HOST not answering yet (certificate still being issued?): journalctl -u caddy"
# The restore test: the newest backup, decrypted and unpacked into a temp folder, every database PRAGMA integrity_check.
if compgen -G "$BACKUPS/alice-*.tar.zst.age" >/dev/null; then
  /usr/local/sbin/alice-backup verify || echo "backup restore check FAILED: sudo alice-backup verify"
else
  echo "no backup yet (the first runs at 04:30; now: sudo systemctl start alice-backup)"
fi
if [ ! -e "$ETC/kit-shown" ]; then
  echo "SAVE THE RECOVERY KIT: without it no backup opens on another machine. Once, from your own PC:"
  echo "  ssh <this server> sudo alice-backup kit > alice-server-kit.txt     (then keep that file off the server)"
fi
step "done at $(git -C "$CODE" rev-parse --short HEAD)"
