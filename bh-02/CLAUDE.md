# bh-02 and its plugins

bh-02 is the coding harness: a shell (`app/`) over a family of cordis plugins (`plugins/`, one
member each). [`CONTRACTS.md`](CONTRACTS.md) is the keys a layer wires, the shapes bound under
them and what each promises, for this family only: the one thing the plugins share, changed when
a shape changes. [`app/README.md`](app/README.md) is how the app runs and the map of its
compositions, rows and plugins; each plugin's `README.md` is its rows and why they work as they
do; [`GLOSSARY.md`](GLOSSARY.md) is every term a bh-02 user meets, one line each, cordis's then
bh-02's (a new term goes there, or is plain English); `docs/bh-02/` is the docs site.

## Adding a plugin

Copy the shape of `plugins/memory-cordis-plugin`: a `pyproject.toml` with
`[project.entry-points."cordis.plugins"] <name> = "<name>_cordis_plugin"` and workspace sources
for the libraries it uses, `src/<name>_cordis_plugin/` with a `wiring.py` and `py.typed`, a
`README.md`, a `tests/` dir. The workspace's member list, testpaths, mypy files, ruff `src` and
the gate's units are globs over the directories, so nothing else needs registering. Two things
are judgement and stay by hand in the root `pyproject.toml`: purity-budget entries
(`no-impure-functions`) and any `over-exposed-module-symbol` allow entries beyond
`*_cordis_plugin.wiring:*`. A plugin the shipped layer names also goes in the app's own
`dependencies` and `[tool.uv.sources]` (`app/pyproject.toml`): `uv sync --all-packages` installs
every member either way, but `uv tool install ./bh-02/app` installs only what the app depends on
(`test_booting.py` checks every plugin the layer names is there). Then `uv sync --all-packages`:
entry points are read from installed metadata, and a stale one shows up as an unresolved row,
not an import error. Name the plugin, its components and its row ids by the rule under Naming, below.

## Naming

**Names say what they name.** A layer author reads `id` and `use` and should know what fills the
role without opening the plugin.

- A **plugin** is named for its subject, as a user would say it (`agent`, `runner`, `python`,
  `subagents`). No two plugin names differ by a letter or a plural.
- A **component** is named for what it is, read after its plugin's name (`commands:registry`,
  `models:catalog`, `agent:tools`, `python:tool`), and never repeats its plugin's word, in the
  singular or the plural, unless it is named for the key it binds, whose name its consumers fix
  (`models:model` binds `model`). A broker whose key is its plugin's own name takes the kind for
  its component (`registry`, `catalog`). The one kept stutter is `tui:ui`: TASK-0064 gave the
  Textual app one name for its function, component and row, and `tui:app` would bring the third
  back.
- A **row id** is the key the row binds, when it binds one key and that key names what fills the
  role (`loop`, `tools`, `commands`); else its role (`ui` binds three keys, `agents` two, `python`
  none; `chat` binds `done`, a signal the shell waits on, not the thing that fills the role). Ids
  are lowercase words joined by hyphens (`memory-auto`); components are Python names (`on_touch`).
- **One word, one thing.** A thing seen from two places keeps its word with a label saying where
  (`tools`: the broker row and key, and the namespace's view in an input; `python`: the tool, and
  the row). GLOSSARY.md holds each label, and a new term goes there.
- **A rename is clean.** The old name goes everywhere at once: nothing translates it and no
  file is read under it; a layer that names it fails at boot with the loader's error. Rename
  symbols with `pypeeker rename` (`demote` only makes one private).

"Repeats" means the same word, plural or not, or the word a plugin's name is built on:
`agents:agents` and `extensions:extensions` repeat, and `subagents:agents` would. `models:model` is
the one place the key's-name exception applies. `tui:ui` reads as a stutter and is kept on purpose,
named in the rule (see the sweep).

The rule and the renames it made are decision-0005 (`archive/backlog/decisions/`).

## How the family stays apart

No package imports another (`plugin-layering`: the units are every package under a gated `src/`;
`cordis`, `cordis_helpers`, `host_paths` and the two key libraries, `bh_02_keys` and
`warden_keys`, are what all may import). They agree by name and shape:
- **A consumer declares what it needs** in the component's `inject`, with the `Key` objects of
  `bh_02_keys`, and as a `runtime_checkable` Protocol of its own, which it checks the value
  against before its first effect (`require(ctx[LOOP], Loop, "chat: loop")`). cordis links by key
  and checks no shape: two consumers of one key, two contracts (the loop's `Tools`, `/compact`'s
  `Offered`).
- **A provider just has the methods** (`ClaudeCodeModel.complete`, `OpenAIModel.complete`,
  `PythonProcess.run`), nothing to import. Data crosses as dicts, typed by its reader (`TypedDict`).
- **Errors are a shape**: a recoverable `loop` failure is any exception with `kind` and `message`
  (`Recoverable` in `chat` and the shell's bootstrap). Anything else is a bug.
- **Two halves per plugin**: the value (`loop.py`, `client.py`, `jail.py`, `named.py`,
  `python.py`) is a plain library that doesn't import cordis (`cordis-in-wiring-only`);
  `wiring.py` is the components, which `ctx.set` a value or yield a registration's remover.
- **Brokers stay commutative** (`commands`, `frame`, `system`, `tools`, `asides`, `access`, the
  paper's section 6.2): one row binds the key; each contributor registers an entry of its own and
  yields its remover, so it leaves with the row, never a place in an ordered chain. What a reader
  makes of a `Hooks` broker it sorts, rows coming up in no set order.
- **What every package must compute alike is a library function, not a key**: in `host_paths`,
  where config and state are (`config_home`, `state_home`), every place reading a file goes
  through (`walked`, `passes`), the opener, writer and remover beneath a root through no link
  (`read_beneath`, `directory_beneath`, `write_beneath`, `remove_beneath`), and the appender of a file
  kept for the person (`Appender`: the transcript, a sub-agent's event log and a session's row log,
  off the event loop, 0600, through no link). A copy per plugin that drifted would be a hole, and a
  key would add reloads to rows that must not reload (the python row, `system`): the walk is code,
  not a value.
- **Fakes come from a package's own `testing` module** (`chat_cordis_plugin.testing`,
  `bh_02.testing`), never from another package's tests.

## The running harness

What to keep when changing it; the detail is where each line points.
- **Layers are the composition**: `app/src/bh_02/bh-02.toml`, then the session's `session.toml`
  (every per-run choice: a resume boots with it again) and `--patch`, each a patch (an override's
  `config` replaces the row's), then the shell's pinned `host`, `session` and `shell`. The loader
  watches every layer file, the only durable way the shape changes (`restart(row)` can't outlive
  the session). The shell follows the chat row's `done` across its restart, so a session survives
  `/model` (`app/README.md`).
- **What reloads is what depends** (cordis's rule), so what must outlive a reload is a row that
  depends on little: the conversation in `transcript`, the reading in flight in `executor`, held
  output in `commands`, queued restarts in `jobs`, the rule in `approval`. Check a new dependency
  against what it would reload ([rows and layers](../docs/bh-02/how-it-works/rows-and-layers.md)).
- **The loop knows no tool by name**: a tool is a `tools` registration (CodeAct's `python` is the
  default, not a requirement), and tells the model of itself in a `system` section, never in its
  spec's description.
- **What a conversation began with is sent unchanged**, the prompt and the tool list: a change is
  told as an aside, the date on the person's message
  ([why](../docs/bh-02/how-it-works/prompt-and-asides.md#why-the-prompt-stays-fixed-for-a-conversation)).
- **Nothing blocks the event loop the TUI shares**: the prompt is read and `asides` asked on
  `executor`, one call at a time, and must not need the event loop (agent plugin's README). The
  transcript, a sub-agent's event log and the session's row log (`rows.jsonl`, whose lines the
  shell's listener only queues) are written on a thread (`host_paths.Appender`), and the loop
  flushes the transcript at the end of every reply.
- **Approval is one rule in one row** (`runner:approval`): its askers put what it doesn't let run
  to the person themselves and keep no copy of it; only a layer replaces it (runner plugin).
- **The `memory` tool writes outside the jail, from bh-02's own process, and is never asked**
  (`runs="memory"`, the one value `approval` lets through jailed or under `--no-jail`; every other
  `"host"` call is asked). That is safe because bh-02's code does the writing, only beneath
  `host.auto_memory` and through no link (`host_paths.write_beneath`), a directory the jailed model
  can already write unasked. It is `memory:auto`'s, so a sub-agent never has it; a new tool never
  takes the value for convenience, and no write by it goes outside that directory (memory plugin).
- **No command restarts rows in the chat row's task**: it queues them in `jobs`, and the chat row
  reads its next line only once `jobs.settled()`.
- **Only a layer's rows act in bh-02's process**: only they add to `asides` or claim a line prefix
  (`!` runs in the person's shell). An extension gets four keys that only add, never one that
  replaces or reaches the composition (the loader, `runner`, `model`) (extensions plugin).
- **Never read on the host a file the model can write, or follow a link it could make, and hand
  its text to the model**: read it through `host_paths`, or in the jail. Nor write one on the host
  through a link it could have made: `host_paths.write_beneath`.
- **What the host trusts, the jail keeps from the model**: a file the host reads and trusts, or
  code it imports, is in `host` and `runner:confined` denies writing it; a secret is in
  `host.secrets`. `runner:confined` starts one `brig` (`bruk-io/brig` `v0.1.0`) jail per program on
  Linux, and refuses to start on darwin naming `runner:unconfined` and `TASK-0196`. The policy is
  one pure function, `spec_for`
  ([runner plugin's README](plugins/runner-cordis-plugin/README.md)).
- **Each owner stops its own program** on `/release`; the runner never stops a row's program.
- **Claude Code only carries steps**: no built-in tool, settings (but a gateway's one layer of
  bh-02's own), CLAUDE.md or compaction; bh-02's tools are only declared to it, and any end but
  tools or an answer is interrupted, so the loop decides. The SDK is pinned for the internals it
  leans on (models plugin).
- **The app owns the terminal**: no child inherits fd 2, `--trace` takes a file, and the shell
  speaks once the app has exited. `confirm()` runs in cordis's coroutines, not Textual workers,
  so the approval modal is `push_screen` with a callback (tui plugin).
- **What is known before a row starts is said before one does**: the ui depends on nothing but
  its config and the host's `lifecycle`, so it draws the moment it mounts. `run()` refuses a layer
  that cannot compose and a `use` that resolves to nothing before it mounts any row; the ui never
  waits on other rows instead, which would reload it with them (`app/README.md`).
- **Test a real launch**: `app/tests/test_real_launch.py` starts the installed script in a pty
  with a fake model from `bh_02.testing`, since `run_test()` misses what only a real launch does.
  The Linux jail's tests skip on darwin; `scripts/linux-jail-check` runs them with bubblewrap.

## The credential

`CLAUDE_CODE_OAUTH_TOKEN`, which a claude-code endpoint's `key` reads (from bh-02's environment, or
a command), goes only from the model row to the Claude Code CLI's explicit environment, never to a
program the runner starts. So does an Anthropic API key, for an endpoint with `auth = "api-key"`: it is
`ANTHROPIC_API_KEY` in that environment alone, never in bh-02's own. Never print, log or commit either
([the rules](plugins/models-cordis-plugin/README.md#the-credential)).

## Gate rules that are about this family

In the root gate (`pypeeker_rules/apps.py`, options in the root `pyproject.toml`):
- `terminal-io`, `print-input`: only the modules their `allowed` lists name touch the terminal (so
  the interface stays swappable: what the user sees goes through the ui's `output`); names in
  `sys` that are not terminal I/O (`argv`, `executable`, `path`) may be imported anywhere, and
  `python_cordis_plugin.worker` is exempt from `print-input` (its stdout is what an input printed).
- `cordis-in-wiring-only`: `*.wiring`, plus the `shell` list (the extensions process's
  `extensions_cordis_plugin.worker`, a cordis runtime of its own, among them).
- `worker-stdlib-only`: the Python process imports the standard library only.
- `brig-one-adapter`: only `runner_cordis_plugin` imports brig.
