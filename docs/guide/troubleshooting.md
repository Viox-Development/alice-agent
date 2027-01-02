# Troubleshooting

English · [Türkçe](tr/troubleshooting.md)

Start with this. It finds most problems and says what to do:

```bash
alice doctor
```

The same list is in the app: Settings → System → **Health**, with the problems at the top.

## ALICE doesn't answer

- **"No model" or every model fails.** You need at least one working key or sign-in: [Connect a model](keys.md).
- **She stops with a limit message.** The free amount of that provider is used up. Wait for the time she names, or add a
  second provider.
- **A model you picked by hand stops the chat.** A picked model is used alone. Choose **Automatic** in the model menu, or
  set `[agent] pinned_fallback = true` so that she goes on with another one.
- **Gemini says "Set up billing".** That is Google's way of saying that today's free amount is gone.

## She can't click or type

```bash
alice doctor --computer-use
```

- The **Computer control** feature must be installed: Settings → System → Core → **Manage features**.
- Settings → ALICE → Computer control → **Let ALICE use the mouse and keyboard** must be on.
- Programs that run as administrator ignore her on Windows, unless she runs that way too.
- On macOS and Linux, look at [the permissions and packages](platforms.md).

## "Hey Alice" does nothing

1. `alice voice status` shows what is missing.
2. The background core must run: Settings → System → Core.
3. Settings → ALICE → Voice has a **Microphone test**. If it hears nothing, choose the right microphone in your system's
   sound settings.
4. While ALICE Live's microphone is on or a call is open, only that one listens.
5. In a voice call or a game, "Alice" must come first in the sentence.

If she doesn't know your voice after you recorded a voiceprint, record it again in a quiet moment, or lower
`[voice] speaker_threshold` a little.

## The phone doesn't connect

- The phone and the computer must be on the same Wi-Fi, and ALICE must be running.
- Windows asks once whether ALICE may use the network. Allow private networks.
- Scan the code again after **New key**.
- Away from home you need the [ALICE account or the relay](phone.md#away-from-home).

## A shortcut doesn't work

Another program may have taken it. Choose a different one in Settings → ALICE → Shortcuts, or for ALICE Live in Settings
→ ALICE → Computer control, then restart the core.

## A change in the settings does nothing

The voice, the on-screen layer, the quick bar, the timeline and the shortcuts read their settings when the core starts.
Restart it in Settings → System → Core.

## The window doesn't open

- `alice app` in a terminal shows the reason.
- `alice app --standalone` opens the app without the core.
- `alice app --window none` prints the address, which you can open in any browser on the same computer.

## ALICE says a file is damaged

After a power cut or a full disk a file that ALICE keeps for you can be damaged: scheduled tasks, rules, wake-ups, watches,
notes, chat names and pins, notes for apps, feeds, kneeboard notes, or what Undo needs in a chat. ALICE then:

- copies it first, next to the original in `~/.alice`, for example `tasks.damaged-20270102-093000.json`. She never deletes
  that copy;
- goes on with the entries that could still be read, or begins a new list when there are none;
- tells you once which file it was and where the copy is. Settings → Automations → **Rules and tasks** and `alice doctor`
  show it as long as the copy is there.

Look at the list, and add what is missing. Delete the copy when you don't need it any more.

A chat is kept in the same way. It goes on with the messages before the damage, and a line in the chat says so and where the
copy is (`sessions/….json.damaged-…` in `~/.alice`). If its permission mode was lost too, ALICE asks before she acts there until you pick one. When you
delete the chat or empty it, its copies go too.

Two files guard something. When one of them is damaged, what is missing counts as no:

- **The limits of the tools ALICE wrote** (`selftools.json`): a tool whose limits are lost asks before every use, and one that
  was switched off is there again, asking. To give it limits again, let ALICE remove the tool and write it anew.
- **What may go to the cloud** (`sync/logins-prefs.json`): no key goes there that isn't switched on by name, a key that is there
  already stays as it is, and a new sign-in stays on your own devices. Choose again in Settings → Connections → **Cloud and
  phone**.

What you delete, such as a note or a chat, goes from the damaged copies too.

If a file only can't be opened at the moment, because another program holds it, ALICE changes nothing and tries again.

## Logs

They are in `~/.alice` and stay on your computer.

| File | What is in it |
|---|---|
| `core.log` | the background core |
| `app.log` | the app window |
| `voice.log` | what "Hey Alice" heard and did |
| `logs/providers.log` | requests to models and their errors |
| `logs/voice-timing.log` | how long each step of a request took; no words |

## Report a bug

Open an [issue](https://github.com/Viox-Development/alice-agent/issues/new/choose) and paste the output of
`alice doctor --json`. It has no keys in it. Look through a log before you share it: `voice.log` holds what you said.
