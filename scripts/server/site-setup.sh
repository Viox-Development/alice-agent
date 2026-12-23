#!/bin/bash
# The public site of an ALICE server, at / of its name. Root, safe to run again; the deploy runs it before it sets up Caddy.
#
#   sudo scripts/server/site-setup.sh FOLDER_OR_TAR_GZ     a new source: build.py, fetch.py, site.toml and what they need
#   sudo scripts/server/site-setup.sh                      no new source: renew the tools below and build once more
#
#   /opt/alice-site/<time>          the source as it was sent (root); "current" points to it, the one before is kept
#   /usr/local/sbin/alice-site      what is done with it, step by step (scripts/server/alice-site)
#   alice-site-fetch.service        fetch.py: which versions and models are out. The only part with a network
#   alice-site.service              build.py, then the look at the result and the switch; alice-site.timer: every three hours
#   /var/lib/alice-site/live        what Caddy serves, a link into versions/ beside it (root); the version before is kept
#
# A source or a build that fails changes nothing that people see.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "site-setup.sh: run as root" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
sources=/opt/alice-site tool=/usr/local/sbin/alice-site units=/etc/systemd/system
log() { echo "[site-setup] $*"; }
[[ $# -le 1 ]] || { echo "one source, a folder or a .tar.gz" >&2; exit 2; }
if [[ $# == 0 && ! -e $sources/current ]]; then echo "no site here yet: give its source" >&2; exit 2; fi

if ! id alice-site >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin alice-site
fi
install -d -m 0755 -o root -g root "$sources" /var/lib/alice-site /var/lib/alice-site/versions
install -m 0755 -o root -g root "$here/alice-site" "$tool"

# What both services may do: their own folder, 512 MB, a few minutes. Nothing of ALICE's is in their sight.
hardened() {
  cat <<'UNIT'
Type=oneshot
User=alice-site
Group=alice-site
UMask=0022
StateDirectory=alice-site-work
StateDirectoryMode=0700
WorkingDirectory=/var/lib/alice-site-work
Nice=10
MemoryMax=512M
MemorySwapMax=0
TasksMax=32
LimitFSIZE=300M
TimeoutStartSec=6min
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
PrivateUsers=yes
ProtectProc=invisible
ProcSubset=pid
ProtectClock=yes
ProtectHostname=yes
ProtectKernelLogs=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM
InaccessiblePaths=-/var/lib/alice -/etc/alice -/var/backups/alice -/srv/alice-ws -/etc/alice-ws -/var/lib/alice-ws -/run/alice-ws -/etc/caddy -/var/lib/caddy
UNIT
}
{
  cat <<'UNIT'
[Unit]
Description=ALICE site: what is out (versions, models)
Wants=network-online.target
After=network-online.target

[Service]
ExecStart=/usr/local/sbin/alice-site fetch
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
# The internet, and the machine's own resolver: no service of this machine, no private network, no cloud metadata.
IPAddressAllow=127.0.0.53 127.0.0.54
IPAddressDeny=localhost link-local multicast 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 172.16.0.0/12 192.168.0.0/16 fc00::/7
UNIT
  hardened
} >"$units/alice-site-fetch.service"
{
  cat <<'UNIT'
[Unit]
Description=ALICE site: build it and put it up
# Wants, not Requires: when nothing can be fetched, it is built with the data from before.
Wants=alice-site-fetch.service
After=alice-site-fetch.service

[Service]
ExecStart=/usr/local/sbin/alice-site build
# As root, outside the limits below: it takes plain files only, and looks at them before they go up.
ExecStartPost=+/usr/local/sbin/alice-site publish
PrivateNetwork=yes
RestrictAddressFamilies=AF_UNIX
UNIT
  hardened
} >"$units/alice-site.service"
cat >"$units/alice-site.timer" <<'UNIT'
[Unit]
Description=ALICE site: every three hours

[Timer]
OnCalendar=*-*-* 00/3:20:00
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
UNIT
chmod 0644 "$units"/alice-site{-fetch.service,.service,.timer}
systemctl daemon-reload

point_to() { ln -sfn -- "$1" "$sources/next" && mv -T -- "$sources/next" "$sources/current"; }
before=$(readlink "$sources/current" || true) new=""
if [[ $# == 1 ]]; then
  if [[ -d $1 ]]; then
    pack=$(mktemp /var/tmp/alice-site.XXXXXXXX)
    trap 'rm -f -- "${pack:?}"' EXIT
    tar -czf "$pack" -C "$1" .
  else
    pack=$1
  fi
  new=$("$tool" unpack "$pack")
  new=${new##*/}
  point_to "$new"
fi

# A run of the timer that is under way still has the older source.
systemctl stop alice-site.timer alice-site.service alice-site-fetch.service 2>/dev/null || true
since=$(date '+%F %T')
if systemctl start alice-site.service; then
  journalctl -u alice-site-fetch -u alice-site --since "$since" -o cat --no-pager | grep -v '^\(Starting\|Finished\|Deactivated\|alice-site.*: \(Deactivated\|Consumed\)\)' | tail -n 8 || true
  ok=1
else
  journalctl -u alice-site-fetch -u alice-site --since "$since" -o cat --no-pager | tail -n 25 >&2 || true
  ok=0
  if [[ -n $new ]]; then
    if [[ -n $before ]]; then point_to "$before"; else rm -f -- "${sources:?}/current"; fi
    rm -rf -- "${sources:?}/${new:?}"
  fi
fi
if [[ -e $sources/current ]]; then systemctl enable --quiet --now alice-site.timer; fi
[[ $ok == 1 ]] || { echo "the site was not built: what people see is what was there before" >&2; exit 1; }

# This source and the one before it stay.
if [[ -n $new ]]; then
  for d in "$sources"/*/; do
    d=${d%/} d=${d##*/}
    [[ $d == current || $d == "$new" || $d == "$before" ]] || rm -rf -- "${sources:?}/${d:?}"
  done
fi
log "live: $(readlink /var/lib/alice-site/live)"
