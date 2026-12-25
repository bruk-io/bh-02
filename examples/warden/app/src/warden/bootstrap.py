"""Boot a composition and run it: on this thread until interrupted, or under a tray app
that needs the main thread for itself.
"""

import asyncio
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from cordis import CordisError, Key
from cordis_helpers import Composition, LifecycleEvent, Row, Watched, require, while_up
from warden_keys import TRAY

__all__ = ["CompositionError", "layers", "run", "run_with_tray"]

_WATCH_SECONDS = 0.5


class CompositionError(Exception):
    """A row that never started, and why."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@runtime_checkable
class _Tray(Protocol):
    """The shape `run_with_tray` needs of whatever a `tray` row binds (CONTRACTS.md): a
    quit hook it can set before handing control to the tray's own run loop, which `.run()`
    then blocks the calling thread on until that hook fires.
    """

    on_quit: Callable[[], None] | None

    def run(self) -> None: ...


@dataclass(frozen=True, slots=True)
class _Booted:
    """A composition that is up: its runtime, the composition of its layers, and the stop of
    their file watch."""

    runtime: Watched
    composition: Composition
    stop_watching: Callable[[], Any]

    async def shutdown(self) -> None:
        await self.stop_watching()
        await self.composition.close()  # no restart mounts rows into what is leaving
        await self.runtime.shutdown()


def layers(*, tray: bool = False) -> list[Traversable]:
    """The shipped layers: the process registry, plus the tray under `--tray`."""
    shipped = resources.files("warden")
    names = ["supervisor.toml"] + (["tray.toml"] if tray else [])
    return [shipped / name for name in names]


async def _boot(
    layers: Iterable[str | Path | Traversable],
    overrides: Iterable[Row],
    *,
    trace: Callable[[str], None] | None,
    report: Callable[[str], None] | None,
) -> _Booted:
    say = report if report is not None else lambda line: None
    runtime = Watched()
    if trace is not None:
        runtime.lifecycle.add(_tracing(trace))
    composition = Composition(runtime, [str(layer) for layer in layers], overrides)
    for rid, missing in composition.unsatisfiable().items():
        say(f"{rid} needs {', '.join(missing)}; no row that can start provides it")
    try:
        await composition.reload()
        await runtime.settle()
    except CordisError as error:  # two providers of one key, and the like
        await runtime.shutdown()
        raise CompositionError(f"could not start:\n{error}") from error
    except BaseException:
        await runtime.shutdown()
        raise
    watching = while_up(
        composition.watch(say, _WATCH_SECONDS),
        lambda error: say(f"no longer watching the layers: {error!r}"),
    )
    return _Booted(runtime, composition, watching)


def _tracing(trace: Callable[[str], None]) -> Callable[[LifecycleEvent], None]:
    return lambda event: trace(str(event))


async def _serve(booted: _Booted) -> None:
    """Fail loudly if the composition never started; otherwise run until cancelled. Either
    way, unwind: a row that never starts still leaves a `Runtime` with rows of its own up (and
    the layer file watch), and leaving them running would leak them exactly as leaking a
    supervised process would.

    There is no mode row yet (nothing has its own notion of being "done" the way `bh-02`'s
    chat session does), so this waits on cancellation directly rather than on a `done`
    binding the way `bh_02.bootstrap.run` does. The layer files stay watched while this runs:
    editing a layer file reshapes the running composition.
    """
    try:
        _raise_if_stalled(booted)
        await asyncio.Event().wait()
    finally:
        await booted.shutdown()


async def run(
    layers: Iterable[str | Path | Traversable],
    overrides: Iterable[Row] = (),
    *,
    trace: Callable[[str], None] | None = None,
    report: Callable[[str], None] | None = None,
) -> None:
    """Boot, then run until cancelled, then unwind. Call this from any thread."""
    booted = await _boot(layers, overrides, trace=trace, report=report)
    await _serve(booted)


def run_with_tray(
    layers: Iterable[str | Path | Traversable],
    overrides: Iterable[Row] = (),
    *,
    trace: Callable[[str], None] | None = None,
    report: Callable[[str], None] | None = None,
) -> None:
    """Like `run`, but the composition runs in a background thread and this thread blocks
    on the tray's own run loop instead: AppKit needs the main thread, so this is the one
    reversed. Quitting the tray is what ends the composition (wired as `_Tray.on_quit`), not
    a signal. Call this from the main thread only; `run` from any thread.
    """
    ready = threading.Event()
    bound_box: list[Callable[[], _Tray]] = []
    task_box: list[asyncio.Task[None]] = []
    error_box: list[BaseException] = []

    def worker() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def main() -> None:
            booted = await _boot(layers, overrides, trace=trace, report=report)
            try:
                _raise_if_stalled(booted)
                bound_box.append(_bound(booted, TRAY))
                current = asyncio.current_task()
                assert current is not None
                task_box.append(current)
                ready.set()
                await asyncio.Event().wait()
            except BaseException as error:
                if not ready.is_set():  # a boot-time failure; a later cancel is the normal quit
                    error_box.append(error)
                    ready.set()
                raise
            finally:
                await booted.shutdown()

        try:
            loop.run_until_complete(main())
        except BaseException as error:  # a cancel is the quit; a failure to boot is re-raised below
            if not ready.is_set():
                error_box.append(error)
                ready.set()
        finally:
            loop.close()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    ready.wait()
    if error_box:
        raise error_box[0]

    make_tray, task = bound_box[0], task_box[0]
    loop = task.get_loop()
    tray = require(make_tray(), _Tray, "warden: tray")

    def on_quit() -> None:
        loop.call_soon_threadsafe(task.cancel)
        thread.join(timeout=5)

    tray.on_quit = on_quit
    tray.run()


def _bound(booted: _Booted, key: Key[Any]) -> Any:
    """What a row bound under `key`, one of `warden_keys`."""
    value = booted.runtime.root.get(key)
    if value is None:
        raise CompositionError(f"could not start:\nno row provides {key.name!r}; add one to a layer")
    return value


def _raise_if_stalled(booted: _Booted) -> None:
    """Fail, saying why, if any enabled row is not active."""
    status = booted.composition.status()
    if stalled := [rid for rid, state in status.items() if state not in ("active", "disabled")]:
        why = "\n".join(booted.composition.explain(rid) for rid in stalled)
        raise CompositionError(f"could not start:\n{why}")
