"""Rows a host or a row puts up and takes down itself.

cordis keeps the paper's rules apart: `ctx.use` hands back a fiber typed as the protocol its
runtime needs, retiring one (O-Retire) leaves its row holding what it claims until something
removes it (O-Remove), and a child context isolates one key at a time. These are the pieces a
caller of those rules writes over again.
"""

import asyncio
from collections.abc import Iterable
from typing import Any

from cordis import Component, Context, Fiber, FiberLike, FiberState, HostLike, Key, component

__all__ = ["dismiss", "mounted", "providing", "sealed", "waiting_on"]

_SETTLED = (FiberState.INACTIVE, FiberState.ACTIVE)


def providing(key: Key[Any, Any], value: object) -> Component[None]:
    """The component that binds `value` under `key` and nothing else: how a host publishes what
    it holds itself (its loader, its lifecycle hooks), and how a test gives a row what it needs."""

    @component(provide=(key,), name=f"given:{key.name}")
    def given(ctx: Context, config: None) -> None:
        ctx.set(key, value)

    return given


def mounted[C](ctx: Context, made: Component[C], config: C | None = None) -> Fiber:
    """`ctx.use`, typed as the `Fiber` it is: one that can be retired and awaited.

    Raises:
        TypeError: the context's host built something else.
    """
    fiber = ctx.use(made, config)
    if not isinstance(fiber, Fiber):
        raise TypeError(f"{made.name}: the runtime built a {type(fiber).__name__}, not a Fiber")
    return fiber


def sealed(ctx: Context, keys: Iterable[Key[Any, Any]], exposed: Iterable[Key[Any, Any]] = ()) -> Context:
    """`ctx` with a realm of its own (`isolate`) for every key in `keys` but the `exposed` ones,
    so what is used on it reads none of the outer bindings and provides beside them.

    cordis isolates key by key, so a key that is not in `keys` still resolves outside: pass every
    key the rows within could read or provide. Each call draws fresh realms."""
    shared = {key.name for key in exposed}
    for key in {key.name: key for key in keys}.values():
        if key.name not in shared:
            ctx = ctx.isolate(key)
    return ctx


def waiting_on(fiber: FiberLike) -> list[str]:
    """The names of the keys `fiber` declares that no active row provides to it, sorted."""
    wanted = frozenset(fiber.inject)
    realms = fiber.ctx.realms(wanted)
    store = fiber.ctx.host.store
    return sorted(
        key.name
        for key in wanted
        if (held := store.get(realms[key])) is None or held.fiber.state is not FiberState.ACTIVE
    )


async def dismiss(fiber: Fiber, *, grace: float | None = None) -> None:
    """Retire a row, wait for it and every row beneath it to go down, and take them all out of
    the registry, so that what they claimed may be provided again.

    A row's setup that never returns keeps it from unloading, since cordis diverts between the
    steps of a setup and never inside one. With `grace`, if the rows are not down after that
    many seconds they are all retired and each setup still running is cancelled, as
    `Runtime.shutdown` cancels one; without it this waits.

    Not from inside a component's body: the row would be waiting on its own transition."""
    host = fiber.ctx.host
    if fiber.inertia is None and all(row is not fiber for row in host.rows()):
        await asyncio.sleep(0)  # just used: its insertion is queued, and goes first
    fiber.retire()
    down = asyncio.ensure_future(_all_down(host, fiber))
    if grace is not None:
        finished, _ = await asyncio.wait((down,), timeout=grace)
        if not finished:
            await asyncio.sleep(0)  # a transition spawned just now takes its first step
            below = _subtree(host, fiber)
            for row in below:  # all first: one cancelled and not retired would set up again
                if isinstance(row, Fiber):
                    row.retire()
            for row in below:
                if row.state is FiberState.LOADING and row.inertia is not None:
                    row.inertia.cancel()
    await down
    for row in reversed(_subtree(host, fiber)):  # children before their parents
        removable = row.retired and row.state is FiberState.INACTIVE
        if removable and any(held is row for held in host.rows()):
            host.remove(row)


def _subtree(host: HostLike, root: FiberLike) -> list[FiberLike]:
    """`root`, then every registered row beneath it, a parent ahead of its children."""
    rows = [row for row in host.rows() if row is not root]
    found = [root]
    for above in found:  # grows as it is read
        found.extend(row for row in rows if row.parent.fiber is above)
    return found


async def _all_down(host: HostLike, root: FiberLike) -> None:
    """Return once no row at or beneath `root` has a transition in flight."""
    while busy := [row for row in _subtree(host, root) if _moving(row)]:
        for row in busy:
            if row.inertia is None:
                await asyncio.sleep(0)
            else:
                await asyncio.wait((row.inertia,))  # raises nothing of the row's


def _moving(row: FiberLike) -> bool:
    """Whether a transition may still change `row`: one cancelled before it could end its row
    leaves the handle done and the state as it was, and nothing will move it again."""
    if row.inertia is None:
        return row.state not in _SETTLED
    return not row.inertia.done()
