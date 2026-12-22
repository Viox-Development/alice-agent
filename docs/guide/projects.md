# Projects

English · [Türkçe](tr/projects.md)

A project is for a job too big for one chat: an app with a backend and a frontend, a change across a whole codebase, a
website from nothing. ALICE leads, several agents work at the same time, and each piece is reviewed before it counts.

It uses several times the tokens of a chat. For an ordinary job, just ask in the chat.

## Start one

Say "do this as a project" in a chat, or press **+** (New project) above the chat list on the left. Then:

1. Write the **goal**. A template helps for a new feature, a bug, a review, a refactoring or tests.
2. **Let Alice plan** the agents, or **I'll define the agents** to set each one's task, model and folder yourself.
3. In the settings, choose the folder and the **check command**, for example `npm test`. With **Make the result a PR**,
   everything happens on a branch of its own and ends in a pull request; your copy stays as it is.

## What happens then

1. **Plan.** ALICE reads the code, splits the job into parts that don't get in each other's way, and has the
   [council](council.md) look at the plan.
2. **Work.** Up to five agents work at once (`[agent] team_max_parallel`), the others wait their turn. They can ask each
   other and ALICE. A question only you can answer appears as a card.
3. **Review.** Each finished part is tested and judged. It is approved, or goes back with what to fix.
4. **The end.** The whole is checked once more, and you get a summary.

An agent that gets stuck is started again with another model. You can close the window: the project goes on, and after a
restart you continue it with **Resume**.

## The project page

- **On the left:** the agents, grouped by what they are doing, the talk among them, the timeline and the council.
- **An agent's page:** its conversation as it happens, its **Changes**, and **Approve** or **Request changes** when it is
  done. You can write to it, stop it, or undo what it did.
- **Preview:** for a website, the site itself, for desktop and phone.
- At the top, the progress and the tokens used so far.

Your own approval always counts, whatever the reviewers think.

## Websites and design

For anything people look at, one agent first studies good sites on the subject and writes `DESIGN.md`: for whom it is,
type, colors, and what to avoid. The others follow it. The finished pages are looked at in pictures, on desktop and
phone, and checked for the patterns that make a site look machine-made.

## Being told

A desktop notification comes when a project asks something, finishes or fails; `[agent] team_notify = false` turns that
off. The [phone app](phone.md) shows projects too. Without the app, [ntfy](https://ntfy.sh) can bring the
notifications: put a topic name that nobody can guess in `[notify] ntfy`.

## What agents may do

They read and write files, run commands and use the web. They can't use your screen, and their file tools can't write
outside the folder they were given. Their approvals carry the project's and the agent's name. How often they ask you is set in
[Permissions](permissions.md).
