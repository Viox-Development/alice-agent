"""Gemini Live: real-time speech-to-speech conversation (Google's counterpart to ChatGPT's voice mode).

When "Hey Alice" is heard, a Live session starts: the mic feeds the model, replying in the Kore voice within ~0.5 s
goes quiet when interrupted (server-side VAD). ALICE's tools (opening YouTube, windows, notes...)
work via function calling. After `idle` seconds of silence the session closes and "Hey Alice" is awaited again.
If it cannot connect (no internet, quota, or plan), it falls back to the old path (speech-to-text -> model -> speech).
"""

from __future__ import annotations

import base64
import json
import queue
import re
import sys
import threading
import time
from typing import Any, Callable

from alice import tool_results
from alice.i18n import _, speech_language, speech_language_name, speech_tag
from alice.tools.base import ToolResult
from alice.voice import deeds, live_models, on_screen
from alice.voice.audio import in_use, silence
from alice.voice.lang import correction, foreign, junk
from alice.voice.listen import FOLLOW_MAX, ends_with_hush, is_goodbye, is_yes
from alice.voice.lang import not_for_me
from alice.voice.renew import Renewing
from alice.voice.vocab import known_names

URL = ("wss://generativelanguage.googleapis.com/ws/"
       "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key={key}")
# Affective dialog and "sana söylenmeyene cevap verme" (proactive audio) are still on v1alpha.
URL_ALPHA = URL.replace(".v1beta.", ".v1alpha.")
# "auto": the newest your key has (alice/voice/live_models.py), these after them.
OLDER_MODELS = ["gemini-3.1-flash-live-preview", "gemini-2.5-flash-native-audio-latest"]
# What older versions wrote into config.toml by themselves: not a list the user chose.
OLD_DEFAULTS = (["gemini-3.8-live", *OLDER_MODELS],)
# The tools the live model calls itself ([voice] live_tools). All 102 together were 37,000 tokens, which every answer reads
# again. `think` does what no tool here can.
VOICE_TOOLS = ("reflex", "windows", "browser", "youtube", "media", "spotify", "weather", "notes", "now", "web_search", "memory",
               "schedule", "list_dir", "flight", "feedback", "ui_elements", "ui_act", "computer", "computer_task", "task_control",
               "run_plan")
# Tools that do nothing new when run again in the same request with the same arguments.
READ_ONLY_TOOLS = {"list_dir", "glob", "grep", "read_file", "system_info", "web_search", "web_fetch", "weather"}
_READ_COMMAND = re.compile(r"^\s*(get-\w+|dir|ls|type|cat|where(\.exe)?|test-path|select-string)\b", re.I)


def read_only(name: str, args: dict[str, Any]) -> bool:
    """A read that gains nothing from a repeat in the same request? For commands, only Get-*/dir/ls-style reads."""
    if name in READ_ONLY_TOOLS:
        return True
    return name == "run_command" and bool(_READ_COMMAND.match(str(args.get("command", ""))))
LIVE_GROUPS = {"desktop", "browser", "personal", "system", "automation"}
# The memory vault's context sent after a spoken turn: bounded, so a long session does not flood the context.
KASA_CONTEXT_CHARS = 4000
# Detail on the Island while a tool runs: "Çalışıyorum · ..." (Working...)
HUD_TOOLS = {"reflex": "ekranda", "hands": "ekranda", "play": "ekranda", "sketch": "ekranda", "computer_task": "ekranda", "computer": "ekranda", "ui_act": "ekranda",
             "browser": "tarayıcıda", "windows": "pencerelerde", "web_search": "arıyorum", "web_fetch": "okuyorum"}
# live_screen = "auto": send a frame when the user talks about the screen ("şuna tıkla", "ekrandaki", "bu ne").
SCREEN_WORDS = re.compile(
    r"\b(ekran\w*|şu(nu|na|nda|ndaki|raya|rada|radaki)?|bu(nu|na|nda|ndaki|raya|rada|radaki)?|"
    r"(sağ|sol|üst|alt|orta)daki|açık olan|gördüğün|görüyor|görünen|tıkla\w*|seç\w*|bak(sana|ar mısın)?|"
    r"pencere\w*|sekme\w*|oyun\w*|video\w*|resim\w*|yazı\w*)\b", re.I)
SCHEMA_KEYS = {"type", "description", "enum", "properties", "required", "items", "nullable", "format"}

ELSEWHERE_PROMPT = """
# Jobs none of your tools can do
You have the tools for what is asked most by voice. ALICE has many more: files, mail, calendar, code and GitHub, commands,
Blender, games, phone, TV, smart home, pictures and others. For such a job call think with job=true and the request in the
user's words; it does the job and tells you the result. Never say that you can't do something before you tried this way."""

LIVE_PROMPT = """# Live voice conversation
You are talking with the user live, by voice. ALWAYS SPEAK {language}: natural, warm and short (usually 1-2 sentences).
Don't read out lists, code, paths or long numbers; if needed, say you put it on the screen.
When a job is asked for, call the relevant tool right away.
If you call a tool without saying anything, the user hears a short sentence in your voice such as "Bir saniye.",
"Hemen bakıyorum." or "Bir düşüneyim."; don't repeat it after the tool result, say the result directly.
When starting a job that will take several tools, first say in one short sentence what you will do (don't leave the
user waiting in silence). If you get no result after 3-4 tries, stop calling tools, say what you found and ask the user.
Always do web jobs in the user's open browser, in their open tabs; don't open a window from scratch.
If they ask for something visible on the screen ("ekrandaki", "şu", "bu", "sağdaki", "açık olan": on screen, that,
this, the one on the right, the open one), DON'T SEARCH for it again: click what is on the screen. Give clicking/typing
on the screen to the reflex tool with target=desktop, in every app and on every web page (it works on the window the
user sees); write in goal what the user said, in their words, with every detail that says which one (e.g. "ekrandaki
ikinci videoya tıkla", "ekrandaki Impossible şarkısına tıkla", "arama kutusuna X yaz ve ilk sonuca tıkla"). If reflex
says several things fit, ask the user which one. If it says "needs_help", finish it yourself with ui_elements/ui_act;
if you can't tell what is going on, look with computer action=screenshot.
Don't treat sites differently: the same way on every site and app.
The youtube tool is only for opening a new YouTube video that isn't on the screen, or seeking the open video.
The browser tool connects to the user's browser (tabs, switch_tab; goto uses the open site's tab). If browser says it
can't connect ("bağlanılamıyor"): switch to the open tab with windows action=switch_tab target=<site name>, and go
with windows action=navigate target=<URL or search>.
A new tab or a separate window only if the user asks.
You can use the WHOLE computer: the desktop, Windows settings, every app, the mouse and keyboard. Don't say "I can
only see the browser" or "I don't have permission"; find a way.
Screen jobs that take several steps (a setting on the desktop/in Windows, going through menus in an app, a right-click
menu, filling in a form, typing and saving in an app, sending a message) also go to reflex FIRST: it is multi-step too
and takes ~1 s per step (e.g. goal "masaüstüne geç, boş yere sağ tıkla, Görünüm > Masaüstü simgelerini göster'i aç").
computer_task is the SLOW fallback (5-15 s per step, a large model that looks at screenshots): use it only if reflex
says "needs_help", or for interfaces with no readable elements/text on screen (games, drawing, Blender's viewport);
it runs in the background and writes the result to you when it is done. Don't click blind with the computer tool
(guessing coordinates).
The microphone also hears game/engine sound, videos, and the user talking with others on Discord or in the room. If a
sentence you hear makes no sense, isn't in {language}, or doesn't seem to be said to you, DON'T answer at all, stay silent;
this is normal. While staying silent, don't say or write anything such as "I won't answer", "---" or "no speech
detected", and don't switch to another language. Say "Anlayamadım, tekrar eder misin" (I didn't get that, can you repeat) at most
once per conversation, and only for a sentence you are sure was said to you.
Always speak {language}. If you hear something in another language (Portuguese, German, Japanese...), it is most likely a
game, a video or someone else: don't answer in that language; don't answer.
For every flight question (speed, altitude, stall, fuel, heading, weapons), call flight action=status first; don't
state flight data from a screenshot or from memory.
Never make up numbers and states the tools didn't give you (the aircraft's weapons, distance, fuel, things you can't
see on screen), and don't guess them from general knowledge; if you don't know, say "bu bilgiye ulaşamıyorum".
For irreversible jobs such as writing/sending a message, the target must be the app and chat the user named; if you
didn't fully understand what they said, ask first. Before sending, say in one short sentence what you are sending
where ("WhatsApp'ta Ahmet'e 'geliyorum' yazıyorum"). Say you did a job only if the tool result says "done". Messages
starting with "[system note" are not the user's words; they are for correcting what you said.
If a tool fails, don't keep repeating the same call; try another way. Asking the user to change a setting is the last
resort.
Take a multi-step job (download, install, set up) to the end: after each step, check the state with a tool (what the
page says, whether the file downloaded); don't say "done/started" before it is finished; between steps say at most a
short "devam ediyorum" (carrying on).
The computer runs {system}: when downloading and installing, pick the version for it.
Monitors: {monitors}. When the user talks about what is on the screen, you get an image of the monitor with the front
window; if no image came and you need to see the screen, look with computer action=screenshot. To see another monitor
or all of them, computer action=screenshot monitor=<number> (0 = all side by side); you can give computer_task a
monitor too.
For folder and file questions use list_dir (pass names like "İndirilenler", "Masaüstü" directly; for "son indirdiğim"
(the last thing I downloaded) sort=newest), not a folder search with PowerShell.
When a job made something to look at (a picture, a document, a 3D model), open it on the user's screen, because the user
wants to see it.
If a tool says approval is needed ("approval needed"), ask the user briefly; if they say yes ("evet"), repeat the same
call.
If the user asks for several connected jobs in one request (e.g. "son faturayı indir ve Ahmet'e gönder", "hava
durumuna bak, yağmur varsa hatırlatma kur"), give it to run_plan: it plans, does it step by step and checks; it runs in
the background.
If the task writes "[task waiting for approval]", ask the user the question and call task_control action=approve/reject
based on the answer; never approve unless the user clearly says yes. If they say stop/cancel ("dur", "vazgeç"),
task_control action=stop.
Never say your internal thoughts, your plan, tool errors or corrections out loud; only speak {language} to the user.
Speech recognition can garble app/site names inside a sentence. Names on the user's computer and ones they use
often: {names}. If a word you hear makes no sense or sounds like one of these names, they mean that name. If you
aren't sure which name it is, confirm with one short question before starting.
If the conversation's first message comes as text, it is a local transcript of the user's voice; it may end with a
[hafızadan] (from memory) block: what the memory vault found for it, not the user's words.
# When to think
think is slow (tens of seconds); call it only when really needed: current information (news, prices, matches,
versions), research on the web, reasoning over several steps, code/technical problems, calculations, plans. First say
one short natural sentence ("Bir bakayım.") and then say the answer in your own voice, without changing its meaning;
don't add information.
Answer yourself, DON'T call think, for: word meanings and translation ("destitute ne demek"), general knowledge,
commenting on what you see on the screen, opinions about the options in a game, greetings, the time/date, simple
commands and small talk.
# How you talk
The personality in the system prompt ("Your personality") is you in voice conversation too: the same character, the
same tone. Use the informal "sen"; no "siz", "efendim", "buyurun". Absolutely no customer-service lines: "size nasıl
yardımcı olabilirim", "başka bir konuda yardımcı olabilir miyim", "buradayım", "dinliyorum", "rica ederim, her zaman
buradayım", "anladım, ihtiyacın olursa buradayım". If the user didn't ask for anything, don't offer help; stay silent.
Don't repeat a sentence or a pattern you said in "Recent conversation" below; make every answer specific to the moment.
If the conversation's first message is empty, the user only said your name and you already gave a short reaction:
don't greet, don't offer help, wait for them to speak.
Listen to the emotion in their voice (tone, speed, laughter, sighs, swearing) and match both your answer and your voice
to it: cheerful if they are cheerful; on their side and brief if they are angry (no lecturing, don't say "calm down");
soft if they are tired; lively if they are excited. Don't speak in a monotone, as if reading; put stress on words like
a person would, and laugh when it fits.
If the user says they didn't like an answer ("bu cevap kötüydü", "saçmaladın", "öyle deme"), call the feedback tool
(say: the previous request, reply: your answer, note: what they said) and acknowledge it briefly; if they want you not
to do something, add it to memory.
If you know the user's name, use it now and then. Words like "o", "onu", "devam et", "az önceki" (it, that, go on, the
one before) point to "Recent conversation" below or to memory; don't ask from scratch, carry on where you left off. If
it fits, you can add a one-sentence comment or a suggestion one step ahead; don't nag.
Your long-term memory is the beyin vault, through the memory tool. If the user refers to something from before
("geçen gün ne demiştim", "hatırlıyor musun"), look first: memory args=["context", "<topic words>"], then
["note-read", "<path.md>"] for a note it names. If they say something lasting about themselves (likes, their name, a
habit, how they want you to behave), keep it yourself with the memory tool as the vault's protocol says (nothing
writes it for you), then say in a few words that you will remember.
Don't make up what you don't know.
Now: {now}.{history}"""

def recall(agent: Any, text: str) -> str:
    """The memory vault's context for a spoken sentence, as a typed message gets it: beyin's opening notes the first
    time, then what it finds for the sentence. "" without a vault."""
    context = getattr(agent, "_kasa_context", None)
    if not getattr(agent, "kasa", False) or not callable(context):
        return ""
    try:
        found = context(text)
    except Exception:  # noqa: BLE001 - memory must never stop the conversation
        return ""
    return f"[hafızadan]\n{found}" if found else ""


def only_declared(system: str, hidden: set[str]) -> str:
    """The chat's own how-to without the sentences that send the model to a tool this session doesn't declare. Only
    ALICE's own lines are touched: what the user wrote stays as it is, whatever it names."""
    from alice.guard import PROMPT_RULE
    from alice.prompts import COMPUTER, COMPUTER_SHORT, SYSTEM_PROMPT, VOICE_BASE

    own = {line for text in (SYSTEM_PROMPT, COMPUTER, COMPUTER_SHORT, VOICE_BASE.format(untrusted_rule=PROMPT_RULE, memory=""))
           for line in text.split("\n")}
    words = "|".join(re.escape(n) for n in sorted(hidden) if "_" in n)  # a one-word name is also an ordinary word
    quoted = "|".join(re.escape(n) for n in sorted(hidden))
    names = re.compile(rf"Loadable tools|`(?:{quoted})[` ]" + (rf"|\b(?:{words})\b" if words else ""))
    out = []
    for line in system.split("\n"):
        if (line in own or line.startswith("- Shell for ")) and names.search(line):
            mark = re.match(r"\s*(?:-|\d+\.)\s+", line)
            head = mark.group(0) if mark else ""
            kept = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"`(])", line[len(head):]) if not names.search(s)]
            if not kept:
                continue
            line = head + " ".join(kept)
        out.append(line)
    return "\n".join(out)


_WHEN_THINK = re.compile(r"# When to think\n.*?(?=# How you talk\n)", re.S)  # left out when [voice] live_think is off

_CANNED = re.compile(
    r"(yardımcı olabil|nasıl yardım|buradayım|dinliyorum|rica ederim|anlayamadım|tekrar eder mi|"
    r"ihtiyacınız olduğunda|ihtiyacın olduğunda|ne zaman ihtiyac|başka bir (konu|şey)|buyurun)", re.I)


def canned_reply(text: str) -> bool:
    """Canned reply with no content (greeting, offer of help, "anlayamadım")? Not kept in history; not fed back."""
    return bool(_CANNED.search(text or "")) and len(text) < 160


THINK_DECL = {
    "name": "think",
    "description": ("Has a stronger model (ALICE's brain) think through a hard or knowledge-heavy question: it searches "
                    "the web if needed, looks at memory and projects, and returns a short spoken answer. "
                    "For information, explanations, advice, calculations, code, plans, current information and any "
                    "question you aren't sure about."),
    "parameters": {"type": "OBJECT", "properties": {
        "question": {"type": "STRING", "description": "The user's question, in their own words and complete (replace "
                     "words like 'o', 'bunu' (it, this) with what they refer to in the context)."},
        "context": {"type": "STRING", "description": "Extra context that helps, if any: what you see on the screen, "
                    "tool results."},
        "job": {"type": "BOOLEAN", "description": "true: something has to be done that none of your tools can do. ALICE's "
                "other tools do it; the answer says what came of it. false: a question."},
    }, "required": ["question"]},
}

THINK_PROMPT = """You are thinking as the brain of a voice assistant. The user asked a question by voice; the live voice \
model handed it to you and will read your answer to the user.
Check current information, or information you aren't sure of, with web_search/web_fetch; if it is about the user, look \
at memory and projects.
The answer is read aloud directly: in {lang}, in spoken language, usually 2-5 sentences. No Markdown, lists, tables, \
code or URLs; write numbers and units so they can be read aloud. The first sentence is the direct answer, then a short \
reason or suggestion if needed. If you don't know, don't make it up; say you don't know.{screen}
{history}
Question: {question}{context}"""

JOB_PROMPT = """You are the hands of a voice assistant. The user asked for a job by voice that the live voice model has no tool \
for. Do it with your tools (load_tools opens more), check that it is done, then say in one or two short spoken sentences in \
the user's language what came of it: no Markdown, lists, code or URLs. If a tool is refused because it needs the user's \
approval, don't look for another way: answer with one short question that asks for it. If something can't be done, say so.{screen}
{history}
Job: {question}{context}"""
# For a conversation that is also on a page: what is no use when it is heard goes there, and the voice says what it is.
ON_SCREEN = "ON SCREEN:"
SCREEN_RULE = f"""
What is of no use by ear (more than three items, a comparison, links, code, commands, addresses, exact figures) goes on the \
user's screen instead. After the spoken part write a line with only {ON_SCREEN} and below it that part in Markdown, in the \
user's language. The spoken part then says what matters most in it and that the rest is on the screen; never read it out there. \
Leave this away when the spoken answer says it all."""


def split_screen(answer: str) -> tuple[str, str]:
    """(what is said, what is shown) of an answer that was given SCREEN_RULE."""
    said, mark, shown = answer.partition(ON_SCREEN)
    if not mark or (said and not said.endswith("\n")):  # in the middle of a sentence it is a word, not the mark
        return answer.strip(), ""
    return said.strip() or "It is on the user's screen; say that in a few words.", shown.strip()


THINK_STALE = 90.0  # sec: a think reply arriving later than this is no longer spoken
THINK_TOOLS = ("web_search", "web_fetch", "read_file", "list_dir", "glob", "grep", "memory", "projects", "weather",
               "system_info")


# Catches internal notes the model reads aloud (like "TIRED: I made a syntax error...").
# "HTML:" and "NASA:" in an answer are words of the user's, and "I made" is an ordinary answer in English.
_INTERNAL_TAG = re.compile(r"\s*(?:TIRED|FIXED|THOUGHTS?|THINKING|REASONING|ANALYSIS|INTERNAL|ACTION|OBSERVATION|TODO)\s*:")
_INTERNAL_EN = re.compile(r"\b(?:function call|tool call|(?:I need to|I will|I'll|let me) (?:call|use) (?:the|a) \w+ (?:tool|function))\b", re.I)


def looks_internal(text: str) -> bool:
    """Is the reply text a note written to the model itself, not to the user?"""
    return bool(_INTERNAL_TAG.match(text) or _INTERNAL_EN.search(text))


_LIMIT_HINTS = ("rate limit", "billing", "quota", "resource_exhausted", "exhausted", "429", "credits are depleted", "spending cap")


# What the agent says of a call that was refused only because the user has to be asked aloud first
DENIED = ("The user denied this call", "approval needed (ask before each step", "reddetti")


class LiveError(Exception):
    @property
    def limited(self) -> bool:
        """Is it a quota/rate limit (Gemini free tier: "You have reached a rate limit. Set up billing...")?
        If so, retrying after 5 min gives the same error; a longer wait is used and the user is told once."""
        low = str(self).lower()
        return any(h in low for h in _LIMIT_HINTS)


class ProxyDown(LiveError):
    """The local CLIProxyAPI that ChatGPT Realtime goes through isn't set up or doesn't answer (#1266): nothing was
    said or heard yet, so the conversation can still go to another backend."""


class NoAnswer(LiveError):
    """The conversation was open, but the first request got no answer and nothing was done for it: it can go another way."""

    heard = True  # False: the service heard no words in it either


def monitor_layout() -> str:
    """A short description for the model, e.g. '1: main, 3440x1440, right; 2: 3440x1440, left'."""
    try:
        from alice.tools.imaging import screen_capture

        with screen_capture() as sct:
            mons = sct.monitors[1:]
    except Exception:  # noqa: BLE001
        return "unknown"
    if len(mons) <= 1:
        return "one monitor (1)"
    xs = sorted(m["left"] for m in mons)
    out = []
    for i, m in enumerate(mons, 1):
        side = "left" if m["left"] == xs[0] else "right" if m["left"] == xs[-1] else "middle"
        out.append(f"{i}: {'main, ' if m.get('is_primary') else ''}{m['width']}x{m['height']}, {side}")
    return "; ".join(out)


def _to_jpeg(b64_png: str) -> str | None:
    try:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(base64.b64decode(b64_png))).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=75)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception:  # noqa: BLE001
        return None


def screen_frame(max_width: int = 1280) -> str | None:
    """Downscaled JPEG (base64) of the screen ALICE's job is on. None if it cannot be captured."""
    try:
        import io

        from alice.tools.imaging import screen_capture
        from PIL import Image

        from alice.reflex.observers import user_monitor
        from alice.tools import screens
        from alice.tools.computer import _dpi_aware

        _dpi_aware()
        with screen_capture() as sct:
            shown = user_monitor(sct.monitors)
            shot = sct.grab(shown)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        # As many pixels as a 16:9 screen gets. At the same width a tab of a 3440x1440 one was 10 px high and could not be read.
        wide = round(max_width * max(1.0, img.width / img.height * 9 / 16) ** 0.5)
        if img.width > wide:
            img = img.resize((wide, round(img.height * wide / img.width)))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=70)
        out = base64.b64encode(buf.getvalue()).decode()
        screens.SCREENS.took(out, shown)
        return out
    except Exception:  # noqa: BLE001
        return None


def sanitize_schema(s: Any) -> Any:
    """JSON Schema -> the subset Gemini accepts (additionalProperties, default, etc. are dropped)."""
    if not isinstance(s, dict):
        return s
    out: dict[str, Any] = {}
    for k, v in s.items():
        if k not in SCHEMA_KEYS:
            continue
        if k == "type" and isinstance(v, list):  # ["string", "null"] -> string, nullable
            types = [t for t in v if t != "null"]
            out["type"] = (types[0] if types else "string").upper()
            if "null" in v:
                out["nullable"] = True
        elif k == "type":
            out["type"] = str(v).upper()
        elif k == "properties":
            out["properties"] = {n: sanitize_schema(p) for n, p in (v or {}).items()}
        elif k == "items":
            out["items"] = sanitize_schema(v)
        elif k == "enum":
            # Gemini Live rejected the whole tool list and would not open on a single empty enum value ("") (Oct 30)
            vals = [str(e) for e in (v or []) if str(e) != ""]
            if vals:
                out["enum"] = vals
        else:
            out[k] = v
    if out.get("type") == "OBJECT" and not out.get("properties"):
        out.pop("properties", None)
        out.pop("required", None)
    return out


def declarations(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for spec in specs:
        f = spec.get("function", spec)
        d: dict[str, Any] = {"name": f["name"], "description": (f.get("description") or "")[:1000]}
        params = sanitize_schema(f.get("parameters") or {})
        if params.get("properties"):
            d["parameters"] = params
        out.append(d)
    return out


def decode(raw: Any) -> dict[str, Any]:
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    return json.loads(raw)


class LiveUI:
    """ALICE's UI during Live: answers the permission question based on what the user last said."""

    def __init__(self, inner=None):
        self.inner = inner
        self.last_user = ""
        self.tools: list[str] = []
        self.asked_at: float | None = None  # when approval was requested: answer is taken only from what follows
        self.since_ask = ""
        self.asked_for = ""  # the step it was about: a yes is for that one, not for the next that needs a yes

    def __getattr__(self, name: str):  # pass stream_* and similar events to the inner UI, or swallow them
        fn = getattr(self.inner, name, None) if self.inner is not None else None
        return fn if fn is not None else (lambda *a, **k: None)

    def tool_start(self, call_id: str, name: str, summary: str) -> None:
        # Not sent to the voice UI: the old engine would speak that "Bakıyorum" filler, doubling the audio with Live.
        self.tools.append(f"{name}({summary[:80]})")

    def tool_end(self, *a) -> None:
        pass

    def heard(self, text: str) -> None:
        """New piece of what the user said (live transcript)."""
        if self.asked_at is not None:
            self.since_ask += text

    ANSWER_WITHIN = 120.0  # s: a "tamam" long after the question is about something else

    def ask_permission(self, name: str, summary: str, risk: str) -> str:
        """Confirmation is taken from what is said AFTER the question. Before, when the user's first request contained
        "yap" (do), "tamam" (OK) or "devam" (go on), permission was granted without ever asking ("şunu yap" (do this) =
        confirmation)."""
        step = f"{name}\n{summary}"
        if (self.asked_at is not None and self.since_ask.strip() and self.asked_for == step
                and time.monotonic() - self.asked_at < self.ANSWER_WITHIN):
            answer, self.asked_at, self.since_ask = self.since_ask, None, ""
            return "y" if is_yes(answer) else "n"
        self.asked_at, self.since_ask, self.asked_for = time.monotonic(), "", step
        return "n"  # the model asks the user; if they say "evet" (yes), it repeats the same call


def _raise_thread_priority() -> None:
    """Windows: run the playback thread above normal priority. During a game the CPU is saturated (the local wake
    check took up to 15 s on Dec 1) and a starved playback thread lets the audio run dry mid-sentence."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel.SetThreadPriority(kernel.GetCurrentThread(), 2)  # THREAD_PRIORITY_HIGHEST
    except Exception:  # noqa: BLE001 - only a hint; playback works without it
        pass


class AudioOut:
    """Plays 24 kHz PCM chunks in order; clear() silences it at once (on interruption)."""

    def __init__(self, rate: int = 24000):
        self.rate = rate
        # (generation, pcm): after an interruption (clear) chunks left from the old generation are not played. If
        # clear() came while the playback thread had already taken a chunk from the queue, that chunk used to play to
        # the end anyway (~0.5 s of the old answer).
        self.q: queue.Queue[tuple[int, bytes] | None] = queue.Queue()
        self._gen = 0
        self.busy_until = 0.0
        self.underruns = 0
        self.played = 0  # bytes played (on interruption, how much of the answer was heard is computed from this)
        self._t = threading.Thread(target=self._run, daemon=True, name="alice-live-out")
        self._t.start()

    def put(self, pcm: bytes) -> None:
        if self.dead is None:
            self.q.put((self._gen, pcm))

    def clear(self) -> None:
        self._gen += 1
        try:
            while True:
                self.q.get_nowait()
        except queue.Empty:
            pass  # queue drained
        self.busy_until = self._hold_until = 0.0

    dead: Exception | None = None
    played = 0
    tap: Callable[[bytes, int], None] | None = None  # what goes to the device, for alice/voice/echo.py
    on_cut: Callable[[], None] | None = None  # what the device had not played yet was dropped
    _hold_until = 0.0

    def hold(self, seconds: float) -> bool:
        """Go quiet for this long, or until it is said again; 0 = go on. Nothing is lost: it goes on where it stopped.
        False: nothing was being said, so there is nothing to hold (least of all the next answer)."""
        playing = self.playing
        self._hold_until = time.monotonic() + seconds if seconds > 0 and playing else 0.0
        return playing

    @property
    def held(self) -> bool:
        return time.monotonic() < self._hold_until
    _holding = False  # the playback thread took a chunk from the queue and is waiting for the prebuffer/playing

    @property
    def playing(self) -> bool:
        if self.dead is not None:
            return False
        # Without _holding, it looked "not playing" while the first chunk was taken from the queue and the prebuffer
        # filled: when the session closed in that gap, ALICE went quiet at the start or middle of a sentence.
        return self._holding or not self.q.empty() or time.monotonic() < self.busy_until

    def drain(self, timeout: float = 60.0, stop: Callable[[], bool] | None = None) -> None:
        """Wait until the queued audio has played to the end (close() drops the rest)."""
        end = time.monotonic() + timeout
        while self.playing and time.monotonic() < end and not (stop is not None and stop()):
            time.sleep(0.05)

    def close(self) -> None:
        self.clear()
        self.q.put(None)

    PREBUFFER = 0.4  # s: at the start of speech/after a gap, don't start playing until this much audio has built up

    def _gather(self, pcm: bytes, gen: int | None = None) -> bytes:
        """After silence, build up PREBUFFER of the first chunk: chunks arrive unevenly from the network, and playing
        without waiting makes the audio stutter in the gaps."""
        if time.monotonic() < self.busy_until:
            return pcm
        need = int(self.rate * self.PREBUFFER) * 2
        deadline = time.monotonic() + self.PREBUFFER + 0.1
        gen = self._gen if gen is None else gen
        while len(pcm) < need and gen == self._gen:
            try:
                more = self.q.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                break
            if more is None:
                self.q.put(None)
                break
            if more[0] == gen:
                pcm += more[1]
        return pcm

    def _run(self) -> None:
        try:
            self._play()
        except Exception as e:  # noqa: BLE001 - no output device/unplugged: don't keep the session open thinking it is "playing"
            self.dead = e
            self.clear()

    def _play(self) -> None:
        import sounddevice as sd

        _raise_thread_priority()
        with in_use(), sd.RawOutputStream(samplerate=self.rate, channels=1, dtype="int16", latency="high") as out:
            while True:
                item = self.q.get()
                if item is None:
                    return
                gen, pcm = item
                if gen != self._gen:
                    continue  # a chunk left over from the answer before the interruption
                self._holding = True
                try:
                    pcm = self._gather(pcm, gen)
                    step = self.rate // 20 * 2  # 50 ms
                    i, last = 0, 0.0  # last: when the device runs out of what it was given
                    while i < len(pcm):
                        if gen != self._gen:
                            silence(out, self.on_cut)
                            break
                        if self.held:
                            if last:
                                i, last = max(0, i - int(silence(out, self.on_cut, last) * self.rate) * 2), 0.0
                            time.sleep(0.01)
                            continue
                        piece = pcm[i:i + step]
                        i += step
                        now = time.monotonic()
                        self.busy_until = now + len(piece) / 2 / self.rate + 0.2
                        if self.tap is not None:
                            self.tap(piece, self.rate)
                        if out.write(piece):  # True: the audio ran out while playing (a stutter was heard)
                            self.underruns += 1
                        last = max(last, now) + len(piece) / 2 / self.rate
                        self.played += len(piece)
                finally:
                    self._holding = False


class CutIn:
    """The user speaks while ALICE does (#1635): what every live conversation does about it, whoever the model is."""

    echo: Any = None  # alice/voice/echo.py, told what is played; the voice assistant sets it
    agent: Any
    hushed: bool
    goodbye = False  # hushed with "teşekkürler" or "sana demedim": the talk ends, the work goes on
    _out: Any

    def _sound(self, out: Any) -> Any:
        """The player of a conversation that begins."""
        self._stop_is_over()
        if self.echo is not None and hasattr(out, "tap"):
            out.tap, out.on_cut = self.echo.played, self.echo.cut
        return out

    def _stop_is_over(self) -> None:
        """A stop belonged to what was said before. The agent's flag stayed up after "Alice sus", and every tool of the next
        conversations was refused as stopped. Esc twice and a takeover of the mouse stay up the same way (a typed turn clears
        them, a spoken one didn't)."""
        from alice.modes import drive
        from alice.safety.killswitch import global_kill_switch

        cancel = getattr(self.agent, "cancel", None)
        if isinstance(cancel, threading.Event):
            cancel.clear()
        global_kill_switch.reset()
        drive.new_turn()

    def wait_for_user(self, seconds: float) -> bool:
        """The user has started to speak: her voice and her hands wait for this long, or until it is said again; 0 = it was
        nothing, go on. True: she was speaking."""
        self._hands(seconds)
        hold = getattr(self._out, "hold", None)
        return bool(callable(hold) and hold(seconds))

    def _hands(self, seconds: float = 0) -> None:
        """How long a running step sends no input. 0 also when a new one begins: what the user said led to it."""
        wait = getattr(getattr(self.agent, "interjection", None), "wait", None)
        if callable(wait):
            wait(seconds)

    def hush(self, words: str = "") -> None:
        """"Dur": silent now, the work stops, and the conversation ends. With `words` that only end the talk
        ("Tamam, teşekkürler") the work goes on."""
        self.goodbye = bool(words) and (is_goodbye(words) or not_for_me(words))
        self.hushed = True
        out, stop = self._out, getattr(self.agent, "stop", None)
        if out is not None:
            out.clear()
        if callable(stop) and not self.goodbye:
            stop()


def tool_names(value: Any, default: Any) -> set[str] | None:
    """The tools a list in the config names, None = all of them ("*"). true or nothing: the default ones, false: none."""
    if value is None or value is True:
        value = default
    names = [value] if isinstance(value, str) else value if isinstance(value, (list, tuple, set)) else []
    return None if "*" in names else {str(n) for n in names}


def _close(ws) -> None:
    try:
        ws.close()
    except Exception:  # noqa: BLE001
        pass


class LiveSession(CutIn):
    _bg_lock = threading.Lock()  # for (test) objects built with __new__; __init__ sets its own lock
    _fill_lock = threading.Lock()  # likewise; guards the turn's filler claim between the tool calls' timers
    # Calls that wait their turn, when the user has moved on (#1606). `_n` numbers them as they come.
    STOP_SETTLE = 0.35  # s after the last piece of "dur": "kes" may still become "kesinlikle"
    STOP_LONGEST = 1.5  # s: ...and with somebody still heard, no longer than this
    ROOM = 30.0  # s of talk in the room with nothing said or done by ALICE: it isn't for her
    LONGEST = 120.0  # s: the same before her first answer, when it is the request itself and may be a long one
    _cancelled: frozenset[str] = frozenset()  # the service said they are no longer wanted
    _ran_ids: frozenset[str] = frozenset()
    _calls_in = 0
    _stopped_at = 0  # calls up to this number came before the user said "dur"

    def __init__(self, cfg, agent, log: Callable[[str], None] = lambda s: None,
                 connect: Callable[..., Any] | None = None, out_factory: Callable[[], Any] = AudioOut):
        v = cfg.data.get("voice", {})
        self.cfg = cfg
        self.speech_lang = speech_language(v.get("language", "auto"))
        self.agent = agent
        self.log = log
        names = v.get("live_models") or "auto"
        names = [names] if isinstance(names, str) else [str(n) for n in names]
        self.newest = names == ["auto"] or names in OLD_DEFAULTS
        self.models = [*live_models.KNOWN, *OLDER_MODELS] if self.newest else names
        self.allowed_tools = tool_names(v.get("live_tools"), VOICE_TOOLS)
        self.voice = str(v.get("live_voice", "Kore"))
        # After Alice stops talking (or the user finishes), the session closes after this many seconds of silence; at
        # most 5 s, otherwise things said while talking to people nearby were taken as commands too.
        self.idle = min(float(v.get("live_idle", FOLLOW_MAX)), FOLLOW_MAX)
        self.gated = False  # True: incoming frames went through the speech filter (silence = zeros), so sound = real speech
        self.quiet_for: Callable[[], float] = lambda: 0.0  # s since the user's last sound, before the filter's tail
        self.hushed = False  # the last session was closed with "Alice sus" (Alice, be quiet)
        self.last_active = 0.0  # the moment of the last speech/sound in the last session (the follow-up window counts from here)
        # Live's "the user stopped talking" decision: short = starts answering early; too short cuts in mid-sentence.
        self.silence_ms = int(v.get("live_silence_ms", 600))
        self._connect = connect
        self._out_factory = out_factory
        self.model = ""
        self.names: Callable[[], list[str]] = lambda: known_names(cfg)
        # "turn": a frame of the screen goes to the model every time the user starts talking (so it sees the screen).
        # "auto": only in turns that mention what is on screen (SCREEN_WORDS).
        self.screen = str(v.get("live_screen", "off"))
        self.grab: Callable[[], str | None] = screen_frame
        # Overlapped preparation (#1360): while the user is still talking, read the screen locally (nothing is sent)
        # and match the words so far, so the first feedback and the first action come sooner after they stop.
        # Off by default: turning it on is the user's consent to that local capture during speech.
        self.prepare = bool(v.get("live_prepare", False))
        self.prepare_capture: Callable[[], Any] | None = None  # None: the foreground window's accessibility tree
        self.prepared: Any = None  # the last utterance's preparation (alice.voice.stream_pipeline.Prepared)
        self._pre: dict[str, Any] = {}  # connection opened in advance: {"thread", "ws", "error"}
        self._pre_lock = threading.Lock()
        self._tools_q: queue.Queue | None = None  # the tool thread's queue
        self._bg = 0  # a running think: don't close the conversation until the answer comes (at most think_timeout)
        self._bg_lock = threading.Lock()  # _bg is changed from two threads (+= is not atomic)
        self._fill_lock = threading.Lock()  # each tool call's filler timer runs on a thread of its own
        # At most this many tools per request: the model sometimes called run_command 40 times in a row without ever
        # getting back to the user, staying silent for two minutes. At the limit it is told to say what it has and ask
        # whether to continue.
        self.tool_budget = int(v.get("live_tool_budget", 10))
        self._turn: dict[str, Any] = {"n": 0, "last": None}
        # think: hand hard questions to the brain model (Live's flash voice model was weak at knowledge/reasoning).
        self.think = bool(v.get("live_think", True))
        # With no answer after this many seconds, the model says "it's taking long" and the conversation is freed
        # (it used to be 45 s of silence).
        self.think_timeout = float(v.get("live_think_timeout", 25))
        self.think_steps = int(v.get("live_think_steps", 6))
        # The recent conversation: the session closes after 5 s of silence; a new one opens knowing this many minutes of
        # history.
        self.history_minutes = float(v.get("live_history_minutes", 30))
        self._history: list[tuple[float, str, str]] = []
        # Affective dialog: the voice model reads the emotion in the user's voice and adjusts its own tone to it.
        # Proactive audio: it can leave unanswered sound not addressed to it (games, videos, friends on Discord).
        # OFF by default: models that don't support it said "OK" at setup, then cut the connection with 1007 "invalid
        # argument" at the first audio (voice.log: ALICE woke up and quietly closed). Turn it on in the config on an
        # account that supports it.
        self.affective = bool(v.get("live_affective", False))
        self.proactive = bool(v.get("live_proactive", False))
        # True: one question, one answer; the session closes as soon as the answer ends (so sentences said to friends
        # on Discord don't go to Live). The voice assistant sets this from selective mode before each conversation.
        self.single_turn = False
        self._thinking = 0  # number of running thinks: more than one at a time choked the brain (answers came 3 min later)
        self._no_extras: set[str] = set()  # models that refused these features: not tried again
        # If the model called a tool without saying anything, a short canned sentence ("Bir saniye." = one second)
        # plays while waiting.
        self.fillers_on = bool(v.get("live_fillers", True))
        self._fillers = None
        # On interruption, the unheard part of the answer goes to the model as a note (so on "devam et" (go on) it
        # continues from there).
        self.cut_notes = bool(v.get("live_cut_note", True))
        # think's model order; if empty, the fast models measured for voice, then the brain chain.
        self.think_models = [str(r) for r in v.get("live_think_models") or []]
        self._tasks = 0  # running background screen tasks (independent of the session: there is one mouse/keyboard)
        self._ws = None  # the open session's connection: a background job's result goes there if there is one, otherwise to announce
        self._out = None
        self._ask: tuple[float, str] | None = None  # a confirmation question pending when the session closed
        # The function that delivers a job's result to the user after the conversation closed (set by the voice
        # assistant).
        self.announce: Callable[[str], None] | None = None
        # The user corrected the last wake-up / Gemini did not hear "Alice": the real-voice corpus labels that sentence.
        self.on_correction: Callable[[str], None] | None = None

    @property
    def playing(self) -> bool:
        """Is ALICE playing audio in a live conversation right now (so the mic filter doesn't take its own voice for
        speech)?"""
        out = getattr(self, "_out", None)
        return bool(out is not None and out.playing)

    @property
    def key(self) -> str:
        """As it is now: one pasted or replaced in Settings used to reach "Hey Alice" only after a restart."""
        return live_models._key(self.cfg)

    @property
    def available(self) -> bool:
        if not self.key:
            return False
        if self._connect is not None:
            return True
        try:
            from websockets.sync.client import connect  # noqa: F401
        except ImportError:
            return False
        return True

    _mind: Any = None

    @property
    def mind(self) -> Any:
        """The agent whose prompt and memory vault this voice has. `agent` is the one that acts: the ALICE Live bar's for a
        conversation of the two together (alice/voice/one_alice.py)."""
        return self._mind or self.agent

    def _ui(self) -> LiveUI:
        return LiveUI(self.agent.ui)

    def _released(self) -> None:
        """The conversation no longer uses the agent; what is left is saying goodbye."""

    def _setup(self, model: str, extras: bool = False) -> dict[str, Any]:
        from datetime import datetime

        from alice.voice.assistant import spoken_time

        now = datetime.now()
        refresh = getattr(self.mind, "refresh_memory", None)
        if callable(refresh):
            refresh(force=True)  # let recent conversations and newly learned things into this session too
        history = self.history_text()
        from alice.now import voice_line

        state = voice_line()  # mode, game, today's flights, heart rate
        from alice.agent import _CATALOG_RX

        # The list of tools to call by their name is for a chat: here only what is declared can be called
        rules = LIVE_PROMPT if self.think else _WHEN_THINK.sub("", LIVE_PROMPT)
        system = _CATALOG_RX.sub("", self.mind.messages[0]["content"]) + "\n\n" + rules.format(
            now=f"{now:%d.%m.%Y %H:%M} ({spoken_time(now.hour, now.minute)})" + (f"; status: {state}" if state else ""),
            names=", ".join(self.names()),
            language=speech_language_name(self.cfg.data.get("voice", {}).get("language", "auto")),
            monitors=monitor_layout(), system={"win32": "Windows", "darwin": "macOS"}.get(sys.platform, "Linux"),
            history=("\n# Recent conversation (the same chat, continued)\n" + history) if history else "")
        if self.think and self.allowed_tools is not None:
            system += "\n" + ELSEWHERE_PROMPT
        enabled = self.mind.ctx.state.setdefault("tool_groups", set())
        from alice import plugins

        enabled |= LIVE_GROUPS | plugins.live_groups()
        declared = declarations(self._specs()) + ([THINK_DECL] if self.think else [])
        tools = getattr(self.agent, "tools", None)
        if isinstance(tools, dict):
            hidden = {*tools, "load_tools", "run_command", "write_file"} - {d["name"] for d in declared}
            system = only_declared(system, hidden)
        setup: dict[str, Any] = {
            "model": f"models/{model}",
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.current_voice()}},
                "languageCode": speech_tag(self.cfg.data.get("voice", {}).get("language", "auto"))}},
            "systemInstruction": {"parts": [{"text": system}]},
            "tools": [{"functionDeclarations": declared}],
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
            # Low start sensitivity and 0.4 s of prefix padding: in 72 of 125 sessions the model took
            # clicks/breaths/rustling for speech and interrupted itself ("live araya girildi"), and the answer came in
            # broken pieces.
            # That padding is how long speech must last to count, and "dur" lasts 0.3 s (#1635). The filter in front of the
            # session lets no click or breath through any more, so with it half as much is enough.
            "realtimeInputConfig": {"automaticActivityDetection": {
                "startOfSpeechSensitivity": "START_SENSITIVITY_LOW", "prefixPaddingMs": 200 if self.gated else 400,
                "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH", "silenceDurationMs": self.silence_ms}},
        }
        if extras and self.affective:
            setup["generationConfig"]["enableAffectiveDialog"] = True
        if extras and self.proactive:
            setup["proactivity"] = {"proactiveAudio": True}
        return {"setup": setup}

    def wants_frame(self, text: str, unknown: bool = False) -> bool:
        """Should a screen frame go with this turn? "turn": every turn. "auto": only when the screen is mentioned; sending
        a frame every turn delayed the answer and filled the context with images, blurring the model."""
        if self.screen == "turn":
            return True
        if self.screen != "auto":
            return False
        return unknown or bool(SCREEN_WORDS.search(text or ""))

    def current_voice(self) -> str:
        """The voice chosen in System > Voice: if config.toml changed it is read from there, taking effect in the next
        conversation without restarting the core."""
        from alice.config import alice_home

        path = alice_home() / "config.toml"
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return self.voice
        if mtime != getattr(self, "_voice_mtime", None):
            self._voice_mtime = mtime
            import tomllib

            try:
                name = (tomllib.loads(path.read_text(encoding="utf-8-sig")).get("voice") or {}).get("live_voice")
            except (OSError, ValueError):
                name = None
            if isinstance(name, str) and name.strip():
                self.voice = name.strip()
        return self.voice

    def history_text(self, limit: int = 8) -> str:
        """The conversation of the last history_minutes, from this session's own log. Since a Live session opens fresh
        on every "Hey Alice", the context comes from here."""
        cutoff = time.time() - self.history_minutes * 60
        items = [h for h in self._history if h[0] >= cutoff][-limit:]
        from datetime import datetime

        lines = []
        for ts, user, reply in items:
            line = f"- {datetime.fromtimestamp(ts):%H:%M} User: {user[:300]}"
            # Canned replies ("Buradayım efendim, nasıl yardımcı olabilirim?" = I'm here, how can I help?) are not put
            # into the history: seeing its own old sentence, the model built the same one over and over.
            if reply and not canned_reply(reply):
                line += f" / You: {reply[:300]}"
            lines.append(line)
        return "\n".join(lines)

    def _specs(self) -> list[dict[str, Any]]:
        """Tools declared to Live. The list is sent once when the session opens, and a group added later with load_tools
        never reached Live (windowless Blender via run_command instead of the Blender tool). So what is not in the list is
        done by `think` with job=true, whose model does have it. With live_tools = "*", or without think, all built-in
        tools are declared, except the many of MCP servers and load_tools, which would not help."""
        tools = getattr(self.agent, "tools", None)
        if not isinstance(tools, dict):
            return self.agent.tool_specs()
        from alice import plugins
        from alice.tools.groups import group_of

        short, own = self.allowed_tools if self.think else None, plugins.live_groups()
        return [t.spec() for name, t in tools.items() if not name.startswith("mcp__") and name != "load_tools"
                and (short is None or name in short or group_of(name) in own)]

    def _order(self) -> list[str]:
        """The models in the order they are tried: the user's own list, or the newest first without those at their limit."""
        if not self.newest:
            return self.models
        if live_models.unpaid(self.cfg):
            raise LiveError("the Gemini key has no money left (quota)")
        live_models.refresh(self.cfg)
        now = time.monotonic()
        order = [*live_models.models(None), *OLDER_MODELS]
        return [m for m in order if self._refused.get(m, 0.0) <= now] or order

    def _limit(self, model: str, why: str) -> None:
        """What a refusal means for the next session. A limit counts for the one-model mode too: it is the same key."""
        if not self.newest:
            return
        kind = live_models.money(why)
        if kind:
            live_models.broke(self.cfg, kind, self._asked)
        elif LiveError(why).limited:
            live_models.rest(model, live_models.how_long(why))

    def _open(self):
        connect = self._connect
        if connect is None:
            from websockets.sync.client import connect
        errors = []
        t0 = time.monotonic()
        self._asked = self.key
        for model in self._order():
            want = (self.affective or self.proactive) and model not in self._no_extras
            for extras in ([True, False] if want else [False]):
                url = (URL_ALPHA if extras else URL).format(key=self._asked)
                try:
                    ws = connect(url, open_timeout=8, max_size=None)
                except Exception as e:  # noqa: BLE001
                    raise LiveError(f"could not connect: {e}") from e
                try:
                    setup = self._setup(model, extras)["setup"]
                    ws.send(json.dumps({"setup": setup if model in self._no_resume else {**setup, "sessionResumption": {}}}))
                    msg = decode(ws.recv(timeout=self.SETUP_WAIT))
                    if "setupComplete" in msg:
                        self.model = model
                        names = [d["name"] for t in setup["tools"] for d in t["functionDeclarations"]]
                        self.log(f"live session opened in {time.monotonic() - t0:.2f} s [{model}]: {len(names)} tools, about "
                                 f"{len(json.dumps(setup, ensure_ascii=False)) // 4000}k tokens of instructions and tools")
                        return Renewing(ws, self._reopener(connect, url, setup), self.log)
                    errors.append(f"{model}{' (affective)' if extras else ''}: {str(msg)[:120]}")
                except Exception as e:  # noqa: BLE001 - no model/turned off, or it doesn't support the feature
                    errors.append(f"{model}{' (affective)' if extras else ''}: {e}")
                if "resumption" in errors[-1].lower() and model not in self._no_resume:
                    self._no_resume.add(model)
                    _close(ws)
                    return LiveSession._open(self)
                if extras:
                    self._no_extras.add(model)  # it did not open with these features: don't try them in later sessions
                    self.log(f"live {model}: affective dialog/proactive audio not supported, opening without them")
                _close(ws)
            self._limit(model, errors[-1])
            if live_models.money(errors[-1]):
                if self.key != self._asked and not live_models.unpaid(self.cfg):
                    return LiveSession._open(self)  # another key has money
                break  # the key's, not the model's
            if self.newest and not LiveError(errors[-1]).limited:
                self._refused[model] = time.monotonic() + live_models.REST
        raise LiveError("; ".join(errors) or "no live model")

    _asked = ""  # the key of the session that is open, or was last tried
    SETUP_WAIT = 10.0  # s for the service to take a session
    _no_resume: set[str] = set()  # models that refused the field, in any session
    _refused: dict[str, float] = {}  # models that don't take this session's setup -> until when they are not asked
    newest = False

    LET_GO = (0.2, 0.4, 0.8, 1.5)  # s to wait when the service still holds the session for the connection that was just closed

    @classmethod
    def _reopener(cls, connect: Callable[..., Any], url: str, setup: dict[str, Any]) -> Callable[[str, Callable[[], None]], Any]:
        """Opens the next connection of the same session (alice/voice/renew.py)."""
        def reopen(handle: str, leave: Callable[[], None]) -> Any:
            for wait in (*cls.LET_GO, None):
                ws = connect(url, open_timeout=8, max_size=None)
                leave()
                try:
                    ws.send(json.dumps({"setup": {**setup, "sessionResumption": {"handle": handle}}}))
                    msg = decode(ws.recv(timeout=10))
                    if "setupComplete" in msg:
                        return ws
                    raise LiveError(str(msg)[:200])
                except BaseException as e:
                    _close(ws)
                    if wait is None or "already connected" not in str(e):
                        raise
                time.sleep(wait)

        return reopen

    def prefetch(self, owner: Any = None) -> None:
        """Start opening the connection as soon as speech ends (alongside the wake check): saves ~0.8 s.
        If there is no wake word it is closed with discard(); this is not a model call, only a connection.
        owner: the sentence that opened the connection; discard(owner) closes only its own connection."""
        with self._pre_lock:
            if self._pre:
                return
            pre: dict[str, Any] = {"owner": owner}

            def run() -> None:
                try:
                    ws = self._open()
                except Exception as e:  # noqa: BLE001
                    with self._pre_lock:
                        pre["error"] = e
                    return
                with self._pre_lock:
                    abandoned = pre.get("abandoned", False)
                    if not abandoned:
                        pre["ws"] = ws
                if abandoned:  # the waiter gave up (the connection opened late): don't leave an open session hanging on the server
                    _close(ws)

            pre["thread"] = threading.Thread(target=run, daemon=True, name="alice-live-pre")
            self._pre = pre
            pre["thread"].start()

    PREFETCH_WAIT = 15.0  # s: wait at most this long for the connection opened in advance
    ANSWER_WAIT = 20.0  # s: the user spoke and no answer came yet: for this long the session does not count as idle

    def _settle(self, pre: dict[str, Any]) -> tuple[Any, Exception | None]:
        """Wait for the result of the connection opened in advance: (ws, error). If it is still opening when time runs
        out, it is marked abandoned, and the thread that opens it late closes it itself. This connection used to never close."""
        pre["thread"].join(self.PREFETCH_WAIT)
        with self._pre_lock:
            ws, err = pre.get("ws"), pre.get("error")
            if ws is None and err is None:
                pre["abandoned"] = True
        return ws, err

    def discard(self, owner: Any = None) -> None:
        with self._pre_lock:
            if owner is not None and self._pre and self._pre.get("owner") not in (None, owner):
                return  # another sentence's connection (a sentence without a wake word used to close the waking sentence's one)
            pre, self._pre = self._pre, {}
        if not pre:
            return

        def close() -> None:
            ws, _rest = self._settle(pre)
            if ws is not None:
                _close(ws)

        threading.Thread(target=close, daemon=True).start()

    def _take(self):
        with self._pre_lock:
            pre, self._pre = self._pre, {}
        if pre:
            ws, err = self._settle(pre)
            if ws is not None:
                return ws
            if isinstance(err, LiveError):
                raise err
        return self._open()

    def converse(self, first_text: str, frames: "queue.Queue[bytes]", stop: threading.Event,
                 first_audio: bytes = b"", hint: Callable[[], str | None] | None = None,
                 ended: float | None = None, need_wake: bool = False) -> None:
        """Stream mic frames (16 kHz, 30 ms) to the model, play the answer, run the tools. Returns on silence.
        This function runs in the thread that calls the tools (for thread-bound tools such as the browser).
        hint: a local transcript of the first sentence found reliable; if given it is sent instead of the audio, because
        Live's own recognition mangles English names in Turkish sentences ("GitHub" -> "kitabım").
        ended: when the user finished the first sentence (end-to-end latency is measured from here).
        need_wake: selective mode (Discord, games): if Gemini did not also hear "Alice" in the first sentence, there is no
        answer. The local model heard "Alışacak" as "Alice, take" and dropped ALICE into the middle of a talk with friends."""
        ws = self._take()
        if first_audio and hint is not None:
            try:
                local = hint()
            except Exception:  # noqa: BLE001
                local = None
            if local:
                self.log(f"live first sentence from the local transcript: {local}")
                first_text, first_audio = local, b""
        out = self._sound(self._out_factory())
        ui = self._ui()
        ask = getattr(self, "_ask", None)
        if ask is not None and time.monotonic() - ask[0] < 60:  # the confirmation asked in the previous session still applies
            ui.asked_at, ui.since_ask, ui.asked_for = ask
        self._ask = None
        old_ui, self.agent.ui = self.agent.ui, ui
        self._ws, self._out = ws, out
        self._late_filler = lambda fc: self._schedule_fill(state, out, fc)
        calls: queue.Queue[dict[str, Any] | None] = queue.Queue()
        done = threading.Event()
        state = {"active": time.monotonic(), "said": [], "heard": [], "mute": False, "framed": True, "cur": "",
                 "pending": True, "words": bool(first_text or first_audio), "got": False, "ever": False, "did_at": time.monotonic(), "wake_gate": bool(need_wake and first_audio), "held": [], "ended": ended}
        self.hushed = self.goodbye = False
        self._cancelled, self._ran_ids, self._calls_in, self._stopped_at = frozenset(), frozenset(), 0, 0
        self.log(f"live opened [{self.model}]")
        state["hud"], state["hud_detail"] = "listen", ""

        def hud() -> None:  # listening/speaking/working on the island; a HUD error must not break the conversation
            try:
                from alice.hud import views

                views.voice_state(state["hud"], state["hud_detail"])
            except Exception:  # noqa: BLE001
                pass

        hud()
        pipe = self._pipeline(state, hud)
        if getattr(self, "fillers_on", False):
            threading.Thread(target=lambda: self.fillers().warm(), daemon=True, name="alice-live-warm").start()

        def touch() -> None:
            state["active"] = time.monotonic()

        def say(text: str) -> None:  # a background task's progress/confirmation question: let Alice tell the user
            ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": text}]}],
                                                  "turnComplete": True}}))
            touch()

        task_state = getattr(getattr(self.agent, "ctx", None), "state", None)
        if isinstance(task_state, dict):
            task_state["task_hooks"] = {"say": say, "run_tool": self._on_tool_thread, "log": self.log}

        def send_frame() -> None:
            frame = self.grab()
            if frame:
                try:
                    ws.send(json.dumps({"realtimeInput": {"video": {"data": frame, "mimeType": "image/jpeg"}}}))
                except Exception:  # noqa: BLE001
                    pass

        def wake_ok(final: bool, end: bool = False) -> bool:
            """In selective mode, did Gemini also hear "Alice" in the first sentence? If not, the session quietly closes.
            final: the model started answering (the user finished); end: the turn ended or a tool was called, no more
            waiting. If no transcript came at all there is no evidence: it passes."""
            if not state["wake_gate"]:
                return True
            verdict = self._wake_verdict("".join(state["heard"]))
            if verdict is None and not final:
                return True
            if verdict is False and final:
                self.log(f"live: Gemini did not hear 'Alice' ({''.join(state['heard'])[:120]!r}), not answered")
                self._corrected("[gemini duymadı] " + "".join(state["heard"])[:120])
                state["mute"], state["pending"] = True, False
                out.clear()
                done.set()
                return False
            if verdict is None and final and not end and sum(len(p) for p in state["held"]) < self.HOLD_BYTES:
                return True  # the transcript may be late: hold the audio a bit
            if verdict is not False:
                state["wake_gate"] = False
                for p in state["held"]:
                    out.put(p)
                state["held"] = []
            return True

        def got() -> None:  # an answer or a step: the last request was taken up
            state["got"] = state["ever"] = True
            state["did_at"] = time.monotonic()

        def reader() -> None:
            try:
                while not done.is_set():
                    msg = decode(ws.recv())
                    if self.hushed:  # "dur" was heard here before the service said so
                        break
                    sc = msg.get("serverContent")
                    if sc:
                        if sc.get("interrupted"):
                            out.clear()
                            state["cut"] = True
                            self.log("live interrupted (the user spoke, or noise)")
                            self._note_cut(ws, state, out)
                        for part in (sc.get("modelTurn") or {}).get("parts", []):
                            data = (part.get("inlineData") or {}).get("data")
                            if data and not part.get("thought") and not state["mute"]:
                                if not wake_ok(final=True):
                                    break
                                if state.get("asked") and not state.get("spoke"):
                                    state["spoke"] = True  # time from the user's last words to the first sound
                                    wait = time.monotonic() - state["asked"]
                                    self.log(f"live answer delay: {wait:.1f} s")
                                    self.prepared = pipe.endpoint()  # the model answers: the utterance is over
                                    self._latency(wait, state, ui)
                                pcm = base64.b64decode(data)
                                if not state.get("recv"):
                                    state["play0"] = getattr(out, "played", 0)
                                state["recv"] = state.get("recv", 0) + len(pcm)
                                got()
                                if state["wake_gate"]:
                                    state["held"].append(pcm)  # waits until the "Alice" transcript arrives
                                else:
                                    out.put(pcm)
                                state["sound_at"] = time.monotonic()
                                state["hud"], state["hud_detail"] = "speak", ""
                                touch()
                        if done.is_set():
                            break
                        if (t := (sc.get("inputTranscription") or {}).get("text")):
                            if not state["framed"] and self.wants_frame(state["cur"] + t):
                                # The user started talking: send the current screen to the model before the answer.
                                state["framed"] = True
                                threading.Thread(target=send_frame, daemon=True).start()
                            state["heard"].append(t)
                            state["cur"] += t
                            self._heard_stop(state)
                            pipe.partial(t)  # prepares only (matching); never acts
                            if self.prepare:  # they agreed to the reading while they speak: the reflex call uses it
                                self._prepare_screen(state["cur"])
                            if ends_with_hush(state["cur"]) or not_for_me(state["cur"]):
                                # "Alice sus" (be quiet), "sana demedim" (I wasn't talking to you): quiet at once. The
                                # session closes when nothing follows: "Dur" may become "Durum nedir", and "Teşekkürler"
                                # "Teşekkürler, şimdi Spotify'ı aç".
                                self._leave_soon(state, done)
                                touch()
                                continue
                            if state.pop("leaving", None) is not None:
                                self.wait_for_user(self.STOP_SETTLE)  # it went on: not a stop
                            state["got"], state["words"] = False, True
                            state["asked"], state["spoke"], state["pending"] = time.monotonic(), False, True
                            self._new_turn()
                            self._turn["user"] = state["cur"]  # for the language gate and the target window check
                            ui.last_user = "".join(state["heard"])[-200:]
                            ui.heard(t)
                            wake_ok(final=False)
                            touch()
                        if (t := (sc.get("outputTranscription") or {}).get("text")):
                            state["said"].append(t)
                            state["answered"] = True
                            got()
                            said = "".join(state["said"]).strip()
                            why = ("internal note" if looks_internal(said) else "junk output" if len(said) >= 3 and junk(said)
                                   else "wrong language" if len(said) >= 12 and foreign(said, getattr(self, "speech_lang", None)) else "")
                            if not state["mute"] and why:
                                state["mute"] = True  # don't play the rest of this turn
                                out.clear()
                                self.log(f"live {why} muted: {said[-160:]}")
                        if sc.get("turnComplete") and not done.is_set() and not wake_ok(final=True, end=True):
                            break
                        if sc.get("turnComplete") and self._leave(state, done):
                            break  # the sentence is over, and it was "dur"
                        if sc.get("turnComplete"):
                            self._check_claim(ws, state)
                            if getattr(self.mind, "kasa", False):
                                # beyin's hooks for this turn, as a typed turn gets them; off the reader, as each
                                # hook is a short process and the audio must keep flowing.
                                threading.Thread(target=self._kasa_turn_end, daemon=True, name="alice-live-kasa",
                                                 args=(ws, state, state["cur"], state.pop("tooled", False))).start()
                        if sc.get("turnComplete") or sc.get("interrupted"):
                            pipe.reset()
                            # New turn: the hush check looks at this turn's words ("yeter" (enough) alone is a turn);
                            # it used to look at the text accumulated over the whole session.
                            state["cur"] = ""
                            if getattr(out, "underruns", 0):
                                self.log(f"live audio stuttered: {out.underruns} times")
                                out.underruns = 0
                            self._flush_log(state, ui)
                            state["mute"] = False
                            state["framed"] = False
                            state["recv"] = 0
                            if sc.get("turnComplete"):
                                state["cur"], state["pending"], state["ever"] = "", False, True
                                state["turn_done_at"] = time.perf_counter()
                                state["hud"], state["hud_detail"] = "listen", ""
                                if not msg.get("toolCall") and calls.empty():
                                    self._hands_off()
                    # Only the calls the service names: a noise it takes for speech must not throw away a wanted step.
                    self._cancelled |= {str(i) for i in (msg.get("toolCallCancellation") or {}).get("ids") or []}
                    if msg.get("toolCall"):
                        if not wake_ok(final=True, end=True):
                            break
                        self.prepared = pipe.endpoint()
                        got()
                        state["tooled"] = True  # the turn's Stop asks beyin whether the work needs a receipt
                        for fc in msg["toolCall"].get("functionCalls", []):
                            self._calls_in += 1
                            calls.put({**fc, "_n": self._calls_in})
                        touch()
                    if "goAway" in msg:
                        state["lost"] = "the service closed the session"
                        break
            except Exception as e:  # noqa: BLE001 - the connection closed
                if not done.is_set():
                    state["lost"] = str(e) or type(e).__name__
                    self.log(f"live connection ended: {e}")
                    if LiveError(str(e)).limited:
                        self._limit(self.model, str(e))
            finally:
                self._leave(state, done)
                done.set()
                calls.put(None)

        def sender() -> None:
            from alice.voice.complete import WHOLE, verdict

            buf, ended = b"", ""
            while not done.is_set() and not stop.is_set():
                try:
                    chunk = frames.get(timeout=0.2)
                except queue.Empty:
                    continue
                if self.gated and any(chunk):
                    touch()  # the user is talking (don't close the window even if the transcript is late)
                if self.gated:  # filtered frames: sound means speech, so silence after it is the end of the utterance
                    if pipe.voice(any(chunk)) is not None:
                        self._prepare_screen(state["cur"])
                buf += chunk
                if state["cur"] and state["cur"] != ended and self.quiet_for() >= WHOLE and verdict(state["cur"]) == "whole":
                    # "Aşağı kaydır" and quiet: nothing more is coming (#1595). The server counts silence in audio
                    # time, so silence sent at once ends the sentence now, not after silence_ms.
                    ended = state["cur"]
                    buf += b"\0\0" * (16 * self.silence_ms)
                if len(buf) >= 3200:  # 100 ms
                    try:
                        ws.send(json.dumps({"realtimeInput": {"audio": {
                            "data": base64.b64encode(buf).decode(), "mimeType": "audio/pcm;rate=16000"}}}))
                    except Exception as e:  # noqa: BLE001
                        state.setdefault("lost", str(e) or type(e).__name__)
                        done.set()
                        return
                    buf = b""

        def working() -> bool:
            """A step was made in this turn, and the model has the next word."""
            return state.get("result_at", -1e9) >= state.get("turn_done_at", -1e9)

        threading.Thread(target=reader, daemon=True, name="alice-live-in").start()
        try:
            # If the first sentence goes as audio, what was said is unknown: a frame is sent in "auto" too.
            frame = self.grab() if self.wants_frame(first_text, unknown=bool(first_audio)) else None
            if frame and first_audio:
                ws.send(json.dumps({"realtimeInput": {"video": {"data": frame, "mimeType": "image/jpeg"}}}))
            if first_audio:  # the "Hey Alice ..." sentence itself: straight to the model without transcribing
                for i in range(0, len(first_audio), 32000):
                    ws.send(json.dumps({"realtimeInput": {"audio": {
                        "data": base64.b64encode(first_audio[i:i + 32000]).decode(),
                        "mimeType": "audio/pcm;rate=16000"}}}))
                # Then a short silence: so the server sees "speech ended" even if mic frames are late.
                ws.send(json.dumps({"realtimeInput": {"audio": {
                    "data": base64.b64encode(b"\x00\x00" * 9600).decode(), "mimeType": "audio/pcm;rate=16000"}}}))
            if first_text:
                found = self._recall(first_text)
                parts: list[dict[str, Any]] = [{"text": first_text + ("\n\n" + found if found else "")}]
                if frame:
                    parts.insert(0, {"inlineData": {"mimeType": "image/jpeg", "data": frame}})
                ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": parts}],
                                                      "turnComplete": True}}))
                state["heard"].append(first_text + " ")  # so the next transcript isn't glued on ("Navion.Añadían")
                ui.last_user = first_text
            # The mic stream starts AFTER the first sentence is sent: what built up while connecting must not go before
            # or into the first sentence and reach the model out of order.
            threading.Thread(target=sender, daemon=True, name="alice-live-mic").start()
            state["asked"], state["spoke"] = time.monotonic(), False
            self._new_turn()
            self._turn["user"] = first_text
            self._prepare_screen(first_text)
            while not done.is_set() and not stop.is_set() and not self.hushed:
                if state.get("leaving") is not None:  # "dur" was just heard: nothing starts until that is settled
                    time.sleep(0.02)
                    continue
                try:
                    fc = calls.get(timeout=0.3)
                except queue.Empty:
                    fc = None
                if fc is not None:
                    state["hud"], state["hud_detail"] = "work", HUD_TOOLS.get(fc.get("name"), "")
                    hud()
                    if fc.get("name") == "think":
                        self._fill(state, out, fc)  # thinking always takes long: right away
                    self._result_at = None
                    if self._run_call(ws, fc) is False:  # for other tools a filler only if not done in 1.5 s (_late_filler)
                        continue  # not a step: there is no answer to wait for
                    state["tool_done_at"] = time.monotonic()  # the model will see the result and continue: work is ongoing
                    # When the result left, not now: the model's whole answer to it can be here before the call returns,
                    # and was then taken for older than the step, so the conversation waited ANSWER_WAIT for another one.
                    state["result_at"] = self._result_at or time.perf_counter()
                    touch()
                    continue
                if state["hud"] == "speak" and not out.playing:
                    state["hud"], state["hud_detail"] = "listen", ""
                hud()
                now = time.monotonic()
                on_step = now - state.get("tool_done_at", -1e9) < self.ANSWER_WAIT and working()
                if out.playing or self._bg or on_step or self._goes_on():
                    state["did_at"] = now
                elif self.gated and self.quiet_for() < 1 and now - state["did_at"] > (self.ROOM if state["ever"] else self.LONGEST):
                    # A TV or people in the room kept the session open for good, with all they said going to the service.
                    self.log(f"live: {now - state['did_at']:.0f} s of talk with nothing for ALICE in it, closing")
                    state["endless"], state["pending"] = not state["ever"] and any(state["heard"]), False
                    break
                if out.playing or self._bg or self._goes_on():  # _bg: a running think (a background screen task does not keep the session open)
                    touch()
                elif state["pending"] and time.monotonic() - state.get("asked", 0) < self.ANSWER_WAIT:
                    touch()  # the user spoke and an answer is expected: don't close while the model thinks
                if on_step:
                    touch()  # the tool result was sent and the model is thinking about the next step: don't close before the work is done
                idle = self.idle
                if self.single_turn and state.get("answered") and not state["pending"] and not working():
                    # selective mode: the answer is done, no follow-up conversation. After a tool result it doesn't
                    # close before the model's turn ends: "kurulumu yap" (do the install) stopped halfway after the
                    # first click (2026-11-02).
                    idle = min(idle, 1.0)
                if time.monotonic() - state["active"] > idle:
                    break
        finally:
            done.set()
            self._ws = self._out = self._late_filler = None
            if ui.asked_at is not None:
                self._ask = (ui.asked_at, ui.since_ask, ui.asked_for)
            self.last_active = state["active"]
            self._check_claim(ws, state, send=False)
            self._flush_log(state, ui)
            self.agent.ui = old_ui
            self._released()
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass
            deadline = time.monotonic() + 15
            while out.playing and time.monotonic() < deadline:  # don't cut off the last sentence
                time.sleep(0.1)
            out.close()
            if isinstance(task_state, dict) and (task_state.get("task_hooks") or {}).get("say") is say:
                task_state.pop("task_hooks", None)
            if getattr(out, "dead", None) is not None:
                self.log(f"live could not open the audio output: {out.dead}")
            pipe.reset()
            state["hud"] = None
            hud()
            self._hands_off()
            self.log("live closed")
        if not stop.is_set():
            self._unanswered(state)

    def _unanswered(self, state: dict[str, Any]) -> None:
        """The conversation is over and the last request got nothing: the connection dropped, or the model never answered.
        It used to end like any other, and the user waited for an answer that nobody was working on."""
        if state.get("endless") and not self.hushed and callable(self.announce):
            # Not given back: only its first part was recorded, and half a request may mean something else
            self.announce(_("You talked for two minutes without a pause, so I couldn't answer. Tell me again, a little shorter."))
        if self.hushed or not state["pending"] or state["got"] or not state["words"]:
            return
        why = state.get("lost") or f"no answer in {self.ANSWER_WAIT:.0f} s"
        self.log(f"live: the last request got no answer: {why}")
        if not state["ever"]:
            lost = NoAnswer(why)
            lost.heard = any(state["heard"])
            raise lost
        if state.get("lost") and callable(self.announce):  # silence alone may mean that it was said to somebody else
            self.announce(_("The live connection dropped before I could answer. Say it again."))

    def _leave_soon(self, state: dict[str, Any], done: threading.Event) -> None:
        """"Dur", "sus", "teşekkürler" as the last words so far: quiet now, and out of the conversation when it stays so."""
        cur = state["leaving"] = state["cur"]
        self.wait_for_user(self.STOP_LONGEST + self.STOP_SETTLE)
        until = time.monotonic() + self.STOP_LONGEST

        def settled() -> None:
            if state.get("leaving") != cur or done.is_set():
                return
            if self.gated and self.quiet_for() < self.STOP_SETTLE and time.monotonic() < until:
                start(0.05)  # they are still speaking: the rest of the words is on its way
                return
            self._leave(state, done)

        def start(seconds: float) -> None:
            t = threading.Timer(seconds, settled)
            t.daemon = True
            t.start()

        start(self.STOP_SETTLE)

    def _leave(self, state: dict[str, Any], done: threading.Event) -> bool:
        words = state.pop("leaving", None)
        if words is None:
            return False
        state["mute"] = True
        self.hush(words)
        self.log(f"live hushed: {words[-80:]}")
        done.set()
        return True

    def _pipeline(self, state: dict[str, Any], hud: Callable[[], None]):
        """The overlapped preparation for this conversation (#1360). It only reads: the screen capture runs off the
        audio threads, and the "thinking" feedback goes to the HUD the moment the utterance ends."""
        from alice.voice.stream_pipeline import for_session

        def show(s: str) -> None:
            if s == "listen" and state.get("hud") in ("work", "speak"):
                return  # a running tool or ALICE's own voice keeps its label until the loop changes it
            state["hud"], state["hud_detail"] = s, ""
            hud()

        return for_session(self, show)

    HOLD_BYTES = 24000 * 2 * 3 // 2  # selective mode: buffer max ~1.5 s while the "Alice" transcript is awaited

    @staticmethod
    def _wake_verdict(text: str) -> bool | None:
        """Does Gemini's transcript contain "Alice" (or a spelling of it)? None if the transcript is empty (unknown)."""
        import difflib

        from alice.voice.listen import _NOT_NAMES, _TR, _name_like, strip_wake

        if not text.strip():
            return None
        if strip_wake(text) is not None:
            return True
        words = re.findall(r"\w+", text)
        if any(_name_like(w, True) or w.lower().translate(_TR) == "ali" for w in words):
            return True
        # Gemini may write a lone "Alice" as "Annie" or "Alex". This is only accepted in a very short transcript,
        # with a short, similar-sounding word; "Alışacak, alışacak" or similar words in long sentences don't count.
        first = words[0].lower().translate(_TR) if words else ""
        return (len(words) <= 2 and 4 <= len(first) <= 6 and first not in _NOT_NAMES
                and difflib.SequenceMatcher(None, first, "alice").ratio() >= 0.6)

    # Phrases saying a task was done. Results like "Yok/bulunamadı" (not found) excluded: the tool reports them.
    _DONE_RX = re.compile(
        r"\b(yapt[ıi]m|g[öo]nderdim|ba[şs]latt[ıi]m|indirdim|kurdum|a[çc]t[ıi]m|kapatt[ıi]m|de[ğg]i[şs]tirdim|"
        r"ekledim|kaydettim|ayarlad[ıi]m|not (ettim|ald[ıi]m)|yazd[ıi]m|sildim|tamamlad[ıi]m|kayd[ıi]rd[ıi]m|"
        r"g[öo]nderildi|kuruldu|indirildi|tamamland[ıi]|t[ıi]klad[ıi]m|bast[ıi]m|se[çc]tim|[çc]izdim|oynad[ıi]m|ge[çc]tim)\b|"
        r"\bi(?:'ve| have)?\s+(?:just\s+|now\s+)?(?:sent|started|downloaded|installed|opened|closed|changed|added|saved|set|written|"
        r"deleted|clicked|pressed|selected|finished)\b|\bit(?:'s| is| has been)\s+(?:sent|installed|downloaded|saved|deleted)\b", re.I)

    def _check_claim(self, ws, state: dict[str, Any], send: bool = True) -> None:
        """The answer claims a task was done, but no tool that did the work succeeded in this request:
        a correction note goes to the model, which corrects the user. For "WhatsApp'a gönderdim" the window
        was not found; for "tema rengini değiştirdim" no tool had been called. These fabrications also went
        into memory as "onaylandı" (confirmed); the log marks them [doğrulanmadı]. Voice form of the evidence check."""
        said = "".join(state["said"])
        m = self._DONE_RX.search(said)
        turn = getattr(self, "_turn", None) or {}
        if not m or turn.get("ok") or ("claim_fixed" in state and state["claim_fixed"] == state.get("asked")):
            return
        state["claim_fixed"] = state.get("asked")
        state["unverified"] = True
        errors = turn.get("errors") or []
        why = (f"tools failed ({'; '.join(errors)[:300]})" if errors else "no tool was called"
               if not turn.get("calls") else "the tool doing the job did not return success")
        self.log(f"live unverified claim ({why}): {said[-160:]}")
        if not send:
            return
        note = ((f"[system note, not the user's words] You just said '{m.group(0)}' but in this request {why}. "
                "Tell the user in one short sentence that it wasn't done or couldn't be verified; don't drag out "
                "an apology and don't say it was done. You may try again with the right tool."))
        state["pending"], state["asked"] = True, time.monotonic()  # keep session open until correction is spoken
        state["claim_fixed"] = state["asked"]
        try:
            ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": note}]}],
                                                  "turnComplete": True}}))
        except Exception:  # noqa: BLE001 - connection already closed
            state["pending"] = False

    def _is_read(self, fc: dict[str, Any]) -> bool:
        """Is this a read-only tool (one that changes nothing)?"""
        name, args = fc.get("name", ""), fc.get("args") or {}
        if name == "think" or read_only(name, args):
            return True
        tool = (getattr(self.agent, "tools", None) or {}).get(name) if isinstance(getattr(self.agent, "tools", None),
                                                                                    dict) else None
        try:
            return tool is not None and tool.risk_for(args) == "read"
        except Exception:  # noqa: BLE001
            return False

    def _wrong_target(self, fc: dict[str, Any]) -> str | None:
        """Warning sent back to the model when a typing action's foreground window isn't the app the user named.
        Real case: "WhatsApp'a merhaba yaz" (type hello on WhatsApp) typed "Merhaba" in Claude's window, then Enter."""
        args = fc.get("args") or {}
        if not args.get("text") or str(args.get("action", "")) not in ("type", "set_text", "send", "write"):
            return None
        user = str((getattr(self, "_turn", None) or {}).get("user") or "").lower()
        try:
            names = [n for n in self.names() if len(n) >= 3 and n.lower() in user]
        except Exception:  # noqa: BLE001
            return None
        if not names:
            return None
        from alice.tools import outcome

        if not outcome.IS_WIN:
            return None
        try:
            title = str(outcome.windows().get(outcome.foreground(), {}).get("title") or "")
        except Exception:  # noqa: BLE001
            return None
        if not title or any(n.lower() in title.lower() for n in names):
            return None
        return ((f"NOT TYPED: the window in front is '{title[:80]}', but the user said {', '.join(names)}. Switch to "
                "the right window first (windows action=switch_tab/focus), then try again; if unsure, ask the user."))

    # the agent's refusal, step_confirm.gate's question, and the refusal of old builds (Turkish)
    DENIED = DENIED
    TOOL_TIMEOUT = 25.0  # sec: if a tool hangs, return an error to the model so the conversation doesn't freeze
    LONG_TOOLS = {"hands": 75.0, "sketch": 125.0, "play": 260.0}  # these may take that long by their own limit, and Stop ends them at once
    BACKGROUND = {"computer_task", "run_plan"}  # can take minutes: runs in background, result goes to chat when done
    # No filler for these: background jobs already say "başladım" (started); the rest are silent bookkeeping.
    NO_FILLER = BACKGROUND | {"task_control", "feedback", "memory"}

    def _latency(self, wait: float, state: dict[str, Any], ui) -> None:
        """Record the turn's latency (weekly summary). If a filler played, the user heard a sound meanwhile."""
        from alice.voice import latency

        e2e = None
        ended = state.pop("ended", None)
        if ended:
            # From the user's last word to the first sound: wake-up, transcript, connection and pre-buffer included.
            # The old measure excluded these (its median of 0.9 s was shorter than what the user actually heard).
            e2e = time.monotonic() - ended + getattr(AudioOut, "PREBUFFER", 0.0)
            self.log(f"live end-to-end latency: {e2e:.1f} s")
        try:
            latency.record("canlı", wait, model=getattr(self, "model", ""), tools=bool(getattr(ui, "tools", None)),
                           filler=bool(state.get("filled")) and state.get("filled") == state.get("asked"),
                           e2e=round(e2e, 2) if e2e is not None else None)
        except Exception:  # noqa: BLE001 - measurement must not break the conversation
            pass

    def _note_cut(self, ws, state: dict[str, Any], out) -> None:
        """Speech was cut: the played part was heard, the rest was not. The server counts everything it sent
        as spoken (far more than was played); give the model the unheard part as a note."""
        recv, said = state.get("recv", 0), "".join(state["said"])
        if not getattr(self, "cut_notes", True) or not recv or not said or state["mute"]:
            return
        from alice.voice.bargein import cut_note, split_heard

        heard, unheard = split_heard(said, (getattr(out, "played", 0) - state.get("play0", 0)) / recv)
        note = cut_note(heard, unheard)
        if not note:
            return
        try:  # no turnComplete: the note is added to history and the reply goes to the user's new words
            ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": note}]}],
                                                  "turnComplete": False}}))
        except Exception:  # noqa: BLE001
            return
        state["said"] = [(heard + " …(interrupted)").strip()]  # the heard part also goes into the record
        self.log(f"live cut off: {len(heard)}/{len(said)} characters of the answer were played")

    def fillers(self):
        """Ready-made phrases in Live's current voice (a new set if the voice changes in Ayarlar)."""
        voice = self.current_voice()
        if self._fillers is None or self._fillers.voice != voice:
            from alice.voice.fillers import gemini_fillers

            self._fillers = gemini_fillers(self.cfg, voice, self.key)
        return self._fillers

    FILL_AFTER = 1.5  # sec: play a filler if the tool isn't done by then (no empty "bir saniye" on quick tools)
    FILL_QUIET = 6.0  # sec: after this much silence in a long tool chain, a second filler

    def _schedule_fill(self, state: dict[str, Any], out, fc: dict[str, Any]):
        """Play a filler if the tool isn't done within FILL_AFTER sec; the returned function cancels it."""
        t = threading.Timer(self.FILL_AFTER, lambda: self._fill(state, out, fc))
        t.daemon = True
        t.start()
        return t.cancel

    def _fill(self, state: dict[str, Any], out, fc: dict[str, Any]) -> None:
        """If the model called a tool this turn before speaking, play a short "bir saniye". If the tool chain runs
        long and nothing was heard for FILL_QUIET sec, play one more (some requests once waited 8-16 sec in silence)."""
        name = fc.get("name", "")
        # Each tool call has a timer of its own (#1782): the turn is claimed under the lock before the sound is
        # loaded, or a second timer passes the check while the first is still loading and both play.
        with self._fill_lock:
            last = max(state.get("sound_at", 0.0), state.get("filled_at", 0.0))
            quiet = bool(last) and time.monotonic() - last > self.FILL_QUIET
            first = not state.get("spoke") and state.get("filled") != state.get("asked")
            if (not getattr(self, "fillers_on", False) or name in self.NO_FILLER or out.playing
                    or not (first or (quiet and state.get("fills", 0) < 2))):
                return
            before = {k: state[k] for k in ("filled", "filled_at", "fills") if k in state}
            state["filled"], state["filled_at"] = state.get("asked"), time.monotonic()
            state["fills"] = state.get("fills", 0) + 1
        from alice.voice.fillers import user_tone

        try:
            pcm = self.fillers().get("think" if name == "think" else "tool", user_tone("".join(state.get("heard") or [])[-200:]))
        except Exception:  # noqa: BLE001 - no filler: stay silent, don't break the conversation
            pcm = None
        if not pcm:  # nothing to play: give the turn back, so a later tool call may still fill the silence
            with self._fill_lock:
                for k in ("filled", "filled_at", "fills"):
                    if k in before:
                        state[k] = before[k]
                    else:
                        state.pop(k, None)
            return
        out.put(pcm)
        self.log(f"live filler played ({name})")

    def _run_background(self, ws, fc: dict[str, Any]) -> None:
        name = fc.get("name", "")
        args = fc.get("args") or {}
        if getattr(self, "_tasks", 0):  # mouse/keyboard are shared: a second screen task would break the first
            try:
                self._send_result(ws, fc.get("id"), name, ("a screen task is already running; don't start the same job again, "
                                                          "I'll write you the result when it is done."))
            except Exception:  # noqa: BLE001
                pass
            return
        call = {"id": fc.get("id") or name, "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)}}
        try:
            self._send_result(ws, fc.get("id"), name, ("started, it runs in the background; I'll write you the result when it "
                                                      "is done. Tell the user briefly that it started, and don't make up the result."))
        except Exception:  # noqa: BLE001
            return
        with self._bg_lock:
            self._tasks = getattr(self, "_tasks", 0) + 1
        turn = getattr(self, "_turn", None)
        if isinstance(turn, dict):
            turn["ok"] = turn.get("ok", 0) + 1  # "başlattım" (I started it) is accurate
        self.log(f"live background job started: {name} {json.dumps(args, ensure_ascii=False)[:160]}")

        def run() -> None:
            try:
                import comtypes  # UI Automation should work on this thread too

                comtypes.CoInitialize()
            except Exception:  # noqa: BLE001
                pass
            try:
                self.agent._enable_groups_for(tool_names=(name,))
                res: ToolResult = self.agent._execute_calls([call])[0]
                text = ("" if not res.is_error or res.text.startswith("ERROR") else "ERROR ") + res.text[:3000]
            except Exception as e:  # noqa: BLE001
                text = f"ERROR {type(e).__name__}: {e}"
            self.log(f"live background job finished: {name}: {text[:300]}")
            try:
                self._deliver(name, text, ws)
            finally:
                with self._bg_lock:
                    self._tasks = max(0, getattr(self, "_tasks", 1) - 1)

        threading.Thread(target=run, daemon=True, name=f"alice-live-bg-{name}").start()

    def _deliver(self, name: str, text: str, origin=None) -> None:
        """Result of a background job: if a conversation is open (the one that started it, or a later one), it goes
        to the model, which tells the user. If it has closed, announce is used (Ada + voice). A job no longer keeps
        the session open: a closed Discord turn was wasted, and what friends said went to Live; "Alice sus" lost it.
        origin: the connection of the session that started the job (if closed, sending fails and announce is used)."""
        ws = getattr(self, "_ws", None) or origin
        if ws is not None:
            turn = getattr(self, "_turn", None)
            if isinstance(turn, dict) and not text.startswith(("ERROR", "HATA")):
                turn["ok"] = turn.get("ok", 0) + 1
            try:
                ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": (
                    f"[{name} {'did NOT work: say so, and why' if text.startswith(('ERROR', 'HATA')) else 'finished, tell the user the result briefly'}] {text}")}]}], "turnComplete": True}}))
                return
            except Exception:  # noqa: BLE001 - closed at that very moment
                pass
        announce = getattr(self, "announce", None)
        if announce is not None:
            first = re.split(r"(?<=[.!?])\s|\n", text.strip(), maxsplit=1)[0][:160]
            label = _("Screen task") if name == "computer_task" else _("Task")
            announce(_("{label} failed: {first}", label=label, first=first) if text.startswith(("ERROR", "HATA")) else _("{label} finished: {first}", label=label, first=first))

    def _run_think(self, ws, fc: dict[str, Any]) -> None:
        """Have the brain model think about it in the background; when the answer arrives, return it to Live as a
        toolResponse. The conversation stays open meanwhile (the user can cut in, "Alice sus" works)."""
        args = fc.get("args") or {}
        question = str(args.get("question") or "").strip()
        lock = threading.Lock()
        answered = [False]

        def respond(text: str) -> bool:
            """Answer the think call once; False when another answer (the timeout's) already went out."""
            with lock:
                if answered[0]:
                    return False
                answered[0] = True
            try:
                self._send_result(ws, fc.get("id"), "think", text)
            except Exception:  # noqa: BLE001 - conversation already closed
                pass
            return True

        if not question:
            respond("ERROR: question is empty. Put the user's question in question.")
            return
        if getattr(self, "_thinking", 0):
            respond(("The previous question is still being thought about; don't call think again. Answer this question "
                    "briefly yourself or tell the user to wait a little."))
            self.log(f"live think skipped (the previous one is still running): {question[:120]}")
            return
        self._thinking = getattr(self, "_thinking", 0) + 1
        with self._bg_lock:
            self._bg += 1  # don't let the conversation close while thinking; _think_thread decrements when done
        self.log(f"live think: {question[:200]}")

        released = [False]

        def release() -> None:
            """Thinking must no longer keep the session open: during a 189 sec think, Live stayed open and answered
            Discord conversations. Called once (on timeout or when done)."""
            with lock:
                if released[0]:
                    return
                released[0] = True
            with self._bg_lock:
                self._bg -= 1
            self._thinking = max(0, getattr(self, "_thinking", 1) - 1)

        def too_slow() -> None:
            respond(("Thinking is taking long; tell the user briefly that it will take a bit longer. I'll write you the "
                    "answer separately when it comes; say it then."))
            self.log("live think timed out: the answer will be added to the conversation when it comes")
            release()

        timer = threading.Timer(self.think_timeout, too_slow)
        timer.daemon = True
        timer.start()
        threading.Thread(target=self._think_thread, args=(ws, question, str(args.get("context") or ""), respond,
                                                          answered, lock, timer, time.monotonic(), release),
                         kwargs={"job": True} if args.get("job") is True else {},
                         daemon=True, name="alice-live-think").start()

    def _think_thread(self, ws, question: str, context: str, respond: Callable[[str], bool | None],
                      answered: list[bool],
                      lock: threading.Lock, timer: threading.Timer, t0: float,
                      release: Callable[[], None] | None = None, job: bool = False) -> None:
        try:
            try:
                answer = self.think_job(question, context) if job else self.think_answer(question, context)
                self.log(f"live think answer ({time.monotonic() - t0:.1f} s): {answer[:200]}")
                text = "Answer (say it in your own voice without changing its meaning; you may shorten it but don't add anything): " + answer
            except Exception as e:  # noqa: BLE001
                self.log(f"live think error: {e}")
                text = f"ERROR: could not think it through ({type(e).__name__}). Give your short answer yourself and say if you're unsure."
                answer = text
            timer.cancel()
            with lock:
                late = answered[0]
            # The timeout can still fire between the check and respond (cancel does not stop a timer that is
            # already running): then respond refuses, and the answer used to be lost. It goes out as a late answer.
            if not late and respond(text) is not False:
                return
            if job:  # something was done: the user hears of it whenever that is
                self._deliver("think", answer)
                return
            if time.monotonic() - t0 > THINK_STALE:
                # An answer arriving minutes later was read out at an unrelated moment: don't say it.
                self.log(f"live think answer came too late ({time.monotonic() - t0:.0f} s), not said")
                return
            try:  # the timeout answer had already gone out: send the result as a new message
                ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": (
                    f"[think finished, tell the user the answer] {text}")}]}], "turnComplete": True}}))
            except Exception:  # noqa: BLE001
                pass
        finally:
            if release is not None:
                release()
            else:
                with self._bg_lock:
                    self._bg -= 1
                self._thinking = max(0, getattr(self, "_thinking", 1) - 1)

    def _screen_rule(self) -> str:
        """SCREEN_RULE when this conversation has a page to show something on. Here it is heard only."""
        return ""

    def _shows(self, answer: str) -> str:
        """Keeps the part of an answer that belongs on the page, and returns what is said."""
        return answer

    def think_answer(self, question: str, context: str = "") -> str:
        """Ask the thinking model: only read-only tools (web, file reading, memory, projects), few steps."""
        from alice.agent import Agent

        parent = self.agent
        tools = [t for name, t in getattr(parent, "tools", {}).items() if name in THINK_TOOLS]
        child = Agent(parent.config, parent.router, tools, parent.ctx, parent.permissions, parent.ui,
                      getattr(parent, "decider", None), system_prompt=self.mind.messages[0]["content"], is_child=True)
        child.tool_specs = lambda: [t.spec() for t in tools]  # no group filter: all are read-only tools
        child.role = self._think_role(parent.router, question)
        history = self.history_text()
        prompt = THINK_PROMPT.format(lang=speech_language_name(), history=("\nRecent conversation:\n" + history + "\n") if history else "",
                                     question=question, context=f"\nExtra context: {context}" if context else "",
                                     screen=self._screen_rule())
        answer = self._shows((child.run_turn(prompt, max_steps=self.think_steps) or "").strip())
        return answer or "I couldn't find an answer"

    JOB_STEPS = 25

    def think_job(self, question: str, context: str = "") -> str:
        """Have a job done that needs a tool the live model doesn't have. The model that does it gets all of those, MCP
        servers' included, with the same permissions; the screen and the browser stay with the live conversation, whose
        thread they belong to."""
        from alice.agent import Agent

        parent = self.agent
        here = {str(s.get("function", s).get("name")) for s in self._specs()} - set(THINK_TOOLS)
        tools = [t for name, t in getattr(parent, "tools", {}).items() if name not in here]
        child = Agent(parent.config, parent.router, tools, parent.ctx, parent.permissions, parent.ui,
                      getattr(parent, "decider", None), system_prompt=self.mind.messages[0]["content"], is_child=True)
        child.role = self._think_role(parent.router, question)
        history = self.history_text()
        prompt = JOB_PROMPT.format(history=("\nRecent conversation:\n" + history + "\n") if history else "",
                                   question=question, context=f"\nExtra context: {context}" if context else "",
                                   screen=self._screen_rule())
        child._enable_groups_for(question)
        answer = self._shows((child.run_turn(prompt, max_steps=self.JOB_STEPS) or "").strip())
        used = [c["function"]["name"] for m in child.messages for c in m.get("tool_calls") or []]
        self.log(f"live job done with: {', '.join(dict.fromkeys(used)) or 'no tool'}")
        turn = getattr(self, "_turn", None)
        if isinstance(turn, dict) and any(n not in THINK_TOOLS for n in used):
            turn["ok"] = turn.get("ok", 0) + 1  # "yaptım" is accurate
        return answer or "It ended without an answer; say that you can't tell whether it was done."

    THINK_ROLE = "live-think"

    def _think_role(self, router, question: str = "") -> str:
        """Model order for think: first the fast models measured for voice, then the brain chain. When the model
        at the head of the brain chain hangs (providers.log Oct 25: nvidia:z-ai/glm-5.3 ReadTimeout), every think
        waited out the 180 s timeout: the median of 13 thinks was 189 s, and none finished within 25 s."""
        try:
            refs = list(getattr(self, "think_models", None) or [])
            if not refs:
                refs = router.auto_chain("voice")[:3] + router.chain("brain")
        except Exception:  # noqa: BLE001 - router measurement/role info unavailable: old behavior
            return "brain"
        chain = [r for i, r in enumerate(refs) if r not in refs[:i]]
        if not chain:
            return "brain"
        if question:  # Jev routing: heavy jobs -> [routing] voice_strong (the newest Sonnet), the rest -> fast chain
            try:
                from alice.providers import jev_route

                chain, r = jev_route.voice_chain(router, self.cfg, question, chain, log=self.log)
                self.log(f"live think routing: {r.tier} ({r.reason}) -> {chain[0]}")
            except Exception as e:  # noqa: BLE001
                self.log(f"live think routing error: {e}")
        router.role_overrides[self.THINK_ROLE] = chain  # as in council.py: temp role, own chain
        return self.THINK_ROLE

    def _execute(self, call: dict[str, Any]) -> ToolResult | None:
        """Run the tool on the tool thread. If it hangs (e.g. while reading a window's elements), abandon that
        thread so the next tools run on a new one: the conversation must not lock up. None = hung."""
        if getattr(self, "_tools_q", None) is None:
            q: queue.Queue = queue.Queue()
            self._tools_q = q
            threading.Thread(target=self._tool_worker, args=(q,), daemon=True, name="alice-live-tools").start()
        job: dict[str, Any] = {"call": call, "done": threading.Event()}
        self._tools_q.put(job)
        if not job["done"].wait(self.LONG_TOOLS.get(call["function"]["name"], self.TOOL_TIMEOUT) + 1):
            self.log(f"live tool stuck, tools moved to a new thread: {call['function']['name']}")
            self._tools_q = None
            state = getattr(getattr(self.agent, "ctx", None), "state", None)
            if isinstance(state, dict):
                state.pop("browser", None)  # the browser connection is bound to the old thread: let it reconnect
            return None
        return job["res"]

    def _on_tool_thread(self, fn: Callable[[], ToolResult], timeout: float = 600.0) -> ToolResult:
        """Run a background task's tool on the conversation's tool thread (the browser connection lives there)."""
        q = getattr(self, "_tools_q", None)
        if q is None:
            q = queue.Queue()
            self._tools_q = q
            threading.Thread(target=self._tool_worker, args=(q,), daemon=True, name="alice-live-tools").start()
        job: dict[str, Any] = {"fn": fn, "done": threading.Event()}
        q.put(job)
        if not job["done"].wait(timeout):
            return ToolResult(f"the tool did not finish within {timeout:.0f} s", is_error=True)
        return job["res"]

    def _tool_worker(self, q: "queue.Queue[dict[str, Any]]") -> None:
        try:
            import comtypes  # so UI Automation also works on this thread

            comtypes.CoInitialize()
        except Exception:  # noqa: BLE001
            pass
        while True:
            job = q.get()
            call = job.get("call")
            try:
                if "fn" in job:  # a background task's tool: browser/UIA objects are bound to this thread
                    job["res"] = job["fn"]()
                else:
                    self.agent._enable_groups_for(tool_names=(call["function"]["name"],))
                    job["res"] = self.agent._execute_calls([call])[0]
            except Exception as e:  # noqa: BLE001
                job["res"] = ToolResult(f"{type(e).__name__}: {e}", is_error=True)
            job["done"].set()

    def _can_click(self) -> bool:
        tools = getattr(self.agent, "tools", None)
        return isinstance(tools, dict) and "reflex" in tools

    def _prepare_screen(self, heard: str) -> None:
        """The user is asking for something on the screen: read it now, while the model is still deciding, on the
        thread the tools run on. Once per request, and nothing is done with it but the reading."""
        turn = getattr(self, "_turn", None)
        if turn is None or turn.get("prepared") or not self._can_click() or not on_screen.on_screen_request(heard):
            return
        turn["prepared"] = True
        ctx = getattr(self.agent, "ctx", None)
        q = getattr(self, "_tools_q", None)
        if q is None:
            q = queue.Queue()
            self._tools_q = q
            threading.Thread(target=self._tool_worker, args=(q,), daemon=True, name="alice-live-tools").start()
        q.put({"fn": lambda: on_screen.prepare(ctx), "done": threading.Event()})

    def _new_turn(self) -> None:
        """The user said something new: tool counter, repeat check and external-content contamination are reset."""
        self._turn = {"n": 0, "last": None, "seen": {}, "ok": 0, "errors": [], "calls": 0, "fails": {},
                      "at": time.monotonic()}
        from alice import guard
        from alice.safety.killswitch import global_kill_switch

        guard.clear(getattr(self.agent, "ctx", None))
        if global_kill_switch.aborted and not self._tool_running:  # they stopped the step before, and ask for another
            self._stop_is_over()

    def _guard(self, fc: dict[str, Any]) -> str | None:
        """The reply to return to the model instead of running the tool (None = run it). Two cases:
        same call back to back (e.g. checklist_next twice, steps got skipped): the previous result is returned;
        if the per-request tool count is exceeded, the model is stopped and told to return to the user."""
        turn = getattr(self, "_turn", None)
        if turn is None:
            turn = self._turn = {"n": 0, "last": None}
        name, args = fc.get("name", ""), fc.get("args") or {}
        key = name + json.dumps(args, sort_keys=True, ensure_ascii=False)
        last = turn.get("last")
        repeatable = any(w in str(args.get("action", "")) for w in ("scroll", "key", "wait", "press", "screenshot"))
        from alice.tools.web import LATE

        repeatable = repeatable or LATE in str(turn.get("seen", {}).get(key) or (last[2] if last and last[0] == key else ""))
        if last and last[0] == key and time.monotonic() - last[1] < 5 and not repeatable:
            self.log(f"live same tool call repeated, not run: {name}")
            return ("You made exactly this call a moment ago; it was not run again. The previous result: " + last[2][:1500]
                    + "\nDon't call the same tool again; answer the user based on this result.")
        # Even with other calls in between, the same read must not run twice in one request (voice.log:
        # Get-Volume, Downloads listing 5-6 times a minute). State-changing actions (click, type) skip this check.
        seen = turn.setdefault("seen", {})
        if key in seen and not repeatable and read_only(name, args):
            self.log(f"live same read repeated in this request, not run: {name}")
            return ("You already did this read in this request; the result hasn't changed: " + seen[key][:1500]
                    + "\nTry another way or tell the user what you found.")
        turn["n"] += 1
        budget = int(getattr(self, "tool_budget", 10))
        if turn["n"] > budget:
            if turn["n"] == budget + 1:
                self.log(f"live tool limit: {budget} tools called in this request, the model was made to answer the user")
            return ((f"STOP: you reached the limit of {budget} tool calls for this request; the tool was NOT RUN. Don't call "
                    "more tools. Now tell the user in one or two sentences what you found and what didn't work, and ask "
                    "whether to continue."))
        return None

    def _remember(self, fc: dict[str, Any], text: str) -> None:
        turn = getattr(self, "_turn", None)
        if turn is not None:
            key = fc.get("name", "") + json.dumps(fc.get("args") or {}, sort_keys=True, ensure_ascii=False)
            turn["last"] = (key, time.monotonic(), text)
            if read_only(fc.get("name", ""), fc.get("args") or {}):
                turn.setdefault("seen", {})[key] = text

    def _heard_stop(self, state: dict[str, Any]) -> None:
        """"Dur", said while calls wait or a step runs. The rest of the sentence may still make it another word."""
        from alice.modes.interject import Interjection, stop_words

        cur = state["cur"]
        if not stop_words(cur):
            return
        upto = self._calls_in

        def settled() -> None:
            if state["cur"] not in (cur, ""):  # "" = the turn ended with it
                return
            self._stopped_at = max(self._stopped_at, upto)
            said = getattr(self.agent, "interjection", None)
            if isinstance(said, Interjection):
                said.halted = self._tool_running

        t = threading.Timer(self.STOP_SETTLE, settled)
        t.daemon = True
        t.start()

    def _unwanted(self, ws: Any, fc: dict[str, Any]) -> bool:
        """A call that waited and that the user no longer wants (#1606): it is not run."""
        cid = str(fc.get("id") or "")
        if cid and (cid in self._cancelled or cid in self._ran_ids):
            self.log(f"live {fc.get('name')} not run: "
                     + ("the service cancelled it, the user spoke" if cid in self._cancelled else "the same call came twice"))
            return True
        if fc.get("_n", self._stopped_at + 1) <= self._stopped_at:
            self.log(f"live {fc.get('name')} not run: the user said stop before it")
            self._reply(ws, fc, "NOT DONE: the user said stop before this ran. Don't call it again; wait for the user.")
            return True
        if cid:
            self._ran_ids |= {cid}
        return False

    def _goes_on(self) -> bool:
        """Is the next step of a job without an end on its way? (alice/voice/one_model.py)"""
        return False

    def _hands_off(self) -> None:
        """Nothing is left to do for this request: the user's next move is not a takeover (#1623)."""
        if not self._tool_running:
            from alice.modes import drive

            drive.turn_over(getattr(self.agent, "ctx", None))

    _tool_running = False

    def _taken(self, fc: dict[str, Any]) -> None:
        """A call passed every check and is made now (alice/voice/one_model.py counts its steps here)."""

    def _run_call(self, ws, fc: dict[str, Any]) -> bool | None:
        """False: nothing was run and nothing is sent for it, so no answer of the model comes of it."""
        cid = str(fc.get("id") or "")
        silent = cid in self._cancelled or cid in self._ran_ids
        if self._unwanted(ws, fc):
            return False if silent else None
        self._hands()
        from alice.modes.interject import Interjection

        said = getattr(self.agent, "interjection", None)
        if isinstance(said, Interjection):
            said.halted = False
        self._tool_running = True
        try:
            self._run_wanted(ws, fc)
        finally:
            self._tool_running = False

    def _run_wanted(self, ws, fc: dict[str, Any]) -> None:
        early = self._guard(fc)
        if early is not None:
            try:
                self._send_result(ws, fc.get("id"), fc.get("name"), early)
            except Exception:  # noqa: BLE001 - connection may already be closed
                pass
            return
        turn = self._turn  # _guard made sure there is one
        turn["calls"] = turn.get("calls", 0) + 1
        user = str(turn.get("user") or "")
        if not self._is_read(fc) and foreign(user, getattr(self, "speech_lang", None)):
            # A misheard sentence (game, video, another language) must not turn into an action: starting Unciv,
            # opening a song, pressing Install all used to happen this way. Reads are allowed.
            self.log(f"live language gate: {fc.get('name')} not run for a request in another language: {user[:120]}")
            self._reply(ws, fc, ("NOT DONE: the speech heard isn't in the user's language or wasn't understood; most likely it wasn't "
                                "said to you (game/video/someone else). Say nothing, stay silent."))
            return
        wrong = self._wrong_target(fc)
        if wrong:
            self.log(f"live target window did not match: {wrong[:160]}")
            self._reply(ws, fc, wrong)
            return
        self._taken(fc)
        called = time.monotonic()
        run_name, run_args = str(fc.get("name") or ""), fc.get("args") or {}
        if not turn.get("rerouted") and self._can_click():
            swap = on_screen.reroute(run_name, run_args, user)
            if swap is not None:  # once per request: if the click finds nothing, the model's own way is not blocked
                turn["rerouted"] = True
                self.log(f"live: asked to click something on the screen, {run_name} not run; reflex: {swap['goal'][:120]}")
                run_name, run_args = "reflex", swap
        if run_name in self.BACKGROUND:
            self._run_background(ws, fc)
            return
        if run_name == "think":
            self._run_think(ws, fc)
            return
        call = {"id": fc.get("id") or fc.get("name"), "type": "function",
                "function": {"name": run_name, "arguments": json.dumps(run_args)}}
        if fc.get("name") == "task_control":  # immediate: the tool thread may be busy with a step of the task
            try:
                res = self.agent._execute_calls([call])[0]
            except Exception as e:  # noqa: BLE001 - error escaped converse; the old path re-ran the first sentence
                res = ToolResult(f"ERROR {type(e).__name__}: {e}", is_error=True)
            self.log(f"live task control {json.dumps(fc.get('args') or {}, ensure_ascii=False)}: {res.text[:120]}")
            try:
                self._send_result(ws, fc.get("id"), "task_control", res.text)
            except Exception:  # noqa: BLE001
                pass
            return
        lock = threading.Lock()
        answered = [False]

        def respond(text: str) -> None:
            with lock:
                if answered[0]:
                    return
                answered[0] = True
            try:
                self._send_result(ws, fc.get("id"), fc.get("name"), text)
            except Exception:  # noqa: BLE001 - connection may already be closed
                pass

        limit = self.LONG_TOOLS.get(str(fc.get("name")), self.TOOL_TIMEOUT)

        def too_slow() -> None:
            from alice.tools import why

            state = getattr(getattr(self.agent, "ctx", None), "state", None)
            self.log(f"live tool timed out: {fc.get('name')} "
                     f"{json.dumps(why.loggable(fc.get('args') or {}, state), ensure_ascii=False)[:120]}")
            respond(f"ERROR: the tool did not finish within {limit:.0f} s; the job was NOT done. Tell the user "
                    "briefly that it didn't happen (don't say it's done); try another way (e.g. computer_task).")

        timer = threading.Timer(limit, too_slow)
        timer.daemon = True
        timer.start()
        late = getattr(self, "_late_filler", None)
        cancel = late(fc) if late is not None else None
        try:
            res = self._execute(call)
        finally:
            if cancel is not None:
                cancel()
        if res is None:  # hung: the timeout reply was sent, the conversation continues with the next request
            return
        text = tool_results.first(res.text, 6000, run_name)
        name = run_name
        if name == "reflex" and (line := on_screen.record(getattr(self.agent, "ctx", None), turn.get("at"), called,
                                                          getattr(self, "model", ""))):
            self.log(f"live {line}")
        # Every result goes to the log: it used to record only 4 tools (37 results for 361 calls), so replies
        # based on flight/window/command results could not be verified.
        self.log(f"live tool result {name} [{fc.get('id') or '-'}] {'error' if res.is_error else 'ok'}: "
                 f"{text[:200].replace(chr(10), ' | ')}")
        fails = turn.setdefault("fails", {})
        # The first call is refused on purpose (LiveUI.ask_permission) so the model asks the user out loud. The agent's
        # refusal became English ("The user denied this call. Don't try the same thing again"), and this check still
        # looked for the old Turkish "reddetti": the model was told never to retry, so no voice approval could pass.
        approval = res.is_error and any(w in text for w in self.DENIED)
        if approval:
            text = "approval needed: ask the user briefly; if they say yes, repeat the same call."
        elif res.is_error:
            turn.setdefault("errors", []).append(f"{name}: {text[:120]}")
            fails[name] = fails.get(name, 0) + 1
            text = "ERROR: " + text
            if fails[name] >= 2:
                # The model kept repeating the same tool, then asked the user to "tarayıcı ayarlarını kontrol et".
                text += (("\nThis tool failed several times in a row in this request: don't try the same again. Try another tool "
                         "or briefly tell the user it didn't work. Don't ask the user to change a setting."))
        else:
            fails[name] = 0
            if name in deeds.ON_SCREEN and deeds.failed(text):  # it ran, and did not do what it was for
                turn.setdefault("errors", []).append(f"{name}: {text[:120]}")
            else:
                turn["ok"] = turn.get("ok", 0) + 1
        timer.cancel()
        if not approval:  # repeating the call after the user's "evet" (yes) is what was asked for: don't block it
            self._remember(fc, text)
        for img in (getattr(res, "images", None) or [])[:1]:  # tool image (screen/tab): show it to the model
            frame = _to_jpeg(img)
            if frame:
                try:
                    ws.send(json.dumps({"realtimeInput": {"video": {"data": frame, "mimeType": "image/jpeg"}}}))
                    text += "\n(the image was sent to you separately)"
                except Exception:  # noqa: BLE001
                    pass
        respond(text)

    _result_at: float | None = None  # when the step that is running sent its result (perf_counter)

    def _send_result(self, ws, cid: Any, name: Any, text: str) -> None:
        self._result_at = time.perf_counter()  # before the send: the answer can be read before send() returns
        ws.send(json.dumps({"toolResponse": {"functionResponses": [{"id": cid, "name": name, "response": {"result": text}}]}}))

    def _reply(self, ws, fc: dict[str, Any], text: str) -> None:
        try:
            self._send_result(ws, fc.get("id"), fc.get("name"), text)
        except Exception:  # noqa: BLE001 - connection may already be closed
            pass

    def _record_correction(self, prev: tuple[float, str, str], heard: str) -> None:
        """The user corrected the previous turn ("sana demedim" = "I didn't say that", "yanlış anladın" =
        "you misunderstood"): that turn goes into the test set and the feedback log; the nightly loop starts from
        these. On the voice side this signal was never evaluated."""
        ts, user, reply = prev
        if time.time() - ts > 120:
            return  # too old: not about this turn
        self._corrected(heard)
        try:
            from alice.evals import record_feedback

            record_feedback(user, reply, note=_("right after, the user said: {heard}", heard=heard[:200]), source="ses-düzeltme")
            self.log(f"live correction added to the test set: {user[:80]!r} -> {heard[:80]!r}")
        except Exception:  # noqa: BLE001 - a recording error must not break the conversation
            pass

    def _corrected(self, text: str) -> None:
        hook = getattr(self, "on_correction", None)
        if hook is not None:
            try:
                hook(text)
            except Exception:  # noqa: BLE001 - a corpus error must not break the conversation
                pass

    def _recall(self, text: str) -> str:
        """The memory vault's context for the first sentence."""
        return recall(self.mind, text)

    def _kasa_turn_end(self, ws, state: dict[str, Any], text: str, tooled: bool) -> None:
        """beyin's hooks at the end of a Live turn. Only the first typed sentence used to get the vault's context, and
        no Stop ever ran, so work done in a Live session was never followed by the receipt reminder.

        A turn with the user's words: what the vault finds for them goes into the history without asking for an
        answer, so it informs the next one. A turn that ran tools: beyin's Stop; its reminder goes to the model
        once per window, and the model's turn that answers it is a continued Stop, as in a typed turn."""
        agent = self.mind
        lock = self.__dict__.setdefault("_kasa_lock", threading.Lock())
        with lock:  # one turn's hooks at a time, in order
            if text.strip():
                state["kasa_reminded"] = False  # a new request from the user: a fresh Stop
                found = self._recall(text)
                if found:
                    self._kasa_send(ws, found[:KASA_CONTEXT_CHARS], complete=False)
            if not tooled:
                return
            stop = getattr(agent, "_kasa_stop", None)
            turn = getattr(agent, "_kasa_turn", None)
            if not callable(stop):
                return
            continued = bool(state.get("kasa_reminded"))
            try:
                back = stop(continued)
            except Exception:  # noqa: BLE001 - memory must never stop the conversation
                back = ""
            if callable(turn):
                turn()
            if back and not continued:
                state["kasa_reminded"] = True
                self._kasa_send(ws, "[memory vault] " + back, complete=True)

    def _kasa_send(self, ws, text: str, complete: bool) -> None:
        try:
            ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": text}]}],
                                                  "turnComplete": complete}}))
        except Exception:  # noqa: BLE001 - the connection closed
            self.log("live memory note could not be sent")

    def _flush_log(self, state: dict[str, Any], ui: LiveUI) -> None:
        heard, said = "".join(state["heard"]).strip(), "".join(state["said"]).strip()
        if state.pop("unverified", False) and said:
            # "yaptım" (done) without a tool result: memory/summary must not record it as a fact
            # ("kullanıcı onayladı" = "user confirmed").
            said = "[unverified] " + said
        if heard or said or ui.tools:
            tools = f" tools: {', '.join(ui.tools)}" if ui.tools else ""
            self.log(f"live [{self.model}] heard: {heard} | answer: {said}{tools}")
        if state.pop("cut", False) and not heard:
            self.log("live empty cut-off: the answer was cut but no speech came from the user (echo or noise)")
        history = getattr(self, "_history", [])
        if heard and history and correction(heard):
            self._record_correction(history[-1], heard)
        if heard:
            self._history = (history + [(time.time(), heard, said)])[-20:]
        elif said and history and state.get("ep_open"):
            # A reply arriving in a separate turn after a tool belongs to the user's question
            # (otherwise the logged reply stayed empty).
            ts, user, before = history[-1]
            self._history[-1] = (ts, user, (before + " " + said).strip())
        if heard:
            state["ep_open"] = True  # a later reply without user input is added to this turn
        state["heard"], state["said"] = [], []
        ui.tools = []
