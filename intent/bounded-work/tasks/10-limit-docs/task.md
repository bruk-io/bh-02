---
kind: task
step: 7
delivers: [R16]
depends: [02-reply-step-limit, 04-input-time-limit, 05-background-time-limit, 08-tell-of-an-ended-agent, 09-agent-wait-running]
size: 3
---
# Task: The docs say what the limits are and how to change them

## What to build

Step 7 of `intent/bounded-work/plan.md` (R16). Tasks 02, 04, 05, 08 and 09 build what this describes.

Update `bh-02/CONTRACTS.md` (the `tools`, `loop`, `output`, `question` and `asides` shapes: check what
earlier tasks already changed), `bh-02/GLOSSARY.md` (limit, limit question, allowance),
`bh-02/app/README.md`, the READMEs of `agent-cordis-plugin`, `python-cordis-plugin` and
`subagents-cordis-plugin` under `bh-02/plugins/`, and `docs/bh-02/how-it-works/` (`loop.md`,
`python-tool.md`, `prompt-and-asides.md`).

Each says, where it covers them: the three defaults (50 steps, 600 seconds, 1800 seconds), the row and
config name of each (`loop` `max_steps`, `python` `seconds`, `agents` `background_seconds`), 0 for
none, what a yes, a no and nobody to answer do, that a parent is told of an ended background agent,
and that a `--patch` override replaces a row's whole config, so a `loop` override keeps `requires`.

## Done when

- Every document named above is updated or already says it correctly, and the pull request says which.
- The names, defaults and behaviour described match the code on `main`.
- The app's README shows a `--patch` for each limit, and the `loop` one keeps `requires`.
- `scripts/check` passes, the strict docs build with it.
