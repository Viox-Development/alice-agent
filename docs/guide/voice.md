# Voice

Written from the "Ses" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and checked against
`alice/voice/` and the `[voice]` defaults in `alice/config.py`. The Turkish section predates `social_mode = "ptt"`;
this page describes it. ALICE speaks the speech language, `[voice] language`: `"auto"` (the default) follows the
interface language (`[ui] language`), or set a code such as `"tr"` or `"en"`. The spoken examples below are Turkish
with their meaning; the hush and closing words are recognized in English too ("shut up", "be quiet", "stop", "thanks").

ALICE's voice and ears. Install the packages first:

```powershell
pip install -e ".[voice]"          # microphone, playback, push-to-talk, speech detection, local Whisper ("Hey Alice"),
                                   # the voiceprint (sherpa-onnx) and the free Edge voice
alice voice status                 # shows what is ready
```

## 1. Choose a voice (audition)

The candidate voices read the same sentences in five tones (calm, happy, serious, urgent, playful) and the
results open side by side in the browser:

```powershell
alice voice audition                                   # Gemini voices (needs GEMINI_API_KEY)
alice voice audition --local chatterbox               # the local engine too (Chatterbox: alice voice install-local)
alice voice use gemini:Aoede                           # pick the one you like (sets [voice] tts_cloud)
alice voice library                                    # build the emotion library with this voice
alice voice say "Bingo yakıt, eve dön." --emotion urgent
alice voice models                                     # Gemini voice models on your account (uses no quota)
alice voice install-local                              # installs Chatterbox in its own environment (~/.alice/tts-venv)
```

In the app, **Settings → ALICE → Voice → Voices** lists the Gemini voices: **Listen** plays a sample (needs a Gemini
key), **Choose** sets the voice for both live conversation (`live_voice`) and spoken answers (`tts_cloud`); it applies
from the next "Hey Alice".

Local engines clone the voice from the recordings in the emotion library, so whether ALICE speaks from the cloud
(while DCS is open) or from your computer, it sounds the same. In flight mode ALICE doesn't touch the graphics card:
the cloud first, and a local engine on the CPU only as a last resort.

Which voice speaks, in order:

- **ElevenLabs** first, when both `ELEVENLABS_API_KEY` and a voice id in `[voice] tts_eleven` are set (in flight
  too; it doesn't use the graphics card).
- Then the cloud voice (`tts_cloud`, Gemini) and the local engine (`tts_local`), in the order `[voice] prefer` says
  (`"cloud"` by default).
- If those fail (quota, error, hang), the free, keyless Microsoft Edge voice (`tts_edge = "auto"`: the voice of the
  speech language; empty turns it off).

## 2. Talk

```powershell
alice voice           # voice assistant: push-to-talk (Scroll Lock) and "Hey Alice"  (--ptt <key>, --no-wake)
alice voice test      # try the microphone
alice voice on        # start with the core; starts the core if it isn't running (turn off: alice voice off)
```

In the app the same switch is **Settings → ALICE → Voice → Talking → Talk with "Hey Alice"**; that page also shows
whether a microphone was found and which speech recognition is ready, and has a microphone test.

- **Push-to-talk:** hold the key, speak, release. The key is `[voice] ptt_key` (Settings → ALICE → Voice → Keys and
  volume in the app; the voice takes it when the core starts again). The same section sets the follow-up window and
  the speech and alert volumes (`volume`, `alert_volume`).
- **"Hey Alice":** hands-free. If you give it a model you trained with
  [openWakeWord](https://github.com/dscripka/openWakeWord) (`wake_model`), it listens fully locally. Otherwise, when
  speech is detected, the start of the sentence is transcribed with a small Whisper model on your computer
  (faster-whisper: `[voice] wake_local_gpu = "small"` on a graphics card, `wake_local = "base"` on the processor) to
  check whether it starts with "Hey Alice". A sentence without the wake word isn't sent to the cloud, with one
  exception: when the local model hears no "Alice" in a short sentence (3 seconds or less), Groq is asked once as a
  second ear (and ElevenLabs Scribe, if you have a key and it sounds like "Alice"). Without faster-whisper every
  sentence is sent to Groq. `alice voice on` turns voice on and starts the background core.
- After ALICE answers you can keep talking without "Hey Alice" for up to 5 seconds (`follow_up`; the app offers
  off, 3 or 5 seconds). The time counts from when ALICE goes quiet, and it is the moment you start speaking that
  matters: a sentence started at second 5 is taken, one started at second 6 isn't (so remarks to the people around
  you aren't taken as commands). Live conversation works the same way: the session closes after 5 seconds of silence
  (`live_idle`).
- **"Alice sus"** (Alice, hush) stops the conversation, closes the follow-up window and takes nothing as a command
  until you say "Alice" again; the name must then be at the start of the sentence. Push-to-talk always works. Natural
  Turkish forms are recognized ("sus be", "susar mısın", "şşt", "yeter", "kes", "dur", "sessiz ol", "kapa
  çeneni"...). Closing phrases like "tamam teşekkürler", "sağ ol" or "iyi geceler" end the talk too, but not the work:
  a job that runs goes on, and ALICE says when it is done. The
  whole sentence must be a hush: "pastayı ikiye kes" (cut the cake in two) or "sus diye bağırdı" (he shouted
  "hush") doesn't silence ALICE. In live conversation a strong word like "sus" also works at the end of a sentence;
  everyday words like "yeter", "kes", "dur" only alone or with the name ("Alice yeter"). "Müziğin sesini kıs" (turn the
  music down) and "Discord'u sessize al" (mute Discord) are requests. Her voice stops at the first word, the
  conversation only when nothing follows it: "Dur, onu değil ötekini aç" (stop, open the other one) is heard to the end.
- You can say "Hey Alice", take a breath and go on: what you say while your first words are checked for the name is not
  lost.
- Hold the push-to-talk key during a live conversation to say something into it past the noise filter; ALICE waits.
- If the live connection drops before your request was answered, the request goes over the normal voice path, or ALICE
  asks you to say it again. What was already done is not done twice. What goes wrong with the microphone, the live voice
  or the speakers is shown as a notification.
- A TV or people talking in the room: ALICE waits for them for 2.5 s at most and then goes on speaking, and a live
  conversation in which nothing was for ALICE closes after 30 s.
- You can talk over ALICE, whatever you say: it listens while it speaks and goes quiet about 0.2 s after you start, in
  live conversation and on the classic path. If it was nothing (a cough, with an enrolled voiceprint somebody else), it
  goes on where it stopped. A step on the screen that is running waits too. "Dur" and the like end the answer, the step
  and the conversation; in live conversation the local Whisper also listens for such a short word, so it doesn't depend
  on the service. `barge_in = false` turns this off; on Discord and in a game only "Alice" cuts in.
- While the ALICE Live bar's microphone is on, or a phone call is open, "Hey Alice" hears nothing: the words are for the one
  you opened. A stop said to any of the three stops all of them ([ALICE Live](live.md)).
- With speakers, ALICE doesn't take its own voice for yours: it compares what the microphone hears with what it plays.
  It needs about a second of its own voice after a start to learn how your speakers sound in the room; until then the
  ChatGPT voice can only be cut off with an enrolled voiceprint. If the speakers are much louder at the microphone than
  you are, it may miss you: turn them down or use headphones. voice.log says how fast it went quiet ("a voice over
  ALICE's, quiet 150 ms after it began"). `[voice] live_realtime_echo_guard = false` leaves all of this to ChatGPT.
- It doesn't wait for the whole answer; it speaks as soon as the first sentence is ready. If a tool will run, it
  first says it is looking. It doesn't read out code or long paths; it says it put them on the screen.
- When something needs approval, it asks by voice and does it if you say "evet" (yes).
- Speech recognition: the `[voice] stt` chain, Groq's `whisper-large-v3-turbo` (GROQ_API_KEY) first, with
  `faster-whisper` on your computer (`local:large-v3-turbo`, `stt_cpu_model = "small"` on the processor) as a
  fallback. With `ELEVENLABS_API_KEY`, ElevenLabs Scribe (`stt_eleven`) is used only as the second ear for the wake
  word, not for every sentence.
- Names: GPT, OpenAI, Claude, YouTube and other common names are given to the recognizer as hints, and known
  mishearings are corrected ("Chat GPD" becomes "ChatGPT", "GPD-6.3" becomes "GPT-6.3"). Add your own names, such as
  a model name, in Settings → Voice → Names to spell right (`[voice] stt_hints`). The app's microphone and ALICE Live
  use them at once. With "Hey Alice" they go to the ElevenLabs second ear only (the Whisper hint there stays short so
  noise can't echo it), after the core restarts.
- When Groq's limit is reached (its daily 100 requests on the free tier), Groq is left alone until the time it gives,
  and Scribe stands in before the local model, which is loaded in the background meanwhile so it isn't a cold start
  (`stt_eleven_fallback = true`; needs `ELEVENLABS_API_KEY`). For "Hey Alice" Scribe stands in only when the local
  wake gate (faster-whisper) is there, so sentences that weren't meant for ALICE don't use up its credits.
- `[voice] end_silence = 0.5` is the silence (seconds) after which your sentence counts as finished.

## Intelligence in voice conversations

The live voice model is very fast but weak at knowledge and reasoning. So:

- The live model has a `think` tool. When asked for information, an explanation, advice, a calculation, code, a plan
  or something current, it hands the question to ALICE's brain model (the brain chain). The brain searches the web,
  memory and projects if needed and returns a short spoken answer, which the live model says in its own voice.
  Greetings, the time and commands like open/close/play stay on the fast path. Turn it off with
  `[voice] live_think = false`. `live_think_models` sets think's models (empty: the fast models measured for voice,
  then the brain chain); after `live_think_wait = 12` seconds ALICE says it is still working and tells the result
  when it is done.
- The last 30 minutes of conversation (voice, live or typed) go into each new live session as "Recent conversation"
  (`live_history_minutes`), so "open it" and "go on" work.
- On the regular voice path used without Live (transcribe, model, speech), questions that need thinking ("why",
  "how", "explain", "compare", "make a plan") go to the brain model instead of the fastest one; commands stay on the
  fast model (`smart_route`).
- Your project names and the names in memory (people, games), together with `[voice] vocab`, Start menu programs and
  browser bookmarks, are added to the speech recognition hints, so names inside Turkish sentences get garbled less.

## Live conversation backends

With `[voice] mode = "live"` (the default), speech-to-speech conversation after "Hey Alice" can run on two backends;
`mode = "classic"` always uses the regular voice path (transcribe → model → speech).

- **ChatGPT Realtime (default):** uses the OpenAI Realtime compatible `/v1/realtime` endpoint with your ChatGPT
  (Codex) account through the local Claude Code proxy (CLIProxyAPI). This sounds the most natural: the microphone
  streams as 24 kHz PCM, the model answers when you stop, and ALICE's tools run through function calling (with the
  same permission and approval path). The desktop app starts the installed proxy when it opens (`[cliproxy]
  auto_start`). If the proxy isn't installed or has no client key, ALICE uses Gemini Live instead.
  - **Weak voice model, strong brain:** the live model hands information, planning, code and tool work to ALICE's
    strong model with the `think` tool, then tells the user the strong model's answer (or its question).
  - `[voice] live_backend = "auto" | "chatgpt" | "gemini"` (auto: ChatGPT first, then Gemini). With auto, when the
    Claude Code proxy is installed but doesn't answer, ALICE starts it and tries ChatGPT again; if it still doesn't
    answer, that conversation goes to Gemini Live and the next one tries ChatGPT again.
  - `[voice] live_realtime_model = "gpt-realtime-2.1"`, `live_realtime_voice = "marin"`.
  - Fast tools the live model calls itself are listed in `live_realtime_tools` (YouTube, media, windows, weather,
    notes, time, Spotify, memory); clicks on the screen go to `on_screen`, everything else goes through `think`. A
    prepared session is kept waiting (`live_realtime_prewarm`, `live_realtime_keep_warm`) so "Alice" doesn't wait for
    the connection.
  - After 5 seconds of silence the session and connection close; nothing is sent while nobody is talking. On a quota
    or rate-limit error ALICE goes back to the regular voice path for an hour instead of retrying.
  - Note: this path uses the Codex live voice model. The ChatGPT app's GPT-Live / "Quip" voice isn't offered in the
    API; the conversation is real speech-to-speech, not plain TTS, but not that tone.
  - Needs `~/.alice/cliproxy` installed and a ChatGPT account linked from Settings → Connections → Model keys and
    accounts → the "Claude Code proxy" card.
- **Gemini Live (fallback):** with `GEMINI_API_KEY` the earlier live conversation works as before (Gemini voices,
  `live_voice`). It uses the newest Gemini Live model your key has, now `gemini-live-1`, and the next newest when that one
  refuses or has reached its limit; names of your own in `live_models` are used instead. It calls about 20 tools itself
  (`live_tools`); any other job, like files, mail, code or Blender, goes to the strong model, which has them all. That
  makes a session's instructions and tools much shorter, and every answer reads them again. `live_tools = "*"` gives it all
  tools as before; voice.log says for each session how long it took to open and how large it was.

**Clicking what you see:** "ekrandaki videoya tıkla", "click the second link", "şuna tıkla" work the same on both
backends, in every app and on every site: ALICE clicks what is on your screen and never searches for it. ChatGPT Realtime
has an `on_screen` tool for this (always there, whatever `live_realtime_tools` says); Gemini Live uses `reflex` on the
window you see. If the voice model picks another tool for such a sentence (a YouTube search, `think`), ALICE makes the
click instead. The window is read as soon as you stop talking, while the model is still answering, and a target that
your words fully determine is clicked without asking a model (see [Architecture](architecture.md#two-systems)). If
several things fit, ALICE asks which one instead of guessing. Buttons like Send, Pay and Delete still wait for a yes.

**Prepare while you talk** (`[voice] live_prepare = true`, off by default): while you are still speaking, ALICE reads
the foreground window's elements on your computer (nothing is sent anywhere) and matches the words heard so far. When
you stop, the island switches to "I'm thinking" at once and a screen job starts from the warm reading instead of a new
capture. It never clicks, types or presses anything before you finish and the usual checks (Guide mode, dry run, the
confirmation for steps that can't be undone) pass. With it off, nothing is read until you stop talking. Each prepared
turn is traced as task type `voice_stream` in the Six Clocks log. The [Live bar](live.md) reads the window while you
talk too when this is on.

If neither is available or they can't connect, ALICE goes back to the regular voice path (transcribe → model →
speech) for 5 minutes. Model and voice names are changed in `~/.alice/config.toml` under `[voice]`.

With `[voice] enabled = true` the core (`alice core run`) also starts the voice assistant and reads notifications
aloud. In quiet mode notifications are text only.

## Answer only you, don't wake up by itself

- **Enroll your voice:** `alice voice enroll` (or **Settings → ALICE → Voice → Voiceprint** in the app) has you read
  six sentences and builds a voiceprint (the offline TitaNet model, about 40 MB, downloaded once). After that, another
  voice saying "Alice" (a friend on Discord, someone in a video) doesn't wake it. Push-to-talk and "Alice sus" are not
  checked. Each comparison's score is written to `voice.log`; if it doesn't recognize you, lower
  `[voice] speaker_threshold` a little. Turn it off with `alice voice enroll --off`.
- **Selective waking:** while Discord, TeamSpeak, Zoom, Teams, Skype, WhatsApp or Telegram is using the microphone
  (you are in a voice channel or a call; on Linux this is read from PulseAudio/PipeWire), or DCS / War Thunder is
  open, "Alice" must be at the start of the sentence ("Alice, haritayı aç": open the map). Telling a friend "şu an
  Alice'le uğraşıyorum" (I'm busy with Alice) doesn't wake it. The follow-up window without "Alice" stays open there
  only on the ChatGPT Realtime path with an enrolled voice: the sentence must be in your voice, and the live model
  stays silent unless it was said to it. `[voice] social_mode`: `"wake"` (default, as above), `"ptt"` (the
  microphone is closed to ALICE there, only push-to-talk works) or `false` (off).
- **An answer you didn't like:** say "bu cevap kötüydü" (that answer was bad) or press **Didn't like it**
  (Beğenmedim) under the answer in the app. The request and answer are added to the `alice eval` test set and tried
  in later updates (`alice eval --feedback`).
- **Settings → ALICE → Voice → Voices:** listen to the Gemini voices and pick one; in live conversation it applies
  from the next "Hey Alice".
- **Memory page** (in the app's sidebar): see what ALICE knows note by note, edit and delete it.

## Measuring and tuning

```powershell
alice voice gecikme --days 7      # latency: time from going quiet to ALICE's first sound (summary)
                                  # and for clicks on the screen: model, reading the screen, choosing, click
alice voice corpus                # the real voice corpus: stats | import | label | rm <id>
alice voice replay --runs 3       # replay the corpus: false and missed wake-ups, voice trace (--threshold to try one)
```
