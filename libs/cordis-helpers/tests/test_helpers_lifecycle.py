"""A `Watched` runtime says what each row does, in order, and survives whoever listens."""

import asyncio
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
