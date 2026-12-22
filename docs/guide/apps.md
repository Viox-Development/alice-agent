# Apps

English · [Türkçe](tr/apps.md)

ALICE knows the way around some apps and sites, so "write Ahmet on WhatsApp that I'm coming" just works.

| App | What she can do |
|---|---|
| WhatsApp | send, read, search; on the web or in the desktop app |
| Instagram | messages, profiles, the feed |
| TikTok | search, profiles |
| YouTube | search and play |
| Gmail | write, open the inbox |
| Discord | messages, voice channels, mute |
| Spotify | play, pause, next, playlists |
| Steam | library, store, friends, start a game |

For the web, she uses a browser window of her own that remembers sign-ins: sign in once and it stays. For programs, she
uses their own window. Where there is a [connection](connections.md), she takes that instead, because it is faster.

A message to someone else always asks you first.

## Your own browser

ALICE can also work in the browser you use every day, with your open tabs. It needs her extension:

1. Open the extensions page of Chrome, Edge or Opera and switch on developer mode.
2. Choose **Load unpacked** and pick the folder `alice/extension` in ALICE's install folder.

While it is connected, she uses that browser. Everything else goes on in her own window.

## Teach her another app

Write a recipe in `~/.alice/apps.toml`. It says where the app is and describes each job in a sentence:

```toml
[trello]
kind = "web"
url = "https://trello.com"
keywords = "trello|board"
sends = ["comment"]

[trello.flows]
new_card = "On the open board, add a card named {title} to the list {list}"
comment = "Open the card {title} and write the comment {text}"
```

`kind` is `"web"` with a `url`, `"app"` with an `exe`, or `"protocol"` for a deep link. For a program, add
`target = "desktop"` and `window` with a part of its title. A job in `sends` reaches other people, so it always asks.

A recipe with the name of a built-in one changes only the fields you write. The built-in ones are in
[alice/apps.toml](../../alice/apps.toml).
