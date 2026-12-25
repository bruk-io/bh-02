---
kind: task
step: 4
delivers: [R1, R3, R7, R8, R9, R10]
depends: [01-allowance, 02-reply-step-limit, 04-input-time-limit]
size: 5
---
# Task: A background sub-agent asks at 1800 seconds

## What to build

The first slice of step 4 of `intent/bounded-work/plan.md` (R7, R8, R9, R10, and R1 and R3 for the
third limit): the sub-agents' half. Task 06 is the other slice, the proof through the composed app.

It is a 5 because a timer, a hold and a question join the run that already juggles the child's reply,
its mail, its retirement, `/agents stop` and the slots. It is not split further: the timer without the
hold or the framed report does not meet R7 or R8.

In `bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/` and the loop:

- `AgentsConfig.background_seconds: float = 1800` (`agents.py`), 0 for none, validated as the other
  numbers are.
- `agents.py`: a background run's task is created with `without_allowances()`, so it pauses nothing of
  the parent call's and nothing of that call pauses it. Once it has its slot, `_driven` makes the
  run's work task under its `Allowance` and waits on the work, the child being gone, and the allowance
  being spent. When spent it holds the allowance and puts the limit question (`name` `limit`, no
  `runs`, `agent` from `label(name, kind)`) to the parent's `output`, inside `paused()`. Yes renews
  and releases. No cancels the work and returns the report framed as ended by its time limit, holding
  what the child had (`child.framed` gains that reason), so `agent_wait` returns it and
  `child.retire()` ends the python process. An end of the run or `/agents stop` while the question is
  open cancels the question task.
- Holding: the run does not pull the next event while held, and `agent_cordis_plugin/loop.py` awaits
  `clear()` before each model step and before each call, nested ones too. Both are needed: one pull of
  the child's stream can go from the model's last chunk into the first call with no event between.
- `Asker.confirm` and the question `Agents.agent` puts before a start are put inside `paused()`.
- A foreground run gets no allowance of its own. It runs in the parent call's context, so its
  questions pause the parent's input. A sub-agent keeps its type's `steps`, and its python inputs ask
  as task 04 does, labelled with the agent.

Change the rows of `bh-02/CONTRACTS.md` this touches. Tests go in `tests/test_agents_wiring.py` and
`tests/test_agents_child.py`.

Open questions (the plan's, its author's, not the owner's):

- P2: the spec's design says only that the run holds the child's events. Recommendation: also add the
  `clear()` wait in `loop.py`, as above, since without it a call can start after the question opened.
- P1: the spec's design also has the extensions host pause allowances. Its one question is asked from
  its own watch task, under no allowance. Recommendation: leave `extensions-cordis-plugin` unchanged.

## Done when

- A test shows the question, labelled with the agent, once the background seconds are spent.
- While it is open the child starts no model step and no call, including when it opens while the model
  is streaming.
- After a yes the child goes on and is asked again exactly one allowance later.
- On a no, or with nobody to answer, `agent_wait` returns a report saying the time limit and holding
  what the child had said, and the child's python process has ended.
- Time waiting for a slot is not counted, and 0 never asks.
- A type with more than 50 `steps` is never asked a step question, and its own steps still end it with
  no question.
- A test shows a child's python input asking with the agent's label.
- A foreground sub-agent has no timer of its own.
- `/agents stop` with the question open withdraws it.
- `scripts/check` passes.
