<!--
Highlights for the next release. Whatever you write below this comment is put above "## Changes" in the release
draft on every push to main, so merges no longer wipe it (#1032).

How to use it:
* Write the highlights here in a pull request before you publish the release, e.g.

  ## Highlights

  * **Auto mode:** ALICE runs safe tools without asking.
  * **Notifications:** desktop and Android alerts when a background task finishes.

* After merging, check the draft on the Releases page, then publish.
* No need to empty this file afterwards: once the release is published, the draft ignores highlights that were
  written before it. The next release's highlights replace them here.

Comments like this one are never shown in the notes.
-->

## ⚠️ Before you update

* **You run your own account server:** update it and all your PCs to 0.10.0 at the same time. The update makes a backup first and goes back by itself if the new version isn't well ([how](https://github.com/Viox-Development/alice-agent/blob/main/docs/SERVER.md#update)).
* **ALICE's window rests (Windows):** after 10 minutes in the taskbar it gives its memory back and takes about a second to come up again. With something unsent, running or waiting for an answer in it, it stays. `window_idle_close = 0` under `[resources]` in `config.toml` turns this off.

## ✨ Highlights

* **ALICE Live hits what she aims at:** she sees every step at full size, finds small icons that have no name, and notices when she is done instead of pressing again. When the voice you use can't see the screen, a Claude or ChatGPT account you have connected looks for her (#1913, #1915, #1917).
* **A new, small Live bar:** one dark line with one button. Everything else is behind ALICE's picture. Drag it from anywhere with the right mouse button (#1920, #1921).
* **She remembers a long talk:** what you said earlier stays with her when Google drops the beginning of a conversation. Her pointer stays on the screen, and moving your own mouse no longer stops her while she works with hers (#1919).
* **Long jobs on the screen as a stream of commands (off until you turn it on):** forms, tables and menus are done line by line as the model writes. In our trials with a real mouse, 17 of 22 jobs were finished with it and 12 of 21 without. Turn on **Flowing screen work** in Settings → ALICE → Computer control. It uses the model account you have connected (#1922, #1923).
* **Much less memory:** the part that always runs went from 526 to 250 MB on our test PC, and it no longer keeps a processor core busy after a game (#1922, #1924).
* **Working beside you in more places:** ALICE has a mouse and keyboard of her own on Linux with X11, works in windows behind yours on macOS, and her own hand works in Firefox on Windows too. On Wayland there is only one mouse, so it isn't possible there (#1849, #1857, #1860, #1861).
* **Move a chat between the PC and the cloud:** the conversation moves, the files stay. Cloud chats can have ALICE's memory, a model of their own, and the Gmail, Calendar and Drive you switch on (#1791, #1833, #1856).
* **Deep research:** `/deep-research` sends up to 40 agents to search, check the claims against each other and answer with sources. It takes some minutes and a lot of tokens (#1910).
* **She asks when it matters:** before every click that can't be undone, and less often before harmless ones. She keeps the limits you set (#1910).
* **Connections:** MCP servers can be added by address and signed in to in the browser. The Google setup makes sign-ins that last, and Gmail, Calendar, Drive, Docs and Sheets go through Google's own servers for agents (#1910).
* **On the phone:** passkeys work in the app itself, answers from your PC arrive live, and a notification comes although the app was just closed (#1843, #1844, #1847, #1851).
* **Smaller things you will notice:** her own reports are shown and no longer read aloud, the bar's microphone stays open between sentences, an empty Gemini key is skipped for the next one, `/verify` tries a change out, `/writing-style` learns how you write, and War Thunder's flight data arrives on Linux (#1841, #1910, #1914, #1916, #1918).

## Good to know

* **Free Gemini keys:** Google may use what you say and what is on your screen to improve its products, and people may look at it. Don't use ALICE Live with one while passwords, bank pages or private messages are open.
* The Windows and macOS files aren't signed, so your system warns you before the first start. On a Mac, [these steps](https://github.com/Viox-Development/alice-agent/blob/main/docs/guide/install.md#macos) open the app.
