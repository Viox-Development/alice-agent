# ALICE server: deploy, update, back up

The ALICE server (#1050) keeps the account (sign-in, devices, vaults, the gateway to PCs) and the cloud chats, so the
phone works with every PC off. This is how it runs on a small Linux VPS; the reference host is an Oracle Cloud Always
Free A1 (Ubuntu 24.04, arm64).

## Deploy and update

From a PC that reaches the server as an ssh alias with passwordless sudo:

```powershell
scripts/deploy_oracle.ps1 -Server alice-oracle -PublicHost 204-216-213-242.sslip.io   # first time
scripts/deploy_oracle.ps1                                                             # every update (main)
scripts/deploy_oracle.ps1 -Ref some-branch                                            # a branch or tag
scripts/deploy_oracle.ps1 -Email you@example.com                                      # Let's Encrypt contact (optional)
scripts/deploy_oracle.ps1 -MaxAccounts 50                                             # how many accounts it takes
```

It copies `scripts/deploy_oracle.sh` over and runs it as a background systemd unit with its output in
`/var/log/alice-deploy-*.log`, then follows the log. On the server itself: `sudo bash scripts/deploy_oracle.sh [--ref
main] [--host NAME] [--email ADDRESS] [--max-accounts N]`. Running it again is safe. It brings `/opt/alice` to the ref
and the venv to exactly the packages of `uv.lock` (`uv sync --locked`; versions and hashes, and uv itself is installed by
hash), runs `scripts/server/workspace-setup.sh` (the cloud workspaces, below), makes a backup and checks that it opens
(without one it stops there, with the old version still running), then restarts. When a new version changes the
account database's tables, `alice-api` first keeps a copy beside it (`server/accounts.sqlite3.v<old>.bak`, for 14 days).

| What | Where |
|---|---|
| Code and venv | `/opt/alice`, `/opt/alice/venv` (root-owned); uv in `/opt/alice-uv` |
| Data (`ALICE_HOME`) | `/var/lib/alice` (user `alice`, 0700): `server/accounts.sqlite3`, `accounts/<id>/` |
| Server keys | `/etc/alice/device.key` (`ALICE_KEY_FILE`, outside the data folder), `/etc/alice/backup.identity` |
| Owner's secrets | `/etc/alice/mail.password`, `/etc/alice/google.secret` (root:alice, 0640), when set up |
| Settings | `/var/lib/alice/config.toml` (`[server]`): root writes it, the server only reads it |
| Services | `alice-api` (account server on 127.0.0.1:8445), `alice-server` (one core per account), both in `alice.slice` |
| HTTPS | Caddy from its own package repository, Let's Encrypt for `public_host`; no admin port, bodies up to 5 MB, no query strings or headers in its log; only 22, 80 and 443 are open (ufw and the cloud's security list) |
| Egress filter | `alice-egress.service` (nftables): the `alice` user can't reach the cloud metadata service or private networks; loopback stays open. Outgoing port 25 is closed for everyone but root |
| OS updates | `unattended-upgrades` (`/etc/apt/apt.conf.d/52alice-unattended-upgrades`): security updates daily (Caddy's too), a reboot at 04:50 when one needs it (a new kernel), after the 04:30 backup; `rpcbind` is disabled |
| Health check | `curl -s 127.0.0.1:8445/v1/server` on the server, `https://<public_host>/v1/server` from outside |
| Logs | `journalctl -u alice-api -u alice-server -u caddy`, kept for a month |

### Security updates and reboots

The deploy makes `unattended-upgrades` reboot the server at 04:50 when an installed update needs it (a kernel fix
does nothing until then, and the server runs other people's code in containers). Every ALICE unit, the workspace pool's
mount, the egress filters and the timers are enabled, so they come back by themselves; a cloud chat's command running
at that moment is cut off. `cat /var/run/reboot-required` shows a pending one; to choose another time, change
`Automatic-Reboot-Time` in `/etc/apt/apt.conf.d/52alice-unattended-upgrades` (the deploy writes it again, so change the
script too). `rpcbind` (NFS's port mapper, listening on port 111) is disabled: nothing here uses NFS.

### What each service may see

`alice-api` holds the server's keys and secrets. `alice-server` and the account cores it starts never need them, so
`/etc/alice`, the account database (`server/`), the sealed device keys (`device/`) and the backups don't exist in their
view of the file system, and `config.toml` is read-only there. Both run as the user `alice`; `alice-api` holds one
capability the cores lack (`CAP_NET_BIND_SERVICE`, otherwise unused), which makes the kernel refuse them its memory and
its file system view under `/proc`. The deploy checks that the key is out of the cores' sight and fails if it isn't.

What this doesn't do: the cores of different accounts are one Unix user, so a core that was taken over could read
another account's folder. A core runs only ALICE's own code; what a chat runs is in the account's container, as another
user. A user of its own for each account is the next step ([ACCOUNT-SECURITY.md](ACCOUNT-SECURITY.md), Not there yet).

Memory: `alice.slice` gets what the workspaces and 1 GB for the system leave of the machine, and the cores 768 MB less
than that, so they can't push the account API out. The deploy works the numbers out from the machine and prints them.
A core that runs out of memory ends alone and is started again.

### Secrets, and changing them

A secret is never in `config.toml` or in a unit: the settings name a file in `/etc/alice`. Write one without it
passing through the shell's history (paste it, Enter, Ctrl+D):

```bash
sudo install -m 0640 -o root -g alice /dev/stdin /etc/alice/mail.password
sudo systemctl restart alice-api
```

| Secret | What it opens | Changing it |
|---|---|---|
| `mail.password` (SMTP password or API key) | sending the codes | make a new one at the mail service, write it, restart `alice-api`, delete the old one there |
| `google.secret` | Google sign-in | add a second secret to the client in Google's console, write it, restart, delete the old one there |
| Caddy's certificate key | HTTPS | Caddy changes it with every renewal |
| `backup.identity` | the backups | `sudo mv` it aside, run the deploy (it makes a new one), save a new kit; the old key is needed only while backups made with it are kept |
| `device.key` | the server's device keys and the account secret in `device/` | needs the data sealed again: only after a break-in, see below |
| account secret (in `device/`, sealed) | the pepper of the password hashes, the authenticator secrets, the e-mail identities | can't be changed without every password being set again; not planned to change on a schedule |

After a break-in on the server, treat `device.key`, the account secret and every cloud vault as known to someone else:
set up a new server, let people sign in afresh, and have everyone replace the provider sign-ins and API keys they let
the cloud use. The devices vaults stay closed: the server never had their keys.

### The host name

`204-216-213-242.sslip.io` resolves to the server's IP, which is enough for a Let's Encrypt certificate and for
passkeys (their RP ID is this name). Google sign-in and mail that arrives need a domain of one's own. To move to one,
point it at the server and run the deploy once with `-PublicHost the.domain`; passkeys made for the old name stop
working, since a passkey belongs to its name, so everybody needs another way to sign in first. Give the machine a
reserved (fixed) public IP before other people use it.

## Accounts

The account page is `https://<public_host>/account`: an app opens it, the person signs in or makes an account there, and
the app goes on by itself. How that works and why is in [ACCOUNT-SECURITY.md](ACCOUNT-SECURITY.md).

| `[server]` setting | Default | Meaning |
|---|---|---|
| `max_accounts` | `50` | accounts this server takes; when it is full the page says so, and everyone who has one goes on. `0`: no limit |
| `signup` | `true` | `false`: no new accounts |
| `new_account_tools` | `false` | may a new account's cloud chats run commands and edit files |
| `account_max_bytes` | `2000000000` | what an account may keep in its folder |
| `max_cores` | `60` | account cores at once; the ones used last keep theirs |
| `notice` | none | a text file shown at `/privacy` and linked from the sign-in page |

They are read when `alice-api` and `alice-server` start: `sudo systemctl restart alice-api alice-server`. A
`config.toml` that doesn't read closes sign-up until it does. Five new accounts an hour from one address at most.

`sudo -u alice env ALICE_HOME=/var/lib/alice /opt/alice/venv/bin/alice server list` shows the accounts, their size and
whether they may run commands; `... server tools <account> on` lets one, `off` takes it back.

### Codes by e-mail

```toml
[server.mail]
host = "smtp.resend.com"          # any SMTP service with TLS on 465 or STARTTLS on 587
port = 465
user = "resend"
from = "signin@example.com"
password_file = "/etc/alice/mail.password"
per_day = 90                      # all addresses together
```

### Google sign-in

An OAuth client of the type "Web application" with the redirect address `https://<public_host>/account/google`, asking
for `openid` and `email` only:

```toml
[server.google]
client_id = "....apps.googleusercontent.com"
client_secret_file = "/etc/alice/google.secret"
```

A button shows only while its part is set up; `journalctl -u alice-api` says at the start what is missing.

### Removing an account

Anyone can delete their own account from the app: the rows go at once, and `alice-server` ends the core and deletes the
folder and the workspace within seconds. The nightly backups still hold it until they are deleted (7 days here,
`keep_days` elsewhere). `alice server remove <account>` deletes an account for good (it asks for the id again; `--yes` skips that). Run it as
the server's user: `sudo -u alice env ALICE_HOME=/var/lib/alice /opt/alice/venv/bin/alice server remove <id>`. In this
order, since a running core and the sync write into the folder again within seconds: it writes
`accounts-removed/<id>` (kept, so `alice-server` and the sync leave the account alone from then on), deletes the
account's rows from `server/accounts.sqlite3` (devices, tokens, vaults, device log, sign-ins, passkeys), ends the core
and its CLIProxyAPI and waits for them, deletes `accounts/<id>/`, and removes the cloud workspace (`alice-ws remove`).
Whatever it couldn't do is printed with the command to finish it by hand.

### Sleeping cores

An account with nothing that runs by itself has no core most of the time. "Something that runs by itself" is a
subscription login in `cliproxy/auths/`, a key in `.env`, rules, scheduled or standing tasks, feeds or watched PRs; an
account with any of these keeps its core all the time, as before, and a file that doesn't read counts as one. For the
others, `alice-api` touches `accounts/<id>/wake` on every cloud app request and waits up to 30 s for the core,
`alice-server` starts it at its next look (every 10 s) and ends it `[server] core_idle_minutes` (30 by default) after
the last request. Nothing is lost while it sleeps, since there is nothing in it to run. `core_idle_minutes = 0` keeps
every core running.

## Sync of the accounts' memory and logins

`alice-api` also runs the server's side of the account sync (`alice/sync/server.py`): it is the only process with
the server's device keys, so it alone opens each account's cloud vault. About every 30 s it visits each account that
has a folder in `accounts/` and whose cloud-vault key the server holds, and merges the memory (beyin vault) the
user's PCs put in the vault into `accounts/<id>/kasa` (files 0600, folders 0700), and the other way round. The
notes a PC's agent follows as instructions (`Kurallar*.md`, `Core.md`, `Soul.md`, `.agents/skills-local/`) go one
way only: a PC takes changes to them from another of the user's PCs, never from the server's copy or a phone. Each
PC signs its memory manifest with its device key (bound to the manifest's name and the account), and a PC takes
instruction notes only from a manifest signed by a device the signed device log calls a PC, and not older than the last
one it took from that PC; the server's own record of who wrote an item doesn't count, so even a compromised server
can't plant them. A change a cloud chat makes to them stays on the server and shows in the PC's log as
`instruction notes ... were not applied`; so do rules from a PC still on a version that doesn't sign, until it updates. `AGENTS.md`,
`CLAUDE.md` and `GEMINI.md` never sync, at any depth (#1279). The
provider logins in the cloud vault go to `accounts/<id>/cliproxy/auths/` (0600; a token the server side refreshes is
written back) and the API keys the user marked for the cloud to `accounts/<id>/.env`. Its state
is in `accounts/<id>/sync/`; files it deletes or replaces go to `accounts/<id>/sync/memory-trash/<day>/` for 30
days. Problems show in `journalctl -u alice-api` as `sync for account ... failed`, at most once an hour per account.

### Bringing an existing PC in

Signing an existing PC in to an account sends nothing of its own at first except its chat list, which only the
account's devices can read (#1050 step 13, `alice/sync/migration.py`). Settings → Connections → Cloud and phone
then shows what Upload would send (the memory notes by name and size, the provider sign-ins and where each goes, the
API keys marked for the cloud) and what stays on the PC only (its chats, which stay PC chats; plugins, hooks and MCP
servers; unmarked keys; notes too large to sync). The memory and the sign-ins sync only after Upload; Stop takes that
back (what is already in the account stays there). Signing out unpairs the PC, which keeps all its data and works as
a local install again. A PC whose memory already synced before this step goes on syncing without asking. The first run
offers the account as an option; ALICE stays a local install unless it is picked.

### What the server can read

The items in a vault are encrypted on the devices, so the server can't read what a vault holds unless it holds that
vault's key: the devices vault (the chat list and the logins kept "devices only") is closed to it, and the cloud vault
(the memory and the logins and keys meant for the cloud) is open to it, because the cloud chats need them. What every
vault shows the server in plain form is each item's **name, size and time**. A login item is named after its login file,
which usually holds the account's e-mail (`prov.claude-user@gmail.com.json`), also for logins kept "devices only". Cloud
chats run on the server, so their messages, files and `tools.log` (the commands they ran) are readable there too.

### Vault limits

The account database, every account's folder and the backups share one disk, so each account's vaults are limited.
A write past the quota is refused with 507 and nothing is stored (rewriting or deleting an item still works); a
write past the rate is refused with 429 and works again once the budget has filled up. The server's own sync writes
count toward the quota too, not toward the rate.

| `[server]` setting | Default | Meaning |
|---|---|---|
| `vault_max_bytes` | `1073741824` (1 GiB) | sealed bytes of both vaults of one account together |
| `vault_max_items` | `50000` | items of both vaults of one account together |
| `vault_writes_per_minute` | `1200` | puts and deletes of one account through the API |
| `vault_write_bytes_per_hour` | `1073741824` (1 GiB) | sealed bytes one account puts through the API |

They are read from the `[server]` table of `/var/lib/alice/config.toml` when `alice-api` starts; a value that isn't a
positive whole number keeps the default. Once an hour `alice-api` also deletes the parts of multi-part items whose
head never came (a write that broke off), once they are a day old.

## Subscription models in the cloud (CLIProxyAPI per account)

Each account's core (`alice/cloud_proxy.py`) runs a CLIProxyAPI of its own on the account's synced logins, so cloud chats
answer with the user's subscription models while every PC is off.

| What | Where |
|---|---|
| Program | the release for the server's platform (linux aarch64 on the Oracle box), SHA-256 checked, downloaded once into `<ALICE_SERVER_ROOT>/bin/cliproxy-<version>/` (the core's first start does it; `[cliproxy] version` pins another one, `auto_install = false` forbids the download, `auto_start = false` turns the proxy off) |
| Config | `accounts/<id>/cliproxy/config.yaml` (0600), written on every start: `host: "127.0.0.1"`, a plain `port: N` line (the cloud chat reads the port from it to allow the provider), `auth-dir` = `accounts/<id>/cliproxy/auths`, the client key from `keys.txt` |
| Port | a free port on 127.0.0.1, chosen once and kept while it is free |
| Log | `accounts/<id>/cliproxy/cliproxy.log` (0600), rotated at 2 MB to `cliproxy.log.1` |
| Provider | the account's `cliproxy` providers point at `http://127.0.0.1:<port>/v1` with that key, as on a PC; an empty model list until a login is synced |

The process is a child of the core: started once the account has a login in `auths/` (an account with none runs no
proxy) and ended when the last login is gone; started again after a wait that doubles from 2 s to
5 min when it dies, ended with the core (a left-over one from a killed core is ended at the next start). CLIProxyAPI
watches `auths/` and loads new, changed and removed logins by itself; it is only restarted if the folder itself is
replaced. Check one account: `sudo ss -ltnp | grep cli-proxy`, then
`curl -s -H "Authorization: Bearer $(sed -n s/^api_key=//p accounts/<id>/cliproxy/keys.txt)" 127.0.0.1:<port>/v1/models`.

## Passkeys

With `[server] public_host` set, the account API also signs people in with a passkey (WebAuthn, checked with
py_webauthn). Without it, `/v1/passkeys/*` answers 404 saying why.

| Setting | Meaning |
|---|---|
| `[server] public_host` | The passkey's relying party id and the one allowed web origin, `https://<public_host>`. Read from `<ALICE_SERVER_ROOT or ALICE_HOME>/config.toml`; `ALICE_PUBLIC_HOST` (set by the deploy) is the fallback. |
| `[server] android_cert_sha256` | Optional. SHA-256 of the APK signing certificate (hex, `:` allowed; `python -m alice.app.apk_cert ALICE.apk` prints it). Adds the origin `android:apk-key-hash:<base64url>` and serves `/.well-known/assetlinks.json` for `com.hayatexe.alice`. |

| Endpoint | Who |
|---|---|
| `GET /v1/passkeys` | approved device (signed request): the account's passkeys |
| `POST /v1/passkeys/register/begin`, `/register/finish` | approved device: adds a passkey (resident key, user verification required) |
| `POST /v1/passkeys/remove` `{id}` | approved device |
| `POST /v1/passkeys/login/begin`, `/login/finish` | any device that signs the request with its own keys; answers like `/v1/signin` (tokens, device `pending` until approved) |
| `GET /passkeys` | the browser page (strict CSP) to add a passkey or sign in from a phone or computer browser |

A passkey never approves a device: a device the account doesn't know yet stays `pending` until an approved device
approves it, as after a password sign-in. A pending device may only ask for its approval code, read its own entry in
`GET /v1/devices`, read the signed device log (the recovery code needs it; it holds device ids, public keys, kinds and
times, no names or addresses) and sign out; `GET /v1/signins` and the rest of the device list are for approved devices.
Challenges live in memory, are single use, last five minutes and belong to the
device that asked. Failures count like a wrong password (account lock, per-address limit) and show in the sign-in log
(`passkey`, `passkey-register`, `passkey-remove`). Changing `public_host` makes the old passkeys useless.

## Cloud chats for the phone

A phone (or `scripts/cloud_client.py`) signed in to an account lists, opens, writes to and follows its cloud chats with
every PC off. Each request is signed by the device like every account call and goes to
`/v1/app/api/v1/<op>`; `alice-api` checks the device (approved, signature, one-time proof, token) and passes a small,
fixed vocabulary on to **that account's own core** over a private socket, `accounts/<id>/chat.sock` (a Unix socket,
mode 0600 in the 0700 account folder; no TCP port). It is never an HTTP proxy, and there is no way to name another
account. The core runs the chat as an ordinary ALICE chat on host `cloud` (only the tools that need no PC) with the model
set in the account's own `accounts/<id>/config.toml` and `.env` (the provider sign-ins and marked keys the sync puts
there). With no model set up, a message is answered at once with a clear error instead of hanging. A cloud chat gets
only a fixed list of tools (`CLOUD_ENABLED` in `alice/tools/placement.py`): the chat controls, files, search, git,
GitHub, tests, web and `run_command`; no plugins, MCP servers or PC tools. Its files and commands live in the cloud
workspace below; without it a cloud chat has no file, shell or code tools.

The desktop app shows them too (#1050 step 11): a PC signed in to the account (Settings → Connections → Phone and
devices) lists its cloud chats in Sessions with a cloud icon, beside its own chats, and has a New cloud chat button.
The window never talks to the server itself: it asks the PC's own app server (`/api/cloud/<op>`,
`alice/app/cloud_chats.py`), which sends only this vocabulary on, signed with the PC's device keys like the phone's
requests. A cloud chat opened on the PC runs on the server all the same, so it goes on with the PC off and the phone
sees the same chat. The PC's folder, model, mode and commands don't apply to it, and what is attached to it goes
to the account's server, not to the PC.

Files attached to a cloud chat (#1725, op `upload`) come in pieces of at most 700 KB into `accounts/<id>/attachments/`,
where they only wait for their message: at most 100 MB each and 500 MB for the account, 3 days. The server's processes never
open them. When the message runs, the core passes each one's bytes into the account's container, which writes it to
`/ws/<chat>/attachments/` (it counts against the workspace's disk quota) and reads what is in it there (`alice/docread.py`,
`workspace_worker.py put`); the waiting copy is deleted. The workspace image has to be as new as the server for this:
`workspace-setup.sh` rebuilds it on an update.

Try it from a PC (the account is a throwaway test account; its device files stay in `--home`):

```bash
python scripts/cloud_client.py --server https://HOST --home ~/.alice-test/dev1 signup smoke-ab12cd
python scripts/cloud_client.py --server https://HOST --home ~/.alice-test/dev1 chat "merhaba"
```

A 503 `core_down` from the API means the account's core isn't running (`journalctl -u alice-server`,
`accounts/<id>/core.log`). The event stream needs no buffering on the way: Caddy's `flush_interval -1` is set, and the
API sends `X-Accel-Buffering: no`.

## Cloud workspaces

`scripts/server/workspace-setup.sh` (#1052, run by the deploy; root, safe to run again, `--rebuild` rebuilds the
image) gives every account one workspace: a folder `<workspace_root>/<account>` (default `/srv/alice-ws`, an XFS pool
with project quotas) and one rootless Podman container, run as the user `alice-ws`, that sees only that folder as
`/ws`. A chat works in `/ws/<chat_id>`. The ALICE server user never runs a container itself: every operation goes
through the root helper `/usr/local/sbin/alice-ws` with `sudo -n` (`alice/workspace.py`). The container's root file
system is read-only; `/tmp` and `/var/tmp` (512 MB each) and `/dev/shm` (64 MB, for Python `multiprocessing`,
pytest-xdist, Chromium) are writable tmpfs mounts counted in the workspace's memory.

The container starts on the first command and stops after `workspace_idle` without a command (`alice-ws-gc.timer`,
every 5 minutes), which frees its memory. A chat's folder stays: it is removed when the chat is deleted on the phone
(the next gc takes it) or once it has had no command or file step for `workspace_keep` (3 days by default), and the
account's disk quota bounds what kept folders use. Work that should outlive that is pushed with git. The chat's model
is told this rule in its environment prompt, and when a turn starts in a chat whose folder was removed meanwhile it gets
a note with that message (asked through `alice-ws status`, which doesn't count as a use). When the pool is busy, a new
command waits its turn instead of failing.

| `[server]` setting | Default |
|---|---|
| `workspace_memory`, `workspace_cpus`, `workspace_disk`, `workspace_pids` (each workspace) | `3g`, `1`, `3g`, `512` |
| `workspace_pool_memory`, `workspace_max_running`, `workspace_pool_disk` (all of them) | `9g`, `4`, `100g` |
| `workspace_idle` (seconds without a command before the account's container stops) | `1800` |
| `workspace_keep` (seconds a chat folder is kept after its last use, unless the chat is deleted first; 1 hour to 30 days) | `259200` |
| `workspace_root`, `workspace_image`, `workspace_dns` | `/srv/alice-ws`, `localhost/alice-ws:latest`, `1.1.1.1,9.9.9.9` |

They are read from the `[server]` table of `/var/lib/alice/config.toml`, then `ALICE_WS_<KEY>` variables, then
`key=value` arguments of the setup script, which writes them to `/etc/alice-ws/alice-ws.conf` for the helper; limits
can't be raised from inside an account.

## Backups

`alice-backup.timer` runs `/usr/local/sbin/alice-backup` (`scripts/server/alice-backup`) every night at 04:30: a copy
of `/var/lib/alice` (caches left out), compressed and encrypted with [age](https://age-encryption.org) to the key in
`/etc/alice/backup.identity`, as `/var/backups/alice/alice-YYYY-MM-DD.tar.zst.age`. age authenticates what it encrypts, so
a damaged or changed file doesn't open. The last 7 days are kept. Run one now with `sudo systemctl start alice-backup`.

**Save the recovery kit once**, from your own PC, and keep the file off the server (a password manager, a USB stick):

```bash
ssh alice-oracle sudo alice-backup kit > alice-server-kit.txt
```

It holds the two keys a restore on another machine needs: the backups' key, and the server's device key, which is not in
the backups on purpose, so that a backup never carries the key to what is sealed in it. Without the kit a lost machine is
lost with its backups. Whoever has the kit and a backup can read what the server can read.

* Every SQLite database (each account's `core.db`, `cloud-chats.sqlite3`, `standing-tasks.db`, the server's
  `accounts.sqlite3`, ...) is copied with SQLite's online backup, a consistent snapshot while the cores write; their
  `-wal`/`-shm`/`-journal` files are not in the archive.
* Each new backup is restore-checked before it replaces anything: decrypted, unpacked into a temp folder, and every
  database must pass `PRAGMA integrity_check`. A file that can't be unpacked is thrown away and the older backups
  stay; a damaged database is reported (the unit fails) but the backup is kept. `sudo alice-backup verify [FILE]` runs
  the same check on the newest backup (or FILE), and the deploy runs it at the end.

Backups from before age (`.tar.zst.enc`, `/etc/alice/backup.key`) are deleted after the same 7 days.

### Off-box copy

The backups sit on the same disk as the data, so a lost VM or boot volume takes both. To keep copies elsewhere, give
`/etc/alice/backup.conf` (root, 0600; the deploy writes it with the copy off) an [rclone](https://rclone.org) remote:

```ini
rclone_remote=oci:alice-backups        # NAME:PATH of a remote in rclone_config
rclone_config=/etc/alice/rclone.conf   # the default
keep_days=14                           # older copies there are deleted (default 14)
```

Then `sudo apt-get install rclone`, write the remote with `sudo rclone --config /etc/alice/rclone.conf config` (OCI
Object Storage through its S3-compatible API, any S3 bucket, or SFTP to another machine), and run a backup once to see
it copied. Each night's encrypted file is copied after the local one is written; a failed copy fails the unit and
leaves the local backup as it is. Without rclone, pull the files from another machine instead, e.g. a daily
`scp alice-oracle:/var/backups/alice/alice-*.tar.zst.age .` from the owner's PC (the files are encrypted; the reading
user needs access to the folder).

### Restore

On a new machine, run the deploy first, then bring the keys back with `sudo alice-backup load-kit alice-server-kit.txt`
(the keys the deploy made are set aside) and delete the kit file there. On the same machine skip that. Then:

```bash
F=/var/backups/alice/alice-2026-12-17.tar.zst.age           # the backup to restore
sudo alice-backup verify "$F"                               # it opens and its databases are intact
sudo systemctl stop alice-backup.timer alice-server alice-api
sudo alice-backup unpack "$F" /var/lib/alice.restored
sudo mv /var/lib/alice "/var/lib/alice.before-restore-$(date +%F-%H%M)"
sudo mv /var/lib/alice.restored /var/lib/alice
sudo chown -R alice:alice /var/lib/alice
sudo chown root:alice /var/lib/alice/config.toml
sudo systemctl start alice-api alice-server alice-backup.timer
```

Never unpack over the current data: SQLite would replay a leftover `-wal` onto the restored databases. The devices
people had stay signed in, except that one whose token was renewed after the backup has to sign in again. A device added
or removed after the backup is missing from it, and a device that had already seen that change refuses the older device
list (its protection against a server that is rolled back): such an account has to start over.

Once the server works again, delete `/var/lib/alice.before-restore-*`. The cloud workspaces (`/srv/alice-ws`) are not
in the backups: chat folders are temporary by design.
