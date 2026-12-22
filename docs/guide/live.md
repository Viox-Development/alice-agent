# ALICE Live

Checked against `alice/app/live.py`, `alice/app/static/live.html`, `live.css`, `live.js` and the `[live]` defaults in
`alice/config.py` (#1538, #1546).

ALICE Live is a small bar that stays on top of every window at the bottom of the screen while ALICE uses the computer.
Open it with **Ctrl+Alt+Space** (whatever program you are in), or the pointer button next to Settings at the bottom of
the sidebar.
It opens at the bottom of the monitor you are working on (Windows; the main one when the two are scaled differently) and wears the
light or dark look chosen in ALICE's settings.

- **The field:** type what ALICE should do and press Enter, or press the microphone (or hold Ctrl+Space) and speak.
  One press of the microphone is enough: ALICE stops by herself once you have spoken and then been quiet for a moment
  (**Stop listening after a pause**, Settings → ALICE → Computer control, `[live] auto_stop`: 0.8, 1.2 or 2 seconds; 1.2
  by default). The button is red for as long as the microphone is on. When no sound comes from it, the bar names the
  microphone it listens to, and when no words were understood it says so instead of sending something. Your words change that wait:
  after a whole plain command ("aşağı kaydır", "Spotify'ı aç") she stops as soon as she knows the words, and after half
  a sentence ("Spotify'ı aç ve", "Chrome'da") she waits one second longer. While you hold a key, only letting go
  ends it. Without the live voice model the early look at your words uses speech-to-text on this computer; a cloud one
  is asked only once per request unless **Start while I'm still talking** is on. Every request is timed (below).
  **Start while I'm still talking** (`[live] stream`, off by default): the bar opens Live's chat and loads the
  speech-to-text model as soon as you start talking, sends what you have said so far every two seconds, shows the
  words it heard in the bar and opens the tools they point to, so ALICE starts the moment you finish. She never acts
  before that. Each update is one more speech-to-text request (Groq's free plan allows 100 a day). On or off, the
  connection to the model that will answer is opened while you talk, with nothing sent on it, so your request doesn't
  wait for that.
  **Hold to talk** (`[live] talk_key`: F9, F10, Pause or Scroll Lock; off by default) works in any app without
  clicking the bar first: hold the key and speak, let go and ALICE gets it. If the bar is closed, it opens. It takes
  effect at ALICE's next start.
  **Straight to the live voice model** (`[live] direct_voice`, on by default): while you talk, the sound goes to
  ChatGPT's live voice model (the one behind "Hey Alice", through the Claude Code proxy) with the last few lines of
  Live's conversation, and it picks the first step
  itself when you finish: opening an app or a site, a click on what you see, or handing the request to the chat model.
  Nothing waits for speech-to-text. The step runs as the first step of a normal Live turn, so the mode, "Ask before each
  step", the confirmation before something that can't be undone and Stop work the same, and the answer is written in the
  card. The bar keeps recording meanwhile: without the proxy, on a usage limit, or with no answer within 4 seconds, the
  recording is transcribed as before. A pause while you talk never ends the request; you do, with the key, the
  microphone button or **Stop listening after a pause**.
  The bar's microphone is separate from voice mode ("Hey Alice", Gemini Live), where the voice service itself decides
  when you have finished.
- **One live model does it all** (`[live] one_model`, off by default; Settings → ALICE → Computer control): with a Gemini
  API key, one Google Gemini Live model hears you, watches the screen and clicks, in one stream, instead of recognition,
  routing, screen reading and clicking one after the other. It serves "Hey Alice" and this bar in every mode, spoken and
  typed; the model you chose for the chat is only asked for the jobs it hands over.
  - Your voice goes straight to it: 16 kHz sound, as Google's own example sends it, with no filter in between. Nothing is
    transcribed on the side and nobody else gets the sound. The bar shows what is understood while you speak ("I hear you…",
    then your words). When Gemini can't be reached or is at its limit, the microphone closes and the bar says why.
    "Hey Alice" still finds her name on your computer first, and says it aloud when Gemini can't answer.
  - **"Hey Alice" and the bar are one** (`[live] one_alice`, off by default, the line under it in Settings; it turns the one
    live model on as well). Two ways to call the same ALICE, in one conversation: "now the other one" said by voice can be
    about what the bar did, and the other way round.
    - Opened with its shortcut the bar works silently and writes. Called with "Hey Alice" no window opens, also when you are
      in a game; she does it and says in a sentence what came of it, after a single click too.
    - The bar's mode (Drive, Guide, ...), permissions and **Ask before each step** count for both; by voice she asks aloud
      and waits for your "evet". What can't be undone is not done on a spoken yes: she says what she was about to do.
    - One at a time: a request to the bar ends the voice conversation, with what it did already known; "Hey Alice" while the
      bar works gives your words to that job, and she tells its end aloud.
    - What you say by voice is kept in Live's conversation, until you start a new conversation in the bar's menu. Phone calls stay as they are. It needs the app to run
      in the core, as it does unless `[app] in_core = false`.
  - One press of the microphone keeps it open (a ring round the button) until you press it again. What you said just before that press
    is still answered, and a job she is doing goes on. Talk whenever you want, also while ALICE works: she waits for a
    correction ("no, the other one") and goes on with the new wish, goes on working while you talk about something else, and
    "dur" or "stop" ends the job. Holding Ctrl+Space or the talk key still sends one request, or a correction to the job that runs. A
    minute without a word closes the microphone, and the bar says so.
  - A plain command ("aşağı kaydır", "sesi kıs", "Spotify'ı aç") is done as soon as its words are there, before you have
    finished the sentence; the rest of the sentence follows. Closing something always waits for the whole of it.
  - **A lasting rule:** "bundan sonra her parmak şıklattığımda Gönder'e bas". She keeps to it, also when a sound starts it,
    until you say "dur" or that she should forget it, or close ALICE. Only what you say makes a rule, never a page or a video.
  - **"Ben dur diyene kadar devam et":** she goes on, step after step, until you say "dur" or press Stop. A sentence of hers,
    a pause or a broken connection doesn't end it, and neither does the step limit. It ends by itself only when she says
    twice why she can't go on, or after an hour without a word from you. "Devam et" takes up one that ended.
  - **She says it when it is so:** she points at what she sees and clicks there, in under a second. She says beforehand what
    should be there afterwards, and judges by that. When it isn't clear whether a step worked, she looks before she does
    anything again, and where something else than what you named lies under her point, she looks closer before she clicks.
    "Yaptım" without a step behind it goes back to her before you see it, and if she can't do it she says so.
  - What you attach (a window, selected text, a part of the screen) goes to the live model too, with the microphone open as
    well: attach, then ask "bu ne?". A text of more than 8,000 characters is read by the chat model.
  - The screen goes to Google, up to one picture a second (the service's limit, so she doesn't see motion), only when
    something changed, and right after each step. After 15 seconds of quiet no more pictures go out until you
    speak; the sound goes on while the microphone is open. Apps in `[safety] never_capture_apps` are black in them. On a free key Google may use what it gets to improve
    its products. The panel **What ALICE Live sends and keeps** says all this once more after you turn it on.
  - Small text and icons: the pictures are smaller than your screen, so when it can't read something it asks for a sharp
    close-up of that part (`look`). A close-up clicks nothing.
  - The model is the newest Gemini Live your key has that hears, sees and uses tools (now `gemini-live-1`; Settings shows
    its name), and a newer one is taken up by itself; `one_model_name` fixes one. Google counts the sessions of the newest
    on a free key (20 a day), so one session serves many requests: the connection waits for the next press or the next
    "Alice" (nothing goes over it meanwhile) for up to two minutes, which is as long as Google keeps a silent one. At the limit the next newest
    (Gemini 4 Live, with no daily limit) hears the same words, and the bar says so. All of them take 65,000 tokens a
    minute on a free key; the stream of pictures is about 17,000 of them at most.
  - Made for speed: the bar connects while you talk, "Hey Alice" has a connection ready until two hours after the last
    conversation (a few minutes with a model whose sessions Google counts), a sharp picture goes along as you begin to speak and with the result of every step, steps she is sure of
    come together in one answer, and "aşağı kaydır" or "yeni sekme aç" with the key runs without waiting for the model.
  - "Şuna tıkla" and "ikinci video" mean the screen as you began to speak. If something else came up in that place
    meanwhile, ALICE doesn't click it: she finds the thing you meant where it is now, or asks. For this the names on the
    window are read on your computer when you begin to speak, and forgotten with the first step. In the first sentence of a
    "Hey Alice" conversation that moment is when she hears her name.
  - `python scripts/live_screen_check.py`, from ALICE's folder, asks Google's models whether they really use the pictures:
    drawn ones, nothing of your screen. It says how many sessions that takes (eight unless you choose fewer) and starts
    with `--yes`. The table at the end shows, for each model, whether it saw what a step changed and how the picture got there.
  - One plain step ("aşağı kaydır", "şuna tıkla") that worked ends there: "Hey Alice" says nothing (unless the two are one,
    above), the bar shows "Done.".
    ALICE speaks when there is something to say: a question, a step that failed or one that waits for your yes.
  - Google ends every connection after a while (10 minutes to an hour) and says so shortly before. ALICE then opens the next
    one in the first quiet moment and the same conversation goes on, also in the ordinary "Hey Alice" on Gemini. What you
    say meanwhile is sent afterwards. Google doesn't say whether this counts as one of a free key's daily sessions.
  - "Bir kedi çiz", "akış şeması çiz", "el yazısıyla doğum günün kutlu olsun yaz": with a paint program, a whiteboard or a
    page with a canvas open, ALICE plans the whole picture first and then draws it there with your mouse, with colours and
    fills. "Dur" stops it in the middle of a line; "geri al, yeniden çiz" takes it back and draws it again.
  - ALICE's hands wait as soon as you begin to speak (0.15 s), before your words are known. The bar answers in writing, so
    there is no voice to stop; "dur" ends the work.
  - The open microphone also hears a call or a video on your speakers. The model is told to act only on what you say to it.
  - When the Gemini balance is empty or your spend cap is reached, no model of that key answers. ALICE says so.
  - Every time the microphone closes, one line in `~/.alice/voice.log` says which microphone it was, how loud the sound
    got, how much of it was sent and to which model, and why it closed. Never what you said.
  - Settings shows what it used today and about what that costs with a paid key (a free key pays nothing). Each answer reads
    everything the session still remembers, and Google bills it so; the session therefore forgets old pictures early, and
    nothing is sent while nobody talks. The numbers stay in `~/.alice/voice/live-usage.jsonl`, without words.
  - Work that is not about the screen (files, mail, code, long answers) goes to the chat model.
  - The safety gate, "Ask before each step", Esc twice, Stop and taking the mouse work as always. If the live model
    drops in the middle, a step already made is never made twice. Off means off from your next request on, for both, without a restart.
  - `alice voice latency` shows both ways side by side ("one live model").
- **Plain commands at once:** "aşağı kaydır", "biraz daha", "geri dön", "sonraki sekme", "sesi kıs", "Spotify'ı açar
  mısın", "videoyu durdur", "enter'a bas" and the like, typed or spoken, English or Turkish, run in **Drive** without
  asking any model (see [Architecture](architecture.md#two-systems)). They go to the window you were in, not to the bar.
  "Pencereyi kapat" and "sekmeyi kapat" ask you first. A request with a second job in it goes to the model.
- **The time and the date:** "saat kaç?", "bugün günlerden ne?" or "what's the date tomorrow?" is answered from your
  computer's clock at once, in every mode, with no model asked. For another city's time the model answers.
- **Where the time goes:** each request, typed or spoken, is one line in `logs/voice-timing.log` with an id, how it came
  in and how it ended. `*_ms` is how long a step took (upload, speech to text, the live voice model's choice, choosing
  the model), `*_at` is when something first happened after your last word (the model asked, its first data, the first
  tool, the first click or key, the first words, the end), and `see_act_ms` is the time from ALICE looking at the screen
  to the click or key that look led to. `warm=1` says that the model's connection was ready before the
  request, and `raced=` that a second model was asked beside a slow one
  and which of them answered. What didn't happen is left out. Only times and model names are written, never
  your words. `alice voice latency` sums them up: the median and the slowest 10% of each step.
- **Clicking what you see:** "ekrandaki videoya tıkla" or "click the second link", said or typed, clicks it on your
  screen right away, with no model asked when your words are enough (see
  [Architecture](architecture.md#two-systems)). If several things fit, ALICE asks which one. When a model has to
  choose the step, the window you are in is read on your computer while it does, not after; a window that changed in
  between is read again, and an app in `[safety] never_capture_apps` is not read at all. `[voice] live_prepare = true`
  (off by default) lets ALICE read it while you are still talking.
- **The mode** (the coloured chip): how ALICE works this time.
  - **Drive:** ALICE uses the mouse and keyboard. Moving the mouse or pressing a key yourself takes control back:
    she lets go of everything and waits ("You have control"), and once your mouse and keyboard have rested for 2.5
    seconds she looks at the screen again and goes on. Stop, Esc twice or two minutes of your control end the job.
    Reaching for the mouse or the keyboard to answer a question of hers (Allow, Confirm, a choice) is not taking control:
    what you allow is done. Working in another window while the question is open is, and so is moving on after the answer.
    Needs Drive mode on in Settings → ALICE → Computer control.
  - **Guide:** ALICE only shows you the way on the screen; she never clicks or types.
  - **Preview:** ALICE plans the steps and lists them. Nothing runs until you press **Run live**.
  - **Background:** ALICE works without taking your screen, pointer or focus; the bar only shows what she is doing.
    Needs Background actions on in Settings → ALICE → Computer control.
- **Talk or type while she works:** ALICE sends no input while you speak to the bar. "Dur", "vazgeç" or "stop", said or
  typed alone, stops the job at once, without a model. Something else ("yok, öbürü", "ikinci videoyu aç") ends the step she
  is on before its next click and she goes on with that, without repeating what is done. "Tamam", a question or "bir de ..."
  lets the job go on. Reaching for the bar, its microphone or the talk key to speak is not taking control. The time from your
  last word to the stop or the change goes to `logs/voice-timing.log`.
- **One sentence, one listener:** while the bar's microphone is on, "Hey Alice" and a phone call hear nothing, so a request
  is done once. A stop is for all of them: "dur" to the bar, in a call or to "Hey Alice" ends the bar's work and ALICE's
  voice, whichever heard it. To a bar that does nothing it asks no model.
- **Ask before each step** (the switch under the modes in the mode menu; off by default): in Drive and Background,
  every click, key, typing, browser command or screen action waits in the card for your **Allow**, once. **Skip**, or no
  answer within 30 seconds, leaves that step undone and ALICE goes on another way or tells you what is left. It is kept
  for the next start. Guide and Preview never act, so they don't ask.
- **Your commands** (in the mode menu): your own slash commands (Markdown files in `~/.alice/commands/`, see
  [Terminal](terminal.md)), each with the phrases
  to say for it. Add `phrases: good morning, günaydın rutini` to a command's header and saying "good morning, start
  with mail" in the bar runs that command, with "start with mail" as its `$ARGUMENTS`. Picking one puts it in the
  field.
- **Attach files:** drop them on the bar, paste them into it, or pick them with **Attach files** in the menu. Any kind of
  file, as in the chat (PDF, Office, archives, sound, video, pictures): up to 20 with one message, 512 MB each. They show
  in the card and go with your next message; the × takes one back. With Gemini Live listening it sees what is in them as
  soon as they are up, so "bunu özetle" said next is about them; what it hands over goes to the chat model with the whole
  files. While ALICE works on something the files wait until she is done.
- **Attach the window** (in the bar's menu, or Ctrl+Shift+A in the bar): takes the window you were using,
  a picture of it and the text its accessibility tree reads, and shows it in the card; it goes with your next message,
  so "what is this?" needs no extra step. The × takes it back. An app you excluded from screen captures
  (`[safety] never_capture_apps`) is never taken.
- **Attach the selected text:** when text is selected in that window, the same choice takes only that text, without a
  picture; **Whole window** in the card takes the window instead. The text is read through accessibility, so it needs an
  app that says what is selected in it; in one that doesn't, the whole window is attached. ALICE doesn't press Ctrl+C
  for you and leaves the clipboard alone. At most 20,000 characters.
- **Attach a part of the screen** (in the menu, or Ctrl+Shift+S in the bar): the screen dims, you draw a box
  with the mouse, and only that part goes with your next message; Esc cancels. An excluded app inside the box is painted
  black.
- **What the computer plays:** "bu videoyu yazıya dök", "adam ne diyor?", "sum up this podcast": ALICE listens to the sound
  of the computer itself, not to the microphone, and writes the words down as they come. What a video says is never taken as a
  request of yours. It listens only while she is asked to, saves nothing, and the sound goes to your speech-to-text service
  (Settings → Voice). Windows and Linux (`parec`); not on macOS yet.
- **What ALICE Live sends and keeps** (in the menu, and shown once the first time the bar opens; the same list
  is in Settings → ALICE → Computer control): what you type or say goes to the chat model, your voice to
  ChatGPT's live voice model when that is set up and otherwise to the speech-to-text services of this computer, and the screen, when ALICE looks at it, to the chat model or the
  vision model. On this computer stay Live's conversation as text (no pictures or sound, until you start it over), a
  small log of screen steps (goals, window titles and button names), long tool results for 7 days and voice timing
  (lengths only). ALICE saves no audio and no screenshots. The list also shows the system permissions ALICE needs
  here (screen recording, accessibility, microphone...) and how to turn on a missing one.
- **Stop:** while ALICE works, the red Stop button (or Esc twice) stops her.

The bar is no chat. While ALICE works, the step she is on is the one line in it; the plan of a Preview is listed. Above it
a card opens only when there is something to read or to answer: her answer, or a question that waits for you. An answer
goes away by itself once there was time to read it, unless the mouse is on it. The menu and the card are one piece with the
bar: they grow out of it and go back into it, upwards, or downwards when you moved the bar to the top of the screen. Before a step that can't be undone (sending, deleting, paying) ALICE asks
in the card with a 10 second countdown: **Confirm** goes ahead, **Cancel** or the end of the countdown doesn't.

While ALICE drives, a soft blue light runs round the edge of the screen and her own pointer, with a small "ALICE"
tag, glides to where she clicks; the light turns green while you have control and orange while a question waits.
Guide's circles and arrows are drawn in Guide's aqua, or the colour chosen in Settings → Computer control. When the
HUD is off, the first drawing opens it for Guide and Preview (see [HUD](hud.md)).

**On the phone:** the Computer screen starts with an ALICE Live card. It shows what ALICE is doing on the computer,
with a Stop button while she works; when she is free, pick how she should work and tell her what to do there. It
talks to the same Live chat as the bar.

**Settings → ALICE → Computer control:** the shortcut, whether the keyboard stays in the bar after you send (off by
default: it goes back to the window you were in, where ALICE works), your own instructions for how ALICE should use
your computer (she reads them in Live and in every chat), what a takeover does (pause or stop) and how long ALICE waits after you
let go.

**Its own conversation:** what you tell the bar runs in ALICE Live's own chat, never in the chat that is open in the
ALICE window, and the bar shows only what belongs to it, not what you type elsewhere. ALICE remembers it, so "do that
again" works, but it is not in the chat list. **New conversation** in the bar's menu starts it over (its history goes; the
mode stays). Live's chat uses a short system prompt and only the tools a spoken
command needs (opening apps and sites, the browser, on-screen work, a web search); ALICE opens any other tool by name
when a request needs it.

The mode belongs to Live's chat and is kept for the next start; a chat in the ALICE window keeps its own. The shortcut
is in the `[live]` section (`hotkey`); it works wherever the quick bar's shortcuts work (see
[Quick bar](quick-bar.md)).

On Windows and macOS the bar is its own small window without a frame (it needs the app extra's pywebview); elsewhere
it opens as an app window of Edge or Chrome.
