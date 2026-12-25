---
kind: task
step: 1
delivers: [R8]
size: 3
---
# Task: Make output say why a no is a no

## What to build

Step 1 of `intent/headless-mode/plan.md`; the spec's R8. A headless run (built by later tasks)
refuses calls with no person to ask, so the model must not be told "the person said no". Paths below
are under `bh-02/plugins/` unless they start at the root.

`output` and `asker` gain `why_no() -> str`: `""` means the person said no, and anything else is the
reason, in words for the model (the headless one will be `this run has nobody to ask`).

- `agent-cordis-plugin/src/agent_cordis_plugin/loop.py`: the `Confirm` protocol gains `why_no`,
  `Asked` passes it on, and `Approval` declares it. Both places that answer `DECLINED` (a step's
  call, and a call made from a python input) build the text from it. With `""` the text is
  `DECLINED` unchanged. Otherwise it is `denied: <why> and did not allow this call, so it did not
  run; do the task without it, or say what could not be done`.
- `subagents-cordis-plugin/src/subagents_cordis_plugin/child.py`: `denied(kind, why)` takes the
  reason too, with the same two forms. It must not say the person said no, or tell the model to ask
  them, when a reason is given. In `agents.py`, `Agents.agent` passes `output.why_no()`; the
  `Confirm` and `Output` protocols gain it, and `Asker` and `Labelled` pass their parent's on.
- `extensions-cordis-plugin/src/extensions_cordis_plugin/host.py`: a refused load puts the reason in
  its status in place of `the person declined to load it`. With `""` the status is unchanged.
- `tui-cordis-plugin/src/tui_cordis_plugin/ports.py`: `TuiOutput.why_no` returns `""`, so the app's
  words don't change.
- `scripts/model-friction` (root): a result that starts `denied: this run has nobody to ask` counts
  as `declined`, beside `denied: the person said no`.
- `bh-02/CONTRACTS.md` (`output`, `asker`) gets the new member.
- Every fake `output` with a `confirm` gets `why_no`: `bh-02/app/tests/conftest.py`,
  `test_python_repl.py`, `test_key_variables_app.py`, and the tests of the agent, subagents,
  extensions and memory plugins.

## Done when

- `output`, `asker` and a sub-agent's `output` have `why_no() -> str`, and `CONTRACTS.md` says what `""` and a non-empty string mean.
- `test_loop.py` checks a refused call's text with a reason, for a step's call and for a call from a python input, and unchanged (`DECLINED`) without one.
- `test_agents_wiring.py` checks the refused sub-agent start's text with a reason and, unchanged, without one, and that a sub-agent's refused call carries its parent's reason.
- `test_extensions_host.py` checks a refused load's status with a reason and, unchanged, without one.
- `TuiOutput.why_no()` returns `""`, checked in `test_ports.py`.
- `test_model_friction.py` shows a result starting `denied: this run has nobody to ask` counted as `declined`.
- `scripts/check` passes, and nothing in `libs/` changed.
