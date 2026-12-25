"""Theorems 70 and 71 against the live runtime: an episode strictly brackets its children's,
and the order a composition comes up in is not the order it was declared in.

Three lines of Algorithm 5 carry Theorem 70's coeffect ordering and *where each sits* is what
makes it hold (paper lines 3286-3297), so each test here reads an order rather than an endpoint:
Line 14 commits the resolved view and Line 28 discards it only after every inverse has run; Line
10 marks the fiber UNLOADING before the transition task exists, so dependents recompute against
that before any inverse is scheduled; Line 25 then waits for each dependent that relies on it,
ahead of the whole recovery rather than inside one of the inverses being waited on. The tests
under "Theorem 16" read the other order: what `ctx.effect` does, and when.

The harness mirrors `test_cordis_lifecycle.py`'s and is repeated rather than imported: a test
module importing another test module makes one suite's collection depend on the other's, and
`cordis_catalogue.py` — the one shared test-support module — belongs to another unit.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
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
    compose_effects,
)
from cordis.decisions import provided

PATIENCE = 5.0
"""The outer bound on every wait here; the gates are events a test opens, never sleeps."""

TURNS = 40
"""Loop turns enough for anything that is not waiting on a gate to have happened."""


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


async def test_a_provider_that_withdrew_in_episode_waits_for_its_dependents(runtime: Runtime) -> None:
    """**Definition 54 / Theorem 70(2)** where the provider withdrew its own binding first.

    Paper line 3279 makes the `Dispose` handle `ctx.set` returned the sanctioned way to replace a
    binding, so an ACTIVE provider may empty its own `dom(σ_n)`. Algorithm 5 Line 25 as printed
    selects the dependents to drain from that set, which is then empty, while L-Unload's premise
    `¬relied_n` still fails: the dependent's committed view names the provider. The theorem wins
    over the pseudocode (DESIGN.md §11.10): the provider's other inverses wait for the dependent.
    """
    log: list[str] = []
    gate = asyncio.Event()
    source_script = Script(name="source", log=log)
    source = row(runtime.root.use(_source, source_script))
    holder = row(runtime.root.use(_held_release, Script(name="holder", log=log, gate=gate)))
    await quiesce(runtime)
    assert tag(holder) is FiberState.ACTIVE

    await source_script.cells["handle"]()
    async with asyncio.timeout(PATIENCE):
        while "holder:release:begin" not in log:
            await asyncio.sleep(0)
    assert provided(runtime.store, source.uid) == frozenset()

    source.retire()
    for _ in range(TURNS):
        await asyncio.sleep(0)

    assert tag(source) is FiberState.UNLOADING
    assert "source:release" not in log

    gate.set()
    await quiesce(runtime)

    assert log.index("holder:release:end") < log.index("source:release")
    assert tag(source) is FiberState.INACTIVE
    assert tag(holder) is FiberState.INACTIVE
    assert runtime.store == frozendict()


async def test_a_withdrawn_binding_still_holds_its_provider_for_a_loading_dependent(
    runtime: Runtime,
) -> None:
    """The same guard where the dependent is LOADING, blocked inside its own `apply`: it
    committed a view naming the provider at L-Begin, so it is installed and relies on it."""
    log: list[str] = []
    gate = asyncio.Event()
    source_script = Script(name="source", log=log)
    source = row(runtime.root.use(_source, source_script))
    await quiesce(runtime)
    loader = row(runtime.root.use(_stepper, Script(name="stepper", log=log, gate=gate)))
    async with asyncio.timeout(PATIENCE):
        while "stepper:step1" not in log:
            await asyncio.sleep(0)
    assert tag(loader) is FiberState.LOADING

    await source_script.cells["handle"]()
    source.retire()
    for _ in range(TURNS):
        await asyncio.sleep(0)

    assert "source:release" not in log

    gate.set()
    await quiesce(runtime)

    assert tag(loader) is FiberState.INACTIVE
    assert tag(source) is FiberState.INACTIVE
    assert log[-1] == "source:release"


@written(inject=(DB,), name="cancelled")
async def _cancelled(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A dependent whose load ends in a `CancelledError` of its own, behind a slow inverse."""

    async def release() -> None:
        config.log.append(f"{config.name}:release:begin")
        await config.cells["leave"].wait()
        config.log.append(f"{config.name}:release:end")

    yield release
    assert config.gate is not None
    await config.gate.wait()
    abandoned = asyncio.get_running_loop().create_future()
    abandoned.cancel()
    await abandoned


async def test_a_dependent_cancelled_in_apply_is_still_waited_for(runtime: Runtime) -> None:
    """**Theorem 70(2)**: a `CancelledError` of a dependent's own fails it and chains its
    unload, so the provider must go on waiting through the chain."""
    log: list[str] = []
    gate, leave = asyncio.Event(), asyncio.Event()
    source = row(runtime.root.use(_source, Script(name="source", log=log)))
    await quiesce(runtime)
    dependent = row(
        runtime.root.use(_cancelled, Script(name="dependent", log=log, gate=gate, cells={"leave": leave}))
    )
    async with asyncio.timeout(PATIENCE):
        while tag(dependent) is not FiberState.LOADING:
            await asyncio.sleep(0)
    for _ in range(TURNS):
        await asyncio.sleep(0)

    source.retire()
    for _ in range(TURNS):
        await asyncio.sleep(0)
    gate.set()
    async with asyncio.timeout(PATIENCE):
        while "dependent:release:begin" not in log:
            await asyncio.sleep(0)
    for _ in range(TURNS):
        await asyncio.sleep(0)

    assert "source:release" not in log

    leave.set()
    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert log.index("dependent:release:end") < log.index("source:release")
    assert tag(source) is FiberState.INACTIVE
    assert source.outcome is None  # the dependent's cancellation is not the provider's outcome


async def test_a_dependent_whose_load_the_host_cancels_is_still_waited_for(runtime: Runtime) -> None:
    """**Theorem 70(2)**: the host's cancellation ends the dependent's reload task with a
    `CancelledError` and hands on to its unload, so the provider must wait through the chain."""
    log: list[str] = []
    gate, leave = asyncio.Event(), asyncio.Event()
    source = row(runtime.root.use(_source, Script(name="source", log=log)))
    await quiesce(runtime)
    dependent = row(
        runtime.root.use(_cancelled, Script(name="dependent", log=log, gate=gate, cells={"leave": leave}))
    )
    async with asyncio.timeout(PATIENCE):
        while tag(dependent) is not FiberState.LOADING:
            await asyncio.sleep(0)
    for _ in range(TURNS):
        await asyncio.sleep(0)

    source.retire()
    for _ in range(TURNS):
        await asyncio.sleep(0)
    loading = dependent.inertia
    assert loading is not None
    loading.cancel()
    async with asyncio.timeout(PATIENCE):
        while "dependent:release:begin" not in log:
            await asyncio.sleep(0)
    for _ in range(TURNS):
        await asyncio.sleep(0)

    assert loading.cancelled()
    assert "source:release" not in log

    leave.set()
    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert log.index("dependent:release:end") < log.index("source:release")
    assert dependent.outcome is None


@written(inject=(DB,), name="two_step")
async def _two_step(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A dependent with an older inverse behind a newer one that blocks."""

    def first() -> None:
        config.log.append(f"{config.name}:undo:first:{ctx[DB]}")

    async def second() -> None:
        config.log.append(f"{config.name}:undo:second:begin")
        assert config.gate is not None
        await config.gate.wait()
        config.log.append(f"{config.name}:undo:second:end")

    yield first
    yield second


async def test_shutdown_past_its_grace_keeps_the_order_of_a_teardown(runtime: Runtime) -> None:
    """`shutdown`'s grace runs out while a dependent is still in an inverse. Nothing that is
    reverting is cancelled: the dependent's inverses stay LIFO, the provider keeps waiting
    (Theorem 70), and both rows report UNLOADING until the inverse ends."""
    log: list[str] = []
    gate = asyncio.Event()
    source = row(runtime.root.use(_source, Script(name="source", log=log)))
    dependent = row(runtime.root.use(_two_step, Script(name="dependent", log=log, gate=gate)))
    await quiesce(runtime)

    async with asyncio.timeout(PATIENCE):
        await runtime.shutdown(grace=0.05)
    for _ in range(TURNS):
        await asyncio.sleep(0)

    assert log == ["source:install", "dependent:undo:second:begin"]
    assert tag(dependent) is FiberState.UNLOADING
    assert tag(source) is FiberState.UNLOADING

    gate.set()
    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert log[2:] == ["dependent:undo:second:end", "dependent:undo:first:db", "source:release"]
    assert tag(dependent) is FiberState.INACTIVE
    assert tag(source) is FiberState.INACTIVE


async def test_shutdown_cancels_a_load_that_never_returns_and_keeps_the_order(runtime: Runtime) -> None:
    """A load is forward work, so `shutdown` may cancel it once its grace runs out. The
    provider's own teardown is not cancelled with it, and still follows the dependent's."""
    log: list[str] = []
    source = row(runtime.root.use(_source, Script(name="source", log=log)))
    await quiesce(runtime)
    stuck = row(runtime.root.use(_stepper, Script(name="stepper", log=log, gate=asyncio.Event())))
    async with asyncio.timeout(PATIENCE):
        while "stepper:step1" not in log:
            await asyncio.sleep(0)

    async with asyncio.timeout(PATIENCE):
        await runtime.shutdown(grace=0.05)

    assert tag(stuck) is FiberState.INACTIVE
    assert tag(source) is FiberState.INACTIVE
    assert log[-1] == "source:release"


# --- Theorem 16 ----------------------------------------------------------------------------


@dataclass(slots=True)
class Stack:
    """A state whose inverses do not commute: each one must meet its own entry on top."""

    entries: list[str] = field(default_factory=list)
    broken: list[str] = field(default_factory=list)

    def push(self, entry: str) -> Inverse:
        self.entries.append(entry)

        def pop() -> None:
            if not self.entries or self.entries[-1] != entry:
                self.broken.append(entry)
                return
            self.entries.pop()

        return pop


def _sync_value(stack: Stack, entry: str = "armed") -> Callable[[], Effect]:
    return lambda: stack.push(entry)


def _sync_iterator(stack: Stack, entry: str = "armed") -> Callable[[], Effect]:
    def callback() -> Iterator[Inverse | None]:
        yield stack.push(entry)

    return callback


def _async_iterator(stack: Stack, entry: str = "armed") -> Callable[[], Effect]:
    async def callback() -> AsyncIterator[Inverse | None]:
        yield stack.push(entry)

    return callback


def _coroutine(stack: Stack, entry: str = "armed") -> Callable[[], Effect]:
    async def callback() -> Inverse:
        return stack.push(entry)

    return callback


@pytest.mark.parametrize("shape", [_sync_value, _sync_iterator, _async_iterator, _coroutine])
async def test_an_effect_and_the_code_after_it_revert_in_the_reverse_of_their_application(
    runtime: Runtime, shape: Callable[[Stack], Callable[[], Effect]]
) -> None:
    """**Theorem 16** through `ctx.effect`: the callback runs, up to its first suspension, at the
    call, so what the component does next is applied after it and reverted before it."""
    stack = Stack()

    @component()
    async def armed_then_inline(ctx: Any, _: None) -> AsyncIterator[Inverse | None]:
        ctx.effect(shape(stack))
        yield stack.push("inline")

    fiber = row(runtime.root.use(armed_then_inline))
    await quiesce(runtime)
    assert stack.entries == ["armed", "inline"]

    fiber.retire()
    await quiesce(runtime)

    assert stack.broken == []
    assert stack.entries == []
    assert fiber.outcome is None


async def test_a_nested_effect_reverts_before_the_one_that_armed_it(runtime: Runtime) -> None:
    """**Theorem 16** where an effect arms another: what the outer one opened before arming
    the inner one is still there while the inner one is reverted."""
    stack = Stack()

    @component()
    async def nesting(ctx: Any, _: None) -> None:
        def outer() -> Inverse:
            close = stack.push("outer")
            ctx.effect(lambda: stack.push("inner"))
            return close

        ctx.effect(outer)

    fiber = row(runtime.root.use(nesting))
    await quiesce(runtime)
    fiber.retire()
    await quiesce(runtime)

    assert stack.broken == []
    assert stack.entries == []


async def test_a_binding_is_readable_as_soon_as_set_returns(runtime: Runtime) -> None:
    """Algorithm 2 through an eagerly started effect: `set` has installed when it returns."""
    seen: list[str | None] = []

    @component(provide=(DB,))
    async def sets(ctx: Any, _: None) -> None:
        ctx.set(DB, "db")
        seen.append(ctx.get(DB))

    runtime.root.use(sets)
    await quiesce(runtime)

    assert seen == ["db"]


async def _lived(
    runtime: Runtime, apply: Callable[[Any], AsyncIterator[Inverse | None]], stack: Stack, /
) -> list[str]:
    """Load `apply` as a component, read what it applied, retire it, and check the reverts."""

    @component()
    async def under_test(ctx: Any, _: None) -> AsyncIterator[Inverse | None]:
        async for inverse in apply(ctx):
            yield inverse

    fiber = row(runtime.root.use(under_test))
    await quiesce(runtime)
    applied = list(stack.entries)
    fiber.retire()
    await quiesce(runtime)
    assert stack.broken == [], "an inverse met a state its own application did not produce"
    assert stack.entries == []
    assert fiber.outcome is None
    return applied


async def test_two_effects_are_the_effect_of_their_composite(runtime: Runtime) -> None:
    """**Theorem 13** through `ctx.effect`: `effect(g)` then `effect(f)` applies and reverts as
    `effect(f ⋄ g)` does, each beside what the component does next."""

    def separately(stack: Stack) -> Callable[[Any], AsyncIterator[Inverse | None]]:
        async def apply(ctx: Any) -> AsyncIterator[Inverse | None]:
            ctx.effect(_sync_value(stack, "g"))
            ctx.effect(_sync_value(stack, "f"))
            yield stack.push("inline")

        return apply

    def composed(stack: Stack) -> Callable[[Any], AsyncIterator[Inverse | None]]:
        async def apply(ctx: Any) -> AsyncIterator[Inverse | None]:
            ctx.effect(compose_effects(_sync_value(stack, "f"), _sync_value(stack, "g")))
            yield stack.push("inline")

        return apply

    apart, together = Stack(), Stack()
    assert await _lived(runtime, separately(apart), apart) == ["g", "f", "inline"]
    assert await _lived(runtime, composed(together), together) == ["g", "f", "inline"]


@pytest.mark.parametrize("shape", [_sync_value, _sync_iterator, _async_iterator, _coroutine])
async def test_a_tracked_effect_does_what_the_untracked_one_does(
    runtime: Runtime, shape: Callable[[Stack], Callable[[], Effect]]
) -> None:
    """**Theorem 14** through `ctx.effect`: tracking leaves the forward behaviour the effect's
    own, at the call, and records its own inverse rather than a wrapping of it."""
    stack = Stack()
    seen: list[list[str]] = []

    @component()
    async def tracking(ctx: Any, _: None) -> None:
        ctx.effect(shape(stack))
        seen.append(list(stack.entries))

    fiber = row(runtime.root.use(tracking))
    await quiesce(runtime)
    fiber.retire()
    await quiesce(runtime)

    assert seen == [["armed"]]
    assert stack.broken == []
    assert stack.entries == []


async def test_a_run_of_effects_reverts_in_exact_reverse_order(runtime: Runtime) -> None:
    """**Theorem 16** over a sequence: effects of every shape, with inline code between them,
    each handed back the state its own application produced."""
    stack = Stack()
    shapes = (_sync_value, _sync_iterator, _async_iterator, _coroutine)

    async def apply(ctx: Any) -> AsyncIterator[Inverse | None]:
        for index, shape in enumerate(shapes):
            ctx.effect(shape(stack, f"armed{index}"))
            yield stack.push(f"inline{index}")

    applied = await _lived(runtime, apply, stack)

    assert applied == [name for i in range(len(shapes)) for name in (f"armed{i}", f"inline{i}")]


# --- the dependents ------------------------------------------------------------------------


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
