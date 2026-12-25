---
kind: intent
author: Bruk Habtu
---
# Intent: Run the REPL on the project's own .venv

## Problem

This takes up DRAFT-0007 in `archive/backlog/drafts/`, which records a direction the owner agreed on 2026-10-14: the REPL's environment is a `.venv` per project. The facts below are the draft's.

Today the Python process is `worker.py` run under bh-02's own interpreter (`python -I worker.py SOCKET`), so an input imports the standard library and whatever bh-02's venv holds, never the project or its dependencies. The jail can read bh-02's venv but not write it, and jailed code cannot reach the network, so nothing an input does can install a package.

The draft weighed three options: bh-02's interpreter (today); the project's own `.venv` (chosen); and an environment bh-02 builds from declared dependencies (later, only if a helper needs something the project lacks).

## Proposed outcome

The first line is from the draft. The next three are the recommendation the owner answered "yes" to.

- In a project with a `.venv`, an input can import the code being edited and its dependencies. Those dependencies come from the project's own `uv add`, run by the person outside the jail.
- In a project with no `.venv`, the REPL runs on bh-02's interpreter and a note says so. bh-02 does not create a `.venv`.
- The worker runs on Python 3.12 or newer, and a test shows it.
- A jailed input can read the project's `.venv` and its interpreter, and can write neither.

## Affected users and systems

- The person using bh-02 in a project.
- The model, whose inputs run in the REPL.
- The python plugin's Python process (`worker.py`) and the runner's jail.

## Constraints

- bh-02 never creates a `.venv`.
- A project with no `.venv` still gets a working REPL, on bh-02's interpreter.
- A jailed input cannot write the project's `.venv` or its interpreter.

## Open questions

### Q1: What are the model and the person told about the interpreter?

The draft asks which interpreter the REPL runs on and what to do to add a dependency. The owner's answer covers only a note when there is no `.venv`. Recommendation: tell both, at each start of the Python process, the interpreter's path and version, and that a dependency is added by the person running `uv add` outside the jail, then `/restart python`.

### Q2: What happens when the startup file imports something the project's `.venv` lacks?

Carried from the draft. Recommendation: report the import error as any failing startup file is reported, naming the interpreter, and keep the REPL running. Do not add bh-02's packages to the project's path.

### Q3: What runs the startup files' docstring and type checks?

Not raised by the draft or the owner. The checks run `ruff` and `mypy` as `sys.executable -m ...` from inside an input, and a project's `.venv` may hold neither. Recommendation: keep running these checks under bh-02's interpreter, and have the spec say how they see the project's imports.

### Q4: What happens when the project has a `.venv` the worker cannot run on?

Examples are a Python older than 3.12 or an interpreter link that leads nowhere. Recommendation: fall back to bh-02's interpreter with a note that says why, as for a missing `.venv`, and do not change the `.venv`.

### Q5: Which `.venv` is the project's?

Recommendation: only `.venv` at the root of the directory bh-02 was started in. An activated environment (`VIRTUAL_ENV`) and a `.venv` in a parent directory are not used.

### Q6: Does "read-only" hold where there is no jail?

With `runner:unconfined` (`--no-jail`, which a Mac requires until Seatbelt lands) an input has the person's permissions, so nothing stops it writing the `.venv`. Recommendation: use the project's `.venv` there too, and state read-only as a promise of the confined runner only.

### Q7: What may an input read when the interpreter lives outside the project?

A venv's `python` may link outside the project, for example to uv's managed Pythons. Recommendation: the spec names the smallest set of paths that lets that interpreter start, read-only, and keeps every existing denial (credentials among them) even if a `.venv` links into one.
