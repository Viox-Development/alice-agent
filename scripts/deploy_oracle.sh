#!/usr/bin/env bash
# Deploy or update the ALICE server (#1050 step 12) on a Linux VPS, e.g. the Oracle Cloud A1 host.
#
# Runs as root on the server, non-interactive and safe to run again: it updates /opt/alice to the given ref of
# origin (main by default), installs what is missing and restarts the services. From a PC use
# scripts/deploy_oracle.ps1, which copies this file over and runs it in the background with a log.
#
#   sudo bash deploy_oracle.sh [--ref main] [--host 204-216-213-242.sslip.io] [--email you@example.com]
#
# What it sets up:
#   /opt/alice                 the code (root-owned git checkout) and its venv /opt/alice/venv
#   /var/lib/alice             ALICE_HOME of the server (user alice, 0700): accounts/<id>/ and server/accounts.sqlite3
#   /etc/alice/device.key      32 random bytes that seal the server's device keys (ALICE_KEY_FILE), outside ALICE_HOME
#   /etc/alice/backup.key      key of the daily encrypted backups
#   alice-api.service          the account server on 127.0.0.1:8445 (sign-in, devices, vaults, gateway, cloud chats)
#   alice-server.service       one headless core per account (`alice server run`)
#   alice.slice                both services, with a higher CPU weight than the cloud workspaces
#   caddy                      HTTPS on 443 (Let's Encrypt) -> 127.0.0.1:8445; 80 only for the certificate and redirect
#   alice-backup.timer         daily encrypted, restore-checked backup of /var/lib/alice to /var/backups/alice, 7 days
#                              kept; an off-box copy when /etc/alice/backup.conf names one
#   scripts/server/workspace-setup.sh, when present: the cloud workspaces (#1052)
#   unattended-upgrades        daily security updates with an automatic reboot at 04:50 when one needs it; rpcbind off
#
# The public host name is a setting ([server] public_host in /var/lib/alice/config.toml); give --host once and it is
# kept. Change it (a real domain later) by running this again with the new --host.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

REPO="https://github.com/Viox-Development/alice-agent.git"
REF="main"
HOST=""
EMAIL=""
CODE=/opt/alice
HOME_DIR=/var/lib/alice
ETC=/etc/alice
BACKUPS=/var/backups/alice
API_PORT=8445

while [ $# -gt 0 ]; do
  case "$1" in
    --ref) REF="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --email) EMAIL="$2"; shift 2 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
[[ "$REF" =~ ^[A-Za-z0-9._/-]{1,100}$ ]] || { echo "bad --ref" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 2; }

step() { echo "== $(date '+%F %T') $*"; }

step "packages"
apt-get update -qq
apt-get install -y -qq -o=Dpkg::Use-Pty=0 git python3-venv python3-dev build-essential caddy sqlite3 zstd openssl curl ca-certificates

step "user alice and folders"
if ! id alice >/dev/null 2>&1; then
  useradd --system --home-dir "$HOME_DIR" --shell /usr/sbin/nologin --user-group alice
fi
install -d -m 0700 -o alice -g alice "$HOME_DIR"
install -d -m 0750 -o root -g alice "$ETC"
install -d -m 0700 -o root -g root "$BACKUPS"
if [ ! -s "$ETC/device.key" ]; then
  head -c 32 /dev/urandom > "$ETC/device.key"
fi
chown alice:alice "$ETC/device.key"; chmod 0400 "$ETC/device.key"
if [ ! -s "$ETC/backup.key" ]; then
  head -c 48 /dev/urandom | base64 -w0 > "$ETC/backup.key"
fi
chown root:root "$ETC/backup.key"; chmod 0400 "$ETC/backup.key"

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

step "venv"
[ -x "$CODE/venv/bin/python" ] || python3 -m venv "$CODE/venv"
"$CODE/venv/bin/pip" install --quiet --upgrade pip
pip_log=$(mktemp)
"$CODE/venv/bin/pip" install --quiet -e "$CODE" >"$pip_log" 2>&1 || { cat "$pip_log" >&2; rm -f "$pip_log"; exit 1; }
rm -f "$pip_log"
chmod -R a+rX "$CODE"

step "settings"
# [server] public_host: kept from the last run unless --host is given.
CFG="$HOME_DIR/config.toml"
if [ -n "$HOST" ]; then
  [[ "$HOST" =~ ^[A-Za-z0-9.-]{1,253}$ ]] || { echo "bad --host" >&2; exit 2; }
fi
HOST="$(CFG="$CFG" NEW="$HOST" "$CODE/venv/bin/python" - <<'PY'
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
if new and new != old:
    line = f'public_host = "{new}"'
    if re.search(r"(?m)^public_host\s*=.*$", text):
        text = re.sub(r"(?m)^public_host\s*=.*$", line, text, count=1)
    elif re.search(r"(?m)^\[server\]\s*$", text):
        text = re.sub(r"(?m)^\[server\]\s*$", "[server]\n" + line, text, count=1)
    else:
        text = text.rstrip() + ("\n\n" if text.strip() else "") + "[server]\n" + line + "\n"
    p.write_text(text, encoding="utf-8")
print(host)
PY
)"
chown alice:alice "$CFG"; chmod 0600 "$CFG"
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
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$HOME_DIR
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes

[Install]
WantedBy=multi-user.target
EOF

# The account cores start workspace commands through the root helper with sudo (#1052), so this one can't have
# NoNewPrivileges; the commands themselves run in rootless containers.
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

[Install]
WantedBy=multi-user.target
EOF

step "cloud workspaces"
if [ -x "$CODE/scripts/server/workspace-setup.sh" ] || [ -f "$CODE/scripts/server/workspace-setup.sh" ]; then
  bash "$CODE/scripts/server/workspace-setup.sh"
else
  echo "scripts/server/workspace-setup.sh not in this version yet: cloud chats have no workspace"
fi

step "backups"
# scripts/server/alice-backup (#1280): consistent SQLite copies of every database, a restore check of each new backup,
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

step "egress filter for the alice user"
# The API and the account cores (user alice) call model providers, git hosts and the like on the internet; they never
# need the cloud metadata service or private networks. Blocking those in the kernel for that uid means no account
# setting (a provider address, a connection URL) can make the server reach them, whatever a name resolves to later.
# Loopback stays open: each account's own CLIProxyAPI and the account API listen there.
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
Description=ALICE server: no cloud metadata or private networks for the alice user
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
{
  echo "{"
  [ -n "$EMAIL" ] && echo "  email $EMAIL"
  echo "}"
  cat <<EOF

$HOST {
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
		format console
	}
}
EOF
} > /etc/caddy/Caddyfile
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
EOF
chmod 0644 /etc/apt/apt.conf.d/52alice-unattended-upgrades
apt-config dump | grep -E '^Unattended-Upgrade::Automatic-Reboot(-Time)? ' || true
# rpcbind (NFS's port mapper) listens on port 111 on every address; nothing here uses NFS, so it doesn't run at all
# rather than relying on the firewall to hide it.
for unit in rpcbind.socket rpcbind.service; do
  if systemctl list-unit-files "$unit" --no-legend 2>/dev/null | grep -q .; then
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
systemctl reload-or-restart caddy
systemctl start alice-backup.timer

step "health"
for i in $(seq 1 30); do
  if curl -fsS -m 5 "http://127.0.0.1:$API_PORT/v1/server" >/dev/null; then break; fi
  sleep 1
done
curl -fsS -m 5 "http://127.0.0.1:$API_PORT/v1/server" >/dev/null && echo "account API: ok" || {
  echo "account API: not answering"; journalctl -u alice-api -n 30 --no-pager; exit 1; }
systemctl is-active alice-server.service
for i in $(seq 1 60); do
  if curl -fsS -m 10 "https://$HOST/v1/server" >/dev/null 2>&1; then echo "https://$HOST: ok"; break; fi
  sleep 2
done
curl -fsS -m 10 "https://$HOST/v1/server" >/dev/null 2>&1 || echo "https://$HOST not answering yet (certificate still being issued?): journalctl -u caddy"
# The restore test: the newest backup, decrypted and unpacked into a temp folder, every database PRAGMA integrity_check.
if compgen -G "$BACKUPS/alice-*.tar.zst.enc" >/dev/null; then
  /usr/local/sbin/alice-backup verify || echo "backup restore check FAILED: sudo alice-backup verify"
else
  echo "no backup yet (the first runs at 04:30; now: sudo systemctl start alice-backup)"
fi
step "done at $(git -C "$CODE" rev-parse --short HEAD)"
