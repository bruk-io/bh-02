---
kind: task
step: 3
delivers: [R4, R5, R7, R9, R10, R13]
depends: [01-why-no]
size: 5
---
# Task: Add the headless rows that answer in place of the app

## What to build

Step 3 of `intent/headless-mode/plan.md`; the spec's R4, R5, R7, R9, R10 and R13. The rows that bind
`input`, `output` and `frame` with no app. No command starts them yet. Paths are under
`bh-02/plugins/tui-cordis-plugin/` unless they start at the root.

It is a 5: several parts move together (three keys, the approval answer, two streams, the refusal
list, waiting on sub-agents and on the composition), and the plan calls it the riskiest step.

`src/tui_cordis_plugin/headless.py` (new) holds the values. `wiring.py` gets two components,
re-exported by `__init__.py` (the existing `tui` entry point finds them). The streams are passed to
the values, so unit tests use their own. `TuiConfig.headless` (the app with no terminal, for tests)
is another thing and stays as it is.

`tui:headless` (`inject=(LIFECYCLE, LOADER)`, `provide=(INPUT, OUTPUT, FRAME)`) takes the config
`task: str`, `allow: Callable[[], bool]`, `history: str | None`. It refuses an `allow` that is not
callable, with an error saying what to do: no TOML value is callable, so no layer or `--patch` file
can turn the allowance on, even one that names this component in a row of its own.

- `input.read()`, first call: await `loader.settle()`, then return the task. Without the wait an
  extension's tools are missing from the whole run (the plan's Risks, C7).
- `input.read()`, second call: wait until the roster's `running()` is 0 (through `roster.watch`),
  write the refusal list, then return `None` if the last stop was `answered`, else raise a failure
  with `kind` and `message`, which reaches the command line through the chat row's `done`.
  `interrupted()` and `closed()` never return by themselves. The task is given once: a restarted
  chat row that reads again gets this second-call behaviour, never the task again.
- `output.show()`: each call keeps its own text buffer, because a sub-agent's note and usage are
  shown while the reply streams. The buffer starts again at a `tool_call`, goes to standard output
  at a `stop` with reason `answered`, and is dropped at any other stop. Notes, other stop reasons
  and one line for each tool call go to standard error. It records to `History` what the app records
  (`user`, the events with runs merged by `history.merged`, `reply_end`, `noted`).
- `output.confirm()` returns `allow()`. When that is false it keeps the question's title and, for a
  sub-agent's, its `agent` label. `output.why_no()` returns `this run has nobody to ask`. This is
  the one place the policy is: the askers and `runner:approval` are not changed.
- The refusal list is written once, to standard error: by `read()`, or by the row's inverse when the
  run ends any other way. No refusal, no list.
- `output.notice()` and a `failed` lifecycle event go to standard error. `frame.status` and
  `frame.commands` return removers and show nothing.

`tui:headless_agents` (`inject=(ROSTER, FRAME)`) hands the roster to the headless frame. It is a
component of its own because the agents row depends on `output`.

Root `pyproject.toml`: add the two components to `over-exposed-module-symbol`'s `allow`, and only the
functions that write a stream to `no-impure-functions`' `exclude`, each with its reason. What is
final text and what the refusal list says stay pure.

## Done when

- `test_headless.py` (new) shows `tui:headless` refusing `allow = true` and `allow = "yes"`.
- `test_headless.py` shows `confirm` answering what `allow()` says, `why_no` returning `this run has nobody to ask`, and a sub-agent's refusal listed with its label.
- `test_headless.py` shows the refusal list written once after an answer, after a model failure and on cancellation, and no list when nothing was refused.
- `test_headless.py` shows only the answering step's text on standard output, with a sub-agent's note shown in the middle of it, and nothing on standard output for a run with no answer.
- `test_headless.py` shows `read()` not returning while the roster says 1 is running, returning `None` after `answered` and raising for any other end, and the task given only once.
- `test_headless.py` shows the history file holding the task, the events and the reply's end as the app records them.
- `scripts/check` passes, and neither `runner:approval`, the runners, the models row nor `libs/` changed.
