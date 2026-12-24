# What works on which system

English · [Türkçe](tr/platforms.md)

ALICE is written on Windows, where everything works. Linux is used daily. On macOS the tests run for every release, but
fewer people use it there, so expect rough edges, voice above all.

| | Windows | Linux | macOS |
|---|---|---|---|
| Chats, coding, web, memory, projects | yes | yes | yes |
| ALICE's own browser | yes | yes | yes |
| Finding buttons and fields in programs | yes | yes, needs AT-SPI | yes, needs Accessibility |
| Mouse and keyboard, ALICE Live | yes | yes on X11 | yes, needs Accessibility |
| Background mode in ALICE Live | yes | X11 only | yes, fewer actions |
| A mouse and keyboard of her own | yes | X11, in Background mode | in Background mode: keys, buttons and fields |
| Voice and "Hey Alice" | yes | yes | not tested ([#549](https://github.com/Viox-Development/alice-agent/issues/549)) |
| Global shortcuts | yes | X11; on Wayland see below | yes, needs Accessibility |
| On-screen layer (HUD) | yes | X11 with a compositor | yes |
| Screen text timeline: recording | yes | no | no |
| Command sandbox | yes | needs bubblewrap | yes |
| Do Not Disturb during a game | yes | no | no |
| DCS and War Thunder | yes | no ([#550](https://github.com/Viox-Development/alice-agent/issues/550)) | no |

## Linux

- **Finding buttons and fields:** `sudo apt install python3-gi gir1.2-atspi-2.0`. For reading text from the screen,
  install `tesseract-ocr`.
- **Sandbox:** `sudo apt install bubblewrap`.
- **A mouse of her own** in Background mode needs an X server with XInput 2 and the `xkbcomp` program. Every desktop on
  X11 comes with both.
- **Wayland** doesn't let a program listen for global shortcuts or see which window is in front. Bind a shortcut of your
  desktop to `alice quick --open` for the [quick bar](quick-bar.md). For ALICE Live, use an X11 session.
  There is only one mouse and one keyboard on Wayland, so ALICE can't work beside you there.

## macOS

ALICE needs **Accessibility**, **Screen Recording** and **Microphone** in System Settings, Privacy & Security. Give them
to the program that starts her, usually your terminal. For reading text from the screen: `brew install tesseract`.

## Games

- A game shows ALICE no buttons or fields, so she works there from screenshots, which is slower.
- A game in exclusive full screen hides the on-screen layer. Choose borderless window in the game's settings.

`alice doctor --computer-use` checks what screen work needs on your system and says where to turn it on.
