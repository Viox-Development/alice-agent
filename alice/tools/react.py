"""react: put an emoji reaction on the user's message, the way people (and Claude Duet's coordinator) answer a chat
message that needs no words: 👍 for "done", 👌 for "got it", 👀 for "looking into it".

The set is fixed and each emoji has one meaning, so the user can read them at a glance. A reaction is kept on the
message in the history (_reactions) and drawn under the user's bubble in the desktop and phone chats. 👀 is a
placeholder: the app takes it off once ALICE answers in words (AppState._drop_looking).
"""

from __future__ import annotations

from typing import Any

from alice.providers.thinking import from_background
from alice.tools.base import READ, Tool, ToolContext, ToolError, ToolResult, obj

# emoji -> when ALICE uses it (model-facing, English). Kept small so each one means one thing.
REACTIONS: dict[str, str] = {
    "👍": "done, agreed, yes",
    "👌": "got it, noted (nothing else to say)",
    "👀": "looking into it now (taken off when you answer in words)",
    "✅": "confirmed: that's handled",
    "🙏": "thanks for that (help, patience, a fix they made)",
    "❤️": "that's kind, glad to hear it",
    "🎉": "a real win (a release, something big that finally works)",
    "🚀": "shipped or started, on its way",
    "🔥": "impressive, great work",
    "💪": "let's do it, you've got this",
    "😂": "that's funny",
    "😮": "surprising news",
    "🤔": "not sure yet, thinking about it",
    "😢": "sorry to hear that",
    "👋": "hello or goodbye",
}
LOOKING = "👀"
MAX_PER_MESSAGE = 3


def target_index(messages: list[dict[str, Any]]) -> int | None:
    """Index of the user's latest own message: not a nudge, a screenshot, a day card or a background report."""
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if m.get("role") != "user" or m.get("_nudge") or m.get("_image"):
            continue
        text = m.get("_display") or m.get("content")
        if isinstance(text, str) and from_background(text):
            continue  # "[Session finished] ...", "[Command ...]": a report, not something the user wrote
        return i
    return None


def set_reaction(messages: list[dict[str, Any]], i: int, emoji: str, remove: bool = False) -> list[str]:
    """Add (or take off) an emoji on messages[i]; returns its reactions now."""
    m = messages[i]
    now = [e for e in m.get("_reactions") or [] if e != emoji]
    if not remove:
        now = (now + [emoji])[-MAX_PER_MESSAGE:]
    if now:
        m["_reactions"] = now
    else:
        m.pop("_reactions", None)
    return now


def event(messages: list[dict[str, Any]], i: int, now: list[str]) -> dict[str, Any]:
    """The UI event for message i's reactions: the chat finds the bubble by its index, else by its text."""
    m = messages[i]
    text = m.get("_display") or m.get("content")
    if isinstance(text, list):
        text = next((p.get("text", "") for p in text if isinstance(p, dict) and p.get("type") == "text"), "")
    return {"type": "reaction", "mi": i, "text": text if isinstance(text, str) else "", "emojis": now}


class React(Tool):
    name = "react"
    description = (
        "Put an emoji reaction on the user's latest message, like in a chat. Use it when no words are needed (an ok, a "
        "thanks, an FYI, 'tamam'): react with only=true and write nothing. Or react 👀 when you start looking into "
        "something; it is taken off when you answer. Use only these, each for its meaning:\n"
        + "\n".join(f"{e} {m}" for e, m in REACTIONS.items())
        + "\nOne reaction is usually enough; don't react and then say the same thing in words.")
    parameters = obj({
        "emoji": {"type": "string", "enum": list(REACTIONS), "description": "The reaction."},
        "only": {"type": "boolean", "description": "true: the reaction is your whole answer; your turn ends here "
                                                    "without a text reply. Default false."},
        "remove": {"type": "boolean", "description": "Take this reaction off instead. Default false."},
    }, ["emoji"])
    risk = READ  # only changes how ALICE's own chat looks

    def summary(self, args: dict[str, Any]) -> str:
        return str(args.get("emoji") or "")

    def run(self, ctx: ToolContext, emoji: str, only: bool = False, remove: bool = False) -> ToolResult:
        if emoji not in REACTIONS:
            raise ToolError("use one of: " + " ".join(REACTIONS))
        agent = ctx.state.get("agent")
        if agent is None:
            raise ToolError("there is no conversation to react in")
        i = target_index(agent.messages)
        if i is None:
            raise ToolError("there is no message of the user's to react to")
        now = set_reaction(agent.messages, i, emoji, remove)
        publish = getattr(agent.ui, "publish", None)
        if callable(publish):
            publish(event(agent.messages, i, now))
        if only and not remove:
            agent.end_turn = True  # the reaction is the answer: another model call would only add words
            return ToolResult(f"Reacted {emoji}. Your turn ends here without a text reply.")
        return ToolResult(f"{'Took off' if remove else 'Reacted'} {emoji}.")


TOOLS: list[Tool] = [React()]
