# Install

English · [Türkçe](tr/install.md)

The app is called ALICE Lumière. The installer, the icon and the window still say ALICE.

## Windows

1. Download `ALICE-Setup.exe` from the
   [latest release](https://github.com/Viox-Development/alice-agent/releases/latest).
2. Run it. It needs no admin rights and brings its own Python.
3. ALICE opens on a short [setup](#first-start).

Later, open her from the desktop, or press the Windows key and type "ALICE".

## Linux

You need Python 3.11 or newer and Git. Then run:

```bash
curl -fsSL https://raw.githubusercontent.com/Viox-Development/alice-agent/main/install.sh | bash
```

If a system package is missing, the script prints the one command that installs it and stops. Run that, then the line
above again. ALICE goes to `~/.local/share/alice`, the `alice` command to `~/.local/bin`, and an entry to your
application menu.

Without a terminal: download `ALICE-x86_64.AppImage` from the
[latest release](https://github.com/Viox-Development/alice-agent/releases/latest), make it executable and open it. It
runs the same install once; after that you open ALICE from the menu and can delete the file.

## macOS

Install Python 3.11 or newer and Git first, for example with `brew install python git`. Then run the same line as on
Linux and start ALICE with `alice app`.

When macOS asks, allow your terminal these three in System Settings, Privacy & Security:

- **Accessibility** for the mouse, the keyboard and global shortcuts
- **Screen Recording** for screenshots
- **Microphone** for voice

Some releases also carry `ALICE-macOS.dmg`. Drag ALICE to Applications and open it with a right-click and **Open**,
because the app is not signed by Apple. On macOS 15 and later, try to open it once, then press **Open Anyway** in
System Settings, Privacy & Security.

## First start

A short setup walks you through this. Every step except the language can be skipped, and all of it is in Settings later.

1. **Language**: English or Turkish.
2. **Connect a model**: sign in with a subscription you have, or paste a free API key. See
   [Connect a model](keys.md).
3. **Pick what ALICE can do**: see the table below. Only what you pick is downloaded.
4. **ALICE account** (optional): for using ALICE from your phone while the computer is off.

## Optional features

| Feature | What it adds | Download |
|---|---|---|
| Voice | "Hey Alice", hold to talk, spoken replies | about 150 MB |
| Computer control | screenshots, mouse and keyboard, program windows | about 40 MB |
| Browser automation | ALICE's own browser window | about 60 MB |
| Background core | rules, scheduled tasks, notifications, starting with the computer | about 5 MB |
| Phone app | your Android phone on the same Wi-Fi | about 5 MB |

Voice and the phone app need the background core, so picking them picks it too. To add or remove one later: Settings →
System → Core → **Manage features**.

## From source

For developing ALICE, or if you like to have the code at hand:

```bash
git clone https://github.com/Viox-Development/alice-agent
cd alice-agent
bash install.sh
```

On Windows the last line is `powershell -ExecutionPolicy Bypass -File install.ps1`. It installs Python and Git with
winget if they are missing.

| Option | What it does |
|---|---|
| `bash install.sh --all`, `install.ps1 -All` | installs every optional feature, without the setup |
| `bash install.sh --dir <folder>` | installs into another folder |
| `bash install.sh --no-shortcut` | adds no menu entry |
| `ALICE_REF=v0.8.0` before `bash` | installs that release or branch |

### With pip

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .\.venv\Scripts\activate
pip install -e ".[all]"
alice init
alice app
```

`all` can be replaced by the parts you want, for example `".[app,core,voice]"`:

| Part | For |
|---|---|
| `app` | ALICE's own window; without it she opens in Edge or Chrome |
| `computer` | screenshots, mouse, keyboard, clipboard, windows |
| `browser` | the browser she controls |
| `core` | the tray icon |
| `voice` | microphone, speech recognition on this computer, voices |
| `voice-local` | a wake word model you trained yourself |
| `home` | Samsung TVs and the phone connection |
| `timeline` | encryption for the screen text timeline on Linux and macOS |
| `claude` | the official Claude API |
| `dev` | tests and lint |

A command that needs a missing part names it.

## Check the install

```bash
alice doctor
```

It tries every model, key and part, and says what to do about what doesn't work. More in
[Troubleshooting](troubleshooting.md).

## Uninstall

- **Windows:** Settings, Apps, ALICE, Uninstall.
- **Linux and macOS:** run `alice core uninstall`, then delete `~/.local/share/alice` and `~/.local/bin/alice`.

Your chats, memory and keys are in `~/.alice` and stay until you delete that folder yourself.
