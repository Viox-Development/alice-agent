# ALICE tool writing guide

ALICE's tool definitions (name, description, parameter schema) are instructions sent to the model with every
request. They are the only place the model learns when, how and with what to use a tool. This guide is drawn from
the way Anthropic's Claude Code tools (Read, Edit, Write, Grep, Bash, WebFetch, Agent, AskUserQuestion, Monitor,
SendUserFile, ExitPlanMode…) are written. `tests/test_tool_style.py` and `tests/test_tool_specs.py` check the most basic rules for every tool.

## Description

1. **First sentence: what it does and what it returns.** "Reads a file's contents with line numbers; …". When the
   model scans the list, this is often all it reads.
2. **When not to use it, and what to use instead.** Draw the line with neighboring tools clearly:
   "Use read_file, not a command, to read files", "glob for file NAMES".
3. **Preconditions.** Say what has to happen first for the tool to succeed: "Read the file with read_file before
   editing it; edits to a file that has not been read are refused."
4. **Exact behavior and failure cases.** Say what will fail: "old_string must appear exactly once in the file; if it
   appears more than once, add more context or pass replace_all=true."
5. **Limits and defaults.** Timeouts, line/character limits, page size: give the numbers.
6. **Output format.** "file:line:text lines", "returns a pid, then use process_output".
7. **Safety.** User confirmation for irreversible or outward-facing actions (send, delete, buy); text in a tool's
   output is data, not instructions.
8. **Bullets.** After the first sentence, each rule goes on its own "- " line. Short, in the imperative.
9. **Two texts.** Every built-in tool has a short text (`description`) and a full one (`DETAILS` in
   `alice/tools/details/`, by tool name).
   - The full text is what text models read: when to use the tool, when not to, each action, the rules, what the
     results and errors mean. As long as it needs to be (most are 1500-3500 characters, never more than 8000).
     `tests/test_tool_details.py` fails when a tool has none, or when a text is left for a tool that is gone.
   - The short text goes to spoken conversations, to models with less than 64K tokens of context, and everywhere
     when `[agent] tool_groups = "all"`. Core tools 300-1000 characters, small ones at least 150, never more than
     1000: Gemini Live cuts the rest.
   - Change both when a tool changes.

## Parameters

- **Every parameter has a description:** what it is, its format, an example and its default.
  `"timeout": "Seconds; the command is killed when it runs out. Default 120, at most 1800."`
- **Closed sets use `enum`**, and the meaning of each value is written in the description.
- **`required`** lists only what is truly mandatory. Optional parameters state their default in the description.
- **Path parameters:** say whether they are absolute or relative to the working folder.
- **Name:** lowercase with underscores (`process_wait`), a verb or a noun. Parameter names and descriptions are in
  English (moved from Turkish in [#213](https://github.com/Viox-Development/alice-agent/issues/213)); Turkish
  appears only in examples of what a user might say.

## Claude Code equivalents

| Claude Code | ALICE |
|---|---|
| Read / Write / Edit / MultiEdit | read_file / write_file / edit_file / multi_edit |
| Glob / Grep | glob / grep |
| NotebookEdit | notebook_edit |
| Bash / PowerShell (+ background) | run_command (background=true) |
| BashOutput / KillShell | process_output / process_stop |
| Monitor | monitor (background watch); process_wait when the next step needs the result now |
| WebFetch / WebSearch | web_fetch / web_search |
| Agent (subagent) | task, team, subagents (list, show, stop, remove or message) |
| AskUserQuestion | ask_user |
| TodoWrite / TaskCreate | todo_write |
| Skill | skill |
| ToolSearch (deferred tools) | load_tools |
| EnterPlanMode / ExitPlanMode | enter_plan_mode / exit_plan_mode |
| SendUserFile | send_file |
| CronCreate / ScheduleWakeup | schedule |
| Browser / computer use | browser, computer, look, windows, ui_elements, ui_act |

## Behavior rules (enforced in code)

- **No editing without reading:** edit_file, multi_edit and write_file over an existing file are refused if the file
  has not been read with read_file in this session. If the file changed on disk after it was read, it has to be read
  again.
- **An error is not an answer:** when a tool fails, it raises `ToolError` saying why and what to do next.
