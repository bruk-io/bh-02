"""A `Watched` runtime says what each row does, in order, and survives whoever listens."""

import asyncio
import gc
import weakref
from collections.abc import AsyncIterator, Iterator
from typing import Any

from cordis import Component, Context, Fiber, FiberState, Inverse, Key, Runtime, component
from cordis_helpers import LifecycleEvent, Watched, dismiss, lost, mounted, providing, while_up

DB: Key[str] = Key("db")


def _watched() -> tuple[Watched, list[str]]:
    rt, said = Watched(), list[str]()
    rt.lifecycle.add(lambda e: said.append(f"{e.kind} {e.fiber}" + (f" {e.key}" if e.key else "")))
    return rt, said


@component(provide=(DB,))
def store(ctx: Context, config: None) -> None:
    ctx.set(DB, "postgres")


async def test_a_row_is_heard_coming_up_and_going_down() -> None:
    rt, said = _watched()
    row = mounted(rt.root, store)
    await rt.settle()
    assert said == ["reload store", "bind store db", "active store"]
    said.clear()
    row.retire()
    await rt.settle()
    assert said == ["unloading store", "unbind store db", "inactive store"]


async def test_a_setup_that_raises_is_heard_failing_with_its_error() -> None:
    @component()
    def broken(ctx: Context, config: None) -> None:
        raise RuntimeError("boom")

    rt, events = Watched(), list[LifecycleEvent]()
    rt.lifecycle.add(events.append)
    row = mounted(rt.root, broken)
    await rt.settle()
    assert [e.kind for e in events] == ["reload", "failed", "unloading", "failed-inactive"]
    assert events[1].error == "RuntimeError('boom')" and row.state is FiberState.INACTIVE
    assert str(events[1]) == f"failed broken#{row.uid}: RuntimeError('boom')"


async def test_an_effect_that_raises_after_setup_is_heard_as_a_failure() -> None:
    gate = asyncio.Event()

    @component()
    def row(ctx: Context, config: None) -> None:
        async def later() -> AsyncIterator[Inverse]:
            await gate.wait()
            raise OSError("the link dropped")
            yield

        ctx.effect(later)

    rt, events = Watched(), list[LifecycleEvent]()
    rt.lifecycle.add(events.append)
    mounted(rt.root, row)
    await asyncio.sleep(0.01)
    gate.set()
    await asyncio.sleep(0.01)
    await rt.settle()
    assert [e.kind for e in events if e.error and "link dropped" in e.error] == ["failed"]


async def test_an_inverse_that_raises_is_heard_as_a_teardown_error() -> None:
    @component()
    def messy(ctx: Context, config: None) -> Inverse:
        def undo() -> None:
            raise OSError("cannot close")

        return undo

    rt, events = Watched(), list[LifecycleEvent]()
    rt.lifecycle.add(events.append)
    row = mounted(rt.root, messy)
    await rt.settle()
    row.retire()
    await rt.settle()
    assert [(e.kind, e.error) for e in events if e.error] == [("teardown-error", "OSError('cannot close')")]


async def test_work_a_row_reports_lost_is_heard_and_kept_for_that_episode() -> None:
    gate = asyncio.Event()

    async def dies() -> None:
        await gate.wait()
        raise LookupError("gone")

    @component(inject=(DB,))
    def worker(ctx: Context, config: None) -> Iterator[Inverse]:
        yield while_up(dies(), lost(ctx))

    rt, said = _watched()
    mounted(rt.root, providing(DB, "x"))
    row = mounted(rt.root, worker)
    await rt.settle()
    assert rt.work_error(row) is None
    gate.set()
    await asyncio.sleep(0.01)
    assert "work-failed worker" in said and isinstance(rt.work_error(row), LookupError)


async def test_under_a_plain_runtime_lost_work_goes_to_the_loop_s_handler() -> None:
    async def dies() -> None:
        raise LookupError("gone")

    @component()
    def worker(ctx: Context, config: None) -> Iterator[Inverse]:
        yield while_up(dies(), lost(ctx))

    seen: list[dict[str, Any]] = []
    loop = asyncio.get_running_loop()
    before = loop.get_exception_handler()
    loop.set_exception_handler(lambda _, context: seen.append(context))
    try:
        rt = Runtime()
        mounted(rt.root, worker)
        await rt.settle()
        await asyncio.sleep(0.01)
    finally:
        loop.set_exception_handler(before)
    assert [str(c["exception"]) for c in seen] == ["gone"] and "worker" in seen[0]["message"]


async def test_a_listener_that_raises_is_heard_about_and_breaks_nothing() -> None:
    rt, said = _watched()

    def deaf(event: LifecycleEvent) -> None:
        raise ValueError("cannot listen")

    rt.lifecycle.add(deaf)
    row = mounted(rt.root, store)
    await rt.settle()
    assert row.state is FiberState.ACTIVE and rt.root.get(DB) == "postgres"
    assert "observe-failed store" in said


async def test_a_cancelled_transition_is_heard() -> None:
    @component()
    async def stuck(ctx: Context, config: None) -> None:
        await asyncio.Event().wait()

    rt, said = _watched()
    row = mounted(rt.root, stuck)
    await asyncio.sleep(0.01)
    async with asyncio.timeout(2):
        await dismiss(row, grace=0.01)
    assert said == ["reload stuck", "cancelled stuck", "unloading stuck", "inactive stuck"]


async def test_a_row_is_named_as_the_host_names_it_after_the_host_has_forgotten_it() -> None:
    names: dict[int, str] = {}
    rt = Watched(lambda fiber: names.get(fiber.uid))
    said: list[str] = []
    rt.lifecycle.add(lambda e: said.append(f"{e.kind} {e.fiber}"))
    made: Component[None] = store
    row: Fiber = mounted(rt.root, made)
    names[row.uid] = "db"
    await rt.settle()
    names.clear()
    row.retire()
    await rt.settle()
    assert said[-1] == "inactive db"


class _Unsayable(Exception):
    """An error whose `repr` raises."""

    def __repr__(self) -> str:
        raise RuntimeError("no repr")


async def test_an_error_whose_repr_raises_skips_no_recovery() -> None:
    """Saying what happened must not stop it happening: the row still unloads, its inverses run
    and what depends on it goes down, with the error told as what it is."""
    gate, undone = asyncio.Event(), list[str]()

    @component(provide=(DB,))
    def provider(ctx: Context, config: None) -> Iterator[Inverse]:
        async def later() -> AsyncIterator[Inverse]:
            await gate.wait()
            raise _Unsayable
            yield

        ctx.set(DB, "x")
        yield lambda: undone.append("provider")
        ctx.effect(later)

    @component(inject=(DB,))
    def dependent(ctx: Context, config: None) -> Iterator[Inverse]:
        yield lambda: undone.append("dependent")

    rt, events = Watched(), list[LifecycleEvent]()
    rt.lifecycle.add(events.append)
    row = mounted(rt.root, provider)
    other = mounted(rt.root, dependent)
    await rt.settle()
    gate.set()
    await asyncio.sleep(0.01)
    async with asyncio.timeout(2):
        await rt.settle()
    assert undone == ["dependent", "provider"]
    assert row.state is FiberState.INACTIVE and other.state is FiberState.INACTIVE
    (failed,) = [e for e in events if e.kind == "failed"]
    assert failed.error is not None and "_Unsayable" in failed.error and "no repr" in failed.error


async def test_a_naming_that_raises_is_heard_about_and_breaks_nothing() -> None:
    def naming(fiber: object) -> str:
        raise ValueError("no names today")

    rt = Watched(naming)
    events = list[LifecycleEvent]()
    rt.lifecycle.add(events.append)
    row = mounted(rt.root, store)
    async with asyncio.timeout(2):
        await rt.settle()
    assert row.state is FiberState.ACTIVE
    assert "observe-failed" in [e.kind for e in events] and "active" in [e.kind for e in events]
    row.retire()
    async with asyncio.timeout(2):
        await rt.settle()
    assert row.state is FiberState.INACTIVE and rt.root.get(DB) is None


async def test_a_removed_row_is_not_kept() -> None:
    """O-Remove takes the row out: a `Watched` runtime keeps neither it nor what it raised."""

    @component()
    def broken(ctx: Context, config: None) -> None:
        raise RuntimeError("boom")

    @component()
    def loses(ctx: Context, config: None) -> None:
        lost(ctx)(LookupError("gone"))

    rt, gone = Watched(lambda fiber: "row"), list[weakref.ref[Fiber]]()
    rt.lifecycle.add(lambda e: None)
    for made in (broken, loses):
        row = mounted(rt.root, made)
        await rt.settle()
        gone.append(weakref.ref(row))
        await dismiss(row)
        del row
    await rt.settle()
    gc.collect()
    assert [ref() for ref in gone] == [None, None]
    await rt.shutdown()
