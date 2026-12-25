---
kind: task
step: 5
delivers: [R1, R2, R3, R4, R5, R13]
depends: [02-worker-python-floor, 03-venv-decision, 04-jail-venv-read-only]
size: 5
---
# Task: Start the worker on the .venv, or fall back and say why

## What to build

Step 5 of the plan (R1 to R5 and R13). Read `intent/project-venv/spec.md` and step 5 of `intent/project-venv/plan.md` first. It uses the function from task 03, the jail from task 04 and the 3.12 worker from task 02.

- `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/client.py`: `worker_argv` takes the interpreter as a keyword, with bh-02's (`sys.executable`) as the default, and still passes `-I`.
- `PythonProcess._start` asks the task 03 function at each start, passing the home directory, `CREDENTIALS` and bh-02's state directories (`state_home(...)/bh-02` and the default one), then binds the answer with `functools.partial`. Add no new row dependency: injecting `output` would make a ui swap restart the REPL.
- If a start on the `.venv` raises, stop it, start once on bh-02's interpreter, and keep the error as the reason.
- The `hello` message carries the project root only when the worker runs on a `.venv`. `worker.main` in `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/worker.py` appends it to `sys.path`, after the standard library and installed packages.
- `_opening` tells the first input that there is no `.venv`, or why the one there is unusable.
- bh-02 never creates a `.venv`, and never changes an unusable one.

Add `bh-02/plugins/python-cordis-plugin/tests/test_python_venv.py`, running real workers, unjailed and confined; the confined ones run with `scripts/linux-jail-check`. Update `bh-02/plugins/python-cordis-plugin/README.md`.

Pull request #51 was open when this task was cut and changes `client.py`, `python.py`, `worker.py` and `test_python_tool.py`. Start after it is merged or closed (plan, open question 3).

This is a 5 because the start, the fallback and the path change meet in the code every REPL start goes through, on both runners. It is not split: starting on the `.venv` without the fallback would leave a project with a broken `.venv` with no REPL.

## Done when

- An input on a project with a usable `.venv` reports `sys.prefix` as that `.venv` and imports a module written into its `site-packages`, unjailed and in a real jail (R1).
- A module and a package at the project root import, and so does a `src/` package installed editable by a `.pth` file (R2).
- With no `.venv`, the first input runs on bh-02's interpreter and its output says there is none (R3).
- After start, `/release` and stop, unjailed and in a real jail, a project that had no `.venv` has no path of any kind there (R4).
- An old version, a dangling interpreter, a linked `.venv` and a `.venv` whose start fails each fall back with the reason in the first output, and the `.venv`'s files are unchanged (R5).
- A `.venv` whose interpreter is a script that writes a marker file leaves no marker after the task 03 function and the jail's `planned` have run (R13).
- `scripts/check` and `scripts/linux-jail-check` pass.
