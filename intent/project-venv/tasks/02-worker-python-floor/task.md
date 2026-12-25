---
kind: task
step: 2
delivers: [R8]
size: 3
---
# Task: Hold the worker to Python 3.12

## What to build

Step 2 of the plan (R8). Read `intent/project-venv/spec.md` and step 2 of `intent/project-venv/plan.md` first.

- In the root `pyproject.toml`, add `[tool.ruff.per-file-target-version]` giving `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/worker.py` `py312`, and change in `worker.py` whatever 3.12 then rejects. Only `worker.py` is held to 3.12; the rest of bh-02 stays on 3.15.
- Add `bh-02/plugins/python-cordis-plugin/tests/test_python_worker_floor.py`. Find an interpreter with `uv python find --no-project 3.12` and fail, never skip, when there is none. Start `worker.py` under it behind `Unjailed`, and over the socket run: an input; an input that calls a `tools` function and is answered; an input that is interrupted; then one more input.
- In `scripts/linux-jail-check`, add `uv python install 3.12` to both `UV_STEP` and `UV_STEP_BEHIND_PROXY`.
- Add `uv python install 3.12` to the set-up lines in `README.md` and `CLAUDE.md`.
- Update `bh-02/plugins/python-cordis-plugin/README.md` to say which Python the worker needs.

Pull request #51 was open when this task was cut and changes `client.py`, `python.py`, `worker.py` and `test_python_tool.py`. Start after it is merged or closed (plan, open question 3).

## Done when

- `uv run pytest bh-02/plugins/python-cordis-plugin/tests/test_python_worker_floor.py -q` passes with a real 3.12, covering a plain input, a tool call, an interrupt and the input after it.
- With no 3.12 to be found, that test fails and does not skip.
- The root `pyproject.toml` holds `worker.py` to `py312` in ruff.
- Both `UV_STEP` and `UV_STEP_BEHIND_PROXY` install 3.12, and `README.md` and `CLAUDE.md` name the command in their set-up lines.
- `scripts/check` passes.
