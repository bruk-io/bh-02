# bh-02

Programs made of parts that can be added, replaced and removed while they run, with every change
undone in the right order. This repository is that pattern, **cordis**, and two programs built
with it: **bh-02**, a coding agent, and **warden**, a process supervisor.

cordis is a Python realisation of *A Programming Paradigm for Spatiotemporal Composability*
(Shi, Zhang, Cui, arXiv:2608.25512). It knows nothing about agents, models or user interfaces.
[`libs/cordis/README.md`](libs/cordis/README.md) is the full design doc; this page is the short
version.

## The pattern

**One rule.** A component is a function of a context and its `config` that yields the undo of
each thing it does. It declares the keys it reads (`inject`) and the keys it binds (`provide`):

```python
@component(inject=(FEED,), provide=(RECENT_PRICES,))
async def price_feed(ctx: Context, config: FeedConfig) -> AsyncIterator[Inverse]:
    sub = ctx[FEED].subscribe(config.symbol)  # a dependency, read by its key
    yield sub.unsubscribe  # the undo of the line above
    buffer: list[float] = []
    yield while_up(pump(sub, buffer), lost(ctx))  # work this component owns (cordis-helpers)
    ctx.set(RECENT_PRICES, lambda n=10: buffer[-n:])  # what it provides; cordis undoes it
```

The component never drives the runtime. The runtime records every undo and runs them in reverse
when the component leaves.

**Keys, not imports.** Parts agree on a key, never on each other's code. Parts that may not
import each other keep their keys in a small library they all do (`libs/bh-02-keys`). A consumer
checks the value under a key against a `Protocol` of its own before its first effect
(`cordis_helpers.require`), so a provider and a consumer can be written by people who have never
met, and one provider can satisfy two consumers' different contracts.

**Reactive by construction.** A component runs only while every dependency is bound, and unloads
before any of them is unbound. Replacing a binding reloads exactly the components that depend on
it, and nothing else. A failure during setup reverts only what landed.

**Rows and layers.** A running program is a list of rows, each an `id`, the component that fills
it (`use`), and its `config`. Rows come from layer files applied in order: a new id adds a row,
an existing id replaces its fields. The host watches those files, so **editing a layer reshapes
the running program**. Whoever edits it, a person, a script or a model, changes the program
through the same mechanism, and cordis swaps only what changed.

**Brokers.** For a collection many parts contribute to, one row binds the collection and the
others register an entry in it. The registration returns its remover and the part yields it, so an
entry leaves with the part that added it and nothing else reloads.

These guarantees are asserted as the paper's theorems over random histories of operations, in
[`libs/cordis/tests/test_cordis_invariants.py`](libs/cordis/tests/test_cordis_invariants.py).

## What's here

| Path | What it is |
|---|---|
| [`libs/cordis`](libs/cordis) | the pattern: components, effects, keys, fibers, the loader |
| [`libs/cordis-helpers`](libs/cordis-helpers) | building blocks on cordis: layer files, plugins by name, a host's composition and its lifecycle events, a broker's registry, a set of hooks |
| [`libs/bh-02-keys`](libs/bh-02-keys), [`libs/warden-keys`](libs/warden-keys) | the keys each program's plugins wire themselves by |
| [`libs/host-paths`](libs/host-paths) | where the person's directories are, and every place reading a file goes through: the one definition for every package that trusts a file by where it is |
| [`bh-02`](bh-02) | a coding agent built as cordis rows: its app in `app/`, its plugins in `plugins/` |
| [`examples/warden`](examples/warden) | a process supervisor built the same way, with no model in it |

## bh-02: the pattern applied to a coding agent

Everything bh-02 is, is a row in [`bh-02.toml`](bh-02/app/src/bh_02/bh-02.toml), filled by a
plugin:

| Row | Filled by | What it is |
|---|---|---|
| `model` | `models:model` | the model: Claude via Claude Code, or any OpenAI-compatible endpoint |
| `loop` | `agent:loop` | the agent loop: sends the conversation, runs the tool calls |
| `tools` | `agent:tools` | the tools the model is offered: a broker rows register a tool with, offered in name order |
| `python` | `python:tool` | the `python(code)` tool it registers: a Python REPL of the model's own, which persists for this run of bh-02 |
| `runner` | `runner:confined` | what starts each program: in [brig](https://github.com/bruk-io/brig)'s sandbox (one jail per program on Linux; on a Mac it refuses and bh-02 runs with `runner:unconfined`) |
| `ui` | `tui:ui` | the terminal app, on [bh-01](https://github.com/bruk-io/bh-01)'s design tokens |
| `extensions` | `extensions:process` | the model's own plugins: cordis components it writes, loaded while bh-02 runs, in a jail of their own |
| `chat`, `transcript`, `system`, `commands`, ... | | the conversation, its record, the project context, the slash commands |

No plugin imports another; they agree on keys and shapes, written down in
[`bh-02/CONTRACTS.md`](bh-02/CONTRACTS.md). So each part is swapped with one line in a layer:
another model, another jail, another interface. `/model claude/opus` edits the session's own layer
file and the loader swaps the model row, while the conversation carries on. `/clear` restarts
three rows. `/rows` shows the program as it is running. [`bh-02/GLOSSARY.md`](bh-02/GLOSSARY.md)
defines every term.

### Running it

You need [uv](https://docs.astral.sh/uv/) and Python 3.15 (uv fetches it). On Linux, the sandbox
runs with bubblewrap installed (the `bubblewrap` package), one jail per program. On a Mac,
`runner:confined` refuses to start (until `TASK-0196` lands a Seatbelt jail in `bruk-io/brig`) and
`bh-02` runs with `runner:unconfined` (`bh-02 --no-jail`).

```sh
git clone https://github.com/bruk-io/bh-02 && cd bh-02
uv sync --all-packages
uv python install 3.12                    # the oldest Python the REPL's worker runs on; a test starts it there
claude setup-token                        # the subscription's token; a gateway (base_url, key) needs none
export CLAUDE_CODE_OAUTH_TOKEN=<the token>   # or from direnv, `op run`, your profile: the endpoint's `key` names it
cd ~/some/project && ~/path/to/bh-02/.venv/bin/bh-02             # Linux (bubblewrap)
cd ~/some/project && ~/path/to/bh-02/.venv/bin/bh-02 --no-jail   # macOS (runner:unconfined)
```

### Use it daily

Install `bh-02` once as a command on your `PATH`, directly from the checkout:

```sh
uv tool install --editable ./bh-02/app    # every plugin installed from the checkout, so a git pull updates it
```

The plugins and libraries are installed from the checkout itself. After a pull that adds or renames a
plugin, or changes a dependency, run `uv tool install --editable --reinstall ./bh-02/app`: a command
reads its plugins from what is installed, so until then a row naming a renamed plugin is reported as
unresolved.

With `~/.config/bh-02/models.toml` in place and your model credential exported in your shell profile
(or loaded through `direnv` or `op run`), start it from any project directory:

```sh
cd ~/some/project
bh-02                  # on Linux: confined in brig (one bubblewrap jail per program)
bh-02 --no-jail        # on a Mac: runs with runner:unconfined and asks before each input
bh-02 --resume         # continue this directory's latest session (or pass a session ID)
bh-02 sessions         # list this directory's sessions, newest first
```

The model acts in Python, at a REPL of its own that persists for this run of bh-02. In the sandbox
(one jail for the Python REPL, another for the extensions process) its code runs without asking: it
can write inside the project, but it can't reach the network, read credentials, or touch what could
run code later (`.git/hooks`, shell rc files, bh-02's own layers). With `--no-jail`
(`runner:unconfined`), every input asks first.
Ctrl-C stops a reply, Ctrl-P opens the command palette, `bh-02 --resume` continues a session.

bh-02 has no models built in: name yours in `~/.config/bh-02/models.toml`, one table per endpoint
(Claude through Claude Code, or any OpenAI-compatible server: OpenAI, OpenRouter, Groq, vLLM, LM
Studio, Ollama, ...) with its models under it, then `/model ENDPOINT/MODEL`.
That file must be outside the project bh-02 runs in, where the model's code can't write it:
one inside it (bh-02 run from your home directory, say) is not read, and `/model` says why.

```toml
default = "claude/sonnet"

[claude]                      # Claude through Claude Code, with the subscription token from your environment
provider = "claude-code"
key = { env = "CLAUDE_CODE_OAUTH_TOKEN" }
models = { sonnet = { id = "sonnet" }, opus = { id = "opus" } }

[local]
provider = "openai"
base_url = "http://localhost:11434/v1"
key = { env = "SOME_API_KEY" } # optional: where its key comes from: { env = "NAME" } (a variable of the environment
                              # bh-02 starts in), { cmd = "..." } or { op = "op://..." }, with an optional ttl_ms
models = { qwen = { id = "qwen3-coder" } }
```

### Changing it

A layer of your own changes a row, applied with `bh-02 --patch mine.toml`:

```toml
[[plugin]]
id = "runner"
config = { allow = ["CLAUDE.md", "AGENTS.md", ".git/config"] }   # let inputs write .git/config too
```

A new part is a plugin: a package with components, registered as a `cordis.plugins` entry point,
named by a row. [`bh-02/CLAUDE.md`](bh-02/CLAUDE.md) walks through adding one.

The model can extend bh-02 too, while it runs: a module of cordis components it writes to
`.bh-02/plugins/` in the project is loaded at once, in a jail of its own, and can add a slash
command, a status-bar field or text in the model's own prompt, each taken back when the file
changes or goes ([`extensions-cordis-plugin`](bh-02/plugins/extensions-cordis-plugin)).

## warden: the same pattern, no model

[`examples/warden`](examples/warden) supervises processes. Each process is a row that registers
itself with a broker, so adding, removing or reconfiguring one (by editing the layer, while
warden runs) never restarts another. It shares nothing with bh-02 but cordis, which is the point:
the pattern isn't about agents.

## cordis in practice

The techniques above, and where to read them in real code:

| Technique | Implemented in | What it shows |
|---|---|---|
| **A resource's lifetime is a row's** (a yielded inverse) | `warden:supervised`, `python:tool`, `tui:ui` | a process starts when its row loads and is terminated when it unloads; the Python process lives exactly as long as the `python` row; the terminal app's lifetime is the `ui` row's |
| **A broker** (the remover as undo) | warden's `processes`; bh-02's `commands`, `frame` and `system` | each supervised process registers itself; slash commands register into `commands`; the status bar and palette are entries rows register in the app's `frame`; sections of the model's prompt are entries in `system`; each gone when its row goes |
| **One key, swappable providers** | bh-02's `model`, `runner`, `ui` rows | Claude or any OpenAI-compatible model behind `model`; brig's sandbox or none behind `runner`; tests put fakes in the same rows with `--patch` (`bh_02.testing`) |
| **Reshaping by editing a layer** | `/model` (bh-02); adding a process (warden) | `/model claude/opus` writes the session's layer file and the loader swaps one row; a new `[[plugin]]` block in warden's layer starts one more process, touching nothing else |
| **An operator over the loader** | `commands:operator` | `/rows`, `/explain`, `/restart` and `/clear` act on the running program through the loader's handle, queued as the operator row's own background work so a restart never cancels the command asking for it |
| **Work a row owns, and its end** (`while_up`, `done`) | `chat:converse`, bh-02's bootstrap | the conversation is the chat row's own task, bound as `done`; the bootstrap waits on it and follows a new `done` when the chat row reloads, so `/model` never ends the session |
| **Watching the program change** (`lifecycle`) | `tui:ui` | the terminal app hears every lifecycle event and shows `↻ model reloaded` as rows reload |
| **Two consumers, two contracts** | the `runner` key | the python row needs a start (`start`, `on_release`); the grades row needs each start's grades (`report`, `on_start`); each declares its own Protocol for the same value |
| **Stable rows around volatile ones** | bh-02's `ui`, `status` and `grades` rows | the app's row depends on nothing but its config and the lifecycle events, so it never reloads; the small status-bar rows depend on what never restarts (the grades row is told each start by the runner), so `/clear` reloads none of the screen |
| **A program's own user adds parts while it runs** | `extensions:process` | the model writes cordis components into the project's `.bh-02/plugins/`; each loads in the extensions process, a second jailed process, reaches bh-02 only through four keys that add (a command, a status field, prompt text, a tool whose calls run in that process), and is undone in reverse when its file changes or goes |
| **Who owns the main thread** | `warden --tray` | the macOS menu-bar app needs the main thread, so the composition runs on a background thread and quitting the tray unwinds it through the same shutdown |

## brig: sandboxes that say what they enforce

[brig](https://github.com/bruk-io/brig) runs untrusted processes in a jail and grades how well
each part of it is enforced: every axis is reported as `enforced`, `best_effort`, `cooperative`
or `unenforced`, according to what the jail can actually deliver. A sandbox that quietly
enforces less than you asked for is worse than none; brig says exactly what you got.

brig is a standalone repository ([`bruk-io/brig`](https://github.com/bruk-io/brig)), which bh-02
depends on at tag `v0.1.0` (in the runner plugin's `pyproject.toml`, outside this workspace).
bh-02 reaches it through one plugin, the runner's `runner:confined`, which turns
bh-02's rules into one jail per program: the project writable, bh-02's own files and the sessions'
state not, no network (every start enforces an egress proxy that grants nothing). bh-02's status
bar shows the grades it got (`jail: jailed fs_write ~ network ~ fs_read ~ env ✓`).
brig's jail is bubblewrap, on Linux only for now (on a Mac, `runner:confined` refuses to start and
names `runner:unconfined` until `TASK-0196` lands a Seatbelt jail); its contract is in its own
repository (`docs/spec/index.md`).

## Development

```sh
scripts/check                              # format, lint, types, tests and the architecture gates
scripts/check libs/cordis                  # the same for one package
uv run pytest libs/cordis/tests/test_cordis_invariants.py -q   # the paper's theorems
```

The boundaries (no plugin imports another, only a plugin's `wiring.py` and the app's shell know cordis, pure
functions by default) are checked by [pypeeker](https://github.com/brukhabtu/pypeeker) gates, not
by convention. [`CLAUDE.md`](CLAUDE.md) is the guide to working here.

## License

[AGPL-3.0-or-later](LICENSE).
