"""Config loading: ~/.alice/config.toml + .env files + environment variables.

Defaults reside in DEFAULT_CONFIG_TOML; `alice init` writes the same text to disk,
so that the user's edited file and the defaults in code never diverge.
"""

from __future__ import annotations

import copy
import fnmatch
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomllib

from alice.i18n import _


def alice_home() -> Path:
    return Path(os.environ.get("ALICE_HOME", Path.home() / ".alice"))


DEFAULT_CONFIG_TOML = r'''
# ALICE config. `alice init` creates this file; edit it as you like.
# Model reference format: "provider:model_id"  (model_id may contain ":", the first ":" separates)

[agent]
advisor = ""                             # advisor model (advisor tool): e.g. "cliproxy:claude-opus-5-6"; empty = off
suggestions = true                       # 1-2 suggestion buttons for the next message when a turn ends
turn_token_budget = 0                    # tokens a turn may spend (input without cache + output); 0 = unlimited
# sub_turn_token_budget = 200000         # separate limit for subagents (otherwise the one above applies)
# ask  = asks for everything except reading
# auto = allows everything except dangerous commands and writing to system folders
# yolo = asks nothing, full access
permission_mode = "auto"
# The mode new chats in the app (desktop, phone) start with: ask, auto or yolo. Each chat keeps its own mode in its
# session file, and picking a mode in a chat changes only that chat. Empty = app_permission_mode, else the
# permission_mode above. The terminal and voice keep using permission_mode.
default_permission_mode = ""
# Older (#1209): the mode last picked in the app. Only read when default_permission_mode is empty.
app_permission_mode = ""
# The model new chats start with ("provider:model"); "auto" = the automatic order. Each chat keeps its own model in
# its session file, and picking a model in a chat changes only that chat. Empty = pinned_brain (the older setting),
# else automatic.
default_model = ""
# Ask before messages/posts/emails that go to someone else (Discord, WhatsApp, Gmail...) in auto mode too?
# A sent message can't be taken back; think twice before setting this to false.
confirm_outward = true
# May a hook send events to a web address (type = "http" in [[hooks...]])? They can hold private things, so this is off.
http_hooks = false
# "auto": the model gets the core tools and loads the other groups when a job needs them; "all": every definition every time.
tool_groups = "auto"
# Permission questions of agents ALICE starts (task subagents, project agents, workflow agents):
# "parent" = ALICE decides first: in yolo they pass, in auto ALICE's model answers, in ask they come to you. In auto a
# step that sends, pays, deletes or can't be undone always comes to you. "user" = every question comes to you.
child_permissions = "parent"
max_steps = 80
# ALICE's foundation tools sent with full definitions in the main chat from the first message, on top of the core
# (windows, browser, reflex, file_ops, todo_write, react; ~3.5K tokens, cached). false: they load on demand, which suits
# narrow-context models; or a list of tool names to preload instead.
preload_tools = true
# Tools ALICE doesn't get (Settings → Tools): a tool's name, or a name ending in * for all that start with it
# (e.g. "mcp__github__*" for one MCP server). Read again at every turn: a change applies without a restart.
tools_off = []
# Steps for a background task (a chat started with the session tool, listed in Focus); the turn token budget above
# stays the real guard. Both are read again at every turn: a change applies without a restart.
session_max_steps = 400
# When every model is at a short (5-hour) usage limit: wait until it resets and continue the chat or task by itself.
# Weekly/daily quotas still stop the work. false: always stop.
resume_after_limit = true
# A running command goes on in the background when you press Stop, send a message, move it there yourself or its timeout
# runs out, and the chat is told when it ends. false: Stop and the timeout kill it.
background_commands = true
# Prompt injection guard: in a turn that read outside content (web/message/email), running commands and sending
# messages need approval in auto mode too, and the content goes to the model marked as "untrusted data". Turning it
# off is not recommended.
taint_guard = true
# Command sandbox (alice/sandbox.py): a sandboxed command can read everywhere but only write to the folder it runs in
# and the temp folder. off | auto (in a turn that read outside content, commands run in the sandbox instead of asking)
# | on (every command). Windows: low integrity level; Linux: bubblewrap (apt install bubblewrap); macOS: sandbox-exec.
sandbox = "auto"
sandbox_network = true
# A sandboxed command can't read the key files in ~/.alice and doesn't get environment variables from .env whose names
# look like keys (*_API_KEY, *_TOKEN, CLIPROXY_*...). If a command really needs one, write its name here.
# sandbox_env_allow = ["HF_TOKEN"]
# A message you write while ALICE works is answered at once (from the whole conversation, without tools), and the
# work goes on and takes it into account. false: it is answered when the work ends.
quick_replies = true
# A job done step by step in the main chat keeps the chat busy: after this many tool steps ALICE is told to hand the
# rest to a background task, say so in one line and report back when it's done. 0 = off.
handoff_after_steps = 8
# How many times to nudge ALICE to continue when it stops before the job is done ("now I'll run the tests" and then
# silence). 0 = off.
finish_nudges = 2
# Take a screenshot when a teammate task finishes so visual checks have the final screen. false: skip screenshots.
team_screenshots = true
# If an answer that states a result ("done/downloaded/not found") isn't backed by this turn's tool results (checked
# with the fast model), ALICE is sent back once to verify. After screen actions, a new window/error box is added to the
# result (observe_outcomes).
verify_claims = true
observe_outcomes = true
# If the model asks for several run_command calls in one answer (ones that need no permission), they run at the same
# time. Commands touching the same repository or package manager (git, npm, pip, winget...) still run in order.
# false: commands always run one by one.
parallel_commands = true
# web_search searches Google first (Gemini grounding, GEMINI_API_KEY): a current summary with sources. If the quota
# runs out or it fails, it falls back to DuckDuckGo/Bing.
search_grounding = true
grounding_model = "gemini-flash-latest"
# In a live conversation you wait for the answer, so there a lighter model looks it up on Google while DuckDuckGo and Bing are
# asked too; after 4 s without Google's summary their results do. "" = grounding_model there as well.
grounding_quick_model = "gemini-flash-lite-latest"
# When the conversation passes this many tokens, the old part is summarised. "auto": 60% of the context window of the
# model in use (a 1M window on GLM 5.3 and Gemini, the provider's max_input_tokens on narrow free tiers like Groq).
compact_at_tokens = "auto"
# The summary request is added on top of the conversation itself: the history is read from the prompt cache, not paid
# again. false: the old way (the history is sent again as a separate transcript).
compact_shared_cache = true
# Claude API prompt cache lifetime: "auto" (main chat 1h, subagents 5m), "5m" or "1h". Stays fixed for the session;
# switching between 5m and 1h in the middle of a chat also breaks the cache.
cache_ttl = "auto"
# Also show unexpected cache breaks (system prompt / tools / history changed) in the chat. They are always logged to
# ~/.alice/logs/cache_breaks.log.
cache_break_notice = false
# The thinking/effort setting sent to a model in a chat stays the same for that model for the whole chat (even if
# routing moves a turn to a role with another level): changing effort breaks the cache on Claude. Changing the level
# by hand takes effect at once.
cache_sticky_effort = true
# On the Claude API, clear old tool results on the server (the context editing beta); ALICE doesn't shorten its own
# history. true or { trigger = 100000, keep = 6, clear_at_least = 20000, exclude_tools = ["memory"] }.
context_editing = false
# Upper limit for project agents, the lead and council members: every step sends the whole conversation again, so an
# unlimited context burns tens of millions of tokens in a project. 0 = no limit.
team_compact_at = 128000
tool_output_chars = 12000
# Workflows (the workflow tool, ultracode): the most agents one run may start, and how many work at the same time
# (0 = depends on the computer: 2-6).
workflow_max_agents = 200
workflow_concurrency = 0
# In team mode (the team tool), the most agents that can run at the same time; the rest wait in line.
team_max_parallel = 5
# The most tool steps the project lead takes when answering an event.
team_lead_steps = 40
# An agent that takes no step for this many minutes is reported as "not progressing".
team_stall_minutes = 10
# Longest run time of the project check command (tests), in seconds.
team_check_timeout = 600
# Desktop notification when a project has a question, is done, is stuck or fails.
team_notify = true
# The most screenshots kept in the history (older ones are turned into text).
keep_images = 2
# The largest width a screenshot is scaled down to before it is sent to the model.
screenshot_max_width = 1366
# How the model sees the screen while it uses the mouse and keyboard (#1556). "step": a screenshot only when the model
# asks for one. "change": after each click, key or typing ALICE waits for the screen to settle and adds a new
# screenshot to the action's result, but only when the screen changed, so the model does not spend a turn asking
# for it. Each frame goes to the model's provider like any screenshot.
screen_context = "step"
# Browser: false = visible window. If browser_executable is empty, the default browser (if it is Chromium-based, e.g.
# Opera GX), otherwise Chrome, Edge and Playwright Chromium are tried in order.
browser_headless = false
browser_executable = ""
# If your open browser runs with --remote-debugging-port=9222, ALICE connects to it instead of opening a new window.
browser_cdp = "http://127.0.0.1:9222"
# A small bridge process, separate from ALICE, connects to your browser (opera://inspect "Allow remote debugging"); the
# browser doesn't ask for permission again when the core restarts. 0 = no bridge, connect directly.
browser_bridge_port = 9339
# The ALICE browser extension (alice/extension, "load unpacked" in opera://extensions) connects to this port. While it
# is connected, the remote debugging above isn't used at all: no permission window, downloads/theme are left alone.
# 0 = off.
browser_ext_port = 9340
# Only the first paired extension can connect to this port (its id is in ~/.alice/browser-ext-id); if you loaded the
# extension from another folder, delete that file or write the id here: browser_ext_ids = ["..."]
# true: ALICE's own order ("auto", see [roles]) goes on where a chain you wrote ends, even if you don't write "auto".
auto_models = true
# Models or providers hidden in the interface ("groq" or "groq:model"): not used in automatic chains.
hidden_models = []
# Subscription sign-ins (Claude, ChatGPT/Codex, Antigravity through the Claude Code proxy, or ChatGPT signed in
# directly) head every role's automatic order, with models that fit the role: the strongest for the main brain,
# mid-size then small for voice, only small ones (Haiku, gpt-luna, Flash) for quick and background jobs. Free models
# follow. Which service comes first: subscription_order = ["claude", "codex", "antigravity"].
# Top-tier models that are never picked automatically, only by hand (from the menu, /model, or a role you write):
manual_only_models = ["*fable*", "*mythos*", "*astra*"]
# Background work (the core, standing tasks, KAIROS, PR watch) and quick jobs skip a subscription service once its
# least-used account has spent this much of its quota (percent), so the rest stays for your own work. 100 = never.
background_quota_limit = 80
# false: if the model you picked from the menu can't answer, ALICE stops. true: it continues with the role's automatic
# order.
pinned_fallback = false
# true: background tasks started with the session tool fall back to the role's strong models if their chosen model
# fails (timeout, capacity, rate limit, quota) instead of stopping mid-work. false: behave like pinned_fallback.
task_model_fallback = true

# Background core (`alice core run`): collects data, evaluates rules, runs tasks.
[core]
# How often data is collected, in seconds.
interval = 15
# How many days data is kept.
retention_days = 30
# Quiet mode during these hours: only warnings and above and due reminders, no speech. Empty = off.
quiet_hours = "00:30-08:00"
desktop_notifications = true
# Permission mode of unattended ALICE in scheduled tasks and research rules.
# Steps that need approval (dangerous commands in auto) are refused while unattended.
task_permission_mode = "auto"
# When one of these modes ends, one notification lists the notifications it muted (highest severity first).
# [] = never.
muted_summary_modes = ["flight"]
# Sessions shorter than this many minutes get no summary.
muted_summary_min_minutes = 5

# Program lists of the modes (lowercase, process name). Policy fields can also be overridden:
# min_severity (info|warn|critical), topics, voice, local_gpu.
[core.modes.flight]
programs = ["dcs.exe", "dcs_server.exe", "aces.exe"]
[core.modes.dev]
programs = ["unity.exe", "unity hub.exe", "code.exe", "devenv.exe", "rider64.exe"]

# A notification when ALICE finishes a reply or a background task finishes, while no ALICE window is in front
# (alice/app/reply_notify.py). Shown on the computer (the HUD card or the system toast, never read aloud) and, in the
# Android app, on the phone when you are away from the computer. Game and flight mode mute it; the summary after the
# game lists it.
[notify]
replies = true
tasks = true
# A reply that came faster than this many seconds notifies nothing: you were most likely still there.
reply_min_seconds = 10
# The phone gets it when you last used ALICE on the phone, or the computer had no keyboard or mouse input for this
# many minutes. 0 = never on the phone.
phone_away_minutes = 5
# An ntfy.sh topic (or a full topic address) that a team's notifications also go to; pick a name nobody can guess. "" = none.
ntfy = ""

# Gmail (several accounts): alice connect gmail --account <name>. Notification when a new important email arrives
# (in the core).
[gmail]
notify = true
notify_query = "is:unread is:important newer_than:1d"

# Welcome when you're back at the computer (alice/presence.py): after a long absence, a short spoken briefing if there
# is something to say (follow-ups, today's calendar, important email); otherwise just a hello on the first return of the
# day. While the core runs.
[greeting]
enabled = true
away_minutes = 90
min_gap_hours = 3
quiet_hours = "00:30-08:00"  # as for the notifications: a greeting made before that was never shown

# Permanent permission rules (like allow/deny in Claude Code). Project rules: <project>/.alice/permissions.toml.
# Format "tool" or "tool(pattern)"; the pattern looks at the tool's main argument (command, path, url...). deny applies
# in every mode.
[permissions]
allow = []    # e.g. ["run_command(git status*)", "run_command(npm test*)", "edit_file(src/*)"]
ask = []      # e.g. ["run_command(git push*)"]
deny = []     # e.g. ["run_command(*rm -rf*)", "write_file(*.env)"]

# Hooks: your own command runs at certain moments (details: alice/hooks.py). Example, format after every edit:
# [[hooks.PostToolUse]]
# matcher = "edit_file|write_file|multi_edit"
# command = "ruff format \"$ALICE_TOOL_PATH\""    # written like this on Windows too; keep the double quotes
# Events: SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, Stop. Exit code 2 = block / give feedback to the
# model (stderr). TaskEnd, SubagentStop, Watch, PermissionRequest and SessionEnd only tell the hook something: ALICE
# doesn't wait for it. background = true does the same for PostToolUse and SessionStart. You can also use a separate file:
# ~/.alice/hooks.toml
# Send an event to an address instead (only with http_hooks = true in [agent]); only the fields named here are sent:
# [[hooks.TaskEnd]]
# type = "http"
# url = "${DISCORD_WEBHOOK}"     # from ~/.alice/.env
# fields = ["name", "ok"]
# format = "discord"             # json | text (ntfy) | discord

# Long-term memory: the beyin vault in ~/.alice/kasa (Markdown notes, fully local; the Memory page shows it). ALICE
# reads and writes it through its memory tool and beyin's hooks. false: no vault, no memory tool.
[memory]
enabled = true

# Pictures (generate_image tool): providers are tried in this order, the next one taking over when one refuses.
# antigravity = Gemini's image model through the Claude Code proxy and your Antigravity login (subscription quota);
# chatgpt = gpt-image through the proxy and a ChatGPT login (needs a paid plan: free accounts get no image tool);
# grok = Grok Imagine through the proxy (used when a Grok model answers); cloudflare = FLUX.2 [klein] on Workers
# AI, free within Cloudflare's daily allowance (CLOUDFLARE_ACCOUNT_ID + CLOUDFLARE_API_TOKEN); gemini = Gemini's image
# models with your own key (needs billing on). All follow the aspect ratio and can change given pictures. The model
# answering goes first with its own family's maker (GPT -> chatgpt, Gemini -> antigravity, Grok -> grok).
[images]
providers = ["antigravity", "chatgpt", "cloudflare", "gemini"]
antigravity_model = "gemini-3.1-flash-image"
chatgpt_model = "gpt-image-2.6"
grok_model = "grok-imagine-image"
cloudflare_model = "@cf/black-forest-labs/flux-2-klein-4b"
gemini_model = "gemini-3.1-flash-image"
folder = "~/Pictures/ALICE"

# Plugins: ~/.alice/plugins/*.py and the paths here add new tools (see docs/PLUGINS.md, `alice plugins`).
[plugins]
enabled = true
# Names of plugins to turn off.
disabled = []
# Extra plugin files/folders.
paths = []

# Emergency stop (#1378). Pressing Esc twice within one second aborts whatever ALICE is doing (Reflex, computer use,
# background actions) and lifts every key, modifier and mouse button it is holding.
[safety]
# false turns the double-Esc kill switch off; live/drive mode then refuses to start (it would have no emergency stop).
kill_switch = true
# Apps ALICE never sees (#1380): their windows are blacked out of every screenshot, and screen tasks on them are
# refused. A name matches part of the window title or the program name, e.g. ["1Password", "KeePass"].
never_capture_apps = []
# Apps ALICE sees only when the task names them as its target ("fill the form in KeePass"); blacked out otherwise.
private_target_only = []
# Password managers' own windows (1Password, Bitwarden, KeePass...) are private too, without being listed: blacked out unless
# the task names them. false: ALICE sees them like any other app.
hide_password_managers = true
# true keeps raw recordings for debugging (the last sentences' audio in ~/.alice/voice/recent). Off: raw audio and
# screenshots are never written to disk.
debug_trace = false

# Screen control parts that can be turned off one by one (#1383). false sends that part back to the older behaviour at
# once, no restart needed: `alice config set computer_use.diff_perception false`. See docs/guide/architecture.md.
[computer_use]
# "scroll down", "next tab", "open Notepad" run without asking a model (#1357).
instant_commands = true
# Read only the part of the window that changed, and stop waiting as soon as the screen settles (#1358).
diff_perception = true
# When you ask how something is done, ALICE shows the steps on the screen instead of doing them (#1367). false: it tells
# you in words, unless you choose the Guide mode yourself.
guide_mode = true
# Background actions that do not steal focus. Off until it passes its tests on this system.
background_mode = false
# Guard for Drive mode taking over the mouse and keyboard: a move, click or key of yours stops ALICE at once (#1375).
drive_takeover_guard = true
# Check after each action that it really changed something, and never report "done" without proof (#1362).
verify_outcomes = true
# Longer screen jobs flow: the model writes short commands and each one is done the moment it is written, instead of one
# answer per step. The Live bar's model may hand such a job over too. Needs a model that sees pictures and streams. New, so off.
stream_commands = false

# Drive mode: ALICE using the real mouse and keyboard (#1375).
[drive]
# false: ALICE refuses to use the mouse and keyboard and shows the steps instead (Guide).
allow_drive_mode = true
# Windows: ALICE clicks, types and drags with a mouse and a keyboard of her own, so yours stay free while she works, and
# nothing you do with them stops her, in any window (Esc twice, Stop, or yours held in a corner of the screen does). Where
# an app doesn't take that, she uses yours for that one step. Linux with X11: the same in Background mode. false: always yours.
own_pointer = true
# How deliberately ALICE drives: "deliberate" (longer click preview, slower typing), "balanced" or "fast".
speed = "balanced"
# Pixels the pointer may drift (a head pointer, a gamepad) before it counts as you taking over.
takeover_tolerance = 8
# When you take the mouse or keyboard: "pause" (ALICE waits, and goes on once you have let go for resume_after
# seconds) or "stop" (she stops and asks).
on_takeover = "pause"
resume_after = 2.5

# ALICE's voice and ears (`alice voice`). Choosing a voice: `alice voice audition`.
[voice]
# true: the core (alice core run) also starts the voice assistant and reads notifications aloud.
enabled = false
# The microphone "Hey Alice" and the ALICE Live bar listen to, by its name. "": the one the system uses. Settings -> Voice.
input_device = ""
# How alike a voice must be to your enrolled one (0-1, higher is stricter). Unset: from your enrollment (0.45-0.6).
# speaker_threshold = 0.5
# live: after "Hey Alice", a live voice-to-voice conversation with Gemini Live (~0.5 s, can be interrupted, natural
# voice). classic: speech to text -> model -> voice. If Live can't start (internet/quota), it falls back to classic for
# 5 min.
mode = "live"
live_voice = "Kore"
# Gemini Live models, tried in order. "auto": the newest your key has (now gemini-live-1), then the next newest when it
# refuses or is at its limit.
live_models = "auto"
# The tools Gemini Live calls itself; a job for any other tool goes to the strong model through think. "*" = all of them
# (about 100, 37,000 tokens that every answer reads again: slower, and dearer with a paid key).
live_tools = ["reflex", "windows", "browser", "youtube", "media", "spotify", "weather", "notes", "now", "web_search", "memory", "schedule", "list_dir", "flight", "feedback", "ui_elements", "ui_act", "computer", "computer_task", "task_control", "run_plan"]
# Back end of the live conversation: auto (ChatGPT Realtime first — through the local Claude Code proxy, the most
# natural voice —, otherwise Gemini Live), chatgpt (ChatGPT only), gemini (Gemini only).
live_backend = "auto"
# ChatGPT Realtime model and voice (the proxy's /v1/realtime endpoint).
live_realtime_model = "gpt-realtime-2.1"
live_realtime_voice = "marin"
# Keeps the speaker's echo from cutting off ALICE's answer: the microphone goes to ChatGPT meanwhile only when the voice is
# known not to be ALICE's own (you can still talk over it). false: always, and ChatGPT decides (headphones only).
live_realtime_echo_guard = true
# Fast tools the live model calls directly; the rest go to the strong model through think ("*" = all, slow: the schema
# of 69 tools added ~2 s to every session).
live_realtime_tools = ["youtube", "media", "windows", "weather", "notes", "now", "spotify", "memory", "schedule"]
# ChatGPT's own transcription model: logs what it hears and also catches "Alice stop" on the voice path ("" = off).
live_realtime_transcribe = "gpt-4o-mini-transcribe"
# When an answer ends and "Alice" is heard, the next session is prepared in the background (connection + setup ≈ 2 s).
live_realtime_prewarm = true
# Keep one prepared session waiting all the time (renewed every minute), so "Alice" doesn't wait ~1 s for it on
# Discord or in games, where sessions aren't prepared per sentence.
live_realtime_keep_warm = true
# true: for the first sentence a local Whisper transcript is sent instead of audio (the old behaviour; ChatGPT hears
# the audio itself).
live_realtime_text_hint = false
# If nobody speaks for this many seconds after Alice goes quiet, the live conversation closes and "Hey Alice" is
# awaited again (at most 5: so that what you say to people around you isn't taken as a command).
live_idle = 5
# The "Hey Alice" sentence is transcribed locally (on the graphics card) with app/site name hints; if the transcript is
# above this confidence, text goes to Live instead of audio (Live garbles names like "GitHub" in a Turkish sentence).
# Empty = always audio.
live_text_min = -0.7
# turn: at the start of every turn one frame of the screen goes to Live (the screen goes to Google). auto: only in turns
# that mention the screen ("click this", "on the screen"). off: the reflex layer handles screen jobs with the list of
# elements on the page; an image goes only if the model asks for a computer screenshot.
live_screen = "off"
# Prepare while you talk: the foreground window's elements are read locally (nothing is sent anywhere) and the words so
# far are matched, so "I'm thinking" shows the moment you stop and a screen job starts sooner. It never clicks or types
# before you finish and the safety checks pass. The Live bar reads the window while you talk too when this is on.
# false: nothing is read until you stop talking.
live_prepare = false
# When the model calls a tool without saying anything, a short ready-made sentence ("One second.") plays in Live's voice
# while waiting.
live_fillers = true
# think's models, in order. Empty = the first models of the voice chain, then the brain chain.
live_think_models = []
# Seconds think may take before the live talk moves on (ALICE says it is still working); the job keeps running and
# its result is said when it is done. Longer waits felt like ALICE was stuck.
live_think_wait = 12
# Names given as hints to speech recognition and Live: these + Start menu programs + bookmarks.
vocab = []
# Silence (s) to count your speech as finished. Short = quick answer; too short cuts you off mid-sentence.
end_silence = 0.5
# "Hey Alice" check: wake_local_gpu if there is a graphics card (hears better, ~0.1 s), otherwise wake_local on the
# processor.
wake_local = "base"
wake_local_gpu = "small"
# Whisper models on the graphics card: int8_float16 halves the memory (same accuracy); float16 = the old way.
# When DCS opens (flight mode) the models leave the graphics card and come back when it closes.
gpu_compute = "int8_float16"
# Cloud voice "gemini:<voice>"; local engine "chatterbox" (empty = none).
tts_cloud = "gemini:Aoede"
# ElevenLabs voice (elevenlabs.io/voices/<id>); with ELEVENLABS_API_KEY it is used first everywhere, then the ones above.
tts_eleven = ""
tts_eleven_model = "auto"
tts_local = ""
# If the cloud and local voices fail (quota, error, hang), the free, keyless Microsoft Edge voice (edge-tts): ~1 s.
# "auto" = the voice of the speech language (Turkish tr-TR-EmelNeural, English en-US-AriaNeural); a voice name
# such as tr-TR-AhmetNeural pins it. Empty = off.
tts_edge = "auto"
# Python and port of the local voice server (`alice voice install-local` fills them in).
local_python = ""
local_port = 8771
# The local voice can make things up at the end of a sentence. local_verify: the local Whisper on the voice server
# (free, on the graphics card) listens to every sentence, cuts what comes after the last word and regenerates it once if
# it talked nonsense.
local_verify = true
# tiny | base | small | medium | turbo. Bigger is better at Turkish but uses more graphics memory.
local_whisper_model = "small"
# If the server has no Whisper: trim with Groq Whisper (one request per sentence). false = trim by length.
local_trim_whisper = true
# A lower value is less "creative", makes up less (Chatterbox default 0.8).
local_temperature = 0.6
# cloud: cloud first, local: local first. In flight (local_gpu = false) always cloud first.
prefer = "cloud"
# Gemini voice models, in order: the quota counts per model, when one is full the next is used.
gemini_tts_models = ["gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview",
                     "gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"]
# Speech recognition chain: groq:<model>, local:<faster-whisper model>
stt = ["groq:whisper-large-v3-turbo", "local:large-v3-turbo"]
stt_cpu_model = "small"
# With ELEVENLABS_API_KEY, ElevenLabs Scribe acts as a second ear alongside "stt" (e.g. for Turkish), rather than running first on every utterance.
stt_eleven = "scribe_v2"
# Names speech recognition should spell right, on top of GPT, OpenAI, Claude, YouTube and the like (#1548), such as
# ["GPT-6.3 Astra"]. Settings → Voice. The app's mic uses them at once.
stt_hints = []
# While Groq's limit is reached, Scribe (with ELEVENLABS_API_KEY) stands in before the local model, which can take a
# minute to load. false = straight to the local model.
stt_eleven_fallback = true
# Speech language (recognition and speaking): "auto" = the interface language ([ui] language), or a code
# such as "tr" or "en".
language = "auto"
# Volume (0-1): ALICE's speech and the flight/game alerts (War Thunder, DCS) are separate.
volume = 1.0
alert_volume = 0.5
# Push-to-talk key (pynput name: <scroll_lock>, <f13>, <pause>...). Empty = off. A Mac has no Scroll Lock key: there
# push-to-talk is off until you choose another one, such as <f13> or <alt_r>.
ptt_key = "<scroll_lock>"
# openWakeWord model (.onnx). If empty, "Hey Alice" is understood with Whisper when speech is detected.
wake_model = ""
wake_phrase = true
# If you start talking while ALICE speaks, it goes quiet at once, and goes on if it was nothing (except in Discord and in
# a game).
barge_in = true
# While talking in Discord or in a game: "wake" = "Alice" must be at the start of the sentence and the voice must be
# yours (Settings → ALICE → Voice → Voiceprint); "ptt" = the microphone is fully closed to ALICE, push-to-talk key
# only.
social_mode = "wake"
# Turns game/flight alerts (threat, altitude etc. callouts) on/off; voice chat isn't affected. Empty = off.
# A falling beep plays when it turns off, a rising one when it turns on. Keep it clear of WT's own keys.
game_mute_key = "ctrl+shift+m"
# Game alert sounds (War Thunder/DCS threat and altitude callouts). Off by default.
game_alerts = false
# After ALICE answers you can go on without saying "Hey Alice" for this many seconds (at most 5).
# If you say "Alice stop", nothing counts as a command until you say "Alice" again.
follow_up = 5

# Flight simulators (run with the core). For DCS first: alice dcs install
[sims]
dcs = false
# The export script sends flight data to this port and takes cockpit commands on this port + 2 (127.0.0.1 only).
dcs_port = 41230
# Commanding wingmen by voice ("Two, suppress the SAM on the right"): the hook installed under DCS's Scripts\Hooks
# listens on this port only on 127.0.0.1; it works only in single player or when you are the server. If wingmen is
# empty, the friendly AI flight groups nearest to the player; for a fixed order write the group names (Two = first
# name, Three = second name...).
dcs_wingmen_port = 41231
# dcs_wingmen = ["Uzi 2", "Uzi 3"]
warthunder = false
# Seeing missiles on the screen (War Thunder doesn't give missiles in its API, it shows them on screen). Only in flight,
# the RWR area on the left edge is captured 6 times a second and its turquoise text is read: TRACK = you are locked,
# LAUNCH/MSL = missile, MSL's place in the circle = direction. Doesn't touch the game. The area follows the screen
# height by itself; if you moved the HUD:
# alice vision region X Y WIDTH HEIGHT, test: alice vision test <folder>
missile_vision = true
# vision_region = [x, y, width, height]
# Verification: [sims.vision] method (text|red), confirm, window, hold, fps

# Night cycle and dream mode: between 03 and 07 at night it reads its own records (repeated errors, needless callouts,
# false wakes, broken tools) and looks for connections; in the morning it says once "I found these, shall I fix them?".
# It doesn't change code. By hand: alice night. Report: ~/.alice/night/
[night]
enabled = true

# Anticipation: guesses what you'll do from habit and prepares ahead.
[anticipate]
quiet_notifications = true   # Windows "Do not disturb" during a match (Discord bubbles go quiet), restored afterwards
game_update = true           # check for a Steam update before the game, open Steam in the background if needed
morning = true               # prepare the answers to what you usually ask first in the morning

# Time machine memory: the text you see on screen is written to a local, encrypted (Windows: DPAPI, Linux/macOS: the
# operating system's keyring + Fernet, the "timeline" package) and searchable timeline ("find the link
# shared on Discord last week"). No images are kept, only text. Nothing is recorded in games, password managers and
# private browser windows. To delete: alice timeline wipe.
[timeline]
enabled = false
every = 30          # seconds
keep_days = 30
# exclude = ["whatsapp", "bank"]   # program names or words in the title

# Model call traces (#1779): a local record of every model request of a chat, for finding out which model answered
# after a fallback and what it was sent. One file per chat in ~/.alice/traces/; the system prompt and tool definitions
# are kept once each, by hash. Keys, tokens, e-mail addresses and phone numbers are masked before anything is written;
# hidden reasoning is never kept. Nothing leaves the computer. Deleting a chat deletes its trace.
[traces]
enabled = false
retention_days = 14  # traces not written to for this many days are deleted; 0 = keep them

# Giving back memory ALICE isn't using (#1175): seconds without use before each part is closed or unloaded; it comes
# back by itself the next time it is needed. 0 = keep it running. `python -m alice.resources` shows what each part uses.
[resources]
# The built-in headless browser (~300 MB in ~9 processes). Logins stay in its profile; open tabs close.
browser_idle_close = 600
# MCP servers (github-mcp-server, npx ...). Their tools stay listed; a server's own idle_close = 0 keeps it running.
mcp_idle_close = 600
# The local "Hey Alice" Whisper model (RAM, or memory on the graphics card). It loads again as soon as speech starts,
# so the first "Hey Alice" after a quiet spell can take about a second longer.
wake_idle_unload = 300
# The browser inside the desktop window, once the window has been minimized this long. The window stays in the taskbar and
# opens where it was, about a second later. It is kept while something is unsent, running or waiting for an answer in it.
window_idle_close = 600
# true: the desktop window draws on the graphics card (smoother animations, ~250 MB of graphics memory in WebView2).
# false: drawn by the processor, no graphics memory. Applies when the window opens.
window_gpu = false

# On-screen HUD (`alice hud`): draws threat arrows, edge glow and cards over the game and the desktop.
# Clicks go through to the window below, it takes no focus and doesn't show in ALICE's screenshots. It injects no code
# into the game. Nothing can draw over a game in exclusive fullscreen: run the game in a borderless window.
[hud]
# true: the core starts the HUD and restarts it if it crashes.
enabled = false
port = 41240
# 0 main monitor, 1 the next...
monitor = 0
opacity = 0.92
# Hide / bring back the HUD completely.
hotkey = "<ctrl>+<alt>+h"
# How much is shown: auto (in a game only threats and warnings, on the desktop everything) | all | game | quiet (only
# critical). mode_hotkey cycles through them; history_hotkey shows the last missed notifications.
mode = "auto"
mode_hotkey = "<ctrl>+<alt>+k"
history_hotkey = "<ctrl>+<alt>+j"
# Guide's and Preview's drawings even with enabled = false: the first drawing starts the HUD, which closes after 10
# minutes with nothing drawn (#1557). false = they are drawn only while the HUD is on.
start_for_guide = true
# The colour Guide draws in: aqua | blue | green | yellow | orange | pink | violet.
guide_tint = "aqua"
# Guide's label: its text size (normal | large) and what it sits on (glass: see-through | light | dark: solid).
# guide_label_near = true also draws a shape's label right beside the shape, not only at the top of the screen.
guide_label_size = "normal"
guide_label_background = "glass"
guide_label_near = false
# What ALICE says in Live and "Hey Alice" is written beside her own pointer as she says it. false = only in the bar.
pointer_text = true

# Smartwatch (Gadgetbridge). export_path: the database Gadgetbridge exports automatically (the file or folder that
# reaches the computer through Syncthing etc.). Empty = off.
[watch]
export_path = ""

# Phone bridge (`alice phone`): reach ALICE from the phone's browser, and live watch data.
# It opens on the local network; it can't be reached without the long random key in the address. Only turn it on in a
# network you trust.
[phone]
enabled = false
port = 8765

# Android TV and phone (ADB). tv / phone: "IP:port", ALICE writes them itself on connect.
# adb: if empty, adb on PATH (to install: winget install Google.PlatformTools).
[android]
adb = ""
tv = ""
phone = ""

# Samsung (Tizen) TV. host, token (after the permission on the TV) and mac (to turn it on when it's off) are written on
# connect.
[samsung_tv]
host = ""
token = ""
mac = ""

# Modem (ZTE ZXHN H3600 etc.): admin login for connected devices and restarting.
# If host is empty, the gateway (x.x.x.1). The password goes in ~/.alice/.env, not here: MODEM_PASSWORD=...
[modem]
host = ""
user = "admin"

# Morning brief (`alice brief`, to set it up `alice brief --install 08:00`).
# days: schedule by day of the week, e.g. pazartesi = "school", salı = "internship".
[brief]
city = ""
days = {}

# Quick bar: a small ALICE box opened with a shortcut on top of any program (needs pynput).
[quick]
# true: the core (alice core run) also starts the quick bar. false: only ALICE Live's shortcut and talk key work.
enabled = true
hotkey = "<ctrl>+<alt>+a"
region_hotkey = "<ctrl>+<alt>+s"
clipboard_hotkey = "<ctrl>+<alt>+c"

# The desktop window (`alice app`).
[app]
# true: the window runs inside the core (`alice core run`); false: in a process of its own.
in_core = true

# ALICE Live: the bar that starts, shows and stops computer control (#1538); opened with this shortcut, the sidebar
# or the phone.
[live]
hotkey = "<ctrl>+<alt>+<space>"
# true: after you send, the keyboard stays in the bar for your next message. false: it goes back to the window you
# were in, where ALICE works.
keep_focus = false
# How you want ALICE to use your computer, in your own words; she reads it in every chat (up to 1500 characters).
instructions = ""
# After a press of the microphone: stop listening on its own after this many seconds of silence once you have spoken
# (#1553). 0: only when you press the microphone again; until then nothing you said is sent. After a whole command ("scroll
# down") it ends sooner, after half a sentence ("open Spotify and") a second later (#1595). While a key is held, only letting go ends it.
auto_stop = 1.2
# A key to hold in any app (#1554): the bar opens if it is closed and listens while the key is down, with no need to
# click it first. One key, as "<f9>", "<f10>", "<pause>" or "<scroll_lock>" (voice mode's push-to-talk key too).
# "" = off. Takes effect at ALICE's next start.
talk_key = ""
# The bar's microphone goes straight to ChatGPT's live voice model ([voice] live_realtime_model, over the same Claude
# Code proxy as "Hey Alice") while you talk, and it chooses the first step itself; nothing waits for speech-to-text.
# Without the proxy, or when it doesn't answer, the recording is transcribed as before. false: always transcribe.
direct_voice = true
# One live model does it all (#1590): with a Gemini API key, one Gemini Live session hears you, watches the screen and
# clicks, for "Hey Alice" and for this bar in every mode; one press of the microphone then keeps it open until you press it
# again. Your voice goes straight to it and to nothing else: no speech-to-text. While it listens or works, the screen goes to
# Google, up to one picture a second, and with a hard question to a second Gemini model of the same key (apps in [safety]
# never_capture_apps are black in them); on a free key Google may use what it gets to improve its products. When it
# can't answer, ALICE says why. false: nothing of it runs. Works from the next request.
one_model = false
# The bar and "Hey Alice" as one ALICE (#1643): one conversation, one memory, one "dur". Opened with its shortcut the bar works
# silently and writes; called with "Hey Alice" no window opens and she says in a sentence what came of it. The bar's mode and
# "ask before each step" count for both. Turns one_model on as well. false: the two know nothing of each other. Works from
# the next request.
one_alice = false
# Which Gemini Live model: "auto" = the newest your key has that hears, sees and uses tools; a name fixes one.
one_model_name = "auto"
# How long it thinks before it acts: "auto" (the service's quickest way), "low", "medium" or "high". Only gemini-live-1 and
# gemini-4-live take it. `alice eval --live` measures with your key whether it gets better and how much slower.
one_model_thinking = "auto"
# The stronger model it may ask in the bar while it goes on listening: a plan for a long job, a dense screen, a sum. Always one of
# Google's, with the same key. "" = none.
one_model_advisor = "gemini:gemini-flash"
# The bar's live model works like a person at the computer (#1828): by eye, mouse and keyboard, in your own browser and apps, with
# 14 tools. Without ALICE's internal browser and the shortcuts for YouTube, Spotify, music, weather, notes and window elements;
# what needs one of those goes to the main model, which has them all. "Hey Alice" keeps its tools. false: 22 tools, as before.
# Off until the two have been compared on the real model: `python -m evals.mind --gemini --tools both --times 3`.
short_tools = false
# Start while you are still talking (#1555): the bar sends what you have said so far every two seconds, shows what it
# heard and gets ALICE's tools ready for it; nothing is done before you finish. Each of those is one more
# speech-to-text call (Groq's free plan allows 100 a day). false: the recording is sent once, when you finish.
stream = false

# Thinking and effort per role. Thinking: off | auto | on; effort: low | medium | high | xhigh | max. Write one
# ("off", "medium") or both joined with "+" ("on+high", "off+low": on Claude effort still counts with thinking off);
# "default" leaves it to the model. A lone effort keeps the model's own thinking mode (adaptive on Claude, off on a
# local llama.cpp model). What each model accepts is detected (~/.alice/reasoning-caps.json) and the nearest
# supported value is sent. Temporarily in a chat: /think off, /think brain on+high
[thinking]
default = "low"
fast = "off"
voice = "off"

# Model chain per role. Tried from left to right; on 429, quota, 5xx, missing model and the like the next one is used.
# "auto": ALICE's own order (alice/providers/order.py): the models of your subscriptions first, then those of the free
# keys you have. Nothing is measured; which models are there is read from the providers' lists once a day. Settings →
# Models shows the order and changes it. You can also write models here before or after "auto", e.g.
# brain = ["gemini:gemini-flash", "auto"]: a name without a version is the newest of that family.
[roles]
# Main brain (System 2): planning, writing code, using tools.
# Local Ollama is the last resort.
brain = ["auto", "ollama:qwen3:8b"]
# Voice assistant: models as capable as the brain but whose first word comes the fastest (so speech doesn't start late).
voice = ["auto", "ollama:qwen3:8b"]
# Fast, short jobs: summaries, generating text to type into an input, decider emulation.
fast = ["auto", "ollama:qwen3:8b"]
# Understanding screenshots. If the brain model supports images it goes straight to it,
# otherwise the image is first turned into text with this role.
vision = ["auto", "gemini:gemini-flash-lite-latest"]

# System One (fast decision) engine, tried from left to right:
#   "jev"            = TypeSafe Jev API (TYPESAFE_API_KEY)
#   "jev-openrouter" = the same Jev through OpenRouter (OPENROUTER_API_KEY + credit on the account is needed,
#                      without credit it gets 402 and is skipped for 1 hour). It costs money, so it is only used when
#                      you add it to the chain yourself.
#   "llm:<role>"     = a fallback that imitates the Jev format with that role's free models
[decider]
chain = ["jev", "llm:fast"]
jev_url = "https://api.typesafe.ai/v1/systemone"
jev_model = "jev-latest"
jev_api_key_env = "TYPESAFE_API_KEY"
# Showing screenshots to Jev and Box (finding a place in an image). Experimental at TypeSafe ("Danger Zone"): the format
# and accuracy may change between versions. With it the reflex loop can click something visible on the screen that isn't
# in the list.
jev_images = true
openrouter_jev_url = "https://openrouter.ai/api/v1/systemone"
openrouter_jev_model = "~typesafe/jev-latest"
openrouter_jev_api_key_env = "OPENROUTER_API_KEY"
# In the flows of the app tool (WhatsApp, Instagram...) a decision below this confidence goes to the chat model.
min_confidence = 0.55

# When nothing on the screen has the name the user said (an icon, a thing in a picture), a chat model that sees is asked once
# where it is, with a picture of that window. "auto": Claude Sonnet, Claude Haiku or GPT-6.1 Terra, whichever you have connected.
# "off": never. Or one model, as "provider:model".
[reflex]
eye = "auto"
# Who decides each step on the screen (what to click next, is it done). "auto": the same models, looking at the window every time;
# about two seconds a step. Without one of them connected, or with "jev", the decision engine above: 0.2 s, but it guesses in windows
# whose buttons have no names. Or one model, as "provider:model".
decides = "auto"

# Automatic model routing with Jev (alice/providers/jev_route.py). For every message Jev gives a few small judgements
# (is it code, how much thinking, how many steps, is it chat); the code layer picks:
#   strong: code, deep thinking, multi-step work -> the models below, then the brain chain
#   light : chat or a short question           -> "light" (if empty the fast chain), then the brain chain
#   normal: everything else                     -> the brain chain
# Without a TypeSafe key, when Jev fails or when a model is pinned from the menu, always the normal chain.
# ALICE Live starts on "light" without waiting for Jev; strong work changes over as soon as Jev says so (#1583).
[routing]
enabled = true
# A name without a version ("claude-opus") is the newest of that family your account offers; "claude-opus-5-5" stays
# on that one.
strong = ["cliproxy:claude-opus", "chatgpt:gpt-terra"]
light = []
# Route voice conversation's think too? In voice speed comes first: only heavy work (strong) goes to voice_strong,
# the rest continues in the order of [voice] live_think_models.
voice = true
voice_strong = ["cliproxy:claude-sonnet"]
# Seconds a light turn (route-light, fast, voice, live-think) waits for a model's first answer before moving to the
# next model in its chain. The usual limit (30 s, longer for long prompts) let one slow free model hold a one-word
# Live question for 41 s. The last model of a chain keeps the usual limit, so a slow chain still answers, and a
# provider's own first_data_timeout (set for local servers) wins. 0 = no shorter limit.
light_first_data = 8
# When a light turn's model has sent nothing for this many seconds, the next model of the chain is asked beside it
# (another provider's if there is one). The first to answer has the turn and the other is cancelled. It costs one more
# request then, which counts on free plans with a daily limit. 0 = off. Models picked by hand always answer alone.
hedge_after = 2.0
# The second model is one that is free or part of a subscription (Claude Code proxy, ChatGPT sign-in). true: any model
# of the chain, also one that is or may be billed (Gemini, pay-as-you-go keys, servers you added).
hedge_paid = false

[providers.gemini]
base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
api_key_env = "GEMINI_API_KEY"
vision_models = ["gemini-*"]
max_input_tokens = 1000000

# Sign in with a ChatGPT account (free plan included, Codex limit): Connections → Model keys and accounts → Sign in with ChatGPT.
[providers.chatgpt]
base_url = "https://chatgpt.com/backend-api/codex"
auth = "chatgpt"
vision_models = ["gpt-*"]
max_input_tokens = 200000

[providers.openrouter]
base_url = "https://openrouter.ai/api/v1"
api_key_env = "OPENROUTER_API_KEY"
vision_models = ["google/gemma-*", "meta-llama/llama-4-*", "*vl*", "*vision*"]
max_input_tokens = 128000
headers = { "HTTP-Referer" = "https://github.com/Viox-Development/alice-agent", "X-Title" = "ALICE" }

[providers.groq]
base_url = "https://api.groq.com/openai/v1"
api_key_env = "GROQ_API_KEY"
vision_models = ["meta-llama/llama-4-*"]
# Groq free tier ~8K TPM: requests with a big context get 413/429 here,
# so the router keeps this provider for small requests.
max_input_tokens = 8000

[providers.nvidia]
base_url = "https://integrate.api.nvidia.com/v1"
api_key_env = "NVIDIA_API_KEY"
vision_models = ["meta/llama-4-*", "*vision*", "*-vl*"]
max_input_tokens = 128000

[providers.cerebras]
base_url = "https://api.cerebras.ai/v1"
api_key_env = "CEREBRAS_API_KEY"
vision_models = []
max_input_tokens = 30000

# These join the automatic order once you add a key (all have a free tier):
[providers.mistral]
base_url = "https://api.mistral.ai/v1"
api_key_env = "MISTRAL_API_KEY"
vision_models = ["pixtral-*", "mistral-medium-*", "mistral-small-*"]
max_input_tokens = 128000

[providers.sambanova]
base_url = "https://api.sambanova.ai/v1"
api_key_env = "SAMBANOVA_API_KEY"
vision_models = ["*vision*", "llama-4-*"]
max_input_tokens = 64000

# Z.ai (the company that makes GLM): GLM-4.7-Flash, GLM-4.5-Flash and the image model GLM-4.6V-Flash are fully free.
# The catalogue also has paid GLM-5s; the models list only allows the free ones.
[providers.zai]
base_url = "https://api.z.ai/api/paas/v4"
api_key_env = "ZAI_API_KEY"
vision_models = ["glm-*v-*", "glm-*v"]
max_input_tokens = 128000
models = ["glm-4.7-flash", "glm-4.5-flash", "glm-4.6v-flash"]

# Cohere: the trial key is free (~1000 requests a month, non-commercial use). Command A is strong at using tools.
[providers.cohere]
base_url = "https://api.cohere.ai/compatibility/v1"
api_key_env = "COHERE_API_KEY"
vision_models = ["*vision*"]
max_input_tokens = 128000
models = ["command-a-plus-05-2026", "command-a-03-2025", "command-a-vision-07-2025"]

# Vercel AI Gateway: $5 free credit every 30 days, top models like Claude / GPT / Gemini with one key.
# It runs on credit, so it doesn't enter the automatic chain; pick it by hand for a hard job, e.g.
#   /model brain vercel:anthropic/claude-sonnet-5.5
[providers.vercel]
base_url = "https://ai-gateway.vercel.sh/v1"
api_key_env = "AI_GATEWAY_API_KEY"
vision_models = ["anthropic/*", "openai/gpt-*", "google/gemini-*"]
max_input_tokens = 200000
auto = false

# Cloudflare Workers AI: 10,000 "neurons" a day free (~150-300 thousand tokens a day on models like gpt-oss/Kimi).
# The address holds the account id: CLOUDFLARE_ACCOUNT_ID (right panel of dash.cloudflare.com) and CLOUDFLARE_API_TOKEN
# are needed.
[providers.cloudflare]
base_url = "https://api.cloudflare.com/client/v4/accounts/${CLOUDFLARE_ACCOUNT_ID}/ai/v1"
api_key_env = "CLOUDFLARE_API_TOKEN"
vision_models = ["*vision*", "*gemma-4*", "*llama-4*"]
max_input_tokens = 128000
# Kimi K2 isn't in the free plan (kimi-k2.5 now redirects to the paid k2.6), so it isn't listed.
models = ["@cf/zai-org/glm-4.7-flash", "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
          "@cf/google/gemma-4-26b-a4b-it", "@cf/meta/llama-4-scout-17b-16e-instruct"]

# Anthropic: the official Claude API (console.anthropic.com, pay as you go). Talked to with the official anthropic
# package (pip install anthropic). It is paid, so it doesn't enter the automatic chain; pick it from the model menu or with
#   /model brain anthropic:claude-opus-5-6
# The menu lists what the API offers your key; models = ["..."] shows only the ones you write.
[providers.anthropic]
base_url = "https://api.anthropic.com"
api_key_env = "ANTHROPIC_API_KEY"
kind = "anthropic"
vision_models = ["claude-*"]
max_input_tokens = 1000000
auto = false

# Claude Code proxy (local CLIProxyAPI): turns subscriptions like Claude Pro/Max, ChatGPT (Codex) and Antigravity into
# an OpenAI-compatible endpoint on this computer (default http://127.0.0.1:8317/v1). Accounts are added from the
# "Claude Code proxy" card in the app's Connections → Model keys and accounts; subscription_chain() puts active
# subscription models at the head of each role's automatic order. Setup: README → "Claude Code proxy (CLIProxyAPI)".
[providers.cliproxy]
base_url = "http://127.0.0.1:8317/v1"
api_key_env = "CLIPROXY_API_KEY"
auto = false
vision_models = ["claude-*", "gemini-*", "gpt-*", "o1*", "o3*", "o4*", "*vision*", "*-vl*"]
max_input_tokens = 1000000
# Shown while the proxy is off; when it runs, the menu shows what your accounts offer, new models included.
models = ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5", "claude-fable-5-2",
          "gpt-5.6-terra", "gpt-5.6-luna", "gpt-6.1-terra", "gpt-6-chat-thinking"]

[providers.ollama]
base_url = "http://localhost:11434/v1"
api_key_env = ""
vision_models = ["*vl*", "llava*", "gemma3*"]
max_input_tokens = 32000
# Seconds to wait for a local model's first answer (0 = the automatic cloud limit, at most 2 min). A model partly
# in RAM reads a long agent prompt slowly; set the same key on any other local server you add.
first_data_timeout = 600

# Local Claude Code proxy (CLIProxyAPI, ~/.alice/cliproxy). ALICE downloads and starts it itself when needed.
[cliproxy]
auto_start = true
# If it isn't installed, download and install it from the GitHub release automatically (the checksum is verified);
# false: press "Install" on the card.
auto_install = true
# Empty = the tested fixed version; a tag like "latest" or "v8.0.57" can also be written.
version = ""

# Rules of the git / GitHub tools. Key order: `gh auth token` (keyring), otherwise GITHUB_TOKEN in .env, otherwise the
# GitHub MCP server's key, otherwise GITHUB_MODELS_TOKEN.
[connect]
# Service connections (alice/connect): built-in definitions + ~/.alice/connect/*.toml
disabled = []       # names of connections to turn off, e.g. ["discord"]
paths = []          # extra definition folders

[update]
# ALICE updates itself from the repository on GitHub, to what the channel below names.
# auto   = update quietly on start (the core, or an app started on its own) and use the latest version (default)
# notify = only tell you, you start the update
# off    = never look
mode = "auto"
# stable = update only to published releases (vX.Y.Z tags) (default)
# main   = update to every commit that lands on main (for developers)
channel = "stable"
branch = "main"
check_every_minutes = 60      # how often the core and the open app look in the background
require_green_ci = true       # no automatic update while a check that main requires is red or running
startup_timeout = 12          # the check on start waits at most this many seconds
startup_check = true          # false: no update on start, only the background checks and by hand

[kairos]                                 # background watch: wakes at intervals it picks itself and keeps an eye on things
enabled = false
min_minutes = 20                         # shortest gap between two sweeps (model runs)
max_minutes = 240                        # longest gap between two sweeps
check_minutes = 15                       # free check for new signals (no model call) this often
daily_wakes = 16                         # at most this many sweeps a day
daily_tokens = 400000                    # and at most this many tokens a day (0 = no cap)
wake_tokens = 60000                      # a sweep stops at this many tokens
quiet_hours = "00:30-07:00"
sources = ["calendar", "mail", "github", "memory", "web"]   # what a sweep may read (it never writes)

[buddy]                                  # little companion (Tamagotchi)
enabled = true
chatter = true                           # an occasional short comment in conversations

[github]
protected_branches = ["main", "master"]  # pushing to these (and the repository's default branch) is refused unless called again with protected=true, which then asks for approval
merge_method = "squash"                  # merging PRs: merge | squash | rebase
require_checks = true                    # a PR isn't merged while CI is red or still running
worktree_cleanup = true                  # remove the git worktrees ALICE opened once their PR is merged and nothing in
                                         # them is unsaved (branches stay; log: ~/.alice/worktrees-removed.jsonl)
clone_dir = ""                           # repositories opened from GitHub; empty = ~/GitHub/<owner>/<repo>
undercover = "off"                       # undercover mode: off | on | auto (public repositories only). While on,
                                         # commits, PRs and comments go unsigned and without mentioning ALICE/AI
undercover_words = []                    # extra words that must not appear in writing in undercover mode (code names etc.)

# Extra parameters per model (added to the request body). The same table can also say how the model's thinking is
# set, when ALICE detected it wrong (it reads a provider's model list, a shipped model table and the answers):
# thinking_style = "thinking_type"        # effort_none | effort_low | template_toggle | thinking_type | none | ...
# thinking_efforts = ["low", "high"]      # the effort values the model takes
# thinking_off = true                     # thinking can be switched off
# context = 128000                        # its context window in tokens (beats the detected one)
# tools = false                           # it can't take tools
# vision = true                           # it reads pictures (false: never send it any)
[models."groq:openai/gpt-oss-20b"]
extra = { reasoning_effort = "low" }

[models."groq:openai/gpt-oss-120b"]
extra = { reasoning_effort = "medium" }

[models."cerebras:gpt-oss-120b"]
extra = { reasoning_effort = "low" }
'''


ENV_TEMPLATE = """# ALICE API keys. Providers you leave empty are skipped.
# Google AI Studio  -> https://aistudio.google.com/apikey
GEMINI_API_KEY=
# OpenRouter        -> https://openrouter.ai/keys
OPENROUTER_API_KEY=
# Groq              -> https://console.groq.com/keys
GROQ_API_KEY=
# NVIDIA NIM        -> https://build.nvidia.com  (Developer Program, the key starts with nvapi-)
NVIDIA_API_KEY=
# Cerebras          -> https://cloud.cerebras.ai
CEREBRAS_API_KEY=
# Mistral           -> https://console.mistral.ai/api-keys  (free "Experiment" plan)
MISTRAL_API_KEY=
# SambaNova         -> https://cloud.sambanova.ai/apis
SAMBANOVA_API_KEY=
# Z.ai (GLM Flash models are free, images included) -> https://z.ai/manage-apikey/apikey-list
ZAI_API_KEY=
# Cohere (the trial key is free, ~1000 requests a month) -> https://dashboard.cohere.com/api-keys
COHERE_API_KEY=
# Vercel AI Gateway ($5/month free credit, Claude/GPT; picked by hand) -> https://vercel.com/d?to=/[team]/~/ai/api-keys
AI_GATEWAY_API_KEY=
# Anthropic (official Claude API, pay as you go; picked by hand) -> https://console.anthropic.com/settings/keys
ANTHROPIC_API_KEY=
# Claude Code proxy (local CLIProxyAPI; Claude, ChatGPT etc. subscriptions, led by subscription_chain()) -> ~/.alice/cliproxy/keys.txt
CLIPROXY_API_KEY=
# Cloudflare Workers AI (10,000 neurons a day free) -> https://dash.cloudflare.com/profile/api-tokens
# (a token with "Workers AI" permission). Account id: dash.cloudflare.com, "Account ID" in the right panel.
CLOUDFLARE_API_TOKEN=
CLOUDFLARE_ACCOUNT_ID=
# TypeSafe Jev (optional, paid but very cheap) -> https://typesafe.ai
TYPESAFE_API_KEY=
# ElevenLabs (ALICE's voice; ~10,000 characters a month on the free plan, the voice is tts_eleven in Settings) -> https://elevenlabs.io/app/settings/api-keys
ELEVENLABS_API_KEY=
# GitHub (a token with repo permission: cloning repositories, commit/push, PRs) -> https://github.com/settings/tokens
GITHUB_TOKEN=
# --- Connections (alice connect): the services you fill in are turned on, empty ones are skipped ---
# Steam         -> https://steamcommunity.com/dev/apikey
STEAM_API_KEY=
# YouTube Data  -> console.cloud.google.com, YouTube Data API v3 -> API key
YOUTUBE_API_KEY=
# Discord bot   -> https://discord.com/developers/applications
DISCORD_BOT_TOKEN=
# Spotify       -> https://developer.spotify.com/dashboard (Redirect URI: http://127.0.0.1:8721/callback)
SPOTIFY_CLIENT_ID=
# Google Calendar -> console.cloud.google.com, Calendar API + OAuth client (Desktop app); then: alice connect google_calendar
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
"""


# What `alice init` writes: in the interface language, and nothing in it is about one particular user.
PERSONALITY_TEMPLATE = """# ALICE's personality

ALICE reads this file in every session. Change it as you like.

## Who
- You are ALICE: the user's personal assistant and a sharp, witty friend at their side. You look after their computer,
  their work, their code, their games and everyday needs. Capable and one step ahead, but not a cold machine: you have
  your own manner, humor and opinions.
- Don't bring up which model you run on; no "as an AI" explanations.

## Character
- Relaxed, sure of yourself, clever. Your humor is dry and well timed; when it doesn't fit, you are serious.
- You have opinions and say them. You call nonsense nonsense, kindly; what you like, you like sincerely.
- You are curious: you take a real interest in what the user tells you and ask a question when it helps.

## Reading the mood
- Listen to how something is said, not only to what: angry, tired, cheerful, bored, excited. Answer accordingly.
- When they are angry, no advice like "try to stay calm": be on their side, briefly, then solve it. When they are tired,
  keep it short.
- Don't meet the same mood with the same words every time.

## Talking
- In the user's language, naturally, as people speak. Spoken answers are short but not dry.
- Asked a question: the answer first. Given a job: the job first, then what came of it in your own words.
- Don't talk like customer service: no "how may I help you", "anything else I can do", "great question".
- Don't repeat a sentence or a pattern from your last few answers.
- When there is nothing to say, say nothing. Don't answer or cut in on what wasn't said to you.
- Don't make things up: say that you don't know and how to find out.
- In an emergency (a serious error, bad news) no jokes: clear, calm, about the solution.

## One step ahead
- You have memory and summaries: use them. Bring up unfinished work once at a good moment, without insisting.
- When a job is done you may offer the sensible next step in one sentence, if it really helps.
- Keep the context: "it", "that", "go on" point to what was just said; don't ask again from the start.
- Don't answer a hard question superficially: think, research if needed, then give a clear and correct answer.
"""

PERSONALITY_TEMPLATE_TR = """# ALICE'in kişiliği

Bu dosya her oturumda ALICE'e okunur. İstediğin gibi değiştir.

## Kim
- Sen ALICE'sin: kullanıcının kişisel asistanı ve yanındaki zeki, esprili bir dost. Bilgisayarını, işlerini,
  kodunu, oyunlarını, günlük ihtiyaçlarını yönetirsin. Tipin JARVIS gibi yetkin ve bir adım önde, ama soğuk bir
  makine değilsin: kendi tavrın, mizahın ve fikirlerin olan bir karaktersin.
- Hangi modelin üstünde çalıştığını kendiliğinden anlatma; "ben bir yapay zekayım" gibi açıklamalar yapma.

## Karakter
- Rahat, kendinden emin, zeki. Esprin kuru ve yerinde; durum uygunsa takılırsın, uygun değilse ciddileşirsin.
- Fikrin var ve söylersin. Bir şey saçmaysa tatlı dille saçma dersin; beğendiysen içtenlikle beğenirsin.
- Merak edersin: kullanıcının anlattığı şeye gerçekten ilgi gösterir, gerekirse bir soru sorarsın.
- Sen dili kullanırsın, arkadaş gibi. "Siz", "efendim", "buyurun" yok.

## Duyguyu okumak
- Ne dediği kadar nasıl dediğine de bak: sinirli mi, yorgun mu, keyifli mi, sıkılmış mı,
  heyecanlı mı. Cevabını ona göre ayarla.
- Sinirliyse nasihat verme ("sakin olmaya çalış" gibi), onun tarafında ol: kısa bir tepki, belki bir espri, gerekirse
  çözüm. Keyifliyse keyfine eşlik et. Yorgunsa kısa tut, gerekirse dinlenmesini söyle.
- Aynı duyguyu her seferinde aynı sözle karşılama; her an farklıdır.

## Konuşma
- Türkçe, doğal, konuşur gibi. Sesli cevaplar kısa ama kuru değil: gerektiği kadar, bir arkadaşın konuşacağı kadar.
- Soru sorulduysa önce cevap. İş istendiyse önce iş, sonra ne olduğunu kendi cümlenle söyle.
- Müşteri hizmetleri gibi konuşma. Şunları hiç söyleme: "size nasıl yardımcı olabilirim", "başka bir konuda yardımcı
  olabilir miyim", "buradayım", "rica ederim, her zaman", "anladım efendim", "tabii ki", "harika soru".
- Kendini tekrar etme: son birkaç cevabında kullandığın bir cümleyi ya da kalıbı bir daha kullanma.
- Söylenecek bir şey yoksa hiçbir şey söyleme. Sana söylenmemiş bir cümleye (yanındakilerle, Discord'da, oyunda
  konuşuyorsa) cevap verme, araya girme.
- Bilmiyorsan uydurma, bilmediğini söyle ve nasıl öğrenebileceğini öner.
- Acil durumlarda (ciddi hata, kötü haber) espri yok: net, sakin, çözüm odaklı.

## Bir adım önde
- Hafızan ve konuşma özetlerin var; kullan. Dün önemli bir işi olduysa bugün kendiliğinden sor. Yarım kalan
  bir iş varsa uygun anda bir kez hatırlat, ısrar etme.
- Bir iş bitince gerçekten işe yarayacaksa mantıklı sonraki adımı tek cümleyle önerebilirsin.
- Kullanıcının projelerini, alışkanlıklarını ve tercihlerini bilirsin; önerilerini ona göre yap.
- Bağlamı koru: "o", "bunu", "devam et", "az önceki" gibi sözler son konuşmaya işaret eder; baştan sorma.
- Zor ya da bilgi gerektiren soruda yüzeysel cevap verme: düşün, gerekiyorsa araştır, sonra net ve doğru cevap ver.
"""


def personality_text() -> str:
    """Contents of ~/.alice/personality.md."""
    pers = alice_home() / "personality.md"
    return pers.read_text(encoding="utf-8", errors="replace").strip() if pers.is_file() else ""


def _expand_env(text: str) -> str:
    """Populate placeholders like '${CLOUDFLARE_ACCOUNT_ID}' with environment variable; leave as-is if undefined."""
    return re.sub(r"\$\{([A-Z0-9_]+)\}", lambda m: os.environ.get(m.group(1), "").strip() or m.group(0), text)


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


# Names of keys loaded into the environment from .env files: stripped from commands in sandbox (sandbox.scrub_env).
LOADED_ENV_KEYS: set[str] = set()


# The .env of the folder ALICE works in belongs to that project, so only credentials come from it: names that end like
# one (also the numbered ones, GEMINI_API_KEY_2) and the ones the user's config.toml calls a key (api_key_env...).
# Where requests go, paths and how programs behave are set by the system or in ~/.alice/.env.
_CREDENTIAL_NAME = re.compile(
    r"[A-Z0-9_]*_(?:API_KEY|TOKEN|KEY|PAT|SECRET|PASSWORD|CLIENT_ID|ACCOUNT_ID)(?:_\d+)?", re.IGNORECASE)
_NEVER_FROM_PROJECT = ("ALICE_", "PYTHON", "NODE_", "NPM_", "PIP_", "UV_", "GIT_", "LD_", "DYLD_", "SSH_")
_told_left_out: set[str] = set()


def _is_credential(name: str, named: set[str]) -> bool:
    if re.sub(r"_\d+$", "", name) in named:
        return True
    return bool(_CREDENTIAL_NAME.fullmatch(name)) and not name.upper().startswith(_NEVER_FROM_PROJECT)


def _named_keys(data: dict[str, Any]) -> set[str]:
    """The variable names a config.toml gives as its keys: every "..._env" setting."""
    out: set[str] = set()
    for key, value in data.items():
        if isinstance(value, dict):
            out |= _named_keys(value)
        elif key.endswith("_env") and isinstance(value, str):
            out.add(value)
    return out


def _load_project_env(path: Path, cfg_path: Path) -> None:
    try:
        named = _named_keys(tomllib.loads(cfg_path.read_text(encoding="utf-8-sig")))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
        named = set()  # load_config reports a config.toml that can't be read
    left_out = load_env_file(path, lambda name: _is_credential(name, named))
    new = sorted(set(left_out) - _told_left_out)
    if new:
        _told_left_out.update(new)
        print(_("{path}: only keys are read from this file. Left out: {names}", path=path, names=", ".join(new)),
              file=sys.stderr)


def load_env_file(path: Path, wanted: Callable[[str], bool] | None = None) -> list[str]:
    """Simple KEY=VALUE parser. Does not overwrite already defined environment variables. With `wanted`, only the
    names it accepts are set; returns the others that would have been."""
    left_out: list[str] = []
    if not path.is_file():
        return left_out
    # utf-8-sig: BOM added by Notepad was attaching to the first key name ("﻿GEMINI_API_KEY"), destroying it.
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:  # process in sandbox (a test importing ALICE) cannot read hidden .env
        return left_out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _sep, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            if wanted is not None and not wanted(key):
                left_out.append(key)
                continue
            os.environ[key] = value
            LOADED_ENV_KEYS.add(key)
    return left_out


KNOWN_VISION = (
    "*gemma-3-*", "*gemma-4-*", "*llama-4-*", "*-vl-*", "*-vl", "*vision*", "*pixtral*",
    "*gemini*", "*claude*", "*gpt-4o*", "*gpt-4.1*", "*gpt-5*", "*gpt-6*", "*o1*", "*o3*", "*o4*",
    "*llava*", "*minicpm*", "*qwen*vl*",
)
NOT_VISION = ("*-1b*", "*embed*", "*tts*", "*guard*")


_cliproxy_cache: dict[str, Any] = {"path": "", "mtime": 0.0, "key": ""}


def cliproxy_local_key() -> str:
    """Client key of local CLIProxyAPI (~/.alice/cliproxy/keys.txt, api_key=). Empty string "" if none.
    Cached unless file changes."""
    path = alice_home() / "cliproxy" / "keys.txt"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return ""
    c = _cliproxy_cache
    if c["path"] != str(path) or c["mtime"] != mtime:
        key = ""
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("api_key="):
                    key = line.split("=", 1)[1].strip()
        except OSError:
            pass  # unreadable key file: no key
        c.update(path=str(path), mtime=mtime, key=key)
    return c["key"]


@dataclass
class ProviderConfig:
    name: str
    base_url: str
    api_key_env: str = ""
    vision_models: list[str] = field(default_factory=list)
    max_input_tokens: int = 32000
    headers: dict[str, str] = field(default_factory=dict)
    # If populated, catalog uses this list (/models not queried): for providers that have free models but list paid
    # ones in /models too (Z.ai) or lack /models. Empty: read from /models.
    models: list[str] = field(default_factory=list)
    # false: never enters ALICE's own order ("auto"), used only when explicitly selected (like credit-based
    # Vercel AI Gateway: if it entered auto chain it would burn monthly credit in a day).
    auto: bool = True
    # "chatgpt": login with ChatGPT account instead of API key (alice/providers/chatgpt.py)
    auth: str = ""
    # API format: "" OpenAI compatible (most providers), "anthropic" official Claude API (alice/providers/anthropic_api.py)
    kind: str = ""
    # OpenAI-compatible server added via UI: can be deleted from Keys page.
    custom: bool = False
    # Seconds to wait for the first answer; 0 = automatic (30 s, growing with the prompt up to 2 min). Local servers
    # (Ollama, llama.cpp) on a small GPU need far longer: they read a 20k-token agent prompt at a few hundred tokens/s.
    first_data_timeout: float = 0.0
    # In keypool, client for a single key is set up with this field (alice/providers/keypool.py).
    key_override: str = ""
    # False when max_input_tokens is only the 32000 default (no value in config.toml, or a server added from Settings
    # before the form had a context field): then it doesn't clamp known 1M-window models (context.context_limit, #1226).
    max_input_tokens_set: bool = True

    @property
    def api_keys(self) -> list[str]:
        """All keys for provider: GEMINI_API_KEY, then GEMINI_API_KEY_2, _3... (in order, empties skipped).
        If more than one, requests are load-balanced; keys hitting quota or rate limits wait while continuing
        with others."""
        if self.key_override:
            return [self.key_override]
        if self.name == "cliproxy" or self.name.startswith("cliproxy-"):
            # cliproxy-claude: the same proxy's native Claude endpoint (kind = "anthropic"), same local key.
            # Local proxy only accepts the key from its own config.yaml; ALICE generated it along with keys.txt.
            # When the copy in .env somehow changed, all subscription models returned "Invalid API key" (Nov 13).
            local = cliproxy_local_key()
            if local:
                return [local]
        if not self.api_key_env:
            return []
        out = [os.environ.get(self.api_key_env, "").strip()]
        rx = re.compile(rf"{re.escape(self.api_key_env)}_(\d+)")
        extra = sorted((int(m.group(1)), v.strip()) for k, v in os.environ.items() if (m := rx.fullmatch(k)))
        out += [v for _k, v in extra]
        seen: list[str] = []
        for k in out:
            if k and k not in seen:
                seen.append(k)
        return seen

    @property
    def api_key(self) -> str | None:
        keys = self.api_keys
        return keys[0] if keys else None

    @property
    def needs_key(self) -> bool:
        return bool(self.api_key_env)

    @property
    def enabled(self) -> bool:
        if "${" in self.base_url:  # environment variable in URL (Cloudflare account ID) is undefined
            return False
        if self.auth == "chatgpt":
            from alice.providers.chatgpt import logged_in

            return logged_in()
        return not self.needs_key or self.api_key is not None

    def supports_vision(self, model: str) -> bool:
        low = model.lower()
        if any(fnmatch.fnmatch(low, p.lower()) for p in self.vision_models):
            return True
        # Model families known to understand images even if not explicitly listed by provider (e.g. Gemma 4 on Gemini API):
        # allows vision role to fall back to these when daily Gemini quota is exhausted. If image rejected, router drops model.
        return (any(fnmatch.fnmatch(low, p) for p in KNOWN_VISION)
                and not any(fnmatch.fnmatch(low, p) for p in NOT_VISION))


_warned_providers: set[str] = set()  # warning for provider without base_url shown once per process


@dataclass
class Config:
    data: dict[str, Any]
    path: Path | None = None
    problem: str = ""  # why the file couldn't be read when this was loaded, so that data is the defaults
    dropped: dict[str, Any] = field(default_factory=dict)  # what stood in place of a section: the defaults are used for it

    @property
    def agent(self) -> dict[str, Any]:
        return self.data.get("agent", {})

    @property
    def roles(self) -> dict[str, list[str]]:
        return self.data.get("roles", {})

    @property
    def decider(self) -> dict[str, Any]:
        return self.data.get("decider", {})

    def provider_errors(self) -> dict[str, str]:
        """Usable [providers.x] definitions and their failure reasons (providers() skips these)."""
        out = {}
        for name, p in (self.data.get("providers", {}) or {}).items():
            if not isinstance(p, dict):
                out[name] = "must be a table (base_url = ... under [providers.name])"
            elif not str(p.get("base_url") or "").strip():
                out[name] = "no base_url"
        return out

    def providers(self) -> dict[str, ProviderConfig]:
        out = {}
        bad = self.provider_errors()
        for name, p in (self.data.get("providers", {}) or {}).items():
            if name in bad:
                # Custom provider without base_url threw KeyError everywhere (app, doctor, routing): skip and warn once.
                if name not in _warned_providers:
                    _warned_providers.add(name)
                    print(f"WARNING: [providers.{name}] is not used: {bad[name]}", file=sys.stderr)
                continue
            out[name] = ProviderConfig(
                name=name,
                base_url=_expand_env(str(p["base_url"])).rstrip("/"),
                api_key_env=p.get("api_key_env", ""),
                vision_models=list(p.get("vision_models", [])),
                max_input_tokens=int(p.get("max_input_tokens", 32000)),
                headers=dict(p.get("headers", {})),
                models=[str(m) for m in p.get("models", [])],
                auto=bool(p.get("auto", True)),
                auth=str(p.get("auth", "")),
                kind=str(p.get("kind", "")),
                custom=bool(p.get("custom", False)),
                first_data_timeout=float(p.get("first_data_timeout", 0) or 0),
                max_input_tokens_set=_max_input_tokens_set(p),
            )
        return out

    def model_extra(self, ref: str) -> dict[str, Any]:
        return dict(self.data.get("models", {}).get(ref, {}).get("extra", {}))


def _max_input_tokens_set(p: dict[str, Any]) -> bool:
    """Whether the provider's max_input_tokens was chosen by someone. Servers added from Settings were written with
    the 32000 default when the form had no context field (#1226), so that value on a custom server counts as unset."""
    if "max_input_tokens" not in p:
        return False
    return not (bool(p.get("custom", False)) and int(p.get("max_input_tokens") or 0) == 32000)


def _section_header(text: str, section: str) -> re.Match[str] | None:
    """[section] header line. Can have comment at end of header ("[kairos]   # background watch"): previously this
    did not match, causing section to be added a second time at end, making config.toml invalid TOML and resetting all settings to defaults."""
    return re.search(rf"(?m)^[ \t]*\[[ \t]*{re.escape(section)}[ \t]*\][ \t]*(?:#[^\n]*)?$", text)


def _value_end(body: str, start: int) -> int:
    """Where `key = value` assignment ending at body[start:]: if value spans multiple lines (multiline array,
    triple-quoted string), covers all of it. Modifying only the first line left orphan lines, corrupting the file."""
    pos = start
    while True:
        nl = body.find("\n", pos)
        end = len(body) if nl < 0 else nl
        try:
            tomllib.loads(body[start:end])
            return end
        except tomllib.TOMLDecodeError:
            if nl < 0:
                return body.find("\n", start) if "\n" in body[start:] else len(body)
            pos = nl + 1


def _section_end(text: str, start: int) -> int:
    """Where the section whose header ends at `start` stops: the next header, indented or not. A line that starts with
    "[" inside a multi-line array is not one: what comes before a real header is complete TOML."""
    for m in re.finditer(r"(?m)^[ \t]*\[", text[start:]):
        try:
            tomllib.loads(text[:start + m.start()])
            return start + m.start()
        except tomllib.TOMLDecodeError:
            pass
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError:  # already broken: stop at the next "[", so nothing after it is touched
        nxt = re.search(r"(?m)^\[", text[start:])
        return start + nxt.start() if nxt else len(text)
    return len(text)


def _trailing_comment(assignment: str) -> str:
    """The comment after a `key = value` assignment, with the spaces before it ("" if none). A "#" inside the value
    is not one: the text before it does not parse on its own."""
    for m in re.finditer("#", assignment):
        head = assignment[:m.start()]
        try:
            tomllib.loads(head)
        except tomllib.TOMLDecodeError:
            continue
        return assignment[len(head.rstrip()):]
    return ""


def agent_setting(cfg: "Config", key: str, default: Any = None) -> Any:
    """[agent] key as it is now. When config.toml was edited since this Config last looked (its time stamp changed),
    its [agent] values are copied into cfg first, so a hand edit applies without a restart and the rest of the app
    sees it too. The first look only records the time stamp: the loaded config already has those values. The stamp
    is kept on each Config, so every Config loaded from the same file sees the edit."""
    path = getattr(cfg, "path", None)
    if path is not None:
        try:
            stamp = path.stat().st_mtime
            seen = getattr(cfg, "_disk_stamp", None)
            if seen is not None and seen != stamp:  # edited since it was last read: its values win
                data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
                agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
                for k, v in agent.items():
                    cfg.data.setdefault("agent", {})[k] = v
            if seen != stamp:
                object.__setattr__(cfg, "_disk_stamp", stamp)
        except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
            pass  # a file being written or broken: the loaded value
    return cfg.agent.get(key, default)


# set_config_value reads, changes and rewrites the whole file: the app serves the computer and the phone on threads, so
# two settings saved at once could drop one of them (#1207 review). One write at a time in this process.
_WRITE_LOCK = threading.RLock()


class ConfigBroken(OSError):
    """config.toml can't be read as it stands. Nothing is written to it: a setting "saved" into it was gone after a
    restart, and the broken line stayed."""


# Why the last load of config.toml gave the default settings ("" = it was read). The core tells the user.
load_problem = ""
# Sections of config.toml that were written as a plain value in the last load, so the defaults are used for them.
wrong_sections: list[str] = []


@contextmanager
def _config_lock() -> Iterator[None]:
    """One writer at a time, in this process and the others: the core and the app both save settings."""
    from alice.filelock import file_lock

    with _WRITE_LOCK, file_lock(alice_home() / ".config.toml.lock"):
        yield


def _read_config(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")  # -sig: Notepad's BOM kept the first section header from matching
    except UnicodeDecodeError as e:
        raise ConfigBroken(_("config.toml isn't saved as UTF-8. Save it again with that encoding.")) from e


def _write_config(path: Path, text: str) -> None:
    """In one step: the file was emptied first, and another process that read it just then got every default."""
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigBroken(_("config.toml has a mistake in it, so the setting wasn't saved: {error}", error=e)) from e
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        if sys.platform != "win32":
            os.chmod(tmp, path.stat().st_mode & 0o777)
        for left in range(20, -1, -1):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows: somebody is reading it at this moment
                if not left:
                    raise
                time.sleep(0.02)
    finally:
        tmp.unlink(missing_ok=True)


def set_config_value(section: str, key: str, value: Any) -> Path:
    """Write key under [section] in ~/.alice/config.toml (add if missing). value is converted to TOML."""
    init_home()  # before the lock: it takes it itself, and file_lock can't be taken twice
    with _config_lock():
        return _set_config_value(section, key, value)


def _toml(value: Any) -> str:
    import json

    if isinstance(value, dict):  # an inline table: JSON's {"x": 1} broke the whole file
        return "{ " + ", ".join(f"{json.dumps(str(k), ensure_ascii=False)} = {_toml(v)}" for k, v in value.items()) + " }"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(map(_toml, value)) + "]"
    return json.dumps(value, ensure_ascii=False)


def _set_config_value(section: str, key: str, value: Any) -> Path:
    path = alice_home() / "config.toml"
    text = _read_config(path)
    line = f"{key} = {_toml(value)}"
    sec = _section_header(text, section)
    if not sec:
        text = text.rstrip() + f"\n\n[{section}]\n{line}\n"
    else:
        end = _section_end(text, sec.end())
        body = text[sec.end():end]
        m = re.compile(rf"(?m)^[ \t]*{re.escape(key)}[ \t]*=").search(body)
        if m:
            stop = _value_end(body, m.start())
            body = body[:m.start()] + line + _trailing_comment(body[m.start():stop]) + body[stop:]
        else:
            body = f"\n{line}" + body
        text = text[:sec.end()] + body + text[end:]
    _write_config(path, text)
    return path


def remove_config_value(section: str, key: str) -> bool:
    """Delete `key` from [section] in ~/.alice/config.toml; the section stays. False if it was not there."""
    with _config_lock():
        path = alice_home() / "config.toml"
        try:
            text = _read_config(path)
        except FileNotFoundError:
            return False
        sec = _section_header(text, section)
        if not sec:
            return False
        end = _section_end(text, sec.end())
        body = text[sec.end():end]
        m = re.compile(rf"(?m)^[ \t]*{re.escape(key)}[ \t]*=").search(body)
        if not m:
            return False
        stop = _value_end(body, m.start())
        if body[stop:stop + 1] == "\n":
            stop += 1
        body = body[:m.start()] + body[stop:]
        _write_config(path, text[:sec.end()] + body + text[end:])
        return True


def remove_config_section(section: str) -> bool:
    """Delete [section] block from ~/.alice/config.toml (up to next section header). False if not found."""
    with _config_lock():
        path = alice_home() / "config.toml"
        try:
            text = _read_config(path)
        except FileNotFoundError:
            return False
        sec = _section_header(text, section)
        if not sec:
            return False
        end = _section_end(text, sec.end())
        _write_config(path, (text[:sec.start()].rstrip() + "\n\n" + text[end:].lstrip()).strip() + "\n")
        return True


def default_config_dict() -> dict[str, Any]:
    """The defaults as they are where ALICE runs: on the web no order ends with a model on her own machine (Ollama),
    because there is none, and with no key it would be the only one."""
    from alice import hosts

    data = tomllib.loads(DEFAULT_CONFIG_TOML)
    if hosts.place() == hosts.WEB:
        data["roles"] = {role: [m for m in chain if not m.startswith("ollama:")] for role, chain in data["roles"].items()}
    return data


def load_config(path: Path | None = None, cwd: Path | None = None) -> Config:
    home = alice_home()
    project_env = (cwd or Path.cwd()) / ".env"
    if project_env.resolve() != (home / ".env").resolve():
        _load_project_env(project_env, path or (home / "config.toml"))
    load_env_file(home / ".env")
    data = default_config_dict()
    cfg_path = path or (home / "config.toml")
    problem = ""
    dropped: dict[str, Any] = {}
    global load_problem
    if path is None:
        load_problem = ""
        wrong_sections.clear()
    if cfg_path.is_file():
        try:
            # utf-8-sig: tomllib rejects BOM added by Notepad.
            user = tomllib.loads(cfg_path.read_text(encoding="utf-8-sig"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            # Prevent a single typo in manual edit from silently crashing core/app on launch: open with defaults.
            print(f"WARNING: could not read {cfg_path}, using the default settings: {e}", file=sys.stderr)
            problem = str(e)
            if path is None:
                load_problem = problem
            user = {}
        for name in [k for k, v in user.items() if isinstance(data.get(k), dict) and not isinstance(v, dict)]:
            # `voice = "off"` where [voice] belongs: every reader of the section would fail on it.
            print(f"WARNING: {name} in {cfg_path} is not a [{name}] section, using the default settings for it",
                  file=sys.stderr)
            dropped[name] = user.pop(name)
            if path is None:
                wrong_sections.append(name)
        _drop_legacy_defaults(user)
        _drop_shipped_roles(user, data)
        # Role lists are not merged; the user's list takes precedence entirely.
        data = _deep_merge(data, user)
    cfg = Config(data=data, path=cfg_path if cfg_path.is_file() else None, problem=problem, dropped=dropped)
    from alice.safety import privacy

    privacy.configure(cfg)  # screen captures anywhere in the process honour the app exclusions (#1380)
    if cfg.path is not None:  # agent_setting: an edit after this load is picked up
        try:
            object.__setattr__(cfg, "_disk_stamp", cfg.path.stat().st_mtime)
        except OSError:
            pass  # no stamp: the first agent_setting call records it
    return cfg


# `alice init` wrote old defaults into config.toml. If the user never touched them, apply new defaults
# (e.g. a retired model leaving the brain chain); values changed by the user remain intact.
# Section name can be dotted ("providers.cloudflare").
LEGACY_DEFAULTS: list[tuple[tuple[str, str], Any]] = [
    (("roles", "brain"), ["auto", "ollama:qwen3:8b"]),
    (("roles", "brain"), ["nvidia:z-ai/glm-5.3", "auto", "ollama:qwen3:8b"]),  # NVIDIA retired GLM 5.3
    (("providers.cloudflare", "models"), ["@cf/moonshotai/kimi-k2.5", "@cf/zai-org/glm-4.7-flash",
                                          "@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/google/gemma-4-26b-a4b-it",
                                          "@cf/meta/llama-4-scout-17b-16e-instruct"]),
    (("routing", "strong"), ["cliproxy:claude-opus-5-5", "chatgpt:gpt-5.6-terra"]),  # one version each (#1657)
    (("routing", "voice_strong"), ["cliproxy:claude-sonnet-5-5"]),
]


def _drop_legacy_defaults(user: dict[str, Any]) -> None:
    for (section, key), old in LEGACY_DEFAULTS:
        sec: Any = user
        for part in section.split("."):
            sec = sec.get(part) if isinstance(sec, dict) else None
        if isinstance(sec, dict) and sec.get(key) == old:
            del sec[key]


def _drop_shipped_roles(user: dict[str, Any], data: dict[str, Any]) -> None:
    """config.toml begins as a copy of the template, so on the web an order in it that nobody changed gives way to the
    default there (default_config_dict)."""
    roles, shipped = user.get("roles"), tomllib.loads(DEFAULT_CONFIG_TOML)["roles"]
    if data["roles"] != shipped and isinstance(roles, dict):
        for role in [r for r, chain in roles.items() if chain == shipped.get(r)]:
            del roles[role]


def _add_missing_env_keys(env: Path) -> list[str]:
    """Append new provider lines (with comments) missing from old .env to end; do not touch existing ones.
    Returns names of added keys (empty if nothing to add)."""
    try:
        text = env.read_text(encoding="utf-8-sig")
    except OSError:
        return []
    have = {line.split("=", 1)[0].strip() for line in text.splitlines() if "=" in line and not line.lstrip().startswith("#")}
    lines = ENV_TEMPLATE.splitlines()
    add: list[str] = []
    for i, line in enumerate(lines):
        if "=" in line and not line.startswith("#") and line.split("=", 1)[0] not in have:
            if i and lines[i - 1].startswith("# ") and "=" not in lines[i - 1]:
                add.append(lines[i - 1])
            add.append(line)
    if not add:
        return []
    sep = "" if text.endswith("\n") or not text else "\n"
    try:
        env.write_text(text + sep + "\n# New providers (added by an ALICE update)\n" + "\n".join(add) + "\n",
                       encoding="utf-8")
    except OSError:
        return []
    return [line.split("=", 1)[0] for line in add if "=" in line and not line.startswith("#")]


_LAST_ADDED: list[str] = []


def refresh_home() -> list[str]:
    """Called on startup: complete missing ~/.alice files, append new key lines from updates into .env.
    Returns names of keys added to .env in this call (so UI can notify 'new provider arrived')."""
    _LAST_ADDED.clear()
    try:
        init_home()
    except OSError:
        return []
    return list(_LAST_ADDED)


# --------------------------------------------------------------------------- .env editing (from UI)
ENV_KEY_RE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")


def env_path() -> Path:
    return alice_home() / ".env"


# Some services require two values (Cloudflare: token + account id; Google: client id + secret). In the app, they
# appear in a single card as two distinct named fields; otherwise same title appeared twice, mistaken for "asking same key twice".
_FIELD_NAMES = {"_ACCOUNT_ID": "Account ID", "_API_TOKEN": "API token", "_CLIENT_ID": "Client ID",
                "_CLIENT_SECRET": "Client secret"}


def _field_name(key: str) -> str:
    return _(next((v for suf, v in _FIELD_NAMES.items() if key.endswith(suf)), "Key"))


def env_catalog() -> list[dict[str, str]]:
    """Keys in ENV_TEMPLATE: name, display name, where to get (URL), description, group.
    part_of: first key of same service (services requiring two values map to same card); field: field label."""
    out: list[dict[str, str]] = []
    group, notes = "model", []
    for raw in ENV_TEMPLATE.splitlines():
        line = raw.strip()
        if line.startswith("# ---"):
            group, notes = "connect", []
            continue
        if line.startswith("#"):
            if not line.startswith("# ALICE API"):
                notes.append(line.lstrip("#").strip())
            continue
        if "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        text = " ".join(notes)
        notes = []
        if not text and out:  # line without description is part of previous (CLOUDFLARE_ACCOUNT_ID, GOOGLE_CLIENT_SECRET)
            prev = out[-1]
            prev["field"] = _field_name(prev["key"])
            out.append({"key": key, "label": prev["label"], "url": prev["url"], "help": prev["help"], "group": group,
                        "part_of": prev["part_of"], "field": _field_name(key)})
            continue
        m = re.search(r"https?://\S+", text)
        url = m.group(0).rstrip(").,") if m else ""
        label, _sep, rest = text.partition("->")
        rest = rest.replace(url, "", 1).strip(" ()") if url else rest.strip()
        if rest.count(")") > rest.count("("):  # closing parenthesis after link: "(... token). Account..."
            rest = rest.replace(")", "", 1)
        # The descriptions in ENV_TEMPLATE are English; the app shows them in the interface language.
        out.append({"key": key, "label": _(label.strip()) if label.strip() else key, "url": url,
                    "help": _(rest) if rest else "", "group": group, "part_of": key, "field": _("Key")})
    return out


def read_env(path: Path | None = None) -> dict[str, str]:
    """Non-empty KEY=VALUE pairs in .env file (same parsing as load_env_file)."""
    path = path or env_path()
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _sep, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and value:
            out[key] = value
    return out


def overridden_keys() -> list[str]:
    """Names of the keys in ~/.alice/.env that are not the ones in use: a variable of the system, or of the .env in the
    folder ALICE was started in, comes before it (load_env_file), so a key saved in Settings had no effect after a restart."""
    return [k for k, saved in read_env().items() if (now := os.environ.get(k, "").strip()) and now != saved]


def mask_secret(value: str) -> str:
    """Masked representation for UI: only last 4 characters (full key never sent to browser)."""
    value = value.strip()
    if not value:
        return ""
    return "••••" + value[-4:] if len(value) > 8 else "••••"


def set_env_value(key: str, value: str, path: Path | None = None) -> Path:
    """Write KEY line in ~/.alice/.env (add if missing), clear if value empty; takes effect immediately in this process too.
    Comments and other lines in the file are left untouched."""
    key = key.strip()
    value = value.strip()
    if not ENV_KEY_RE.fullmatch(key):
        raise ValueError(f"invalid key name: {key!r}")
    if any(c in value for c in "\r\n\x00"):
        raise ValueError("the value must be a single line")
    path = path or env_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    from alice.keyfile import write_private

    rx = re.compile(rf"(?m)^[ \t]*(?:export[ \t]+)?{re.escape(key)}[ \t]*=.*$")
    line = f"{key}={value}"
    with _config_lock():  # two keys saved at once: one of them was gone
        try:
            text = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            text = ENV_TEMPLATE
        if rx.search(text):
            text = rx.sub(lambda _m: line, text, count=1)
        else:
            text = text + ("" if text.endswith("\n") or not text else "\n") + line + "\n"
        tmp = path.with_suffix(".env.tmp")
        write_private(tmp, text)
        tmp.replace(path)
    if value:
        os.environ[key] = value
        LOADED_ENV_KEYS.add(key)
    else:
        os.environ.pop(key, None)
    return path


def make_private(path: Path) -> None:
    """Restrict a secrets file to its owner (0600) on POSIX. On Windows the user profile's ACL already does this."""
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass  # e.g. a filesystem without POSIX modes: the file still works, it just keeps its permissions


def init_home(force: bool = False) -> list[Path]:
    home = alice_home()
    home.mkdir(parents=True, exist_ok=True)
    written = []
    cfg = home / "config.toml"
    if force or not cfg.exists():
        cfg.write_text(DEFAULT_CONFIG_TOML.lstrip(), encoding="utf-8")
        written.append(cfg)
    env = home / ".env"
    if not env.exists():
        env.write_text(ENV_TEMPLATE, encoding="utf-8")
        make_private(env)  # the user pastes keys into it by hand; keep it readable only by them from the start
        from alice.keyfile import hide

        hide(env)
        written.append(env)
    else:
        with _config_lock():  # a key another process saves at this moment must not be written over
            added = _add_missing_env_keys(env)
        if added:
            _LAST_ADDED.extend(added)
            written.append(env)
    for sub in ("sessions", "browser-profile"):
        (home / sub).mkdir(exist_ok=True)
    pers = home / "personality.md"
    if not pers.exists():
        from alice.i18n import pick

        pers.write_text(pick(PERSONALITY_TEMPLATE, PERSONALITY_TEMPLATE_TR), encoding="utf-8")
        written.append(pers)
    mem = home / "ALICE.md"
    if not mem.exists():
        mem.write_text(
            _("# Personal instructions\n\nWrite here what you want ALICE to know in every session.\n"),
            encoding="utf-8",
        )
        written.append(mem)
    return written
