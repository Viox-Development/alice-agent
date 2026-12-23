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

* **You run your own account server:** update it and all your PCs to 0.9.0 at the same time. The update makes a backup first and goes back by itself if the new version isn't well ([how](https://github.com/Viox-Development/alice-agent/blob/main/docs/SERVER.md#update)).
* **Names have changed:** the app is now called ALICE Lumière. Everything is now ALICE, Channels are Scenes, Tasks are Focus and Create is Prism. Your chats, tasks and settings stay as they are.
* **On Windows ALICE now has a mouse of her own.** To let her use yours for everything again, turn off "A mouse and keyboard of her own" in Settings → ALICE → Computer control.

## ✨ Highlights

* **A new interface:** every page, icon and drawing on the desktop and the phone is ALICE's own now. Layout and colours stay. Focus sorts your tasks by what they need: waiting for you, working, ready to look at. Prism, where you ask for a document, a web page or a chart, has a new page (#1764).
* **ALICE Live does what she says:** she clicks the point she sees, looks whether something changed, and holds "done" against everything you asked for. Plain commands like "scroll down" or "next tab" run at once, without asking a model. "Go on until I say stop" goes on until you say stop (#1620, #1724, #1757, #1761).
* **A mouse and a keyboard of her own (Windows):** she works in one window while you go on in another. For a few steps, such as dragging a file or most games, she borrows yours for a moment (#1771).
* **Say "dur" or just start talking:** she hears you while she speaks and goes quiet when you begin. "Dur" ends the answer and the step she is doing (#1639, #1645, #1678).
* **She draws and writes on your screen:** whole pictures in Paint or on a whiteboard, and circles, arrows and notes beside her pointer when she shows you something (#1664, #1673, #1750).
* **One live model for everything (off until you turn it on):** a single Gemini Live model hears you, watches the screen and clicks. "Hey Alice" and the Live bar can also be one ALICE (#1591, #1647).
* **Attach nearly any file:** PDF, Word, Excel, PowerPoint, archives, sound and more, up to 20 with one message, in chats, cloud chats and the Live bar (#1727, #1729, #1733).
* **Write down what the computer plays:** "write this video down" or "what is he saying?" works on Windows and Linux (#1688).
* **The cloud is easier to reach:** a Cloud row in the sidebar opens the browser to sign in, you choose what the cloud may use, and the phone joins by scanning a code. ALICE's own server takes new accounts by invitation for now (#1772, #1776).
* **ALICE in a browser, for people who run a server:** the same app at an address of yours, with nothing to install. Each account runs in its own container. It is off until the server's owner turns it on (#1778, #1780).
* **Models:** one written order for each job that you can change in Settings → Models, instead of scores and daily measurements. New models appear in the lists by themselves (#1658, #1698, #1757).
* **Smaller things you will notice:** Ctrl + and Ctrl - make the whole interface bigger or smaller again, menus open inside the window, and the guides are rewritten in English and Turkish (#1611, #1625, #1757).

## Good to know

* The Windows and macOS files aren't signed, so your system warns you before the first start. On a Mac, [these steps](https://github.com/Viox-Development/alice-agent/blob/main/docs/guide/install.md#macos) open the app.
* With two monitors, ALICE Live sees the one with the window in front (#1744).
