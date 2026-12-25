---
kind: task
step: 2
delivers: [R2, R4, R11]
depends: [01-allowance]
size: 3
---
# Task: A reply asks before its 51st model step

## What to build

Step 2 of `intent/bounded-work/plan.md` (R2, R4, R11 of the spec). A **limit question** is the
question "keep going?" bh-02 puts to the person when a limit is reached.

In `bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/loop.py` and `wiring.py`:

- `LoopConfig.max_steps: int = 50`, 0 for none. A negative number or a non-integer raises a
  `ValueError` that says what to write. `LoopModel` takes `max_steps`, and `wiring.loop` passes it.
- `LoopModel` takes the `Confirm` (`output`, which the row already injects) besides `approval`, and
  counts model steps in `_reply`. At the top of the `while True` loop, when the count has reached what
  is allowed, it puts `{"name": "limit", "title", "lines", "input": {"steps": n}, "language": "text"}`
  to `output.confirm` directly, never through `approval`. It has no `runs`, which every call question
  has. That one place covers both ways a reply goes on: after an `act` step's calls, and after a
  feedback entry (`max_nudges`), which counts as a step.
- Yes adds `max_steps` to what is allowed. No appends an assistant entry saying the reply stopped at
  its limit of n model steps, then yields a `note` saying the same and
  `{"type": "stop", "reason": "limit"}`. A reply cancelled while the question is open appends a
  `STOPPED` assistant entry, as a stopped step does.
- `Asked.approve` and the limit question are put inside `paused()` from `cordis_helpers` (task 01),
  so no question the loop asks counts against a time limit.

In `bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/child.py`, `child_rows` sets
`max_steps = 0` on the copied row whose `use` is `agent:loop`, so a sub-agent whose type has more
than 50 steps is never asked.

In `bh-02/app/src/bh_02/testing.py`, add a fake model that asks for a call on every step until told to
stop, for this task's wiring tests and later tasks'. Change the rows of `bh-02/CONTRACTS.md` whose
shapes this changes (`loop` config and stop reason, `question`). The ui needs no change.

The headless-mode work also changes what `output.confirm` answers. Whichever is built second must
answer a limit question (`name` `limit`, no `runs`) no, whatever `--allow-all` says, and test it. If
`--allow-all` is already on `main` when you start, that is part of this task.

## Done when

- With the looping fake model, exactly one limit question is put before the 51st model request.
- No question is put when the 50th step answers, and a fed-back step counts.
- After a yes the next limit question comes exactly 50 steps later.
- On a no, or with nobody to answer, the transcript's last entry says the limit and its size, the
  events are a `note` and `stop` with reason `limit`, and the next message is answered, with a test
  checking what that next request holds.
- A test shows the limit question reaching `output.confirm` when the `approval` rule lets every call
  run unasked.
- A test shows a reply cancelled while the question is open leaving a `STOPPED` entry.
- `max_steps = 0` never asks, and a bad value raises an error saying what to write.
- A test shows the child's loop row carrying `max_steps = 0`.
- `scripts/check` passes.
