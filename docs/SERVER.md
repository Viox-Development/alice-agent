# Run an ALICE server

An ALICE server keeps accounts and cloud chats, so the phone works while every computer is off. This page is for running
one on a small Linux machine. If you only want to use an account, see [Phone](guide/phone.md#away-from-home).

- [Set it up](#set-it-up) · [What is at the address](#what-is-at-the-address) · [Update](#update) · [Where things are](#where-things-are) ·
  [A new name](#a-new-name)
- [Accounts](#accounts) · [Limits](#limits) · [What the server can read](#what-the-server-can-read)
- [Cloud chats for the phone](#cloud-chats-for-the-phone) · [Cloud workspaces](#cloud-workspaces) ·
  [Subscription models](#subscription-models) · [ALICE in the browser](#alice-in-the-browser) ·
  [A site of your own at the root](#a-site-of-your-own-at-the-root)
- [Sync](#sync) · [Passkeys](#passkeys) · [Secrets](#secrets-and-changing-them) · [Backups](#backups)

How accounts are protected, and what is still open, is in [ACCOUNT-SECURITY.md](ACCOUNT-SECURITY.md).

In the examples `my-server` is the ssh name of your machine and `alice.example.com` its address on the internet.

## Set it up

You need Ubuntu 24.04 on a machine you reach over ssh with passwordless sudo. An Oracle Cloud Always Free A1 (arm64) is
enough. Point a domain name at it; without a domain, `<ip with dashes>.sslip.io` works too, but Google sign-in and codes
by e-mail need a name of your own.

From a Windows PC with the ALICE repository (`git pull` first: the script that runs is the one in your folder):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_oracle.ps1 -Server my-server -PublicHost alice.example.com
```

On the server itself:

```bash
sudo bash scripts/deploy_oracle.sh --host alice.example.com
```

The script installs everything, gets a certificate, starts the services and makes a first backup. Its output is in
`/var/log/alice-deploy-*.log`. `--email` (`-Email`) sets the contact for Let's Encrypt, `--max-accounts` (`-MaxAccounts`)
how many accounts the server takes, `--web` (`-Web`) turns [ALICE in the browser](#alice-in-the-browser) on, and `--site`
(`-Site`) puts up [a site of your own](#a-site-of-your-own-at-the-root). All of it can go into one command, the first or a later
one.

The firewall: where nothing guards the machine yet, the script installs ufw and lets in ssh (on the port it really listens
on), 80 and 443. Oracle's images come with rules of their own that their boot disk needs, and
[Oracle says](https://docs.oracle.com/iaas/Content/Compute/known-issues.htm) not to switch ufw on there; the script then
leaves the rules alone, and you open 80 and 443 in `/etc/iptables/rules.v4` and in the cloud's security list.

Then check it: `curl https://alice.example.com/v1/server`

To move the server to another name later, see [A new name](#a-new-name).

## What is at the address

Everything is at one name:

| Address | What answers |
|---|---|
| `/` | your own site, if you gave one. Without it, it leads to `/lumiere`, or to `/account` while the browser version is off |
| `/lumiere` | ALICE in the browser, once it is on. Of what is below it, `/lumiere/jobs`, `/lumiere/app`, `/lumiere/features`, `/lumiere/download` and `/lumiere/releases` are the site's |
| `/account` | the account: signing in, devices, and what the PC and phone apps ask |
| `/v1` | the same for apps installed before it moved to `/account/v1` |
| `/.well-known/assetlinks.json` | for passkeys in the Android app |

Caddy decides by the address exactly as it was sent. `/models/` leads to `/models`.

## Update

Run the same script again without options. It takes `main`; `-Ref` (`--ref`) takes a branch or tag. It is safe to run at
any time, and a failure never takes the running server with it:

1. It makes a backup and checks that it opens, before anything on the machine changes. Without one the update stops.
2. It makes the new version ready beside the running one, in `/opt/alice-releases/<commit>`. Packages are exactly those of
   `uv.lock`, by hash.
3. It stops the services, copies the account database, points `/opt/alice` to the new version and starts them again. That
   takes some seconds.
4. It asks the new version whether it is well. If not, the version before it comes back with its settings and its account
   database, and the script says so and ends with an error. What the failed version had written is kept as
   `server/accounts.sqlite3.failed-<time>`; the first update that works after 14 days deletes it.

A run that was cut off, by a restart for example, is put right by the next one. Until then the server runs, or starts with
the machine.

When a new version changes the tables of the account database, a copy from before stays beside it for 14 days
(`server/accounts.sqlite3.v<old>.bak`). Like the backups, that copy still holds accounts that were deleted in the meantime.

To go back by hand to the version before (its folder is in `/opt/alice-releases/.previous`), deploy its commit:
`sudo bash scripts/deploy_oracle.sh --ref <commit>`. A version older than a change of the tables doesn't start on the new
database; it needs the `.bak` copy, or a backup.

The system's own security updates install themselves every day. If one needs a restart, the server restarts at 04:50. A
command a cloud chat is running at that moment is cut off; everything else comes back by itself. To change the time, edit
the script, because it writes `/etc/apt/apt.conf.d/52alice-unattended-upgrades` again each time.

## Where things are

| What | Where |
|---|---|
| Code | `/opt/alice`, a link to the version in use in `/opt/alice-releases`, owned by root |
| Data (`ALICE_HOME`) | `/var/lib/alice`: `server/accounts.sqlite3` and a folder per account in `accounts/<id>/` |
| Settings | `/var/lib/alice/config.toml`, section `[server]` |
| Keys | `/etc/alice/device.key`, `/etc/alice/backup.identity` |
| Your secrets | `/etc/alice/mail.password`, `/etc/alice/google.secret`, when set up |
| Services | `alice-api` (accounts, on 127.0.0.1:8445) and `alice-server` (one core per account) |
| HTTPS | Caddy with Let's Encrypt, no admin port, uploads up to 5 MB (32 MB for ALICE in the browser) and 3 minutes. Its log has no query and no header, and of a page only which one it was: no chat, no note's name, no preview key |
| Your own site | `/var/lib/alice-site/live`, its source in `/opt/alice-site/current`, when you gave one |
| Egress filter | `alice-egress.service`: the `alice` user can't reach private networks or the cloud's metadata service; port 25 is closed. Without it `alice-api` and `alice-server` don't start. An account's core also refuses, at the moment it connects, every address that isn't public except its own CLIProxyAPI (`alice/account/egress.py`) |
| Logs | `journalctl -u alice-api -u alice-server -u caddy` |

### What each service may see

`alice-api` holds the server's keys and secrets. `alice-server` and the account cores it starts never need them, so
`/etc/alice`, the account database (`server/`), the sealed device keys (`device/`) and the backups don't exist in their
view of the file system, and `config.toml` is read-only there. Both run as the user `alice`; `alice-api` holds one
capability the cores lack (`CAP_NET_BIND_SERVICE`, otherwise unused), which makes the kernel refuse them its memory and
its file system view under `/proc`. The deploy checks that the key is out of the cores' sight and fails if it isn't.

What this doesn't do: the cores of different accounts are one Unix user, so a core that was taken over could read
another account's folder. A core runs only ALICE's own code; what a chat runs is in the account's container, as another
user. A user of its own for each account is the next step ([ACCOUNT-SECURITY.md](ACCOUNT-SECURITY.md), Not there yet).

Memory: `alice.slice` gets what the workspaces and 1 GB for the system leave of the machine. Of that the account API has
1 GB for itself and the cores share the rest, so neither can push the other out. The deploy works the numbers out from the
machine and prints them. A core, or the API, that runs out of memory ends alone and is started again.

An account in which nothing runs by itself (no sign-in, key, rule, task or feed) has no core most of the time. The core
starts when the phone asks and ends `core_idle_minutes` after the last request. `0` keeps every core running.

## A new name

Add an A record for the new name first. Then the usual command with `-PublicHost` moves the server:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_oracle.ps1 -Server my-server -PublicHost example.com
```

If the name doesn't lead to this server yet, it stops before anything changes. Accounts and chats stay as they are. With Google
sign-in, add the new redirect address first.

**The names from before.** They go into `former_hosts`. An ALICE on a PC or a phone that knows an old name goes on there, and
the account pages at it send people on to the new one. A name that ALICE in the browser had for itself (`[server.web] host`, in
earlier versions) becomes one of them too, and she moves to `/lumiere`. Nothing else is at an old name.

Keep the A record of an old name while a PC or a phone still uses it. Once none does, delete the record: from the next deploy on
the server no longer asks for a certificate for that name, and the deploy says that it left it out. Run one soon after, because
until then Caddy goes on trying.

**Passkeys belong to the name they were made at.** One made at the old name doesn't work at the new one. People sign in another
way (password, mail code, Google, a backup code) and add a passkey again.

## Accounts

The account page is `https://<your address>/account`. ALICE opens it, the person signs in there, and ALICE goes on by
itself. A new account needs a mail address that was proven with a code or with Google, so set up at least one of the two
below. Until then **Create an account** asks for an invitation code.

For a few people of your own you can do without both. This prints a code that opens one account within seven days, with a
passkey or a password. They press **Create an account** on the sign-in page and type it there:

```bash
sudo -u alice env ALICE_HOME=/var/lib/alice ALICE_KEY_FILE=/etc/alice/device.key /opt/alice/venv/bin/alice server invite
```

| `[server]` setting | Default | Meaning |
|---|---|---|
| `max_accounts` | `50` | accounts this server takes; when it is full the page says so, and everyone who has one goes on. `0`: no limit |
| `signup` | `true` | `false`: no new accounts, except with an invitation |
| `new_account_tools` | `false` | may a new account's cloud chats run commands and edit files |
| `account_max_bytes` | `2000000000` | what an account may keep in its folder |
| `max_cores` | `60` | account cores at once; the ones used last keep theirs |
| `former_hosts` | none | names this server had before `public_host`, see [below](#a-new-name) |
| `notice` | none | a text file shown at `/account/privacy` and linked from the sign-in page |

They are read when `alice-api` and `alice-server` start: `sudo systemctl restart alice-api alice-server`. A
`config.toml` that doesn't read closes sign-up until it does. Five new accounts an hour from one address at most.

A new account's cloud chats can talk, search the web and read attached files, but run no commands until you allow it
(in the browser it may from the start, see [Commands](#alice-in-the-browser)):

```bash
sudo -u alice env ALICE_HOME=/var/lib/alice /opt/alice/venv/bin/alice server tools <id> on
```

To list accounts, with what each uses, or delete one for good:

```bash
sudo -u alice env ALICE_HOME=/var/lib/alice /opt/alice/venv/bin/alice server list
sudo -u alice env ALICE_HOME=/var/lib/alice /opt/alice/venv/bin/alice server remove <id>
```

Anyone can also delete their own account in ALICE. Deleting takes everything: devices, vaults, chats, memory, the
workspace. The command asks for the ID again; `--yes` skips that. If a part couldn't be removed, it prints the command
that finishes the job. `accounts-removed/<id>` stays, so that nothing brings the account back. Backups keep a deleted
account until they are 7 days old, the copies an update makes up to 14 days.

### Reported answers

Under every answer there is **Report this answer** (Google Play asks this of an app that shows what a model wrote). The
person chooses a reason, may add a note, sees what will be sent and confirms; the answer's text goes only with its box
ticked. The account server keeps the reason, the note, that text, the account and the time: at most 50 per account and
10 an hour, for 180 days, and they go with the account. Read them with:

```bash
sudo -u alice env ALICE_HOME=/var/lib/alice ALICE_KEY_FILE=/etc/alice/device.key /opt/alice/venv/bin/alice server reports
```

If you publish a privacy notice (`notice`), say this in it. A computer that isn't signed in, isn't let in yet, or whose
account server is older than this, keeps the report in its own `~/.alice/reports.jsonl` and says that it wasn't sent.

### Codes by e-mail

Any mailbox or mail service with SMTP over TLS does. This asks for the address and its password, signs in once to see that
they are right, and only then writes them down:

```powershell
ssh -t my-server sudo alice-mail
```

`sudo alice-mail off` turns the codes off again. What it writes:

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
logo = "/etc/alice/google.svg"
```

Google asks that its button carries Google's own logo, unchanged. Fetch it once; without the file the button has only its
words:

```bash
sudo curl -fsSL https://www.gstatic.com/firebasejs/ui/2.0.0/images/auth/google.svg -o /etc/alice/google.svg
```

With Google alone, only addresses that Google runs itself (Gmail and Google Workspace) can open an account. For every
other address the server sends a code too, so set up mail as well.

### One Google client for everybody's Gmail, Calendar and Drive

Without this, everyone who connects Google to ALICE makes a project of their own in Google Cloud. With it they press Connect
and choose their account. It is a second client, of the type "Desktop app", with **Use this client for an AI-powered agent**
ticked and the Google MCP services turned on in its project:

```toml
[server.google_tools]
client_id = "....apps.googleusercontent.com"
client_secret_file = "/etc/alice/google-tools.secret"
services = ["google_calendar"]    # what Google has verified it for: google_calendar, google_workspace, gmail
```

The browser comes back to the person's own computer, and their tokens are kept there. This server only adds the client's
secret when a sign-in begins and when it is renewed, so tokens pass through it; it keeps and logs none. ALICE in a browser and
cloud chats don't use this client.

Turn a service on only after [Google has verified](https://support.google.com/cloud/answer/13463073) the client for it. Before
that everyone sees a warning page, and at most 100 people can ever sign in. The calendar needs the ordinary review. Reading
Gmail and Drive also needs a security assessment every year, because the tokens pass through a server.

A button shows only while its part is set up; `journalctl -u alice-api` says at the start what is missing.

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
name another account. The page also says which time zone the person is in (`here`); the account keeps it in
`accounts/<id>/time-zone` and its core takes it on, so dates and schedules are theirs. Until a page has said one, it is the
server's.

A cloud chat has the tools that need no computer: files, search, git, GitHub, tests, the web and commands. It has no
plugins and no MCP servers. Without a model set up, it answers at once that there is none. Which model answers can be picked
in each chat, from those that the account's keys and sign-ins have on the server.

Every account's cloud chats keep a memory, also when they run no commands: Markdown notes in the account's own folder
(`accounts/<id>/kasa`), which sync with its computers and its ALICE in the browser. A chat reads and changes them with one
tool that runs no program and reaches nothing else (`alice/account/cloud_memory.py`). `[memory] enabled = false` in the
account's `config.toml` turns it off. A deleted or replaced note is kept for 30 days.

Attached files come in pieces: at most 100 MB each and 500 MB for an account. They wait three days for their message and
then go into the chat's workspace. The server itself never opens them.

A chat can [move](guide/phone.md#away-from-home) between a PC and the cloud: the PC packs the conversation, without files,
and hands it to the account's core as an upload, or fetches it (`move/in`, `move/out`, `move/done`,
`alice/account/cloud_moves.py`). A PC chat's messages are readable on the server from then on, like any cloud chat's.

To try it with a throwaway account:

```bash
python scripts/cloud_client.py --server https://alice.example.com --home ~/.alice-test/dev1 signup smoke-ab12cd --invite CODE   # `alice server invite` on the server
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
| `workspace_cpu_day`, `workspace_cpu_slow` | `14400`, `0.1` | see [below](#who-uses-how-much-cpu) |
| `workspace_runtime` | none | `"runsc"` for [gVisor](#gvisor) |
| `workspace_root`, `workspace_image`, `workspace_dns` | | where, which image, which name servers |

They are in `[server]` too. After a change, run the deploy again.

How it is locked down: the ALICE user never starts a container. The root helper `/usr/local/sbin/alice-ws` does, for a
fixed set of operations. The container runs without root as `alice-ws`, on a read-only file system, and accounts can't
raise their own limits.

### Who uses how much CPU

All containers share the processor evenly, and each has at most `workspace_cpus` (or one core, in the browser). On top of
that an account may use `workspace_cpu_day` seconds of a core a day, four hours unless you change it, in its workspace and
in the browser together. After that its containers go on with `workspace_cpu_slow` of a core until midnight, the server's
time. Nothing is ended, and nothing is lost. `0` takes the limit away. The helper looks every five minutes.

```bash
sudo -u alice env ALICE_HOME=/var/lib/alice /opt/alice/venv/bin/alice server list   # who uses what, today's CPU in it
journalctl -t alice-ws                                                              # who was slowed down, and when
```

### gVisor

[gVisor](https://gvisor.dev) puts a kernel of its own between a container and the machine's: programs in the container talk
to that one, so a hole in Linux is much harder to reach from inside. It costs speed where a program opens many files or
starts many others, and memory for each container. ALICE can use it for every account's containers. It is off, and the
deploy doesn't install it.

**Nobody has run ALICE with it yet.** What follows comes from gVisor's documentation and from what the helper needs; try it
on a server without people on it first. One part is an open question: ALICE in the browser gets the socket it listens on
handed over as an open descriptor, and gVisor's documentation describes that only for its own command line, not through
Podman. If it doesn't arrive, that ALICE doesn't start.

Install it from [gVisor's own packages](https://gvisor.dev/docs/user_guide/install/), whose page also says how to add their
signing key; they are there for arm64 and amd64. This puts it at `/usr/bin/runsc`. Then, in `config.toml`:

```toml
[server]
workspace_runtime = "runsc"
```

and run the deploy again. It stops if `runsc` isn't there. The helper looks again at every start, and starts nothing when
`runsc` is missing or a container turns out to run without it. Containers that are running already keep what they started
with: `sudo alice-ws stop <id>` and `sudo alice-ws app-stop <id>` end them.

gVisor's network stack would write its packets straight to the container's device, past the filter that sits in there. So
the helper starts it with [`network=host`](https://gvisor.dev/docs/user_guide/networking/): it uses the sockets of the
container's own network, never the machine's, and the filters and limits hold. gVisor calls that the less isolated way.

To see that it is in use: `dmesg` in a cloud chat's workspace shows gVisor's start messages in place of the machine's.
To go back, take the line out and run the deploy again.

## Subscription models

If an account's cloud vault has a subscription sign-in, its core runs a CLIProxyAPI of its own, so cloud chats answer
with that subscription. It listens on 127.0.0.1 only and ends when the last sign-in is gone.

| | |
|---|---|
| Program | `<ALICE_SERVER_ROOT>/bin/cliproxy-<version>/`, downloaded once and checked |
| Its files | `accounts/<id>/cliproxy/`: `config.yaml`, `keys.txt`, `auths/`, `cliproxy.log` |
| Settings | `[cliproxy]` `version`, `auto_install`, `auto_start` |

## ALICE in the browser

People use the whole app in a browser at `/lumiere` of the server's name, with nothing installed. It is off until you turn it on:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_oracle.ps1 -Server my-server -Web
```

That writes `[server.web] on` and `workspace_app_slots`, makes the app image, and tells Caddy. No restart of the machine is
needed. Podman has to learn the new user ids, though, which stops the cloud workspaces that are running; they start again with
their next command. To turn it off, set `on = false` and run the deploy again.

```toml
[server.web]
on = true
max_running = 8            # people's ALICEs at once
idle_minutes = 15          # how long one runs on after its last tab was closed
new_account_tools = true   # may every account run commands here, each in its own container
site = "/var/lib/alice-site/live"   # your own site: its lumiere/index.html is what someone signed out sees
```

| | |
|---|---|
| The page | the app's own files, sent by `alice-api` (`alice/account/web.py`) |
| What it asks | goes on to that person's ALICE over a Unix socket; a few things the server answers itself or refuses (`alice/account/web_rules.py`) |
| Sign-in | on the account page, which comes back only to `/lumiere`. An e-mail code or Google is only the first step: a passkey, the password with its authenticator, or a backup code comes after it |
| A new account | gets a passkey (or a password with an authenticator) and ten backup codes before it is made |
| Its first computer or phone | takes both steps too and is let in at once; the app then makes the recovery code |
| An account with a computer or phone | is closed to browsers until its owner opens it in ALICE: Settings, Cloud and phone, ALICE in a browser |
| A session | half an hour unused and eight hours in all; on a computer the person says is their own, 7 and 30 days. It is listed with the account's devices and can be ended there |
| A full server | the ALICE whose person has been gone longest makes room. Nobody with an open tab, and no ALICE at work, is stopped for somebody else; when there is none to stop, whoever comes is told that the server is full. Accounts that signed up by themselves and may only chat (`alice server tools <id> on` allows more) share their places: when none is free, one of them whose person did nothing for half an hour gives way, and so does the one that had its place longest, after half an hour to an allowed account and after four hours to another one like it. Its person is told why, keeps their chats, and gets the next free place. An allowed account never loses its place to one that isn't. With `new_account_tools = true` in `[server]` every account is an allowed one |
| Notifications | for a browser on somebody's own computer or phone, once they switch them on (`alice/account/push.py`). This server encrypts each one for that browser and sends it to the browser's push service, so it needs to reach `fcm.googleapis.com`, `updates.push.services.mozilla.com`, `*.push.apple.com` and `*.notify.windows.com`. On an iPhone the page has to be on the Home Screen. An ALICE that isn't running sends none until she is started, by her person or for a task of hers; what she says before this server listens waits a minute for it |
| Signing in to Google, Spotify and other services | each person uses an app of their own there, with `https://<public_host>/lumiere/connect/return` as its redirect address. For Google that is a client of the type "Web application". The code goes to that person's ALICE alone (`alice/account/connect_return.py`). OpenRouter needs no app: signing in there gives the person's ALICE a model key of theirs |
| Another way to sign in, or one less | in a browser that signed in in the last ten minutes, on the account page, which brings it back to that session alone. One passkey or password stays, and one mail address |
| A restart | stops the person's ALICE and starts her again, from Cloud and phone. While she works it takes a second yes |
| API keys | typed here, or marked on the account's computer: by a yes to its one question, which also marks the keys added later, or one by one (Settings, Cloud and phone, What ALICE in the cloud may use). Marked ones arrive within a minute, stay in her memory only and go when the mark does; one typed here comes first |
| The microphone | the browser's. Writing down what it hears needs the person's Groq, Gemini or ElevenLabs key; a live call needs a Gemini key, and without one it goes sentence by sentence |

**Commands.** In the browser each account has a container of its own, so everybody's ALICE runs commands there from the
start. `new_account_tools = false` under `[server.web]` changes that: only accounts you allowed commands
(`alice server tools <id> on`) run them then. `alice server tools <id> off` takes them away from one account, in the browser
and in its cloud chats. Its ALICE then really can't start a program, and what needs one (commands, git, Prism's local
servers, Memory) says so. Taking the right away stops a running ALICE at once.

**Memory.** ALICE in the browser has the same memory as the person's cloud chats, and as their computer when they let its
notes into the cloud (Settings, Cloud and phone). `alice-api` carries the notes between her container and the account's cloud
vault about every half minute while she runs (`alice/account/web_notes.py`). When the person has the notes in the cloud
deleted, hers are deleted too, at the latest when she next starts.

**Each person's container** runs the whole app: files, commands, memory, tasks. It has a read-only system, no
capabilities, a short list of system calls and no folder of the host. It reaches web, git and IMAP ports on the internet,
never a private network, the metadata service or a mail server, and has a limit on speed and connections. The user ids on
the host differ from account to account. Programs are installed into the person's own folder (`pip install`,
`npm install -g`); `apt` and `sudo` don't work in it, and ALICE installs what a request needs by herself. `python3` there
can make Word, Excel, PowerPoint and PDF files (python-docx, openpyxl, python-pptx, reportlab, pypdf), with fonts that have
Turkish letters (DejaVu, Liberation, Carlito), and `uv` is there. With a GitHub key, `git push` in a command works and
commits carry that account's name and its no-reply address; without one, the name of the account here. What they keep is in
`/srv/alice-ws/app.<id>`; it goes with the account, and into the [nightly backup](#what-people-keep-in-the-browser).

| `[server]` setting | Default | |
|---|---|---|
| `workspace_app_slots` | `0` | how many accounts can have one. Set it once: each gets 2048 user ids of its own from this range. Those of a removed account, once its folder is gone, go to a new one when all have been used |
| `workspace_app_memory`, `workspace_app_disk` | `1g`, `2g` | for one account |
| `workspace_app_max_running` | `20` | at once, as `max_running` above; the smaller one counts |

`alice-api` starts none of them itself. It asks at `/run/alice-ws/control.sock`, where `alice-app.socket` runs the root helper
for a start, a stop or a removal and nothing else. `sudo alice-ws app-status` lists them, `journalctl -u 'alice-app@*'`
says why one didn't start. `sudo alice-ws app-check` starts one for nobody, sees that she answers and removes her again;
a deploy ends with it.

**Tasks while nobody is there.** Before an ALICE is stopped she says when she has something to do again, only the time.
The server starts her then, if a quarter of the places stay free, at most every quarter of an hour, and stops her when it
is done. Feeds, watched pull requests and mail are looked at once an hour that way.

To see it on your own machine, with a demo behind it: `python scripts/web_app/run.py`; `scripts/web_app/drive.py` then goes
through it as a browser would. With a proxy of your own, pass name and address through unchanged, without buffering, and take
requests up to 32 MB there.

## A site of your own at the root

Plain pages at `/`, built on the server from a folder of yours. Without one there is none, and a later deploy without `-Site`
leaves the site as it is.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_oracle.ps1 -Server my-server -Site C:\path\to\site
```

The folder holds `site.toml` and two programs that need only Python's standard library: `fetch.py` writes what changes outside
(releases, for example) into `data/`, and `build.py out` writes the pages into `out/`. The server runs both at every deploy and
every three hours (`alice-site.timer`). When `fetch.py` fails, the data from before is used. When `build.py` fails, or the result
isn't right, the pages that are up stay.

What the result must be, or it doesn't go up:

* `index.html`, `lumiere/index.html` and `404.html` are there. A page is a folder with an `index.html`.
* Names have only letters, digits, `-`, `_` and `.`; no links and no hidden files except `.well-known/security.txt`.
* No script and no `<style>` inside a page, no `on...=`, and nothing loaded from another address. Scripts, styles, fonts and
  pictures are files in `static/`. Styles in a `style=` are fine.

The site shares its name with the app and the accounts, so this matters: the pages are also sent with a
Content-Security-Policy that lets nothing run except files from `/static/`.

The two programs run as the user `alice-site`, which sees nothing of ALICE's; only `fetch.py` has a network, and only the internet.
Root then copies the finished pages to `/var/lib/alice-site`, where one older version stays.

```bash
sudo systemctl start alice-site                              # build now
journalctl -u alice-site-fetch -u alice-site -n 50           # what it said
sudo ln -sfn versions/<older> /var/lib/alice-site/live       # back to the version before, until the next build
```

To take the site down: `sudo systemctl disable --now alice-site.timer`, move `/opt/alice-site/current` and
`/var/lib/alice-site/live` away, and run the deploy again.

## Sync

About every 30 seconds `alice-api` looks at each account and merges its memory in both directions: from the cloud vault
into `accounts/<id>/kasa` and back. Sign-ins go to `accounts/<id>/cliproxy/auths/` and marked keys to `accounts/<id>/.env`.
What it replaces is kept for 30 days in `accounts/<id>/sync/memory-trash/`.

**Notes that tell an agent what to do** (`Kurallar*.md`, `Core.md`, `Soul.md`, `.agents/skills-local/`) go only from one
of the user's PCs to another. Each PC signs them, and a PC takes them from no one else. So a broken-into server can't plant
instructions. `AGENTS.md`, `CLAUDE.md` and `GEMINI.md` never sync.

A PC that signs in sends only its chat list, which the server can't read. Memory and keys follow after the user
said yes to the one question the PC asks (**Should it all work in the cloud too?**), or ticked them in the list behind **Let me choose**. The yes marks every API key of the PC, the ones added later too, except a key that was switched off since. AI account sign-ins aren't part of it: only one ticked in the list goes into the cloud vault, the others stay in the devices vault, which the server can't read. Plugins, hooks, MCP servers and unmarked keys never go.

Unticking a sign-in or a key takes it out of the cloud vault. Unticked notes stay until the user also asks for their deletion
(**Delete the notes that are in the cloud**): then the next pass deletes the account's notes, what the sync kept of
replaced ones, and the memory items of the vault. The PC says so when another PC of the account still sends its notes; they
stay as long as it does. Encrypted backups keep what they have until they expire.

Problems show in the log as `sync for account ... failed`.

## Passkeys

With `[server] public_host` set, people can sign in with a passkey, on the account page. While ALICE in the browser is off there is
also a page of its own, `https://<public_host>/passkeys`.
The Android app makes and uses passkeys itself, through Android's Credential Manager; on a phone that can't, it opens the
account page in the browser. It takes only questions for the name of the server it talks to.
A passkey signs in; it never approves a new device, which an approved device has to do. The one exception is the first
device of an account that was made in a browser.

| Setting | |
|---|---|
| `public_host` | the name passkeys belong to. If it changes, the old ones are useless: sign in another way and add a new one ([A new name](#a-new-name)). |
| `android_cert_sha256` | for passkeys in the Android app: the fingerprint from `python -m alice.app.apk_cert ALICE.apk`. Without it, or with another APK's, the app goes on in the browser |

The calls are `/v1/passkeys` (list), `/register/begin` and `/finish`, `/remove`, `/login/begin` and `/finish`. A question
is valid once and for five minutes, and failures count like a wrong password.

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

## Backups

`alice-backup.timer` runs `/usr/local/sbin/alice-backup` (`scripts/server/alice-backup`) every night at 04:30: a copy
of `/var/lib/alice` (caches and the cores' logs left out), compressed and encrypted with
[age](https://age-encryption.org) to the key in `/etc/alice/backup.identity`, as
`/var/backups/alice/alice-YYYY-MM-DD.tar.zst.age`. A second one on the same day gets the time in its name. age
authenticates what it encrypts, so a damaged or changed file doesn't open. The last 7 days are kept. Run one now with
`sudo systemctl start alice-backup`.

**Save the recovery kit once**, from your own PC, and keep the file off the server (a password manager, a USB stick). The
same line works in PowerShell and in bash:

```bash
ssh my-server "sudo alice-backup kit" > alice-server-kit.txt
```

It holds the two keys a restore on another machine needs: the backups' key, and the server's device key, which is not in
the backups on purpose, so that a backup never carries the key to what is sealed in it. Without the kit a lost machine is
lost with its backups. Whoever has the kit and a backup can read what the server can read. The mail password and the
Google secret are in neither: put them back by hand, or make new ones.

* Every SQLite database (each account's `core.db`, `cloud-chats.sqlite3`, `standing-tasks.db`, the server's
  `accounts.sqlite3`, ...) is copied with SQLite's online backup, a consistent snapshot while the cores write; their
  `-wal`/`-shm`/`-journal` files are not in the archive.
* The copies are made and checked by the user `alice`, through `setpriv` with the one capability that `alice-api` has. Where
  that can't be done no backup is made (exit 2), and it says so.
* A night without a good backup leaves `alice-backup.service` failed, and a line that whoever signs in to the server reads
  (`/etc/motd.d/alice-backup`) until one succeeds. A deploy that can't make one afterwards ends with an error.
* Each new backup is checked before it counts: decrypted, unpacked into a work folder, and every database must pass
  `PRAGMA integrity_check`. A file that can't be unpacked is thrown away and the older backups stay. A damaged database is
  reported (exit 3, and the unit fails), but the backup is kept. `sudo alice-backup verify [FILE]` runs the same check on
  the newest backup (or FILE).

### What people keep in the browser

The nightly run then makes a file for each account's home in ALICE in the browser (`/srv/alice-ws/app.<id>`):
`web-<id>-YYYY-MM-DD.tar.zst.age` in the same folder, encrypted to the same key, checked in the same way, kept for the
same 7 days and copied off the box with the others. Databases are copied with SQLite's online backup while ALICE runs.
Caches, `node_modules` and files that their owner closed to themselves stay out. `sudo alice-backup web` makes them now; an
update of the server doesn't.

What is in a home can be anything, so root neither reads nor unpacks it: that is done by the account's own user id, or by
one that owns nothing, without a network.

| `/etc/alice/backup.conf` | Default | |
|---|---|---|
| `web_account_mb` | `2048` | the most of one account, before compression. Of one with more, only what ALICE keeps (`.alice`: chats, memory, settings) is saved, and the run ends with exit 3 and says whose it was |
| `web_total_mb` | `20480` | the most all these files take here. The oldest go first, never an account's newest |

A run also needs three times `web_account_mb` and 1 GB free on the disk for its work; with less it stops and says so.

To put one account's home back, in place of what is there now:

```bash
sudo alice-backup restore-web /var/backups/alice/web-<id>-2026-12-17.tar.zst.age
```

It unpacks and checks the file first, and only then stops that person's ALICE and changes anything. On a new machine,
restore the server's own data first ([Restore](#restore)), then run this for each account's newest file.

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
`scp my-server:/var/backups/alice/alice-*.tar.zst.age .` from the owner's PC (the files are encrypted; the reading
user needs access to the folder).

### Restore

On a new machine, run the deploy first. Then copy the kit and the backup there, bring the keys back (the ones the deploy
made are set aside) and delete the kit file on the server:

```bash
scp alice-server-kit.txt alice-2026-12-17.tar.zst.age my-server:
ssh my-server
sudo alice-backup load-kit alice-server-kit.txt && rm alice-server-kit.txt
sudo mv alice-2026-12-17.tar.zst.age /var/backups/alice/
```

On the same machine skip that. Then:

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

**A restore brings back accounts that were deleted after the backup was made.** Delete them again: compare
`alice server list` with the folder names in `/var/lib/alice.before-restore-*/accounts-removed/`, if you still have it, and
run `alice server remove <id>` for each. Backups older than 7 days are gone, so a deleted account is out of all of them a
week later (`keep_days` where you keep copies elsewhere).

Once the server works again, delete `/var/lib/alice.before-restore-*`. The cloud workspaces (`/srv/alice-ws/<id>`) are not
in the backups: chat folders are temporary by design. What people keep in the browser is,
[in files of its own](#what-people-keep-in-the-browser).
