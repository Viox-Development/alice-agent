# Phone

English · [Türkçe](tr/phone.md)

With the Android app you talk to the ALICE on your computer, see what she is doing, approve things and get her
notifications. There is no iPhone app; the same page also opens in a phone's browser, with fewer functions.

## Connect it

1. On the computer: Settings → Connections → **Phone and devices** → switch on **ALICE on your phone**. A QR code
   appears.
2. Download [`ALICE.apk`](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE.apk) on the
   phone and open it. Android asks once whether it may install apps from there.
3. In the app, press **Scan the QR code**.

Phone and computer must be on the same Wi-Fi for this. The code holds the key to your ALICE, so don't show it to others.
**New key** makes the old one useless.

## What is in the app

| | |
|---|---|
| **ALICE** | the same chats as on the computer, with pictures, files and dictation |
| **Focus** | what waits for you, what is running, what is scheduled |
| **Prism** | documents, pages and pictures she made, and new ones |
| **Computer** | its screen, open windows, temperatures and music; lock, sleep, shut down; [ALICE Live](live.md) |
| **More** | all settings, notes, health, the app itself |

When ALICE needs your approval, you can press **Allow** or **Deny** in the notification without opening the app.

What you write while the computer can't be reached waits on the phone and goes out by itself later. Chats you opened stay
readable.

## Calls

Press ALICE's picture at the top to call her. She can call you too: "call me in half an hour", "call me when it's done".
The phone rings even when it is locked. Interrupt her by tapping the picture, and say goodbye to hang up.

## Away from home

There are two ways to reach ALICE from outside your Wi-Fi.

**An ALICE account.** Sign in with the same account on the computer (Settings → Connections → Phone and devices) and in
the app. The phone then reaches the computer from anywhere, encrypted from end to end. It can also use **the cloud**, a
second ALICE on the server that works while every computer is off. A cloud chat has files, code and the web, but not your
computer. Your notes and sign-ins go to the server only after you press **Upload**, and you see beforehand what goes.

A new device has to be approved on one you already use. Compare the fingerprint both of them show.

**Your own relay.** Without an account, a small program on your own free Cloudflare account can pass the messages on. You
need Node.js:

```bash
npx wrangler login       # once
alice relay deploy
```

Restart ALICE and scan the code again. `alice relay` shows the state, `alice relay off` turns it off.

If you want to run the account server yourself, see [Server](../SERVER.md).

## Updates

The app updates itself from GitHub, also when the computer is off. Look by hand under More → **App**.

## Smartwatch

ALICE can use your heart rate, steps, stress and blood oxygen, for questions such as "how much did I walk today?" and in
the [flight report](sims.md). The watch has to be connected to [Gadgetbridge](https://gadgetbridge.org) on the phone.

- **Every few minutes:** let Gadgetbridge export its database by itself, copy the file to the computer with a program
  such as Syncthing, and write its path in `[watch] export_path`.
- **Live:** an automation app on the phone sends the heart rate to ALICE. `alice phone` shows the address and what to
  send.

`alice watch status` shows how often data arrives.
