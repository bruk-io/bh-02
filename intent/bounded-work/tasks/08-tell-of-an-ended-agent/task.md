---
kind: task
step: 5
delivers: [R12, R13, R14]
depends: [05-background-time-limit, 07-asides-on-a-message]
size: 3
---
# Task: The parent is told once when a background sub-agent ends

## What to build

The second slice of step 5 of `intent/bounded-work/plan.md` (R12, R14, and R13 end to end): what the
parent is told. It needs the time limit's ending (task 05) and asides on a message (task 07).

In `bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/`:

- `agents.py`: each background run records how it ended as one of bh-02's own words (answered, step
  limit, time limit, stopped, failed), never the report or an error's text.
  `Agents.ended_aside(call)` returns a line for each ended run not yet told (the agent's name, type,
  how it ended, and that `agent_wait` returns its report) and marks it told. `agent_wait` marks what it
  returned and `agent_stop` what it stopped. A foreground run is never announced.
- `wiring.py`: `parent` injects `ASIDES` and yields `asides.add(run.ended_aside)`. The `asides` row
  depends on nothing, so nothing new reloads.
- `bh-02/CONTRACTS.md`: the `asides` row's "read by" or `add` list names `subagents:parent`
  (`bh-02/app/tests/test_contracts_keys.py` holds that column to what components declare).

Telling the parent starts no reply and no model step. A reload of the `agents` row (`/clear`,
`/model`, `/restart agents`) drops notices not yet told, which the spec accepts (C10).

## Done when

- A test shows the aside with the result of the next call of an unrelated tool, once.
- It is not given after `agent_wait` returned the report, or for an agent `agent_stop` ended.
- It is given after `/agents stop`, after a failure and after the time limit, each saying which.
- A test shows that with no call after the end, the aside is on the person's next message, and no
  model request is made before it.
- A test with a marker in a child's report and error finds no marker in the aside.
- `CONTRACTS.md` names `subagents:parent` and `test_contracts_keys.py` passes.
- `scripts/check` passes.
