# Coding

English · [Türkçe](tr/coding.md)

Choose the project's folder under the message box (or start `alice` in it) and say what you want. ALICE reads the code,
edits files, runs commands and tests, and shows every change as a colored difference.

> "The login test fails. Find out why and fix it."\
> "Add a dark mode and open a pull request."

## Tell her about the project

`/init` studies the project and writes an `ALICE.md` with what an agent needs to know: how to run it, how to test it, what
to be careful with. She reads it in every chat in that folder. If you already have a `CLAUDE.md` or `AGENTS.md`, she
reads that too.

## Plan first

`/plan`, or **Plan** under the message box, lets her read and research but change nothing. She writes a plan; when you
agree, change the mode and tell her to go ahead.

For how freely she may work after that, see [Permissions](permissions.md).

## Reviews

| Command | |
|---|---|
| `/review` | looks for real bugs in your changes, and changes nothing |
| `/review deep` | the same with several reviewers |
| `/security-review` | looks for security holes |
| `/simplify` | cleans up the changed code, and does edit it |
| `/verify` | starts the program, tries the change in it and shows the evidence |
| `/kurul` | lets the [review council](council.md) argue it out and vote |

Each can be followed by a pull request or a branch, such as `/review 123`.

`/verify` doesn't rely on the tests: she uses the changed place as you would, and then tries to break it. If starting your
program took some working out, she offers to keep the way as a [skill](customize.md#skills), so the next time is quicker.

## Git and GitHub

ALICE commits, makes branches, opens pull requests, reads reviews and explains why a check failed. When she opens a pull
request she keeps watching it: failing checks and comments from people with write access come back to the chat.

She uses the sign-in of the `gh` program if you have it, otherwise a `GITHUB_TOKEN` that you add on Settings →
Connections → Services. In the folder window, the **GitHub** tab lists your repositories and clones one with a click.

What she won't do without you:

- **Merging or closing** a pull request always asks, and she doesn't merge while checks fail or run.
- **Pushing to `main`** is refused; she makes a branch. If you tell her to, she asks first. So does a force push.
- **Files that look like keys** are never committed.

```toml
[github]
protected_branches = ["main", "master"]
merge_method = "squash"     # merge | squash | rebase
undercover = "off"          # on: commits and comments don't mention ALICE; auto: only in public repositories
```

## Bigger jobs

- **A helper on the side.** ALICE can hand a part of the work to a subagent, and give it its own copy of the repository.
  [Make your own](customize.md#subagents).
- **A project.** Several agents work in parallel, with a lead and reviews: [Projects](projects.md).
- **A workflow.** For a job over hundreds of files or many checks, she writes a small script that sends many agents out
  and has their findings checked by others. Say the word *ultracode* in your message, or switch it on in the Thinking
  menu. It uses a lot of tokens; `+500k` in the message sets a ceiling.

A workflow worth keeping goes to `.alice/workflows/` in the project; say its name to run it again.

## Long jobs

A build, a download or a training run can take hours. Ask ALICE to keep an eye on it, and she watches its log, its process
or a status command while you do something else:

> "Start the training and watch it. Tell me if it hangs or falls under 70 tokens per second."

- **Problems** come to the chat: the output stops, a number stays past a limit, an error shows up, the job ends too early.
  If no ALICE window is in front, you also get a notification.
- **Progress**, such as a finished step, only comes to the chat. A healthy job says nothing else.
- **A card** over the message box shows what she watches, the last output and the time left. **Stop watching** ends the
  watch; the job goes on.
- She stays until the job ends, for at most a week. Before she starts, she can try her rules on lines the log already has.
- After a restart she reads the log on from where she was. A process that she had started herself can't be followed any
  more then, and a command that could change things isn't run again; she tells you in the chat.

## Deep research

`/deep-research which HOTAS should I buy for DCS?` sends up to 40 agents out:

1. If the answer depends on something you haven't said, such as your budget, she asks first.
2. Five agents search from different angles, and up to 15 pages are read.
3. The nine most important claims go to two agents each, who try to prove them wrong. What both refute is dropped, and
   what one of them refutes is marked as disputed.
4. You get the answer, how sure each finding is, and links to the sources.

It takes some minutes and a lot of tokens. For a quick question, just ask.

## Turn mistakes into tests

When ALICE gets something wrong, keep it and see whether a later version does better:

```bash
alice eval --from-log 20     # the last 20 spoken requests as drafts
alice eval --add "what is the difference between the F-16 and the F-15"
alice eval                   # run them all, and see what got better or worse
alice eval --live            # hard requests to ALICE Live with your own Gemini key; asks before it starts
```

**Didn't like it** under an answer adds that one. The cases are in `~/.alice/evals.toml`, where you can write what an
answer must or must not contain. A test run never changes anything on your computer.

To measure models on whole programming tasks, see [evals](../../evals/README.md).
