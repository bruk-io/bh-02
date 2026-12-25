---
kind: task
step: 7
delivers: [R14, R15]
depends: [05-worker-on-venv, 06-say-interpreter]
size: 3
---
# Task: Keep the startup checks working on a .venv

## What to build

Step 7 of the plan (R14, R15). Read `intent/project-venv/spec.md` and step 7 of `intent/project-venv/plan.md` first. It builds on task 05 (the worker on the `.venv`) and task 06 (the line naming the interpreter).

- `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/startup_check.py`: add `--python-executable`, which `_mypied` hands to mypy.
- `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/client.py`: `_check_input` runs the program with bh-02's interpreter by its absolute path, not the worker's `sys.executable`, and passes the `.venv`'s interpreter when the worker runs on it.
- `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/python.py`: `_TOOLS` names bh-02's interpreter and `startup_check.py` by path, so the commands the model repeats work in a `.venv` that has neither ruff nor mypy. Adjust the text around it that says `python` is `sys.executable`.
- A startup file that raises on a missing import is reported as any failing one, with the interpreter named. Add nothing of bh-02's to the worker's path (spec C2).
- Extend `bh-02/plugins/python-cordis-plugin/tests/test_python_venv.py` and `bh-02/plugins/python-cordis-plugin/tests/test_python_startup_types.py`, change the exact commands asserted in `bh-02/plugins/python-cordis-plugin/tests/test_python_tool.py`, and update `bh-02/plugins/python-cordis-plugin/README.md`.

mypy may still report `import-not-found` for an editable install that uses an import hook (spec C3). That is accepted.

Pull request #51 was open when this task was cut and changes `client.py`, `python.py`, `worker.py` and `test_python_tool.py`. Start after it is merged or closed (plan, open question 3).

## Done when

- With a `.venv` that has neither ruff nor mypy and one installed package, a startup file that imports it is checked and has no `import-not-found` (R14).
- The commands the model is given run as written from an input on such a `.venv`.
- A startup file importing what the `.venv` lacks is reported with the interpreter named, and the next input runs (R15).
- Without a `.venv`, the checks behave as before.
- `scripts/check` and `scripts/linux-jail-check` pass.
