# The jail and approval

Two rows decide what the model's code may do. The `runner` row decides where it runs. The
`approval` row decides whether it runs without asking you. The rule between them is short: when
the runner confines the code, it runs; when it doesn't, you are asked.

## Approval: one rule, one row

`runner:approval` binds `approval`, the one place that decides whether the model's code runs
unasked. What it doesn't let run is put to you as a **question**. The loop asks the rule about
every input (`unasked(question)`), and the extensions row about every extension it loads. Neither
keeps a copy of the rule, and each puts the question to you itself when the rule says no.

- **Confined** (the runner enforces writes and network): yes, at once.
- **Unconfined** (`--no-jail`): the loop or the extensions row puts the question to you in the
  app's approval modal, with the code shown, and it runs only on a yes. With nobody to ask, the
  answer is no.

The python row tells the model whether it is confined by the same rule, so what the model is
told and what happens agree. `approval` runs in bh-02's own process and depends on the runner
alone, not on the Python process or the app, so `/clear` leaves it up. Only a layer replaces it;
an extension has no way to.

### The memory tool runs outside the jail

One call is never asked, whether the runner confines or not: the `memory` tool of the memory
plugin, which saves, reads and deletes the model's auto memories. It runs in bh-02's own process,
not in the jail, and it writes files there. That is on purpose.

- **It is bh-02's code, not the model's.** The model chooses a name and a text; bh-02 writes the
  file and its line in `MEMORY.md`.
- **It writes only the auto memory directory** (`host.auto_memory`), through no link: a link or a
  second name for another file that the model left there is refused, never followed, so nothing
  outside the directory is read, written or removed.
- **The jailed model can already write that directory** without being asked, so asking about this
  tool would protect nothing.
- **A jail per save would cost a whole process** for a small file write.

Every other tool declared to run in bh-02's own process (`runs = "host"`) is still asked about,
jailed or not; the sub-agent tools (`"harness"`) are asked about only under `--no-jail`. A tool
gets this treatment only from a layer's row (`runs = "memory"`); an extension's tool is always
the jail's. [The memory plugin](../reference/plugins/memory.md#auto-memory) says how the tool works.

## The runner row

The `runner` row starts the programs the model's code runs in: the Python process, and the
extensions' own process. Two components can fill it:

- **`runner:confined`** (the default) confines both, each in a jail of its own built from one
  policy.
- **`runner:unconfined`** (`--no-jail`) starts them as plain processes. Every part is graded
  unenforced, so approval asks.

The runner starts a program, and the row that started it is the one that stops it. On
`/release` (`runner:release`) the runner asks each such row to stop its own (the python row its
Python process, the extensions row its process), then says whether a program of its jails still runs, brig having removed the placeholders its jails held on the
host. It never stops a row's program itself: if one still runs, `/release` says so. The next
start ends the release, whoever starts: the next input, or an extension that changed.

The policy (`spec_for` in the runner plugin) is one pure function: writes only to the project and
a few places bh-02 names, never to what bh-02 itself reads and trusts (its layer files, its config
directory, the paths it imports from) or what could run code later; reads of everything but
credentials; no network; a scrubbed environment. [The jail](../using/jail.md) lists it as you meet
it.

brig's bubblewrap jail enforces it on Linux (by allowlist: the system, bh-02's interpreter, the
project and the Python its [`.venv`](#the-projects-venv) names; nothing else exists). brig has no jail for macOS yet, so the confined runner refuses there.

brig grades every part of what it enforces (`enforced`, `best_effort`, `cooperative`,
`unenforced`) by what the stack can deliver, and the status bar's `jail` field (the `grades`
row) shows those grades. A jail that enforced less than asked would say so.

## The project's `.venv`

The REPL runs on the project's `.venv` when it can use it
([The python tool](python-tool.md#which-python-it-runs-on)). The confined runner treats that
directory alike for every program it starts:

- **It is read-only.** Nothing inside `.venv` can be created, changed, renamed or removed, nor
  `.venv` itself renamed, whatever the runner row's `write` and `allow` say. So an input cannot
  plant code there that a later start would run.
- **The Python it names is readable, and only that.** A program on the `.venv`'s interpreter reads
  the `.venv` and the Python installation its `bin/python` leads to, by each name the way there
  uses. An installation that is the home directory or holds it, or lies under a credential or
  bh-02's state, is refused, and one under the project is made read-only. A link that sits directly in a directory an input may
  write is not held.

Where read-only does not hold:

- **Without a jail** (`--no-jail`, `runner:unconfined`) nothing is read-only. The `.venv`'s
  interpreter and `.pth` files run as the Python process starts, unasked, with your permissions.
- **With no `.venv`, or one that is a link.** The jail holds no absent path (that would make a
  `.venv` nobody asked for) and cannot hold a link in place. An input can then make a `.venv`, or put
  one of its own where the link was, and a later start runs on it: jailed, with no more than an input
  already has; under `--no-jail`, on your machine.

A `uv sync` on the host that only installs or removes packages leaves a running jail as it is. One
that rebuilds `.venv`, as for another Python version, replaces what the jail holds, so the jail
[ends](#when-the-jail-ends); the next input starts a new one on the new `.venv`, without the earlier
variables, and says why.

## The credential never gets in

bh-02 reads no credential file: a model's key and the Claude token come from the environment
bh-02 was started with, through the endpoint's `key`, and the token goes only to the Claude Code CLI
it starts. The jail hides the sessions' state, where Claude Code keeps its own config. The Python
process's environment is scrubbed to an allow-list, so a provider key exported in your shell is not
in it. Without the jail, `runner:unconfined` drops only every `CLAUDE*` and `ANTHROPIC_*` variable,
tmux's, and the variables the models file's keys name, and passes the rest, though an input can then
still read the environment of another of your processes
([the jail](../using/jail.md#without-the-jail-no-jail)). The models plugin's README has the credential's rules in
full: [models-cordis-plugin](../reference/plugins/models.md#the-credential).

## When the jail ends

On Linux every path the jail protects inside the project is a mount the host can undo: an editor
saving by rename, `git config` rewriting `.git/config`. The jail watches them, and when one is
undone it ends itself at once. The next input starts a new jail that holds the path again, and is
told why its variables are gone.

The jail is also tied to bh-02: when bh-02 exits, however it exits, the jail goes too, and with it
the programs an input left running. On Linux that is every one of them. On macOS a program that
left the jail's process group (one started in a session of its own) keeps running, still under
the jail's rules, until it ends or you end it.

The runner plugin's README has the policy, the platforms and their measured gaps in full:
[runner-cordis-plugin](../reference/plugins/runner.md).
