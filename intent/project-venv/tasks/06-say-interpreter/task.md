---
kind: task
step: 6
delivers: [R7]
depends: [05-worker-on-venv]
size: 2
---
# Task: Say which interpreter each start uses

## What to build

Step 6 of the plan (R7). Read `intent/project-venv/spec.md` and step 6 of `intent/project-venv/plan.md` first. It builds on the interpreter choice made in `PythonProcess._start` by task 05.

- `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/client.py`: `_opening` adds the interpreter's path and version after every start, restarts included. The version comes from the task 03 answer, or from bh-02's `sys.version_info`. With a `.venv`, it also says that the person adds a dependency by running `uv add` outside the jail and then `/restart python`.
- `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/python.py`: `instructions_for` says who adds dependencies, that an imported module is not reloaded by an edit, and to run the project's programs as `sys.executable -m NAME` (spec C11). Change no environment variable.
- Extend `bh-02/plugins/python-cordis-plugin/tests/test_python_venv.py`, update the expected section text in `bh-02/plugins/python-cordis-plugin/tests/test_python_tool.py`, and update `bh-02/plugins/python-cordis-plugin/README.md`.

Pull request #51 was open when this task was cut and changes `client.py`, `python.py`, `worker.py` and `test_python_tool.py`. Start after it is merged or closed (plan, open question 3).

## Done when

- The first output of the first start, and of a restart, names the interpreter's path and version, with and without a `.venv`.
- With a `.venv`, that output also names `uv add` outside the jail and `/restart python`.
- The system section says who adds dependencies, that an edit does not reload an imported module, and to use `sys.executable -m NAME`.
- `scripts/check` passes.
