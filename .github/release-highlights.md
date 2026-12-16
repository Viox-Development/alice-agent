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

## Highlights

* **ALICE account:** sign up and sign in with a password and TOTP, approve your devices, and reach your PC from the phone and the Android app through the account server. `alice server` runs one headless core per account, and devices sign and encrypt what they send each other (#1063 to #1132).
* **Atelier design language:** Settings, Tasks and This chat are rewritten on shared tokens and components for desktop and phone, with motion of their own on every page (#1096, #1107, #1139, #1141).
* **Settings do much more:** turn tools, MCP servers, skills and subagents on and off, add MCP servers, test a model key before saving it, see the week's usage with quotas, and undo a delete (#1159 to #1176). The phone now has every Settings page of the computer (#1174).
* **ALICE knows itself:** it knows what it is and where it runs, foundation tools come preloaded, tool descriptions say when to use them, tasks pick their own setup, and KAIROS is rebuilt (#1180, #1182, #1061, #1111).
* **Lighter and faster:** idle memory is given back (#1181), static files are gzipped and cached (#1029, #1079), and the phone draws a streaming reply once a frame (#1038).
* **Phone:** permission mode, model and effort are shared with the PC, new Create and computer screens, and files can be attached to messages (#1060, #1035, #1040, #1070).
