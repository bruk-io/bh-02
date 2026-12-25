---
kind: plan
---
# Plan: Run a task with nobody at the keyboard, with an explicit approval policy

## Files that change

- bh-02/CONTRACTS.md
- bh-02/GLOSSARY.md
- bh-02/app/README.md
- bh-02/app/src/bh_02/cli.py
- bh-02/app/src/bh_02/sessions.py
- bh-02/app/tests/conftest.py
- bh-02/app/tests/test_command_line.py
- bh-02/app/tests/test_headless_wiring.py (new)
- bh-02/app/tests/test_key_variables_app.py
- bh-02/app/tests/test_model_friction.py
- bh-02/app/tests/test_python_repl.py
- bh-02/app/tests/test_real_launch.py
- bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/loop.py
- bh-02/plugins/agent-cordis-plugin/tests/test_agent_tools.py
- bh-02/plugins/agent-cordis-plugin/tests/test_agent_wiring.py
- bh-02/plugins/agent-cordis-plugin/tests/test_loop.py
- bh-02/plugins/chat-cordis-plugin/src/chat_cordis_plugin/chat.py
- bh-02/plugins/chat-cordis-plugin/src/chat_cordis_plugin/wiring.py
- bh-02/plugins/chat-cordis-plugin/tests/test_chat.py
- bh-02/plugins/chat-cordis-plugin/tests/test_chat_wiring.py
- bh-02/plugins/extensions-cordis-plugin/src/extensions_cordis_plugin/host.py
- bh-02/plugins/extensions-cordis-plugin/tests/test_extensions_host.py
- bh-02/plugins/memory-cordis-plugin/tests/test_memory_tool_composition.py
- bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/agents.py
- bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/child.py
- bh-02/plugins/subagents-cordis-plugin/tests/test_agents_child.py
- bh-02/plugins/subagents-cordis-plugin/tests/test_agents_stopping.py
- bh-02/plugins/subagents-cordis-plugin/tests/test_agents_wiring.py
- bh-02/plugins/tui-cordis-plugin/README.md
- bh-02/plugins/tui-cordis-plugin/src/tui_cordis_plugin/__init__.py
- bh-02/plugins/tui-cordis-plugin/src/tui_cordis_plugin/headless.py (new)
- bh-02/plugins/tui-cordis-plugin/src/tui_cordis_plugin/ports.py
- bh-02/plugins/tui-cordis-plugin/src/tui_cordis_plugin/wiring.py
- bh-02/plugins/tui-cordis-plugin/tests/test_headless.py (new)
- bh-02/plugins/tui-cordis-plugin/tests/test_ports.py
- docs/bh-02/how-it-works/jail-and-approval.md
- docs/bh-02/reference/command-line.md
- pyproject.toml
- scripts/model-friction

## Order of work

Every step leaves `scripts/check` green and is built in this order: step 3 needs 1, step 4 needs 2
and 3, step 5 needs 4. Steps 1 and 2 don't depend on each other. Nothing in `libs/` changes.

### Step 1: `output` says why a no is a no
- delivers: R8

`output` and `asker` gain `why_no() -> str`: `""` means the person said no, and anything else is
the reason, in words for the model (`this run has nobody to ask`).

- `agent:loop` (`loop.py`): `Confirm` gains `why_no`, `Asked` passes it on, `Approval` declares it,
  and both places that answer `DECLINED` (a step's call, and a call made from a python input) build
  the text from it. With `""` the text is `DECLINED` unchanged. Otherwise it is
  `denied: <why> and did not allow this call, so it did not run; do the task without it, or say
  what could not be done`.
- Sub-agents: `child.denied` takes the reason, with the same two forms. `Agents.agent` passes
  `output.why_no()`. `Asker` and `Labelled` pass their parent's on.
- Extensions (`host.py`): a load that is refused puts the reason in its status in place of
  `the person declined to load it`.
- `TuiOutput.why_no` returns `""`, so the app's words don't change.
- `scripts/model-friction` counts a result that starts `denied: this run has nobody to ask` as
  `declined`, beside the person's.
- `CONTRACTS.md` (`output`, `asker`) gets the new member. Every fake `output` in the test files
  above gets it.

### Step 2: the chat can send every line to the model
- delivers: R3

`chat:converse` gets a config, `verbatim: bool = False`. When it is true, `chat.converse` never
asks `commands.claims`, so a line starting `/` or `!` goes to the loop as written. The app's
composition leaves it false.

### Step 3: the headless rows
- delivers: R4, R5, R7, R9, R10, R13

`tui_cordis_plugin/headless.py` holds the values, and `wiring.py` two components, re-exported by
`__init__.py` (the existing `tui` entry point finds them).

`tui:headless` (`inject=(LIFECYCLE, LOADER)`, `provide=(INPUT, OUTPUT, FRAME)`) takes the config
`task: str`, `allow: Callable[[], bool]`, `history: str | None`. It refuses an `allow` that is not
callable: no TOML value is, so no layer or `--patch` file can turn the allowance on, even one that
names this component in a row of its own.

- `input.read()`, first call: await `loader.settle()`, then return the task. Without the wait,
  an extension's tools are missing from the whole run (see C7 under Risks).
- `input.read()`, second call: wait until the roster's `running()` is 0, write the refusal list,
  then return `None` if the last stop was `answered`, else raise a failure with `kind` and
  `message`, which reaches the command line through the chat row's `done`.
  `interrupted()` and `closed()` never return by themselves.
- `output.show()`: each call keeps its own text buffer, because a sub-agent's note and usage are
  shown while the reply streams. The buffer starts again at a `tool_call`, goes to standard output
  at a `stop` with reason `answered`, and is dropped at any other stop. Notes, other stop reasons
  and one line for each tool call go to standard error. It records to `History` what the app
  records (`user`, the events with runs merged by `history.merged`, `reply_end`, `noted`).
- `output.confirm()` returns `allow()`. When that is false it keeps the question's title and, for a
  sub-agent's, its `agent` label. `why_no()` returns `this run has nobody to ask`.
- The refusal list is written once: by `read()`, or by the row's inverse when the run ends any
  other way. No refusal, no list.
- `output.notice()` and a `failed` lifecycle event go to standard error. `frame.status` and
  `frame.commands` return removers and show nothing.

`tui:headless_agents` (`inject=(ROSTER, FRAME)`) hands the roster to the headless frame, which
`read()` waits on through `roster.watch`. It is apart because the agents row depends on `output`.

The streams are passed to the values, so the unit tests use their own. `TuiConfig.headless` (the
app with no terminal, for tests) is another thing and stays as it is.

`pyproject.toml`: add the two components to `over-exposed-module-symbol`'s `allow`, and only the
functions that write a stream to `no-impure-functions`' `exclude`, each with its reason. What is
final text and what the refusal list says stay pure.

### Step 4: `bh-02 run [TASK]`
- delivers: R1, R2, R6, R11, R12, R14

- `cli.py`: the `run` subcommand, with `--allow-all`. It takes the group's options from the parent
  context. The session, resume and farewell steps that `main` does now move into a function both
  call. The task is the argument or all of standard input, read before a session is made. No
  argument with a terminal on standard input, an empty task, or one that is not UTF-8 is a
  `click.UsageError`.
- It passes these overrides to `run()`: `ui` (`use = "tui:headless"`, `disabled = False`, with the
  task, an `allow` function of the command's own and the history path), a `headless-agents` row,
  and `chat` with `verbatim`. Overrides are held in memory and come after every layer, so nothing
  is written to `session.toml` and a `--patch` file can't replace them.
- `sessions.py`: a public function for a session's history path, which `session_layer` uses too.
- `_launch`: takes the overrides. For a headless run, Ctrl-C exits 130 and not 0, and SIGTERM
  cancels the run's task (`loop.add_signal_handler`), so the rows unwind, and exits 143.
- `test_there_is_no_one_shot_command` in `test_command_line.py` pins that there is no one-shot
  command. The spec reverses that, so the test is rewritten to pin `run`'s usage errors, and keeps
  its check that an unknown subcommand exits 2.

### Step 5: a real launch and the docs
- delivers: R15

`test_real_launch.py` runs the installed script with pipes on all three streams and a fake model.
The app README, `jail-and-approval.md`, `command-line.md` (the new `--help` block),
`CONTRACTS.md`, the glossary and the tui plugin's README say what R15 asks, including that
`--no-jail --allow-all` runs the model's code with the person's permissions and nothing asked.

## Risks

- **Step 3 is the riskiest.** The chat row reads again after anything that restarts it. A row
  reload in the middle of a run makes the headless `read()` see a second call with no answer, so
  the run fails with exit 1. That is the safe direction, and `test_headless_wiring.py` should
  check that the task is not sent twice.
- **C7, checked for this plan.** A throwaway composition booted the shipped layers unjailed with a
  fake model, one project extension that registers a tool, and every question answered yes. Sending
  the task at once, the extension's tool was not in the first request in 10 of 10 runs, nor in a
  second message 3 seconds later, though `status.json` said the extension was active. Awaiting
  `loader.settle()` before the task, it was there in 10 of 10. So step 3 waits. A row whose setup
  never finishes then holds the run before the model is asked, which `timeout` ends (C5).
- **R14 rests on code that exists.** On darwin with the confined runner the `python` row fails, and
  `run()` raises `NotStarted` with the runner's reason once the composition settles (seen in the
  same probe). The headless command must keep that path: exit 1, and a new session discarded.
- **Any failed or waiting row makes the status non-zero**, even after an answer, because `run()`
  checks for stalled rows at the end. R11 allows that. A `--patch` that disables `agents` leaves
  `headless-agents` waiting, as it already leaves `agents-status`.
- C1: `--allow-all` covers everything, unjailed code on a Mac included. C3: exit 0 can follow a run
  whose every call was refused. C4: headless sessions join the session list. C5: nothing bounds
  the run. C6: the prompt still says a person sees each input. This plan adds nothing for them
  beyond R15's words.
- The models row is not touched, so the credential takes the same path. The new code prints no
  config and no environment.

## Proof

`test_headless.py` is in the tui plugin, `test_headless_wiring.py` in the app. Both new.

- R1: `test_real_launch.py`: `bh-02 --no-jail run "hi"` with pipes prints the fake reply and exits
  0, with no terminal.
- R2: `test_command_line.py`: the task from the argument and from standard input. A terminal on
  standard input, an empty task and bytes that are not UTF-8 each exit 2, and no session is made.
- R3: `test_chat.py`: with `verbatim`, `!touch x` and `/clear` reach the loop as written and
  `commands.run` is not called. `test_headless_wiring.py` checks the same through the command.
- R4: `test_headless_wiring.py`: with no flag an input, an extension load, a sub-agent's call and a
  start past `session_agents` are each refused, and the run still answers.
- R5: the same cases with `--allow-all` all run.
- R6: `test_headless.py`: `allow = true` or a string is refused. `test_headless_wiring.py`: a
  `--patch` setting `ui`'s config leaves the run refusing, and after an `--allow-all` run the
  session's files hold no allowance and `--resume` without the flag refuses.
- R7: `test_headless_wiring.py`: with a confined fake runner an input runs unasked and nothing is
  listed. Unconfined, it is refused.
- R8: `test_loop.py`, `test_agents_wiring.py` and `test_extensions_host.py`: each asker's text
  with a reason and, unchanged, without one.
- R9: `test_headless.py`: the list after an answer, after a model failure and on cancellation,
  printed once, and none when nothing was refused.
- R10: `test_headless.py`: only the answering step's text reaches standard output, with a
  sub-agent's note shown in the middle. `test_real_launch.py`: standard output equals the reply,
  and is empty for a run with no usable model.
- R11: `test_headless_wiring.py`: 0 for `answered`, and non-zero for a model failure, a truncated
  reply and no usable model. `test_real_launch.py`: SIGTERM and SIGINT exit non-zero.
- R12: `test_headless_wiring.py`: after a run the session is listed, its `events.jsonl` replays the
  task and the answer, and `trajectory` reads it. `test_model_friction.py`: the headless refusal
  counts as `declined`.
- R13: `test_headless.py`: `read()` does not return while the roster says 1.
  `test_headless_wiring.py`: a background sub-agent's effect is there when the command returns.
- R14: `test_headless_wiring.py` for `--model`, `--patch`, `--trace`, `--no-jail` and `--resume`.
  On darwin, `bh-02 run x` without `--no-jail` exits 1 and names `--no-jail`.
- R15: a person reads the pages the step lists. `scripts/check` passes the docs step.

## Open questions

The spec's merge accepted its recommendations. These came up in planning and nobody has answered
them. Each takes the recommendation unless the plan is changed before it merges.

- **Which non-zero status for an interrupted run?** The spec says only non-zero. Recommendation:
  130 for Ctrl-C and 143 for SIGTERM, as a shell reports them.
- **Wait for the whole composition, or only for extensions?** The spec's C7 names the extensions'
  first load. Recommendation: `loader.settle()`, which covers it through a public call and adds no
  seam to the extensions row.
