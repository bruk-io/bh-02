---
kind: spec
---
# Spec: Run the REPL on the project's own .venv

Below, "the project's `.venv`" is `.venv` at the root of the directory bh-02 was started in (R6), and "usable" means it passes R5. Where a requirement rests on a question the intent left open, the concern named beside it says what was assumed.

## Requirements

### R1: An input runs on the project's .venv when it is usable
`sys.prefix` in an input is the project's `.venv`, and an input can import a package installed there.

### R2: An input can import the project's own code
With a usable `.venv`, a module or package at the project root imports, and so does the project when its `.venv` has it installed (editable included). Modules at the root need no packaging (C10).

### R3: A project with no .venv gets a working REPL and a note
The REPL runs on bh-02's interpreter, as today, and the first input's output says there is no `.venv`.

### R4: bh-02 never creates a .venv
After any start, release or stop of the REPL, under either runner, a project that had no `.venv` has none that bh-02 or its jail made. An empty placeholder directory counts as one.

### R5: An unusable .venv falls back with the reason
The REPL runs on bh-02's interpreter, the first input's output says why, and the `.venv` is left as it was. Unusable means any of: its Python is older than 3.12 or its version cannot be read; its interpreter leads nowhere; `.venv` is itself a link (C9); the installation its interpreter belongs to fails R12; the REPL fails to start on it (C4).

### R6: Only .venv at the project root is used
`VIRTUAL_ENV`, an activated environment and a `.venv` in a parent directory change nothing (C5).

### R7: Each REPL start says which interpreter it is and how to add a dependency
The first input's output after every start gives the interpreter's path and version. With a `.venv` it says that the person adds a dependency by running `uv add` outside the jail and then `/restart python`. The person sees it because they see each input's output (C1).

### R8: The worker runs on Python 3.12 or newer
A test starts `worker.py` under a real Python 3.12 and runs inputs through it, a tool call and an interrupt included. The test fails, and does not skip, when no 3.12 is available (C12).

### R9: A jailed input can read the .venv and its interpreter
Under `runner:confined` the REPL starts and imports from the `.venv`, also when the interpreter lives outside the project, as uv's managed Pythons do.

### R10: A jailed input cannot write the project's .venv
Under `runner:confined`, when `.venv` exists as the jail starts, creating, changing, renaming or removing anything in it, or `.venv` itself, fails. A `write` or `allow` in the runner row does not lift this. A `.venv` that is absent or is a link is not covered (C8, C9).

### R11: A jailed input cannot write the interpreter it runs on
Where the Python installation, or a link on the way to it, lies in a place the jail may write, writing or replacing it fails.

### R12: A .venv cannot widen what the jail reads beyond a Python installation
For a `.venv`, the jail adds to what it reads at most the `.venv`, the Python installation its interpreter belongs to and the links on the way there. An installation is a directory with the standard library of the `.venv`'s version under `lib`. The home directory, a parent of it, and anything at or under a credential or bh-02 secret are never added, and existing masks still apply.

### R13: The host runs nothing from the .venv
bh-02's own process never executes the `.venv`'s interpreter or imports from it, including to learn its version. Only the program the runner starts does.

### R14: Startup file checks work when the .venv has neither ruff nor mypy
The unasked checks, and the commands the model is given to repeat them, run under bh-02's interpreter. The type check resolves imports against the project's `.venv`, so a package the project has is not reported as `import-not-found`.

### R15: A startup file whose import the .venv lacks is reported and the REPL stays up
It is reported like any startup file that raises, and the report names the interpreter. bh-02's own packages are not added to the path (C2).

## Design

**Choosing the interpreter.** A new module `libs/host-paths/src/host_paths/venv.py` (new), exported from `host_paths`, reads the project's `.venv` and says either which interpreter to use, with its version and installation directory, or why not. It is standard library only, and the deciding part is a pure function over what was read. Both the python and runner plugins need the same answer and may not import each other, so it lives in the library. It reads `.venv/pyvenv.cfg` (`version_info` as uv writes it, or `version` as `venv` does) and follows links from `.venv/bin/python`. It runs nothing (R13).

**Starting the worker.** In `client.py`, `worker_argv` takes the chosen interpreter instead of always `sys.executable`; it still passes `-I`, which keeps a venv's site-packages. The choice is made again at each start. If a start on the `.venv` fails, the row starts again on bh-02's interpreter and says why (R5). The `hello` message carries the project root when the worker runs on a project's `.venv`, and `worker.py` appends it to `sys.path`, after the standard library and installed packages, so it shadows neither (R2). With the fallback the path is as today.

**Telling.** `_opening` in `client.py` adds the interpreter line to what a fresh worker's first input is told. `python.py` says in the system section that the person adds dependencies, that an already imported module is not reloaded by an edit, and that a program from the project's environment is run as `sys.executable -m NAME` (C11). No new row dependency: injecting `output` would make a ui swap restart the REPL.

**Startup checks.** `_check_input` runs `startup_check.py` with bh-02's interpreter by its absolute path, not the worker's `sys.executable`. `startup_check.py` gains an option that hands mypy `--python-executable` with the `.venv`'s interpreter; that runs inside the jail. The commands in `python.py` name bh-02's interpreter and `startup_check.py` by path.

**Jail.** `jail.planned` asks the same `host_paths` function about `cwd/.venv`. When usable, the `.venv` and the installation go to `readable_roots`, with the links on the way (R9, R12). When `.venv` is a directory, usable or not, it is added to the write denies; an absent one is not, because brig holds an absent deny with a directory it makes, which would break R4. The installation and its links go through the same denies as bh-02's own interpreter in `spec_for` (R11). The denies apply to every program the runner starts, the extensions process included, which keeps running on bh-02's interpreter.

**Python floor.** `worker.py` alone is held to 3.12. The root `pyproject.toml` gives it a ruff `per-file-target-version`, so the formatter cannot rewrite it into newer syntax. A first try on a Mac shows today's worker already runs inputs on 3.12.11; tool calls and interrupts were not tried. `scripts/linux-jail-check` installs 3.12 beside 3.15.

**Files.** `libs/host-paths` (`venv.py` (new), `__init__.py`, `README.md`, `CLAUDE.md`, `tests/test_host_paths_venv.py` (new)); `bh-02/plugins/python-cordis-plugin` (`client.py`, `python.py`, `worker.py`, `startup_check.py`, `README.md`, tests); `bh-02/plugins/runner-cordis-plugin` (`jail.py`, `policy.py`, `README.md`, tests); `bh-02/CONTRACTS.md`, `bh-02/GLOSSARY.md`, `docs/bh-02/how-it-works/python-tool.md`, `docs/bh-02/how-it-works/jail-and-approval.md`, `pyproject.toml`, `scripts/linux-jail-check`.

**What stays as it is.** bh-02's own interpreter and Python 3.15 requirement, the environment bh-02 passes to programs, and `runner:unconfined`, which confines nothing.

## How each constraint in the intent is met

| Constraint | Met by |
|---|---|
| bh-02 never creates a `.venv`. | R4: nothing runs `uv venv` or `venv`, and no deny is placed on an absent `.venv`. |
| A project with no `.venv` still gets a working REPL, on bh-02's interpreter. | R3. |
| A jailed input cannot write the project's `.venv` or its interpreter. | R10 and R11 for a `.venv` that is a directory when the jail starts. Not met for one that is absent then (C8) or is a link (C9). |

## Open questions from intent

The owner's "yes" covered the fallback with no `.venv`, the 3.12 floor with a test, and read-only access for the jail. It answered none of these.

### Q1: What are the model and the person told about the interpreter?
- answer: carried

Carried to C1. R7 is written to the intent's recommendation.

### Q2: What happens when the startup file imports something the project's `.venv` lacks?
- answer: carried

Carried to C2. R15 is written to the intent's recommendation.

### Q3: What runs the startup files' docstring and type checks?
- answer: carried

Carried to C3. R14 is written to the intent's recommendation. The code shows why it needs deciding: `startup_check.py` runs ruff and mypy as `sys.executable -m`.

### Q4: What happens when the project has a `.venv` the worker cannot run on?
- answer: carried

Carried to C4. R5 is written to the intent's recommendation.

### Q5: Which `.venv` is the project's?
- answer: carried

Carried to C5. R6 is written to the intent's recommendation.

### Q6: Does "read-only" hold where there is no jail?
- answer: answered

From the code: no. `runner:unconfined` (`unconfined.py`) starts a plain subprocess and confines nothing, so read-only is a promise of `runner:confined` only. Whether the `.venv` should be used there at all is C7.

### Q7: What may an input read when the interpreter lives outside the project?
- answer: carried

Carried to C6. R12 is the proposed set of paths.

## Areas of concern

The intent names no one but its author, so Bruk Habtu owns each of these. Merging this spec accepts each proposal unless it is changed first.

### C1: What the model and the person are told may be too little, or in the wrong place
- owner: Bruk Habtu

Q1. The owner's answer covers only a note when there is no `.venv`. Proposed: R7, told in the first input's output of each start. The person does not see it before the first input. A startup message or a status bar field would need the python row or the ui to learn more about each other; not proposed.

### C2: A personal startup file that worked may now fail on import
- owner: Bruk Habtu

Q2. A startup file in the person's config directory runs in every project, and may import something only bh-02's environment has. Proposed: R15, report it and do not add bh-02's packages to the path.

### C3: The checks run under a different Python from the code they check
- owner: Bruk Habtu

Q3. Proposed: R14, keep ruff and mypy under bh-02's interpreter and point mypy at the `.venv`. An editable install that works through an import hook may still show `import-not-found`, since mypy reads paths and runs no hooks.

### C4: A broken .venv could leave the person thinking the project is being used
- owner: Bruk Habtu

Q4. Proposed: R5, fall back with the reason. The other choice is to refuse to start, which is harder to miss and leaves no REPL.

### C5: The project's environment may not be .venv at the root
- owner: Bruk Habtu

Q5. A uv workspace member started from its own directory, `UV_PROJECT_ENVIRONMENT` and an activated environment all get the fallback. Proposed: R6, root `.venv` only.

### C6: Reading an outside interpreter opens paths a .venv chooses
- owner: Bruk Habtu

Q7. `.venv/bin/python` is a link anyone who wrote the `.venv` chose. Proposed: R12, admit only a directory that holds that version's standard library, never home or a secret. A Python installed straight into the home directory is then refused and falls back.

### C7: Without a jail, the project's .venv runs unasked with the person's permissions
- owner: Bruk Habtu

Starting the worker runs the `.venv`'s interpreter, its `.pth` files and any `sitecustomize`, before the person is asked about anything. A cloned repository can ship a `.venv`. Today nothing from the project runs unasked under `runner:unconfined`; startup files are deliberately not run. On `main` a Mac can only run unconfined. Proposed: follow the intent's recommendation and use the `.venv` there too, naming it in R7's note, which arrives after the code has run. The alternative that keeps the current rule is to use bh-02's interpreter under `runner:unconfined` unless a row setting says otherwise. This should be decided before merging.

### C8: With no .venv, a jailed input can create one that a later start runs
- owner: Bruk Habtu

Two constraints pull apart. Keeping an absent `.venv` unwritable takes a directory or placeholder at that path, and bh-02 never creates a `.venv`. So the project stays writable there, and an input can make `.venv` with an interpreter link and `.pth` files. A later start would use it: jailed, it runs with no more than an input already has (R12, R13); under `--no-jail`, it runs on the host (C7). Proposed: accept this, keep R4, and rely on R7's note to show that a `.venv` appeared.

### C9: A .venv that is a link cannot be held in place
- owner: Bruk Habtu

A mount holds what a link leads to, not the link, and the project root holding it stays writable, so an input can replace the link with a `.venv` of its own. Proposed: R5, treat a linked `.venv` as unusable. People who keep environments elsewhere and link them get the fallback.

### C10: A project that is not installed in its .venv needs its root on the path
- owner: Bruk Habtu

`python -I` leaves the working directory off `sys.path`, and a uv project with no build system is not installed in its `.venv`. Proposed: append the project root (R2), as a plain `python` prompt in that directory would have it. A `src/` layout that is not installed still does not import; the person installs it (`uv sync`).

### C11: Programs run from an input do not find the .venv's commands
- owner: Bruk Habtu

`subprocess.run(["pytest"])` looks on `PATH`, which does not include `.venv/bin`. Proposed: change no environment variable and tell the model to use `sys.executable -m`. Putting `.venv/bin` on `PATH` for the worker is the alternative. Under the jail, `uv run`, `uv sync` and `uv add` may also fail, since the `.venv` is read-only and there is no network.

### C12: The 3.12 test needs an interpreter that a developer may not have
- owner: Bruk Habtu

Proposed: the test fails when there is no 3.12, so it cannot pass by skipping, and `uv python install 3.12` becomes part of setting up the repository. The only workflow that runs tests is `linux-jail.yml`, so its script has to install 3.12 too.

### C13: The jail may refuse or end on a real .venv in ways not yet tried
- owner: Bruk Habtu

Not verified: that brig 0.1.0 accepts an interpreter reached through links inside a writable project, `.venv/bin/python` and `lib64` among them. A host `uv sync` that rebuilds `.venv` under a running jail would likely trip the jail's watch and end the REPL, which restarts at the next input without its variables. Proposed: the plan proves the first with a real jail before anything else, and documents the second.
