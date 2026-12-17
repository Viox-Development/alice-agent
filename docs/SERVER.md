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
```

It copies `scripts/deploy_oracle.sh` over and runs it as a background systemd unit with its output in
`/var/log/alice-deploy-*.log`, then follows the log. On the server itself: `sudo bash scripts/deploy_oracle.sh [--ref
main] [--host NAME]`. Running it again is safe: it updates `/opt/alice` to the ref, reinstalls the venv and restarts.

| What | Where |
|---|---|
| Code and venv | `/opt/alice`, `/opt/alice/venv` (root-owned) |
| Data (`ALICE_HOME`) | `/var/lib/alice` (user `alice`, 0700): `server/accounts.sqlite3`, `accounts/<id>/` |
| Server keys | `/etc/alice/device.key` (`ALICE_KEY_FILE`, outside the data folder), `/etc/alice/backup.key` |
| Settings | `/var/lib/alice/config.toml`, `[server] public_host` and the workspace limits |
| Services | `alice-api` (account server on 127.0.0.1:8445), `alice-server` (one core per account), both in `alice.slice` |
| HTTPS | Caddy, Let's Encrypt for `public_host`; only 22, 80 and 443 are open (ufw and the cloud's security list) |
| Logs | `journalctl -u alice-api -u alice-server -u caddy` |

### The host name

There is no domain yet: `204-216-213-242.sslip.io` resolves to the server's IP, which is enough for a Let's Encrypt
certificate and for passkeys (their RP ID is this name). To move to a real domain, point it at the server and run the
deploy once with `-PublicHost the.domain`; devices then need the new address (and passkeys made for the old name stop
working, since a passkey belongs to its name).

## Sync of the accounts' memory and logins

`alice-api` also runs the server's side of the account sync (`alice/sync/server.py`): it is the only process with
the server's device keys, so it alone opens each account's cloud vault. About every 30 s it visits each account that
has a folder in `accounts/` and whose cloud-vault key the server holds, and merges the memory (beyin vault) the
user's PCs put in the vault into `accounts/<id>/kasa` (files 0600, folders 0700), and the other way round. The
provider logins in the cloud vault go to `accounts/<id>/cliproxy/auths/` (0600; a token the server side refreshes is
written back) and the API keys the user marked for the cloud to `accounts/<id>/.env`. The account's core doesn't start
its own CLIProxyAPI yet, so cloud chats can't use those logins until it does. Its state
is in `accounts/<id>/sync/`; files it deletes or replaces go to `accounts/<id>/sync/memory-trash/<day>/` for 30
days. Problems show in `journalctl -u alice-api` as `sync for account ... failed`, at most once an hour per account.

## Backups

`alice-backup.timer` runs every night at 04:30: a consistent copy of the account database plus the rest of
`/var/lib/alice` and the device key, compressed and encrypted with `/etc/alice/backup.key`, to
`/var/backups/alice/alice-YYYY-MM-DD.tar.zst.enc`. The last 7 days are kept. Run one now with
`sudo systemctl start alice-backup`.

Keep a copy of `/etc/alice/backup.key` somewhere off the server: without it the backups can't be opened.

Restore:

```bash
sudo systemctl stop alice-server alice-api
sudo install -d -m 0700 /tmp/alice-restore
sudo openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass file:/etc/alice/backup.key \
     -in /var/backups/alice/alice-2026-12-17.tar.zst.enc | zstd -d | sudo tar -C /tmp/alice-restore -xf -
# put /tmp/alice-restore/* back in /var/lib/alice (owner alice) and device.key in /etc/alice (owner alice, 0400)
sudo systemctl start alice-api alice-server
```
