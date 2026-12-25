"""The Python process's own program: one persistent Python namespace behind a Unix socket.

Run by path (``python -I worker.py SOCKET``), usually inside a jail. It imports the standard
library and nothing else, so nothing of the host crosses into the jail with it. The namespace
holds what inputs put there and nothing of bh-02's but `tools`: an input is plain Python, and the
jail decides what it may touch.

Wire: newline-delimited JSON. The host sends ``{"op": "hello"}`` once (a readiness probe
connects and closes without a word, so the worker keeps accepting until one speaks), then
``{"op": "exec", "code", "ask"}`` per input, and the worker ends every input with
``{"op": "done", "output", "stderr", "error", "touched", "refused", "names", "unlisted"}``:
`output` what the input printed to stdout and `stderr` what it printed to stderr, both and the
error cleaned (`_cleaned`) and capped (`_budgets`); `names` the
namespace's public names as ``[[name, description], ...]`` in namespace order (`_listed`: a type, a
size for the built-in containers and strings, a signature for a function or class, never a value
and never anything of the model's code run), `unlisted` how many it left out for want of room;
`touched` the files under the
directory the worker started in (the project root) that the input's own code opened with
`open()` or `pathlib`, read or written, each once by its absolute path (an audit hook,
`_Repl.heard`: what Python opens, not what a program it runs does, nor an `os.open`). `ask`
names the kinds (`read`, `write`) the host wants to be asked about: before the input's own code
opens such a file to one of them, the worker sends ``{"op": "ask", "id", "kind", "path"}`` and
waits for ``{"op": "answer", "id", "refuse"}``, once per file and kind per input; a `refuse` that
is text stops the open with a PermissionError carrying it, and `refused` is every such refusal,
so the model is told of it even when the input's code caught the error. `tools` (each input's) are
bh-02's tools other than `python`, as their specs: the namespace's `tools` is rebuilt from them
(`_Offered`), each a function that sends ``{"op": "call", "id", "name", "input"}`` and waits for
``{"op": "answer", "id", "content", "failed"}``, the host running it as the model's own call runs
(asked about, its asides told), and returns `content`, or raises `tools.Error` with it when `failed`. A
worker nobody says hello to
(its host was killed while starting it) exits once its parent is gone, or after `_HELLO_S` (a
second argument overrides it), rather than wait in `accept` for ever; one whose host disconnects
exits too, even mid-input.

Inputs run on the main thread, because only the main thread receives signals: SIGINT raises
`KeyboardInterrupt` in the running input and leaves the namespace as it was. With no input
running, SIGINT is ignored.
"""

import ast
import contextlib
import errno
import inspect
import io
import json
import linecache
import os
import queue
import re
import reprlib
import signal
import socket
import tempfile
import threading
import time
import traceback
from array import array
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from itertools import groupby, islice
from sys import _getframe, addaudithook, modules
from sys import path as import_path
from types import BuiltinFunctionType, FrameType, FunctionType, MethodType, ModuleType
from typing import Any

__all__ = ["input_traceback", "main", "split_last_expression"]

_MAX_OUTPUT = 20_000
_HEAD = 6_000  # of an output cut to `_MAX_OUTPUT`, how much is its start; the rest is its end
_STDERR = 6_000  # what stderr is sure of when stdout wants the whole cap too
_FOLD = 4  # the shortest run of identical lines told as one line and a count
# CSI (colour, cursor), OSC (titles, links) ended by BEL or ST, and the two- and three-byte escapes
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b\n]*(?:\x07|\x1b\\)|[ -/]*[0-~])")
_INPUT = "<input"  # how every input's file name starts: the third input is `<input 3>`
# the project's files one input's `touched` names at most: a walk of a big tree stays one line
_TOUCHED = 1_000
_HELLO_S = 60.0  # the host says hello within milliseconds of the worker listening
_READ, _WRITE = "read", "write"  # the kinds of opening the host may ask to be asked about
_LOOK_S = 0.5  # how often a worker waiting for its hello checks that its parent is still there
_TOOLS = "tools"  # the name an input calls bh-02's other tools by: `tools.NAME(...)`
_NAMES = 200  # the most names a `done` lists; the rest are counted (`unlisted`)
_NAME = 100  # the longest name listed (a name is any string `globals()` takes)
_KIND = 60  # the longest type name told
_SIGNATURE = 160  # the longest signature told, in characters, as the host cuts a startup file's
# the types whose length is read: exactly these, so no `__len__` of the model's runs
_SIZED: Mapping[type, str] = {
    list: "items",
    tuple: "items",
    dict: "items",
    set: "items",
    frozenset: "items",
    str: "chars",
    bytes: "bytes",
}
_CALLABLES = (FunctionType, BuiltinFunctionType, MethodType)
# `($module, /, ` of a builtin's `__text_signature__`: the argument the caller never gives
_HIDDEN = re.compile(r"^\(\$\w+(, /)?(, )?")
type _Parameter = tuple[inspect._ParameterKind, str, bool]  # kind, name, whether it has a default
# how deep a last expression is shown, and how many values of it, before `...`: a value within
# both, and within `_Shown`'s limits, reads as `repr` gives it
_DEPTH = 100
_VALUES = 10_000


class ToolError(Exception):
    """A call to one of bh-02's tools that did not run (declined, unknown, its arguments wrong)
    or failed: why, as bh-02 says it. `tools.Error` in an input."""


def _function(
    spec: Mapping[str, Any], ask: Callable[[Mapping[str, Any]], dict[str, Any]]
) -> Callable[..., str]:
    """One of bh-02's tools as a function of its arguments (keyword arguments, as its spec names
    them): the host runs the call, and its result is returned as text, or raised as a ToolError
    when it did not run or failed."""
    name = str(spec.get("name"))
    properties: Mapping[str, Any] = {}
    required: list[Any] = []
    match spec.get("parameters"):
        case {"properties": Mapping() as given, "required": list() as named}:
            properties, required = given, named
        case {"properties": Mapping() as given}:
            properties = given

    def call(**arguments: Any) -> str:
        answer = ask({"op": "call", "name": name, "input": arguments})
        content = str(answer.get("content", ""))
        if answer.get("failed"):
            raise ToolError(content)
        return content

    call.__name__ = call.__qualname__ = name
    wanted = [
        f"  {key} ({(each or {}).get('type', 'any') if isinstance(each, Mapping) else 'any'}"
        f"{', required' if key in required else ''})"
        for key, each in properties.items()
    ]
    call.__doc__ = "\n".join(
        [str(spec.get("description", "")), *(["", "Arguments:", *wanted] if wanted else [])]
    )
    call.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [
            inspect.Parameter(
                str(key),
                inspect.Parameter.KEYWORD_ONLY,
                default=inspect.Parameter.empty if key in required else None,
            )
            for key in properties
            if str(key).isidentifier()
        ]
    )
    return call


class _Offered:
    """`tools` in an input's namespace: bh-02's tools other than `python`, each a function
    (`tools.NAME(arg=...)`, `help(tools.NAME)`); `tools.Error` is what one raises when its call
    did not run or failed. A view of bh-02's tools, rebuilt before each input: never where a tool
    is made."""

    Error = ToolError

    def __init__(self, functions: Mapping[str, Callable[..., str]]) -> None:
        self._functions = dict(functions)

    def __getattr__(self, name: str) -> Callable[..., str]:
        try:
            return self._functions[name]
        except KeyError:
            listed = ", ".join(sorted(self._functions)) or "none"
            raise AttributeError(f"bh-02 has no tool {name!r} now; its tools here: {listed}") from None

    def __dir__(self) -> list[str]:
        return sorted(self._functions)

    def __repr__(self) -> str:
        listed = ", ".join(sorted(self._functions)) or "none"
        return (
            f"<bh-02's tools: {listed}; tools.NAME(arg=...) calls one, help(tools.NAME) says what it takes>"
        )


def _sized(kind: type, size: int) -> str:
    """The length of a built-in container or string as it is told: `list, 42 items`,
    `str, 1,204 chars`; a count of one in the singular."""
    unit = _SIZED[kind]
    return f"{kind.__name__}, {size:,} {unit[:-1] if size == 1 else unit}"


def _namespace_of(kind: type) -> Mapping[str, Any]:
    """A class's own `__dict__`, read by `type`'s descriptor, so no metaclass's property runs."""
    found: Mapping[str, Any] = type.__dict__["__dict__"].__get__(kind)
    return found


def _mro_of(kind: type) -> tuple[type, ...]:
    """A class's method resolution order, read as `_namespace_of` reads its `__dict__`."""
    found: tuple[type, ...] = type.__dict__["__mro__"].__get__(kind)
    return found


def _declared(signature: object) -> list[_Parameter] | None:
    """The parameters of a `__signature__` that is exactly an `inspect.Signature` of exactly
    `inspect.Parameter`s (a tool's function has one); None for anything else."""
    if type(signature) is not inspect.Signature:
        return None
    found: list[_Parameter] = []
    for each in signature.parameters.values():
        if type(each) is not inspect.Parameter:
            return None
        found.append((each.kind, each.name, each.default is not inspect.Parameter.empty))
    return found


def _coded(function: FunctionType) -> list[_Parameter]:
    """A function's parameters from its code and defaults: names, kinds and which have a default.
    No default or annotation is formatted; a `tuple` or `dict` subclass set as its defaults is read
    by the built-in's own methods."""
    code = function.__code__
    names = code.co_varnames
    positional, keyword = code.co_argcount, code.co_kwonlyargcount
    defaults, named = function.__defaults__, function.__kwdefaults__
    first = positional - (0 if defaults is None else tuple.__len__(defaults))
    found: list[_Parameter] = [
        (
            inspect.Parameter.POSITIONAL_ONLY
            if index < code.co_posonlyargcount
            else inspect.Parameter.POSITIONAL_OR_KEYWORD,
            names[index],
            index >= first,
        )
        for index in range(positional)
    ]
    rest = positional + keyword
    if code.co_flags & inspect.CO_VARARGS:
        found.append((inspect.Parameter.VAR_POSITIONAL, names[rest], False))
        rest += 1
    found += [
        (inspect.Parameter.KEYWORD_ONLY, name, named is not None and dict.__contains__(named, name))
        for name in names[positional : positional + keyword]
    ]
    if code.co_flags & inspect.CO_VARKEYWORDS:
        found.append((inspect.Parameter.VAR_KEYWORD, names[rest], False))
    return found


def _taken(function: FunctionType) -> list[_Parameter] | None:
    """What a function takes, following `__wrapped__` (`functools.wraps`) and a `__signature__`
    set on it, both read from its `__dict__`; None when that can't be read."""
    seen: set[int] = set()
    while id(function) not in seen:
        seen.add(id(function))
        own = function.__dict__
        if (signature := dict.get(own, "__signature__")) is not None:
            return _declared(signature)
        if (wrapped := dict.get(own, "__wrapped__")) is None:
            return _coded(function)
        if type(wrapped) is not FunctionType:
            return None
        function = wrapped
    return None


def _bound_to(parameters: list[_Parameter] | None) -> list[_Parameter] | None:
    """`parameters` without the one a bound method or a constructor is given: the first
    positional one (`*args` takes it and stays)."""
    if parameters and parameters[0][0] < inspect.Parameter.VAR_POSITIONAL:
        return parameters[1:]
    return parameters


def _constructed(kind: type) -> list[_Parameter] | None:
    """What calling a class takes: its `__signature__`, or the first `__new__` or `__init__` in
    its method resolution order written in Python. None when its metaclass decides (a `__call__`
    or `__signature__` of its own) or the constructor is not Python's to read."""
    for meta in _mro_of(type(kind)):
        if meta is type or meta is object:
            break
        if "__call__" in _namespace_of(meta) or "__signature__" in _namespace_of(meta):
            return None
    for base in _mro_of(kind):
        own = _namespace_of(base)
        if "__signature__" in own:
            return _declared(own["__signature__"])
        if base is object:
            return []
        for name in ("__new__", "__init__"):
            if name in own:
                function = own[name]
                if type(function) is staticmethod:
                    function = function.__func__
                return _bound_to(_taken(function)) if type(function) is FunctionType else None
    return None


def _worded(parameters: Sequence[_Parameter]) -> str:
    """Parameters as `inspect.Signature` writes them, a default as `=...`: `(a, /, b=..., *, c)`."""
    parts: list[str] = []
    previous: inspect._ParameterKind | None = None
    for kind, name, defaulted in parameters:
        if previous is inspect.Parameter.POSITIONAL_ONLY and kind is not previous:
            parts.append("/")
        if kind is inspect.Parameter.KEYWORD_ONLY and previous not in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            parts.append("*")
        stars = ""
        if kind is inspect.Parameter.VAR_POSITIONAL:
            stars = "*"
        elif kind is inspect.Parameter.VAR_KEYWORD:
            stars = "**"
        parts.append(f"{stars}{name}{'=...' if defaulted else ''}")
        previous = kind
    if previous is inspect.Parameter.POSITIONAL_ONLY:
        parts.append("/")
    return f"({', '.join(parts)})"


def _signature(value: object) -> str | None:
    """The signature of a function, method or class, told without formatting any value: from a
    function's code (`_taken`), a class's constructor (`_constructed`), or the text a builtin was
    compiled with (`__text_signature__`, less its `$self`). None when there is none to read."""
    if type(value) is BuiltinFunctionType:
        text: str | None = value.__text_signature__  # type: ignore[attr-defined]
        return None if text is None else _HIDDEN.sub("(", text)
    if type(value) is MethodType:
        function = value.__func__
        parameters = _bound_to(_taken(function)) if type(function) is FunctionType else None
    elif type(value) is FunctionType:
        parameters = _taken(value)
    else:
        parameters = _constructed(value)  # type: ignore[arg-type]
    return None if parameters is None else _worded(parameters)


def _signed(value: object) -> str:
    """` (a, b=...)`: `_signature`, cut at `_SIGNATURE` characters; "" when it cannot be read."""
    try:
        text = _signature(value)
    except Exception:
        return ""
    if text is None:
        return ""
    return f" {text[:_SIGNATURE]}\u2026" if len(text) > _SIGNATURE else f" {text}"


def _described(value: object) -> str:
    """What the model is told of a value: its type's name; for a built-in container or string
    its length (an exact type check, so no `__len__` of the model's runs); for a function or class
    its type's name and its signature; `module` for a module. Never a `repr`, nor an
    attribute of the value itself: only what `type()` and the built-in types give."""
    kind = type(value)
    if kind in _SIZED:
        return _sized(kind, len(value))  # type: ignore[arg-type]
    if kind is ModuleType:
        return "module"
    if kind in _CALLABLES:
        return f"{kind.__name__}{_signed(value)}"
    if issubclass(kind, type):
        return f"class{_signed(value)}"
    # read by `type`'s descriptor: a metaclass's `__name__` property is the model's code
    return str(type.__dict__["__name__"].__get__(kind))[:_KIND]


def _told_signature(value: object) -> str | None:
    """A startup file's function as it is told (the host's startup input calls this): `_signature`,
    for anything callable. What `functools.cache` or `wraps` made is read by the function it
    wraps; any other object that is called is not read."""
    if isinstance(value, type) or type(value) in _CALLABLES:
        return _signature(value)
    wrapped = dict.get(object.__getattribute__(value, "__dict__"), "__wrapped__")
    return _signature(wrapped) if type(wrapped) is FunctionType else None


def _redrawn(line: str) -> str:
    """A line redrawn with carriage returns as it ended up: what followed the last one that wrote."""
    return next((part for part in reversed(line.split("\r")) if part), "")


def _cleaned(text: str) -> str:
    """`text` as the model is shown it: no ANSI escape codes, each carriage-return redraw its
    last state, and a run of `_FOLD` or more identical lines (blank ones apart) one line and how
    many more there were."""
    lines = _ANSI.sub("", text).replace("\r\n", "\n").split("\n")
    shown: list[str] = []
    for line, run in groupby(map(_redrawn, lines)):
        count = sum(1 for _ in run)
        if count >= _FOLD and line.strip():
            shown += [line, f"... [the line above, {count - 1:,} more times]"]
        else:
            shown += [line] * count
    return "\n".join(shown)


def _budgets(out: int, err: int) -> tuple[int, int]:
    """How many characters of stdout and of stderr are shown, of `out` and `err` there are:
    `_MAX_OUTPUT` between them, stderr sure of `_STDERR` and stdout of the rest, and either
    given what the other leaves."""
    stderr = min(err, max(_STDERR, _MAX_OUTPUT - out))
    return _MAX_OUTPUT - stderr, stderr


def _listed(namespace: Mapping[str, Any]) -> tuple[list[list[str]], int]:
    """The namespace's names for the host's `names` and how many were left out: in namespace
    order, `[name, description]` (`_described`), leaving out names with a leading underscore
    (`__builtins__` and the dunders among them) and `tools`, bh-02's view. At most `_NAMES` are
    listed, and a name that is no identifier, or longer than `_NAME`, is not (both are counted in
    the second)."""
    found: list[list[str]] = []
    left = 0
    for name, value in list(namespace.items()):
        if not isinstance(name, str) or name.startswith("_") or type(value) is _Offered:
            continue
        if len(found) >= _NAMES or len(name) > _NAME or not name.isidentifier():
            left += 1
            continue
        found.append([name, _described(value)])
    return found, left


def split_last_expression(code: str, name: str = "<input>") -> tuple[ast.Module, ast.Expression | None]:
    """The input's statements, and its last line when that is an expression (shown, notebook
    style). `name` is the input's file name, which a syntax error names."""
    tree = ast.parse(code, name, "exec")
    last = tree.body[-1] if tree.body else None
    if isinstance(last, ast.Expr):
        tree.body.pop()
        return tree, ast.Expression(last.value)
    return tree, None


def input_traceback(exc: BaseException) -> str:
    """Format a failed input's exception from its first input frame (`<input 3>`) on: the worker's
    own frames (the `exec` that ran the input) say nothing about the input. Keep every frame if
    none is an input's. Nor do the worker's frames below the input's say anything: an open the
    host refused is raised from the audit hook (`_Repl._asked`), so the traceback ends at the
    input's own line, as a PermissionError from the file system would."""
    tb = exc.__traceback__
    while tb is not None and not tb.tb_frame.f_code.co_filename.startswith(_INPUT):
        tb = tb.tb_next
    shown = traceback.TracebackException(type(exc), exc, tb or exc.__traceback__)
    if any(frame.filename != __file__ for frame in shown.stack):
        shown.stack = traceback.StackSummary.from_list([f for f in shown.stack if f.filename != __file__])
    return "".join(shown.format()).rstrip()


class _Channel:
    """The socket: a reader thread feeding a queue, and the answers to the worker's questions
    (`ask`) to the thread waiting for each. Any thread may write: an input's own threads ask too."""

    def __init__(self, conn: socket.socket, file: io.TextIOWrapper) -> None:
        self._conn = conn
        self._file = file  # the one reader of this connection: a second would lose what the first buffered
        self.inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._sending = threading.Lock()  # one message on the socket at a time, whole
        self._asked = 0  # the last question's number
        self._waiting: dict[
            int, queue.Queue[dict[str, Any]]
        ] = {}  # a question's number: where its answer goes
        threading.Thread(target=self._read, name="repl-reader", daemon=True).start()

    def _read(self) -> None:
        for line in self._file:
            if line.strip():
                message = json.loads(line)
                waiting = self._waiting.get(message.get("id")) if message.get("op") == "answer" else None
                (waiting or self.inbox).put(message)
        # The host is gone. An input may be spinning on the main thread and never look at the
        # inbox again, so the worker ends here rather than outliving the program that ran it.
        os._exit(0)

    def send(self, message: Mapping[str, Any]) -> None:
        line = (json.dumps(message) + "\n").encode("utf-8")
        with self._sending:
            self._conn.sendall(line)

    def ask(self, question: Mapping[str, Any]) -> dict[str, Any]:
        """Send `question` and wait for the host's answer to it. The wait is the open's, on the
        thread that opens: SIGINT still interrupts it on the main thread."""
        with self._sending:
            self._asked += 1
            number = self._asked
        answer: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        self._waiting[number] = answer
        try:
            self.send({**question, "id": number})
            return answer.get()
        finally:
            self._waiting.pop(number, None)


class _Shown(reprlib.Repr):
    """How an input's last expression is shown: its `repr`, cut where it is large (`...` where
    something was left out): at most 100 items of a list, tuple or set, 50 of a dict, 4,000
    characters of a string or of another object's own `repr`, 200 digits of an int, `_DEPTH`
    levels and `_VALUES` values in all. A small value reads exactly as `repr` gives it, unlike
    `reprlib`'s own: a set in its own order, a container that holds itself as `[...]`, and only
    the built-in types themselves taken apart, never another that shares a name. `print` shows the
    whole."""

    def __init__(self) -> None:
        super().__init__(
            maxlevel=_DEPTH,
            maxlist=100,
            maxtuple=100,
            maxset=100,
            maxfrozenset=100,
            maxdict=50,
            maxstring=4_000,
            maxlong=200,
            maxother=4_000,
        )
        self._open: set[int] = set()  # the containers being shown now: one met again holds itself
        self._left = _VALUES

    def repr(self, x: object) -> str:
        self._open, self._left = set(), _VALUES
        return super().repr(x)

    def repr1(self, x: Any, level: int) -> str:
        if self._left <= 0:
            return self.fillvalue
        self._left -= 1
        kind = type(x)
        if kind is str:
            return self.repr_str(x, level)
        if kind is int:
            return self.repr_int(x, level)
        if kind is array:
            return self._repr_array(x)
        if kind is deque:
            if id(x) in self._open:
                return "[...]"
            self._open.add(id(x))
            try:
                return self._repr_deque(x, level)
            finally:
                self._open.discard(id(x))
        if kind not in (list, tuple, dict, set, frozenset):
            return self.repr_instance(x, level)
        if id(x) in self._open:
            # only these three can hold themselves: a set's members are hashable
            return "[...]" if kind is list else "(...)" if kind is tuple else "{...}"
        self._open.add(id(x))
        try:
            if kind is list:
                return self.repr_list(x, level)
            if kind is tuple:
                return self.repr_tuple(x, level)
            if kind is dict:
                return self.repr_dict(x, level)
            return self._repr_set(x, level)
        finally:
            self._open.discard(id(x))

    def _repr_set(self, x: set[Any] | frozenset[Any], level: int) -> str:
        """A set or frozenset in the order `repr` gives it (`reprlib` sorts one)."""
        if not x:
            return f"{type(x).__name__}()"
        if level <= 0:
            inside = self.fillvalue
        else:
            pieces = [self.repr1(each, level - 1) for each in islice(x, self.maxset)]
            if len(x) > self.maxset:
                pieces.append(self.fillvalue)
            inside = ", ".join(pieces)
        return f"{{{inside}}}" if type(x) is set else f"frozenset({{{inside}}})"

    def _repr_deque(self, x: deque[Any], level: int) -> str:
        """A deque as `repr` writes it (`reprlib` leaves out `maxlen`), its items read one at a
        time, so a large one is never written whole to be cut."""
        pieces = [self.repr1(each, level - 1) for each in islice(x, self.maxlist)] if level > 0 else []
        if len(x) > len(pieces):
            pieces.append(self.fillvalue)
        bound = "" if x.maxlen is None else f", maxlen={x.maxlen}"
        return f"deque([{', '.join(pieces)}]{bound})"

    def _repr_array(self, x: array[Any]) -> str:
        """An array as `repr` writes it, only as much of it read as is shown."""
        head = f"array({x.typecode!r}"
        if not x:
            return f"{head})"
        if x.typecode in ("u", "w"):  # text: cut as a string is
            return f"{head}, {self.repr_str(x[: self.maxstring + 1].tounicode(), 1)})"
        pieces = [self.repr1(each, 0) for each in x[: self.maxlist]]
        if len(x) > self.maxlist:
            pieces.append(self.fillvalue)
        return f"{head}, [{', '.join(pieces)}])"

    def repr_dict(self, x: dict[Any, Any], level: int) -> str:
        if not x:
            return "{}"
        if level <= 0:
            return "{" + self.fillvalue + "}"
        pieces = [
            f"{self.repr1(k, level - 1)}: {self.repr1(v, level - 1)}"
            for k, v in islice(x.items(), self.maxdict)
        ]
        if len(x) > self.maxdict:
            pieces.append(self.fillvalue)
        return "{" + ", ".join(pieces) + "}"


class _Repl:
    """The namespace and the input loop. `root` is the directory the worker started in, the
    project's (a jail starts it there): the files `touched` names are under it."""

    def __init__(self, channel: _Channel, root: str) -> None:
        self._channel = channel
        # `__kernel__` is kept: a startup file may test `__name__`, and a rename would break that silently.
        self._namespace: dict[str, Any] = {"__name__": "__kernel__"}
        self.running = False  # an input is running, parsed or failing included: SIGINT interrupts it
        self._hearing = False  # the input's own code is running: what it opens is heard
        self._inputs = 0
        self._had = set(self._namespace)  # every name the namespace has held since the worker started
        self._saved: str | None = None  # where a cut output is kept whole: made at the first cut
        self._shown = _Shown()  # how a last expression is shown
        self._under = os.path.join(root, "")  # the root, ending in a separator
        # The globals the import system's own code runs with: the frozen importlib modules'.
        self._importlib = (vars(modules["_frozen_importlib"]), vars(modules["_frozen_importlib_external"]))
        self._touched: dict[str, None] = {}  # the project's files the running input opened, in order
        self._asking: frozenset[str] = frozenset()  # the kinds of opening the host asks about now
        self._answered: dict[tuple[str, str], str | None] = {}  # this input's answers, by (kind, path)
        self._refused: list[str] = []  # what this input was refused, as the model is told it

    def heard(self, args: tuple[Any, ...]) -> None:
        """An `open` audit event's arguments (`path, mode, flags`): a file the input's own code
        opened with `open`, `io.open` or `pathlib`, read or written. Kept when it is under the
        root, and not opened by the import system (a module imported is not a file worked on),
        until `_TOUCHED` are kept; a file outside the project never counts towards that. And,
        when the host asks about the kind of opening (`_asking`: read, write, both for `+`),
        asked about first (`_asked`), which may stop it.

        Only an event whose mode is a string, which is an `open()` of a file. `os.open` raises
        it with mode None and without its `dir_fd`: `shutil.rmtree`, `os.fwalk` and a
        `TemporaryDirectory`'s cleanup open each name relative to a directory's descriptor, and
        the bare name would be resolved against the working directory (removing a temporary
        `src/db` would name the project's `src` and `db`). So an `os.open` is not heard, nor
        `Path.touch`, which is one. Nor is a file opened by number, a directory listed, or a
        file opened while the input's own code is not running (`_own`): a failed input's
        traceback reads the source file of each of its frames."""
        if not self._hearing or len(args) < 2 or not isinstance(args[1], str):
            return
        name = args[0]
        if not isinstance(name, str | bytes | os.PathLike):
            return
        path = os.path.abspath(os.fsdecode(name))
        if not path.startswith(self._under):
            return
        kinds = [kind for kind in _kinds(args[1]) if kind in self._asking]
        if not kinds and (path in self._touched or len(self._touched) >= _TOUCHED):
            return  # nothing to keep and nothing to ask: no walk of the stack (`_importing`)
        if _importing(*self._importlib):
            return
        if path not in self._touched and len(self._touched) < _TOUCHED:
            self._touched[path] = None
        for kind in kinds:
            self._asked(kind, path)

    def _asked(self, kind: str, path: str) -> None:
        """Ask the host whether the input may open `path` to `kind`, once an input: a refusal is
        kept, told with the input's result (`refused`), and raised here as a PermissionError, so
        the open never happens."""
        if (kind, path) not in self._answered:
            answer = self._channel.ask({"op": "ask", "kind": kind, "path": path}).get("refuse")
            refused = str(answer) if answer else None
            self._answered[(kind, path)] = refused
            if refused:
                self._refused.append(f"bh-02 refused to let this input {kind} {path}: {refused}")
        if (refused := self._answered[(kind, path)]) is not None:
            raise PermissionError(
                errno.EACCES, f"bh-02 refused to let this input {kind} this file: {refused}", path
            )

    def serve(self) -> None:
        while (message := self._channel.inbox.get()) is not None:
            if message.get("op") == "exec":
                asked = message.get("ask")
                self._asking = (
                    frozenset(str(kind) for kind in asked) if isinstance(asked, list) else frozenset()
                )
                self._offer(message.get("tools"))
                self._channel.send(self._run(str(message.get("code", ""))))

    def _offer(self, specs: object) -> None:
        """Rebuild the namespace's `tools` from the specs the host sent with the input (none: no
        `tools` at all, so the namespace holds only what inputs put there), unless an input bound
        `tools` to something of its own, which is left as it is."""
        if not isinstance(self._namespace.get(_TOOLS, _Offered({})), _Offered):
            return
        given = specs if isinstance(specs, list) else []
        if not given:
            self._namespace.pop(_TOOLS, None)
            return
        self._namespace[_TOOLS] = _Offered(
            {
                str(spec["name"]): _function(spec, self._channel.ask)
                for spec in given
                if isinstance(spec, Mapping)
                and isinstance(spec.get("name"), str)
                and spec["name"].isidentifier()
            }
        )

    def _run(self, code: str) -> dict[str, Any]:
        out, err = io.StringIO(), io.StringIO()
        error: str | None = None
        self._inputs += 1
        name = f"{_INPUT} {self._inputs}>"
        # The input's source where a traceback looks for it (no modification time, so it is never
        # dropped as stale), kept for later inputs: a function defined here and failing there
        # shows its own line, and which input it came from.
        linecache.cache[name] = (len(code), None, code.splitlines(keepends=True), name)
        self._touched, self._answered, self._refused = {}, {}, []
        self.running = True
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                shown = self._own(*split_last_expression(code, name), name)
                if shown is not None:
                    print(shown)
        except KeyboardInterrupt:
            error = "KeyboardInterrupt: the input was interrupted; the REPL holds what it held"
        except SyntaxError as exc:
            error = f"SyntaxError: {exc}"
        except NameError as exc:
            error = input_traceback(exc)
            if exc.name is not None and exc.name not in self._had:
                error += (
                    f"\n({exc.name!r} has not been defined in this REPL, which has run "
                    f"{self._inputs} input{'s' if self._inputs != 1 else ''} since it started. If an "
                    "earlier input defined it before then (in an earlier session, or before /clear "
                    "or a restart), define it again.)"
                )
        except BaseException as exc:
            error = input_traceback(exc)
        finally:
            self.running = False
            self._had.update(self._namespace)
        printed, warned = out.getvalue(), err.getvalue()
        shown, complained = _cleaned(printed), _cleaned(warned)
        room, warning_room = _budgets(len(shown), len(complained))
        kind = "-stderr" if shown.strip() and complained.strip() else ""  # both saved: two files
        output = self._capped(printed, shown, "", room)
        stderr = self._capped(warned, complained, kind, warning_room)
        names, unlisted = _listed(self._namespace)
        return {
            "op": "done",
            "output": output,
            "stderr": stderr,
            "error": error and self._capped(error, _cleaned(error), "-error", _MAX_OUTPUT),
            "touched": list(self._touched),
            "refused": list(self._refused),
            "names": names,
            "unlisted": unlisted,
        }

    def _own(self, body: ast.Module, last: ast.Expression | None, name: str) -> str | None:
        """Run the input's own code: its statements, then its last expression, whose repr, cut
        where it is large (`_Shown`), is returned when it is not None. Only while this runs is what
        the input opens heard."""
        self._hearing = True
        try:
            exec(compile(body, name, "exec"), self._namespace)
            value = None if last is None else eval(compile(last, name, "eval"), self._namespace)
            return None if value is None else self._shown.repr(value)
        finally:
            self._hearing = False

    def _capped(self, printed: str, text: str, kind: str, room: int) -> str:
        """At most `room` characters of `text`, which is `printed` cleaned: the host reads one
        line per message, so neither what an input printed nor its traceback may be unbounded. A
        longer one keeps its start and its end (where a test run's summary and a traceback's error
        are), its last line whole where `room` holds it (a startup file's listing is one), says how
        much was cut, and `printed` is saved whole, as it was, to a file the next
        input can read."""
        if len(text) <= room:
            return text
        try:
            self._saved = self._saved or tempfile.mkdtemp(prefix="bh-02-inputs-")
            path = os.path.join(self._saved, f"input-{self._inputs}{kind}.txt")
            with open(path, "w", encoding="utf-8", newline="") as whole:
                whole.write(printed)
            where = f"; all of it is in {path}"
        except OSError:
            where = ""
        cut = len(text) - room
        head = room * _HEAD // _MAX_OUTPUT
        last = len(text) - (text.rfind("\n", 0, -1) + 1)
        if last <= room:  # the start gives way, so that the end does not begin partway through it
            head = min(head, room - last)
        return f"{text[:head]}\n... [{cut} characters cut here{where}] ...\n{text[-(room - head) :]}"


def _hook(heard: Callable[[tuple[Any, ...]], None]) -> Callable[[str, tuple[Any, ...]], None]:
    """The audit hook (`sys.addaudithook`): `heard(args)` for each `open` event, and for any
    other event nothing but the comparison. Every audited operation calls it, `id()` among them
    (a `copy.deepcopy` calls it once per object), so it is a plain function, not the bound
    `heard`: CPython looks up a hook's `__cantrace__` before each call, and on a bound method that
    lookup raises and clears an AttributeError, which made each call cost three times as much."""

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event == "open":
            heard(args)

    return hook


def _kinds(mode: str) -> tuple[str, ...]:
    """What opening a file in `mode` (an `open()` mode string) does to it: reads it (`r`, or `+`),
    writes it (`w`, `a`, `x`, or `+`), or both."""
    reads = "r" in mode or "+" in mode
    writes = any(letter in mode for letter in "wax+")
    return (*((_READ,) if reads else ()), *((_WRITE,) if writes else ()))


def _importing(bootstrap: dict[str, Any], external: dict[str, Any]) -> bool:
    """Whether the import system is what is opening a file now: a frame of its own is on the
    stack, one whose globals are `bootstrap` or `external` (the frozen importlib modules').

    Told by identity, which raises no audit event (`f_globals` and `f_back` raise none; reading
    a frame's `f_code` raises one, so a check by file name called the hook once per frame) and
    runs none of the input's code (a dict an input `exec`s in may override `get`). Not by their
    `__name__`, which `import importlib` changes to `importlib._bootstrap` and
    `importlib._bootstrap_external`. `_getframe` raises one event, so an open is at most two
    calls of the hook, at any depth. The walk starts at the caller, `heard`, which is always
    there: an `open` called from C with no Python frame (`_thread.start_new_thread(open, ...)`)
    has nothing above the hook's own frames, and is not the import system's."""
    frame: FrameType | None = _getframe(1)
    while frame is not None:
        if frame.f_globals is bootstrap or frame.f_globals is external:
            return True
        frame = frame.f_back
    return False


def main(argv: Sequence[str]) -> None:
    """Listen on the socket at `argv[0]`, wait for the host to say hello (for `argv[1]`
    seconds at most, `_HELLO_S` by default, and only while the parent lives), then serve inputs.
    A hello with a `root` (the host sends one when this is the project's `.venv`'s interpreter)
    has it appended to the import path: after the standard library and the installed packages,
    so a file of the project's shadows neither."""
    root = os.getcwd()  # the project's (a jail starts the worker there), taken before an input can move
    parent = os.getppid()
    deadline = time.monotonic() + (float(argv[1]) if len(argv) > 1 else _HELLO_S)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(argv[0])
    # The default backlog, not 1: the runner's readiness probe and the host's dial straight after it
    # can both arrive before the first `accept`, and darwin refuses a connect to a full backlog.
    server.listen()
    server.settimeout(_LOOK_S)
    while True:
        try:
            conn, _ = server.accept()
        except TimeoutError:
            if os.getppid() == parent and time.monotonic() <= deadline:
                continue
            # the host that started this worker is gone (init adopted the worker), or never came
            os._exit(0)
        conn.settimeout(None)
        file = conn.makefile("r", encoding="utf-8")
        if hello := file.readline().strip():
            break
        conn.close()  # a readiness probe: connected, said nothing, left
    if project := json.loads(hello).get("root"):
        import_path.append(str(project))
    repl = _Repl(_Channel(conn, file), root)
    addaudithook(_hook(repl.heard))

    def interrupt(signum: int, frame: object) -> None:
        if repl.running:
            raise KeyboardInterrupt

    signal.signal(signal.SIGINT, interrupt)
    repl.serve()


if __name__ == "__main__":
    from sys import argv

    main(argv[1:])
