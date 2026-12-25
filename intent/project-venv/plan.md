---
kind: plan
---
# Plan: Run the REPL on the project's own .venv

## Files that change

- libs/host-paths/src/host_paths/venv.py (new)
- libs/host-paths/src/host_paths/__init__.py
- libs/host-paths/pyproject.toml
- libs/host-paths/README.md
- libs/host-paths/CLAUDE.md
- libs/host-paths/tests/test_host_paths_venv.py (new)
- bh-02/plugins/runner-cordis-plugin/src/runner_cordis_plugin/jail.py
- bh-02/plugins/runner-cordis-plugin/src/runner_cordis_plugin/policy.py
- bh-02/plugins/runner-cordis-plugin/README.md
- bh-02/plugins/runner-cordis-plugin/tests/test_runner_venv.py (new)
- bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/client.py
- bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/python.py
- bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/worker.py
- bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/startup_check.py
- bh-02/plugins/python-cordis-plugin/README.md
- bh-02/plugins/python-cordis-plugin/tests/test_python_venv.py (new)
- bh-02/plugins/python-cordis-plugin/tests/test_python_worker_floor.py (new)
- bh-02/plugins/python-cordis-plugin/tests/test_python_startup_types.py
- bh-02/plugins/python-cordis-plugin/tests/test_python_tool.py
- bh-02/CONTRACTS.md
- bh-02/GLOSSARY.md
- docs/bh-02/how-it-works/python-tool.md
- docs/bh-02/how-it-works/jail-and-approval.md
- pyproject.toml
- scripts/linux-jail-check
- README.md
- CLAUDE.md

## Order of work

Every step keeps `scripts/check` green. The jail tests skip on a Mac, so steps 1, 4, 5 and 7 also run `scripts/linux-jail-check`. No step waits on an area of concern: merging the spec accepted the proposal of each.

### Step 1: Try a real jail on a real .venv

Groundwork for steps 4 and 5 (C13). In a `scripts/linux-jail-check --shell` line, with a throwaway script that is not committed, make a `uv venv` in a project on a uv-managed Python outside it, and start `brig.create_bwrap_jail` with a policy that reads the `.venv`, the installation and each link from `.venv/bin/python` on the way there, and denies writes to `.venv`. Try `lib64` where `uv venv` or `python -m venv` makes it, an interpreter reached through a link that is not the last step (`~/.local/bin/python3.12`), and a `write` root that is `.venv` itself. Record what brig accepted and refused in the pull request of the first task that depends on it. If brig cannot mount the interpreter, stop and take the finding back to the spec.

### Step 2: Hold the worker to Python 3.12
- delivers: R8

Add `[tool.ruff.per-file-target-version]` to the root `pyproject.toml`, giving `bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/worker.py` `py312`, and change in `worker.py` whatever 3.12 then rejects. Add `tests/test_python_worker_floor.py`: find a 3.12 with `uv python find --no-project 3.12`, fail (never skip) when there is none, start `worker.py` under it behind `Unjailed`, and over the socket run an input, an input that calls a `tools` function and is answered, and an input that is interrupted, then one more input. In `scripts/linux-jail-check`, add `uv python install 3.12` to both `UV_STEP` and `UV_STEP_BEHIND_PROXY`. Add the same command to the set-up lines in `README.md` and `CLAUDE.md`.

### Step 3: Decide which interpreter a project's .venv gives
- delivers: R6

Add `libs/host-paths/src/host_paths/venv.py`, exported from `__init__.py`. A shell function takes the project root, the home directory and the paths that are never admitted; a pure function decides over what it read. The answer is one of: no `.venv`; unusable, with the reason; or usable, with `.venv/bin/python`, the version, the installation directory and the links on the way. It reads `pyvenv.cfg` with `read_beneath` (no link followed, size capped), follows `bin/python` by reading links only, and runs nothing. Unusable: `.venv` is a link; the version is below 3.12 or unreadable; the interpreter leads nowhere; the installation has no standard library of that version under `lib`, is the home directory or a parent of it, is at or under a path never admitted, or is or holds the project root (open question 1). Only `root/.venv` is looked at: nothing reads `VIRTUAL_ENV` or a parent directory.

Move `CREDENTIALS` from `runner_cordis_plugin/policy.py` into this module, export it, and import it back in `policy.py` (open question 2). Add the reading function to `[tool.pypeeker.no-impure-functions].exclude` in `libs/host-paths/pyproject.toml`, and update the library's `README.md` and `CLAUDE.md`. `tests/test_host_paths_venv.py` covers each answer, `pyvenv.cfg` as uv and as `venv` write it, and `VIRTUAL_ENV` and a parent's `.venv` changing nothing.

### Step 4: Let the jail read the .venv and never write it
- delivers: R9, R10, R11, R12

In `jail.planned`, ask the step 3 function about `cwd/.venv`, passing the home directory, `CREDENTIALS` under it and `host.secrets`. When `.venv` is a directory (usable or not) add it to the write denies, after `allow` is applied, so no row setting lifts it; never add one for an absent or linked `.venv` (R4, C8, C9). When the `.venv` is usable, pass its resolved interpreter and links to `spec_for` as `interpreters` and `links`, beside bh-02's own, and deny the installation where it lies under a writable root. Add the `.venv`, the installation and the links to the readable trees only when `argv[0]` is the `.venv`'s interpreter, so that the fallback start in step 5 is not refused for the same paths that refused the first one. `tests/test_runner_venv.py` holds the policy tests and the real-jail tests. Update the runner `README.md`, including its line saying a project's `.venv` on another Python is not denied.

### Step 5: Start the worker on the .venv, or fall back and say why
- delivers: R1, R2, R3, R4, R5, R13

In `client.py`, `worker_argv` takes the interpreter as a keyword with bh-02's as the default, and `PythonProcess._start` asks the step 3 function at each start, passing the home directory, `CREDENTIALS` and bh-02's state directories (`state_home(...)/bh-02` and the default one), then binds the answer with `functools.partial`. No new row dependency. If a start on the `.venv` raises, stop it, start once on bh-02's interpreter and keep the error as the reason. The `hello` message carries the project root only when the worker runs on a `.venv`; `worker.main` appends it to `sys.path`. `_opening` tells the first input that there is no `.venv`, or why the one there is unusable. `tests/test_python_venv.py` runs real workers, unjailed and confined.

### Step 6: Say which interpreter each start uses
- delivers: R7

`_opening` adds the interpreter's path and version after every start (the version from the step 3 answer, or bh-02's `sys.version_info`), and with a `.venv`, that the person adds a dependency with `uv add` outside the jail and then `/restart python`. `instructions_for` in `python.py` says who adds dependencies, that an imported module is not reloaded by an edit, and to run the project's programs as `sys.executable -m NAME` (C11). Extend `tests/test_python_venv.py` and update the expected section text in `tests/test_python_tool.py`.

### Step 7: Keep the startup checks working on a .venv
- delivers: R14, R15

`startup_check.py` gets `--python-executable`, which `_mypied` hands to mypy. `_check_input` runs the program with bh-02's interpreter by absolute path and passes the `.venv`'s interpreter when the worker runs on it. `_TOOLS` in `python.py` names bh-02's interpreter and `startup_check.py` by path, so the commands the model repeats work in a `.venv` with neither ruff nor mypy. A startup file that raises on a missing import is reported as any failing one, with the interpreter named; nothing of bh-02's is added to the path. Tests in `tests/test_python_venv.py` and `tests/test_python_startup_types.py`; the exact commands asserted in `tests/test_python_tool.py` change with the text.

### Step 8: Write it down

Groundwork that closes the work; each task above updates the README beside its own code. Update the `python` and `runner` entries of `bh-02/CONTRACTS.md`, the terms in `bh-02/GLOSSARY.md` and the two pages under `docs/bh-02/how-it-works/`: which interpreter runs, the fallback, what is read-only and where that does not hold (no jail; `.venv` absent or linked), that a `uv sync` which rebuilds `.venv` on the host ends a running jail, and that without a jail the `.venv`'s interpreter and `.pth` files run unasked (C7).

## Risks

- The riskiest step is 4. brig 0.1.0 has not been tried with an interpreter reached through links inside a writable project (C13), and a mount that lands on the wrong path shows as the worker not starting. Step 1 is there to find this first.
- A `.venv` the model wrote while none existed is read by bh-02's own process at the next start (C8). Step 3 must read it through no link, with a size cap, and never block on a pipe.
- The installation a `.venv` names widens what the jail reads (C6). Every refusal in step 3 needs its own test.
- Under `runner:unconfined`, which a Mac needs today, a cloned repository's `.venv` runs before the person is asked anything (C7). The spec accepted this; the note arrives after the code has run.
- A broken `.venv` falls back, and the person could miss the note (C1, C4).
- mypy may still report `import-not-found` for an editable install that uses an import hook (C3).
- Open pull request #51 changes `client.py`, `python.py`, `worker.py` and `test_python_tool.py`. Steps 2 and 5 to 7 should start after it is merged or closed (open question 3).
- R9 to R11 can only be shown on Linux. A green `scripts/check` on a Mac says nothing about them.

## Proof

Each test below is new unless it says otherwise. "Real jail" tests run with `scripts/linux-jail-check`, and in CI's `linux-jail` job.

- R1: `test_python_venv.py`: an input on a project with a `.venv` reports `sys.prefix` as that `.venv` and imports a module written into its `site-packages`; unjailed and real jail.
- R2: `test_python_venv.py`: a module and a package at the root import, and so does a `src/` package installed editable by a `.pth` file.
- R3: `test_python_venv.py`: with no `.venv`, the first input runs on bh-02's interpreter and its output says there is none.
- R4: `test_python_venv.py`: after start, `/release` and stop, unjailed and real jail, the project still has no `.venv` path of any kind.
- R5: `test_host_paths_venv.py` has one case for each reason; `test_python_venv.py` shows the fallback note for an old version, a dangling interpreter, a linked `.venv` and a `.venv` whose start fails, and that the `.venv`'s files are unchanged.
- R6: `test_host_paths_venv.py`: `VIRTUAL_ENV` and a parent's `.venv` change nothing.
- R7: `test_python_venv.py`: the first output of the first start and of a restart names the path and version, and with a `.venv` names `uv add` and `/restart python`.
- R8: `uv run pytest bh-02/plugins/python-cordis-plugin/tests/test_python_worker_floor.py -q` passes, and fails when no 3.12 can be found.
- R9: `test_runner_venv.py`, real jail: a `uv venv` on a Python outside the project starts, and an input imports from it.
- R10: `test_runner_venv.py`, real jail: create, change, rename and remove inside `.venv`, and rename of `.venv`, all fail, also with `.venv` in `write`; the policy test shows no deny for an absent or linked one. Each denial test is shown to fail with the deny taken out.
- R11: `test_runner_venv.py`, real jail: with the installation and its link planted under the project, writing the interpreter, a standard library file and replacing the link fail.
- R12: `test_runner_venv.py`: the readable trees gained are only the `.venv`, the installation and the links, and a `.venv` pointing into home, a parent of home, `~/.ssh` or a secret adds nothing.
- R13: `test_python_venv.py`: a `.venv` whose interpreter is a script that writes a marker file leaves no marker after the step 3 function and the jail's `planned` have run; no `subprocess` call is in `venv.py`.
- R14: `test_python_venv.py`: with a `.venv` that has neither ruff nor mypy and one installed package, the startup file that imports it is checked and has no `import-not-found`.
- R15: `test_python_venv.py`: a startup file importing what the `.venv` lacks is reported with the interpreter named, and the next input runs.
- All: `scripts/check` passes.

## Open questions

The owner answered three things with "yes": fall back with a note when there is no `.venv`, a 3.12 floor with a test, and read-only access for the jail. They have not been asked the questions below. The steps are written to each recommendation, which is mine; change it before merging if it is wrong.

1. What if the installation the `.venv` points at is the project root or holds it? Denying writes to it (R11) would make the project read-only, and the spec does not list it as unusable. Recommendation: treat it as unusable and fall back with that reason.
2. Where does the list of credential paths live? Both plugins must refuse the same installations and may not import each other. Recommendation: move `CREDENTIALS` to `host_paths`, so that the python row needs no new dependency.
3. Does this wait for pull request #51? Recommendation: yes for steps 2 and 5 to 7; steps 1, 3 and 4 can start now.
