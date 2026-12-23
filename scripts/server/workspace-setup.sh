#!/bin/bash
# Installs the ALICE cloud workspaces (#1052) on an Ubuntu 24.04 server. Root, idempotent, non-interactive:
# run it again after an update (it rebuilds on package or Containerfile changes, grows the disk pool when
# the configured size grew, and never shrinks or recreates a pool that holds data).
#
#   sudo scripts/server/workspace-setup.sh [workspace_pool_disk=100g] [other [server] key=value ...] [--rebuild]
#
# Settings: the [server] table of the server's root config (ALICE_SERVER_CONFIG, default /var/lib/alice/config.toml),
# then ALICE_WS_<KEY> environment variables, then key=value arguments. Defaults:
#   workspace_root=/srv/alice-ws  workspace_helper=/usr/local/sbin/alice-ws  workspace_image=localhost/alice-ws:latest
#   workspace_memory=3g  workspace_cpus=1  workspace_disk=3g  workspace_pids=512  workspace_idle=1800
#   workspace_keep=259200 (a chat folder's life after its last use, until the chat is deleted; 1 hour to 30 days)
#   workspace_pool_memory=9g  workspace_max_running=4  workspace_pool_disk=100g  workspace_dns=1.1.1.1,9.9.9.9
#   workspace_app_slots=0 (ALICE in the browser: how many accounts can ever have one; 0 leaves it off, 1000 is plenty)
#   workspace_app_memory=1g  workspace_app_disk=2g  workspace_app_max_running=20
#   workspace_cpu_day=14400 (seconds of a core an account may use a day, 0: no limit)  workspace_cpu_slow=0.1 (after that)
#   workspace_runtime= (runsc: the containers run in gVisor, which has to be installed first; docs/SERVER.md)
#
# What it sets up: packages (podman, slirp4netns, passt, uidmap, xfsprogs, acl, nftables, catatonit), the users
# alice (server, home /var/lib/alice 0700) and alice-ws (rootless Podman, lingering), the XFS pool image with project
# quotas mounted at the workspace root, cgroup delegation and the memory cap of alice-ws's user slice, alice.slice for
# the server, the egress filter, the gc timer, the root helper with its sudoers rule, and the workspace image.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
[[ $EUID -eq 0 ]] || { echo "workspace-setup.sh: run as root" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
log() { echo "[workspace-setup] $*"; }

# ------------------------------------------------------------------------------------------------------ settings
# shellcheck disable=SC2054  # the dns default is one comma-separated value
declare -A C=(
  [workspace_root]=/srv/alice-ws [workspace_helper]=/usr/local/sbin/alice-ws [workspace_image]=localhost/alice-ws:latest
  [workspace_memory]=3g [workspace_cpus]=1 [workspace_disk]=3g [workspace_pids]=512 [workspace_idle]=1800 [workspace_keep]=259200
  [workspace_pool_memory]=9g [workspace_max_running]=4 [workspace_pool_disk]=100g [workspace_dns]=1.1.1.1,9.9.9.9
  [workspace_public_ips]=''
  [workspace_app_slots]=0 [workspace_app_memory]=1g [workspace_app_disk]=2g [workspace_app_max_running]=20
  [workspace_cpu_day]=14400 [workspace_cpu_slow]=0.1 [workspace_runtime]=''
)
config=${ALICE_SERVER_CONFIG:-/var/lib/alice/config.toml}
if [[ -r $config ]]; then
  settings=$(python3 -I - "$config" <<'EOF'
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    server = tomllib.load(f).get("server", {})
for k, v in server.items():
    if k.startswith("workspace_") and isinstance(v, (str, int, float)) and not isinstance(v, bool):
        import re
        if not re.fullmatch(r'workspace_[a-z_]+', k) or not re.fullmatch(r'[a-zA-Z0-9/:.,_@-]*', str(v)):
            raise SystemExit('invalid workspace config')
        print(f"{k}={v}")
EOF
)
  while IFS='=' read -r k v; do
    [[ -n $k && -n ${C[$k]+x} ]] && C[$k]=$v
  done <<<"$settings"
fi
for k in "${!C[@]}"; do
  e=ALICE_WS_${k#workspace_}; e=${e^^}
  [[ -n ${!e:-} ]] && C[$k]=${!e}
done
rebuild=0
for a in "$@"; do
  case $a in
    --rebuild) rebuild=1 ;;
    *=*) k=${a%%=*}; [[ $k == workspace_* ]] || k=workspace_$k; [[ -n ${C[$k]+x} ]] || { echo "unknown setting: $a" >&2; exit 2; }; C[$k]=${a#*=} ;;
    *) echo "unknown argument: $a" >&2; exit 2 ;;
  esac
done
root=${C[workspace_root]} helper=${C[workspace_helper]} image=${C[workspace_image]}
# The account server owns config.toml. Never grant it a root install path or arbitrary mount point.
[[ $root == /srv/alice-ws && $helper == /usr/local/sbin/alice-ws && $image == localhost/alice-ws:latest ]] || {
  echo 'unsupported workspace path or image (requires root provisioning)' >&2; exit 2;
}
# config.toml is writable by the server user: only sane values go into the root-owned helper config (the helper
# checks the same bounds again).
[[ ${C[workspace_memory]} =~ ^[0-9]+[mMgG]$ && ${C[workspace_disk]} =~ ^[0-9]+[mMgG]$ &&
   ${C[workspace_pool_memory]} =~ ^[0-9]+[mMgG]$ && ${C[workspace_cpus]} =~ ^(0\.[1-9][0-9]*|1(\.[0-9]+)?|2(\.0+)?)$ &&
   ${C[workspace_pids]} =~ ^[0-9]{2,4}$ && ${C[workspace_max_running]} =~ ^[1-8]$ &&
   ${C[workspace_idle]} =~ ^[1-9][0-9]{1,5}$ && ${C[workspace_keep]} =~ ^[1-9][0-9]{3,6}$ ]] ||
  { echo 'invalid workspace limits' >&2; exit 2; }
((C[workspace_keep] >= 3600 && C[workspace_keep] <= 2592000)) || { echo 'invalid workspace limits' >&2; exit 2; }
C[workspace_memory]=${C[workspace_memory],,} C[workspace_disk]=${C[workspace_disk],,} C[workspace_pool_memory]=${C[workspace_pool_memory],,}
mem_b=$(numfmt --from=iec "${C[workspace_memory]^^}") disk_b=$(numfmt --from=iec "${C[workspace_disk]^^}")
((mem_b >= 256 * 1024 ** 2 && mem_b <= 8 * 1024 ** 3 && disk_b >= 256 * 1024 ** 2 && disk_b <= 64 * 1024 ** 3 &&
  C[workspace_pids] >= 64 && C[workspace_pids] <= 4096)) || { echo 'invalid workspace limits' >&2; exit 2; }
[[ ${C[workspace_app_slots]} =~ ^[0-9]{1,5}$ && ${C[workspace_app_memory]} =~ ^[0-9]+[mMgG]$ &&
   ${C[workspace_app_disk]} =~ ^[0-9]+[mMgG]$ && ${C[workspace_app_max_running]} =~ ^[1-9][0-9]{0,2}$ ]] ||
  { echo 'invalid app limits' >&2; exit 2; }
[[ ${C[workspace_cpu_day]} =~ ^[0-9]{1,6}$ && ${C[workspace_cpu_slow]} =~ ^(0\.[0-9]*[1-9]|1)$ ]] || { echo 'invalid CPU limits' >&2; exit 2; }
[[ ${C[workspace_runtime]} =~ ^(runsc)?$ ]] || { echo 'workspace_runtime is "runsc" or empty' >&2; exit 2; }
[[ -z ${C[workspace_runtime]} || -x /usr/bin/runsc ]] || { echo 'workspace_runtime is runsc, but gVisor is not installed (docs/SERVER.md)' >&2; exit 2; }
# The host's public address (NAT, not on any interface) is blocked for the workspaces like its own addresses; without
# it the containers get no network at all. Default: the address [server] public_host resolves to.
if [[ -z ${C[workspace_public_ips]} && -r $config ]]; then
  ph=$(python3 -I -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb")).get("server", {}).get("public_host", ""))' "$config" || true)
  if [[ $ph =~ ^[A-Za-z0-9.-]{1,253}$ ]]; then
    C[workspace_public_ips]=$(getent ahostsv4 "$ph" | awk '{print $1}' | sort -u | paste -sd, - || true)
    log "public address of $ph: ${C[workspace_public_ips]:-none}"
  fi
fi
python3 -I - "${C[workspace_public_ips]}" "${C[workspace_dns]}" <<'PY'
import ipaddress, sys
for arg in sys.argv[1:]:
    for ip in arg.split(',') if arg else []:
        if not ipaddress.IPv4Address(ip).is_global:
            raise SystemExit('public IPv4 addresses required')
PY
if [[ -z ${C[workspace_public_ips]} ]]; then log 'workspace_public_ips not set: containers run offline'; fi
[[ ${C[workspace_pool_disk]} =~ ^[0-9]+[kmgtKMGT]?$ ]] || { echo "bad workspace_pool_disk" >&2; exit 2; }
to_bytes() { numfmt --from=iec "${1^^}"; }
pool_bytes=$(to_bytes "${C[workspace_pool_disk]}")
((pool_bytes >= 3 * 1024 ** 3 && pool_bytes <= 1024 ** 4)) || { echo 'workspace_pool_disk must be 3g..1t' >&2; exit 2; }
slice_bytes=$(($(to_bytes "${C[workspace_pool_memory]}") + 1024 ** 3))  # pool + 1 GB of headroom (podman, conmon)

# ------------------------------------------------------------------------------------------------------ packages
need=(podman slirp4netns passt uidmap xfsprogs acl nftables catatonit dbus-user-session util-linux sudo)
missing=()
for p in "${need[@]}"; do dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' || missing+=("$p"); done
if ((${#missing[@]})); then
  log "installing ${missing[*]}"
  apt-get update -q
  apt-get install -y -q --no-install-recommends "${missing[@]}"
fi

# --------------------------------------------------------------------------------------------------------- users
if ! id alice >/dev/null 2>&1; then
  log "creating user alice"
  useradd --system --user-group --home-dir /var/lib/alice --create-home --shell /usr/sbin/nologin alice
fi
install -d -o alice -g alice -m 0700 /var/lib/alice
if ! id alice-ws >/dev/null 2>&1; then
  log "creating user alice-ws"
  useradd --system --user-group --home-dir /var/lib/alice-ws --create-home --shell /usr/sbin/nologin alice-ws
fi
install -d -o alice-ws -g alice-ws -m 0700 /var/lib/alice-ws
ws_uid=$(id -u alice-ws)
# Rootless Podman needs subordinate ids (system users get none): 65536 after the highest range in use.
for f in /etc/subuid /etc/subgid; do
  if ! grep -q '^alice-ws:' "$f"; then
    start=$(awk -F: 'BEGIN {m = 100000} {if ($2 + $3 > m) m = $2 + $3} END {print m}' /etc/subuid /etc/subgid)
    [[ $f == /etc/subuid ]] && usermod --add-subuids "$start-$((start + 65535))" alice-ws
    [[ $f == /etc/subgid ]] && usermod --add-subgids "$start-$((start + 65535))" alice-ws
  fi
done
# ALICE in the browser: 2048 more ids for each account (alice-ws, app_slot), in one range of their own. Where it begins
# inside alice-ws's user namespace: after its own id (0) and the 65536 from above.
app_ids_host=0 app_ids_inner=65537 app_slots=$((10#${C[workspace_app_slots]}))
if ((app_slots > 0)); then
  want=$((app_slots * 2048))
  app_ids_host=$(awk -F: -v w="$want" '$1 == "alice-ws" && $3 == w {print $2; exit}' /etc/subuid)
  if [[ -z $app_ids_host ]]; then
    [[ $(grep -c '^alice-ws:' /etc/subuid) == 1 ]] || {
      echo 'workspace_app_slots can be set only once: the ids of existing accounts depend on it' >&2; exit 2; }
    app_ids_host=$(awk -F: 'BEGIN {m = 1000000} {if ($2 + $3 > m) m = $2 + $3} END {print m}' /etc/subuid /etc/subgid)
    usermod --add-subuids "$app_ids_host-$((app_ids_host + want - 1))" --add-subgids "$app_ids_host-$((app_ids_host + want - 1))" alice-ws
  fi
fi
# The server user must never be readable by the workspace user.
for d in /var/lib/alice /etc/alice; do
  [[ -d $d ]] && chmod o-rwx "$d"
done

# -------------------------------------------------------------------------------------- systemd: slices, linger
install -m 0644 "$here/alice.slice" /etc/systemd/system/alice.slice
install -d /etc/systemd/system/user@$ws_uid.service.d /etc/systemd/system/user-$ws_uid.slice.d
cat >/etc/systemd/system/user@$ws_uid.service.d/alice-ws.conf <<EOF
# ALICE workspaces: the user manager of alice-ws may set CPU, memory and pids limits on its containers.
[Service]
Delegate=cpu cpuset io memory pids
EOF
cat >/etc/systemd/system/user-$ws_uid.slice.d/alice-ws.conf <<EOF
# ALICE workspaces: safety cap on everything alice-ws runs (workspace pool + headroom).
[Slice]
MemoryMax=$slice_bytes
MemorySwapMax=0
TasksMax=8192
EOF
systemctl daemon-reload
loginctl enable-linger alice-ws
systemctl start "user@$ws_uid.service"
for _ in $(seq 50); do [[ -S /run/user/$ws_uid/bus ]] && break; sleep 0.2; done
[[ -S /run/user/$ws_uid/bus ]] || { echo "the user manager of alice-ws did not start" >&2; exit 1; }
if ! grep -qw cpu "/sys/fs/cgroup/user.slice/user-$ws_uid.slice/user@$ws_uid.service/cgroup.controllers"; then
  systemctl restart "user@$ws_uid.service"
  sleep 1
fi
for ctl in cpu memory pids; do
  grep -qw "$ctl" "/sys/fs/cgroup/user.slice/user-$ws_uid.slice/user@$ws_uid.service/cgroup.controllers" || exit 1
done
# The workspaces' slice inside the user manager: every container a scope with the default (equal) weight.
install -d -o alice-ws -g alice-ws /var/lib/alice-ws/.config /var/lib/alice-ws/.config/systemd /var/lib/alice-ws/.config/systemd/user \
  /var/lib/alice-ws/.config/containers
cat >/var/lib/alice-ws/.config/systemd/user/workspaces.slice <<'EOF'
[Unit]
Description=ALICE workspaces (one scope per account, equal CPU weight)

[Slice]
CPUWeight=100
MemoryAccounting=yes
TasksAccounting=yes
[Install]
WantedBy=default.target
EOF
cat >/var/lib/alice-ws/.config/containers/containers.conf <<'EOF'
[containers]
log_driver = "none"
[engine]
cgroup_manager = "systemd"
events_logger = "file"
EOF
rm -f /var/lib/alice-ws/.config/systemd/user/alice-ws.slice
chown alice-ws:alice-ws /var/lib/alice-ws/.config/systemd/user/workspaces.slice /var/lib/alice-ws/.config/containers/containers.conf
runuser -u alice-ws -- env XDG_RUNTIME_DIR=/run/user/$ws_uid DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$ws_uid/bus \
  systemctl --user daemon-reload
runuser -u alice-ws -- env XDG_RUNTIME_DIR=/run/user/$ws_uid DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$ws_uid/bus \
  systemctl --user enable --now workspaces.slice
for ctl in cpu memory pids; do
  grep -qw "$ctl" "/sys/fs/cgroup/user.slice/user-$ws_uid.slice/user@$ws_uid.service/cgroup.subtree_control" || exit 1
done

# ------------------------------------------------------------------------------------------- podman's view of the ids
# podman as alice-ws, from a folder it can enter, with its own systemd user session.
pm() { (cd / && runuser -u alice-ws -- env XDG_RUNTIME_DIR=/run/user/$ws_uid \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$ws_uid/bus HOME=/var/lib/alice-ws podman "$@"); }
# podman keeps one user namespace for all its containers, made with the ids there were at the time. Ids added later are not in
# it, and nothing that needs them starts. `podman system migrate` makes it anew; it stops the containers that run (they start
# again with the next command), so only when ids are really missing.
knows_ids() {
  local kind map
  for kind in uid gid; do
    map=$(pm unshare cat "/proc/self/${kind}_map") || return 1
    # every range of alice-ws has to be in it, and the one of ALICE in the browser where alice-ws looks for it
    awk -v inner="$app_ids_inner" -v host="$app_ids_host" -v slots="$app_slots" '
      FNR == NR {n++; at[n] = $1; from[n] = $2; many[n] = $3; next}
      {split($0, f, ":")}
      f[1] == "alice-ws" {
        ok = 0
        for (i = 1; i <= n; i++) if (from[i] <= f[2] && f[2] + f[3] <= from[i] + many[i]) ok = 1
        if (!ok) bad = 1
      }
      END {
        if (slots > 0) {
          ok = 0
          for (i = 1; i <= n; i++) if (at[i] == inner && from[i] == host && many[i] >= slots * 2048) ok = 1
          if (!ok) bad = 1
        }
        exit bad
      }' <(echo "$map") "${SUBIDS:-/etc}/sub$kind" || return 1
  done
}
if ! knows_ids; then
  log "podman doesn't know the new user ids yet: podman system migrate (running workspaces stop)"
  pm system migrate >/dev/null || true
  knows_ids || { echo "podman's user namespace lacks the ids of alice-ws in /etc/subuid and /etc/subgid, even after 'podman system migrate'" >&2; exit 1; }
fi

# ------------------------------------------------------------------------------------------------- the disk pool
img=/var/lib/alice-ws.img
unit=$(systemd-escape -p --suffix=mount "$root")
if [[ ! -e $img ]]; then
  log "creating the ${C[workspace_pool_disk]} XFS pool $img"
  install -m 0600 /dev/null "$img.new"
  truncate -s "$pool_bytes" "$img.new"  # sparse: the pool takes host disk only as workspaces fill it
  mkfs.xfs -q -K "$img.new"
  mv "$img.new" "$img"
fi
mkdir -p "$root"
cat >/etc/systemd/system/$unit <<EOF
[Unit]
Description=ALICE workspace pool (XFS with project quotas)
Before=alice-ws-gc.service

[Mount]
What=$img
Where=$root
Type=xfs
Options=loop,prjquota,nodev,nosuid

[Install]
WantedBy=local-fs.target
EOF
systemctl daemon-reload
systemctl enable --now "$unit" >/dev/null
findmnt -n -o OPTIONS "$root" | grep -Eq 'prjquota|pquota' || { echo "$root is not mounted with prjquota" >&2; exit 1; }
[[ $(losetup -n -O BACK-FILE "$(findmnt -n -o SOURCE --mountpoint "$root")") == "$img" ]] || {
  echo "$root is not mounted from $img" >&2; exit 1; }
# Without this the kernel keeps what an account writes a second time, for the image's file, and counts it as the account's
# memory: one large download and its container is out of memory. It holds until the unmount, so a unit does it at each boot.
cat >/etc/systemd/system/alice-ws-pool.service <<EOF
[Unit]
Description=ALICE workspace pool: writes go straight to the disk
RequiresMountsFor=$root

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c 'exec losetup --direct-io=on "\$\$(findmnt -n -o SOURCE --mountpoint $root)"'

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --quiet alice-ws-pool.service
systemctl restart alice-ws-pool.service || log "this disk takes no direct writes: a large download can stop an account's container"
cur=$(stat -c %s "$img")
if ((pool_bytes > cur)); then
  log "growing the pool from $((cur / 1024 ** 3)) GB to $((pool_bytes / 1024 ** 3)) GB"
  truncate -s "$pool_bytes" "$img"
  losetup -c "$(findmnt -n -o SOURCE --mountpoint "$root")"
  xfs_growfs "$root" >/dev/null
elif ((pool_bytes < cur)); then
  log "workspace_pool_disk is smaller than the pool ($((cur / 1024 ** 3)) GB): kept as it is (XFS can't shrink)"
fi
chown root:root "$root"
chmod 0711 "$root"
install -d -o root -g root -m 0700 "$root/.state"

# --------------------------------------------------------------------------------------------- helper + sudoers
install -d -m 0755 /etc/alice-ws
cat >/etc/alice-ws/alice-ws.conf.new <<EOF
# Written by workspace-setup.sh from the [server] config; read by $helper.
root=$root
image=$image
memory=${C[workspace_memory]}
cpus=${C[workspace_cpus]}
pids=${C[workspace_pids]}
disk=${C[workspace_disk]}
idle=${C[workspace_idle]}
keep=${C[workspace_keep]}
pool_memory=${C[workspace_pool_memory]}
pool_disk=${C[workspace_pool_disk],,}
public_ips=${C[workspace_public_ips]}
max_running=${C[workspace_max_running]}
dns=${C[workspace_dns]}
ws_user=alice-ws
server_user=alice
app_slots=$app_slots
app_ids_host=$app_ids_host
app_ids_inner=$app_ids_inner
app_memory=${C[workspace_app_memory],,}
app_disk=${C[workspace_app_disk],,}
app_max_running=${C[workspace_app_max_running]}
cpu_day=${C[workspace_cpu_day]}
cpu_slow=${C[workspace_cpu_slow]}
runtime=${C[workspace_runtime]}
EOF
python3 -I "$here/app-seccomp.py" /usr/share/containers/seccomp.json >/etc/alice-ws/app-seccomp.json.new
chmod 0644 /etc/alice-ws/app-seccomp.json.new
mv /etc/alice-ws/app-seccomp.json.new /etc/alice-ws/app-seccomp.json
chmod 0644 /etc/alice-ws/alice-ws.conf.new
mv /etc/alice-ws/alice-ws.conf.new /etc/alice-ws/alice-ws.conf
install -o root -g root -m 0755 "$here/alice-ws" "$helper"
sudoers=$(mktemp)
sed "s#/usr/local/sbin/alice-ws#$helper#g" "$here/alice-ws.sudoers" >"$sudoers"
visudo -cf "$sudoers" >/dev/null
install -o root -g root -m 0440 "$sudoers" /etc/sudoers.d/alice-ws
rm -f "$sudoers"
visudo -c >/dev/null 2>&1 || { visudo -c; exit 1; }

# ---------------------------------------------------------------------------------------------- units: egress, gc
for u in alice-ws-egress.service alice-ws-gc.service alice-ws-gc.timer; do
  sed "s#/usr/local/sbin/alice-ws#$helper#g" "$here/$u" >/etc/systemd/system/$u
done
# How the account server asks for people's ALICEs, only on a server that has them (alice-app.socket).
app_units=(alice-app.socket alice-app@.service)
for u in "${app_units[@]}"; do
  if ((app_slots > 0)); then install -m 0644 "$here/$u" "/etc/systemd/system/$u"
  elif [[ -e /etc/systemd/system/$u ]]; then
    [[ $u != *.socket ]] || systemctl disable --now "$u" >/dev/null 2>&1 || true
    rm -f "/etc/systemd/system/$u"
  fi
done
systemctl daemon-reload
systemctl enable alice-ws-egress.service alice-ws-gc.timer >/dev/null
# Build with normal registry DNS before the first filter install. On updates the
# existing filter remains installed; the builder must have public DNS.

# ------------------------------------------------------------------------------------------------------- image
# Built by root podman on the host network (alice-ws can't reach the host's resolver through the egress filter),
# then loaded into alice-ws's storage. Root keeps the layers, so an update that only changes ALICE's code rebuilds
# just the last layer.
build=$(mktemp -d /var/tmp/alice-ws-build.XXXXXXXX)
trap 'rm -rf -- "$build"' EXIT
install -m 0644 "$here"/workspace/{Containerfile,documents-requirements.txt} "$here"/{uv,build}-requirements.txt "$build/"
mkdir "$build/worker"
src=$(cd "$here/../.." && pwd)
# Only the package source, never the live install's venv, .env or account data.
if git -C "$src" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  git -C "$src" archive HEAD -- alice pyproject.toml uv.lock README.md | tar -x -C "$build/worker"
else
  tar -C "$src" --exclude=__pycache__ --exclude='*.pyc' -cf - alice pyproject.toml uv.lock README.md | tar -x -C "$build/worker"
fi
chmod -R a+rX "$build"
sum=$(cd "$build" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)
have=$(pm image inspect -f '{{index .Labels "alice-ws.containerfile"}}' "$image" 2>/dev/null || true)
if ((rebuild)) || [[ $have != "$sum" ]]; then
  log "building $image"
  podman build -q --network=host --http-proxy=false --pull=newer --label "alice-ws.containerfile=$sum" \
    -t "$image" -f "$build/Containerfile" "$build" >/dev/null
  podman save "$image" | pm load -q >/dev/null
  podman image prune -f >/dev/null || true
  # Running workspaces still have the old worker: stop them (they start again, new, with the next command).
  for c in $(pm ps -q --filter label=alice-ws.account); do pm rm -f "$c" >/dev/null || true; done
  pm image prune -f >/dev/null || true
  log "built $image (${sum:0:12})"
fi
# ALICE in the browser runs on the same image, unpacked once and shared read-only by every account (alice-ws,
# app_rootfs). An image from the store would be copied for each account, because each has user ids of its own.
if ((app_slots > 0)); then
  images=/var/lib/alice-app-image
  install -d -m 0755 "$images"
  if [[ ! -d $images/$sum ]]; then
    log "unpacking the app image ${sum:0:12}"
    rm -rf -- "$images"/*.new
    mkdir "$images/$sum.new"
    cp -a -- "$(podman image mount "$image")/." "$images/$sum.new/"
    podman image unmount "$image" >/dev/null
    # What podman and runc put a mount on or a link in; the folder is read-only for them.
    r=$images/$sum.new
    mkdir -p "$r/run/secrets" "$r/dev" "$r/proc" "$r/sys"
    rm -f -- "$r/etc/mtab" "$r/etc/resolv.conf" "$r/etc/hosts" "$r/etc/hostname"
    ln -s /proc/mounts "$r/etc/mtab"
    touch "$r/etc/resolv.conf" "$r/etc/hosts" "$r/etc/hostname" "$r/run/podman-init" "$r/run/.containerenv"
    # What the build left in the folders for temporary files belongs to nobody there, and a start would trip over it.
    find "$r/tmp" "$r/var/tmp" -xdev -mindepth 1 -delete
    find "$r" -xdev -perm /6000 -type f -exec chmod a-s {} +
    chmod -R a+rX,go-w "$r"
    chmod 0755 "$r"
    mv "$r" "$images/$sum"
  fi
  ln -sfn "$sum" "$images/next" && mv -T "$images/next" "$images/current"
  # A running ALICE keeps the version it began with until it is started again; versions nobody runs go away.
  used=$(for c in $(pm ps -q --filter label=alice-app.account); do pm container inspect -f '{{.Rootfs}}' "$c"; done)
  for old in "$images"/*/; do
    old=${old%/}
    [[ -L $old || $old == "$images/$sum" ]] || grep -qxF "$old" <<<"$used" || rm -rf -- "$old"
  done
fi
# The first container with the workspaces' user ids has podman make a copy of the whole image for them, which takes a minute or
# more. It is made here, so that nobody's first command waits for it; when it is there already this takes a second.
since=$SECONDS
if pm run --rm --pull=never --network=none --log-driver=none --read-only --userns=keep-id:uid=1000,gid=1000 --user 1000:1000 \
    "$image" true </dev/null >/dev/null; then
  log "the workspaces' copy of the image is there ($((SECONDS - since)) s)"
else
  log "WARNING: the workspaces' copy of the image could not be made now; the first command makes it"
fi
systemctl restart alice-ws-egress.service
systemctl start alice-ws-gc.timer
if ((app_slots > 0)); then systemctl enable --quiet alice-app.socket; systemctl restart alice-app.socket; fi
nft list table inet alice_ws >/dev/null
log "done: pool $(df -h --output=size "$root" | tail -1 | tr -d ' ') at $root, image $image, helper $helper"
