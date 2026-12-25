---
kind: plan
---
# Plan: Bound long-running work

## Files that change

- libs/cordis-helpers/src/cordis_helpers/allowance.py (new)
- libs/cordis-helpers/src/cordis_helpers/__init__.py
- libs/cordis-helpers/tests/test_helpers_allowance.py (new)
- libs/cordis-helpers/pyproject.toml
- libs/cordis-helpers/README.md
- libs/cordis-helpers/CLAUDE.md
- pyproject.toml
- bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/loop.py
- bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/wiring.py
- bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/tools.py
- bh-02/plugins/agent-cordis-plugin/tests/test_loop.py
- bh-02/plugins/agent-cordis-plugin/tests/test_agent_wiring.py
- bh-02/plugins/agent-cordis-plugin/tests/test_agent_tools.py
- bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/client.py
- bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/wiring.py
- bh-02/plugins/python-cordis-plugin/tests/test_python_tool.py
- bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/agents.py
- bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/child.py
- bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/wiring.py
- bh-02/plugins/subagents-cordis-plugin/tests/test_agents_child.py
- bh-02/plugins/subagents-cordis-plugin/tests/test_agents_wiring.py
- bh-02/plugins/memory-cordis-plugin/tests/test_memory_touch.py
- bh-02/app/src/bh_02/testing.py
- bh-02/app/tests/conftest.py
- bh-02/app/tests/test_limits.py (new)
- bh-02/CONTRACTS.md
- bh-02/GLOSSARY.md
- bh-02/app/README.md
- bh-02/plugins/agent-cordis-plugin/README.md
- bh-02/plugins/python-cordis-plugin/README.md
- bh-02/plugins/subagents-cordis-plugin/README.md
- docs/bh-02/how-it-works/loop.md
- docs/bh-02/how-it-works/python-tool.md
- docs/bh-02/how-it-works/prompt-and-asides.md

## Order of work

Each step leaves `scripts/check` green. A step that changes a shape or a key's consumers changes its
row of `bh-02/CONTRACTS.md` in the same pull request (`bh-02/app/tests/test_contracts_keys.py` holds
the "read by" column to what components declare); step 7 is the prose. Nothing in `libs/cordis`
changes.

### Step 1: The allowance, a count of seconds that can be paused and held

Groundwork for steps 2 to 4.

Add `libs/cordis-helpers/src/cordis_helpers/allowance.py`, standard library only, and re-export it
from `__init__.py`:

- `Allowance(seconds, clock, sleep)`: `await spent()` returns once that many unpaused seconds have
  passed, never for 0; `renew()` gives one more of the same size. Pauses are counted, so two open
  questions need two answers.
- A context variable holds the allowances the running work is under. `under(allowance)` adds one for
  a block; `paused()` pauses every one of them for a block; `without_allowances()` gives a copy of
  the context with none, for a task that must not inherit them.
- `held` on an allowance (`hold()`, `release()`) and `await clear()`, which returns once none of the
  context's allowances is held. Pausing stops the count; holding stops new work (step 4).

Tests with a fake clock and sleep: paused time is not counted, pauses nest, 0 never ends, a renewed
allowance ends again, a task made with `without_allowances()` pauses nothing of its maker's. Put the
mutating names in `libs/cordis-helpers/pyproject.toml`'s purity budget, each with why, and describe
the module in that library's `README.md` and `CLAUDE.md` layout.

### Step 2: A reply asks before its 51st model step
- delivers: R2, R4, R11

In `agent_cordis_plugin/loop.py` and `wiring.py`:

- `LoopConfig.max_steps: int = 50`, 0 for none; a negative number or a non-integer raises a
  `ValueError` that says what to write. `LoopModel` takes `max_steps`, and `wiring.loop` passes it.
- `LoopModel` takes the `Confirm` (the `output` it already requires) besides `approval`, and counts
  model steps in `_reply`. At the top of the `while True` loop, when the count has reached what is
  allowed, it puts `{"name": "limit", "title", "lines", "input": {"steps": n}, "language": "text"}`
  to `output.confirm` directly. A limit question has no `runs`, which every call question has. That
  one place covers both ways a reply goes on: after an `act` step's calls, and after a feedback entry.
- Yes adds `max_steps` to what is allowed. No appends an assistant entry that says the reply stopped
  at its limit of n model steps, then yields a `note` saying the same and
  `{"type": "stop", "reason": "limit"}`. A reply cancelled while the question is open appends a
  `STOPPED` assistant entry, as a stopped step does.
- `Asked.approve` and the limit question are put inside `paused()`, so no question the loop asks is
  counted.
- In `subagents_cordis_plugin/child.py`, `child_rows` sets `max_steps = 0` on the copied row whose
  `use` is `agent:loop`, so a sub-agent whose type has more than 50 steps is not asked between this
  step and step 4.
- `bh_02/testing.py` gets a fake model that asks for a call on every step until told to stop, for
  the wiring tests here and later.

The ui needs no change: it draws the question as any other, and `confirm` answers no once the app
has ended.

### Step 3: A python input asks at 600 seconds
- delivers: R5, R6

- `agent_cordis_plugin/tools.py`: `register` takes `seconds: float = 0` and
  `end: Callable[[], None] | None = None`, kept on the registration. The loop's `Tool` protocol and
  the python wiring's `_Tools.register` name them.
- `python_cordis_plugin`: `PythonProcessConfig.seconds: float = 600`, validated as in step 2;
  `wiring.tool` passes `seconds` and `started.end_input` to `tools.register`.
- `loop.py`: a call of a tool with `seconds` runs in a task made under an `Allowance`. When it is
  spent, the loop puts the limit question in a second task, beside the running call. If the call ends
  first, the question task is cancelled (the ui takes the question down) and the call answers as
  usual. Yes renews. No calls `tool.end()`, awaits the call, and adds to its result that it reached
  its time limit, was not allowed to go on, and that the work should be split, not run again as it
  was. A stop of the reply cancels both tasks and awaits them, so the existing interrupt path runs
  before the calls are answered.
- `client.py`: `PythonProcess.end_input()` asks the running call to end without cancelling it.
  `_exchange` waits on the input or that request. On the request it cancels a `tools.NAME(...)` call
  in flight (run as a task of its own for this, so a foreground sub-agent inside the input ends with
  it), sends the interrupt, and reads on until `done`, so what was printed is kept. After `grace`
  without one it stops the process and the result says the variables are gone. A request that
  arrives while a startup file runs also keeps the input after it from running.

Tests: `test_loop.py` with a fake tool and a fake clock (asked, yes, no, nobody to answer, ended
before the answer, stopped while asked, a question the call puts not counted);
`test_python_tool.py` interrupts a real input at a small limit, reads the namespace afterwards, and
covers an input that swallows `KeyboardInterrupt` past `grace` and one inside a `tools` call.

### Step 4: A background sub-agent asks at 1800 seconds
- delivers: R1, R3, R7, R8, R9, R10

- `AgentsConfig.background_seconds: float = 1800`, validated as the others.
- `agents.py`: a background run's task is created with `without_allowances()`, so it pauses nothing
  of the parent call's and is paused by nothing of it. Once it has its slot, `_driven` makes the
  run's work task under its `Allowance` and waits on the work, the child being gone, and the
  allowance being spent. When spent it holds the allowance and puts the limit question, labelled
  with `label(name, kind)`, to the parent's `output`, inside `paused()`. Yes renews and releases. No
  cancels the work and returns the report framed as ended by its time limit (`framed` gains that
  reason), so `agent_wait` returns it and `child.retire()` ends the python process. An end of the
  run or `/agents stop` while the question is open cancels the question task.
- Holding: the run does not pull the next event while held, and `loop.py` awaits `clear()` before
  each model step and before each call, the nested ones too. The second is needed because one pull
  of the child's stream can go from the model's last chunk into the first call with no event between.
- `Asker.confirm` and the `agent` start question are put inside `paused()`.
- A foreground run gets no allowance of its own. It runs in the parent call's context, so its
  questions pause the parent's input.

Tests in `test_agents_wiring.py` and `test_agents_child.py`: yes, no and nobody to answer; no new
step or call while asked, including a question that opens while the model streams; time waiting for
a slot not counted; a type with `steps` over 50 is never asked a step question; a child's input asks
with the agent's label. `bh-02/app/tests/test_limits.py` runs the composed app with each of the
three limits set small by a `--patch`, answered yes, answered no and after the app has ended, and
with 0.

### Step 5: The parent is told once when a background sub-agent ends
- delivers: R12, R13, R14

- `agents.py`: each background run records how it ended as one of bh-02's own words (answered, step
  limit, time limit, stopped, failed), never the report or an error's text. `Agents.ended_aside(call)`
  returns the line for each ended, untold run (name, type, how, and that `agent_wait` returns its
  report) and marks it told. `agent_wait` marks what it returned and `agent_stop` what it stopped.
- `wiring.parent` injects `ASIDES` and yields `asides.add(run.ended_aside)`. The `asides` row depends
  on nothing, so nothing new reloads.
- `loop.py`: after `_offer` and `_told`, and just before the person's message is appended, run
  `asides_for` on `executor` with `{"name": "", "input": {}, "result": "", "touched": ()}` and put
  what it says on that message, shielded as the call's asides are, so a text marked told is always
  kept. When a reply is stopped with a call running, keep the asides of the nested calls already made
  on that call's entry, so a notice taken by one is not lost.
- `Hand.aside` (`agents.py`) returns '' for an empty `name`, so a child's mail still arrives as it
  does today. `memory:on_touch` already says nothing with nothing touched; add the test.
- `CONTRACTS.md`: the `asides` shape says a call may be the person's message, and its "read by" or
  `add` list names `subagents:parent`.

### Step 6: `agent_wait` describes what is still running
- delivers: R15

`_Live` keeps its step count (moved from `_driven`'s local), when it got its slot and its last tool,
besides `doing`. `child.waited` words them for each running name, with the type's step limit. Unit
tests of the wording in `test_agents_child.py`, one wiring test in `test_agents_wiring.py`.

### Step 7: The docs say what the limits are
- delivers: R16

`CONTRACTS.md` (the `tools`, `loop`, `output`, `question` and `asides` shapes), `GLOSSARY.md` (limit,
limit question, allowance), the three plugins' READMEs, `bh-02/app/README.md`, and
`docs/bh-02/how-it-works/` (`loop.md`, `python-tool.md`, `prompt-and-asides.md`). Each says the
three defaults, the row and config name of each (`loop` `max_steps`, `python` `seconds`, `agents`
`background_seconds`), 0 for none, and that a `--patch` override replaces a row's whole config, so a
`loop` override keeps `requires`.

## Risks

- **Step 3 is the riskiest.** The call moves into a task of its own, with a question beside it, and
  a new way to end an input joins the Ctrl-C one. A mistake leaves a call unanswered in the
  transcript, an input running after its reply ended, or a question left on the screen.
- Output is sent by the python process only with `done`, so an input stopped after `grace` loses
  what it had printed (C3 covers asking while it runs, not this).
- A reply ended at its limit leaves an assistant entry the provider did not produce after tool
  results. The claude-code provider rebuilds its session from the messages when they differ; step
  2's tests should check the next request, as the stopped-reply tests do.
- The aside on a person's message reaches every `asides` function, a layer's own among them
  (`another_aside` in `bh-02/app/tests/conftest.py` speaks on every call), so tests that compare
  message text may need to say so. They are not to be weakened.
- C1: the headless-mode spec is merged now, and its `output.confirm` returns the allow flag. Whichever
  is built second must answer a limit question (`name` `limit`, no `runs`) no, whatever `--allow-all`
  says, and test it.
- C3: an input or a call under way runs on while its question waits, and a held background agent
  keeps one of the `max_running` slots.
- C10: `/model`, `/clear` and `/restart agents` drop notices not yet told.

## Proof

- R1: `test_limits.py` boots the shipped layer and checks that each row's config reads 50, 600 and
  1800 when unset, that a `--patch` changes each, and that 0 never asks.
- R2: `test_loop.py`: 50 steps of the looping model, one question before the 51st request, none when
  the 50th step answers, and fed-back steps counted.
- R3: `test_loop.py` and `test_agents_wiring.py`: after a yes the next question comes exactly one
  allowance later, for steps, input seconds and background seconds.
- R4: `test_loop.py`: on no, the transcript's last entry says the limit and its size, the events are
  a note and `stop` `limit`, and the next message is answered.
- R5: `test_loop.py`: the call is still running when the question arrives, and a call that ends first
  withdraws it.
- R6: `test_python_tool.py`: the real interrupted input's printed output and variables survive, the
  result says why, and the past-`grace` case says the variables are gone.
- R7: `test_agents_wiring.py`: the labelled question, no model request or call after it until the
  answer, and slot waiting not counted.
- R8: `test_agents_wiring.py`: on no, `agent_wait` returns a report saying the time limit with what
  the child had said, and its python process has ended.
- R9: `test_helpers_allowance.py` for pausing and nesting; `test_limits.py` leaves an approval, a
  `tools` call's question and a foreground child's question open past a small limit and sees no limit
  question.
- R10: `test_agents_child.py` (`max_steps` 0 on the child's loop row) and `test_agents_wiring.py`
  (type steps end it unasked; its input asks, labelled; a foreground child has no timer).
- R11: `test_limits.py`: with `--no-jail` and with an `approval` row that lets everything run, the
  limit question still reaches `output.confirm`; with the app ended the answer is no.
- R12: `test_agents_wiring.py`: the aside is on the next call of an unrelated tool, once; not after
  `agent_wait` returned the report or `agent_stop`; present after `/agents stop` and after a failure.
- R13: `test_loop.py` and `test_agents_wiring.py`: with no call after the end, the aside is on the
  person's next message, and no model request is made before it.
- R14: `test_agents_wiring.py`: a child whose report and error carry a marker leaves no marker in the
  aside.
- R15: `test_agents_wiring.py`: `agent_wait` with a timeout on a blocked child gives what it is doing,
  steps of its limit, seconds and last tool.
- R16: a person reads the documents step 7 names; `scripts/check` builds the docs site strictly.

## Open questions

The owner said yes to the recommendation the intent quotes and nothing more; merging the spec
accepted C1 to C11. These came up while planning, and are the author's, not the owner's.

### P1: Should the extensions host pause allowances, as the spec's design says?

Its one question (loading an extension) is asked from its own watch task, which is under no
allowance and holds no input up, so a pause there would change nothing. Recommendation: leave
`extensions-cordis-plugin` unchanged.

### P2: May the child's loop wait on a held allowance, beyond the run not pulling?

The spec's design says the run holds the child's events at the next one. That alone can let a call
start after the question opened (step 4), against R7. Recommendation: add the wait in `loop.py`.

### P3: Should the python tool's prompt line "an input runs until it ends" change?

It is no longer quite true. The spec says nothing about a limit goes into the prompt.
Recommendation: leave it; the model is told why when an input is ended.
