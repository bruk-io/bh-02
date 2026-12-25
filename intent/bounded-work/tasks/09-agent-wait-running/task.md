---
kind: task
step: 6
delivers: [R15]
size: 2
---
# Task: agent_wait describes what is still running

## What to build

Step 6 of `intent/bounded-work/plan.md` (R15). It needs no other task.

In `bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/`:

- `agents.py`: `_Live` keeps its step count (today the local `steps` in `_driven`), when it got its
  slot and the last tool it called, besides `doing`. `Agents.agent_wait` passes these, and the type's
  step limit, for each name still running.
- `child.py`: `waited` words them for each running agent: what it is doing, steps used of its type's
  limit, seconds running and last tool. It stays a pure function.

Unit tests of the wording go in `tests/test_agents_child.py`, and one wiring test in
`tests/test_agents_wiring.py`.

## Done when

- A wiring test runs `agent_wait` with a timeout on a blocked child and reads what it is doing, its
  steps of its limit, its seconds and its last tool.
- A child still waiting for a slot is described as waiting, with no seconds counted.
- A finished agent's report is framed as it is today.
- `scripts/check` passes.
