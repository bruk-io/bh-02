---
kind: task
step: 4
delivers: [R1, R3, R7, R8, R9, R10]
depends: [02-reply-step-limit, 04-input-time-limit, 05-background-time-limit]
size: 3
---
# Task: The three limits are proved through the composed app

## What to build

The second slice of step 4 of `intent/bounded-work/plan.md`: the proof that the three limits work in
the composed app (R1, R3, R9, R11). Tasks 02, 04 and 05 build them; this one adds no behaviour.

Add `bh-02/app/tests/test_limits.py`, using the fake models in `bh-02/app/src/bh_02/testing.py` (and
adding to them what it needs):

- It boots the shipped layer and reads each row's config: `loop` `max_steps` 50, `python` `seconds`
  600 and `agents` `background_seconds` 1800 when unset.
- It runs each of the three limits set small by a `--patch`, answered yes, answered no and after the
  app has ended, and set to 0. A `--patch` override replaces a row's whole config, so a `loop` override
  keeps `requires`.
- It leaves an approval question, the question of a `tools.NAME(...)` call and a foreground
  sub-agent's question open past a small time limit, and sees no limit question.
- With `--no-jail`, and with an `approval` row that lets everything run, the limit question still
  reaches `output.confirm`.

A test that fails here is a fault in the task that built the behaviour: fix it in that code and say so
in the pull request. Do not weaken the test.

## Done when

- `test_limits.py` shows the three shipped numbers, and a `--patch` changing each.
- Each of the three limits has a case answered yes, answered no, with nobody to answer, and set to 0.
- A case shows each of the three kinds of question left open past a small limit with no limit question.
- A case shows the limit question reaching the person under `--no-jail`.
- `scripts/check` passes.
