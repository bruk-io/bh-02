# The python tool

The tool bh-02 ships is `python(code)`, and it carries code. This is CodeAct: the model acts by
writing Python, and only what that Python prints reaches the model. The python row registers it
with `tools`, beside whatever tools other rows register, and tells the model about it in a
section of the system prompt. To the model the tool is a
Python REPL of its own that persists for the run.

## What an input can do

Each call is an input to one Python process, the one the runner started. It is plain Python, not
IPython, and nothing of bh-02's is in its namespace but `tools` (below). An input:

- reads and edits files with `open` or `pathlib`;
- runs programs (`git`, a test runner, `python`) with `subprocess`, in the project directory;
- keeps what it defines: variables, functions and imports stay for later inputs.

The model is told to work in Python rather than through a shell, to capture a program's output
(output that isn't captured never reaches it), to give a program a timeout, and to reuse what
the REPL holds before computing it again.

## Which Python it runs on

The process runs on the project's own Python when the project has a `.venv` at its root that bh-02
can use: `sys.prefix` is that `.venv`, what is installed there imports, and the project's root is
last on the import path, so the project's modules and packages import too and none shadows the
standard library or an installed package. A `src/` layout imports when the project is installed in
its `.venv` (`uv sync`). Otherwise the process runs on bh-02's own Python, with its import path,
which holds nothing of the project's. The choice is made again at each start.

bh-02 does not use a `.venv` whose Python is older than 3.12, whose interpreter leads to no file or
to something that is no Python installation, that is itself a link, or whose installation is one a
jail must not read (the home directory, a credential, bh-02's state) or the project itself. Only the
root's `.venv` counts: not `VIRTUAL_ENV`, an activated environment, or one in a parent directory.
When a worker will not start on a `.venv` that looked usable, one is started on bh-02's Python. bh-02
never creates a `.venv` and never changes one.

The first output of every start says which Python it is, by path and version, and why it is not the
project's when it is not:

```text
(inputs run on the project's .venv, Python 3.12.11 at /work/app/.venv/bin/python; the person adds a dependency with `uv add` outside the jail, then `/restart python`)
(there is no .venv at the project's root, so inputs run on bh-02's own Python 3.15.0 at /opt/bh-02/.venv/bin/python)
```

Dependencies are yours to add: run `uv add` outside bh-02's jail, then `/restart python`. An edit
does not reload a module an input has imported. A program of the project's environment is run as
`sys.executable -m NAME`, since bh-02 changes no environment variable and the `.venv`'s commands are
not on `PATH`.

**Without a jail** (`--no-jail`), a `.venv`'s interpreter, its `.pth` files and any `sitecustomize`
run as the process starts, with your permissions, before you are asked about anything. A repository
you cloned can ship a `.venv`: look before you run bh-02 in it unjailed. What the jail keeps of a
`.venv` is under [The jail and approval](jail-and-approval.md#the-projects-venv).

## What comes back

What comes back is what the input printed, and the value of its last expression (a large one is
cut). A traceback names each line as `<input N>`, so the model sees the line that failed, even in
a function it defined inputs ago.

**Cleaned first.** ANSI escape codes are removed, a line redrawn with carriage returns (a
progress bar) is its last state, and four or more identical lines that are not blank become one
line and a count of the rest. This can lose:

- colour that was the only mark of a failure;
- what a redraw replaced: earlier states, the longer tail of a line a shorter redraw only partly
  overwrote, and text before a lone carriage return you printed (`\r\n` is just a line end);
- escape codes you meant to read (print `repr(text)` to see them);
- the repeated lines themselves, in a file or data you printed: only their number is told.

**stdout and stderr are kept apart.** With text on only one of them, the input reads as that
text alone. With text on both, it reads `stdout:` and its text, then `stderr:` and its text, so
how the two were interleaved is lost.

**Then capped.** stdout and stderr share 20,000 characters: stderr is sure of 6,000 and stdout of
14,000, and either is given what the other leaves. The error (a traceback) has 20,000 of its own.
A longer one keeps its start and its end, three tenths and seven tenths of its share (the start
gives way where the last line needs more, so that line is not cut if it fits). The whole, as it
was printed and before cleaning, is saved to a file the cut names, one for each stream. An output
short enough not to be cut is saved nowhere, so what cleaning removed from it is gone.

## bh-02's other tools, from an input

Every other tool bh-02 offers the model (a layer row's, an extension's) is also a function in the
namespace: `tools.NAME(arg=...)`. A call goes back to bh-02 and runs as the model's own call to
that tool would: put to the approval rule (and so to you, when it is unjailed or runs in bh-02's
own process), run by the tool, then given to `asides`, whose asides reach the model with the
result of the input that made the call. It returns the tool's result as text, and raises `tools.Error`
when the call did not run or failed. `help(tools.NAME)` shows what one takes. Each input is
sent the tools as they are, and the first input that sees a change says so before its output, so
a tool added mid-conversation can be called from code at once, even where the model's own list
of tools stays as the conversation began (TASK-0057's `fixed` providers). The namespace is a
view of the registry, never where a tool is registered.

A function the model defines in an input, a function a startup file defines and a registered tool differ in what holds them:

| | A function defined in an input | A function a startup file defines | A registered tool |
|---|---|---|---|
| Where it lives | the Python process's namespace | the Python process's namespace, put there by its startup file | `tools`, the registry a row (or an extension) registers into |
| How long | until the process ends (`/clear`, a restart, a resume) | as long as its startup file: a new REPL runs the file again (with `--no-jail`, once the model runs it) | as long as its row: an extension's lasts as long as its file, across sessions |
| Who can call it | later inputs | later inputs | the model directly, and inputs as `tools.NAME(...)` |
| Asked about, told asides | no: the input that calls it was | no: the input that calls it was | each call, as any tool call |
| Where it runs | in the Python process | in the Python process, with an input's limits | where its row says: an extension's in the extensions process, a layer row's in bh-02 |

A function worth keeping between sessions goes in the project's startup file, where a new REPL
tells the model of it; a capability the model should have as a tool, or that should run
outside the Python process, is an extension's tool.

## How long the namespace lasts

The namespace lasts the run. A `/model` switch and `/compact` keep it. `/compact` also tells the
model what the namespace holds, read from the Python process as it runs: each public name with its
type and size, or a function's parameters (a default shows as `...`), never a value. The list goes under the summary request
and into the new conversation's first message, worded as what was held when it was compacted
(the startup files' functions are left out; they were told at startup). A new Python process starts
empty: at launch and on a resume, after `/clear`, `/release` or a restart of the python row
(`/restart python`, or a new runner), and when the last one died or its jail ended. After one that
was released, died or ended with its jail, the first input in the new one is told its variables
are gone, and why when it knows, and which names the old one held. After a restart of the row it
is told which names are gone too: the `held-names` row keeps them across it. After `/clear` or a
resume it is told nothing. The transcript is the record; the namespace is a cache.

Each input's output starts with one line saying what that input did to the namespace, when it did
something: `(namespace: + hits (list, 42 items); ~ config (dict, 7 keys); - tmp)`, for names added,
rebound or changed, and removed. It compares the names' descriptions (type and size, never a value),
so a built-in container that grew shows, and other changes made in place do not. It is capped at
about 600 characters, the rest counted.

`Ctrl+C` interrupts the running input, and the namespace survives it.

## Startup files

A new Python process can run setup code before the first input, when it is jailed:

1. yours: `~/.config/bh-02/startup.py` (`$XDG_CONFIG_HOME/bh-02/startup.py` when that is set), for
   functions you want in every project;
2. the project's: `.bh-02/startup.py`, the only one the model is told it may edit.

The first input is told what each made for the model, or its traceback, and which of its functions miss the docstring convention or the types ([below](#checking-the-docstrings-and-types)). One failing doesn't stop
the other. Without the jail they don't run unasked: the model is told to run them as inputs, which
you are asked about like any other, and nothing is listed.

### Startup functions

The model is told of a startup file's public functions: the functions and classes the file defines
under a name with no leading underscore. When the file sets `__all__`, exactly the callables it
names instead, imported ones included. An import is not a function the file defines, and a name
with a leading underscore works but is not told; nothing is marked, so the file runs unchanged
outside bh-02. The first input is told each by name and parameters, in the order the file made
them. A default shows as `...`, and annotations and return types are left out (`help(name)` shows
them), so telling a function never runs a value's `repr`:

```text
(.bh-02/startup.py ran first: functions run_tests(path=..., *, quiet=...), changed())
```

That costs the model context in every session, so it is bounded: the first 600 characters of
signatures across your file and the project's, in the order they run, then the rest by name only,
so nothing is left out:

```text
(.bh-02/startup.py ran next: functions fast(x); by name only: slow, slower)
```

A file that tells none says `no public functions`. Keep public only what is worth telling every
session, with a short signature. The docstring and the source cost nothing until the model asks:
`help(name)` shows a function's docstring, `inspect.getsource(name)` its source. The model is told
the docstring convention for the file it writes: a summary line; what the signature doesn't say, in
the project's own field style (Google's when it has none), never the types again; then examples in
reST, a doctest block (`>>>` calls with their output) when the output is fixed, a `::` block when it
isn't. Control and format characters are stripped from a signature, one over 160 characters is cut
there, and one that can't be read is `name(...)`, as an `Enum` class, an exception class with no
`__init__` of its own and a `functools.partial` are; a name that is not an identifier is left out.

The model is told this once, at startup: a new REPL runs the files and tells them again, a function
the model defines in a later input is not announced, and after `/compact` the signatures live only
in the model's summary. A file that still marks its functions with the old decorator fails at start
with a `NameError`, reported on the startup line as any failing file is.

bh-02 reads your file itself and sends its text in, since a Linux jail has no home directory in
it. So whatever your file holds, the model can read. The project's file is read inside the jail.

### Checking the docstrings and types

A tool, not the model, says whether a told function follows the convention above, and whether the
file type-checks. At every REPL start, after a startup file runs, three checks run on it inside the
jail, as programs under bh-02's own interpreter, over the file's text (yours is the text bh-02 handed
in; the jail can't read the file). None runs any of the file's code.

- **ruff**, with bh-02's flags only, so no ruff configuration the project holds (which the model can
  write) loosens it: a docstring on each public function and class (`D101`, `D103`), a summary line
  (`D205`, `D415`) and none empty (`D419`).
- **bh-02's example rule**, for what ruff has no rule for: an example in the docstring (a doctest
  block or a `::` literal block, code `example`), and doctest blocks that parse and have a blank
  line before them (code `doctest`). The blank line after one can't be checked: `doctest` reads
  everything up to it as the expected output.
- **mypy `--strict`**, with bh-02's flags only and no configuration file (`--config-file=`: a
  project's can name plugins, which mypy imports, and the model writes it): every told function is
  annotated (`no-untyped-def`) and the file type-checks, since a signature is what the model reads
  and calls by. The codes are mypy's (`operator`, `return-value`, `import-not-found`, ...).

The startup line then names each told function that misses and the codes it breaks, never a tool's
message, which would quote the file. What mypy finds in the file outside the told functions (an
import it can't find, a statement, a private function) comes last, as `elsewhere in the file`:

```text
(.bh-02/startup.py ran first: functions run_tests(path=..., *, quiet=...), changed(). .bh-02/startup.py findings: run_tests D415, example, no-untyped-def; changed doctest; elsewhere in the file: import-not-found)
```

A file with no findings adds nothing. A finding is advice: it never stops a file running or hides a
function, and a docstring finding on a function that is not told (a private one, a method) is not in
it. A check that could not run is said so (`docstrings and types could not be checked`). The model
sees the detail by running the tool in an input, which its prompt tells it how to do; your file's
findings are yours, since the model can't edit it. Ruff calls a name with a leading underscore
private even when `__all__` names it, so there such a function misses `example` alone.

**What mypy searches.** The checks are bh-02's: ruff and mypy run under bh-02's interpreter, which a
`.venv` need not have either of. With no `.venv`, the REPL is `python -I` on that same interpreter,
so it imports from bh-02's own environment and nothing in the project: not the working directory,
not the startup file's directory. On a `.venv`, mypy is given `--python-executable` with the
`.venv`'s interpreter, so what the project has installed is found. It does not search the project's
root, which the REPL's path ends with: an import of a module there that is not installed in the
`.venv` works and is still an `import-not-found`, as an editable install through an import hook may
be. mypy runs with `-I` over a copy of the file's text alone in a directory of its own (under the jail's scratch directory, removed after), with no `MYPY*` variable in
its environment (a startup file runs in the Python process and could set `MYPYPATH` or
`MYPY_CACHE_DIR`). So a module beside the startup file is an `import-not-found`, as the REPL can't
import it either; and with no `.venv` a package bh-02 depends on is found. A startup file that
imports what the Python it runs on lacks fails as any other, under the line that names that Python:
bh-02 adds nothing of its own to a `.venv`'s path, so a file of yours that used one of bh-02's
packages fails in a project whose `.venv` has not got it. A `sys.path.insert` in
the file is invisible to mypy: mark such an import `# type: ignore[import-not-found]`. A package that
is installed but ships no types is an `import-untyped`, which `--strict` counts.

**A name the REPL provides** (`tools`, or a function an earlier startup file defined) is not in the
file mypy sees, so the file declares it with a bare annotation, plain Python that runs anywhere:

```python
from typing import Any

tools: Any  # binds nothing when the file runs, so the REPL's `tools` stays


def say(text: str) -> str:
    """Send TEXT through the echo tool."""
    return str(tools.echo(text=text))
```

**The cache.** mypy's cache makes the check cheap: measured in a real bubblewrap jail on today's
uncompiled mypy 2.4.0-dev, a first input that runs one startup file takes 3.3 s with no cache and
0.3 s with one (a file that imports a big typed library, textual, takes 13 s cold). A jail's scratch
directory is new at every start and the only place besides the project it can write is the model's
memory, so the cache is the project's: `.bh-02/mypy_cache` (the python row's `mypy_cache`, from the
root, or absolute). mypy puts a `.gitignore` of `*` in it, so git ignores it without a line in the
project's own; `.mypy_cache`, the project's own mypy's, is left alone. A cache mypy can't use (one
damaged, a project it can't write) makes the check cold, not absent; delete the directory if it keeps
doing that.

With `--no-jail` nothing runs unasked, so none of the checks does: the model is given the commands
below to run as inputs of its own after it writes a function.

The same checks run without a session or a model, for you, a pre-commit hook and CI. ruff's line
is bh-02's flags to ruff's own command (pin the ruff version CI installs: the codes are its
rules), and so is mypy's (pin its version too: bh-02 uses a pre-release of mypy 2.4, until it is
released). The example rule is a bh-02 command, [`bh-02
check-examples`](../reference/command-line.md#bh-02-check-examples). Each exits 1 on a finding:

```sh
ruff check --isolated --no-fix --select D101,D103,D205,D415,D419 .bh-02/startup.py
bh-02 check-examples .bh-02/startup.py
mypy --strict --config-file= .bh-02/startup.py
```

mypy run in the project also searches the working directory and the file's own, which the REPL
does not: a startup file that imports a module beside it passes there and is an `import-not-found`
at a REPL start, which is the one that matters.

A pre-commit hook (`.pre-commit-config.yaml`), which passes the changed startup files to all three:

```yaml
repos:
  - repo: local
    hooks:
      - id: startup-ruff
        name: startup file docstrings (ruff)
        entry: ruff check --isolated --no-fix --select D101,D103,D205,D415,D419
        language: system
        files: (^|/)startup\.py$
      - id: startup-examples
        name: startup file docstring examples (bh-02)
        entry: bh-02 check-examples
        language: system
        files: (^|/)startup\.py$
      - id: startup-mypy
        name: startup file types (mypy)
        entry: mypy --strict --config-file=
        language: system
        files: (^|/)startup\.py$
```

A CI step (GitHub Actions) with the same three lines:

```yaml
- name: Startup file docstrings and types
  run: |
    ruff check --isolated --no-fix --select D101,D103,D205,D415,D419 .bh-02/startup.py
    bh-02 check-examples .bh-02/startup.py
    mypy --strict --config-file= .bh-02/startup.py
```

Ruff checks every docstring in the file, a private function's and a method's too, where the
session's check names only the told functions. `ruff`, `mypy` and `bh-02` have to be on the `PATH`
of the hook or the job; with `uv tool install ./bh-02/app` bh-02 is, and `uvx ruff` or `pipx run
ruff` runs ruff.

## What an input touched

The Python process hears each file an input's own code opens under the project, with an audit
hook. The tool answers each call with that list (its `touched()`), and the loop hands it to the rows that add asides,
which is how a subdirectory's `CLAUDE.md` arrives when the model first opens a file there. Files a
program the input runs opens are not heard, since that happens in another process.

## The process itself

The Python process is `worker.py`, run as `python -I worker.py SOCKET` inside the jail, `python`
being the project's `.venv`'s or bh-02's ([above](#which-python-it-runs-on)). It runs on Python 3.12
or newer. It uses
the standard library only, so nothing of bh-02's own crosses into the jail with it. Its one
channel is a Unix socket that carries an input in and its output back. The `python` row
(`python:tool`) is bh-02's end of it: it starts the process through the runner, sends each input,
starts a new process when the last one died, and stops its own process on `/release`. It binds
no key: it reaches the loop through `tools` and the model through `system`.

The python plugin's README has the details: [python-cordis-plugin](../reference/plugins/python.md).
