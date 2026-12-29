# Phone

English · [Türkçe](tr/phone.md)

With the Android app you talk to the ALICE on your computer, see what she is doing, approve things and get her
notifications. There is no iPhone app; the same page also opens in a phone's browser, with fewer functions.

## Connect it

1. On the computer: Settings → Connections → **Cloud and phone** → switch on **ALICE on your phone**. A QR code
   appears.
2. Download [`ALICE.apk`](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE.apk) on the
   phone and open it. Android asks once whether it may install apps from there.
3. In the app, press **Scan the square on my computer**.

Phone and computer must be on the same Wi-Fi for this. The code holds the key to your ALICE, so don't show it to others.
**New key** makes the old one useless.

On a Wi-Fi network the app first checks that it is talking to your own computer. Only then does it send anything, and
never the key itself. ALICE 0.10.0 and older can't answer that check: if there is no other way to reach her, the app asks
whether this is your computer. After a yes the key does go there, so say it only at home, or update ALICE on the computer.

The connection on your Wi-Fi isn't encrypted. Somebody else on it who listens can read along, and with what they heard
can act in your place there for ten minutes. In a phone's browser that lasts until you make a new key, and a browser can't
check which computer answers. On a network you don't trust, use the account or your relay (below).

## What is in the app

| | |
|---|---|
| **ALICE** | the same chats as on the computer, with pictures, files and dictation |
| **Focus** | what waits for you, what is running, what is scheduled |
| **Prism** | documents, pages and pictures she made, and new ones |
| **Computer** | its screen, open windows, temperatures and music; lock, sleep, shut down; [ALICE Live](live.md) |
| **More** | all settings, notes, health, the app itself |

When ALICE needs your approval, you can press **Allow** or **Deny** in the notification without opening the app. From
Android 12 on, **Allow** needs the phone to be unlocked.

What you write while the computer can't be reached waits on the phone and goes out by itself later. Chats you opened stay
readable.

## Report an answer

The flag under an answer opens **Report this answer**: choose a reason, add a note if you like, and leave the box ticked
if the answer's text should go too. You see what will be sent before you send it. It goes to whoever runs your account
server (in cloud chats and in the browser too); if nobody can get it, ALICE says it wasn't sent.

## Calls

Press ALICE's picture at the top to call her. She can call you too: "call me in half an hour", "call me when it's done".
The phone rings even when it is locked. Interrupt her by tapping the picture, and say goodbye to hang up.

## Away from home

There are two ways to reach ALICE from outside your Wi-Fi.

**An ALICE account.** It also gives you **ALICE in the cloud**: a second ALICE on a server, who answers while every
computer is off.

1. On the computer, click **Cloud** in the sidebar and press **Continue with your account**. Your browser opens. Choose
   Google, or type your mail address and then the code that comes to it. If you have no account yet, the page asks
   once whether to open one. ALICE goes on by herself.
2. Keep the recovery code she shows: save it as a file or write it down. If you lose every device, only this code opens
   what is encrypted in the account.
3. ALICE asks once whether it should all work in the cloud too, and says what would go: your API keys by name and how
   many notes she keeps about you. After **Yes, all of it** the keys and notes you add later go by themselves. The server
   can read what goes, because it has to answer without your computer. **Not now** sends nothing. Your AI accounts are
   not part of that yes: **Let me choose** shows a list where you tick each account, key and the notes yourself, and
   press **Begin**.
4. Your first cloud chat opens. A line over the text box says that it is in the cloud. It goes on with the computer off,
   and it is on your phone too. **New cloud chat** starts another one. The button with the model's name picks the model of
   this chat, on the phone too. What you tell ALICE there goes into the same memory as everywhere else.
5. For the phone, press **Add my phone**. In the app choose **Scan the square on my computer**, then press **Add** on the
   computer.

One mail address is one account, whether you come with Google or with a code. A password or your fingerprint can be
added later under **How you sign in**, and then opens the account you have. In the phone app you add this phone's
fingerprint, face or screen lock there without leaving the app, and sign in with it on the first screen. A phone that
can't do that goes on in the browser.

You can start on the phone as well: **Continue with your account**, without any computer. A model for the cloud comes from
a computer, though, because that is where your AI accounts are.

With the account the phone also reaches your computer itself from anywhere, encrypted from end to end: turn on **Use this
PC from my other devices** on the same page. A cloud chat has files, the web and the
[Google connections you turn on for it](connections.md#google), but not your computer, and commands only
if whoever runs the server allows them for your account. Its dates and times follow the time zone of the
device you last opened your cloud chats on.

**A chat can move.** In a chat's menu press **Continue in the cloud**, for example before you turn the computer off, or
**Continue on this PC** in a cloud chat's menu. Only the conversation moves: its messages, summary, plan and title. Files
stay where they are, and the first message after the move names the ones ALICE worked with. The old chat can then only be
read and has a button to the new one. Moving to the cloud asks first, because the server can read the messages from then
on. While ALICE works in a chat or waits for your answer, it can't move. Her main chat, scenes and task chats stay on the
computer. The computer does the move: on the phone, while the app is connected to it, hold a chat in **Chats** to send it to
the cloud, or open **Cloud chats** there to bring one over.

A computer that was in your account before ALICE asked this gets the question once, at a start or on the **Cloud and
phone** page. What you chose before stays until you answer.

To take something back, press **Choose again** on that page and untick it. A key you untick stays off, also after
**Yes, all of it**; with every key unticked, later ones don't go any more either. Notes that went up before stay on the server
until you tick **Delete the notes that are in the cloud** there. Your computer keeps its own.

A new device always needs a yes from one you already use, so that whoever gets into your mail doesn't get into your
chats. A new computer shows a square: on the phone open your account, press **Add a device** and scan it. If you typed
the code instead, both screens show the account's fingerprint: check that it is the same. Without a device at hand, the recovery code lets it in. Without either, you
can empty the account and start over after a week. **Delete the account** on the same page deletes everything in it.
If someone else asked to empty your account, the page says so, also in a browser, and **Stop it** ends the request.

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

Android decides whether an app may be installed and asks you itself, sometimes twice: once whether to check the file, once
whether to install it. Until you answer, the app says **Waiting for Android's approval** and starts no second update; **Show
again** brings the question back. If you press Cancel, or the phone's own check (such as Play Protect) refuses the version,
nothing changes and the app says which of the two it was.

## Smartwatch

ALICE can use your heart rate, steps, stress and blood oxygen, for questions such as "how much did I walk today?" and in
the [flight report](sims.md). The watch has to be connected to [Gadgetbridge](https://gadgetbridge.org) on the phone.

- **Every few minutes:** let Gadgetbridge export its database by itself, copy the file to the computer with a program
  such as Syncthing, and write its path in `[watch] export_path`.
- **Live:** an automation app on the phone sends the heart rate to ALICE. `alice phone` shows the address and what to
  send.

`alice watch status` shows how often data arrives.
