"""Theorems 70 and 71 against the live runtime: an episode strictly brackets its children's,
and the order a composition comes up in is not the order it was declared in.

Three lines of Algorithm 5 carry Theorem 70's coeffect ordering and *where each sits* is what
makes it hold (paper lines 3286-3297), so each test here reads an order rather than an endpoint:
Line 14 commits the resolved view and Line 28 discards it only after every inverse has run; Line
10 marks the fiber UNLOADING before the transition task exists, so dependents recompute against
that before any inverse is scheduled; Line 25 then waits for each notified dependent, ahead of
the whole recovery rather than inside one of the inverses being waited on.

The harness mirrors `test_cordis_lifecycle.py`'s and is repeated rather than imported: a test
module importing another test module makes one suite's collection depend on the other's, and
`cordis_catalogue.py` — the one shared test-support module — belongs to another unit.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import pytest
from libs.cordis.tests.conftest import CACHE, DB

from cordis import (
    Component,
    Effect,
    Fiber,
    FiberLike,
    FiberState,
    Inverse,
    Key,
    NoTarget,
    Runtime,
    Target,
    component,
)
from cordis.decisions import provided

PATIENCE = 5.0
"""The outer bound on every wait here; the gates are events a test opens, never sleeps."""


# --- the harness ---------------------------------------------------------------------------


@pytest.fixture
def runtime() -> Runtime:
    """A fresh `Runtime`; `__init__` touches no event loop, so this is an ordinary fixture."""
    return Runtime()


@dataclass(frozen=True, slots=True)
class Script:
    """The config of every component in this file: a name, the shared ordered log each step
    appends to, an optional gate a step blocks on, and a `cells` dict a component publishes
    its own readings and handles into."""

    name: str
    log: list[str]
    gate: asyncio.Event | None = None
    cells: dict[str, Any] = field(default_factory=dict)


def written(
    *,
    inject: Iterable[Key[Any, Any]] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
) -> Callable[[Callable[[Any, Script], Effect]], Component[Script]]:
    """`@component` with this file's config type fixed (`cordis_catalogue._toy` says why)."""
    return component(inject=inject, provide=provide, name=name)


def row(fiber: FiberLike, /) -> Fiber:
    """The concrete `Fiber` a `ctx.use` returned, for the members `FiberLike` does not carry."""
    assert isinstance(fiber, Fiber)
    return fiber


def tag(fiber: FiberLike, /) -> FiberState:
    """A fiber's current tag, read through a call so an earlier assertion does not narrow it."""
    return fiber.state


def goal(fiber: FiberLike, /) -> Target | NoTarget:
    """A fiber's current target, read through a call for the reason `tag` is."""
    return fiber.target


def settled(runtime: Runtime, /) -> bool:
    """Whether every row is at a settled tag with no transition handle left."""
    return all(
        fiber.inertia is None and fiber.state in (FiberState.INACTIVE, FiberState.ACTIVE)
        for fiber in runtime.rows()
    )


async def quiesce(runtime: Runtime, /, *, turns: int = 40) -> None:
    """`idle()` then `settle()` until nothing is in flight (§4.2 step 4), bounded."""
    async with asyncio.timeout(PATIENCE):
        for _ in range(turns):
            await runtime.idle()
            await runtime.settle()
            if settled(runtime):
                return
    raise AssertionError("the composition never reached a settled state")


class Watch:
    """Every change to one fiber's `state`, sampled once per event-loop turn.

    Its task is created with `asyncio.create_task`, not through `runtime.spawn`, so `idle()`
    never waits on it. `divert` writes a tag and spawns a task in one await-free block, so a
    transition that is entered at all is visible here for at least one turn.
    """

    __slots__ = ("seen", "_fiber", "_stop", "_task")

    def __init__(self, fiber: FiberLike, /) -> None:
        self._fiber = fiber
        self.seen: list[FiberState] = [fiber.state]
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        while not self._stop.is_set():
            self._sample()
            await asyncio.sleep(0)

    def _sample(self) -> None:
        if self.seen[-1] is not self._fiber.state:
            self.seen.append(self._fiber.state)

    async def close(self) -> None:
        """Stop sampling and take the final tag."""
        self._stop.set()
        await self._task
        self._sample()


# --- the components ------------------------------------------------------------------------


@written(provide=(DB,), name="source")
async def _source(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """The chain's provider, publishing its context and its `set` handle so a test can
    withdraw the binding from outside the iteration."""
    config.cells["ctx"] = ctx
    config.cells["handle"] = ctx.set(DB, "db")
    config.log.append(f"{config.name}:install")

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release


@written(inject=(DB,), provide=(CACHE,), name="middle")
async def _middle(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """The chain's middle: a dependent of `DB` that is itself a provider of `CACHE`.

    It makes the bracketing of Theorem 70 a nesting of three episodes rather than two, which is
    where "strictly brackets" has content: the middle's own episode must open after the
    source's and close before it, *and* contain the sink's.
    """
    config.log.append(f"{config.name}:apply:{ctx[DB]}")
    ctx.set(CACHE, f"cache:{ctx[DB]}")

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release


@written(inject=(CACHE,), name="sink")
async def _sink(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """The chain's consumer, which reads its declared key **during its own teardown**.

    That read is Theorem 70's third clause — "a fiber reads the same bindings for as long as it
    is loaded, its own teardown included" (paper line 3288) — and it holds only because Line 14
    commits the view before Line 15 and Line 28 discards it after Line 26.
    """
    config.log.append(f"{config.name}:apply:{ctx[CACHE]}")

    def release() -> None:
        # Both readings: `ctx[key]` goes through the committed view (Algorithm 6), `ctx.get`
        # goes to the live store (Algorithm 2). The first is what Theorem 70 promises; the
        # second is Lemma 67's "the provider's table cannot move while it is relied upon".
        config.cells["view_at_release"] = ctx[CACHE]
        config.cells["store_at_release"] = ctx.get(CACHE)
        config.log.append(f"{config.name}:release:{ctx[CACHE]}")

    yield release


@written(inject=(DB,), name="stepper")
async def _stepper(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A three-step load that records its tag and its committed view at every step.

    Theorem 71's resolution coherence is a claim about the span: `LOADING` is contiguous, never
    re-entered, and runs against **one** fixed `ω`. Recording the view's identity per step is
    how "one fixed `ω`" is checked rather than assumed — a re-resolution anywhere in the span
    would hand a later step a different object.
    """
    readings: list[tuple[FiberState, int, str]] = config.cells.setdefault("steps", [])
    readings.append((ctx.fiber.state, id(ctx.fiber.committed), ctx[DB]))
    config.log.append(f"{config.name}:step1")
    yield None
    if config.gate is not None:
        await config.gate.wait()
    readings.append((ctx.fiber.state, id(ctx.fiber.committed), ctx[DB]))
    config.log.append(f"{config.name}:step2")

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release
    readings.append((ctx.fiber.state, id(ctx.fiber.committed), ctx[DB]))
    config.log.append(f"{config.name}:step3")
    yield None


# --- Theorem 70 ----------------------------------------------------------------------------


async def test_ordering(runtime: Runtime) -> None:
    """**Theorem 70**: no L-Begin without satisfaction, the provider's episode strictly brackets
    the dependent's, and the key stays bound throughout.

    The composition is declared bottom-up — the sink first, then the middle, then the source —
    so the order it comes up in is the order satisfaction arrives in and not the order anything
    was written in. Until its declared key is provided, a fiber takes no L-Begin at all:
    Theorem 70(1) is `step = L-Begin(m) ⇒ γ ⊨ d_m`, and `apply` never running is how a test
    sees it.
    """
    log: list[str] = []
    sink_script = Script(name="sink", log=log)
    source_script = Script(name="source", log=log)

    sink = row(runtime.root.use(_sink, sink_script))
    await quiesce(runtime)
    assert tag(sink) is FiberState.INACTIVE
    assert goal(sink) is NoTarget
    assert log == []  # no L-Begin: `CACHE` has no provider yet

    middle = row(runtime.root.use(_middle, Script(name="middle", log=log)))
    await quiesce(runtime)
    assert tag(middle) is FiberState.INACTIVE
    assert tag(sink) is FiberState.INACTIVE
    assert log == []  # still nothing: the middle's own declared key is unprovided

    source = row(runtime.root.use(_source, source_script))
    await quiesce(runtime)

    assert tag(source) is FiberState.ACTIVE
    assert tag(middle) is FiberState.ACTIVE
    assert tag(sink) is FiberState.ACTIVE
    assert log == ["source:install", "middle:apply:db", "sink:apply:cache:db"]

    # The teardown closes the episodes in the reverse order, strictly: each inverse runs only
    # once every fiber that relied on it has reached INACTIVE (Line 25's drain, ahead of the
    # whole recovery).
    source.retire()
    await quiesce(runtime)

    assert log == [
        "source:install",
        "middle:apply:db",
        "sink:apply:cache:db",
        "sink:release:cache:db",
        "middle:release",
        "source:release",
    ]
    assert tag(sink) is FiberState.INACTIVE
    assert tag(middle) is FiberState.INACTIVE
    assert tag(source) is FiberState.INACTIVE
    assert runtime.store == frozendict()


async def test_dependency_readable_during_teardown(runtime: Runtime) -> None:
    """Theorem 70's third clause: a consumer can read the withdrawing key throughout its own
    teardown, through the view **and** in the live store.

    Line 14 commits the resolved view before Line 15 runs `apply`, and Line 28 discards it only
    after Line 26 has run every inverse, so a teardown stage that reads `ctx[key]` still
    resolves. The provider's binding is still in the store as well, because Line 25's drain
    makes the provider wait for this fiber before its own inverse is scheduled.
    """
    log: list[str] = []
    sink_script = Script(name="sink", log=log)
    source = row(runtime.root.use(_source, Script(name="source", log=log)))
    row(runtime.root.use(_middle, Script(name="middle", log=log)))
    sink = row(runtime.root.use(_sink, sink_script))
    await quiesce(runtime)

    source.retire()
    await quiesce(runtime)

    assert sink_script.cells["view_at_release"] == "cache:db"
    assert sink_script.cells["store_at_release"] == "cache:db"
    assert tag(sink) is FiberState.INACTIVE
    assert sink.committed is None  # discarded, but only after the inverse had run


async def test_provider_table_frozen_while_relied_upon(runtime: Runtime) -> None:
    """**Lemma 67**: a relied-upon provider's table cannot move.

    Sampled every turn for the whole of the dependent's life: while a dependent is installed
    against the provider, `dom(σ_n)` is exactly what the provider installed. The provider leaves
    `σ_γ` one step before its bindings leave the store — Line 10 writes UNLOADING before the
    task exists, so dependents recompute an unsatisfied target while every binding is still in
    place — and the bindings go only in Line 26, after Line 25's drain.
    """
    log: list[str] = []
    gate = asyncio.Event()
    source = row(runtime.root.use(_source, Script(name="source", log=log)))
    holder = row(runtime.root.use(_held_release, Script(name="holder", log=log, gate=gate)))
    await quiesce(runtime)
    assert tag(holder) is FiberState.ACTIVE

    samples: list[frozenset[Key[Any, Any]]] = []
    stop = asyncio.Event()

    async def sample() -> None:
        while not stop.is_set():
            samples.append(provided(runtime.store, source.uid))
            await asyncio.sleep(0)

    sampler = asyncio.create_task(sample())
    source.retire()
    async with asyncio.timeout(PATIENCE):
        while "holder:release:begin" not in log:
            await asyncio.sleep(0)

    # The dependent is mid-teardown: the provider has left `σ_γ` (its target view is ⊥ and it
    # is UNLOADING) and yet every binding it installed is still in the store.
    assert tag(source) is FiberState.UNLOADING
    assert provided(runtime.store, source.uid) == frozenset({DB})
    assert set(samples) == {frozenset({DB})}

    gate.set()
    await quiesce(runtime)
    stop.set()
    await sampler

    assert provided(runtime.store, source.uid) == frozenset()
    assert log.index("holder:release:end") < log.index("source:release")


async def test_a_provider_that_withdrew_in_episode_drains_on_nobody(runtime: Runtime) -> None:
    """**§11.10's recorded deviation**, pinned so it cannot change unnoticed.

    Theorem 70(2)'s bracketing and Lemma 67(1) hold on the route the two tests above drive — the
    provider is retired with its bindings still in the store, so Line 25's `provided(fiber)`
    names them, the drain selects the dependents that hold them and waits. They do **not** hold
    where a provider withdraws its own binding mid-episode, through the `Dispose` handle its
    `ctx.set` returned: paper line 3279 makes that the sanctioned way "a component that wants its
    replacement to propagate" works, and `Context.effect`'s OD-7 refusal covers an UNLOADING or
    INACTIVE fiber only, so an ACTIVE one may run a constituent of its own `g_n` at a step the
    calculus has no rule for. Line 25 then reads an empty `dom(σ_n)` off the live store, selects
    nobody, and Lines 26-34 run under a dependent that is still handing the resource back.

    So this asserts the window, not the guarantee: at the turn the provider reaches INACTIVE its
    own inverse has already run while the dependent is still UNLOADING. §11.10 records why the
    port keeps the printed line (Algorithm 5 as printed has the same gap, and the two candidate
    closures each cost more than the ordering they buy) and what it costs. Should this state
    ever be closed, this test is where the deviation was written down and is the one to rewrite.

    The same state is reachable with **no** `retire()` on the provider at all — a middle that
    withdraws its own key and then leaves service by L-Leave when *its* provider goes — which is
    the close-out scratchpad's `probe_r2_c.py`. The route here is the shortest one.
    """
    log: list[str] = []
    gate = asyncio.Event()
    source_script = Script(name="source", log=log)
    source = row(runtime.root.use(_source, source_script))
    holder = row(runtime.root.use(_held_release, Script(name="holder", log=log, gate=gate)))
    await quiesce(runtime)
    assert tag(holder) is FiberState.ACTIVE

    # The provider withdraws its own binding while ACTIVE (paper line 3279's idiom, the half of
    # it that reinstalls nothing). The dependent is notified and blocks in its own inverse.
    await source_script.cells["handle"]()
    async with asyncio.timeout(PATIENCE):
        while "holder:release:begin" not in log:
            await asyncio.sleep(0)
    assert tag(source) is FiberState.ACTIVE
    assert provided(runtime.store, source.uid) == frozenset()  # Line 25 will select nobody

    source.retire()
    window: tuple[FiberState, bool] | None = None
    for _ in range(40):  # bounded by turns: the failure mode would be a busy loop, not a wait
        await asyncio.sleep(0)
        if tag(source) is FiberState.INACTIVE:
            window = (tag(holder), "source:release" in log)
            break

    # L-Unload was taken while the dependent still held the view that names this provider, and
    # the provider's own inverse had already run.
    assert window == (FiberState.UNLOADING, True)

    gate.set()
    await quiesce(runtime)

    # Nothing hangs and nothing is left installed: what is lost is the order alone.
    assert log.index("source:release") < log.index("holder:release:end")
    assert tag(source) is FiberState.INACTIVE
    assert tag(holder) is FiberState.INACTIVE
    assert runtime.store == frozendict()


@written(inject=(DB,), name="held_release")
async def _held_release(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A dependent whose *inverse* blocks, so a test can observe the provider's table while it
    is still relied upon."""
    config.log.append(f"{config.name}:apply:{ctx[DB]}")

    async def release() -> None:
        config.log.append(f"{config.name}:release:begin")
        if config.gate is not None:
            await config.gate.wait()
        config.log.append(f"{config.name}:release:end")

    yield release


# --- Theorem 71 ----------------------------------------------------------------------------


async def test_resolution_coherence(runtime: Runtime) -> None:
    """**Theorem 71**: `LOADING` is one contiguous, never-re-entered initial span against one
    fixed `ω`, with exactly two exits.

    Both exits are taken here. A load that finishes against an unchanged target exits to ACTIVE
    (Lines 17-20); a load whose target moves mid-iteration exits to UNLOADING at the next
    iteration boundary (Lines 21-23) — the iteration-level landing alternative of L-Divert, which
    is the staleness check Theorem 71 rests on. In neither case is the span re-entered, and
    every step inside it reads the same committed view object, because Line 14 resolves once and
    nothing re-resolves.
    """
    log: list[str] = []
    first = Script(name="stepper", log=log, gate=asyncio.Event())
    source_script = Script(name="source", log=log)
    row(runtime.root.use(_source, source_script))
    stepper = row(runtime.root.use(_stepper, first))
    watch = Watch(stepper)
    async with asyncio.timeout(PATIENCE):
        while "stepper:step1" not in log:
            await asyncio.sleep(0)
    assert first.gate is not None
    first.gate.set()
    await quiesce(runtime)
    await watch.close()

    # Exit one: ACTIVE, after a LOADING span entered exactly once.
    assert tag(stepper) is FiberState.ACTIVE
    assert watch.seen.count(FiberState.LOADING) == 1
    # The span is the fiber's *initial* one: it is entered from INACTIVE and left once.
    assert watch.seen == [FiberState.INACTIVE, FiberState.LOADING, FiberState.ACTIVE]
    steps = first.cells["steps"]
    assert [reading[0] for reading in steps] == [FiberState.LOADING] * 3
    assert len({reading[1] for reading in steps}) == 1  # one fixed `ω` for the whole span
    assert {reading[2] for reading in steps} == {"db"}

    # Exit two: the target moves while the span is in flight, so the guard trips at the next
    # boundary and the span ends in UNLOADING without ever reaching ACTIVE.
    second = Script(name="diverted", log=log, gate=asyncio.Event())
    diverted = row(runtime.root.use(_stepper, second))
    diverted_watch = Watch(diverted)
    async with asyncio.timeout(PATIENCE):
        while "diverted:step1" not in log:
            await asyncio.sleep(0)
    await source_script.cells["handle"]()  # withdraw `DB`: the target becomes ⊥ mid-span
    assert goal(diverted) is NoTarget
    assert second.gate is not None
    second.gate.set()
    await quiesce(runtime)
    await diverted_watch.close()

    assert tag(diverted) is FiberState.INACTIVE
    assert FiberState.ACTIVE not in diverted_watch.seen
    assert diverted_watch.seen.count(FiberState.LOADING) == 1
    assert diverted_watch.seen == [
        FiberState.INACTIVE,
        FiberState.LOADING,
        FiberState.UNLOADING,
        FiberState.INACTIVE,
    ]
    assert "diverted:step3" not in log  # the span ended at the boundary, mid-iterator
    assert log.count("diverted:release") == 1  # and its partial accumulator was applied
