"""The `python(code)` tool, what the model is told about it, and how a call is put to the person.

CodeAct (Wang et al., arXiv:2402.01030), done as one tool over the provider's standard tool
calling, and it carries code; the python row registers it with `tools`, beside whatever tools
other rows register, and adds what the model is told about it as a `system` section of its own.
To the model the tool is a Python REPL of its own that persists (the Python process): each call is one
input to it, plain Python that reads and writes files with `open` or `pathlib` and runs programs
with `subprocess`, and the jail decides what it may touch.

What the model is told follows the jail (`confined`): a confined REPL is contained, so its
inputs run without asking; an unconfined one can do anything the person can, so the loop shows
each input to the person and runs it only on a yes.
"""

import shlex
from collections.abc import Mapping, Sequence
from sys import executable
from typing import Any

from python_cordis_plugin import startup_check
from python_cordis_plugin.startup_check import MYPY_FLAGS, RUFF_FLAGS

__all__ = ["PYTHON", "instructions_for", "shown_call"]

PYTHON: Mapping[str, Any] = {
    "name": "python",
    "description": (
        "Your own Python REPL, which persists: `code` runs as if typed at its prompt, in the "
        "project directory, and variables, imports and functions stay for later calls. Work in "
        "Python, not through a shell: read, search and edit files with pathlib and re, keep what "
        "you find in variables, and do several steps in one input. Run programs (tests, git, "
        "builds) with subprocess.run([...], capture_output=True, text=True, timeout=...) and work "
        "with what they print. print() what you want to see; a last expression is shown too."
    ),
    "parameters": {
        "type": "object",
        "properties": {"code": {"type": "string", "description": "The Python to run."}},
        "required": ["code"],
    },
}

_REPL = (
    "The `python` tool is a Python REPL of your own, the CodeAct tool bh-02 ships with. "
    "Each call sends it `code`, as if you typed it at the prompt, and you get back what it "
    "printed. It is one process, whose working directory is the project, and it persists for "
    "this run of bh-02: the variables, imports and functions an input defines are there for "
    "every later one, in later replies too, and across a /model switch or a /compact. It "
    "starts empty when bh-02 starts (a resumed session too: the conversation comes back, the "
    "variables do not), after /clear, and if the process dies (the next input says so): then "
    "define again what you need rather than assume it."
)
_EXAMPLE = """    import re, subprocess
    from pathlib import Path
    files = subprocess.run(["git", "ls-files", "*.py"], capture_output=True, text=True).stdout.split()
    uses = [(f, n, line.strip()) for f in files
            for n, line in enumerate(Path(f).read_text().splitlines(), 1)
            if re.search(r"\\bretries\\b", line)]
    print(len(uses), "lines in", len({f for f, _, _ in uses}), "files"); print(*uses[:20], sep="\\n")

and a later input, with `uses` still there, edits one of those files:

    p = Path(uses[0][0])
    text = p.read_text()
    assert text.count("retries = 3") == 1, text.count("retries = 3")
    p.write_text(text.replace("retries = 3", "retries = 5"))"""
_TOLD = (
    "A startup file's public functions are told to you, by signature, when a REPL starts: the "
    "functions and classes it defines under a name with no leading underscore, or exactly the "
    "callables its `__all__` names, imported ones too. Each costs its signature in context in every "
    "session, and past 600 characters of signatures you are told names only: keep public only what "
    "is worth that, with a short signature. A function left out (a leading underscore, or not in "
    "`__all__`) works all the same, untold. `help(name)` (its docstring) and `inspect.getsource(name)` "
    "(its source) cost nothing until you ask."
)
_DOCSTRINGS = (
    "A startup function's docstring should have a summary line; then what its signature doesn't "
    "say, in the project's own field style (Google's when it has none), never the types again; then "
    "examples in reST: a doctest block (`>>>` calls with their output, a blank line before and "
    "after) when the output is fixed, a `::` block when it isn't."
)
_TYPED = (
    "A startup file that uses a name the REPL provides, such as `tools`, declares it with a bare "
    "annotation (`tools: Any`): that binds nothing, so the REPL's stays, and mypy is satisfied."
)
_CHECKED = (
    "When a REPL starts, the startup files are checked in the jail: each told function for a docstring "
    "with a summary line and an example, and the file for types, strictly (`mypy --strict`: annotate "
    "every function). The startup line names each function that misses with the codes it breaks, ruff's "
    "(D101, D103, D205, D415, D419), bh-02's `example` and `doctest`, or mypy's (`no-untyped-def`, "
    "`operator`, `import-not-found`); `elsewhere in the file` is what no told function holds, an import "
    "say. A finding stops and hides nothing. For the detail run the tool in an input"
)
_CHECK_BY_HAND = (
    "Nothing checks a startup file here unasked: after you write a function in one, check its "
    "docstring and its types with these, as inputs of your own"
)


def _tools(venv: str) -> str:
    """The commands that check a startup file, as an input runs them, after what says what runs
    them. With no `.venv` (`venv` ""), `python` is `sys.executable`, bh-02's own. On a `.venv`,
    which need have neither ruff nor mypy, they name bh-02's interpreter and the check's program by
    path, and mypy is pointed at the `.venv`'s interpreter for the file's imports."""
    python, run, types = "python", "python -m python_cordis_plugin.startup_check", ""
    said = " (`python` is `sys.executable`)"
    if venv:
        python = f"{shlex.quote(executable)} -I"
        run = f"{python} {shlex.quote(str(startup_check.__file__))}"
        types = f" --python-executable={shlex.quote(venv)}"
        said = ""
    return (
        f"{said}: `{python} -m ruff check {' '.join(RUFF_FLAGS)} FILE` (ruff's codes), "
        f"`{run} FILE` (`example` and `doctest`) and "
        f"`{python} -m mypy {' '.join(MYPY_FLAGS)}{types} FILE` (the types)"
    )


_USE = (
    "How to use it:",
    "- Work in Python, not through a shell: an input that only runs cat, grep, sed or ls "
    "through subprocess and prints that leaves the REPL unused. "
    "Read a file with Path(p).read_text(), list files with Path(d).rglob('*.py') (or `git "
    "ls-files`), search with re over the lines, and edit by "
    "replacing text you checked occurs once. Do several steps in one input, and keep what they "
    "found in variables. One input finds every line that names `retries`:",
    "",
    _EXAMPLE,
    "",
    "- Before you search, read or run something again, use what the REPL already holds.",
    "- Build up state: define a function once (one that runs the tests and prints only the "
    "failures, say) and call it later. A variable holds what was read, not the file: read a "
    "file again after you change it. A line before an input's output says what it added (+), "
    "rebound (~) or removed (-).",
    "- It is plain Python, not IPython or a notebook: no `!command` or `%magic`, and no "
    "top-level `await` (use asyncio.run). os.chdir() moves every later input too, so prefer "
    "paths (and subprocess's cwd=).",
    "- print() what you need to see; an input's last expression is shown too, its "
    "repr cut with ... where it is large (print shows it whole). Output over "
    "20,000 characters keeps its start and its end, and is saved whole to a "
    "file the cut names: print what matters, and read the file for the middle.",
    "- Run the programs Python can't replace (tests, git, a build) with subprocess.run([...], "
    "capture_output=True, text=True, timeout=...). A program's own output (os.system, a subprocess not "
    "captured) never reaches you, and an input runs until it ends, so give anything slow a "
    "timeout.",
    "- The person adds dependencies. An edit doesn't reload an imported module. Run the "
    "project's programs as `sys.executable -m NAME`.",
    "- There is no stdin (input() fails). An input that raises answers with its traceback, each "
    "frame with its source line and the input it is in (`<input 3>`, the REPL's third): "
    "fix the code. The person can interrupt a running input (KeyboardInterrupt); what the "
    "REPL holds stays as it was.",
    "- Calls in one message run in order. The person sees each input and output: say what a "
    "result means, don't repeat it.",
    "- Three kinds of function are here, and they are different things. Your own: what an input "
    "defines, plain Python in this REPL, gone when the REPL ends. The startup files': what a "
    "startup file defines, also plain Python in this REPL; it runs as your own code does, with the "
    "same limits, and is kept in its file rather than only in the REPL. Tools: bh-02's own, "
    "`tools.NAME(arg=...)`; a call leaves the REPL and is run by bh-02, exactly as your own call to "
    "that tool would be (asked about when that call would be, with bh-02's asides), so a tool can "
    "do what your code can't, such as start a sub-agent. A tool call returns its result as text, "
    "and raises tools.Error when it did not run or failed. `tools` lists them, help(tools.NAME) "
    "shows what one takes, and an aside before an input's output says when they change. Don't "
    "bind `tools` yourself.",
)


def shown_call(input: Mapping[str, Any]) -> dict[str, Any]:
    """How a call is put to the person (CONTRACTS.md: tools, `show`): the code it runs, whole,
    highlighted as Python; nobody approves code unseen."""
    return {
        "title": "Run this python code?",
        "lines": str(input.get("code") or "").strip("\n").splitlines(),
        "language": "python",
    }


def instructions_for(
    confined: bool,
    startup: Sequence[str] = (".bh-02/startup.py",),
    reads: Sequence[str] = (),
    *,
    theirs: Sequence[str] = (),
    elsewhere: Sequence[str] = (),
    venv: str = "",
) -> str:
    """What the model is told about acting in code: the python tool, its REPL and how long that
    lasts, the startup files (`startup`, the project's, which are the model's to write; `theirs`,
    the person's own, which run before them and are not), how to use it, and where its code
    runs. `reads`, the trees the jail lets code read when it reads by allowlist (a Linux jail), is
    said plainly, so the model spends no steps on reads that can't succeed, and so is how to see
    a function of the person's, whose file is usually not among them. `elsewhere`, the directories
    outside the project the jail lets code write (a row's, such as the project's auto memory),
    is named with the project, so the model knows its code can write there too. `venv`, the
    interpreter of the project's `.venv` when the REPL runs on it, is what the commands that check
    a startup file are written for (`_tools`)."""
    writes = " and ".join(["the project directory", *elsewhere])
    where = (
        f"Your code runs in a jail: it can write only inside {writes}, cannot reach "
        "the network, and cannot read credentials. Inside the project it also cannot write what "
        "could run code later (.git/hooks, .git/config, .claude, shell rc files) or bh-02's own "
        "files, so `git init` fails there; ask the person instead. Inputs run without asking."
        if confined
        else "Your code runs unjailed, with the person's own permissions: each input is shown to "
        "the person and runs only if they approve it, so keep inputs small and say what they do."
    )
    if reads:
        where += (
            f" The jail your code runs in reads only these trees: {', '.join(reads)}. Nothing else can be "
            "read in it, the person's home directory included (at most the paths to an "
            "interpreter and to bh-02's own code installed under it): no ~/.gitconfig, ~/.ssh, "
            "dotfiles or caches, so don't look for files outside these. git commits carry the "
            "person's name and email when git on their machine knows them."
        )
        if confined and theirs:
            where += (
                " The person's startup file runs in the REPL even where your code finds no such "
                "file (bh-02 reads it for the REPL): inspect.getsource(NAME) shows the source of "
                "one of its functions, NAME as the startup line lists it."
            )
    keep = _keep(confined, (startup,) if isinstance(startup, str) else startup, theirs, venv)
    return "\n".join([f"{_REPL} {keep}".rstrip(), "", *_USE, "", where])


def _keep(confined: bool, startup: Sequence[str], theirs: Sequence[str], venv: str) -> str:
    """What the model is told of the startup files: the project's (`startup`) are its own to
    write and grow; the person's (`theirs`), which come first, are theirs and not its to edit.
    Confined, the files run when the REPL starts, and it is told which of their functions are told
    to it and what they cost (once: the prompt is fixed for a conversation, the signatures arrive
    with the first input's output), and that their docstrings and types are checked then, with how to
    see a finding's detail; unconfined nothing is listed or checked, so none of that is said, and it is
    given the commands to check the file it writes. The docstring convention, and how the file
    declares a name the REPL provides, are said of the project's file, the model's to write, either
    way."""
    runs = (
        "a new REPL runs it before your first input."
        if confined
        else "when it is there, a new REPL says so, and you run it as an input of your own (here "
        "every input is put to the person, so it does not run unasked)."
    )
    said = []
    if startup:
        said.append(
            f"Functions worth having in every session go in {' and '.join(startup)}, the project's "
            f"startup file, which you can write and grow: {runs}"
        )
    if theirs and startup:
        said.append(
            "Only the project's startup file is yours to edit: the person may keep functions of "
            f"their own in {' and '.join(theirs)}, which comes before it, and that file is theirs."
        )
    elif theirs:
        said.append(
            f"The person may keep functions of their own in {' and '.join(theirs)}: {runs} That file "
            "is theirs, not yours to edit."
        )
    if confined and said:
        said.append(_TOLD)
    if startup:
        said.extend((_DOCSTRINGS, _TYPED))
    if confined and said:
        said.append(f"{_CHECKED}{_tools(venv)}.")
    elif startup:
        said.append(f"{_CHECK_BY_HAND}{_tools(venv)}. Each exits 1 on a finding.")
    return " ".join(said)
