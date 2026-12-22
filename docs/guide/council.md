# Review council

English · [Türkçe](tr/council.md)

Instead of one opinion, you get several that argue with each other. The council looks at an idea, a decision, a file, a
pull request or finished work, and votes.

In a chat: `/kurul should we move to PostgreSQL?` (or say "ask the council"). In a [project](projects.md) it meets by
itself.

## Who sits in it

| | |
|---|---|
| **Critic** | looks for bugs, gaps and risks, and must show evidence |
| **Advocate** | shows what is good, and refutes what is exaggerated |
| **Checker** | tries the claims out: reads the file, runs the test, marks each one verified, refuted or unclear |
| **Experts** | security, performance or the user's eye, only when the subject needs them |

## How it decides

First everyone reviews alone. Then the checker tests the findings, and they debate until nobody changes their mind.
Everyone votes to approve, to approve with conditions, or to reject.

- An objection that was refuted doesn't count.
- An expert's vote counts double on their own subject. **Yours counts three times.**
- A verified critical finding blocks the work, whatever the votes say.

At 60% or more the work is approved, and below 40% it goes back with a list of fixes. In between ALICE decides, or asks
you when it matters.

A small matter gets two reviewers and one round. Something critical, such as security, data or payments, gets everyone
and three rounds.

## Your own rules

Put a `REVIEW.md` in the project with what must always hold, for example "every public function has a test". The council
goes by it.

If the project has a check command, it runs before each review, and the result counts as evidence.

## In projects

It looks at the plan, at each finished part and at the whole. A plan is revised once at most, a part is sent back twice
at most; then ALICE decides. For websites, the reviewers look at pictures of the pages
(`[agent] team_screenshots = false` turns that off). You see every finding, vote and argument in the **Council** tab, and
can vote yourself.

You can switch the council off when you start a project.
