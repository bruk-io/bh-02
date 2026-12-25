# runner-cordis-plugin

What runs the model's code: the `runner`, which starts each program (the Python process, the
extensions process) in a jail from [brig](https://github.com/bruk-io/brig), or in none; the `approval` rule
over it; and `/release`. The only package in the workspace that imports brig (the gate's
`brig-one-adapter`), which it takes from bruk-io/brig at the commit pinned in its `pyproject.toml`.

| Row | Binds | Consumes |
|---|---|---|
| `runner:confined` | `runner` over a brig jail (bruk-io/brig's `create_bwrap_jail`, bubblewrap: Linux only for now, darwin, or Linux with no `bwrap`, reports every grade `unenforced` from the start and says before the first input to use `runner:unconfined`, and refuses each start), a jail per start; config: `write` (default `["."]`), `deny`, `allow` (names taken off the self-modification list, `SELF_MODIFYING`; default `["CLAUDE.md", "AGENTS.md"]`), `hide` (files in the project inputs may not read; none by default), `env` (the names that survive the scrub; unset, they are the baseline `PATH`, `HOME`, `LANG`, `LC_ALL`, `TERM` plus the names in the person's `runner.toml`, below) | `host` (also `key_envs` and `models_file`, below) |
| `runner:unconfined` | `runner`: each program as a plain subprocess (`--no-jail`), every axis reported `unenforced`, its environment without `CLAUDE*` (`CLAUDE_CODE_OAUTH_TOKEN`, and what a Claude Code that launched bh-02 leaves, a messaging token among them), `ANTHROPIC_*`, `TMUX`, `TMUX_PANE` or a variable the models file names as a key source (hygiene, not a boundary: an input without a jail can find the tmux socket itself; the confined runner's `env` allowlist never passes them, `tests/test_runner_tmux.py` shows both) | |
| `runner:approval` | `approval`: `confined` (whether the runner confines what runs in it), `unasked(question) -> bool` (whether it runs without asking the person) | `runner` (`report`) |
| `runner:release` | (nothing: registers `/release`) | `runner` (`release`), `commands` (`register`) |

`runner.py`'s `Runner` is the `runner` value both rows bind, over a mechanism (`BrigJail` in
`jail.py`, `Unjailed` in `unconfined.py`): what is the same whichever starts the program.
- `start(argv_for, *, cwd) -> started`: the mechanism chooses the program's socket (`endpoint`: a
  short path, since a socket path must fit in ~100 bytes, in a directory of its own that only this
  start's program sees: the channel directory brig reserves and binds into the jail, or for an
  unconfined start one under `/tmp`), builds the command with `argv_for(endpoint)`, starts it listening there and
  waits until it accepts, and hands the owner the connection it made then
  (`started.connection`, a connected socket: brig's verified one for a jail; the owner opens its
  streams over it and never dials `started.endpoint`, which is for argv alone, because a jailed
  program can swap its socket for a link; `stop` closes it and removes the directory). The owner chooses nothing: a mechanism that has the jail reserve the channel (brig's
  `reserve_channels`) changes no owner. Each watcher (`on_start(watch) -> remover`) is told of it after, so the status bar's jail
  field (`tui:grades`) follows a Python process started again in place. What one start is stays
  with it (`started.report()`, `notice()`, `reads()`, `writes()`): the Python process and the
  extensions process each start from a command of their own. `report()` and `notice()` are the
  last start's (before any, the mechanism's grades and "").
- **Each owner stops its own program.** A row that starts something registers its stop
  (`on_release(stop) -> remover`, `stop: async () -> str`): the python row its Python process,
  the extensions row the extensions process. `release()` asks each in turn, then has the mechanism let go of
  what it holds on the host (nothing now: brig removes the placeholders it made when the last jail
  holding them ends, below), and joins what each said
  (`test_release_asks_each_owner_to_stop_its_own_then_the_mechanism_and_says_what_each_said`).
  The runner never stops a row's program itself (`test_the_runner_stops_no_program_itself`): a
  program its owner did not stop keeps running, its jail keeps what it holds, and `/release`
  says so (`A program this runner started still runs (its row did not stop it on /release), and
  its jail holds what it holds: /rows shows the rows; /restart one, then /release again.`).
- `released()` is true from `release()` until the next start, whoever starts: an owner that
  would start only to keep something warm (the extensions process) waits while it is, asking
  with nothing awaited between the question and the start, and one the person asked for (the
  next input's Python process, a changed extension) starts, and so ends it.
- The runner knows nothing of inputs, or of which program is the Python process: what a start
  is (`report()`, `notice()`, `reads()`, `writes()`) is all it says, and each owner asks it
  of its own start.

`/release` (`runner:release`) is `release()` as a command; with nothing to say, it answers
`Nothing runs in the runner, and it holds nothing.`. It says something only when a program still runs.

`approval.py` is the rule, written once: `is_confined(report)` (the runner enforces `fs_write`
and `network`), and `Approval`, the `approval` value over the runner: `confined` (read from its
`report()` each time) and `unasked(question)` (it is the memory tool, `runs` `"memory"`, whatever
the runner confines; or it runs in the runner, `runs` `"jail"` when the question says nothing, or is
bh-02's own tool bounded to the session's jail and bh-02's own state, `runs` `"harness"`, and the
runner confines it). Asking is not the rule's: the loop puts each call the rule does not let run
unasked to the person (`{"name", "input", "runs", "title", "lines", ...}`: a call to a tool that
runs in bh-02's own process, `runs = "host"`, is put to the person however confined the runner; a
`"harness"` one only when the runner does not confine), and the extensions row each extension it
loads, each through `output.confirm`; the python row's `confined`, what the model is told, is the
rule's.

**The memory tool runs outside the jail and is never asked.** The memory plugin's `memory` tool
(`runs` `"memory"`) runs in bh-02's own process, not in the jail, and writes files there. That is
on purpose, and safe for one reason: the code that writes is bh-02's, not the model's, and
it writes only beneath `host.auto_memory`, the project's auto memory directory, through no link
(`host_paths.write_beneath`: a link or a second name the model planted there is refused, never
followed), and the jailed model can already write that directory without being asked (the jail's
`writes`, below), so asking would protect nothing, jailed or under `--no-jail`. It is also why
the tool is not run in the jail: a jailed program per save would be a whole process for a small
file write. Every other call that runs in bh-02's own process (`"host"`) is still asked, and a
tool takes the value only in a layer's row (an extension's tool is always `"jail"`). The rule
does not check that a tool keeps to that directory; keeping to it is the tool's and
`host_paths`' to prove, so a new tool never gets the value for convenience.
Its row depends on `runner` alone, so `/clear` (a new Python process) and a new ui leave it up,
and the rows that depend on it. It is a capability, bound by one row: two rows' answers could
not be combined, so it is not a broker. It runs in bh-02's own process, so only a layer
replaces it; an extension has no way to bind or reach it. It answers about code bh-02 is about
to hand to the runner, not about each effect a component yields (that is cordis's planned
policy seam, not this).

`runner:confined`'s mechanism, `BrigJail`, compiles a jail for each start from one policy.
The modules:
- `policy.py`: `Policy`, bh-02's own frozen intent (writable roots, write denies, read model and
  readable roots, masks, the environment allowlist and the variables set), and the pure functions
  that make it (`spec_for`, `allowlisted`, `link_directories`, `readable_roots`, `told_reads`,
  `git_author`). No brig.
- `mounts.py`: what a Linux jail does with mounts, as decisions on a `Policy` (`mountable`, `tripwired`,
  the notice). No brig. `facts.py`: what the host is (one walk of the links on the way
  to the interpreter, the git identity). No brig.
- `brig_spec.py`: `to_brig`, the one function from a `Policy` to brig's `FsPolicy`, `EnvPolicy`
  and `Stdio` (and the candidate environment), and `report_of`, brig's report as the runner's.
- `jail.py`: the shell (`BrigJail`, the launch, `_Jailed`). With `brig_spec.py`, the only modules
  that import brig, and they import only what `brig` exports.

`spec_for` is the policy, as a pure function:

- **writes**: the project root, a scratch directory of the jail's own (`TMPDIR`), and the
  project's auto memory directory (`host.auto_memory`, outside the project: the model keeps its
  memories there across sessions, and only the memory rows read it, through no link), except
  the composition's layer files (`host.paths`), every path the host imports code from that sits
  under a writable root (`sys.path` entries, the interpreter's prefix), the
  self-modification list (`SELF_MODIFYING`: `.git/hooks`, `.git/config`, `.claude`, shell rc files, editor
  settings, ...: what can run code outside the jail later) minus what `allow` names, and `deny`.
  `allow` defaults to the project's guidance files (CLAUDE.md, AGENTS.md), which editing is
  ordinary work; a name not on the list is a config error, since `write` is for other paths.
  An `allow` in a layer replaces the default, so name every file it should let through. Nor
  bh-02's configuration directories (`host.trusted`: `$XDG_CONFIG_HOME/bh-02` and
  `~/.config/bh-02`, as named and as resolved) where one is under a writable root, as when bh-02
  runs from the home directory: the host reads the models file and the person's startup file
  there and trusts them, so an input there could choose what every later
  session reads (a startup file made a link to a key the jail hides, which a session in another
  project would read on the host and hand to its model;
  `test_a_session_run_from_home_can_t_choose_what_a_later_session_reads_as_the_person_s`). On
  Linux it is held as any write deny there is (an existing directory bound read-only over
  itself, an absent one a placeholder, the directories above it pinned, a host change ending the
  jail). Not when the project is that directory or inside it: the deny would leave the project
  read-only, so bh-02 run in its own config lets the model write there, as in any project.
  Nor bh-02's own code (`host.code`: the directory of every package bh-02 runs, its own,
  cordis's, cordis_helpers's, bh_02_keys's, brig's, host_paths's and each installed plugin's, as installed, as
  named and as resolved, found by name with `importlib.util.find_spec`, which imports nothing)
  where one is under a writable root: bh-02 working on its own checkout (`uv run` in
  it, `uv tool install --editable`), or run from a home the checkout is in. bh-02 imports
  those modules in its own process (a plugin a layer names later, say), so an input that rewrote
  one, or wrote a module beside one, would choose code bh-02 runs
  (`test_a_jailed_input_can_t_write_bh_02_s_own_code_when_the_project_is_its_checkout`). By
  package, whatever `sys.path` holds: a package an import hook finds is on no `sys.path`, and a
  `src` directory that is the project itself is not denied as a host import path (the test runs
  there too). Held on Linux as any write deny there is. Not one the project is (bh-02 run in a
  package's own directory), which would leave the project read-only.
  Nor the interpreter bh-02 itself runs on, where its file lies under a writable root (a project
  opened at the home directory holds the uv-managed Python): the next bh-02 start on the host
  would run what an input wrote there, outside any jail. `host` holds the standard library and
  the venv's prefix, and with no venv the whole prefix; in a venv layout the base's binary is on
  neither, so `BrigJail` hands `spec_for` the files that `sys.executable` and
  `<sys.base_prefix>/bin/python3` lead to, every link followed, and one strictly under a writable
  root is denied (as for `host`: a root itself would leave the project read-only). The files, not
  the names that lead to them: bubblewrap's mount on a link lands on the file, so the file is what
  holds (measured: a write to the file and one through the link both fail, while the link's own
  entry can be renamed), and a deny on a link that dangles in the jail fails the launch
  (`test_the_interpreter_bh_02_runs_on_is_denied_where_an_input_could_write_it`, the compile of a
  planted venv layout, and in a real jail
  `test_a_linux_jail_refuses_an_input_that_writes_the_interpreter_bh_02_runs_on`: a write, a write
  through the link, a rename and a removal are refused). A mount on the file holds the file, not
  the links that lead to it, and **the directory that holds each link on the way to it is denied
  too** (the owner's rule, TASK-0127). The entry of a link in a writable directory can be renamed,
  and a Python of the input's own planted at its name: uv's `cpython-3.15-linux-x86_64-gnu`, the
  link to the versioned directory that a venv's `python` goes through, lies in
  `~/.local/share/uv/python`, and the next `uv run` on the host would execute what was planted
  there. So for every link from `sys.executable` (and from `<sys.base_prefix>/bin/python3`) to the
  interpreter's file, the directory that holds the link is denied whenever it lies strictly under
  a root the jail may write (generic: uv, pyenv, a venv's own `bin`). The decision is a pure
  function beside `spec_for`, `link_directories(links, writable)`, which takes the chain as the
  host found it; the shell, `facts.links_on_the_way`, only walks it, one path component at a time, so a
  link is found in the directory that physically holds it (a link reached through a link to a
  directory is that directory's). What it denies in the common layouts:
  - bh-02 run from its own checkout (`uv run bh-02`), the project the checkout: its `.venv/bin`
    holds the `python` link; it is bh-02's own code, which `sys.prefix` denied already, and uv's
    Python directory is not under the checkout. Nothing is new.
  - `uv tool install`, the project elsewhere: nothing, none of the chain is under it (the tool's
    venv under `~/.local/share/uv/tools` is denied as `sys.prefix` where a project reaches it).
  - A project that is the home directory (the checkout's or the tool's venv, and uv's Python,
    all under it): uv's Python directory, `~/.local/share/uv/python`, read-only to inputs (the
    versioned directory with it; a mount lands on the same files, so the interpreter still runs
    there), and the venv's `bin` where the venv is bh-02's own; everything else in the home
    directory stays writable (measured in a real jail: the worker ran on the uv Python, a file
    created in that directory failed with `Read-only file system`, one beside it was written).
  - A plain project with a `.venv` of its own on some other Python: the `.venv` is denied and so
    is the directory of each link from its `python` where it lies under a writable root (below,
    "A project's `.venv`").

  When the directory that holds a link is a writable root itself (the project is a venv's `bin`,
  or uv's Python directory), it is not denied, as `host`, `trusted` and `code` above are not: a
  root that is also a deny is a read-only project, and every write of the session would fail. The
  person opened the project there to let the model write it; what stays is that an input can rename
  that link, in that one directory. A directory below the root that holds a link is denied as any.
  The tests: `test_the_directory_of_each_link_on_the_way_to_the_interpreter_is_denied_where_it_is_writable`
  (the decision, the root and the roots it leaves out), the compile of a planted uv layout
  (`test_a_jail_denies_the_directory_of_each_link_from_the_interpreter_bh_02_runs_on_to_its_file`,
  with a project's own venv left alone) and, in a real jail,
  `test_a_linux_jail_refuses_an_input_that_changes_a_link_on_the_way_to_the_interpreter_bh_02_runs_on`
  (every link renamed, removed or replaced is refused).

  A started program's `writes()` names the roots its inputs may write (the
  python row reads nothing on the host whose way passes through one);
- **writes**, the project's `.venv`: see "A project's `.venv`" below;
- **reads**: everything except the credential paths under `$HOME` (`CREDENTIALS`: `.ssh`, `.aws`, ...) and
  what `host` names as `secrets`: the sessions' state directories, this run's
  (`$XDG_STATE_HOME/bh-02/sessions`) and the default one (`~/.local/state/bh-02/sessions`),
  where each session's `claude/` holds its Claude Code child's config and messaging peer token.
  A third, of a run with another `XDG_STATE_HOME`, is not known to this one and is not hidden;
- **network**: none, enforced: every start passes brig an `EgressPolicy` (empty until something is
  granted), so the jail has loopback only, a proxy on the host is its one route out and it
  refuses everything, and a program that ignores the proxy settings reaches nothing (the jail has
  no interface). brig sets the proxy variables itself, so a `runner.toml` or layer `env` naming
  `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` or `NO_PROXY` (either case) is refused (`allowlist.effective`).
  The program's own socket is the one way in or out otherwise. It is a channel brig
  reserves (`reserve_channels`, one named `program`), its endpoint is handed to the owner's command
  (`argv_for`) before anything starts, and the runner waits for it with brig's verified check
  (`await_channel_ready`: the listener must be in the jail's own PID namespace). brig binds the
  channel directory into the jail and removes it at the jail's end; no jail sees another's. The
  runner starts two programs, each with a jail of its own made from this one policy: the Python
  process (`python:tool`), and the extensions process (`extensions:process`), where the model's own
  plugins run;
- **env**: scrubbed to `env`. The person's standing list is `~/.config/bh-02/runner.toml`
  (`$XDG_CONFIG_HOME/bh-02/runner.toml`), `env = ["NAME", ...]` and nothing else (decision-0010;
  `allowlist.py`). The row reads it when it starts (`/restart runner` after an edit), through
  `host_paths.passes` as the models file is: a file in the project or reached through a link into it
  is not read and the jail's first `notice()` says where to put it (a narrower list, never a wider);
  one that can't be read or is malformed stops the row with a message saying what to fix. A layer's
  `config` that sets `env` replaces the file's names (and the baseline: a layer's list is the
  whole list) and the `notice()` says so; one that omits it takes baseline plus the file. The row
  refuses, at startup, a list (the file's or the layer's) that names a variable an endpoint's
  `key = { env = ... }` reads, naming the variable, the endpoint and both files. That comparison is
  here because this is where both values are visible without importing the models plugin: the
  `host` value carries `key_envs` (variable to the endpoints that read it) and `models_file`, which
  the command line fills from the default models file (`bh_02.bootstrap.models_keys`), a file in the
  project adding nothing. `--no-jail` (`runner:unconfined`) never reads the file. The model cannot
  write it: `host.trusted` is not writable in the jail.

Without the jail (`runner:unconfined`, `--no-jail`) none of this holds but the scrub of
`CLAUDE*` and `ANTHROPIC_*` (and tmux's, and the variables the models file names as key sources,
`key = { env = "NAME" }`): every axis is `unenforced`, so the `approval` rule asks
about every input and extension, its code shown, and one the person approves runs with their
permissions. **Every other variable of bh-02's environment reaches the program**, a secret no
endpoint names among them (`tests/test_runner_tmux.py` shows one passed, and the Claude token and a
named key not). The names come from the default models file, read at each start
(`unconfined._read_key_variables`) and only ever added to: a variable the file stops naming is still
in bh-02's environment. That is what `host.key_envs` carries too; the row reads the file itself
because `runner:unconfined` depends on no key. An input could also read the
environment of any process the person owns (bh-02's own, or the Claude Code child's), or
rewrite bh-02's config directory or its own code.

One policy, one platform for now. **Linux**: brig's bubblewrap jail, which reads by allowlist.
`allowlisted` names what is readable: `SYSTEM_READABLE` (`/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`,
`/etc`, those that exist), the interpreter (`sys.base_prefix`, `sys.prefix`, and every symlinked
directory on the way to the executable: a uv venv's `python` goes through `cpython-3.15-...`; brig
runs its supervisor, the jail's PID 1, under bh-02's own interpreter and refuses a policy that does
not mount it, `PolicyInterpreterUnreachable`), the directory of each absolute path the command
names (the program's own `worker.py`), bh-02's own code (`host.code`, read-only), and the roots it
may write. Everything else is not in the jail, the home directory included. A path outside every
root is not read-only there but absent: a write to it lands in the jail's own scratch and is gone
with it, and a masked directory is an empty one. **darwin**: brig has no jail type for it yet, so
`runner:confined` refuses to start a program there, saying so and naming `runner:unconfined`; before any start its report is `unenforced` throughout (so
`approval` never says confined) and its notice says the same (`tui:grades` shows it as a note)
(TASK-0196 is the seatbelt jail, on hold until a Mac can prove it).

**Placeholders.** bubblewrap holds a write-denied or masked path that doesn't exist with an empty
directory, which brig makes on the host (`.envrc/`, `.vscode/`, `.idea/`, `.claude/`, and in a
project that is not a repository `.git/`, held whole: `mountable` maps a deny under an absent parent
to that parent, or to the `.git` file of a worktree) and removes when the last jail holding it ends;
brig records them under its state directory (`BRIG_HOME`, `~/.brig`) with a lock, marks each as its
own, and a jail that starts after a crashed one removes what it left. bh-02 keeps none of that. So
you can't create an `.envrc` while a jail runs; `/release` stops what each owner runs, and with
it the hold, until the next input.

**The jail ends with bh-02.** bubblewrap runs with `--die-with-parent`: when bh-02 ends, however
it ends, the jail's namespace goes with it, a program in a session of its own included.

**The tripwire (Linux).** bubblewrap holds each denied or masked path with a mount on the host's
directory entry, and the kernel detaches that mount inside the jail when the host replaces the
entry (a `git config` renames a new `.git/config` over the old one; editors save by rename), renames
it away or removes it. From then on an input could write or read the path. bh-02 watches every path
the jail holds,
read off the mounts brig made (`Jail.mounts`, `mounts.tripwired`, `tripwire.Tripwire`: inotify,
armed once brig has made the jail): every read-only mount beneath a writable one, and every pin (a
directory brig binds writable over itself between a root and a deny, so the command can't rename
it; the host renaming one takes the mounts beneath it)
and, at the first such change, ends the jail with brig's `destroy_jail`; the next input's jail holds
the path again and the input says why (`ended()`). A program already running can get one write or
read in before it ends, so brig grades `fs_write` `best_effort` while the jail holds such a path
(and `fs_read` when it masks one that is there), and `approval` counts best-effort writes as
confined only with bh-02's own report axis `host_undo: tripwired` (`jail.HOST_UNDO`), which the
confined runner sets on each start that arms the tripwire and brig does not grade (`is_confined`).
`notice()` names the secrets held. A host change in the moments between bubblewrap mounting a path and the watch
being set is not seen.

**The grades** are brig's: each start's `report()` is `report_of(jail.report)` (`fs_read`,
`fs_write`, `network`, `env`, `channel_exclusivity`, lower case) and bh-02's `host_undo`
(`tripwired`) and `egress` (`proxied`: the start passed an egress policy, `jail.EGRESS`).
brig grades `network` `best_effort` whenever the jail sees any host root, and `violated` where it
sees a place hosts keep sockets; `approval` counts `best_effort` as confined only with
`egress: proxied`, and `violated` never. So a root (the project, a write root, the scratch or memory
directory) at or under `/tmp`, `/var/tmp`, `/run`, `/var/run`, `/dev/shm` or `$XDG_RUNTIME_DIR` is
refused at start (`policy.socket_refusal`), with why and what to do. Before anything starts, `report()` is `PLANNED`, no stronger than any start can
earn. `channel_exclusivity` is `violated` when the jail can write a host path that is not a declared
channel, which brig counts any writable root as (so for any project), or can see where the host
keeps sockets (`/run`, `/tmp` and the like); the status bar shows it `!`.

**Known gap**: darwin has no jail (above).

## A project's `.venv`

`jail.planned` asks `host_paths.project_venv` about `cwd/.venv` at every start, for every program
(the Python process and the extensions process alike), and does three things with the answer. The
host runs nothing of the `.venv` to get it.

- **The `.venv` cannot be written** whenever it is a directory, usable or not: creating, changing,
  renaming and removing inside it, and renaming it, fail. It is denied after `allow` is applied, and
  a `write` root beneath it is dropped (it would mount over the deny), so no row setting lifts it.
  An absent `.venv` is not denied, because brig holds an absent deny with a directory it makes,
  which would be a `.venv` nobody made; nor a `.venv` that is a link, which a mount cannot hold. So
  in a project with no `.venv` an input can make one, and a later start would run on it: jailed, it
  runs with no more than an input already has; under `--no-jail`, it runs on the host.
- **Its interpreter cannot be written** where it lies under a writable root: the interpreter's file,
  the Python installation it is in, and the directory of each link on the way to it, denied as
  bh-02's own interpreter's are. A link that sits directly in a root an input may write (the project
  root, say) is not held, as for bh-02's own: denying its directory would leave the project
  read-only.
- **A program whose command is the `.venv`'s interpreter reads the `.venv` and the installation**,
  by each name the way from `bin/python` reaches it (uv's `cpython-3.12-<platform>` is a link to the
  versioned directory), and nothing else of where those links are. Its command's own path is not
  read as other commands' are, where each link to a directory on the way would be shown whole. A
  program on another interpreter (bh-02's, the fallback) reads nothing more for a `.venv`.

`tests/test_runner_venv.py` holds the policy and, on Linux, the real jail.

### What brig's jail takes of a `.venv`

A trial on real jails (brig `v0.1.0`, bubblewrap 0.9.0, Ubuntu 24.04 on aarch64, a uv-managed
Python 3.12.16 under `/opt/uv-python`, outside the project), before the jail was taught about a
project's `.venv` (spec C13 of `intent/project-venv`). It was a throwaway script, run with

```
scripts/linux-jail-check --shell 'uv python install 3.12 && uv run --locked python /tmp/trial.py'
```

which made each `.venv` with a module in its `site-packages` and ran `<project>/.venv/bin/python -I`
under `create_bwrap_jail` with this `FsPolicy`: readable, the system tree and bh-02's interpreter
(as `jail.planned` names them), the `.venv`, the installation the interpreter's file is in, and each
link to a directory on the way from `.venv/bin/python` (uv's
`cpython-3.12-linux-aarch64-gnu`); writable, the project and a scratch directory; `write_denies`,
the `.venv`.

| Case | brig and the jail |
|---|---|
| `uv venv` | Taken. The interpreter starts with `sys.prefix` the `.venv` and imports from it. Creating, changing, renaming and removing inside `.venv` fail (`Read-only file system`), renaming `.venv` fails (`Device or resource busy`), writing beside it works. |
| The same with the link to the installation's directory left out, or with the `.venv` alone | The jail is made and the program never starts: the path the venv's `python` leads to is not in it. |
| `lib64` (`.venv/lib64 -> lib`, made by both `uv venv` and `python -m venv`) | Taken when the policy does not name it: it is inside the `.venv`, and a write through it fails. |
| `.venv/lib64` or `.venv/bin/python` named in the policy | Refused: `PolicyPathThroughLink`, a path reached through a link inside a writable root. So the policy names no link that lies in a writable root; such a link is in the jail already, with the tree that holds it. |
| The installation and a link to it planted under the project (`project/py/cpython-3.12 -> cpython-3.12.0`) | Taken when the link is not named and the installation is: writes to both, and to the directory holding the link, can be denied. Naming the link is refused, as above. |
| An interpreter reached through a link to a file that is not the last step (`.venv/bin/python -> ~/.local/bin/python3.12 -> the installation`, what `python3.12 -m venv` makes when that `python3.12` is uv's link on `PATH`) | **Not usable.** With only the links to directories, the file is not in the jail. With the link's own entry named, bubblewrap puts a copy of the file there, not a link, and Python finds no standard library ("Could not find platform independent libraries"). Only naming the directory that holds the link (`~/.local/bin`) works, and it shows the jail everything else in that directory. |
| `.venv` as a `write` root, with the deny on it (alone, or beside the project) | Taken. The deny holds: nothing in `.venv` can be changed. |

So the policy never names a link that lies under a writable root. One layout cannot be run within
those bounds, the file link that is not the last step (where its directory is not one the jail reads
anyway, as `/usr/bin` is): a start on that `.venv` fails, and the python row's falls back to bh-02's
interpreter. Admitting the link's directory would run it and widen what the jail reads.

Not tried: a host `uv sync` that rebuilds `.venv` under a running jail, and any architecture but
aarch64.
