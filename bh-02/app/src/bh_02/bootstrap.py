"""Boot a composition and run it until the chat row's own work is done, then unwind."""

import asyncio
import contextlib
import datetime
import json
import os
import re
import tomllib
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from functools import partial
from importlib import resources
from importlib.resources.abc import Traversable
from importlib.util import find_spec
from pathlib import Path
from typing import Protocol, cast, runtime_checkable

from bh_02.graph import Declared, rendered
from bh_02.sessions import Listing
from bh_02_keys import DONE, HOST, LIFECYCLE, LOADER, SESSION
from cordis import Component, Context, CordisError, Key, component
from cordis.composition import Entry
from cordis_helpers import (
    Composition,
    LifecycleEvent,
    Row,
    Watched,
    compose,
    configured,
    providing,
    read_layer,
    require,
    resolve,
    unsatisfiable,
    while_up,
)
from host_paths import Appender, config_home, passes, roots, state_home

__all__ = [
    "Booted",
    "CompositionError",
    "LayerError",
    "NotStarted",
    "Recoverable",
    "booted",
    "code_directories",
    "composed",
    "key_variables",
    "models_keys",
    "code_packages",
    "config_directories",
    "graphed",
    "memory_directory",
    "project_of",
    "unreadable",
    "layers",
    "read_layers",
    "run",
    "shell_rows",
]


@runtime_checkable
class Recoverable(Protocol):
    """A failure the chat row lets through that the person should see (CONTRACTS.md: loop errors)."""

    kind: str
    message: str


@runtime_checkable
class _ChatDone(Awaitable[None], Protocol):
    """The shape `_await_chat` needs of `done` (CONTRACTS.md): awaitable, and able to say
    whether it was itself cancelled. A Protocol of bh-02's own, since a parameterized generic
    (`asyncio.Task[None]`) is not a class `isinstance` accepts.
    """

    def cancelled(self) -> bool: ...


@component(inject=(DONE,))
def shell(ctx: Context, config: object) -> None:
    """Exists only to declare the shell's own dependency on `done` (CONTRACTS.md), mounted as an
    extra row by `run()`. A chat row that never binds `done` leaves this row waiting on it, and a
    `done` of the wrong shape fails it, so `_raise_if_stalled` reports either as it does any
    other row: no bespoke check in the bootstrap itself.
    """
    require(ctx[DONE], _ChatDone, "shell: done")


@dataclass(frozen=True, slots=True)
class _Host:
    """What the host is, as the rows that keep the model's code from it read it (CONTRACTS.md:
    host): every layer the loader is watching
    (`paths`), what no input may read (`secrets`): the sessions' state (Claude Code's own config
    and tokens), bh-02's configuration directories (`trusted`), whose files the host reads and
    trusts, the directories bh-02 runs its own code from (`code`), and the project's auto memory
    directory (`auto_memory`), which the model writes and the memory rows read. The jail keeps an
    input from rewriting the first and from reading the secrets, from writing or creating any
    secret under a root it may write, and from writing in a configuration directory or in bh-02's
    own code under one; lets it write the memory directory; and every jail reads bh-02's own
    code."""

    paths: tuple[str, ...] = ()
    secrets: tuple[str, ...] = ()
    trusted: tuple[str, ...] = ()
    code: tuple[str, ...] = ()
    auto_memory: str = ""
    models_file: str = ""
    #: reads the models files as they are now (`key_envs`)
    read_keys: Callable[[], dict[str, tuple[str, ...]]] = dict

    @property
    def key_envs(self) -> Mapping[str, tuple[str, ...]]:
        """Each variable a models file's endpoint reads its key from, read afresh each time."""
        return self.read_keys()


def key_variables(text: str) -> dict[str, tuple[str, ...]]:
    """The variables the models file's endpoints read as their key (`key = { env = "NAME" }`, the
    `host` value's `key_envs`), each to the endpoints that read it. The runner refuses an
    environment list naming one (decision-0010): the jail would hand that key to the model's code.
    Pure and lenient: a file that is not TOML, a table without such a key, or an `env` that is no
    text adds nothing here; the models plugin says what is wrong with the file itself."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return {}
    found: dict[str, list[str]] = {}
    for name, table in data.items():
        key = table.get("key") if isinstance(table, dict) else None
        variable = key.get("env") if isinstance(key, dict) else None
        if isinstance(variable, str):
            found.setdefault(variable, []).append(name)
    return {variable: tuple(names) for variable, names in found.items()}


_MODEL_ROW = "models:model"  # the component whose `models` setting names a models file


def _named_models_files(entries: Iterable[object]) -> tuple[Path, ...]:
    """The models files the model rows of `entries` (the loader's) name with their `models`
    setting; a row that names none reads the default one. A setting that is no text names
    nothing here: the models plugin says what is wrong with it."""
    configs = (getattr(e, "config", None) for e in entries if getattr(e, "url", None) == _MODEL_ROW)
    named = (config.get("models") for config in configs if isinstance(config, Mapping))
    return tuple(dict.fromkeys(Path(name).expanduser() for name in named if isinstance(name, str) and name))


def _merged_keys(found: Iterable[Mapping[str, tuple[str, ...]]]) -> dict[str, tuple[str, ...]]:
    """Several models files' `key_variables` as one, each variable to every endpoint that reads it."""
    merged: dict[str, tuple[str, ...]] = {}
    for keys in found:
        for variable, endpoints in keys.items():
            merged[variable] = tuple(dict.fromkeys((*merged.get(variable, ()), *endpoints)))
    return merged


def models_keys(
    path: Path | None, project: Path, entries: Callable[[], Iterable[object]] = tuple
) -> dict[str, tuple[str, ...]]:
    """`key_variables` of the models file at `path` and of each one a model row of `entries` (the
    loader's, asked now) names instead. A file adds nothing when there is none, it can't be read,
    or it is in the `project` or reached through a link into it (the models plugin does not read
    it either: the model's code could have written it). Layers that can't be read name none."""
    named: tuple[Path, ...] = ()
    with contextlib.suppress(OSError, ValueError):
        named = _named_models_files(entries())
    found: list[dict[str, tuple[str, ...]]] = []
    for each in (*([path] if path else []), *named):
        if passes(each, roots(project)):
            continue
        with contextlib.suppress(OSError, UnicodeDecodeError):
            found.append(key_variables(each.read_text(encoding="utf-8")))
    return _merged_keys(found)


@runtime_checkable
class _Entries(Protocol):
    """What the `host` row needs of the `loader` value: the rows as the layers compose them now."""

    def entries(self) -> Sequence[object]: ...


def unreadable(states: Iterable[str]) -> tuple[str, ...]:
    """What no jailed input may read (the `host` value's `secrets`): `states`, the sessions'
    state directories (this run's and the default one), where each session's Claude Code child
    keeps its config and messaging peer token. An empty state (a composition booted without
    sessions) adds nothing."""
    return tuple(dict.fromkeys(state for state in states if state))


def config_directories(environ: Mapping[str, str], home: Path) -> tuple[str, ...]:
    """bh-02's configuration directories of the person's (the `host` value's `trusted`): this
    run's (`$XDG_CONFIG_HOME/bh-02`, else `~/.config/bh-02`) and the default one, which a run
    without the variable reads, each as named and as it resolves (a link into a dotfiles
    repository). The host reads what is there and trusts it (the models file, and the person's
    startup file, whose text it hands to the model's REPL), so no jailed
    input may write there: a session run from the home directory would otherwise choose what
    every later one reads. A relative `$XDG_CONFIG_HOME` counts as unset (`host_paths.config_home`),
    as it does wherever bh-02 reads the variable."""
    named = (
        Path(os.path.normpath(Path(base, "bh-02").absolute()))
        for base in (config_home(environ, home), home / ".config")
    )
    return tuple(dict.fromkeys(str(path) for each in named for path in (each, each.resolve())))


def project_of(cwd: Path) -> Path:
    """The project auto memory belongs to, as Claude Code finds it: the git repository `cwd` is
    in (a worktree's main repository, so every worktree shares one), else `cwd` itself. Read from
    `.git` with no subprocess: a directory is a repository's own, a file a worktree's
    (`gitdir: ...`, whose `commondir` names the main repository's `.git`)."""
    for here in (cwd, *cwd.parents):
        git = here / ".git"
        if git.is_dir():
            return here
        if git.is_file():
            try:
                line = git.read_text(errors="replace")[:4096].splitlines()[0]
                gitdir = (here / line.removeprefix("gitdir:").strip()).resolve()
                common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
            except OSError, IndexError:
                return here
            return common.parent if common.name == ".git" else here
    return cwd


def memory_directory(project: Path, environ: Mapping[str, str], home: Path) -> str:
    """Where the project's auto memory is kept (the `host` value's `auto_memory`):
    `$XDG_STATE_HOME/bh-02/projects/<project>/memory`, else under `~/.local/state`, as Claude
    Code keeps it under `~/.claude/projects/<project>/memory`: machine-local, never in the
    repository. `<project>` is the project's absolute path, every character but a letter or a
    digit a `-` (`/home/me/app` is `-home-me-app`), as Claude Code names it."""
    return str(
        state_home(environ, home)
        / "bh-02"
        / "projects"
        / re.sub(r"[^A-Za-z0-9]", "-", str(project))
        / "memory"
    )


#: The packages bh-02 runs code from besides its plugins: the app, and the libraries they import.
_OWN_PACKAGES = ("bh_02", "bh_02_keys", "cordis", "cordis_helpers", "brig", "host_paths")


def code_packages(plugins: Iterable[str]) -> tuple[str, ...]:
    """The packages bh-02 runs code from, by name: its own (the app, bh_02_keys, cordis, cordis_helpers,
    brig, host_paths), then the top-level package of each installed plugin (`plugins`: the modules the
    `cordis.plugins` entry points name), each once. A layer may name any of them, so bh-02 may
    import it."""
    named = (module.partition(".")[0] for module in plugins)
    return tuple(dict.fromkeys((*_OWN_PACKAGES, *(name for name in named if name))))


def code_directories(packages: Iterable[str]) -> tuple[str, ...]:
    """Where bh-02 runs its own code from (the `host` value's `code`): each of `packages` where
    it is installed, found by name (`importlib.util.find_spec`, which imports nothing for a
    top-level name; an import hook's package as much as a `.pth` file's): a package's
    directories, a single module's file, each as named and as it resolves. With an editable
    install (`uv run` in the checkout, `uv tool install --editable`) they are the workspace's
    `src/<package>` directories, which hold the modules bh-02 imports (a plugin a layer names
    later is imported then; the extensions process imports cordis from one): an input that wrote
    one would choose code bh-02 runs. So every jail reads them and no input may write them. A
    name that is not installed is left out."""
    found: list[Path] = []
    for name in packages:
        try:
            spec = find_spec(name)
        except ImportError, ValueError:
            continue
        if spec is None:
            continue
        if spec.submodule_search_locations is not None:
            found += [Path(place) for place in spec.submodule_search_locations]
        elif spec.has_location and spec.origin:
            found.append(Path(spec.origin))
    named = (Path(os.path.normpath(path.absolute())) for path in found)
    return tuple(dict.fromkeys(str(path) for each in named for path in (each, each.resolve())))


def _host_of(config: object, loader: _Entries) -> _Host:
    """The `host` value a row's config says, its lists as the tuples `_Host` holds. Its key
    variables are read each time they are asked for (`models_keys`): from the default models file
    (the config's `models_file`) and each one a model row names then, so an endpoint or a setting
    written mid-session counts at once. `models_file` is the file the model row read when this
    row started."""
    given = configured(config, _Host, "host")
    default = Path(given.models_file) if given.models_file else None
    named: tuple[Path, ...] = ()
    with contextlib.suppress(OSError, ValueError):
        named = _named_models_files(loader.entries())
    return _Host(
        paths=tuple(given.paths),
        secrets=tuple(given.secrets),
        trusted=tuple(given.trusted),
        code=tuple(given.code),
        auto_memory=given.auto_memory,
        models_file=str(named[0]) if named else given.models_file,
        read_keys=partial(models_keys, default, Path.cwd(), loader.entries),
    )


@component(inject=(LOADER,), provide=(HOST,))
def host(ctx: Context, config: object) -> None:
    """Binds what the host is (the layer files `run()` was given, what no input may read
    or write (the sessions' state), bh-02's own code, the auto memory directory, the variables
    keys are read from), mounted by `run()` as a row of its own, so a jail can keep an input
    from rewriting the program it runs in."""
    ctx.set(HOST, _host_of(config, require(ctx[LOADER], _Entries, "host: loader")))


@component(provide=(SESSION,))
def session(ctx: Context, config: object) -> None:
    """Binds the running session (CONTRACTS.md: session), mounted by `run()` as a row of its
    own, so the status bar can show its id without knowing where sessions live."""
    ctx.set(SESSION, configured(config, Listing, "session"))


class CompositionError(Exception):
    """A row that never started, or left and took the work with it, with cordis's diagnosis."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class LayerError(CompositionError):
    """A layer that could not be used at launch: a file that is missing, not TOML or not rows, or
    a row that cannot compose (a patch row with no `use` that no layer below it added)."""


class NotStarted(CompositionError):
    """A composition that never came up (a row that never started): the run did nothing."""


def _layer_problem(path: str, error: Exception) -> str:
    """What to tell the person about a layer file `read_layer` refused, naming it once."""
    match error:
        case OSError():
            why = error.strerror or str(error)
        case _:
            why = str(error).removeprefix(f"{path}: ")
    return f"{path}: {why}; fix the file or drop it"


def read_layers(paths: Iterable[str | Path | Traversable]) -> list[tuple[str, list[Row]]]:
    """Read every layer file once before anything boots, each with its rows, in order; raise
    `LayerError` for the first that can't be read, so a broken file is one line and not a
    traceback from inside the loader."""
    read: list[tuple[str, list[Row]]] = []
    for path in paths:
        try:
            read.append((str(path), read_layer(str(path))))
        except (OSError, ValueError) as error:
            raise LayerError(_layer_problem(str(path), error)) from None
    return read


def _row_without_use(layers: Iterable[tuple[str, Iterable[Row]]]) -> str | None:
    """What to tell the person about the first row that cannot compose, or None: one that gives no
    `use` and that no row before it added (in a layer below, or earlier in its own), which cordis's
    `compose` refuses with a ValueError. `layers` are each source's name and its rows, in the
    order they apply."""
    known: set[str] = set()
    for source, rows in layers:
        for row in rows:
            if row.use is None and row.id not in known:
                return (
                    f"{source}: row {row.id!r} has no `use`, and no layer below it adds a row {row.id!r}; "
                    f'add use = "plugin:component" to make it a row of your own, or, to change a row '
                    f"bh-02 has, write that row's id (/rows lists them)"
                )
            known.add(row.id)
    return None


def _unresolved_line(entry: Entry, error: Exception) -> str:
    """One unresolved row as the loader says it once mounted (`cordis_helpers.describe`, which
    `/rows` shows): the error, then the `use` the layer wrote and what `resolve` noted on the error
    (the plugins installed). A test holds the two together."""
    noted = "".join(f"; {note}" for note in getattr(error, "__notes__", ()))
    return f"{entry.id}: unresolved: {type(error).__name__}: {error} (use {entry.url!r}{noted})"


def _unresolved(entries: Iterable[Entry]) -> list[str]:
    """A line for each enabled row whose `use` names no component, found as the loader finds
    it when it mounts the row (`resolve`), but before any row has started."""
    lines: list[str] = []
    for entry in entries:
        if entry.disabled:
            continue
        try:
            resolve(entry.url)
        except Exception as error:  # importing a module runs it and it can raise anything, as in the loader
            lines.append(_unresolved_line(entry, error))
    return lines


#: The keys the host publishes itself, by no row of a layer.
_SHELL_KEYS = (LOADER, LIFECYCLE)


def composed(sources: Sequence[tuple[str, Sequence[Row]]]) -> list[Entry]:
    """The rows `sources` (each layer's name and its rows, in the order they apply) compose to;
    raise `LayerError` for a row with no `use` that no layer below it added."""
    if problem := _row_without_use(sources):
        raise LayerError(problem)
    return compose([rows for _, rows in sources])


def shell_rows(watched: Mapping[str, object] = frozendict(), session: Listing | None = None) -> list[Row]:
    """bh-02's own rows, which `run` adds after every layer and pinned on, so no layer can take
    them away: `shell`, `host` (its config `watched`) and `session`."""
    return [
        Row("shell", "bh_02.bootstrap:shell", disabled=False),
        Row("host", "bh_02.bootstrap:host", config=watched, disabled=False),
        Row("session", "bh_02.bootstrap:session", config=asdict(session or Listing()), disabled=False),
    ]


def graphed(
    entries: Iterable[Entry],
    find: Callable[[str], Component[object]] = resolve,
    shell: Sequence[Key[object]] = _SHELL_KEYS,
) -> list[str]:
    """What `bh-02 graph` says of the composed rows `entries` (`graph.rendered`): each component is
    found as the loader finds it (`find`), which imports its module, and none is started. A `use`
    that names nothing is a line under its row, and the rest is still said."""
    rows: list[Declared] = []
    found: dict[str, Component[object]] = {}
    for entry in entries:
        if entry.disabled:
            rows.append(Declared(entry.id, entry.url, disabled=True))
            continue
        try:
            made = found[entry.id] = find(entry.url)
        except Exception as error:  # importing a module runs it, and it can raise anything
            noted = "".join(f"; {note}" for note in getattr(error, "__notes__", ()))
            why = f"{type(error).__name__}: {error}{noted}"
            rows.append(Declared(entry.id, entry.url, unresolved=why))
            continue
        rows.append(Declared(entry.id, entry.url, provides=made.provide, injects=frozenset(made.inject)))
    return rendered(rows, shell, unsatisfiable(found, shell))


def layers() -> list[Traversable]:
    """The shipped layers: the whole shipped composition (`bh-02.toml`). Every later file is a
    patch over it, so a session's own layer and a user's `--patch` compose the same way whichever
    model runs."""
    return [resources.files("bh_02") / "bh-02.toml"]


# The lifecycle events a session keeps in its `rows.jsonl` (decision-0009, Row reloads). There is no
# `restart` event: a row restarted (`Composition.restart`, as `/clear` does) ends its old fiber
# `unloading` and `inactive`, and its new fiber starts with a `reload`, so a restart is kept as that
# `reload` (as is a row coming up for the first time). `failed` is a row whose setup raised.
_KEPT = frozenset({"reload", "failed"})
_RUN = "run"  # the kind of the line that marks a run's start in `rows.jsonl`; it names no row


def _stamp(moment: datetime.datetime) -> str:
    """`moment` as the transcript writes a time: UTC ISO-8601 to the millisecond with `Z`
    (`2026-10-18T03:47:12.345Z`), which sorts as text."""
    return moment.astimezone(datetime.UTC).isoformat(timespec="milliseconds").removesuffix("+00:00") + "Z"


def _row_line(event: LifecycleEvent, at: datetime.datetime) -> bytes | None:
    """The line of `rows.jsonl` for a lifecycle `event` heard at `at` (aware): one JSON object,
    `{at, kind, row, error?}`, ending in a newline; the event's fiber is the row, a sub-agent's
    (`agents/NAME/...`) included. None for an event the session does not keep."""
    if event.kind not in _KEPT:
        return None
    record = {"at": _stamp(at), "kind": event.kind, "row": event.fiber}
    if event.error:
        record["error"] = event.error
    return f"{json.dumps(record)}\n".encode()


def _run_line(at: datetime.datetime) -> bytes:
    """The line of `rows.jsonl` that marks a run's start, written when the shell opens the log: one JSON
    object, `{at, kind: "run"}`, ending in a newline. It names no row: a session resumed goes on in the
    same file, and this is where the reader (`bh-02 trajectory`) tells the rows of a run's boot, which
    were all seen in the run before, from the reloads of a running session's rows."""
    return f"{json.dumps({'at': _stamp(at), 'kind': _RUN})}\n".encode()


@dataclass(frozen=True, slots=True)
class _RowLogStop:
    """When the session's row log's first failed write happened (the appender's own time, taken on its
    thread), and the error it raised."""

    at: datetime.datetime
    error: OSError


def _stopped(appender: Appender) -> _RowLogStop | None:
    """The appender's first failed write as a stop: when it failed, and the error. None when none did."""
    if (failure := appender.failure) is None:
        return None
    return _RowLogStop(failure.at, failure.error)


def _stopped_line(path: Path, stopped: _RowLogStop | None) -> str | None:
    """What to tell the person when the session's row log at `path` stopped being written (`_row_log`):
    the file, when the write that failed was made, and the error, on one line. None when it never stopped."""
    if stopped is None:
        return None
    why = stopped.error.strerror or str(stopped.error)
    return (
        f"{path} stopped being written (a write failed at {_stamp(stopped.at)}): {why}; "
        "the row reloads from that write on are not in it"
    )


type _Listener = Callable[[LifecycleEvent], None]


@contextlib.asynccontextmanager
async def _row_log(path: Path | None, report: Callable[[str], None] | None) -> AsyncIterator[list[_Listener]]:
    """Keep the lifecycle events that count (`_KEPT`) in the session's `rows.jsonl`, at `path`, while
    the body runs; with no path, keep none. The body is handed the listeners to hear the composition
    with (one, or none): it hears every row's events, a sub-agent's included, as `--trace` does. The
    first line it writes, before any row's, marks this run's start (`_run_line`): a session resumed
    goes on in the same file, and the line is where one run's rows end and the next one's begin.

    A listener runs on the event loop the TUI shares, inside the transition that said the event, so
    this one only queues the line to a `host_paths.Appender`, which writes it on a thread, in order, at
    0600 and through no link; the log is closed (every line written) once the body, which unwinds the
    rows, is done. A write that fails (the disk is full, the session's directory is gone) ends the log
    and not the run: the file is for the person, as a sub-agent's event log is. The person is told
    once, through `report`, after the rows have unwound, so after the app has exited: that the log
    stopped, when its first failed write happened (the appender keeps that time, taken on the thread
    where the write failed, not when the shell heard of it), and the error.
    """
    if path is None:
        yield []
        return
    appender = Appender(str(path))  # opened by the first write, on its thread
    kept = [True]

    def hear(event: LifecycleEvent) -> None:
        if not kept[0] or (line := _row_line(event, datetime.datetime.now(datetime.UTC))) is None:
            return
        try:
            appender.append(line)
        except OSError:  # an earlier write failed, and the appender keeps it: nothing after it is written
            kept[0] = False

    appender.append(_run_line(datetime.datetime.now(datetime.UTC)))  # the first write: it opens the file
    try:
        yield [hear]
    finally:
        kept[0] = False
        # a failure, even one the listener did not hear of, stays with the appender (`_stopped` reads it)
        with contextlib.suppress(OSError):
            await appender.close()
        if (line := _stopped_line(path, _stopped(appender))) is not None and report is not None:
            report(line)


@dataclass(frozen=True, slots=True)
class Booted:
    """A composition that is up: its runtime, and the composition of its layers, which is the value
    under `loader`."""

    runtime: Watched
    loader: Composition


_WATCH_SECONDS = 0.5


@contextlib.asynccontextmanager
async def booted(
    layers: Iterable[str | Path],
    overrides: Iterable[Row] = (),
    *,
    listeners: Iterable[_Listener] = (),
    report: Callable[[str], None] | None = None,
    watch: float | None = _WATCH_SECONDS,
) -> AsyncIterator[Booted]:
    """The composition of `layers` (patched by `overrides`), up for as long as the body runs, its
    rows settled, and taken down however the body ends.

    The host publishes two values of its own before any row: `loader` (the `Composition`) and
    `lifecycle` (the events each row's changes say). `listeners` hear those events from the first
    row of the layers on. The layer files are then watched every `watch` seconds and reconciled
    to when they change (`None`: not watched); `report` hears about a change that could not be
    applied, and about a row whose declared dependency no row can provide, checked once before
    any row starts.

    Raises:
        NotStarted: the layers cannot be composed into rows (two rows claim one key, say).
    """
    say: Callable[[str], None] = report if report is not None else lambda line: None
    runtime = Watched()
    composition = Composition(runtime, [str(layer) for layer in layers], overrides)
    watching: Callable[[], Awaitable[None]] | None = None
    try:
        runtime.root.use(providing(LOADER, composition))
        runtime.root.use(providing(LIFECYCLE, runtime.lifecycle))
        await runtime.settle()
        for listener in listeners:
            runtime.lifecycle.add(listener)
        try:
            for rid, missing in composition.unsatisfiable(_SHELL_KEYS).items():
                say(f"{rid} needs {', '.join(missing)}; no row that can start provides it")
            await composition.reload()
        except (CordisError, OSError, ValueError) as error:
            raise NotStarted(f"could not start:\n{error}") from error
        if watch is not None:
            watching = while_up(
                composition.watch(say, watch),
                lambda error: say(f"no longer watching the layers: {error!r}"),
            )
        await runtime.settle()
        yield Booted(runtime, composition)
    finally:
        # The runtime is shut down however this ends, a cancellation mid-boot included: rows
        # left on the loop are cancelled at once when it closes, and a row cancelled before its
        # task began leaves its parent waiting on it for ever (TASK-0202).
        if watching is not None:
            await watching()
        await composition.close()  # a restart still in flight mounts nothing into what is leaving
        await runtime.shutdown()


async def run(
    layers: Iterable[str | Path | Traversable],
    overrides: Iterable[Row] = (),
    *,
    trace: Callable[[str], None] | None = None,
    report: Callable[[str], None] | None = None,
    row_log: Path | None = None,
    session: Listing | None = None,
    secrets: Iterable[str] = (),
    trusted: Iterable[str] = (),
    code: Iterable[str] = (),
    auto_memory: str = "",
    models_file: str = "",
) -> None:
    """Boot, wait for the chat row's own work to end (CONTRACTS.md: `done`), then unwind.

    Every layer is read once first: one that can't be read is a `LayerError` naming it, and so is
    a row with no `use` that no layer below it added (`compose` would refuse it). Then each
    enabled row's `use` is resolved, as the loader does when it mounts the row, and one that names
    nothing is a `NotStarted` before any row starts: the ui row depends on nothing, so it would
    draw the app first. A row that cannot start for another reason (it waits on a key no row
    binds, or its component fails) is known only by starting rows, and is diagnosed afterwards.

    Adds three rows of its own after `overrides`, pinned on: `host`, which binds the layer
    files' paths, `secrets`, the sessions' state
    (CONTRACTS.md: host; the jail denies an input reading it), `trusted`, bh-02's configuration
    directories (`config_directories`; the jail denies an input writing there), `code`, the
    directories bh-02 runs its own code from (`code_directories`; every jail reads them, and
    denies an input writing them), and `auto_memory`, the project's auto memory directory
    (`memory_directory`; the jail lets an input write it, and none when empty), `session`, which
    binds this directory's sessions and the running one (`session`; the default lists none), and
    `shell`, whose only job is to declare the shell's dependency on `done`, so a chat row that
    never binds it is an ordinary "waiting on" stall and a `done` of the wrong shape is an
    ordinary contract violation -- both diagnosed by cordis itself, not by this function.

    A row that never starts, or that leaves mid-run and takes the work with it, is reported
    with cordis's own diagnosis rather than a silent exit. An exception from the work itself
    (the ui's `ui_crashed`, reaching the command line through the chat row's `done`) propagates
    as it is. This waits on the chat row's own `done` binding, not `Runtime.idle()`: idle() is
    process-wide, so a provider with background work of its own (a heartbeat, a reconnect
    loop) would otherwise keep this running after the chat row itself is done -- and, for the
    same reason, that provider's own background work failing is not fatal to this function
    either: only the chat row's own `done` and the rows `_raise_if_stalled` checks (never-started
    or newly-inactive rows) can end a run early. A background failure elsewhere stays visible
    in `status()`/`explain()`, not surfaced here. `trace` sees every lifecycle event (reload,
    active, bind, unbind, unloading, ...) as one line, from the first row on; `report` hears
    about a layer file that changed but could not be reloaded, and, once the rows have unwound, that
    the row log stopped being written. `row_log` is the file the session's row reloads and failures
    are kept in (`sessions.ROWS`; none: none is kept), one `{at, kind, row, error?}` a line after the
    `{at, kind: "run"}` line that marks this run's start, queued to a thread and closed once the rows
    have unwound (`_row_log`).

    The layer files are watched while the program runs: edit one and the composition reshapes
    itself.
    """
    paths = [str(layer) for layer in layers]
    read = read_layers(paths)
    watched = {
        "paths": [str(Path(path).resolve()) for path in paths],
        "secrets": list(secrets),
        "trusted": list(trusted),
        "code": list(code),
        "auto_memory": auto_memory,
        "models_file": models_file,
    }
    last = [*overrides, *shell_rows(watched, session)]
    # What is known before a row starts is said before one does: the ui row depends on nothing and
    # would draw the app, only for it to vanish when the error is said.
    entries = composed([*read, ("run()'s overrides", last)])
    if unresolved := _unresolved(entries):
        raise NotStarted("could not start:\n" + "\n".join(unresolved))
    traced: list[_Listener] = [] if trace is None else [lambda event: trace(str(event))]
    async with (
        _row_log(row_log, report) as kept,  # open until the rows have unwound
        booted(paths, last, listeners=[*traced, *kept], report=report) as up,
    ):
        _raise_if_stalled(up, "could not start", NotStarted)
        await _await_chat(up)
        _raise_if_stalled(up, "stopped early")


async def _await_chat(up: Booted) -> None:
    """Wait for the chat row's `done` task, not every fiber's background work.

    `shell` (mounted alongside every composition `run()` boots) declares `done` as its
    own dependency, so by the time `_raise_if_stalled(up, "could not start")` has
    passed, it is bound and shaped right: nothing left to check here but the wait itself.

    A `done` found cancelled means the chat row's own fiber deactivated and cancelled its own
    task through the ordinary undo path. Usually it comes straight back: a dependency was
    *replaced* (the model reloaded by a layer edit, a `/model`, a `/clear`), the chat row
    reloaded against it, and it bound a new `done`, which is then followed. If no new `done`
    appears once the composition settles, the chat row stopped, for
    `_raise_if_stalled("stopped early")` to diagnose next. The task is waited on, not awaited, so
    a cancellation of this coroutine (an external shutdown) is its own and propagates. Any
    other exception is the work's own and propagates.
    """
    task = asyncio.ensure_future(_chat_done(up))
    while True:
        await asyncio.wait((task,))
        if not task.cancelled():
            task.result()  # the chat row finished its own work, or raises what ended it
            break
        await up.loader.settle()
        if up.runtime.root.get(DONE) is None:
            break  # stopped, and not restarted
        following = asyncio.ensure_future(_chat_done(up))
        if following is task:
            break
        task = following
    await up.loader.settle()


def _chat_done(up: Booted) -> Awaitable[None]:
    """What the chat row has bound as `done` now; the caller has seen that it is bound."""
    return cast(_ChatDone, up.runtime.root.get(DONE))


def _raise_if_stalled(up: Booted, what: str, error: type[CompositionError] = CompositionError) -> None:
    """Fail (`error`) with what cordis knows about every row that is not ACTIVE, or return
    quietly."""
    stalled = {row: state for row, state in up.loader.status().items() if _is_stalled(state)}
    if stalled:
        raise error(f"{what}:\n" + "\n".join(up.loader.explain(row) for row in stalled))


def _is_stalled(state: str) -> bool:
    """A row that should be running and is not.

    `disabled` is a choice, not a stall. A row whose *background* work died
    (`describe`'s "active, work failed: ..." — task-0005) is not a stall either: the
    fiber is still ACTIVE, its setup and binds still stand, and that
    failure reaches `run()` through the chat row's own `done` await, not through this check.
    Without this, a fast failure can race `_raise_if_stalled("could not start")` and get
    reported as a composition error instead of the Recoverable failure it actually is.
    """
    return state not in ("active", "disabled") and not state.startswith("active, work failed")
