"""What `cordis.loader` leaves to the program that runs it.

The loader reconciles to a `Tree` and answers for one entry at a time. A program that runs from
layer files also lists its rows, says each one's state, restarts some, re-reads the files when
they change, and lets the other rows run when one names a component that is not there.
`Composition` is that, and it is the value a host publishes as its `loader`
(`providing(key, composition)`).
"""

import asyncio
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cordis import Component, Context, FiberLike, FiberState, Key, Runtime, component
from cordis.composition import Entry, Tree
from cordis.loader import Loader, Resolver
from cordis_helpers.layers import Row, compose, read_layer
from cordis_helpers.lifecycle import Watched
from cordis_helpers.plugins import resolve
from cordis_helpers.rows import down, waiting_on

__all__ = [
    "Composition",
    "LenientResolver",
    "Mounted",
    "Unresolved",
    "describe",
    "explain",
    "unsatisfiable",
]


class Unresolved(LookupError):
    """A row whose `use` names no component: what its fiber failed with."""


class LenientResolver:
    """A `Resolver` under which a `use` that names no component is a row that fails saying why,
    so that its siblings run. A component found is kept: it is looked up once."""

    def __init__(self) -> None:
        self._found: dict[str, Component[Any]] = {}

    def load(self, url: str) -> Component[Any]:
        if (made := self._found.get(url)) is not None:
            return made
        try:
            made = self._found[url] = resolve(url)
        except Exception as error:  # importing a module runs it, and it can raise anything
            noted = "".join(f"; {note}" for note in getattr(error, "__notes__", ()))
            return _unresolved(url, f"{type(error).__name__}: {error} (use {url!r}{noted})")
        return made

    def imports(self, url: str) -> frozenset[str]:
        return frozenset()


def _unresolved(url: str, why: str) -> Component[Any]:
    @component(name=url)
    def unresolved(ctx: Context, config: object) -> None:
        raise Unresolved(why)

    return unresolved


def describe(fiber: FiberLike, work_error: BaseException | None = None) -> str:
    """A row's state in words: `active`, `loading`, `unloading`, `inactive`, `failed: ...`,
    `unresolved: ...`, or `active, work failed: ...` for work it reported lost."""
    if fiber.state is FiberState.INACTIVE and fiber.outcome is not None:
        if isinstance(fiber.outcome, Unresolved):
            return f"unresolved: {fiber.outcome}"
        return f"failed: {fiber.outcome!r}"
    if fiber.state is FiberState.ACTIVE and work_error is not None:
        return f"active, work failed: {work_error!r}"
    return fiber.state.value


def explain(rid: str, fiber: FiberLike, work_error: BaseException | None = None) -> str:
    """One row: its state, what it binds, what it waits on, and what it raised."""
    failed = fiber.state is FiberState.INACTIVE and fiber.outcome is not None
    state = "failed" if failed else fiber.state.value
    lines = [f"{rid}#{fiber.uid}: {state}" + (", work failed" if work_error is not None else "")]
    held = fiber.ctx.host.store.values()
    if binds := sorted(impl.key.name for impl in held if impl.fiber is fiber):
        lines.append(f"  binds: {', '.join(binds)}")
    if waiting := waiting_on(fiber):
        lines.append(f"  waiting on: {', '.join(waiting)}")
    if (error := work_error or fiber.outcome) is not None:
        lines.append(f"  error: {error!r}")
    return "\n".join(lines)


def unsatisfiable(
    rows: Mapping[str, Component[Any]], provided: Iterable[Key[Any, Any]] = ()
) -> dict[str, list[str]]:
    """Each row that can never start for want of a key, with the names of the keys it lacks.
    `provided` are the keys the host publishes itself.

    Read off the declarations alone (paper 6.5), built up from `provided`: a row starts once
    every key it injects is offered, and then offers what it provides. So the rows of a
    dependency cycle are all named, each waiting on a key only another of them would provide."""
    offered = set(provided)
    waiting = dict(rows)
    while ready := [rid for rid, made in waiting.items() if set(made.inject) <= offered]:
        for rid in ready:
            offered.update(waiting.pop(rid).provide)
    return {rid: sorted(k.name for k in waiting[rid].inject if k not in offered) for rid in sorted(waiting)}


def _modified(path: Path) -> int | None:
    """`path`'s modification time, asked in one look: an editor that writes by replacing a file
    can take it away between two."""
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


@dataclass(frozen=True, slots=True)
class Mounted:
    """A row as it was mounted: its entry, whatever the layer files say now."""

    entry: Entry


class Composition:
    """The layer files a program runs from (patched by `overrides`, last), reconciled into
    `runtime` through a `cordis.loader.Loader`.

    Nothing is mounted until the first `reload`. One change runs at a time. Under a `Watched`
    runtime the lifecycle events name rows by their ids."""

    def __init__(
        self,
        runtime: Runtime,
        layers: Iterable[str | Path] = (),
        overrides: Iterable[Row] = (),
        *,
        resolver: Resolver | None = None,
    ) -> None:
        self.layers = tuple(str(layer) for layer in layers)
        self._overrides = tuple(overrides)
        self._runtime = runtime
        self._resolver: Resolver = LenientResolver() if resolver is None else resolver
        self.loader = Loader(runtime.root, resolver=self._resolver)
        self._applied: tuple[Entry, ...] = ()
        self._seen: tuple[int | None, ...] = ()
        self._changing = asyncio.Lock()
        self._restarts: set[asyncio.Task[None]] = set()  # in flight, each its own task (`restart`)
        self._closed = False
        if isinstance(runtime, Watched):
            runtime.name_by(self.row_of)

    def entries(self) -> list[Entry]:
        """The rows as the layers compose them now, read afresh.

        Raises:
            OSError, ValueError: a layer cannot be read or composed.
        """
        return compose([*(read_layer(path) for path in self.layers), self._overrides])

    def row_of(self, fiber: FiberLike) -> str | None:
        """The id of the row `fiber` realizes, or None."""
        entry = self.loader.entry_of(fiber.uid)
        return None if entry is None else entry.id

    @property
    def rows(self) -> Mapping[str, Mounted]:
        """Each row by id, as it was mounted."""
        found = {}
        for entry in self._applied:
            fiber = self.loader.fiber_of(entry.id)
            running = None if fiber is None else self.loader.entry_of(fiber.uid)
            found[entry.id] = Mounted(entry if running is None else running)
        return found

    def status(self) -> dict[str, str]:
        """Row id to `describe` of its fiber; `disabled`, or `unmounted` for one the loader
        could not put up (another row already claims what it provides)."""
        states = {}
        for entry in self._applied:
            if entry.disabled:
                states[entry.id] = "disabled"
            elif (fiber := self.loader.fiber_of(entry.id)) is None:
                states[entry.id] = "unmounted"
            else:
                states[entry.id] = describe(fiber, self._work_error(fiber))
        return states

    def explain(self, rid: str) -> str:
        """One row's diagnosis (`explain`); why there is none, for a row that has no fiber."""
        if (fiber := self.loader.fiber_of(rid)) is not None:
            return explain(rid, fiber, self._work_error(fiber))
        if (state := self.status().get(rid)) is not None:
            return f"{rid}: {state}"
        return f"{rid}: no such row; the rows are {self._listed()}"

    def unsatisfiable(self, provided: Iterable[Key[Any, Any]] = ()) -> dict[str, list[str]]:
        """`unsatisfiable` of the enabled rows the layers compose now."""
        rows = {e.id: self._resolver.load(e.url) for e in self.entries() if not e.disabled}
        return unsatisfiable(rows, provided)

    async def reload(self) -> None:
        """Re-read the layers and reconcile to them: only the rows that changed are replaced.
        It returns once that is issued; `Runtime.settle` waits for the rows.

        Raises:
            OSError, ValueError: a layer cannot be read or composed.
            CordisError: two rows claim one key.
        """
        async with self._changing:
            self._seen = self._stamps()  # ahead of the read, so an edit made meanwhile is seen
            entries = self.entries()
            self._applied = tuple(entries)
            await self.loader.apply(Tree(tuple(entries), frozendict()))

    async def settle(self) -> None:
        """Wait until no change of the composition is being issued and no row is in transition.

        `Runtime.settle` alone can return between a restart taking a row down and putting its
        fresh fiber up, when no row is moving yet the change is not made. Not from inside a
        component's body."""
        while True:
            async with self._changing:
                pass
            await self._runtime.settle()
            if not self._changing.locked():
                return

    async def restart(self, *rids: str) -> None:
        """Mount the rows named afresh from the entries they run: fresh fibers, so fresh state,
        and what depends on them reloads. They restart together: every one of them, and every
        row it used, is down before any comes back, so a row depending on several reloads once
        and never sees one of them afresh beside another not yet gone. A disabled row stays as
        it is.

        Cancelling the caller does not stop it: taking the rows down can end the caller (a row's
        queue of its own work restarting that row, or one it depends on), and a restart stopped
        there would leave them retired. `close` does.

        Raises:
            LookupError: a name is no row that is mounted.
            RuntimeError: the composition is closed.
        """
        if self._closed:
            raise RuntimeError(
                f"the composition is closed, as a program is that is leaving, so {', '.join(rids)} "
                "was not restarted"
            )
        # eager, so the lock is taken (when it is free) before this returns control: `settle`
        restarting = asyncio.get_running_loop().create_task(self._restart(rids), eager_start=True)
        self._restarts.add(restarting)
        restarting.add_done_callback(self._restarts.discard)
        await asyncio.shield(restarting)

    async def close(self) -> None:
        """Stop the restarts still in flight and start no more: what a host does before it shuts
        the runtime down, since a restart left running would mount its rows afresh into a program
        that is leaving."""
        self._closed = True
        restarting = tuple(self._restarts)
        for restart in restarting:
            restart.cancel()
        if restarting:
            await asyncio.wait(restarting)

    async def _restart(self, rids: tuple[str, ...]) -> None:
        """`restart`, in its own task."""
        async with self._changing:
            entries, leaving = [], []
            disabled = {entry.id for entry in self._applied if entry.disabled}
            for rid in dict.fromkeys(rids):
                if rid in disabled:
                    continue
                fiber = self.loader.fiber_of(rid)
                entry = None if fiber is None else self.loader.entry_of(fiber.uid)
                if fiber is None or entry is None:
                    raise LookupError(f"no row {rid!r} to restart; the rows are {self._listed()}")
                entries.append(entry)
                leaving.append(fiber)
            await asyncio.gather(*(self.loader.disable(entry) for entry in entries))  # O-Retire
            await asyncio.gather(*(down(fiber.ctx.host, fiber) for fiber in leaving))
            await asyncio.gather(*(self.loader.revise(entry) for entry in entries))

    async def watch(self, report: Callable[[str], None], every: float = 0.5) -> None:
        """Reload whenever a layer file changes, for as long as this runs. A change that cannot
        be applied is reported, and the next one tries again."""
        while True:
            await asyncio.sleep(every)
            if self._stamps() == self._seen:
                continue
            try:
                await self.reload()
            except Exception as error:
                report(f"reload failed: {type(error).__name__}: {error}")

    def _stamps(self) -> tuple[int | None, ...]:
        """Each layer file's modification time, or None for one that cannot be looked at."""
        return tuple(_modified(Path(layer)) for layer in self.layers)

    def _work_error(self, fiber: FiberLike) -> BaseException | None:
        return self._runtime.work_error(fiber) if isinstance(self._runtime, Watched) else None

    def _listed(self) -> str:
        return ", ".join(sorted(e.id for e in self._applied)) or "none"
