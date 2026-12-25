---
kind: task
step: 3
delivers: [R5, R6]
depends: [01-allowance, 02-reply-step-limit, 03-end-a-running-input]
size: 5
---
# Task: A python input asks at 600 seconds

## What to build

The second slice of step 3 of `intent/bounded-work/plan.md` (R5, R6): the input is timed, the person
is asked while it runs, and a no ends it. It uses the allowance (task 01), the loop's `Confirm` and
limit question (task 02) and `PythonProcess.end_input()` (task 03).

It is a 5 because the call moves into a task of its own with a question beside it: a mistake leaves a
call unanswered in the transcript, an input running after its reply ended, or a question left on the
screen. It is not split further: asking, yes, no and a stopped reply are one piece of control flow,
and none of them works without the others.

- `agent_cordis_plugin/tools.py`: `ToolBroker.register` takes `seconds: float = 0` and
  `end: Callable[[], None] | None = None`, kept on the registration. The loop's `Tool` protocol
  (`loop.py`) and the python wiring's `_Tools.register` name them.
- `python_cordis_plugin`: `PythonProcessConfig.seconds: float = 600`, 0 for none, a bad value raising
  an error that says what to write. `wiring.tool` passes `seconds` and `started.end_input` to
  `tools.register`. Only `python` registers a limit.
- `agent_cordis_plugin/loop.py`: a call of a tool with `seconds` runs in a task made under an
  `Allowance`. When it is spent, the loop puts the limit question (`name` `limit`, no `runs`, through
  `output.confirm`, inside `paused()`) in a second task, beside the running call. If the call ends
  first, the question task is cancelled (the ui takes the question down) and the call answers as
  usual. Yes renews. No calls the tool's `end()`, awaits the call, and adds to its result that it
  reached its time limit, was not allowed to go on, and that the work should be split, not run again
  as it was. A stop of the reply cancels both tasks and awaits them, so the existing interrupt path
  runs before the calls are answered.
- Change the rows of `bh-02/CONTRACTS.md` whose shapes this changes (`tools`, `question`).

Tests go in `agent-cordis-plugin/tests/test_loop.py` (fake tool, fake clock) and
`test_agent_tools.py`.

Open question (the plan's P3, its author's, not the owner's): the python tool's prompt says an input
runs until it ends, which is no longer quite true. Recommendation: leave the prompt as it is, since
the spec puts nothing about a limit in it and the model is told why when an input is ended.

## Done when

- Tests show the question arriving while the call is still running, and a call that ends before the
  answer withdrawing it and answering as usual.
- After a yes the next question comes exactly one allowance later.
- On a no, or with nobody to answer, the call's result holds the tool's own output and then says the
  time limit, that it was not allowed to go on, and that the work should be split.
- A test shows a reply stopped while the question is open: both tasks end and every call in the
  transcript has an answer.
- A test shows that a question the call itself puts is not counted against its seconds.
- The python row's `seconds` is 600 when unset, 0 never asks, and a bad value raises.
- `scripts/check` passes.
