---
kind: task
step: 4
delivers: [R1, R2, R6, R11, R12, R14]
depends: [02-verbatim-chat, 03-headless-rows]
size: 5
---
# Task: Add bh-02 run [TASK]

## What to build

Step 4 of `intent/headless-mode/plan.md`; the spec's R1, R2, R6, R11, R12 and R14. The command
`bh-02 [group options] run [--allow-all] [TASK]`. It uses the `tui:headless` and
`tui:headless_agents` components and `chat:converse`'s `verbatim` config, built by the tasks it
depends on. Paths are under `bh-02/app/`.

It is a 5: the command shares the session steps with the app, adds signal handling and exit
statuses, and carries the wiring tests for the whole run. It is not split, because a command merged
without the signal handling would exit 0 on Ctrl-C, against R11.

- `src/bh_02/cli.py`, the `run` subcommand with `--allow-all` (off by default). It takes the group's
  options (`--model`, `--patch`, `--trace`, `--no-jail`, `--resume`) from the parent context.
  `main` returns early for a subcommand, so the session, resume and farewell steps `main` does now
  move into a function both call.
- The task is the argument, or else all of standard input, read before a session is made. No
  argument with a terminal on standard input, an empty task, or one that is not UTF-8 is a
  `click.UsageError`.
- It passes overrides to `run()` (`bootstrap.run` already takes `overrides`): `ui` (`use =
  "tui:headless"`, `disabled = False`, with the task, an `allow` function of the command's own and
  the history path), a `headless-agents` row using `tui:headless_agents`, and `chat` with
  `verbatim`. Overrides are held in memory and come after every layer, so nothing is written to
  `session.toml` and a `--patch` file can't replace them. No file or environment variable turns the
  allowance on, and it is not saved with the session.
- `src/bh_02/sessions.py`: a public function for a session's history path, which `session_layer`
  uses too.
- `_launch` takes the overrides. For a headless run, Ctrl-C exits 130 and not 0, and SIGTERM cancels
  the run's task (`loop.add_signal_handler`), so the rows unwind, and exits 143. The app's exit
  statuses stay as they are. A run that does not start keeps `_launch`'s path: exit 1, and a new
  session discarded. The closing session line goes to standard error.
- `tests/test_command_line.py`: `test_there_is_no_one_shot_command` pins that there is no one-shot
  command, which the spec reverses. Rewrite it to pin `run`'s usage errors, and keep its check that
  an unknown subcommand exits 2.
- `tests/test_headless_wiring.py` (new), with fake models from `bh_02.testing`.

## Done when

- `test_command_line.py` shows the task taken from the argument and from standard input; a terminal on standard input, an empty task and bytes that are not UTF-8 each exit 2 and make no session; and `ask` still exits 2 as an unknown command.
- `test_headless_wiring.py` shows `!` and `/` tasks reaching the model and running no command.
- Without the flag, an input (unconfined), an extension load, a sub-agent's call and a start past `session_agents` are each refused and listed, and the run still answers with exit 0. With `--allow-all` the same cases all run.
- With a confined fake runner and no flag, an input runs unasked and nothing is listed.
- A `--patch` that sets the `ui` row's config leaves the run refusing; after an `--allow-all` run the session's files hold no allowance, and `--resume` without the flag refuses.
- The exit status is 0 for `answered`, and non-zero for a model failure, a truncated reply and no usable model; a refused run and an answered run keep standard output to the answer alone.
- The task is sent once even when the chat row is restarted during the run.
- After a run the session is listed by `bh-02 sessions`, its `events.jsonl` replays the task and the answer, and `bh-02 trajectory` reads it.
- A background sub-agent's effect is there when the command returns.
- `--model`, `--patch`, `--trace`, `--no-jail` and `--resume` work for `run`, and on darwin `bh-02 run x` without `--no-jail` exits 1, names `--no-jail` and leaves no new session.
- `scripts/check` passes, and nothing in `libs/` changed.
