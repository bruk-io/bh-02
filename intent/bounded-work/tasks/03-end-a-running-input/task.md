---
kind: task
step: 3
delivers: [R5, R6]
size: 3
---
# Task: The python process can end a running input and keep its output

## What to build

The first of two slices of step 3 of `intent/bounded-work/plan.md`: the python process's half, a way
to end a running input without cancelling the call. The other slice (task 04) times the input and
asks. This task's `delivers` is the whole step's; its own part is the interrupt behind R6.

In `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/client.py`:

- `PythonProcess.end_input()` asks the running call to end. With no input running it does nothing.
- `_exchange` waits on the input or that request. On the request it cancels a `tools.NAME(...)` call
  in flight (`_until_done` awaits it inline today, so run it as a task of its own, which lets a
  foreground sub-agent inside the input end with it), sends the interrupt it sends for Ctrl-C, and
  reads on until `done`, so what was printed is kept and the call answers as usual.
- After the config's `grace` without a `done`, it stops the process and the result says the variables
  are gone.
- A request that arrives while a startup file runs also keeps the input after it from running.

Ctrl-C (the call cancelled) keeps working as it does today. The words saying a time limit was reached
are the loop's, in task 04, not this one's.

Add the tests to `bh-02/plugins/python-cordis-plugin/tests/test_python_tool.py`, on a real process.

## Done when

- A test ends a running input and reads what it had printed in the call's result, then reads a
  variable it had set from the next input.
- A test ends an input that swallows `KeyboardInterrupt` past `grace`, and the result says the
  variables are gone.
- A test ends an input while it waits on a `tools.NAME(...)` call, and that call is cancelled.
- A test shows that a request during a startup file keeps the input after it from running.
- The existing Ctrl-C tests pass unchanged.
- `scripts/check` passes.
