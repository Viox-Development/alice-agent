from __future__ import annotations

DETAILS: dict[str, str] = {
    "read_file": """Reads a file from the computer and returns its text with line numbers.

- path may be absolute or relative to the working folder.
- By default it reads up to 2000 lines from the start; a longer file ends with a note that gives the offset to continue with. One answer also holds only a limited \
number of characters (about 12000 by default): it then ends at the last whole line that fits, and the note \
says where to go on. Read on from there before you rely on the rest or overwrite the file.
- When you already know which part you need, only read that part: offset/limit for a range of lines, or symbol for \
one function or class by its name. This matters most in big files. If you don't know the place yet, find it with \
grep, or list the file's functions with code_intel action=symbols.
- Every line comes with its number and a tab in front; numbering starts at 1. They are not part of the file. A line too long for one answer goes on with offset and column, as the note says.
- Images (PNG, JPG, WEBP, BMP, GIF) are shown to you as pictures. PDFs come as text, page by page; give pages \
(e.g. '3' or '1-5') for a big one. Jupyter notebooks (.ipynb) come as cells with their text outputs.
- Word, Excel, PowerPoint, OpenDocument, RTF, EPUB and mail files come as text, an archive as the list of files in \
it (nothing is unpacked), sound and video as what is said in them (at most 24 MB). That text is not the file itself, \
so it does not allow you to edit or overwrite the document.
- A folder, a missing file, an offset past the end or a symbol that isn't there gives an error instead of content; \
an empty file gives '(empty file)'. For a folder use list_dir.
- Read a file before you edit it: edit_file, multi_edit, notebook_edit and apply_patch refuse one you haven't read, \
and write_file won't overwrite it.
- Do NOT re-read a file you just edited to verify. The edit would have failed if it had not been applied, and ALICE \
keeps track of which state of the file you know.""",

    "write_file": """Writes a file, overwriting it if one exists. Missing folders on the way are created, and the \
result shows the diff.

When to use: creating a new file, or fully replacing one you have already read. Overwriting an existing file that you \
haven't read with read_file, or that changed on disk since, fails: read its current state, then write.

When NOT to use:
- For partial changes use edit_file, or multi_edit for several in the same file. They send only what changes and \
leave the rest of the file alone.
- For a cell of a Jupyter notebook use notebook_edit.
- Don't create docs or READMEs the user didn't ask for.

Rules:
- content is the whole new file, exactly as it should be on disk. Never put a placeholder such as '... rest \
unchanged' in it: whatever you leave out is gone from the file.
- The file is written as UTF-8, with the line endings you give.
- You know the state you just wrote, so you can go on with edit_file right away, without reading it again.""",

    "edit_file": """Performs exact string replacement in a file and shows the diff.

- You must read the file with read_file in this conversation before editing, or the call fails. It also fails when \
the file changed on disk after you read it (the user or another program wrote to it): read it again, then edit. A file \
whose lines grep showed you in content mode, searching from the working folder (no path), counts as read too.
- old_string must match the file exactly, including indentation, and it must be unique, or nothing is changed. Remove \
what read_file puts in front of each line (the line number and the tab) before you copy the text.
- When old_string occurs more than once, the error gives the count and usually the lines. Add the lines around it \
until only the place you mean fits, or pass replace_all=true.
- replace_all=true replaces every occurrence instead, for example to rename a variable throughout the file.
- When old_string is not found, the error says whether only the spaces or tabs differ, or shows similar lines. Look \
at the current lines with read_file and copy them; don't guess a second time.
- old_string can't be empty, and new_string must differ from it. An empty new_string deletes the text.
- The file keeps its encoding, and an edit you write with plain line ends also fits a file with Windows line ends.

Several changes in one file: multi_edit. Changes across several files: apply_patch. A new file: write_file. A \
notebook cell: notebook_edit.""",

    "multi_edit": """Makes several changes in one file at once and shows the combined diff. Use it instead of calling \
edit_file again and again on the same file; for a single change edit_file is enough.

- You must read the file with read_file in this conversation first. A file you haven't read, or that changed on disk \
since, is refused.
- edits are applied in the order given, each on the result of the previous one.
- All or nothing: if even one edit fails, NOTHING is written to the file. The error names the edit, e.g. \
'edit 2/5: old_string was not found'. Correct that one and send the whole list again, since the others were not \
applied either.
- Each edit follows the edit_file rules: old_string must match exactly, including indentation and without the line \
numbers of read_file, and be unique, or that edit has replace_all=true. new_string must differ from it.
- Plan the order: don't search a later edit for text that an earlier edit changed. Either write its old_string as the \
text looks by then, or join the two into one edit. An earlier edit can also make a text appear twice that was unique \
before.

Example, a rename together with its import: edits=[{"old_string": "from app.db import load", "new_string": "from \
app.db import load_rows"}, {"old_string": "rows = load(", "new_string": "rows = load_rows(", "replace_all": true}].

For a new file use write_file. For changes that touch several files use apply_patch.""",

    "list_dir": """Lists the files and subfolders of one folder with their sizes and types. It shows only that \
folder's own contents and does not go into subfolders; a name that ends in '/' is a folder.

When to use:
- To see what is in a folder: 'what is on my desktop', 'show the files of this project'.
- 'The file I downloaded last': path='Downloads' with sort=newest. This gives the most recently changed items first, \
with their dates.
- Before you write or move something, to see that the folder is the one you think it is.

When NOT to use:
- Files by name pattern in a whole tree: glob.
- Text inside files: grep.
- A file whose name the user only half remembers, or that could be in any of their folders: find_files.
- Don't use run_command (dir/ls) for folder contents.

Rules:
- Pass 'Downloads', 'Desktop', 'Documents' (or 'İndirilenler', 'Masaüstü', 'Belgeler') directly as path. They lead to \
the user's real folder, also when it lives in OneDrive, so don't build or guess such a path yourself. Any other path \
is absolute or relative to the working folder; without path the working folder is listed.
- sort=name (the default) puts folders first and then goes by name, without dates.
- At most 500 items are shown, 30 with sort=newest unless you give limit; a last line says how many more there are.
- 'folder not found' means the path is wrong: list the folder above it rather than trying variants.""",

    "glob": """Fast file name matching in a folder tree. Supports patterns like '**/*.py' or 'src/**/*.ts'. Returns \
matching paths relative to the folder searched, most recently changed first, at most 300.

- Use it when you know what a file is called or how it ends: 'where are the tests', 'every .toml in this project'. \
Independent patterns go in separate calls in the same reply.
- '**/' stands for any depth, also none; '*' and '?' stay within one name. '*.txt' looks only in the folder itself. \
Braces are not understood here: write two calls instead of '*.{ts,tsx}'.
- path is the folder to start in. Leave it out for the working folder. A folder that doesn't exist also gives 'no \
matches', so check the path when that surprises you.
- Hidden folders and those with generated files or dependencies (.git, node_modules, venv, build, dist, Library, \
AppData ...) are not searched.
- '**' in the user folder or on a drive root is slow: give a narrow path. A search stops after 20 seconds and then \
starts with '[SEARCH CUT SHORT: ...]'. Such a result is incomplete, and finding nothing in it does NOT mean that the \
file isn't there: search again in a narrower folder.

For text inside files use grep. For installed programs use windows action=find. For the user's own documents \
('that PDF from last week') use find_files.""",

    "grep": r"""Content search built on ripgrep. Prefer this over grep, rg or findstr in run_command: the results are \
paged, and after a content search from the working folder the files shown on the page count as read, so you can edit \
those lines right away. For file names use glob.

- Regex syntax (e.g. 'log.*Error', 'def \w+'). Escape braces, brackets, dots and parentheses that you mean literally: \
'interface\{\}', 'run\('.
- Filter files with glob (e.g. '*.py', '*.{ts,tsx}', 'src/**/*.py') or path (a folder or a single file): much faster, \
and less noise. The default is the working folder.
- output_mode: content shows the matching lines as file:line:text (the default; without the file name when path \
is a single file). File names are relative to path. files_with_matches gives paths only, \
the cheapest first look at where something occurs. count gives the number of matching lines per file.
- context (content mode only) shows that many lines before and after each match, at most 20. Often this saves a \
read_file.
- ignore_case=true ignores upper and lower case.
- multiline=true is for patterns that span lines; '.' then matches line ends too. A pattern with '\n' in it turns it on \
by itself.
- max_results is the page size (default 200 lines) and offset skips the lines you have already seen; when there is \
more, the last line gives the next offset. Both work in every output_mode. Large result sets waste context: narrow \
the search with a better pattern, glob or path instead of paging through everything.

Notes:
- Content mode shows at most 100 matches per file and cuts very long lines, so a total can read 'at least N'. For the \
real number use count.
- Hidden files, and the ones that .gitignore lists, are normally left out. To search one of those, give the file \
itself as path.
- 'no matches' comes with the pattern and folder searched. Before you conclude that something isn't there, check \
these, try ignore_case or a shorter pattern, and drop a narrow glob. A result that starts with \
'[SEARCH CUT SHORT: ...]' is incomplete and proves nothing about what is missing.
- An 'rg error' or 'invalid regex' means the pattern is malformed, usually an unescaped ( [ or {.

To see where a function is defined or used, code_intel has definition and references.""".replace("\\\n", ""),

    "file_ops": """File and folder management: move or rename, copy, delete, and create folders. Use this instead of \
move/copy/del/rm in run_command: it works the same on Windows and Linux, and deleted items are not removed for good \
but moved to ALICE's trash folder, so a mistake can be undone.

Actions:
- move: moves path to destination, or renames it when destination is a new name in the same folder. Changing only \
upper and lower case works too.
- copy: the same, but the source stays. Folders are copied with everything in them.
- delete: moves the items to the trash folder. The result says where each one went; to undo it, move it back from \
there.
- mkdir: creates the folder in path, with any missing folders above it. One that is already there is no error.

Rules:
- For several files give a paths list instead of path. destination must then be a folder; it is created if it is \
missing. One call with paths is better than one call per file.
- If destination is an existing folder or ends in '/', the source goes into it under its own name; otherwise \
destination is the new path.
- It does not overwrite an existing target: the call fails and nothing is moved or copied. Pass overwrite=true only \
when the user wants the old one replaced; that one then goes to the trash as well.
- Sources that don't exist are named in an error before anything is done.
- Delete only what the user asked to have deleted, and look first (list_dir) when you are not sure what is in a \
folder. System paths, and more than 20 items in one delete, need the user's approval.

When NOT to use: changing what is inside a file (edit_file), sorting the Downloads folder by type (find_files \
action=tidy), renaming or moving files together with edits to them (apply_patch).""",

    "notebook_edit": """Replaces, inserts or deletes a single cell of a Jupyter notebook (.ipynb). The other cells \
and their outputs stay as they are.

- You must read the notebook with read_file in this conversation before editing, or the call fails; also when it \
changed on disk since. The cells and their order are there.
- cell is the cell's number, counted from 0, exactly as read_file writes it above each one: '# %% cell 2' is cell=2.
- mode defaults to replace, which puts source in place of the cell's whole content; give all of it, not only the \
changed lines. insert adds a new cell at that number and moves the following ones down (the number of cells as cell \
appends it at the end). delete removes the cell and needs no source.
- After an insert or a delete the numbers of the cells behind it shift by one. For several of them, work from the end \
of the notebook to the start, or count again.
- cell_type is code or markdown. insert makes a code cell unless you give it; with replace it changes the type of the \
cell, and without it the type stays.
- A changed code cell loses its old output and is not run. Tell the user to run it if they need the new result.
- A number that doesn't exist gives an error with the range the notebook has.

Don't edit an .ipynb with edit_file or write_file: that breaks its JSON.""",

    "apply_patch": """Changes one or more files with a single patch: adding, deleting, editing and moving files. All \
or nothing: if one part doesn't fit, nothing is written to any file. The result lists each file as A (added), \
M (changed), D (deleted) or R (moved), with the diff.

When to use: changes that belong together and touch several files, such as a rename with all its callers, or a new \
module plus the lines that import it. Use this instead of calling edit_file one by one. For one change in one file \
edit_file is simpler; for several in one file multi_edit works as well.

Format:
*** Begin Patch
*** Update File: src/a.py
@@ def foo():
 context line
-old line
+new line
*** Add File: src/b.py
+line of the new file
*** Delete File: old.txt
*** End Patch

Rules:
- The patch starts with '*** Begin Patch' and ends with '*** End Patch'. Paths are relative to the working folder.
- In an Update every line starts with ' ' (context, stays), '-' (removed) or '+' (added). Put 3 lines of context \
before and after the change, copied from the file as they are.
- '@@ <line>' narrows down the place: the search goes on below that line. Give the complete line, e.g. \
'@@ def foo():'. Use it when the same lines occur more than once, since the first place that fits is taken.
- Several changes in one file: one '@@' part for each, in the order they stand in the file. '*** End of File' after \
a part ties it to the end of the file.
- In an Add every line starts with '+'. The file must not exist yet; to change one that does, use an Update.
- To move or rename a file, put '*** Move to: new/path' right under its Update File line, with or without changes \
below it. The target must not exist.
- Read each file you update with read_file first; an unread or since-changed file is refused, as in edit_file.
- Deleted files go to ALICE's trash folder, and the result says where.

When it fails: the error names the file and the part, and shows the lines that were looked for. Nothing was changed, \
so read that place again, correct the context and send the whole patch once more, not only the part that failed.""",

    "run_command": """Executes a shell command and returns its exit code and output. On Windows the shell is \
PowerShell 5.1 (newer PowerShell if it is installed), elsewhere bash. No console window opens.

- Prefer the dedicated tools where one fits: read_file, grep, glob, list_dir and edit_file for files, file_ops to \
move, copy or delete, git for git, github for pull requests and issues, windows action=open for programs with a \
window, blender for Blender, test_run for tests.
- Every call starts a new shell in cwd (default: the working folder). A `cd`, variables and functions do not carry \
over to the next call. Give cwd instead of a `cd` in front, and prefer absolute paths.
- Output is shown to you, not reliably to the user: tell them what matters in your reply. Error output stands under \
'[stderr]'. Long output is shortened, error lines stay, and the full text is in a file whose path is given: read the \
missing part there with read_file or grep, and don't run the command again for it.
- An exit code other than 0 counts as an error. Read the message before you try something else, and don't repeat the \
same command unchanged.
- Python code goes in python instead of command, as it is, without quoting: it never passes through the shell. Give \
only one of the two.
- Interactive commands (`git rebase -i`, password prompts, y/n questions) are not supported, because nobody can \
answer them. Use the flag that skips the question, or put input you know beforehand in stdin. python and stdin don't \
go together.
- timeout is in seconds: default 120, at most 1800. A command that isn't done by then goes on in the background; \
where that isn't possible, it is killed. The user can also move a running command there, or do so by writing a \
message. The result then says 'moved to the background' with the pid. It is still running, so don't start it again.

### Background
- background=true runs the command detached: you get its pid and first output after a moment and keep working. No `&` \
needed. When it exits, a message comes to this chat: '[Command pid=N finished: exit code C, S s]' with the end of the \
output. Do not poll its output while waiting.
- Use it for servers, watchers, and builds, installs or downloads that take minutes while you have other work.
- When your next step needs the result: process_wait. To wait on a condition, or to hear of every matching line: \
monitor, not a long `sleep` or a loop around one.
- process_output shows the output so far, process_stop ends the process. Stop servers you no longer need. What is \
still running when the chat is closed is stopped too.
- It takes no python or stdin: write the code to a file and run that file.
- A subagent gets no message at the end; there, wait with process_wait.

### Several commands
- Independent commands: separate calls in the same reply, they run in parallel. Git commands wait for each other, and \
so do installers (pip, npm, winget ...).
- Dependent ones: one command, chained with ';'. PowerShell 5.1 has no '&&' or '||': write \
`npm run build; if ($?) { npm test }`. In bash '&&' works.

### Windows
- Write PowerShell, not cmd or bash: `$env:NAME`, `Get-ChildItem`, `$null` instead of /dev/null.
- In a double-quoted string, "$name:" is read as part of a variable name; write "${name}:".
- Code after `python -c` or `node -e` loses its quotes and backslashes. Use the python parameter, or a file.

### Git
- The git and github tools use the user's GitHub key and check for protected branches and secrets; the shell does \
not. Take the shell only for what they can't do.
- Interactive flags (`-i`, as in `git rebase -i` or `git add -i`) don't work here.
- Commit or push only when the user asked for it. On a protected branch such as main or master, make a new branch \
first.
- Leave out files that probably hold secrets (.env, credentials.json, key files), and warn the user if they ask for \
exactly those to be committed.
- A bare `@name` in a pull request, issue or comment notifies the person with that login. Write one only for somebody \
you mean to reach; put placeholders, roles and code such as `@types/node` in backticks or drop the @.

### Approval and sandbox
- Commands that are hard to undo (recursive delete, force push, `git reset --hard`, disk and registry changes, \
shutdown, a script piped from the internet) ask the user first. Don't rewrite a command to get around the question, \
and if the user refuses, don't send it again.
- A command may run in a sandbox that can write only to its own folder and the temp folder; the result says so when \
that may be why it failed. unsandboxed=true is only for a command that failed because of the sandbox and really needs \
to write outside the project. The user is always asked.""",

    "process_output": """Shows the status of a background process and the end of its output: 'running', or 'finished' \
with its exit code. It is for processes from run_command background=true and for commands that were moved to the \
background while they ran. Returns at once, without waiting.

When to use:
- The user asks how it is going ('is the server still up', 'how far is the download').
- You need to see what a server or build printed, for example after a page it serves gave an error.
- Without pid it lists every background process ALICE started in this chat, with state and command. Use this when you \
no longer know the pid.

When NOT to use:
- Do not poll with it. The end of a command is reported by itself in a '[Command pid=N finished: ...]' message. If \
your next step needs a line of the output or the end, process_wait waits for it in one call; for longer waits there \
is monitor.
- Programs ALICE did not start: process_list.

Rules:
- tail_chars sets how much of the end you get: 4000 characters by default, 0 for the status only. Raise it when the \
start of an error is cut off.
- Error output is included. 'running' with no new output does not say that all is well, only that it has not ended.
- 'was not started by ALICE' means the pid is wrong or from another chat: call it without pid to see the right ones.
- Once it has shown you that the process finished, no separate message about the end comes any more.""",

    "process_stop": """Stops a running background process by its pid, together with its child processes, and returns \
the last output it printed.

- Takes the pid that run_command gave when it started the command with background=true, or when it moved it to the \
background. If you don't know it any more, process_output without pid lists them.
- Use it to end a server or watcher you started once it is no longer needed, to end a command that hangs or does the \
wrong thing, and before you start the same server again on the same port.
- The process is killed at once and gets no chance to save or clean up. Let an install or a database migration \
finish, unless the user wants it stopped.
- No '[Command pid=N finished: ...]' message comes for a process you stopped; this result is the end of it.
- Only for processes that run in the background of this chat; any other pid gives an error. Programs the user opened: \
process_kill, and only if they asked for it.""",

    "process_wait": """Waits until a background process finishes or pattern appears in its output, then returns the \
matching lines (or the exit code) and the end of the output.

When to use: only for a result your next step needs now, because it holds your turn. 'Start the server, then open the \
page': run_command with background=true, then process_wait with pattern='Local:.*http|error', then the browser. \
Without pattern it waits for the end of the process.

When NOT to use:
- You have other work to do, or the user could go on talking to you: the end of a background command is reported by \
itself, in a '[Command pid=N finished: ...]' message.
- For minutes of waiting, or for every line that matches and not only the first: monitor.
- Never loop process_output or `sleep` instead of it.

**Silence is not success.** The pattern must match failure too, not only the good line: 'ready|listening|error|\
Traceback|EADDRINUSE', not just 'ready'. With only the success word, an error the process survives looks exactly like \
one that is still starting, and you wait until the timeout. Ask yourself before the call: if this went wrong right \
now, would my pattern match? If you don't know how a failure would look, make the pattern broader; a match too many \
costs less than a missed crash.

Rules:
- pattern is a regular expression, checked line by line, ignoring upper and lower case.
- Only output that arrives AFTER this call is checked. run_command already showed you the first lines: if the one you \
want is among them, don't wait for it.
- timeout is in seconds: default 60, at most 600.
- 'pattern seen' gives the matching lines: read them, since it may be the failure part that matched.
- 'finished (code N)' with 'pattern not seen' means that the process ended first. For a server that is a crash; the \
reason is in the output below it.
- 'timeout: still running' is not an error. The process keeps running and you can wait again, but look at the output \
first to see whether it moves at all.""",

    "process_list": """Lists the running processes of the computer as a table with PID, RAM and CPU use, the biggest \
first.

When to use:
- 'What is eating so much RAM': sort=memory, which is the default.
- 'Which program is slowing the computer down': sort=cpu.
- 'Is X open', 'is Steam running': give name.
- Before process_kill, to find the right name or PID.

When NOT to use:
- For open windows and their titles use windows action=list.
- For background commands ALICE started: process_output.
- For the load of the whole computer, disks or temperature: system_info.
- Don't write a tasklist or Get-Process command; use this.

Rules:
- name matches any part of the process name, ignoring case: 'chrome' also finds chrome.exe. The name of a process can \
differ from the name of the program; if nothing is found, try a shorter part of it.
- CPU is measured since the previous call of this tool, so the first list can show 0 for everything. For a question \
about CPU call it, and again after a few seconds, and answer from the second list. Above 100 means more than one core.
- One program often has many processes (a browser has one per tab). Add them up before you say how much it uses.
- At most 40 rows are shown; limit changes that.
- 'no process found' with a name means that nothing with that name runs right now, not that it isn't installed.""",

    "process_kill": """Force-ends a process by PID or by exact name. By name, ALL processes with that name are \
closed: 'chrome.exe' ends every window and tab of Chrome.

When to use: only for what the user asked to have closed ('kill the game, it is frozen', 'close every Discord \
process'), when closing it normally doesn't work or it has no window.

When NOT to use:
- To close an app gently, try windows action=close first. A program ended here can't ask whether to save, and unsaved \
work can be lost.
- For background commands ALICE started itself use process_stop.
- Not on your own initiative to free RAM or a port. Say what holds it and ask.

Rules:
- If you don't know the name or PID, use process_list first; don't guess. PIDs are used again after a process ends, so \
take one from a fresh list.
- name must be the exact process name, ignoring case; on Windows '.exe' may be left out. It is used only when pid is \
not given. Give pid when just one of several is meant.
- Don't close system processes (explorer, svchost, csrss). For the ones Windows or Linux can't run without, and for \
ALICE itself, the user is asked first.

Results: 'terminated' lists the PIDs that really ended. 'could not close it' gives the reason; access denied usually \
means that the program runs as administrator, so tell the user instead of trying other ways. 'no matching process' \
means that it has already ended or has another name: look it up with process_list.""",

    "system_info": """Returns the computer's current state in one go: operating system, CPU (model, cores, use), RAM, \
GPU (use, memory, temperature), every disk and how full it is, battery and network.

free_memory=true does something else: it gives back the memory that you, ALICE, hold and don't use right now, and says how \
much came back. For 'free up memory, I'm going to play' or before a local model starts. It closes only idle parts of ALICE \
(her browser, MCP servers, voice models), never what is in use and never the user's programs; all of it comes back by itself. \
Tell the user the result in a sentence or two. To find other programs that take memory: process_list.

When to use: for questions about right now, like 'why is the computer slow', 'how full is the disk', 'how hot is the \
GPU', 'how much battery is left', 'which Windows is this'. Also before something that needs a lot of room or memory, \
such as a big download or a local model.

When NOT to use:
- For past values ('how hot was the GPU yesterday') use metrics.
- For which program causes the load: process_list.
- Don't try to collect the same information with run_command (wmic, Get-CimInstance).

Notes:
- The values are one moment, and CPU use is measured over half a second. A single high number proves little; call it \
again before you name the cause.
- GPU use and temperature are there only for NVIDIA cards; for others you get the name at most, and 'bilinmiyor' means \
unknown. Say that you can't read it instead of guessing.
- Network is the amount sent and received since the computer started, not the current speed.
- The battery line is missing on a computer without one.
- Answer with the numbers that belong to the question, not with the whole list.""",

    "test_run": """Test runner: runs pytest, unittest or a custom test command in the working folder and summarizes \
the results. It separates failures from noise (passing tests) and reports only the real breakages and the summary \
line, together with the duration and the exit code.

When to use: after a change, to see whether the tests still pass; to reproduce a reported failure before you fix it; \
when the user says 'run the tests'.

When NOT to use:
- To run ordinary shell commands use run_command, not this; this is only for tests.
- For a quick look for syntax and type errors after an edit, code_intel action=diagnostics is faster.
- For a suite that takes many minutes: run_command with background=true. This tool holds your turn, and at the timeout \
the tests are killed, not moved to the background.

Rules:
- Without command it runs pytest. path limits it to a file or folder and is put at the end of the command: \
path='tests/test_core.py', or 'tests/test_core.py::test_name' for a single test. Start with the tests of what you \
changed, then run the rest.
- command is any other test command, e.g. 'python -m unittest', 'npm test' or 'pytest -x -k login'. It goes through \
the shell (PowerShell on Windows, otherwise bash).
- timeout is in seconds, default 120. 'TEST TIMEOUT' says that it ran out, not which test hangs; run a smaller part or \
raise it.
- With filter_noise=true (the default) you often get only the names of the failed tests and one line for each. For the \
full traceback run just that test again with filter_noise=false.
- If the output of another test runner can't be parsed, you get the raw output, shortened.

Report the result as it is: if tests fail, say which and why. Don't call work finished while they fail, and don't \
weaken or skip a test only to get a green run. 'no tests ran' is not a pass either: check path and the working \
folder.""",

    "code_intel": """Understanding and checking code: errors in a file, what is in it, where something is defined and \
where it is used. No language server is needed.

Actions:
- diagnostics (paths): errors and warnings in one or more files. Python: syntax, then ruff and pyright if they are \
available. TS/JS: type errors if the project has tsc, otherwise node --check for JavaScript. Go: go vet. Rust: cargo \
check. JSON and TOML: whether they parse. Use it as a quick check after editing a file, before the tests.
- symbols (paths): the classes, functions and constants in a file with their lines. Use it to find where to look in a \
big file without reading all of it, then read that part with read_file (symbol or offset).
- definition (symbol): the place or places where a function, class or type is defined. For 'where is load_config \
written'.
- references (symbol): the lines where a symbol is used. Use it before a rename or a changed signature, to see the \
impact on every caller.

When NOT to use:
- For any other text or pattern in the code use grep, for file names glob.
- It doesn't run the program: 'no problems' means that the checkers found nothing, not that the code works. Run the \
tests with test_run.

Rules:
- paths takes at most 10 files, absolute or relative to the working folder; further ones are left out.
- symbol is one plain name such as MyClass or load_config, without dots, brackets or arguments.
- root limits definition and references to a folder (default: the working folder). In a big tree this is faster and \
gives fewer false hits.
- definition and references compare text, not meaning: two things with the same name both show up, also in comments \
and strings, and a name put together at run time does not. Look at the lines before you change them.
- A long list is cut (references at 150 results, and at most 50 lines from one file), so before a rename check a \
common name with grep as well.
- 'no checker for this file type, or it isn't installed' means that the file was not checked at all. Don't report it \
as free of errors.""",

    "find_files": """Finds and opens the user's OWN files by name, type and date: 'the PDF I downloaded last week', \
'the Excel file I opened yesterday', 'where is my internship letter'. Returns the newest first, each with date, size \
and full path. For code search use glob or grep.

Actions:
- recent: files the user opened lately, from the list Windows keeps, with the time they were opened. For 'I opened', \
'I worked on'. If nothing there fits, or on another system, the personal folders are searched instead.
- downloads: the Downloads folder with its subfolders, by date. For 'I downloaded'.
- search: files by name in Desktop, Documents, Downloads, Pictures, Videos and OneDrive. For everything else.
- open: opens the file in path with its default program.
- tidy: sorts the files in Downloads into subfolders by type. Files from the last day, unfinished downloads and types \
it doesn't know stay where they are.

Rules:
- query holds words from the file name, and all of them must appear, in any order. Use the few words the user is sure \
of, in the language the file is probably named in. It does not look inside files: for text in files use grep on the \
folder.
- kind filters by type; its values are Turkish (sunum: slides, resim: image, ses: audio, arşiv: archive, kurulum: \
installer, metin: text, kod: source code). days limits it to recent days: 'yesterday' is 2, 'last week' is 8.
- When found, say the path. If several fit, name the likely ones with their dates and ask which one is meant. If the \
user wants it opened, use open with the path as it was given.
- Call tidy without apply first and show the user the plan; once they approve, call it again with apply=true. Never \
move their files without that yes.

When nothing is found: a file that is not listed may still exist. search goes only five folders deep, stops after a \
few seconds, skips hidden folders and shows 20 results at most (recent and downloads 15). Try one shorter word, drop \
kind or days, or try another action. If you know a folder outside the ones above, use glob there. Then tell the user \
where you looked, instead of saying that the file doesn't exist.""",
}
