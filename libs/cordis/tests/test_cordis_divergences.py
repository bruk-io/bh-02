"""The paper review's divergences about effects, disposal, the runtime, access and keys, each one
pinned through the public API of a real `Runtime` (`DESIGN.md` §12)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from libs.cordis.tests.conftest import CACHE, DB

from cordis import Context, Fiber, FiberState, ProvisionConflict, Realm, Runtime, component
from cordis.coeffects import apply_operation
from cordis.effects import Dispose, Inverse
from cordis.keys import Operation

_PATIENCE = 5.0


@dataclass(slots=True)
class _Cells:
    """What a component under test reports to and takes from the test."""

    log: list[str] = field(default_factory=list)
    gate: asyncio.Event = field(default_factory=asyncio.Event)
    handles: dict[str, Dispose] = field(default_factory=dict)
    contexts: dict[str, Context] = field(default_factory=dict)
    realms: list[Realm] = field(default_factory=list)
    seen: list[str] = field(default_factory=list)


@pytest.fixture
def runtime() -> Runtime:
    return Runtime()


def _fiber(found: object) -> Fiber:
    assert isinstance(found, Fiber)
    return found


def _state(fiber: Fiber) -> FiberState:
    """The tag now, read through a call so an earlier assertion does not narrow it."""
    return fiber.state


async def _turns(count: int = 40) -> None:
    """Let every ready task run, without waiting for a gated one."""
    for _ in range(count):
        await asyncio.sleep(0)


async def _quiesce(runtime: Runtime) -> None:
    async with asyncio.timeout(_PATIENCE):
        for _ in range(5):
            await runtime.idle()
            await runtime.settle()


@component(provide=(DB,), name="source")
async def _source(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    """Provide `DB`, publishing the handle that withdraws it."""
    config.contexts["source"] = ctx
    config.handles["source"] = ctx.set(DB, "old")
    yield None


# --- disposal ---------------------------------------------------------------------------------


@component(name="ticker_then_slow")
async def _ticker_then_slow(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    """An iterator effect, then a newer effect whose inverse waits on the gate."""

    async def ticking() -> AsyncIterator[Inverse | None]:
        while True:
            await asyncio.sleep(0)
            config.log.append("tick")
            yield None

    async def release() -> None:
        config.log.append("release:begin")
        await config.gate.wait()

    ctx.effect(ticking)
    ctx.effect(lambda: release)
    yield None


async def test_an_unload_halts_every_iteration_at_once(runtime: Runtime) -> None:
    """Paper line 3296: `fiber.dispose` initiates a fiber's effects concurrently, so an earlier
    effect stops iterating while a later one's inverse is still being applied."""
    cells = _Cells()
    fiber = _fiber(runtime.root.use(_ticker_then_slow, cells))
    await _turns()
    fiber.retire()
    async with asyncio.timeout(_PATIENCE):
        while "release:begin" not in cells.log:
            await asyncio.sleep(0)
    await _turns(5)  # the step already in flight lands
    halted = cells.log.count("tick")
    await _turns()
    assert cells.log.count("tick") == halted
    cells.gate.set()
    await _quiesce(runtime)
    assert fiber.state is FiberState.INACTIVE


@component(name="disposed_raiser")
async def _disposed_raiser(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    async def late() -> None:
        await config.gate.wait()
        raise ValueError("late")

    config.handles["late"] = ctx.effect(lambda: late())
    yield None


async def test_a_raise_after_dispose_reaches_the_disposer_and_not_the_fiber(runtime: Runtime) -> None:
    """Algorithm 1 Line 15 awaits the step in flight inside `dispose`, so its raise is
    `dispose`'s. The fiber, which gave the effect up, does not fail for it."""
    cells = _Cells()
    fiber = _fiber(runtime.root.use(_disposed_raiser, cells))
    await _turns()
    disposing = asyncio.ensure_future(cells.handles["late"]())
    await _turns()
    cells.gate.set()
    with pytest.raises(ValueError, match="late"):
        await disposing
    await _quiesce(runtime)
    assert fiber.state is FiberState.ACTIVE
    assert fiber.outcome is None


@component(inject=(DB,), name="raises_on_the_way_out")
async def _raises_on_the_way_out(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    async def late() -> None:
        await config.gate.wait()
        raise ValueError("leaving")

    config.log.append("load")
    if config.log.count("load") == 1:
        ctx.effect(lambda: late())
    yield None


async def test_a_step_that_raises_under_teardown_does_not_withhold_re_entry(runtime: Runtime) -> None:
    """The step's raise is reported, as a failure of the recovery that awaited it, so the fiber
    loads again when its dependency returns (paper lines 2909-2910 withhold re-entry from a
    raise in `Reloading` only)."""
    cells = _Cells()
    provider = _fiber(runtime.root.use(_source, cells))
    reader = _fiber(runtime.root.use(_raises_on_the_way_out, cells))
    await _turns()
    provider.retire()
    await _turns()
    cells.gate.set()
    with pytest.raises(ValueError, match="leaving"):  # the disposal's own task failed
        await _quiesce(runtime)
    await _quiesce(runtime)
    assert _state(reader) is FiberState.INACTIVE
    assert reader.origin == "recovery"
    runtime.remove(provider)
    runtime.root.use(_source, _Cells())
    await _quiesce(runtime)
    assert _state(reader) is FiberState.ACTIVE


# --- the runtime ------------------------------------------------------------------------------


@component(inject=(DB,), name="gated_reader")
async def _gated_reader(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    config.log.append(f"read:{ctx[DB]}")
    await config.gate.wait()
    yield lambda: config.log.append("release")
    config.log.append("second")
    yield None


async def test_a_binding_replaced_while_loading_is_propagated(runtime: Runtime) -> None:
    """Paper lines 3277-3279: withdraw and install afresh propagates a replacement. A dependent
    that was LOADING meanwhile must not settle on the withdrawn value (Theorem 80)."""
    cells = _Cells()
    runtime.root.use(_source, cells)
    await _turns()
    reader = _fiber(runtime.root.use(_gated_reader, cells))
    await _turns()
    await cells.handles["source"]()
    cells.contexts["source"].set(DB, "new")
    await _turns()
    cells.gate.set()
    await _quiesce(runtime)
    assert _state(reader) is FiberState.ACTIVE
    assert reader.ctx[DB] == "new"
    assert [line for line in cells.log if line.startswith("read:")] == ["read:old", "read:new"]


async def test_no_iteration_after_the_provider_has_left(runtime: Runtime) -> None:
    """L-Iter's premise is `target(γ, n) = ω` read off the live state (paper lines 1841-1846),
    and a provider that has taken L-Leave is not in `σ_γ`, notified or not."""
    cells = _Cells()
    provider = _fiber(runtime.root.use(_source, cells))
    await _turns()
    reader = _fiber(runtime.root.use(_gated_reader, cells))
    await _turns()
    cells.gate.set()
    provider.retire()
    states: set[FiberState] = set()
    async with asyncio.timeout(_PATIENCE):
        while reader.state is not FiberState.INACTIVE:
            states.add(reader.state)
            await asyncio.sleep(0)
    await _quiesce(runtime)
    assert "second" not in cells.log
    assert FiberState.ACTIVE not in states


# --- access and keys --------------------------------------------------------------------------


@component(provide=(CACHE,), name="shared_cache")
async def _shared_cache(ctx: Context, config: tuple[_Cells, Realm]) -> AsyncIterator[Inverse | None]:
    cells, realm = config
    cells.handles["cache"] = ctx.isolate(CACHE, realm).set(CACHE, "cache")
    yield None


@component(inject=(DB,), name="db_reader")
async def _db_reader(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    config.log.append(f"read:{ctx[DB]}")
    yield lambda: config.log.append("release")


async def test_notification_follows_the_realm_the_resolution_reads(runtime: Runtime) -> None:
    """Definition 24: two keys at one realm share one binding (paper line 1082). A declaration
    resolved through another key's binding is told when it arrives and when it goes, or the
    quiet state depends on the order of the inputs (Theorem 80)."""
    cells = _Cells()
    shared = Realm("shared")
    reader = _fiber(runtime.root.isolate(DB, shared).use(_db_reader, cells))
    await _quiesce(runtime)
    runtime.root.use(_shared_cache, (cells, shared))
    await _quiesce(runtime)
    assert _state(reader) is FiberState.ACTIVE
    await cells.handles["cache"]()
    await _quiesce(runtime)
    assert _state(reader) is FiberState.INACTIVE
    assert cells.log == ["read:cache", "release"]


@component(provide=(DB,), name="claimant")
async def _claimant(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    await config.gate.wait()
    ctx.set(DB, "claimant")
    yield None


@component(provide=(DB,), name="trespasser")
async def _trespasser(ctx: Context, config: Realm) -> AsyncIterator[Inverse | None]:
    ctx.isolate(DB, config).set(DB, "trespasser")
    yield None


async def test_set_is_refused_at_a_realm_another_fiber_claims(runtime: Runtime) -> None:
    """O-Insert's `p_n ∩ p_m = ∅` at `(k, r)` pairs is what keeps one source per binding, and a
    `set` through a derived context must not get round it (paper lines 1662-1668)."""
    cells = _Cells()
    realm = Realm("claimed")
    claimant = _fiber(runtime.root.isolate(DB, realm).use(_claimant, cells))
    await _turns()
    trespasser = _fiber(runtime.root.use(_trespasser, realm))
    await _turns()
    cells.gate.set()
    await _quiesce(runtime)
    assert isinstance(trespasser.outcome, ProvisionConflict)
    assert claimant.state is FiberState.ACTIVE


def _bump(by: str, value: str) -> tuple[str, Any, None]:
    return value + by, lambda later: later.removesuffix(by), None


@component(provide=(DB,), name="counted")
async def _counted(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    config.handles["counted"] = ctx.set(DB, "one")
    yield None


async def test_set_withdraws_a_binding_an_operation_has_lifted(runtime: Runtime) -> None:
    """eq. 31 writes a new value at the key and `set`'s inverse still restricts it away
    (Theorem 16)."""
    cells = _Cells()
    provider = _fiber(runtime.root.use(_counted, cells))
    await _quiesce(runtime)
    lifted, _, _ = apply_operation(Operation("bump", _bump), "+", runtime.store, DB.own_realm)
    runtime.commit(lifted)
    provider.retire()
    await _quiesce(runtime)
    assert dict(runtime.store) == {}


@component(provide=(DB,), name="valued")
async def _valued(ctx: Context, config: str) -> AsyncIterator[Inverse | None]:
    ctx.set(DB, config)
    yield None


@component(name="inheriting")
async def _inheriting(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    def stop() -> None:
        config.seen.append(ctx[DB])

    yield stop


@component(inject=(DB,), name="parenting")
async def _parenting(ctx: Context, config: _Cells) -> AsyncIterator[Inverse | None]:
    ctx.isolate(DB, config.realms[0]).use(_inheriting, config)
    yield None


async def test_an_inherited_read_answers_in_teardown_after_a_move(runtime: Runtime) -> None:
    old, new = Realm("old"), Realm("new")
    config = _Cells(realms=[old])
    runtime.root.isolate(DB, old).use(_valued, "old value")
    frame = runtime.root.isolate(DB, old)
    parent = _fiber(frame.use(_parenting, config))
    await _quiesce(runtime)

    runtime.rewrite_context(frame, realms=frozendict({DB: new}))
    runtime.refresh(parent)  # Algorithm 7 Lines 7-8 and 14: the new table, then the parent
    await _quiesce(runtime)

    assert config.seen == ["old value"]
