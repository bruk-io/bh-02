"""Rows a host or a row puts up and takes down: published values, sealed subtrees, dismissal."""

import asyncio
from collections.abc import AsyncIterator

import pytest

from cordis import Component, Context, Fiber, FiberState, Inverse, Key, Runtime, component
from cordis_helpers import dismiss, mounted, providing, sealed, waiting_on

DB: Key[str] = Key("db")
OUT: Key[list[str]] = Key("out")


def _reader(seen: list[str | None]) -> Component[None]:
    @component()
    def reader(ctx: Context, config: None) -> None:
        seen.append(ctx.get(DB))

    return reader


async def test_a_value_a_host_provides_is_there_for_the_rows_that_want_it() -> None:
    seen: list[str | None] = []

    @component(inject=(DB,))
    def consumer(ctx: Context, config: None) -> None:
        seen.append(ctx[DB])

    rt = Runtime()
    row = mounted(rt.root, consumer)
    await rt.settle()
    assert row.state is FiberState.INACTIVE and waiting_on(row) == ["db"]
    mounted(rt.root, providing(DB, "postgres"))
    await rt.settle()
    assert seen == ["postgres"] and waiting_on(row) == []


async def test_a_sealed_context_reads_none_of_the_keys_outside_but_the_exposed_ones() -> None:
    seen: list[str | None] = []
    rt = Runtime()
    mounted(rt.root, providing(DB, "outer"))
    mounted(rt.root, providing(OUT, []))
    await rt.settle()
    inside = sealed(rt.root, (DB, OUT), exposed=(OUT,))
    await mounted(inside, _reader(seen))
    assert seen == [None] and inside.get(OUT) == []
    mounted(inside, providing(DB, "inner"))  # beside the outer provider, not against it
    await rt.settle()
    assert inside.get(DB) == "inner" and rt.root.get(DB) == "outer"


async def test_dismiss_takes_a_row_and_everything_it_used_out_of_the_registry() -> None:
    gone: list[str] = []

    def leaving(name: str, *keys: Key[str]) -> Component[None]:
        @component(provide=keys, name=name)
        def made(ctx: Context, config: None) -> Inverse:
            for key in keys:
                ctx.set(key, name)
            return lambda: gone.append(name)

        return made

    @component()
    async def parent(ctx: Context, config: None) -> AsyncIterator[Inverse]:
        await mounted(ctx, leaving("child", DB))
        yield lambda: gone.append("parent")

    rt = Runtime()
    row = mounted(rt.root, parent)
    await rt.settle()
    await dismiss(row)
    assert sorted(gone) == ["child", "parent"] and rt.rows() == ()
    mounted(rt.root, leaving("next", DB))  # the key is claimed by nothing now
    await rt.settle()
    assert rt.root.get(DB) == "next"
    await dismiss(row)  # idempotent


async def test_dismiss_waits_for_a_setup_that_is_still_running() -> None:
    gate, done = asyncio.Event(), []

    @component()
    async def slow(ctx: Context, config: None) -> None:
        await gate.wait()
        done.append("set up")

    rt = Runtime()
    row = mounted(rt.root, slow)
    await asyncio.sleep(0.01)
    leaving = asyncio.create_task(dismiss(row))
    await asyncio.sleep(0.01)
    assert not leaving.done()
    gate.set()
    await leaving
    assert done == ["set up"] and rt.rows() == ()


@pytest.mark.parametrize("nested", [False, True])
async def test_with_a_grace_dismiss_cancels_a_setup_that_never_returns(nested: bool) -> None:
    stopped: list[str] = []

    @component(provide=(DB,))
    async def stuck(ctx: Context, config: None) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append("cancelled")

    @component()
    def parent(ctx: Context, config: None) -> None:
        ctx.use(stuck)

    rt = Runtime()
    row = mounted(rt.root, parent if nested else stuck)
    await asyncio.sleep(0.01)
    async with asyncio.timeout(2):
        await dismiss(row, grace=0.01)
        await rt.settle()
    assert stopped == ["cancelled"] and rt.rows() == ()


async def test_with_a_grace_dismiss_cancels_a_stuck_child_of_a_row_that_is_up() -> None:
    stopped: list[str] = []

    @component()
    async def stuck(ctx: Context, config: None) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append("cancelled")

    @component()
    def parent(ctx: Context, config: None) -> None:
        ctx.use(stuck)

    rt = Runtime()
    row = mounted(rt.root, parent)
    await asyncio.sleep(0.01)
    assert row.state is FiberState.ACTIVE
    async with asyncio.timeout(2):
        await dismiss(row, grace=0)
        await rt.settle()
    assert stopped == ["cancelled"] and rt.rows() == ()


async def test_mounted_is_the_fiber_use_built() -> None:
    rt = Runtime()
    row = mounted(rt.root, providing(DB, "x"))
    await rt.settle()
    assert isinstance(row, Fiber) and row in rt.rows()


async def test_dismissing_a_row_in_the_turn_it_was_used_leaves_nothing_behind() -> None:
    rt = Runtime()
    await dismiss(mounted(rt.root, providing(DB, "x")))
    await rt.settle()
    assert rt.rows() == () and rt.root.get(DB) is None
