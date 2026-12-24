# Voice

English · [Türkçe](tr/voice.md)

Talk to ALICE from anywhere in the room. She listens in the background, answers aloud, and does what you ask.

## Turn it on

1. Install the **Voice** feature: Settings → System → Core → **Manage features**.
2. Settings → ALICE → Voice → switch on **Talk with "Hey Alice"**.
3. Try the **Microphone test** on the same page.

In a terminal, `alice voice on` does the same and `alice voice status` shows what is ready.

## Talk

- **Say "Hey Alice"** and what you want, in one go or after a breath.
- **Or hold Scroll Lock** and speak. You can choose another key. A Mac has no Scroll Lock, so choose one there first.
- **Go on** without "Hey Alice" for a few seconds after she answers.
- **Interrupt her** whenever you like. She goes quiet and listens.

If she needs your approval, she asks aloud and waits for your "yes".

She speaks the language of the app. To change only her speech, set `[voice] language` to `"en"` or `"tr"`.

### Stop

Say "stop", "be quiet" or "thanks", alone or with her name. She stops talking, and the conversation ends. A job she is
doing goes on; to stop that too, press Esc twice.

"Turn the music down" is a request, not a stop.

## Let her know your voice

By default anyone can wake her. With a **voiceprint** she answers only you:

Settings → ALICE → Voice → **Enroll my voice**. You read six sentences, which takes a minute. The print stays on your
computer, and you can delete it on the same page.

In a voice call (Discord, Zoom, Teams, WhatsApp) or a game, "Alice" must be the first word, so that talking about her
doesn't wake her. With `[voice] social_mode = "ptt"` only the key works there.

## Choose her voice

Settings → ALICE → Voice → **Voices** plays each one with **Listen** and keeps the one you **Choose**. It needs a Gemini
key.

From the terminal you can compare them side by side, or make one from a sample:

| Command | |
|---|---|
| `alice voice audition` | hear the voices next to each other |
| `alice voice use gemini:Aoede` | take one |
| `alice voice install-local` | a voice made on your own computer |
| `alice voice say "Good morning"` | try it |

With an `ELEVENLABS_API_KEY` and a voice in `[voice] tts_eleven`, she uses that one first. Without any key she speaks
with a free Microsoft voice.

## Two ways to talk

**Live** (the default) is a real conversation: your voice goes straight to a voice model and it answers in its own voice.

**Classic** writes down what you said, asks a model, and reads the answer aloud. ALICE switches to it by herself when
Live isn't available. To always use it: `[voice] mode = "classic"`.

Live can use two services, chosen with `[voice] live_backend`:

| | Needs | |
|---|---|---|
| `"chatgpt"` | a [ChatGPT subscription sign-in](keys.md#subscriptions) | sounds the most natural |
| `"gemini"` | a Gemini key, a free one is enough | |
| `"auto"` | either | ChatGPT first, then Gemini |

The voice model is quick but knows less. For questions that need thinking, for research and for work, it asks ALICE's
main model and tells you the answer.

A single model that hears you **and** works on the screen is described in [ALICE Live](live.md#one-live-model).

## When she mishears

Add names she gets wrong to **Names to spell right** on the Voice page.

Speech recognition uses Groq when there is a key, and otherwise a Whisper model on your computer. "Hey Alice" itself is
recognized on your computer. For a short sentence in which it heard no name, Groq is asked once as a second ear.

## What it keeps

`~/.alice/voice.log` holds what was heard and answered, as text. The sound itself is not saved.

## More settings

| Setting | Default | |
|---|---|---|
| `[voice] follow_up` | `5` | seconds you can go on without "Hey Alice" |
| `[voice] end_silence` | `0.5` | how long a silence ends your sentence |
| `[voice] barge_in` | `true` | whether you can interrupt her |
| `[voice] volume` | `1.0` | how loud she speaks |

The rest is in [the settings reference](../reference/config.md#voice). After a change, restart the core.

`alice voice latency` shows how long she takes to answer and where the time goes. For developers, the voice log format is
in [VOICE-LOG](../VOICE-LOG.md).
