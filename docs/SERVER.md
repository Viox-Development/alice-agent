# Run an ALICE server

An ALICE server keeps accounts and cloud chats, so the phone works while every computer is off. This page is for running
one on a small Linux machine. If you only want to use an account, see [Phone](guide/phone.md#away-from-home).

- [Set it up](#set-it-up) · [Update](#update) · [Where things are](#where-things-are)
- [Accounts](#accounts) · [Limits](#limits) · [What the server can read](#what-the-server-can-read)
- [Cloud chats for the phone](#cloud-chats-for-the-phone) · [Cloud workspaces](#cloud-workspaces) ·
  [Subscription models](#subscription-models)
- [Sync](#sync) · [Passkeys](#passkeys) · [Backups](#backups)

In the examples `my-server` is the ssh name of your machine and `alice.example.com` its address on the internet.

## Set it up

You need Ubuntu 24.04 on a machine you reach over ssh with passwordless sudo. An Oracle Cloud Always Free A1 (arm64) is
enough. Point a domain name at it; without a domain, `<ip with dashes>.sslip.io` works too.

From a Windows PC with the ALICE repository:

```powershell
scripts/deploy_oracle.ps1 -Server my-server -PublicHost alice.example.com
```

On the server itself:

```bash
sudo bash scripts/deploy_oracle.sh --host alice.example.com
```

The script installs everything, gets a certificate, starts the services and makes a first backup. Its output is in
`/var/log/alice-deploy-*.log`. `--email` (`-Email`) sets the contact for Let's Encrypt.

Then check it: `curl https://alice.example.com/v1/server`

### Changing the address

Run the deploy once more with the new name. Every device then needs the new address, and passkeys made for the old one
stop working.

## Update

Run the same script again without options. It takes `main`; `-Ref` (`--ref`) takes a branch or tag. It is safe to run at
any time.

The system's own security updates install themselves every day. If one needs a restart, the server restarts at 04:50. A
command a cloud chat is running at that moment is cut off; everything else comes back by itself. To change the time, edit
the script, because it writes `/etc/apt/apt.conf.d/52alice-unattended-upgrades` again each time.

## Where things are

| What | Where |
|---|---|
| Code | `/opt/alice`, owned by root |
| Data (`ALICE_HOME`) | `/var/lib/alice`: `server/accounts.sqlite3` and a folder per account in `accounts/<id>/` |
| Settings | `/var/lib/alice/config.toml`, section `[server]` |
| Keys | `/etc/alice/device.key`, `/etc/alice/backup.key` |
| Services | `alice-api` (accounts, on 127.0.0.1:8445) and `alice-server` (one core per account) |
| HTTPS | Caddy with Let's Encrypt; only ports 22, 80 and 443 are open |
| Egress filter | `alice-egress.service`: the `alice` user can't reach private networks or the cloud's metadata service |
| Logs | `journalctl -u alice-api -u alice-server -u caddy` |

An account in which nothing runs by itself (no sign-in, key, rule, task or feed) has no core most of the time. The core
starts when the phone asks and ends `core_idle_minutes` after the last request. `0` keeps every core running.

## Accounts

Anyone who knows the address can make an account. `[server] max_accounts` limits how many there may be; `0` is no limit.
One address can make five an hour.

To list accounts, or delete one for good:

```bash
sudo -u alice env ALICE_HOME=/var/lib/alice /opt/alice/venv/bin/alice server list
sudo -u alice env ALICE_HOME=/var/lib/alice /opt/alice/venv/bin/alice server remove <id>
```

Deleting takes everything: devices, vaults, chats, memory, the workspace. It asks for the ID again; `--yes` skips that. If
a part couldn't be removed, it prints the command that finishes the job. `accounts-removed/<id>` stays, so that nothing
brings the account back.

## Limits

All accounts share one disk, so each has a limit. They are in `[server]` and are read when `alice-api` starts.

| Setting | Default | |
|---|---|---|
| `vault_max_bytes` | 1 GiB | size of an account's vaults together |
| `vault_max_items` | `50000` | items in them |
| `vault_writes_per_minute` | `1200` | writes and deletes |
| `vault_write_bytes_per_hour` | 1 GiB | bytes written |
| `core_idle_minutes` | `30` | when a sleeping account's core ends |

A write over the size gets the answer 507 and stores nothing. Over the rate, it gets 429 and works again later.

## What the server can read

There are two vaults, encrypted on the devices:

| Vault | What is in it | Can the server open it? |
|---|---|---|
| **devices** | the list of chats, and sign-ins kept "on devices only" | no |
| **cloud** | memory, and the sign-ins and keys meant for the cloud | yes, cloud chats need them |

Of every item, the server sees the **name, size and time**. A sign-in is named after its file, which usually has the
email address in it, also in the devices vault. Cloud chats run on the server, so it can read their messages, files and
commands.

## Cloud chats for the phone

Phone and desktop app send every request signed with the device's own key to `/v1/app/api/v1/<op>`. `alice-api` checks
the device and passes a small, fixed list of operations to that account's core, over a private socket. No request can
name another account.

A cloud chat has the tools that need no computer: files, search, git, GitHub, tests, the web and commands. It has no
plugins and no MCP servers. Without a model set up, it answers at once that there is none.

Attached files come in pieces: at most 100 MB each and 500 MB for an account. They wait three days for their message and
then go into the chat's workspace. The server itself never opens them.

To try it with a throwaway account:

```bash
python scripts/cloud_client.py --server https://alice.example.com --home ~/.alice-test/dev1 signup smoke-ab12cd
python scripts/cloud_client.py --server https://alice.example.com --home ~/.alice-test/dev1 chat "hello"
```

The answer `503 core_down` means that the account's core isn't running: look at `journalctl -u alice-server` and at
`accounts/<id>/core.log`.

## Cloud workspaces

Files and commands of cloud chats live in a container of their own, one for each account. It sees only
`/srv/alice-ws/<account>`, and each chat works in its own folder there. The deploy sets it up with
`scripts/server/workspace-setup.sh`; `--rebuild` makes the image again.

The container starts with the first command and stops when nothing has run for a while. A chat's folder stays until the
chat is deleted or hasn't been used for `workspace_keep`. Work that should last longer is pushed with git, and ALICE knows
this rule.

| Setting | Default | |
|---|---|---|
| `workspace_memory`, `workspace_cpus`, `workspace_disk`, `workspace_pids` | `3g`, `1`, `3g`, `512` | for one account |
| `workspace_pool_memory`, `workspace_max_running`, `workspace_pool_disk` | `9g`, `4`, `100g` | for all together |
| `workspace_idle` | `1800` | seconds until a quiet container stops |
| `workspace_keep` | `259200` | seconds a folder is kept after its last use, one hour to 30 days |
| `workspace_root`, `workspace_image`, `workspace_dns` | | where, which image, which name servers |

They are in `[server]` too. After a change, run the deploy again.

How it is locked down: the ALICE user never starts a container. The root helper `/usr/local/sbin/alice-ws` does, for a
fixed set of operations. The container runs without root as `alice-ws`, on a read-only file system, and accounts can't
raise their own limits.

## Subscription models

If an account's cloud vault has a subscription sign-in, its core runs a CLIProxyAPI of its own, so cloud chats answer
with that subscription. It listens on 127.0.0.1 only and ends when the last sign-in is gone.

| | |
|---|---|
| Program | `<ALICE_SERVER_ROOT>/bin/cliproxy-<version>/`, downloaded once and checked |
| Its files | `accounts/<id>/cliproxy/`: `config.yaml`, `keys.txt`, `auths/`, `cliproxy.log` |
| Settings | `[cliproxy]` `version`, `auto_install`, `auto_start` |

## Sync

About every 30 seconds `alice-api` looks at each account and merges its memory in both directions: from the cloud vault
into `accounts/<id>/kasa` and back. Sign-ins go to `accounts/<id>/cliproxy/auths/` and marked keys to `accounts/<id>/.env`.
What it replaces is kept for 30 days in `accounts/<id>/sync/memory-trash/`.

**Notes that tell an agent what to do** (`Kurallar*.md`, `Core.md`, `Soul.md`, `.agents/skills-local/`) go only from one
of the user's PCs to another. Each PC signs them, and a PC takes them from no one else. So a broken-into server can't plant
instructions. `AGENTS.md`, `CLAUDE.md` and `GEMINI.md` never sync.

A PC that signs in sends only its chat list, which the server can't read. Memory and sign-ins follow after the user
presses **Upload** and has seen what goes. Plugins, hooks, MCP servers and unmarked keys never go.

Problems show in the log as `sync for account ... failed`.

## Passkeys

With `[server] public_host` set, people can sign in with a passkey. The browser page is `https://<public_host>/passkeys`.
A passkey signs in; it never approves a new device, which an approved device has to do.

| Setting | |
|---|---|
| `public_host` | the name passkeys belong to. If it changes, the old ones are useless. |
| `android_cert_sha256` | for passkeys in the Android app: the fingerprint from `python -m alice.app.apk_cert ALICE.apk` |

The calls are `/v1/passkeys` (list), `/register/begin` and `/finish`, `/remove`, `/login/begin` and `/finish`. A question
is valid once and for five minutes, and failures count like a wrong password.

## Backups

Every night at 04:30 `alice-backup.timer` writes an encrypted copy of the data to
`/var/backups/alice/alice-YYYY-MM-DD.tar.zst.enc` and keeps seven days. Each new copy is unpacked and checked before an
old one is deleted.

```bash
sudo systemctl start alice-backup      # make one now
sudo alice-backup verify               # check the newest
```

**Keep a copy of `/etc/alice/backup.key` somewhere else.** Without it no backup can be opened.

Workspaces aren't in the backups.

### A copy on another machine

The backups are on the same disk as the data. To send them elsewhere, install [rclone](https://rclone.org), describe the
target with `sudo rclone --config /etc/alice/rclone.conf config`, and name it in `/etc/alice/backup.conf`:

```ini
rclone_remote=storage:alice-backups
keep_days=14
```

Or fetch them from another computer:
`scp my-server:/var/backups/alice/alice-*.tar.zst.enc .`

### Restore

Don't unpack over the running data. Stop the services, put the old data aside, unpack, and give everything back to the
`alice` user:

```bash
F=/var/backups/alice/alice-2026-12-17.tar.zst.enc          # the backup to restore
sudo alice-backup verify "$F"
sudo systemctl stop alice-backup.timer alice-server alice-api
sudo install -d -m 0700 /root/alice-restore
sudo sh -c "openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass file:/etc/alice/backup.key -in '$F' |
            zstd -d | tar -C /root/alice-restore -xf -"
sudo mv /var/lib/alice "/var/lib/alice.before-restore-$(date +%F-%H%M)"
sudo find /root/alice-restore \( -name '*-wal' -o -name '*-shm' -o -name '*-journal' \) -delete
sudo install -m 0400 -o alice -g alice /root/alice-restore/device.key /etc/alice/device.key
sudo rm /root/alice-restore/device.key
sudo mv /root/alice-restore /var/lib/alice
sudo chown -R alice:alice /var/lib/alice && sudo chmod 0700 /var/lib/alice
sudo systemctl start alice-api alice-server alice-backup.timer
```

When the server works again, delete `/var/lib/alice.before-restore-*`.
