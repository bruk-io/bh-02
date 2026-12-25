---
kind: task
step: 5
delivers: [R12, R13, R14]
size: 3
---
# Task: The loop asks asides about the person's message too

## What to build

The first of two slices of step 5 of `intent/bounded-work/plan.md`: the loop's half of telling an idle
parent (R13). Task 08 adds what it is told. This task's `delivers` is the whole step's.

- `bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/loop.py`: in `_reply`, after `_offer` and
  `_told` and just before the person's message is appended, run `asides_for` on `executor` with
  `{"name": "", "input": {}, "result": "", "touched": ()}` and put what it says on that message
  (`_asked`). Shield it as the call's asides are, so a text a function marked told is always kept.
- Also in `_reply`: when a reply is stopped with a call running, keep the asides of the nested calls
  already made on that call's entry (today the `finally` keeps only their records), so a notice one of
  them took is not lost.
- `bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/agents.py`: `Hand.aside` returns
  '' for an empty `name`, so a child's mail still arrives as it does today.
- `memory:on_touch` already says nothing with nothing touched: add the test in
  `bh-02/plugins/memory-cordis-plugin/tests/test_memory_touch.py`.
- `bh-02/CONTRACTS.md`: the `asides` shape says a call may be the person's message, and that a function
  with something to say only about a call says nothing then.

Every `asides` function now also speaks to a message, a layer's own among them (`another_aside` in
`bh-02/app/tests/conftest.py` speaks on every call). Tests that compare message text may need to say
so. They are not to be weakened.

## Done when

- A test shows what an `asides` function says about a `name` of "" on the person's message, with no
  model request made before it.
- A test shows a message with nothing to add being exactly as it is today.
- A test shows a reply stopped while the asides run still keeping the text on the message.
- A test shows a stopped call keeping the asides of the nested calls it had made.
- Tests show a child's mail and `memory:on_touch` saying nothing for a message.
- `CONTRACTS.md` describes the message call.
- `scripts/check` passes.
