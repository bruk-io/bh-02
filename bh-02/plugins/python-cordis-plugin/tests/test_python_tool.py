"""A real worker process, started unjailed: persistence, interrupt, restart, stop, and failures
that come back as the input's text."""

import asyncio
import dataclasses
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from bh_02_keys import ACCESS, APPROVAL, CARRIED, RUNNER, SYSTEM, TOOLS, TRANSCRIPT
from cordis import Context, Fiber, Runtime, component
from python_cordis_plugin import (
    PYTHON,
    Access,
    Calls,
    PythonProcess,
    PythonProcessConfig,
    instructions_for,
    names,
    shown_call,
    tool,
    worker_argv,
)
from runner_cordis_plugin import UNENFORCED, Approval, Mechanism, Runner, Unjailed


def _process(
    mechanism: Mechanism | Runner,
    config: PythonProcessConfig,
    access: Access | None = None,
    tools: Calls | None = None,
) -> PythonProcess:
    """The python tool's process as the python row builds it: started by a runner over
    `mechanism`, its inputs confined as the approval rule says of that runner."""
    runner = mechanism if isinstance(mechanism, Runner) else Runner(mechanism)
    if cache := os.environ.get(
        "BH_TEST_MYPY_CACHE"
    ):  # conftest: one mypy cache for the run, warm after the first
        config = dataclasses.replace(config, mypy_cache=cache)
    return PythonProcess(runner, config, access, rule=Approval(runner), tools=tools)


# The real worker, run by path as `worker_argv` runs it, with `accept` held back until the file named
# last appears (for a minute at most, so a host killed mid-test leaves nothing waiting for ever).
_ACCEPT_HELD = """
import pathlib, runpy, socket, sys, time
release = pathlib.Path(sys.argv.pop())
accept = socket.socket.accept
def held(self):
    deadline = time.monotonic() + 60
    while not release.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    socket.socket.accept = accept
    return accept(self)
socket.socket.accept = held
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


async def test_a_dial_straight_after_readiness_is_not_refused_while_the_worker_has_yet_to_accept(
    tmp_path: Path,
) -> None:
    """The runner's readiness probe sits unaccepted in the worker's backlog when the host dials, as
    it does when the worker is held up between `listen` and `accept` (a loaded machine): the dial
    waits its turn, and is served. A backlog of one refuses it on darwin (the person would read "the
    REPL could not be started again"); the timeout is for a platform that makes the dial wait instead."""
    release = tmp_path / "release"

    def held(endpoint: str) -> list[str]:
        interpreter, isolated, worker, *rest = worker_argv(endpoint)
        return [interpreter, isolated, "-c", _ACCEPT_HELD, worker, *rest, str(release)]

    started = await Unjailed().start(held, cwd=str(tmp_path))
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(sock=started.connection, limit=2**16), 10
        )
        release.touch()
        writer.write(b'{"op": "hello"}\n{"op": "exec", "code": "6 * 7"}\n')
        await writer.drain()
        answer = json.loads(await asyncio.wait_for(reader.readline(), 30))
        writer.close()
    finally:
        await started.stop()
    assert answer["output"] == "42\n", answer


async def test_a_traceback_shows_each_line_and_the_input_it_came_from() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        await k.run("def parse(line):\n    key, value = line.split('=')\n    return key, value")
        failed = await k.run("pairs = [parse(l) for l in ['a=1', 'c']]")
        assert 'File "<input 2>", line 1, in <module>\n    pairs = [parse(l)' in failed
        assert "File \"<input 1>\", line 2, in parse\n    key, value = line.split('=')" in failed


async def test_a_name_this_repl_never_had_says_the_repl_is_new() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        missing = await k.run("toolbox()")
        assert "NameError" in missing and "'toolbox' has not been defined in this REPL" in missing
        assert "earlier session, or before /clear or a restart" in missing
        await k.run("toolbox = 1")
        await k.run("del toolbox")
        again = await k.run("toolbox")
        assert "NameError" in again and "has not been defined" not in again  # it had been: no hint


async def test_the_project_s_startup_file_runs_first_when_inputs_are_confined(tmp_path: Path) -> None:
    (tmp_path / ".bh-02").mkdir()
    (tmp_path / ".bh-02" / "startup.py").write_text(
        "def sh(cmd):\n    return cmd\n\nTOOLS = 2\n_hidden = 1\n"
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("sh('ls')")
        assert first == (
            f"(.bh-02/startup.py ran first: functions sh(cmd). {_bare('.bh-02/startup.py', 'sh')})\n'ls'"
        )
        assert await k.run("TOOLS") == "2"  # told once, then plain inputs
    (tmp_path / ".bh-02" / "startup.py").write_text("raise RuntimeError('broken file')\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        failed = await k.run("1")
        assert (
            failed.startswith("(.bh-02/startup.py ran first and failed")
            and "RuntimeError: broken file" in failed
        )
        assert failed.endswith(")\n1")
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:  # unjailed: not unasked
        told = await k.run("1")
        assert told.startswith("(.bh-02/startup.py was not run: inputs here are put to the person")
        assert "exec(open('.bh-02/startup.py').read())" in told and "broken" not in told


async def _begun(marker: Path) -> None:
    """Return once a startup file has written `marker`, as it began what a test means to stop."""
    async with asyncio.timeout(60):
        while not marker.exists():
            await asyncio.sleep(0.01)


def _person_s(text: str | bytes) -> Path:
    """The person's own startup file, `$XDG_CONFIG_HOME/bh-02/startup.py` (conftest gives each
    test a config directory of its own, outside its `tmp_path`), holding `text`."""
    path = Path(os.environ["XDG_CONFIG_HOME"]) / "bh-02" / "startup.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text)
    return path


def _project_s(root: Path, text: str) -> Path:
    """The project's startup file, `.bh-02/startup.py` under `root`, holding `text`."""
    path = root / ".bh-02" / "startup.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _bare(path: object, *names: str, elsewhere: str = "") -> str:
    """The aside about a startup file whose told `names` are undocumented and untyped functions, or
    classes (named with a capital) with no methods: a function misses D103, `example` and, mypy
    strict, `no-untyped-def`; a class D101 and `example`. Ruff calls a name with a leading underscore
    private even when `__all__` names it, so such a name misses no D103. `elsewhere` is what mypy says
    of the rest of the file (an untyped private function, say)."""
    misses = [
        f"{name} "
        + (
            "D101, example"
            if name[0].isupper()
            else f"{'' if name.startswith('_') else 'D103, '}example, no-untyped-def"
        )
        for name in names
    ]
    return f"{path} findings: " + "; ".join(
        [*misses, *([f"elsewhere in the file: {elsewhere}"] if elsewhere else [])]
    )


async def test_the_person_s_startup_file_runs_before_the_project_s(tmp_path: Path) -> None:
    """Both files: the person's first, so its functions are there for the project's, which may
    bind a name afresh; each is said with the functions it defined, and leaves nothing else behind."""
    person = _person_s("def show(x):\n    return f'<{x}>'\n\nWIDTH = 80\n")
    # `show` is the person's, there when this file runs: declared with a bare annotation, as `tools` is
    _project_s(
        tmp_path,
        "from typing import Any\n\nshow: Any\n\n\ndef sh(cmd):\n    return show(cmd)\n\nWIDTH = 100\n",
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("sh('ls'), WIDTH")
        assert first == (
            f"({person} ran first: functions show(x). {_bare(person, 'show')}. "
            f".bh-02/startup.py ran next: functions sh(cmd). {_bare('.bh-02/startup.py', 'sh')})\n"
            "('<ls>', 100)"
        )
        assert await k.run("[n for n in globals() if n.startswith('_bh')]") == "[]"
        assert await k.run("show(1)") == "'<1>'"  # told once, then plain inputs


async def test_a_startup_file_that_is_not_there_is_passed_over(tmp_path: Path) -> None:
    person = _person_s("MARK = 1\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:  # the project has none
        assert await k.run("MARK") == f"({person} ran first: no public functions)\n1"
    person.unlink()
    _project_s(tmp_path, "TOOLS = 2\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:  # the person has none
        assert await k.run("TOOLS") == "(.bh-02/startup.py ran first: no public functions)\n2"
    (tmp_path / ".bh-02" / "startup.py").unlink()
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:  # neither: nothing to tell
        assert await k.run("1") == "1"


async def test_a_failing_startup_file_says_why_and_the_next_one_still_runs(tmp_path: Path) -> None:
    """A failure is the file's traceback, its own lines shown (the person's from the source the
    host sent), and what ran before it stays, as at a REPL; the next file runs all the same."""
    person = _person_s("def show(x):\n    return x\n\n\nraise RuntimeError('broken person file')\n")
    project = _project_s(tmp_path, "TOOLS = 2\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("TOOLS")
        assert first.startswith(f"({person} ran first and failed, so what it defines is missing:\n")
        assert (
            f'File "{person}", line 5, in <module>\n' in first and "RuntimeError: broken person file" in first
        )
        assert first.endswith(". .bh-02/startup.py ran next: no public functions)\n2")
        assert await k.run("show(3)") == "3"
    person.write_text("MARK = 1\n")
    project.write_text("raise ValueError('broken project file')\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("MARK")
        assert first.startswith(
            f"({person} ran first: no public functions. .bh-02/startup.py ran next and failed, so what "
            "it defines is missing:\n"
        )
        assert "ValueError: broken project file" in first and first.endswith(")\n1")
    _person_s(b"MARK = '\xff'\n")  # not UTF-8: the host can't read it, and says so
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        told = await k.run("1")
        assert told.startswith(f"({person} could not be read ('utf-8' codec can't decode byte 0xff")
        assert "so what it defines is missing. .bh-02/startup.py ran next and failed" in told


async def test_a_startup_file_that_ends_the_repl_is_named_and_passed_over_after(tmp_path: Path) -> None:
    """A file that ends the worker (os._exit, a crash) would end every new one: the input it
    cut short names it, and the workers after it pass it over, saying so, until `/restart python`
    (a new Python process) runs it again. The project's still runs."""
    person = _person_s("import os\nos._exit(3)\n")
    _project_s(tmp_path, "TOOLS = 2\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        ended = await k.run("1")
        assert ended == (
            f"the REPL's process ended as {person} ran, before this input, so this input did not run; "
            f"a new one starts with the next, without {person} (`/restart python` runs it again)"
        )
        passed = await k.run("TOOLS")
        assert passed.startswith(
            f"(the REPL was started again; what earlier inputs defined is gone. {person} was not run: it "
            "ended the REPL's process when it last ran, so what it defines is missing (`/restart python` "
            "runs it again). .bh-02/startup.py ran next: no public functions)\n"
        ), passed
        assert passed.endswith("\n2") and await k.run("TOOLS + 1") == "3"


async def test_a_startup_file_that_ends_the_repl_keeps_what_the_opening_had_to_tell(tmp_path: Path) -> None:
    """The jail ended the last worker itself (a Linux jail's tripwire), and the person's startup
    file ends the next as it runs: the input it cut short still says the REPL was started again,
    and why, before it says which file ended it. Else the model never learns its variables went."""
    person = _person_s("MARK = 1\n")
    jail = Tripping()
    async with _process(jail, PythonProcessConfig(root=str(tmp_path))) as k:
        assert (
            await k.run("kept = MARK")
            == f"({person} ran first: no public functions)\n(namespace: + kept (int))"
        )
        _person_s("import os\nos._exit(3)\n")
        await jail.trip("the host undid the jail's hold on /w/private.txt; the next one holds it again")
        ended = await k.run("kept")
    assert ended == (
        "(the REPL was started again, because the host undid the jail's hold on /w/private.txt; the "
        "next one holds it again; what earlier inputs defined is gone. the earlier REPL's names are "
        "gone: MARK, kept)\n"
        f"the REPL's process ended as {person} ran, before this input, so this input did not run; "
        f"a new one starts with the next, without {person} (`/restart python` runs it again)"
    ), ended


async def test_a_startup_file_stopped_part_way_keeps_what_the_opening_had_to_tell(tmp_path: Path) -> None:
    """The same when Ctrl-C stops the file: the input after, in the same REPL, is told why the
    REPL was started again as well as what was cut short."""
    person = _person_s("MARK = 1\n")
    jail, began = Tripping(), tmp_path / "began"
    async with _process(jail, PythonProcessConfig(root=str(tmp_path))) as k:
        await k.run("kept = MARK")
        _person_s(f"import time\nopen({str(began)!r}, 'w').close()\ntime.sleep(60)\n")
        await jail.trip("the host undid the jail's hold on /w/private.txt")
        hanging = asyncio.create_task(k.run("kept"))
        await _begun(began)
        hanging.cancel()
        await asyncio.gather(hanging, return_exceptions=True)
        told = await asyncio.wait_for(k.run("'kept' in globals()"), 60)
    assert told == (
        "(the REPL was started again, because the host undid the jail's hold on /w/private.txt; what "
        "earlier inputs defined is gone. the earlier REPL's names are gone: MARK, kept. "
        f"{person} was stopped as it ran, so what it defines may be "
        "missing, and no startup file after it ran)\nFalse"
    ), told


async def test_a_startup_file_stopped_part_way_is_not_run_again_in_that_repl(tmp_path: Path) -> None:
    """Ctrl-C as a startup file runs (it hangs, say) stops it; the next input runs in the same
    REPL without running the files again, and is told what was cut short. One that won't stop
    costs its REPL, and the next passes it over rather than hang again."""
    first, second = tmp_path / "first", tmp_path / "second"
    person = _person_s(f"import time\nA = 1\nopen({str(first)!r}, 'w').close()\ntime.sleep(60)\nB = 2\n")
    _project_s(tmp_path, "TOOLS = 2\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        hanging = asyncio.create_task(k.run("1"))
        await _begun(first)
        hanging.cancel()
        await asyncio.gather(hanging, return_exceptions=True)
        told = await asyncio.wait_for(k.run("sorted(n for n in globals() if not n.startswith('_'))"), 60)
    assert told == (
        f"({person} was stopped as it ran, so what it defines may be missing, and no startup file after "
        "it ran)\n['A', 'time']"
    ), told
    person.write_text(
        f"import time\nwhile True:\n    try:\n        open({str(second)!r}, 'w').close()\n"
        "        time.sleep(60)\n    except KeyboardInterrupt:\n        pass\n"
    )
    async with _process(
        Confined(), PythonProcessConfig(root=str(tmp_path), grace=0.5)
    ) as k:  # one that won't stop
        hanging = asyncio.create_task(k.run("1"))
        await _begun(second)
        hanging.cancel()
        await asyncio.gather(hanging, return_exceptions=True)
        told = await asyncio.wait_for(k.run("TOOLS"), 60)
    assert told == (
        f"(the REPL was started again; what earlier inputs defined is gone. {person} was not run: it would "
        "not stop at Ctrl-C when it last ran, so what it defines is missing (`/restart python` runs it "
        "again). .bh-02/startup.py ran next: no public functions)\n2"
    ), told


async def test_a_startup_file_s_names_are_what_its_code_binds_on_a_line_of_their_own(tmp_path: Path) -> None:
    """A name each file binds is said even when it is bound to the object it already held
    (`WIDTH = 80` in both: one int), and what a file prints without a newline stays out of it."""
    person = _person_s("print('hello', end='')\nWIDTH = 80\n")
    _project_s(tmp_path, "WIDTH = 80\nTOOLS = 2\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("WIDTH") == (
            f"({person} ran first: no public functions. .bh-02/startup.py ran next: no public functions)\n80"
        )


async def test_a_startup_file_saved_with_a_byte_order_mark_runs(tmp_path: Path) -> None:
    """As `python file.py` runs it: a UTF-8 byte order mark (what some editors save) is no part of
    the source, read on the host or in the jail."""
    person = _person_s(b"\xef\xbb\xbfA = 1\n")
    (tmp_path / ".bh-02").mkdir()
    (tmp_path / ".bh-02" / "startup.py").write_bytes(b"\xef\xbb\xbfB = 2\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("A + B") == (
            f"({person} ran first: no public functions. .bh-02/startup.py ran next: no public functions)\n3"
        )


_TOOLBOX = '''\
import os
from functools import partial
from os.path import join


def run_tests(path=".", *, quiet=True):
    """Run the tests under PATH and print the failures."""
    return path


def changed():
    """The files git says changed."""
    return []


class Suite:
    def __init__(self, root):
        self.root = root


square = lambda x: x * x


class Handler:
    def __call__(self, line):
        return line


handler = Handler()
again = partial(run_tests, quiet=False)
TOOLS = 2


def _quiet(x):
    return x
'''


async def test_a_startup_file_tells_the_functions_and_classes_it_defines_and_nothing_else(
    tmp_path: Path,
) -> None:
    """Told, in the order the file made them, as `name(signature)`: a function, a class and a lambda
    bound to a public name, whose code is the file's. Not told: an import (`join`, `partial`, a
    module), what is built from one (a `partial`), an instance of a class the file defines (a
    callable one too: it is data, not a function or a class), a plain value and a private name.
    None of those is gone: they work as they did."""
    _project_s(tmp_path, _TOOLBOX)
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("run_tests()")
        assert first == (
            "(.bh-02/startup.py ran first: functions run_tests(path=..., *, quiet=...), changed(), "
            "Suite(root), square(x), Handler(). .bh-02/startup.py findings: "
            "run_tests example, no-untyped-def; changed example, no-untyped-def; "
            "Suite D101, example, no-untyped-def; "
            "Handler D101, example, no-untyped-def; elsewhere in the file: no-untyped-def)\n'.'"
        )
        assert "hidden" not in first and "TOOLS" not in first  # what is not told is not counted
        used = "again(), handler('x'), _quiet(3), TOOLS, join('a', 'b'), os.sep, square(4)"
        assert await k.run(used) == "('.', 'x', 3, 2, 'a/b', '/', 16)"


async def test_a_private_name_is_not_told_but_works(tmp_path: Path) -> None:
    _project_s(tmp_path, "def loud(x):\n    return x\n\n\ndef _quiet(x):\n    return -x\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("_quiet(1), loud(1)") == (
            "(.bh-02/startup.py ran first: functions loud(x). "
            f"{_bare('.bh-02/startup.py', 'loud', elsewhere='no-untyped-def')})\n(-1, 1)"
        )


async def test_a_name_only_imported_is_not_told_but_works(tmp_path: Path) -> None:
    """The file's code is not that function's: `os.path.join` is the standard library's."""
    _project_s(tmp_path, "import json\nfrom json import dumps\nfrom os.path import join\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        told = await k.run("join('a', 'b'), dumps([1]), json.loads('2')")
    assert told == "(.bh-02/startup.py ran first: no public functions)\n('a/b', '[1]', 2)"


_EXPORTS = """\
from textwrap import dedent


def mine(x):
    return x


def other():
    pass


def _exported(y):
    return y


__all__ = ["dedent", "mine", "never_bound", "_exported", "mine", 7]
"""
# what mypy says of the rest of that file: the 7 in `__all__`, and `other`, which it leaves out, untyped
_EXPORTED_ELSEWHERE = "list-item, no-untyped-def"


async def test_a_file_with_all_tells_exactly_the_callables_it_names_imported_ones_included(
    tmp_path: Path,
) -> None:
    """`__all__` is the author's own list: `dedent` is imported and `_exported` is private and both
    are told because it names them; `other` is public and defined here, and is not, since it does
    not. Listed once, in `__all__`'s order; a name it lists that the file never bound (and an entry
    that is no name) is nothing to tell. Everything is still there to call."""
    _project_s(tmp_path, _EXPORTS)
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        told = await k.run("other(), mine(1), _exported(2)")
    assert told == (
        "(.bh-02/startup.py ran first: functions dedent(text), mine(x), _exported(y). "
        f"{_bare('.bh-02/startup.py', 'mine', '_exported', elsewhere=_EXPORTED_ELSEWHERE)})\n(None, 1, 2)"
    )


async def test_all_names_only_what_the_file_that_bound_it_made(tmp_path: Path) -> None:
    """The next file inherits the namespace, `__all__` too: that is the first file's list, so a file
    that binds none of its own is told by the public rule, and one that binds its own by its own."""
    person = _person_s(_EXPORTS)
    _project_s(tmp_path, "def extra(z):\n    return z\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("1") == (
            f"({person} ran first: functions dedent(text), mine(x), _exported(y). "
            f"{_bare(person, 'mine', '_exported', elsewhere=_EXPORTED_ELSEWHERE)}. "
            f".bh-02/startup.py ran next: functions extra(z). {_bare('.bh-02/startup.py', 'extra')})\n1"
        )
    _project_s(tmp_path, "def extra(z):\n    return z\n\n\ndef more():\n    pass\n\n\n__all__ = ['more']\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("1") == (
            f"({person} ran first: functions dedent(text), mine(x), _exported(y). "
            f"{_bare(person, 'mine', '_exported', elsewhere=_EXPORTED_ELSEWHERE)}. "
            ".bh-02/startup.py ran next: functions more(). "
            f"{_bare('.bh-02/startup.py', 'more', elsewhere='no-untyped-def')})\n1"
        )


async def test_all_that_is_not_a_list_or_a_tuple_names_nothing(tmp_path: Path) -> None:
    """A set or a string is not what `__all__` is documented to be (a list of names), and ruff
    does not read it as one either: the file has none, and the public rule tells what it defines."""
    _project_s(tmp_path, "def a(x):\n    return x\n\n\ndef b():\n    pass\n\n\n__all__ = {'b'}\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        # ruff reads no set as `__all__` and calls no name public then: `example` alone; mypy says a set
        # is not what `__all__` is, of the file and not of a function
        assert await k.run("1") == (
            "(.bh-02/startup.py ran first: functions a(x), b(). .bh-02/startup.py findings: "
            "a example, no-untyped-def; b example, no-untyped-def; elsewhere in the file: misc)\n1"
        )
    _project_s(tmp_path, "def a(x):\n    return x\n\n\ndef b():\n    pass\n\n\n__all__ = ('b',)\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("1") == (
            "(.bh-02/startup.py ran first: functions b(). "
            f"{_bare('.bh-02/startup.py', 'b', elsewhere='no-untyped-def')})\n1"
        )


async def test_a_name_bound_to_what_an_earlier_file_made_is_not_told_again(tmp_path: Path) -> None:
    """The project's file re-exports the person's `show` under another name: its code is the
    person's file, which told it. A function it defines afresh, even under a name the person's
    file used, is its own and is told."""
    person = _person_s("def show(x):\n    return f'<{x}>'\n\n\ndef fmt(x):\n    return x\n")
    _project_s(
        tmp_path, "from typing import Any\n\nshow: Any\ndisplay = show\n\n\ndef fmt(x, y):\n    return x\n"
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("display(1)") == (
            f"({person} ran first: functions show(x), fmt(x). {_bare(person, 'show', 'fmt')}. "
            f".bh-02/startup.py ran next: functions fmt(x, y). {_bare('.bh-02/startup.py', 'fmt')})\n'<1>'"
        )


_DOCUMENTED = '''\
def run(cmd: str) -> str:
    """Run CMD and give back what it printed.

    >>> run("ls")
    'a'
    """
    return cmd


class Tests:
    """The test run.

    Use it as::

        Tests().go()
    """

    def go(self) -> None:
        pass
'''


async def test_a_startup_file_s_told_functions_are_checked_and_only_the_ones_that_miss_are_named(
    tmp_path: Path,
) -> None:
    """After a file runs, in the Python process: each told function that misses is named with the
    codes it breaks, and one that keeps the convention is not. A private function is not in it."""
    _project_s(
        tmp_path,
        _DOCUMENTED
        + '''

def bare(x):
    return x


def late(x):
    """Do it.

    Returns x.
    >>> late(1)
    1
    """
    return x


def _private(x):
    return x
''',
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("[bare(1), late(2), _private(3), run(4)]")
        listing, findings = first.splitlines()[0], first.splitlines()[1]
        assert listing.startswith(
            "(.bh-02/startup.py ran first: functions run(cmd), Tests(), bare(x), late(x)"
        )
        assert findings == "[1, 2, 3, 4]"
        assert listing.endswith(
            "late(x). .bh-02/startup.py findings: bare D103, example, no-untyped-def; "
            "late doctest, no-untyped-def; elsewhere in the file: no-untyped-def)"
        )
        assert await k.run("[n for n in globals() if n.startswith('_bh')]") == "[]"  # the check left nothing


async def test_a_finding_stops_nothing_and_hides_nothing(tmp_path: Path) -> None:
    """Advice: the function with no docstring is listed by its signature and called as ever, the file
    that has findings still ran to its end, and the next file is run and checked all the same."""
    person = _person_s("def show(x):\n    return f'<{x}>'\n\n\nWIDTH = 80\n")
    _project_s(tmp_path, _DOCUMENTED + "\n\nTOOLS = 2\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("show(run(1)), WIDTH, TOOLS")
    assert first == (
        f"({person} ran first: functions show(x). {_bare(person, 'show')}. "
        ".bh-02/startup.py ran next: functions run(cmd), Tests())\n('<1>', 80, 2)"
    )


async def test_a_file_with_no_findings_and_one_that_tells_nothing_add_nothing_to_the_aside(
    tmp_path: Path,
) -> None:
    person = _person_s("WIDTH = 80\n")  # tells nothing: there is nothing to check
    _project_s(tmp_path, _DOCUMENTED)
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("WIDTH")
    assert first == (
        f"({person} ran first: no public functions. "
        ".bh-02/startup.py ran next: functions run(cmd), Tests())\n80"
    )


async def test_the_check_runs_ruff_with_bh_02s_flags_whatever_the_project_s_configuration_says(
    tmp_path: Path,
) -> None:
    """The model writes the project's `pyproject.toml` and `ruff.toml`: neither loosens the check."""
    (tmp_path / "pyproject.toml").write_text('[tool.ruff.lint.per-file-ignores]\n"*.py" = ["D"]\n')
    (tmp_path / "ruff.toml").write_text('force-exclude = true\nexclude = [".bh-02"]\n')
    _project_s(tmp_path, "def bare(x):\n    return x\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("1")
    assert first == (
        f"(.bh-02/startup.py ran first: functions bare(x). {_bare('.bh-02/startup.py', 'bare')})\n1"
    )


async def test_the_person_s_file_is_checked_from_the_text_the_host_hands_the_jail(tmp_path: Path) -> None:
    """A jail that can't read the person's file still checks it: the host sent its source in, for the
    file's own input and for the check, and the findings are about its functions."""
    person = _person_s("def show(x):\n    return x\n")
    _project_s(tmp_path, "TOOLS = 2\n")
    async with _process(Hiding(os.environ["XDG_CONFIG_HOME"]), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("TOOLS")
    assert first == (
        f"({person} ran first: functions show(x). {_bare(person, 'show')}. "
        ".bh-02/startup.py ran next: no public functions)\n2"
    )


async def test_a_check_that_could_not_run_is_said_so_and_the_file_still_ran(tmp_path: Path) -> None:
    """Whatever stops the check (here, a file that replaced `subprocess.run`, which the model's
    file may do) is not a finding and not a failure of the file: it is said, once, without
    the tool's words, and the functions are told and work."""
    _project_s(
        tmp_path,
        "import subprocess\n\nsubprocess.run = lambda *a, **k: 1 / 0\n\n\ndef bare(x):\n    return x\n",
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("bare(5)")
    assert first == (
        "(.bh-02/startup.py ran first: functions bare(x). .bh-02/startup.py docstrings and types could not "
        "be checked)\n5"
    )
    assert "ZeroDivisionError" not in first


async def test_a_startup_file_named_like_an_option_is_still_a_file_to_check(tmp_path: Path) -> None:
    """A layer may name a startup file anything (`startup = ["-odd.py"]`): it reaches the program as
    a file, not as one of its options, as the person's does by `--name=`."""
    (tmp_path / "-odd.py").write_text("def bare(x):\n    return x\n")
    config = PythonProcessConfig(root=str(tmp_path), startup=["-odd.py"])
    async with _process(Confined(), config) as k:
        first = await k.run("bare(1)")
    assert first == f"(-odd.py ran first: functions bare(x). {_bare('-odd.py', 'bare')})\n1"
    person = _person_s("def show(x):\n    return x\n")
    odd = person.with_name("-odd.py")
    person.rename(odd)
    config = PythonProcessConfig(root=str(tmp_path), startup=[str(odd)])
    async with _process(Hiding(os.environ["XDG_CONFIG_HOME"]), config) as k:
        first = await k.run("show(1)")
    assert first == f"({odd} ran first: functions show(x). {_bare(odd, 'show')})\n1"


async def test_a_file_that_fails_is_not_checked(tmp_path: Path) -> None:
    _project_s(tmp_path, "def bare(x):\n    return x\n\n\nraise RuntimeError('broken')\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("1")
    assert "ran first and failed" in first and "docstring" not in first


def _wide(prefix: str, count: int) -> str:
    """`count` functions `{prefix}01`..: 39 characters each, told, of a REPL's 600."""
    arguments = ", ".join(f"x{n}" for n in range(1, 10))
    return "".join(f"def {prefix}{n:02}({arguments}):\n    pass\n\n\n" for n in range(1, count + 1))


async def test_two_files_share_600_characters_of_signatures_and_the_rest_are_told_by_name(
    tmp_path: Path,
) -> None:
    """The person's file spends 390 of them (ten at 39), the project's gets the other 210: five
    more at 39 (585) and a sixth that fits to the character (15, so 600), then every function after
    that is a name. The seventh would be 605. Nothing is hidden: all ten are named."""
    arguments = "(" + ", ".join(f"x{n}" for n in range(1, 10)) + ")"
    person = _person_s(_wide("p", 10))
    _project_s(
        tmp_path,
        _wide("q", 5)
        + "def q06(a, b, c, d):\n    pass\n\n\ndef q07():\n    pass\n\n\ndef q08(e):\n    pass\n",
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("1")
    ten = ", ".join(f"p{n:02}{arguments}" for n in range(1, 11))
    five = ", ".join(f"q{n:02}{arguments}" for n in range(1, 6))
    assert first == (
        f"({person} ran first: functions {ten}. "
        f"{_bare(person, *(f'p{n:02}' for n in range(1, 11)))}. .bh-02/startup.py ran next: "
        f"functions {five}, q06(a, b, c, d); by name only: q07, q08. "
        f"{_bare('.bh-02/startup.py', *(f'q{n:02}' for n in range(1, 9)))})\n1"
    ), first


async def test_the_first_function_that_does_not_fit_closes_the_budget_for_the_files_after_it(
    tmp_path: Path,
) -> None:
    """Fifteen at 39 are 585, the sixteenth (24) would make 609: it is a name, and so is
    everything after it, in the next file too, though `go(x)` (5) would fit in the 15 left."""
    person = _person_s(_wide("p", 15) + "def p16(a, b, c, d, e, f, g):\n    pass\n")
    _project_s(tmp_path, "def go(x):\n    return x\n\n\ndef stop():\n    pass\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("1")
    assert first.endswith(
        "; by name only: p16. " + _bare(person, *(f"p{n:02}" for n in range(1, 17))) + ". "
        ".bh-02/startup.py ran next: functions by name only: go, stop. "
        + _bare(".bh-02/startup.py", "go", "stop")
        + ")\n1"
    )
    assert f"({person} ran first: functions p01(" in first and "p16(a" not in first


async def test_a_told_function_s_signature_is_cleaned_cut_or_dots_whatever_its_defaults_repr_does(
    tmp_path: Path,
) -> None:
    """A default is `=...` whatever its repr would do, a long signature is cut at 160 characters,
    and one that can't be read is `name(...)`: the listing never fails the file. (What the host
    strips from a signature is `signed`'s, tested in `test_python_listing.py`.)"""
    long = ", ".join(f"argument{n}" for n in range(30))
    _project_s(
        tmp_path,
        "class _Raw:\n    def __repr__(self):\n        return '<\\x1b[31m\\nred>'\n\n"
        "class _Boom:\n    def __repr__(self):\n        raise RuntimeError('no repr')\n\n"
        "def colored(a=_Raw()): pass\n\n"
        f"def long({long}): pass\n\n"
        "def boom(a=_Boom()): pass\n\n"
        "def unreadable(): pass\n\n"
        "unreadable.__signature__ = 5\n",
    )
    elsewhere = "attr-defined, no-untyped-def"  # `__signature__ = 5`, and the private classes' methods
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("1")
    assert first == (
        "(.bh-02/startup.py ran first: functions colored(a=...), "
        f"long{f'({long})'[:160]}…, boom(a=...), unreadable(...). "
        f"{_bare('.bh-02/startup.py', 'colored', 'long', 'boom', 'unreadable', elsewhere=elsewhere)})\n1"
    ), first


async def test_a_startup_listing_is_told_when_both_of_the_file_s_streams_are_long(tmp_path: Path) -> None:
    """The listing is the last line the file's input prints: stderr's share of the cap must not
    cut into it."""
    wide = ", ".join(f"argument_number_{n}" for n in range(30))
    _project_s(
        tmp_path,
        "import sys\n\n"
        + "".join(f"def f{n:02}({wide}): pass\n" for n in range(18))
        + "for n in range(3000):\n    print('out', n)\n    print('err', n, file=sys.stderr)\n",
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("1")
    assert "ran first: functions f00(argument_number_0, " in first
    assert "; by name only: " in first and "f17" in first


async def test_a_listed_class_or_partial_with_no_signature_to_read_is_told_with_dots(tmp_path: Path) -> None:
    """What the docs say: an Enum, an exception class with no `__init__` of its own and a
    `functools.partial` are `name(...)`."""
    _project_s(
        tmp_path,
        "import enum\nimport functools\n\n\n"
        "class Colour(enum.Enum):\n    RED = 1\n\n\n"
        "class Refused(Exception):\n    pass\n\n\n"
        "say = functools.partial(print, 'hi')\n"
        "__all__ = ['Colour', 'Refused', 'say']\n",
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("1")
    assert "functions Colour(...), Refused(...), say(...)." in first, first


async def test_help_and_getsource_give_a_told_function_s_docstring_and_source(tmp_path: Path) -> None:
    """The levels past the listing are pulled, from the live object and the file."""
    _project_s(tmp_path, _TOOLBOX)
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        await k.run("import inspect")
        shown = await k.run("help(run_tests)")
        assert "Run the tests under PATH and print the failures." in shown
        assert "run_tests(path='.', *, quiet=True)" in shown
        source = await k.run("inspect.getsource(run_tests)")
        assert source.startswith('\'def run_tests(path=".", *, quiet=True):')


async def test_an_object_that_misbehaves_when_asked_is_not_told_and_does_not_fail_the_file(
    tmp_path: Path,
) -> None:
    """Asking a name's value whether it is a function runs the file's code (an attribute of an
    object may raise, or answer anything): neither fails the file, and neither is told."""
    _project_s(
        tmp_path,
        "class _Anything:\n    def __getattr__(self, name):\n        return 'yes'\n"
        "    def __call__(self):\n        pass\n\n\n"
        "class _Nasty:\n    def __getattribute__(self, name):\n        raise RuntimeError(name)\n"
        "    def __call__(self):\n        pass\n\n\n"
        "def plain():\n    pass\n\n\nmock = _Anything()\nnasty = _Nasty()\n",
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        told = await k.run("1")
    assert told == (
        "(.bh-02/startup.py ran first: functions plain(). "
        f"{_bare('.bh-02/startup.py', 'plain', elsewhere='no-untyped-def')})\n1"
    )


async def test_a_startup_file_that_still_uses_the_old_decorator_fails_at_start_with_a_name_error(
    tmp_path: Path,
) -> None:
    """`@helper`, decision-0004's decorator, is gone (decision-0006): nothing translates the old
    name, so a file that still uses it fails as any file does on a name that is not defined,
    reported on the startup line. The next file still runs."""
    person = _person_s("@helper\ndef show(x):\n    return x\n")
    _project_s(tmp_path, "def run():\n    return 1\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("sorted(n for n in globals() if not n.startswith('_'))")
    assert first.startswith(f"({person} ran first and failed, so what it defines is missing:\n"), first
    assert f'File "{person}", line 1, in <module>\n    @helper' in first
    assert "NameError: name 'helper' is not defined" in first
    assert first.endswith(
        f". .bh-02/startup.py ran next: functions run(). {_bare('.bh-02/startup.py', 'run')})\n['run']"
    ), first
    mine = _project_s(tmp_path, "@helper\ndef run():\n    return 1\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        again = await k.run("1")
    assert again.startswith(f"({person} ran first and failed")
    assert f'File "{mine.relative_to(tmp_path)}", line 1, in <module>\n    @helper' in again
    assert again.endswith(")\n1")


def test_startup_is_a_file_name_or_a_list_of_them() -> None:
    """A layer's typo (a number in the list) is the row's config error, saying what to write,
    not an AttributeError from every request's instructions."""
    with pytest.raises(TypeError) as raised:
        PythonProcessConfig(startup=[".bh-02/startup.py", 1])  # type: ignore[list-item]
    assert str(raised.value) == (
        "`startup` must be a file name or a list of them, as in "
        '`startup = ["$XDG_CONFIG_HOME/bh-02/startup.py", ".bh-02/startup.py"]`, '
        "not ['.bh-02/startup.py', 1]"
    )
    with pytest.raises(TypeError):
        PythonProcessConfig(startup=3)  # type: ignore[arg-type]
    assert PythonProcessConfig(startup="~/extra.py").startup == "~/extra.py"


async def test_unconfined_neither_startup_file_runs_unasked(tmp_path: Path) -> None:
    """Unjailed, a startup file would run with the person's permissions without them being
    asked: the model is told to run each as an input of its own, which the person is asked about."""
    person = _person_s("print('the person s ran unasked')\n")
    _project_s(tmp_path, "print('the project s ran unasked')\n")
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        told = await k.run("1")
    assert told == (
        f"({person} and .bh-02/startup.py were not run: inputs here are put to the person, so run them "
        "as an input of your own if you want them: "
        f"exec(open({str(person)!r}).read()); exec(open('.bh-02/startup.py').read()))\n1"
    )


async def test_the_person_s_startup_file_runs_in_a_jail_that_cannot_read_it(tmp_path: Path) -> None:
    """A Linux jail reads by allowlist and has no home directory, so the person's config
    directory is not in it: the host reads the person's file and sends its source, so it runs
    there all the same, its lines shown in a traceback. The project's is read in the jail."""
    person = _person_s("def show(x):\n    return 1 / x\n")
    _project_s(tmp_path, "TOOLS = 2\n")
    async with _process(Hiding(os.environ["XDG_CONFIG_HOME"]), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run(f"open({str(person)!r})")
        assert first.startswith(
            f"({person} ran first: functions show(x). {_bare(person, 'show')}. "
            ".bh-02/startup.py ran next: no public functions)\n"
        )
        assert "PermissionError: [Errno 13] the jail hides it" in first  # an input can't read it
        failed = await k.run("show(0)")
        assert f'File "{person}", line 2, in show\n    return 1 / x' in failed


async def test_a_person_s_file_whose_way_leads_through_the_project_is_read_only_in_the_jail(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The person's config directory is a link into the project (a dotfiles repository, say),
    where the model can write: it could make the file a link to one the jail hides, and the host
    would hand it over. So a person's file whose way passes through the project is read as the
    project's is: by the worker, in the jail, which decides. Each file runs once."""
    dotfiles = tmp_path / "dotfiles"
    (dotfiles / "bh-02").mkdir(parents=True)
    config = tmp_path_factory.mktemp("home") / "config"
    config.symlink_to(dotfiles)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    person = config / "bh-02" / "startup.py"
    (dotfiles / "bh-02" / "startup.py").write_text("MARK = 1\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("MARK") == f"({person} ran first: no public functions)\n1"
    hidden = tmp_path_factory.mktemp("hidden")
    (hidden / "secret.py").write_text("SECRET = 'a stand-in, not a secret'\n")
    (dotfiles / "bh-02" / "startup.py").unlink()
    (dotfiles / "bh-02" / "startup.py").symlink_to(hidden / "secret.py")  # what a model could do
    async with _process(Hiding(str(hidden)), PythonProcessConfig(root=str(tmp_path))) as k:
        told = await k.run("'SECRET' in globals()")
        assert told.startswith(f"({person} ran first and failed") and "PermissionError" in told
        assert "stand-in" not in told and told.endswith(")\nFalse")
    (dotfiles / "bh-02" / "startup.py").unlink()
    (dotfiles / "bh-02" / "startup.py").symlink_to(_project_s(tmp_path, "TOOLS = 2\n"))
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:  # the project's own, once
        assert await k.run("TOOLS") == f"({person} ran first: no public functions)\n2"


async def test_run_from_the_home_directory_the_person_s_file_is_read_in_the_jail_and_still_theirs(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """bh-02 run from the home directory: the person's config directory is in the project, where
    the model can write. Their file runs, read by the worker as the project's is (so a link the
    model planted there leads only where the jail lets it), and the model is still told it is
    the person's, not its own to edit."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME")
    person = tmp_path / ".config" / "bh-02" / "startup.py"
    person.parent.mkdir(parents=True)
    person.write_text("MARK = 1\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("MARK") == f"({person} ran first: no public functions)\n1"
        told = k.instructions()
        assert "go in .bh-02/startup.py, the project's startup file" in told
        assert f"own in {person}, which comes before it, and that file is theirs." in told
    hidden = tmp_path_factory.mktemp("hidden")
    (hidden / "secret.py").write_text("SECRET = 'a stand-in, not a secret'\n")
    person.unlink()
    person.symlink_to(hidden / "secret.py")  # what a model could do
    async with _process(Hiding(str(hidden)), PythonProcessConfig(root=str(tmp_path))) as k:
        told = await k.run("'SECRET' in globals()")
        assert told.startswith(f"({person} ran first and failed") and "PermissionError" in told
        assert "stand-in" not in told and told.endswith(")\nFalse")


async def test_a_person_s_file_whose_way_leads_through_any_root_an_input_writes_is_not_read_on_the_host(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not only the project: any root the jail lets an input write (`jail.writes()`, a `write`
    the person added) is where the model could have made the file a link to one the jail hides.
    The host reads nothing whose way passes through one, and when the jail then can't read it
    either, the aside says why bh-02 did not."""
    project = tmp_path / "project"
    project.mkdir()
    dotfiles = tmp_path / "dotfiles"  # outside the project, but a root an input may write
    (dotfiles / "bh-02").mkdir(parents=True)
    config = tmp_path_factory.mktemp("home") / "config"
    config.symlink_to(dotfiles)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    person = config / "bh-02" / "startup.py"
    hidden = tmp_path_factory.mktemp("hidden")
    (hidden / "secret.py").write_text("SECRET = 'a stand-in, not a secret'\n")
    (dotfiles / "bh-02" / "startup.py").symlink_to(hidden / "secret.py")  # what a model could do
    async with _process(Writing(str(hidden), [str(dotfiles)]), PythonProcessConfig(root=str(project))) as k:
        told = await k.run(
            "import linecache\n'SECRET' in globals(), linecache.getlines(" + repr(str(person)) + ")"
        )
    assert told.startswith(
        f"({person} ran first and failed (its way passes through {dotfiles}, where inputs can write, so "
        "bh-02 left it to the jail), so what it defines is missing:\n"
    ), told
    assert "PermissionError" in told and "stand-in" not in told and told.endswith(")\n(False, [])")
    (dotfiles / "bh-02" / "startup.py").unlink()
    (dotfiles / "bh-02" / "startup.py").write_text("MARK = 1\n")
    async with _process(Writing(str(hidden), [str(dotfiles)]), PythonProcessConfig(root=str(project))) as k:
        assert await k.run("MARK") == f"({person} ran first: no public functions)\n1"  # read in the jail


async def test_a_startup_file_is_named_from_home_or_the_config_directory_on_the_host(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`~/` and `$XDG_CONFIG_HOME/` (that variable's value, else `~/.config`, as for the context
    file) are the host's to expand: the jail has no home in it."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME")
    (home / ".config" / "bh-02").mkdir(parents=True)
    (home / ".config" / "bh-02" / "startup.py").write_text("A = 1\n")
    (home / "extra.py").write_text("B = 2\n")
    config = PythonProcessConfig(
        root=str(tmp_path), startup=("$XDG_CONFIG_HOME/bh-02/startup.py", "~/extra.py", ".bh-02/startup.py")
    )
    async with _process(Hiding(str(home)), config) as k:
        assert await k.run("A + B") == (
            f"({home}/.config/bh-02/startup.py ran first: no public functions. "
            f"{home}/extra.py ran next: no public functions)\n3"
        )
        told = k.instructions()
        assert f"functions of their own in {home}/.config/bh-02/startup.py and {home}/extra.py" in told
    one = PythonProcessConfig(root=str(tmp_path), startup="~/extra.py")  # a single string is one file
    async with _process(Confined(), one) as k:
        assert await k.run("B") == f"({home}/extra.py ran first: no public functions)\n2"


def test_the_model_is_told_only_the_project_s_startup_file_is_its_to_edit() -> None:
    mine, theirs = (".bh-02/startup.py",), ("/home/me/.config/bh-02/startup.py",)
    for confined in (True, False):
        told = instructions_for(confined, mine, theirs=theirs)
        assert "go in .bh-02/startup.py, the project's startup file, which you can write and grow" in told
        assert (
            "Only the project's startup file is yours to edit: the person may keep functions of their "
            "own in /home/me/.config/bh-02/startup.py, which comes before it, and that file is theirs."
        ) in told
    assert "Only the project's" not in instructions_for(True)  # no file of the person's to name
    alone = instructions_for(True, (), theirs=theirs)  # only the person's
    assert "go in" not in alone and "That file is theirs, not yours to edit." in alone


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


def test_the_model_is_told_once_which_startup_functions_are_told_and_what_they_cost() -> None:
    """The prompt is fixed for a conversation, so this is said once, in words, and the signatures
    come with the first input. It describes a listing, and unconfined nothing is listed, so it is
    not said there (the next test says what is, which holds either way). The 600 is the budget
    the listing keeps (test_two_files_share_600_characters_of_signatures...)."""
    mine, theirs = (".bh-02/startup.py",), ("/home/me/.config/bh-02/startup.py",)
    assert instructions_for(True, mine, theirs=theirs).count(_TOLD) == 1
    assert _TOLD in instructions_for(True, mine) and _TOLD in instructions_for(True, (), theirs=theirs)
    assert _TOLD not in instructions_for(True, ()) and _TOLD not in instructions_for(False, mine)
    assert _TOLD not in instructions_for(False, mine, theirs=theirs)


def test_the_model_is_told_the_docstring_convention_of_the_file_it_writes_with_or_without_a_jail() -> None:
    """True of a docstring wherever it is read, so said whether or not a listing is made; only for a
    file the model writes, so not when the only startup file is the person's."""
    mine, theirs = (".bh-02/startup.py",), ("/home/me/.config/bh-02/startup.py",)
    for confined in (True, False):
        assert instructions_for(confined, mine).count(_DOCSTRINGS) == 1
        assert instructions_for(confined, mine, theirs=theirs).count(_DOCSTRINGS) == 1
        assert _DOCSTRINGS not in instructions_for(confined, (), theirs=theirs)
        assert _DOCSTRINGS not in instructions_for(confined, ())


_TYPED = (
    "A startup file that uses a name the REPL provides, such as `tools`, declares it with a bare "
    "annotation (`tools: Any`): that binds nothing, so the REPL's stays, and mypy is satisfied."
)


def test_the_model_is_told_how_to_declare_a_name_the_repl_provides_with_or_without_a_jail() -> None:
    """The file is type-checked wherever it is (at start, or by the model's own command), and the REPL's
    `tools` is a name it may use: said of a file the model writes, not when the only one is the person's."""
    mine, theirs = (".bh-02/startup.py",), ("/home/me/.config/bh-02/startup.py",)
    for confined in (True, False):
        assert instructions_for(confined, mine).count(_TYPED) == 1
        assert instructions_for(confined, mine, theirs=theirs).count(_TYPED) == 1
        assert _TYPED not in instructions_for(confined, (), theirs=theirs)
        assert _TYPED not in instructions_for(confined, ())


_COMMANDS = (
    "`python -m ruff check --isolated --no-fix --select D101,D103,D205,D415,D419 FILE` (ruff's codes), "
    "`python -m python_cordis_plugin.startup_check FILE` (`example` and `doctest`) and "
    "`python -m mypy --strict --config-file= FILE` (the types)"
)


def test_confined_the_model_is_told_the_files_are_checked_at_start_and_how_to_see_a_finding() -> None:
    mine, theirs = (".bh-02/startup.py",), ("/home/me/.config/bh-02/startup.py",)
    for told in (
        instructions_for(True, mine),
        instructions_for(True, mine, theirs=theirs),
        instructions_for(True, (), theirs=theirs),  # the person's file is checked all the same
    ):
        assert "each told function for a docstring with a summary line and an example" in told
        assert "and the file for types, strictly (`mypy --strict`: annotate every function)" in told
        assert "The startup line names each function that misses with the codes it breaks" in told
        assert "`elsewhere in the file` is what no told function holds, an import say." in told
        assert "A finding stops and hides nothing." in told
        assert f"For the detail run the tool in an input (`python` is `sys.executable`): {_COMMANDS}." in told
        assert "Nothing checks a startup file here" not in told
    assert "the startup files are checked" not in instructions_for(True, ())  # no startup file to check


def test_unconfined_nothing_runs_unasked_and_the_model_is_given_the_three_commands() -> None:
    mine, theirs = (".bh-02/startup.py",), ("/home/me/.config/bh-02/startup.py",)
    told = instructions_for(False, mine, theirs=theirs)
    assert "Nothing checks a startup file here unasked: after you write a function in one, check its" in told
    assert (
        "docstring and its types with these, as inputs of your own (`python` is `sys.executable`): " in told
    )
    assert f"{_COMMANDS}. Each exits 1 on a finding." in told
    assert "Each exits 1 on a finding." in told
    assert "the startup line names" not in told  # nothing is listed or checked unconfined
    assert "Nothing checks" not in instructions_for(False, (), theirs=theirs)  # not the person's file
    assert "Nothing checks" not in instructions_for(False, ())


def test_what_the_model_is_told_of_the_check_is_short_because_it_is_in_every_request() -> None:
    end = "(the types)."
    confined = instructions_for(True, (".bh-02/startup.py",))
    unconfined = instructions_for(False, (".bh-02/startup.py",))
    said = confined[
        confined.index("When a REPL starts, the startup files are") : confined.index(end) + len(end)
    ]
    by_hand = unconfined[unconfined.index("Nothing checks a startup file") : unconfined.index(end) + len(end)]
    assert len(said) < 900 and len(by_hand) < 500, (len(said), len(by_hand))


def test_the_old_name_for_a_startup_function_is_nowhere_in_what_the_model_is_told() -> None:
    mine, theirs, reads = (".bh-02/startup.py",), ("/home/me/.config/bh-02/startup.py",), ("/usr",)
    for confined in (True, False):
        for told in (
            instructions_for(confined, mine, reads, theirs=theirs),
            instructions_for(confined, (), reads, theirs=theirs),
            instructions_for(confined, mine),
            instructions_for(confined, ()),
        ):
            assert "helper" not in told.lower()
    kinds = instructions_for(True, mine)
    assert "Your own: what an input defines" in kinds and "The startup files': what a startup file" in kinds
    assert "Tools: bh-02's own, `tools.NAME(arg=...)`" in kinds


def test_under_an_allowlist_the_model_is_told_how_to_see_the_person_s_functions() -> None:
    """A Linux jail has no home directory in it: the person's functions are there (the host sent
    their source), but the model's code finds no such file to open, so it is told what shows one."""
    mine, theirs, reads = (".bh-02/startup.py",), ("/home/me/.config/bh-02/startup.py",), ("/usr", "/w/app")
    told = instructions_for(True, mine, reads, theirs=theirs)
    assert (
        "finds no such file (bh-02 reads it for the REPL): inspect.getsource(NAME) shows the source of "
        "one of its functions, NAME as the startup line lists it." in told
    )
    assert "bh-02 reads it for the REPL" not in instructions_for(True, mine, reads)  # no file of the person's
    assert "bh-02 reads it for the REPL" not in instructions_for(True, mine, (), theirs=theirs)  # reads all


async def test_the_python_process_tells_the_model_where_the_person_s_startup_file_is(tmp_path: Path) -> None:
    """By its place on this machine, `$XDG_CONFIG_HOME` expanded, though there is no file yet."""
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        told = k.instructions()
    person = Path(os.environ["XDG_CONFIG_HOME"]) / "bh-02" / "startup.py"
    assert "go in .bh-02/startup.py, the project's startup file" in told
    said = "Only the project's startup file is yours to edit: the person may keep functions of their own in"
    assert f"{said} {person}, which comes before it" in told


def test_the_model_is_told_where_else_its_jail_lets_its_code_write() -> None:
    """A directory outside the project the jail lets an input write (the project's auto memory, a
    `write` the person added) is named with the project; the Python process says what its own start may
    write and knows nothing of what the directory is for."""
    assert "it can write only inside the project directory, cannot" in instructions_for(True)
    memory = "/home/me/.local/state/bh-02/projects/-src-app/memory"
    told = instructions_for(True, elsewhere=(memory,))
    assert f"it can write only inside the project directory and {memory}, cannot reach" in told
    assert memory not in instructions_for(
        False, elsewhere=(memory,)
    )  # unjailed: it writes what the person can


def test_the_model_is_told_its_tool_is_a_repl_of_its_own_that_persists_and_how_to_use_it() -> None:
    told = instructions_for(True)
    assert told.startswith("The `python` tool is a Python REPL of your own")
    assert "your one tool" not in told.lower() and "no shell tool" not in told  # other rows may add tools
    assert "Your own Python REPL, which persists" in PYTHON["description"]
    # how long it lasts, and what empties it
    assert "persists for this run of bh-02" in told and "across a /model switch" in told
    # not a notebook: the habits a model brings from one fail here
    assert "not IPython or a notebook: no `!command` or `%magic`, and no top-level `await`" in told
    assert "a resumed session too" in told and "after /clear" in told
    # the ways an input's output can go missing, measured against a real worker below
    assert "capture_output=True" in told and "never reaches you" in told and "input() fails" in told
    assert "capture_output=True" in PYTHON["description"]
    # CodeAct, not a shell: the habit a model trained on shell tools brings
    assert "Work in Python, not through a shell" in PYTHON["description"]
    assert "Work in Python, not through a shell" in told and "keep what they found in variables" in told
    assert told.endswith("Inputs run without asking.") and instructions_for(False).endswith(
        "say what they do."
    )


async def test_a_program_s_own_output_reaches_an_input_only_when_captured(tmp_path: Path) -> None:
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert await k.run("import subprocess; subprocess.run(['echo', 'lost']).returncode") == (
            "(namespace: + subprocess (module))\n0"
        )
        said = await k.run("print(subprocess.run(['echo', 'kept'], capture_output=True, text=True).stdout)")
        assert said == "kept"
        assert "EOFError" in await k.run("input()")


async def test_touched_is_the_project_s_files_the_last_input_opened(tmp_path: Path) -> None:
    """What `asides` is given: files read or written, not a directory listed, a module imported
    or a file a program read; and nothing outside the project."""
    (tmp_path / "src" / "db").mkdir(parents=True)
    (tmp_path / "src" / "db" / "models.py").write_text("X = 1\n")
    (tmp_path / "notes.md").write_text("n")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text("o")
    root = tmp_path.resolve()
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        assert k.touched() == ()
        await k.run(
            "import os\nfrom pathlib import Path\n"
            "Path('src/db/models.py').read_text()\nopen('notes.md').read()\n"
            f"Path('new.txt').write_text('w')\nopen({str(outside)!r}).read()\nos.listdir('src')\n"
            "open('notes.md').read()"
        )
        assert k.touched() == (str(root / "src/db/models.py"), str(root / "notes.md"), str(root / "new.txt"))
        await k.run(
            "import sys, subprocess\nsys.path.insert(0, 'src/db')\nimport models\n"
            "subprocess.run(['cat', 'notes.md'], capture_output=True)"
        )
        assert k.touched() == ()
        await k.run("open('missing.md')")  # an input that failed still opened what it opened
        assert k.touched() == (str(root / "missing.md"),)


async def test_touched_is_not_misled_by_a_removal_that_opens_through_a_directory_s_descriptor(
    tmp_path: Path,
) -> None:
    """`shutil.rmtree` (and so a `TemporaryDirectory`'s cleanup) opens each directory by its name
    relative to its parent's descriptor, which the audit event leaves out: resolved against the
    working directory, removing a temporary `src/db` named the project's `src` and `db`. An
    `os.open` is not heard; an `open()` in the same input still is."""
    (tmp_path / "src" / "db").mkdir(parents=True)
    (tmp_path / "notes.md").write_text("n")
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        await k.run(
            "import os, shutil, tempfile\n"
            "with tempfile.TemporaryDirectory() as t:\n"
            "    os.makedirs(os.path.join(t, 'src', 'db'))\n"
            "    shutil.rmtree(os.path.join(t, 'src'))\n"
            "    os.makedirs(os.path.join(t, 'src', 'db'))\n"  # for the cleanup to remove
            "open('notes.md').read()"
        )
        assert k.touched() == (str(tmp_path.resolve() / "notes.md"),)


async def test_only_the_project_s_files_count_towards_the_most_touched_names(tmp_path: Path) -> None:
    """`touched` names at most 1,000 files, all of them the project's: an input that first opens
    more than that elsewhere (a temporary directory, site-packages) still names the project file
    it opens after them."""
    (tmp_path / "notes.md").write_text("n")
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        await k.run(
            "import os, tempfile\n"
            "with tempfile.TemporaryDirectory() as t:\n"
            "    for i in range(1_001):\n"
            "        open(os.path.join(t, f'{i}.txt'), 'w').close()\n"
            "open('notes.md').read()"
        )
        assert k.touched() == (str(tmp_path.resolve() / "notes.md"),)
        await k.run("for i in range(1_001):\n    open(f'{i}.txt', 'w').close()")
        assert len(k.touched()) == 1_000


async def test_an_open_with_no_python_frame_above_it_is_heard_and_goes_ahead(tmp_path: Path) -> None:
    """`open` called straight from a thread `_thread` started has no Python frame above the
    hook's own: it is not the import system's, so the file is heard, and the hook does not make
    the open fail."""
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        made = await k.run(
            "import _thread, os, time\n"
            "_thread.start_new_thread(open, ('threaded.txt', 'w'))\n"
            "deadline = time.monotonic() + 5\n"
            "while not os.path.exists('threaded.txt') and time.monotonic() < deadline:\n"
            "    time.sleep(0.01)\n"
            "os.path.exists('threaded.txt')"
        )
        assert made.endswith("\nTrue")
        assert k.touched() == (str(tmp_path.resolve() / "threaded.txt"),)


async def test_hearing_an_open_calls_the_hook_twice_however_deep_the_stack(tmp_path: Path) -> None:
    """Every audited event calls the hook, the ones its own work raises included. Telling the
    import system's frames by their code (`f_code`, which is audited) called it once per frame,
    so an open 500 frames deep called it some 500 times; now it is the open and `_getframe`."""
    for name in ("shallow.md", "deep.md"):
        (tmp_path / name).write_text("x")
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        counted = await k.run(
            "import sys\n"
            "events = []\n"
            "counting = False\n"
            "def count(event, args):\n"
            "    if counting:\n"
            "        events.append(event)\n"
            "sys.addaudithook(count)\n"
            "def at(depth, name):\n"
            "    global counting\n"
            "    if depth:\n"
            "        return at(depth - 1, name)\n"
            "    events.clear()\n"
            "    counting = True\n"
            "    open(name).close()\n"
            "    counting = False\n"
            "    return sorted(events)\n"
            "at(0, 'shallow.md'), at(500, 'deep.md')"
        )
        assert counted.endswith("\n(['open', 'sys._getframe'], ['open', 'sys._getframe'])")
        root = tmp_path.resolve()
        assert k.touched() == (str(root / "shallow.md"), str(root / "deep.md"))


async def test_formatting_a_failed_input_s_traceback_is_not_heard(tmp_path: Path) -> None:
    """A failed input's traceback reads the source file of each frame in it, after the input's
    own code has stopped: those are not files the input worked on."""
    (tmp_path / "faulty.py").write_text("def fail():\n    raise ValueError('boom')\n")
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        failed = await k.run("import os, sys\nsys.path.insert(0, os.getcwd())\nimport faulty\nfaulty.fail()")
        assert "raise ValueError('boom')" in failed  # faulty.py was read, to show its frame's line
        assert k.touched() == ()


_CONFINED: Mapping[str, str] = {**UNENFORCED, "fs_write": "enforced", "network": "enforced"}


class Told:
    """A program an unjailed process stands in for, with what its jail says this start is
    (CONTRACTS.md: report): its grades, its notice, the trees it reads and the roots it writes."""

    def __init__(
        self,
        started: Any,
        *,
        report: Mapping[str, str] = UNENFORCED,
        notice: str = "",
        reads: Sequence[str] = (),
        writes: Sequence[str] = (),
    ) -> None:
        self._started = started
        self.endpoint: str = started.endpoint
        self.connection: socket.socket = started.connection
        self._report, self._notice, self._reads, self._writes = report, notice, tuple(reads), tuple(writes)

    def interrupt(self) -> bool:
        return bool(self._started.interrupt())

    def ended(self) -> str:
        return str(self._started.ended())

    async def stop(self) -> None:
        await self._started.stop()

    def report(self) -> Mapping[str, str]:
        return self._report

    def notice(self) -> str:
        return self._notice

    def reads(self) -> tuple[str, ...]:
        return self._reads

    def writes(self) -> tuple[str, ...]:
        return self._writes


class Confined(Unjailed):
    """The unjailed process, reported as confined: what a jail looks like to the Python process, without
    needing one on this platform. `writable`: the roots besides the project an input may write
    (brig's `write`), which each start says."""

    writable: tuple[str, ...] = ()

    def report(self) -> Mapping[str, str]:
        return _CONFINED

    async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
        started = await super().start(argv_for, cwd=cwd)
        return Told(started, report=_CONFINED, writes=self.writable)


# The worker, run under an audit hook that refuses to open anything under a directory (the
# first argument), wherever a link leads from: a jail with no such directory in it.
_HIDING = """
import os, runpy, sys
hidden = os.path.join(os.path.realpath(sys.argv[1]), "")
def hook(event, args):
    if event == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
        if os.path.realpath(os.fsdecode(args[0])).startswith(hidden):
            raise PermissionError(13, "the jail hides it", os.fsdecode(args[0]))
sys.addaudithook(hook)
sys.argv = sys.argv[2:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class Hiding(Confined):
    """A confined jail with no `hidden` directory in it, as a Linux jail has no home directory
    (and no secret) in it: the worker can open nothing under `hidden`."""

    def __init__(self, hidden: str) -> None:
        self._hidden = hidden

    async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
        def hidden(endpoint: str) -> list[str]:
            executable, isolated, *worker = argv_for(endpoint)
            return [executable, isolated, "-c", _HIDING, self._hidden, *worker]

        return await super().start(hidden, cwd=cwd)


class _Tripped:
    """A worker a `Tripping` jail started: `ended()` is why the jail ended it, once it has."""

    def __init__(self, process: Any) -> None:
        self.process = process
        self.endpoint: str = process.endpoint
        self.connection: socket.socket = process.connection
        self.why = ""

    def interrupt(self) -> bool:
        return bool(self.process.interrupt())

    def ended(self) -> str:
        return self.why

    async def stop(self) -> None:
        await self.process.stop()

    def report(self) -> Mapping[str, str]:
        return dict(self.process.report())

    def notice(self) -> str:
        return str(self.process.notice())

    def reads(self) -> tuple[str, ...]:
        return tuple(self.process.reads())

    def writes(self) -> tuple[str, ...]:
        return tuple(self.process.writes())


class Tripping(Confined):
    """A confined jail that can end its worker itself and say why, as a Linux `runner:confined` does
    when the host undoes one of its holds (its tripwire): between inputs, so the Python process finds
    the worker gone before the next one and tells that input why."""

    def __init__(self) -> None:
        self.started: list[_Tripped] = []

    async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> _Tripped:
        started = _Tripped(await super().start(argv_for, cwd=cwd))
        self.started.append(started)
        return started

    async def trip(self, why: str) -> None:
        """End the running worker, as the tripwire does, and wait until the host's end of its
        socket has heard it go."""
        started = self.started[-1]
        started.why = why
        await started.process.stop()
        await asyncio.sleep(0.2)  # the event loop reads the socket's end


class Writing(Hiding):
    """A `Hiding` jail that lets an input write `roots` besides the project (brig's `write`)."""

    def __init__(self, hidden: str, roots: Sequence[str]) -> None:
        super().__init__(hidden)
        self.writable = tuple(roots)


async def test_the_namespace_persists_and_the_last_expression_is_shown() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        assert await k.run("x = 20") == "(namespace: + x (int))"
        assert await k.run("print('hello')\nx + 22") == "hello\n42"


async def test_a_call_runs_its_code_and_the_namespace_holds_only_what_inputs_put_there() -> None:
    """The `python` tool's call (CONTRACTS.md: tools): `code` run as an input, answered with what
    the model reads and the files it opened; one with no `code` string runs nothing."""
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        assert PYTHON["name"] == "python" and PYTHON["parameters"]["required"] == ["code"]
        assert "Path(p).read_text()" in k.instructions() and "unjailed" in k.instructions()
        assert await k.call({"code": "1 + 1"}) == {"content": "2", "touched": []}
        assert await k.call({"source": "1"}) == {
            "content": "error: python takes `code`, the Python to run, as a string"
        }
        assert shown_call({"code": "\nx = 1\ny = 2\n"}) == {
            "title": "Run this python code?",
            "lines": ["x = 1", "y = 2"],
            "language": "python",
        }
        names = await k.run("sorted(n for n in globals() if not n.startswith('__'))")
        assert names == "[]"  # nothing of the host's in it: plain Python


async def test_a_confined_python_process_says_so_and_tells_the_model_it_runs_in_a_jail() -> None:
    async with _process(Confined(), PythonProcessConfig()) as k:
        assert k.confined and "runs in a jail" in k.instructions()
        assert await k.run("6 * 7") == "42"


async def test_an_input_too_long_to_send_whole_comes_back_capped_and_the_python_process_carries_on() -> None:
    """20,000 emoji are 240 KB as JSON, and a traceback has no length of its own: both used to
    overrun the host's line limit and leave the stream out of step for every later input."""
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        await k.run("kept = 1")
        emoji = await k.run("print('\\N{GRINNING FACE}' * 30000 + 'the end')")
        # the start and the end are kept (a summary is last), and the whole is saved for an input
        assert emoji.startswith("\N{GRINNING FACE}" * 100) and emoji.endswith("the end")
        cut = re.search(r"\[10008 characters cut here; all of it is in (\S+)\]", emoji)
        assert cut is not None and len(emoji) < 20_200
        assert Path(cut.group(1)).read_text(encoding="utf-8").startswith("\N{GRINNING FACE}" * 30000)
        huge = await k.run("raise Exception('x' * 100000)")
        assert huge.startswith("Traceback") and "characters cut here" in huge and len(huge) < 20_200
        assert huge.endswith("x" * 100)  # the end of the error, where its message is
        assert await k.run("kept + 1") == "2"  # the same worker, its namespace intact


async def test_an_answer_that_cannot_be_read_restarts_the_python_process_instead_of_raising() -> None:
    """A worker that sends what the host can't read (here, a line that is not JSON) is replaced,
    and the input says so: nothing escapes `run` to end the session."""
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        await k.run("x = 1")
        garbled = await k.run(
            "import gc\n"
            "channel = next(o for o in gc.get_objects() if type(o).__name__ == '_Channel')\n"
            "channel._conn.sendall(b'not json\\n')"
        )
        assert garbled.startswith("error: the REPL's answer to this input could not be read"), garbled
        again = await k.run("'x' in globals()")
        assert again.startswith("(the REPL was started again") and again.endswith("False")


async def test_the_python_process_builds_its_command_from_the_endpoint_the_runner_chose_and_dials_it() -> (
    None
):
    """TASK-0179: the runner reserves the socket, the Python process puts it in the worker's argv
    and dials the one the started program names."""

    class Choosing(Unjailed):
        def __init__(self) -> None:
            super().__init__()
            self.argvs: list[list[str]] = []
            self.started: list[Any] = []

        async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
            def recorded(endpoint: str) -> Sequence[str]:
                self.argvs.append(list(argv_for(endpoint)))
                return self.argvs[-1]

            self.started.append(await super().start(recorded, cwd=cwd))
            return self.started[-1]

    jail = Choosing()
    async with _process(jail, PythonProcessConfig()) as k:
        assert await k.run("1 + 1") == "2"
        (argv,) = jail.argvs
        (started,) = jail.started
        assert argv[-1] == started.endpoint and started.endpoint.endswith(".sock")
        assert Path(started.endpoint).exists()
    assert not Path(started.endpoint).exists()  # its stop removed the directory the runner made


async def test_the_python_process_uses_the_runners_connection_and_never_dials_the_endpoint() -> None:
    """TASK-0079.31: a jailed program can swap its socket for a link to another one once it is
    ready. The runner hands over the connection it made, and the Python process speaks over that."""
    decoys: list[int] = []

    async def decoy_connected(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        decoys.append(1)
        writer.close()

    short = Path(_short_dir())
    server = await asyncio.start_unix_server(decoy_connected, path=str(short / "decoy.sock"))

    class Swapping(Unjailed):
        async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
            started = await super().start(argv_for, cwd=cwd)
            Path(started.endpoint).unlink()
            Path(started.endpoint).symlink_to(short / "decoy.sock")
            return started

    try:
        async with _process(Swapping(), PythonProcessConfig()) as k:
            assert await k.run("6 * 7") == "42"
            assert decoys == []
    finally:
        server.close()
        shutil.rmtree(short, ignore_errors=True)


async def test_a_python_process_that_cannot_start_again_says_so_as_the_input_and_tries_again_next_time() -> (
    None
):
    class Flaky(Unjailed):
        def __init__(self) -> None:
            super().__init__()
            self.refuse = False

        async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
            if self.refuse:
                raise RuntimeError("the jail is broken")
            return await super().start(argv_for, cwd=cwd)

    jail = Flaky()
    async with _process(jail, PythonProcessConfig()) as k:
        assert "ended" in await k.run("import os; os._exit(3)")
        jail.refuse = True
        refused = await k.run("1 + 1")
        assert refused.startswith("error: the REPL could not be started again (the jail is broken)")
        jail.refuse = False
        assert (await k.run("1 + 1")).endswith("2")


async def test_an_unjailed_input_does_not_inherit_a_claude_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "not-a-real-token")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://not-a-real-endpoint")
    monkeypatch.setenv("CLAUDE_CODE_MESSAGING_TOKEN", "not-a-real-token")  # a launching Claude Code's
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("BH_02_TEST_KEPT", "yes")
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        ran = await k.run(
            "import os\n"
            "sorted(n for n in os.environ if n.startswith(('CLAUDE', 'ANTHROPIC_'))), "
            "os.environ.get('BH_02_TEST_KEPT')"
        )
        assert (
            ran == "(namespace: + os (module))\n([], 'yes')"
        )  # Claude's variables are the host's; the rest is inherited


async def test_an_interrupted_input_stops_and_the_namespace_survives() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        await k.run("kept = 'still here'")
        spinning = asyncio.create_task(k.run("while True: pass"))
        await asyncio.sleep(0.3)
        spinning.cancel()
        await asyncio.gather(spinning, return_exceptions=True)
        assert await k.run("kept") == "'still here'"


async def test_errors_come_back_as_text_and_a_dead_worker_is_started_again() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        failed = await k.run("1/0")
        assert "ZeroDivisionError" in failed
        assert "worker.py" not in failed and 'File "<input 1>", line 1' in failed  # the input's own
        deep = await k.run("def f():\n    open('/nonexistent/x')\nf()")
        assert deep.startswith("(namespace: + f() (function))\nTraceback (most recent call last):")
        assert "worker.py" not in deep and deep.count('File "<input 2>"') == 2
        missing = await k.run("undefined_name")
        assert "NameError" in missing and "undefined_name" in missing
        await k.run("x = 1")
        died = await k.run("import os; os._exit(3)")
        assert "ended" in died
        again = await k.run("'x' in globals()")
        assert again.startswith("(the REPL was started again") and again.endswith("False")


class Ending(Unjailed):
    """A jail that ends its worker itself and says why (`started.ended()`), as a Linux
    `runner:confined` does when the host undoes one of its holds."""

    def __init__(self) -> None:
        super().__init__()
        self.why = ""

    async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
        started = await super().start(argv_for, cwd=cwd)
        jail = self

        class Said:
            endpoint: str = started.endpoint
            connection: socket.socket = started.connection

            def interrupt(self) -> bool:
                return started.interrupt()

            def ended(self) -> str:
                return jail.why

            async def stop(self) -> None:
                jail.why = ""
                await started.stop()

            def report(self) -> Mapping[str, str]:
                return dict(started.report())

            def notice(self) -> str:
                return str(started.notice())

            def reads(self) -> tuple[str, ...]:
                return tuple(started.reads())

            def writes(self) -> tuple[str, ...]:
                return tuple(started.writes())

        return Said()


async def test_a_worker_its_jail_ended_between_inputs_is_started_again_for_the_next() -> None:
    """The jail can say it ended the worker before the end of its socket has reached the Python process
    (nothing has run on bh-02's event loop since): the next input still runs, in a new worker,
    told why, and is not sent to the one that ended."""
    jail = Ending()
    async with _process(jail, PythonProcessConfig()) as k:
        pid = int((await k.run("import os; x = 1; os.getpid()")).rpartition("\n")[2])
        jail.why = "something on the host replaced /p/.git/config"
        os.killpg(pid, 9)
        time.sleep(0.5)  # the worker is gone, and the event loop has not run since
        again = await k.run("'x' in globals()")
        assert again.startswith(
            "(the REPL was started again, because something on the host replaced /p/.git/config"
        ), again
        assert again.endswith("False")


class _Brokers:
    """The `tools`, `system` and `access` values as the python row needs them: what it registered,
    by name, and an `access` that refuses every write (`refusing`) and keeps what it was asked."""

    def __init__(self, refusing: str | None = None) -> None:
        self.tools: dict[str, tuple[Mapping[str, Any], Any, dict[str, Any]]] = {}
        self.sections: dict[str, Any] = {}
        self.refusing = refusing
        self.asked: list[tuple[str, str]] = []

    def asking(self) -> tuple[str, ...]:
        return ("write",) if self.refusing else ()

    def refusal(self, kind: str, path: str) -> str | None:
        self.asked.append((kind, path))
        return self.refusing

    def register(self, spec: Mapping[str, Any], run: Any, **how: Any) -> Any:
        self.tools[str(spec["name"])] = (spec, run, how)
        return lambda: self.tools.pop(str(spec["name"]), None)

    def specs(self) -> list[Mapping[str, Any]]:
        return [spec for spec, _, _ in self.tools.values()]

    async def call(self, name: str, input: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"content": f"no loop here to call {name}", "failed": True}

    def add(self, name: str, section: Any) -> Any:
        self.sections[name] = section
        return lambda: self.sections.pop(name, None)


class _Carrying:
    """The `carried` value as the python row needs it: the functions added, by their remover."""

    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, fn: Any) -> Any:
        self.added.append(fn)
        return lambda: self.added.remove(fn)


async def test_the_row_starts_the_worker_registers_python_and_leaving_stops_it() -> None:
    """The python row registers `python` with `tools` (its call, shown as its code, run in the
    runner) and what the model is told about it as the `system` section `python`, asks `access`
    before an input writes a project file, and registers its process's stop for `/release`; the
    registrations leave with the row, and so does the worker."""
    brokers = _Brokers(refusing="not here")
    carrying = _Carrying()
    runner = Runner(Unjailed())

    @component(provide=(RUNNER, APPROVAL, TOOLS, SYSTEM, ACCESS, CARRIED))
    def around(ctx: Context, config: None) -> None:
        ctx.set(CARRIED, carrying)
        ctx.set(RUNNER, runner)
        ctx.set(APPROVAL, Approval(runner))
        ctx.set(TOOLS, brokers)
        ctx.set(SYSTEM, brokers)
        ctx.set(ACCESS, brokers)

    rt = Runtime()
    rt.root.use(around)
    row = rt.root.use(tool)
    assert isinstance(row, Fiber)
    await rt.settle()
    assert row.outcome is None
    k = brokers.tools["python"][1].__self__  # the process the row entered: its call is registered
    spec, run, how = brokers.tools["python"]
    assert spec is PYTHON and run == k.call
    assert how == {"show": shown_call, "seconds": 600.0, "end": k.end_input}  # an input's time limit
    assert brokers.sections["python"]() == k.instructions()
    assert carrying.added == [k.carried]  # what /compact says of the namespace
    pid = int((await run({"code": "import os; os.getpid()"}))["content"].rpartition("\n")[2])
    assert not k.confined and k.report() == UNENFORCED
    probe = Path("bh-02-refused-probe.txt").resolve()  # under the row's root, the working directory
    refused = await run({"code": f"open({str(probe)!r}, 'w')"})
    assert brokers.asked == [("write", str(probe))] and not probe.exists()
    assert refused["content"].endswith(f"(bh-02 refused to let this input write {probe}: not here)")
    assert (await runner.release()).startswith("The Python process is stopped")  # its own, on /release
    pid = int(
        (await run({"code": "import os; os.getpid()"}))["content"].rsplit("\n", 1)[-1]
    )  # the next input starts one
    row.retire()
    await row
    await rt.settle()
    assert brokers.tools == {} and brokers.sections == {}
    assert await runner.release() == ""  # the row's stop left with it
    await asyncio.sleep(0.1)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError("the worker outlived its row")
    await rt.shutdown()


class _Counted(Unjailed):
    """The unjailed mechanism, keeping every worker it started; `held` keeps the next start from
    returning until it is set."""

    def __init__(self) -> None:
        self.started: list[Any] = []
        self.held: asyncio.Event | None = None
        self.starting = asyncio.Event()

    async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
        started = await super().start(argv_for, cwd=cwd)
        self.started.append(started)
        if (held := self.held) is not None:
            self.starting.set()
            await held.wait()
        return started


async def _row_up(runner: Runner) -> tuple[Runtime, Fiber, _Brokers]:
    """The python row, up over `runner` and what else it needs."""
    brokers, carrying = _Brokers(), _Carrying()

    @component(provide=(RUNNER, APPROVAL, TOOLS, SYSTEM, ACCESS, CARRIED))
    def around(ctx: Context, config: None) -> None:
        ctx.set(CARRIED, carrying)
        ctx.set(RUNNER, runner)
        ctx.set(APPROVAL, Approval(runner))
        ctx.set(TOOLS, brokers)
        ctx.set(SYSTEM, brokers)
        ctx.set(ACCESS, brokers)

    rt = Runtime()
    rt.root.use(around)
    row = rt.root.use(tool)
    assert isinstance(row, Fiber)
    await rt.settle()
    return rt, row, brokers


async def _stopped(started: Sequence[Any]) -> None:
    """Every worker in `started` has ended."""
    async with asyncio.timeout(5):
        for one in started:
            await one.stopped()


async def test_a_call_held_past_its_row_s_leaving_starts_no_worker() -> None:
    """The loop takes the tool before the person is asked, so a call can reach a python row's
    process after the row left (a restart, a layer edit): it runs nothing and starts nothing,
    since no inverse is left that would stop what it started."""
    mechanism = _Counted()
    rt, row, brokers = await _row_up(Runner(mechanism))
    run = brokers.tools["python"][1]  # held, as a pending approval holds it
    row.retire()
    await row
    await rt.settle()
    answered = await run({"code": "1 + 1"})
    assert "this input did not run" in answered["content"], answered
    assert len(mechanism.started) == 1
    await _stopped(mechanism.started)
    await rt.shutdown()


async def test_a_row_that_leaves_while_a_worker_is_starting_stops_that_one_too() -> None:
    mechanism = _Counted()
    runner = Runner(mechanism)
    rt, row, brokers = await _row_up(runner)
    run = brokers.tools["python"][1]
    await runner.release()  # so that the next input starts a worker
    mechanism.held = asyncio.Event()
    calling = asyncio.ensure_future(run({"code": "1 + 1"}))
    await mechanism.starting.wait()
    row.retire()
    await asyncio.sleep(0.05)  # the row's leaving reaches its process's stop
    mechanism.held.set()
    async with asyncio.timeout(10):
        await row
        await rt.settle()
        answered = await calling
    assert "this input did not run" in answered["content"], answered
    assert len(mechanism.started) == 2
    await _stopped(mechanism.started)
    await rt.shutdown()


async def test_a_row_that_leaves_while_an_ended_worker_is_being_stopped_starts_no_other() -> None:
    """A call whose worker ended between inputs stops it before it starts another; a row that
    leaves during that stop has nothing left to stop a new worker, so none is started."""
    mechanism = _Counted()
    stopping, released = asyncio.Event(), asyncio.Event()

    class Ending(_Counted):
        async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
            started = await mechanism.start(argv_for, cwd=cwd)

            class Ended:
                """A worker its jail has ended, whose first stop waits."""

                def __getattr__(self, name: str) -> Any:
                    return getattr(started, name)

                def ended(self) -> str:
                    return "its jail ended it"

                async def stop(self) -> None:
                    if not stopping.is_set():
                        stopping.set()
                        await released.wait()
                    await started.stop()

            return Ended()

    rt, row, brokers = await _row_up(Runner(Ending()))
    run = brokers.tools["python"][1]
    async with asyncio.timeout(10):
        calling = asyncio.ensure_future(run({"code": "1 + 1"}))
        await stopping.wait()
        row.retire()
        await row
        await rt.settle()
        released.set()
        answered = await calling
    assert "this input did not run" in answered["content"], answered
    assert len(mechanism.started) == 1
    await _stopped(mechanism.started)
    await rt.shutdown()


async def test_a_worker_the_row_could_not_connect_to_is_stopped() -> None:
    """A setup that raises has yielded no inverse for the worker it started, so the process stops
    it itself."""
    mechanism = _Counted()

    class Unconnected(_Counted):
        async def start(self, argv_for: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
            started = await mechanism.start(argv_for, cwd=cwd)

            class Broken:
                @property
                def connection(self) -> socket.socket:
                    raise OSError("no way in")

                async def stop(self) -> None:
                    await started.stop()

            return Broken()

    rt, row, _ = await _row_up(Runner(Unconnected()))
    assert "no way in" in str(row.outcome)
    await _stopped(mechanism.started)
    await rt.shutdown()


async def test_a_worker_whose_host_goes_away_ends_even_mid_input() -> None:
    """If bh-02 dies while an input spins, the worker must not outlive it."""
    short = tempfile.mkdtemp(prefix="bh-t-", dir="/tmp")  # a socket path must fit in ~100 bytes
    started = await Unjailed().start(worker_argv, cwd=short)
    reader, writer = await asyncio.open_unix_connection(sock=started.connection)
    writer.write(b'{"op": "hello"}\n{"op": "exec", "code": "while True: pass"}\n')
    await writer.drain()
    await asyncio.sleep(0.2)
    writer.close()  # the host goes away mid-input
    try:
        await asyncio.wait_for(started.stopped(), 5)
    finally:
        await started.stop()
        shutil.rmtree(short, ignore_errors=True)


def _short_dir() -> str:
    return tempfile.mkdtemp(prefix="bh-kt-", dir="/tmp")  # a Unix socket path must be short


async def test_a_worker_nobody_says_hello_to_exits_by_itself() -> None:
    """A host killed while starting its worker never connects: the worker gives up, rather
    than wait in `accept` for ever."""
    where = _short_dir()
    try:
        worker = await asyncio.create_subprocess_exec(*worker_argv(f"{where}/k.sock"), "0.5")
        async with asyncio.timeout(10):
            assert await worker.wait() == 0
    finally:
        shutil.rmtree(where, ignore_errors=True)


async def test_a_worker_whose_parent_is_gone_before_its_hello_exits() -> None:
    """The unjailed case: bh-02 (the parent) killed mid-start leaves the worker to init."""
    where = _short_dir()
    starter = (
        "import subprocess, sys\n"
        "import os, time\n"
        "p = subprocess.Popen(sys.argv[1:], start_new_session=True, stdout=subprocess.DEVNULL)\n"
        "while not os.path.exists(sys.argv[-1]): time.sleep(0.02)\n"  # listening: mid-start
        "print(p.pid, flush=True)\n"
    )
    try:
        parent = await asyncio.create_subprocess_exec(
            sys.executable, "-c", starter, *worker_argv(f"{where}/k.sock"), stdout=asyncio.subprocess.PIPE
        )
        out, _ = await parent.communicate()
        pid = int(out)
        started = asyncio.get_running_loop().time()
        async with asyncio.timeout(10):
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break  # gone (init reaps it)
                await asyncio.sleep(0.1)
        assert asyncio.get_running_loop().time() - started < 5  # its parent, not its deadline
    finally:
        shutil.rmtree(where, ignore_errors=True)


async def test_touched_is_normalised_so_a_path_cannot_climb_out_of_the_project(tmp_path: Path) -> None:
    """The worker is the model's process, so what it says it opened is matched, never trusted: an
    input that writes into the worker's own record a path that climbs out of the project is not
    believed."""
    root = tmp_path.resolve()
    forged = str(root / ".." / "elsewhere" / "id_test")
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        await k.run(
            "import gc\n"
            "worker = next(o for o in gc.get_objects() if type(o).__name__ == '_Repl')\n"
            f"worker._touched[{forged!r}] = None\n"
            f"worker._touched[{str(root / 'a' / '..' / 'b.md')!r}] = None"
        )
        assert k.touched() == (str(root / "b.md"),)


class Holding(Unjailed):
    """A mechanism that holds something on the host while it runs, and says what `release` freed."""

    def __init__(self) -> None:
        self.released = 0

    async def release(self) -> str:
        self.released += 1
        return "Nothing holds /w/private.txt until the next input."


async def test_release_ends_the_worker_now_and_the_next_input_starts_another() -> None:
    """`/release`: the runner asks the python row's process to stop (`stopped`, registered with
    `on_release`), so its jail lets go of what it holds on the host, then says what it freed; the
    next input starts a new worker, told its variables went, and ends the release."""
    runner = Runner(Holding())
    async with _process(runner, PythonProcessConfig()) as k:
        runner.on_release(k.stopped)
        await k.run("kept = 1")
        said = await runner.release()
        assert said.startswith("The Python process is stopped")
        assert said.endswith("Nothing holds /w/private.txt until the next input.")
        assert runner.released()
        again = await k.run("'kept' in globals()")
        assert again.startswith("(the REPL was started again") and again.endswith("False")
        assert not runner.released()
        assert await k.stopped() != "" and await k.stopped() == ""  # stopped once: nothing more to say


async def test_release_while_an_input_runs_leaves_it_alone_and_says_so() -> None:
    async with _process(Holding(), PythonProcessConfig()) as k:
        running = asyncio.ensure_future(k.run("import time; time.sleep(1); 'done'"))
        await asyncio.sleep(0.3)
        said = await k.stopped()
        assert "An input is running" in said
        assert await running == "(namespace: + time (module))\n'done'"


class Counting(Confined):
    """A jail whose every start is what it is anew, as a Linux jail's is (its reads name the
    program's own directory): the n-th program it starts reads `/start/n`, may write `/root/n`,
    and has a notice and an `fs_read` grade of its own."""

    def __init__(self) -> None:
        self.starts = 0

    async def start(self, build: Callable[[str], Sequence[str]], *, cwd: str) -> Any:
        self.starts += 1
        n = self.starts
        started = await Unjailed.start(self, build, cwd=cwd)
        report = {**_CONFINED, "fs_read": f"grade {n}"}
        return Told(
            started, report=report, notice=f"notice {n}", reads=(f"/start/{n}",), writes=(f"/root/{n}",)
        )


async def test_the_python_process_tells_its_own_worker_s_jail_whatever_else_the_jail_starts() -> None:
    """One jail starts more than one program (the extensions process is another): what each
    start is stays with it, and the Python process's `reads()`, `notice()` and `report()`, and so what
    the model is told, are its own worker's. Another program starting changes none of them, nor
    does the worker stopping for `/release`, until the next input starts a new one."""
    jail = Counting()
    async with _process(jail, PythonProcessConfig()) as k:
        told = k.instructions()
        assert "/start/1" in told
        assert (k.reads(), k.notice(), k.report()["fs_read"]) == (("/start/1",), "notice 1", "grade 1")
        short = tempfile.mkdtemp(prefix="bh-t-", dir="/tmp")  # the other program's own cwd
        other = await jail.start(worker_argv, cwd=short)  # another program
        try:
            assert (k.reads(), k.notice(), k.report()["fs_read"]) == (("/start/1",), "notice 1", "grade 1")
            assert k.instructions() == told
        finally:
            await other.stop()
            shutil.rmtree(short, ignore_errors=True)
        await k.stopped()
        assert k.instructions() == told  # stopped, its worker is still what the model was told
        await k.run("1")  # the next input starts a new worker, in a start of its own
        assert (k.reads(), k.notice()) == (("/start/3",), "notice 3")


class _Gate:
    """An `access` value asking about `kinds`, refusing the files named in `refuse` (by name), and
    keeping every question it was asked, as (kind, file name)."""

    def __init__(self, kinds: tuple[str, ...], refuse: Mapping[str, str]) -> None:
        self.kinds = kinds
        self.refuse = refuse
        self.asked: list[tuple[str, str]] = []

    def asking(self) -> tuple[str, ...]:
        return self.kinds

    def refusal(self, kind: str, path: str) -> str | None:
        self.asked.append((kind, os.path.basename(path)))
        return self.refuse.get(os.path.basename(path))


async def test_an_input_asks_before_it_writes_a_project_file_and_a_refusal_stops_the_write(
    tmp_path: Path,
) -> None:
    """Before an input's own Python opens a project file to write it, the worker asks `access`
    (once per file an input): a refusal is a PermissionError at the input's own line, the file
    untouched, and is told after the output too; the refused file is among what it touched."""
    gate = _Gate(("write",), {"guarded.txt": "read src/CLAUDE.md first"})
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path)), gate) as k:
        assert await k.run("open('free.txt', 'w').write('a'); open('free.txt', 'a').write('b')") == "1"
        refused = await k.call({"code": "x = 1\nopen('guarded.txt', 'w').write('no')"})
    guarded = tmp_path.resolve() / "guarded.txt"
    content = refused["content"]
    assert 'File "<input 2>", line 2, in <module>' in content and "worker.py" not in content
    refusal = "bh-02 refused to let this input write this file: read src/CLAUDE.md first"
    assert f"PermissionError: [Errno 13] {refusal}" in content
    assert content.endswith(f"(bh-02 refused to let this input write {guarded}: read src/CLAUDE.md first)")
    assert refused["touched"] == [str(guarded)] and not guarded.exists()
    assert gate.asked == [("write", "free.txt"), ("write", "guarded.txt")]  # free.txt once in its input


async def test_a_refusal_the_input_caught_is_still_told_with_its_result(tmp_path: Path) -> None:
    """An input's code may catch the error (`except OSError: pass`): the write still doesn't
    happen, and the model is told of it after the output, so it never passes unseen."""
    gate = _Gate(("write",), {"guarded.txt": "not yet"})
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path)), gate) as k:
        said = await k.run("try:\n    open('guarded.txt', 'w')\nexcept OSError:\n    pass\n'carried on'")
    guarded = tmp_path.resolve() / "guarded.txt"
    assert said == f"'carried on'\n(bh-02 refused to let this input write {guarded}: not yet)"


async def test_only_the_kinds_of_opening_a_row_asks_about_are_asked_and_only_in_the_project(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """No row asking about writes: a write goes ahead unasked. Reads asked about: a read is, and
    `r+` asks both when both are asked about. A file outside the project is never asked about."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "secret.txt").write_text("s")
    (project / "both.txt").write_text("b")
    outside = tmp_path_factory.mktemp("outside") / "elsewhere.txt"
    reads = _Gate(("read",), {"secret.txt": "not this one"})
    async with _process(Unjailed(), PythonProcessConfig(root=str(project)), reads) as k:
        assert await k.run("open('new.txt', 'w').write('n')") == "1"
        said = await k.run(f"open({str(outside)!r}, 'w').write('o'); open('secret.txt').read()")
    assert reads.asked == [("read", "secret.txt")] and "PermissionError" in said
    both = _Gate(("read", "write"), {})
    async with _process(Unjailed(), PythonProcessConfig(root=str(project)), both) as k:
        assert await k.run("open('both.txt', 'r+').read()") == "'b'"
    assert both.asked == [("read", "both.txt"), ("write", "both.txt")]
    none = _Gate((), {"new.txt": "never asked"})
    async with _process(Unjailed(), PythonProcessConfig(root=str(project)), none) as k:
        assert await k.run("open('new.txt', 'w').write('again')") == "5"
    assert none.asked == []


class _Offering:
    """The `tools` value as an input's functions see it: the specs there are (`python` among
    them, which an input is never offered), and each call run as the loop would, kept here."""

    def __init__(self, *names: str) -> None:
        self.names = list(names)
        self.calls: list[tuple[str, Mapping[str, Any]]] = []

    def specs(self) -> list[Mapping[str, Any]]:
        said = {
            "type": "object",
            "properties": {"text": {"type": "string"}, "times": {"type": "integer"}},
            "required": ["text"],
        }
        return [
            PYTHON,
            *({"name": name, "description": f"The {name} tool.", "parameters": said} for name in self.names),
        ]

    async def call(self, name: str, input: Mapping[str, Any]) -> Mapping[str, Any]:
        self.calls.append((name, dict(input)))
        if input.get("text") == "no":
            return {"content": "denied: the person said no to this call", "failed": True}
        return {"content": f"{name}: {input.get('text')}", "failed": False}


async def test_bh_02_s_other_tools_are_functions_an_input_calls_as_the_model_would() -> None:
    """Every registered tool but `python` is `tools.NAME(...)` in the namespace: a call goes to
    the `tools` value (which runs it as the model's own calls run), its result comes back as
    text, and one that did not run raises `tools.Error`. The first input says which there are;
    a later one says what changed; an input that binds `tools` itself keeps its own."""
    offering = _Offering("echo")
    async with _process(Unjailed(), PythonProcessConfig(), tools=offering) as k:
        first = await k.run("tools.echo(text='hi')")
        assert first == (
            "(bh-02's other tools, run by bh-02 when you call one: tools.echo; help(tools.NAME) "
            "says what one takes)\n'echo: hi'"
        )
        assert offering.calls == [("echo", {"text": "hi"})]
        caught = await k.run(
            "try:\n    tools.echo(text='no')\nexcept tools.Error as error:\n    print(error)"
        )
        assert caught == "denied: the person said no to this call"
        assert "no tool 'python'" in await k.run("tools.python")  # its own tool is not offered
        assert "The echo tool." in await k.run(
            "help(tools.echo)"
        ) and "text (string, required)" in await k.run("print(tools.echo.__doc__)")
        offering.names = ["shout"]
        changed = await k.run("sorted(dir(tools))")
        assert changed == (
            "(bh-02's tools in your namespace changed: tools.shout added; tools.echo removed)\n['shout']"
        )
        assert await k.run("tools = 'mine'") == "(namespace: + tools (str, 4 chars))"
        offering.names = ["echo", "shout"]
        kept = await k.run("tools")
        assert kept.endswith("'mine'")  # bound by an input: left as it is
        offering.names = []
        assert (
            await k.run("del tools")
            == "(bh-02's tools in your namespace changed: tools.echo, tools.shout removed)\n"
            "(namespace: - tools)"
        )
        assert "NameError" in await k.run("tools")  # none to offer: no `tools` at all


async def test_with_no_tools_to_offer_the_namespace_has_no_tools() -> None:
    async with _process(Unjailed(), PythonProcessConfig(), tools=_Offering()) as k:
        assert await k.run("'tools' in globals()") == "False"


_CLEAN_FUNCTION = '''\
def clean(a: int) -> int:
    """Give it back.

    Use::

        clean(1)
    """
    return a
'''
_STRICT = (
    '''\
try:
    import nosuchmodule_bh
except ModuleNotFoundError:  # the REPL can't import it either, and mypy says so
    pass


def untyped(a, b):
    """Add.

    Use::

        untyped(1, 2)
    """
    return a + b


def wrong(a: int) -> int:
    """Add a string.

    Use::

        wrong(1)
    """
    return a + "x"


'''
    + _CLEAN_FUNCTION
)


async def test_a_startup_file_is_type_checked_strictly_and_the_aside_names_the_codes_not_the_messages(
    tmp_path: Path,
) -> None:
    """An untyped function, a type error, an import mypy can't find (in the file, not in a function) and a
    clean function: each told function that misses with its mypy codes, the file's own after them, and
    nothing mypy wrote; the file still ran and its functions work."""
    _project_s(tmp_path, _STRICT)
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("clean(1)")
    assert first == (
        "(.bh-02/startup.py ran first: functions untyped(a, b), wrong(a), clean(a). "
        ".bh-02/startup.py findings: untyped no-untyped-def; wrong operator; "
        "elsewhere in the file: import-not-found)\n1"
    )
    assert "Incompatible" not in first and "Cannot find" not in first and "nosuchmodule" not in first


async def test_an_import_the_repl_can_not_make_is_import_not_found_to_mypy_too(tmp_path: Path) -> None:
    """The same imports are found by mypy and by the REPL: a module beside the startup file and one in
    the project are neither (the REPL is `python -I`), and a startup file that guards the import runs,
    and is told so by mypy all the same."""
    (tmp_path / "helper_bh.py").write_text("VALUE = 1\n")
    (tmp_path / ".bh-02").mkdir()
    (tmp_path / ".bh-02" / "helper_bh.py").write_text("VALUE = 1\n")
    guarded = "try:\n    import helper_bh\nexcept ModuleNotFoundError:\n    helper_bh = None\n\n\n"
    _project_s(tmp_path, guarded + _CLEAN_FUNCTION)
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("repr(helper_bh)")
    assert first == (
        "(.bh-02/startup.py ran first: functions clean(a). "
        ".bh-02/startup.py findings: elsewhere in the file: import-not-found)\n'None'"
    )


async def test_a_name_the_repl_provides_is_declared_with_a_bare_annotation_and_the_repl_s_own_stays(
    tmp_path: Path,
) -> None:
    """`tools: Any` binds nothing when the file runs, so `tools` is still the REPL's, bh-02's tools as
    functions, and a function of the file calls through it; mypy, which can't see the REPL, is
    satisfied by the declaration. Without it the function that uses `tools` is a `name-defined`."""
    declaration = "from typing import Any\n\ntools: Any\n\n\n"
    function = (
        "def echo(text: str) -> str:\n"
        '    """Call the echo tool.\n\n    Use::\n\n        echo("hi")\n    """\n'
        "    return str(tools.echo(text=text))\n"
    )
    offering = _Offering("echo")
    _project_s(tmp_path, declaration + function)
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path)), tools=offering) as k:
        first = await k.run("echo('hi')")
        assert first == (
            "(.bh-02/startup.py ran first: functions echo(text))\n"
            "(bh-02's other tools, run by bh-02 when you call one: tools.echo; help(tools.NAME) "
            "says what one takes)\n'echo: hi'"
        )
        assert await k.run("type(tools).__name__") == "'_Offered'"  # the REPL's own, not the annotation
        assert offering.calls == [("echo", {"text": "hi"})]
    _project_s(tmp_path, function)
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path)), tools=_Offering("echo")) as k:
        undeclared = await k.run("1")
    assert ".bh-02/startup.py findings: echo name-defined" in undeclared


async def test_mypy_keeps_its_cache_in_the_project_where_git_ignores_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default: `.bh-02/mypy_cache` under the root, which mypy fills and marks ignored itself (a
    `.gitignore` of `*`), so the project's own `.gitignore` is not touched and nothing shows as new."""
    monkeypatch.delenv("BH_TEST_MYPY_CACHE")  # conftest's shared cache is for the other tests
    _project_s(tmp_path, _CLEAN_FUNCTION)
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        await k.run("1")
    cache = tmp_path / ".bh-02" / "mypy_cache"
    assert (cache / ".gitignore").read_text().rstrip().endswith("*")
    assert not (tmp_path / ".mypy_cache").exists()  # the project's own mypy keeps its cache there, apart
    assert sorted(each.name for each in (tmp_path / ".bh-02").iterdir()) == ["mypy_cache", "startup.py"]


def test_mypy_cache_is_a_config_key_and_a_directory_name() -> None:
    assert PythonProcessConfig().mypy_cache == ".bh-02/mypy_cache"
    assert PythonProcessConfig(mypy_cache="/var/cache/bh-02/mypy").mypy_cache == "/var/cache/bh-02/mypy"
    for bad in ("", None, 3, [".bh-02"]):
        with pytest.raises(TypeError, match="`mypy_cache` must be a directory name"):
            PythonProcessConfig(mypy_cache=bad)  # type: ignore[arg-type]


async def test_carried_says_what_the_namespace_holds_by_type_size_and_signature() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        assert k.carried() == ""  # the worker is up, and holds nothing yet
        await k.run(
            "hits = [1, 2, 3]\n_hidden = 1\nword = 'abc'\n"
            "def edit(path, old, new): ...\n"
            "class Box: ...\n"
            "import json\n"
            "class Loud:\n    def __repr__(self): return 'SECRET-REPR'\n"
            "loud = Loud()\n"
        )
        line = k.carried()
        assert line == (
            "the python REPL holds: hits (list, 3 items), word (str, 3 chars), edit(path, old, new) "
            "(function), Box() (class), json (module), Loud() (class), loud (Loud)"
        )
        assert "SECRET-REPR" not in line and "_hidden" not in line
        out = await k.run("hits")
        assert out == "[1, 2, 3]"  # an input's output carries no listing


async def test_carried_is_empty_with_no_process_or_no_names() -> None:
    k = _process(Unjailed(), PythonProcessConfig())
    assert k.carried() == ""  # never started
    async with k:
        await k.run("x = 1")
        assert k.carried() == "the python REPL holds: x (int)"
        await k.run("del x")
        assert k.carried() == ""  # a worker that holds no names
        await k.run("y = 2")
        await k.stopped()  # `/release`
        assert k.carried() == ""
        await k.run("z = 3")  # a new worker
        assert k.carried() == "the python REPL holds: z (int)"


async def test_carried_is_empty_once_the_worker_has_ended_between_inputs() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        pid = int((await k.run("import os; hits = [1]; os.getpid()")).rpartition("\n")[2])
        assert "hits" in k.carried()
        os.killpg(pid, 9)
        async with asyncio.timeout(30):
            while k.carried():
                await asyncio.sleep(0.05)


async def test_carried_is_empty_once_the_jail_says_it_ended_the_worker() -> None:
    jail = Ending()
    async with _process(jail, PythonProcessConfig()) as k:
        await k.run("x = 1")
        jail.why = "the host replaced a file"
        assert k.carried() == ""


async def test_carried_leaves_out_the_functions_the_startup_files_told(tmp_path: Path) -> None:
    _project_s(tmp_path, "def sh(cmd):\n    return cmd\n\nTOOLS = 2\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        await k.run("mine = [1]\ndef own(a): ...")
        assert k.carried() == "the python REPL holds: TOOLS (int), mine (list, 1 item), own(a) (function)"


async def test_carried_says_how_many_names_were_left_out() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        await k.run("for n in range(300): globals()[f'name{n}'] = n")
        line = k.carried()
        assert line.startswith("the python REPL holds: n (int), name0 (int), name1 (int)")
        assert line.endswith(" more not listed") and len(line) < 3_100
        assert " (int), name" in line


async def test_the_namespace_listing_is_cleaned_and_read_as_data() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        await k.run("T = type('Wide\\x1b[31m\\nName', (), {})\nobj = T()\nglobals()['bad name'] = 1")
        line = k.carried()
        assert "\x1b" not in line and "\n" not in line and "bad name" not in line
        assert "obj (Wide[31mName)" in line


async def test_an_input_is_told_what_it_added_changed_and_removed() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        assert await k.run("x = [1]") == "(namespace: + x (list, 1 item))"
        assert await k.run("x.append(2)") == "(namespace: ~ x (list, 2 items))"
        assert await k.run("print('hi')") == "hi"  # binds nothing: adds nothing
        assert await k.run("del x") == "(namespace: - x)"
        loud = await k.run("class Loud:\n    def __repr__(self): return 'SECRET-REPR'\nloud = Loud()\nloud")
        assert (
            loud.startswith("(namespace: + Loud() (class), loud (Loud))\n")
            and "SECRET-REPR" in loud.split("\n", 1)[1]
        )
        assert "SECRET-REPR" not in loud.split("\n", 1)[0]


async def test_a_startup_file_s_functions_are_not_told_as_added_by_the_first_input(tmp_path: Path) -> None:
    _project_s(tmp_path, "def sh(cmd):\n    return cmd\n\nTOOLS = 2\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("mine = 1")
        assert first.endswith("\n(namespace: + mine (int))"), first
        assert (
            "sh(" not in first.rpartition("\n(namespace")[2]
            and "TOOLS" not in first.rpartition("\n(namespace")[2]
        )


async def test_the_first_input_of_a_new_repl_names_the_names_the_dead_one_held() -> None:
    jail = Ending()
    async with _process(jail, PythonProcessConfig()) as k:
        pid = int((await k.run("import os; hits = [1]; x = 1; os.getpid()")).rpartition("\n")[2])
        jail.why = "the host replaced a file"
        os.killpg(pid, 9)
        time.sleep(0.5)
        again = await k.run("y = 2")
        assert again.startswith(
            "(the REPL was started again, because the host replaced a file; what earlier inputs "
            "defined is gone. the earlier REPL's names are gone: os, hits, x)"
        ), again
        assert again.endswith("\n(namespace: + y (int))")
        assert await k.run("z = 3") == "(namespace: + z (int))"  # told once


async def test_a_fresh_repl_has_no_earlier_names_to_tell() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        assert await k.run("x = 1") == "(namespace: + x (int))"


async def _until(path: Path) -> None:
    """Return once an input has made `path`: it is running by then, so an interrupt reaches it."""
    async with asyncio.timeout(30):
        while not path.exists():
            await asyncio.sleep(0.01)


async def test_an_input_asked_to_end_keeps_what_it_printed_and_the_namespace(tmp_path: Path) -> None:
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path))) as k:
        running = asyncio.create_task(
            k.run("kept = 'still here'\nprint('half way')\nopen('running', 'w').close()\nwhile True: pass")
        )
        await _until(tmp_path / "running")
        k.end_input()
        said = await asyncio.wait_for(running, 30)
        assert "half way" in said and "KeyboardInterrupt" in said, said
        assert await k.run("kept") == "'still here'"


async def test_an_end_with_no_input_running_does_nothing() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        await k.run("kept = 1")
        k.end_input()
        assert await k.run("kept") == "1"


async def test_an_input_that_will_not_end_has_its_process_stopped_and_is_told(tmp_path: Path) -> None:
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path), grace=0.5)) as k:
        running = asyncio.create_task(
            k.run(
                # `running` is made inside the `try`: an interrupt that came between the file and the
                # `try` would end the input, and this one is to refuse to end
                "while True:\n    try:\n        open('running', 'w').close()\n        while True: pass\n"
                "    except KeyboardInterrupt:\n        pass"
            )
        )
        await _until(tmp_path / "running")
        k.end_input()
        said = await asyncio.wait_for(running, 30)
        assert "did not end within 0.5 seconds" in said and "its variables are gone" in said, said
        again = await k.run("1 + 1")
        assert again.startswith("(the REPL was started again") and again.endswith("2"), again


class _Slow(_Offering):
    """A `tools` value whose call never ends of itself: it says when it began and was cancelled."""

    def __init__(self) -> None:
        super().__init__("wait")
        self.began = asyncio.Event()
        self.cancelled = False

    async def call(self, name: str, input: Mapping[str, Any]) -> Mapping[str, Any]:
        self.began.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        raise AssertionError("unreachable")


async def test_an_input_ended_while_it_waits_on_a_tool_call_has_that_call_cancelled() -> None:
    slow = _Slow()
    async with _process(Unjailed(), PythonProcessConfig(), tools=slow) as k:
        running = asyncio.create_task(k.run("print('before')\ntools.wait(text='x')\nprint('after')"))
        await asyncio.wait_for(slow.began.wait(), 30)
        k.end_input()
        said = await asyncio.wait_for(running, 30)
        assert slow.cancelled
        assert "before" in said and "after" not in said and "KeyboardInterrupt" in said, said
        assert await k.run("1 + 1") == "2"


async def test_an_input_that_goes_on_after_an_end_makes_no_further_call(tmp_path: Path) -> None:
    slow = _Slow()
    async with _process(Unjailed(), PythonProcessConfig(root=str(tmp_path)), tools=slow) as k:
        running = asyncio.create_task(
            k.run(
                "try:\n    tools.wait(text='x')\nexcept BaseException:\n    pass\n"
                "try:\n    tools.wait(text='y')\nexcept tools.Error as error:\n    print(error)"
            )
        )
        await asyncio.wait_for(slow.began.wait(), 30)
        slow.began.clear()
        k.end_input()
        said = await asyncio.wait_for(running, 30)
        assert "so this call did not run" in said and not slow.began.is_set(), said


async def test_an_end_during_a_startup_file_keeps_the_input_after_it_from_running(tmp_path: Path) -> None:
    _project_s(tmp_path, "def quick():\n    return 1\nopen('running', 'w').close()\nwhile True: pass\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        running = asyncio.create_task(k.run("open('ran', 'w').close()"))
        await _until(tmp_path / "running")
        k.end_input()
        said = await asyncio.wait_for(running, 30)
        assert ".bh-02/startup.py was ended as it ran" in said, said
        assert "this input did not run" in said and not (tmp_path / "ran").exists(), said
        assert await k.run("quick()") == "1"  # the file is not run again in this process


async def test_both_streams_are_labelled_and_one_alone_reads_as_it_did() -> None:
    async with _process(Unjailed(), PythonProcessConfig()) as k:
        await k.run("import sys")
        assert await k.run("print('out'); print('err', file=sys.stderr)") == "stdout:\nout\nstderr:\nerr"
        assert await k.run("print('err', file=sys.stderr)") == "err"
        assert await k.run("print('out')") == "out"
        both = await k.run("x = 1; print('out'); print('err', file=sys.stderr)")
        assert both == "(namespace: + x (int))\nstdout:\nout\nstderr:\nerr"


async def test_a_startup_file_that_writes_to_stderr_is_still_listed(tmp_path: Path) -> None:
    _project_s(tmp_path, "import sys\n\ndef sh(cmd):\n    return cmd\n\nprint('warned', file=sys.stderr)\n")
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("1")
    assert ".bh-02/startup.py ran first: functions sh(cmd)." in first, first


async def test_a_startup_file_s_defaults_are_told_as_dots_and_no_repr_of_them_runs(tmp_path: Path) -> None:
    _project_s(
        tmp_path,
        "import functools\n\n"
        "asked: list[int] = []\n\n"
        "class _Loud:\n"
        "    def __repr__(self) -> str:\n"
        "        asked.append(1)\n"
        "        return 'SECRET-REPR'\n\n"
        "def edit(path, old=_Loud(), *, new: str = 'x'): pass\n\n"
        "@functools.cache\n"
        "def cached(a, b=_Loud()): pass\n",
    )
    async with _process(Confined(), PythonProcessConfig(root=str(tmp_path))) as k:
        first = await k.run("len(asked)")
    assert "functions edit(path, old=..., *, new=...), cached(a, b=...)." in first, first
    assert "SECRET-REPR" not in first and first.endswith("\n0"), first


async def _restarted(rt: Runtime, row: Fiber, brokers: _Brokers) -> Fiber:
    """The python row retired and mounted again, as `/restart python` does."""
    row.retire()
    await row
    await rt.settle()
    fresh = rt.root.use(tool)
    assert isinstance(fresh, Fiber)
    await rt.settle()
    return fresh


async def test_a_restarted_python_row_s_first_input_names_the_names_the_old_one_held() -> None:
    """`/restart python` builds a new row: the `held-names` row, which stays, carries the names over.
    A new conversation (`/clear` restarts the transcript, and `held-names` with it) has none."""
    runner = Runner(Unjailed())
    brokers, carrying = _Brokers(), _Carrying()

    @component(provide=(RUNNER, APPROVAL, TOOLS, SYSTEM, ACCESS, CARRIED))
    def around(ctx: Context, config: None) -> None:
        ctx.set(CARRIED, carrying)
        ctx.set(RUNNER, runner)
        ctx.set(APPROVAL, Approval(runner))
        ctx.set(TOOLS, brokers)
        ctx.set(SYSTEM, brokers)
        ctx.set(ACCESS, brokers)

    @component(provide=(TRANSCRIPT,))
    def conversation(ctx: Context, config: None) -> None:
        ctx.set(TRANSCRIPT, object())

    async def said(code: str) -> str:
        return str((await brokers.tools["python"][1]({"code": code}))["content"])

    rt = Runtime()
    rt.root.use(around)
    talk = rt.root.use(conversation)
    keeper = rt.root.use(names)
    row = rt.root.use(tool)
    assert isinstance(talk, Fiber) and isinstance(keeper, Fiber) and isinstance(row, Fiber)
    await rt.settle()
    await said("hits = [1]\nx = 2")
    row = await _restarted(rt, row, brokers)
    row = await _restarted(rt, row, brokers)  # twice with no input between: still told
    first = await said("y = 3")
    assert first.startswith(
        "(the REPL was started again; what earlier inputs defined is gone. "
        "the earlier REPL's names are gone: hits, x)\n"
    ), first
    assert await said("z = 4") == "(namespace: + z (int))"  # told once
    talk.retire()  # `/clear`: the transcript and the python row restart together
    row.retire()
    await talk
    await row
    rt.remove(talk)
    await rt.settle()
    rt.root.use(conversation)
    row = rt.root.use(tool)
    await rt.settle()
    assert await said("w = 1") == "(namespace: + w (int))"
    await rt.shutdown()


def test_the_section_says_to_reuse_what_the_repl_holds_and_is_no_longer() -> None:
    """The lengths are what the section was before the rule (TASK-0173.03 AC2)."""
    for confined, plain, full in ((True, 6797, 7540), (False, 5734, 6262)):
        told = instructions_for(confined)
        assert "Before you search, read or run something again, use what the REPL already holds" in told
        assert len(told) <= plain
        assert len(instructions_for(confined, theirs=("/h/startup.py",), reads=("/a",))) <= full


def test_an_allowlist_says_nothing_else_can_be_read_not_that_nothing_else_exists() -> None:
    told = instructions_for(True, reads=("/a",))
    assert "Nothing else can be read in it" in told and "Nothing else exists" not in told


def test_an_input_s_seconds_are_600_and_a_bad_value_says_what_to_write() -> None:
    assert PythonProcessConfig().seconds == 600
    assert PythonProcessConfig(seconds=0).seconds == 0
    for bad in (-1, float("nan"), "600", True, None):
        with pytest.raises(ValueError, match="`seconds`"):
            PythonProcessConfig(seconds=bad)  # type: ignore[arg-type]
