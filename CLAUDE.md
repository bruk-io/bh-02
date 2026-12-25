# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository map

A uv workspace, arranged by ownership. The root `pyproject.toml` isn't a package: it lists the
members (as globs), holds the shared dev dependencies, and configures ruff, mypy and pytest for
every member (also globs). There's one `uv.lock` and one `.venv`, both at the root. Each area
has a CLAUDE.md of its own; read it before working there.

- `libs/`: libraries with no app in them, each gated on its own.
  - `libs/cordis/`: the composition framework - parts that can be added, replaced and removed while the program runs. Its `README.md` is the authoritative design doc; `libs/cordis/CLAUDE.md` is the code layout and its gate.
  - `libs/cordis-helpers/`: conveniences built on cordis with no domain in them: `Registry[T]` (the paper's broker, section 6.2, minus what the entries are), `Hooks[F]` (a set of callables, order-free), `held`, `while_up` and `perform` (what a row holds, runs or queues while it is up), the rows a host puts up and takes down, a host's `Composition` over TOML layers, and a `Watched` runtime that says what each row does. cordis stays the paper's mechanisms; a pattern goes here once a second use shows up.
  - `libs/bh-02-keys/` and `libs/warden-keys/`: each app's `Key` objects (`bh_02_keys`,
    `warden_keys`), one per name: cordis links a provider to a consumer only when both hold the
    same object, and no plugin imports another, so the objects live here. Keys only.
  - `libs/host-paths/`: paths as bh-02's own process must judge them when the model can write some of them: the XDG config and state directories, every place reading a file goes through (`walked`, `passes`), the one opener, writer and remover of a file beneath a root through no link (`read_beneath`, `write_beneath`), and the one appender of a file kept for the person off the event loop at 0600 (`Appender`: the transcript, a sub-agent's event log, a session's row log). Standard library only, no cordis; the one definition for every package that trusts a file by where it is (`libs/host-paths/CLAUDE.md`).
- `bh-02/`: the coding harness. `plugins/` is its plugin family (one member per plugin, import name `<name>_cordis_plugin`), `CONTRACTS.md` their keys and shapes, `GLOSSARY.md` every term a bh-02 user meets (cordis's and bh-02's, one line each), `bh-02/CLAUDE.md` how the family and the running harness work. `bh-02/app/` is the app (package `bh_02`, the `bh-02` command: a Textual TUI over a CodeAct composition); its `README.md` is how it runs and the map of the compositions, rows and plugins. The runner plugin (`runner:confined`) jails through [`bruk-io/brig`](https://github.com/bruk-io/brig) `v0.1.0` (one bubblewrap jail per program on Linux; on a Mac `runner:confined` refuses to start until `TASK-0196` lands Seatbelt, and `bh-02` runs with `runner:unconfined` via `--no-jail`).
- `examples/warden/`: a second example app on cordis (a process supervisor), `app/` + `plugins/`, with its own README and CONTRACTS.md.
- `pypeeker_rules/apps.py`: the custom rules that span packages. `scripts/`: repo tools. `intent/`: asdlc's documents. `archive/`: the old Backlog.md board.

Every member uses a `src/` layout (`<pkg>/src/<pkg>/`) and ships a `py.typed` marker, so strict
mypy type-checks imports between members. A uv member can't be nested under another project
directory (uv resolves workspace sources against the nearest project), which is why an app is
`<app>/app` + `<app>/plugins/*` with no `pyproject.toml` at `<app>/`. A new member needs no
registration: members, testpaths, mypy files, ruff `src` and the gates' `src` are globs over the
layout. Then `uv sync --all-packages`.

## Commands (run from the repo root)

```
uv sync --all-packages
uv python install 3.12                                    # once: a test runs the python plugin's worker on it, and fails without it
scripts/check                                             # the one definition of green: format, lint, types, tests, gates, docs; the steps run at once (it takes as long as the tests)
scripts/check bh-02/plugins/python-cordis-plugin          # the same for one member (the gates always see everything)
uv run pytest -q                                          # every member
uv run pytest -q -n auto --dist loadgroup                 # every member on every core, as scripts/check runs it; tests that start real jails are grouped in the root conftest.py
uv run pytest libs/cordis -q                              # one member
uv run pytest libs/cordis/tests/test_cordis_lifecycle.py::test_name -q
uv run ruff format .                                      # format
uv run ruff check .                                       # lint; applies safe fixes by default (fix = true), --no-fix to only report
uv run mypy                                               # strict; checked paths come from [tool.mypy] files
scripts/arch-check                                        # every pypeeker gate at once, each reported whole (root, then libs/*); applies autofixes to a gate that has findings, --no-fix to only report
scripts/linux-jail-check                                  # the Linux jail (bubblewrap) tests, in a Docker container; not part of check
uv run pytest -m "not real_launch"                        # skip the tests that launch the real app in a pty
scripts/sync-tokens [--check] [--bh-01 PATH]              # bh-01's token CSS -> bh-02's Textual theme (reads ../bh-01)
scripts/model-friction [--model NAME] [--examples N] [--json]  # where models trip in bh-02 sessions here: wrong tools, shell habits, errors, lost output, nudges
scripts/output-cost [--model NAME] [--examples N] [--json]  # what the python tool's outputs cost a model's context, from bh-02 sessions here
scripts/cache-efficiency [--model NAME] [--ttl S] [--examples N] [--json]  # how well requests hit the prompt cache, and what broke it, from bh-02 sessions here
uv run bh-02                                              # the harness: a CodeAct session in a TUI (confined on Linux, one bubblewrap jail per program; on a Mac, pass --no-jail)
uv tool install --editable ./bh-02/app                    # use it daily: bh-02 as a command on your PATH, every plugin from this checkout (--reinstall after a pull that adds or renames one)
uv run bh-02 --resume [ID]                                # continue this directory's newest session (or ID: whole, its start, or its last part)
uv run bh-02 sessions                                     # this directory's sessions, newest first
uv run bh-02 --no-jail                                    # runner:unconfined (required on a Mac until TASK-0196 lands Seatbelt): the Python process runs with your permissions; every input asks
uv run bh-02 --model claude/opus                          # choose the model, ENDPOINT/MODEL, from the endpoints in ~/.config/bh-02/models.toml (no models are built in; its `default` is used otherwise; a session keeps it; /model lists and switches)
uv run bh-02 --patch mine.toml                            # a layer of your own over the shipped composition
uv run bh-02 --trace FILE                                 # every row's lifecycle event, appended to FILE
uv run pytest -m e2e                                      # the tests against real services (Claude Code on the subscription): only when asked, skipped without the token
```

bh-02 reads no credential file. A model's key, and the Claude subscription token
(`CLAUDE_CODE_OAUTH_TOKEN`; `claude setup-token` makes one), come from the endpoint's `key` in the
models file: `{ env = "NAME" }` (a variable of the environment bh-02 was started with: direnv,
`op run`, your profile), `{ cmd = "..." }` or `{ op = "op://..." }` (with an optional `ttl_ms`; not
for the subscription token, which is read each time the CLI starts). A claude-code endpoint with no
`base_url` takes `key = { env = "CLAUDE_CODE_OAUTH_TOKEN" }`: the model row (`models:model`, its
claude-code provider) reads it and hands it only to the Claude Code CLI it starts. Without one
bh-02 still starts, and each message answers with an error saying what to write. A claude-code
endpoint with a `base_url` and a `key` of `cmd` or `op` (a company's gateway) needs no token: the CLI
runs that command itself. An OpenAI-compatible endpoint's key is read or run per request and sent
only as that request's header.

Formatting and fixing happen by default. A `PostToolUse` hook in `.claude/settings.json` runs
`ruff format` and `ruff check --fix` on every `.py` file Claude writes or edits, so don't
hand-format. Files changed outside Claude Code still need `uv run ruff format . && uv run ruff check .`.

pytest runs with `asyncio_mode = "auto"`, so async tests need no marker. Tests import members by
package name with no `sys.path` changes. pytest
uses `--import-mode=importlib`, so test modules are named from the repo root
(`libs.cordis.tests.test_cordis_lifecycle`; a row naming a test module's component uses `__name__`) and
pytest itself accepts the same test file name in two members. pypeeker names a test module by
its path under `tests/`, so two `tests/test_x.py` are one module there: `check` still reports
each file's findings at its own path, but the index merges them (`pypeeker tree test_x` lists
both files' names as one module's, `pypeeker symbol test_x:name` can't tell them apart), so
refs, renames and `demote` on them are ambiguous. Keep test file names unique across the
workspace, a member's own prefix on a common name (`test_tui_render.py`, `test_fs_wiring.py`);
`conftest.py` is the one name pytest fixes (its fixtures are in the gate's allow list). Don't remove
`consider_namespace_packages = true`, and don't add `__init__.py` to the `tests/` directories:
either makes same-named test files collide, or a source directory shadow an installed package.

Python 3.15. The code relies on newer syntax and builtins: unparenthesised `except A, B:` (PEP
758), unquoted forward references (PEP 649), and the 3.15 builtins `frozendict` and `sentinel`
(PEP 661). Don't "fix" these. Comments marked `# 3.15:` are 3.15 features not adopted yet, and
each one says what blocks it. mypy 2.3.1 can't type a sentinel, so the root dev dependency pins
mypy to a GitHub commit (2.4.0-dev, uncompiled, a few seconds per run). Once mypy 2.4 is on
PyPI, switch back to `"mypy>=2.4"`.

## The architecture gates

`scripts/arch-check` runs every pypeeker gate: the root one (`[tool.pypeeker]` in the root
`pyproject.toml`, rules from `pypeeker_rules/apps.py`: what spans packages) and one per library
that keeps its own (`libs/*/pyproject.toml`: internal layering and purity budgets). It writes
each gate's `[tool.pypeeker].src` from the globs in `[tool.arch-check].src`, indexes each path that
holds a file with no index entry (all of them on a fresh checkout, none when nothing was added),
then runs `check --strict`. **Always use the script, not a bare `pypeeker check`**: `check`
doesn't build the index, and against a missing index it passes silently. It refreshes the entries
the index has (a changed file is indexed again, a deleted one dropped) but never adds one, so a new
module in an indexed path, or a new member, is not in what it checks until the script has indexed it.

Root-gate rules that apply everywhere (area-specific ones are in the area CLAUDE.md files):
- **`cordis-public-api`**: outside cordis, import from `cordis`, `cordis.loader`, `cordis.composition` or `cordis.testing`, never deeper.
- **`plugin-layering`**: a gate's units are every package under its `src/` paths; none may import another; `cordis`, `cordis_helpers` and `host_paths` are what all may import. A package's own `__init__` re-export is fine; another package's tests are not (fakes live in a package's own `testing` module).
- **`init-reexport-only`**: a package `__init__.py` defines nothing; it re-exports.
- **`import-time-side-effects`** and **`no-hidden-global-mutation`**: importing a module builds and mutates nothing (each app's `__main__` and the two worker modules, `python_cordis_plugin.worker`, the Python process's program, and `extensions_cordis_plugin.worker`, the extensions process's, are allowed, listed by name in the rule's `allow`), and no function mutates module-level state (the rule's `allow` names the few that must, each with why: the two workers' writes to `sys.modules` and `linecache`).
- **`under-exposed-access`**: no reaching into another module's `_names`, and that includes tests. Test through the public API, or add what's missing to it.
- **`over-exposed-module-symbol`**: a public name used only inside its own module should be `_private`. A name that is public on purpose but unused in-repo (a component a layer names as a string, a click command, a console script) goes in that rule's `allow` list. Test patterns are there because pypeeker names a test module by its path under `tests/`.

Operational facts:
- **Privacy is by symbol name.** pypeeker decides it from the symbol's own name only, so an underscore *module* name doesn't make its contents private.
- **Rename with pypeeker, not by hand.** `uv run pypeeker demote <module:Symbol>` rewrites every reference. `uv run pypeeker privatize --rule over-exposed-module-symbol` does it in bulk but skips symbols in modules that use `getattr`. Every change is a transaction (`pypeeker rollback <tx_id>`).
- **pypeeker is pinned** to a `main` commit in the root dev dependencies. It's pre-1.0, so bump the pin deliberately.

## Conventions

- **No backwards compatibility before a supported release.** Until there is a release the owner plans to support, a change to a stored format (a session's files, the ui's history tags, a transcript record's fields) or to a name breaks what came before: no code reads the old form or translates it, and no test pins it. The change's notes say which old files stop working. (The owner's rule, 2026-10-18.)
- Error messages are part of the product: they're written for whoever wrote the component and should say what to do (e.g. `use(...) was given both a \`config\` and a \`cell\`, which are the two alternatives of one argument ... Pass the payload through the cell alone - \`ConfigCell(payload)\` - when the component declares an \`update\` hook, and as \`config\` when it does not.`). Match that style when adding errors.
- **Prefer pure functions.** Everything gated is pure unless it is named in its gate's `[tool.pypeeker.no-impure-functions].exclude`, which is the budget. Adding a name is a design decision, not a formality. Before you add one, try the `decide` split - compute the decision in a pure function, apply it in a named imperative one - or move the work into an effect, which is what keeps most components pure. A method that mutates its own instance is fine by convention; the analysis still counts it. The analysis is a heuristic (it sees `print`, `open` and a stdlib denylist, not asyncio or importlib). Don't quote a count; `scripts/arch-check` is the source.
- **Which shape, when.** Yield a value and let a driver perform it when the sequence of effects is itself what needs testing, printing, replaying or undoing: more than one driver (runtime, test, dry run), or uniform treatment the caller cannot know about (undo order, a plan). That is why components yield their inverses and why the loader's reconciliation (`cordis.composition`) is pure. Call a `Protocol` and fake it in tests when the seam is a stateful capability with one driver and non-revertible effects (a terminal, an SDK session); in a composition the fake is a replacement row. Split a pure decision out of a loop when the loop carries state across iterations or has three or more branches; a loop with fewer decisions than that is the shell, and the shell is allowed to be a loop.
- **When a class earns its place.** A class is right when it is a value (a dataclass), when it holds state its own methods mutate (`Fiber`, `Runtime`, `Loader`), or when it is the shape a Protocol asks for. A method that mutates something other than `self` is a function that has been given the wrong first argument. A class whose methods only read through one stored reference is a namespace, which is what a module is for; the deliberate exception is cordis's `Inspection` (a held view that keeps reading live state is the point of it).
- **The Claude credential goes only to the Claude Code CLI.** `CLAUDE_CODE_OAUTH_TOKEN` comes from a claude-code endpoint's `key` (an `env`, `cmd` or `op`) and the provider passes it only in the explicit environment of the Claude Code CLI it starts (never into bh-02's own `os.environ`, never to the Python process or a jail). The person's shell may export it; the runners drop `CLAUDE*` from what they start. Never print, log, echo or commit it, never copy it into a file, test fixture or command line. An Anthropic API key (a claude-code endpoint with `auth = "api-key"`) is the same kind of secret and takes the same path: it is set as `ANTHROPIC_API_KEY` only in the explicit environment of the Claude Code CLI the provider starts, never in bh-02's own `os.environ`, and bh-02 never writes `ANTHROPIC_API_KEY` anywhere else. A test that needs the real one reads `CLAUDE_CODE_OAUTH_TOKEN` from the environment and skips when it is unset.


## Tracking work

Work is tracked with [asdlc](https://github.com/bruk-io/asdlc) (the Claude Code plugin and its
`asdlc` command). Anything bigger than a handful of tool calls starts as an intent
(`intent/<slug>/intent.md`), then a spec, a plan and tasks, each a pull request. The owner has
delegated merging to Claude: merge only when CI is green and someone other than the author has
reviewed it. `asdlc intent list` and `asdlc task list` are the current
state. `.asdlc/checks` is what `asdlc task stop` runs.

The Backlog.md board that came before is in `archive/backlog/`, read-only history: `TASK-n` and
`decision-n` references in the code and docs point there. `archive/README.md` lists what was
still open.

